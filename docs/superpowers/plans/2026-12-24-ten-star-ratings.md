# Ten-star ratings Implementation Plan

**Goal:** 10-star half-step ratings, one-tap rating and cooked-before on recipe rows, and a theme switch.
**Spec:** docs/superpowers/specs/2026-12-24-ten-star-ratings-design.md

## Global Constraints
- 0.5 to 10 in half steps for recipes and remembered cookings; books also keep accepting 0.
- Controls at least 44 x 44 px on a phone. No inline script. Nothing new reaches anonymous callers.

## Review Focus
- An app restart must not double book ratings a second time.
- Undoing a book edit recorded before the upgrade must work, and restore a 10-scale rating.
- A version 1 export imported after the upgrade must double book ratings and leave recipe ratings alone.
- Tapping quickly (stars, or two ranges) must end on the last thing tapped.
- Scrolling a phone with a thumb that starts on the stars must not set a rating.

### Task 1: Scale on the server
- [ ] Tests: `tests/test_rating_scale.py` (migration once, history, undo, old export), updates to existing scale tests
- [ ] `app.migrate_book_ratings(con)`, `app.half_stars(v, low)`, `changes.fingerprint`, `EXPORT_VERSION = 2`, importer
- [ ] `remembered.rating_from_stars`: 0.5 to 10, stored as is; MCP `log_made_before` takes halves
- [ ] An upgrade_path check

### Task 2: The recipe's own rating wins
- [ ] `cook.py`: `coalesce(r.rating, avg)` in `LIST_SQL`, `best_list`, `top_recipes`, and `PICK_BEST`

### Task 3: The row strip
- [ ] `remembered.entries_for(con, ids)`, each entry with `range`; `made_before` on an editor's book page recipes
- [ ] `rateWidget` out of 10 with drag, a queue and an average; `stripHTML` / `bindStrip` replace the panel
- [ ] `tests/test_remembered_ui.py` rewritten for the strip

### Task 4: Theme switch
- [ ] `static/theme.js`, `ASSET_FILES`, CSS keyed on `data-theme`, the switch in the footer and on More
- [ ] `tests/test_theme_ui.py`, added to `run-ui-tests.sh`

### Task 5: README, CLAUDE.md, every check, PR
