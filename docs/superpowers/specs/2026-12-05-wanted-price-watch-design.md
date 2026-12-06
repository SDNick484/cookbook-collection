# Wanted price watch (eBay): design

**Date:** 2026-12-05
**Repo:** `SDNick484/cookbook-collection`, `main` @ `3bd4962` (after #32, deploys through ha-deploy's release mode)
**Size:** one feature in three PRs, each shippable on its own (§9)
**Status:** Approved in conversation (built through the issue queue)
**Ported from:** Matinee's wish list price watch (`SDNick484/matinee`, PRs #106 to #108; design
`docs/superpowers/specs/2026-11-27-wishlist-price-watch-design.md`, code `prices.py`, `ops/check_prices.py`). Read
those first: this document says what is the same and spells out only what differs for books.

---

## 1. Intent

The cookbook app already has a Wanted list (`wanted.py`, PRs #28 and #29): editor-only, with a list price, release
date, buy link and priority on each wanted book. The owner wants to be told when a cookbook on the list is listed **at or
under a target price** (the owner). This brings over the price watch Matinee already has: a target price on a wanted
book, a daily eBay check, the cheapest matching listing on the Wanted list, and a Home Assistant notification once
per deal.

The owner is "generally flexible" about editions (the owner): any edition of the book counts, with a per-book switch to watch
only the saved ISBN (the owner).

### Goals

- A target price, shipping included, on a wanted book.
- A per-book "this edition only" switch, off by default.
- A daily eBay check of every wanted book that has a target, and a check of one book when its target is saved.
- The Wanted list shows, per watched book, the cheapest matching listing whether or not it meets the target.
- A Home Assistant notification when a listing is at or under the target, once per deal.

### Non-goals

- Any source other than eBay (same reasoning as Matinee §1: no free, scriptable source for the stores that matter).
- Price history, charts, "lowest ever"; auctions; buying from inside the app.
- Email or any channel but Home Assistant.
- Watching books that are not `status='wanted'`.
- Currency conversion: targets and listings are US dollars only.

### Anti-goals (fails even if it technically works)

- Notifying every morning about the same listing.
- A price that leaves out shipping.
- A target or a listing on any public route or the public MCP. They are editor-only, like the rest of Wanted, and
  also go to the family wish list app through the existing Wanted seam (decision 19). The ZIP code goes nowhere.
- The eBay secret, the webhook URL or the ZIP in a log line, an error message, `g.auth_reason` or a response.
- A new runtime dependency. Standard library `urllib` only.
- The nightly job failing loudly, or blocking backups, when eBay is down or the key is missing.
- Alerting on a study guide, a summary, an ebook, or an empty dust jacket.

## 2. Decisions

| # | Topic | Decision | Whose |
|---|---|---|---|
| 1 | What it does | Notify when a wanted book is listed at or under a target price | owner |
| 2 | Edition | Any edition counts by default | owner |
| 3 | Exact edition | A per-book "this edition only" switch, off by default | owner ("Sure" to the offer) |
| 4 | Source | eBay Browse API only, the same free developer keyset the owner uses for Matinee | my call |
| 5 | Price compared | Item plus shipping, US dollars, Buy It Now only, US item location | my call (as Matinee) |
| 6 | Condition | New and used both count; "For parts or not working" (`conditionId` 7000) never does | my call |
| 7 | Frequency | Nightly, plus a check of one book when its target or edition switch changes | my call (as Matinee) |
| 8 | Repeat alerts | Once per deal: per book, remember every eBay item id notified and the lowest total notified for it (Matinee §5 unchanged) | my call |
| 9 | Notification | Home Assistant webhook, its own setting `HA_PRICE_WEBHOOK_URL`, not the `app-ops` health webhook | my call |
| 10 | Upcoming books | A target can be set on an unreleased book, but it is not searched until `wanted.is_released(release_date, today)` | my call |
| 11 | Existing `price_cents` | Stays the list price. The target is a separate field | my call |
| 12 | Currency | A target is USD only. A book whose `price_currency` is not USD can still have a USD target; the form says "US dollars" | my call |
| 13 | Book with no ISBN | Title search only; "this edition only" cannot be switched on (400, and the UI disables it) | my call |
| 14 | A book leaves Wanted (Bought it, a status edit, an undo, `importer --replace`) | No hook per path. The check, the nightly job and the payloads look only at `status='wanted'` books, and the nightly run deletes `want_offers` rows whose book is no longer wanted. `want_notified` rows stay as long as the book row exists (cascade on delete), so undoing a mistaken Bought it never re-alerts the same listing. The target column stays on the row | my call (builder check) |
| 15 | Change history | `target_cents` and `exact_edition` are books columns, so `changes.Recorder` snapshots pick them up on their own. Offers and notified rows are derived data and are not recorded, like covers | my call |
| 16 | Failed notification | Not recorded as notified; the next check tries again | my call (as Matinee) |
| 17 | `target_price` left out of a save | Kept as it was; only an explicit empty value or null clears it | my call (as Matinee) |
| 18 | Fixtures | Recorded once, live, with the owner's production key, at the start of PR 2; error fixtures written by hand from Matinee's recorded shapes | my call; the owner supplies the key |
| 19 | Family wish list seam | `target_price`, `exact_edition`, `offer` and the top-level `prices` object are added to `GET /admin/api/wanted`, which the wish list app reads (`docs/seam.md`, "Wanted books"). Fields are only added, never changed; `docs/seam.md` documents each, and the `seam-contract` CI job must pass | owner |
| 20 | "This edition only" and the ISBN | Validated in the save route against the ISBN the book will have after the save (sent or stored), not in `clean_fields` alone. Saving a book with its ISBN removed turns the switch off | my call (builder check) |

## 3. What the editor sees

Editor-only throughout.

### 3.1 Book form, Wanted fieldset

Two new fields after Price/Currency in the Wanted fieldset (`static/app.js`, `WANT_KEYS`):

- **Target price, with shipping (US $)**, a dollar amount. Hint: "Leave blank to keep it on the list without
  watching eBay."
- **This edition only** checkbox. Hint: "Only listings for ISBN 9780…". Disabled with "Needs an ISBN" when the book
  has none.

### 3.2 Wanted list

Under the heading: "Prices from eBay, checked <when>." (omitted when eBay is not configured). Each row with a
target gains a price box, the same states as Matinee §3.2:

- **At or under target** (highlighted): `$18.45 with shipping · at or under your $20`, then the listing title in
  quotes and its condition, then `$14.50 + $3.95 shipping · ships from ZIP 937** · View on eBay ›`.
- **Above target:** `$26.10 with shipping · target $20` and the same two lines.
- **Target set, nothing found:** `No listings found · target $20`.
- **Target set, not checked yet:** `Target $20 · not checked yet`.
- **Target set, not out yet:** `Target $20 · watched from <release date>`.
- **No target:** no price box (unlike Matinee, no "Set one ›" nudge: most wanted cookbooks are bought new at list
  price, and the nudge would crowd the list). *my call*

"View on eBay" opens a new tab (`rel="noopener noreferrer"`). The listing URL must be `https://www.ebay.com/` or the
price box shows no link. 44 px tap targets, no horizontal scroll at 360 and 412 px. A Wanted sort "Deals first"
(at-or-under-target first, then by how far under) is added to `WANTED_SORTS`. *my call*

### 3.3 Book detail (editor)

The Wanted details block shows the same price box.

### 3.4 Notification

Home Assistant receives an event (§6); its automation builds the phone notification. The example automation in the
docs produces:

> **Cookbooks · Salt, Fat, Acid, Heat is $18.45**
> Your target is $20. Very Good. $14.50 + $3.95 shipping, ships from ZIP 937**.
> "Salt Fat Acid Heat by Samin Nosrat Hardcover 2017" (tap opens the listing)

## 4. Finding the listing

New route-free module `prices.py` (added to `deploy/release-files` and imported at the bottom of `app.py`, before or after `wanted`; its `migrate(con)` runs after `wanted.migrate`). Port Matinee's token handling,
HTTP and error handling, money parsing and logging rules as they are; the search and the filter differ.

**Token.** Unchanged from Matinee: client credentials, scope `https://api.ebay.com/oauth/api_scope`, reused until a
minute before `expires_in`. With `gunicorn --workers 2` there is no shared process memory between requests, so the
token is cached per worker (like `_signing_key`), which is fine: it is a cache, not state. The nightly job gets its
own.

**Searches.** Per watched book, one or two `item_summary/search` calls, each with
`filter=buyingOptions:{FIXED_PRICE},itemLocationCountry:US`, `X-EBAY-C-MARKETPLACE-ID: EBAY_US`, the ZIP context
header when `EBAY_SHIP_ZIP` is set, `sort=price`, `limit=100`:

1. **ISBN search**, when the book has an ISBN: `gtin=<ISBN-13>` (convert an ISBN-10). No title filter is applied to
   these results beyond the junk rules below: a product-code match is the edition.
2. **Title search**, unless "this edition only" is on: `q` = the title (without the subtitle) plus the first
   author's surname, `category_ids=267` (Books). Verify the category id against the recorded response; stop and
   report if eBay files cookbooks somewhere this misses.

**Filter (title search).** A result is a match when all hold:

- Not a variation listing (`itemGroupType` set).
- The book's title appears as a phrase, folded with `app.fold()`, punctuation ignored, a leading "The", "A" or "An"
  optional. Port Matinee's phrase and boundary rules, but the "after" words become book words (`hardcover`,
  `paperback`, `hc`, `pb`, `book`, `cookbook`, `edition`, `by`, a year, punctuation). "Salt Fat Acid Heat" matches
  "Salt, Fat, Acid, Heat: Mastering the Elements…" and not "Salt Fat Acid Heat Workbook".
