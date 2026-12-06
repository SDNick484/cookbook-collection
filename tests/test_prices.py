"""The eBay price watch (prices.py, deploy/check-prices.sh): the token, the searches, the filter against recorded
answers (tests/fixtures/ebay), the pick, the stored listing, the check on save, the nightly run, the API, the MCP
and privacy. eBay is a fake urlopen serving the fixtures: no test reaches the network."""
import io
import json
import logging
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

import app as A
import prices
import wanted

FIX = Path(__file__).parent / "fixtures" / "ebay"
ANON = {"REMOTE_ADDR": "203.0.113.9"}  # not on the LAN and no Access token: not an editor
CLIENT_ID, SECRET, ZIP = "Test-App-ID-0001", "Test-Cert-Secret-0002", "10001"
SFAH = "9781476753836"


def fixture(name):
    return json.loads((FIX / name).read_text())


def items(name):
    return fixture(name)["body"].get("itemSummaries", [])


class Resp:
    def __init__(self, body):
        self._b = io.BytesIO(body)
        self.status = 200

    def read(self, n=-1):
        return self._b.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeEbay:
    """urlopen for eBay: answers `token`, `gtin` and `title` requests with the named fixtures and keeps every
    request. A fixture with a status of 400 or more is raised as an HTTPError, as urllib does."""

    def __init__(self, token="token-success.json", gtin="search-sfah-gtin.json", title="search-sfah-title.json"):
        self.answers = {"token": token, "gtin": gtin, "title": title}
        self.reqs = []

    def kind(self, req):
        if req.full_url == prices.EBAY_TOKEN_URL:
            return "token"
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query)
        return "gtin" if "gtin" in q else "title"

    def params(self, i):
        return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.reqs[i].full_url).query).items()}

    def searches(self):
        return [r for r in self.reqs if r.full_url != prices.EBAY_TOKEN_URL]

    def __call__(self, req, timeout=None):
        assert req.full_url.startswith("https://api.ebay.com/"), req.full_url
        self.reqs.append(req)
        d = fixture(self.answers[self.kind(req)])
        body = json.dumps(d["body"]).encode()
        if d["status"] >= 400:
            raise urllib.error.HTTPError(req.full_url, d["status"], "error", {}, io.BytesIO(body))
        return Resp(body)


@pytest.fixture()
def ebay(monkeypatch):
    """eBay set up (fake keys and ZIP), answering from the recorded Salt, Fat, Acid, Heat searches."""
    monkeypatch.setattr(prices, "EBAY_CLIENT_ID", CLIENT_ID)
    monkeypatch.setattr(prices, "EBAY_CLIENT_SECRET", SECRET)
    monkeypatch.setattr(prices, "EBAY_SHIP_ZIP", ZIP)
    prices._TOKEN.clear()
    fake = FakeEbay()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    yield fake
    prices._TOKEN.clear()


@pytest.fixture()
def c():
    return A.app.test_client()  # loopback with LAN_EDIT=1 (conftest): an editor


@pytest.fixture()
def books():
    """Make wanted books; every one is deleted afterwards (ISBNs are unique)."""
    made = []

    def make(title="Salt, Fat, Acid, Heat", authors=("Samin Nosrat",), **cols):
        con = A.connect()
        fields = {"title": title, "status": "wanted", "visibility": "public", "release_date": "2017-04",
                  "target_cents": 2500, **cols}
        bid = con.execute(f"INSERT INTO books({','.join(fields)}) VALUES ({','.join('?' * len(fields))})",
                          list(fields.values())).lastrowid
        A.set_people(con, bid, list(authors), [])
        A.reindex_book(con, bid)
        con.commit()
        con.close()
        made.append(bid)
        return bid

    yield make
    con = A.connect()
    for bid in made:
        con.execute("DELETE FROM books WHERE id=?", (bid,))
    con.commit()
    con.close()


def q(sql, *args):
    con = A.connect()
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def check(bid, **kw):
    con = A.connect()
    try:
        return prices.check_book(con, bid, **kw)
    finally:
        con.close()


def no_secrets(text):
    assert CLIENT_ID not in text and SECRET not in text and ZIP not in text and "REDACTED-TOKEN" not in text, text


# ---------------------------------------------------------------- token and HTTP
def test_token_is_fetched_once_and_cached(ebay):
    assert prices.ebay_token() == "REDACTED-TOKEN"
    assert prices.ebay_token() == "REDACTED-TOKEN"
    assert len(ebay.reqs) == 1
    req = ebay.reqs[0]
    assert req.get_method() == "POST" and req.headers["Authorization"].startswith("Basic ")
    assert b"scope=https%3A%2F%2Fapi.ebay.com%2Foauth%2Fapi_scope" in req.data


def test_token_failure_is_auth_and_names_no_secret(ebay):
    ebay.answers["token"] = "token-failure.json"
    with pytest.raises(prices.PriceError) as e:
        prices.ebay_token()
    assert e.value.reason == "auth" and e.value.message == "eBay refused the token request (HTTP 401)"
    no_secrets(str(e.value))


def test_not_configured(monkeypatch):
    monkeypatch.setattr(prices, "EBAY_CLIENT_SECRET", "")
    assert not prices.ebay_configured()
    with pytest.raises(prices.PriceError) as e:
        prices.ebay_token()
    assert e.value.reason == "not_configured"


@pytest.mark.parametrize("name, reason, msg", [
    ("error-429.json", "rate_limited", "eBay's search quota is used up for now (HTTP 429, errorId 2001)"),
    ("error-500.json", "unavailable", "eBay had a problem with the search request (HTTP 500, errorId 12000)"),
    ("search-bad-token.json", "auth", "eBay refused the search request (HTTP 401, errorId 1001)"),
])
def test_search_errors(ebay, name, reason, msg):
    ebay.answers["gtin"] = name
    prices._TOKEN.update(value="old", expires=9e12)
    with pytest.raises(prices.PriceError) as e:
        prices.ebay_search("old", gtin=SFAH)
    assert (e.value.reason, e.value.message) == (reason, msg)
    assert ("value" in prices._TOKEN) == (reason != "auth")  # a refused token is dropped, so the next check asks again


def test_network_failure_names_only_the_exception_class(ebay, monkeypatch):
    def down(req, timeout=None):
        raise urllib.error.URLError(f"cannot reach {ZIP} {SECRET}")
    monkeypatch.setattr(urllib.request, "urlopen", down)
    with pytest.raises(prices.PriceError) as e:
        prices.ebay_search("t", gtin=SFAH)
    assert e.value.message == "eBay didn't answer the search request (URLError)"


