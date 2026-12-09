# Digital cookbooks: design

**Date:** 2026-12-09
**Repo:** `SDNick484/cookbook-collection`, `main` @ `6b82bf4`
**Size:** one feature in eight PRs, each shippable on its own (§10)
**Status:** Approved in conversation (built through the issue queue)

Statements marked **(the owner)** are what the owner said. Statements marked **(my call)** are the designer's
choices that the owner has not been asked about one by one; the owner may overrule any of them.

---

## 1. Intent

The owner has a small number of cookbooks as files: PDFs and Kindle books. Some are digital copies of books that are
also on the shelf, the rest exist only as files (the owner). They are rarely opened today, and the owner would like
to use them more (the owner).

A digital book has something the indexed physical books lack: the full ingredient list of every recipe (the owner).
The catalog only knows a recipe's name, index heading and page, except for house recipes, which carry full
ingredients and steps.

The moment this is for: the owner is at the store, decides to make a dish, opens the recipe on a phone and reads what
to buy (the owner). Ideally every ingredient of every recipe in a digital book is searchable, or the whole recipe
(the owner).

### Goals

- Upload a PDF or a DRM-free EPUB against a book in the catalog; the whole book is read once, in the background, and
  every recipe in it gains its ingredient lines and steps.
- Those recipes show their ingredients on the existing recipe page, readable on a phone.
- Ingredient search, Ask and the private MCP find those recipes by what is in them.
- A book that is also on the shelf stays one book: the file fills in the recipes already indexed.
- A tick-off checklist on the recipe page's ingredient list, kept only in the browser.
- The catalog knows which books exist as files, so they can be listed and filtered.

### Non-goals

- A review screen before an import lands. The result lands directly and mistakes are fixed as they are found (the
  owner). The whole import can be undone from Recent changes (§6), and details can be edited by hand (§9).
- A control to merge two recipes **(my call;** the owner was asked and approved the design without one). Without it, a duplicate the import created is
  deleted by hand and a wrong match is corrected in the editor.
- A combined shopping list across recipes, pantry tracking, or a checklist saved on the server. The checklist must
  not persist, because what was bought on one trip says nothing about the next (the owner).
- Reading the book itself in the app (no page viewer, no download of the file).
- Removing DRM. The app accepts the PDF or EPUB it is handed and nothing in this repo converts or unlocks a
  protected file. Protected Kindle books come in through the photo reader, a recipe at a time (§9).
- A vector database or embeddings. The owner asked that one be used only if it actually made sense. It does not: a
  few thousand structured ingredient lines are exact-match data that the existing search handles, and Ask already
  covers loosely worded questions by running those searches.
- Scanned PDFs with no text layer (§5 reports them and points at the photo reader).
- Headnotes, essays and technique chapters. Only recipes are read.

### Anti-goals (fails even if it technically works)

- A publisher's ingredient list or method reaching an anonymous visitor, the public MCP, a public count or a public
  search result. This text is editor-only, always, whatever the book's visibility **(my call, stated to the owner)**.
- A second copy of a book, or a second copy of its recipes, appearing because a file was added.
- An import that leaves a book half written, or that cannot be undone.
- The uploaded file staying on disk, in a backup, or being served to anyone.

---

## 2. What already exists

Recon of `main` @ `6b82bf4`:

- `house.py` owns `recipe_details`, `recipe_ingredient_lines` and `recipe_steps`. They are keyed by `recipe_id`, not
  by book. `house.parse_doc` validates a document and `house.save_doc(con, rid, doc)` writes it.
- `ingredients.py` (`token_condition`, `line_condition`, the `resolve()` path near line 643) already searches
  `recipe_ingredient_lines` for any recipe that has lines. Its comments assume only house recipes have them.
- `house.recipe_full` and `recipe_for_model` send details for any recipe that has them. The book page marks such
  recipes `has_detail` (`app.py` near 1032 and 1125, `ask.py` 181, `mcp.py` 154) and the SPA links them to
  `#/recipe/<uid>`.
