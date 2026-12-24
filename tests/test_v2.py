"""v2 features: Dinner Log link, photo import, suggestions, stats, shelf, MCP."""
import io, json, os, sys, tempfile, time, urllib.error
from datetime import date, timedelta
from pathlib import Path
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("CF_TEAM_DOMAIN", "team.example.com")
os.environ.setdefault("CF_AUD", "aud123")
import app as A  # noqa: E402
import mcp as MC  # noqa: E402
import wishlist as WL  # noqa: E402
import scan as SC  # noqa: E402
import cook as CK  # noqa: E402
import dinnerlog as DL  # noqa: E402
from dl_history import History  # noqa: E402

CF = {"Cf-Ray": "abc", "Cf-Connecting-Ip": "203.0.113.9"}


@pytest.fixture()
def c():
    return A.app.test_client()


@pytest.fixture()
def dl(monkeypatch):
    h = History(monkeypatch)

    def add(day, name, stype="cookbook", title="", detail="", rating=None):
        return h.add(day, name, stype, title, detail, rating)
    return add


def recipe_id(c, book_title, name):
    b = next(x for x in c.get("/admin/api/books?q=" + book_title).json["books"] if x["title"] == book_title)
    book = c.get(f"/admin/api/books/{b['id']}").json
    return b["id"], next(r for r in book["recipes"] if r["name"] == name)


# ------------------------------------------------------------ Dinner Log
def test_dinnerlog_matching(c, dl):
    today = date.today().isoformat()
    m1 = dl(today, "Zuni roast chicken", title="Zuni Cafe Cookbook", detail="p. 342", rating=9)       # page match
    dl(today, "Roast chicken again", title="the zuni cafe cookbook", detail="342", rating=7)        # case/article
    dl(today, "Fennel pork chops", title="Dining In", detail="", rating=8)                           # name match
    dl(today, "Something", title="Dining In", detail="999")                                         # book only
    dl(today, "Mystery", title="Grandma's binder", detail="12")                                     # no book
    dl(today, "Takeout", stype="restaurant", title="Zuni Cafe")                                     # ignored
    st = c.get("/admin/api/dinnerlog").json
    assert st["available"] and st["meals"] == 5
    assert st["recipe_matched"] == 3 and st["book_only"] == 1
    assert st["unmatched_titles"][0]["title"] == "Grandma's binder"

    bid, r = recipe_id(c, "The Zuni Cafe Cookbook", "Zuni Roast Chicken with Bread Salad")
    assert r["cooked_count"] == 2 and r["cooked_avg"] == 8.0 and r["cooked_last"] == today
    _, pork = recipe_id(c, "Dining In", "Fennel-Rubbed Pork Chops")
    assert pork["cooked_count"] == 1
    # public view: how many times, never when or how it was rated (PUBLIC_RECIPE_COOKED)
    pub = c.get(f"/api/books/{bid}").json
    chicken = next(x for x in pub["recipes"] if x["id"] == r["id"])
    assert chicken["cooked_count"] == 2
    assert all(not ({"cooked_avg", "cooked_last", "recipe_id"} & set(x)) for x in pub["recipes"])

    # alias an unknown title to a book, then manually link + create a recipe
    binder = c.post("/admin/api/books", json={"title": "Family Recipes"}).json["id"]
    c.post("/admin/api/dinnerlog/alias", json={"title": "Grandma's binder", "book_id": binder})
    dinners = c.get(f"/admin/api/books/{binder}/dinners").json["dinners"]
    assert len(dinners) == 1 and dinners[0]["how"] == "book"
    r = c.post("/admin/api/dinnerlog/link", json={"meal_id": dinners[0]["meal_id"],
                                                    "create": {"book_id": binder, "name": "Mystery stew", "page": "12"}}).json
    assert r["recipe_id"]
    d2 = c.get(f"/admin/api/books/{binder}/dinners").json["dinners"][0]
    assert d2["how"] == "manual" and d2["recipe_name"] == "Mystery stew"

    # manual override beats auto, and survives new Dinner Log writes
    _, other = recipe_id(c, "The Zuni Cafe Cookbook", "Zuni Caesar Salad")
    c.post("/admin/api/dinnerlog/link", json={"meal_id": m1, "recipe_id": other["id"]})
    dl(today, "New dinner", title="Dining In", detail="83")  # a new history -> rebuild
    _, caesar = recipe_id(c, "The Zuni Cafe Cookbook", "Zuni Caesar Salad")
    assert caesar["cooked_count"] == 1


def test_dinnerlog_missing_is_harmless(c, monkeypatch):
    monkeypatch.setattr(DL, "DINNERLOG_API_URL", "")
    assert c.get("/admin/api/dinnerlog").json["available"] is False
    assert c.get("/admin/api/books/1").status_code == 200


def test_match_recipe_unit():
    recs = [(1, "roast, with bread salad", "Chicken", 342, "342–344"), (2, "Braised fennel", None, 255, "255"),
            (3, "Rosemary-Roasted Potatoes", None, 235, "235"), (4, "Salt Roasties", None, 237, "237")]
    assert DL.match_recipe(recs, "343", "chicken") == 1          # inside a page range
    assert DL.match_recipe(recs, "p255", "anything") == 2        # single recipe on page
    assert DL.match_recipe(recs, "", "rosemary roasted potatoes") == 3
    assert DL.match_recipe(recs, "", "pizza") is None


