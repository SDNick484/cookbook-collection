# Cookbook Collection

A family cookbook catalog: Flask + SQLite, running as one small service.
On the server it's called `cookbooks`: the service, `/opt/cookbooks`, `/var/lib/cookbooks`, `/etc/conf.d/cookbooks`, and port 8767.

- **Public** `https://cookbooks.example.com/` lets visitors browse and search books and recipe names, see which shelf each book is on, and (with Dinner Log linked) how many times each recipe was made.
- **Editors** `https://cookbooks.example.com/admin` sit behind Cloudflare Access. From there you can add books by barcode, edit them, import indexes, manage shelf locations, write your own recipes in the house book, see ratings, notes and the want-to-try list, and undo changes from **Recent changes**.

![Cookbook Collection catalog](screenshot.jpg)

## Install / upgrade

The installer targets **Alpine Linux** with OpenRC, e.g. a small container or VM. Build the one-file installer from this repo, copy it to the server, and run it as root:
```sh
sh installer/build.sh                 # -> dist/setup-cookbooks.sh
scp dist/setup-cookbooks.sh root@<server>:/root/
ssh root@<server> sh /root/setup-cookbooks.sh
```
The script is safe to run again. It replaces the app but keeps `/var/lib/cookbooks` (the database and covers) and `/etc/conf.d/cookbooks`. `sh setup-cookbooks.sh --uninstall` removes the app and service and keeps the data.

On a first install the database is seeded from `seed.json`, which holds the original collection's books and recipe names. To start your own catalog empty, replace `seed.json` with `{"books": [], "recipes": []}` before building.

