"""Remembered cookings ("made before"): the table, the `cookings` view that unions them with Dinner Log's
`cooked`, and the range helpers (bucket -> approximate day -> label)."""
import os, sys, tempfile
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("CF_TEAM_DOMAIN", "team.example.com")
os.environ.setdefault("CF_AUD", "aud123")
import app as A  # noqa: E402
import cook as CK  # noqa: E402
import dinnerlog as DL  # noqa: E402
import remembered as RM  # noqa: E402
from dl_history import History  # noqa: E402
from test_insights import add_book, ago  # noqa: E402

TODAY = date(2026, 12, 15)


def test_approx_day_offsets():
    assert RM.approx_day("past_year", TODAY) == "2026-06-18"
    assert RM.approx_day("over_10_years", TODAY) == "2014-12-18"
    for key, (_label, offset) in RM.BUCKETS.items():
        if offset is not None:
            assert RM.approx_day(key, TODAY) == (TODAY - timedelta(days=offset)).isoformat()
    assert RM.approx_day("unknown", TODAY) is None
    with pytest.raises(ValueError):
        RM.approx_day("bogus", TODAY)


def test_buckets_are_fixed():
    assert {k: v for k, v in RM.BUCKETS.items()} == {
        "past_year": ("Past year", 180), "1_2_years": ("1–2 yrs", 548), "2_5_years": ("2–5 yrs", 1278),
        "5_10_years": ("5–10 yrs", 2738), "over_10_years": ("10+ yrs", 4380), "unknown": ("Don't know", None)}
    assert list(RM.BUCKETS)[-1] == "unknown"


def test_range_label_boundaries():
    def at(days):
        return (TODAY - timedelta(days=days)).isoformat()
    assert RM.range_label(at(0), TODAY) == "in the past year"
    assert RM.range_label(at(364), TODAY) == "in the past year"
    assert RM.range_label(at(366), TODAY) == "1–2 yrs ago"
    assert RM.range_label(at(1278), TODAY) == "2–5 yrs ago"
    assert RM.range_label(at(2738), TODAY) == "5–10 yrs ago"
    assert RM.range_label(at(4380), TODAY) == "10+ yrs ago"
    expect = {"past_year": "in the past year", "1_2_years": "1–2 yrs ago", "2_5_years": "2–5 yrs ago",
              "5_10_years": "5–10 yrs ago", "over_10_years": "10+ yrs ago"}
    for key, label in expect.items():
        assert RM.range_label(RM.approx_day(key, TODAY), TODAY) == label


def test_last_label():
    assert RM.last_label("2023-01-01", "2026-01-01", TODAY) is None
    assert RM.last_label("2023-01-01", None, TODAY) == "2–5 yrs ago"
    assert RM.last_label("2026-02-01", "2026-01-01", TODAY) == "in the past year"
    assert RM.last_label(None, None, TODAY) is None
    assert RM.last_label(None, "2026-01-01", TODAY) is None


def test_rating_from_stars():
    assert RM.rating_from_stars(3.5) == 7
    assert RM.rating_from_stars(0.5) == 1
    assert RM.rating_from_stars(5) == 10
    assert RM.rating_from_stars(None) is None
    assert RM.rating_from_stars("") is None
    for bad in (0, 5.5, 3.3, "x", 1e308, -1e308, "1e308", float("inf"), "nan", 10 ** 400):
        with pytest.raises(ValueError, match="Rating is 0.5–5 stars, in half stars"):
            RM.rating_from_stars(bad)


@pytest.fixture(autouse=True)
def _forget():
    """Each test starts with no remembered cookings and no Dinner Log history (the module shares one database)."""
    yield
    c = A.connect()
    try:
        c.execute("DELETE FROM remembered")
        DL.store_snapshot(c, [], '"reset"')
        DL.rebuild_cooked(c, force=True)
        c.commit()
    finally:
        c.close()


@pytest.fixture()
def con():
    A.init_db()
    c = A.connect()
    yield c
    c.rollback()
    c.close()


def a_recipe(con):
    return con.execute("SELECT id, book_id FROM recipes ORDER BY id LIMIT 1").fetchone()