def test_search_request_shape(ebay):
    prices.ebay_search("tok", gtin=SFAH)
    prices.ebay_search("tok", q="Salt, Fat, Acid, Heat Nosrat", category_ids="267")
    g, t = ebay.params(0), ebay.params(1)
    assert g == {"gtin": SFAH, "filter": "buyingOptions:{FIXED_PRICE},itemLocationCountry:US", "sort": "price",
                 "limit": "100"}
    assert t["q"] == "Salt, Fat, Acid, Heat Nosrat" and t["category_ids"] == "267" and "gtin" not in t
    for req in ebay.reqs:
        h = {k.lower(): v for k, v in req.header_items()}
        assert h["x-ebay-c-marketplace-id"] == "EBAY_US" and h["authorization"] == "Bearer tok"
        assert h["x-ebay-c-enduserctx"] == "contextualLocation=country%3DUS%2Czip%3D10001"
    # the recorded requests were made the same way
    rec = fixture("search-sfah-title.json")["request"]["params"]
    assert {k: rec[k] for k in ("filter", "sort", "limit", "category_ids")} == {k: t[k] for k in ("filter", "sort", "limit", "category_ids")}


@pytest.mark.parametrize("zip_", ["", "1234", "123456", "10001-1234", "abcde"])
def test_no_zip_header_unless_five_digits(ebay, monkeypatch, zip_):
    monkeypatch.setattr(prices, "EBAY_SHIP_ZIP", zip_)
    prices.ebay_search("tok", gtin=SFAH)
    assert "X-ebay-c-enduserctx" not in ebay.reqs[0].headers


# ---------------------------------------------------------------- matching
def test_short_title_surname_and_query():
    assert prices.short_title("Salt, Fat, Acid, Heat: Mastering the Elements of Good Cooking") == "Salt, Fat, Acid, Heat"
    assert prices.short_title("Jerusalem - A Cookbook") == "Jerusalem"
    assert prices.short_title("Half-Baked Harvest") == "Half-Baked Harvest"
    assert prices.surname("Samin Nosrat") == "Nosrat"
    assert prices.surname("Nosrat, Samin") == "Nosrat"
    assert prices.surname("J. Kenji López-Alt") == "López-Alt"
    assert prices.surname("Thomas Keller Jr.") == "Keller"
    assert prices.surname("Ottolenghi") == "Ottolenghi"
    assert prices.Book("The Food Lab", None, ["J. Kenji López-Alt"]).query() == "The Food Lab Lopez-Alt"
    assert prices.Book("Salt, Fat, Acid, Heat", None, ["Samin Nosrat"]).query() == "Salt, Fat, Acid, Heat Nosrat"


SFAH_BOOK = prices.Book("Salt, Fat, Acid, Heat", "Mastering the Elements of Good Cooking", ["Samin Nosrat"])


def t(title, **kw):
    return {"title": title, "conditionId": "3000", **kw}


@pytest.mark.parametrize("title, ok", [
    ("Salt, Fat, Acid, Heat: Mastering the Elements of Good Cooking by Samin Nosrat", True),
    ("Salt Fat Acid Heat by Samin Nosrat (2017, Hardcover)", True),
    ("Samin Nosrat Salt, Fat, Acid, Heat Hardcover Illustrated Cookbook (2017)", True),
    ("NEW Salt Fat Acid Heat Nosrat", True),
    ("Salt Fat Acid Heat Elements of Good Cooking by Samin Nosrat Hardback", True),   # subtitle words after it
    ("Salt Fat Acid Heat Workbook by Samin Nosrat", False),                          # spec §4's own example
    ("Salt Fat Acid Heat Places to Travel Nosrat", False),                           # another word after it
    ("Salt Fat Acid Heat and Ottolenghi Simple Nosrat", False),                      # "and": a bundle
    ("Salt Fat Acid Heat Hardcover Cookbook", False),                                # no author
    ("Heat Salt, Fat, Acid by Samin Nosrat", False),                                 # not the title as a phrase
    ("Summary of Salt Fat Acid Heat by Samin Nosrat", False),
    ("Salt, Fat, Acid, Heat Postcards by Nosrat, Samin", False),
    ("Salt Fat Acid Heat Samin Nosrat Kindle Edition", False),
    ("Salt Fat Acid Heat Samin Nosrat Dust Jacket Only", False),
    ("Lot of 3 Cookbooks Salt Fat Acid Heat Nosrat", False),
    ("Salt Fat Acid Heat Samin Nosrat Audio CD", False),
    ("SIGNED Salt Fat Acid Heat Samin Nosrat Hardcover", True),                      # "signed" itself is fine
])
def test_title_filter(title, ok):
    assert prices.listing_matches(t(title), SFAH_BOOK, "title") is ok


def test_blocked_word_in_the_books_own_title_still_matches():
    b = prices.Book("The Wall Street Journal Cookbook", None, ["Jane Doe"])
    assert prices.listing_matches(t("The Wall Street Journal Cookbook by Jane Doe Hardcover"), b, "title")
    assert not prices.listing_matches(t("The Wall Street Journal Cookbook Doe Summary"), b, "title")


def test_isbn_results_skip_the_title_rules_but_not_the_junk_rules():
    assert prices.listing_matches(t("Mastering the Elements of Good Cooking hardcover"), SFAH_BOOK, "isbn")
    assert not prices.listing_matches(t("Salt Fat Acid Heat study guide"), SFAH_BOOK, "isbn")
    assert not prices.listing_matches(t("Salt Fat Acid Heat", conditionId="7000"), SFAH_BOOK, "isbn")
    assert not prices.listing_matches(t("Salt Fat Acid Heat", condition="For parts or not working", conditionId=None),
                                      SFAH_BOOK, "isbn")
    assert not prices.listing_matches(t("Salt Fat Acid Heat", itemGroupType="SELLER_DEFINED_VARIATIONS"), SFAH_BOOK, "isbn")


def test_recorded_title_search_drops_the_non_books():
    kept = [i["title"] for i in items("search-sfah-title.json") if prices.listing_matches(i, SFAH_BOOK, "title")]
    assert len(kept) >= 25  # most real copies survive the author rule (design §9)
    for word in ("Postcards", "Prints", "Notebook", "MAGAZINE", "Other printed item"):
        assert not any(word.lower() in k.lower() for k in kept), word
    assert not any(k.lower().startswith("heat salt") for k in kept)