- The first author's surname appears in the listing title (folded). Many listings name the author; ones that do not
  are dropped, which is the price of not alerting on the wrong book. *my call*
- None of a blocklist (folded, whole words): `summary`, `study guide`, `workbook`, `journal`, `notebook`, `pdf`,
  `ebook`, `e-book`, `digital`, `kindle`, `audiobook`, `audio cd`, `cd`, `dust jacket only`, `jacket only`, `dj only`,
  `lot of`, `lot`, `bundle`, `set of`, `poster`, `bookmark`, `signed bookplate`. Extend it from the recorded fixture.
  "Signed" itself is allowed.

**Both searches.** Drop `conditionId` 7000, non-USD prices, unknown shipping, and URLs not on `www.ebay.com`.

**Pick.** The lowest total (item plus shipping) across both searches; on a tie, the ISBN search's listing; then the
first returned.

## 5. When a notification is sent

Matinee §5, word for word, with "want" read as "wanted book" and keyed by `books.id`. Additionally: no notification
while the book is unreleased (it is not searched).

## 6. Data and interfaces

### Schema (additive, `migrate(con)`, safe on every start; `upgrade_path.py` gains a check for each)

- **PR 1:** `books.target_cents INTEGER CHECK (target_cents IS NULL OR target_cents > 0)` and
  `books.exact_edition INTEGER NOT NULL DEFAULT 0`, added to `wanted.COLS` (or alongside it) so they follow the
  same path as the other wanted fields. `.github/scripts/upgrade_path.py` lists the wanted columns by hand in
  `WANT_COLS`: add both there.