- `changes.py` snapshots lines and steps as part of `recipe_state`, so they are recorded and undoable.
- `capture.py` turns model output into a document: `parse_reply` (labelled lines), `plain`, `split_ingredient`,
  `to_doc`. Its draft always attaches to the house book (`capture.py` near 680).
- `scan.py` has the model call (`model_call`, `messages_api`), the job table `photo_jobs` with parent and child rows,
  `PARENT_STATUSES`, `_photo_sem`, and `pages_today()` against `PHOTO_DAILY_LIMIT` (100 by default).
- `app.config["MAX_CONTENT_LENGTH"]` is 25 MB. Nothing reads PDF or EPUB. The installer's `apk add` line and
  `deploy/app.toml`'s `apk_packages` must stay equal (a test checks).
- `/admin/api/export.json` writes details only for house recipes (`house.export_detail`).

So storage, search, display, undo and the model-output parser exist. What is missing: the privacy gate, the file
readers, the import job, a marker on the book, the checklist, and a way for the photo reader to fill a recipe in an
ordinary book.

---

## 3. Privacy gate (first, before any data exists)

Today a recipe in a public book that had details would show them to everyone, and anonymous ingredient search would
match on its lines. That is correct for house recipes and wrong for a publisher's text.

Rule: **details of a recipe are readable without editor access only when the recipe's book is `kind='house'` and
passes `book_public`.** For every other book, an anonymous caller sees exactly what they see today: name, heading,
page.

The builder audits every reader of the three detail tables and applies the rule. Known places:

