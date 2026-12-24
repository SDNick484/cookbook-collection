"""What to cook, stats and shelf tracking, registered onto the core app.

cook_rank() is the one ranking behind the Cook page, /admin/api/suggest, the MCP suggest_recipes tool and Dinner
Log's "Pick for tonight" (/admin/api/pick); the rest are thin wrappers. Also the collection stats and marking a
book as out on loan.
"""
import random
from datetime import date, timedelta

from flask import abort, jsonify, request

import app as core
from app import app, db, editor_required, fold, make_err, clean
import dinnerlog
import remembered


# ======================================================== shelf tracking
@app.post("/admin/api/books/<int:book_id>/shelf")
@editor_required
def shelf(book_id):
    out = bool(request.get_json(force=True).get("out"))
    con = db()
    if not con.execute("SELECT 1 FROM books WHERE id=?", (book_id,)).fetchone():
        abort(404)
    import changes
    rec = changes.Recorder(con)
    rec.book(book_id)
    if out:
        con.execute("UPDATE books SET status='out', out_since=date('now','localtime'), updated_at=CURRENT_TIMESTAMP "
                    "WHERE id=?", (book_id,))
    else:
        con.execute("UPDATE books SET status='owned', out_since=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (book_id,))
    rec.finish()
    con.commit()
    return core.get_book(book_id, private=True)


# ======================================================== what to cook: one ranking
# cook_rank() is the only query and ordering for "what should we cook?". Four callers shape its rows:
# the Cook page (/admin/api/cook), /admin/api/suggest and the MCP suggest_recipes (suggest()), and Dinner Log's
# "Pick for tonight" (/admin/api/pick, pick()).
SUGGEST_MODES = {
    "want": "Starred but never cooked",
    "untried": "Never cooked",
    "neglected": "From a book we haven't cooked from in a year",
    "favorites": "Old favorites (rated 8+, not in 3 months)",
}
COOK_MODES = {
    "any": "Anything",
    "new": "Never made",
    "stale": "Made before, but not lately",
    "rested": "Not made lately (never made counts)",
    "want": "Starred, not yet made",
    "neglected": SUGGEST_MODES["neglected"],
    "fav": "Old favorites (rated 8+, not made lately)",
}
COOK_REST_DAYS = 90   # "lately" on the Cook page and for old favorites; Dinner Log's picker rests a dish for 21
COOK_MAX_LIMIT = 50
PICK_MODES = ("any", "fav", "new", "neglected")
PICK_FAV_MIN = 8      # the line Dinner Log draws for a favorite (its ratings are 1–10)
PICK_MAX_TERMS = 5    # ingredients per list
# Each recipe's cooking history: Dinner Log dinners matched to it and cookings an editor remembered (the `cookings`
# view), plus what an editor typed on the recipe. A remembered day is approximate: PICK_LAST (any cooking) orders and
# rests recipes, PICK_LAST_DATED (Dinner Log or the typed date) is the one sent as a real date.
PICK_HIST = ("LEFT JOIN (SELECT recipe_id, max(rating) AS best, max(day) AS last, "
             "max(CASE WHEN src='dl' THEN day END) AS last_dl, count(*) AS times, round(avg(rating), 1) AS avg "
             f"FROM {remembered.COOKINGS} WHERE recipe_id IS NOT NULL GROUP BY recipe_id) h ON h.recipe_id=r.id")
PICK_BEST = "coalesce(r.rating, h.best, 0)"  # the recipe's own rating, else the best of its cookings
PICK_LAST = "nullif(max(coalesce(h.last, ''), coalesce(r.last_made, '')), '')"
PICK_LAST_DATED = "nullif(max(coalesce(h.last_dl, ''), coalesce(r.last_made, '')), '')"
NEVER_MADE = "h.recipe_id IS NULL AND r.last_made IS NULL"
# "A book we haven't cooked from in a year" (cookbooks only: not websites or the house book; each ? is the date a year
# ago). The neglected Cook mode and Stats' Shelf check both use it, so they always name the same books. A remembered
# cooking counts by its approximate day; one with no day ("don't know") never makes a book recent.
QUIET_BOOK = ("b.kind IS NULL "
              f"AND b.id NOT IN (SELECT book_id FROM {remembered.COOKINGS} WHERE book_id IS NOT NULL AND day >= ?) "
              "AND b.id NOT IN (SELECT book_id FROM recipes WHERE last_made >= ?)")


# Ingredients in season by month (1 = January), for a temperate Northern Hemisphere and deliberately generic. A name
# is matched exactly like an ingredient chip (ingredients.ingredient_condition): the tag it resolves to, the title, or
# a house recipe's ingredient lines, so write it the way the chips are named (plural where EYB's are).
SEASONS = {
    1: ("blood oranges", "grapefruit", "kale", "leeks", "brussels sprouts", "cabbage", "parsnips", "celery root",
        "radicchio", "winter squash", "turnips"),
    2: ("blood oranges", "grapefruit", "kale", "leeks", "cabbage", "parsnips", "celery root", "radicchio", "turnips",
        "beets", "fennel"),
    3: ("leeks", "kale", "spinach", "radishes", "fennel", "artichokes", "rhubarb", "watercress", "chives"),
    4: ("asparagus", "artichokes", "peas", "radishes", "spinach", "rhubarb", "watercress", "fava beans", "morels",
        "ramps"),
    5: ("asparagus", "peas", "strawberries", "rhubarb", "radishes", "fava beans", "artichokes", "spinach",
        "watercress", "mint"),
    6: ("strawberries", "peas", "cherries", "zucchini", "green beans", "fava beans", "apricots", "basil",
        "cucumbers", "beets"),
    7: ("tomatoes", "corn", "zucchini", "peaches", "cherries", "green beans", "cucumbers", "basil", "blueberries",
        "eggplant", "bell peppers", "apricots"),
    8: ("tomatoes", "corn", "peaches", "eggplant", "zucchini", "bell peppers", "figs", "basil", "cucumbers",
        "green beans", "plums", "melon", "blueberries"),
    9: ("tomatoes", "corn", "apples", "pears", "figs", "eggplant", "bell peppers", "plums", "grapes", "winter squash",
        "chard", "fennel"),
    10: ("apples", "pears", "winter squash", "pumpkin", "sweet potatoes", "brussels sprouts", "cauliflower",
         "broccoli", "kale", "cranberries", "grapes", "fennel", "chard"),
    11: ("apples", "pears", "pumpkin", "winter squash", "sweet potatoes", "brussels sprouts", "cranberries",
         "cauliflower", "kale", "parsnips", "turnips", "leeks", "celery root", "pomegranate"),
    12: ("winter squash", "brussels sprouts", "cranberries", "oranges", "grapefruit", "clementines", "kale", "leeks",
         "parsnips", "celery root", "sweet potatoes", "pomegranate", "cabbage"),
}
SEASON_BOOST = 1.5   # a recipe using at least one ingredient in season this month; one boost however many match


def in_season_for(con, month, ids):
    """{recipe id: [in-season ingredient names it uses]} for the recipes in `ids`: one statement however long the
    month's list is (a UNION ALL, one arm per ingredient), matched like the ingredient chips."""
    import ingredients
    names = SEASONS.get(month, ())
    arms, args = [], []
    for name in names:
        cond, a = ingredients.ingredient_condition(con, name, private=True)
        arms.append(f"SELECT r.id AS rid, ? AS ing FROM recipes r WHERE {cond}")
        args += [name, *a]
    found = {}
    if arms and ids:
        wanted = set(ids)
        for rid, ing in con.execute(" UNION ALL ".join(arms), args):
            if rid in wanted:
                found.setdefault(rid, []).append(ing)
    order = {n: i for i, n in enumerate(names)}
    return {rid: sorted(set(v), key=order.get) for rid, v in found.items()}


def pick_terms(raw):
    """'chicken, leeks' -> ['chicken', 'leeks']: trimmed, de-duplicated by fold(), at most PICK_MAX_TERMS."""
    out, seen = [], set()
    for s in str(raw or "").split(","):
        s = (clean(s) or "")[:40]
        if s and fold(s) not in seen:
            seen.add(fold(s))
            out.append(s)
    return out[:PICK_MAX_TERMS]


def cook_rank(mode="any", include=(), exclude=(), cuisine=None, tag=None, rest_days=COOK_REST_DAYS, seed=None,
              today=None, offset=0, n=20, star_boost=1):
    """Recipes worth cooking, in the order to show them: {mode, pool, offset, next_offset, title_only, recipes}.

    mode  any: every recipe  new: never made  want: starred and never made
          stale: made before, but not within rest_days  rested: not made within rest_days (never made counts)
          fav: rated >= PICK_FAV_MIN (Dinner Log or the recipe's own), not made within rest_days
          neglected: from a cookbook we haven't cooked from in a year (never counts)
    "Made" is a Dinner Log dinner matched to the recipe, a cooking an editor remembered, or the date an editor typed
    on it. Each row has `last_cooked` (any of those; what rest_days and the modes use), `last_dated` (Dinner Log or
    the typed date only) and `last_label`, the range to show when the latest is a remembered cooking.
    include  every one must be used: tagged with it or in the title, exactly like the ingredient chips.
    exclude  drop recipes that use any of them. Tags cover only some recipes and few ingredients, so this is best
             effort; `title_only` lists the ones with no tag at all.
    Order: a weighted random draw, best candidates first, reproducible for a seed (so paging through it is stable).
    Weight: the ingredient match score (title beats tag, see ingredients.ranked), x star_boost for starred recipes
    outside fav, and in fav 1 + how far the rating clears the bar; then x SEASON_BOOST for a recipe that uses an
    ingredient in season in `today`'s month (SEASONS), whatever the mode. That is a nudge to the draw, not a filter:
    nothing is dropped, and each result lists what matched as `in_season`. A seed is reproducible within a month. A book's first recipe comes before any book's
    second, so a heavily indexed book doesn't dominate."""
    if mode not in COOK_MODES:
        raise ValueError("mode must be one of " + ", ".join(COOK_MODES))
    import ingredients  # private=True below: every caller of cook_rank is editor-only (or Dinner Log's token)
    dinnerlog.ensure_synced()
    con = db()
    today = today or date.today()
    rest = (today - timedelta(days=max(0, rest_days))).isoformat()
    year_ago = (today - timedelta(days=365)).isoformat()
    where, args = ["b.status NOT IN ('gone','wanted')"], []
    if cuisine:
        cond, a = core.cuisine_condition(cuisine)
        where.append(cond)
        args += a
    if tag:
        where.append("b.id IN (SELECT bt.book_id FROM book_tags bt JOIN tags t ON t.id=bt.tag_id WHERE t.name=?)")
        args.append(tag)
    for name in include:
        cond, a = ingredients.ingredient_condition(con, name, private=True)
        where.append(cond)
        args += a
    for name in exclude:
        cond, a = ingredients.ingredient_condition(con, name, private=True)
        where.append(f"NOT {cond}")
        args += a
    if mode == "new":
        where.append(NEVER_MADE)
    elif mode == "want":
        where += ["r.want_to_try=1", NEVER_MADE]
    elif mode == "stale":
        where += [f"NOT ({NEVER_MADE})", f"coalesce({PICK_LAST}, '') < ?"]  # a "don't know" cooking is made, never recent
        args.append(rest)
    elif mode == "rested":
        where.append(f"coalesce({PICK_LAST}, '') < ?")
        args.append(rest)
    elif mode == "fav":
        where += [f"{PICK_BEST} >= ?", f"coalesce({PICK_LAST}, '') < ?"]
        args += [PICK_FAV_MIN, rest]
    elif mode == "neglected":
        where.append(QUIET_BOOK)
        args += [year_ago, year_ago]
    base = f" FROM recipes r JOIN books b ON b.id=r.book_id {PICK_HIST} WHERE " + " AND ".join(where)

    terms = ingredients.search_terms("", " ".join(include))
    scored = {x["id"]: x for x in ingredients.ranked(con, base, args, terms, private=True)} if terms else {}
    rows = [dict(r) for r in con.execute(
        "SELECT r.id, r.uid, r.name, r.heading, r.page, r.url, r.want_to_try, r.rating, r.notes, r.last_made, "
        "b.id AS book_id, b.uid AS book_uid, b.title AS book_title, b.kind, b.cuisine, b.status, "
        f"{PICK_BEST} AS best, {PICK_LAST} AS last_cooked, {PICK_LAST_DATED} AS last_dated, "
        "coalesce(h.times, 0) AS times_cooked, h.avg AS cooked_avg, h.last AS hist_last, h.last_dl AS hist_last_dl"
        + base, args)]
    for r in rows:
        r["last_label"] = remembered.last_label(r["last_cooked"], r["last_dated"])

    seasonal = in_season_for(con, today.month, [r["id"] for r in rows])
    rng = random.Random(seed)
    keyed = []
    for r in rows:
        w = max(scored[r["id"]]["score"], 0.25) if r["id"] in scored else 1.0
        if mode == "fav":
            w *= 1 + (r["best"] - PICK_FAV_MIN)
        elif r["want_to_try"]:
            w *= star_boost
        r["in_season"] = seasonal.get(r["id"], [])
        if r["in_season"]:
            w *= SEASON_BOOST
        r["match"] = scored[r["id"]]["match"] if r["id"] in scored else None
        keyed.append((rng.random() ** (1.0 / w), r))  # Efraimidis–Spirakis: weighted order in one sort
    keyed.sort(key=lambda kr: -kr[0])
    first, later, books = [], [], set()
    for _, r in keyed:  # each book's best-drawn recipe first, then everything else in draw order
        if r["book_id"] in books:
            later.append(r)
        else:
            books.add(r["book_id"])
            first.append(r)
    ordered = first + later
    offset, n = max(0, int(offset)), max(1, int(n))
    page = ordered[offset:offset + n]
    title_only = [s for s in [*include, *exclude] if not ingredients.resolve(con, s)]
    return {"mode": mode, "pool": len(rows), "offset": offset, "title_only": title_only, "recipes": page,
            "next_offset": offset + len(page) if offset + len(page) < len(ordered) else None}


SUGGEST_TO_COOK = {"want": "want", "untried": "new", "neglected": "neglected", "favorites": "fav"}


def suggest(mode="want", cuisine=None, tag=None, n=5, seed=None):
    """Random dinner ideas (MCP suggest_recipes, /admin/api/suggest)."""
    if mode not in SUGGEST_MODES:
        raise ValueError("unknown mode")
    res = cook_rank(SUGGEST_TO_COOK[mode], cuisine=cuisine, tag=tag, seed=seed, n=n)
    keys = ("id", "name", "heading", "page", "url", "want_to_try", "rating", "notes", "last_made",
            "book_id", "book_title", "cuisine", "status", "in_season")
    recipes = []
    for r in res["recipes"]:
        d = {k: r[k] for k in keys}
        if r["times_cooked"]:
            d.update(cooked_count=r["times_cooked"], cooked_avg=r["cooked_avg"], cooked_last=r["hist_last"],
                     cooked_last_label=remembered.last_label(r["hist_last"], r["hist_last_dl"]))
        recipes.append(d)
    return {"mode": mode, "label": SUGGEST_MODES[mode], "pool": res["pool"], "recipes": recipes}




@app.get("/admin/api/suggest")
@editor_required
def suggest_route():
    try:
        return jsonify(suggest(request.args.get("mode", "want"), request.args.get("cuisine") or None,
                               request.args.get("tag") or None, min(int(request.args.get("n", 5)), 20)))
    except ValueError as e:
        return make_err(400, str(e))


def thumbs_for(ids):
    """{recipe id: URL of the thumbnail of its newest photo} for the recipes that have one."""
    if not ids:
        return {}
    from photos import thumb_name
    out = {}
    for rid, file in db().execute(
            f"SELECT recipe_id, file FROM recipe_photos WHERE recipe_id IN ({','.join('?' * len(ids))}) "
            "ORDER BY coalesce(taken_on, substr(created_at, 1, 10)) DESC, id DESC", list(ids)):
        out.setdefault(rid, f"/photos/{thumb_name(file)}")
    return out


@app.get("/admin/api/cook")
@editor_required
def cook_route():
    """The Cook page. GET ?mode=any|new|stale|want|rested|neglected|fav &with=chicken&with=leeks &cuisine=French
    &limit=20 (at most 50) &offset=0 &seed=7 &rest=90. A seed keeps the order the same from one page to the next;
    next_offset is null on the last page."""
    p = request.args
    try:
        limit, offset, rest = int(p.get("limit", 20)), int(p.get("offset", 0)), int(p.get("rest", COOK_REST_DAYS))
    except ValueError:
        return make_err(400, "limit, offset and rest must be whole numbers")
    limit, offset, rest = max(1, min(limit, COOK_MAX_LIMIT)), max(0, offset), max(0, min(rest, 3650))
    include = pick_terms(",".join(p.getlist("with")))
    try:
        res = cook_rank(p.get("mode") or "any", include, cuisine=p.get("cuisine") or None, rest_days=rest,
                        seed=(p.get("seed") or "")[:40] or None, offset=offset, n=limit)
    except ValueError as e:
        return make_err(400, str(e))
    thumbs = thumbs_for([r["id"] for r in res["recipes"]])
    recipes = [{"id": r["id"], "uid": r["uid"], "name": r["name"], "heading": r["heading"], "page": r["page"],
                "url": r["url"], "book_id": r["book_id"], "book_uid": r["book_uid"], "book_title": r["book_title"],
                "book_status": r["status"],
                "online": r["kind"] == "online", "house": r["kind"] == "house", "starred": bool(r["want_to_try"]),
                "times_made": r["times_cooked"], "last_made": r["last_cooked"], "last_made_label": r["last_label"],
                "best_rating": r["best"] or None,
                "match": r["match"], "in_season": r["in_season"], "photo": thumbs.get(r["id"])} for r in res["recipes"]]
    return jsonify(mode=res["mode"], label=COOK_MODES[res["mode"]], include=include, title_only=res["title_only"],
                   pool=res["pool"], limit=limit, offset=res["offset"], next_offset=res["next_offset"],
                   recipes=recipes)


# ======================================================== Dinner Log's "Pick for tonight"
def pick(mode="any", include=(), exclude=(), n=10, rest_days=21, seed=None, today=None):
    """Recipes for Dinner Log's "Pick for tonight": a weighted random draw, best candidates first.

    mode  fav: best rating (from Dinner Log or the recipe itself) >= PICK_FAV_MIN, not cooked in rest_days
          new: never cooked
          neglected: from a cookbook we haven't cooked from in a year (so rest_days never applies)
          any: not cooked in rest_days (never cooked counts)
    include / exclude and the weights are cook_rank's; starred recipes outside fav mode count x3 here.
    Remembered cookings count (made, times_cooked, best_rating), but `last_cooked` is the last dated cooking (a
    Dinner Log dinner or the date typed on the recipe): Dinner Log never gets an approximate day."""
    if mode not in PICK_MODES:
        raise ValueError("mode must be one of " + ", ".join(PICK_MODES))
    res = cook_rank({"any": "rested", "fav": "fav", "new": "new", "neglected": "neglected"}[mode], include, exclude, rest_days=rest_days,
                    seed=seed, today=today, n=n, star_boost=3)
    out = [{"id": r["id"], "uid": r["uid"], "name": r["name"], "page": r["page"], "url": r["url"],
            "book_id": r["book_id"], "book_uid": r["book_uid"], "book_title": r["book_title"],
            "online": r["kind"] == "online",
            "starred": bool(r["want_to_try"]), "best_rating": r["best"] or None,
            "last_cooked": r["last_dated"], "times_cooked": r["times_cooked"], "match": r["match"],
            "in_season": r["in_season"]}
           for r in res["recipes"]]
    # Dinner Log names of every dinner matched to a recipe here, so Dinner Log can leave those dishes to this
    # list (which knows their ingredient tags) instead of offering them twice.
    linked = [r[0] for r in db().execute("SELECT DISTINCT meal_name FROM cooked WHERE recipe_id IS NOT NULL "
                                         "AND meal_name IS NOT NULL ORDER BY meal_name")]
    return {"mode": mode, "include": list(include), "exclude": list(exclude), "title_only": res["title_only"],
            "pool": res["pool"], "recipes": out, "linked_dinners": linked}


@app.get("/admin/api/pick")
@core.reader_required
def pick_route():
    """GET ?mode=any|fav|new|neglected&with=chicken,leeks&without=pork&n=10&rest=21. Read-only; Dinner Log calls it
    over localhost with READ_TOKEN."""
    p = request.args
    try:
        n = max(1, min(int(p.get("n", 10)), 50))
        rest = max(0, min(int(p.get("rest", 21)), 3650))
        return jsonify(pick(p.get("mode") or "any", pick_terms(",".join(p.getlist("with"))),
                            pick_terms(",".join(p.getlist("without"))), n, rest, p.get("seed")))
    except ValueError as e:
        return make_err(400, str(e))


# ======================================================== stats
OWNED = "b.status NOT IN ('gone','wanted') AND b.kind IS NULL"  # cookbooks on the shelves (or out/loaned)


def by_name(con, column):
    """Owned books per value of a free-text books column, grouping spellings that differ only by case or
    accents ("Ten Speed Press" / "ten speed press") under the most common one."""
    groups = {}
    for name, n in con.execute(f"SELECT {column}, count(*) FROM books b WHERE {OWNED} "
                               f"AND trim(coalesce({column}, '')) <> '' GROUP BY {column}"):
        g = groups.setdefault(fold(name), {"name": name, "books": 0, "top": 0})
        g["books"] += n
        if n > g["top"]:
            g["name"], g["top"] = name, n
    return sorted(({"name": g["name"], "books": g["books"]} for g in groups.values()),
                  key=lambda g: (-g["books"], fold(g["name"])))


def collection_stats(con):
    """How the collection breaks down: by author, publisher, tag, decade, format and book rating."""
    one = lambda sql: con.execute(sql).fetchone()[0]
    ranked = lambda sql: sorted((dict(r) for r in con.execute(sql)), key=lambda r: (-r["books"], fold(r["name"])))
    return {
        "by_author": ranked(f"SELECT a.name, count(*) AS books FROM authors a JOIN book_authors ba ON ba.author_id=a.id "
                            f"JOIN books b ON b.id=ba.book_id WHERE {OWNED} GROUP BY a.id"),
        "by_publisher": by_name(con, "b.publisher"),
        "by_tag": ranked(f"SELECT t.name, count(*) AS books FROM tags t JOIN book_tags bt ON bt.tag_id=t.id "
                         f"JOIN books b ON b.id=bt.book_id WHERE {OWNED} GROUP BY t.id"),
        "by_decade": [{"name": f"{r[0]}s", "books": r[1]} for r in con.execute(
            f"SELECT (b.year / 10) * 10 AS d, count(*) FROM books b WHERE {OWNED} AND b.year > 0 GROUP BY d ORDER BY d")],
        "by_format": by_name(con, "b.format"),
        "ratings": [dict(r) for r in con.execute(
            f"SELECT b.rating AS stars, count(*) AS books FROM books b WHERE {OWNED} AND b.rating IS NOT NULL "
            "GROUP BY b.rating ORDER BY b.rating DESC")],
        "rating_avg": one(f"SELECT round(avg(b.rating), 1) FROM books b WHERE {OWNED} AND b.rating IS NOT NULL"),
        "missing": {k: one(f"SELECT count(*) FROM books b WHERE {OWNED} AND {cond}") for k, cond in (
            ("author", "b.id NOT IN (SELECT book_id FROM book_authors)"),
            ("publisher", "trim(coalesce(b.publisher, '')) = ''"),
            ("year", "coalesce(b.year, 0) <= 0"),
            ("format", "trim(coalesce(b.format, '')) = ''"))},
    }


# A cookbook nobody has cooked from: no dinner matched to it, no recipe in it remembered as made, and no recipe in it
# with a date or rating typed on it.
NEVER_COOKED_BOOK = (f"b.id NOT IN (SELECT book_id FROM {remembered.COOKINGS} WHERE book_id IS NOT NULL) "
                     "AND b.id NOT IN (SELECT book_id FROM recipes WHERE last_made IS NOT NULL OR rating IS NOT NULL)")
SHELF_TOP = 10  # rows in Shelf check's "most cooked, no rating"


def labelled(rows):
    """Rows with `last` and `last_dated`: `last_label` set (the range when the latest is remembered), the helper
    column dropped."""
    out = []
    for r in rows:
        d = dict(r)
        d["last_label"] = remembered.last_label(d["last"], d.pop("last_dated"))
        out.append(d)
    return out


def books_by_dinners(con, extra="", limit=SHELF_TOP):
    """Cookbooks by how many times we cooked from them (Dinner Log dinners and remembered cookings), most first
    (the Stats bars and Shelf check share this)."""
    return labelled(con.execute(
        "SELECT b.id, b.title, count(*) AS n, max(c.day) AS last, max(CASE WHEN c.src='dl' THEN c.day END) AS last_dated "
        f"FROM {remembered.COOKINGS} c JOIN books b ON b.id=c.book_id "
        f"WHERE b.kind IS NULL{extra} GROUP BY b.id ORDER BY n DESC, last DESC LIMIT ?", (limit,)))


def index_coverage(con):
    """Cookbooks on the shelves, and how many have an index in the catalog (the Stats tiles and Shelf check)."""
    one = lambda sql: con.execute(sql).fetchone()[0]
    total = one(f"SELECT count(*) FROM books b WHERE {OWNED}")
    indexed = one(f"SELECT count(*) FROM books b WHERE {OWNED} AND EXISTS (SELECT 1 FROM recipes r WHERE r.book_id=b.id)")
    return {"total": total, "indexed": indexed, "not_indexed": total - indexed}


def shelf_check(con, today=None):
    """Editors' "Shelf check": what the collection is neglecting. Built from the same pieces as the rest of Stats:
    `lapsed` are cookbooks cooked from before but not in the last year (the books the neglected Cook mode draws
    from, minus the never-cooked ones, which Stats lists as `never_cooked`), longest ago first, with the date;
    `unrated_most_cooked` the books we cook from most that have no star rating; `index` how many have an index."""
    year_ago = ((today or date.today()) - timedelta(days=365)).isoformat()
    typed = "coalesce((SELECT max(last_made) FROM recipes WHERE book_id=b.id), '')"
    lapsed = labelled(con.execute(
        f"SELECT b.id, b.title, nullif(max(coalesce((SELECT max(day) FROM {remembered.COOKINGS} WHERE book_id=b.id), ''), "
        f"{typed}), '') AS last, nullif(max(coalesce((SELECT max(day) FROM cooked WHERE book_id=b.id), ''), "
        f"{typed}), '') AS last_dated "
        f"FROM books b WHERE {OWNED} AND {QUIET_BOOK} AND NOT ({NEVER_COOKED_BOOK}) "
        "ORDER BY last IS NULL, last, b.title", (year_ago, year_ago)))
    return {"lapsed": lapsed,
            "unrated_most_cooked": books_by_dinners(con, " AND b.rating IS NULL"),
            "index": index_coverage(con)}


def stats():
    dinnerlog.ensure_synced()
    con = db()
    one = lambda sql, *a: con.execute(sql, a).fetchone()[0]
    year_ago = (date.today() - timedelta(days=365)).isoformat()
    coverage = index_coverage(con)
    months = []
    # Cookbook dinners only, like the other dinner counts: saved websites (kind 'online') and no-book meals are left out.
    for r in con.execute("SELECT substr(c.day,1,7) AS m, count(*) AS n FROM cooked c JOIN books b ON b.id=c.book_id "
                         "WHERE b.kind IS NULL AND c.day >= ? GROUP BY m ORDER BY m",
                         ((date.today().replace(day=1) - timedelta(days=335)).isoformat(),)):
        months.append(dict(r))
    return {
        "books": coverage["total"],
        "online": [dict(r) for r in con.execute(  # recipe websites: not counted as cookbooks
            "SELECT b.id, b.title, count(r.id) AS recipes FROM books b LEFT JOIN recipes r ON r.book_id=b.id "
            "WHERE b.kind='online' GROUP BY b.id ORDER BY recipes DESC")],
        "books_indexed": coverage["indexed"],
        "recipes": one(f"SELECT count(*) FROM recipes r JOIN books b ON b.id=r.book_id WHERE {OWNED}"),  # as in books_indexed
        "want_to_try": one("SELECT count(*) FROM recipes WHERE want_to_try=1"),
        "off_shelf": [dict(r) for r in con.execute(
            "SELECT id, title, out_since FROM books WHERE status='out' ORDER BY out_since")],
        "dinners_from_books": one("SELECT count(*) FROM cooked c JOIN books b ON b.id=c.book_id WHERE b.kind IS NULL"),
        "dinners_last_year": one(
            "SELECT count(*) FROM cooked c JOIN books b ON b.id=c.book_id WHERE b.kind IS NULL AND c.day >= ?",
            year_ago),
        "books_cooked_from": one(  # dinners and remembered cookings, like "Never cooked from"
            f"SELECT count(DISTINCT c.book_id) FROM {remembered.COOKINGS} c JOIN books b ON b.id=c.book_id "
            "WHERE b.kind IS NULL"),
        "top_books": books_by_dinners(con),
        "top_recipes": [dict(r) for r in con.execute(
            "SELECT r.id, r.name, r.heading, b.id AS book_id, b.title AS book_title, count(c.recipe_id) AS n, "
            "round(coalesce(r.rating, avg(c.rating)),1) AS avg FROM recipes r JOIN books b ON b.id=r.book_id "
            f"LEFT JOIN {remembered.COOKINGS} c ON c.recipe_id=r.id WHERE c.rating IS NOT NULL OR r.rating IS NOT NULL "
            "GROUP BY r.id HAVING avg >= 7 ORDER BY avg DESC, n DESC LIMIT 10")],
        "cuisines": [dict(r) for r in con.execute(
            "SELECT coalesce(b.cuisine,'(none)') AS name, count(DISTINCT b.id) AS books, count(c.book_id) AS cooked "
            f"FROM books b LEFT JOIN {remembered.COOKINGS} c ON c.book_id=b.id WHERE {OWNED} "
            "GROUP BY 1 ORDER BY books DESC")],
        "never_cooked": [dict(r) for r in con.execute(
            f"SELECT b.id, b.title FROM books b WHERE {OWNED} AND {NEVER_COOKED_BOOK} ORDER BY b.title")],
        "shelf_check": shelf_check(con),
        "months": months,
        "dinnerlog": dinnerlog.meta_get(con, "dl_synced"),
        **collection_stats(con),
    }


@app.get("/admin/api/stats")
@editor_required
def stats_route():
    return jsonify(stats())


# ======================================================== favorites and highly rated
# Two editor lists of dishes we trust. Favorites are the recipes an editor marked with ♥ (recipes.favorite), and only
# those: a good rating never makes a favorite, since some dishes rate well and are still too much work for a weeknight.
# Highly rated is every recipe whose rating is at least HIGH_RATING, favorite or not. Its rating is the one set on the
# recipe, else the average of its Dinner Log and remembered ratings (as Stats' best-rated panel works it out): an average, so a dish that scored 9 once and 6 twice is not called reliable. `last_made` is the latest
# of any cooking and the typed date, with `last_made_label` when that is a remembered one. Both are editor-only.
HIGH_RATING = PICK_FAV_MIN   # the same line Dinner Log's picker draws for a favorite
LIST_MAX = 1000
LIST_SQL = (
    "SELECT r.id, r.uid, r.name, r.heading, r.page, r.url, r.favorite, r.want_to_try, r.book_id, "
    f"b.title AS book_title, b.kind, h.n AS times_made, {PICK_LAST} AS last_made, {PICK_LAST_DATED} AS last_dated, "
    "round(coalesce(r.rating, h.avg), 1) AS rating "
    "FROM recipes r JOIN books b ON b.id=r.book_id "
    "LEFT JOIN (SELECT recipe_id, count(*) AS n, max(day) AS last, max(CASE WHEN src='dl' THEN day END) AS last_dl, "
    f"avg(rating) AS avg FROM {remembered.COOKINGS} WHERE recipe_id IS NOT NULL GROUP BY recipe_id) h "
    "ON h.recipe_id=r.id "
    f"WHERE {core.IN_COLLECTION} AND ")


def best_list(con, which):
    """`favorites` or `rated`, best first: by rating (unrated favorites last), then times made, then name."""
    score = "round(coalesce(r.rating, h.avg), 1)"
    where = "r.favorite=1" if which == "favorites" else f"{score} >= {HIGH_RATING}"
    rows = con.execute(LIST_SQL + where + f" ORDER BY {score} IS NULL, {score} DESC, coalesce(h.n, 0) DESC, "
                       "fold(r.name) LIMIT ?", (LIST_MAX,))
    rows = rows.fetchall()
    import house
    full = house.detail_ids(con, [r["id"] for r in rows], private=True)   # editor-only lists: every recipe's details
    out = []
    for r in rows:
        d = {**dict(r), "favorite": bool(r["favorite"]), "want_to_try": bool(r["want_to_try"]),
             "times_made": r["times_made"] or 0, "has_detail": r["id"] in full}
        d["last_made_label"] = remembered.last_label(d["last_made"], d.pop("last_dated"))
        out.append(d)
    return out


@app.get("/admin/api/favorites")
@editor_required
def favorites_route():
    dinnerlog.ensure_synced()
    return jsonify(recipes=best_list(db(), "favorites"))


@app.get("/admin/api/highly-rated")
@editor_required
def highly_rated_route():
    dinnerlog.ensure_synced()
    return jsonify(recipes=best_list(db(), "rated"), min_rating=HIGH_RATING)


def migrate(con):
    cols = [r[1] for r in con.execute("PRAGMA table_info(books)")]
    if "out_since" not in cols:
        con.execute("ALTER TABLE books ADD COLUMN out_since TEXT")
    if "rating" not in cols:
        con.execute("ALTER TABLE books ADD COLUMN rating REAL")  # out of 10 in half stars (app.migrate_book_ratings), editors only
