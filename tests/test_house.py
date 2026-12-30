"""House recipes: the house book, visibility, recipe details, quantity parsing, return URLs, and every read path's
visibility check (pages/JSON API, MCP, Ask's tools, search, counts)."""
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
import app as A  # noqa: E402
import mcp as MC  # noqa: E402
import scan as SC  # noqa: E402
import house as H  # noqa: E402

ANON = {"REMOTE_ADDR": "203.0.113.9"}  # not in LAN_CIDRS and no Access token: not an editor


@pytest.fixture()
def c():
    return A.app.test_client()


def q(sql, *args):
    con = A.connect()
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def house_id():
    return q("SELECT id FROM books WHERE kind='house'")[0][0]


def add_house_recipe(name, items=(), steps=()):
    """A house recipe written straight to the database (connect() registers fold() for the FTS triggers)."""
    con = A.connect()
    rid = con.execute("INSERT INTO recipes(book_id, name, source) VALUES (?, ?, 'house')", (house_id(), name)).lastrowid
    con.execute("INSERT INTO recipe_details(recipe_id, description) VALUES (?, 'ours')", (rid,))
    for i, item in enumerate(items):
        con.execute("INSERT INTO recipe_ingredient_lines(recipe_id, position, item) VALUES (?,?,?)", (rid, i, item))
    for i, text in enumerate(steps):
        con.execute("INSERT INTO recipe_steps(recipe_id, position, text) VALUES (?,?,?)", (rid, i, text))
    con.commit()
    uid = con.execute("SELECT uid FROM recipes WHERE id=?", (rid,)).fetchone()[0]
    con.close()
    return rid, uid


def set_visibility(bid, v):
    con = A.connect()
    con.execute("UPDATE books SET visibility=? WHERE id=?", (v, bid))
    con.commit()
    con.close()


# ------------------------------------------------------------------ the house book
def test_house_book_exists_once_and_is_members_only():
    rows = q("SELECT title, status, visibility, uid FROM books WHERE kind='house'")
    assert len(rows) == 1
    title, status, vis, uid = rows[0]
    assert title == "House Recipes" and status == "owned" and vis == "members" and len(uid) == 32


def test_house_book_is_idempotent():
    bid = house_id()
    con = A.connect()
    assert H.ensure_house_book(con) == bid and H.ensure_house_book(con) == bid
    con.commit()
    with pytest.raises(sqlite3.IntegrityError):  # the partial unique index: a second one can't exist at all
        con.execute("INSERT INTO books(title, kind) VALUES ('Another', 'house')")
    con.rollback()
    con.close()
    A.init_db()  # every start runs it again
    A.init_db()
    assert q("SELECT count(*) FROM books WHERE kind='house'")[0][0] == 1 and house_id() == bid


def test_house_book_keeps_its_title_and_cannot_be_deleted(c, monkeypatch):
    bid = house_id()
    assert c.put(f"/admin/api/books/{bid}", json={"title": "Our Kitchen"}).status_code == 200
    monkeypatch.setattr(H, "HOUSE_BOOK_TITLE", "Something Else")
    A.init_db()
    assert q("SELECT title FROM books WHERE id=?", bid)[0][0] == "Our Kitchen"  # the env var only names a new one
    c.put(f"/admin/api/books/{bid}", json={"title": "House Recipes"})
    r = c.delete(f"/admin/api/books/{bid}")
    assert r.status_code == 409 and q("SELECT count(*) FROM books WHERE id=?", bid)[0][0] == 1
    assert c.put(f"/admin/api/books/{bid}", json={"location_id": 1}).status_code == 400  # not on a shelf


def test_visibility_is_validated(c):
    bid = house_id()
    assert c.put(f"/admin/api/books/{bid}", json={"visibility": "everyone"}).status_code == 400
    assert q("SELECT visibility FROM books WHERE id=?", bid)[0][0] == "members"
    with pytest.raises(sqlite3.IntegrityError):  # and the column's CHECK catches what the API doesn't see
        con = A.connect()
        try:
            con.execute("UPDATE books SET visibility='nobody' WHERE id=?", (bid,))
        finally:
            con.close()


def test_digital_copy_is_editor_only(c, monkeypatch):
    """books.digital (pdf, epub, kindle) is for editors: no public JSON route, facet, export field or public MCP
    tool carries it, even for a book that is public."""
    r = c.post("/admin/api/books", json={"title": "Zzfile Cookbook", "digital": "epub"})
    bid, buid = r.json["id"], r.json["uid"]
    assert c.get(f"/admin/api/books/{bid}").json["digital"] == "epub"  # the editor sees it
    assert next(b for b in c.get("/admin/api/books?q=Zzfile").json["books"] if b["id"] == bid)["digital"] == "epub"
    assert c.get(f"/api/books/{bid}").status_code == 200  # public, and carries nothing about a file
    for body in (c.get(f"/api/books/{bid}").json, c.get(f"/api/books/by-uid/{buid}").json,
                 c.get("/api/books?q=Zzfile").json, c.get("/api/facets").json,
                 c.get("/api/books?digital=epub").json):
        assert "digital" not in json.dumps(body) and "epub" not in json.dumps(body)
    # the public list ignores the filter (editor-only) rather than narrowing by it
    assert len(c.get("/api/books?digital=epub").json["books"]) == len(c.get("/api/books").json["books"])
    assert c.get("/api/books?digital=junk").status_code == 200
    # an anonymous caller can't write it
    assert c.put(f"/admin/api/books/{bid}", json={"digital": "pdf"}, environ_base=ANON).status_code == 401
    # the public MCP never carries it; the private one may
    seen = json.dumps([mcp(c, "get_book", {"book_id": bid}), mcp(c, "search_books", {"query": "Zzfile"}),
                       mcp(c, "search_books", {"query": "Zzfile", "fields": ["digital"]}), mcp(c, "list_categories", {})])
    assert "digital" not in seen and "epub" not in seen
    monkeypatch.setattr(MC, "MCP_TOKEN", "tok")
    mine = mcp(c, "get_book", {"book_id": bid}, token="tok")["structuredContent"]
    assert mine["digital"] == "epub"
    c.delete(f"/admin/api/books/{bid}")


def test_house_title_from_env_on_a_new_catalog(monkeypatch, tmp_path):
    monkeypatch.setattr(H, "HOUSE_BOOK_TITLE", "Recettes de la maison")
    monkeypatch.setattr(A, "DATA_DIR", tmp_path)
    monkeypatch.setattr(A, "DB_PATH", tmp_path / "cookbooks.db")
    monkeypatch.setattr(A, "COVER_DIR", tmp_path / "covers")
    A.init_db()
    con = sqlite3.connect(tmp_path / "cookbooks.db")
    assert con.execute("SELECT title FROM books WHERE kind='house'").fetchall() == [("Recettes de la maison",)]
    assert con.execute("SELECT count(*) FROM books WHERE kind IS NULL").fetchone()[0] >= 153  # still seeded
    con.close()


# ------------------------------------------------------------------ migration
def test_migration_on_a_populated_database(monkeypatch, tmp_path):
    """A catalog from the release before house recipes: seeded, plus an edited book, a recipe website and a shelf.
    Upgrading adds the column, tables and house book, and changes nothing that was there."""
    monkeypatch.setattr(A, "DATA_DIR", tmp_path)
    monkeypatch.setattr(A, "DB_PATH", tmp_path / "cookbooks.db")
    monkeypatch.setattr(A, "COVER_DIR", tmp_path / "covers")
    real_migrate, real_ensure = H.migrate, H.ensure_house_book
    monkeypatch.setattr(H, "migrate", lambda con: None)
    monkeypatch.setattr(H, "ensure_house_book", lambda con: None)
    monkeypatch.setattr(A, "PUBLIC_BOOKS", "b.kind IS NULL")  # the old release's rule, while it builds its catalog
    A.init_db()
    con = A.connect()
    assert "visibility" not in [r[1] for r in con.execute("PRAGMA table_info(books)")]
    assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='recipe_details'").fetchone()
    con.execute("INSERT INTO books(title, kind, site, status) VALUES ('NYT Cooking', 'online', 'cooking.nytimes.com', 'owned')")
    con.execute("UPDATE books SET private_notes='kept' WHERE id=1")
    con.commit()
    snap = lambda: (con.execute("SELECT id, uid, title, kind, status, private_notes FROM books ORDER BY id").fetchall(),
                    con.execute("SELECT id, uid, book_id, name, page FROM recipes ORDER BY id").fetchall())
    books_before, recipes_before = [list(map(tuple, x)) for x in snap()]
    con.close()

    monkeypatch.setattr(H, "migrate", real_migrate)
    monkeypatch.setattr(H, "ensure_house_book", real_ensure)
    monkeypatch.setattr(A, "PUBLIC_BOOKS", "((b.kind IS NULL OR b.kind = 'house') AND b.visibility = 'public')")
    A.init_db()
    A.init_db()  # and again: nothing more happens
    con = A.connect()
    books_after, recipes_after = [list(map(tuple, x)) for x in snap()]
    house = [b for b in books_after if b[3] == "house"]
    assert len(house) == 1 and [b for b in books_after if b[3] != "house"] == books_before
    assert recipes_after == recipes_before
    assert con.execute("SELECT count(*) FROM books WHERE visibility <> 'public'").fetchone()[0] == 1  # the house book
    for t in ("recipe_details", "recipe_ingredient_lines", "recipe_steps"):
        assert con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == 0
    old_public = con.execute("SELECT count(*) FROM books b WHERE b.kind IS NULL").fetchone()[0]
    assert con.execute(f"SELECT count(*) FROM books b WHERE {A.PUBLIC_BOOKS}").fetchone()[0] == old_public
    con.close()