def test_pull_keeps_remembered(con):
    rid, bid = a_recipe(con)
    con.execute("INSERT INTO remembered(recipe_id, bucket, day, rating) VALUES (?,?,?,?)",
                (rid, "2_5_years", RM.approx_day("2_5_years", TODAY), 8))
    con.commit()
    DL.store_snapshot(con, [], '"t"')
    DL.rebuild_cooked(con, force=True)
    rows = con.execute("SELECT recipe_id, book_id, day, rating, src FROM cookings WHERE src='memory' AND recipe_id=?",
                       (rid,)).fetchall()
    assert [tuple(r) for r in rows] == [(rid, bid, RM.approx_day("2_5_years", TODAY), 8, "memory")]
    assert con.execute("SELECT COUNT(*) FROM remembered WHERE recipe_id=?", (rid,)).fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM cookings WHERE src='dl'").fetchone()[0] == \
        con.execute("SELECT COUNT(*) FROM cooked").fetchone()[0]


def test_recipe_delete_cascades(con):
    bid = con.execute("INSERT INTO books(title, status) VALUES ('Remembered cascade', 'owned')").lastrowid
    rid = con.execute("INSERT INTO recipes(book_id, name, page, page_sort) VALUES (?,?,?,?)",
                      (bid, "Cascade dish", "1", 1)).lastrowid
    con.execute("INSERT INTO remembered(recipe_id, bucket) VALUES (?, 'unknown')", (rid,))
    con.commit()
    con.execute("DELETE FROM recipes WHERE id=?", (rid,))
    con.commit()
    assert con.execute("SELECT COUNT(*) FROM remembered WHERE recipe_id=?", (rid,)).fetchone()[0] == 0


# --------------------------------------------------------------------------- the readers count them
@pytest.fixture()
def c():
    return A.app.test_client()


@pytest.fixture()
def dl(monkeypatch):
    h = History(monkeypatch)

    def add(days_ago, book_title, page, rating=None):
        h.add(ago(days_ago), "Dinner", "cookbook", book_title, str(page), rating)
    return add


def shelf(title, pages=(1,), **cols):
    """A cookbook with one recipe per page, committed: (book id, {page: recipe id})."""
    con = A.connect()
    try:
        out = add_book(con, title, pages, **cols)
        con.commit()
        return out
    finally:
        con.close()


def remember(rid, bucket, rating=None):
    con = A.connect()
    try:
        con.execute("INSERT INTO remembered(recipe_id, bucket, day, rating) VALUES (?,?,?,?)",
                    (rid, bucket, RM.approx_day(bucket), rating))
        con.commit()
    finally:
        con.close()


def editor_book(c, bid):
    r = c.get(f"/admin/api/books/{bid}")
    assert r.status_code == 200
    return r.json


def recipe_in(book, rid):
    return next(r for r in book["recipes"] if r["id"] == rid)


def cook_ids(c, query):
    r = c.get("/admin/api/cook?limit=50&" + query)
    assert r.status_code == 200, r.json
    return {x["id"]: x for x in r.json["recipes"]}


def test_remembered_counts_as_made(c):
    bid, ids = shelf("Rmquokka Counts", (1, 2))
    remember(ids[1], "2_5_years")
    b = editor_book(c, bid)
    r = recipe_in(b, ids[1])
    assert r["made"] is True and r["cooked_count"] == 1 and r["cooked_last_label"] == "2–5 yrs ago"
    assert recipe_in(b, ids[2])["made"] is False
    assert b["made_count"] == 1
    new = cook_ids(c, "mode=new&with=rmquokka")
    assert ids[1] not in new and ids[2] in new


def test_unknown_only(c):
    """Review Focus 2: "don't know" is made, counted, never a last date, and never recent."""
    bid, ids = shelf("Rmwombat Unknown", (1,))
    remember(ids[1], "unknown")
    r = recipe_in(editor_book(c, bid), ids[1])
    assert r["made"] is True and r["cooked_count"] == 1
    assert r.get("cooked_last") is None and r.get("cooked_last_label") is None
    assert ids[1] not in cook_ids(c, "mode=new&with=rmwombat")
    assert ids[1] in cook_ids(c, "mode=neglected&with=rmwombat")      # the book is still quiet
    assert ids[1] in cook_ids(c, "mode=stale&with=rmwombat")          # made before, and not lately