# ------------------------------------------------------------ suggestions / stats / shelf
def test_suggest_modes(c, dl):
    old = (date.today() - timedelta(days=200)).isoformat()
    dl(old, "Leeks", title="Downtime", detail="80", rating=9)
    for mode in CK.SUGGEST_MODES:
        r = c.get(f"/admin/api/suggest?mode={mode}&n=4").json
        assert r["mode"] == mode and len(r["recipes"]) <= 4
    want = c.get("/admin/api/suggest?mode=want&n=20").json
    assert all(x["want_to_try"] == 1 and not x.get("cooked_count") for x in want["recipes"])
    books = [x["book_id"] for x in want["recipes"]]
    assert len(set(books[:4])) == min(4, len(set(books)))  # spread across books first
    fav = c.get("/admin/api/suggest?mode=favorites&n=20").json["recipes"]
    assert any(x["name"].startswith("Leeks") for x in fav)
    assert c.get("/admin/api/suggest?mode=bogus").status_code == 400
    assert c.get("/admin/api/suggest", headers=CF).status_code == 401


def test_stats_and_shelf(c, dl):
    dl(date.today().isoformat(), "Pork", title="Dining In", detail="213", rating=8)
    s = c.get("/admin/api/stats").json
    assert s["books"] >= 153 and s["dinners_from_books"] >= 1 and s["top_books"]
    assert any(b["title"] == "Dining In" for b in s["top_books"])
    bid = s["top_books"][0]["id"]
    out = c.post(f"/admin/api/books/{bid}/shelf", json={"out": True}).json
    assert out["status"] == "out" and out["out_since"]
    assert any(b["id"] == bid for b in c.get("/admin/api/stats").json["off_shelf"])
    assert [b["id"] for b in c.get("/admin/api/books?status=out").json["books"]] == [bid]
    back = c.post(f"/admin/api/books/{bid}/shelf", json={"out": False}).json
    assert back["status"] == "owned" and back["out_since"] is None
    assert "status" not in c.get(f"/api/books/{bid}").json


def test_collection_stats(c):
    before = c.get("/admin/api/stats").json
    pepin = next(a for a in before["by_author"] if a["name"] == "Jacques Pépin")
    assert pepin["books"] >= 7 and before["by_author"][0]["books"] >= pepin["books"]  # most books first
    ten = next(p for p in before["by_publisher"] if p["name"] == "Ten Speed Press")
    new = [c.post("/admin/api/books", json=b).json["id"] for b in (
        {"title": "Stats A", "authors": ["Jacques Pépin"], "publisher": "ten speed press", "year": 1994,
         "format": "Hardcover", "rating": 4.5, "tags": ["Stats tag"]},
        {"title": "Stats B", "publisher": "Ten Speed Press", "year": 2003, "format": "hardcover", "rating": 4.5},
        {"title": "Stats C", "publisher": "Ten Speed Press", "status": "wanted", "rating": 1},  # not owned: ignored
    )]
    s = c.get("/admin/api/stats").json
    assert next(a for a in s["by_author"] if a["name"] == "Jacques Pépin")["books"] == 8
    # spellings that differ only by case are one publisher, under the most common spelling
    assert [p["books"] for p in s["by_publisher"] if p["name"].lower() == "ten speed press"] == [ten["books"] + 2]
    assert {"name": "1990s", "books": 1} in s["by_decade"] and {"name": "2000s", "books": 1} in s["by_decade"]
    assert [f for f in s["by_format"] if f["name"].lower() == "hardcover"][0]["books"] >= 2
    assert {"stars": 4.5, "books": 2} in s["ratings"] and all(r["stars"] != 1 for r in s["ratings"])
    assert {"name": "Stats tag", "books": 1} in s["by_tag"]
    assert s["missing"]["year"] == before["missing"]["year"]
    # the publisher filter the bars link to matches every spelling
    titles = {b["title"] for b in c.get("/api/books?publisher=TEN SPEED PRESS").json["books"]}
    assert {"Stats A", "Stats B"} <= titles and len(titles) == ten["books"] + 2  # Stats C is wanted: never public
    for bid in new:
        c.delete(f"/admin/api/books/{bid}")


# ------------------------------------------------------------ photo import
def jpeg():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (3000, 4000), "white").save(b, "JPEG")
    return b.getvalue()


def photo_job(c, bid, timeout=10):
    """Uploads a photo and waits for its job, as the browser does."""
    r = c.post(f"/admin/api/books/{bid}/index/photo", data={"file": (io.BytesIO(jpeg()), "p.jpg")},
               content_type="multipart/form-data")
    if r.status_code != 202:
        return r.status_code, r.json
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = c.get(f"/admin/api/index/photo/{r.json['job']}").json
        if j["status"] != "running":
            return 202, j
        time.sleep(0.05)
    raise AssertionError("photo job never finished")


