"""Remembered cookings ("made before"): the table, the `cookings` view that unions them with Dinner Log's
`cooked`, and the range helpers (bucket -> approximate day -> label)."""
import os, sys, tempfile
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("CF_TEAM_DOMAIN", "team.example.com")
os.environ.setdefault("CF_AUD", "aud123")
import app as A  # noqa: E402
import dinnerlog as DL  # noqa: E402
import remembered as RM  # noqa: E402

TODAY = date(2026, 12, 15)


def test_approx_day_offsets():
    assert RM.approx_day("past_year", TODAY) == "2026-06-18"
    assert RM.approx_day("over_10_years", TODAY) == "2014-12-18"
    for key, (_label, offset) in RM.BUCKETS.items():
        if offset is not None:
            assert RM.approx_day(key, TODAY) == (TODAY - timedelta(days=offset)).isoformat()
    assert RM.approx_day("unknown", TODAY) is None
    with pytest.raises(ValueError):
        RM.approx_day("bogus", TODAY)


def test_buckets_are_fixed():
    assert {k: v for k, v in RM.BUCKETS.items()} == {
        "past_year": ("Past year", 180), "1_2_years": ("1–2 yrs", 548), "2_5_years": ("2–5 yrs", 1278),
        "5_10_years": ("5–10 yrs", 2738), "over_10_years": ("10+ yrs", 4380), "unknown": ("Don't know", None)}
    assert list(RM.BUCKETS)[-1] == "unknown"


def test_range_label_boundaries():
    def at(days):
        return (TODAY - timedelta(days=days)).isoformat()
    assert RM.range_label(at(0), TODAY) == "in the past year"
    assert RM.range_label(at(364), TODAY) == "in the past year"
    assert RM.range_label(at(366), TODAY) == "1–2 yrs ago"
    assert RM.range_label(at(1278), TODAY) == "2–5 yrs ago"
    assert RM.range_label(at(2738), TODAY) == "5–10 yrs ago"
    assert RM.range_label(at(4380), TODAY) == "10+ yrs ago"
    expect = {"past_year": "in the past year", "1_2_years": "1–2 yrs ago", "2_5_years": "2–5 yrs ago",
              "5_10_years": "5–10 yrs ago", "over_10_years": "10+ yrs ago"}
    for key, label in expect.items():
        assert RM.range_label(RM.approx_day(key, TODAY), TODAY) == label


def test_last_label():
    assert RM.last_label("2023-01-01", "2026-01-01", TODAY) is None
    assert RM.last_label("2023-01-01", None, TODAY) == "2–5 yrs ago"
    assert RM.last_label("2026-02-01", "2026-01-01", TODAY) == "in the past year"
    assert RM.last_label(None, None, TODAY) is None
    assert RM.last_label(None, "2026-01-01", TODAY) is None


def test_rating_from_stars():
    assert RM.rating_from_stars(3.5) == 7
    assert RM.rating_from_stars(0.5) == 1
    assert RM.rating_from_stars(5) == 10
    assert RM.rating_from_stars(None) is None
    assert RM.rating_from_stars("") is None
    for bad in (0, 5.5, 3.3, "x"):
        with pytest.raises(ValueError, match="Rating is 0.5–5 stars, in half stars"):
            RM.rating_from_stars(bad)


@pytest.fixture()
def con():
    A.init_db()
    c = A.connect()
    yield c
    c.rollback()
    c.close()


def a_recipe(con):
    return con.execute("SELECT id, book_id FROM recipes ORDER BY id LIMIT 1").fetchone()


def test_pull_keeps_remembered(con):
    rid, bid = a_recipe(con)
    con.execute("INSERT INTO remembered(recipe_id, bucket, day, rating) VALUES (?,?,?,?)",
                (rid, "2_5_years", RM.approx_day("2_5_years", TODAY), 8))
    con.commit()
    DL.store_snapshot(con, [], '"t"')
    DL.rebuild_cooked(con, force=True)
    rows = con.execute("SELECT recipe_id, book_id, day, rating, src FROM cookings WHERE src='memory'").fetchall()
    assert [tuple(r) for r in rows] == [(rid, bid, RM.approx_day("2_5_years", TODAY), 8, "memory")]
    assert con.execute("SELECT COUNT(*) FROM remembered").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM cookings WHERE src='dl'").fetchone()[0] == \
        con.execute("SELECT COUNT(*) FROM cooked").fetchone()[0]


def test_recipe_delete_cascades(con):
    bid = con.execute("INSERT INTO books(title, status) VALUES ('Remembered cascade', 'owned')").lastrowid
    rid = con.execute("INSERT INTO recipes(book_id, name, page, page_sort) VALUES (?,?,?,?)",
                      (bid, "Cascade dish", "1", 1)).lastrowid
    con.execute("INSERT INTO remembered(recipe_id, bucket) VALUES (?, 'unknown')", (rid,))
    con.commit()
    con.execute("DELETE FROM recipes WHERE id=?", (rid,))
    con.commit()
    assert con.execute("SELECT COUNT(*) FROM remembered WHERE recipe_id=?", (rid,)).fetchone()[0] == 0