def test_dated_beats_older_memory(c, dl):
    """Review Focus 3: the newest cooking decides; a remembered one shows as a range, a dated one as its day."""
    bid, ids = shelf("Rmnumbat Dated", (1, 2))
    dl(10, "Rmnumbat Dated", 1)
    dl(400, "Rmnumbat Dated", 2)
    remember(ids[1], "5_10_years")
    remember(ids[2], "past_year")
    b = editor_book(c, bid)
    one, two = recipe_in(b, ids[1]), recipe_in(b, ids[2])
    assert one["cooked_count"] == 2 and one["cooked_last"] == ago(10) and one.get("cooked_last_label") is None
    assert two["cooked_count"] == 2 and two["cooked_last_label"] == "in the past year"
    assert b["cooked_count"] == 4 and b["cooked_last"] == ago(10) and b.get("cooked_last_label") is None
    cooked = cook_ids(c, "mode=any&with=rmnumbat")
    assert cooked[ids[1]]["last_made"] == ago(10) and cooked[ids[1]]["last_made_label"] is None
    assert cooked[ids[2]]["last_made_label"] == "in the past year"


def test_rating_averages(c, dl):
    bid, ids = shelf("Rmbilby Rated", (1, 2))
    dl(10, "Rmbilby Rated", 1, rating=9)
    remember(ids[1], "2_5_years", 7)
    remember(ids[2], "past_year", 9)
    assert recipe_in(editor_book(c, bid), ids[1])["cooked_avg"] == 8.0
    rated = {r["id"]: r for r in c.get("/admin/api/highly-rated").json["recipes"]}
    assert rated[ids[1]]["rating"] == 8.0 and rated[ids[1]]["times_made"] == 2
    assert rated[ids[1]]["last_made"] == ago(10) and rated[ids[1]]["last_made_label"] is None
    assert rated[ids[2]]["last_made_label"] == "in the past year"
    assert "last_dated" not in rated[ids[2]]


def test_lists_show_a_newer_typed_date(c, dl):
    """Favorites and Highly rated show the latest of the history and the date typed on the recipe."""
    _bid, ids = shelf("Rmkowari Typed", (1,))
    dl(30, "Rmkowari Typed", 1, rating=9)
    con = A.connect()
    try:
        con.execute("UPDATE recipes SET last_made=? WHERE id=?", (ago(5), ids[1]))
        con.commit()
    finally:
        con.close()
    rated = {r["id"]: r for r in c.get("/admin/api/highly-rated").json["recipes"]}
    assert rated[ids[1]]["last_made"] == ago(5) and rated[ids[1]]["last_made_label"] is None


def test_pick_sends_only_dated_last(c):
    _bid, ids = shelf("Rmquoll Pick", (1,))
    remember(ids[1], "past_year", 8)
    r = c.get("/admin/api/pick?mode=fav&with=rmquoll&n=50&seed=7")
    assert r.status_code == 200, r.json
    got = {x["id"]: x for x in r.json["recipes"]}
    assert got[ids[1]]["times_cooked"] == 1 and got[ids[1]]["best_rating"] == 8
    assert got[ids[1]]["last_cooked"] is None


def test_suggest_labels_a_remembered_last(c):
    _bid, ids = shelf("Rmdunnart Suggest", (1,))
    remember(ids[1], "1_2_years", 9)
    with A.app.test_request_context():
        got = [x for x in CK.suggest("favorites", n=500)["recipes"] if x["id"] == ids[1]]
    assert got and got[0]["cooked_count"] == 1 and got[0]["cooked_last_label"] == "1–2 yrs ago"


def test_stats_dinner_counts_exclude_memory(c, dl):
    bid, ids = shelf("Rmpotoroo Stats", (1, 2))
    lapsed_bid, lapsed_ids = shelf("Rmbettong Lapsed", (1,))
    dl(20, "Rmpotoroo Stats", 1)
    keys = ("dinners_from_books", "dinners_last_year", "months")    # Dinner Log dinners, and only those
    before = c.get("/admin/api/stats").json
    assert lapsed_bid in {x["id"] for x in before["never_cooked"]}
    for _ in range(6):
        remember(ids[2], "past_year", 8)
    remember(lapsed_ids[1], "1_2_years")
    after = c.get("/admin/api/stats").json
    assert {k: after[k] for k in keys} == {k: before[k] for k in keys}
    # A book cooked from only in memory is cooked from: it leaves "Never cooked from" and joins the tile, so they add up.
    assert after["books_cooked_from"] == before["books_cooked_from"] + 1
    assert lapsed_bid not in {x["id"] for x in after["never_cooked"]}
    assert len(after["never_cooked"]) == len(before["never_cooked"]) - 1
    top = {x["id"]: x for x in after["top_books"]}
    assert top[bid]["n"] == 7 and top[bid]["last"] == ago(20) and top[bid]["last_label"] is None
    assert top[lapsed_bid]["n"] == 1 and top[lapsed_bid]["last_label"] == "1–2 yrs ago"
    assert "last_dated" not in top[bid]
    lapsed = {x["id"]: x for x in after["shelf_check"]["lapsed"]}
    assert lapsed[lapsed_bid]["last_label"] == "1–2 yrs ago" and "last_dated" not in lapsed[lapsed_bid]
    assert bid not in lapsed                                            # cooked 20 days ago


