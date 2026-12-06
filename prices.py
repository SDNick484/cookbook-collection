"""The eBay price watch for wanted cookbooks (docs/superpowers/specs/2026-12-05-wanted-price-watch-design.md §4, §6):
an application token, one or two Browse searches per watched book (its ISBN, then its title and author in Books),
the filter that keeps real copies of the book, and the cheapest total with shipping. No routes: the book save routes
(app.py) and the nightly job (`python3 -m prices --nightly`, run by deploy/check-prices.sh) call check_book(), which
also tells Home Assistant once per deal (spec §5) through HA_PRICE_WEBHOOK_URL: a secret, so it is never logged (a
failure names the host and the kind of failure), never returned and never put in a payload.

Ported from Matinee's prices.py: the token, the HTTP and its errors, money and the logging rules are the same; the
searches and the filter are for books.

Only public listing details are read and stored (item id, title, link, price, shipping, condition, where it ships
from). The seller is never read, stored, logged or returned. Errors carry the HTTP status and eBay's errorId, never
eBay's own text (it can echo a request header), the ZIP, the secret or the token.
"""
import base64
import datetime
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path

if __name__ == "__main__":  # the nightly job: importing app would create (and seed) a database that isn't there
    _db = Path(os.environ.get("DATA_DIR") or Path(__file__).resolve().parent / "data") / "cookbooks.db"
    if not _db.exists():
        print(f"check-prices: no database at {_db}.", file=sys.stderr)
        sys.exit(1)

import app as core
import wanted

EBAY_CLIENT_ID = os.environ.get("EBAY_CLIENT_ID", "").strip()
EBAY_CLIENT_SECRET = os.environ.get("EBAY_CLIENT_SECRET", "").strip()
EBAY_SHIP_ZIP = os.environ.get("EBAY_SHIP_ZIP", "").strip()   # personal: only ever sent to eBay, in a header

HA_PRICE_WEBHOOK_URL = os.environ.get("HA_PRICE_WEBHOOK_URL", "").strip()  # a secret: the host is the most that is logged
HA_PRICE_TIMEOUT = 5         # seconds to wait for Home Assistant's answer to a price drop

EBAY_TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
EBAY_SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
EBAY_SCOPE = "https://api.ebay.com/oauth/api_scope"
EBAY_TIMEOUT = 10            # seconds per request
EBAY_LISTING_URL = "https://www.ebay.com/"
EBAY_BOOKS_CATEGORY = "267"  # Books & Magazines; the recorded cookbooks sit in its leaf 261186 (tests/fixtures/ebay)
EBAY_PARTS_CONDITION = "7000"  # For parts or not working
EBAY_FILTER = "buyingOptions:{FIXED_PRICE},itemLocationCountry:US"
NIGHTLY_PAUSE = 1.0          # seconds between searches in the nightly run
# One application token per worker, reused until a minute before it ends. A cache, not state: a worker without one
# asks for its own (CLAUDE.md: no state in process memory between requests).
_TOKEN = {}
ZIP_RE = re.compile(r"\d{5}")

ARTICLES = {"the", "a", "an"}
# A word that may stand right before the book's title without punctuation between ("NEW Salt Fat Acid Heat").
# The author's own names are allowed too ("Samin Nosrat Salt, Fat, Acid, Heat").
LEAD_WORDS = {"new", "used", "brand", "sealed", "vintage", "rare", "oop", "signed", "like", "hardcover", "paperback",
              "hc", "pb", "hb", "cookbook", "book"}