def test_photo_import(c, monkeypatch):
    bid = c.post("/admin/api/books", json={"title": "Photo Book"}).json["id"]
    monkeypatch.setattr(SC, "ANTHROPIC_API_KEY", "")
    assert photo_job(c, bid)[0] == 503
    monkeypatch.setattr(SC, "ANTHROPIC_API_KEY", "sk-test")
    seen = {}

    def fake(img, media_type="image/jpeg"):
        from PIL import Image
        seen["size"] = Image.open(io.BytesIO(img)).size
        return ("Chicken | roast, with bread salad | 342 - 44\n"
                " | Braised Fennel | 255\n"
                "| Braised Fennel | 255\n"
                "Ají amarillo | Causa limeña | 51 ,88\n"
                " | See also Potatoes | \n"), "end_turn"
    monkeypatch.setattr(SC, "call_claude", fake)
    _, j = photo_job(c, bid)
    rows = j["rows"]
    assert max(seen["size"]) == 2576 and j["warning"] is None
    assert rows[0] == {"heading": "Chicken", "name": "roast, with bread salad", "page": "342–44", "duplicate": False}
    assert rows[1] == {"heading": None, "name": "Braised Fennel", "page": "255", "duplicate": False}
    assert rows[2]["duplicate"] is True   # repeated within the same photo
    assert rows[3]["page"] == "51, 88" and len(rows) == 4

    # an answer cut off at the output limit keeps every complete line, and says so
    monkeypatch.setattr(SC, "call_claude", lambda *a, **k: ("Anticuchos | de corazón | 101\nCeviche | clásico | 4", "max_tokens"))
    _, j = photo_job(c, bid)
    assert [r["name"] for r in j["rows"]] == ["de corazón"] and "cut off after 1 entries" in j["warning"]

    monkeypatch.setattr(SC, "call_claude", lambda *a, **k: ("sorry, can't read that", "end_turn"))
    _, j = photo_job(c, bid)
    assert j["status"] == "error" and "no entries" in j["error"]

    def boom(*a, **k):
        raise RuntimeError("Claude API error 529: overloaded")
    monkeypatch.setattr(SC, "call_claude", boom)
    _, j = photo_job(c, bid)
    assert j["status"] == "error" and "529" in j["error"]
    assert c.get("/admin/api/index/photo/nope").status_code == 404


def test_photo_rows_formats():
    # the JSON the earlier prompt asked for still reads
    rows = SC.parse_claude_rows('```json\n{"entries": [{"heading": null, "name": "Lomo saltado", "page": "212"}]}\n```')
    assert rows == [{"heading": None, "name": "Lomo saltado", "page": "212"}]
    # a markdown table, with its header and divider lines
    rows = SC.parse_claude_rows("| heading | name | page |\n|---|---|---|\n| Potatoes | Papa a la huancaína | 66 |\n")
    assert rows == [{"heading": "Potatoes", "name": "Papa a la huancaína", "page": "66"}]


def test_photo_job_left_running(c):
    """A job whose worker died (a restart mid-read) reports an error instead of waiting forever."""
    con = A.connect()
    con.execute("INSERT INTO photo_jobs (id, book_id, status, created) VALUES ('stale', 1, 'running', ?)",
                (time.time() - SC.PHOTO_JOB_LIMIT - 5,))
    con.commit()
    con.close()
    j = c.get("/admin/api/index/photo/stale").json
    assert j["status"] == "error" and "Try it again" in j["error"]