# --------------------------------------------------------------------------- the editor routes
def made_before(c, rid, **kw):
    return c.get(f"/admin/api/recipes/{rid}/made-before", **kw)


def test_routes_round_trip(c):
    _bid, ids = shelf("Rmantelope Routes", (1,))
    rid = ids[1]
    r = made_before(c, rid)
    assert r.status_code == 200 and r.json["entries"] == []
    assert r.json["recipe"] == {"cooked_count": 0, "cooked_avg": None, "cooked_last": None, "cooked_last_label": None,
                                "made": False}
    r = c.post(f"/admin/api/recipes/{rid}/made-before", json={"when": "2_5_years", "stars": 3.5})
    assert r.status_code == 201, r.json
    [e] = r.json["entries"]
    assert (e["bucket"], e["label"], e["stars"]) == ("2_5_years", "2–5 yrs ago", 3.5)
    assert set(e) == {"id", "bucket", "label", "stars", "created_at"}
    assert '"day"' not in r.get_data(as_text=True)
    assert r.json["recipe"]["cooked_count"] == 1 and r.json["recipe"]["made"] is True
    assert r.json["recipe"]["cooked_avg"] == 7.0 and r.json["recipe"]["cooked_last_label"] == "2–5 yrs ago"
    first = e["id"]
    r = c.post(f"/admin/api/recipes/{rid}/made-before", json={"when": "unknown", "stars": None})
    assert r.status_code == 201, r.json
    assert [(x["bucket"], x["label"], x["stars"]) for x in r.json["entries"]] == [
        ("2_5_years", "2–5 yrs ago", 3.5), ("unknown", "Date unknown", None)]
    assert r.json["recipe"]["cooked_count"] == 2
    assert '"day"' not in r.get_data(as_text=True)
    assert made_before(c, rid).json == r.json
    con = A.connect()
    try:
        assert con.execute("SELECT created_by FROM remembered WHERE id=?", (first,)).fetchone()[0] == "lan"
    finally:
        con.close()
    r = c.delete(f"/admin/api/recipes/{rid}/made-before/{first}")
    assert r.status_code == 200, r.json
    assert [x["bucket"] for x in r.json["entries"]] == ["unknown"]
    assert r.json["recipe"]["cooked_count"] == 1 and r.json["recipe"]["cooked_last"] is None
    assert r.json["recipe"]["made"] is True


def test_routes_refuse_junk(c):
    _bid, ids = shelf("Rmquokka Junk", (1, 2))
    url = f"/admin/api/recipes/{ids[1]}/made-before"
    for body, msg in (({"when": "someday", "stars": 3}, "Pick when you made it"),
                      ({"when": ["past_year"]}, "Pick when you made it"),
                      ({"stars": 3}, "Pick when you made it"),
                      ({"when": "past_year", "stars": 6}, RM.RATING_ERROR),
                      ({"when": "past_year", "stars": 3.3}, RM.RATING_ERROR),
                      ({"when": "past_year", "stars": "lots"}, RM.RATING_ERROR),
                      ({"when": "past_year", "stars": 1e308}, RM.RATING_ERROR),
                      ({"when": "past_year", "stars": "1e308"}, RM.RATING_ERROR),
                      ({"when": "past_year", "stars": 10 ** 400}, RM.RATING_ERROR)):
        r = c.post(url, json=body)
        assert r.status_code == 400, body
        assert r.json["error"].startswith(msg), r.json
    assert c.post(url, data="[1, 2]", content_type="application/json").status_code == 400
    assert made_before(c, ids[1]).json["entries"] == []
    missing = 10 ** 9
    assert made_before(c, missing).status_code == 404
    assert c.post(f"/admin/api/recipes/{missing}/made-before", json={"when": "past_year"}).status_code == 404
    other = c.post(f"/admin/api/recipes/{ids[2]}/made-before", json={"when": "past_year"}).json["entries"][0]["id"]
    assert c.delete(f"{url}/{other}").status_code == 404
    assert c.delete(f"/admin/api/recipes/{ids[2]}/made-before/{missing}").status_code == 404
    assert len(made_before(c, ids[2]).json["entries"]) == 1