- **PR 2:** table `want_offers`, one row per watched book, `book_id` primary key referencing `books(id)` with
  `ON DELETE CASCADE`: `item_id`, `listing_title`, `url`, `item_cents`, `shipping_cents`, `total_cents`,
  `condition`, `ships_from`, `source` (`'isbn'` or `'title'`), `checked_at`. A check that finds nothing keeps the
  row with empty listing fields.
- **PR 3:** table `want_notified` (`book_id`, `item_id`, `total_cents`, `notified_at`, primary key
  `(book_id, item_id)`), cascade on delete.

Clearing the target, switching "this edition only", or changing the ISBN or title deletes the `want_offers` row
in the same save; a book leaving Wanted is handled by decision 14. Nothing new in `DATA_DIR` outside the database, so `ops/app-backup` already
covers it.

**Exports and importer.** `target_cents` and `exact_edition` travel in the JSON export like `price_cents` (they are
books columns) and the importer accepts them; `want_offers` and `want_notified` are not exported (derived data).
The CSV export has a fixed column list with no wanted columns and stays as it is. Bump `EXPORT_VERSION` only if the shape breaks
(it should not).

### Routes (all `@editor_required`)

- The existing book create/update routes accept `target_price` (dollars: `20`, `19.99`, `$20`) and
  `exact_edition` (boolean). The target is validated in `wanted.clean_fields`: greater than 0, at most 999.99, at
  most two decimals. `exact_edition` follows decision 20. 400 with a sentence otherwise.
