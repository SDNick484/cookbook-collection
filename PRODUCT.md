# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- **Primary: the family, signed in as editors.** Someone at home is deciding what to cook, with an ingredient, a craving, or no idea yet. They need a dish they'll be glad they picked, and the book and page to find it on. When two needs conflict, this moment wins.
- **The same people at other moments:** cooking from an open recipe in the kitchen, choosing a dish at the store with poor signal, and curating the collection (adding books, importing indexes, rating, shelving).
- **Secondary: friends and relatives** who are given the link to the public catalog. They browse what the family owns, and may want to borrow a book. They don't sign in.

## Product Purpose

A catalog of the cookbooks a family owns, searchable down to the individual recipe. It answers "what should we cook?" from books already on the shelf. It works when a search or suggestion ends with someone taking a book down and opening it to the right page.

## Positioning

It searches the recipes inside the physical cookbooks this family owns, and ranks them by the family's own cooking: what was made, how it was rated, what is still untried, and which books are neglected.

## Operating Context

- Used on a phone, a kitchen tablet, and a desktop. There is one interface for all sizes.
- The public catalog is at `/`. The editor is at `/admin`, behind Cloudflare Access.
- Physical books live on named shelves (room, area, shelf) and can be marked as pulled out.
- Cooking history comes from Dinner Log, a separate app, plus "made before" entries for dishes remembered from earlier.
- Recipe pages an editor opened recently can be read offline, for shopping. Offline is read-only.
- Claude can query the catalog over MCP, and editors can ask questions in plain language with Ask. Both are optional.
- Self-hosted as one small service.

## Capabilities and Constraints

**What it does**
- Search across books, authors, and recipes, with ingredient chips and filters for cuisine, tag, and location.
- Cook: suggestions by mode (Never made, Not lately, Want to try, From a neglected book, Any), by ingredient, and by cuisine, with a nudge for what is in season.
- Favorites, Highly rated, Stats, Shelf check, and Wanted books with a price watch.
- House recipes, written by the family. These have full ingredients and steps, scaling, tick-off lists, and step timers.
- Photos ("What we've cooked"): a public page of dishes the family made, one day at a time and newest first, each linked to its book and recipe. Editors can name a special day. Here the food is the point, and the page may feel like a food blog.
- Index import from pasted text, photos, and digital cookbook files. Recent changes, with undo.

**Constraints that affect design**
- Most recipes are index entries: a name, a heading, and usually a page. They have no ingredients, steps, or photo. Some books have no page numbers, some have no index yet (24 of 187 in December 2026), and most have no shelf location recorded. A design can't assume any of these exist.
- Private to editors: ratings, notes, cooking history beyond the public times-made count, favorites, digital copies, recipe websites, and the recipe text of any book other than a published house book. The public side gets no trace of them, counts included.
- Shelf locations are public on purpose.
- Approximate cookings appear as ranges ("2 to 5 years ago"), never as dates. An average rating looks different from one the family set.
- The Content-Security-Policy is enforced: no inline scripts, no inline event handlers, and no new external image hosts without a policy change.
- The front end is plain HTML, CSS, and JavaScript with no build step.
- The repo is public. Real names, hostnames, and household details stay out of it.

**Terminology**
- *Editor*: a signed-in family member. *Members only*: visible to editors.
- *House book*, *house recipes*: the family's own recipes.
- *Made*: cooked at least once, by any record. *Cooked before*, *made before*: a remembered cooking with a range, not a date.
- *Favorite* (♥), *want to try* (★ on a recipe), and *rating* (out of 10, in half stars) are three separate things.
- *Neglected book*: not cooked from in the last 12 months, or ever.

## Brand Commitments

- Name: Cookbook Collection.
- Existing mark and app icons: `static/icon.svg`, `static/icon-192.png`, `static/icon-512.png`.
- Light and dark are both supported, with a System / Light / Dark switch remembered per device.
- The interface copy is plain and direct, and says what happened or what to check.

## Evidence on Hand

- `seed.json`: 153 real books and 512 recipe entries, for realistic local data.
- `screenshot.jpg`: the public catalog showing 187 cookbooks and 40,164 indexed recipes.
- Real book covers, plus the family's own photos of cooked dishes in the running app (not in the repo).
- `README.md` describes every feature. `docs/superpowers/specs/` records past design decisions.
- There are no testimonials, usage metrics, or press. Don't invent any.

## Product Principles

1. **Deciding what to cook comes first.** When screens, features, or space compete, favor the path from "what do we have?" to a chosen dish.
2. **The physical book leads.** The app gets people to a book and a page on a shelf. It complements the cookbooks and doesn't replace them.
3. **Fewest taps, no dialogs.** Frequent actions such as rating and marking as cooked happen in place, on the row, and save on the tap.
4. **Family first, visitors welcome.** The public catalog should be pleasant to browse, but it never costs the signed-in family speed or clarity.

## Accessibility & Inclusion

The standard is WCAG 2.2 AA, plus touch targets of at least 44 by 44px on phones and touch screens. The interface also has visible keyboard focus, labels for screen readers, and reduced-motion support. Keep these.