def test_effort_falls_back(monkeypatch):
    """A model that doesn't take an effort setting gets the request again without one."""
    sent = []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    def urlopen(req, timeout):
        body = json.loads(req.data)
        sent.append(body.get("output_config"))
        if "output_config" in body:
            raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(b'{"error": "output_config.effort: not supported"}'))
        return Resp(json.dumps({"content": [{"type": "text", "text": "A | b | 1"}], "stop_reason": "end_turn"}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert SC.call_claude(b"jpeg") == ("A | b | 1", "end_turn")
    assert sent == [{"effort": "low"}, None]


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


def test_messages_api_returns_json_and_sends_key(monkeypatch):
    seen = {}

    def urlopen(req, timeout):
        seen["req"], seen["timeout"] = req, timeout
        return _Resp(b'{"content": []}')
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert SC.messages_api({"model": "m"}, "k", 12.5) == {"content": []}
    assert seen["req"].get_header("X-api-key") == "k"
    assert seen["req"].full_url.endswith("/v1/messages")
    assert json.loads(seen["req"].data) == {"model": "m"}
    assert seen["timeout"] == 12.5


def test_messages_api_http_error(monkeypatch):
    def urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 529, "x", {}, io.BytesIO(b"overloaded"))
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    with pytest.raises(SC.ClaudeAPIError) as ei:
        SC.messages_api({}, "k", 5)
    assert ei.value.status == 529 and "overloaded" in ei.value.detail


def test_messages_api_timeout_propagates(monkeypatch):
    def urlopen(req, timeout):
        raise TimeoutError("slow")
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    with pytest.raises(TimeoutError):
        SC.messages_api({}, "k", 5)


def test_call_claude_effort_fallback_and_error_text(monkeypatch):
    calls = []

    def urlopen(req, timeout):
        body = json.loads(req.data)
        calls.append(body)
        if "output_config" in body:
            raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(b'{"error": "output_config not supported"}'))
        return _Resp(json.dumps({"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert SC.call_claude(b"jpeg") == ("ok", "end_turn")
    assert len(calls) == 2 and "output_config" not in calls[1]

    def boom(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 500, "x", {}, io.BytesIO(b"kaput"))
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    with pytest.raises(RuntimeError) as ei:
        SC.call_claude(b"jpeg")
    assert str(ei.value) == "Claude API error 500: kaput"


# ------------------------------------------------------------ MCP
def rpc(c, method, params=None, url="/mcp", headers=None, mid=1):
    body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if mid is not None:
        body["id"] = mid
    return c.post(url, json=body, headers=headers or {})


def test_mcp_public(c):
    init = rpc(c, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                 "clientInfo": {"name": "t", "version": "1"}}).json["result"]
    assert init["protocolVersion"] == "2025-03-26" and "tools" in init["capabilities"]
    assert rpc(c, "notifications/initialized", mid=None).status_code == 202
    names = {t["name"] for t in rpc(c, "tools/list").json["result"]["tools"]}
    assert names == {"search_recipes", "search_books", "get_book", "get_recipe", "list_categories"}
    res = rpc(c, "tools/call", {"name": "search_recipes", "arguments": {"query": "chicken"}}).json["result"]
    data = json.loads(res["content"][0]["text"])
    assert data["count"] > 0 and all("rating" not in r and "notes" not in r for r in data["recipes"])
    assert rpc(c, "tools/call", {"name": "suggest_recipes", "arguments": {}}).json["error"]["code"] == -32602
    err = rpc(c, "tools/call", {"name": "get_book", "arguments": {}}).json["result"]
    assert err["isError"]
    book = json.loads(rpc(c, "tools/call", {"name": "get_book", "arguments": {"title": "zuni cafe"}}).json
                      ["result"]["content"][0]["text"])
    assert book["title"] == "The Zuni Cafe Cookbook" and len(book["recipes"]) >= 20
    assert c.get("/mcp").status_code == 405
    batch = c.post("/mcp", json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                 {"jsonrpc": "2.0", "method": "notifications/initialized"}]).json
    assert batch == [{"jsonrpc": "2.0", "id": 1, "result": {}}]


def test_mcp_private(c, monkeypatch):
    monkeypatch.setattr(MC, "MCP_TOKEN", "s3cret-token")
    monkeypatch.setattr(MC, "MCP_WRITE", True)
    names = {t["name"] for t in rpc(c, "tools/list", url="/mcp/s3cret-token").json["result"]["tools"]}
    assert {"suggest_recipes", "cooking_stats"} <= names and not names & set(MC.WRITE_TOOLS)  # path: read-only
    hdr = {"Authorization": "Bearer s3cret-token"}
    assert {t["name"] for t in rpc(c, "tools/list", headers=hdr).json["result"]["tools"]} == names | set(MC.WRITE_TOOLS)
    assert rpc(c, "tools/list", url="/mcp/wrong").status_code == 404
    res = json.loads(rpc(c, "tools/call", {"name": "suggest_recipes", "arguments": {"mode": "want", "count": 3}},
                         headers=hdr).json["result"]["content"][0]["text"])
    assert len(res["recipes"]) == 3
    rid = res["recipes"][0]["id"]
    rpc(c, "tools/call", {"name": "set_want_to_try", "arguments": {"recipe_id": rid, "want": False}}, headers=hdr)
    assert all(r["id"] != rid for r in c.get("/admin/api/recipes?want=1&limit=500").json["recipes"])
    monkeypatch.setattr(MC, "MCP_PUBLIC", False)
    assert rpc(c, "tools/list").status_code == 401
    assert rpc(c, "tools/list", headers=hdr).status_code == 200


def test_mcp_update_book(c, monkeypatch):
    monkeypatch.setattr(MC, "MCP_TOKEN", "s3cret-token")
    monkeypatch.setattr(MC, "MCP_WRITE", True)
    hdr = {"Authorization": "Bearer s3cret-token"}
    a = c.post("/admin/api/books", json={"title": "Fix Me Pozole", "cuisine": "Mexican", "tags": ["Caucasus"]}).json
    b = c.post("/admin/api/books", json={"title": "Fix Me Too", "tags": ["Caucasus", "Soup"]}).json
    call = lambda args, h=hdr: rpc(c, "tools/call", {"name": "update_book", "arguments": args}, headers=h).json
    tools = {t["name"]: t for t in rpc(c, "tools/list", headers=hdr).json["result"]["tools"]}
    assert tools["update_book"]["annotations"]["readOnlyHint"] is False
    # public callers can't see or use it
    assert "update_book" not in {t["name"] for t in rpc(c, "tools/list").json["result"]["tools"]}
    assert call({"book_id": b["id"], "cuisine": "Mexican"}, h={})["error"]["code"] == -32602

    res = call({"book_id": b["id"], "cuisine": "mexican", "add_tags": ["Single Subject"], "remove_tags": ["caucasus"]})
    out = res["result"]["structuredContent"]
    assert out["before"] == {"cuisine": None, "tags": ["Caucasus", "Soup"]}
    assert out["after"] == {"cuisine": "Mexican", "tags": ["Single Subject", "Soup"]}  # joins the existing spelling
    found = {x["title"] for x in c.get("/api/books?cuisine=Mexican").json["books"]}
    assert "Fix Me Too" in found
    assert c.get("/api/books?q=single subject").json["books"]  # search sees the new tag

    # the last book's tag goes away with it; an empty cuisine clears it
    call({"book_id": a["id"], "cuisine": "", "remove_tags": ["Caucasus"]})
    con = A.connect()
    assert con.execute("SELECT cuisine FROM books WHERE id=?", (a["id"],)).fetchone()[0] is None
    if not con.execute("SELECT 1 FROM book_tags bt JOIN tags t ON t.id=bt.tag_id WHERE t.name='Caucasus'").fetchone():
        assert not con.execute("SELECT 1 FROM tags WHERE name='Caucasus'").fetchone()
    con.close()
    assert call({"book_id": 999999})["result"]["isError"]
    for x in (a, b):
        c.delete(f"/admin/api/books/{x['id']}")


def test_match_book_prefers_word_overlap():
    books = [(1, DL.norm_title("Simple"), DL.tokens("Simple")),
             (2, DL.norm_title("Ottolenghi Simple"), DL.tokens("Ottolenghi Simple")),
             (3, DL.norm_title("The Zuni Cafe Cookbook"), DL.tokens("The Zuni Cafe Cookbook"))]
    assert DL.match_book("Simple (Ottolenghi)", books, {}) == 2
    assert DL.match_book("Simple", books, {}) == 1
    assert DL.match_book("Zuni", books, {}) == 3
    assert DL.match_book("zuni cafe", books, {}) == 3
    assert DL.match_book("Grandma's binder", books, {}) is None


# ------------------------------------------------------------ wish list (against the real app)
WISHLIST_SRC = Path(os.environ.get("WISHLIST_SRC", "/nonexistent/wishlist/app.py"))


@pytest.mark.skipif(not WISHLIST_SRC.exists(), reason="wish list source not available")
def test_wishlist_integration(c, monkeypatch, tmp_path):
    import importlib.util
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SEED_PEOPLE", "Alice,Bob")
    spec = importlib.util.spec_from_file_location("wishlist_app", WISHLIST_SRC)
    wl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wl)
    wc = wl.app.test_client()

    def via_test_client(method, path, body=None):  # same contract as the HTTP call, over loopback
        r = wc.open(path, method=method, json=body, environ_base={"REMOTE_ADDR": "127.0.0.1"},
                    headers={"X-Wishlist": "1"})
        if r.status_code >= 400:
            raise RuntimeError((r.get_json() or {}).get("error") or f"wish list answered {r.status_code}")
        return r.get_json()
    monkeypatch.setattr(WL, "wishlist_call", via_test_client)

    people = c.get("/admin/api/wishlist/people").json["people"]
    assert [p["name"] for p in people] == ["Alice", "Bob"]
    bid = c.post("/admin/api/books", json={"title": "Nopalito", "authors": ["Gonzalo Guzmán"],
                                           "isbn": "9780131103627", "status": "wanted"}).json["id"]
    r = c.post(f"/admin/api/books/{bid}/wishlist", json={"person_id": people[1]["id"], "price": "32.50"})
    assert r.status_code == 200 and r.json["person"] == "Bob"
    items = via_test_client("GET", f"/api/people/{people[1]['id']}/items")["items"]
    assert items[0]["name"] == "Nopalito by Gonzalo Guzmán" and items[0]["price"] == 32.5
    assert "9780131103627" in items[0]["url"] and "ISBN 9780131103627" in items[0]["notes"]
    assert c.get(f"/admin/api/books/{bid}").json["wishes"][0]["person_name"] == "Bob"
    assert c.post(f"/admin/api/books/{bid}/wishlist", json={"person_id": 999}).status_code == 400
    monkeypatch.setattr(WL, "wishlist_call", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert c.get("/admin/api/wishlist/people").status_code == 502


def test_books_not_indexed_yet(c):
    empty = c.post("/admin/api/books", json={"title": "Unindexed test book"}).json["id"]
    gone = c.post("/admin/api/books", json={"title": "Unindexed but gone", "status": "gone"}).json["id"]
    some = c.post("/admin/api/books", json={"title": "Indexed test book"}).json["id"]
    c.post(f"/admin/api/books/{some}/recipes", json={"name": "Only recipe", "page": "1"})
    listed = {b["id"] for b in c.get("/admin/api/books?unindexed=1").json["books"]}
    assert empty in listed and gone not in listed and some not in listed
    assert all(b["recipe_count"] == 0 for b in c.get("/admin/api/books?unindexed=1").json["books"])
    call = lambda args: A.app.test_client().post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "search_books", "arguments": args}}).json["result"]["structuredContent"]["books"]
    none = {b["id"] for b in call({"indexed": False, "limit": 200})}
    assert empty in none and some not in none and all(b["recipe_count"] == 0 for b in call({"indexed": False, "limit": 200}))
    assert none == {b["id"] for b in call({"indexed": "false", "limit": 200})}
    with_recipes = {b["id"] for b in call({"indexed": True, "limit": 200})}
    assert some in with_recipes and empty not in with_recipes
    for bid in (empty, gone, some):
        c.delete(f"/admin/api/books/{bid}")