# A word that may follow it ("Salt Fat Acid Heat Hardcover", "... by Samin Nosrat"); anything else ("Workbook",
# "Postcards", "Places") means the listing is something else. A number or punctuation after it is always fine, and so
# are the author's names and the words of the book's own subtitle.
BOOK_WORDS = {"hardcover", "hardback", "paperback", "softcover", "softback", "hc", "hb", "pb", "sc", "dj", "book",
              "books", "cookbook", "cook", "cooking", "edition", "ed", "first", "1st", "second", "2nd", "printing",
              "print", "by", "new", "used", "signed", "illustrated", "revised", "updated", "expanded", "anniversary",
              "vintage", "rare", "oop", "sealed", "like", "very", "good", "excellent", "fine", "acceptable", "great",
              "english", "us", "usa", "w", "with", "dust", "jacket", "hardcovers", "copy", "recipes", "recipe"}
# Not a copy of the book (spec §4, extended from the recorded searches). Matched on whole folded words; a phrase in
# the book's own title or subtitle does not count ("The Wall Street Journal Cookbook").
BLOCKLIST = ("summary", "study guide", "workbook", "journal", "notebook", "pdf", "ebook", "e book", "digital",
             "kindle", "audiobook", "audio cd", "cd", "dust jacket only", "jacket only", "dj only", "lot of", "lot",
             "bundle", "set of", "poster", "bookmark", "signed bookplate",
             # from the recorded Salt, Fat, Acid, Heat search: its postcards, art prints, stationery and a magazine
             "postcards", "postcard", "prints", "cards", "stationery", "magazine", "printed item")
SURNAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "md", "phd"}