def test_recorded_food_lab_search_keeps_nearly_everything_and_picks_the_cheapest():
    b = prices.Book("The Food Lab", "Better Home Cooking Through Science", ["J. Kenji López-Alt"])
    got = items("search-food-lab-title.json")
    kept = [i for i in got if prices.listing_matches(i, b, "title")]
    assert len(kept) == len(got)
    best = prices.best_offer([("title", got)], b)
    totals = [prices.listing_offer(i, "title")["total_cents"] for i in got]
    assert best["total_cents"] == min(totals) == 2480 and best["source"] == "title"


def test_pick_across_both_searches_prefers_isbn_on_a_tie():
    best = prices.best_offer([("isbn", items("search-sfah-gtin.json")), ("title", items("search-sfah-title.json"))],
                             SFAH_BOOK)
    # the same $23.99 free-shipping listing comes back from both searches: the ISBN one wins
    assert (best["total_cents"], best["source"], best["item_id"]) == (2399, "isbn", "v1|237221731492|0")
    assert best["ships_from"] == "ZIP 066**" and best["url"].startswith("https://www.ebay.com/itm/")


def test_edge_cases_leave_only_the_listing_with_a_usable_total():
    best = prices.best_offer([("title", items("search-sfah-edge-cases.json"))], SFAH_BOOK)
    assert best["item_id"] == "v1|900000000007|0" and best["item_cents"] == 900 and best["ships_from"] is None


def test_lowest_total_includes_shipping():
    cheap_item = t("Salt Fat Acid Heat Nosrat", itemId="a", price={"value": "5.00", "currency": "USD"},
                   shippingOptions=[{"shippingCost": {"value": "20.00", "currency": "USD"}}],
                   itemWebUrl="https://www.ebay.com/itm/a")
    cheap_total = t("Salt Fat Acid Heat Nosrat", itemId="b", price={"value": "15.00", "currency": "USD"},
                    shippingOptions=[{"shippingCost": {"value": "9.00", "currency": "USD"}},
                                     {"shippingCost": {"value": "3.95", "currency": "USD"}}],
                    itemWebUrl="https://www.ebay.com/itm/b")
    best = prices.best_offer([("title", [cheap_item, cheap_total])], SFAH_BOOK)
    assert (best["item_id"], best["shipping_cents"], best["total_cents"]) == ("b", 395, 1895)


# ---------------------------------------------------------------- check_book
def test_check_stores_the_cheapest_and_returns_the_offer(ebay, books):
    bid = books(isbn=SFAH, subtitle="Mastering the Elements of Good Cooking", target_cents=2500)
    offer = check(bid)
    assert offer["found"] and offer["total_price"] == 23.99 and offer["meets_target"] is True
    assert offer["match"] == "isbn" and offer["item_price"] == 23.99 and offer["shipping_price"] == 0
    assert offer["checked_at"].endswith("Z")
    assert [r for r in ebay.reqs if "gtin" in r.full_url] and len(ebay.searches()) == 2
    row = q("SELECT total_cents, source FROM want_offers WHERE book_id=?", bid)[0]
    assert tuple(row) == (2399, "isbn")


def test_isbn10_is_searched_as_isbn13(ebay, books):
    bid = books(isbn="1476753830")
    check(bid)
    assert ebay.params(1)["gtin"] == SFAH


def test_this_edition_only_skips_the_title_search(ebay, books):
    bid = books(isbn=SFAH, exact_edition=1, target_cents=2000)
    offer = check(bid)
    assert len(ebay.searches()) == 1 and "gtin=" in ebay.searches()[0].full_url
    assert offer["match"] == "isbn" and offer["meets_target"] is False


def test_no_isbn_searches_by_title_only(ebay, books):
    bid = books()
    offer = check(bid)
    assert len(ebay.searches()) == 1 and ebay.params(1)["q"] == "Salt, Fat, Acid, Heat Nosrat"
    assert offer["match"] == "title"


def test_nothing_found_keeps_a_row_of_nulls(ebay, books):
    ebay.answers["title"] = "search-no-results.json"
    bid = books(title="Zxqvbnm Kjhgfdsa", authors=("Nobody",))
    offer = check(bid)
    assert offer["found"] is False and offer["total_price"] is None and offer["meets_target"] is False
    assert q("SELECT item_id, checked_at IS NOT NULL FROM want_offers WHERE book_id=?", bid)[0][:] == (None, 1)


@pytest.mark.parametrize("cols", [{"release_date": "2999-01"}, {"target_cents": None}, {"status": "owned"}])
def test_unwatched_books_are_not_searched_and_lose_their_offer(ebay, books, cols):
    bid = books(isbn=SFAH)
    check(bid)
    n = len(ebay.reqs)
    con = A.connect()
    con.execute(f"UPDATE books SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?", [*cols.values(), bid])
    con.commit()
    con.close()
    assert check(bid) is None
    assert len(ebay.reqs) == n and q("SELECT 1 FROM want_offers WHERE book_id=?", bid) == []


def test_a_failed_check_leaves_the_stored_listing(ebay, books):
    bid = books(isbn=SFAH)
    check(bid)
    before = [tuple(r) for r in q("SELECT * FROM want_offers WHERE book_id=?", bid)]
    ebay.answers["title"] = "error-500.json"
    with pytest.raises(prices.PriceError):
        check(bid)
    assert [tuple(r) for r in q("SELECT * FROM want_offers WHERE book_id=?", bid)] == before


def test_deleting_a_book_deletes_its_offer(ebay, books):
    bid = books(isbn=SFAH)
    check(bid)
    con = A.connect()
    con.execute("DELETE FROM books WHERE id=?", (bid,))
    con.commit()
    con.close()
    assert q("SELECT 1 FROM want_offers WHERE book_id=?", bid) == []


# ---------------------------------------------------------------- the check on save
def test_saving_a_target_checks_that_book(ebay, books, c):
    bid = books(isbn=SFAH, target_cents=None)
    r = c.put(f"/admin/api/books/{bid}", json={"target_price": "25"})
    assert r.status_code == 200 and r.json["offer"]["total_price"] == 23.99
    assert len(ebay.searches()) == 2
    # an edit that changes nothing the search depends on does not ask eBay again
    r = c.put(f"/admin/api/books/{bid}", json={"want_priority": 2, "private_notes": "x"})
    assert r.status_code == 200 and len(ebay.searches()) == 2 and r.json["offer"]["found"]