def test_rollback_sql_from_the_pr_works(tmp_path):
    """The rollback in the PR body: drop what this release added and the old schema is back."""
    path = tmp_path / "copy.db"
    con = A.connect()
    con.execute("VACUUM INTO ?", (str(path),))
    con.close()
    con = sqlite3.connect(path)  # like the sqlite3 command line: no fold() function registered
    con.executescript(H.ROLLBACK_SQL)
    assert "visibility" not in [r[1] for r in con.execute("PRAGMA table_info(books)")]
    assert not con.execute("SELECT 1 FROM sqlite_master WHERE name IN "
                           "('recipe_details', 'recipe_ingredient_lines', 'recipe_steps', 'books_one_house')").fetchall()
    assert con.execute("SELECT count(*) FROM books WHERE kind='house'").fetchone()[0] == 0
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    con.close()


# ------------------------------------------------------------------ visibility, book level
def test_members_only_house_book_is_invisible_to_anonymous_readers(c):
    bid = house_id()
    buid = q("SELECT uid FROM books WHERE id=?", bid)[0][0]
    facets0, total0 = c.get("/api/facets").json["stats"], c.get("/api/books").json["total"]
    ing0 = {i["name"]: i["n"] for i in c.get("/api/ingredients").json["ingredients"]}
    add_house_recipe("Secret Saffron Chicken Stew", items=["saffron", "chicken thighs"])
    # pages and JSON API
    assert all(b["id"] != bid for b in c.get("/api/books").json["books"])
    assert c.get(f"/api/books/{bid}").status_code == 404
    assert c.get(f"/api/books/by-uid/{buid}").status_code == 404
    assert all(b["id"] != bid for b in c.get("/api/books?q=house recipes").json["books"])
    assert c.get("/api/recipes?q=saffron").json == {"recipes": [], "count": 0, "titled": 0}
    assert c.get("/api/recipes?q=secret").json["count"] == 0
    assert c.get(f"/api/recipes?book={bid}").json["count"] == 0
    assert c.get("/api/recipes/books?q=saffron").json["books"] == []
    # counts: nothing moved
    assert c.get("/api/facets").json["stats"] == facets0 and c.get("/api/books").json["total"] == total0
    assert {i["name"]: i["n"] for i in c.get("/api/ingredients").json["ingredients"]} == ing0
    # editors see it
    assert any(b["id"] == bid for b in c.get("/admin/api/books").json["books"])
    assert c.get(f"/admin/api/books/{bid}").json["recipes"]
    assert c.get("/admin/api/recipes?q=secret").json["count"] == 1


def test_anonymous_requests_to_admin_routes_are_refused(c):
    bid = house_id()
    for path in ("/admin/api/books", f"/admin/api/books/{bid}", "/admin/api/recipes?q=secret", "/admin/api/facets"):
        assert c.get(path, environ_base=ANON).status_code == 401, path
    assert c.post("/admin/api/ask", json={"thread": [{"q": "saffron?"}]}, environ_base=ANON).status_code == 401


def mcp(c, name, args, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": name, "arguments": args}}, headers=headers)
    return r.json["result"]


def test_public_mcp_does_not_show_members_only_books(c):
    bid = house_id()
    add_house_recipe("Secret Fennel Gratin", items=["fennel bulbs"])
    res = mcp(c, "search_recipes", {"query": "secret"})["structuredContent"]
    assert res["total"] == 0
    res = mcp(c, "get_book", {"book_id": bid})
    assert res["isError"] and "No such book" in res["content"][0]["text"]
    assert mcp(c, "get_book", {"title": "House Recipes"})["isError"]
    assert all(b["id"] != bid for b in mcp(c, "search_books", {"query": "house"})["structuredContent"]["books"])
    cats = mcp(c, "list_categories", {})["structuredContent"]
    assert cats["totals"]["books"] == q(f"SELECT count(*) FROM books b WHERE {A.COOKBOOKS}")[0][0]
    assert cats["totals"]["recipes"] == q(f"SELECT count(*) FROM recipes r JOIN books b ON b.id=r.book_id "
                                          f"WHERE {A.PUBLIC_BOOKS}")[0][0]


def test_online_books_stay_private_whatever_their_visibility(c):
    con = A.connect()
    bid = con.execute("INSERT INTO books(title, kind, site, status) VALUES ('A Site', 'online', 'site.example', 'owned')").lastrowid
    con.commit()
    con.close()
    assert q("SELECT visibility FROM books WHERE id=?", bid)[0][0] == "public"
    assert c.get(f"/api/books/{bid}").status_code == 404
    assert all(b["id"] != bid for b in c.get("/api/books").json["books"])


def test_a_public_house_book_is_readable_and_a_members_cookbook_is_not(c):
    bid = house_id()
    set_visibility(bid, "public")
    try:
        assert c.get(f"/api/books/{bid}").status_code == 200
        assert c.get(f"/api/books/{bid}").json["kind"] == "house"
        assert c.get("/api/recipes?q=secret").json["count"] >= 1
    finally:
        set_visibility(bid, "members")
    cookbook = q("SELECT id FROM books WHERE kind IS NULL ORDER BY id LIMIT 1")[0][0]
    set_visibility(cookbook, "members")
    try:
        assert c.get(f"/api/books/{cookbook}").status_code == 404
        assert all(b["id"] != cookbook for b in c.get("/api/books").json["books"])
    finally:
        set_visibility(cookbook, "public")


def test_cooking_insights_are_editor_only(c, monkeypatch):
    """Progress ("made 12 of 140"), Shelf check and the neglected Cook mode are cooking history: the public site
    and the public MCP get none of it, even for a book that is public."""
    from datetime import date
    from dl_history import History
    row = q("SELECT b.id, b.uid, b.title, r.id, r.page, r.name FROM books b JOIN recipes r ON r.book_id=b.id "
            f"WHERE {A.COOKBOOKS} AND b.visibility='public' AND r.page IS NOT NULL ORDER BY b.id, r.id LIMIT 1")[0]
    bid, buid, title, rid_, page, name = row
    History(monkeypatch).add(date.today().isoformat(), name, "cookbook", title, page, 9)
    # the editor sees it (this is what must not leak)
    mine = c.get(f"/admin/api/books/{bid}").json
    assert mine["made_count"] >= 1 and any(r["made"] for r in mine["recipes"])
    assert next(b for b in c.get("/admin/api/books?limit=1000").json["books"] if b["id"] == bid)["made_count"] >= 1
    assert "shelf_check" in c.get("/admin/api/stats").json
    # public JSON API: no progress anywhere, and a recipe carries only the public fields plus the made count
    public = c.get(f"/api/books/{bid}")
    assert public.status_code == 200
    pub = public.json
    assert "made_count" not in pub and "cooked_last" not in pub and "cooked_count" not in pub
    allowed = set(A.PUBLIC_RECIPE) | set(A.PUBLIC_RECIPE_COOKED) | set(A.PUBLIC_RECIPE_FLAGS)
    assert all(set(r) <= allowed for r in pub["recipes"])
    assert c.get(f"/api/books/by-uid/{buid}").json.get("made_count") is None
    assert all("made_count" not in b for b in c.get("/api/books").json["books"])
    assert all("made_count" not in b for b in c.get("/api/books?q=" + title.split()[0]).json["books"])
    # editor routes refuse an anonymous caller
    for path in ("/admin/api/stats", "/admin/api/cook?mode=neglected", "/admin/api/suggest?mode=neglected",
                 "/admin/api/pick?mode=neglected", f"/admin/api/books/{bid}", "/admin/api/books?unindexed=1"):
        assert c.get(path, environ_base=ANON).status_code == 401, path
    # the public MCP: the private tools don't exist for it, and the tools it has show no cooking history
    listed = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json["result"]["tools"]
    assert not {"cooking_stats", "suggest_recipes"} & {t["name"] for t in listed}
    for tool, args in (("cooking_stats", {}), ("suggest_recipes", {"mode": "neglected"})):
        r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {"name": tool, "arguments": args}}).json
        assert "result" not in r and "Unknown tool" in r["error"]["message"], tool
    seen = json.dumps([mcp(c, "get_book", {"book_id": bid}), mcp(c, "search_books", {"query": title.split()[0]}),
                       mcp(c, "search_recipes", {"query": name.split()[0]}), mcp(c, "list_categories", {})])
    for word in ("made_count", "shelf_check", "cooked_count", "cooked_last", "lapsed"):
        assert word not in seen, word