class PriceError(Exception):
    """A check that could not be made. `reason`: not_configured, auth, rate_limited or unavailable. `message` is safe
    to log: a status and an eBay errorId at most."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason, self.message = reason, message


def ebay_configured():
    return bool(EBAY_CLIENT_ID and EBAY_CLIENT_SECRET)


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ----------------------------------------------------------------------------- talking to eBay
def _error_id(body):
    try:
        errors = json.loads(body).get("errors") or []
        return int(errors[0]["errorId"])
    except Exception:  # noqa: BLE001 - no readable errorId is fine
        return None


def _ebay_json(req, what):
    """Send `req` and return its JSON body; any failure is a PriceError that names `what`, the status and the
    errorId only."""
    try:
        with urllib.request.urlopen(req, timeout=EBAY_TIMEOUT) as r:
            body = r.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as e:
        try:
            eid = _error_id(e.read(64 * 1024))
        except Exception:  # noqa: BLE001
            eid = None
        finally:
            e.close()
        detail = f"HTTP {e.code}" + (f", errorId {eid}" if eid is not None else "")
        if e.code == 401 or (what == "token" and e.code in (400, 403)):
            raise PriceError("auth", f"eBay refused the {what} request ({detail})") from None
        if e.code == 429:
            raise PriceError("rate_limited", f"eBay's {what} quota is used up for now ({detail})") from None
        raise PriceError("unavailable", f"eBay had a problem with the {what} request ({detail})") from None
    except Exception as e:  # noqa: BLE001 - URLError, timeouts, resets: the class name only
        raise PriceError("unavailable", f"eBay didn't answer the {what} request ({type(e).__name__})") from None
    try:
        data = json.loads(body)
    except ValueError:
        raise PriceError("unavailable", f"eBay's {what} answer was not JSON") from None
    if not isinstance(data, dict):
        raise PriceError("unavailable", f"eBay's {what} answer was not a JSON object")
    return data


def ebay_token():
    """An application access token (client credentials), cached until a minute before it expires."""
    if not ebay_configured():
        raise PriceError("not_configured", "eBay is not set up: add EBAY_CLIENT_ID and EBAY_CLIENT_SECRET")
    now = time.time()
    if _TOKEN.get("value") and _TOKEN.get("expires", 0) > now:
        return _TOKEN["value"]
    _TOKEN.clear()
    basic = base64.b64encode(f"{EBAY_CLIENT_ID}:{EBAY_CLIENT_SECRET}".encode()).decode()
    body = urllib.parse.urlencode({"grant_type": "client_credentials", "scope": EBAY_SCOPE}).encode()
    req = urllib.request.Request(EBAY_TOKEN_URL, data=body, method="POST", headers={
        "Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json", "User-Agent": core.UA})
    data = _ebay_json(req, "token")
    token = data.get("access_token")
    if not isinstance(token, str) or not token:
        raise PriceError("unavailable", "eBay's token answer had no access token")
    try:
        lifetime = max(int(data.get("expires_in") or 0) - 60, 0)
    except (TypeError, ValueError):
        lifetime = 0
    _TOKEN.update(value=token, expires=now + lifetime)
    return token


def ebay_search(token, **params):
    """The first 100 fixed-price US listings for `params` (gtin=..., or q=... with category_ids), cheapest first (with
    the ZIP, eBay's sort=price includes shipping). A 401 drops the cached token so the next check asks for a new
    one."""
    params = {**params, "filter": EBAY_FILTER, "sort": "price", "limit": "100"}
    headers = {"Authorization": f"Bearer {token}", "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
               "Accept": "application/json", "User-Agent": core.UA}
    if ZIP_RE.fullmatch(EBAY_SHIP_ZIP or ""):
        headers["X-EBAY-C-ENDUSERCTX"] = "contextualLocation=" + urllib.parse.quote(
            f"country=US,zip={EBAY_SHIP_ZIP}", safe="")
    req = urllib.request.Request(EBAY_SEARCH_URL + "?" + urllib.parse.urlencode(params), headers=headers)
    try:
        data = _ebay_json(req, "search")
    except PriceError as e:
        if e.reason == "auth":
            _TOKEN.clear()
        raise
    items = data.get("itemSummaries") or []
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


# ----------------------------------------------------------------------------- the filter and the pick
def _tokens(text):
    """[(word, raw text before it)] of the folded text."""
    s = core.fold(text or "")
    out, last = [], 0
    for m in re.finditer(r"\w+", s):
        out.append((m.group(0), s[last:m.start()]))
        last = m.end()
    return out


def _words(text):
    return [w for w, _ in _tokens(text)]


def _punct(gap):
    return bool(re.search(r"[^\w\s]", gap))


def short_title(title):
    """The title without a subtitle run into it ("Salt, Fat, Acid, Heat: Mastering ..." -> "Salt, Fat, Acid, Heat")."""
    return re.split(r"\s*[:;]\s+|\s+[-–—]\s+", (title or "").strip(), maxsplit=1)[0].strip()


def surname(author):
    """The first author's surname, as written: "Samin Nosrat" -> "Nosrat", "Nosrat, Samin" -> "Nosrat",
    "J. Kenji López-Alt" -> "López-Alt", "Thomas Keller Jr." -> "Keller"."""
    name = (author or "").strip()
    if "," in name:
        return name.split(",", 1)[0].strip()
    parts = name.split()
    while len(parts) > 1 and core.fold(parts[-1]).strip(".") in SURNAME_SUFFIXES:
        parts.pop()
    return parts[-1] if parts else ""


class Book:
    """What the filter needs to know about one wanted book, worked out once per check."""

    def __init__(self, title, subtitle=None, authors=()):
        self.title = short_title(title)
        words = _words(self.title)
        self.core = words[1:] if len(words) > 1 and words[0] in ARTICLES else words
        self.surname = surname(authors[0]) if authors else ""
        self.surname_words = _words(self.surname)
        self.author_words = {w for a in authors for w in _words(a)}
        # "and" after the title is how a bundle reads ("Salt Fat Acid Heat and ..."), so it never counts
        self.subtitle_words = (set(_words(subtitle)) | set(_words((title or "")[len(self.title):]))) - {"and"}
        self.own_text = " " + " ".join(_words(f"{title} {subtitle or ''}")) + " "

    def query(self):
        """The title search's q: the short title and the first author's surname, accents dropped."""
        return " ".join(x for x in (_plain(self.title), _plain(self.surname)) if x)


def _plain(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c))


def _names_book(toks, book):
    """True when the book's title stands alone in the listing (see LEAD_WORDS, BOOK_WORDS)."""
    words = [w for w, _ in toks]
    n = len(book.core)
    if not n:
        return False
    lead = LEAD_WORDS | book.author_words
    trail = BOOK_WORDS | book.author_words | book.subtitle_words
    for i in range(len(words) - n + 1):
        if words[i:i + n] != book.core:
            continue
        start = i - 1 if i > 0 and words[i - 1] in ARTICLES else i
        end = i + n
        before = start == 0 or _punct(toks[start][1]) or words[start - 1] in lead or words[start - 1].isdigit()
        after = end == len(words) or _punct(toks[end][1]) or words[end][0].isdigit() or words[end] in trail
        if before and after:
            return True
    return False


def _names_author(words, book):
    """The first author's surname is in the listing title. A book with no author has nothing to check."""
    s = book.surname_words
    if not s:
        return True
    return any(words[k:k + len(s)] == s for k in range(len(words) - len(s) + 1))


def _is_junk(words, book):
    text = " " + " ".join(words) + " "
    return any(f" {b} " in text and f" {b} " not in book.own_text for b in BLOCKLIST)


def is_parts(item):
    return str(item.get("conditionId")) == EBAY_PARTS_CONDITION or \
        core.fold(item.get("condition") or "") == "for parts or not working"


def listing_matches(item, book, source):
    """Whether an eBay result is a copy of the book (spec §4 Filter). For the ISBN search the product code is the
    edition, so only the junk rules apply; the title search also needs the title as a phrase and the author.
    Price and shipping are listing_offer()'s part."""
    if item.get("itemGroupType") or not isinstance(item.get("title"), str):
        return False                  # a "you pick" listing: its price is some other variant's
    if is_parts(item):
        return False
    toks = _tokens(item["title"])
    words = [w for w, _ in toks]
    if _is_junk(words, book):
        return False
    return source == "isbn" or (_names_book(toks, book) and _names_author(words, book))


def _cents(money):
    """USD cents from {"value": "9.99", "currency": "USD"}; None for anything else."""
    if not isinstance(money, dict) or money.get("currency") != "USD":
        return None
    try:
        d = Decimal(str(money.get("value")))
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or d < 0 or d != d.quantize(Decimal("0.01")) or d > 1_000_000:
        return None
    return int(d * 100)


def listing_offer(item, source):
    """The fields stored for a listing, or None when its total cannot be worked out (no USD price, no known USD
    shipping cost) or its link is not on www.ebay.com."""
    price = _cents(item.get("price"))
    shipping = [_cents(o.get("shippingCost")) for o in item.get("shippingOptions") or [] if isinstance(o, dict)]
    shipping = [c for c in shipping if c is not None]
    url, item_id = item.get("itemWebUrl"), item.get("itemId")
    if price is None or not shipping or not isinstance(url, str) or not url.startswith(EBAY_LISTING_URL) \
            or not isinstance(item_id, str) or not item_id:
        return None
    postal = (item.get("itemLocation") or {}).get("postalCode")
    m = re.match(r"\d{3}", postal) if isinstance(postal, str) else None
    condition = item.get("condition")
    return {"item_id": item_id[:100], "listing_title": str(item.get("title"))[:200], "url": url[:500],
            "item_cents": price, "shipping_cents": min(shipping), "total_cents": price + min(shipping),
            "condition": condition[:60] if isinstance(condition, str) and condition else None,
            "ships_from": f"ZIP {m.group(0)}**" if m else None, "source": source}


def best_offer(results, book):
    """The matching listing with the lowest total across [(source, items), ...], in that order: on a tie the earlier
    search (the ISBN one) wins, then the first returned. None when nothing matches."""
    best = None
    for source, items in results:
        for item in items:
            if not listing_matches(item, book, source):
                continue
            offer = listing_offer(item, source)
            if offer and (best is None or offer["total_cents"] < best["total_cents"]):
                best = offer
    return best


# ----------------------------------------------------------------------------- stored listings
OFFER_FIELDS = ("item_id", "listing_title", "url", "item_cents", "shipping_cents", "total_cents", "condition",
                "ships_from", "source")


def migrate(con):
    """One row per watched book: its cheapest matching listing, or a row of nulls when a check found nothing; and
    want_notified, the listings announced. Derived data: not in the change history, the exports or the importer. Safe
    on every start."""
    con.execute("""CREATE TABLE IF NOT EXISTS want_offers (
        book_id INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
        item_id TEXT, listing_title TEXT, url TEXT, item_cents INTEGER, shipping_cents INTEGER, total_cents INTEGER,
        condition TEXT, ships_from TEXT, source TEXT CHECK (source IS NULL OR source IN ('isbn', 'title')),
        checked_at TEXT NOT NULL)""")
    # Every listing announced to Home Assistant, with the lowest total sent (spec §5). It goes only when the book row
    # does: leaving Wanted (Bought it, an undo of it) keeps it, so a mistaken Bought it never re-alerts (decision 14).
    con.execute("""CREATE TABLE IF NOT EXISTS want_notified (
        book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
        item_id TEXT NOT NULL, total_cents INTEGER NOT NULL CHECK (total_cents >= 0), notified_at TEXT NOT NULL,
        PRIMARY KEY (book_id, item_id))""")


def _dollars(cents):
    return None if cents is None else round(cents / 100, 2)


def offer_out(row, target_cents):
    """The API's `offer` for a stored row: null when never checked (or no target); else the listing (nulls when
    nothing was found), when it was checked, which search found it, and whether the total is at or under the
    target."""
    if row is None or target_cents is None:
        return None
    found = row["item_id"] is not None
    return {"found": found, "listing_title": row["listing_title"], "url": row["url"],
            "item_price": _dollars(row["item_cents"]), "shipping_price": _dollars(row["shipping_cents"]),
            "total_price": _dollars(row["total_cents"]), "condition": row["condition"],
            "ships_from": row["ships_from"], "match": row["source"], "checked_at": row["checked_at"],
            "meets_target": found and row["total_cents"] <= target_cents}


def offers_for(con, ids):
    """{book_id: want_offers row} for these books."""
    ids = list(ids)
    if not ids:
        return {}
    qs = ",".join("?" * len(ids))
    return {r["book_id"]: r for r in con.execute(f"SELECT * FROM want_offers WHERE book_id IN ({qs})", ids)}


def get_offer(con, book_id, target_cents):
    row = con.execute("SELECT * FROM want_offers WHERE book_id=?", (book_id,)).fetchone()
    return offer_out(row, target_cents)


def prices_status(con):
    """The Wanted page's "Prices from eBay, checked ..." line: whether eBay is set up and the newest check."""
    newest = con.execute("SELECT max(checked_at) FROM want_offers").fetchone()[0]
    return {"configured": ebay_configured(), "checked_at": newest}


def cleanup(con):
    """Decision 14: drop the stored listing of every book that is no longer watched (left Wanted by any path, or has no
    target). want_notified rows are left alone. Returns how many went. The caller commits."""
    return con.execute("DELETE FROM want_offers WHERE book_id NOT IN "
                       "(SELECT id FROM books WHERE status = 'wanted' AND target_cents IS NOT NULL)").rowcount


def watched_ids(con, today=None):
    """Every wanted, released book with a target, oldest check first (never checked before anything)."""
    today = today or wanted.today()
    rows = con.execute("SELECT b.id, b.release_date FROM books b LEFT JOIN want_offers o ON o.book_id = b.id "
                       "WHERE b.status = 'wanted' AND b.target_cents IS NOT NULL "
                       "ORDER BY COALESCE(o.checked_at, '') ASC, b.id ASC").fetchall()
    return [r["id"] for r in rows if wanted.is_released(r["release_date"], today)]


# ----------------------------------------------------------------------------- the check
WATCH_COLS = "status, target_cents, exact_edition, isbn, title"


def watch_key(con, book_id):
    """What decides a book's search, read before and after a save: (status, target, exact, isbn, title)."""
    row = con.execute(f"SELECT {WATCH_COLS} FROM books WHERE id=?", (book_id,)).fetchone()
    return tuple(row) if row else None


def drop_stale_offer(con, book_id, before):
    """In the save's own transaction: forget the stored listing when the target was cleared or what is searched for
    (this edition only, the ISBN, the title) changed (spec §6). The caller commits."""
    after = watch_key(con, book_id)
    if before is None or after is None:
        return
    if after[1] is None or before[2:] != after[2:]:
        con.execute("DELETE FROM want_offers WHERE book_id=?", (book_id,))


def check_after_save(con, book_id, before):
    """The check on save: after a save (committed) that changed the status, target, edition switch, ISBN or title of a
    wanted, released book with a target, when eBay is set up. Never raises: a failed check is one log line and the
    save stands. Returns the new offer or None."""
    after = watch_key(con, book_id)
    if after is None or after == before or not ebay_configured():
        return None
    status, target = after[0], after[1]
    if status != "wanted" or target is None:
        return None
    try:
        return check_book(con, book_id, background=True)
    except PriceError as e:
        con.rollback()
        core.app.logger.warning("Price watch: book %s not checked on save: %s", book_id, e.message)
    except Exception as e:  # noqa: BLE001 - a failed check never fails the save
        con.rollback()
        core.app.logger.warning("Price watch: book %s not checked on save: %s", book_id, type(e).__name__)
    return None


def check_book(con, book_id, token=None, pause=0, background=False):
    """Check one wanted book on eBay and store its cheapest matching listing (or that there was none). The single entry
    point for the check on save and the nightly run. Returns the API `offer`, or None when the book is not watched
    (not wanted, no target, or not out yet; any stored listing is then dropped). A PriceError leaves the stored row
    as it was. `pause` seconds are slept between the two searches. A listing at or under the target is announced to
    Home Assistant once per deal (notify_price_drop): waited for, or with `background` (a request) in a short daemon
    thread. Commits."""
    b = con.execute("SELECT id, uid, status, title, subtitle, isbn, exact_edition, target_cents, release_date "
                    "FROM books WHERE id=?", (book_id,)).fetchone()
    if b is None or b["status"] != "wanted" or b["target_cents"] is None \
            or not wanted.is_released(b["release_date"], wanted.today()):
        con.execute("DELETE FROM want_offers WHERE book_id=?", (book_id,))
        con.commit()
        return None
    authors = [r[0] for r in con.execute("SELECT a.name FROM authors a JOIN book_authors ba ON ba.author_id=a.id "
                                         "WHERE ba.book_id=? ORDER BY ba.pos", (book_id,))]
    book = Book(b["title"], b["subtitle"], authors)
    isbn = core.normalize_isbn(b["isbn"]) if b["isbn"] else None   # older stored data may still be an ISBN-10
    token = token or ebay_token()
    results = []
    if isbn:
        results.append(("isbn", ebay_search(token, gtin=isbn)))
    if not b["exact_edition"] and book.core:
        if results and pause > 0:
            time.sleep(pause)
        results.append(("title", ebay_search(token, q=book.query(), category_ids=EBAY_BOOKS_CATEGORY)))
    best = best_offer(results, book) or dict.fromkeys(OFFER_FIELDS)
    cols = ", ".join(OFFER_FIELDS)
    # INSERT ... SELECT ... WHERE EXISTS: a book that left Wanted while eBay was asked leaves nothing behind
    con.execute(f"INSERT INTO want_offers (book_id, {cols}, checked_at) "
                f"SELECT ?, {', '.join('?' * len(OFFER_FIELDS))}, ? "
                f"WHERE EXISTS (SELECT 1 FROM books WHERE id=? AND status='wanted' AND target_cents IS NOT NULL) "
                f"ON CONFLICT(book_id) DO UPDATE SET {', '.join(f'{c}=excluded.{c}' for c in OFFER_FIELDS)}, "
                f"checked_at=excluded.checked_at",
                (book_id, *(best[c] for c in OFFER_FIELDS), now_iso(), book_id))
    con.commit()
    notify_price_drop(con, b, authors, best, background)
    return get_offer(con, book_id, b["target_cents"])


# ----------------------------------------------------------------------------- the notification
def _host(url):
    try:
        return urllib.parse.urlsplit(url).hostname or "?"
    except ValueError:
        return "?"


def post_price_drop(payload):
    """POST `payload` as JSON to HA_PRICE_WEBHOOK_URL and wait up to HA_PRICE_TIMEOUT seconds. True on a 2xx answer;
    False, after exactly one warning that names the host and the kind of failure (a status or an exception class,
    never the URL or str(exc), both of which can echo the webhook id), on any other outcome. False and silent when
    the setting is empty. Never raises."""
    url = HA_PRICE_WEBHOOK_URL
    if not url:
        return False
    host = _host(url)
    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": core.UA})
        with urllib.request.urlopen(req, timeout=HA_PRICE_TIMEOUT) as resp:
            status = getattr(resp, "status", 200)
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            e.close()
        except Exception:  # noqa: BLE001 - closing is best effort
            pass
    except Exception as e:  # noqa: BLE001 - unreachable, timeout, a bad URL: all one answer
        core.app.logger.warning("Price watch: Home Assistant (host %s) failed: %s", host, type(e).__name__)
        return False
    if not 200 <= status < 300:
        core.app.logger.warning("Price watch: Home Assistant (host %s) answered HTTP %s", host, status)
        return False
    return True


def _record_notified(con, book_id, item_id, total_cents):
    """Remember that this listing was announced at this total (keeping the lowest total ever sent for it). INSERT ...
    SELECT ... WHERE EXISTS: a book deleted while Home Assistant was asked leaves nothing behind. Commits."""
    con.execute("INSERT INTO want_notified (book_id, item_id, total_cents, notified_at) "
                "SELECT ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM books WHERE id=?) "
                "ON CONFLICT(book_id, item_id) DO UPDATE SET "
                "total_cents=min(want_notified.total_cents, excluded.total_cents), notified_at=excluded.notified_at",
                (book_id, item_id, total_cents, now_iso(), book_id))
    con.commit()


def _spawn(fn):
    """Run `fn` in a short daemon thread (a save must not wait on Home Assistant). Tests replace this."""
    threading.Thread(target=fn, name="price-notify", daemon=True).start()


def notify_price_drop(con, b, authors, best, background=False):
    """Tell Home Assistant about `best` (the stored listing of book row `b`) once per deal (spec §5): when its total is
    at or under the target and this listing has not been sent at this total or lower. Recorded in want_notified only
    after a 2xx answer, so a failed POST is tried again by the next check (decision 16). Empty webhook: nothing sent,
    nothing recorded. Never raises: whatever goes wrong is one warning with a status or an exception class. The
    nightly job waits for the answer; a save (`background`) posts and records from a thread with its own
    connection."""
    if not HA_PRICE_WEBHOOK_URL or best["item_id"] is None or best["total_cents"] > b["target_cents"]:
        return
    try:
        sent = con.execute("SELECT total_cents FROM want_notified WHERE book_id=? AND item_id=?",
                           (b["id"], best["item_id"])).fetchone()
        if sent is not None and sent[0] <= best["total_cents"]:
            return
        isbn = core.normalize_isbn(b["isbn"]) if b["isbn"] else None
        payload = {"event": "cookbooks_price_drop", "title": b["title"], "authors": list(authors),
                   "book_uid": b["uid"], "isbn": isbn, "target_price": _dollars(b["target_cents"]),
                   "total_price": _dollars(best["total_cents"]), "item_price": _dollars(best["item_cents"]),
                   "shipping_price": _dollars(best["shipping_cents"]), "condition": best["condition"],
                   "ships_from": best["ships_from"], "match": best["source"], "listing_title": best["listing_title"],
                   "url": best["url"]}
        book_id, item_id, total = b["id"], best["item_id"], best["total_cents"]
        if not background:
            if post_price_drop(payload):
                _record_notified(con, book_id, item_id, total)
            return

        def send():
            own = None
            try:
                if post_price_drop(payload):
                    own = core.connect()
                    _record_notified(own, book_id, item_id, total)
            except Exception as e:  # noqa: BLE001 - nothing to raise to: a warning with the class only
                core.app.logger.warning("Price watch: the notification for book %s was not recorded: %s",
                                        book_id, type(e).__name__)
            finally:
                if own is not None:
                    own.close()
        _spawn(send)
    except Exception as e:  # noqa: BLE001 - the listing is stored; a notification problem must not fail the check
        con.rollback()
        core.app.logger.warning("Price watch: the notification for book %s was not sent: %s", b["id"], type(e).__name__)


# ----------------------------------------------------------------------------- the nightly run
def stamp():
    return datetime.datetime.now().isoformat(timespec="seconds")


def nightly(con, pause=NIGHTLY_PAUSE, out=None):
    """Check every watched book, oldest check first, with one token. Prints one line per run (counts only) and one
    per book eBay could not answer (id, status, errorId). A refused key or a used-up quota ends the run early.
    Never raises for eBay's sake. Returns the counts."""
    out = out or sys.stdout
    removed = cleanup(con)
    con.commit()
    if not ebay_configured():
        print(f"[{stamp()}] check-prices: eBay is not set up; nothing checked.", file=out)
        return {"checked": 0, "found": 0, "empty": 0, "errors": 0, "removed": removed}
    ids = watched_ids(con)
    found = empty = errors = 0
    stopped = None
    if ids:
        try:
            token = ebay_token()
        except PriceError as e:
            print(f"[{stamp()}] check-prices: stopped: {e.message}.", file=out)
            return {"checked": 0, "found": 0, "empty": 0, "errors": 1, "removed": removed, "stopped": e.reason}
        for i, book_id in enumerate(ids):
            if i and pause > 0:
                time.sleep(pause)
            try:
                offer = check_book(con, book_id, token, pause=pause)
                if offer and offer["found"]:
                    found += 1
                else:
                    empty += 1
            except PriceError as e:
                con.rollback()
                errors += 1
                print(f"[{stamp()}] check-prices: book {book_id}: {e.message}", file=out)
                if e.reason in ("auth", "rate_limited"):   # every later search would fail the same way
                    stopped = e.reason
                    break
            except Exception as e:  # noqa: BLE001 - one bad book must not end the run
                con.rollback()
                errors += 1
                print(f"[{stamp()}] check-prices: book {book_id}: {type(e).__name__}", file=out)
    tail = f"; stopped early ({stopped})" if stopped else ""
    print(f"[{stamp()}] check-prices: {found + empty} checked, {found} with a listing, {empty} with none, "
          f"{errors} errors, {removed} stale removed{tail}.", file=out)
    return {"checked": found + empty, "found": found, "empty": empty, "errors": errors, "removed": removed,
            "stopped": stopped}


def main(argv):
    if argv != ["--nightly"]:
        print("usage: python3 -m prices --nightly", file=sys.stderr)
        return 2
    con = core.connect()
    try:
        nightly(con)
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    import prices as _real   # the module app.py imported, so there is one token cache and one set of settings
    sys.exit(_real.main(sys.argv[1:]))