def test_routes_need_an_editor(c):
    _bid, ids = shelf("Rmnumbat Anon", (1,))
    anon = {"REMOTE_ADDR": "203.0.113.9"}
    url = f"/admin/api/recipes/{ids[1]}/made-before"
    assert c.get(url, environ_base=anon).status_code == 401
    assert c.post(url, json={"when": "past_year"}, environ_base=anon).status_code == 401
    assert c.delete(f"{url}/1", environ_base=anon).status_code == 401
    assert made_before(c, ids[1]).json["entries"] == []


def test_entries_newest_first():
    con = A.connect()
    try:
        bid, ids = add_book(con, "Rmwallaby Order", (1,))
        rid = ids[1]
        for bucket in ("unknown", "5_10_years", "past_year", "unknown", "2_5_years"):
            RM.add(con, rid, bucket, None, "mcp")
        con.commit()
        got = RM.entries(con, rid)
        assert [e["bucket"] for e in got] == ["past_year", "2_5_years", "5_10_years", "unknown", "unknown"]
        assert got[3]["id"] > got[4]["id"]
        assert con.execute("SELECT DISTINCT created_by FROM remembered WHERE recipe_id=?", (rid,)).fetchall()[0][0] == "mcp"
        assert RM.remove(con, rid, got[0]["id"]) is True
        assert RM.remove(con, rid, got[0]["id"]) is False
        con.commit()
        assert len(RM.entries(con, rid)) == 4
    finally:
        con.close()


# --------------------------------------------------------------------------- the MCP tool and its labels
import mcp as MC  # noqa: E402

MCP_TOKEN = "remembered-test-token_Q1"


@pytest.fixture()
def mcp_client(monkeypatch):
    monkeypatch.setattr(MC, "MCP_TOKEN", MCP_TOKEN)
    monkeypatch.setattr(MC, "MCP_PUBLIC", True)
    monkeypatch.setattr(MC, "MCP_WRITE", True)
    monkeypatch.setattr(MC, "MCP_URL_TOKEN", True)
    return A.app.test_client()


def mcp_call(client, name, arguments, headers=None):
    h = {"Authorization": f"Bearer {MCP_TOKEN}"} if headers is None else headers
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": name, "arguments": arguments}}, headers=h)
    assert r.status_code == 200, r.data
    return r.json


def test_mcp_log_made_before(mcp_client):
    bid, ids = shelf("Rmnumbat Tool", (1,))
    rid = ids[1]
    r = mcp_call(mcp_client, "log_made_before", {"recipe_id": rid, "when": "5_10_years", "rating": 8})
    out = r["result"]["structuredContent"]
    assert not r["result"].get("isError")
    assert out["when"] == "5–10 yrs ago" and out["book"] == "Rmnumbat Tool" and out["times_made"] == 1
    assert out["recipe"] in r["result"]["content"][0]["text"] and "5–10 yrs ago" in r["result"]["content"][0]["text"]
    con = A.connect()
    try:
        row = con.execute("SELECT bucket, rating, created_by FROM remembered WHERE recipe_id=?", (rid,)).fetchone()
        assert tuple(row) == ("5_10_years", 8, "mcp")   # rating 8 of 10 is 4 stars, stored as 8 half-stars
    finally:
        con.close()
    # the label stands in for the stored day, wherever MCP output shows a last date
    r = mcp_call(mcp_client, "search_recipes", {"query": "Rmnumbat"})
    rec = next(x for x in r["result"]["structuredContent"]["recipes"] if x["id"] == rid)
    assert rec["cooked_last"] == "5–10 yrs ago" and "cooked_last_label" not in rec
    day = RM.approx_day("5_10_years")
    assert day not in str(r["result"]) and "20" not in rec["cooked_last"]
    r = mcp_call(mcp_client, "get_book", {"book_id": bid})
    book = r["result"]["structuredContent"]
    assert book["cooked_last"] == "5–10 yrs ago" and day not in str(r["result"])
    assert next(x for x in book["recipes"] if x["id"] == rid)["cooked_last"] == "5–10 yrs ago"
    r = mcp_call(mcp_client, "search_books", {"query": "Rmnumbat"})
    assert day not in str(r["result"]) and "cooked_last_label" not in str(r["result"])


