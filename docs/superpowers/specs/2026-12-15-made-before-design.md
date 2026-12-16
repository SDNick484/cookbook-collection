# Made before: remembered cookings with a rough "when"

## Intent

Paging through an old cookbook, the owner recognises recipes they cooked years ago, before Dinner Log existed or
without logging them, and has no way to record that. Exact dates are unknown and don't matter. They want to mark
"made this, roughly then, and here's what I thought" quickly, one tap per recipe from the book's recipe list, and to
be able to say it more than once for the same recipe ("5 to 10 years ago, and again in the past year"), the way
Matinee records a watch with a date range instead of a date.

A remembered cooking is cooking history like a Dinner Log dinner: it counts as made, toward times made, and its rating
counts toward the averages behind Highly rated and the Cook suggestions.

## Goals

- From a book's recipe list, record a remembered cooking in about three taps: open, pick a range, pick stars, Save.
- Several remembered cookings per recipe, each with its own range and optional rating.
- Remembered cookings count everywhere "made" and recipe ratings are worked out, as Dinner Log dinners do.
- Remove a mistaken one from the same panel; additions and removals undoable in Recent changes.
- The MCP server can record one (a write tool), so the owner can tell Claude "I made X a few years ago, 4 stars".

## Non-goals

- Exact dates. The recipe edit form's existing "Last made" date stays as it is, untouched.
- Storing remembered cookings in Dinner Log, or changing Dinner Log at all. Dinner Log is the log of real, dated
  dinners; this is memory and stays in the cookbook. (Pick's existing counts include them; see "Dinner Log's Pick".)
- Changing how ratings are shown elsewhere: "7/10" stays in the recipe rows, Favorites, Highly rated and the edit form.
- Editing a remembered cooking in place. Remove it and add it again.

## Anti-goals

- Remembered cookings leaking to anonymous callers (public site, public MCP) in any form, a count included.
- Made-up dates showing as if they were real: the user never sees the stored approximate day.
- Remembered cookings distorting views that are about real dated dinners (the dinners-per-month chart, the Dinner
  Log matching screens).

## Decided by the owner

- **Ranges** are Matinee's, with the same keys and the same approximate offsets (days before the day it is saved),
  and the same "unknown" choice:

  | key | label | stored day |
  |---|---|---|
  | `past_year` | Past year | today − 180 |
  | `1_2_years` | 1–2 yrs | today − 548 |
  | `2_5_years` | 2–5 yrs | today − 1278 |
  | `5_10_years` | 5–10 yrs | today − 2738 |
  | `over_10_years` | 10+ yrs | today − 4380 |
  | `unknown` | Don't know | NULL |

  Reference: Matinee `app.py`, `WATCH_BUCKET_OFFSETS` / `WATCH_BUCKET_LABELS`.
- **Many per recipe**, each its own row.
- **Ratings in half stars** with the existing book star picker (`starsHTML` / `rateWidget` in `static/app.js`), stored on
  Dinner Log's 1–10 scale: half a star is one point (3½ stars = 7). So they average with Dinner Log ratings directly.
- **They count** toward made / never made, times made, last made, Highly rated, Cook suggestions and the shelf checks.
- **Stored only in the cookbook**, editor-only.
- **UI is option A**: a new ↺ button in each recipe row's action strip (editors only), beside 🍽, opening a small
  panel under the row. The mockup is `.superpowers/brainstorm/*/content/entry.html`, card A.
- **An MCP write tool** for it.

## How it behaves

### The panel

↺ opens a panel under the row (one open at a time; opening another closes the first):

- If the recipe has remembered cookings, a list of them, newest first: "2–5 yrs ago · 3½★ ✕". ✕ removes that one.
  Dinner Log dinners are not listed here.
- Six range chips (labels above). Picking one is required to save.
- The half-star picker. Optional; leaving it empty saves an unrated cooking.
- Cancel and Save. After Save the panel stays open showing the updated list and a cleared form, and the row's "made"
  line updates without reloading the page.

### What the row shows

The row's existing Dinner Log line (`recipeRow` in `static/app.js`: "made 3× · last Oct 12 · 8/10") combines both
sources: count of all cookings, the most recent one, and the average of all rated ones. When the most recent is a
remembered cooking, "last" shows its range as worked out **today** from its stored day (see below), e.g.
"last 2–5 yrs ago". When the most recent is a Dinner Log dinner, its real date shows, as now.

### The range shown is worked out when it is shown

The stored day is the approximate day; the label is computed from it at read time with the same boundaries
(< 1 year: Past year, 1–2, 2–5, 5–10, 10+). So an entry saved as "2–5 yrs" in 2026 reads "5–10 yrs" some years later,
which is true. The chosen range key is stored too (for the change log, export, and as the record of what was said).
"Don't know" has no day: it counts as made and toward times made and ratings, but never as "last made" and never as
recent for the quiet-book checks.

### Everywhere a "last made" appears (decided by the owner)

The rule is general, not just the recipe row: wherever a last-cooked date is shown and the latest cooking is a
remembered one, the range shows instead of a date. That covers the book page header (`app.js` around 606, whose
"(Dinner Log)" wording must change since the count is no longer only Dinner Log's), the Cook page, Favorites and
Highly rated, the Stats shelf check (`lapsed`) and the most-used books list. Payloads that carry a last date gain
whatever the screen needs to tell an approximate one apart and show its range (shape is the builder's call; one shared
helper on each side, not per-screen logic). Sorting and the quiet-book cutoffs keep using the stored day internally.

MCP tools that return a last date (`cooked_last` in `search_recipes`, `get_recipe`, `search_books`, `get_book`;
`last_made` / `cooked_last` in `suggest_recipes`; `cooking_stats` / `shelf_check`) return the range as words ("2–5 yrs
ago") when the latest cooking is remembered, never the stored day, so Claude cannot repeat a made-up date as fact.

### Dinner Log's Pick (decided by the owner)

`/admin/api/pick` (Dinner Log's "Pick for tonight", a wrapper over `cook_rank`) keeps its contract: no change to
Dinner Log and no change to the seam (`docs/seam.md`, the `seam-contract` job). Remembered cookings do change which
recipes are picked (a remembered recipe is not "never made", its ratings count), and `times_made` and `best_rating`
include them since those are true. `last_made` is sent only from real, dated cookings (Dinner Log dinners and the
recipe's typed `last_made`); a recipe made only from memory goes with `last_made` null. So `cook_rank` needs to expose
both "last of any cooking" (for ordering and the editor screens) and "last dated cooking" (for Pick).

## Data

A new table, created in a `migrate(con)`. Name and exact columns are the builder's call; it needs at least:

- its own id; `recipe_id` (`REFERENCES recipes(id) ON DELETE CASCADE`);
- `bucket` (one of the six keys, checked on write);
- `day` (YYYY-MM-DD or NULL for `unknown`);
- `rating` (integer 1–10 or NULL);
- when it was recorded and by which editor (as the change log records editors).

### Reading it with Dinner Log history

Today every reader of cooking history reads the `cooked` table (rebuilt from Dinner Log pulls by
`dinnerlog.rebuild_cooked`, which deletes and refills it, so remembered cookings must not be stored there).
Suggested approach (builder's call): a view that is `cooked` plus remembered cookings joined to their recipe for
`book_id`, with a column saying which source a row came from, and the readers below switched to it.

Readers that must **include** remembered cookings (they mean "made" or "rating"):

- `cook.py`: the history subquery behind `cook_rank` (around line 65), `QUIET_BOOK`, `NEVER_COOKED_BOOK`,
  `books_by_dinners` and the per-book last-cooked query, the best-rated and per-book stats queries, `LIST_SQL`
  (Favorites / Highly rated). `NEVER_MADE` and `PICK_LAST` follow from the history subquery.
- `dinnerlog.py`: `cooked_by_recipe`, `cooked_by_book`, `cooked_stats_for`, `made_by_book`, and `MADE_RECIPE` (it and
  `cook.NEVER_MADE` must stay complements; `tests/test_insights.py` checks).
- `mcp.py` private recipe and book fields built from those (`cooked_count`, `cooked_avg`, `cooked_last`).

Readers that must **exclude** them (they are about dated Dinner Log dinners): the dinners-per-month series in the
collection stats; the Dinner Log status counts and unmatched titles (`dinnerlog.py` around 550–558); `book_dinners`
(`/admin/api/books/<id>/dinners`); the linked meal names in `cook.py` (around 333); `dl_link` handling; photo sync.
The "dinners from books" totals in the stats panel are labelled dinners and also exclude them (builder may relabel
instead if that reads better; say which).

### Privacy

Editor-only. `PUBLIC_RECIPE_COOKED` (`cooked_count`) stays Dinner Log only for anonymous callers: the public
`cooked_count` must not change when a remembered cooking is added. Readers shared between public and private paths
take the caller's `private` and include remembered cookings only when it is true. Add the leak check to
`tests/test_house.py::test_cooking_insights_are_editor_only` (or beside it): add a remembered cooking, then assert the
public book page, recipe search, facets and public MCP output are byte-identical to before.

### Change history

The table holds part of a recipe, so per the project rules it goes into `changes.recipe_state`, `fields()` and the
restore in `changes.py`; every add and remove touches the recipe on a `Recorder` and is undoable in Recent changes.
`summarize()` should word it plainly ("Remembered making Chicken Marbella, 2–5 yrs ago").

### Other places that touch recipe history

- `eyb.merge_recipe`: move the source's remembered cookings to the destination.
- JSON export and `importer.py`: carry them per recipe (additive; no `EXPORT_VERSION` bump), reconciled with the recipe.
- `upgrade_path.py`: check an old database gains the table.

## API

Editor-only, `@editor_required`, integer ids through `arg_int`/route converters:

- `GET /admin/api/recipes/<id>/made-before`: the list (id, bucket, label worked out today, stars, recorded).
- `POST /admin/api/recipes/<id>/made-before` `{when: <bucket key>, stars: 0.5–5 in halves | null}`: 400 with a
  plain message on a bad key or rating; returns the new list and the recipe's updated made line fields.
- `DELETE /admin/api/recipes/<id>/made-before/<entry id>`: same return.

## MCP

A write tool (in `WRITE_TOOLS`, private-only, so it needs `MCP_WRITE=1` and a Bearer token), e.g. `log_made_before`:
recipe by id or uid, `when` as the bucket key (enum, described like Matinee's `log_watch` `date_bucket`), optional
`rating` 1–10. Compact output: the recipe name, the range label, and the new times made. Ask never gets it (it never
gets `WRITE_TOOLS`).

## Tests and checks

Usual suite plus: the agreement and leak tests above; the junk-id walk (`tests/test_int_params.py`) and anonymous-401
write check (`tests/test_security_headers.py`) pick up the new routes; a browser test for the panel (add the file to
`.github/scripts/run-ui-tests.sh`); `tests/test_csp_browser.py` after the UI change (no inline handlers).

## Left to the builder

Table and view names, the icon if ↺ clashes, panel styling within the existing CSS, the MCP tool's name, and whether
the stats panel's dinner totals exclude remembered cookings or are relabelled. Mark each such call in the PR.
