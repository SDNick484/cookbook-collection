# Made before Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Editors record "made this before, roughly then, with this rating" on any recipe, several times per recipe, and those remembered cookings count wherever cooking history counts, showing a range ("2–5 yrs ago") instead of a made-up date.

**Architecture:** A new module `remembered.py` owns a `remembered` table and a `cookings` view (`cooked` UNION ALL remembered rows, with a `src` column). Readers that mean "made" or "rating" switch from `cooked` to `cookings`; readers about dated Dinner Log dinners stay on `cooked`. Every payload that carries a last-cooked date gains a sibling `*_label` field, set only when the latest cooking is a remembered one; the browser shows the label in place of the date, and MCP output replaces the date with the label.

**Tech Stack:** Python 3 / Flask / SQLite, vanilla JS SPA (`static/app.js`), pytest, Playwright browser tests.

**Spec:** `docs/superpowers/specs/2026-12-15-made-before-design.md`

## Global Constraints

- Ranges (key → chip label → days before today; `unknown` stores day NULL): `past_year` "Past year" 180; `1_2_years` "1–2 yrs" 548; `2_5_years` "2–5 yrs" 1278; `5_10_years` "5–10 yrs" 2738; `over_10_years` "10+ yrs" 4380; `unknown` "Don't know" NULL.
- Ratings: entered as stars 0.5–5 in halves, stored as integer 1–10 (`stars * 2`); NULL = unrated.
- Range shown for a day, worked out at read time from years ago = days / 365.25: < 1 "in the past year"; < 2 "1–2 yrs ago"; < 5 "2–5 yrs ago"; < 10 "5–10 yrs ago"; else "10+ yrs ago".
- Editor-only: anonymous callers (public pages, public MCP) see nothing of remembered cookings; public `cooked_count` stays Dinner Log only.
- "Dated" cookings are Dinner Log dinners (`cooked`) and the recipe's typed `recipes.last_made`; the stored day of a remembered cooking is never shown or returned by MCP.
- Dinner Log's Pick (`/admin/api/pick`): `times_cooked` and `best_rating` include remembered cookings; `last_cooked` is the last *dated* cooking. No change to Dinner Log or the seam.
- Excluded from remembered cookings (stay on `cooked`): the Stats `months` series, `dinners_from_books`, `dinners_last_year`, `books_cooked_from`, `dinnerlog_status`, `book_dinners`, the `linked` meal names in `pick`, `dl_link`, photo sync.
- Project rules from CLAUDE.md apply: new module in `deploy/release-files` and imported at the bottom of `app.py`; writes through `changes.Recorder`; `@editor_required` on every write; integer params via route converters/`arg_int`; no inline scripts/handlers (CSP); new browser test file listed in `.github/scripts/run-ui-tests.sh`; `upgrade_path.py` checks the new table.
- Shell/commits: branch `claude/cookbook-made-before`; commit identity per CLAUDE.md; no family names, hosts or IPs in code, tests or docs.

## Review Focus

1. A Dinner Log pull (`dinnerlog.rebuild_cooked`, which empties `cooked`) must leave remembered cookings untouched. Test in Task 1.
2. A recipe whose only cookings are "Don't know" shows "made 1×" with no "last", is not "never made", and does not stop its book being quiet. Test in Task 2.
3. When a Dinner Log dinner is newer than the newest remembered cooking, the real date shows and no label is sent; when the remembered one is newer, the label replaces it. Test in Task 2.
4. Double-tap on Save must not add two rows. The button is disabled while saving (`busy()`). Browser test in Task 6.
5. Undo in Recent changes of an add and of a remove restores exactly the previous set (bucket, day, rating). Test in Task 3.

---

### Task 1: The table, the view, and the range helpers

**Files:**
- Create: `remembered.py`
- Modify: `app.py` (bottom import list after `import dinnerlog`; `init_db` call after `dinnerlog.migrate(con)`), `deploy/release-files`, `.github/scripts/upgrade_path.py`, `CLAUDE.md` (Map row)
- Test: `tests/test_remembered.py`

