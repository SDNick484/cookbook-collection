"""Ratings are out of 10 in half stars. Book ratings were out of 5: they are doubled once, in the catalog, in the change
history (whose edits stay undoable), and when an older export is imported. Recipe ratings were out of 10 all along."""
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as A  # noqa: E402
import changes  # noqa: E402
import importer  # noqa: E402


@pytest.fixture()
def c():
    os.environ["LAN_EDIT"] = "1"
    A.LAN_EDIT = True
    return A.app.test_client()


@pytest.fixture()
def con():
    con = A.connect()
    yield con
    con.rollback()
    con.close()


def rating(con, table, id_):
    return con.execute(f"SELECT rating FROM {table} WHERE id=?", (id_,)).fetchone()[0]


def as_before_the_change(con):
    """Put this database back on the old scale: books and the snapshots of them out of 5, and no mark."""
    con.execute("DELETE FROM meta WHERE key='book_rating_max'")
    con.execute("UPDATE books SET rating = rating / 2")
    for r in con.execute("SELECT id, before, after FROM changes WHERE entity='book'").fetchall():
        sides = [json.loads(r[k]) if r[k] else None for k in ("before", "after")]
        for side in sides:
            for d in (side, (side or {}).get("row")):
                if d and d.get("rating") is not None:
                    d["rating"] /= 2
        con.execute("UPDATE changes SET before=?, after=? WHERE id=?", (*map(changes._dump, sides), r["id"]))


def test_a_new_database_is_marked(con):
    assert con.execute("SELECT value FROM meta WHERE key='book_rating_max'").fetchone()[0] == "10"


def test_books_double_once_and_recipes_never(c, con):
    bid = c.post("/admin/api/books", json={"title": "Scale Once", "rating": 9}).json["id"]
    none = c.post("/admin/api/books", json={"title": "Scale None"}).json["id"]
    rid = c.post(f"/admin/api/books/{bid}/recipes", json={"name": "Scale stew", "rating": 7}).json["id"]
    as_before_the_change(con)
    assert rating(con, "books", bid) == 4.5
    for _ in range(2):   # a second start changes nothing
        A.migrate_book_ratings(con)
        assert rating(con, "books", bid) == 9
        assert rating(con, "books", none) is None
        assert rating(con, "recipes", rid) == 7


def test_an_edit_from_before_can_be_undone(c, con):
    bid = c.post("/admin/api/books", json={"title": "Scale Undo", "rating": 6}).json["id"]
    c.put(f"/admin/api/books/{bid}", json={"rating": 9})
    cid = con.execute("SELECT max(id) FROM changes").fetchone()[0]
    fp = json.loads(con.execute("SELECT after FROM changes WHERE id=?", (cid,)).fetchone()[0])["_fp"]
    as_before_the_change(con)
    A.migrate_book_ratings(con)
    con.commit()
    assert changes.fingerprint("book", changes.book_state(con, bid)) == fp
    r = c.post(f"/admin/api/changes/{cid}/undo")
    assert r.status_code == 200, r.json
    assert c.get(f"/admin/api/books/{bid}").json["rating"] == 6


def test_a_deleted_book_comes_back_on_todays_scale(c, con):
    bid = c.post("/admin/api/books", json={"title": "Scale Gone", "rating": 7}).json["id"]
    c.delete(f"/admin/api/books/{bid}")
    cid = con.execute("SELECT max(id) FROM changes WHERE action='delete' AND entity='book'").fetchone()[0]
    as_before_the_change(con)
    A.migrate_book_ratings(con)
    con.commit()
    assert c.post(f"/admin/api/changes/{cid}/undo").status_code == 200
    assert con.execute("SELECT rating FROM books WHERE title='Scale Gone'").fetchone()[0] == 7


def test_the_fingerprint_of_an_old_rating_is_the_one_taken_then(con):
    """Hashed as 4.5, the way the code before the change hashed it."""
    state = {"id": 1, "uid": "a" * 32, "row": {"title": "T", "rating": 9.0}, "authors": [], "tags": []}
    old = {"authors": [], "rating": 4.5, "tags": [], "title": "T"}
    import hashlib
    raw = json.dumps(old, sort_keys=True, ensure_ascii=False, default=str)
    assert changes.fingerprint("book", state) == hashlib.sha1(raw.encode()).hexdigest()[:changes.FP_LEN]