def test_remembered_is_editor_only(c):
    """A remembered cooking ("made before") is editor-only history: every public answer is byte-identical with and
    without one, while the editor's count moves."""
    import remembered
    row = q("SELECT b.id, b.uid, b.title, r.id, r.name FROM books b JOIN recipes r ON r.book_id=b.id "
            f"WHERE {A.COOKBOOKS} AND b.visibility='public' ORDER BY b.id, r.id LIMIT 1")[0]
    bid, buid, title, rid_, name = row

    def public():
        out = [c.get(path).data for path in (f"/api/books/{bid}", f"/api/books/by-uid/{buid}", "/api/books",
                                              "/api/books?q=" + title.split()[0], "/api/facets",
                                              "/api/recipes?q=" + name.split()[0])]
        assert all(out), out                                    # each one answered something to compare
        return out + [json.dumps(mcp(c, tool, args)) for tool, args in (
            ("get_book", {"book_id": bid}), ("search_books", {"query": title.split()[0]}),
            ("search_recipes", {"query": name.split()[0]}))]

    def editor_count():
        return next(r for r in c.get(f"/admin/api/books/{bid}").json["recipes"] if r["id"] == rid_).get("cooked_count")

    found = c.get("/api/recipes?q=" + name.split()[0]).json["recipes"]
    assert rid_ in [r["id"] for r in found], name                # the search does reach the recipe
    before, mine = public(), editor_count()
    con = A.connect()
    try:
        con.execute("INSERT INTO remembered(recipe_id, bucket, day, rating) VALUES (?,?,?,?)",
                    (rid_, "2_5_years", remembered.approx_day("2_5_years"), 9))
        con.commit()
        assert editor_count() == (mine or 0) + 1
        assert public() == before
    finally:
        con.execute("DELETE FROM remembered WHERE recipe_id=?", (rid_,))
        con.commit()
        con.close()


# ------------------------------------------------------------------ export / import of the house book
def test_restore_maps_the_house_book_onto_this_catalogs_own(c, monkeypatch, tmp_path):
    """A merge import into a catalog that already has a house book (with another uid) updates that one instead of
    failing on the one-house-book index, and takes the file's uid; --replace never deletes it."""
    import importer
    data = json.loads(c.get("/admin/api/export.json").data)
    house = next(b for b in data["books"] if b.get("kind") == "house")
    monkeypatch.setattr(A, "DATA_DIR", tmp_path)
    monkeypatch.setattr(A, "DB_PATH", tmp_path / "cookbooks.db")
    monkeypatch.setattr(A, "COVER_DIR", tmp_path / "covers")
    A.init_db()  # seeded, with a house book of its own
    con = A.connect()
    assert con.execute("SELECT uid FROM books WHERE kind='house'").fetchone()[0] != house["uid"]
    rep = importer.import_data(con, {"version": A.EXPORT_VERSION, "books": [house]})
    assert not rep.conflicts and rep.counts["books"]["insert"] == 0
    assert [r[0] for r in con.execute("SELECT uid FROM books WHERE kind='house'")] == [house["uid"]]
    rep = importer.import_data(con, {"version": A.EXPORT_VERSION, "books": [data["books"][0]]}, replace=True)
    assert con.execute("SELECT count(*) FROM books WHERE kind='house'").fetchone()[0] == 1
    assert all(t != house["title"] for _, t in rep.deleted_books)
    con.close()


# ------------------------------------------------------------------ quantity parsing
@pytest.mark.parametrize("text,expected", [
    ("2", (2, None)), ("12", (12, None)), ("0.25", (0.25, None)), ("1.5", (1.5, None)), ("1,5", (1.5, None)),
    ("1,500", (1500, None)), ("1/2", (0.5, None)), ("3/4", (0.75, None)), ("1 1/2", (1.5, None)),
    ("1  1/2", (1.5, None)), ("1-1/2", (1.5, None)), ("2 3/4", (2.75, None)),
    ("½", (0.5, None)), ("1½", (1.5, None)), ("1 ½", (1.5, None)), ("⅓", (0.3333, None)), ("2⅔", (2.6667, None)),
    ("1⁄2", (0.5, None)),  # FRACTION SLASH, what some keyboards and pastes give
    ("2-3", (2, 3)), ("2–3", (2, 3)), ("2 — 3", (2, 3)), ("2 to 3", (2, 3)), ("2 or 3", (2, 3)),
    ("1/2-1", (0.5, 1)), ("1 1/2-2", (1.5, 2)), ("½-¾", (0.5, 0.75)), ("3-3", (3, None)),
    ("about 2", (2, None)), ("approx. 250", (250, None)), ("~3", (3, None)), ("ca. 1,5", (1.5, None)),
    ("a", (1, None)), ("one", (1, None)), ("Two", (2, None)), ("dozen", (12, None)), ("half", (0.5, None)),
    ("2.", (2, None)), ("  3  ", (3, None)),
])
def test_parse_quantity(text, expected):
    assert H.parse_quantity(text) == expected


@pytest.mark.parametrize("text", [
    "", None, "a pinch", "to taste", "1 (14-oz)", "1 can", "pinch", "some", "3-2", "0", "0/0", "1/0", "-2",
    "1..5", "2 3", "x" * 41, "9999999", "1e3", "½ cup",
])
def test_parse_quantity_leaves_text_alone(text):
    assert H.parse_quantity(text) == (None, None)


# ------------------------------------------------------------------ write API
DOC = {"name": "Weeknight Ragù", "description": "Our Tuesday sauce.", "yield_text": "about 1 litre", "servings": "4",
       "prep_minutes": 15, "cook_minutes": "90", "methods": ["braise", "Braise", "simmer"], "equipment": "Dutch oven, ",
       "inspiration": "a trattoria near the market", "notes": "Better the next day.",
       "ingredients": [
           {"section": "Soffritto", "quantity": "1 ½", "unit": "tbsp", "item": "olive oil"},
           {"section": "Soffritto", "quantity": "2-3", "item": "carrots", "prep_note": "finely diced"},
           {"quantity": "a pinch", "item": "nutmeg", "optional": True},
           {"quantity": "", "unit": "", "item": "", "prep_note": ""},  # the editor's empty last row
           {"quantity": "500", "unit": "g", "item": "ground beef"}],
       "steps": [{"section": "Soffritto", "text": "Sweat the vegetables.", "timer_minutes": "10"},
                 "Add the beef and brown it.", {"text": "  "},
                 {"text": "Simmer, covered.", "timer_minutes": 90}]}


def test_create_and_read_a_house_recipe(c):
    r = c.post("/admin/api/house/recipes", json=DOC)
    assert r.status_code == 201, r.json
    j = r.json
    assert j["title"] == j["name"] == "Weeknight Ragù" and j["book"]["kind"] == "house" and len(j["uid"]) == 32
    d = j["detail"]
    assert d["servings"] == 4 and d["cook_minutes"] == 90 and d["methods"] == ["braise", "simmer"]
    assert d["equipment"] == ["Dutch oven"] and d["updated_at"]
    assert [(x["quantity_text"], x["quantity_num"], x["quantity_max"], x["item"]) for x in j["ingredients"]] == [
        ("1 ½", 1.5, None, "olive oil"), ("2-3", 2, 3, "carrots"), ("a pinch", None, None, "nutmeg"),
        ("500", 500, None, "ground beef")]
    assert j["ingredients"][2]["optional"] is True and j["ingredients"][1]["prep_note"] == "finely diced"
    assert [(s["text"], s["timer_minutes"]) for s in j["steps"]] == [
        ("Sweat the vegetables.", 10), ("Add the beef and brown it.", None), ("Simmer, covered.", 90)]
    assert c.get(f"/admin/api/recipes/by-uid/{j['uid']}").json["ingredients"] == j["ingredients"]
    book = c.get(f"/admin/api/books/{house_id()}").json
    assert next(x for x in book["recipes"] if x["id"] == j["id"])["has_detail"] is True