def test_creating_a_wanted_book_with_a_target_checks_it(ebay, c):
    r = c.post("/admin/api/books", json={"title": "Salt, Fat, Acid, Heat", "authors": ["Samin Nosrat"],
                                         "status": "wanted", "target_price": "30", "isbn": SFAH})
    try:
        assert r.status_code == 201 and r.json["offer"]["meets_target"] is True
    finally:
        c.delete(f"/admin/api/books/{r.json['id']}")


def test_a_failed_check_never_fails_the_save(ebay, books, c, caplog):
    bid = books(isbn=SFAH, target_cents=None)
    ebay.answers["gtin"] = "error-500.json"
    with caplog.at_level(logging.WARNING):
        r = c.put(f"/admin/api/books/{bid}", json={"target_price": "25"})
    assert r.status_code == 200 and r.json["target_price"] == 25 and r.json["offer"] is None
    assert "book %d not checked on save: eBay had a problem with the search request (HTTP 500" % bid in caplog.text
    no_secrets(caplog.text)


def test_save_without_ebay_makes_no_request(books, c, monkeypatch):
    monkeypatch.setattr(prices, "EBAY_CLIENT_ID", "")

    def boom(*a, **k):
        raise AssertionError("eBay was asked")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    bid = books(isbn=SFAH, target_cents=None)
    assert c.put(f"/admin/api/books/{bid}", json={"target_price": "25"}).status_code == 200


@pytest.mark.parametrize("change, gone", [
    ({"target_price": ""}, True), ({"exact_edition": True}, True), ({"isbn": "9780393081084"}, True),
    ({"title": "Salt Fat Acid Heat (2nd)"}, True), ({"target_price": "30"}, False), ({"want_priority": 1}, False),
])
def test_what_drops_the_stored_listing_on_save(ebay, books, c, monkeypatch, change, gone):
    bid = books(isbn=SFAH)
    check(bid)
    monkeypatch.setattr(prices, "EBAY_CLIENT_ID", "")  # no re-check: only what the save itself did
    assert c.put(f"/admin/api/books/{bid}", json=change).status_code == 200
    assert (q("SELECT 1 FROM want_offers WHERE book_id=?", bid) == []) is gone


def test_offer_meets_the_new_target_without_a_new_check(ebay, books, c, monkeypatch):
    bid = books(isbn=SFAH, target_cents=2000)
    assert check(bid)["meets_target"] is False
    monkeypatch.setattr(prices, "EBAY_CLIENT_ID", "")
    assert c.put(f"/admin/api/books/{bid}", json={"target_price": "24"}).json["offer"]["meets_target"] is True


def test_offer_rows_are_not_in_the_change_history(ebay, books, c):
    bid = books(isbn=SFAH, target_cents=None)
    c.put(f"/admin/api/books/{bid}", json={"target_price": "25"})
    for (after,) in q("SELECT after FROM changes WHERE entity='book' AND after LIKE ?", f'%"id": {bid}%'):
        assert "want_offers" not in (after or "") and "REDACTED" not in (after or "")


# ---------------------------------------------------------------- the nightly run
def run_nightly(capsys=None):
    out = io.StringIO()
    con = A.connect()
    try:
        counts = prices.nightly(con, pause=0, out=out)
    finally:
        con.close()
    return counts, out.getvalue()


def test_nightly_checks_watched_books_oldest_first_and_logs_counts(ebay, books):
    con = A.connect()
    con.execute("DELETE FROM want_offers")
    con.execute("UPDATE books SET target_cents=NULL WHERE status='wanted'")
    con.commit()
    con.close()
    a = books(isbn=SFAH)
    b = books(title="Zxqvbnm Kjhgfdsa", authors=("Nobody",))
    books(title="Not Out Yet", release_date="2999")
    ebay.answers["title"] = "search-no-results.json"
    counts, log = run_nightly()
    assert (counts["checked"], counts["found"], counts["empty"], counts["errors"]) == (2, 1, 1, 0)
    assert len([r for r in ebay.reqs if r.full_url == prices.EBAY_TOKEN_URL]) == 1  # one token per run
    lines = log.strip().splitlines()
    assert len(lines) == 1 and "check-prices: 2 checked, 1 with a listing, 1 with none, 0 errors" in lines[0]
    no_secrets(log)
    # the next run starts with the book checked longest ago
    con = A.connect()
    con.execute("UPDATE want_offers SET checked_at='2000-01-01T00:00:00Z' WHERE book_id=?", (b,))
    con.commit()
    assert prices.watched_ids(con)[:2] == [b, a]
    con.close()


def test_nightly_stops_on_a_used_up_quota(ebay, books):
    con = A.connect()
    con.execute("UPDATE books SET target_cents=NULL WHERE status='wanted'")
    con.commit()
    con.close()
    books(isbn=SFAH)
    books(title="Second Book", authors=("Someone Else",))
    ebay.answers.update(gtin="error-429.json", title="error-429.json")
    counts, log = run_nightly()
    assert counts["errors"] == 1 and counts["stopped"] == "rate_limited" and counts["checked"] == 0
    assert "HTTP 429, errorId 2001" in log and "stopped early (rate_limited)" in log
    assert len(ebay.searches()) == 1
    no_secrets(log)


def test_nightly_token_failure_is_one_line(ebay, books):
    books(isbn=SFAH)
    ebay.answers["token"] = "token-failure.json"
    counts, log = run_nightly()
    assert counts["stopped"] == "auth" and log.count("\n") == 1
    assert "eBay refused the token request (HTTP 401)" in log
    no_secrets(log)


def test_nightly_without_ebay_asks_nothing(monkeypatch, books):
    monkeypatch.setattr(prices, "EBAY_CLIENT_ID", "")

    def boom(*a, **k):
        raise AssertionError("eBay was asked")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    books(isbn=SFAH)
    counts, log = run_nightly()
    assert counts["checked"] == 0 and "eBay is not set up" in log


def test_a_book_that_left_wanted_loses_its_offer_in_the_nightly_run(ebay, books, c):
    bid = books(isbn=SFAH)
    check(bid)
    assert c.post(f"/admin/api/books/{bid}/bought", json={}).status_code == 200
    assert q("SELECT 1 FROM want_offers WHERE book_id=?", bid) != []  # Bought it has no hook of its own
    counts, _ = run_nightly()
    assert counts["removed"] >= 1 and q("SELECT 1 FROM want_offers WHERE book_id=?", bid) == []
    assert q("SELECT target_cents FROM books WHERE id=?", bid)[0][0] == 2500  # the target stays on the row