def test_second_cuisine_by_tag(c):
    """A tag with a cuisine's name files the book under that cuisine too; stats still count its own cuisine."""
    main = c.post("/admin/api/books", json={"title": "Zz Portuguese Main", "cuisine": "Portuguese"}).json
    second = c.post("/admin/api/books", json={"title": "Zz Provincetown", "cuisine": "American",
                                               "tags": ["portuguese", "New England"]}).json
    c.post(f"/admin/api/books/{second['id']}/recipes", json={"name": "Zz kale soup", "page": "40"})
    titles = lambda url: {b["title"] for b in c.get(url).json["books"]}
    assert {"Zz Portuguese Main", "Zz Provincetown"} <= titles("/api/books?cuisine=Portuguese")
    assert "Zz Provincetown" in titles("/api/books?cuisine=American")
    assert "Zz Provincetown" not in titles("/api/books?cuisine=French")
    port = next(x for x in c.get("/api/facets").json["cuisines"] if x["name"] == "Portuguese")
    assert port["n"] == len(titles("/api/books?cuisine=Portuguese&limit=500"))
    assert [x["name"] for x in c.get("/api/recipes?q=zz kale&cuisine=Portuguese").json["recipes"]] == ["Zz kale soup"]
    res = rpc(c, "tools/call", {"name": "search_books", "arguments": {"cuisine": "Portuguese"}}).json["result"]
    assert "Zz Provincetown" in {b["title"] for b in res["structuredContent"]["books"]}
    for x in (main, second):
        c.delete(f"/admin/api/books/{x['id']}")