def test_update_replaces_reorders_and_removes(c):
    j = c.post("/admin/api/house/recipes", json=DOC).json
    new = {**DOC, "name": "Sunday Ragù", "servings": None, "methods": [],
           "ingredients": [DOC["ingredients"][4], DOC["ingredients"][0]], "steps": ["Only step."]}
    r = c.put(f"/admin/api/house/recipes/{j['id']}", json=new)
    assert r.status_code == 200, r.json
    assert r.json["name"] == "Sunday Ragù" and r.json["detail"]["servings"] is None and r.json["detail"]["methods"] == []
    assert [x["item"] for x in r.json["ingredients"]] == ["ground beef", "olive oil"]
    assert [s["text"] for s in r.json["steps"]] == ["Only step."]
    rows = q("SELECT position, item FROM recipe_ingredient_lines WHERE recipe_id=? ORDER BY position", j["id"])
    assert [tuple(x) for x in rows] == [(0, "ground beef"), (1, "olive oil")]
    assert c.delete(f"/admin/api/recipes/{j['id']}").status_code == 200  # the existing delete; details cascade
    for t in ("recipe_details", "recipe_ingredient_lines", "recipe_steps"):
        assert q(f"SELECT count(*) FROM {t} WHERE recipe_id=?", j["id"])[0][0] == 0


@pytest.mark.parametrize("bad,msg", [
    ({**DOC, "name": "  "}, "needs a name"),
    ({**DOC, "servings": 0}, "Servings"),
    ({**DOC, "prep_minutes": "soon"}, "Prep minutes"),
    ({**DOC, "ingredients": [{"quantity": "2", "unit": "cups"}]}, "needs an ingredient name"),
    ({**DOC, "ingredients": "flour"}, "must be lists"),
    ({**DOC, "steps": [{"text": "", "timer_minutes": 5}]}, "timer but no text"),
    ({**DOC, "steps": [{"text": "x", "timer_minutes": 99999}]}, "timer"),
    ({**DOC, "description": "x" * 4001}, "too long"),
    ({**DOC, "ingredients": [{"item": "salt"}] * 201}, "At most"),
    ([1, 2], "JSON object"),
])
def test_bad_documents_are_refused_with_a_reason(c, bad, msg):
    before = q("SELECT count(*) FROM recipes")[0][0]
    r = c.post("/admin/api/house/recipes", json=bad)
    assert r.status_code == 400 and msg in r.json["error"]
    assert q("SELECT count(*) FROM recipes")[0][0] == before


def test_details_only_on_house_recipes(c):
    rid = q("SELECT r.id FROM recipes r JOIN books b ON b.id=r.book_id WHERE b.kind IS NULL LIMIT 1")[0][0]
    assert c.put(f"/admin/api/house/recipes/{rid}", json=DOC).status_code == 400
    assert c.put("/admin/api/house/recipes/99999999", json=DOC).status_code == 404


def test_writes_need_an_editor(c, monkeypatch):
    j = c.post("/admin/api/house/recipes", json=DOC).json
    assert c.post("/admin/api/house/recipes", json=DOC, environ_base=ANON).status_code == 401
    assert c.put(f"/admin/api/house/recipes/{j['id']}", json=DOC, environ_base=ANON).status_code == 401
    assert c.post("/api/house/recipes", json=DOC).status_code == 405  # no public write route at all
    evil = {"Origin": "https://evil.example"}
    assert c.post("/admin/api/house/recipes", json=DOC, headers=evil).status_code == 403  # the CSRF check
    monkeypatch.setattr(A, "READ_TOKEN", "s3cret")
    bearer = {"Authorization": "Bearer s3cret"}
    assert c.post("/admin/api/house/recipes", json=DOC, headers=bearer, environ_base=ANON).status_code == 401
    assert c.get("/admin/api/house/recipes", headers=bearer, environ_base=ANON).status_code == 200


# ------------------------------------------------------------------ return URLs
ORIGINS = H.parse_origins("https://dinner.example.com, http://192.0.2.5:8000/, https://Other.Example:443, "
                          "ftp://x.example, https://bad.example/path, https://u:p@cred.example")


def test_parse_origins_keeps_only_bare_origins():
    assert ORIGINS == {"https://dinner.example.com", "http://192.0.2.5:8000", "https://other.example"}


@pytest.mark.parametrize("url,expected", [
    ("https://dinner.example.com/new?name=Rag%C3%B9", "https://dinner.example.com/new?name=Rag%C3%B9"),
    ("https://dinner.example.com", "https://dinner.example.com/"),
    ("https://DINNER.example.com:443/meals/3#top", "https://dinner.example.com/meals/3#top"),
    ("http://192.0.2.5:8000/new", "http://192.0.2.5:8000/new"),
    ("https://other.example/x", "https://other.example/x"),
    ("/admin#/book/3", "/admin#/book/3"),
    ("/", "/"),
])
def test_return_urls_allowed(url, expected):
    assert H.safe_return_url(url, ORIGINS) == expected


@pytest.mark.parametrize("url", [
    "https://evil.example/", "http://dinner.example.com/new",  # wrong scheme for that origin
    "https://dinner.example.com.evil.example/", "https://evil.example/?https://dinner.example.com",
    "https://dinner.example.com@evil.example/", "https://user:pw@dinner.example.com/",
    "https://dinner.example.com:8443/", "http://192.0.2.5/new",
    "//evil.example/x", "///evil.example", "/\\evil.example", "\\\\evil.example", "https:\\\\dinner.example.com",
    "javascript:alert(1)", "data:text/html,hi", "JaVaScRiPt:alert(1)", "dinner.example.com/new", "new",
    "https://dinner.example.com/a\nb", "https://dinner.example.com/a b", "https://dinner.example.com/\x00",
    " https://dinner.example.com/", "https://dinner.example.com:99999/", "https://[::1/", "",
    None, 42, "https://dinner.example.com/" + "a" * 2048,
])
def test_return_urls_refused(url):
    assert H.safe_return_url(url, ORIGINS) is None


def test_save_follows_only_an_allowed_return_url(c, monkeypatch):
    monkeypatch.setattr(H, "RETURN_URL_ORIGINS", {"https://dinner.example.com"})
    j = c.post("/admin/api/house/recipes", json={**DOC, "return": "https://dinner.example.com/new?day=2026-11-09"}).json
    assert j["return_refused"] is False
    assert j["return_url"] == (f"https://dinner.example.com/new?day=2026-11-09&cookbook_book_uid={j['book']['uid']}"
                               f"&cookbook_recipe_uid={j['uid']}")
    j = c.post("/admin/api/house/recipes", json={**DOC, "return": "https://evil.example/"}).json
    assert j["return_url"] is None and j["return_refused"] is True  # saved anyway; just not redirected
    assert "return_url" not in c.post("/admin/api/house/recipes", json=DOC).json
    assert c.get("/admin/api/house/return-check?url=https://dinner.example.com/new").json == \
        {"ok": True, "host": "dinner.example.com"}
    assert c.get("/admin/api/house/return-check?url=//evil.example").json == {"ok": False, "host": None}
    assert c.get("/admin/api/house/return-check?url=/x", environ_base=ANON).status_code == 401


# ------------------------------------------------------------------ read API for Dinner Log
def test_house_read_api_is_members_only(c, monkeypatch):
    j = c.post("/admin/api/house/recipes", json={**DOC, "name": "Lemon Pasta Our Way"}).json
    assert c.get("/api/house").status_code == 404
    assert c.get("/api/house/recipes").status_code == 404
    assert c.get(f"/api/house/recipes/{j['uid']}").status_code == 404
    assert c.get(f"/api/recipes/by-uid/{j['uid']}").status_code == 404
    assert c.get("/admin/api/house/recipes", environ_base=ANON).status_code == 401
    monkeypatch.setattr(A, "READ_TOKEN", "s3cret")
    hdr = {"Authorization": "Bearer s3cret"}
    lst = c.get("/admin/api/house/recipes?limit=500", headers=hdr, environ_base=ANON).json
    mine = next(x for x in lst["recipes"] if x["uid"] == j["uid"])
    assert set(mine) == {"id", "uid", "title", "updated_at"} and mine["title"] == "Lemon Pasta Our Way"
    assert lst["book"]["uid"] == q("SELECT uid FROM books WHERE kind='house'")[0][0]
    one = c.get(f"/admin/api/house/recipes/{j['uid']}", headers=hdr, environ_base=ANON).json
    assert one["uid"] == j["uid"] and one["ingredients"] and one["steps"]
    assert c.get("/admin/api/house/recipes/" + "0" * 32, headers=hdr, environ_base=ANON).status_code == 404
    assert c.get("/admin/api/house/recipes/not-a-uid", headers=hdr, environ_base=ANON).status_code == 404
    cookbook_recipe = q("SELECT r.uid FROM recipes r JOIN books b ON b.id=r.book_id WHERE b.kind IS NULL LIMIT 1")[0][0]
    assert c.get(f"/admin/api/house/recipes/{cookbook_recipe}", headers=hdr, environ_base=ANON).status_code == 404
    assert c.get(f"/api/recipes/by-uid/{cookbook_recipe}").status_code == 200  # public cookbook recipe: readable
    assert c.get(f"/api/recipes/by-uid/{cookbook_recipe}").json["ingredients"] == []
    assert c.get("/admin/api/house/recipes?q=lemon", headers=hdr, environ_base=ANON).json["recipes"][0]["uid"] == j["uid"]
    set_visibility(house_id(), "public")
    try:
        assert c.get(f"/api/house/recipes/{j['uid']}").status_code == 200
        assert "rating" not in c.get(f"/api/house/recipes/{j['uid']}").json  # private recipe fields stay private
        assert any(x["uid"] == j["uid"] for x in c.get("/api/house/recipes?limit=500").json["recipes"])
        assert "visibility" not in c.get("/api/house").json
    finally:
        set_visibility(house_id(), "members")