**Interfaces:**
- Produces (all in `remembered.py`):
  - `BUCKETS: dict[str, tuple[str, int | None]]` — key → (chip label, days ago), in the order above.
  - `rating_from_stars(stars) -> int | None` — `None`/`""` → None; 0.5–5 in halves → `int(stars * 2)`; anything else raises `ValueError("Rating is 0.5–5 stars, in half stars")`.
  - `approx_day(bucket: str, today: date | None = None) -> str | None` — ISO day or None for `unknown`; unknown key raises `ValueError`.
  - `range_label(day: str, today: date | None = None) -> str` — the Global Constraints wording.
  - `last_label(last: str | None, last_dated: str | None, today=None) -> str | None` — `range_label(last)` when `last` is set and (`last_dated` is None or `last > last_dated`), else None.
  - SQL constant `COOKINGS = "cookings"` (the view name) and the view columns `recipe_id, book_id, day, rating, src` with `src` `'dl'` or `'memory'`.
  - `migrate(con)` creating:
    ```sql
    CREATE TABLE IF NOT EXISTS remembered (
      id INTEGER PRIMARY KEY,
      recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
      bucket TEXT NOT NULL, day TEXT, rating INTEGER,
      created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now')), created_by TEXT);
    CREATE INDEX IF NOT EXISTS remembered_recipe ON remembered(recipe_id);
    CREATE VIEW IF NOT EXISTS cookings AS
      SELECT recipe_id, book_id, day, rating, 'dl' AS src FROM cooked
      UNION ALL
      SELECT m.recipe_id, r.book_id, m.day, m.rating, 'memory' FROM remembered m JOIN recipes r ON r.id=m.recipe_id;
    ```

- [ ] **Step 1: Write failing tests** in `tests/test_remembered.py` (same header/env setup as `tests/test_insights.py`):
  - `test_approx_day_offsets`: with `today=date(2026,12,15)`, `approx_day("past_year")=="2026-06-18"`, `approx_day("over_10_years")=="2014-12-18"`, and every other key equals `(today - timedelta(days=offset)).isoformat()`, `approx_day("unknown") is None`, `approx_day("bogus")` raises.
  - `test_range_label_boundaries`: days 0, 364 → "in the past year"; 366 → "1–2 yrs ago"; 1278 → "2–5 yrs ago"; 2738 → "5–10 yrs ago"; 4380 → "10+ yrs ago"; and each bucket's `approx_day` labels as its own range on the day it is saved.
  - `test_last_label`: `last_label("2023-01-01", "2026-01-01") is None`; `last_label("2023-01-01", None) == "2–5 yrs ago"` (with a fixed today); `last_label(None, None) is None`.
  - `test_rating_from_stars`: 3.5 → 7, 0.5 → 1, 5 → 10, None → None; 0, 5.5, 3.3, "x" raise.
  - `test_pull_keeps_remembered`: insert a `remembered` row for a seeded recipe, call `dinnerlog.rebuild_cooked(con, force=True)`, row still there and present in `SELECT * FROM cookings WHERE src='memory'`.
  - `test_recipe_delete_cascades`: deleting the recipe removes its rows.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_remembered.py` — Expected: FAIL (no module `remembered`).
- [ ] **Step 3: Implement** `remembered.py` with the Interfaces above; add `remembered.py` to `deploy/release-files`; `import remembered  # noqa: E402,F401 — remembered cookings (made before)` right after `import dinnerlog` at the bottom of `app.py`; `remembered.migrate(con)` right after `dinnerlog.migrate(con)` in `init_db` (the view needs `cooked`). Add a check to `upgrade_path.py` that the upgraded database has table `remembered` and view `cookings`. Add a `remembered.py` row to the CLAUDE.md Map.
- [ ] **Step 4: Run** `python -m pytest -q tests/test_remembered.py tests/test_release_files.py` — Expected: PASS. Then `python3 .github/scripts/upgrade_path.py` — Expected: exits 0.
- [ ] **Step 5: Commit** `feat(remembered): table, cookings view and range helpers`.

### Task 2: Count remembered cookings in the readers

