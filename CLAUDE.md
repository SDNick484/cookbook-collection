# Cookbook Collection: notes for Claude

Flask + SQLite cookbook catalog. A public catalog at `/`, an editor UI at `/admin` (behind Cloudflare Access),
and an MCP server at `/mcp`. README.md is the user-facing guide; this file is how to work on the code.

## Map
| File | What's in it |
|---|---|
| `app.py` | Core: schema + `init_db`, `connect()`/`db()`, `fold()` (accent/case folding, also an SQL function), FTS (`books_fts`, `recipes_fts`), auth (`editor_required`, `access_identity`, the per-worker Access key cache `_signing_key`), security headers (`CSP`, `security_headers`) and `/robots.txt`, books/recipes/facets API, covers (`store_cover` keeps one file in `COVER_DIR`; `/covers-small/<file>` makes a 240 px copy on first request in `DATA_DIR/covers-small`, outside what `app-backup` copies; unlink both through `cover_files`), index paste import (`parse_index`, `mark_duplicates`, `index_commit`), `PUBLIC_BOOKS`, `cuisine_condition()`, `env_int`/`local_midnight`, `/healthz` (deep check: database, both FTS tables, DATA_DIR; reports `deployed_commit()`) |
| `dinnerlog.py` | Dinner Log history: pulled over HTTP into `dl_meals` and `dl_photos` (`pull_history`, `fetch_dl_photo`), matched to books and recipes and rebuilt into `cooked` (`rebuild_cooked`: uid, then ids, then title + page + name), `ensure_synced()` starts background pulls under a DB lease (`try_lease`, `background_pull`). Also `cooked_by_book` / `cooked_by_recipe(book_id, private)` / `cooked_stats_for` / `made_by_book` / `MADE_RECIPE`: editor readers go through the `cookings` view (Dinner Log dinners plus remembered cookings) and return a `cooked_last_label` beside `cooked_last` (the range, set only when the latest cooking is a remembered one); anonymous callers (`private` false, `PUBLIC_RECIPE_COOKED`) read `cooked` only. `meta_get` / `meta_set` for the `meta` table, the `/admin/api/dinnerlog*` routes |
| `remembered.py` | Remembered cookings ("made before"): the `remembered` table (recipe, range `bucket`, approximate `day`, `rating` 0.5–10 in half steps, optional; cascades with the recipe, never touched by a Dinner Log pull) and the `cookings` view that unions it with `cooked` (`src` is `'dl'` or `'memory'`, so readers ask one question of both), `BUCKETS` (key, chip label, days ago), `approx_day`, `range_label` / `last_label` (a day shown as a range), `rating_from_stars`, `when_said`, `entries` / `entries_for` (a book page's `made_before`; `range` is the bucket an entry falls in today, `range_of`) / `add` / `remove` (`add` and `remove` record on a `changes.Recorder`; the MCP tool calls `add`) and the editor routes `/admin/api/recipes/<id>/made-before`. Included in the JSON export (`made_before` on a recipe), `importer._set_remembered` and the `changes.py` recipe snapshot (`remembered`). Never read by public paths. `migrate` runs right after `dinnerlog.migrate` because the view reads `cooked` |
| `cook.py` | `cook_rank` (reads the `cookings` view, so remembered cookings count as made, as times made and as ratings; rows carry `last_cooked` of any cooking, `last_dated` of Dinner Log dinners and the typed date only (what `/admin/api/pick` sends as `last_cooked`), and `last_label`, the range to show; the one ranking behind the Cook page `/admin/api/cook`, `/admin/api/suggest`, MCP `suggest_recipes` and Dinner Log's `/admin/api/pick`; those are thin wrappers, so change modes and ordering there; the seasonal boost is `SEASONS` / `SEASON_BOOST` / `in_season_for` (one query per call, results carry `in_season`); a new mode goes in `COOK_MODES`, `SUGGEST_MODES` and `PICK_MODES` unless it is deliberately missing from one), the collection stats and `shelf_check` (Stats → Shelf check, also in MCP `cooking_stats`), shelf (on loan) tracking, and `best_list` (More → Favorites, `recipes.favorite`, the ♥ set by hand; and Highly rated, `HIGH_RATING` or more: the recipe's own rating, else the average of its cookings, the order `PICK_BEST` and Best-rated use too). `QUIET_BOOK`, `NEVER_COOKED_BOOK`, `books_by_dinners` and `index_coverage` are the shared pieces: the neglected mode and Shelf check must name the same books. Stats and Shelf check rows (`lapsed`, `top_books`, `unrated_most_cooked`) carry `last_label` next to `last`, and `LIST_SQL` rows (Favorites, Highly rated) carry `last_made_label` next to `last_made`; the dinners-per-month series stays on `cooked` |
| `scan.py` | Photo index import (Claude API, background jobs in `photo_jobs`; whole-index scans are a parent row with one child per page, `scan_state` derives the status, `merge_pages` joins them, `pages_today` enforces `PHOTO_DAILY_LIMIT`), `messages_api` (the Claude API call, also used by Ask), `job_owner`/`owner_alive` (which process reads a job, and whether it still runs), `model_call` (one request, effort fallback), and the job helpers capture.py shares: `photo_slot`, `finish_job`, `child_jobs`, `PARENT_STATUSES`. The `ANTHROPIC_*` settings |
| `mcp.py` | MCP server (`TOOLS`, `WRITE_TOOLS`, `handle_rpc`, `run_tool`, access levels, token handling and log redaction; `log_made_before` is a write tool that calls `remembered.add`; `ranged()` swaps a `*_label` range in for a last-cooked date before a row goes to the model, so no approximate day is ever reported as fact) and `/admin/api/features` |
| `wishlist.py` | The family wish list link (adds a book to a person's list over localhost, remembers what was added) |
| `wanted.py` | Wanted books (`status='wanted'`): the five want columns (`COLS`, `migrate`), `clean_fields` (write validation), `release_start`/`is_released`/`today`, the Wanted list and Bought it routes |
| `prices.py` | The eBay price watch for wanted books (no routes): token (`ebay_token`, a per-worker cache), `ebay_search`, the filter (`Book`, `listing_matches`, `BLOCKLIST`, `BOOK_WORDS`), `best_offer`, the `want_offers` table, `check_book` (the one per-book check: the check on save and the nightly run both call it, and it returns the new offer), `watch_key`/`drop_stale_offer`/`check_after_save` (the save routes' hooks), `nightly` (`python3 -m prices --nightly`, run by `deploy/check-prices.sh`, the manifest's one `[[cron]]` job), and the notify-once rule: `notify_price_drop` (after `check_book` stores the offer; `want_notified` holds each announced `item_id` with the lowest total sent, recorded only after a 2xx from `post_price_drop`; a save passes `background=True` and `_spawn` posts from a daemon thread with its own connection, the nightly job waits). The `EBAY_*` settings and `HA_PRICE_WEBHOOK_URL`. Never logs the secret, `EBAY_SHIP_ZIP` or the webhook URL (a failure names the host and the exception class or status); tests serve `tests/fixtures/ebay` through a fake `urllib.request.urlopen` |
| `ask.py` | AI search: `POST /admin/api/ask`, `ask_log`, tool loop over `run_tool`, `show_results` hydration |
| `ingredients.py` | Ingredient tags and search hints, CSV/zip import, `resolve()`, `ranked()` search ranking |
| `eyb.py` | Eat Your Books import, merging garbled duplicate recipes |
| `photos.py` | Photos of cooked dishes; the gallery's named days (`photo_days`, `day_names`: a name is sent only with a day whose photos the caller can see; in the JSON export as `photo_days`); `sync_dl_photos` imports and reconciles photos shared from Dinner Log (`dl_file`, `dl_photo_skip`) |
| `online.py` | Recipes from websites (NYT Cooking): `books.kind='online'`, editor-only |
| `house.py` | House recipes: the one `books.kind='house'` book (`ensure_house_book`, after seeding), `books.visibility`, `recipe_details` / `recipe_ingredient_lines` / `recipe_steps`, `parse_quantity`, `parse_doc`/`save_doc`, read/write routes, `save_details` (the write for a recipe in any other book: touches it on a `Recorder`, sets `updated_at`, no lines and no steps removes the details; behind `PUT /admin/api/recipes/<id>/details`), `safe_return_url` (`RETURN_URL_ORIGINS`), `ROLLBACK_SQL` |
| `capture.py` | Start a house recipe from 1-4 photos or pasted text: a `photo_jobs` parent with `status='capture'` and a child per photo; `parse_reply` (the model's labelled lines, `_from_json` fallback), `parse_recipe_text` (pasted text with Ingredients/Method headings, no model), `merge` (photo order, section carry, `CONTINUED:`), `to_doc` (fields cut to `house.LIMITS`, then `house.parse_doc`), `call_claude`, attach/discard, `read_target` / `target_info` (where a draft is going) and the route that saves a new recipe in a book. Kept colour copies in `DATA_DIR/capture/<job>.<n>.jpg`, removed by `drop_job` or `sweep`. No schema |
| `digital.py` | A digital cookbook's file, and importing it. The reader is pure functions: `read_book` (PDF through poppler's `pdfinfo` and `pdftotext`, EPUB through the standard library; one section per page or document, each line with its book page where the file gives one), `DigitalError` (every refusal, worded for the editor), `chunks` / `Chunk` (deterministic pieces with a trailing `overlap`; `text` for the model, `starts_in_overlap`, `halves`). The file is untrusted: the limits are the constants at the top, sizes are counted while unpacking, nothing is extracted to disk, and the PDF tools run from an argument list with a timeout, memory and CPU limits, and no app environment. The import job (from "the import job" down): `start` (rows, limit), `run` (one thread, one chunk at a time: `read_chunk`, `call_claude`, `parse_recipes`), `merge_recipes`, `match` (index rows; pure), `save` (the one transaction), `state` (what the routes send), `fail`/`settle`, `main` (`python3 -m digital`). The suite needs `pdftotext` (`poppler-utils`); test files are built by `tests/digital_files.py` |
| `changes.py` | Change history and undo (More → Recent changes): the `changes` table (`migrate` prunes by `CHANGES_KEEP_DAYS`), snapshots (`book_state`/`recipe_state`/`location_state`, `fingerprint`, `diff`), `Recorder` (touch rows before a write, `created()` after an insert, `finish()` before the commit), `undo()` and its refusals (`Conflict`), `summarize()` (plain words), the editor-only routes `/admin/api/changes*` |
| `importer.py` | Loads the JSON export back in (`python3 -m importer`, also `import_data(con, data, ...)`): reconcile by uid, then ISBN, then title + first author; `--replace`, `--dry-run`, `--photos`. One transaction; needs `app.connect()` for `fold()`. `SKIP_SEED=1` stops `init_db` seeding an empty DB. No routes. Export carries `version` (`EXPORT_VERSION`, bump only for breaking shape changes; before 2, book ratings were out of 5 and the importer doubles them) |
| `static/` | Single-page app (`app.js`, `style.css`, `index.html`): one DOM for every size (a rail from 768px, a top bar below it and on the recipe page; `route()` sets `s-page`, `s-cook` or `s-recipe` on `body`), `theme.js` in the head sets `data-theme` on `<html>`, the only thing the CSS looks at for dark, so never write a `prefers-color-scheme` rule; a book page's recipe rows carry the stars and cooked-before ranges (`stripHTML`, `bindStrip`), row and book actions in `[data-menu]` popovers (`menuButton`, `bindMenus`), Ask as the `#askp` dialog, colours mixed from the few in `:root`, and the offline worker `sw.js` (served only at `/sw.js` by `service_worker()` in app.py; `render_service_worker()` fills in `VERSION` and `SHELL_ASSETS`; registered by `registerWorker()` after an editor's `me` succeeds) |
| `installer/` | `build.sh` -> `dist/setup-cookbooks.sh` (Alpine/OpenRC installer: `setup-head.sh` + base64 tarball of `deploy/release-files`, `README.md`, `tests`, the init script and, from a clean checkout, `COMMIT`). Also writes `/etc/logrotate.d/cookbooks` (only if absent) and installs `tzdata`. Where `/opt/cookbooks/current` exists (see Deployment) it leaves the app, the init script, and the running service alone |
| `deploy/` | Continuous deployment through ha-deploy's release mode (see Deployment): `app.toml` (the manifest), `release-files` (what the service needs at run time, one path per line; the one list both build scripts ship), `build.sh` (one release into `$HADEPLOY_OUT`), `cookbooks.initd` (the OpenRC script, installed as `/etc/init.d/cookbooks` by the installer and by the deployer), `rehearse.sh` (the CI `release` job) |
| `ops/` | `app-backup` (nightly snapshots; warns when images have no `BACKUP_TARGET`), `app-restore` (`--list`, `--dry-run`, restore), `app-health`, `app-notify`, all POSIX `sh` for BusyBox (no bash); `migrate-ops` moves files from older container-named paths. `tests/test_app_backup.py` and `test_app_restore.py` run the real scripts against a fake root through env overrides (`LIB_DIR`, `LOCAL_DIR`, `RC_SERVICE`, ...) and need the `sqlite3` CLI |
| `tests/` | pytest; each file sets `DATA_DIR` to a temp dir and seeds from `seed.json`. `test_scan.py` covers scans, merging and the page-number forms; `test_capture.py` the recipe reader; `test_changes.py` the change history (round trips, refusals, batches, retention, no leaks) |
| `.github/` | `workflows/ci.yml`: `pytest` (Alpine's python3 and the current stable Python), `alpine` (apk packages, then the real installer under OpenRC, on the production release and `latest`), `ui-tests`, `upgrade-path`, `seam-contract`, `shellcheck`, `ruff`, `gitleaks`, `release` (`deploy/rehearse.sh`). `scripts/`: `install-openrc-stub.sh`, `run-ui-tests.sh`, `upgrade_path.py`. `dependabot.yml`: one weekly PR each for actions and pip. Actions are pinned by commit SHA |
| `requirements-dev.txt`, `requirements-ui.txt`, `ruff.toml` | CI-only pins (production installs apk packages, so a bump never reaches a deployment) and the ruff config (E9 and F only; each per-file ignore says why) |

Modules register routes onto `app.app` and add their tables in a `migrate(con)` that `init_db` calls.

## Commands
```sh
python -m pytest -q                      # full suite, ~10 s
sh installer/build.sh                    # -> dist/setup-cookbooks.sh
for f in installer/*.sh ops/* .github/scripts/*.sh deploy/*.sh deploy/*.initd; do sh -n "$f"; done   # one file per `sh -n`: it only parses the first
DATA_DIR=$(mktemp -d) LAN_EDIT=1 python3 app.py   # local server on :8767; /admin edits from localhost
```
The checks CI runs (see README, "Checks"):
```sh
ruff check .                              # E9 + F only; config in ruff.toml
shellcheck --shell=sh installer/*.sh ops/* .github/scripts/*.sh deploy/*.sh
docker run --rm -v "$PWD:/src:ro" alpine:3.24 sh /src/deploy/rehearse.sh   # the `release` job; tests committed HEAD, needs a plain clone (not a worktree)
sh .github/scripts/run-ui-tests.sh        # browser tests; fails on any skip (PYTHON=python3 to pick the interpreter)
python3 .github/scripts/upgrade_path.py   # database from b25b194 -> current code; needs full git history
gitleaks git --redact .                   # secrets in the history
```
Chromium for Playwright checks: `/opt/pw-browsers/chromium-*/chrome-linux/chrome` (cloud sessions).

## Conventions
- `static/index.html` links `/static/app.js` and `/static/style.css` without a version: `render_index()` adds `?v=<content hash>` at
  startup and those URLs are served `immutable` for a year (the page itself is `no-cache` with an ETag). Don't hand-write a
  `?v=`. A new asset file that the page links must be added to `ASSET_FILES` in `app.py`.
- A new top-level module must be added to `deploy/release-files` (the one list `installer/build.sh` and `deploy/build.sh`
  both copy; neither script names files itself, and `tests/test_release_files.py` fails on a missing module) and imported at the bottom of `app.py`.
  Route registration follows that import order and `init_db` runs each module's `migrate(con)` in the order it lists them,
  so add to both at the place you want. Call another module's functions module-qualified (`dinnerlog.ensure_synced()`),
  and make tests patch the module that defines the name (`monkeypatch.setattr(scan, "call_claude", ...)`): patching a
  `from x import y` copy leaves the real function in place.
- A new env var must be added to the `export` line in `deploy/cookbooks.initd` (and as an `add_setting` in
  `installer/setup-head.sh`), or the service never sees it.
  `TZ` is the exception: it is exported on its own line only when non-empty, because an empty `TZ` means UTC and
  overrides `/etc/localtime`. It sets when `local_midnight()` (the Ask and photo daily limits) falls; the default is
  the machine's zone, which is UTC on a stock Alpine install.
- `/healthz` is public and unauthenticated. It returns only `ok`, `fts`, `commit` and, on failure, a short `reason`
  (`db`, `fts`, `data-dir`) with 503; exception text goes to the log, never the response. It must not write
  (a public probe must not make the app touch the disk). `ops/app-health` only looks at the status code.
  `commit` is the first line of `COMMIT` beside `app.py`, read on every request, and null unless it is 40 lowercase
  hex characters: the deployer compares it with what it deployed, so never cache it or bake it in.
- The installer never overwrites a file the owner may have edited: `/etc/conf.d/*` only gains missing keys,
  `/etc/logrotate.d/cookbooks` is written only when absent. New ops files follow the same rule.
- Production runs gunicorn with `--workers 2`: no state in process memory between requests (use the DB).
  Long work (> ~90 s, Cloudflare's limit) goes in a background thread with a DB row the browser polls.
- Recipe text goes through `clean()`; comparisons go through `fold()`. Write recipes only through the app,
  since the FTS triggers call `fold()`.
- Anonymous reads filter with `PUBLIC_BOOKS` (SQL, alias `b`) or `book_public(row)`: an allow-list of kinds (NULL
  cookbooks, `'house'`) AND `visibility='public'`. `kind='online'` is never public. Every new read path (route, MCP
  tool, count) needs one of the two, and a test in `tests/test_house.py`. "How many cookbooks" counts use `COOKBOOKS`.
  `PUBLIC_BOOKS` and `COOKBOOKS` also exclude `status='wanted'` (`IN_COLLECTION`); editor lists of the collection
  add `IN_COLLECTION` themselves (see wanted.py).
- A recipe's details (`recipe_details`, `recipe_ingredient_lines`, `recipe_steps`) are public only when its book is the
  house book and public: `PUBLIC_DETAILS` (SQL, alias `b`) or `details_public(row)`. For any other book they are the
  publisher's text, so anonymous callers (the public MCP included) get the index entry and no trace of them: not in a
  search match, its `match` text or ranking, a count, or `has_detail`. Readers go through `house.recipe_full`,
  `house.detail_ids` and `ingredients.lines_from`, which take the caller's `private` (required where it's a keyword).
- `books.digital` (the file we hold of a book; `DIGITAL_KINDS` in app.py is the one list of values) is editor-only: never in
  `PUBLIC_BOOK`, a public facet or filter, or the public MCP.
- Editor-only cooking history (`made_count`, a recipe's `made`, `shelf_check`) is added only inside `private` branches, never to `book_dicts` or the public recipe fields; `PUBLIC_RECIPE_COOKED` stays the whole public view of it. "Made" has one definition (`dinnerlog.MADE_RECIPE`, the complement of `cook.NEVER_MADE`); `tests/test_insights.py` checks they agree and `tests/test_house.py::test_cooking_insights_are_editor_only` checks nothing leaks.
- `recipe_ingredients` is the EYB tag table; a recipe's own lines are `recipe_ingredient_lines`. House recipes carry
  details from creation; a recipe in an ordinary or online book gains them from an editor (`house.save_details`, which touches
  the recipe on a `Recorder` and handles clearing) or an import, and is then editor-only.
- `books.uid` / `recipes.uid` are the stable public ids (triggers fill them on insert; `id` is a reusable rowid).
  Anything stored outside this database, or sent to Dinner Log, should carry the uid.
- MCP tools: add to `TOOLS` in mcp.py as (name, private_only, fn, description, schema); writes go in
  `WRITE_TOOLS` and are private-only. Keep tool output compact: it stays in the assistant's context.
- MCP access (`mcp_auth`): public, `private` (read tools) or `write`. `WRITE_TOOLS` need `MCP_WRITE=1` *and* a Bearer
  header token; a `/mcp/<token>` path token is never more than `private`, and `MCP_URL_TOKEN=0` refuses it.
  `MCP_TOKEN` is comma-separated (rotation); `token_ok()` compares every candidate with no early exit. A wrong token
  is refused, never downgraded to public. Never log a token. `tests/test_mcp_access.py` holds the full matrix.
- Ask (`ask.py`) reuses `run_tool()`; it must never be offered `WRITE_TOOLS`. `run_tool`/`handle_rpc` take
  `write=False` by default, and Ask never passes it.
- Tests: commit the test's own connection before calling the app, or SQLite reports "database is locked".
- Photo jobs: never call Claude from tests (monkeypatch `call_claude` or `messages_api`; for capture, `capture.call_claude`). A scan page's thread waits on
  `_photo_sem` as `queued` and only becomes `running` (with `started`) when it gets a slot; stale checks use `started`.
  Finished jobs are deleted after `PHOTO_JOB_KEEP`; it must stay >= a day because `pages_today()` counts them.
  A new kind of parent row goes in `PARENT_STATUSES` (never counted, never served by `/index/photo/<id>`).
  `photo_jobs.owner` names the process reading a job (`scan.job_owner`: a byte of `DATA_DIR/.jobs.lock` it holds a
  POSIX lock on, so never open and close that file anywhere else). Every process that imports `app` runs the startup
  step, the importer and the nightly price check included, so it may only end jobs whose owner is not alive.
- Digital imports (digital.py): tests patch `digital.call_claude` and `digital._spawn`. The parent row (`status='digital'`)
  is running while `error` is NULL and its `rows` JSON has no `counts`; a child is a chunk, with a result and never
  its text. `reused` and `unsent` chunks cost no call and aren't counted (`UNSENT_STATUSES`). Nothing is written to
  the catalog until every chunk is read; `save` re-checks the job and the book (by uid) under `BEGIN IMMEDIATE`, and
  no model call runs inside it. `recipe_details.updated_at` with microseconds marks details an import wrote: any other
  stamp is an editor's and is never overwritten, so nothing else may write one with a fraction.
- Recipe capture: the draft is never written to the recipe tables; the editor saves it through the ordinary house
  routes, or, when the job has a target (`recipe_id` or `book_id` on the start request, kept in the parent row's `rows`
  as `{"target": ...}` and looked up again by `target_info` on every poll), through `PUT /admin/api/recipes/<id>/details`
  (a recipe in any non-house book that is not wanted) or `POST /admin/api/books/<id>/recipes/details` (a new recipe in an
  ordinary cookbook that is not wanted: one transaction for the row, its `rec.created` and `house.save_details`, refused
  with no ingredient or step). Those two routes do not read the job: the draft lives in the browser, and a deleted
  recipe or book is a 404 with the form left as typed. A job with a target keeps no photo copies (nothing of another
  book's page is stored) and `attach` refuses it. Where the draft's name differs, the recipe keeps its own. Model output is data: `capture.plain()` and `to_doc()` before anything else sees it, `esc()` in the browser.
  Discarding a capture keeps its child rows (blanked) so `PHOTO_DAILY_LIMIT` can't be reset by discarding.
- Dinner Log photos: `sync_dl_photos` runs only from `background_pull` (network, re-encoding), never from
  `rebuild_cooked` or a request. Removals are never capped. Never touch rows with `dl_file` NULL (uploads), never
  send `dl_file` to a client, and keep an editor's delete a permanent `dl_photo_skip` tombstone. Tests pass a fake
  `fetch`; pages that sync need `start_background` patched so no real pull starts.
- Every write route uses `@editor_required`, which refuses cross-site edits (Origin check) before auth.
  LAN editing (`lan_identity()`) trusts only the socket peer, never forwarded headers.
  `tests/test_security_headers.py` checks every write route answers 401 to an anonymous client.
- Access tokens: never verify one on a public route (`/api/me` is a constant). Signing keys come from
  `_signing_key()`: an unknown kid refetches at most once per `JWKS_REFRESH_SECONDS` per worker and nothing a
  client sends clears the cache. `g.auth_reason` reaches the browser, so it names settings, never their values
  (no AUD tags, no library error text); pass those as `_reject(..., detail)`, which only logs them. Tests sign
  tokens with `tests/access_jwt.py` (`AccessKeys`), which stubs `_fetch_jwks`.
- Integer query parameters go through `arg_int()` (or `location_arg()` for ids): junk is a 400, never a 500.
  `tests/test_int_params.py` walks every GET route with junk values.
- The Content-Security-Policy is enforced: no inline `<script>`, no `on…=` attributes in templates (attach
  listeners), no `eval`. Inline `style=` attributes are allowed. Images from a new external host need that host in
  `CSP` (cover hosts come from `COVER_HOSTS`). `tests/test_csp_browser.py` opens the main screens in Chromium and
  fails on any violation; run it after front-end changes.
- The offline worker (`static/sw.js`, README "Offline recipe pages") answers only an allow-list: navigations to the page
  paths, this release's hashed assets, and `GET /admin/api/recipes/by-uid/<uid>`, which it stores only when the answer
  carries `house.OFFLINE_MARK` (set for a signed-in editor's read). A redirect, 401 or 403 on those deletes every stored
  recipe. Storing anything more is a privacy change: it must never answer `/api/*`, a write, photos or Access's
  `/cdn-cgi` pages. Playwright's `page.route` doesn't see a request the worker answers, so stub those server-side;
  `tests/test_offline_ui.py` covers the worker.
- Don't `pkill -f`/`pgrep -f` a server by a pattern that also matches your own shell command.
- Shell scripts are POSIX sh (BusyBox ash on Alpine) and `shellcheck --shell=sh` stays clean. Disable a finding inline,
  with the reason in a comment on the line above the directive.
- The browser tests (`pytest.importorskip("playwright...")`) skip quietly without Chromium; CI's `ui-tests` job fails on
  any skip. A new browser test file must be added to the list in `.github/scripts/run-ui-tests.sh`.
- A schema or migration change must keep `upgrade_path.py` passing. If it adds something an old database has to gain
  (a backfilled column, a new table), add a check for it there.
- Every write to books, recipes (house recipes included) or locations goes through a `changes.Recorder` on the same
  connection: `rec.book(id)` / `rec.recipe(id)` / `rec.location(id)` before changing a row (`deleting=True` before a
  delete), `rec.created(kind, id)` after an insert, `rec.finish()` before `commit()` (it must be in the same
  transaction; finish before anything that commits for you, like `rebuild_cooked`). Bulk operations pass `bulk=True`
  and an `op` name. A new column on books or recipes is picked up by the snapshots on its own; a new table that holds
  part of a book or recipe needs adding to `book_state`/`recipe_state`, `fields()` and the restore in changes.py.
  Covers and photos are deliberately not recorded. The log holds emails and private fields: only editor routes read
  it (never a public route, the MCP, the exports or Ask; `tests/test_changes.py` checks), and the MCP gets no undo.
- Keep the owner's domain, server names and personal setup out of the repo; use `cookbooks.example.com`.
  `tests/test_hygiene.py` fails on container/VM IDs and home-directory paths; names, hostnames and emails
  can't be listed there, so check diffs for them yourself.

- Ratings are out of 10 in half stars everywhere (`rating_value()`). Book ratings were out of 5 until `migrate_book_ratings`
  doubled them once (`meta.book_rating_max`), in `changes` too; `changes.fingerprint` still hashes a book's rating halved,
  so fingerprints taken before that stay valid. Don't "simplify" that.

## Deployment
Every merge to `main` whose checks passed is deployed by [ha-deploy](https://github.com/SDNick484/ha-deploy)'s release
mode, from cron on the server; its `docs/contract.md` is the format of `deploy/app.toml`. A release is
`/opt/cookbooks/releases/<sha>` (what `deploy/build.sh` wrote, plus the deployer's `COMMIT`), `/opt/cookbooks/current`
links to the running one, and a release that does not come up healthy with its own commit on `/healthz` is rolled
back, data included (the deployer snapshots `/var/lib/cookbooks` first).
- Anything that names a path under `/opt/cookbooks` must work in both layouts: `current` when it exists, else
  `/opt/cookbooks` itself (the init script and the README's importer command do). `deploy/rehearse.sh` proves it.
- The manifest's `apk_packages` equals the installer's `apk add` (a test checks). There is no venv and no `migrate`
  (the app migrates when it starts).
- The ops jobs (`app-backup`, `app-health`, log rotation) and `app-restore` run as root and cover other apps, so they
  are not in the manifest: the installer installs them, as copies outside `/opt/cookbooks`. A change under `ops/` or
  in the installer's settings reaches the server only when the installer is run there again.
- `ignore_paths` in the manifest lists what never changes what runs; a merge touching only those is not deployed.
- The deployer waits for every check that ran on the commit, so a red `seam-contract` or `alpine:latest` also holds
  a deploy back.

## Release flow
Develop on a branch, run the tests and the checks above, open a PR, wait for every CI job to pass, and merge it: the
deployer does the rest (see Deployment). On a server without ha-deploy, build the installer and hand over
`dist/setup-cookbooks.sh`, as before. When production moves to a new Alpine release, change the `alpine`
matrix and the first Python in the `pytest` matrix in `ci.yml` (the `python3` that release ships) in the same PR.
The installer is safe to rerun. It keeps `/var/lib/cookbooks` and `/etc/conf.d/cookbooks` and backs up the DB first
(`app-restore --list` shows that copy as `cookbooks-before-upgrade-<time>`; the CI Alpine job runs a full
backup, change, `app-restore` cycle against the installed system).