def test_house_list_pages(c):
    for n in range(3):
        c.post("/admin/api/house/recipes", json={"name": f"Paging test {n}"})
    first = c.get("/admin/api/house/recipes?limit=2").json
    assert len(first["recipes"]) == 2 and first["next_offset"] == 2 and first["count"] >= 3
    assert c.get("/admin/api/house/recipes?limit=x").status_code == 400


# ------------------------------------------------------------------ export / import of details
def test_export_and_import_carry_ingredients_and_steps(c, monkeypatch, tmp_path):
    import importer
    j = c.post("/admin/api/house/recipes", json={**DOC, "name": "Round Trip Soup"}).json
    data = json.loads(c.get("/admin/api/export.json").data)
    house = next(b for b in data["books"] if b.get("kind") == "house")
    rec = next(r for r in house["recipes"] if r["uid"] == j["uid"])
    assert [x["item"] for x in rec["detail"]["ingredients"]] == ["olive oil", "carrots", "nutmeg", "ground beef"]
    plain = next(r for b in data["books"] if not b.get("kind") for r in b["recipes"])
    assert "detail" not in plain
    monkeypatch.setenv("SKIP_SEED", "1")
    monkeypatch.setattr(A, "DATA_DIR", tmp_path)
    monkeypatch.setattr(A, "DB_PATH", tmp_path / "cookbooks.db")
    monkeypatch.setattr(A, "COVER_DIR", tmp_path / "covers")
    A.init_db()
    con = A.connect()
    assert con.execute("SELECT count(*) FROM books").fetchone()[0] == 0  # a restore target starts empty
    bad = {**rec, "uid": "a" * 32, "name": "Broken", "detail": {"ingredients": [{"quantity": "1"}]}}
    carried = {**plain, "uid": "b" * 32, "detail": rec["detail"]}
    rep = importer.import_data(con, {"version": A.EXPORT_VERSION,
                                     "books": [{**house, "recipes": [rec, bad]}, {**data["books"][0], "recipes": [carried]}]})
    rid = con.execute("SELECT id FROM recipes WHERE uid=?", (j["uid"],)).fetchone()[0]
    assert con.execute("SELECT uid FROM books WHERE kind='house'").fetchone()[0] == house["uid"]
    assert [r[0] for r in con.execute("SELECT item FROM recipe_ingredient_lines WHERE recipe_id=? ORDER BY position",
                                      (rid,))] == ["olive oil", "carrots", "nutmeg", "ground beef"]
    assert con.execute("SELECT quantity_num, quantity_max FROM recipe_ingredient_lines WHERE recipe_id=? AND position=1",
                       (rid,)).fetchone()[:] == (2, 3)
    assert con.execute("SELECT updated_at FROM recipe_details WHERE recipe_id=?", (rid,)).fetchone()[0] == \
        rec["detail"]["updated_at"]
    assert any("Broken" in w and "ingredient name" in w for w in rep.warnings)
    assert not any("house book" in w for w in rep.warnings)  # a recipe in another book keeps its details too
    assert [r[0] for r in con.execute("SELECT item FROM recipe_ingredient_lines WHERE recipe_id=(SELECT id FROM recipes "
                                      "WHERE uid=?) ORDER BY position", ("b" * 32,))] == ["olive oil", "carrots", "nutmeg", "ground beef"]
    con.close()


def test_export_and_import_round_trip_details_of_an_ordinary_recipe(c, bare, monkeypatch, tmp_path):
    import importer
    assert put_details(c, bare["id"], EDIT_DOC).status_code == 200
    assert put_details(c, bare["online_id"], {"ingredients": [{"item": "broth"}]}).status_code == 200
    data = json.loads(c.get("/admin/api/export.json").data)
    by_uid = {r["uid"]: r for b in data["books"] for r in b["recipes"]}
    rec = by_uid[bare["uid"]]
    assert [x["item"] for x in rec["detail"]["ingredients"]] == [f"{EDIT_WORD} jam", "onion"]
    assert rec["detail"]["description"] == f"About {EDIT_WORD}" and rec["detail"]["steps"][1]["timer_minutes"] == 45
    assert data["version"] == A.EXPORT_VERSION
    stamp = rec["detail"]["updated_at"]
    books = [b for b in data["books"] if any(r["uid"] in (bare["uid"], by_uid_online(data)) for r in b["recipes"])]
    assert len(books) == 2
    with monkeypatch.context() as m:  # undone before the fixture's cleanup runs against the real catalog
        m.setenv("SKIP_SEED", "1")
        m.setattr(A, "DATA_DIR", tmp_path)
        m.setattr(A, "DB_PATH", tmp_path / "cookbooks.db")
        m.setattr(A, "COVER_DIR", tmp_path / "covers")
        A.init_db()
        con = A.connect()
        restored_details(importer, con, books, bare, stamp)


def restored_details(importer, con, books, bare, stamp):
    rep = importer.import_data(con, {"version": A.EXPORT_VERSION, "books": books})
    assert not rep.warnings, rep.warnings
    rid = con.execute("SELECT id FROM recipes WHERE uid=?", (bare["uid"],)).fetchone()[0]
    assert [r[0] for r in con.execute("SELECT item FROM recipe_ingredient_lines WHERE recipe_id=? ORDER BY position",
                                      (rid,))] == [f"{EDIT_WORD} jam", "onion"]
    assert [r[:] for r in con.execute("SELECT text, timer_minutes FROM recipe_steps WHERE recipe_id=? ORDER BY position",
                                      (rid,))] == [("Rub the roast.", None), ("Roast.", 45)]
    assert con.execute("SELECT description, servings, updated_at FROM recipe_details WHERE recipe_id=?",
                       (rid,)).fetchone()[:] == (f"About {EDIT_WORD}", 4, stamp)
    assert con.execute("SELECT count(*) FROM recipe_ingredient_lines").fetchone()[0] == 3  # the online recipe's too
    # a second import of the same file changes nothing
    importer.import_data(con, {"version": A.EXPORT_VERSION, "books": books})
    assert con.execute("SELECT count(*) FROM recipe_ingredient_lines").fetchone()[0] == 3
    con.close()


def by_uid_online(data):
    return next(r["uid"] for b in data["books"] if b.get("kind") == "online" for r in b["recipes"] if r["name"] == "Site Soup")


# ------------------------------------------------------------------ search, MCP and Ask find house recipes
SEARCH_DOC = {"name": "Grandpa's Sunday Gravy", "ingredients": [
    {"quantity": "2", "unit": "lb", "item": "pork neck bones"}, {"quantity": "1", "item": "can San Marzano tomatoes"},
    {"quantity": "1", "unit": "cup", "item": "chicken stock"}], "steps": ["Brown the pork.", "Simmer all day."]}


@pytest.fixture()
def gravy(c):
    j = c.post("/admin/api/house/recipes", json=SEARCH_DOC).json
    yield j
    c.delete(f"/admin/api/recipes/{j['id']}")


def test_site_search_finds_house_recipes_by_ingredient(c, gravy):
    for query in ("q=marzano", "q=pork neck", "q=pork gravy", "ingredient=pork", "ingredient=tomatoes"):
        hits = c.get(f"/admin/api/recipes?{query}&limit=500").json["recipes"]
        assert any(r["id"] == gravy["id"] for r in hits), query
    assert all(r["id"] != gravy["id"] for r in c.get("/api/recipes?q=marzano&limit=500").json["recipes"])
    assert all(r["id"] != gravy["id"] for r in c.get("/api/recipes?ingredient=pork&limit=500").json["recipes"])
    assert all(b["id"] != house_id() for b in c.get("/api/recipes/books?ingredient=pork").json["books"])


def test_ranking_explains_an_ingredient_list_match(gravy):
    import ingredients as I
    con = A.connect()
    try:
        base = " FROM recipes r JOIN books b ON b.id=r.book_id WHERE r.id=?"
        (pork,) = I.ranked(con, base, [gravy["id"]], ["pork"], private=True)
        assert pork["score"] == 1.5 and pork["match"] == "pork: ingredients"
        (chicken,) = I.ranked(con, base, [gravy["id"]], ["chicken"], private=True)  # only as stock: ranks like a minor tag
        assert chicken["score"] == 0.25 and "may be only chicken stock" in chicken["match"]
        (gravy_hit,) = I.ranked(con, base, [gravy["id"]], ["gravy", "pork"], private=True)
        assert gravy_hit["score"] == 3.5 and gravy_hit["match"] == "gravy: title, pork: ingredients"
    finally:
        con.close()