**Files:**
- Modify: `dinnerlog.py` (`cooked_by_recipe`, `cooked_by_book`, `cooked_stats_for`, `MADE_RECIPE`), `cook.py` (`PICK_HIST`, `PICK_LAST`, new `PICK_LAST_DATED`, `QUIET_BOOK`, `NEVER_COOKED_BOOK`, `books_by_dinners`, `shelf_check`, `stats` `top_recipes` and `cuisines`, `LIST_SQL`, `cook_rank` select, `suggest`, `pick`, the Cook route's recipe dict), `app.py` (`get_book` call of `cooked_by_recipe`)
- Test: `tests/test_remembered.py`, `tests/test_insights.py` (agreement test still passes), `tests/test_house.py`

**Interfaces:**
- Consumes: `remembered.COOKINGS`, `remembered.last_label`.
- Produces:
  - `dinnerlog.cooked_by_recipe(book_id, private)` (new required positional `private`): reads `cooked` when not private, `cookings` when private; private rows gain `cooked_last_label`.
  - `dinnerlog.cooked_by_book(ids)` and `cooked_stats_for(ids)` (editor-only callers): read `cookings`; each row gains `cooked_last_label`.
  - In `cook_rank` rows: `last_cooked` (any cooking, for ordering and rest days), `last_dated` (Dinner Log or typed `last_made` only), `last_label` (`remembered.last_label(last_cooked, last_dated)`).
  - Payload fields: Cook route `last_made_label`; `suggest` `cooked_last` + `cooked_last_label`; `LIST_SQL` rows `last_made_label`; `books_by_dinners` and `shelf_check.lapsed` rows `last_label`; `pick` sends `last_cooked = last_dated`.

- [ ] **Step 1: Write failing tests** in `tests/test_remembered.py` (use the `add_book`/`ago` helpers from test_insights; insert remembered rows directly, then commit):
  - `test_remembered_counts_as_made`: a recipe with one `2_5_years` row → editor `/admin/api/books/<id>` recipe has `made` true, `cooked_count == 1`, `cooked_last_label == "2–5 yrs ago"`; book `made_count` 1; the recipe is absent from `/admin/api/cook?mode=new`.
  - `test_unknown_only` (Review Focus 2): one `unknown` row → `cooked_count == 1`, no `cooked_last`, no `cooked_last_label`; book with only that still appears in `/admin/api/cook?mode=neglected`'s pool (it is quiet).
  - `test_dated_beats_older_memory` (Review Focus 3): Dinner Log dinner 10 days ago (via `dl_history.History`) plus a `5_10_years` row → `cooked_count == 2`, `cooked_last` is the real day, no label. And a `past_year` row with a dinner 400 days ago → label "in the past year".
  - `test_rating_averages`: Dinner Log rating 9 plus remembered rating 7 → `cooked_avg == 8.0`, and the recipe is on `/admin/api/highly-rated` with `last_made_label` set or not per the rule.
  - `test_pick_sends_only_dated_last`: recipe with only a remembered `past_year` rated 8 → `/admin/api/pick?mode=fav` (use a fixed seed) includes it with `times_cooked == 1`, `best_rating == 8`, `last_cooked is None`.
  - `test_stats_dinner_counts_exclude_memory`: adding remembered rows leaves `dinners_from_books`, `dinners_last_year`, `books_cooked_from` and `months` from `/admin/api/stats` unchanged; `top_books` / `shelf_check.lapsed` rows carry `last_label` when their latest is remembered.
  - In `tests/test_house.py`, extend `test_cooking_insights_are_editor_only` (or add `test_remembered_is_editor_only` beside it): snapshot the public responses that test already calls (`/api/books/<id>`, `/api/books/by-uid/<uid>`, `/api/books`, `/api/books?q=…`, and the anonymous MCP `get_book`, `search_books`, `search_recipes`), insert a remembered row for a public recipe, assert each is byte-identical after.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_remembered.py tests/test_house.py tests/test_insights.py` — Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** In `cook.py`:
  ```python
  PICK_HIST = ("LEFT JOIN (SELECT recipe_id, max(rating) AS best, max(day) AS last, "
               "max(CASE WHEN src='dl' THEN day END) AS last_dl, count(*) AS times, round(avg(rating), 1) AS avg "
               "FROM cookings WHERE recipe_id IS NOT NULL GROUP BY recipe_id) h ON h.recipe_id=r.id")
  PICK_LAST_DATED = "nullif(max(coalesce(h.last_dl, ''), coalesce(r.last_made, '')), '')"
  ```
  `QUIET_BOOK`, `NEVER_COOKED_BOOK`, `books_by_dinners`, `shelf_check`'s `lapsed` subquery, `top_recipes` (`count(c.recipe_id)` in place of `count(c.meal_id)`), `cuisines` and `LIST_SQL` read `cookings`; each place that returns a last date also returns its dated counterpart (`max(CASE WHEN src='dl' …)` combined with `max(last_made)` where the query already uses it) and sets the label in Python with `remembered.last_label`, dropping the helper column from the output. `dinnerlog.py` readers as in Interfaces; `MADE_RECIPE` uses `cookings`. Update `app.py`'s `get_book` to pass `private`.
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: PASS (whole suite; the Dinner Log, insights, pick and favorites tests must not change behaviour for data without remembered rows).
- [ ] **Step 5: Commit** `feat(remembered): count remembered cookings as cooking history`.

### Task 3: Editor routes, change history, merge, export and import

**Files:**
- Modify: `remembered.py` (routes and write helpers), `changes.py` (`recipe_state`, `fields`, `_write_doc`/restore, `FIELD`, `describe`), `eyb.py` (`merge_recipe`), `app.py` (`export_json`), `importer.py`
- Test: `tests/test_remembered.py`, `tests/test_changes.py`, `tests/test_import.py`, `tests/test_eyb.py`

**Interfaces:**
- Produces:
  - `remembered.entries(con, recipe_id) -> list[dict]` — newest first by `coalesce(day, '')` then id: `{"id", "bucket", "label", "stars", "created_at"}` where `label` is `range_label(day)` or "Date unknown" and `stars` is `rating / 2` or None. Never the day.
  - `remembered.add(con, recipe_id, bucket, stars, editor) -> int` and `remembered.remove(con, recipe_id, entry_id) -> bool`: each opens a `changes.Recorder(con, op="remembered")`, calls `rec.recipe(recipe_id)` before writing and `rec.finish()` after; caller commits. `add` raises `ValueError` with the plain message for a bad bucket or rating.
  - `GET /admin/api/recipes/<int:rid>/made-before` → `{"entries": [...], "recipe": {"cooked_count", "cooked_avg", "cooked_last", "cooked_last_label", "made": bool}}` (the row's made line, private view).
  - `POST /admin/api/recipes/<int:rid>/made-before` JSON `{"when": <bucket>, "stars": <0.5–5 | null>}` → same shape, 201; 400 `{"error": message}` via `make_err`; 404 for a missing recipe.
  - `DELETE /admin/api/recipes/<int:rid>/made-before/<int:mid>` → same shape, 200; 404 when the entry is not that recipe's.
  - All three `@editor_required`.
  - Change snapshot key `remembered`: list of `{"bucket", "day", "rating", "created_at", "created_by"}` ordered by id; `FIELD["remembered"] = "made before"`; `describe` for it: "remembered making it, 2–5 yrs ago" for one added, "removed a remembered cooking" for one removed (count-based like `lines`).
  - Export: each recipe gains `"made_before": [{"bucket", "day", "rating", "created_at"}]` only when non-empty. Importer: inserts them for a new recipe; for a reconciled recipe, adds those not already present (same bucket, day, rating); `--replace` replaces.

- [ ] **Step 1: Write failing tests:**
  - `tests/test_remembered.py::test_routes_round_trip`: POST `{"when":"2_5_years","stars":3.5}` → 201, one entry `label "2–5 yrs ago"`, `stars 3.5`, no `day` key anywhere in the JSON; POST `{"when":"unknown","stars":null}` → two entries; DELETE the first → one; `recipe.cooked_count` follows.
  - `test_routes_refuse_junk`: bad `when`, `stars` 6, `stars` 3.3 → 400 with the message; unknown recipe → 404; DELETE an entry id of another recipe → 404.
  - `tests/test_security_headers.py` already walks write routes for anonymous 401; confirm the new POST and DELETE appear (add them to its route list if it is explicit).
  - `tests/test_changes.py::test_remembered_undo` (Review Focus 5): add then undo → no rows; add two, remove one, undo the removal → both back with the same bucket/day/rating; the change summary reads "remembered making it".
  - `tests/test_eyb.py`: merging a garbled duplicate moves its remembered rows to the survivor.
  - `tests/test_import.py`: export → import into an empty DB keeps a recipe's `made_before`; importing the same file twice doesn't duplicate.
- [ ] **Step 2: Run** those tests — Expected: FAIL.
- [ ] **Step 3: Implement** per Interfaces. In `changes.py`, add `s["remembered"]` in `recipe_state`, `f["remembered"]` in `fields`, and restore it the way `lines`/`steps` are restored (delete then insert the snapshot's rows) in both the in-place write and `_restore_recipe`. In `eyb.merge_recipe`: `UPDATE remembered SET recipe_id=? WHERE recipe_id=?` before the source is deleted.
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: PASS, including `tests/test_int_params.py` and `tests/test_security_headers.py`.
- [ ] **Step 5: Commit** `feat(remembered): routes, undo, merge, export and import`.

### Task 4: MCP tool and labels in MCP output

**Files:**
- Modify: `mcp.py` (`TOOLS`, `WRITE_TOOLS`, `_recipe_out`, `_book_out`, `t_suggest`, `t_stats`), `remembered.py` (tool function)
- Test: `tests/test_remembered.py`, `tests/test_mcp_access.py`

**Interfaces:**
- Consumes: `remembered.add`, the `*_label` fields from Task 2.
- Produces:
  - Tool `log_made_before` (private_only, in `WRITE_TOOLS` with `{"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}`): arguments `recipe_id` (int) or `recipe_uid` (str), `when` (enum of the six bucket keys; description: "roughly how long ago; 'unknown' when you don't know"), optional `rating` (int 1–10). Returns `{"recipe": name, "book": title, "when": range label or "date unknown", "times_made": n}`.
  - Output rule: in `_recipe_out`, `_book_out`, `t_suggest` and `t_stats` (top_books, lapsed), when a row has a `*_label`, the date field holds the label string and the `*_label` key is dropped; otherwise output is unchanged.

- [ ] **Step 1: Write failing tests:**
  - `test_mcp_log_made_before`: with write access (follow `tests/test_mcp_access.py`'s setup for `MCP_WRITE=1` and a Bearer token), call it with `when="5_10_years", rating=8` → result text names the recipe and "5–10 yrs ago"; then private `get_recipe` shows `cooked_last == "5–10 yrs ago"` and no ISO date in the output.
  - In `tests/test_mcp_access.py`'s matrix, `log_made_before` is refused for public, `private` and URL-token callers like the other write tools (add it wherever the matrix lists write tools explicitly).
  - Ask never sees it: `tests/test_ask.py` already asserts Ask is offered nothing in `MC.WRITE_TOOLS`, so adding the tool to `WRITE_TOOLS` is what keeps it out; run that file.
- [ ] **Step 2: Run** them — Expected: FAIL.
- [ ] **Step 3: Implement** per Interfaces.
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(mcp): log_made_before, and ranges in place of approximate dates`.

### Task 5: Labels on every screen that shows a last-cooked date

**Files:**
- Modify: `static/app.js`
- Test: `tests/test_remembered_ui.py` (new), `.github/scripts/run-ui-tests.sh`

**Interfaces:**
- Consumes: the `*_label` fields from Task 2.
- Produces: `const lastText = (day, label) => label || fmtDay(day);` used at every last-cooked site: `recipeRow` (`cooked_last`), book header (`cooked_last`; text becomes "Cooked from N×, last …" without "(Dinner Log)"), Cook page (`last_made` / `last_made_label`), Favorites/Highly rated (`last_made` / `last_made_label`), Stats top books and Shelf check (`last` / `last_label`). The `r.last_made` typed-date line in `recipeRow` is unchanged.

- [ ] **Step 1: Write failing browser test** `tests/test_remembered_ui.py` (copy the fixture pattern from `tests/test_favorites_ui.py`; `pytest.importorskip("playwright.sync_api")`): seed a recipe with one remembered `2_5_years` row rated 7; open its book page; the row's text contains "made 1× · last 2–5 yrs ago · 7/10"; the book header contains "last 2–5 yrs ago" and not "Dinner Log"; the Favorites/Highly rated page shows "last 2–5 yrs ago". Add the file to the list in `.github/scripts/run-ui-tests.sh`.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_remembered_ui.py` — Expected: FAIL.
- [ ] **Step 3: Implement** `lastText` and switch each site.
- [ ] **Step 4: Run** `python -m pytest -q tests/test_remembered_ui.py tests/test_csp_browser.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(ui): show ranges in place of approximate dates`.

### Task 6: The ↺ button and panel

**Files:**
- Modify: `static/app.js` (`recipeRow`, the book page's row binding next to `bindFlags`), `static/style.css`
- Test: `tests/test_remembered_ui.py`

**Interfaces:**
- Consumes: the three routes from Task 3; `rateWidget(el, value, save)`, `starsHTML`, `busy`, `api`, `toast`, `esc`.
- Produces: in `recipeRow` (editors only), `<button class="mb" title="Made before" aria-label="Made before: ${esc(r.name)}">↺</button>` placed right after the 🍽 link; clicking opens `<div class="mbp">` directly after the row's `<li>` content (one open per page; opening another closes it). The panel: the entries list (each "label · N★" with a ✕ button `aria-label="Remove"`); six chip buttons (`aria-pressed`) with the chip labels; a `.stars.big` slider built like the book rating markup (around `app.js:621`) whose `save` callback only stores the chosen value locally; Cancel and Save. Save is disabled until a chip is picked, runs inside `busy()`, POSTs, re-renders the list and the row's `.extra` line from the response's `recipe`, and clears the form. Errors go to `toast(message)`.

- [ ] **Step 1: Write failing browser tests** in `tests/test_remembered_ui.py`:
  - `test_mark_made_before`: open a book, click the first row's ↺, Save is disabled; click "2–5 yrs", click the 4th star's right half (4 stars), Save → the panel lists "2–5 yrs ago · 4★" and the row reads "made 1× · last 2–5 yrs ago · 8/10".
  - `test_double_save_adds_one` (Review Focus 4): double-click Save → exactly one entry (check `GET …/made-before`).
  - `test_remove`: ✕ on an entry removes it and the row's made line disappears when none are left.
  - `test_one_panel_open`: opening ↺ on a second row closes the first.
  - `test_recipe_deleted_meanwhile`: delete the recipe through the API after opening the panel, Save → a toast with the error and no crash.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_remembered_ui.py` — Expected: the new tests FAIL.
- [ ] **Step 3: Implement** per Interfaces; styles for `.mbp`, chips and the list in `style.css` using the existing variables (`--accent`, `--muted`). No inline handlers.
- [ ] **Step 4: Run** `python -m pytest -q tests/test_remembered_ui.py tests/test_csp_browser.py tests/test_tap_targets.py tests/test_recipe_row.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(ui): mark a recipe made before from its book page`.

### Task 7: Docs and the full check run

**Files:**
- Modify: `README.md` (a short "Made before" section in the editor guide: what it is, the ranges, that it is editor-only and never sent to Dinner Log, the MCP tool)

- [ ] **Step 1: Write the README section.**
- [ ] **Step 2: Run the CI checks:** `python -m pytest -q`; `ruff check .`; `shellcheck --shell=sh installer/*.sh ops/* .github/scripts/*.sh deploy/*.sh`; `sh .github/scripts/run-ui-tests.sh`; `python3 .github/scripts/upgrade_path.py`; `gitleaks git --redact .`. Expected: all pass, no skips in the UI run.
- [ ] **Step 3: Privacy grep** of the branch diff for the names, LAN address prefix and home domain listed in the owner's global privacy rules. Expected: no hits.
- [ ] **Step 4: Commit** `docs: made before`.