def test_mcp_search_books_fields(c):
    call = lambda args: rpc(c, "tools/call", {"name": "search_books", "arguments": args}).json["result"]["structuredContent"]
    full = call({"limit": 200})
    slim = call({"limit": 200, "fields": ["title", "cuisine"]})
    assert slim["count"] == full["count"] and len(json.dumps(slim)) < len(json.dumps(full)) / 2
    assert all(set(b) <= {"id", "title", "cuisine"} and "id" in b for b in slim["books"])
    assert all("rating" not in b for b in call({"fields": ["title", "rating"]})["books"])  # still public-only


def test_suggest_favorites_multi_cooked_and_parse_truncation(c, dl):
    old = (date.today() - timedelta(days=200)).isoformat()
    recent = (date.today() - timedelta(days=2)).isoformat()
    # Cooked twice: once 200 days ago (rated 9) and once 2 days ago (rated 9)
    dl(old, "Zuni Roast Chicken with Bread Salad", title="The Zuni Cafe Cookbook", detail="342", rating=9)
    dl(recent, "Zuni Roast Chicken with Bread Salad", title="The Zuni Cafe Cookbook", detail="342", rating=9)
    favs = c.get("/admin/api/suggest?mode=favorites&n=50").json["recipes"]
    assert all(r["name"] != "Zuni Roast Chicken with Bread Salad" for r in favs)

    # Truncation before first '|' on trailing line keeps the preceding complete line
    rows = SC.parse_claude_rows("Chicken | braised | 350\nPork", truncated=True)
    assert rows == [{"heading": "Chicken", "name": "braised", "page": "350"}]


def test_dinnerlog_resyncs_when_local_recipe_added(c, dl):
    today = date.today().isoformat()
    bid = c.post("/admin/api/books", json={"title": "Late Indexed Book"}).json["id"]
    dl(today, "Special Braised Short Ribs", title="Late Indexed Book", detail="42", rating=9)
    # Initial sync happens while book has no recipes
    assert c.get("/admin/api/dinnerlog").json["book_only"] >= 1
    # Adding the recipe on page 42 must change the catalog signature and match on the next read, without a pull
    rid = c.post(f"/admin/api/books/{bid}/recipes", json={"name": "Special Braised Short Ribs", "page": "42"}).json["id"]
    book = c.get(f"/admin/api/books/{bid}").json
    rec = next(r for r in book["recipes"] if r["id"] == rid)
    assert rec["cooked_count"] == 1
    c.delete(f"/admin/api/books/{bid}")


def test_mcp_bad_bearer_rejected_and_online_hidden_from_public(c, monkeypatch):
    monkeypatch.setattr(MC, "MCP_TOKEN", "s3cret-token")
    # Bad Bearer header on /mcp must return 401, not downgrade to public
    assert rpc(c, "tools/list", headers={"Authorization": "Bearer wrong-token"}).status_code == 401

    # Online source book with tags/cuisine must not leak into public facets or shadow public get_book
    c.post("/admin/api/online/commit", json={"items": [
        {"url": "https://cooking.nytimes.com/recipes/1017256-french-onion-soup", "title": "Test Dish"}
    ]})
    online_book = next(b for b in c.get("/admin/api/books?q=NYT").json["books"] if b["kind"] == "online")
    c.put(f"/admin/api/books/{online_book['id']}", json={"cuisine": "OnlineOnlyCuisine", "tags": ["OnlineOnlyTag"]})

    pub_facets = c.get("/api/facets").json
    assert all(x["name"] != "OnlineOnlyCuisine" for x in pub_facets["cuisines"])
    assert all(x["name"] != "OnlineOnlyTag" for x in pub_facets["tags"])

    pub_cats = rpc(c, "tools/call", {"name": "list_categories", "arguments": {}}).json["result"]["structuredContent"]
    assert all(x["name"] != "OnlineOnlyCuisine" for x in pub_cats["cuisines"])
    assert all(x["name"] != "OnlineOnlyTag" for x in pub_cats["tags"])

    # Punctuation-only and word queries in MCP search_books must both succeed
    res = rpc(c, "tools/call", {"name": "search_books", "arguments": {"query": "???"}}).json["result"]
    assert not res.get("isError")
    kw = rpc(c, "tools/call", {"name": "search_books", "arguments": {"query": "zuni"}}).json["result"]
    assert not kw.get("isError") and any("Zuni" in b["title"] for b in kw["structuredContent"]["books"])
    c.delete(f"/admin/api/books/{online_book['id']}")