# ---------------------------------------------------------------- the API, the MCP and privacy
def test_wanted_api_carries_offer_and_prices(ebay, books, c):
    bid = books(isbn=SFAH)
    check(bid)
    r = c.get("/admin/api/wanted").json
    b = next(x for x in r["books"] if x["id"] == bid)
    assert set(b["offer"]) == {"found", "listing_title", "url", "item_price", "shipping_price", "total_price",
                               "condition", "ships_from", "match", "checked_at", "meets_target"}
    assert r["prices"]["configured"] is True and r["prices"]["checked_at"] >= b["offer"]["checked_at"]
    no_secrets(json.dumps(r))


def test_prices_not_configured(c, monkeypatch):
    monkeypatch.setattr(prices, "EBAY_CLIENT_ID", "")
    assert c.get("/admin/api/wanted").json["prices"]["configured"] is False


def test_book_detail_has_the_offer_for_editors_only(ebay, books, c):
    bid = books(isbn=SFAH)
    check(bid)
    assert c.get(f"/admin/api/books/{bid}").json["offer"]["found"] is True
    assert c.get(f"/api/books/{bid}", environ_base=ANON).status_code == 404


def test_anonymous_gets_nothing_and_public_payloads_carry_no_watch_fields(ebay, books, c):
    bid = books(isbn=SFAH)
    check(bid)
    assert c.get("/admin/api/wanted", environ_base=ANON).status_code in (401, 403)
    # an owned, public book with a target (kept from when it was wanted) and a stale offer row
    con = A.connect()
    con.execute("UPDATE books SET status='owned' WHERE id=?", (bid,))
    con.commit()
    con.close()
    for path in (f"/api/books/{bid}", "/api/books?q=salt"):
        r = c.get(path, environ_base=ANON)
        assert r.status_code == 200
        text = r.get_data(as_text=True)
        for key in ("target_price", "target_cents", "exact_edition", "offer", "listing_title", "ebay"):
            assert key not in text, (path, key)


def test_mcp_list_wanted_has_a_compact_offer(ebay, books, c, monkeypatch):
    import mcp
    monkeypatch.setattr(mcp, "MCP_TOKEN", "t0k")
    bid = books(title="Salt, Fat, Acid, Heat Mcp", isbn=SFAH)
    check(bid)
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": "list_wanted", "arguments": {}}},
               headers={"Authorization": "Bearer t0k"}).json["result"]["structuredContent"]
    b = next(x for x in r["books"] if x["title"] == "Salt, Fat, Acid, Heat Mcp")
    assert set(b["offer"]) == {"total", "meets_target", "condition", "url"}
    assert b["offer"]["total"] == "$23.99" and b["offer"]["meets_target"] is True
    assert b["offer"]["url"].startswith("https://www.ebay.com/itm/")
    no_secrets(json.dumps(r))


def test_mcp_offer_brief_shapes():
    import mcp
    assert mcp._offer_brief(None) is None
    assert mcp._offer_brief({"found": False}) == {"total": None, "meets_target": False}


# ---------------------------------------------------------------- deploy/check-prices.sh
SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "check-prices.sh"


def run_script(tmp_path, conf, python=sys.executable):
    (tmp_path / "conf").write_text(conf)
    log = tmp_path / "log"
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "CONF": str(tmp_path / "conf"), "LOG": str(log),
           "APP_DIR": str(SCRIPT.parents[1]), "PYTHON": python}
    r = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)
    return r, (log.read_text() if log.exists() else "")


@pytest.mark.parametrize("conf", ["", 'EBAY_CLIENT_ID=""\nEBAY_CLIENT_SECRET="x"\n', 'EBAY_CLIENT_ID="x"\n'])
def test_script_does_nothing_without_both_ebay_settings(tmp_path, conf):
    r, log = run_script(tmp_path, conf, python="false")  # python would fail: it must not be run
    assert r.returncode == 0 and log == "" and r.stdout == r.stderr == ""