def test_mcp_log_made_before_by_uid_unknown_and_junk(mcp_client):
    _bid, ids = shelf("Rmbilby Tool", (1,))
    con = A.connect()
    uid = con.execute("SELECT uid FROM recipes WHERE id=?", (ids[1],)).fetchone()[0]
    con.close()
    out = mcp_call(mcp_client, "log_made_before", {"recipe_uid": uid, "when": "unknown"})["result"]["structuredContent"]
    assert out["when"] == "date unknown" and out["times_made"] == 1
    out = mcp_call(mcp_client, "log_made_before", {"recipe_uid": uid, "when": "past_year"})["result"]["structuredContent"]
    assert out["when"] == "in the past year" and out["times_made"] == 2
    for args, text in (({"recipe_id": ids[1], "when": "last_week"}, "must be one of"),
                       ({"recipe_id": ids[1], "when": "past_year", "rating": 11}, "rating must be 1 to 10"),
                       ({"recipe_id": ids[1], "when": "past_year", "rating": 0}, "rating must be 1 to 10"),
                       ({"recipe_id": 999999999, "when": "past_year"}, "No such recipe"),
                       ({"recipe_uid": "0" * 32, "when": "past_year"}, "No such recipe"),
                       ({"when": "past_year"}, "recipe_id or recipe_uid")):
        r = mcp_call(mcp_client, "log_made_before", args)["result"]
        assert r["isError"] is True and text in r["content"][0]["text"], (args, r)
    con = A.connect()
    try:
        assert con.execute("SELECT COUNT(*) FROM remembered WHERE recipe_id=?", (ids[1],)).fetchone()[0] == 2
    finally:
        con.close()


def test_mcp_dated_cooking_keeps_its_date(mcp_client, dl):
    _bid, ids = shelf("Rmpademelon Tool", (1,))
    dl(20, "Rmpademelon Tool", 1, 8)
    rec = next(x for x in mcp_call(mcp_client, "search_recipes", {"query": "Rmpademelon"})
               ["result"]["structuredContent"]["recipes"] if x["id"] == ids[1])
    assert rec["cooked_last"] == ago(20) and "cooked_last_label" not in rec


def test_mcp_suggest_and_stats_show_ranges(mcp_client, dl):
    bid, ids = shelf("Rmquoll Tool", (1,))
    lapsed_bid, lapsed_ids = shelf("Rmbandicoot Tool", (1,))
    fav_bid, fav_ids = shelf("Rmechidna Tool", (1,), cuisine="Rmechidnacuisine")
    dl(20, "Rmquoll Tool", 1)
    remember(ids[1], "past_year", 9)
    remember(lapsed_ids[1], "1_2_years")
    remember(fav_ids[1], "2_5_years", 9)        # rated 8+, last made long ago, and only ever remembered
    fav_day = RM.approx_day("2_5_years")
    r = mcp_call(mcp_client, "suggest_recipes", {"mode": "favorites", "cuisine": "Rmechidnacuisine", "count": 20})
    got = r["result"]["structuredContent"]["recipes"]
    assert [x["id"] for x in got] == [fav_ids[1]]                     # in the result, so the checks below mean something
    assert got[0]["cooked_last"] == "2–5 yrs ago" and "cooked_last_label" not in got[0]
    assert fav_day not in str(r["result"])
    stats = mcp_call(mcp_client, "cooking_stats", {})["result"]["structuredContent"]
    text = str(stats)
    lapsed_day = RM.approx_day("1_2_years")
    assert "last_label" not in text and "last_dated" not in text and lapsed_day not in text
    top = {x["id"]: x for x in stats["top_books"]}
    assert top[bid]["last"] == ago(20)                       # a dated cooking is still a date
    assert top[lapsed_bid]["last"] == "1–2 yrs ago"
    lapsed = {x["id"]: x for x in stats["shelf_check"]["lapsed"]}
    assert lapsed[lapsed_bid]["last"] == "1–2 yrs ago"
    unrated = {x["id"]: x for x in stats["shelf_check"]["unrated_most_cooked"]}
    assert unrated[lapsed_bid]["last"] == "1–2 yrs ago" and unrated[bid]["last"] == ago(20)
