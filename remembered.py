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

RATING_ERROR = "Rating is 0.5–5 stars, in half stars"

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS remembered (
  id INTEGER PRIMARY KEY,
  recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  bucket TEXT NOT NULL, day TEXT, rating INTEGER,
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
    """Stars (0.5 to 5, in halves) as the stored half-star integer; None or "" is no rating."""
    if stars is None or stars == "":
        return None
    try:
        if isinstance(stars, bool):
            raise ValueError
        value = float(stars)
        if not math.isfinite(value) or value * 2 != int(value * 2) or not 0.5 <= value <= 5:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(RATING_ERROR) from None
    return int(value * 2)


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
    years = ((today or date.today()) - date.fromisoformat(day[:10])).days / 365.25
    if years < 1:
        return "in the past year"
    if years < 2:
        return "1–2 yrs ago"
    if years < 5:
        return "2–5 yrs ago"
    if years < 10:
        return "5–10 yrs ago"
    return "10+ yrs ago"


def last_label(last, last_dated, today=None):
    """The range of the last time a recipe was made, when that is a remembered cooking rather than a dated one."""
    if last and (last_dated is None or last > last_dated):
        return range_label(last, today)
    return None