- `house.recipe_full` / `recipe_for_model` / `recipe_by_uid`: for a non-private caller and a non-house book, return
  the index entry only (`detail` null, empty `ingredients` and `steps`, and the existing "only the index entry is
  here" note for the model).
- `has_detail` on the book page, search results, Ask hydration and MCP results: false for those recipes when the
  caller is not private, so no link to a recipe page is drawn.
- `ingredients.py`: for a non-private caller, the `recipe_ingredient_lines` subqueries match house recipes only.
  This includes the `match` explanation in MCP search results (`'ingredients'`) and any count.
- The public MCP level. The `private` and `write` levels read details as editors do.
- A `READ_TOKEN` caller (`reader_required`; this is Dinner Log, the owner's own app, over localhost) counts as
  private, as it does today **(my call)**. The gate stays two-level: private or not. No third caller class.
- Exports are editor-only already; see §8.

Tests go in `tests/test_house.py` beside the existing public-read tests: a public cookbook with a detailed recipe,
checked through every anonymous route, the public MCP, and a search for a word that appears only in a line.

This PR changes no behaviour for existing data, since only house recipes have details today.

---

## 4. Marking a book as digital

One new nullable column, `books.digital`: `NULL` (no file), `'pdf'`, `'epub'` or `'kindle'`.

- Set by hand in the book editor, and set automatically by an import (§6). `'kindle'` is only ever set by hand: it
  means "I have this on Kindle", for books whose recipes come in through the photo reader.
- A book that is only a file is an ordinary catalog book with no shelf location. How "no location" is shown is the
  builder's choice; do not add a new status.
- Shown as a small badge on the book and offered as a filter in the editor's book list. **Editor-only (my call):**
  it is added in the `private` branch, never to `book_dicts`' public fields, and it is not a public facet.
- The column is picked up by `changes.py` snapshots on its own. `upgrade_path.py` gains a check that an old database
  gains the column. The JSON export and `importer.py` carry it.

---

## 5. Reading a file

A new top-level module, `digital.py` (added to `deploy/release-files` and imported at the bottom of `app.py`). This
section is pure functions with fixture tests and no model.

**EPUB.** A zip of XHTML files in the order the package's spine gives. Read with the standard library (`zipfile`,
an XML parser for the container and package, `html.parser` for the text). Output: an ordered list of text blocks,
one per spine document, with block-level line breaks kept (ingredient lists are one item per line). Print page
numbers are used when the file carries a page list or `epub:type="pagebreak"` markers; otherwise there are none.

**PDF.** Text per page, using one Alpine package: `poppler-utils` (`pdftotext -layout`, called with an argument
list, never a shell string) or `py3-pypdf`, whichever the production Alpine release ships and reads multi-column
pages better; the builder picks and says why. It goes in both the installer's `apk add` and the manifest's
`apk_packages`. The page number is the PDF's page label when it has one, else the printed number found on the page
when one can be read reliably, else nothing.

**Untrusted input.** The file is data. Refuse: a zip whose members total more than a fixed uncompressed size or
count, any path that leaves the archive, a DRM-protected EPUB (an `encryption.xml` that covers content documents; the
message says the file is protected and names the photo reader), an encrypted PDF, and a PDF whose pages have almost
no text (a scan; same message). Limits are constants in `digital.py`. Text goes through the existing `clean()` and
`capture.plain()` before anything else sees it.

**Chunks.** The text is cut into chunks of a fixed size (builder picks; on the order of 10 PDF pages or the
equivalent amount of EPUB text) with an overlap, so that a recipe split by a cut is whole in one of the two chunks.
A recipe that starts inside the trailing overlap of a chunk is dropped from that chunk and taken from the next.

---

## 6. The import job

**Start.** `POST /admin/api/books/<id>/digital` (editor only), multipart, one file. This route alone accepts up to
100 MB **(my call)**: Cloudflare refuses larger request bodies, so a bigger file uses the command line. The file is
written to `DATA_DIR/digital/<job>.<ext>`, a parent row and one child row per chunk are created, and the response
is the job id. The browser polls `GET /admin/api/digital/<job>`.

The command line does the same without the size limit, for a file already on the server:
`python3 -m digital <book uid> <file>`. It must work in both install layouts (see CLAUDE.md, Deployment).

**Jobs.** Reuse `photo_jobs`: a parent with a new status in `PARENT_STATUSES` and a child per chunk, threads waiting
on `_photo_sem`, the `queued` then `running` rule, and the stale check, exactly as whole-index scans do. Each chunk
is one model call and counts toward `PHOTO_DAILY_LIMIT` like a scan page **(my call)**. A book that would pass the
limit is refused up front with the number of chunks it needs, rather than stopping partway. One import per book at
a time.

**The model call.** `scan.model_call` with the chunk's text between tags and the rules `capture.RULES` already
uses, extended to many recipes: each recipe starts with a marker line, then the same labelled lines (title, serves,
times, ingredient sections and lines, step sections and steps), plus the page it starts on when the text shows one.
The prompt says to transcribe, not to rewrite, to skip everything that is not a recipe, and to mark a recipe that is
cut off at the end of the chunk. Model output is data: `capture.parse_reply` per recipe, then `capture.to_doc`, then
`house.parse_doc`. A truncated reply (`max_tokens`) fails that chunk; it is retried once at half the chunk size.
Tests never call the model: they patch `digital.call_claude`.

**Finish.** When every chunk is done, the parent merges the results in book order, drops the duplicates the overlap
produced (same folded title and same page, or same folded title and equal ingredient lines), and writes everything
in **one transaction** under one `changes.Recorder(bulk=True, op="digital-import")`:

- Each recipe read is matched to an existing recipe of the book (below). A match gains the details; its name,
  heading and page are left as they are, except that a missing page is filled in.
- A recipe with no match is inserted as a new recipe of the book (name, page, details), with `rec.created`.
- An existing recipe that nothing matched is left alone.
- `books.digital` is set to the file's kind.
- Then `rec.finish()` and commit.

If any chunk failed after its retry, nothing is written and the job reports which part of the book failed **(my
call:** all or nothing is easier to reason about than a book with holes).

**The file and retries (my call).** The upload is read into chunks as soon as it arrives and the file is deleted
right then, before any model call; the chunk text lives only in the memory of the job's threads. `sweep` removes any
file a crash left behind, and `DATA_DIR/digital` is never served. The job row keeps the file's name, size and
SHA-256, and each child row keeps its chunk's result (the recipes read, which are about to be in the database
anyway) but never its input text.