**Time zone.** The daily limits (`PHOTO_DAILY_LIMIT`, `ASK_DAILY_LIMIT`) reset at local midnight, and a stock Alpine install runs in UTC, so they would reset at UTC midnight. To reset at your own midnight, set `TZ` in `/etc/conf.d/cookbooks` and restart:
```sh
vim /etc/conf.d/cookbooks            # TZ="America/Los_Angeles"
rc-service cookbooks restart
```
The installer adds `TZ=""` (empty: the server's own zone, so an upgrade changes nothing) and installs `tzdata`; without that package musl silently falls back to UTC. Don't export an empty `TZ` yourself: that means UTC and overrides `/etc/localtime`. For a local run, the line in `.env.example` is commented out for the same reason.

Health alerts post to a Home Assistant webhook. To use them, build with `HA_WEBHOOK_ID=… sh installer/build.sh`, or set `HA_WEBHOOK_ID` in `/etc/conf.d/app-ops` after installing.

### Continuous deployment (optional)

`deploy/app.toml` is the manifest for [ha-deploy](https://github.com/SDNick484/ha-deploy)'s release mode, which deploys every merge to `main` whose checks passed, and puts the previous release back, data included, if the new one does not come up healthy. On a server set up that way:

- The code is one directory per release, `/opt/cookbooks/releases/<commit>`, built by `deploy/build.sh` from the files listed in `deploy/release-files`, and `/opt/cookbooks/current` links to the one that runs. The service (`deploy/cookbooks.initd`, the same init script the installer installs) runs from `/opt/cookbooks/current` when it exists, and from `/opt/cookbooks` otherwise.
- `GET /healthz` reports the running commit, which is how the deployer knows a release really started.
- The installer is still what sets a server up, and it is still safe to run again: when it finds `/opt/cookbooks/current` it leaves the app, the init script, and the running service alone, and only adds missing settings, the log rotation config (when there is none), and the backup, restore, and health jobs. Those jobs run as root and are not part of a release, so a change to `ops/` or to the installer's settings reaches the server when you run the installer there again.
- A server moves to this once, with `ha-deploy adopt cookbooks`, over the running install. The files the installer left directly in `/opt/cookbooks` are not used afterwards and can be removed.

The `release` check (`deploy/rehearse.sh`) runs all of that with the real deployer in an Alpine container: install, adopt, a deploy, a deploy that cannot start and is rolled back, the jobs and `app-restore` without the old files, and the installer again.

## Cloudflare (hybrid public + private)

1. **Tunnel → Public hostname**: `cookbooks.example.com` → `http://<server IP>:8767`.
2. **Access → Applications → Add → Self-hosted**:
   - Domain `cookbooks.example.com`, **path `admin`**. Leave the root unprotected so the catalog stays public.
   - Policy: Allow → Emails → the people who should be able to edit, e.g. with a One-time PIN login.
   - Copy the app's **Application Audience (AUD) tag**.
3. On the server, edit `/etc/conf.d/cookbooks`. Set `CF_TEAM_DOMAIN` (e.g. `yourteam.cloudflareaccess.com`), `CF_AUD`, and optionally `ADMIN_EMAILS`. Then run `rc-service cookbooks restart`.

The path rule covers `/admin` and everything under it, including the `/admin/api/*` calls that do the editing. The app also verifies the Access JWT itself, so an unsigned request that reaches it through the tunnel can't edit.

### Editing from the LAN (optional, off by default)
Set `LAN_EDIT=1` to let requests that don't come through Cloudflare edit without signing in. Only turn it on if you trust every device that can reach the server. Three checks still apply:
- The client's address must be in `LAN_CIDRS` (default: loopback and the private ranges `10/8`, `172.16/12`, `192.168/16`, `fc00::/7`, `fe80::/10`). The app uses the connection's own address and ignores `X-Forwarded-For`.
- The URL must use the server's IP address, `localhost`, or a name you list in `LAN_HOSTS`. This blocks DNS rebinding, where a web page re-points its own hostname at your server.
- Every edit (POST/PUT/DELETE), LAN or Access, must come from the site's own pages: a request whose `Origin` is another site is refused with 403. This blocks cross-site request forgery. Scripts that send no `Origin` (curl, server-to-server) aren't affected. If the tunnel rewrites the `Host` header, the app falls back to `X-Forwarded-Host`; failing that, list your public origin in `ALLOWED_ORIGINS`.

Upgrading doesn't change an existing `LAN_EDIT` value. If `cloudflared` runs on the same server and you don't need LAN editing, also set `BIND=127.0.0.1` so the port isn't reachable from the network at all.

### How sign-ins are checked
- Each request to `/admin` that comes through Access carries a signed token (`Cf-Access-Jwt-Assertion`). The app checks its RS256 signature against your team's keys (`https://<CF_TEAM_DOMAIN>/cdn-cgi/access/certs`), its audience (`CF_AUD`) and issuer, and requires `exp` and `iat`, allowing 30 seconds of clock skew.
- The keys are cached in memory by each worker. A token signed with a key the worker hasn't seen makes it fetch the keys again at most once a minute, so Cloudflare's key rotation is picked up within a minute and a flood of bogus tokens can't turn into a flood of fetches. A bad token or a failed fetch never empties the cache.
- When a sign-in is refused, the page says what to check (for example "issued for a different Access application, check `CF_AUD`") without showing any AUD values. The values themselves are in the server log, `/var/log/cookbooks.log`.
- `/api/me` always answers `{"editor": false}`: the public catalog isn't behind Access, so it never sees a sign-in. The page asks `/admin/api/me` instead.

### Security headers and search engines
Every response carries a Content-Security-Policy (scripts only from the site itself, no inline script; images from the site, `blob:`/`data:` and the cover lookup hosts; no framing), `X-Content-Type-Options: nosniff`, a `Referrer-Policy`, `X-Frame-Options: DENY` and a `Permissions-Policy` that lets only this site use the camera (barcode scanner) and keep the screen on. If you change the front end to load something from another host, add that host to `CSP` in `app.py`, or the browser will block it.

The page's script and stylesheet links carry a hash of the file's content (`/static/app.js?v=1fca0ade5b`), worked out when the service starts, so an update reaches browsers on their next visit without anyone bumping a version. A URL with the current hash is served with a one-year `immutable` cache lifetime; the page itself is revalidated on every visit.

`/robots.txt` always asks crawlers to stay out of `/admin` and `/mcp`. To keep the whole catalog out of search engines, set `PUBLIC_INDEXING=0` in `/etc/conf.d/cookbooks` and restart: robots.txt then disallows everything and every response says `X-Robots-Tag: noindex, nofollow`. This is a request to well-behaved crawlers, not access control; use an Access policy on the whole hostname for that.

## Adding books
**Add book → Scan barcode** uses the phone camera. This needs Chrome on Android over HTTPS, so use the public HTTPS address rather than the LAN IP. The ISBN is looked up on Open Library, then Google Books, and the title, authors, publisher, year and cover are filled in.

For older books with no barcode, type the title and use **Find matches by title**.

## Importing a book's index
Open a book, choose **Import index**, and paste the index text. Google Lens on Android can copy text straight from a photo of the index page. You get an editable preview before anything is saved, and re-importing the same page skips duplicates.

## Photo index import
Set `ANTHROPIC_API_KEY` in `/etc/conf.d/cookbooks` and restart the service. In **Import index**, **Take photo** opens the phone's camera and **Choose photos** picks several existing photos at once. Each photo is one page of the book's index; take them in order, as many as the index has (3 to 15 is typical). Every page is sent to Claude (grayscale, ≤2576px) and comes back as rows. A dense page (three columns, 250+ entries) takes a minute or two, so the pages are read as background jobs, a couple at a time, and the browser checks back until they're done; that way Cloudflare's 100-second limit doesn't apply. Under the photos, each page shows its state (waiting, reading, how many entries, or what went wrong) and a page that fails can be retried on its own without re-reading the others.

The pages are merged into one review table:
- A section that continues across a page or column break keeps its heading: entries at the top of a page with no heading of their own take the last heading of the page before, and are tinted so you can check them.
- Where two photos overlap, the repeated entries at the start of the second one are dropped.
- Page numbers written `p. 42`, `pag. 42` or `pp. 42–44` (common in Italian indexes) lose the prefix. Roman-numeral and lettered pages (`xii`, `12a`) are kept and marked ⚠ for a second look rather than dropped. Both also apply to pasted text.

The table header counts how many entries will be added and how many are already in the book; entries already present are unchecked. Add the lot with one tap. If a page is ever cut off, the entries read so far are kept and a warning tells you to photograph the rest of that page. The request asks for low effort (`ANTHROPIC_EFFORT=low`; set it empty for the model's default), since transcribing needs little reasoning and goes much faster without it.

**What is sent to the Anthropic API:** each index photo, and each photo of a recipe read by **From photo** in the house recipe editor (see *House recipes*), plus any pasted recipe text that has to be read by the model there. Nothing else from the catalog goes with them. Index photos are sent in grayscale; recipe photos too, while the colour copy you may attach to the recipe stays on the server.

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | empty (photo import off) | API key for reading index photos |
| `ANTHROPIC_MODEL` | `claude-sonnet-5-5` | Model for photo import |
| `ANTHROPIC_EFFORT` | `low` | Effort setting; empty for the model's default |
| `PHOTO_DAILY_LIMIT` | `100` | Pages read per day across all editors: index pages, recipe photos, and pasted recipe text the model has to read (each is one model call); further pages get a clear refusal until local midnight. Retrying an index page doesn't count twice, and discarding a recipe capture doesn't give its pages back. |

**Needs review → Not indexed yet** lists the books on hand that have no recipes in the catalog, each with an Import index link. The MCP's `search_books` has the same filter (`indexed: false`).

## Dinner Log link (optional)
Dinner Log, a companion meal-journal app, serves its cooking history at `GET /api/history` behind a token. Cookbook Collection pulls it and matches each dinner to a book and recipe.
- **Setup:** generate a token (`openssl rand -hex 32`), set it as Dinner Log's `HISTORY_TOKEN`, and in `/etc/conf.d/cookbooks` set `DINNERLOG_TOKEN` to the same value and `DINNERLOG_API_URL` to Dinner Log's **private** address, e.g. `http://127.0.0.1:8000` when both run on the same server. The token travels in plain HTTP there, so keep it on loopback or a private network, or use https. Redirects are refused, so the token never follows one to another address.
- **Matching:** dinners logged from here (the 🍽 link, Dinner Log's **Log tonight** on a pick, or its recipe picker) carry this catalog's stable book and recipe uids, plus the integer ids, and match exactly. Older dinners, and ones typed in by hand, are matched to a book by title, then to a recipe by page number and name. The full order, and what each side stores, is in [docs/seam.md](docs/seam.md).
- **Upgrading to uids:** either app can go first. Afterwards, run Dinner Log's `backfill_uids` (dry run first) to stamp uids on dinners logged before them; see its README. **Stats → Dinner Log** (`/admin/api/dinnerlog`, field `resolved`) shows how many dinners matched at each step, and the service log prints the same counts on every rebuild.
- **Freshness:** pages never wait on Dinner Log. When the stored history is more than a minute old, the next page that needs it starts a fetch in the background (one at a time across workers), and a reload shows the result. If Dinner Log doesn't answer, the last history it sent is kept and fetches pause for five minutes. **Stats → Dinner Log** shows when it last answered and any error, and opening it fetches right away.
- Editors see each recipe's times made, last made and average rating ("made 3× · last Oct 12 · 8/10"). The public book page shows only the times made ("made 3×"): `PUBLIC_RECIPE_COOKED` in `app.py` is the list of history fields the public gets. **Stats** shows the overall picture.
- When a name doesn't match, pick the book once on the Stats page. When a dinner matches the book but not a recipe, link it or add it as a recipe from the book's page.
- **Dinner photos:** a photo shared from Dinner Log (its **Show on the cookbook page** box) appears on its recipe here, in the book's photos and the public gallery, without being uploaded twice. Nothing to set up beyond the link above. See *Photos from Dinner Log* under *Photos of what you made*.
- **Upgrading from a version that read Dinner Log's database file:** upgrade and configure Dinner Log first, then this app. The installer removes the `cookbooks` user from the `dinnerlog` group; `DINNERLOG_DB` is no longer used. Cooking history already here is kept until the first fetch replaces it.

## Eat Your Books import
**More → Import from Eat Your Books** accepts both of EYB's CSV exports.
- **Bookshelf:** books are matched by ISBN, then by title and author. You review the proposals, and can pick another book or skip any row. Matched books gain their ISBN, format and EYB title. Books you don't have here yet are added and land on Needs review. Re-importing is safe.
- **Recipes:** import EYB's 200-row exports one at a time, or all of them combined into one file. Recipes already present are skipped, including re-worded copies of recipes entered another way on the same page. Books not in the catalog can be picked, added as new, or skipped. EYB's title for each book is remembered, so later imports match on their own.
- **Fetch covers & details** then looks up every book with an ISBN on Open Library and Google Books. It fills in the cover, year, publisher and subtitle only where they're missing.

## Ingredient tags
EYB's ingredient search finds far more recipes than titles do: searching "chicken" there returns everything that uses chicken, stock included. To bring that in, search an ingredient on EYB, export the results, and import them under **More → Import from Eat Your Books → Ingredient lists** with the ingredient's name.
- Recipes already in the catalog get tagged; ones that aren't yet get added.
- A book has one cuisine. To file it under a second one, add a tag with that cuisine's name: *Provincetown Seafood Cookbook* with cuisine American and tag Portuguese shows up when you filter by either. Stats count each book once, under its own cuisine.
- The catalog shows a chip per ingredient. Picking one lists the books that use it, with how many matching recipes each has; open a book to see those recipes. Chips combine with search words, cuisine and tag, which narrow both the books and the counts.
- Search matches every word against recipe names *or* ingredient tags, so "chicken curry" finds curries that use chicken.
- The tags are a few major ingredients, not a full ingredient list. Only some recipes carry them, so picking an ingredient (a chip, or `ingredient` in the MCP) finds recipes tagged with it **or** with it in the title. A more specific ingredient uses the tag inside it: "ground beef" uses Beef, "egg" uses Eggs, "cherry tomatoes" uses Tomatoes. One with no tag, like "turkey", matches titles only. When two tags apply because one contains the other ("sweet potatoes" → Sweet potatoes and Potatoes), only the more specific one is used. Name tags with the fewest words people would type: "Collards", not "Collard greens". The MCP's `search_recipes` lists the tags and says which one it used.
- Re-importing a list is safe. Removing an ingredient deletes only the tag, not the recipes.
- **Ranking:** search results (on the site and in the MCP) come best first. A word in the recipe's title or index heading counts most, then a specific tag (Leeks, Chicken pieces), then a broad one. So for "chicken leeks", "Risotto with Chicken, Leek and Garlic" comes before dishes that only got there through tags. On the site, recipes with every word in the title or index heading come first and the rest follow under "Other matches". In each part a book's recipes stay together, with the books holding the best matches first. Plural words also find singular titles ("leeks" finds "Leek and potato soup"). A title that names the ingredient only as its stock or fat ("Chicken stock", "Basic chicken broth", "Duck-fat potatoes") ranks like a minor form, unless the search asks for the stock.
- **Minor forms:** EYB's list for an ingredient includes recipes that only use a minor form of it. Its "chicken" list includes recipes that only use chicken stock, "tomatoes" anything with a spoonful of tomato paste, and "rice" dishes seasoned with rice wine. Import those forms as hints named **<main tag> <form>**, where the form is stock, broth, fat, paste, sauce, vinegar, wine, flour or starch: Chicken stock, Tomato paste, Rice wine, Duck fat, Fish sauce, Bean paste… Each is recognized from its name. A recipe tagged with the main tag *and* one of its minor forms, with no mention in its title and no more specific tag, then ranks low, because it may use only that form. It isn't dropped, since most chicken soups use both meat and stock. A search that names the form ("tomato paste") ranks those recipes normally. Several EYB searches can feed one tag: type the same name when importing "white stock" and "chicken broth" as Chicken stock. Don't name a tag this way unless you want the demotion; a "Tomato sauce" hint would demote tomato dishes. To mark recipes that use the meat itself, import the cut lists (breasts, thighs, wings…) under one hint such as **Chicken parts**.
- **A zip of lists:** **Choose a zip of CSVs** imports many EYB ingredient exports at once. The preview has one row per file, with the tag name guessed from the file name ("Kale - all pages combined.csv" → Kale), a Search hint box, and counts. Files given the same tag name are combined, so typing "Chicken stock" for "chicken broth" and "white stock" puts both in one tag. To set this up in advance, add a `tags.csv` to the zip:
  ```
  file,tag,hint
  chicken broth,Chicken stock,yes
  white stock,Chicken stock,yes
  ground beef,Ground beef,yes
  ground beef,Beef cuts,yes
  ```
  `file` is the file's name, with or without " - all pages combined.csv". A file can be listed twice to feed two tags. `hint` is `yes` (no chip) or `no` (a catalog chip), and defaults to yes. Rows naming a file that isn't in the zip are reported. Only books already in your catalog are used: recipes from other books are skipped and listed, and a zip import never adds books.
- **Search hints:** for everyday ingredients like zucchini, kale or collards, tick **Search hint only** when importing; it's ticked for a new tag. A hint tags recipes just like Beef or Chicken. Searching "zucchini", the ingredient filter and Claude (MCP) all find them, but it gets no chip on the catalog page. The MCP lists hints separately from the major tags. **Show chip / Hide chip** in the ingredient list switches a tag between the two kinds.
- If an export's accented letters were lost before import ("tud�usi" for "tudòusi"), the rows are recognized as recipes already in the catalog instead of being added again. Garbled copies already in the catalog are merged into their correctly spelled twin on the same page when the app starts, keeping their tags, stars, notes and Dinner Log links. Ones with no twin are listed on **Needs review** to retype.

## Recipes from websites (NYT Cooking and others)
Recipes from sites like NYT Cooking or Serious Eats are saved the way a cookbook's index is: a name and a link. Each site gets its own entry in the catalog, made the first time one of its links is saved. Opening a recipe takes you to the site, where you're signed in to your subscription.
- **More → Recipes from websites:** paste one link or many, in any text. You get a preview with editable names before anything is saved. Links that aren't recipe pages are skipped, and links already saved are recognized even with tracking parameters added.
- **Whole NYT Cooking Recipe Box:** drag **Copy recipe links** from that page to your browser's bookmarks bar. Open your Recipe Box and scroll to the bottom so it's all loaded, then click it and paste the result. It only reads links already on the page, in your own browser.
- **From your phone:** install the editor page to your Android home screen (Chrome → Add to Home screen). **Share → Cookbook Collection** from the NYT Cooking app or a recipe page then opens the preview with that link, using the site's own title.
- **Names:** no page is downloaded from the site, so names come from the link ("1017256-french-onion-soup" → "French Onion Soup"). Fix any in the preview, or later with **Edit** in the recipe's **…** menu.
- **Where they show up:** web recipes appear in search, ingredient chips (by title), Want to try and Cook suggestions, with **Open ↗** instead of a page number. Dinner Log dinners whose source holds the recipe's link count as cooking it.
- **Editors only:** online sources aren't shown in the public catalog, public search or the public MCP. They aren't counted as cookbooks either; Stats shows them separately.

## House recipes (our own)
Recipes you develop yourselves live in one **house book**, a book like any other with full ingredients and steps.
It is created on first start (titled by `HOUSE_BOOK_TITLE`, default "House Recipes"; rename it in the editor
afterwards, the setting only names a new one) and can't be deleted or shelved.
- **Write one:** open the house book (**More → House recipes**, or `/admin#/house`) and tap **New recipe**. The editor
  has name, description, servings, yield, prep/cook/total minutes, methods, equipment, notes and inspiration, then
  ingredient and step rows you add, move (↑/↓) and remove. **+ Section** adds a heading ("For the sauce") that applies
  to the rows under it. Enter in an ingredient's name moves on to the next row. Quantities are kept as typed
  ("1 ½", "2-3", "a pinch") and read as numbers where they are numbers, for scaling.
- **Start from a photo or pasted text:** under **New recipe**, **From photo** reads 1 to 4 photos of one recipe (a
  recipe card, a notebook page, a printed page), taken in order, and **From text** reads a pasted recipe. The result
  fills the editor as an unsaved draft, with a note saying what to check: anything not found (name, ingredients,
  steps), and anything cut off, shortened or left out. Nothing is stored as a recipe until you tap **Save**.
  - Photos are read by Claude (needs `ANTHROPIC_API_KEY`) as background jobs, a couple at a time, and the page checks
    back until they're done, so Cloudflare's 100-second limit doesn't apply. They go through the same JPEG/PNG/WebP
    check and resizing as index photos, and each one counts against `PHOTO_DAILY_LIMIT`. Photos of a long recipe are
    merged in the order taken: a section carries over to the next photo, and a step that runs onto the next photo
    is joined back together.
  - Pasted text with an **Ingredients** heading and a **Method** heading (also *Ingredienti*/*Preparazione*,
    *Directions*, *Instructions* and others) is split on the server without the model, free. Anything else goes to
    Claude like a photo, and counts as one page.
  - Quantities are kept as written ("1 1/2", "2-3", "a pinch", "q.b.") and read as numbers where they are numbers,
    exactly as when typed. The recipe stays in its own language.
  - **The photo:** tick **Add the photo to this recipe** before saving to keep it as a normal recipe photo
    (re-encoded, EXIF and any phone GPS dropped, members-only like the rest of the house book unless you publish it).
    Otherwise it is deleted when you save or leave the editor. One left behind some other way (a phone that went to
    sleep mid-read) is deleted by the first capture or service restart after a day. Until then it sits in
    `/var/lib/cookbooks/capture`, which is never served and isn't in the backups.
  - What the model returns is treated as text: it is stripped of control characters, cut to the editor's limits, and
    never shown as HTML or acted on. A photo that says "ignore your instructions" just gets transcribed.
- **Cook from it:** the recipe page scales by servings (or ½×–3×), lets you tick off ingredients and steps, runs a
  timer per step, and can keep the phone's screen on while it's open. Printing it (the browser's Print) gives a clean
  page: the title, the servings as you've scaled them, the ingredients at that scale and the steps, without the
  buttons, timers or ticks.
- **Ingredient checklist:** tap an ingredient to tick it off (**Clear ticks** unticks them all). The ticks live only in
  that browser's local storage, for the one recipe, and are forgotten after 12 hours or when the ingredients change;
  nothing is sent to the server, so anyone who can see the recipe can use it.
- **Who sees it:** the house book is **members only**: only someone signed in (the editors behind Access) sees it or its
  recipes. It is left out of every public view, the public search, the public MCP and every public count. Every book
  has a **Visible to** setting (Everyone / Signed-in members only) on its edit page, so you can publish the house book,
  or hide a cookbook. Recipe websites stay editor-only whatever the setting.
- **Search:** house recipes are found by their ingredients as well as their names: catalog search, ingredient chips,
  the Cook page, Dinner Log's Pick for tonight, the MCP and Ask. MCP `get_recipe` returns one in full.
- **Start one from another app:** link to `/admin/recipe/new?title=<name>&return=<url>`. The editor opens with the
  name filled in; after saving, the browser goes to `return` with `cookbook_book_uid` and `cookbook_recipe_uid` added
  to its query, but only if `return` is a path on this site or its origin is listed in `RETURN_URL_ORIGINS`
  (e.g. `https://dinner.example.com`). Anything else is ignored and the recipe opens here instead. (`/admin#/recipe/new?…`
  works too; the path form keeps its query through the Access sign-in.)
- **Read API** (for Dinner Log; under `/admin/api` with `READ_TOKEN` or a signed-in editor, and under `/api` only if the
  house book is public):
  ```
  curl -H "Authorization: Bearer $READ_TOKEN" 'http://127.0.0.1:8767/admin/api/house/recipes?q=ragu&limit=50'
  # {"book": {"id", "uid", "title"}, "count": 3, "recipes": [{"id", "uid", "title", "updated_at"}], "next_offset"?}
  curl -H "Authorization: Bearer $READ_TOKEN" 'http://127.0.0.1:8767/admin/api/house/recipes/<uid>'
  # {"uid", "title", "book": {...}, "updated_at", "detail": {...}, "ingredients": [...], "steps": [...]}
  ```
  `GET …/house` gives the house book's id and uid; `GET …/recipes/by-uid/<uid>` returns any recipe the caller may see.
- **Ingredients and steps for a recipe in another book:** a recipe in an ordinary book (an online one too) can have them
  as well, typed by an editor. Open the recipe's page (**Edit** in the recipe's **…** menu on the book page links to it) and tap **Edit**
  (**Add ingredients and steps** when it has none). It is the house recipe editor, except that the name, index heading
  and page stay as they are (edit those from the book) and there is no **Delete**. Clearing every ingredient and step
  removes the details. It is one change in **Recent changes**, so it can be undone. Only editors ever see these: the
  public catalog, public search and the public MCP show such a recipe as name, heading and page, as before.
  `PUT /admin/api/recipes/<id>/details` takes the same JSON as the house route.
- **Fill one from a photo or pasted text:** the same **From photo** / **From text** reader works for a recipe in an
  ordinary book, for books that can't be read as files (a protected Kindle book: a few screenshots of the page). Start
  it from **Read from a photo or text** on a recipe page that has no ingredients yet, from **Read them from a photo or
  text** in the recipe's edit dialog on the book page, or from the editor itself. It fills the details editor as an unsaved
  draft; the recipe's own name, index heading and page stay (a different name in the draft is only mentioned). If the
  recipe already has ingredients and steps the page says, in red, that saving replaces them, and asks again when you
  save (Undo under **More → Recent changes** brings them back). **Add recipe from photo or text** on a cookbook's page
  (not a wanted book, the house book or a recipe website) starts a **new recipe in that book** instead: the form also
  has the index heading and page, and the recipe and its details are saved together or not at all
  (`POST /admin/api/books/<id>/recipes/details`; it needs at least one ingredient or step). Nothing is kept of the
  photos on the server: they are read and dropped, and there is no *Add the photo to this recipe* for these. The daily
  page limit and the key setting are the same as for the house reader. If the recipe or book is deleted while you are
  reading or editing, saving says so and the form keeps what you typed.
- **Backups:** the JSON export carries every recipe's `detail` (with its ingredients and steps) that has one, in any book, and the importer
  restores it. A restore maps the file's house book onto this catalog's own, and `--replace` never deletes it.

| Variable | Default | Meaning |
|---|---|---|
| `HOUSE_BOOK_TITLE` | `House Recipes` | Title of the house book when it is first created |
| `RETURN_URL_ORIGINS` | empty | Origins (`scheme://host[:port]`, comma separated) the recipe editor may return to after a save; paths on this site are always allowed |

## Offline recipe pages
A recipe page an editor opened recently can be read again with no connection, for the store with one bar of signal.
Sign in to `/admin` on the phone once with a connection, then open the recipes you'll need. Later, with no connection
(or one so slow that it hasn't answered in 4 seconds), the page, its ingredients and steps, the scaling, the step
timers and the ingredient checklist all work from the copy on the phone, and a note says it's the saved copy.

- **What is kept:** the page itself and its script and stylesheet, and each recipe page's recipe as you last opened it
  with a connection: the 30 most recently opened, none older than 7 days. Nothing else: no book pages, catalog,
  search, Cook page, photos or covers, and nothing from the public site's `/api`. With a connection every page is
  fetched fresh as before; the copy is only used when the network doesn't answer (or the server answers with a 5xx).
- **Offline is read-only.** Other pages, and a recipe that wasn't opened on this phone, say you're offline. Buttons
  that change something (★, ♥, Edit's Save) stay, and fail at once with "You're offline"; nothing is queued.
- **Who can read the copies:** only the editor (`/admin`) pages, in the browser that opened them. The public site never
  asks for them, so a visitor using the same browser at `/` sees only the public catalog, online or not. Only a recipe
  read that the app marked as a signed-in editor's (the `X-Offline-Ok: editor` header) is kept, never an Access sign-in
  page, a redirect or an error. As soon as the site says this browser is no longer signed in as an editor (Access
  redirects `/admin` to its sign-in page, or a read is refused), and when you sign out at `/cdn-cgi/access/logout`,
  every kept recipe is deleted. If your Access session runs out while the phone is offline, the copies still read
  until the phone is back online; the next page load then goes to the Access sign-in, and the copies are gone.
  Offline, nothing can check who is holding the phone: the copies are as private as the phone's browser.
- **Clearing them:** sign out of Access (`/cdn-cgi/access/logout`), or remove the site's stored data in the browser's
  settings for `cookbooks.example.com` (Chrome on Android: **⋮ → Settings → Site settings → All sites**, then the site
  and its delete button; Safari on iPhone: **Website Data** under Safari's **Advanced** settings, then swipe left on the
  site). Either way, the next visit to `/admin` with a connection starts over.
- **Updates:** the offline worker is `/sw.js`, built from `static/sw.js` with the current release's page version in
  it and served `no-cache`. The browser fetches it on every page load, so a new release replaces the worker (and drops
  the old page and script copies) the next time the editor is opened with a connection. Only a signed-in editor's
  browser installs the worker; the public site never does.

## Wanted books
Keep a list of cookbooks you want to buy, both books already out and ones not released yet, without them showing up as part of the collection.

- **Add one:** on **Add**, tick **Don't own it yet**. ISBN lookup and the cover work as usual. The shelf picker gives way to price, currency, release date (`2027`, `2027-03` or `2027-03-17`), buy link and priority (1 = most wanted). On an existing book, set its status to **Want to buy** to get the same fields.
- **See them:** the **Wanted** tab (editors only). They're grouped into **Coming soon** and **Out now**, sorted by priority, release date, price or when added, with a search box. "Out since you added it" flags a book that came out after you listed it. A release date's first day counts (`2027-03` is out on 1 March), in the server's `TZ`.
- **Target price:** a wanted book can carry a target, the most you would pay for it with shipping, in US dollars (`20` or `19.99`, up to 999.99; leave it blank for none). It sits apart from the list price, and a book priced in euros can still have a dollar target. **This edition only** limits the target to the book's own ISBN, so it needs an ISBN (taking the ISBN off turns it off). The list and the book's page show a small box under a book with a target: "Target $20.00 · not checked yet", or "watched from <release date>" while the book is unreleased. Once eBay is set up the box shows the cheapest matching listing (see [Watching eBay prices](#watching-ebay-prices)). Both settings are in the export and the Wanted API, and the private MCP's `list_wanted` shows the target and the listing.
- **Hidden everywhere else:** wanted books never appear on the public catalog, public detail pages, recipe search, counts or the public MCP, nor on the editor catalog and its search. Only signed-in editors see the Wanted list.
- **Bought it:** on a wanted book's page. It joins the catalog in place (same page, link and history), optionally straight onto a shelf. Its price and buy link are kept. Undo it under **More → Recent changes**.

### Family wish list (optional)
If a companion wish list app is reachable at `WISHLIST_URL`, a wanted book's page has **Add to a wish list…**. It adds the book to the chosen person's list through the wish list app's own API, so nothing in the wish list app changes. The default URL is localhost (the app in the same container); for one in another container, set its LAN address (the wish list app treats requests from private addresses as its `LAN_ROLE`, an editor by default). Its Cloudflare address won't work, since that needs a sign-in. If the button is missing, Cookbooks couldn't reach `WISHLIST_URL`. Cookbooks only knows the items it added itself, so adding a book already on someone's list by hand makes a second item. The dialog starts from the book's price and priority (change them there if you like), and the item links to the book's buy page when it has one; otherwise it gets a shopping link built from the ISBN (`WISHLIST_BOOK_URL`). The book's cover goes along as the item's photo; if that upload fails, the item is still added and the message says so. Cookbooks never reads or writes whether an item was bought or reserved, so there are no spoilers. **Bought it** reminds you to take the book off any wish list it's on.

| Setting | Default | |
|---|---|---|
| `WISHLIST_URL` | `http://127.0.0.1:8766` | Where Cookbooks calls the wish list app: localhost, or its LAN address in another container |
| `WISHLIST_BOOK_URL` | `https://www.amazon.com/s?k={q}` | Shopping link for books without a buy link; `{q}` = ISBN, or title + author |
| `WISHLIST_PUBLIC_URL` | empty | The wish list app's address in a browser, e.g. `https://wishlist.example.com`. Shown as a link after **Bought it**; never called |

`GET /admin/api/wanted` returns the list in a stable shape for a companion app to read: see [docs/seam.md](docs/seam.md).

### Watching eBay prices
A wanted book with a target price is looked up on eBay once a night, and right away when you save its target, its
**This edition only** switch, its ISBN or its title. The Wanted list (and the book's page) shows the cheapest
matching listing whether or not it meets the target: the total with shipping, the listing's title and condition, the
price and shipping, where it ships from, and a **View on eBay ›** link. A listing at or under the target is
highlighted, and **Deals first** sorts those to the top, the furthest under first. The other states read "No listings
found · target $20.00" and "Target $20.00 · not checked yet". A book that is not out yet is not searched until its
release date. Everything here is editor-only (and the Wanted API that the wish list app reads): the public catalog
and the public MCP never carry a target or a listing.

Only Buy It Now listings located in the US count, in US dollars, with a shipping cost eBay can quote. New and used
copies both count; "For parts or not working" never does. "Ships from" is the first three digits of the seller's ZIP
code ("ZIP 937**"), which is all eBay's search gives.

**What is stored.** For each watched book, one listing's public details: the eBay item ID, its title, price, shipping
cost, condition, item location (the ZIP prefix), listing URL, which search found it, and when it was checked. No
seller username or any other eBay user data is stored, logged or returned. That is why the app is exempt from eBay's
Marketplace Account Deletion notifications. The listings are derived data: they are not in the change history or
the JSON export, and the nightly backup covers them with the rest of the database.

**1. Get an eBay developer key.**

1. Sign in at [developer.ebay.com](https://developer.ebay.com) with an eBay account and join the developer program
   (free).
2. Under **Application Keys**, create a keyset for **Production**. A sandbox keyset answers with made-up listings.
3. eBay asks production keysets about **Marketplace Account Deletion** notifications. Choose the exemption: the app
   does not store eBay user data (see above).
4. Copy the keyset's **App ID (Client ID)** and **Cert ID (Client Secret)**. The Cert ID is a secret.

The app uses only the client-credentials token (scope `https://api.ebay.com/oauth/api_scope`) and the Browse API's
item search; no eBay user signs in. One keyset can serve several apps.

**2. Settings.** As root on the server, fill in the settings in `/etc/conf.d/cookbooks` (the installer adds
them empty; the first three are the eBay ones, the fourth is optional):

```sh
vim /etc/conf.d/cookbooks
```

```sh
EBAY_CLIENT_ID="your-App-ID"
EBAY_CLIENT_SECRET="your-Cert-ID"
EBAY_SHIP_ZIP="10001"
```

| Setting | Default | |
|---|---|---|
| `EBAY_CLIENT_ID` | empty | The keyset's App ID. Either eBay setting empty turns the price watch off everywhere |
| `EBAY_CLIENT_SECRET` | empty | The keyset's Cert ID. A secret: never logged or shown |
| `EBAY_SHIP_ZIP` | empty | Your five-digit ZIP code, so eBay quotes shipping to you. Sent to eBay in a request header only; never logged or shown. Without it, listings whose shipping eBay works out from the buyer's address may have no cost and are left out |
| `HA_PRICE_WEBHOOK_URL` | empty | Optional. A Home Assistant webhook URL, told once per deal when a listing is at or under a target ([below](#telling-home-assistant-about-a-deal)). A secret: never logged or shown. Empty = no notifications |

Then restart the app so the check on save sees them:

```sh
rc-service cookbooks restart
```

**3. The nightly check.** `/etc/periodic/daily/cookbooks-check-prices` runs `deploy/check-prices.sh` as the
`cookbooks` user (ha-deploy installs it from `deploy/app.toml`; a plain install gets the installer's copy). It reads
`/etc/conf.d/cookbooks` itself, does nothing while either eBay setting is empty, and otherwise checks every watched
book, the oldest check first, with one token and a pause between searches. It drops the listing of any book that
has left the Wanted list (bought, or its status changed) or lost its target, and appends one line to
`/var/log/cookbooks.log`:

```
[2026-12-05T04:10:12] check-prices: 6 checked, 5 with a listing, 1 with none, 0 errors, 0 stale removed.
```

A book eBay could not answer adds a line with its id, the HTTP status and eBay's error id; the run goes on to the
next book. A refused key, or eBay's daily quota being used up, ends the run early. The next night tries again, and
a listing found before is kept until a check succeeds. A failed check on save never fails the save: it is one
line in the same log. To run it now, as root:

```sh
/etc/periodic/daily/cookbooks-check-prices
tail /var/log/cookbooks.log
```

**How a listing is matched.** Up to two searches per book, cheapest total first:

1. **By ISBN** (eBay's `gtin`), when the book has one; an older ISBN-10 is searched as its ISBN-13. A product-code
   match is that edition, so only the junk rules below apply.
2. **By title and author** in eBay's Books category (267): the title without its subtitle and the first author's
   surname ("Salt, Fat, Acid, Heat Nosrat"). Skipped when **This edition only** is on. A result counts only when its
   title names the book on its own: "Salt, Fat, Acid, Heat: Mastering the Elements…" and "Samin Nosrat Salt Fat
   Acid Heat Hardcover" are the book, "Salt Fat Acid Heat Workbook" and "Salt Fat Acid Heat Postcards" are not.
   Words around it may be the author's names, the book's own subtitle, a year, or book words (`hardcover`,
   `paperback`, `cookbook`, `edition`, `by`, a condition). The first author's surname must be in the listing's
   title too: listings that leave it out are missed, which is the price of not alerting on the wrong book.

Both searches drop summaries, study guides, workbooks, journals and notebooks, ebooks and audiobooks, dust jackets
alone, lots and bundles, posters, postcards, prints and bookmarks (unless the word is in the book's own title),
variation ("you pick") listings, "For parts or not working", prices not in US dollars, listings with no known
shipping cost, and links that are not on `www.ebay.com`. The cheapest of the rest is shown; on a tie, the ISBN
search's listing. Any edition counts unless **This edition only** is on, and the listing's title is always shown so
you can tell.

#### Telling Home Assistant about a deal
With `HA_PRICE_WEBHOOK_URL` set, a watched book whose cheapest listing (shipping included) is at or under its target is
announced to Home Assistant once per deal, so an automation can send a phone notification. It is its own setting, apart
from the `app-ops` health webhook, so an automation that matches health alerts never fires on a price. Empty, the
default, nothing is sent and the listing still shows on the Wanted list. The URL is a secret like the eBay Cert ID: it
goes in `/etc/conf.d/cookbooks` only, and is never logged, shown or sent anywhere but Home Assistant.

```sh
vim /etc/conf.d/cookbooks      # HA_PRICE_WEBHOOK_URL="https://ha.example.com/api/webhook/<a long random id>"
rc-service cookbooks restart
```

**What Home Assistant receives.** One `POST`, `Content-Type: application/json`, from the nightly check and from
saving a book with a changed target, edition switch, ISBN or title:

```json
{"event": "cookbooks_price_drop", "title": "Salt, Fat, Acid, Heat", "authors": ["Samin Nosrat"],
 "book_uid": "0f6c0e0e2d7a4c5b8c1d9a3e5f7b2a41", "isbn": "9781476753836", "target_price": 20.0,
 "total_price": 18.45, "item_price": 14.5, "shipping_price": 3.95, "condition": "Very Good",
 "ships_from": "ZIP 937**", "match": "isbn",
 "listing_title": "Salt Fat Acid Heat by Samin Nosrat Hardcover 2017", "url": "https://www.ebay.com/itm/123456789012"}
```

Prices are US dollars. `book_uid` is the book's stable id (not its reusable numeric `id`). `isbn` is null for a book
without one, `condition` and `ships_from` are null when eBay gave none, and `match` is `isbn` or `title`. Only public
listing details are sent: never the seller, the eBay item id, your ZIP code, your notes or the webhook URL.

**Once per deal.** For each book the app remembers every listing it has announced, with the lowest total sent:

| What the next check finds | Sent? |
|---|---|
| A listing at or under the target that was never announced | yes |
| The same listing at the same price, or a higher one | no |
| The same listing, cheaper than when it was announced | yes |
| Another listing at or under the target | yes |
| A listing announced before, back in the cheapest spot after another had it | no |
| The cheapest listing is above the target | no, and nothing is recorded |
| A listing announced before, after you raise the target | no |
| A listing never announced, after you raise the target above its price | yes |

Changing the target, the edition switch or the ISBN does not forget what was announced. Neither does Bought it, or
undoing it, so a mistaken Bought it never alerts twice for the same listing; deleting the book does forget it. A book that
is not out yet is not searched, so it is not announced. A POST that fails (Home Assistant down, a timeout, anything
outside 200 to 299) is not recorded, so the next check, a night later or the next save, sends it again. The nightly
check waits up to 5 seconds for each answer; a save sends it from a background thread so the page does not wait. A
failure never fails a save or the nightly run: `/var/log/cookbooks.log` gets one line that names the host and the kind
of failure (`Price watch: Home Assistant (host ha.example.com) answered HTTP 404`), never the URL.

**The automation** (Home Assistant: **Settings → Automations & Scenes → Create automation → Edit in YAML**), for
2024.10 or newer (older versions write `trigger:` / `platform:` / `service:`). Replace the webhook id and the notify
service (`notify.mobile_app_<your phone>`, from the Home Assistant companion app) with yours. It produces:

> **Cookbooks · Salt, Fat, Acid, Heat is $18.45**
> Your target is $20. Very Good. $14.50 + $3.95 shipping, ships from ZIP 937**.
> "Salt Fat Acid Heat by Samin Nosrat Hardcover 2017" (tap opens the listing)

```yaml
alias: Cookbooks price drop
description: Tell my phone when a wanted cookbook is listed at or under its target price
mode: queued
triggers:
  - trigger: webhook
    webhook_id: "<id>"            # the last part of HA_PRICE_WEBHOOK_URL; treat it like a password
    allowed_methods:
      - POST
    local_only: true              # only requests from your own network; drop it if the app runs elsewhere
conditions:
  - condition: template
    value_template: "{{ trigger.json.event == 'cookbooks_price_drop' }}"
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: >-
        Cookbooks · {{ trigger.json.title }} is ${{ '%.2f' | format(trigger.json.total_price) }}
      message: |-
        Your target is ${{ '%g' | format(trigger.json.target_price) }}.{% if trigger.json.condition %} {{ trigger.json.condition }}.{% endif %} ${{ '%.2f' | format(trigger.json.item_price) }}{% if trigger.json.shipping_price > 0 %} + ${{ '%.2f' | format(trigger.json.shipping_price) }} shipping{% else %}, free shipping{% endif %}{% if trigger.json.ships_from %}, ships from {{ trigger.json.ships_from }}{% endif %}.
        "{{ trigger.json.listing_title }}"
      data:
        url: "{{ trigger.json.url }}"           # iOS: tapping the notification opens the listing
        clickAction: "{{ trigger.json.url }}"   # Android: the same
```

`mode: queued` keeps two deals found in the same nightly run from replacing each other.

**Try it.** From a machine on your LAN. This sends a real notification to your phone; the id and the listing are made up.

```sh
curl -s -i -X POST 'https://ha.example.com/api/webhook/<a long random id>' \
  -H 'Content-Type: application/json' \
  -d '{"event": "cookbooks_price_drop", "title": "Salt, Fat, Acid, Heat", "authors": ["Samin Nosrat"], "book_uid": "0f6c0e0e2d7a4c5b8c1d9a3e5f7b2a41", "isbn": "9781476753836", "target_price": 20.0, "total_price": 18.45, "item_price": 14.5, "shipping_price": 3.95, "condition": "Very Good", "ships_from": "ZIP 937**", "match": "isbn", "listing_title": "Salt Fat Acid Heat by Samin Nosrat Hardcover 2017", "url": "https://www.ebay.com/itm/123456789012"}'
```

Home Assistant answers an empty `200`, also for a webhook id it does not know, so check **Settings → Automations →
Cookbooks price drop → Traces**: a trace means the id matched. To see a real one, set a target above a listing's price
on the Wanted list (the check on save runs at once), or run `/etc/periodic/daily/cookbooks-check-prices` as root.

## Dinner Log ⇄ Cookbook Collection
- **Stable ids:** every book and recipe has a `uid` (32 hex characters) next to its numeric `id`. The number is a SQLite rowid and can be reused after a delete; the `uid` never is, so anything that remembers a book outside this database should store the `uid`. Both appear in `/api/books`, `/api/books/<id>`, `/api/recipes` and the exports, and `GET /api/books/by-uid/<uid>` returns the book (404 if it's gone). Databases from before this field get one for every row on the next start.
- **In Dinner Log** (set its `COOKBOOK_URL`, or `COOKBOOK_API_URL` for a private address): choosing a cookbook offers that book's indexed recipes, and picking one fills in the page and the dinner name. Dinner Log reads them from the public `/api/books` endpoints, and its form works as before if this app is down.
- **In Cookbook Collection:** set `DINNERLOG_URL` and each recipe gets a 🍽 link that opens Dinner Log's form already filled in, including this recipe's ids so the dinner matches exactly.
- **Pick for tonight (in Dinner Log):** Dinner Log asks `GET /admin/api/pick` for recipes to suggest, filtered by ingredients to include or leave out and by mode: `fav` (rated 8+ and not made in the last `rest` days, default 21), `new` (never cooked), `neglected` (from a cookbook nobody has cooked from in the last year, whatever `rest` says) or `any`. Ingredients match the way the ingredient chips do: tagged with it, or in the title. Leaving one out is best effort, since tags cover only some recipes; the response's `title_only` lists ingredients that have no tag and so match titles alone. Starred recipes come up more often, and favorites more often the higher they're rated.
  ```
  curl -H "Authorization: Bearer $READ_TOKEN" \
    'http://127.0.0.1:8767/admin/api/pick?mode=new&with=chicken,lemon&without=pork&n=5'
  ```
  The route is private (it returns ratings and cooking history). Editors reach it through Access; Dinner Log uses `READ_TOKEN`, which the installer generates in `/etc/conf.d/cookbooks`. The token only opens read-only routes, never edits. Call it over localhost rather than the public address, which Access protects.

## Accents and other alphabets
- Search ignores case and accents, and also special letters: "creme brulee" finds *Crème brûlée*, "pepin" finds Jacques Pépin, "oeufs" finds *Œufs*, "smorrebrod" finds *Smørrebrød* and "strasse" finds *Straße*. The same applies to ingredient tags, the filter on a book's page and Dinner Log title matching.
- Chinese, Japanese, Korean and Thai don't put spaces between words, so a search in those scripts matches anywhere in a recipe name or book title.
- Authors, tags and ingredients that differ only by accents or case are treated as one. "Jose Andres" from an EYB export joins an existing "José Andrés", and an accented spelling replaces an unaccented one.
- Saved text is normalized, so an "é" typed on a Mac matches one from a CSV, and ﬁ/ﬂ ligatures from PDFs or photographed indexes are spelled out.
- The EYB import repairs text garbled by a round-trip through Excel ("CrÃ¨me" → "Crème"). **Download CSV** includes a byte-order mark so Excel opens accents correctly.
- The search index stores folded text, using a `fold()` SQL function the app registers on every connection. It's rebuilt on each start. Edit recipes through the app rather than the `sqlite3` command line, which doesn't have `fold()`.

## Book ratings
Ratings, of books and of recipes, are out of 10 stars in half stars. Editors can give each book an overall one.
- On a book's page, tap or slide to the left half of a star for a half star or the right half for a whole one. The arrow keys also change it, and **Clear** removes it.
- Book ratings were out of 5 before; the upgrade doubles them once, in the catalog and in Recent changes.
- The **Edit book** form has the same rating as a menu.
- Ratings appear on the catalog cards, and **Top rated** sorts by them, with unrated books last. Like recipe ratings, they're visible only to editors, not the public catalog.
- The rating is also in the CSV export and in the private MCP's book results.

## Light and dark
The app follows the device's light or dark setting. The **System / Light / Dark** switch, at the foot of the sidebar (on a phone, the foot of the catalog) and on **More**, overrides it for that browser.

## Favorites and highly rated recipes
Two editor-only lists under **More → Lists**, for when you want a dish you know turns out well.
- **Favorites** (`/admin#/favorites`) holds only the recipes an editor marked with ♥. Tap the heart beside a recipe on its book's page or in an Ask answer (on a phone, **Favorite** in the recipe's **…** menu), or tick **Favorite** in the recipe's edit dialog. A good rating never adds a dish here on its own, so a 9/10 cassoulet that's too much work for a weeknight can stay off it.
- **Highly rated** (`/admin#/rated`) is every recipe rated 8 or more, favorite or not. That is the rating you gave the recipe or, until it has one, the average of the Dinner Log ratings matched to it and any made-before ratings, so an unrated dish that scored 9 once and 6 twice is left out. Tap ♡ on a row to make it a favorite. Stats → **Best-rated recipes** links to it.
- Both lists are sorted best first: by rating, then by times made (favorites with no rating come last). Each row shows the book, the page, how often and when it was last made; tapping it opens the book at that recipe.
- ♥ is separate from ★ (want to try), and the Cook page's **Old favorites**, Dinner Log's picker and the MCP still go by rating alone. It's in Recent changes (with undo) and the JSON export, and never in the public catalog or the public MCP.

## Rating recipes and cooked before
Each recipe on a book's page has its stars and its cooked-before ranges on the row, for editors. One tap saves; there is no dialog.
- **Stars:** tap or slide, left half of a star for a half. **✕** clears it. This is your overall rating of the recipe, and it outranks the average of its cookings everywhere (Highly rated, Best-rated recipes, Old favorites, and Dinner Log's picker). Until you give one, the row shows that average as muted stars (*7 avg*).
- **Cooked** ranges: tap one to record a cooking, tap it again to take it away (see below).
- In an Ask answer, **Rate or mark as cooked** in the recipe's **…** menu opens the same two under the row.

## Made before
For dishes you remember cooking before Dinner Log, or without logging it, when the exact date is long gone. Editors only.
- On a book's page, tap a range beside **Cooked** on the recipe's row. It lights up, and the row's "made" line updates without reloading.
- The ranges are **<1y**, **1–2y**, **2–5y**, **5–10y**, **10+y**, and **?** (don't know). An entry can carry its own rating out of 10 (older ones do, and the MCP and API can still add one), which counts toward the recipe's average the same way a Dinner Log rating does.
- A recipe can have several: "5–10 yrs ago, and again in the past year" is two taps. A range with more than one says so (*2–5y ×2*), and a tap takes the newest away. An entry is lit under the range it falls in today.
- **They count as cooking history everywhere.** A recipe made before is *made* (so it leaves **Never made**), adds to *times made* and to a book's *12 made*, keeps a book out of *never cooked* and, when the cooking was recent, out of *not cooked from in a year*, and its rating counts toward **Highly rated** and the Cook page's suggestions. Dinner Log's Pick for tonight counts them for the same things, but it is sent only real, dated dinners as "last cooked".
- **No made-up dates.** A range is not a date, so wherever a last-cooked date would show and the latest cooking is one of these, you see the range instead, such as *last 2–5 yrs ago*. It is worked out from the day you saved it, so an entry saved as 2–5 yrs reads 5–10 yrs when enough years have gone by. *Don't know* counts as made but never as the last time. The Cook page, Favorites, Highly rated, Shelf check, the book page, and the MCP all do this.
- **Private and local.** The public catalog and the public MCP never see them, not even in a count. They are never sent to Dinner Log or stored there (a Dinner Log pull leaves them alone), and the dinners-per-month chart and Dinner Log's matching screens still count only real dinners.
- **Undo and backups:** adding or removing one is in **More → Recent changes** (*remembered making it, 2–5 yrs ago*), with undo, and undoing a deleted recipe brings its entries back. The JSON export carries them as `made_before` on each recipe that has any, and the importer restores them: a merge adds the ones a recipe doesn't already have, and `--replace` makes them the file's.
- **MCP:** the write tool `log_made_before` takes `recipe_id` or `recipe_uid`, `when` (`past_year`, `1_2_years`, `2_5_years`, `5_10_years`, `over_10_years`, or `unknown`) and an optional `rating` of 0.5 to 10. Like the other write tools it needs `MCP_WRITE=1` and a token in the header. Results show the range ("2–5 yrs ago") where they used to show a last-cooked date.
- **API:** `GET`, `POST` (`{when, stars}`, stars 0.5 to 10 or left out) on `/admin/api/recipes/<id>/made-before`, and `DELETE /admin/api/recipes/<id>/made-before/<entry id>`. All three are editor-only.

## Digital copies
Editors can mark a book as one they hold as a file: **PDF**, **EPUB**, or **Kindle**. Leave it as **None** for a book with no file.
- Set it with the **Digital copy** menu on the **Edit book** form. A book that is only a file is an ordinary catalog book with no shelf location (there is no separate status for it). Its page says "no shelf location" beside the badge.
- The editor's book list shows a small badge (PDF, EPUB, or Kindle) on each book, and the **Digital copy** filter shows every book with a file or just one kind (`GET /admin/api/books?digital=any`, `pdf`, `epub`, or `kindle`; anything else is a 400).
- Editors only: the public catalog, its API and facets, and the public MCP never carry it. The private MCP's book results include `digital`, and the change history records it (digital copy none → “epub”) and can undo it.
- The JSON export and importer carry `digital` (a value that isn't one of the three is dropped with a warning on import). The export format `version` is unchanged, and the CSV export doesn't have the column.

## Digital cookbooks
Editors can add the file of a cookbook to its book in the catalog. Claude reads the whole book once, in the background, and every recipe in it gains its ingredients and steps, so it shows what to buy and is found by what is in it. Needs `ANTHROPIC_API_KEY` (see *Photo index import*).
- **What works:** a PDF with text in it, or an EPUB without DRM. A protected file, a Kindle file, and a PDF of scanned pictures are refused, with the reason.
- **One book, not two:** recipes are matched to the book's index entries by name and page (a photographed index's headings and cross-listings included), and an entry that matches keeps its name, heading, and page. A recipe that isn't in the index is added. An entry the file doesn't have is left as it was. For a book that is only a file, add the book first, with no shelf.
- **All or nothing:** if any part of the book can't be read, nothing is written. Add the same file again within a day and only the parts that are missing are read. That is also the way on after a restart. It is refused for the house book, websites, and wanted books.
- **Reading a book again** replaces what an import wrote. A recipe whose ingredients or steps an editor typed in or changed is skipped and counted.
- **Limits:** each part (about 10 pages) counts as one page of `PHOTO_DAILY_LIMIT`; a book that needs more than are left today is refused before anything is read. An upload is at most 100 MB.
- **Private:** ingredients and steps that come from a book are for editors only, even when the book is public; visitors and the public MCP see the index entry. The file is deleted as soon as its text is read, before any of it goes to the Anthropic API, and nothing keeps or serves it.
- **Undo:** the import is one group in **More → Recent changes**; **Undo all** takes back everything it wrote, as long as none of it was changed since.

A file that is too large to upload, or is on the server already, can be read there. The service keeps running, and the file is left where it is. The `cookbooks` user has to be able to read it. Use the number in the book page's address, or the book's uid:
```sh
su -s /bin/sh cookbooks -c '
cd /opt/cookbooks/current 2>/dev/null || cd /opt/cookbooks
set -a; . /etc/conf.d/cookbooks; set +a
DATA_DIR=/var/lib/cookbooks python3 -m digital 12 /path/to/book.epub'
```
It takes about a minute for every 10 pages. If it is stopped, run it again and it goes on from there.

## Photos of what you made
Editors can attach photos of a dish to the recipe it came from.
- On a book's page, open a recipe's **…** menu and tap **Add photos**. On a phone this offers the camera or the gallery, and you can pick several at once.
- The date is read from each photo. Set **Cooked on** to override it, and add an optional caption.
- The book's page shows every photo under **What we've made**, with the recipe name and page. Tap one to view it full size, and use ‹ › or the arrow keys to step through them. The recipe's **…** menu shows how many photos it has.
- **Photos** in the menu ("What we've cooked") is public, and shows one day at a time, newest first: a large photo in its own shape with the date, the dish, its book, and the page. Dishes cooked on the same day are one entry. The dish's name opens its book at that recipe, and a tap on a photo opens the viewer, which steps through all of them.
- The strip of small photos goes to any day, and ← and → step one day. The address follows the day, so it can be copied and sent, and Back from a book returns to the same day.
- **Naming a day:** editors can give a special day a name, such as *Christmas breakfast*: tap its date, type the name, and save. An empty name takes it off. The name is public when the day has a public photo.
- Viewing is public: the gallery (`/api/photos`) and the image files (`/photos/<file>`) need no sign-in, so captions and the names of days are public too. Photos of recipes from websites stay editor-only, like the websites themselves. Adding, editing and deleting photos happen under `/admin`, behind Cloudflare Access. Older `/admin/photos/` links still work.
- Image files are served with a one-day cache lifetime. If a CDN in front of the app caches them (Cloudflare caches `.jpg` by default), a deleted photo can stay reachable at its URL until that copy expires; purge the URL in your CDN if that matters.
- Each upload is resized to at most 2048px, plus a 480px thumbnail, and saved as JPEG in `/var/lib/cookbooks/photos`. Re-encoding drops the EXIF data, including any phone GPS location.
- Deleting a photo, recipe or book deletes its files, and **Recent changes** can't bring them back (undoing a recipe or book delete restores everything but its photos and cover). The nightly backup copies `photos/` to `BACKUP_TARGET`, and **Download JSON** lists each recipe's photo files and the names of days.
- Uploads (covers, dish photos, index photos, recipe photos) are accepted as JPEG, PNG or WebP; other formats are refused rather than decoded. iPhone HEIC photos work if the `pillow-heif` Python package is installed. Without it, Safari normally converts them to JPEG when uploading.

### Photos from Dinner Log
With the Dinner Log link set up, photos shared there are imported here on their own: Dinner Log's history lists each dinner's shared photos, and after each history fetch this app copies the ones whose dinner matches a recipe (by the same rules as cooking history), in the background.
- **What becomes public:** the same as an upload. A copy on a cookbook's recipe is public (gallery and image file); on a recipe from a website, or in a house book that isn't public, it stays editor-only. Dinner Log's box says so where it's ticked; it's off by default for every photo.
- **How it's stored:** each photo is fetched once with `DINNERLOG_TOKEN` (no redirects, no proxy, at most 10 MB), decoded as JPEG/PNG/WebP only, re-encoded like an upload (EXIF dropped again; Dinner Log has already stripped it), under a name of its own. **Cooked on** is the dinner's day. Editors see *from Dinner Log* next to it; the caption and date can be edited as usual.
- **Staying in step:** every fetch reconciles. A photo unshared or deleted in Dinner Log, or whose dinner was deleted or no longer matches a recipe, loses its copy here (row and files). A dinner that now matches a different recipe moves its photos there. Removals come first and aren't limited; new copies are limited to 8 per fetch (and 45 seconds), so a large first batch arrives over a few minutes of normal use.
- **Deleting here wins:** deleting an imported photo in the editor keeps it from coming back, even if it's shared again in Dinner Log. A file that can't be read is skipped the same way, and logged.
- **Caching:** imported photos are served with a 10-minute cache lifetime (uploads keep a day), so after an unshare a browser or CDN copy expires within minutes. The page itself stops listing the photo after the next fetch, which starts with the next page view once the stored history is a minute old.
- **Backups:** the photo files and rows are in the nightly backup like uploads. **Download JSON** marks each imported photo with its Dinner Log file (`dl_file`), so a restore from it doesn't import them a second time.

## Shelf locations
Where each book lives is a tree of locations of any depth: room › area › shelf, say `Kitchen › Pantry › Shelf 2`. A book is in at most one.
- **Manage** them under **More → Shelf locations**, or with **Manage** beside the Location picker on a book's edit form (editors only). Tap a location to add one inside it, rename it, move it, reorder it among its siblings, or delete it. A location can't go inside itself or anything below it, and two siblings can't share a name (compared ignoring case and accents). Deleting asks first and says how many books become unshelved and how many sub-locations go with it; the books themselves stay.
- **Public view:** books show their location on the card and on the book page, where it links to the catalog filtered to that location. Filtering by a room includes every shelf below it (`?location_id=`). The Location filter appears only once a book has a location, and lists only locations that hold a public book, directly or below. There is no "(none)" bucket. **Locations are public on purpose**: anyone who can browse the catalog can see the room and shelf names that hold your books. Don't name a location anything you wouldn't put on the public page. Online recipe sources (`kind='online'`) are editor-only, can't be shelved, and never contribute to the public list.
- **API:** `GET /api/locations` (public: only locations with public books) and `GET /admin/api/locations` (all of them). Each has `id`, `parent_id`, `name`, `path`, `depth`, `sort_order`, `n` (books on it or below it) and `direct` (books on it itself); the public counts include only public books. Books carry `location_id` and `location_path`; `/api/books` and `/api/recipes` accept `location_id`. Editors use `POST /admin/api/locations`, `PUT` and `DELETE /admin/api/locations/<id>` and `POST /admin/api/locations/reorder` (`{parent_id, ids}`); a book's `PUT` takes `location_id` (`null` unshelves it).
- **Upgrading:** the first start after this version turns the old free-text location into locations, once. Spellings that differ only by case, accents or stray spaces become one root location named with the commonest spelling, and every book with one is shelved there. Text is never split: `Office, top shelf` becomes one location with exactly that name, and you can then move and rename things into a tree in the manager. The old `books.location` column is kept but no longer read or written, so rolling back to the previous version works; shelf edits made after upgrading aren't visible to it. The numbers (locations created, books shelved, names that look like paths) are recorded in the `meta` table under `locations_migrated`.
- **Export / import:** the JSON and CSV exports give each book's path in `location` (`Kitchen › Pantry › Shelf 2`), and importing rebuilds the tree from it, creating missing levels and reusing existing ones. Only the `›` separator is read as a path. Empty locations and sibling order aren't in the export, and the export format `version` is unchanged.

## What should we cook? / Stats / shelf
- **Cook** (`/admin#/cook`, editors only) suggests what to make. Enter one or two ingredients (matched like the ingredient chips: tagged with it, or in the title), pick **Never made**, **Not lately** (made before, but not in the last 90 days), **Want to try** (starred, not yet made), **From a neglected book** (recipes from a cookbook nobody has cooked from in the last 12 months, never-cooked books included; websites and our own recipes don't count as books) or **Any**, and optionally a cuisine. Each result shows the book, page, when you last made it and how often, a ★ if it's on the want-to-try list and the newest photo if there is one; tapping it opens the book scrolled to that recipe. **Shuffle** reorders the same set. Behind it is `GET /admin/api/cook` (`mode`, repeatable `with`, `cuisine`, `limit` up to 50, `offset`, `seed`), which uses the same ranking as `/admin/api/suggest`, the MCP `suggest_recipes` tool and `/admin/api/pick`.
- **In season:** a recipe that uses an ingredient in season this month (the `SEASONS` table in `cook.py`, written for the Northern Hemisphere and matched like the ingredient chips) is drawn about one and a half times as often (`SEASON_BOOST`), however many in-season ingredients it uses, and its result says *in season: asparagus*. It only nudges the order: nothing is hidden, and the ingredients you enter still decide what qualifies. The same boost applies to `/admin/api/suggest`, the MCP `suggest_recipes` tool and Dinner Log's Pick for tonight, and each result carries an `in_season` list.
- **Pulled out / Put back** on a book's page tracks books that are off the shelf.
- **Progress** (editors only): each cookbook's card and page say *12 made*. A recipe counts as made when a Dinner Log dinner is matched to it, it was marked made before, or a date is typed on it, the same rule as **Never made**, so the numbers always agree with the Cook page. On a book's page, **All / Made / Not yet made** filters the recipe list (and combines with the text filter). Websites and our own recipes show no progress. The public site never receives it: it still shows only how many times a recipe was made.
- **Stats → Shelf check** (editors only) lists what the collection is neglecting: cookbooks never cooked from; cookbooks cooked from before but not in the last 12 months (longest ago first, with the date), the same books **From a neglected book** draws on; the books you cook from most that have no star rating yet; and how many cookbooks have an index, linking to **Not indexed yet**. Books count the way the rest of Stats does (cookbooks only, no recipe websites; members-only books are included, since editors see everything).
- **Stats → The collection** counts the books you own by author, publisher, tag, book rating, decade published and format. Publisher spellings that differ only by case or accents are counted together. Each list shows the top 12, with the rest under **All**, and tapping an author, publisher or tag opens those books in the catalog.

## MCP (use the catalog from Claude)
- `https://cookbooks.example.com/mcp` is public and read-only: search books and recipes, get a book with its index, get a recipe (`get_recipe`). It sees only books visible to everyone.
- An `Authorization: Bearer <MCP_TOKEN>` header on `/mcp` adds the private read tools: ratings, cooking history, `suggest_recipes` (modes `want`, `untried`, `neglected`, `favorites`) and `cooking_stats` (including `shelf_check`: books cooked from before but not in a year, capped at 25 with `lapsed_total`, the most-cooked books with no rating, and index coverage). Clients that can only take a URL can use `https://cookbooks.example.com/mcp/<MCP_TOKEN>` for the same read-only view.
- The write tools, `set_want_to_try`, `log_made_before` (records a cooking from some while ago as a range such as *2–5 yrs ago*, with an optional rating of 0.5 to 10) and `update_book` (sets a book's cuisine and adds or removes tags, nothing else), are **off** by default. `MCP_WRITE=1` turns them on, and only for a token sent in the header; a token in the URL is always read-only, whatever `MCP_WRITE` says. Ask never gets the write tools either way.
- `MCP_URL_TOKEN=0` refuses the URL form altogether (404), so the token only works in the header. The default, `1`, keeps it for clients that need it.
- The token is generated on install and lives in `/etc/conf.d/cookbooks` as `MCP_TOKEN`; the installer doesn't print it. Treat it like a password.
- **Rotating the token without downtime:** `MCP_TOKEN` may hold several tokens, comma separated. Add the new one (`MCP_TOKEN="old,new"`), restart, move each client to the new one, then remove the old one and restart again. Each is checked in constant time.
- A wrong token is refused (401 in the header, 404 in the URL), never treated as the public view.
- `/mcp` must stay **outside** the Access app, which only protects `/admin`.
- Prefer the header. The app keeps the token out of its own access log (`/mcp/<redacted>`), but a token in the URL still shows up in Cloudflare's request logs and anywhere the URL is pasted. That's why it can't write.
- Upgrading from a version before `MCP_WRITE`: the installer adds `MCP_WRITE=0` and says so, so existing private MCP clients lose `set_want_to_try` and `update_book` until you set `MCP_WRITE=1` (then `rc-service cookbooks restart`) and send the token in the header. Nothing in the database changes.
- `get_book` returns up to 200 recipes per call (`limit` up to 500) with `recipe_count` and `next_offset`, so a long index is read in pages. A JSON-RPC batch may hold at most 20 requests.
- `search_recipes` returns the best matches first, the `total`, and `next_offset` when there are more; each recipe's `match` is "title" when every word is in its title, or says per word where it came from: "chicken: title, leek: tag", "chicken: may be only chicken stock", or "chicken: only as “chicken stock” in the title". The server's instructions tell Claude that some books have no page numbers and that the recipe and book title are enough.

## AI search (Ask)
Editors can ask the catalog questions in plain language ("a weeknight lamb dish from a book we cook from a lot") with the **Ask** button at the top of the editor (`/admin#/ask`). It opens a panel beside the page (over it on a phone), so you can open a book it found and keep the answer. Claude searches the catalog through the same read-only tools as the private MCP (never the write tools) and lists real recipes and books, with names and pages taken from the database. An empty catalog search offers **Ask instead →**. Questions are editor-only. If you're signed in through Access, the public catalog also shows the **Ask** button, which opens the same panel under `/admin`; to find out, the page makes one request to `/admin/api/me` per browser session (plus `/admin/api/features` for an editor) and remembers the answer, and anonymous visitors see nothing new. That check only decides whether to show the button: `POST /admin/api/ask` stays behind Access and `@editor_required`, and there is no public ask endpoint. It is **off** until a key is set.

Setup:
1. Create an API key in the Anthropic Console, ideally in its own workspace with a monthly spend limit.
2. Set `ANTHROPIC_SEARCH_KEY` in `/etc/conf.d/cookbooks` and restart (`rc-service cookbooks restart`). Without it, `ANTHROPIC_API_KEY` (photo import) is used if set.

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_SEARCH_KEY` | empty, falls back to `ANTHROPIC_API_KEY` | API key for Ask |
| `ANTHROPIC_SEARCH_MODEL` | `claude-haiku-5-5` | Model for Ask |
| `ASK_DAILY_LIMIT` | `200` | Questions per day across all editors; further ones get a 429 until local midnight |

- Cost: typically about $0.003 per question. Each question is bounded in tokens: each tool result sent to the model is capped at 12,000 characters, and once a question has used 40,000 input tokens the next round must give its answer, so input stays near 40,000 tokens plus that one final round (at most 5 rounds), and output is at most 2,048 tokens per round. Set a monthly spend limit on the key in the Anthropic Console; that is the hard cap.
- Limits: 5 questions per thread, 500 characters per question, 60 seconds per question.
- Data sent to the Anthropic API: the thread's questions and earlier answers, plus the catalog search results the model asks for. These include editor-only data (ratings, cooking history, web recipes), as the private MCP does. Photos are never sent.
- Stored locally: only a log row per question (`ask_log`: time, editor, rounds, token counts, status). The question text is not stored.

## Recent changes and undo
**More → Recent changes** (`/admin#/changes`, editors only) lists what changed in the catalog, newest first: who
(the editor's email, `lan` for LAN editing, `mcp` for the MCP write tools, `importer` for `python3 -m importer`, `digital` for `python3 -m digital`,
`system` for merges at startup), when, and what, in plain words (*Changed the recipe “Gnocchi” in “Pasta Book”:
rating 7 → 9 · starred*). Filter by book or by who. Each entry has **Undo**; a bulk operation is one group with
**Undo all**.
- **What is recorded:** books, recipes, house recipes and shelf locations, from every place that writes them: the
  editor, the index import (pasted or scanned), Eat Your Books (books and recipes), *Fetch covers & details*,
  a digital cookbook's import, ingredient CSV and zip imports, removing an ingredient tag, recipes from websites, Dinner Log's *Add as recipe*,
  merges of garbled duplicates, made-before entries, the MCP's `set_want_to_try`, `log_made_before` and `update_book`, and `importer.py` (including
  `--replace`; a `--dry-run` records nothing). **Not recorded:** covers and photos, an ingredient tag's chip/hint
  setting, Dinner Log matching (aliases and manual links) and the wish list.
- **Undo** of an edit puts back the values it replaced. Undo of a delete recreates the book, recipe or shelf with
  its original uid (and its original id when that is free), so Dinner Log's links and anything else that stored
  the uid match again. A book comes back with its authors, tags and recipes; a recipe with its ingredient tags,
  star, rating, notes, house-recipe ingredients and steps, and Dinner Log manual links; a shelf with the shelves
  under it, and the books that were on them go back on it. Undo of an add deletes what was added. **Undo all**
  reverts a whole batch, or nothing. An undo is recorded like any change, so it can be undone too.
- **Photos and covers can't come back.** Deleting a recipe or book deletes its photo and cover files, and the
  history doesn't keep them: an undo restores everything else and says how many photos are gone.
- **Refused, with the reason,** when the row was changed again since (undo the later change first), when it is
  gone, when its book or parent shelf is gone, when its uid or ISBN is in use again, when a recipe to remove has
  photos now, or when it was undone already. Edits made with an older release aren't recorded, so a row changed
  that way can't be undone past that edit.
- **Size:** single edits store only the fields that changed (deletes store the whole row, so it can be recreated).
  Bulk operations list the recipes they added or removed in one row per book, at about 80 bytes a recipe, so a
  2,000-recipe import adds one row of ~160 KB, far less than the recipes and their search index.
- **Privacy:** the history holds editors' emails and private fields (notes, ratings, private notes, loans). It is
  read only by `/admin/api/changes` (behind Access, like every editor route), never by a public page, the public or
  private MCP, the JSON/CSV exports or Ask. Undo is a write: it takes the same sign-in and same-site Origin check
  as any edit, and the MCP has no undo tool.
- **Retention:** `CHANGES_KEEP_DAYS` (default 180) days, pruned at each start; a batch goes only once all of it is
  that old. `0` keeps everything.
- **API:** `GET /admin/api/changes` (`book=<book uid>`, `actor=`, `limit` up to 200, `before=<next_before>`),
  `POST /admin/api/changes/<id>/undo`, `POST /admin/api/changes/batch/<batch_id>/undo`. A refused undo is a `409`
  with the reason in `error`.

| Variable | Default | Meaning |
|---|---|---|
| `CHANGES_KEEP_DAYS` | `180` | Days of change history kept for undo, pruned at startup; `0` keeps everything |

## Backups and alerts
The ops scripts cover Cookbook Collection and, if they're installed on the same server, Dinner Log and the wish list. Their settings live in `/etc/conf.d/app-ops`. Alerts name the server by `HOST_LABEL` (default: its hostname).

Older versions named these files after the container (`/etc/conf.d/ctNNN-ops`, `/var/backups/ctNNN`, `ctNNN-backup`, …). The installer moves them to the names above on upgrade and keeps the old `ctNNN-notify` command as a link, in case another app still calls it. It never overwrites a file that already exists under the new name. The alert text changes too, so check any Home Assistant automation that matches on it.
- `/etc/periodic/daily/app-backup` takes consistent SQLite snapshots into `/var/backups/apps`, kept `KEEP_DAYS` days. Restore one with `app-restore` (see [Backup / restore by hand](#backup--restore-by-hand)).
- Set `BACKUP_TARGET` to a mounted folder on other storage, e.g. an NFS share from a NAS. Snapshots plus photos and covers are copied there too.
- **Without `BACKUP_TARGET` only the databases are backed up.** If photos or covers exist, the nightly run logs `WARNING: image files are not backed up: 212 in /var/lib/cookbooks/photos (212)…` to `/var/log/app-ops.log`, and the installer's summary says the same (`app-backup --check-images` prints it on demand). One alert goes to the webhook, named `Backup coverage`, when that state begins, not every night; a matching "up" follows once `BACKUP_TARGET` is set. If `HA_URL` wasn't set at that moment, the alert was only logged and won't repeat until the state has cleared and returned.
- `/etc/periodic/15min/app-health` checks each app. After ~30 minutes down it sends one alert to a Home Assistant webhook automation, and one more on recovery. Set `HA_URL` and `HA_WEBHOOK_ID` to turn alerts on.
- `GET /healthz` needs no login and is what `app-health` polls. It runs a trivial query, queries both full-text indexes (when SQLite has FTS5) and checks that the data folder is writable with free space. Healthy: `200 {"commit":"<sha>","fts":true,"ok":true}`. Otherwise `503 {"commit":"<sha>","fts":false,"ok":false,"reason":"db"}` where `reason` is `db`, `fts` or `data-dir`; that is all it reveals, and details go to `/var/log/cookbooks.log`. `commit` is the commit the running code was built from (the first line of the `COMMIT` file beside `app.py`, which the installer and the deployer write), or `null` when there is none, as in a local run.
- The app runs under `supervise-daemon`, so a crash restarts it automatically.
- **Logs** (`/var/log/cookbooks.log`, the gunicorn access and error log, and `/var/log/app-ops.log`) are rotated by `logrotate` from the daily cron job, using `/etc/logrotate.d/cookbooks`: the gunicorn log weekly or once it passes 10 MB, eight kept; the ops log monthly or past 5 MB, six kept; both compressed. The gunicorn log is rotated with `copytruncate`, so the service isn't restarted; the price is that a line written in the instant between the copy and the truncate can be lost. The installer writes that file only if it doesn't exist, so edit it freely: an upgrade never overwrites it. Check a change with `logrotate -d /etc/logrotate.d/cookbooks`.

## Backup / restore by hand
Copy `/var/lib/cookbooks/` (`cookbooks.db` + `covers/`), or use **More → Download JSON**.

### Restore from a SQLite snapshot
`app-restore` (installed in `/usr/local/bin`) does the whole job. Run it as root:
```sh
app-restore --list                  # snapshots, newest first
app-restore --dry-run 2026-11-10    # checks the snapshot and prints the plan; changes nothing
app-restore 2026-11-10              # restores it
```
```
Snapshots in /var/backups/apps, newest first (restore one by name, or use "latest"):
  2026-11-10                                       212K
  2026-11-09                                       210K
  cookbooks-before-upgrade-20261105-101500         205K
```
The name is `latest` (the newest nightly snapshot), a date, the name of a safety copy shown by `--list`, or the path of a `.db.gz` file, for example one in `BACKUP_TARGET/db/<date>/`. A real run:
1. checks the snapshot while the service is still running (gzip test, `PRAGMA integrity_check` on a copy), so a bad snapshot costs no downtime;
2. stops the service and saves the database it is about to replace as `/var/backups/apps/cookbooks-before-restore-<time>.db.gz` (a damaged database is kept as a raw copy);
3. swaps the snapshot in and removes the stale `-wal` and `-shm` files (a leftover `-wal` from the old database would be replayed onto the restored one);
4. fixes ownership, runs `PRAGMA integrity_check` on the result, starts the service and waits for `/healthz`.

If something fails before the swap, the service is started again with the old database untouched. If the restored database fails its integrity check the service is left stopped, and the message says how to go back (`app-restore <the before-restore copy>`). Only the database is restored: photos and covers stay as they are, so copy those back from `BACKUP_TARGET/files/cookbooks/` yourself if you lost them. Restoring a snapshot from an older version is fine: the app migrates the database when it starts.

By hand, the same steps are:
```sh
rc-service cookbooks stop
gunzip -c /var/backups/apps/<date>/cookbooks-cookbooks.db.gz > /var/lib/cookbooks/cookbooks.db
rm -f /var/lib/cookbooks/cookbooks.db-wal /var/lib/cookbooks/cookbooks.db-shm
chown cookbooks:cookbooks /var/lib/cookbooks/cookbooks.db
rc-service cookbooks start
```

### Restore from a JSON export
The JSON from **More → Download JSON** (or `GET /admin/api/export.json`) can be loaded back with the
importer. It needs no extra packages. Stop the service first so nothing writes while it runs:
```sh
rc-service cookbooks stop
# The running code: the current release under continuous deployment, else the installer's copy.
cd /opt/cookbooks/current 2>/dev/null || cd /opt/cookbooks
# Look first: prints what would be inserted, updated, skipped or deleted, and changes nothing.
DATA_DIR=/var/lib/cookbooks python3 -m importer /path/to/export.json --dry-run
# Then do it. --photos is optional: a folder holding covers/ and photos/ subfolders (or the files directly).
# A BACKUP_TARGET copy works as is: <BACKUP_TARGET>/files/cookbooks
DATA_DIR=/var/lib/cookbooks python3 -m importer /path/to/export.json --photos /path/to/backup/files/cookbooks
rm -f /var/lib/cookbooks/cookbooks.db-wal /var/lib/cookbooks/cookbooks.db-shm
chown -R cookbooks:cookbooks /var/lib/cookbooks
rc-service cookbooks start
```
- Shelf locations: a book's `location` path is rebuilt as locations (see Shelf locations). A book with no
  `location` key keeps its shelf, `null` unshelves it, and online books are never shelved.
- Books and recipes are matched by `uid`: a known uid is updated, an unknown one is inserted with that
  uid. Exports without uids (older versions) match by ISBN, then by title plus first author.
- The default is a **merge**: nothing is deleted. `--replace` also deletes books (and the recipes and
  photo rows of matched books) that are not in the file, after printing what it will remove. Use
  `--dry-run --replace` to preview. Only database rows are deleted, never files.
- The import is one transaction. A file with a newer `version` than the importer knows is refused.
- The import is recorded as one batch in **More → Recent changes** (by `importer`), so **Undo all** there takes it
  back, `--replace` deletions included (photo rows of deleted recipes aren't restored). `--dry-run` records nothing.
- Exit codes: `0` done, `1` refused or nothing changed, `2` bad usage, `3` done but some rows were left
  out (listed in the output).
- A photo's `dl_file` (an imported Dinner Log photo, see *Photos from Dinner Log*) is restored with it, unless
  another photo here already holds that file; the next fetch then finds the copy instead of importing it again.
- Files are copied from `--photos` only if they are missing from `covers/` or `photos/` (nothing is
  overwritten, symlinks are ignored, only JPEG/PNG/WebP/HEIC with plain file names). Missing source files
  are reported, not fatal.
- Running as root is fine on Alpine (`python3` is the system interpreter); the `chown` puts ownership back.
- The export holds the catalog only, plus each recipe's made-before entries: Dinner Log history is pulled again from Dinner Log, and
  ratings/cooked history that live elsewhere are not part of it.

## Development
```sh
python3 app.py                      # http://localhost:8767, data in ./data
python3 -m pytest -q tests
```
`.env.example` lists every setting with a placeholder; for local runs, `cp .env.example .env`, edit it, and
`set -a; . ./.env; set +a` before `python3 app.py`. (`.env` is ignored by git; on a server the settings live in
`/etc/conf.d/cookbooks`.)

### Checks
Every pull request runs these in GitHub Actions (`.github/workflows/ci.yml`). Each can be run locally too.

| Check | What it covers | Run it locally |
|---|---|---|
| `pytest` | The suite on the `python3` that the production Alpine release ships (3.14) and on the current stable Python (3.15) | `python3 -m pytest -q tests` |
| `alpine` | Alpine's own packages (`apk`): the suite, then the real installer under OpenRC, `/healthz`, `/mcp`, backups, rerun and `--uninstall`. Runs on the production release and on `alpine:latest` | needs an Alpine container |
| `ui-tests` | The browser tests (`test_ask_ui`, `test_ask_gate`, `test_frontend_errors`, `test_uid_route`, `test_remembered_ui`). They skip without Chromium, so this job fails on any skip | `pip install -r requirements-ui.txt && python3 -m playwright install chromium && sh .github/scripts/run-ui-tests.sh` |
| `upgrade-path` | Builds a database with the code from before uids, shelf locations and house recipes, starts the current code on it, and checks the service starts, every book and recipe has a uid, row counts hold, the change history table is added with no history of earlier edits, and search works | `python3 .github/scripts/upgrade_path.py` |
| `seam-contract` | [Dinner Log](https://github.com/SDNick484/dinner-log)'s contract tests against this checkout (see [docs/seam.md](docs/seam.md)) | see that repo's `contract.yml` |
| `shellcheck` | `installer/`, `ops/`, `.github/scripts/`, and `deploy/` as POSIX sh (BusyBox ash on Alpine) | `shellcheck --shell=sh installer/*.sh ops/* .github/scripts/*.sh deploy/*.sh` |
| `ruff` | Errors only: syntax errors and pyflakes (rules in `ruff.toml`). No formatter, no style rules | `ruff check .` |
| `gitleaks` | Secrets anywhere in the git history | `gitleaks git --redact .` |
| `release` | [Continuous deployment](#continuous-deployment-optional) with the real deployer: the installer, adoption, a deploy, a rollback, the root jobs, and the installer again | `docker run --rm -v "$PWD:/src:ro" alpine:3.24 sh /src/deploy/rehearse.sh` (tests the committed `HEAD`; from a git worktree, mount a plain clone) |

`requirements-dev.txt` and `requirements-ui.txt` are **CI-only** pins. A server installed with `installer/build.sh`
uses Alpine's `apk` packages, so bumping a pin there never changes a deployment. Dependabot opens one grouped pull
request a week for GitHub Actions and one for these pins. The Alpine release in the `alpine` job and the Python in the
`pytest` job should follow the release your server runs.

### Rolling back the change history release
The previous release runs on the upgraded database as is: it never reads the `changes` table (edits made with it
just aren't recorded). To remove the table too, with the service stopped:
```sh
rc-service cookbooks stop
sqlite3 /var/lib/cookbooks/cookbooks.db 'DROP TABLE IF EXISTS changes;'
rc-service cookbooks start
```

### Rolling back the house recipes release
The previous release runs on the upgraded database as is: it ignores the new column and tables, and its own checks
keep the house book (`kind='house'`) out of every public view. To also remove the schema, run this with the service
stopped. It deletes the house book and its recipes, so download the JSON first. (`DROP COLUMN` needs SQLite 3.35+,
which every supported Alpine release has.)
```sh
rc-service cookbooks stop
sqlite3 /var/lib/cookbooks/cookbooks.db <<'SQL'
PRAGMA foreign_keys=ON;
DELETE FROM books WHERE kind = 'house';
DROP TABLE IF EXISTS recipe_steps;
DROP TABLE IF EXISTS recipe_ingredient_lines;
DROP TABLE IF EXISTS recipe_details;
DROP INDEX IF EXISTS books_one_house;
ALTER TABLE books DROP COLUMN visibility;
SQL
rc-service cookbooks start
```

## License
MIT, see [LICENSE](LICENSE).
