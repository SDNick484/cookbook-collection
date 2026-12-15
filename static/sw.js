"use strict";
// The offline worker (README, "Offline recipe pages"): recipe pages an editor opened recently can be read again with
// no connection.
// app.py serves this file at /sw.js (never at /static/sw.js) and fills in VERSION (the page's ETag) and SHELL_ASSETS
// (the hashed asset URLs the page names), so every release that changes the page is a new worker, which the browser
// finds on its next navigation and installs in place of this one.
//
// It answers only these, all GET and same-origin, network first:
//   - a navigation to the page itself (/, /admin, /admin/, /admin/recipe/new): else the stored page;
//   - this release's hashed assets: else the stored copy;
//   - /admin/api/recipes/by-uid/<uid>: else the stored copy of an editor's earlier read, else a plain "offline" error.
// Everything else (any write, the public /api, every other /admin/api read, photos, covers, Access's /cdn-cgi pages)
// is left to the browser untouched. Nothing is stored from an error status or a redirect, and an answer that says
// the caller is not signed in as an editor deletes every stored recipe.
const VERSION = __VERSION__;
const SHELL_ASSETS = __SHELL_ASSETS__;
const SHELL = "cb-shell-" + VERSION;   // the page and its assets; one per release, older ones go on activate
const RECIPES = "cb-editor-recipes";    // editor recipe reads; only ever used to answer /admin/api requests
const MAX_RECIPES = 30;                 // the most recently opened recipes kept
const MAX_AGE = 7 * 24 * 3600e3;        // and none older than a week
const NETWORK_WAIT = 4000;              // with a stored copy in hand, how long the network gets before the copy is used
const PAGE_KEY = "/";                   // the page is the same bytes at every one of PAGE_PATHS
const PAGE_PATHS = new Set(["/", "/admin", "/admin/", "/admin/recipe/new"]);
const RECIPE_PATH = /^\/admin\/api\/recipes\/by-uid\/[0-9a-f]{32}$/;
const MARK = "X-Offline-Ok";            // house.py sets it to "editor" on a signed-in editor's recipe read
const STORED = "X-Offline-Copy";        // when a copy was stored (ms); also tells the page it was given a copy

self.addEventListener("install", (event) => {
  self.skipWaiting();   // a new release's worker replaces the old one at once: it is network first, so a page open
  event.waitUntil(precache());   // under the old one only ever gets newer answers
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) {
      if (name.startsWith("cb-shell-") && name !== SHELL) await caches.delete(name);
    }
    if (await caches.has(RECIPES)) await prune(await caches.open(RECIPES));
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const req = event.request, url = new URL(req.url);
  if (url.origin !== self.location.origin || req.method !== "GET") return;
  if (req.mode === "navigate") {
    if (url.pathname === "/cdn-cgi/access/logout") event.waitUntil(forgetRecipes());   // signing out of Access
    else if (PAGE_PATHS.has(url.pathname)) event.respondWith(page(event));
  } else if (SHELL_ASSETS.includes(url.pathname + url.search)) {
    event.respondWith(asset(event, url.pathname + url.search));
  } else if (RECIPE_PATH.test(url.pathname)) {
    event.respondWith(recipe(event, url.pathname));
  }
});

// The page's own answer, if it is this release's page (an Access sign-in page or anything else never is).
const isPage = (r) => r.status === 200 && r.type === "basic" && r.headers.get("ETag") === `"${VERSION}"`;
// An answer saying the caller is not (or no longer) an editor: Access's redirect to its sign-in page, or a refusal.
const signedOut = (r) => r.type === "opaqueredirect" || r.status === 401 || r.status === 403;
const age = (r) => Date.now() - Number(r.headers.get(STORED));
const json = (status, body) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