Jobs will be interrupted: every deploy restarts the service and `scan.migrate` marks running rows as errors. To
retry, the owner uploads the same file again. A new upload for the same book with the same SHA-256, made while the
earlier job's rows still exist (`PHOTO_JOB_KEEP`), reuses every chunk result that succeeded and runs only the rest.
Chunking is therefore deterministic for a given file. Only chunks that are actually sent to the model count toward
the daily limit. The screen's Retry control is the file picker again, with that explanation.

The command line must not disturb the running service: importing `app` runs `init_db`, and `scan.migrate` would mark
the service's live jobs as errors. The builder makes that startup step safe for a second process (or keeps the
command line from triggering it) and adds a test.

**Matching.** An index row is not always a recipe title. A photographed index stores sub-entries as separate rows
with the heading split off (`Chicken | braised with figs | 350`), cross-lists one recipe under several headings, and
may store a page as a range or a list ("342-44", "51, 88"). So:

- An existing row's words are its heading and name together, folded, with stop words and punctuation dropped. A read
  recipe's words are its title, treated the same way. Order is ignored.
- A row's page is the first number in its page text. Pages are equal when those first numbers are equal.
- A row is a candidate when the word sets are equal, or when the pages are equal and one word set contains the
  other. When the file gives no pages (most EPUBs), containment alone is accepted only if the smaller set has at
  least two words and is at least half the size of the larger.
- Among several candidates, the best one wins: equal word sets first, then the largest overlap, then equal pages,
  then the lowest id. **One row gets the details (my call).** The other rows for the same recipe stay as plain index
  entries; details are not copied or shared across rows, and no rows are collapsed.
- If two read recipes claim the same row, the better match keeps it and the other looks for its next candidate.
- A read recipe with no candidate is inserted as new.

A wrong match puts one recipe's ingredients under another row's name, and a missed match leaves a duplicate. Both are
repairable by hand once details can be edited on an ordinary recipe (§9); there is no merge control (§1). Tests cover the sub-entry shape, cross-listed rows, page ranges and a book with no pages; `seed.json` has
only full-title rows, so the fixtures for this are new. `eyb.py` already merges garbled duplicates; reuse what fits.

**Reading a book again.** A second import of the same book replaces the details of every recipe it matches,
including recipes the first import created. A recipe whose details an editor has changed since the last import is
skipped and counted **(my call)**; `recipe_details.updated_at` against the import's time is enough to tell.

**Result.** The job's final state carries counts the UI shows: recipes read, matched to the index, added as new,
skipped as edited, and index entries left without details. No list to review.

**Undo.** Recent changes shows one entry for the import and undoing it removes every detail and every recipe the
import added, subject to the existing conflict rules.

---

## 7. Screens

- **Book page (editor):** an "Add digital copy" control that takes one file, then a progress line (chunks done of
  total), then the result counts. While a job runs the control is replaced by the progress line. A book with
  `digital` set shows the badge and offers "Read again".
- **Book editor:** the `digital` field as a small select.
- **Book list (editor):** the badge and a Digital filter.
- **Recipe page:** unchanged in layout. See the checklist below.

**Checklist.** On the recipe page, each ingredient line can be tapped to tick it; a ticked line is struck through and
dimmed. A Clear control appears once anything is ticked. It works for every recipe that shows ingredient lines,
house recipes and anonymous visitors included, since it stores nothing on the server.

- State lives in `localStorage` under one key per recipe uid, as the ticked line positions and a timestamp. Ticks
  older than 12 hours are ignored and removed **(my call:** long enough to survive the phone locking and the page
  reloading during one trip, short enough to be gone by the next one).
- Every read and write is wrapped in `try`/`catch`; without storage the ticks last until the page is left.
- If the recipe's lines changed since the ticks were stored (compare a count or a short hash of the items), the
  ticks are dropped.