def test_wishlist_endpoints_mocked(c, monkeypatch):
    calls = []
    def fake_wishlist(method, path, body=None):
        calls.append((method, path, body))
        if path == "/api/people":
            return [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}]
        if path == "/api/people/2/items" and method == "POST":
            return {"id": 55, "name": body["name"], "price": body.get("price")}
        raise RuntimeError("unexpected call")

    monkeypatch.setattr(WL, "wishlist_call", fake_wishlist)
    people = c.get("/admin/api/wishlist/people").json["people"]
    assert [p["name"] for p in people] == ["Alice", "Bob"]
    bid = c.post("/admin/api/books", json={"title": "Mocked Wish Book", "authors": ["Author A"],
                                           "isbn": "9780131103627", "status": "wanted"}).json["id"]
    r = c.post(f"/admin/api/books/{bid}/wishlist", json={"person_id": 2, "price": "25.00"})
    assert r.status_code == 200 and r.json["person"] == "Bob"
    assert c.get(f"/admin/api/books/{bid}").json["wishes"][0]["person_name"] == "Bob"
    c.delete(f"/admin/api/books/{bid}")


def test_ops_and_installer_hardening():
    health = (ROOT / "ops/app-health").read_text()
    assert '[ "$fails" -ge 2 ]' in health
    backup = (ROOT / "ops/app-backup").read_text()
    assert ".timeout 30000" in backup and 'rm -f "$out"' in backup
    setup = (ROOT / "installer/setup-head.sh").read_text()
    assert "add_setting \"$CONF\" ANTHROPIC_EFFORT" in setup
    assert '%s="%s"' in setup





# ------------------------------------------------------------ stats() consistency
def test_stats_months_count_only_cookbook_dinners(c, dl):
    """The per-month chart is 'Cookbook dinners': website and no-book dinners are left out."""
    today = date.today().isoformat()
    url = "https://cooking.nytimes.com/recipes/1234-chart-site-dish"
    c.post("/admin/api/online/commit", json={"items": [{"url": url, "title": "Chart Site Dish"}]})
    dl(today, "Chart cookbook dinner", title="Dining In", detail="", rating=7)  # counted
    dl(today, "Chart website dinner", stype="original", detail=url)              # saved website: not counted
    dl(today, "Home pasta", stype="original")                                    # no book at all: not counted
    s = c.get("/admin/api/stats").json
    expected = A.connect().execute(
        "SELECT count(*) FROM cooked c JOIN books b ON b.id=c.book_id WHERE b.kind IS NULL AND substr(c.day,1,7)=?",
        (today[:7],)).fetchone()[0]
    this_month = next((m["n"] for m in s["months"] if m["m"] == today[:7]), 0)
    assert expected >= 1 and this_month == expected


def test_stats_recipe_count_matches_owned_cookbooks(c):
    """The 'recipes indexed' tile counts only recipes in owned cookbooks, like its 'from N indexes' label."""
    owned = c.post("/admin/api/books", json={"title": "Recipe Count Owned", "authors": ["A"]}).json["id"]
    c.post(f"/admin/api/books/{owned}/recipes", json={"name": "Owned one"})
    c.post(f"/admin/api/books/{owned}/recipes", json={"name": "Owned two"})
    wanted = c.post("/admin/api/books", json={"title": "Recipe Count Wanted", "status": "wanted"}).json["id"]
    c.post(f"/admin/api/books/{wanted}/recipes", json={"name": "Wanted one"})
    c.post("/admin/api/online/commit", json={"items": [
        {"url": "https://cooking.nytimes.com/recipes/5678-count-site-dish", "title": "Count Site Dish"}]})
    s = c.get("/admin/api/stats").json
    expected = A.connect().execute(
        "SELECT count(*) FROM recipes r JOIN books b ON b.id=r.book_id "
        "WHERE b.status NOT IN ('gone','wanted') AND b.kind IS NULL").fetchone()[0]
    assert s["recipes"] == expected


def test_top_recipes_average_ignores_unrated_cooked_meals(c, dl):
    """A recipe's cooked average uses only the cooked ratings; the rating set on the recipe outranks it."""
    today = date.today().isoformat()
    book = c.post("/admin/api/books", json={"title": "Stats Cook Test", "authors": ["A"]}).json["id"]
    c.post(f"/admin/api/books/{book}/recipes", json={"name": "Stats Pie Fix", "page": "77"})
    dl(today, "Stats Pie Fix", title="Stats Cook Test", detail="77", rating=9)
    dl(today, "Stats Pie Fix again", title="Stats Cook Test", detail="77", rating=None)
    s = c.get("/admin/api/stats").json
    row = next(r for r in s["top_recipes"] if r["name"] == "Stats Pie Fix")
    assert row["avg"] == 9.0
    c.put(f"/admin/api/recipes/{row['id']}", json={"rating": 7.5})
    row = next(r for r in c.get("/admin/api/stats").json["top_recipes"] if r["name"] == "Stats Pie Fix")
    assert row["avg"] == 7.5


