"""Favorites (the editor's ♥, recipes.favorite) and Highly rated: /admin/api/favorites and /admin/api/highly-rated
(cook.best_list). A good rating never makes a favorite, and Highly rated goes by the average rating."""
import sqlite3
from datetime import date, timedelta

import pytest

import app as A
import cook as CK
from dl_history import History

ANON = {"REMOTE_ADDR": "203.0.113.9"}  # not in LAN_CIDRS and no Access token: not an editor
ZUNI = ("The Zuni Cafe Cookbook", "342", "Zuni Roast Chicken with Bread Salad")
LEEKS = ("Downtime", "80", "Leeks with Vinagrette, Bacon, & Pine Nuts")
GARBURE = "La Garbure Landaise"


@pytest.fixture()
def c():
    return A.app.test_client()


@pytest.fixture()
def dl(monkeypatch):
    h = History(monkeypatch)

    def add(days_ago, dish, rating=None):
        title, page, name = dish
        h.add((date.today() - timedelta(days=days_ago)).isoformat(), name, "cookbook", title, page, rating)
    return add


@pytest.fixture(autouse=True)
def clean_slate():
    """Each test starts with no favorites and no typed ratings, and puts the seeded rows back afterwards."""
    con = A.connect()
    saved = con.execute("SELECT id, rating, favorite FROM recipes").fetchall()
    con.execute("UPDATE recipes SET favorite=0, rating=NULL")
    con.commit()
    yield
    con.executemany("UPDATE recipes SET rating=?, favorite=? WHERE id=?", [(r[1], r[2], r[0]) for r in saved])
    con.execute("UPDATE books SET status='owned' WHERE status='wanted' AND id IN (SELECT book_id FROM recipes)")
    con.commit()
    con.close()


def rid(name):
    con = A.connect()
    try:
        return con.execute("SELECT id FROM recipes WHERE name=?", (name,)).fetchone()[0]
    finally:
        con.close()


def put(c, name, **body):
    r = c.put(f"/admin/api/recipes/{rid(name)}", json=body)
    assert r.status_code == 200, r.json
    return r.json


def names(c, path):
    r = c.get(path)
    assert r.status_code == 200, r.json
    return [x["name"] for x in r.json["recipes"]]


def test_editor_only(c):
    for path in ("/admin/api/favorites", "/admin/api/highly-rated"):
        assert c.get(path, environ_base=ANON).status_code == 401, path


def test_heart_adds_and_removes_a_favorite(c):
    assert names(c, "/admin/api/favorites") == []
    assert put(c, GARBURE, favorite=True)["favorite"] == 1
    got = c.get("/admin/api/favorites").json["recipes"]
    assert [x["name"] for x in got] == [GARBURE]
    assert got[0]["favorite"] is True and got[0]["book_title"] and got[0]["times_made"] == 0
    put(c, GARBURE, favorite=False)
    assert names(c, "/admin/api/favorites") == []


def test_heart_is_in_the_change_history(c):
    put(c, GARBURE, favorite=True)
    entry = c.get("/admin/api/changes?limit=1").json["changes"][0]
    assert "added to favorites" in entry["summary"] + " ".join(entry.get("details") or [])
    put(c, GARBURE, favorite=False)
    entry = c.get("/admin/api/changes?limit=1").json["changes"][0]
    assert "taken off favorites" in entry["summary"] + " ".join(entry.get("details") or [])


def test_a_good_rating_is_not_a_favorite(c, dl):
    dl(3, LEEKS, rating=10)
    assert LEEKS[2] in names(c, "/admin/api/highly-rated")
    assert names(c, "/admin/api/favorites") == []


