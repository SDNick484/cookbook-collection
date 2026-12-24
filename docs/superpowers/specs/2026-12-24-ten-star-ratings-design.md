# Ten-star ratings, one-tap rating and cooked-before, and a theme switch

## Intent
Five stars is too coarse, and rating a recipe or saying "made this years ago" from a book's page takes too many clicks
(menu, panel, range, stars, Save). The owner wants to tap the stars and the range directly on the row, with no dialog.

## Decided by the owner
- Ratings are out of 10 stars in half steps, so 20 possible ratings (0.5 to 10). Existing ones double: 3½ of 5 shows as 7.
- The stars on a row rate the recipe overall, and that rating outranks the average of its cookings.
- The cooked-before ranges sit on the row: one tap records one, another tap removes it. No panel and no Save.
- Books move to the same scale.
- A System / Light / Dark switch, remembered per device (dark already existed, but only followed the system).

## Approaches
1. **Stars rate the recipe (chosen).** One number to change at any time. Older made-before ratings stay as history.
2. Stars rate one cooking. Keeps more history, but needs a "when" before anything can be rated.

## Builder's calls
- **Storage.** `recipes.rating`, `cooked.rating` and `remembered.rating` are already out of 10, so nothing there changes; a
  remembered rating may now hold a half. Only `books.rating` (0 to 5) is doubled, once, guarded by a `meta` key written in
  the same transaction.
- **Undo history.** The migration doubles book ratings in stored snapshots. `fingerprint()` hashes a book's rating on the
  old scale, so every fingerprint taken before the change still matches and older edits stay undoable.
- **Exports.** The version goes to 2. The importer doubles book ratings from version 0 and 1 files.
- **Unrated rows** show the average of the recipe's cookings as muted stars ("7 avg"); a tap sets the overall rating.
- **Several cookings.** Ranges are independent toggles, so "5 to 10, and again in the past year" is two taps. An entry is lit
  under the range it falls in today, as everywhere else in the app.
- **Ask answers** keep "Made before" in the row's menu; it opens the same strip under the row.
- **Theme.** `static/theme.js` runs in the head and always sets `data-theme` on `<html>`, so there is no flash of the wrong
  theme and no inline script (the CSP forbids one).

## Non-goals
Dinner Log keeps its 1 to 10 scale and is not changed. The public catalog still shows no ratings or remembered cookings.