def test_mcp_finds_house_recipes_privately_and_only_privately(c, gravy, monkeypatch):
    monkeypatch.setattr(MC, "MCP_TOKEN", "tok")
    res = mcp(c, "search_recipes", {"query": "marzano"}, token="tok")["structuredContent"]
    hit = next(r for r in res["recipes"] if r["id"] == gravy["id"])
    assert hit["full"] is True and "ingredients" in hit["match"]
    res = mcp(c, "search_recipes", {"ingredient": "pork"}, token="tok")["structuredContent"]
    assert any(r["id"] == gravy["id"] for r in res["recipes"])
    full = mcp(c, "get_recipe", {"recipe_id": gravy["id"]}, token="tok")["structuredContent"]
    assert full["ingredients"] == ["2 lb pork neck bones", "1 can San Marzano tomatoes", "1 cup chicken stock"]
    assert full["steps"] == ["1. Brown the pork.", "2. Simmer all day."]
    assert mcp(c, "get_recipe", {"uid": gravy["uid"]}, token="tok")["structuredContent"]["id"] == gravy["id"]
    # the public MCP: not found by search, by id or by uid
    assert all(r["id"] != gravy["id"] for r in mcp(c, "search_recipes", {"query": "marzano"})["structuredContent"]["recipes"])
    assert mcp(c, "get_recipe", {"recipe_id": gravy["id"]})["isError"]
    assert mcp(c, "get_recipe", {"uid": gravy["uid"]})["isError"]
    assert mcp(c, "get_recipe", {})["isError"]
    cookbook = q("SELECT r.id FROM recipes r JOIN books b ON b.id=r.book_id WHERE b.kind IS NULL AND r.page IS NOT NULL "
                 "LIMIT 1")[0][0]
    page = mcp(c, "get_recipe", {"recipe_id": cookbook})["structuredContent"]
    assert page["page"] and "in the book" in page["note"] and "ingredients" not in page


# ------------------------------------------------------------------ details outside the house book are editor-only
# A publisher's ingredient list and method on a recipe in an ordinary, public book: an anonymous caller gets the
# index entry (name, heading, page) and no sign that there is more.
SECRET = "zanzibarwort"  # only ever in the detail tables


@pytest.fixture()
def detailed():
    """A recipe with details in a public cookbook: {id, uid, book}."""
    con = A.connect()
    bid = con.execute("INSERT INTO books(title, status) VALUES ('The Public Cookbook', 'owned')").lastrowid
    rid = con.execute("INSERT INTO recipes(book_id, name, heading, page, page_sort) "
                      "VALUES (?, 'Plain Braise', 'Mains', '42', 42)", (bid,)).lastrowid
    con.execute("INSERT INTO recipe_details(recipe_id, description, updated_at) "
                f"VALUES (?, 'About {SECRET}', '2031-01-02 03:04:05')", (rid,))
    con.execute("INSERT INTO recipe_ingredient_lines(recipe_id, position, item) VALUES (?, 0, ?)", (rid, f"fresh {SECRET}"))
    con.execute("INSERT INTO recipe_steps(recipe_id, position, text) VALUES (?, 0, ?)", (rid, f"Simmer the {SECRET}."))
    con.commit()
    assert A.PUBLIC_BOOKS and con.execute(f"SELECT 1 FROM books b WHERE b.id=? AND {A.PUBLIC_BOOKS}", (bid,)).fetchone()
    uid = con.execute("SELECT uid FROM recipes WHERE id=?", (rid,)).fetchone()[0]
    con.close()
    yield {"id": rid, "uid": uid, "book": bid}
    con = A.connect()
    con.execute("DELETE FROM recipes WHERE id=?", (rid,))
    con.execute("DELETE FROM books WHERE id=?", (bid,))
    con.commit()
    con.close()


def test_details_of_a_public_cookbook_recipe_are_hidden_from_anonymous_readers(c, detailed):
    r = c.get(f"/api/recipes/by-uid/{detailed['uid']}", environ_base=ANON)
    assert r.status_code == 200 and SECRET not in r.text and "2031-01-02" not in r.text  # nor when they were written
    # (the date, not the year alone: the response carries two random hex uids, and one may contain "2031")
    assert (r.json["name"], r.json["heading"], r.json["page"]) == ("Plain Braise", "Mains", "42")
    assert r.json["detail"] is None and r.json["ingredients"] == [] and r.json["steps"] == []
    assert c.get(f"/api/house/recipes/{detailed['uid']}", environ_base=ANON).status_code == 404
    for path in (f"/api/books/{detailed['book']}", f"/api/books/by-uid/{q('SELECT uid FROM books WHERE id=?', detailed['book'])[0][0]}"):
        book = c.get(path, environ_base=ANON)
        (rec,) = book.json["recipes"]
        assert rec["has_detail"] is False and SECRET not in book.text
    (rec,) = c.get("/api/recipes?q=plain braise", environ_base=ANON).json["recipes"]
    assert rec["id"] == detailed["id"] and rec["has_detail"] is False


def test_anonymous_search_does_not_match_a_cookbook_recipes_ingredient_lines(c, detailed):
    for query in (f"q={SECRET}", f"ingredient={SECRET}", f"q=braise {SECRET}", f"q=braise&ingredient={SECRET}"):
        res = c.get(f"/api/recipes?{query}", environ_base=ANON).json
        assert res["count"] == 0 and res["recipes"] == [], query
        assert c.get(f"/api/recipes/books?{query}", environ_base=ANON).json["books"] == [], query
        assert c.get(f"/admin/api/recipes?{query}").json["count"] == 1, query
    assert c.get(f"/api/books?ingredient={SECRET}", environ_base=ANON).json["books"] == []
    assert [b["id"] for b in c.get(f"/admin/api/books?ingredient={SECRET}").json["books"]] == [detailed["book"]]


def test_the_ingredient_chip_count_does_not_count_hidden_lines(c, detailed):
    con = A.connect()
    iid = con.execute("INSERT INTO ingredients(name, hint) VALUES (?, 0)", (SECRET.title(),)).lastrowid
    con.commit()
    try:
        n = {p: next(i["n"] for i in c.get(f"{p}/ingredients").json["ingredients"] if i["id"] == iid)
             for p in ("/api", "/admin/api")}
        assert n == {"/api": 0, "/admin/api": 1}
    finally:
        con.execute("DELETE FROM ingredients WHERE id=?", (iid,))
        con.commit()
        con.close()


def test_the_public_mcp_does_not_show_a_cookbook_recipes_details(c, detailed, monkeypatch):
    monkeypatch.setattr(MC, "MCP_TOKEN", "tok")
    for args in ({"query": SECRET}, {"ingredient": SECRET}):
        res = mcp(c, "search_recipes", args)["structuredContent"]
        assert res["total"] == 0 and res["recipes"] == [], args
        (hit,) = mcp(c, "search_recipes", args, token="tok")["structuredContent"]["recipes"]
        assert hit["id"] == detailed["id"] and hit["full"] is True and "ingredients" in hit["match"]
    (hit,) = mcp(c, "search_recipes", {"query": "plain braise"})["structuredContent"]["recipes"]
    assert hit["id"] == detailed["id"] and not hit.get("full")
    for args in ({"recipe_id": detailed["id"]}, {"uid": detailed["uid"]}):
        res = mcp(c, "get_recipe", args)
        out = res["structuredContent"]
        assert SECRET not in json.dumps(res) and not {"ingredients", "steps", "description"} & set(out)
        assert out["page"] == "42" and "Only the index entry" in out["note"]
        full = mcp(c, "get_recipe", args, token="tok")["structuredContent"]
        assert full["ingredients"] == [f"fresh {SECRET}"] and full["steps"] and full["description"]
    assert SECRET not in json.dumps(mcp(c, "get_book", {"book_id": detailed["book"]}))


def test_the_match_explanation_does_not_mention_hidden_lines(c, detailed, monkeypatch):
    """A recipe an anonymous search finds another way (here a tag that only starts with the word) must not be
    explained, or ranked, by ingredient lines the caller may not read."""
    monkeypatch.setattr(MC, "MCP_TOKEN", "tok")
    con = A.connect()
    iid = con.execute("INSERT INTO ingredients(name, hint) VALUES (?, 1)", (SECRET + "ish",)).lastrowid
    con.execute("INSERT INTO recipe_ingredients(recipe_id, ingredient_id) VALUES (?,?)", (detailed["id"], iid))
    con.commit()
    try:
        match = {t: mcp(c, "search_recipes", {"query": SECRET}, **({"token": t} if t else {}))
                 ["structuredContent"]["recipes"][0]["match"] for t in (None, "tok")}
        assert match[None] == f"{SECRET}: matched" and match["tok"] == f"{SECRET}: ingredients"
    finally:
        con.execute("DELETE FROM ingredients WHERE id=?", (iid,))
        con.commit()
        con.close()