def test_highly_rated_uses_the_average(c, dl):
    for days, rating in ((30, 9), (20, 6), (10, 6)):   # 9 once and 6 twice: an average of 7, not reliable
        dl(days, ZUNI, rating=rating)
    dl(5, LEEKS, rating=8)                               # exactly the line
    rated = c.get("/admin/api/highly-rated").json
    assert rated["min_rating"] == CK.HIGH_RATING == 8
    assert ZUNI[2] not in [x["name"] for x in rated["recipes"]]
    leeks = next(x for x in rated["recipes"] if x["name"] == LEEKS[2])
    assert leeks["rating"] == 8 and leeks["times_made"] == 1 and leeks["last_made"]


def test_highly_rated_goes_by_the_recipes_own_rating_first(c, dl):
    put(c, GARBURE, rating=9)                            # never logged in Dinner Log
    dl(5, LEEKS, rating=8)
    assert names(c, "/admin/api/highly-rated") == [GARBURE, LEEKS[2]]   # no rating of its own: the average
    put(c, LEEKS[2], rating=3)                           # its own rating outranks the average
    assert names(c, "/admin/api/highly-rated") == [GARBURE]


def test_order_best_first_then_most_made(c, dl):
    dl(40, ZUNI, rating=9)
    dl(30, ZUNI, rating=9)
    dl(20, LEEKS, rating=9)
    put(c, GARBURE, rating=10)
    assert names(c, "/admin/api/highly-rated") == [GARBURE, ZUNI[2], LEEKS[2]]
    for n in (ZUNI[2], LEEKS[2], GARBURE):
        put(c, n, favorite=True)
    put(c, GARBURE, rating=None)                         # an unrated favorite goes last
    assert names(c, "/admin/api/favorites") == [ZUNI[2], LEEKS[2], GARBURE]


def test_wanted_books_are_left_out(c):
    put(c, GARBURE, favorite=True, rating=9)
    con = A.connect()
    con.execute("UPDATE books SET status='wanted' WHERE id=(SELECT book_id FROM recipes WHERE name=?)", (GARBURE,))
    con.commit()
    con.close()
    assert GARBURE not in names(c, "/admin/api/favorites")
    assert GARBURE not in names(c, "/admin/api/highly-rated")


def test_heart_stays_private(c):
    """The flag is the editor's: never in a public recipe, book or the public MCP."""
    put(c, GARBURE, favorite=True)
    con = A.connect()
    bid = con.execute("SELECT book_id FROM recipes WHERE name=?", (GARBURE,)).fetchone()[0]
    con.close()
    assert "favorite" not in str(c.get(f"/api/books/{bid}", environ_base=ANON).json)
    assert "favorite" not in str(c.get("/api/recipes?q=garbure", environ_base=ANON).json)
    assert any(r.get("favorite") for r in c.get(f"/admin/api/books/{bid}").json["recipes"])


def test_merge_keeps_the_heart():
    import eyb
    con = A.connect()
    try:
        con.execute("BEGIN")
        bid = con.execute("SELECT book_id FROM recipes WHERE name=?", (GARBURE,)).fetchone()[0]
        src = con.execute("INSERT INTO recipes(book_id, name, favorite) VALUES (?, 'La Garbure Landaise copy', 1)",
                          (bid,)).lastrowid
        dst = con.execute("INSERT INTO recipes(book_id, name) VALUES (?, 'La Garbure Landaise twin')", (bid,)).lastrowid
        eyb.merge_recipe(con, src, dst)
        assert con.execute("SELECT favorite FROM recipes WHERE id=?", (dst,)).fetchone()[0] == 1
    finally:
        con.rollback()
        con.close()


def test_migration_adds_the_column_to_an_old_database():
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE recipes (id INTEGER PRIMARY KEY, name TEXT)")
    con.execute("INSERT INTO recipes(name) VALUES ('old')")
    A.migrate_favorite(con)
    A.migrate_favorite(con)   # twice is harmless
    assert con.execute("SELECT favorite FROM recipes").fetchone()[0] == 0


def test_export_carries_the_heart(c):
    put(c, GARBURE, favorite=True)
    books = c.get("/admin/api/export.json").json["books"]
    got = [r for b in books for r in b["recipes"] if r["name"] == GARBURE]
    assert got and got[0]["favorite"] == 1