- After a save where the target, `exact_edition`, ISBN or title changed, and eBay is configured, and the book is
  wanted and released, check that one book before responding. A failed check never fails the save. The check runs
  after `rec.finish()` and the save's `commit()`, in its own transaction, since it can take a few seconds and is
  not part of the recorded change.
- `GET /admin/api/wanted` gains `target_price`, `exact_edition` and `offer` (null, or the §3.2 fields plus
  `checked_at` and `meets_target`) per book, and a top-level `prices` object: whether eBay is configured and the
  newest `checked_at`. This route is the wish list seam (decision 19): add the keys to `docs/seam.md` in the PR
  that adds them to the payload.

### Nightly job

`deploy/check-prices.sh` (POSIX `sh`, shellcheck-clean), declared in `deploy/app.toml` as
`[[cron]] name = "check-prices", period = "daily", script = "deploy/check-prices.sh"`. ha-deploy installs it as
`/etc/periodic/daily/cookbooks-check-prices` and runs it from `/opt/cookbooks/current` as the `cookbooks` user
(ha-deploy `docs/contract.md`, `cron`). The script reads `/etc/conf.d/cookbooks` itself (mode 640, group
`cookbooks`, so the service user can), exits 0 at once when either eBay setting is empty, and runs
`python3 -m prices --nightly` from the app directory, working in both layouts (`current` when it exists, else
`/opt/cookbooks`, as CLAUDE.md "Deployment" requires). On a server without ha-deploy the installer installs the
same file under the same name, run as the `cookbooks` user; `deploy/rehearse.sh` (the CI `release` job) must still
pass, and the manifest change must keep the manifest tests green.

It exits 0 whenever it can open the database. One token per run, the oldest check first, a pause between
searches, one line per run appended to `/var/log/cookbooks.log` (counts only; that log is the service user's and
already rotated), one line per book eBay could not answer (book id, HTTP status, eBay `errorId`). A token failure
or a 429 ends the run with one line.

### Home Assistant event

POSTed to `HA_PRICE_WEBHOOK_URL` with the host only in logs, never the URL:

```json
{"event": "cookbooks_price_drop", "title": "Salt, Fat, Acid, Heat", "authors": ["Samin Nosrat"],
 "book_uid": "…", "isbn": "9781476753836", "target_price": 20.00, "total_price": 18.45, "item_price": 14.50,
 "shipping_price": 3.95, "condition": "Very Good", "ships_from": "ZIP 937**", "match": "isbn",
 "listing_title": "Salt Fat Acid Heat by Samin Nosrat Hardcover 2017", "url": "https://www.ebay.com/itm/…"}
```

Carries the book `uid`, not the reusable `id` (CLAUDE.md). From a request (check on save) the POST may run in a
short daemon thread; from the nightly job it is made directly and waited for.

### MCP