def test_script_runs_the_nightly_check_and_logs_counts_only(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    con = A.connect()  # a copy of the test database: no watched book in it, so eBay is never asked
    con.execute("UPDATE books SET target_cents=NULL")
    con.commit()
    con.execute(f"VACUUM INTO '{data / 'cookbooks.db'}'")
    con.close()
    r, log = run_script(tmp_path, f'DATA_DIR="{data}"\nEBAY_CLIENT_ID="{CLIENT_ID}"\nEBAY_CLIENT_SECRET="{SECRET}"\n'
                                  f'EBAY_SHIP_ZIP="{ZIP}"\n')
    assert r.returncode == 0, (r.stdout, r.stderr, log)
    assert "check-prices: 0 checked, 0 with a listing, 0 with none, 0 errors" in log
    no_secrets(log)


def test_script_with_no_database_fails_without_creating_one(tmp_path):
    data = tmp_path / "empty"
    data.mkdir()
    r, log = run_script(tmp_path, f'DATA_DIR="{data}"\nEBAY_CLIENT_ID="x"\nEBAY_CLIENT_SECRET="y"\n')
    assert r.returncode == 1 and "no database" in log and not (data / "cookbooks.db").exists()


def test_wanted_today_is_what_check_uses(monkeypatch, ebay, books):
    import datetime as dt
    bid = books(isbn=SFAH, release_date="2030-06-01")
    monkeypatch.setattr(wanted, "today", lambda: dt.date(2030, 5, 31))
    assert check(bid) is None and ebay.reqs == []
    monkeypatch.setattr(wanted, "today", lambda: dt.date(2030, 6, 1))
    assert check(bid)["found"] is True


# ---------------------------------------------------------------- the notification (Home Assistant, once per deal)
HOOK_ID = "Zq8Lm3-price-drop-secret-id"
HOOK_URL = f"https://ha.example.com/api/webhook/{HOOK_ID}"
ITEM_A, ITEM_B = "v1|237221731492|0", "v1|389501221469|0"   # two recorded listings of Salt, Fat, Acid, Heat (isbn search)


@pytest.fixture(autouse=True)
def _restore_spawn():
    real = prices._spawn
    yield
    prices._spawn = real


class Hook:
    """Every POST to the price webhook, decoded. `exc` makes the next calls raise; `status` is the answer."""

    def __init__(self):
        self.calls, self.exc, self.status = [], None, 200

    def __len__(self):
        return len(self.calls)


@pytest.fixture()
def hook(ebay, monkeypatch):
    """HA_PRICE_WEBHOOK_URL set and answered by a Hook, layered over the FakeEbay. A POST anywhere else is eBay's."""
    h = Hook()

    def urlopen(req, timeout=None):
        if req.full_url != HOOK_URL:
            return ebay(req, timeout)
        h.calls.append({"method": req.get_method(), "timeout": timeout, "body": json.loads(req.data),
                        "headers": {k.lower(): v for k, v in req.header_items()}})
        if h.exc is not None:
            raise h.exc
        if h.status >= 400:
            raise urllib.error.HTTPError(HOOK_URL, h.status, "HA error", {}, io.BytesIO(b""))
        answer = Resp(b"")
        answer.status = h.status
        return answer

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(prices, "HA_PRICE_WEBHOOK_URL", HOOK_URL)
    return h


def listing(item_id, price, shipping="0.00"):
    """A copy of the first recorded ISBN-search listing with its own item id and money."""
    import copy
    item = copy.deepcopy(fixture("search-sfah-gtin.json")["body"]["itemSummaries"][0])
    item["itemId"] = item_id
    item["itemWebUrl"] = "https://www.ebay.com/itm/" + item_id.split("|")[1]
    item["price"]["value"] = price
    item["shippingOptions"][0]["shippingCost"] = {"value": shipping, "currency": "USD"}
    return item


@pytest.fixture()
def shelf(ebay, monkeypatch):
    """What eBay's ISBN search answers, a list the test changes between checks (the token still comes from `ebay`)."""
    shown = []
    monkeypatch.setattr(prices, "ebay_search", lambda token, **params: list(shown))
    return shown


@pytest.fixture()
def target(books):
    """Salt, Fat, Acid, Heat wanted with a $20 target, this edition only; returns its id."""
    return books(isbn=SFAH, exact_edition=1, target_cents=2000)


def notified(bid):
    return [tuple(r) for r in q("SELECT item_id, total_cents FROM want_notified WHERE book_id=? ORDER BY item_id", bid)]


def test_the_first_deal_posts_one_event_with_the_listing_and_is_recorded(target, hook, shelf):
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    offer = check(target)
    assert offer["meets_target"] and offer["total_price"] == 18.45
    assert len(hook) == 1
    call = hook.calls[0]
    assert call["method"] == "POST" and call["headers"]["content-type"] == "application/json"
    assert 0 < call["timeout"] <= 10
    uid = q("SELECT uid FROM books WHERE id=?", target)[0][0]
    assert call["body"] == {
        "event": "cookbooks_price_drop", "title": "Salt, Fat, Acid, Heat", "authors": ["Samin Nosrat"],
        "book_uid": uid, "isbn": SFAH, "target_price": 20.0, "total_price": 18.45, "item_price": 14.5,
        "shipping_price": 3.95, "condition": offer["condition"], "ships_from": offer["ships_from"],
        "match": "isbn", "listing_title": offer["listing_title"], "url": "https://www.ebay.com/itm/237221731492"}
    assert str(target) not in json.dumps(call["body"]).replace(uid, "")   # the uid, never the reusable id
    assert notified(target) == [(ITEM_A, 1845)]


def test_the_same_listing_at_the_same_price_the_next_night_does_not_post_again(target, hook, shelf):
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    check(target)
    check(target)
    check(target)
    assert len(hook) == 1


def test_the_same_listing_dropping_further_posts_again_and_a_rise_does_not(target, hook, shelf):
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    check(target)
    shelf[:] = [listing(ITEM_A, "12.50", "3.95")]                  # 16.45
    check(target)
    assert [c["body"]["total_price"] for c in hook.calls] == [18.45, 16.45]
    assert notified(target) == [(ITEM_A, 1645)]
    shelf[:] = [listing(ITEM_A, "15.50", "3.95")]                  # 19.45: under the target, higher than before
    check(target)
    shelf[:] = [listing(ITEM_A, "12.50", "3.95")]                  # back to 16.45
    check(target)
    assert len(hook) == 2 and notified(target) == [(ITEM_A, 1645)]


def test_a_new_listing_posts_even_at_the_same_total(target, hook, shelf):
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    check(target)
    shelf[:] = [listing(ITEM_B, "14.50", "3.95")]
    check(target)
    assert [c["body"]["url"] for c in hook.calls] == ["https://www.ebay.com/itm/237221731492",
                                                      "https://www.ebay.com/itm/389501221469"]
    assert sorted(notified(target)) == sorted([(ITEM_A, 1845), (ITEM_B, 1845)])


def test_a_listing_back_in_the_cheapest_spot_does_not_post_again(target, hook, shelf):
    # two sellers trading the cheapest spot: A, then B undercuts it, then A is the cheapest again
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    check(target)
    shelf[:] = [listing(ITEM_B, "12.00", "3.95"), listing(ITEM_A, "14.50", "3.95")]
    check(target)
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    check(target)
    shelf[:] = [listing(ITEM_A, "14.50", "3.95"), listing(ITEM_B, "16.00", "3.95")]
    check(target)
    assert len(hook) == 2
    assert [c["body"]["item_price"] for c in hook.calls] == [14.5, 12.0]


def test_a_listing_above_the_target_posts_nothing_and_a_raised_target_posts_it(target, hook, shelf):
    shelf[:] = [listing(ITEM_A, "20.00", "4.00")]                  # 24.00 against a $20 target
    assert check(target)["meets_target"] is False
    assert len(hook) == 0 and notified(target) == []
    q_con = A.connect()
    q_con.execute("UPDATE books SET target_cents=2500 WHERE id=?", (target,))
    q_con.commit()
    q_con.close()
    check(target)
    assert len(hook) == 1 and hook.calls[0]["body"]["target_price"] == 25.0 and hook.calls[0]["body"]["total_price"] == 24.0
    check(target)
    assert len(hook) == 1


def test_a_raised_target_does_not_repeat_a_listing_already_announced(target, hook, shelf):
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    check(target)
    q_con = A.connect()
    q_con.execute("UPDATE books SET target_cents=3000 WHERE id=?", (target,))
    q_con.commit()
    q_con.close()
    check(target)
    assert len(hook) == 1


def test_the_total_exactly_at_the_target_posts_and_nothing_found_does_not(target, hook, shelf):
    check(target)
    assert len(hook) == 0 and notified(target) == []
    shelf[:] = [listing(ITEM_A, "16.00", "4.00")]
    check(target)
    assert len(hook) == 1 and hook.calls[0]["body"]["total_price"] == hook.calls[0]["body"]["target_price"] == 20.0


def test_with_no_webhook_nothing_is_sent_or_recorded_until_there_is_one(target, hook, shelf, monkeypatch):
    monkeypatch.setattr(prices, "HA_PRICE_WEBHOOK_URL", "")
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    assert check(target)["meets_target"]                            # the listing still shows in the app
    assert len(hook) == 0 and notified(target) == []
    monkeypatch.setattr(prices, "HA_PRICE_WEBHOOK_URL", HOOK_URL)   # the owner sets the webhook up later
    check(target)
    assert len(hook) == 1 and len(notified(target)) == 1


@pytest.mark.parametrize("exc, status, words", [
    (urllib.error.URLError("connection refused " + HOOK_URL), 200, "failed: URLError"),
    (TimeoutError(HOOK_URL), 200, "failed: TimeoutError"),
    (None, 500, "answered HTTP 500"),
    (None, 404, "answered HTTP 404"),
    (None, 302, "answered HTTP 302"),
])
def test_a_failed_post_is_not_recorded_logs_the_host_only_and_is_retried(target, hook, shelf, caplog, exc, status, words):
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    hook.exc, hook.status = exc, status
    with caplog.at_level(logging.WARNING):
        offer = check(target)                                       # the check itself still succeeds
    assert offer["meets_target"] and offer["found"]
    assert notified(target) == []
    warnings = [r for r in caplog.records if r.getMessage().startswith("Price watch")]
    assert len(warnings) == 1
    text = warnings[0].getMessage()
    assert "ha.example.com" in text and words in text
    assert HOOK_ID not in caplog.text and "webhook/" not in caplog.text
    assert all(not r.exc_info and HOOK_ID not in str(r.args) for r in caplog.records)
    hook.exc, hook.status = None, 200                               # Home Assistant is back: the next check sends it
    check(target)
    assert len(hook) == 2 and notified(target) == [(ITEM_A, 1845)]
    check(target)
    assert len(hook) == 2


def test_a_bad_webhook_url_is_a_warning_not_an_error(target, hook, shelf, monkeypatch, caplog):
    monkeypatch.setattr(prices, "HA_PRICE_WEBHOOK_URL", "not a url at all")
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    with caplog.at_level(logging.WARNING):
        assert check(target)["found"]
    assert notified(target) == [] and "not a url" not in caplog.text and "ValueError" in caplog.text


def test_an_unexpected_error_while_notifying_never_fails_the_check(target, hook, shelf, monkeypatch, caplog):
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    monkeypatch.setattr(prices, "post_price_drop", lambda payload: 1 / 0)
    with caplog.at_level(logging.WARNING):
        assert check(target)["found"]
    assert notified(target) == [] and "ZeroDivisionError" in caplog.text
    assert q("SELECT item_id FROM want_offers WHERE book_id=?", target)[0][0] == ITEM_A   # the listing is stored


def test_the_event_and_the_logs_carry_no_seller_zip_or_credential(target, hook, shelf, caplog):
    item = listing(ITEM_A, "14.50", "3.95")
    item["seller"] = {"username": "book_dealer_42", "feedbackPercentage": "99.8", "feedbackScore": 1200}
    shelf[:] = [item]
    with caplog.at_level(logging.DEBUG):
        check(target)
    sent = json.dumps(hook.calls[0]["body"]) + json.dumps(hook.calls[0]["headers"])
    assert "book_dealer_42" not in sent and "seller" not in sent and "feedback" not in sent
    no_secrets(sent)
    assert HOOK_ID not in sent and "book_dealer_42" not in caplog.text
    no_secrets(caplog.text)
    row = q("SELECT * FROM want_notified")[0]
    assert "book_dealer_42" not in str(tuple(row))


def test_the_webhook_url_is_never_served(ebay, hook, shelf, books, c):
    bid = books(isbn=SFAH, exact_edition=1, target_cents=None)
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    prices._spawn = lambda fn: fn()   # the thread's work, run at once (restored by _restore_spawn)
    texts = [c.put(f"/admin/api/books/{bid}", json={"target_price": "20"}).get_data(as_text=True)]
    for url in ("/admin/api/wanted", f"/admin/api/books/{bid}", "/admin/api/me", "/healthz", f"/api/books/{bid}"):
        texts.append(c.get(url).get_data(as_text=True))
    for text in texts:
        assert HOOK_ID not in text and "webhook" not in text.lower() and "notified" not in text.lower()


# ---------------------------------------------------------------- from a save: a daemon thread; from the nightly job: direct
def test_a_save_posts_from_a_daemon_thread_and_the_response_does_not_wait_or_say_so(hook, shelf, books, c, monkeypatch):
    import threading
    bid = books(isbn=SFAH, exact_edition=1, target_cents=None)
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    started = []
    monkeypatch.setattr(threading.Thread, "start", lambda self: started.append(self))
    r = c.put(f"/admin/api/books/{bid}", json={"target_price": "20"})
    assert r.status_code == 200 and r.json["offer"]["meets_target"] is True
    assert len(started) == 1 and started[0].daemon and len(hook) == 0   # queued, not yet sent
    assert "notif" not in r.get_data(as_text=True).lower() and HOOK_ID not in r.get_data(as_text=True)
    started[0].run()                                                    # what the thread does
    assert len(hook) == 1 and notified(bid) == [(ITEM_A, 1845)]
    assert hook.calls[0]["body"]["book_uid"] == q("SELECT uid FROM books WHERE id=?", bid)[0][0]


def test_a_save_that_changes_nothing_searched_does_not_post_again(hook, shelf, books, c):
    bid = books(isbn=SFAH, exact_edition=1, target_cents=None)
    prices._spawn = lambda fn: fn()
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    assert c.put(f"/admin/api/books/{bid}", json={"target_price": "20"}).status_code == 200
    assert c.put(f"/admin/api/books/{bid}", json={"target_price": "20.01"}).status_code == 200
    assert c.put(f"/admin/api/books/{bid}", json={"target_price": ""}).status_code == 200
    assert c.put(f"/admin/api/books/{bid}", json={"target_price": "20"}).status_code == 200
    assert len(hook) == 1                                               # the same listing at the same price: one deal


def test_a_failed_post_from_a_save_is_one_warning_and_the_save_stands(hook, shelf, books, c, caplog):
    bid = books(isbn=SFAH, exact_edition=1, target_cents=None)
    prices._spawn = lambda fn: fn()
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    hook.status = 500
    with caplog.at_level(logging.WARNING):
        r = c.put(f"/admin/api/books/{bid}", json={"target_price": "20"})
    assert r.status_code == 200 and r.json["offer"]["found"] and notified(bid) == []
    assert [x.getMessage() for x in caplog.records if x.getMessage().startswith("Price watch")] == [
        "Price watch: Home Assistant (host ha.example.com) answered HTTP 500"]
    assert HOOK_ID not in caplog.text


def test_the_nightly_run_posts_directly_and_waits_for_each_answer(hook, shelf, books, monkeypatch):
    import threading
    con = A.connect()
    con.execute("UPDATE books SET target_cents=NULL WHERE status='wanted'")
    con.commit()
    con.close()
    bid = books(isbn=SFAH, exact_edition=1, target_cents=2000)
    started = []
    monkeypatch.setattr(threading.Thread, "start", lambda self: started.append(self))   # a daemon thread would be lost
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    counts, log = run_nightly()
    assert counts["found"] == 1 and started == [] and len(hook) == 1
    assert hook.calls[0]["body"]["title"] == "Salt, Fat, Acid, Heat" and notified(bid) == [(ITEM_A, 1845)]
    assert len(log.strip().splitlines()) == 1                                           # counts only
    assert HOOK_ID not in log and "ha.example.com" not in log
    run_nightly()                                                                       # the next night: silently
    assert len(hook) == 1


def test_a_failed_post_in_the_nightly_run_is_one_warning_and_the_run_goes_on(hook, shelf, books, caplog):
    con = A.connect()
    con.execute("UPDATE books SET target_cents=NULL WHERE status='wanted'")
    con.commit()
    con.close()
    bid = books(isbn=SFAH, exact_edition=1, target_cents=2000)
    books(title="Second Book", authors=("Someone Else",), isbn="9780393081084", exact_edition=1, target_cents=2000)
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    hook.exc = TimeoutError(HOOK_URL)
    with caplog.at_level(logging.WARNING):
        counts, log = run_nightly()
    assert counts["checked"] == 2 and counts["errors"] == 0                              # it went on to the second book
    messages = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Price watch")]
    assert messages == ["Price watch: Home Assistant (host ha.example.com) failed: TimeoutError"] * 2
    assert HOOK_ID not in log + caplog.text and "webhook/" not in log + caplog.text
    assert notified(bid) == []
    hook.exc = None
    run_nightly()                                                                        # retried the next night
    assert len(notified(bid)) == 1
    n = len(hook)
    run_nightly()
    assert len(hook) == n


# ---------------------------------------------------------------- what is remembered, and for how long
def test_unwatched_books_are_not_announced(hook, shelf, books):
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    unreleased = books(isbn=SFAH, release_date="2999-01-01", target_cents=2000)
    no_target = books(title="Another Book", authors=("Someone Else",), isbn="9780393081084", target_cents=None)
    assert check(unreleased) is None and check(no_target) is None
    assert len(hook) == 0


def test_bought_it_then_undo_does_not_alert_again(hook, shelf, books, c):
    bid = books(isbn=SFAH, exact_edition=1, target_cents=2000)
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    check(bid)
    assert len(hook) == 1
    assert c.post(f"/admin/api/books/{bid}/bought", json={}).status_code == 200
    run_nightly()                                                       # the listing goes, the notified row stays
    assert q("SELECT 1 FROM want_offers WHERE book_id=?", bid) == [] and notified(bid) == [(ITEM_A, 1845)]
    change = c.get("/admin/api/changes").json["changes"][0]
    assert change["op"] == "bought" and c.post(f"/admin/api/changes/{change['id']}/undo").status_code == 200
    assert q("SELECT status FROM books WHERE id=?", bid)[0][0] == "wanted"
    check(bid)
    run_nightly()
    assert len(hook) == 1                                               # the same listing, the same deal


def test_changing_the_target_or_clearing_it_does_not_forget_what_was_announced(hook, shelf, books, c):
    bid = books(isbn=SFAH, exact_edition=1, target_cents=2000)
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    check(bid)
    for body in ({"target_price": "19"}, {"exact_edition": False}, {"exact_edition": True}, {"target_price": ""}):
        assert c.put(f"/admin/api/books/{bid}", json=body).status_code == 200
    assert notified(bid) == [(ITEM_A, 1845)]


def test_deleting_the_book_forgets_what_was_announced(hook, shelf, books, c):
    bid = books(isbn=SFAH, exact_edition=1, target_cents=2000)
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    check(bid)
    assert c.delete(f"/admin/api/books/{bid}").status_code == 200
    assert notified(bid) == []
    assert q("SELECT count(*) FROM want_notified WHERE book_id=?", bid)[0][0] == 0


def test_want_notified_is_one_row_per_listing_and_needs_a_book(books):
    bid = books(isbn=SFAH)
    con = A.connect()
    assert [r[1] for r in con.execute("PRAGMA table_info(want_notified)")] == ["book_id", "item_id", "total_cents", "notified_at"]
    con.execute("INSERT INTO want_notified VALUES (?, 'v1|1|0', 1498, '2026-12-03T04:00:00Z')", (bid,))
    con.execute("INSERT INTO want_notified VALUES (?, 'v1|2|0', 1499, '2026-12-03T04:00:00Z')", (bid,))
    with pytest.raises(Exception):
        con.execute("INSERT INTO want_notified VALUES (?, 'v1|1|0', 1400, '2026-12-05T04:00:00Z')", (bid,))
    with pytest.raises(Exception):
        con.execute("INSERT INTO want_notified VALUES (987654321, 'v1|3|0', 1400, '2026-12-05T04:00:00Z')")
    with pytest.raises(Exception):
        con.execute("UPDATE want_notified SET total_cents = -1")
    con.rollback()
    con.close()


def test_notified_rows_are_not_in_exports_or_the_change_history(hook, shelf, books, c):
    bid = books(isbn=SFAH, exact_edition=1, target_cents=2000)
    shelf[:] = [listing(ITEM_A, "14.50", "3.95")]
    check(bid)
    assert "want_notified" not in c.get("/admin/api/export").get_data(as_text=True)
    for (after,) in q("SELECT after FROM changes WHERE entity='book' AND after LIKE ?", f'%"id": {bid}%'):
        assert "want_notified" not in (after or "")