def test_editors_and_the_read_token_still_read_a_cookbook_recipes_details(c, detailed, monkeypatch):
    monkeypatch.setattr(A, "READ_TOKEN", "s3cret")
    hdr = {"headers": {"Authorization": "Bearer s3cret"}, "environ_base": ANON}
    for kw in ({}, hdr):
        one = c.get(f"/admin/api/recipes/by-uid/{detailed['uid']}", **kw).json
        assert one["ingredients"][0]["item"] == f"fresh {SECRET}" and one["steps"] and one["detail"]["description"]
        assert one["updated_at"] == "2031-01-02 03:04:05"
    book = c.get(f"/admin/api/books/{detailed['book']}").json
    assert [r["has_detail"] for r in book["recipes"]] == [True]
    (rec,) = c.get(f"/admin/api/recipes?q={SECRET}").json["recipes"]
    assert rec["id"] == detailed["id"] and rec["has_detail"] is True


# ------------------------------------------------------------------ editing details on an ordinary recipe
EDIT_WORD = "quincebrine"  # only ever in the lines an editor types in these tests


@pytest.fixture()
def bare():
    """A recipe with no details in a public cookbook, and another in an online book: {id, uid, book, online_id}."""
    con = A.connect()
    bid = con.execute("INSERT INTO books(title, status) VALUES ('Another Public Cookbook', 'owned')").lastrowid
    rid = con.execute("INSERT INTO recipes(book_id, name, heading, page, page_sort) "
                      "VALUES (?, 'Bare Roast', 'Mains', '77', 77)", (bid,)).lastrowid
    oid = con.execute("INSERT INTO books(title, kind, status) VALUES ('A Site Of Recipes', 'online', 'owned')").lastrowid
    orid = con.execute("INSERT INTO recipes(book_id, name, url) VALUES (?, 'Site Soup', 'https://cooking.example.com/s')",
                       (oid,)).lastrowid
    con.commit()
    uid = con.execute("SELECT uid FROM recipes WHERE id=?", (rid,)).fetchone()[0]
    con.close()
    yield {"id": rid, "uid": uid, "book": bid, "online_id": orid}
    con = A.connect()
    con.execute("DELETE FROM recipes WHERE book_id IN (?, ?)", (bid, oid))  # their details go with them
    con.execute("DELETE FROM books WHERE id IN (?, ?)", (bid, oid))
    con.commit()
    con.close()


EDIT_DOC = {"name": "Ignored Name", "description": f"About {EDIT_WORD}", "servings": 4, "ingredients": [
    {"quantity": "2", "unit": "tbsp", "item": f"{EDIT_WORD} jam"}, {"quantity": "1", "item": "onion", "prep_note": "sliced"}],
    "steps": ["Rub the roast.", {"text": "Roast.", "timer_minutes": 45}]}


def put_details(c, rid, body, **kw):
    return c.put(f"/admin/api/recipes/{rid}/details", json=body, **kw)


def test_an_editor_can_add_details_to_a_recipe_in_an_ordinary_book(c, bare):
    before = q("SELECT name, heading, page, page_sort FROM recipes WHERE id=?", bare["id"])[0][:]
    r = put_details(c, bare["id"], EDIT_DOC)
    assert r.status_code == 200 and r.json["details_removed"] is False
    assert (r.json["name"], r.json["heading"], r.json["page"]) == ("Bare Roast", "Mains", "77")  # the body's name is ignored
    assert q("SELECT name, heading, page, page_sort FROM recipes WHERE id=?", bare["id"])[0][:] == before
    assert [x["item"] for x in r.json["ingredients"]] == [f"{EDIT_WORD} jam", "onion"]
    assert r.json["ingredients"][0]["quantity_num"] == 2 and r.json["detail"]["servings"] == 4
    assert [x["text"] for x in r.json["steps"]] == ["Rub the roast.", "Roast."]
    assert r.json["detail"]["updated_at"]
    page = c.get(f"/admin/api/recipes/by-uid/{bare['uid']}").json  # the recipe page's own read
    assert page["steps"][1]["timer_minutes"] == 45
    assert next(x for x in c.get(f"/admin/api/books/{bare['book']}").json["recipes"] if x["id"] == bare["id"])["has_detail"]
    # a second save replaces, in order, and moves updated_at (the import job compares it with its own stamp)
    con = A.connect()
    con.execute("UPDATE recipe_details SET updated_at='2001-01-01 00:00:00' WHERE recipe_id=?", (bare["id"],))
    con.commit()
    con.close()
    r = put_details(c, bare["id"], {"ingredients": [{"item": "pear"}], "steps": ["Eat."]})
    assert r.status_code == 200 and [x["item"] for x in r.json["ingredients"]] == ["pear"] and r.json["detail"]["description"] is None
    assert q("SELECT updated_at FROM recipe_details WHERE recipe_id=?", bare["id"])[0][0] > "2001-01-01 00:00:00"
    assert q("SELECT count(*) FROM recipe_ingredient_lines WHERE recipe_id=?", bare["id"])[0][0] == 1


def test_details_of_an_online_recipe_can_be_edited_too(c, bare):
    r = put_details(c, bare["online_id"], EDIT_DOC)
    assert r.status_code == 200 and r.json["book"]["kind"] == "online" and len(r.json["ingredients"]) == 2
    assert r.json["name"] == "Site Soup"


def test_the_details_route_is_for_editors_and_ordinary_books(c, bare):
    assert put_details(c, bare["id"], EDIT_DOC, environ_base=ANON).status_code == 401
    assert put_details(c, bare["id"], EDIT_DOC, headers={"Origin": "https://evil.example"}).status_code == 403
    assert q("SELECT count(*) FROM recipe_details WHERE recipe_id=?", bare["id"])[0][0] == 0
    assert put_details(c, 99999999, EDIT_DOC).status_code == 404
    rid, _ = add_house_recipe("House One")
    r = put_details(c, rid, EDIT_DOC)
    assert r.status_code == 400 and "house recipe route" in r.json["error"]
    assert q("SELECT name FROM recipes WHERE id=?", rid)[0][0] == "House One"


@pytest.mark.parametrize("bad, msg", [
    ({"ingredients": [{"quantity": "2"}]}, "needs an ingredient name"),
    ({"servings": 0, "ingredients": [{"item": "x"}]}, "Servings"),
    ({"steps": [{"text": "", "timer_minutes": 5}]}, "timer but no text"),
    ({"ingredients": "flour"}, "must be lists"),
    ({"ingredients": [{"item": "x"}] * 201}, "At most"),
    ([1, 2], "JSON object"),
])
def test_bad_details_are_refused_and_nothing_is_written(c, bare, bad, msg):
    r = put_details(c, bare["id"], bad)
    assert r.status_code == 400 and msg in r.json["error"]
    assert q("SELECT count(*) FROM recipe_details WHERE recipe_id=?", bare["id"])[0][0] == 0
    assert q("SELECT count(*) FROM recipe_ingredient_lines WHERE recipe_id=?", bare["id"])[0][0] == 0


def test_clearing_every_line_and_step_removes_the_details(c, detailed):
    r = put_details(c, detailed["id"], {"description": "Kept only if there were lines", "ingredients": [{"item": ""}],
                                        "steps": []})
    assert r.status_code == 200 and r.json["details_removed"] is True
    assert r.json["detail"] is None and r.json["ingredients"] == [] and r.json["steps"] == []
    for table in ("recipe_details", "recipe_ingredient_lines", "recipe_steps"):
        assert q(f"SELECT count(*) FROM {table} WHERE recipe_id=?", detailed["id"])[0][0] == 0
    assert q("SELECT name, page FROM recipes WHERE id=?", detailed["id"])[0][:] == ("Plain Braise", "42")
    assert next(x for x in c.get(f"/admin/api/books/{detailed['book']}").json["recipes"]
                if x["id"] == detailed["id"])["has_detail"] is False


def test_save_details_is_a_function_for_other_writers(bare):
    """What the import job and the photo reader call: a connection, an id, a parsed document and a Recorder."""
    import changes
    con = A.connect()
    try:
        rec = changes.Recorder(con, op="test writer", actor="tester", bulk=True)
        doc = H.parse_doc({"ingredients": [{"item": "plum"}], "steps": ["Stew."]}, need_name=False)
        assert H.save_details(con, bare["id"], doc, rec, updated_at="2031-05-06 07:08:09") == "saved"
        assert con.execute("SELECT updated_at FROM recipe_details WHERE recipe_id=?", (bare["id"],)).fetchone()[0] == \
            "2031-05-06 07:08:09"
        assert H.save_details(con, bare["id"], H.parse_doc({}, need_name=False), rec) == "removed"
        rec.finish()
        con.commit()
    finally:
        con.close()
    assert q("SELECT count(*) FROM recipe_ingredient_lines WHERE recipe_id=?", bare["id"])[0][0] == 0