# ------------------------------------------------------------ photo index jobs and deleted books
import photos as P  # noqa: E402


def _tiny_jpeg():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(buf, "JPEG")
    return buf.getvalue()


def _start_photo_job(c, bid):
    return c.post(f"/admin/api/books/{bid}/index/photo",
                  data={"file": (io.BytesIO(_tiny_jpeg()), "page.jpg")}, content_type="multipart/form-data")


@pytest.fixture()
def photo_book(c, monkeypatch):
    monkeypatch.setattr(SC, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(SC, "run_photo_job", lambda *a, **k: None)  # never call Claude from tests
    con = A.connect()  # jobs left running by earlier tests would count against the cap
    con.execute("DELETE FROM photo_jobs")
    con.commit()
    con.close()
    return c.post("/admin/api/books", json={"title": "Photo Job Book", "authors": ["A"]}).json["id"]


def _insert_job(job_id, book_id, status, created):
    con = A.connect()
    con.execute("INSERT INTO photo_jobs (id, book_id, status, created) VALUES (?,?,?,?)",
                (job_id, book_id, status, created))
    con.commit()
    con.close()


def test_photo_jobs_are_capped_while_running(c, photo_book):
    now = time.time()
    for i in range(getattr(SC, "PHOTO_JOBS_MAX", 3)):
        _insert_job(f"busy-{i}", photo_book, "running", now)
    r = _start_photo_job(c, photo_book)
    assert r.status_code == 429 and r.headers.get("Retry-After")


def test_stale_running_jobs_do_not_block_new_ones(c, photo_book):
    old = time.time() - SC.PHOTO_JOB_LIMIT - 60
    for i in range(getattr(SC, "PHOTO_JOBS_MAX", 3)):
        _insert_job(f"dead-{i}", photo_book, "running", old)
    assert _start_photo_job(c, photo_book).status_code == 202


def test_timed_out_photo_job_is_saved_as_error(c, photo_book):
    _insert_job("timed-out", photo_book, "running", time.time() - SC.PHOTO_JOB_LIMIT - 30)
    assert c.get("/admin/api/index/photo/timed-out").json["status"] == "error"
    row = A.connect().execute("SELECT status, error FROM photo_jobs WHERE id='timed-out'").fetchone()
    assert row["status"] == "error" and row["error"]


def test_delete_book_removes_its_cover_and_dish_photos(c):
    bid = c.post("/admin/api/books", json={"title": "Doomed Book", "authors": ["A"]}).json["id"]
    keep = c.post("/admin/api/books", json={"title": "Kept Book", "authors": ["A"]}).json["id"]
    rid = c.post(f"/admin/api/books/{bid}/recipes", json={"name": "Doomed dish"}).json["id"]
    krid = c.post(f"/admin/api/books/{keep}/recipes", json={"name": "Kept dish"}).json["id"]
    cover = "doomed-cover-test.jpg"
    con = A.connect()
    con.execute("UPDATE books SET cover=? WHERE id=?", (cover, bid))
    con.executemany("INSERT INTO recipe_photos(recipe_id, file) VALUES (?,?)",
                    [(rid, "doomed-dish-test.jpg"), (krid, "kept-dish-test.jpg")])
    con.commit()
    con.close()
    P.PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    A.COVER_DIR.mkdir(parents=True, exist_ok=True)
    files = {A.COVER_DIR / cover: b"x", P.PHOTO_DIR / "doomed-dish-test.jpg": b"x",
             P.PHOTO_DIR / P.thumb_name("doomed-dish-test.jpg"): b"x", P.PHOTO_DIR / "kept-dish-test.jpg": b"x"}
    for path, data in files.items():
        path.write_bytes(data)
    assert c.delete(f"/admin/api/books/{bid}").status_code == 200
    gone = [p for p in files if p.name.startswith("doomed")]
    assert not any(p.exists() for p in gone)
    assert (P.PHOTO_DIR / "kept-dish-test.jpg").exists()  # another book's photo stays


# ------------------------------------------------------------ wish list availability
def test_wishlist_flag_is_off_when_nothing_answers(c, monkeypatch):
    """A configured URL with no wish list app behind it must not show the 'Add to a wish list' button."""
    monkeypatch.setattr(WL, "WISHLIST_URL", "http://127.0.0.1:1")  # port 1: nothing listens
    assert c.get("/admin/api/features").json["wishlist"] is False
    monkeypatch.setattr(WL, "WISHLIST_URL", "")
    assert c.get("/admin/api/features").json["wishlist"] is False


def test_wishlist_flag_is_on_when_app_answers(c, monkeypatch):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading

    class People(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps([{"id": 1, "name": "Bob"}]).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), People)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(WL, "WISHLIST_URL", f"http://127.0.0.1:{srv.server_port}")
        assert c.get("/admin/api/features").json["wishlist"] is True
    finally:
        srv.shutdown()