@pytest.mark.parametrize("version, given, stored", [(None, 4.5, 9), (1, 4.5, 9), (2, 4.5, 4.5), (2, 9.5, 9.5), (1, 9.5, None)])
def test_importing_an_older_export(con, version, given, stored):
    data = {"books": [{"title": f"Scale Import {version} {given}", "rating": given,
                       "recipes": [{"name": "Scale pie", "page": "3", "rating": 8}]}]}
    if version is not None:
        data["version"] = version
    rep = importer.import_data(con, data)
    b = con.execute("SELECT id, rating FROM books WHERE title=?", (data["books"][0]["title"],)).fetchone()
    assert b["rating"] == stored, rep.warnings
    assert con.execute("SELECT rating FROM recipes WHERE book_id=?", (b["id"],)).fetchone()[0] == 8


def test_an_export_goes_back_in_unchanged(c, con):
    bid = c.post("/admin/api/books", json={"title": "Scale Round", "rating": 7.5}).json["id"]
    data = c.get("/admin/api/export.json").json
    assert data["version"] == 2
    importer.import_data(con, data)
    assert rating(con, "books", bid) == 7.5


@pytest.mark.parametrize("bad", [10.5, -0.5, 7.3, "nan", "lots", [7]])
def test_ratings_refused(c, bad):
    bid = c.post("/admin/api/books", json={"title": "Scale Bad"}).json["id"]
    rid = c.post(f"/admin/api/books/{bid}/recipes", json={"name": "Scale tart"}).json["id"]
    assert c.put(f"/admin/api/books/{bid}", json={"rating": bad}).status_code == 400
    assert c.put(f"/admin/api/recipes/{rid}", json={"rating": bad}).status_code == 400


def test_the_recipes_own_rating_outranks_its_cookings(c, con):
    bid = c.post("/admin/api/books", json={"title": "Scale Rank"}).json["id"]
    ids = [c.post(f"/admin/api/books/{bid}/recipes", json={"name": f"Scalerank {n}", "page": str(n)}).json["id"] for n in (1, 2)]
    for rid in ids:   # both were a 9 when cooked long ago
        assert c.post(f"/admin/api/recipes/{rid}/made-before", json={"when": "2_5_years", "stars": 9}).status_code == 201
    rated = lambda: {r["id"]: r["rating"] for r in c.get("/admin/api/highly-rated").json["recipes"]}
    picks = lambda: {r["id"] for r in c.get("/admin/api/pick?mode=fav&with=scalerank&n=50").json["recipes"]}
    assert rated()[ids[0]] == 9 and picks() == set(ids)
    c.put(f"/admin/api/recipes/{ids[0]}", json={"rating": 5.5})
    c.put(f"/admin/api/recipes/{ids[1]}", json={"rating": 9.5})
    assert ids[0] not in rated() and rated()[ids[1]] == 9.5 and picks() == {ids[1]}
    top = {r["id"]: r["avg"] for r in c.get("/admin/api/stats").json["top_recipes"]}
    assert ids[0] not in top and top[ids[1]] == 9.5


def test_a_book_page_says_which_ranges_are_lit(c, con):
    bid = c.post("/admin/api/books", json={"title": "Scale Lit"}).json["id"]
    rid = c.post(f"/admin/api/books/{bid}/recipes", json={"name": "Scale loaf"}).json["id"]
    c.post(f"/admin/api/recipes/{rid}/made-before", json={"when": "past_year", "stars": 7.5})
    c.post(f"/admin/api/recipes/{rid}/made-before", json={"when": "unknown"})
    con.execute("UPDATE remembered SET day=date('now', '-1200 days') WHERE recipe_id=? AND day IS NOT NULL", (rid,))
    con.commit()   # saved as "past year", three years ago
    got = c.get(f"/admin/api/books/{bid}").json["recipes"][0]["made_before"]
    assert [(e["bucket"], e["range"], e["stars"]) for e in got] == [("past_year", "2_5_years", 7.5), ("unknown", "unknown", None)]
    assert "made_before" not in json.dumps(c.get(f"/api/books/{bid}").json)