def test_details_written_through_the_route_stay_hidden_from_anonymous_readers(c, bare, monkeypatch):
    """The #41 gate for details that came through the editor route, not a fixture's SQL: an anonymous caller still
    sees only name, heading and page, finds nothing by a word only the lines hold, and the public MCP agrees."""
    assert put_details(c, bare["id"], EDIT_DOC).status_code == 200
    r = c.get(f"/api/recipes/by-uid/{bare['uid']}", environ_base=ANON)
    assert r.status_code == 200 and EDIT_WORD not in r.text
    assert r.json["detail"] is None and r.json["ingredients"] == [] and r.json["steps"] == []
    assert (r.json["name"], r.json["heading"], r.json["page"]) == ("Bare Roast", "Mains", "77")
    (rec,) = c.get(f"/api/books/{bare['book']}", environ_base=ANON).json["recipes"]
    assert rec["has_detail"] is False
    for query in (f"q={EDIT_WORD}", f"ingredient={EDIT_WORD}", f"q=roast {EDIT_WORD}"):
        assert c.get(f"/api/recipes?{query}", environ_base=ANON).json["count"] == 0, query
        assert [x["id"] for x in c.get(f"/admin/api/recipes?{query}").json["recipes"]] == [bare["id"]], query
    assert c.get(f"/api/house/recipes/{bare['uid']}", environ_base=ANON).status_code == 404
    out = mcp(c, "get_recipe", {"recipe_id": bare["id"]})
    assert EDIT_WORD not in json.dumps(out) and "Only the index entry" in out["structuredContent"]["note"]
    assert mcp(c, "search_recipes", {"query": EDIT_WORD})["structuredContent"]["recipes"] == []
    monkeypatch.setattr(MC, "MCP_TOKEN", "tok")
    full = mcp(c, "get_recipe", {"recipe_id": bare["id"]}, token="tok")["structuredContent"]
    assert full["ingredients"][0].endswith(f"{EDIT_WORD} jam") and full["steps"]


def test_a_public_house_recipe_keeps_its_details_for_anonymous_readers(c, gravy, monkeypatch):
    """The gate is for other books: a house book made public shows and finds its recipes' ingredients, as before."""
    set_visibility(house_id(), "public")
    try:
        one = c.get(f"/api/recipes/by-uid/{gravy['uid']}", environ_base=ANON).json
        assert one["ingredients"] and one["steps"]
        for query in ("q=marzano", "ingredient=pork"):
            hit = next(r for r in c.get(f"/api/recipes?{query}&limit=500", environ_base=ANON).json["recipes"]
                       if r["id"] == gravy["id"])
            assert hit["has_detail"] is True
        assert any(r["id"] == gravy["id"] and r["has_detail"]
                   for r in c.get(f"/api/books/{house_id()}", environ_base=ANON).json["recipes"])
        hit = next(r for r in mcp(c, "search_recipes", {"query": "marzano"})["structuredContent"]["recipes"]
                   if r["id"] == gravy["id"])
        assert hit["full"] is True and "ingredients" in hit["match"]
        assert mcp(c, "get_recipe", {"uid": gravy["uid"]})["structuredContent"]["ingredients"]
    finally:
        set_visibility(house_id(), "members")


class Script:
    def __init__(self, items):
        self.items = list(items)

    def __call__(self, body, key, timeout):
        item = self.items.pop(0)
        return item(body) if callable(item) else item


def test_ask_finds_house_recipes_by_ingredient(c, gravy, monkeypatch):
    import ask
    monkeypatch.setattr(ask, "SEARCH_KEY", "k")

    def finish(body):
        found = json.loads(body["messages"][-1]["content"][0]["content"])
        assert any(r["id"] == gravy["id"] and r["full"] for r in found["recipes"])
        return {"content": [{"type": "tool_use", "id": "t2", "name": "show_results",
                             "input": {"answer": "Your gravy.", "recipe_ids": [gravy["id"]]}}], "usage": {}}
    monkeypatch.setattr(SC, "messages_api", Script([
        {"content": [{"type": "tool_use", "id": "t1", "name": "search_recipes", "input": {"ingredient": "pork"}}],
         "usage": {}}, finish]))
    r = c.post("/admin/api/ask", json={"thread": [{"q": "what uses pork neck?"}]})
    assert r.status_code == 200, r.json
    item = r.json["items"][0]
    assert item["id"] == gravy["id"] and item["has_detail"] is True and item["uid"] == gravy["uid"]


def test_new_recipe_path_serves_the_app(c):
    """Dinner Log links /admin/recipe/new?title=…&return=… (a path, so the query survives the Access sign-in); the
    page itself has no data in it, and the app turns the address into #/recipe/new."""
    r = c.get("/admin/recipe/new?title=Soup&return=https://dinner.example.com/new")
    assert r.status_code == 200 and b"/static/app.js" in r.data


def test_readme_rollback_matches_the_code():
    readme = (A.APP_DIR / "README.md").read_text()
    assert H.ROLLBACK_SQL.strip() in readme
    for var in ("HOUSE_BOOK_TITLE", "RETURN_URL_ORIGINS"):  # documented, on the service's export line, in .env.example
        assert f"`{var}`" in readme
        assert var in (A.APP_DIR / "deploy" / "cookbooks.initd").read_text().split("export DATA_DIR", 1)[1].split("\n")[0]
        if (A.APP_DIR / ".env.example").exists():  # not shipped by the installer
            assert f"\n{var}=" in (A.APP_DIR / ".env.example").read_text()


def test_photos_of_house_recipes_stay_out_of_the_public_gallery(c):
    rid, _ = add_house_recipe("Photographed Secret Dish")
    con = A.connect()
    con.execute("INSERT INTO recipe_photos(recipe_id, file) VALUES (?, ?)", (rid, "0" * 32 + ".jpg"))
    con.commit()
    con.close()
    assert all(p["recipe_id"] != rid for p in c.get("/api/photos").json["photos"])
    assert any(p["recipe_id"] == rid for p in c.get("/admin/api/photos").json["photos"])
    assert c.get(f"/api/books/{house_id()}").status_code == 404  # and its page (with the photos) isn't public


# ------------------------------------------------------------------ recipe capture: a new way in, no new way out
def test_a_captured_recipe_inherits_the_house_book_s_visibility(c, monkeypatch):
    """Capture (photo or pasted text) only fills the editor; the saved recipe is an ordinary house recipe, so the
    members-only house book keeps it out of every public read. Capture itself has no public route at all."""
    text = "Captured Juniper Braise\nIngredients\n2 tbsp juniper berries\n1 kg beef shin\nMethod\n1. Braise slowly.\n"
    r = c.post("/admin/api/house/capture/text", json={"text": text})
    assert r.status_code == 200 and r.json["parsed"] == "here"
    d = r.json["draft"]
    j = c.post("/admin/api/house/recipes", json={**d, **d["detail"]}).json
    assert j["book"]["kind"] == "house" and [x["item"] for x in j["ingredients"]] == ["juniper berries", "beef shin"]
    # anonymous: not by search, ingredient, uid, the house API, the gallery or the public MCP
    assert c.get("/api/recipes?q=juniper").json["count"] == 0
    assert c.get("/api/recipes?ingredient=juniper").json["count"] == 0
    assert c.get(f"/api/recipes/by-uid/{j['uid']}").status_code == 404
    assert c.get(f"/api/house/recipes/{j['uid']}").status_code == 404
    assert all(p["recipe_id"] != j["id"] for p in c.get("/api/photos").json["photos"])
    assert mcp(c, "search_recipes", {"query": "juniper"})["structuredContent"]["total"] == 0
    assert c.get("/admin/api/recipes?q=juniper").json["count"] == 1  # an editor finds it
    # no public capture route; the admin ones refuse anonymous readers
    for path in ("/api/house/capture/text", "/api/house/capture/photos"):
        assert c.post(path, json={"text": text}).status_code in (404, 405)
    assert c.get("/api/house/capture/anything").status_code == 404
    assert c.get("/admin/api/house/capture/anything", environ_base=ANON).status_code == 401
    # published, it shows like any public house recipe
    set_visibility(house_id(), "public")
    try:
        assert c.get(f"/api/house/recipes/{j['uid']}").status_code == 200
        assert c.get("/api/recipes?q=juniper").json["count"] == 1
    finally:
        set_visibility(house_id(), "members")