async function precache() {
  const cache = await caches.open(SHELL);
  await Promise.all([PAGE_KEY, ...SHELL_ASSETS].map(async (url) => {
    try {
      const r = await fetch(url, { redirect: "manual" });
      if (url === PAGE_KEY ? isPage(r) : r.status === 200 && r.type === "basic") await cache.put(url, r);
    } catch { /* no answer: the next visit stores it */ }
  }));
}

// Ask the network, and give it NETWORK_WAIT to answer when there is a stored copy to fall back on. `learn` stores or
// forgets what the answer allows; it runs even when the answer comes after the copy was used. Resolves to the answer,
// or null when there was none (offline, a dropped connection) or it was too slow.
async function networkFirst(event, request, copy, learn) {
  const net = fetch(request).then(async (r) => {
    try { await learn(r); } catch { /* storage full or refused: still answer */ }
    return r;
  }, () => null);
  event.waitUntil(net);
  return copy ? Promise.race([net, new Promise((done) => setTimeout(done, NETWORK_WAIT, null))]) : net;
}

async function page(event) {
  const admin = new URL(event.request.url).pathname.startsWith("/admin");
  const cache = await caches.open(SHELL);
  const copy = await cache.match(PAGE_KEY);
  const r = await networkFirst(event, event.request, copy, async (r) => {
    if (admin && signedOut(r)) await forgetRecipes();
    else if (isPage(r)) await cache.put(PAGE_KEY, r.clone());
  });
  if (r && !(copy && r.status >= 500)) return r;   // a redirect goes back as it came: the browser follows it
  return copy || Response.error();
}

async function asset(event, key) {
  const cache = await caches.open(SHELL);
  const copy = await cache.match(key);
  const r = await networkFirst(event, event.request, copy, async (r) => {
    if (!copy && r.status === 200 && r.type === "basic") await cache.put(key, r.clone());   // hashed: never changes
  });
  if (r && !(copy && r.status >= 500)) return r;
  return copy || Response.error();
}

async function recipe(event, key) {
  const cache = await caches.open(RECIPES);
  let copy = await cache.match(key);
  if (copy && !(age(copy) < MAX_AGE)) { await cache.delete(key); copy = undefined; }
  // redirect: "manual", so an expired Access session is an opaqueredirect here and not a failed cross-site fetch,
  // which would look like being offline and serve the copy.
  const r = await networkFirst(event, new Request(event.request, { redirect: "manual" }), copy, async (r) => {
    if (signedOut(r)) await forgetRecipes();
    else if (r.status === 200 && r.type === "basic" && r.headers.get(MARK) === "editor") await keep(cache, key, r);
    else if (r.status === 404) await cache.delete(key);   // deleted, or no longer this caller's to read
  });
  if (r && signedOut(r)) {
    return json(401, { error: "Sign in to edit", reason: "Your sign-in has expired. Reload the page to sign in again." });
  }
  if (r && !(copy && r.status >= 500)) return r;
  if (copy) return copy;
  return json(503, { offline: true, error: "You're offline, and there's no copy of this recipe on this device. "
    + `A recipe can be read offline for ${MAX_AGE / 864e5} days after it was last opened here with a connection.` });
}

async function keep(cache, key, r) {
  const headers = new Headers(r.headers);
  headers.set(STORED, String(Date.now()));
  await cache.put(key, new Response(await r.clone().blob(), { status: 200, headers }));
  await prune(cache);
}

// Keep the MAX_RECIPES most recently stored, and nothing older than MAX_AGE.
async function prune(cache) {
  const all = await Promise.all((await cache.keys()).map(async (k, i) => [k, await cache.match(k), i]));
  all.sort((a, b) => age(a[1]) - age(b[1]) || b[2] - a[2]);   // newest first; keys() lists the last stored last
  await Promise.all(all.filter(([, r], i) => i >= MAX_RECIPES || !(age(r) < MAX_AGE)).map(([k]) => cache.delete(k)));
}

const forgetRecipes = () => caches.delete(RECIPES);