`list_wanted` (private) adds `target` and a compact `offer` (`total`, `meets_target`, `condition`, `url`) per book.
No write tool (Wanted has none today). `list_wanted` is already private-only and Ask already requires an editor.

## 7. Settings, privacy, hygiene

New settings, each added to the `export` line in `deploy/cookbooks.initd` and as an `add_setting` in the installer
(missing keys only), per CLAUDE.md:

| Setting | Default | Notes |
|---|---|---|
| `EBAY_CLIENT_ID` | empty | Either eBay setting empty = price watch off everywhere |
| `EBAY_CLIENT_SECRET` | empty | A secret. Never logged |
| `EBAY_SHIP_ZIP` | empty | Personal. Never logged or returned. Docs use `10001` |
| `HA_PRICE_WEBHOOK_URL` | empty | A secret. Empty = no notifications (PR 3) |

Privacy: everything here is editor-only (and the wish list seam, decision 19). Wanted books are already kept off
every public route by `IN_COLLECTION`; add one test that an anonymous client gets nothing from `/admin/api/wanted`
and that no public book payload carries `target_price`, `exact_edition` or `offer`.
`tests/test_security_headers.py` already covers new write routes. `tests/test_hygiene.py` must pass; fixtures are scrubbed of seller names, the
ZIP and anything else Matinee's fixture README lists.

Docs: a README section "Watching eBay prices" adapted from Matinee's `docs/price-watch.md` (getting a key, the
Marketplace Account Deletion exemption, settings with `vim /etc/conf.d/cookbooks` and
`rc-service cookbooks restart`, the nightly log line, how matching works, the HA event and an example automation).

## 8. Tests (no live network)

Fixtures in `tests/fixtures/ebay/`, recorded at the start of PR 2 with the owner's key, for two or three real cookbooks
(one well-known title with many editions and junk listings, such as *Salt, Fat, Acid, Heat*; one ISBN search; one
with no results), plus hand-written 429, 500, bad-token and token-failure answers.

Covered: target and `exact_edition` validation (including removing the ISBN); migrations and `upgrade_path.py`;
ISBN-10 to 13 for older stored data (`normalize_isbn` already stores ISBN-13 on save); the filter
(phrase, author, blocklist, parts condition) and the pick across both searches; "this edition only" skips the title
search; unreleased books are skipped; a book that left Wanted loses its offer but keeps its notified rows, and an undone
Bought it does not re-alert; notify-once across repeated checks, a price drop,
a new listing and a raised target; nothing sent with no webhook; the save still succeeds when the check fails;
secrets and ZIP absent from logs; editor-only everywhere; `test_int_params.py` still clean; a browser test (added to
`run-ui-tests.sh`) for the form fields and the price box at 412 px with no CSP violations.

## 9. PRs

A chain; each starts from `main` after the previous one merges.

1. **Target price.** `target_cents`, `exact_edition`, validation, the form fields, `target_price` in
   `/admin/api/wanted` and MCP `list_wanted`, the price box in its no-listing states.
2. **eBay check.** Record fixtures first (stop and ask the owner for the key in the environment). `prices.py`,
   `want_offers`, the three eBay settings, the check on save, `deploy/check-prices.sh` and its `[[cron]]` entry, offers in
   the API, MCP and UI, the README section.
3. **Notification.** `want_notified`, `HA_PRICE_WEBHOOK_URL`, the notify-once rule, the event, the HA docs.

**Stop and report, do not improvise,** if the recorded response changes the design rather than a field name: the
`gtin` search returns nothing for well-known ISBNs; most book listings come back without a shipping cost even with a
ZIP; cookbooks are not under category 267; or the author rule drops most real listings.

## 10. Left to the builder

- Names inside `prices.py`, column names beyond those above, the CSS.
- How much of Matinee's `prices.py` is copied versus rewritten (copy freely; it is the same owner, and there is no
  shared-library mechanism between these two apps).
- The pause between searches and the request timeout.
- Wording of hints, validation messages and the "checked <when>" line.
- Additions to the blocklist and book words that the recorded fixtures justify.
