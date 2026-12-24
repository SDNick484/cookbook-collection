"""Remembered cookings ("made before"): dishes an editor remembers making, with a rough date range.

A remembered cooking is not a Dinner Log meal, so it lives in its own table and survives every history pull
(`cooked` is rebuilt from Dinner Log; this is not). The `cookings` view is the one place that unions both,
so readers ask a single question of both kinds of history. `day` is an approximation: the editor picks a range
(`BUCKETS`) and `approx_day` turns it into a day that labels as the same range when it is saved.
"""
import math
from datetime import date, timedelta

# key -> (chip label, days ago). The order is the order the chips are shown in; `unknown` has no day.
BUCKETS = {
    "past_year": ("Past year", 180),
    "1_2_years": ("1–2 yrs", 548),
    "2_5_years": ("2–5 yrs", 1278),
    "5_10_years": ("5–10 yrs", 2738),
    "over_10_years": ("10+ yrs", 4380),
    "unknown": ("Don't know", None),
}

COOKINGS = "cookings"  # the view: recipe_id, book_id, day, rating, src ('dl' or 'memory')

RATING_ERROR = "Rating is 0.5–10 stars, in half stars"
WHEN_ERROR = "Pick when you made it: " + ", ".join(BUCKETS)

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS remembered (
  id INTEGER PRIMARY KEY,
  recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  bucket TEXT NOT NULL, day TEXT, rating INTEGER,  -- out of 10; a half (7.5) is stored as a real
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S','now')), created_by TEXT);
CREATE INDEX IF NOT EXISTS remembered_recipe ON remembered(recipe_id);
CREATE VIEW IF NOT EXISTS {COOKINGS} AS
  SELECT recipe_id, book_id, day, rating, 'dl' AS src FROM cooked
  UNION ALL
  SELECT m.recipe_id, r.book_id, m.day, m.rating, 'memory' FROM remembered m JOIN recipes r ON r.id=m.recipe_id;
"""


def migrate(con):
    """After dinnerlog.migrate: the view reads `cooked`."""
    con.executescript(SCHEMA)


def rating_from_stars(stars):
    """Stars (0.5 to 10, in halves) as a number, the scale Dinner Log rates on; None or "" is no rating."""
    if stars is None or stars == "":
        return None
    try:
        if isinstance(stars, bool):
            raise ValueError
        value = float(stars)  # an int too big for a float is an OverflowError
        # The range first: 1e308 is finite, but doubling it is not, and int() of that overflows.
        if not math.isfinite(value) or not 0.5 <= value <= 10 or value * 2 != int(value * 2):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise ValueError(RATING_ERROR) from None
    return value


def approx_day(bucket, today=None):
    """The ISO day a bucket stands for, or None for `unknown`. An unknown key is a ValueError."""
    if bucket not in BUCKETS:
        raise ValueError(f"Unknown range: {bucket}")
    days = BUCKETS[bucket][1]
    if days is None:
        return None
    return ((today or date.today()) - timedelta(days=days)).isoformat()


def range_label(day, today=None):
    """How long ago a day was, as a range: 'in the past year', '1–2 yrs ago', ... '10+ yrs ago'."""
    return when_said(range_of(day, today))


def range_of(day, today=None):
    """The bucket a day falls in as of today; `unknown` without a day."""
    if not day:
        return "unknown"
    years = ((today or date.today()) - date.fromisoformat(day[:10])).days / 365.25
    return next((key for limit, key in ((1, "past_year"), (2, "1_2_years"), (5, "2_5_years"), (10, "5_10_years"))
                 if years < limit), "over_10_years")


def last_label(last, last_dated, today=None):
    """The range of the last time a recipe was made, when that is a remembered cooking rather than a dated one."""
    if last and (last_dated is None or last > last_dated):
        return range_label(last, today)
    return None


def when_said(bucket):
    """What the editor said when they recorded it, in words: 'in the past year', '2–5 yrs ago', 'date unknown'."""
    if bucket == "past_year":
        return "in the past year"
    if bucket == "unknown":
        return "date unknown"
    return f"{BUCKETS[bucket][0]} ago" if bucket in BUCKETS else str(bucket)


# --------------------------------------------------------------------------- reading and writing them
# Imported here, below the pure helpers: dinnerlog and cook read those at import, and app imports them.
from flask import abort, g, jsonify, request  # noqa: E402

from app import app, db, editor_required, make_err  # noqa: E402


def entries_for(con, recipe_ids):
    """{recipe id: its remembered cookings, newest first (unknown dates last)}, for the recipes that have any. The
    stored day is an approximation, so it is never sent: `range` and `label` are the range it falls in today."""
    out = {}
    ids = list(recipe_ids)
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for r in con.execute("SELECT id, recipe_id, bucket, day, rating, created_at FROM remembered WHERE recipe_id IN "
                             f"({','.join('?' * len(part))}) ORDER BY coalesce(day, '') DESC, id DESC", part):
            out.setdefault(r["recipe_id"], []).append(
                {"id": r["id"], "bucket": r["bucket"], "range": range_of(r["day"]),
                 "label": range_label(r["day"]) if r["day"] else "Date unknown",
                 "stars": r["rating"], "created_at": r["created_at"]})
    return out


def entries(con, recipe_id):
    """One recipe's remembered cookings (see entries_for)."""
    return entries_for(con, [recipe_id]).get(recipe_id, [])


def add(con, recipe_id, bucket, stars, editor):
    """Record one remembered cooking; returns its id. The caller commits. A bad bucket or rating is a ValueError with
    the message to show; a recipe that isn't there is a LookupError."""
    import changes
    if not isinstance(bucket, str) or bucket not in BUCKETS:
        raise ValueError(WHEN_ERROR)
    rating = rating_from_stars(stars)
    if not con.execute("SELECT 1 FROM recipes WHERE id=?", (recipe_id,)).fetchone():
        raise LookupError("No such recipe")
    rec = changes.Recorder(con, op="remembered", actor=editor)
    rec.recipe(recipe_id)
    mid = con.execute("INSERT INTO remembered(recipe_id, bucket, day, rating, created_by) VALUES (?,?,?,?,?)",
                      (recipe_id, bucket, approx_day(bucket), rating, editor)).lastrowid
    rec.finish()
    return mid


def remove(con, recipe_id, entry_id):
    """Delete one of this recipe's remembered cookings; False when it has no such entry. The caller commits."""
    import changes
    if not con.execute("SELECT 1 FROM remembered WHERE id=? AND recipe_id=?", (entry_id, recipe_id)).fetchone():
        return False
    rec = changes.Recorder(con, op="remembered")
    rec.recipe(recipe_id)
    con.execute("DELETE FROM remembered WHERE id=? AND recipe_id=?", (entry_id, recipe_id))
    rec.finish()
    return True


# --------------------------------------------------------------------------- routes (editors only)
def _panel(con, rid):
    """The panel's list and the recipe's made line, both as an editor sees them."""
    import dinnerlog
    last_made = con.execute("SELECT last_made FROM recipes WHERE id=?", (rid,)).fetchone()[0]
    stats = dinnerlog.cooked_stats_for([rid]).get(rid, {})
    line = {"cooked_count": stats.get("cooked_count", 0), "cooked_avg": stats.get("cooked_avg"),
            "cooked_last": stats.get("cooked_last"), "cooked_last_label": stats.get("cooked_last_label")}
    line["made"] = bool(line["cooked_count"] or last_made)
    return {"entries": entries(con, rid), "recipe": line}


def _recipe_or_404(con, rid):
    if not con.execute("SELECT 1 FROM recipes WHERE id=?", (rid,)).fetchone():
        abort(404)


@app.get("/admin/api/recipes/<int:rid>/made-before")
@editor_required
def made_before_list(rid):
    con = db()
    _recipe_or_404(con, rid)
    return jsonify(_panel(con, rid))


@app.post("/admin/api/recipes/<int:rid>/made-before")
@editor_required
def made_before_add(rid):
    con = db()
    _recipe_or_404(con, rid)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return make_err(400, "Send a JSON object with when and stars")
    try:
        add(con, rid, data.get("when"), data.get("stars"), g.editor)
    except ValueError as e:
        con.rollback()
        return make_err(400, str(e))
    con.commit()
    return jsonify(_panel(con, rid)), 201


@app.delete("/admin/api/recipes/<int:rid>/made-before/<int:mid>")
@editor_required
def made_before_remove(rid, mid):
    con = db()
    if not remove(con, rid, mid):
        abort(404)
    con.commit()
    return jsonify(_panel(con, rid))