- No inline handlers (the CSP is enforced); listeners are attached in `app.js`. The whole row is the tap target and
  is a real control for keyboard and screen readers. `tests/test_csp_browser.py` covers the recipe page after this
  change, and a browser test ticks, reloads and clears.

---

## 8. Other surfaces

- **Ask** and the **private MCP** read details through `run_tool` and need no change beyond §3. Tool output stays
  compact: `recipe_for_model` already sends lines as text. No new MCP tool and no MCP write tool for imports.
- **JSON export / importer:** the export carries details for every recipe that has them, not only house recipes,
  and `importer.py` restores them. This is additive: `EXPORT_VERSION` does not change. The CSV export is unchanged.
- **Dinner Log:** its recipe route is `house_only` and stays that way.
- **Backups:** nothing new to back up; the details are in the database and the file is not kept.
- **Settings:** no new environment variable is required. If the builder adds one (a chunk size, a separate limit),
  it goes in `deploy/cookbooks.initd`'s `export` line and as an `add_setting` in `installer/setup-head.sh`.
- **Docs:** README gains a short "Digital cookbooks" section (what files work, the command line, that the text is
  editor-only, how to undo). CLAUDE.md's map gains `digital.py` and the conventions gain the §3 rule.

---

## 9. Protected Kindle books: the photo reader into an ordinary book

The recipe reader (`capture.py`) takes one to four photos or pasted text and produces a draft that is saved as a new
house recipe. For a book that cannot be read as a file, the owner takes screenshots of a recipe in the Kindle app.

Change: a capture can be started **from a recipe in an ordinary book** (a control on that recipe in the editor's
book page, and on a recipe page that has no details). The draft opens in the same editor, and saving writes the
details onto that recipe through the ordinary write path with a `Recorder`, instead of creating a house recipe.
Starting from the book itself, with no recipe chosen, creates a new recipe in that book. The house flow is
unchanged. The draft is still never written to the recipe tables before the editor saves it, and the daily limit
rules are unchanged.

### Editing details on an ordinary recipe (comes first, on its own)

Imports land without review and are fixed as mistakes are found (the owner), so an editor must be able to correct an
imported recipe's ingredients and steps by hand. Today the only write route for details is
`house.update_house_recipe`, which refuses other books. So, as its own PR ahead of the import screens: a write route
for the details of a recipe in an ordinary book, and the existing house recipe editor opened from that recipe's page
(an Edit control, editors only). It edits details only: an ordinary recipe's name, heading and page keep their
existing routes. It goes through a `Recorder`, and clearing every line and step removes the details. The capture
change above then saves through this route.

---

## 10. Order of work

Each is one branch and one PR, written up as a `Prompt:` issue.

1. **Privacy gate** (§3). No dependencies. Must merge before any of 3, 5, 6 or 8.
2. **`books.digital`** (§4): column, editor field, badge, filter, export and importer, upgrade path.
3. **Editing details on an ordinary recipe** (§9, second part), with export and importer carrying details for
   every recipe (§8). Needs 1.
4. **File readers** (§5): `digital.py` with EPUB and PDF text, refusals, chunking, fixtures, the apk package.
5. **Import job** (§6): model call, merge, matching, the transaction, job routes, the command line. Needs 1 to 4.
6. **Import screens** (§7, first three bullets). Needs 5.
7. **Checklist** (§7). No dependencies; can run alongside any of the above.
8. **Photo reader into an ordinary book** (§9, first part). Needs 3.

---

## 11. Left to the builder

- The PDF package, chunk size, overlap, size and count limits, and stop-word list.
- The wording of the prompt and of every message, in the style of the existing ones.
- Where the controls sit on each screen and how the badge looks, following the existing styles.
- Whether import results are held on the child rows as JSON or in a small table of their own.
- Fixtures: a tiny hand-made EPUB and PDF with invented recipes. No text from a real cookbook goes in the repo.
