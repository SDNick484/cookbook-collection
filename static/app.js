"use strict";
const ADMIN = location.pathname.startsWith("/admin");
const API = ADMIN ? "/admin/api" : "/api";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const view = $("#view");
const S = { facets: null, q: "", cuisine: "", tag: "", author: "", publisher: "", ingredient: "", location_id: "", digital: "", sort: "author", editor: ADMIN, ingredients: null, askThread: [], askDraft: "", askLeft: 5 };

async function api(path, opts = {}) {
  const o = { headers: {}, ...opts };
  if (o.body && !(o.body instanceof FormData)) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(o.body); }
  if (o.method && o.method !== "GET") S.cook.stale = true;   // a save can change what Cook suggests, or what a card says
  let r;
  try { r = await fetch((path.startsWith("/") ? "" : API + "/") + path, o); }
  catch {   // no answer at all: offline, a dropped connection, or (online) an expired sign-in's redirect being refused
    const e = new Error(navigator.onLine === false ? "You're offline. This needs a connection."
      : "Couldn't reach the server. Check the connection, or reload the page in case your sign-in has expired.");
    e.status = 0; e.offline = true; throw e;
  }
  if (r.headers.get("X-Offline-Copy")) toast("Offline: showing the copy saved on this device.");   // from static/sw.js
  let data = null;
  try { data = await r.json(); } catch { /* non-JSON */ }
  if (!r.ok) {
    if (r.status === 401 && ADMIN) toast("Your sign-in expired. Reload the page to sign in again.");
    const e = new Error((data && data.error) || `Request failed (${r.status})`); e.status = r.status; e.data = data; throw e;
  }
  return data;
}
function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), 3200);
}
// Run a mutation with its button disabled until it settles. A failure shows the server's message
// (not an unhandled rejection), and the button comes back either way.
async function busy(btn, fn) {
  if (!btn || btn.disabled) return;
  btn.disabled = true;
  try { return await fn(); }
  catch (err) { toast(err.message); }
  finally { btn.disabled = false; }
}
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

/* ---------- modal dialogs: focus in, and back out ---------- */
// A selector that finds `el` again after its view is redrawn (closing a dialog often re-renders the book page, which
// replaces the button that opened it): its id, or its tag, classes and data-i inside the nearest [data-id] row.
function focusPath(el) {
  if (!el || el === document.body) return null;
  if (el.id) return "#" + CSS.escape(el.id);
  const own = el.tagName.toLowerCase() + [...el.classList].filter((c) => c !== "on").map((c) => "." + CSS.escape(c)).join("")
    + (el.dataset.i != null ? `[data-i="${CSS.escape(el.dataset.i)}"]` : "");
  const row = el.parentElement && el.parentElement.closest("[data-id]");
  return row ? `${row.tagName.toLowerCase()}[data-id="${CSS.escape(row.dataset.id)}"] ${own}` : null;
}
// After a redraw: put focus back on the control that opened the dialog, unless something else already has it. Only
// for a redraw that follows the close (a save); a dialog that was cancelled must not pull focus on a later redraw.
function refocus() {
  const r = S.refocus; S.refocus = null;
  const el = r && Date.now() - r.t < 5000 && $(r.sel);
  if (el && (!document.activeElement || document.activeElement === document.body)) el.focus();
}
// Open `d` as a modal: focus `first` (a selector or element; else the browser's pick, its first control). On close,
// focus returns to whatever opened it, now or after the page behind redraws (views call refocus()). The dialog is
// named by its first heading unless it already has a name.
function openModal(d, first) {
  const opener = document.activeElement;
  $$("[data-cancel]", d).forEach((b) => b.onclick = () => d.close("cancel"));
  S.refocus = null;
  const back = focusPath(opener);
  d.addEventListener("close", () => {
    S.refocus = back && { sel: back, t: Date.now() };   // for a view that redraws after this (a save re-renders the book page)
    if (opener && opener.isConnected && opener !== document.body) opener.focus();
    else refocus();
  }, { once: true });
  const h = $("h2", d);
  if (h && !d.hasAttribute("aria-label") && !d.hasAttribute("aria-labelledby")) {
    h.id = h.id || "dlg-" + Math.random().toString(36).slice(2, 8);
    d.setAttribute("aria-labelledby", h.id);
  }
  d.showModal();
  const f = typeof first === "string" ? $(first, d) : first;
  if (f) f.focus();
}

/* ---------- covers ---------- */
// Placeholder-cover colours: each keeps the cream title and the dimmed author line at 4.5:1 or better (WCAG AA).
const SPINES = ["#7a3b2e", "#2f5d50", "#3f4e78", "#7a5c22", "#5b3a5e", "#2d5a73", "#6b4a32", "#4a6a3a", "#8b3c4f", "#355c5c"];
function spine(t) { let h = 0; for (const c of t || "") h = (h * 31 + c.charCodeAt(0)) >>> 0; return SPINES[h % SPINES.length]; }
// A cover is shown whole: its box takes the picture's own shape (--shape, width / height) once that is known, 2:3 until then.
const shapes = {};
document.addEventListener("load", (e) => {
  const img = e.target, box = img.parentElement;
  if (img.tagName !== "IMG" || !img.naturalWidth || !box.classList.contains("cover")) return;
  box.style.setProperty("--shape", shapes[img.src.split("/").pop()] = Math.min(Math.max(img.naturalWidth / img.naturalHeight, .5), 1.4).toFixed(3));
}, true);
// `large` where the cover is drawn big (the book page): everywhere else it gets the small copy.
function coverHTML(b, large) {
  if (b.kind === "house" && !b.cover) return `<div class="cover ph house"><span class="t">${esc(b.title)}</span><span class="a">Our recipes</span></div>`;
  if (b.kind === "online" && !b.cover) return `<div class="cover ph web"><span class="t">${esc(b.title)}</span><span class="a">🌐 ${esc(b.site || "")}</span></div>`;
  if (b.cover) return `<div class="cover"${shapes[b.cover] ? ` style="--shape:${shapes[b.cover]}"` : ""}><img loading="lazy" src="/${large ? "covers" : "covers-small"}/${esc(b.cover)}" alt=""></div>`;
  return `<div class="cover ph" style="background:${spine(b.title)}"><span class="t">${esc(b.title)}</span><span class="a">${esc((b.authors || [])[0] || "")}</span></div>`;
}
const byline = (b) => (b.authors || []).join(", ");

/* ---------- editor check (public view) ---------- */
// Only /admin is behind Cloudflare Access, so the server never sees a family member's sign-in on /api/*.
// /admin/api/me is: the browser sends its Access cookie, Access adds the identity header, the app answers 200.
// Anonymous visitors get Access's login redirect (redirect:"manual" keeps that quiet) or a 401. This is only a
// hint for showing the Ask button; the real gate is still Access plus @editor_required on every /admin/api route.
// The result is kept for the tab session so the check isn't repeated on every page load, and anonymous visitors
// don't hit /admin on every visit. A "not an editor" answer expires sooner, since someone may sign in meanwhile.
const EDITOR_KEY = "cb.editor", EDITOR_TTL = { yes: 30 * 60e3, no: 10 * 60e3 };
function cachedEditor() {
  try {
    const c = JSON.parse(sessionStorage.getItem(EDITOR_KEY));
    if (c && Date.now() - c.t < (c.editor ? EDITOR_TTL.yes : EDITOR_TTL.no)) return c;
  } catch { /* storage blocked or garbled: just check again */ }
  return null;
}
async function probeEditor() {
  const out = { editor: false, ask: false, t: Date.now() };
  try {
    const me = await fetch("/admin/api/me", { redirect: "manual", credentials: "same-origin" });
    if (me.ok) out.editor = (await me.json()).editor === true;
    if (out.editor) {   // one more call, editors only: is AI search switched on?
      const f = await fetch("/admin/api/features", { redirect: "manual", credentials: "same-origin" });
      if (f.ok) out.ask = (await f.json()).ask === true;
    }
  } catch (e) {
    if (e instanceof TypeError) return { editor: false, ask: false };   // offline: don't remember a guess
    /* anything else (a non-JSON reply from a proxy) counts as "not an editor" */
  }
  try { sessionStorage.setItem(EDITOR_KEY, JSON.stringify(out)); } catch { /* fine without it */ }
  return out;
}
function applyEditor(p) { S.editor = !!p.editor; S.askPublic = !!(p.editor && p.ask); }
const currentRoute = () => location.hash.replace(/^#\/?/, "").split("?")[0];

/* ---------- icons, menus ---------- */
const ICONS = {
  book: '<path d="M5 4.5A1.5 1.5 0 0 1 6.5 3H19v18H6.5A1.5 1.5 0 0 1 5 19.5z"/><path d="M5 18a1.5 1.5 0 0 1 1.5-1.5H19"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>', x: '<path d="M6 6l12 12M18 6 6 18"/>',
  down: '<path d="m6 9 6 6 6-6"/>', up: '<path d="m6 15 6-6 6 6"/>', left: '<path d="m14.5 5.5-6.5 6.5 6.5 6.5"/>', right: '<path d="m9.5 5.5 6.5 6.5-6.5 6.5"/>',
  pin: '<path d="M12 21s-6.5-5.7-6.5-11a6.5 6.5 0 0 1 13 0c0 5.3-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.3"/>',
  cam: '<path d="M4 8h3.5L9 5.5h6L16.5 8H20v11H4z"/><circle cx="12" cy="13" r="3.2"/>',
  pot: '<path d="M5 10h14v7a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3zM2.5 12.5H5M19 12.5h2.5M9 6.5V4M15 6.5V4M12 6.5V3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>', minus: '<path d="M5 12h14"/>', check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  tag: '<path d="M4 4h8l8 8-8 8-8-8z"/><circle cx="8.5" cy="8.5" r="1"/>', chart: '<path d="M5 20v-7M12 20V4M19 20v-11"/>',
  dots: '<path d="M5 12h.01M12 12h.01M19 12h.01" stroke-width="3.5"/>',
  chat: '<path d="M5 4.5h14A1.5 1.5 0 0 1 20.5 6v9a1.5 1.5 0 0 1-1.5 1.5h-8.5L6 20v-3.5H5A1.5 1.5 0 0 1 3.5 15V6A1.5 1.5 0 0 1 5 4.5z"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="m11 12 8-8M16 7l3 3"/>',
  star: '<path d="m12 3.5 2.6 5.4 5.9.8-4.3 4.1 1 5.9-5.2-2.8-5.2 2.8 1-5.900L3.5 9.700l5.9-.8z"/>',
  heart: '<path d="M12 20S3.5 14.8 3.5 9A4.5 4.5 0 0 1 12 7a4.5 4.5 0 0 1 8.5 2C20.5 14.8 12 20 12 20z"/>',
  undo: '<path d="M4 9h10a5.5 5.5 0 0 1 0 11H8"/><path d="M8 4.5 3.5 9 8 13.5"/>',
  log: '<path d="M6 3v7a2.5 2.5 0 0 0 5 0V3M8.5 12.5V21M17.5 21v-7H15V7c0-2.5 1.2-4 2.5-4z"/>',
  pen: '<path d="M4 20l1-4.5L16.5 4 20 7.5 8.5 19z"/>', clock: '<circle cx="12" cy="13" r="7.5"/><path d="M12 9v4l2.5 2M9.5 2.5h5"/>',
  shuf: '<path d="M3.5 7H7l10 10h3.5M3.5 17H7l2.5-2.5M14.5 9.5 17 7h3.5M18 4.5 20.5 7 18 9.5M18 14.5l2.5 2.5-2.5 2.5"/>',
  list: '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/>', file: '<path d="M6 3h8l4 4v14H6zM14 3v4h4"/>',
  gift: '<path d="M4 9h16v4H4zM5.5 13v7h13v-7M12 9v11M12 9C9 9 7.5 7.5 8 6s3.5-1 4 3c.5-4 3.5-4.5 4-3s-1 3-4 3z"/>',
};
const ic = (n, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n]}</svg>`;
const phone = () => matchMedia("(max-width: 767.98px)").matches;   // the breakpoint in style.css
// A "…" button and its menu: <button data-menu> followed by <div class="menu" popover>. The browser opens and closes
// it (Escape, a tap outside, focus back to the button); here it only gets its place. On a phone the CSS makes it a sheet.
const menuButton = (label, cls = "", id = "") => `<button type="button" class="more ${cls}"${id ? ` id="${id}"` : ""} data-menu title="More" aria-label="${esc(label)}">${ic("dots")}</button>`;
const bindMenus = (root) => $$("[data-menu]", root).forEach((b) => { b.popoverTargetElement = b.nextElementSibling; });
const closeMenus = () => $$(".menu:popover-open").forEach((m) => m.hidePopover());
document.addEventListener("beforetoggle", (e) => {
  const m = e.target;
  if (e.newState !== "open" || !m.matches(".menu")) return;
  const r = (m.id === "nav" ? $("#menu-btn") : m.previousElementSibling).getBoundingClientRect(), up = r.bottom > innerHeight * .6;
  m.style.setProperty("--right", `${Math.max(8, document.documentElement.clientWidth - r.right)}px`);
  m.style.setProperty("--top", up ? "auto" : `${r.bottom + 6}px`);
  m.style.setProperty("--bottom", up ? `${innerHeight - r.top + 6}px` : "auto");
}, true);
// A pick closes the menu before it acts, so a dialog it opens gives focus back to the "…" button.
document.addEventListener("click", (e) => { if (e.target.closest(".menu:popover-open :is(a, button)")) closeMenus(); }, true);

/* ---------- nav / router ---------- */
const NAV_ICONS = { Catalog: "book", Photos: "cam", Cook: "pot", Add: "plus", Wanted: "tag", Stats: "chart", More: "dots", Edit: "pen", "Sign in": "key" };
function renderNav(route) {
  const items = ADMIN
    ? [["#/", "Catalog"], ["#/photos", "Photos"], ["#/cook", "Cook"], ["#/add", "Add"], ["#/wanted", "Wanted"], ["#/stats", "Stats"], ["#/more", "More"]]
    : [["#/", "Catalog"], ["#/photos", "Photos"]].concat(S.editor ? [["/admin#/", "Edit"]] : [["/admin#/", "Sign in"]]);
  $("#nav").innerHTML = items.map(([h, t]) => {
    const on = h === "#/" ? route === "" || route.startsWith("book/") : h.startsWith("#/") && route.startsWith(h.slice(2));
    return `<a href="${h}" class="${on ? "on" : ""}"${on ? ' aria-current="page"' : ""}>${ic(NAV_ICONS[t])}${t}</a>`;
  }).join("");
  if (!ADMIN) $$("#nav a[href^='/admin']").forEach((a) => a.onclick = () => {   // coming back signed in: ask again
    try { sessionStorage.removeItem(EDITOR_KEY); } catch { /* ignore */ }
  });
  const slot = $("#ask-slot");
  const ask = ADMIN ? S.features && S.features.ask : S.askPublic;
  slot.innerHTML = ask   // on the public view this is a plain link into the editor, where Ask lives
    ? `<a id="ask-top" href="${ADMIN ? "#/ask" : "/admin#/ask"}" class="${$("#askp").open ? "on" : ""}" title="Ask about your cookbooks">${ic("chat")}Ask</a>` : "";
  if (ask && ADMIN) $("#ask-top").onclick = (e) => { if (e.ctrlKey || e.metaKey || e.shiftKey) return; e.preventDefault(); openAsk(); };
}

/* ---------- the rail: what do you have? ---------- */
// The facets and the ingredient list, each fetched once and shared by the rail and the views (saves set S.facets to null).
const once = (key, get) => S[key] ? Promise.resolve(S[key]) : (once[key] ||= get().then((v) => (S[key] = v)).finally(() => { once[key] = null; }));
const loadFacets = () => once("facets", () => api("facets"));
const loadIngredients = () => once("ingredients", () => api("ingredients").then((r) => r.ingredients.filter((i) => i.n && !i.hint), () => []));
const ingButtons = () => S.ingredients.map((i) =>
  `<button type="button" class="ing ${i.name === S.ingredient ? "on" : ""}" data-ing="${esc(i.name)}" aria-pressed="${i.name === S.ingredient}">${esc(i.name)} <span>${i.n.toLocaleString()}</span></button>`).join("");
// System, Light or Dark (theme.js does the work), in the footer and on More.
const themeHTML = () => `<div class="seg themes" role="group" aria-label="Colors">${[["system", "System"], ["light", "Light"], ["dark", "Dark"]].map(([k, t]) =>
  `<button type="button" data-pick-theme="${k}" aria-pressed="${theme.get() === k}" class="${theme.get() === k ? "on" : ""}">${t}</button>`).join("")}</div>`;
document.addEventListener("click", (e) => { const b = e.target.closest("[data-pick-theme]"); if (b) theme.set(b.dataset.pickTheme); });
document.addEventListener("themechange", () => $$("[data-pick-theme]").forEach((b) => {
  const on = b.dataset.pickTheme === theme.get();
  b.classList.toggle("on", on); b.setAttribute("aria-pressed", on);
}));
const footText = () => `${S.facets.stats.books} cookbooks · ${S.facets.stats.recipes.toLocaleString()} recipes indexed`;
// Beside every page but Cook (which puts its own form here) and the recipe page (which has no rail).
async function renderRail(screen) {
  const el = $("#rail");
  if (screen !== "page") { el.innerHTML = ""; return; }
  try { await Promise.all([loadFacets(), loadIngredients()]); } catch { return; }   // the page itself says what went wrong
  if (!document.body.classList.contains("s-page")) return;
  el.innerHTML = `${S.ingredients.length ? `<h2 class="gt">What do you have?</h2><div class="inglist" role="group" aria-label="Recipes by ingredient">${ingButtons()}</div>` : ""}<div class="foot">${footText()}${themeHTML()}</div>`;
}
document.addEventListener("click", (e) => {
  const b = e.target.closest(".ing[data-ing]");
  if (!b) return;
  if ($("#pills")) { S.ingredient = S.ingredient === b.dataset.ing ? "" : b.dataset.ing; S.reload(); window.scrollTo(0, 0); return; }
  Object.assign(S, { q: "", cuisine: "", tag: "", location_id: "", digital: "", ingredient: b.dataset.ing });   // from another page: a new search
  location.hash = "#/";
});
// Every book in the collection by id, for the cover and shelf beside a group of recipes.
const loadBooks = () => S.books ? Promise.resolve(S.books) : api("books").then((r) => (S.books = new Map(r.books.map((b) => [b.id, b]))), () => new Map());
// The layout is the class on body, and until there is one style.css keeps the panel unpainted. A first load of a
// recipe address leaves it off until the recipe is here, since an index-only recipe goes to its book instead.
let shown = false;
function show(screen) { shown = true; document.body.className = "s-" + screen; }
// Scrolls so that `el` is `top` px down the window. Cards off the screen have only an estimated height until they are
// drawn, so it looks again over the next few frames.
function putAt(el, top, frames = 5) {
  if (!el.isConnected) return;
  const off = el.getBoundingClientRect().top - (typeof top === "function" ? top() : top);
  if (Math.abs(off) > 1) window.scrollBy(0, off);
  if (frames > 1) requestAnimationFrame(() => putAt(el, top, frames - 1));
}
async function route() {
  const at = location.hash;
  const hash = location.hash.replace(/^#\/?/, "");
  const cut = hash.indexOf("?");   // everything after the first "?", so an unencoded ?return=…?x=1 stays whole
  const path = cut < 0 ? hash : hash.slice(0, cut), qs = cut < 0 ? "" : hash.slice(cut + 1);
  const screen = path === "cook" ? "cook" : /^recipe\/[0-9a-f]{32}$/.test(path) ? "recipe" : "page";
  if (path === "" || path === "cook") S.from = path;   // where a book's back link goes
  if (!/^(book|recipe)\//.test(path)) {   // the catalog and Cook keep your place only while you look at a book or a dish
    if (path !== "cook") S.cook.at = null;
    if (path) S.homeAt = null;
  }
  if (shown || screen !== "recipe") show(screen);
  try {
    closeMenus();
    if ($("#askp").open && path !== "ask" && phone()) $("#askp").close();
    renderNav(path); renderRail(screen);
    if (!S.facets) S.books = null;   // something was saved: fetch the books again too
    S.refocus = null;
    if (S.wake) { S.wake.release().catch(() => {}); S.wake = null; }   // a recipe page's "keep screen on"
    const m = path.match(/^book\/(\d+)(?:\/(edit|index))?$/);
    const u = path.match(/^uid\/([0-9a-f]{32})(?:\/([0-9a-f]{32}))?$/);
    const rr = path.match(/^recipe\/(new|[0-9a-f]{32})(?:\/(edit))?$/);
    window.scrollTo(0, 0);
    if (u) return await uidView(u[1], u[2]);
    if (rr && !ADMIN && (rr[1] === "new" || rr[2])) return location.replace("/admin" + location.hash);  // editing is signed-in
    if (rr && rr[1] === "new") return await recipeEditView(null, new URLSearchParams(qs));
    if (rr && rr[2] === "edit") return await recipeEditView(rr[1], new URLSearchParams(qs));
    if (rr) return await recipeView(rr[1]);
    if (path === "house" && ADMIN) { const h = await api("house"); return location.replace(`#/book/${h.id}`); }
    if (m && m[2] === "edit" && ADMIN) return await editView(+m[1]);
    if (m && m[2] === "index" && ADMIN) return await indexView(+m[1]);
    if (m) return await bookView(+m[1], new URLSearchParams(qs || "").get("recipe"));
    if (path === "photos") return await photosView(new URLSearchParams(qs).get("day"));
    if (path === "add" && ADMIN) return await addView();
    if (path === "try" && ADMIN) return await tryView();
    if (path === "favorites" && ADMIN) return await bestView("favorites");
    if (path === "rated" && ADMIN) return await bestView("rated");
    if (path === "review" && ADMIN) return await reviewView();
    if (path === "more" && ADMIN) return await moreView();
    if (path === "wanted" && ADMIN) return await wantedView();
    if (path === "ask" && ADMIN) {   // Ask is a panel beside the page: its address opens it over the catalog
      history.replaceState(null, "", "#/"); renderNav("");
      openAsk(); return await homeView();
    }
    if (path === "cook" && ADMIN) return await cookView();
    if (path === "stats" && ADMIN) return await statsView();
    if (path === "eyb" && ADMIN) return await eybView();
    if (path === "links" && ADMIN) return await linksView();
    if (path === "changes" && ADMIN) return await changesView(new URLSearchParams(qs));
    if (qs) { const p = new URLSearchParams(qs); for (const k of ["q", "cuisine", "tag", "author", "publisher", "ingredient", "location_id", "digital"]) S[k] = p.get(k) || ""; if (p.get("sort")) S.sort = p.get("sort"); }
    else { S.author = S.publisher = ""; }
    return await homeView();
  } catch (e) {
    view.innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  } finally {
    // Every way out shows the page. Not when the address has changed: another route() is on its way and chooses.
    if (!shown && location.hash === at) show(screen);
  }
}
window.addEventListener("hashchange", (e) => {
  // The recipe editor sets S.dirty: leaving it asks first, and staying puts the old address back without a reload.
  if (S.dirty && !confirm("Leave without saving your changes?")) { history.replaceState(null, "", e.oldURL); return; }
  S.dirty = false; window.onbeforeunload = null;
  if (S.capJob) { discardCapture(S.capJob); S.capJob = null; }   // left the editor without saving a captured recipe
  route();
});
window.addEventListener("pagehide", () => { if (S.capJob) discardCapture(S.capJob, true); });

/* Deep link by stable uid: #/uid/<book uid>[/<recipe uid>] (what Dinner Log stores). Resolves through the
   by-uid API and replaces itself with #/book/<id>[?recipe=<id>], so Back skips it and bookView does the
   scrolling and highlighting. A recipe uid the book doesn't have just opens the book. */
async function uidView(bookUid, recipeUid) {
  let b;
  try { b = await api("books/by-uid/" + bookUid); }
  catch (e) {
    if (e.status !== 404) throw e;
    throw new Error(ADMIN ? "That book isn't in this catalog."
      : "That book isn't in the public catalog. Recipe websites are editor-only: try the same link under /admin.");
  }
  const r = recipeUid && (b.recipes || []).find((x) => x.uid === recipeUid);
  location.replace(`#/book/${b.id}${r ? `?recipe=${r.id}` : ""}`);
}

/* ---------- home ---------- */
const hasPages = (rs) => rs.some((r) => r.page || r.url || r.has_detail);
const NO_PAGES = "No page numbers here. Look recipes up by name in the book's index.";
const pageOrder = (rs) => [...rs].sort((a, b) => (a.page == null) - (b.page == null) || (parseInt(a.page, 10) || 0) - (parseInt(b.page, 10) || 0));
const count = (n, w) => `${n.toLocaleString()} ${w}${n === 1 ? "" : "s"}`;
const locHTML = (b) => b.location_path ? `<div class="loc" title="${esc(b.location_path)}">${ic("pin")}<span>${esc(b.location_path)}</span></div>` : "";
// Off the shelf (editors only: the server sends the status to nobody else).
const awayHTML = (b) => ADMIN && (b.status === "out" || b.status === "loaned")
  ? `<span class="away">${b.status === "out" ? "Off the shelf" : `Loaned${b.loaned_to ? " to " + esc(b.loaned_to) : " out"}`}</span>` : "";
const bookOf = (g) => (S.books && S.books.get(g.id)) || { id: g.id, title: g.title, authors: [] };
const bookHead = (b) => `${coverHTML(b)}<div><h3>${esc(b.title)}</h3>${locHTML(b)}${awayHTML(b)}</div>`;
// Recipes in the server's order, put together by book: its cover and shelf beside the pages.
function groupsHTML(recipes, row, cls = "") {
  const groups = [];
  for (const r of recipes) {
    let g = groups[groups.length - 1];
    if (!g || g.id !== r.book_id) groups.push(g = { id: r.book_id, title: r.book_title, rows: [] });
    g.rows.push(r);
  }
  return `<div class="idx ${cls}">${groups.map((g) => `<section class="grp"><a class="bkc" href="#/book/${g.id}">${bookHead(bookOf(g))}</a>${rowsHTML(g.rows, row)}</section>`).join("")}</div>`;
}
const rowsHTML = (rows, row, tail = "") => `<div class="rows"><ul class="rlist${hasPages(rows) ? "" : " nopg"}">${pageOrder(rows).map(row).join("")}</ul>${hasPages(rows) ? "" : `<p class="quiet">${NO_PAGES}</p>`}${tail}</div>`;
// A search result: the whole row opens the recipe, or its book at that recipe.
const resultRow = (r) => `<li class="go"><div class="rn"><a class="cov" href="${r.has_detail ? `#/recipe/${esc(r.uid)}` : `#/book/${r.book_id}?recipe=${r.id}`}">${r.heading ? `<span class="rh">${esc(r.heading)} · </span>` : ""}${esc(r.name)}</a></div>
  ${whereHTML(r)}</li>`;
const bookCard = (b) => {
  const line = [digitalBadge(b), ADMIN && b.rating != null ? `<span class="rated" title="${starLabel(b.rating)}">${ic("star")}${num(b.rating)}</span>` : "", progressHTML(b)].join("");
  return `<a class="card" href="#/book/${b.id}"><div class="stage">${coverHTML(b)}${awayHTML(b)}</div>
    <div class="ttl">${esc(b.title)}</div><div class="by">${esc(byline(b))}</div>${locHTML(b)}${line ? `<div class="ed">${line}</div>` : ""}</a>`;
};
/* The ranges of letters under a long list of books ("A", "B–C", "D–F"), on a phone or tablet: as many as fit in one row,
   with about as many books in each. `books` are in the order shown. */
function lettersOf(books, sort) {
  let last = "";
  const runs = [];
  books.forEach((b, i) => {   // the letter each book is sorted under, as in list_books() in app.py
    const name = sort === "title" ? b.title.replace(/^(the|a|an)\s+/i, "") : ((b.authors || [])[0] || "").split(/\s+/).pop();
    const l = (fold(name).match(/^[a-z]/) || [last])[0].toUpperCase();   // no letter (660 Curries, no author): with its neighbours
    if (!runs.length || (l !== last && last)) runs.push({ from: l, to: l, at: i, n: 0 });
    const r = runs[runs.length - 1];
    r.from = r.from || l; r.to = l; r.n++; last = l;
  });
  return runs;
}
function mergeLetters(runs, most) {
  const out = runs.map((r) => ({ ...r }));
  while (out.length > most) {
    let k = 0;
    for (let i = 1; i < out.length - 1; i++) if (out[i].n + out[i + 1].n < out[k].n + out[k + 1].n) k = i;
    out[k].to = out[k + 1].to; out[k].n += out[k + 1].n; out.splice(k + 1, 1);
  }
  return out;
}
let letters = null;   // the row on the page now: { stop() }
function drawLetters(nav, books, sort) {
  if (letters) letters.stop();
  letters = null;
  const runs = books.length >= 40 && (sort === "author" || sort === "title") ? lettersOf(books, sort) : [];
  nav.hidden = runs.length < 3;
  if (nav.hidden) return;
  nav.setAttribute("aria-label", sort === "title" ? "Jump to a title" : "Jump to an author");
  const seg = $(".seg", nav), cards = $$("#grid .card"), line = () => $(".strip").getBoundingClientRect().bottom + 10;
  let parts = [], held = 0, due = false;
  const mark = (i) => $$("button", seg).forEach((b, n) => { b.classList.toggle("on", n === i); if (n === i) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current"); });
  const look = () => {
    due = false;
    if (!nav.isConnected || !parts.length || Date.now() < held) return;
    const y = line() + 12;
    let i = parts.length - 1;
    if (window.innerHeight + window.scrollY < document.documentElement.scrollHeight - 2) while (i > 0 && cards[parts[i].at].getBoundingClientRect().top > y) i--;
    mark(i);
  };
  const fit = () => {
    if (!nav.isConnected) return;   // the page changed
    const most = Math.floor((nav.clientWidth - parseFloat(getComputedStyle(nav).paddingLeft) * 2 - 6) / 46);   // 44px each, 2px apart
    if (most < 3) { parts = []; return; }   // not shown at this size
    const next = mergeLetters(runs, most);
    if (next.length === parts.length) return;
    parts = next;
    seg.innerHTML = parts.map((r) => `<button type="button" aria-label="${r.from === r.to ? r.from : `${r.from} to ${r.to}`}">${r.from === r.to ? r.from : `${r.from}–${r.to}`}</button>`).join("");
    look();
  };
  seg.onclick = (e) => {
    const i = $$("button", seg).indexOf(e.target.closest("button"));
    if (i < 0) return;
    held = Date.now() + 250; mark(i);
    if (i) putAt(cards[parts[i].at], line); else window.scrollTo(0, 0);
    if (!e.detail) cards[parts[i].at].focus({ preventScroll: true });   // from the keyboard, focus goes along
  };
  const onScroll = () => { if (!nav.isConnected) letters && letters.stop(); else if (!due) { due = true; requestAnimationFrame(look); } };
  const size = new ResizeObserver(fit);
  letters = { stop() { size.disconnect(); window.removeEventListener("scroll", onScroll); } };
  window.addEventListener("scroll", onScroll, { passive: true });
  size.observe(nav); fit();
}
const SORTS = [["author", "By author"], ["title", "By title"], ["added", "Recently added"]].concat(ADMIN ? [["cooked", "Most cooked"], ["rating", "Top rated"]] : []);
async function homeView() {
  const [f] = await Promise.all([loadFacets(), loadIngredients()]);
  // Only shelves that hold books: the editor's list also has empty ones (for the picker), and a filter for those is a dead end.
  const shelves = (f.locations || []).filter((l) => l.n > 0);
  if (S.location_id && !shelves.some((l) => String(l.id) === String(S.location_id))) S.location_id = "";   // a stale link or bookmark
  view.innerHTML = `<h1 class="vh">Catalog</h1>
    <div class="strip"><label class="search big">${ic("search")}<input id="q" type="search" enterkeyhint="search" placeholder="Search books, authors, recipes…" value="${esc(S.q)}" autocomplete="off" aria-label="Search"></label></div>
    <div class="ingchips" role="group" aria-label="Recipes by ingredient">${ingButtons()}</div>
    <div class="pills" id="pills" role="group" aria-label="Filters"></div>
    <p class="summary" id="summary" role="status"></p>
    <div id="recipes"></div>
    <div class="shelf"><nav class="az" id="az" hidden><div class="seg"></div></nav><div class="grid" id="grid"></div></div>
    <footer class="foot wait">${footText()}${themeHTML()}</footer>`;   // shown once the first answer is drawn: a phone would see it jump up and down
  // The filters: each pill is a real <select> lying over its own label, with an × once it is set.
  const drawPills = () => {
    const had = document.activeElement && document.activeElement.closest("#pills") ? document.activeElement.id : "";
    const clear = (k, label) => `<button type="button" class="clr" data-clear="${k}" aria-label="Remove filter: ${esc(label)}">${ic("x")}</button>`;
    const set = (k, label, v, aria = v) => S[k] ? `<span class="fp"><span class="lb">${label}<span class="v">${esc(v)}</span></span>${clear(k, aria)}</span>` : "";
    const pick = (k, label, opts) => {   // opts: [value, text in the list, text on the pill]
      const cur = opts.find((o) => String(o[0]) === String(S[k]));
      return `<span class="fp"><label class="lb">${label}${cur ? `<span class="v">${esc(cur[2])}</span>` : ic("down")}<select id="${k}" aria-label="${label}"><option value="">${label}: any</option>${opts.map((o) =>
        `<option value="${esc(o[0])}" ${o === cur ? "selected" : ""}>${esc(o[1])}</option>`).join("")}</select></label>${cur ? clear(k, cur[2]) : ""}</span>`;
    };
    const named = (arr) => arr.map((x) => [x.name, `${x.name} (${x.n})`, x.name]);
    const sort = SORTS.find((x) => x[0] === S.sort) || SORTS[0], uses = S.ingredient.toLowerCase();
    $("#pills").innerHTML = set("ingredient", "Uses", uses, "uses " + uses) + set("author", "Author", S.author) + set("publisher", "Publisher", S.publisher)
      + pick("cuisine", "Cuisine", named(f.cuisines)) + pick("tag", "Tag", named(f.tags))
      + (shelves.length ? pick("location_id", "Location", shelves.map((l) => [l.id, "\u00a0\u00a0".repeat(l.depth) + `${l.name} (${l.n})`, l.name])) : "")
      + (ADMIN ? pick("digital", "Digital copy", [["any", "Any digital copy", "Any"], ...Object.entries(DIGITAL).map(([k, t]) => [k, t, t])]) : "")
      + `<span class="fp srt"><label class="lb"><span class="v">${sort[1]}</span>${ic("down")}<select id="sort" aria-label="Sort">${SORTS.map(([k, t]) => `<option value="${k}" ${k === sort[0] ? "selected" : ""}>${t}</option>`).join("")}</select></label></span>`;
    $$("#pills select").forEach((el) => el.onchange = () => { S[el.id] = el.value; load(); });
    $$("#pills [data-clear]").forEach((b) => b.onclick = () => {
      S[b.dataset.clear] = "";
      if (location.hash.includes("?")) history.replaceState(null, "", "#/");
      load(); $("#q").focus();
    });
    if (had && $("#" + had)) $("#" + had).focus();
  };
  let loadSeq = 0, shown = "", listed = 0;   // the filters of the list on the page, and how many recipes it has
  const load = async (at) => {
    const seq = ++loadSeq;
    drawPills();
    $$(".ing").forEach((x) => { const on = x.dataset.ing === S.ingredient; x.classList.toggle("on", on); x.setAttribute("aria-pressed", on); });
    const p = new URLSearchParams();
    for (const k of ["q", "cuisine", "tag", "author", "publisher", "location_id", "ingredient"]) if (S[k]) p.set(k, S[k]);
    if (ADMIN && S.digital) p.set("digital", S.digital);
    const all = ![...p].length;   // no filter: this answer is the whole collection
    p.set("sort", S.sort);
    if (at && at.key !== p.toString()) at = null;   // another list than the one you left
    const rp = new URLSearchParams({ limit: at ? Math.min(Math.max(at.n, 60), 500) : 60 });
    for (const k of ["q", "cuisine", "tag", "publisher", "location_id", "ingredient"]) if (S[k]) rp.set(k, S[k]);
    const wantRecipes = S.q.trim().length >= 2 || S.ingredient;
    // With an ingredient picked, start from the books that have it and how many recipes each; open one to list them.
    const byBook = !!S.ingredient, none = { recipes: [], books: [], count: 0 };
    const [bk, per, rc] = await Promise.all([
      api("books?" + p),
      wantRecipes ? api("recipes/books?" + rp) : none,
      wantRecipes && !byBook ? api("recipes?" + rp) : none,
      wantRecipes ? loadBooks() : null,
    ]);
    if (seq !== loadSeq || !$("#summary")) return;
    if (all) S.books = new Map(bk.books.map((b) => [b.id, b]));
    const total = byBook ? per.count : rc.count;
    const nb = bk.books.length === bk.total ? count(bk.total, "book") : bk.books.length ? `${bk.books.length} of ${count(bk.total, "book")}` : "";
    shown = p.toString();
    $("#summary").textContent = total ? `${count(total, "recipe")} in ${count(per.books.length, "book")}` : nb || "No matches";
    // Books named for the search come after its recipes, which can be a long way down.
    if (total && !byBook && bk.books.length) {
      $("#summary").insertAdjacentHTML("beforeend", ` · <button type="button" class="link">${count(bk.books.length, "matching book")}</button>`);
      $("#summary button").onclick = () => { const h = $("#books"); putAt(h, () => $(".strip").getBoundingClientRect().bottom + 14); h.focus({ preventScroll: true }); };
    }
    const box = $("#recipes");
    if (byBook) {
      const ing = esc(S.ingredient.toLowerCase());
      box.innerHTML = total ? `<h2 class="vh">Recipes using ${ing}</h2>
        <div class="idx bookrecs">${per.books.map((b) => `<details class="grp" data-id="${b.id}"><summary class="bkc">${bookHead(bookOf(b))}<span class="n">${count(b.n, "recipe")}</span>${ic("down", "chev")}</summary></details>`).join("")}</div>`
        : `<div class="empty">${ic("search")}No ${ing} recipes match.</div>`;
      await Promise.all($$(".bookrecs details").map((d, i) => {
        const fill = async () => {
          if (d.dataset.loaded) return;
          d.dataset.loaded = "1";
          const q = new URLSearchParams(rp); q.set("book", d.dataset.id); q.set("limit", 500);
          try {
            const { recipes } = await api("recipes?" + q);
            d.insertAdjacentHTML("beforeend", rowsHTML(recipes, resultRow, `<a class="btn open" href="#/book/${d.dataset.id}">Open the book ${ic("right")}</a>`));
          } catch (err) { delete d.dataset.loaded; toast(err.message); }
        };
        d.addEventListener("toggle", () => d.open && fill());
        d.open = at ? at.open.includes(d.dataset.id) : !i;
        return d.open && fill();
      }));
      if (seq !== loadSeq || !box.isConnected) return;
    } else {
      const found = [...rc.recipes];
      const draw = () => {
        const left = found.length < total, named = rc.titled || 0, rest = found.slice(named);
        listed = found.length;
        // The dishes named for the search, then the ones that match some other way (a tag, or only some of the words).
        box.innerHTML = `<h2 class="vh">Recipes</h2>${named ? groupsHTML(found.slice(0, named), resultRow) : ""}
          ${named && rest.length ? `<div class="section-h"><h2>Other matches <span class="muted small">${(total - named).toLocaleString()}</span></h2></div>` : ""}${rest.length ? groupsHTML(rest, resultRow) : ""}
          ${left ? `<div class="morebar"><span class="muted" id="rcount">Showing ${found.length.toLocaleString()} of ${total.toLocaleString()}</span><button type="button" id="more">Show more</button></div>` : ""}`;
        if (left) $("#more").onclick = () => busy($("#more"), async () => {
          rp.set("offset", found.length); rp.set("limit", 200);
          const next = (await api("recipes?" + rp)).recipes;
          if (seq !== loadSeq || !next.length) return;
          found.push(...next); draw();
        });
      };
      if (total) draw(); else box.innerHTML = "";
    }
    if (total && bk.books.length) box.insertAdjacentHTML("beforeend", `<div class="section-h"><h2 id="books" tabindex="-1">Books <span class="muted small">${bk.books.length}</span></h2></div>`);
    $("#grid").innerHTML = bk.books.length ? bk.books.map(bookCard).join("")
      : (total || byBook ? "" : `<div class="empty">${ic("search")}Nothing matches.${ADMIN && S.features && S.features.ask && S.q ? ` <a id="ask-instead" class="btn primary" href="#/ask">Ask instead</a>` : ""}</div>`);
    drawLetters($("#az"), total ? [] : bk.books, S.sort);
    // A keyword search is a new topic: start a fresh thread, unless a question is still being answered.
    if ($("#ask-instead")) $("#ask-instead").onclick = (e) => {
      e.preventDefault();
      if (!S.askBusy) { S.askThread = []; S.askLeft = ASK_MAX; S.askErr = ""; }
      S.askDraft = S.q; openAsk();
    };
  };
  S.reload = () => load().catch((e) => toast(e.message));
  // The search stays in reach down the page, so a new one starts its results at the top.
  $("#q").addEventListener("input", debounce((e) => { S.q = e.target.value; if ($("#pills")) { window.scrollTo(0, 0); S.reload(); } }, 220));
  $("#q").onkeydown = (e) => { if (e.key === "Enter" && phone()) e.target.blur(); };   // puts the keyboard away
  // Back from a book or a dish: the same list, at the same place.
  $$("#recipes, .shelf").forEach((el) => el.addEventListener("click", (e) => {
    const a = e.target.closest("a[href]");
    if (a) S.homeAt = { key: shown, href: a.getAttribute("href"), top: a.getBoundingClientRect().top, n: listed, open: $$(".bookrecs details[open]").map((d) => d.dataset.id) };
  }));
  const at = S.homeAt; S.homeAt = null;
  let back = null;
  try {
    await load(at);
    back = at && at.key === shown && $$("#recipes a[href], .shelf a[href]").find((a) => a.getAttribute("href") === at.href);
    if (back) { putAt(back, at.top); back.focus({ preventScroll: true }); }
  }
  catch (e) { const sum = view.querySelector("#summary"); if (sum) sum.textContent = e.message; }   // the page stays usable: the search and the footer are still there
  finally { const foot = view.querySelector("footer.foot"); if (foot) foot.classList.remove("wait"); }
  if (!back && !S.q && !$("#askp").open && !/Mobi|Android/.test(navigator.userAgent)) $("#q").focus();
}

/* ---------- book ---------- */
// books.digital: the file we hold a copy of (editors only: the server sends it to nobody else).
const DIGITAL = { pdf: "PDF", epub: "EPUB", kindle: "Kindle" };
const digitalBadge = (b) => ADMIN && DIGITAL[b.digital] ? `<span class="dig" title="We have a digital copy: ${DIGITAL[b.digital]}">${DIGITAL[b.digital]}</span>` : "";
const STATUS = { owned: "On the shelf", out: "Off the shelf", loaned: "Loaned out", gone: "No longer owned", wanted: "Want to buy" };
const fmtDay = (d) => { if (!d) return ""; const t = new Date(d + "T12:00:00"); return isNaN(t) ? d : t.toLocaleDateString(undefined, { month: "short", day: "numeric", year: t.getFullYear() === new Date().getFullYear() ? undefined : "numeric" }); };
// A last-cooked date for the screen: the range ("2–5 yrs ago") when the latest cooking is a remembered one (the server sends
// it beside the date; the date behind it is only an approximation and is never shown), else the day.
const lastText = (day, label) => label || fmtDay(day);
// Same folding as the server's fold(): "creme" finds "Crème", "oeufs" finds "Œufs".
const FOLD_EXTRA = { æ: "ae", œ: "oe", ø: "o", ł: "l", đ: "d", ð: "d", þ: "th", ı: "i", ß: "ss" };
const fold = (s) => (s || "").toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").replace(/[æœøłđðþıß]/g, (c) => FOLD_EXTRA[c]);
const num = (x) => (+x % 1 ? (+x).toFixed(1) : String(Math.round(+x)));
// Ratings, of books and of recipes: 0.5–10 stars in half stars.
const starLabel = (v) => v == null ? "Not rated" : `${num(v)} star${v === 1 ? "" : "s"}`;
const sliderHTML = (label) => `<span class="stars" role="slider" tabindex="0" aria-label="${esc(label)}" aria-valuemin="0" aria-valuemax="10"><i></i></span>`;
// Makes the .stars slider, .ratev text and .clear button inside `el` work. Every change is saved at once; changes made
// while a save is on its way wait for it, and only the last of them is sent. `avg` gives a number to show, muted, while
// there is no rating; `none` is the text when there is nothing to show. refresh() redraws after that average changed.
function rateWidget(el, value, save, { avg = () => null, none = "Not rated" } = {}) {
  const stars = $(".stars", el), txt = $(".ratev", el), clear = $(".clear", el);
  let want = value, saving = false, down = false;
  const show = (v) => {
    const a = v == null ? avg() : null;
    stars.classList.toggle("avg", a != null);
    $("i", stars).style.setProperty("--v", (v ?? a ?? 0) * 10 + "%");
    txt.textContent = v != null ? num(v) : a != null ? `${num(a)} avg` : none;
    stars.setAttribute("aria-valuenow", v ?? 0);
    stars.setAttribute("aria-valuetext", a != null ? `Not rated, ${num(a)} on average` : starLabel(v));
    clear.hidden = v == null;
  };
  const set = async (v) => {
    want = v; show(v);
    if (saving) return;
    saving = true;
    try { while (want !== value) { const v1 = want; await save(v1); value = v1; } }
    catch (err) { toast(err.message); want = value; }
    finally { saving = false; if (!down) show(want); }
  };
  // Left half of a star = half star, right half = whole star. Set where the finger or button lifts, so sliding along the
  // stars works; a touch that turns into a scroll is cancelled by the browser and sets nothing.
  const at = (e) => { const r = stars.getBoundingClientRect(); return Math.min(10, Math.max(0.5, Math.ceil((e.clientX - r.left) / r.width * 20) / 2)); };
  stars.onpointerdown = (e) => { if (e.button) return; down = true; stars.setPointerCapture(e.pointerId); show(at(e)); };
  stars.onpointermove = (e) => show(at(e));
  stars.onpointerup = (e) => { if (down) { down = false; set(at(e)); } };
  stars.onpointercancel = () => { down = false; show(want); };
  stars.onpointerleave = () => { if (!down) show(want); };
  stars.onkeydown = (e) => {
    const step = { ArrowRight: 0.5, ArrowUp: 0.5, ArrowLeft: -0.5, ArrowDown: -0.5 }[e.key];
    if (step) set(Math.min(10, Math.max(0.5, (want ?? Math.round((avg() ?? 0) * 2) / 2) + step)));
    else if (e.key === "Home") set(0.5);
    else if (e.key === "End") set(10);
    else if (e.key === "Delete" || e.key === "Backspace") set(null);
    else return;
    e.preventDefault();
  };
  clear.onclick = () => { set(null); stars.focus(); };
  show(value);
  return { refresh: () => { if (!down) show(want); } };
}
// "12 made". Editors only: the server sends made_count to nobody else, and only for cookbooks. No total beside it, on purpose.
const progressHTML = (b) => ADMIN && b.made_count != null && b.recipe_count
  ? `<span class="prog"><span class="pt">${b.made_count} made</span></span>` : "";
// Where to find a recipe: the page in the book, or a link for one saved from a website.
const whereHTML = (r) => r.url ? `<a class="pg web" href="${esc(r.url)}" target="_blank" rel="noopener" title="Open the recipe on ${esc(r.book_title || S.bookTitle || "the site")}">Open ↗</a>`
  : r.has_detail ? `<a class="pg house" href="#/recipe/${esc(r.uid)}">Recipe →</a>`   // a house recipe: its own page
  : `<span class="pg${r.page ? "" : " none"}">${r.page ? "p. " + esc(r.page) : ""}</span>`;
// Stable uids for Dinner Log to store beside the ids (ids are reused after a delete; uids never are).
const uidParams = (r) => [["cookbook_book_uid", r.book_uid || S.bookUid], ["cookbook_recipe_uid", r.uid]]
  .filter(([, v]) => v).map(([k, v]) => `&${k}=${encodeURIComponent(v)}`).join("");
// The two flags on a recipe, each saved on its own: want to try (a star, a to-cook list) and favorite (a heart, a dish we
// trust). They are buttons on the row (class want, fav) and lines in its menu (data-flag), always in step. [field, icon, label]
const FLAGS = { want: ["want_to_try", "star", "Want to try"], fav: ["favorite", "heart", "Favorite"] };
const flagButton = (r, cls) => {
  const [k, icon, label] = FLAGS[cls];
  return `<button type="button" title="${label}" aria-label="${label}: ${esc(r.name)}" aria-pressed="${!!r[k]}" class="flag ${cls} ${r[k] ? "on" : ""}" data-flag="${cls}">${ic(icon)}</button>`;
};
const flagItem = (r, cls) => {
  const [k, icon, label] = FLAGS[cls];
  return `<button type="button" aria-pressed="${!!r[k]}" class="flag ${r[k] ? "on" : ""}" data-flag="${cls}">${ic(icon)}${label}</button>`;
};
function bindFlags(li, r) {
  $$("[data-flag]", li).forEach((b) => b.onclick = () => busy(b, async () => {
    const k = FLAGS[b.dataset.flag][0];
    await api("recipes/" + r.id, { method: "PUT", body: { [k]: !r[k] } });
    r[k] = !r[k];
    $$(`[data-flag="${b.dataset.flag}"]`, li).forEach((x) => { x.classList.toggle("on", !!r[k]); x.setAttribute("aria-pressed", !!r[k]); });
  }));
}
// A row's second line. Cookings (Dinner Log dinners and remembered ones): editors see "made 3× · last Oct 12 · 8/10"
// (average rating); the public view gets only the count, because that is all the server sends it (PUBLIC_RECIPE_COOKED).
// `starred`: the row has its own stars, which show the recipe's rating.
function rowExtras(r, starred) {
  const extra = [];
  if (r.cooked_count) extra.push(`<span class="cooked">made ${r.cooked_count}×${ADMIN && r.cooked_last ? ` · last ${lastText(r.cooked_last, r.cooked_last_label)}` : ""}${ADMIN && r.cooked_avg != null ? ` · <span class="rating">${num(r.cooked_avg)}/10</span>` : ""}</span>`);
  if (ADMIN && r.rating != null && !starred) extra.push(`${r.cooked_count ? "our rating " : ""}<span class="rating">${num(r.rating)}/10</span>`);
  if (ADMIN && r.last_made) extra.push(`made ${fmtDay(r.last_made)}`);
  if (ADMIN && r.notes) extra.push(esc(r.notes));
  return extra;
}
// `strip`: with the stars and the cooked-before ranges under the name (a book's page). Without it (Ask's answers) the
// row's menu opens them.
function recipeRow(r, strip) {
  const extra = rowExtras(r, strip);
  const nph = (S.bookPhotos || []).filter((p) => p.recipe_id === r.id).length;
  return `<li data-id="${r.id}"${r.made != null ? ` data-made="${r.made ? 1 : 0}"` : ""}><div class="rn">${r.heading ? `<span class="rh">${esc(r.heading)} · </span>` : ""}${esc(r.name)}
    ${extra.length ? `<div class="extra">${extra.join(" · ")}</div>` : ""}</div>
    ${whereHTML(r)}
    ${ADMIN ? `<span class="acts">${flagButton(r, "want")}${flagButton(r, "fav")}${menuButton("More for " + r.name)}
      <div class="menu" popover><h2>${esc(r.name)}</h2>${S.features && S.features.dinnerlog_url && S.bookTitle ? `<a class="log" target="_blank" rel="noopener"
        href="${esc(S.features.dinnerlog_url)}/new?source_type=${r.has_detail ? "original" : "cookbook"}&source_title=${encodeURIComponent(S.bookTitle)}&source_detail=${encodeURIComponent(r.page || r.url || "")}&cookbook_book_id=${r.book_id}&cookbook_recipe_id=${r.id}${uidParams(r)}&name=${encodeURIComponent(r.heading && r.name[0] === r.name[0].toLowerCase() ? r.heading + ", " + r.name : r.name)}">${ic("log")}Log in Dinner Log</a>` : ""}
        ${strip ? "" : `<button type="button" aria-expanded="false" class="mb">${ic("star")}Rate or mark as cooked</button>`}
        ${flagItem(r, "want")}${flagItem(r, "fav")}
        <button type="button" class="pho">${ic("cam")}${nph ? `Photos (${nph})` : "Add photos"}</button>
        <button type="button" class="edit">${ic("pen")}Edit</button></div></span>${strip ? stripHTML(r) : ""}` : ""}</li>`;
}
/* ---------- a recipe row's stars, and cooked before: cookings from before Dinner Log, with a rough range for when ---------- */
// One tap each, saved at once. The stars rate the recipe overall; until it has a rating they show the average of its
// cookings, muted. A range is lit when the recipe has a remembered cooking that falls in it today: a tap adds one, or
// takes the newest in that range away, so "5–10 years ago, and again this year" is two taps. Dinner Log dinners aren't
// shown here (the made line counts them). [range, on the button, in words]
const CK_WHEN = [["past_year", "<1y", "in the past year"], ["1_2_years", "1–2y", "1–2 years ago"], ["2_5_years", "2–5y", "2–5 years ago"],
  ["5_10_years", "5–10y", "5–10 years ago"], ["over_10_years", "10+y", "over 10 years ago"], ["unknown", "?", "don't know when"]];
const stripHTML = (r) => `<div class="rs">
    <div class="rate">${sliderHTML("Rating: " + r.name)}<span class="rend"><span class="ratev muted"></span>
      <button type="button" class="link clear" title="Clear the rating" aria-label="Clear the rating" hidden>${ic("x")}</button></span></div>
    <div class="ck" role="group" aria-label="${esc("Cooked before: " + r.name)}"><span class="ckl" aria-hidden="true">Cooked</span>${CK_WHEN.map(([k, t, words]) =>
      `<button type="button" class="ckb" data-when="${k}" aria-pressed="false" title="Cooked ${words}" aria-label="Cooked ${words}">${esc(t)}</button>`).join("")}</div></div>`;
// The routes answer a missing recipe or entry with a plain 404 page, so api() has no message from the server for it.
const mbApi = (path, opts, gone) => api(path, opts).catch((e) => { if (e.status === 404) e.message = gone; throw e; });
const MB_GONE = "This recipe has been deleted. Reload the page to see the book as it is now.";
const MB_ENTRY_GONE = "That one is already gone, or the recipe was deleted. Reload the page to see it as it is now.";
// The row's second line, drawn again.
function drawExtras(li, r) {
  const rn = $(".rn", li), html = rowExtras(r, !!$(":scope > .rs", li)).join(" · ");
  let ex = $(":scope > .extra", rn);
  if (!html) { if (ex) ex.remove(); }
  else if (ex) ex.innerHTML = html;
  else { ex = document.createElement("div"); ex.className = "extra"; ex.innerHTML = html; rn.append(ex); }
}
function bindStrip(li, r) {
  const rs = $(":scope > .rs", li);
  if (!rs) return;
  const base = `recipes/${r.id}/made-before`;
  const rate = rateWidget($(".rate", rs), r.rating ?? null, async (v) => {
    await mbApi("recipes/" + r.id, { method: "PUT", body: { rating: v } }, MB_GONE);
    r.rating = v;
  }, { avg: () => r.cooked_avg ?? null, none: "" });
  const draw = () => $$(".ckb", rs).forEach((b) => {
    const n = (r.made_before || []).filter((e) => e.range === b.dataset.when).length;
    const [, text, words] = CK_WHEN.find(([k]) => k === b.dataset.when);
    b.classList.toggle("on", n > 0); b.setAttribute("aria-pressed", n > 0);
    b.textContent = n > 1 ? `${text} ×${n}` : text;
    b.setAttribute("aria-label", `Cooked ${words}${n > 1 ? `, ${n} times` : ""}`);
  });
  // What the server says now, after a change: the ranges, the made line, data-made (the Made filter) and the average.
  const took = ({ entries, recipe: line }) => {
    r.made_before = entries;
    Object.assign(r, { cooked_count: line.cooked_count, cooked_avg: line.cooked_avg, cooked_last: line.cooked_last,
      cooked_last_label: line.cooked_last_label, made: line.made });
    if (li.dataset.made != null) li.dataset.made = line.made ? "1" : "0";
    drawExtras(li, r); rate.refresh(); draw();
  };
  const toggle = async (when) => {
    const mine = (r.made_before || []).find((e) => e.range === when);   // newest first
    try {
      took(mine ? await mbApi(`${base}/${mine.id}`, { method: "DELETE" }, MB_ENTRY_GONE)
        : await mbApi(base, { method: "POST", body: { when } }, MB_GONE));
      if (mine && mine.stars != null) toast(`Removed, with its rating of ${num(mine.stars)}. Undo it in More → Recent changes.`);
    } catch (e) { toast(e.message); }
  };
  let last = Promise.resolve();   // one at a time, so quick taps on two ranges both count
  $$(".ckb", rs).forEach((b) => b.onclick = (e) => {
    if (e.detail > 1) return;     // the second click of a double click would take it straight off again
    last = last.then(() => toggle(b.dataset.when));
  });
  draw();
}
// Ask's rows: "Rate or mark as cooked" in the menu shows the same strip under the row, and hides it again.
function bindMadeBefore(li, r) {
  const btn = $(".mb", li);
  if (!btn) return;
  btn.onclick = () => busy(btn, async () => {
    const open = $(":scope > .rs", li);
    if (open) open.remove();
    else {
      r.made_before = (await mbApi(`recipes/${r.id}/made-before`, {}, MB_GONE)).entries;
      if (!li.isConnected) return;
      li.insertAdjacentHTML("beforeend", stripHTML(r));
      bindStrip(li, r);
    }
    btn.setAttribute("aria-expanded", !open);
    drawExtras(li, r);
  });
}
/* ---------- digital copy: add a PDF or EPUB to a book, and follow the reading of it ---------- */
// The server reads the file in the background (a part takes about a minute), so this page sends it, then polls the
// job. One state per book, kept for as long as the page is open, so that leaving the page and coming back (or the
// book page drawing itself again) neither loses an upload in flight nor starts a second one.
const DIG_MAX = 100 * 1024 * 1024;   // what the server accepts; checked here first so 100 MB aren't sent for nothing
const DIG_POLL_MS = 4000, DIG_POLL_FAILS = 5;
const DIG_TOO_BIG = "That file is over 100 MB, which is too large to upload. Copy it to the server and use the command line instead (README, “Digital cookbooks”).";
const DIG_NOT_A_BOOK = "That isn't a PDF or an EPUB.";
const DIG_AGAIN = "Choose the same file again to read only the parts that are missing.";
const DIGS = {};
const digState = (id) => DIGS[id] || (DIGS[id] = { phase: "idle", tok: 0 });
// The control shows where the server would accept an upload: an ordinary cookbook that isn't wanted, for an editor,
// with the reader switched on (photo_import: an API key is set).
const digCan = (b) => ADMIN && !b.kind && b.status !== "wanted" && !!(S.features && S.features.photo_import);
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
// A finished job found on load is shown only when this page watched it finish, and an old failure can be dismissed
// (for the rest of the session, remembered in sessionStorage where that works): neither nags after a reload.
const digDismissed = (job) => { try { return sessionStorage.getItem("dig-dismissed:" + job) === "1"; } catch { return false; } };
const digDismiss = (job) => { try { sessionStorage.setItem("dig-dismissed:" + job, "1"); } catch { /* fine without it */ } };
// Zeros that say nothing are left out.
function digResult(c) {
  const parts = [`Read ${plural(c.read, "recipe", "recipes")}`];
  const how = [];
  if (c.matched) how.push(`${c.matched} matched to the index`);
  if (c.added) how.push(`${c.added} added as new`);
  if (c.skipped) how.push(`${c.skipped} skipped because you had edited them`);
  const out = [parts[0] + (how.length ? ": " + how.join(", ") : "") + "."];
  if (c.left) out.push(`${plural(c.left, "recipe in this book still has", "recipes in this book still have")} no ingredients or steps.`);
  if (c.incomplete) out.push(`${plural(c.incomplete, "recipe may be", "recipes may be")} cut off where a part of the book ended.`);
  return out;
}
function digDraw(id) {
  const out = $("#dig-status"), btn = $("#dig-btn");
  if (!out || +out.dataset.book !== id) return;
  const st = digState(id), j = st.job;
  let html = "", cls = "digst";
  const bar = (v, max) => max ? `<progress max="${max}" value="${v}"></progress>` : `<progress></progress>`;
  if (st.phase === "sending") {
    html = `<div>Sending ${esc(st.name)}… ${st.pct >= 100 ? "Reading its text…" : st.pct + "%"}</div>${bar(st.pct, 100)}
      <div class="small muted">Keep this page open until the file has been sent.</div>`;
  } else if (st.phase === "reading" && j) {
    const c = j.chunks || { total: 0, done: 0, reused: 0 };
    html = `<div>${j.stage === "saving" ? "Saving the recipes…" : `Reading the book: ${c.done} of ${plural(c.total, "part", "parts")} done${c.reused ? ` (${c.reused} read before)` : ""}.`}</div>${bar(c.done, c.total)}
      <div class="small muted">This takes a while, about a minute for every 10 pages. You can leave this page: the reading goes on, and this page shows it again when you come back.</div>`;
  } else if (st.phase === "done" && st.counts) {
    html = `<div><strong>Done.</strong> ${digResult(st.counts).map(esc).join("<br>")}</div><button type="button" class="link" id="dig-ok">Dismiss</button>`;
    cls += " ok";
  } else if (st.phase === "error") {
    html = `<div>${esc(st.error)}</div><button type="button" class="link" id="dig-ok">Dismiss</button>`;
    cls += " err";
  } else if (st.phase === "note") {
    html = `<div>${esc(st.error)}</div>`;
  } else {
    html = `<div class="small muted">A PDF or EPUB, up to 100 MB. Its recipes are read in the background: about a minute for every 10 pages.${btn && btn.dataset.again ? " Reading it again replaces the ingredients and steps of recipes read before, except those you have edited." : ""}</div>`;
  }
  if (out.dataset.last !== html) { out.dataset.last = html; out.className = cls; out.innerHTML = html; }   // not redrawn when nothing changed: it is a live region
  if (btn) btn.disabled = st.phase === "sending" || st.phase === "reading";
  const ok = $("#dig-ok");
  if (ok) ok.onclick = () => { if (j) digDismiss(j.job); st.phase = "idle"; st.error = ""; st.seen = null; digDraw(id); };
}
// A POST with upload progress (fetch can't report it). Non-JSON answers (a proxy's 413 or 524 page) have data null.
function digPost(url, fd, onPct) {
  return new Promise((ok, bad) => {
    const x = new XMLHttpRequest();
    x.open("POST", url);
    x.upload.onprogress = (e) => { if (e.lengthComputable) onPct(Math.min(100, Math.floor(100 * e.loaded / e.total))); };
    x.onload = () => { let data = null; try { data = JSON.parse(x.responseText); } catch { /* not JSON */ } ok({ status: x.status, data }); };
    x.onerror = x.onabort = x.ontimeout = () => bad(new Error("network"));
    x.send(fd);
  });
}
async function digWatch(id, job) {
  const st = digState(id), tok = ++st.tok;
  const live = () => st.tok === tok && $("#dig-status") && +$("#dig-status").dataset.book === id;   // stops when the page is left
  let fails = 0;
  st.phase = "reading"; digDraw(id);
  while (live()) {
    let j;
    try { j = await api(`digital/${encodeURIComponent(job)}`); fails = 0; }
    catch (err) {
      if (!live()) return;
      if (err.status === 401) return;
      if (err.status === 404) { st.phase = "note"; st.error = "That reading is no longer on the server (they are kept for a day). Choose the file again if the recipes are not there."; digDraw(id); return; }
      if (++fails >= DIG_POLL_FAILS) {
        st.phase = "note"; st.error = "Can't reach the server to see how the reading is going. It may still be running: reload the page to look again."; digDraw(id); return;
      }
      await new Promise((r) => setTimeout(r, DIG_POLL_MS)); continue;   // a failed poll or two is not the end
    }
    if (!live()) return;
    st.job = j;
    if (j.status === "running") { st.phase = "reading"; digDraw(id); await new Promise((r) => setTimeout(r, DIG_POLL_MS)); continue; }
    st.seen = j.job;
    if (j.status === "done") { st.phase = "done"; st.counts = j.counts; digDraw(id); if (st.refresh) st.refresh().catch((e) => toast(e.message)); }
    else { st.phase = "error"; st.error = j.error || "The reading failed. Nothing was added to the book."; digDraw(id); }
    return;
  }
}
function digitalPanel(b, id, refresh) {
  const st = digState(id), btn = $("#dig-btn"), inp = $("#dig-file");
  st.refresh = refresh;
  if (b.digital) btn.dataset.again = "1";
  digDraw(id);
  const fail = (msg) => { st.phase = "error"; st.error = msg; st.job = null; digDraw(id); };
  btn.onclick = () => { if (!btn.disabled) inp.click(); };
  inp.onchange = async () => {
    const f = inp.files && inp.files[0]; inp.value = "";
    if (!f || btn.disabled) return;
    const ext = (f.name.match(/\.([a-z0-9]{1,6})$/i) || [])[1];
    if (ext && !/^(pdf|epub)$/i.test(ext)) return fail(DIG_NOT_A_BOOK);
    if (!f.size) return fail("That file is empty.");
    if (f.size > DIG_MAX) return fail(DIG_TOO_BIG);
    Object.assign(st, { phase: "sending", pct: 0, name: f.name, error: "", job: null }); digDraw(id);
    const fd = new FormData(); fd.append("file", f);
    let r;
    try { r = await digPost(`${API}/books/${id}/digital`, fd, (p) => { st.pct = p; digDraw(id); }); }
    catch { r = null; }
    if (r && r.status === 202 && r.data && r.data.job) { st.job = r.data; return digWatch(id, r.data.job); }
    if (r && r.status === 401) toast("Your sign-in expired. Reload the page to sign in again.");
    if (r && r.data && r.data.error) {   // the server's own words, as they are
      if (r.status === 409 && r.data.job) { st.phase = "idle"; return digWatch(id, r.data.job); }   // already being read: follow that one
      return fail(r.data.error);
    }
    // No JSON: the connection dropped, or a proxy answered (413 too large, 502 or 524 a timeout). The file may still
    // have arrived and be running, so look before saying it failed.
    const why = !r ? "The upload was interrupted before it finished."
      : r.status === 413 ? DIG_TOO_BIG
      : `The server did not answer properly (HTTP ${r.status}).`;
    if (r && r.status === 413) return fail(why);
    try {
      const cur = (await api(`books/${id}/digital`)).job;
      if (cur && cur.status === "running") return digWatch(id, cur.job);
    } catch { /* fall through to the message */ }
    fail(`${why} Nothing was added to the book. ${DIG_AGAIN}`);
  };
  if (st.phase === "sending") return;   // an upload from before the page was drawn again carries on
  if (st.phase === "reading" && st.job) { digWatch(id, st.job.job); return; }
  api(`books/${id}/digital`).then(({ job }) => {
    if (!job || !$("#dig-status") || +$("#dig-status").dataset.book !== id || st.phase === "sending") return;
    if (job.status === "running") { st.job = job; digWatch(id, job.job); }
    else if (job.status === "done" && st.seen === job.job && st.counts && !digDismissed(job.job)) { st.job = job; st.phase = "done"; digDraw(id); }
    else if (job.status === "error" && !digDismissed(job.job)) { st.job = job; st.phase = "error"; st.error = job.error; digDraw(id); }
  }).catch(() => { /* the reading is shown the next time the page is opened */ });
}

const RF_HTML = `<label class="search">${ic("search")}<input id="rf" type="search" placeholder="Filter recipes" aria-label="Filter recipes"></label>`;
const mfHTML = (b) => ADMIN && b.made_count != null && b.recipes.length ? `<div class="seg mf" role="group" aria-label="Which recipes">${[
  ["all", `All ${b.recipes.length}`], ["made", `Made ${b.made_count}`], ["todo", `Not yet made ${b.recipes.length - b.made_count}`]].map(([k, t]) =>
  `<button type="button" data-f="${k}" aria-pressed="${k === "all"}" class="${k === "all" ? "on" : ""}">${t}</button>`).join("")}</div>` : "";
const recipesHTML = (b) => b.recipes.length ? `${hasPages(b.recipes) ? "" : `<p class="muted">${NO_PAGES}</p>`}<ul class="rlist idx${hasPages(b.recipes) ? "" : " nopg"}" id="rl">${b.recipes.map((r) => recipeRow(r, ADMIN)).join("")}</ul>`
  : b.kind === "house" ? `<p class="muted">No house recipes yet.${ADMIN ? " Use <em>New recipe</em> to write one down." : ""}</p>`
  : `<p class="muted">No recipes indexed for this book yet.${ADMIN ? " Use <em>Import index</em> to add the book's index." : ""}</p>`;
const digRowValue = (b) => `<span class="dig">${DIGITAL[b.digital]}</span>${b.location_path ? "" : ` <span class="muted small">no shelf location</span>`}`;
const backLink = () => S.from === "cook" ? ["#/cook", "Suggestions"] : ["#/", S.q || S.ingredient ? "Results" : "All books"];
async function bookView(id, focus) {
  const b = await api("books/" + id);
  S.bookTitle = b.title; S.bookUid = b.uid; S.bookKind = b.kind; S.bookStatus = b.status;
  S.bookPhotos = b.photos || [];
  if (S.books && S.books.has(b.id)) S.books.set(b.id, b);
  const wanted = ADMIN && b.status === "wanted", out = b.status === "out", rows = [], buying = [];
  if (b.publisher) rows.push(["Publisher", `<a href="#/?publisher=${encodeURIComponent(b.publisher)}">${esc(b.publisher)}</a>`]);
  if (b.year) rows.push(["Published", b.year]);
  if (b.format) rows.push(["Format", esc(b.format)]);
  if (b.isbn) rows.push(["ISBN", esc(b.isbn)]);
  if (b.signed) rows.push(["Copy", "Signed copy"]);
  if (b.kind === "online") rows.push(["Website", `<a href="https://${esc(b.site)}" target="_blank" rel="noopener">${esc(b.site)} ↗</a>`]);
  if (ADMIN && DIGITAL[b.digital]) rows.push(["Digital copy", digRowValue(b), "digrow"]);
  if (wanted) {
    if (b.price_cents != null) buying.push(["Price", esc(fmtPrice(b.price_cents, b.price_currency))]);
    if (b.release_date) buying.push([b.released ? "Released" : "Comes out", esc(fmtRelease(b.release_date))]);
    if (b.want_priority) buying.push(["Priority", PRIORITY[b.want_priority]]);
    if (b.target_price != null) buying.push(["Price watch", priceBox(b)]);
    if (isHttp(b.buy_url)) buying.push(["Buy", `<a href="${esc(b.buy_url)}" target="_blank" rel="noopener noreferrer">Buy page ↗</a>`]);
  }
  const priv = ADMIN ? [
    // a book cooked from only with "Don't know" dates has a count and no last date
    b.cooked_count ? `<div>Cooked from ${b.cooked_count}×${b.cooked_last || b.cooked_last_label ? `, last ${lastText(b.cooked_last, b.cooked_last_label)}` : ""}</div>` : "",
    (b.wishes || []).length ? `<div>On ${b.wishes.map((w) => esc(w.person_name) + "'s").join(", ")} wish list</div>` : "",
    b.private_notes ? `<div class="pre">${esc(b.private_notes)}</div>` : "",
    b.eyb_status ? `<div>Eat Your Books: ${esc(b.eyb_status.toLowerCase())}${b.recipe_count ? "" : " (export its recipes from EYB to fill the index)"}</div>` : "",
    b.needs_review ? `<div class="review">Needs review: ${esc(b.needs_review)}</div>` : "",
    b.visibility === "members" ? `<div>Only signed-in members see this book; it isn't in the public catalog.</div>` : "",
  ].join("") : "";
  // One main button and one or two everyday ones; the rest are behind "…".
  const btn = (i, label, attrs, cls = "") => `<button type="button" class="${cls}" ${attrs}>${ic(i)}<span>${label}</span></button>`;
  const link = (i, label, href, cls = "", attrs = "") => `<a class="btn ${cls}" ${attrs} href="${href}">${ic(i)}<span>${label}</span></a>`;
  const edit = link("pen", "Edit book", `#/book/${id}/edit`), add = btn("plus", "Add recipe", 'id="addr"');
  const shelf = btn("book", out ? "Put back on shelf" : "Pulled out", 'id="shelf"', out ? "primary" : "");
  const index = (cls) => link("list", "Import index", `#/book/${id}/index`, cls), empty = !b.recipes.length;
  const reader = `${link("cam", "Add recipe from photo or text", `#/recipe/new?book=${id}`, "", 'id="addcap"')}${digCan(b) ? btn("file", b.digital ? "Read again" : "Add digital copy", 'id="dig-btn"') : ""}`;
  let main = "", more = "";
  if (!ADMIN) { /* visitors only read */ }
  else if (b.kind === "online") main = link("pen", "Edit", `#/book/${id}/edit`) + link("plus", "Add recipes from links", "#/links", "primary");
  else if (b.kind === "house") main = link("pen", "Edit", `#/book/${id}/edit`) + link("plus", "New recipe", "#/recipe/new", "primary");
  else if (wanted) { main = btn("gift", "Add to a wish list…", 'id="wish"') + btn("check", "Bought it", 'id="bought"', "primary"); more = edit + index("") + add; }
  else if (empty) { main = (out ? "" : shelf) + index("primary"); more = edit + add + reader; }
  else { main = add + (out ? "" : shelf); more = edit + index("") + reader; }
  const away = ADMIN && b.status && !["owned", "wanted"].includes(b.status);
  const [backTo, backText] = backLink();
  const dl = (list) => list.map(([k, v, i]) => `<dt${i ? ` id="${i}"` : ""}>${k}</dt><dd${i ? ` id="${i}v"` : ""}>${v}</dd>`).join("");
  const side = [
    buying.length ? `<section class="note"><h3>Buying it</h3><dl>${dl(buying)}</dl></section>` : "",
    priv ? `<section class="note private"><h3>Our notes</h3>${priv}</section>` : "",
    S.bookPhotos.length ? `<section class="made"><h3>What we've made</h3>
      <div class="photos">${S.bookPhotos.map((p, i) => `<button class="ph" data-i="${i}"><img loading="lazy" src="${esc(p.thumb)}" alt="${esc(p.recipe_name)}">
        <span class="pn">${esc(p.recipe_name)}</span><span class="pd">${fmtDay(p.taken_on)}${p.recipe_page ? " · p. " + esc(p.recipe_page) : ""}</span></button>`).join("")}</div></section>` : "",
    `<section class="note" id="about" ${rows.length ? "" : "hidden"}><h3>About this book</h3><dl id="bfacts">${dl(rows)}</dl></section>`].join("");
  view.innerHTML = `<div class="book">
    <div class="pstrip"><a class="back" href="${backTo}">${ic("left")}${backText}</a>
      ${main ? `<div class="actions">${more ? `${menuButton("More for this book", "btn", "bmore")}<div class="menu" popover id="bmenu"><h2>${esc(b.title)}</h2>${more}</div>` : ""}${main}</div>` : ""}</div>
    <div class="bh">
      <div>${coverHTML(b, true)}</div>
      <div class="bt"><h1 class="${b.title.length > 60 ? "long" : ""}">${esc(b.title)}</h1>
        ${b.subtitle ? `<p class="sub">${esc(b.subtitle)}</p>` : ""}
        ${(b.authors || []).length ? `<div class="authors">${b.authors.map((a) => `<a href="#/?author=${encodeURIComponent(a)}">${esc(a)}</a>`).join("")}</div>` : ""}</div>
      <div class="bd">
        <div class="tags">${b.location_path ? `<a class="chip loclink" href="#/?location_id=${encodeURIComponent(b.location_id)}">${ic("pin")}${esc(b.location_path)}</a>` : ""}${b.cuisine ? `<a class="chip" href="#/?cuisine=${encodeURIComponent(b.cuisine)}">${esc(b.cuisine)}</a>` : ""}${b.tags.map((t) => `<a class="chip" href="#/?tag=${encodeURIComponent(t)}">${esc(t)}</a>`).join("")}</div>
        ${ADMIN && !b.kind && !wanted ? `<div class="rate" id="rate">
          ${sliderHTML("Book rating")}<span class="ratev muted"></span>
          <button type="button" class="link clear" hidden>Clear</button>${progressHTML(b)}</div>` : progressHTML(b)}
        ${b.description ? `<p class="desc">${esc(b.description)}</p>` : ""}
        ${ADMIN && b.kind === "online" ? `<p class="desc">Recipes saved from this website: each one opens on the site, where you're signed in.</p>` : ""}
        ${ADMIN && b.kind === "house" && !b.description ? `<p class="desc">Recipes we've worked out ourselves, with ingredients and steps.</p>` : ""}
      </div>
    </div>
    ${away ? `<div class="notice"><span>${STATUS[b.status]}${out && b.out_since ? " since " + fmtDay(b.out_since) : ""}${b.loaned_to ? " to " + esc(b.loaned_to) : ""}</span>${out ? shelf : ""}</div>` : ""}
    ${digCan(b) ? `<input type="file" id="dig-file" accept=".pdf,.epub,application/pdf,application/epub+zip" hidden>
      <div id="dig-status" class="digst" role="status" data-book="${id}"></div>` : ""}
    <div class="two${wanted ? " want" : ""}">
      <div class="main"><div class="section-h" id="rhead"><h2>Recipes <span class="muted small" id="rcount">${b.recipes.length || ""}</span></h2>
          ${b.recipes.length > 12 ? RF_HTML : ""}</div>
        <div id="mfwrap">${mfHTML(b)}</div>
        <div id="rbody">${recipesHTML(b)}</div>
        ${ADMIN ? `<div id="dinners"></div>` : ""}</div>
      <aside class="side">${side}</aside>
    </div></div>`;
  let rf = $("#rf");
  let madeFilter = "all";  // All / Made / Not yet made (editors), combined with the text filter
  const applyFilter = () => {
    const q = rf ? fold(rf.value.trim()) : "";
    $$("#rl li").forEach((li) => {
      const text = !q || fold(`${$(".rn", li).textContent} ${$(".pg", li).textContent}`).includes(q);   // not its menu's words
      const made = madeFilter === "all" || (madeFilter === "made") === (li.dataset.made === "1");
      li.classList.toggle("hidden", !(text && made));
    });
  };
  const bindFilters = () => {
    rf = $("#rf");
    if (rf) rf.oninput = applyFilter;
    $$(".mf button").forEach((btn) => btn.onclick = () => {
      madeFilter = btn.dataset.f;
      $$(".mf button").forEach((x) => { x.classList.toggle("on", x === btn); x.setAttribute("aria-pressed", x === btn); });
      applyFilter();
    });
  };
  bindFilters();
  const hit = focus && $(`#rl li[data-id="${+focus}"]`);  // arrived from the Cook page: show which recipe
  if (hit) { hit.classList.add("hl"); hit.scrollIntoView({ block: "center" }); }
  refocus();
  if (!ADMIN) return;
  $$(".photos .ph").forEach((el) => el.onclick = () => lightbox(S.bookPhotos, +el.dataset.i));
  if ($("#rate")) rateWidget($("#rate"), b.rating, (v) => api("books/" + id, { method: "PUT", body: { rating: v } }));
  if ($("#addr")) $("#addr").onclick = () => recipeDialog(null, id, () => bookView(id));
  if ($("#shelf")) $("#shelf").onclick = () => busy($("#shelf"), async () => {  // cookbooks only, not websites
    await api(`books/${id}/shelf`, { method: "POST", body: { out: b.status !== "out" } });
    toast(b.status === "out" ? "Back on the shelf" : "Marked as pulled out"); bookView(id);
  });
  if ($("#wish")) $("#wish").onclick = () => wishDialog(b);
  if ($("#bought")) $("#bought").onclick = () => boughtDialog(b);
  dinnersPanel(b);
  bindMenus(view);
  const bindRows = (cur) => $$("#rl li").forEach((li) => {
    const r = cur.recipes.find((x) => x.id === +li.dataset.id);
    bindMenus(li);
    bindFlags(li, r);
    bindStrip(li, r);
    $(".edit", li).onclick = () => cur.kind === "house" ? (location.hash = `#/recipe/${r.uid}/edit`)
      : recipeDialog(r, id, () => bookView(id));
    $(".pho", li).onclick = () => photoDialog(r, () => bookView(id));
  });
  bindRows(b);
  // After a digital import: the recipes, their count, the made filter and the Digital copy row are drawn again from the
  // server, and nothing else is touched (what is typed in the filter, the made filter, an open dialog, the photos).
  const refresh = async () => {
    const b2 = await api("books/" + id);
    const here = $("#dig-status");
    if (!$("#rbody") || !here || +here.dataset.book !== id) return;   // the page changed while it was asked
    S.bookPhotos = b2.photos || S.bookPhotos;
    $("#rbody").innerHTML = recipesHTML(b2);
    $("#rcount").textContent = b2.recipes.length || "";
    $("#mfwrap").innerHTML = mfHTML(b2);
    if (!$("#rf") && b2.recipes.length > 12) $("#rhead").insertAdjacentHTML("beforeend", RF_HTML);
    bindFilters(); applyFilter(); bindRows(b2);
    if (DIGITAL[b2.digital]) {
      if ($("#digrowv")) $("#digrowv").innerHTML = digRowValue(b2);
      else $("#bfacts").insertAdjacentHTML("beforeend", `<dt id="digrow">Digital copy</dt><dd id="digrowv">${digRowValue(b2)}</dd>`);
      $("#about").hidden = false;
    }
    if ($("#dig-btn")) { $("#dig-btn span").textContent = b2.digital ? "Read again" : "Add digital copy"; if (b2.digital) $("#dig-btn").dataset.again = "1"; }
    b.digital = b2.digital;
  };
  if (digCan(b)) digitalPanel(b, id, refresh);
}

/* ---------- ask (natural-language search) ---------- */
// The thread lives in S.askThread only (JS memory): [{q, a?, items?}]. Reloading starts fresh.
const ASK_MAX = 5;
const askWire = () => S.askThread.flatMap((t) => [{ q: t.q }].concat(t.a != null ? [{ a: t.a }] : []));
function askItemsHTML(items) {
  const recipes = items.filter((i) => i.kind === "recipe"), books = items.filter((i) => i.kind === "book");
  // recipeRow reads these for the Dinner Log link; the book page behind the panel needs its own back afterwards
  const page = { bookTitle: S.bookTitle, bookUid: S.bookUid, bookPhotos: S.bookPhotos };
  const html = recipes.length ? groupsHTML(recipes, (r) => {
    Object.assign(S, { bookTitle: r.book_title, bookUid: r.book_uid, bookPhotos: [] });
    return recipeRow(r);
  }) : "";
  Object.assign(S, page);
  return html + (books.length ? `<div class="ask-books">${books.map((b) => `<a class="ask-book" href="#/book/${b.id}">${coverHTML(b)}
      <div><div class="ttl">${esc(b.title)}</div><div class="by">${esc(byline(b))}</div></div></a>`).join("")}</div>` : "");
}
// Ask is a panel beside whatever page is open, so a book it found can be opened with the answer still there. On a
// phone it is a sheet over the page.
function openAsk() {
  const d = $("#askp");
  if (!d.open) { if (phone()) d.showModal(); else d.show(); }
  if ($("#ask-top")) $("#ask-top").classList.add("on");
  askView();
}
$("#askp").addEventListener("close", () => { const b = $("#ask-top"); if (b) { b.classList.remove("on"); b.focus(); } });
$("#askp").addEventListener("keydown", (e) => { if (e.key === "Escape" && !$(".menu:popover-open")) $("#askp").close(); });
function askView() {
  const T = S.askThread, panel = $("#askp");
  const last = T[T.length - 1];
  const answered = T.filter((t) => t.a != null).length;
  const full = answered >= ASK_MAX || S.askLeft === 0;
  panel.innerHTML = `<div class="ask-head"><h2 id="askh">Ask</h2>
      ${T.length && !S.askBusy ? `<button type="button" id="ask-new">New question</button>` : ""}
      <button type="button" class="icb" id="ask-close" aria-label="Close Ask">${ic("x")}</button></div>
    <div id="ask-thread">${T.length ? "" : `<p class="muted">Describe what you want in your own words. Answers come from your cookbook index.</p>`}
      ${T.map((t, n) => `<div class="ask-q">${esc(t.q)}</div>` + (t.a != null
      ? `<div class="ask-a" data-turn="${n}"><p class="txt">${esc(t.a)}</p><div class="ask-items">${askItemsHTML(t.items || [])}</div></div>` : "")).join("")}
      ${last && last.a == null && S.askBusy ? `<div class="ask-a muted">Thinking…</div>` : ""}
      ${last && last.a == null && S.askErr ? `<div class="ask-err">${esc(S.askErr)} <button type="button" id="ask-retry">Retry</button></div>` : ""}</div>
    <form id="ask-form"><input id="ask-q" type="text" enterkeyhint="search" maxlength="500" autocomplete="off" aria-label="Your question"
        placeholder="${full ? "Start a new question to keep going" : T.length ? "Ask a follow-up" : "What are you in the mood for?"}"
        ${full || S.askBusy ? "disabled" : ""}><button class="primary" ${full || S.askBusy ? "disabled" : ""}>Ask</button></form>`;
  const inp = $("#ask-q");
  inp.value = S.askDraft;
  if (!inp.disabled) S.askDraft = "";  // a draft that arrives while the input is disabled waits for the next render
  if (!inp.disabled && !/Mobi|Android/.test(navigator.userAgent)) inp.focus();
  const qs = $$(".ask-q", panel);   // the newest question at the top, its answer under it
  if (qs.length) $("#ask-thread").scrollTop = qs[qs.length - 1].offsetTop - $("#ask-thread").offsetTop - 14;
  $("#ask-close").onclick = () => panel.close();
  const send = async () => {
    const t = S.askThread[S.askThread.length - 1];
    if (!t) return;
    S.askBusy = true; S.askErr = "";
    askView();
    try {
      const [r] = await Promise.all([api("ask", { method: "POST", body: { thread: askWire() } }), loadBooks()]);
      t.items = r.items || []; S.askLeft = r.turns_left;
      // Never store an empty answer: askWire would send it back as {a: ""} and the server refuses the thread.
      t.a = (r.answer || "").trim() || (t.items.length ? "Here's what I found." : "I couldn't find anything for that.");
    } catch (e) { S.askErr = e.message; }
    S.askBusy = false;
    if (panel.open) askView();   // closed meanwhile: drawn when it is opened again
  };
  $("#ask-form").onsubmit = (e) => {
    e.preventDefault();
    const q = inp.value.trim();
    if (!q || inp.disabled) return;
    // After a failed send the last turn has no answer yet: the new wording replaces it, so the thread never has two q in a row.
    if (last && last.a == null) last.q = q; else S.askThread.push({ q });
    send();
  };
  if ($("#ask-new")) $("#ask-new").onclick = () => {
    S.askThread = []; S.askLeft = ASK_MAX; S.askErr = ""; S.askDraft = inp.value; askView();
  };
  if ($("#ask-retry")) $("#ask-retry").onclick = send;
  bindMenus(panel);
  // Each answer binds its own rows: the same recipe can appear in several turns, each with its own star and heart.
  $$(".ask-a[data-turn] li[data-id]").forEach((li) => {
    const t = T[+li.closest(".ask-a").dataset.turn];
    const r = t && (t.items || []).find((i) => i.kind === "recipe" && i.id === +li.dataset.id);
    if (r) { bindFlags(li, r); bindMadeBefore(li, r); }
  });
}

/* ---------- photos of what we cooked ---------- */
function photoDialog(r, done) {
  const d = document.createElement("dialog");
  let changed = false;
  d.innerHTML = `<form method="dialog">
    <h2>Photos <span class="muted small">${esc(r.name)}</span></h2>
    <div class="pgrid"></div>
    <div class="row2">
      <label class="f">Cooked on<input name="taken_on" type="date"></label>
      <label class="f">Caption<input name="caption" placeholder="optional"></label></div>
    <p class="small muted" style="margin:0">Leave the date empty to use the day each photo was taken.</p>
    <div class="actions" style="justify-content:space-between;align-items:center">
      <label class="btn primary">${ic("cam")}Add photos<input type="file" accept="image/*" multiple class="vh"></label>
      <span class="small muted" id="pst"></span><button value="close">Done</button></div>
  </form>`;
  document.body.append(d);
  const grid = $(".pgrid", d), form = $("form", d);
  const show = (list) => {
    grid.innerHTML = list.length ? list.map((p) => `<div class="pt" data-id="${p.id}"><button type="button" class="pv" aria-label="View photo${p.taken_on ? ", " + fmtDay(p.taken_on) : ""}"><img src="${esc(p.thumb)}" alt=""></button>
      <span class="small muted">${fmtDay(p.taken_on)}${p.caption ? " · " + esc(p.caption) : ""}${p.from_dinner_log ? " · from Dinner Log" : ""}</span>
      <button type="button" class="x" title="Delete photo" aria-label="Delete photo">${ic("x")}</button></div>`).join("")
      : `<p class="muted small" style="margin:0">No photos yet. Add some of the dish you made.</p>`;
    $$(".pt", grid).forEach((el) => {
      $(".pv", el).onclick = () => lightbox(list.map((p) => ({ ...p, recipe_name: r.name, recipe_page: r.page })), list.findIndex((p) => p.id === +el.dataset.id));
      $(".x", el).onclick = async () => {
        const p = list.find((x) => x.id === +el.dataset.id);
        if (!confirm(p && p.from_dinner_log
          ? "Delete this photo? It came from Dinner Log and won't be imported again, even if it's shared there again."
          : "Delete this photo?")) return;
        try {
          await api("photos/" + el.dataset.id, { method: "DELETE" }); changed = true; show(list.filter((p) => p.id !== +el.dataset.id));
          ($(".pgrid .x", d) || $("input[type=file]", d)).focus();   // the button that had focus is gone
        }
        catch (e) { toast(e.message); }
      };
    });
  };
  show((S.bookPhotos || []).filter((p) => p.recipe_id === r.id));
  $("input[type=file]", d).onchange = async (e) => {
    const files = [...e.target.files]; e.target.value = "";
    const st = $("#pst", d);
    for (const [i, f] of files.entries()) {
      st.textContent = files.length > 1 ? `Uploading ${i + 1} of ${files.length}…` : "Uploading…";
      const fd = new FormData(); fd.append("file", f);
      fd.append("taken_on", form.elements.taken_on.value); fd.append("caption", form.elements.caption.value);
      try { show((await api(`recipes/${r.id}/photos`, { method: "POST", body: fd })).photos); changed = true; }
      catch (err) { toast(`${f.name}: ${err.message}`); }
    }
    st.textContent = "";
  };
  d.addEventListener("close", () => { d.remove(); if (changed) done(); });
  openModal(d);
}

function lightbox(list, i) {
  const d = document.createElement("dialog");
  d.className = "lb";
  d.setAttribute("aria-label", "Photo viewer");
  const draw = () => {
    const p = list[i];
    const had = d.contains(document.activeElement), was = had && document.activeElement.dataset.go;   // redrawn below
    d.innerHTML = `<img src="${esc(p.url)}" alt="${esc(p.recipe_name)}">
      <div class="lbbar"><div class="rn"><strong>${esc(p.recipe_name)}</strong>${p.recipe_page ? ` <span class="muted">p. ${esc(p.recipe_page)}</span>` : ""}
        <div class="small muted">${fmtDay(p.taken_on)}${p.caption ? " · " + esc(p.caption) : ""}</div></div>
        ${list.length > 1 ? `<button data-go="-1" aria-label="Previous">${ic("left")}</button><span class="small muted">${i + 1}/${list.length}</span><button data-go="1" aria-label="Next">${ic("right")}</button>` : ""}
        <button data-close aria-label="Close">${ic("x")}</button></div>`;
    $$("[data-go]", d).forEach((b) => b.onclick = () => go(+b.dataset.go));
    $("[data-close]", d).onclick = () => d.close();
    if (had) ($(`[data-go="${was}"]`, d) || $("[data-close]", d)).focus();   // stay on ‹ or › (or Close)
  };
  const go = (n) => { i = (i + n + list.length) % list.length; draw(); };
  d.onkeydown = (e) => { if (e.key === "ArrowLeft") go(-1); else if (e.key === "ArrowRight") go(1); };
  d.onclick = (e) => { if (e.target === d) d.close(); };  // tap outside the photo
  d.addEventListener("close", () => d.remove());
  document.body.append(d);
  draw();
  openModal(d, "[data-close]");
}

/* ---------- Photos: what we've cooked, one day at a time, newest first ---------- */
const longDay = (d) => new Date(d + "T12:00:00").toLocaleDateString(undefined, { month: "long", day: "numeric", year: +d.slice(0, 4) === new Date().getFullYear() ? undefined : "numeric" });
const dayHref = (d) => `#/photos?day=${d}`;
// [{day, name, dishes: [{…photo, photos: [photo]}]}]: a day is one entry, and a dish has all its photos of that day.
function photoDays(photos, names) {
  const days = [];
  photos.forEach((p, i) => {
    let d = days[days.length - 1];
    if (!d || d.day !== p.taken_on) days.push(d = { day: p.taken_on, name: names[p.taken_on] || "", dishes: [] });
    let dish = d.dishes.find((x) => x.recipe_id === p.recipe_id);
    if (!dish) d.dishes.push(dish = { ...p, photos: [] });
    dish.photos.push({ ...p, i });   // i: its place in the viewer
  });
  return days;
}
// An ordinary day is headed by its dish. A named day is headed by its name, and one with several dishes by its date.
function dayHTML(d, first) {
  const solo = d.dishes.length === 1 && !d.name, date = longDay(d.day);
  const when = `<time datetime="${d.day}">${date}</time>`;
  const dt = ADMIN ? `<button type="button" class="dname" aria-label="${date}: ${d.name ? "change the day's name" : "name this day"}">${when}${ic("pen")}</button>` : when;
  const head = d.name ? `<h2 class="big">${esc(d.name)}</h2><p class="dt">${dt}</p>`
    : solo ? `<p class="dt">${dt}</p>` : `<h2 class="dt">${dt}</h2>`;
  return d.dishes.map((r, n) => {
    const h = solo ? "h2" : "h3";
    return `<article class="dish">
      <div class="shots">${r.photos.map((p, k) => `<button type="button" class="shot" data-i="${p.i}" style="--ar:${p.width && p.height ? (p.width / p.height).toFixed(4) : ".75"}"
        aria-label="View ${esc(p.recipe_name)} full size"><img src="${esc(p.url)}" alt="${esc(p.recipe_name)}" ${first && !n && !k ? 'fetchpriority="high"' : 'loading="lazy"'} decoding="async"></button>`).join("")}</div>
      <div class="said">${n ? "" : `<div class="dhead">${head}</div>`}
        <${h} class="${solo ? "big" : "mid"}"><a href="#/book/${r.book_id}?recipe=${r.recipe_id}">${esc(r.recipe_name)}</a></${h}>
        <p class="from"><a href="#/book/${r.book_id}">${esc(r.book_title)}</a>${r.recipe_page ? ` <span class="pg">p. ${esc(r.recipe_page)}</span>` : ""}</p>
        ${r.photos.filter((p) => p.caption).map((p) => `<p class="cap">${esc(p.caption)}</p>`).join("")}</div></article>`;
  }).join("");
}
async function photosView(at) {
  const res = await api("photos"), all = res.photos;   // already newest first
  const days = photoDays(all, res.days || {}), years = [...new Set(days.map((d) => d.day.slice(0, 4)))];
  if (!all.length) {
    view.innerHTML = `<h1 class="dtitle">What we've cooked</h1><div class="empty">No photos yet.${ADMIN ? " Add some from a recipe's menu on its book's page." : ""}</div>`;
    return;
  }
  const label = (d) => [longDay(d.day), d.name || d.dishes.map((r) => r.recipe_name).join(", ")].join(": ");
  view.innerHTML = `<div class="days" id="days">
    <h1 class="dtitle">What we've cooked</h1>
    ${days.map((d, i) => `<section class="day" data-day="${d.day}" tabindex="-1" aria-label="${esc(label(d))}">${dayHTML(d, !i)}</section>`).join("")}
    ${days.length > 1 ? `<nav class="dnav" aria-label="Days"><div class="dbar">
      ${years.length > 1 && days.length > 12 ? `<label class="fp"><span class="lb"><span class="v" id="dyear"></span>${ic("down")}</span><select aria-label="Go to a year">${years.map((y) => `<option>${y}</option>`).join("")}</select></label>` : ""}
      <div class="dstrip">${years.map((y) => `<div class="dyr"><span>${y}</span><ul>${days.filter((d) => d.day.startsWith(y)).map((d) =>
        `<li><a href="${dayHref(d.day)}" data-day="${d.day}" aria-label="${esc(label(d))}" title="${esc(label(d))}"><img loading="lazy" src="${esc(d.dishes[0].thumb)}" alt=""></a></li>`).join("")}</ul></div>`).join("")}</div>
    </div></nav>` : ""}</div>`;
  const root = $("#days"), strip = $(".dstrip", root), pick = $(".dbar select", root);
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let now = -1;
  // The address follows the day, so Back from a book returns to it and the address can be sent to someone.
  const keep = debounce(() => {
    if (root.isConnected && currentRoute() === "photos") history.replaceState(null, "", now ? dayHref(days[now].day) : "#/photos");
  }, 200);
  const mark = (i) => {
    if (i === now || i < 0) return;
    now = i; keep();
    if (!strip) return;
    $$("a", strip).forEach((a, n) => n === i ? a.setAttribute("aria-current", "true") : a.removeAttribute("aria-current"));
    const a = $("[aria-current]", strip), box = strip.getBoundingClientRect(), r = a.getBoundingClientRect();
    strip.scrollTo({ left: strip.scrollLeft + r.left - box.left - (box.width - r.width) / 2, behavior: calm ? "auto" : "smooth" });
    if (pick) $("#dyear").textContent = pick.value = days[i].day.slice(0, 4);
  };
  const sections = $$(".day", root);
  const go = (i, focus) => {
    if (i < 0 || i >= days.length) return;
    // A long way off: arrive at once, so the photos in between are not all fetched on the way past.
    sections[i].scrollIntoView({ behavior: calm || Math.abs(i - now) > 1 ? "auto" : "smooth", block: "start" });
    if (focus) sections[i].focus({ preventScroll: true });
  };
  photosView.step = (n) => root.isConnected && go(now + n);
  // The current day is the one under a line 40% down the window.
  const seen = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) mark(sections.indexOf(e.target)); }), { rootMargin: "-40% 0px -60% 0px" });
  sections.forEach((s) => seen.observe(s));
  root.onclick = (e) => {
    const a = e.target.closest(".dstrip a"), shot = e.target.closest(".shot"), name = e.target.closest(".dname");
    if (shot) lightbox(all, +shot.dataset.i);
    else if (name) nameDay(name.closest(".day"));
    else if (a && !(e.ctrlKey || e.metaKey || e.shiftKey)) { e.preventDefault(); go(days.findIndex((d) => d.day === a.dataset.day), !e.detail); }   // from the keyboard, focus goes along
  };
  if (pick) pick.onchange = () => go(days.findIndex((d) => d.day.startsWith(pick.value)));
  // Editors: the date becomes a field. An empty name takes it off again.
  const nameDay = (sec) => {
    const d = days[sections.indexOf(sec)], head = $(".dhead", sec);
    const back = () => { sec.innerHTML = dayHTML(d, d === days[0]); $(".dname", sec).focus({ preventScroll: true }); };
    head.innerHTML = `<form class="dform"><label class="f">Name for ${longDay(d.day)}<input name="n" maxlength="60" autocomplete="off" value="${esc(d.name)}"></label>
      <div class="actions"><button class="primary">Save</button><button type="button" data-no>Cancel</button></div>
      <p class="small muted">Everyone who can see the photos sees the name.${d.name ? " Leave it empty to remove it." : ""}</p></form>`;
    const f = $("form", head);
    f.elements.n.focus({ preventScroll: true }); f.elements.n.select();
    $("[data-no]", f).onclick = back;
    f.onkeydown = (e) => { if (e.key === "Escape") back(); };
    f.onsubmit = (e) => {
      e.preventDefault();
      busy($(".primary", f), async () => {
        d.name = (await api("photo-days/" + d.day, { method: "PUT", body: { name: f.elements.n.value } })).name || "";
        back();
        sec.setAttribute("aria-label", label(d));
        const a = strip && $(`a[data-day="${d.day}"]`, strip);
        if (a) { a.title = label(d); a.setAttribute("aria-label", label(d)); }
      });
    };
  };
  const from = days.findIndex((d) => d.day === at);
  mark(Math.max(from, 0));
  if (from > 0) sections[from].scrollIntoView({ block: "start" });
}
// ← and → step a day newer or older, except while typing, in a dialog, or in a menu.
document.addEventListener("keydown", (e) => {
  if (!photosView.step || (e.key !== "ArrowLeft" && e.key !== "ArrowRight") || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
  if (e.target.closest("input, select, textarea, dialog, .menu") || $("dialog:modal")) return;
  if ($("#days")) { e.preventDefault(); photosView.step(e.key === "ArrowRight" ? 1 : -1); }
});

function recipeDialog(r, bookId, done) {
  const d = document.createElement("dialog");
  const v = r || {};
  d.innerHTML = `<form method="dialog">
    <h2>${r ? "Edit recipe" : "Add recipe"}</h2>
    <label class="f">Name<input name="name" required value="${esc(v.name)}"></label>
    <div class="row2 wide">
      <label class="f">Index heading <input name="heading" value="${esc(v.heading)}" placeholder="e.g. Chicken"></label>
      <label class="f">Page<input name="page" value="${esc(v.page)}" inputmode="numeric"></label></div>
    <label class="chk"><input type="checkbox" name="want_to_try" ${v.want_to_try ? "checked" : ""}> Want to try</label>
    <label class="chk"><input type="checkbox" name="favorite" ${v.favorite ? "checked" : ""}> Favorite</label>
    <div class="row2">
      <label class="f">Rating (0–10)<input name="rating" type="number" min="0" max="10" step="0.5" value="${v.rating ?? ""}"></label>
      <label class="f">Last made<input name="last_made" type="date" value="${esc(v.last_made)}"></label></div>
    <label class="f">Notes<textarea name="notes">${esc(v.notes)}</textarea></label>
    ${r && r.uid ? `<p class="small"><a id="rdetails" href="#/recipe/${esc(r.uid)}">${r.has_detail ? "Edit its ingredients and steps" : "Add ingredients and steps"} →</a>
      ${!S.bookKind && S.bookStatus !== "wanted" ? ` · <a id="rcapture" href="#/recipe/${esc(r.uid)}/edit">Read them from a photo or text →</a>` : ""}</p>` : ""}
    <div class="actions" style="justify-content:space-between">
      ${r ? `<button type="button" class="danger" id="del">Delete</button>` : "<span></span>"}
      <span style="display:flex;gap:8px"><button type="button" data-cancel>Cancel</button><button class="primary" value="save">Save</button></span></div>
  </form>`;
  document.body.append(d);
  d.addEventListener("close", async () => {
    if (d.returnValue === "save") {
      const fd = new FormData($("form", d));
      const body = Object.fromEntries(fd); body.want_to_try = fd.has("want_to_try"); body.favorite = fd.has("favorite");
      try {
        await api(r ? "recipes/" + r.id : `books/${bookId}/recipes`, { method: r ? "PUT" : "POST", body });
        toast(r ? "Saved" : "Recipe added"); done();
      } catch (e) { toast(e.message); }
    }
    d.remove();
  });
  const det = $("#rdetails", d);
  if (det) det.onclick = () => d.close("cancel");   // the link then opens the recipe's page
  const rcap = $("#rcapture", d);
  if (rcap) rcap.onclick = () => d.close("cancel");
  const del = $("#del", d);
  if (del) del.onclick = () => busy(del, async () => {
    if (!confirm(`Delete “${r.name}”? You can undo it under More → Recent changes, but its photos are deleted for good.`)) return;
    await api("recipes/" + r.id, { method: "DELETE" }); d.close(); toast("Deleted"); done();
  });
  openModal(d, "input[name=name]");
}

/* ---------- house recipes: the recipe page (cooking mode) and the editor ---------- */
const MINUTES = (m) => m == null ? "" : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
const FRACS = [[1 / 8, "⅛"], [1 / 4, "¼"], [1 / 3, "⅓"], [3 / 8, "⅜"], [1 / 2, "½"], [5 / 8, "⅝"], [2 / 3, "⅔"], [3 / 4, "¾"], [7 / 8, "⅞"]];
// A scaled amount the way a cook writes it: 1.5 -> "1½", 0.333 -> "⅓", 750 -> "750", 2.4 -> "2.4".
function fmtQty(x) {
  if (x >= 10) return String(Math.round(x * 10) / 10);
  const whole = Math.floor(x), frac = x - whole;
  if (frac < 0.03) return String(whole);
  if (frac > 0.97) return String(whole + 1);
  const f = FRACS.find(([v]) => Math.abs(frac - v) < 0.03);
  return f ? `${whole || ""}${f[1]}` : String(Math.round(x * 100) / 100);
}
// The quantity to show: as typed at 1×, scaled from quantity_num (and quantity_max for "2-3") otherwise.
const qtyText = (l, k) => k === 1 || l.quantity_num == null ? (l.quantity_text || "")
  : fmtQty(l.quantity_num * k) + (l.quantity_max != null ? `–${fmtQty(l.quantity_max * k)}` : "");
const sectioned = (list, li) => { let sec = null; return list.map((x, i) => {
  const head = x.section && x.section !== sec ? `<li class="sec">${esc(x.section)}</li>` : "";
  sec = x.section; return head + li(x, i);
}).join(""); };

const TICK_TTL = 12 * 3600e3;   // ticked ingredients are forgotten after 12 hours
async function recipeView(uid) {
  let r;
  try { r = await api("recipes/by-uid/" + uid); }
  catch (e) {
    if (e.status !== 404) throw e;
    throw new Error(ADMIN ? "That recipe isn't in this catalog."
      : "That recipe isn't in the public catalog. House recipes are for signed-in members: try the same link under /admin.");
  }
  const d = r.detail || {}, base = d.servings || null, st = { k: 1, servings: base };
  const scalable = r.ingredients.some((l) => l.quantity_num != null);
  const facts = [d.yield_text && ["Makes", esc(d.yield_text)], base && ["Serves", base],
    d.prep_minutes != null && ["Prep", MINUTES(d.prep_minutes)], d.cook_minutes != null && ["Cook", MINUTES(d.cook_minutes)],
    d.total_minutes != null && ["Total", MINUTES(d.total_minutes)]].filter(Boolean);
  const chips = [...(d.methods || []), ...(d.equipment || [])];
  const log = ADMIN && S.features && S.features.dinnerlog_url ? `${esc(S.features.dinnerlog_url)}/new?source_type=original&source_title=${encodeURIComponent(r.book.title)}`
    + `&name=${encodeURIComponent(r.name)}&cookbook_book_id=${r.book.id}&cookbook_recipe_id=${r.id}`
    + `&cookbook_book_uid=${r.book.uid}&cookbook_recipe_uid=${r.uid}` : "";
  // A recipe in an ordinary book with no details is only an index entry: anyone but an editor goes back to its book,
  // and an editor stays here, where Edit adds the ingredients and steps.
  const indexOnly = !r.detail && !r.ingredients.length && !r.steps.length && r.book.kind !== "house";
  if (indexOnly && !ADMIN) return location.replace(`#/book/${r.book.id}`);
  if (!shown) show("recipe");   // staying: what is measured below needs the layout
  const where = r.book.kind === "house" ? "" : [r.heading, r.page && `p. ${r.page}`].filter(Boolean).join(" · ");
  view.innerHTML = `<a class="back" href="#/book/${r.book.id}">${ic("left")}${esc(r.book.title)}</a>
    <article class="recipe">
      <header class="rhd"><div>
        <h1 class="${r.name.length > 50 ? "long" : ""}">${esc(r.name)}</h1>
        ${where ? `<p class="muted" id="rwhere">${esc(where)}</p>` : ""}
        <p class="print-only" id="psv"></p>
        ${facts.length ? `<dl class="facts">${facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>` : ""}
        ${d.description ? `<p class="desc">${esc(d.description)}</p>` : ""}
        ${chips.length ? `<div class="tags">${chips.map((c) => `<span class="chip">${esc(c)}</span>`).join("")}</div>` : ""}</div>
        <div class="cookctl">
          ${"wakeLock" in navigator ? `<label class="sw"><input type="checkbox" role="switch" class="vh" id="wake"><i></i>Keep screen on</label>` : ""}
          ${ADMIN ? `${log ? `<a class="btn" href="${log}" target="_blank" rel="noopener" title="Log this dinner in Dinner Log">${ic("log")}Log</a>` : ""}
            ${indexOnly ? `<a class="btn" id="rcap" href="#/recipe/${r.uid}/edit">${ic("cam")}Read from a photo or text</a>` : ""}
            <a class="btn" id="redit" href="#/recipe/${r.uid}/edit">${ic("pen")}${indexOnly ? "Add ingredients and steps" : "Edit"}</a>` : ""}
        </div></header>
      <div class="rcols">
        <section class="ingcol" id="sec-ings"><div class="ingh"><h2>Ingredients</h2>${r.ingredients.length ? `<button type="button" class="btn" id="tickclear" hidden>Clear ticks</button>` : ""}</div>
          ${scalable ? (base ? `<div class="scale" role="group" aria-label="Servings"><button type="button" data-d="-1" aria-label="Fewer servings">${ic("minus")}</button>
            <span id="sv" aria-live="polite">Serves ${base}</span><button type="button" data-d="1" aria-label="More servings">${ic("plus")}</button></div>`
          : `<div class="seg" id="ks" role="group" aria-label="Scale the recipe">${[0.5, 1, 2, 3].map((k) =>
            `<button type="button" data-k="${k}" class="${k === 1 ? "on" : ""}" aria-pressed="${k === 1}">${k === 0.5 ? "½" : k}×</button>`).join("")}</div>`) : ""}
          ${r.ingredients.length ? `<ul class="ings" id="ings"></ul>` : `<p class="muted">${indexOnly ? "Only the index entry is here: the recipe is in the book." : "None listed."}</p>`}</section>
        <div><section class="stepcol" id="sec-steps"><h2>Steps</h2>${r.steps.length ? `<ol class="rsteps">${sectioned(r.steps, (x, i) => `<li data-i="${i}"><button type="button" class="b" aria-pressed="false"><span class="n">${i + 1}</span><span class="tx">${esc(x.text)}</span></button>
          ${x.timer_minutes ? `<button type="button" class="timer" data-m="${x.timer_minutes}" data-step="${i + 1}" aria-label="Timer, ${MINUTES(x.timer_minutes)}">${ic("clock")}<span>${MINUTES(x.timer_minutes)}</span></button>` : ""}</li>`)}</ol>`
          : `<p class="muted">None yet.</p>`}</section>
          ${d.notes ? `<section class="rnotes"><h2>Notes</h2><p>${esc(d.notes)}</p></section>` : ""}
          ${d.inspiration ? `<p class="rnotes">Inspired by ${esc(d.inspiration)}</p>` : ""}
          ${ADMIN && r.notes ? `<div class="private rnotes">${esc(r.notes)}</div>` : ""}</div>
      </div>
    </article>
    <div class="dock" id="dock"></div>
    ${indexOnly ? "" : `<nav class="rjump" aria-label="Jump to"><div class="seg"><button type="button" class="on" data-to="sec-ings" aria-pressed="true">Ingredients</button><button type="button" data-to="sec-steps" aria-pressed="false">Steps</button></div></nav>`}`;
  // The ingredient checklist (design section 7): ticked line positions, kept in localStorage only (one key per recipe
  // uid), dropped after 12 hours or when the recipe's items change. The hash covers the items, never the scaled
  // quantities, so rescaling keeps the ticks. Without storage the ticks last until the page is left.
  const ticks = new Set(), tickKey = "cookbooks.ticks." + r.uid;
  const itemsHash = () => {
    let h = 5381;
    for (const ch of r.ingredients.map((l) => l.item).join("\n")) h = ((h * 33) ^ ch.codePointAt(0)) >>> 0;
    return `${r.ingredients.length}:${h.toString(36)}`;
  };
  const forgetTicks = () => { try { localStorage.removeItem(tickKey); } catch { /* no storage: nothing to forget */ } };
  const saveTicks = () => {
    try {
      if (ticks.size) localStorage.setItem(tickKey, JSON.stringify({ t: Date.now(), h: itemsHash(), i: [...ticks].sort((a, b) => a - b) }));
      else localStorage.removeItem(tickKey);
    } catch { /* private mode or full: the ticks stay in the page */ }
  };
  try {
    const raw = localStorage.getItem(tickKey);
    if (raw) {
      let v = null;
      try { v = JSON.parse(raw); } catch { /* garbled: dropped below */ }
      const age = v ? Date.now() - v.t : NaN;
      if (v && Array.isArray(v.i) && age >= 0 && age <= TICK_TTL && v.h === itemsHash())
        v.i.forEach((i) => { if (Number.isInteger(i) && i >= 0 && i < r.ingredients.length) ticks.add(i); });
      else forgetTicks();
    }
  } catch { /* storage unavailable */ }
  const drawIngs = () => {
    const ul = $("#ings"); if (!ul) return;
    ul.innerHTML = sectioned(r.ingredients, (l, i) => `<li class="${ticks.has(i) ? "done" : ""}"><label><input type="checkbox" data-i="${i}" ${ticks.has(i) ? "checked" : ""}>
      <span><span class="q">${esc([qtyText(l, st.k), l.unit].filter(Boolean).join(" "))}</span> ${esc(l.item)}${l.prep_note ? `<span class="muted">, ${esc(l.prep_note)}</span>` : ""}${l.optional ? ` <span class="muted small">(optional)</span>` : ""}</span></label></li>`);
    $$("#ings input").forEach((x) => x.onchange = () => {
      x.closest("li").classList.toggle("done", x.checked);
      if (x.checked) ticks.add(+x.dataset.i); else ticks.delete(+x.dataset.i);
      saveTicks(); $("#tickclear").hidden = !ticks.size;
    });
    const c = $("#tickclear"); if (c) c.hidden = !ticks.size;
  };
  const tickClear = $("#tickclear");
  if (tickClear) tickClear.onclick = () => {
    ticks.clear(); forgetTicks(); drawIngs();
    const first = $("#ings input"); if (first) first.focus();
  };
  // The printed page has no controls, so it says how the recipe is scaled: "Serves 6", or "2× the recipe".
  const printServes = () => { $("#psv").textContent = st.servings ? `Serves ${st.servings}` : st.k !== 1 ? `${fmtQty(st.k)}× the recipe` : ""; };
  drawIngs(); printServes();
  $$(".scale button").forEach((b) => b.onclick = () => {
    st.servings = Math.max(1, Math.min(99, st.servings + +b.dataset.d));
    st.k = st.servings / base; $("#sv").textContent = `Serves ${st.servings}`; drawIngs(); printServes();
  });
  $$("#ks button").forEach((b) => b.onclick = () => {
    st.k = +b.dataset.k; drawIngs(); printServes();
    $$("#ks button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", x === b); });
  });
  // Steps: tap one when it's done. The first one not done stands out as the step to do now.
  const steps = $$(".rsteps li[data-i]");
  const markNow = () => { const now = steps.find((li) => !li.classList.contains("done")); steps.forEach((li) => li.classList.toggle("now", li === now)); };
  steps.forEach((li) => { const b = $(".b", li); b.onclick = () => { b.setAttribute("aria-pressed", li.classList.toggle("done")); markNow(); }; });
  markNow();
  // Phones: the bar at the bottom jumps between the two lists and shows which one is on screen.
  const jump = $$(".rjump button");
  if (jump.length) {
    jump.forEach((b) => b.onclick = () => $("#" + b.dataset.to).scrollIntoView());
    new IntersectionObserver(([e]) => {
      const inSteps = e.isIntersecting || e.boundingClientRect.top < 0;
      jump.forEach((b) => { const on = (b.dataset.to === "sec-steps") === inSteps; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); });
    }, { rootMargin: "0px 0px -50% 0px" }).observe($("#sec-steps"));
  }
  $$(".timer").forEach((b) => b.onclick = () => stepTimer(b));
  const wake = $("#wake");
  if (wake) {
    const lock = async () => { try { S.wake = await navigator.wakeLock.request("screen"); } catch { wake.checked = false; } };
    wake.onchange = () => { if (wake.checked) lock(); else if (S.wake) { S.wake.release().catch(() => {}); S.wake = null; } };
    document.addEventListener("visibilitychange", () => {   // the browser drops the lock when the tab is hidden
      if (document.visibilityState === "visible" && wake.isConnected && wake.checked && !S.wake) lock();
    });
  }
}
// A step's countdown: tap to start, tap again to stop. Lives in the page only (nothing is saved). While its button is
// scrolled out of sight, the time left shows in the dock at the bottom; tapping that goes back to the step.
function stepTimer(b) {
  const label = $("span", b), idle = MINUTES(+b.dataset.m);
  const stop = (text) => { clearInterval(b._t); b._t = null; b.classList.remove("on"); label.textContent = text; b.setAttribute("aria-label", `Timer, ${idle}`); if (b._dock) { b._dock.remove(); b._dock = null; } };
  if (b._t) return stop(idle);
  const end = Date.now() + +b.dataset.m * 60e3;
  b.classList.add("on"); b.setAttribute("aria-label", `Stop the timer, step ${b.dataset.step}`);
  const tick = () => {
    const left = Math.max(0, Math.round((end - Date.now()) / 1000));
    label.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
    if (!left) {
      stop("Done");
      toast(`Step ${b.dataset.step} timer done`); if (navigator.vibrate) navigator.vibrate([300, 150, 300]);
      return;
    }
    const box = $("#dock"), r = b.getBoundingClientRect();
    const away = b.isConnected && box && (r.bottom < 60 || r.top > innerHeight - 80);
    if (away && !b._dock) {
      b._dock = document.createElement("button");
      b._dock.type = "button"; b._dock.className = "timer on";
      b._dock.onclick = () => { b.scrollIntoView({ block: "center" }); b.focus({ preventScroll: true }); };
      box.append(b._dock);
    } else if (!away && b._dock) { b._dock.remove(); b._dock = null; }
    if (b._dock) b._dock.textContent = `Step ${b.dataset.step} · ${label.textContent}`;
  };
  b._t = setInterval(tick, 1000); tick();
}

// The editor's rows: section headings are rows of their own here, and become each line's `section` when saved.
function toRows(list) {
  const rows = []; let sec = null;
  for (const x of list) { if (x.section && x.section !== sec) rows.push({ sec: x.section }); sec = x.section; rows.push({ ...x }); }
  return rows;
}
function fromRows(rows) {
  let sec = null; const out = [];
  for (const x of rows) { if ("sec" in x) sec = (x.sec || "").trim() || null; else out.push({ ...x, section: sec }); }
  return out;
}
const UNITS = ["g", "kg", "ml", "l", "tsp", "tbsp", "cup", "cups", "oz", "lb", "pinch", "clove", "cloves", "can", "bunch", "slice", "slices"];
const blankLine = () => ({ quantity_text: "", unit: "", item: "", prep_note: "", optional: false });
const blankStep = () => ({ text: "", timer_minutes: "" });

/* ---------- start a house recipe from photos or pasted text ---------- */
// Photos (1 to 4, in order) are read on the server as a background job that this page polls, so a slow read never
// meets Cloudflare's 100-second limit. Pasted text is parsed on the server straight away when it has Ingredients and
// Method headings; otherwise it becomes a job too. Either way the result only fills the editor below. Everything the
// server sends back from the model is shown through esc() or as input values, never as markup.
const CAP_MAX = 4, CAP_BYTES = 24e6;   // the server's limits: 4 photos, a 25 MB request
// `into` says where the draft will go: null (a new house recipe), {recipe} (the details of a recipe in an ordinary book),
// or {book} (a new recipe in that book).
const hasDetails = (r) => !!(r && (r.detail || (r.ingredients || []).length || (r.steps || []).length));
function captureHTML(cap, into = null) {
  const canPhoto = S.features && S.features.photo_import;
  const r = into && into.recipe;
  const replaces = !!r && (hasDetails(r) || !!(cap && cap.target && cap.target.has_detail));
  const dn = cap && cap.draft && (cap.draft.name || "").trim();
  const where = !into ? "" : r ? `<p class="small muted" id="cap-into">What is read becomes the ingredients and steps of <strong>${esc(r.name)}</strong>. Its name, index heading and page stay as they are. The photos are not kept.</p>`
    : `<p class="small muted" id="cap-into">What is read becomes a new recipe in <strong>${esc(into.book.title)}</strong>. The photos are not kept.</p>`;
  const warnReplace = replaces ? `<p class="err" id="cap-replace" role="alert">This recipe already has ingredients and steps. Saving replaces them with what is in the form${cap ? "" : " once something is read"}. Undo (More → Recent changes) brings them back.</p>` : "";
  const note = cap ? `<div class="panel capnote" id="cap-note">
      <strong>Read from ${cap.source === "text" ? "your text" : `the photo${(cap.photos || 1) > 1 ? "s" : ""}`}. Check it against the original, then save.</strong>
      ${r && dn && dn.toLowerCase() !== r.name.trim().toLowerCase() ? `<p class="small" id="cap-name">The draft's name was “${esc(dn)}”. It isn't used: this recipe stays “${esc(r.name)}”.</p>` : ""}
      ${replaces ? warnReplace : ""}
      ${cap.missing.length ? `<p class="err">Not found: ${esc(cap.missing.join(", "))}. Fill ${cap.missing.length > 1 ? "them" : "it"} in below.</p>` : ""}
      ${cap.warnings.length ? `<ul class="small">${cap.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}
      ${cap.attachable ? `<label class="chk"><input type="checkbox" id="cap-attach"> Add the photo${cap.attachable > 1 ? "s" : ""} to this recipe when it's saved</label>
        <p class="small muted">Otherwise ${cap.attachable > 1 ? "they are" : "it is"} deleted from the server.</p>` : ""}</div>` : "";
  return `${note}<div class="panel capture" id="capture">
      ${where}${replaces && !cap ? warnReplace : ""}
      <div class="actions" style="margin-top:0">
        ${canPhoto ? `<button type="button" id="cap-photo">${ic("cam")}From photo</button>` : ""}
        <button type="button" id="cap-text">${ic("list")}From text</button></div>
      <div id="cap-photo-box" class="hidden">
        <p class="small muted">Up to ${CAP_MAX} photos of one recipe (a card, a notebook page, a printed page), in order. They are sent to
          Claude (Anthropic's API) to read; the result fills the form for you to check.</p>
        <div class="actions"><label class="btn">${ic("cam")}Take photo<input id="cap-snap" type="file" accept="image/*" capture="environment" class="vh"></label>
          <label class="btn">Choose photos<input id="cap-pick" type="file" accept="image/*" multiple class="vh"></label>
          <button type="button" class="primary" id="cap-read" disabled>Read recipe</button></div>
        <div id="cap-pages" class="scanpages hidden"></div></div>
      <div id="cap-text-box" class="hidden">
        <textarea id="cap-txt" rows="8" aria-label="Recipe text" placeholder="Paste a recipe: its name, then an “Ingredients” heading and a “Method” heading."></textarea>
        <p class="small muted">With those two headings it's read here; otherwise ${canPhoto ? "it's sent to Claude to read." : "add them (Claude isn't set up on this server)."}</p>
        <div class="actions"><button type="button" class="primary" id="cap-go">Read text</button></div></div>
      <div id="cap-status" class="small"></div></div>`;
}
function discardCapture(job, keepalive = false) {
  if (!job) return;
  fetch(`${API}/house/capture/${encodeURIComponent(job)}`, { method: "DELETE", keepalive }).catch(() => {});
}
// After the recipe is saved: attach the kept photos, or delete them. Returns a toast for a failed attach, else "".
async function finishCapture(recipeId, attach) {
  const job = S.capJob;
  S.capJob = null;
  if (!job) return "";
  if (!attach) { discardCapture(job); return ""; }
  try { await api(`house/capture/${encodeURIComponent(job)}/attach`, { method: "POST", body: { recipe_id: recipeId } }); return ""; }
  catch (err) { return `Saved, but the photo wasn't added: ${err.message}`; }
}
function wireCapture(params, isDirty, into = null) {
  const box = $("#capture");
  if (!box) return;
  const here = location.hash;
  const target = () => !into ? {} : into.recipe ? { recipe_id: into.recipe.id } : { book_id: into.book.id };   // where the server will be told the draft goes
  const pend = [];    // {file, url}, in the order taken
  let busyRead = false;
  const status = (html, bad) => { const st = $("#cap-status"); if (st) st.innerHTML = html ? `<div class="${bad ? "err" : "muted"}">${html}</div>` : ""; };
  const show = (which) => {
    $("#cap-photo-box").classList.toggle("hidden", which !== "photo");
    $("#cap-text-box").classList.toggle("hidden", which !== "text");
    if (which === "text") $("#cap-txt").focus();
  };
  if ($("#cap-photo")) $("#cap-photo").onclick = () => show("photo");
  $("#cap-text").onclick = () => show("text");
  const drawPages = (state) => {
    const strip = $("#cap-pages");
    strip.classList.toggle("hidden", !pend.length);
    const srv = Object.fromEntries(((state && state.photos) || []).map((p) => [p.page_no, p]));
    strip.innerHTML = pend.map((pg, i) => {
      const p = srv[i + 1];
      const pill = !p ? "" : p.status === "done" ? "read" : p.status === "error" ? "failed" : p.status === "running" ? `reading… ${p.elapsed ? p.elapsed + "s" : ""}` : "waiting";
      return `<div class="scanpage ${p ? p.status : ""}" data-i="${i}" title="${esc((p && p.error) || "")}">
        <img src="${pg.url}" alt="Photo ${i + 1}"><div class="pn">Photo ${i + 1}</div><div class="ps">${esc(pill)}</div>
        ${busyRead ? "" : `<button type="button" class="retry" data-rm="${i}" aria-label="Remove photo ${i + 1}">Remove</button>`}</div>`;
    }).join("");
    $$("[data-rm]", strip).forEach((b) => b.onclick = () => { const [x] = pend.splice(+b.dataset.rm, 1); URL.revokeObjectURL(x.url); drawPages(); });
    $("#cap-read").disabled = busyRead || !pend.length;
  };
  const addFiles = (e) => {
    const files = [...e.target.files]; e.target.value = "";
    for (const f of files) {
      if (pend.length >= CAP_MAX) { status(`At most ${CAP_MAX} photos of one recipe.`, true); break; }
      pend.push({ file: f, url: URL.createObjectURL(f) });
    }
    drawPages();
  };
  $("#cap-snap") && ($("#cap-snap").onchange = addFiles);
  $("#cap-pick") && ($("#cap-pick").onchange = addFiles);
  const load = (j, job) => {
    if (location.hash !== here) { discardCapture(job); return; }
    if (isDirty() && !confirm("Replace what's in the form with the recipe that was read?")) { discardCapture(job); return; }
    pend.forEach((p) => URL.revokeObjectURL(p.url));
    pend.length = 0;   // its previews are gone; nothing may draw them again
    if (S.capJob && S.capJob !== job) discardCapture(S.capJob);
    S.capJob = job || null;
    recipeEditView(into && into.recipe ? into.recipe.uid : null, params, { draft: j.draft, warnings: j.warnings || [],
      missing: j.missing || [], attachable: j.attachable || 0, source: j.source, photos: (j.photos || []).length, target: j.target || null })
      .then(() => window.scrollTo(0, 0)).catch((err) => toast(err.message));
  };
  const poll = async (job) => {
    const t0 = Date.now();
    for (;;) {
      await new Promise((ok) => setTimeout(ok, 2500));
      if (location.hash !== here) { discardCapture(job); return; }
      let j;
      try { j = await api(`house/capture/${encodeURIComponent(job)}`); }
      catch (err) {
        if ([400, 401, 404].includes(err.status) || Date.now() - t0 > 20 * 60000) { status(esc(err.message), true); return null; }
        continue;   // a dropped connection: keep checking
      }
      drawPages(j);
      if (j.status === "running") { status(`Reading… ${Math.round((Date.now() - t0) / 1000)}s. A dense page can take a minute.`); continue; }
      if (j.status === "error") { status(esc(j.error), true); discardCapture(job); return null; }
      return j;
    }
  };
  $("#cap-read").onclick = async () => {
    if (busyRead || !pend.length) return;
    const total = pend.reduce((n, p) => n + p.file.size, 0);
    if (total > CAP_BYTES) { status("Those photos are too large to send together. Use fewer, or smaller ones.", true); return; }
    const fd = new FormData();
    pend.forEach((p) => fd.append("file", p.file));
    for (const [k, v] of Object.entries(target())) fd.append(k, v);
    busyRead = true; drawPages(); status("Sending…");
    try {
      const r = await api("house/capture/photos", { method: "POST", body: fd });
      const j = await poll(r.job);
      if (j) load(j, r.job);
    } catch (err) { status(esc(err.message), true); }
    finally { busyRead = false; if ($("#cap-pages")) drawPages(); }
  };
  $("#cap-go").onclick = () => busy($("#cap-go"), async () => {
    const text = $("#cap-txt").value;
    if (!text.trim()) { status("Paste the recipe's text first.", true); return; }
    status("Reading…");
    try {
      const r = await api("house/capture/text", { method: "POST", body: { text, ...target() } });
      if (r.job) { const j = await poll(r.job); if (j) load(j, r.job); }
      else load(r, null);
    } catch (err) { status(esc(err.message), true); }
  });
}

// `cap`: a recipe just read from photos or pasted text ({draft, warnings, missing, attachable, source, target}). It
// fills the form as an unsaved draft; nothing is stored until Save. The capture's job id is S.capJob.
// #/recipe/new?book=<id> (an ordinary cookbook) is a new recipe in that book, saved in one request with its details.
async function recipeEditView(uid, params, cap = null) {
  const r = uid ? await api("recipes/by-uid/" + uid) : null;
  let tbook = null;
  if (!r && params.get("book")) {
    const b = await api("books/" + encodeURIComponent(params.get("book")));
    if (b.kind !== "house") {
      if (b.kind || b.status === "wanted") throw new Error("A recipe can only be added from a photo or text to a cookbook on your shelves.");
      tbook = b;
    }
  }
  // A recipe in an ordinary book is edited here too, but only its details: its name, heading and page stay as they
  // are (edit those from the book), it can't be deleted from here, and it saves through its own route.
  const ordinary = !!r && r.book.kind !== "house";
  const house = r ? r.book : tbook ? null : await api("house");
  const into = ordinary ? { recipe: r } : tbook ? { book: tbook } : null;
  const src = (cap && cap.draft) || r || null;
  const d = (src && src.detail) || {};
  const ret = params.get("return") || "";
  const rows = { ing: toRows(src ? src.ingredients : []), step: toRows(src ? src.steps : []) };
  if (!rows.ing.length) rows.ing.push(blankLine());
  if (!rows.step.length) rows.step.push(blankStep());
  const cancelTo = r ? `#/recipe/${r.uid}` : `#/book/${tbook ? tbook.id : house.id}`;
  const v = (k) => esc(d[k] ?? "");
  view.innerHTML = `<a class="back" href="${cancelTo}">${ic("left")}${esc(r ? r.name : tbook ? tbook.title : house.title)}</a>
    <h1>${ordinary ? "Ingredients and steps" : r ? "Edit recipe" : tbook ? "New recipe in this book" : "New recipe"}</h1>
    ${!r || ordinary ? captureHTML(cap, into) : ""}
    <form id="rf-edit" class="redit" autocomplete="off">
      ${ordinary ? `<p class="small muted" id="rname"><strong>${esc(r.name)}</strong>${r.heading || r.page ? ` · ${esc([r.heading, r.page && `p. ${r.page}`].filter(Boolean).join(" · "))}` : ""}.
        The name, index heading and page are edited from the book.</p>`
        : `<label class="f">Name<input name="name" required maxlength="200" value="${esc(r ? r.name : ((cap && cap.draft.name) || params.get("title") || "").slice(0, 200))}"></label>`}
      ${tbook ? `<div class="row2 wide"><label class="f">Index heading <span class="small">(optional)</span><input name="heading" maxlength="200" placeholder="e.g. Chicken"></label>
        <label class="f">Page<input name="page" maxlength="200" inputmode="numeric"></label></div>` : ""}
      <label class="f">Description<textarea name="description" rows="2">${v("description")}</textarea></label>
      <div class="row3">
        <label class="f">Serves<input name="servings" inputmode="numeric" value="${v("servings")}"></label>
        <label class="f">Makes<input name="yield_text" placeholder="e.g. 1 loaf" value="${v("yield_text")}"></label></div>
      <div class="row3">
        <label class="f">Prep (min)<input name="prep_minutes" inputmode="numeric" value="${v("prep_minutes")}"></label>
        <label class="f">Cook (min)<input name="cook_minutes" inputmode="numeric" value="${v("cook_minutes")}"></label>
        <label class="f">Total (min)<input name="total_minutes" inputmode="numeric" value="${v("total_minutes")}"></label></div>
      <label class="f">Methods <span class="small">(comma separated)</span><input name="methods" placeholder="braise, grill" value="${esc((d.methods || []).join(", "))}"></label>
      <label class="f">Equipment <span class="small">(comma separated)</span><input name="equipment" placeholder="Dutch oven" value="${esc((d.equipment || []).join(", "))}"></label>
      <h2>Ingredients</h2>
      <ul class="erows" id="ing-rows"></ul>
      <div class="actions"><button type="button" data-add="ing">${ic("plus")}Ingredient</button><button type="button" data-add="ing-sec">${ic("plus")}Section</button></div>
      <h2>Steps</h2>
      <ol class="erows steps-e" id="step-rows"></ol>
      <div class="actions"><button type="button" data-add="step">${ic("plus")}Step</button><button type="button" data-add="step-sec">${ic("plus")}Section</button></div>
      <label class="f">Notes<textarea name="notes" rows="3">${v("notes")}</textarea></label>
      <label class="f">Inspiration <span class="small">(where the idea came from)</span><input name="inspiration" value="${v("inspiration")}"></label>
      <p class="small muted" id="ret-note"></p>
      <div class="savebar">
        ${r && !ordinary ? `<button type="button" class="danger" id="rdel">Delete</button>` : "<span></span>"}
        <span class="actions" style="margin:0"><a class="btn" href="${cancelTo}">Cancel</a><button class="primary" id="rsave">Save</button></span>
      </div>
      <datalist id="dl-units">${UNITS.map((u) => `<option value="${u}">`).join("")}</datalist>
    </form>`;
  const form = $("#rf-edit");
  form.addEventListener("keydown", (e) => {   // a phone's Go key in a one-line field must not save half a recipe
    if (e.key === "Enter" && e.target.tagName === "INPUT") e.preventDefault();
  });
  const ctl = (i, n) => `<div class="ectl"><button type="button" data-a="up" aria-label="Move up" ${i ? "" : "disabled"}>${ic("up")}</button>
    <button type="button" data-a="down" aria-label="Move down" ${i < n - 1 ? "" : "disabled"}>${ic("down")}</button><button type="button" data-a="del" aria-label="Remove">${ic("x")}</button></div>`;
  const rowHTML = {
    ing: (x, i, n) => "sec" in x ? `<li class="erow sec" data-i="${i}"><div class="ef"><input data-k="sec" placeholder="Section, e.g. For the sauce" aria-label="Ingredient section" value="${esc(x.sec)}"></div>${ctl(i, n)}</li>`
      : `<li class="erow" data-i="${i}"><div class="ef iline">
          <input data-k="quantity_text" placeholder="Qty" aria-label="Quantity" value="${esc(x.quantity_text)}">
          <input data-k="unit" placeholder="Unit" aria-label="Unit" list="dl-units" value="${esc(x.unit)}">
          <input data-k="item" placeholder="Ingredient" aria-label="Ingredient" enterkeyhint="next" value="${esc(x.item)}">
          <input data-k="prep_note" placeholder="Note, e.g. finely chopped" aria-label="Note" value="${esc(x.prep_note)}">
          <label class="chk"><input type="checkbox" data-k="optional" ${x.optional ? "checked" : ""}> optional</label></div>${ctl(i, n)}</li>`,
    step: (x, i, n) => "sec" in x ? `<li class="erow sec" data-i="${i}"><div class="ef"><input data-k="sec" placeholder="Section, e.g. The day before" aria-label="Step section" value="${esc(x.sec)}"></div>${ctl(i, n)}</li>`
      : `<li class="erow" data-i="${i}"><div class="ef step"><textarea data-k="text" rows="2" placeholder="What to do" aria-label="Step">${esc(x.text)}</textarea>
          <input data-k="timer_minutes" inputmode="numeric" placeholder="Timer (min)" aria-label="Timer in minutes" value="${esc(x.timer_minutes ?? "")}"></div>${ctl(i, n)}</li>`,
  };
  const dirty = () => { S.dirty = true; window.onbeforeunload = () => true; };
  const draw = (kind, focus) => {
    const ul = $(kind === "ing" ? "#ing-rows" : "#step-rows"), list = rows[kind];
    ul.innerHTML = list.map((x, i) => rowHTML[kind](x, i, list.length)).join("");
    $$(".erow", ul).forEach((li) => {
      const i = +li.dataset.i;
      $$("[data-k]", li).forEach((el) => el.addEventListener(el.type === "checkbox" ? "change" : "input", () => {
        list[i][el.dataset.k] = el.type === "checkbox" ? el.checked : el.value; dirty();
      }));
      $$(".ectl button", li).forEach((b) => b.onclick = () => {
        const a = b.dataset.a, j = a === "up" ? i - 1 : i + 1;
        if (a === "del") list.splice(i, 1);
        else [list[i], list[j]] = [list[j], list[i]];
        if (!list.length) list.push(kind === "ing" ? blankLine() : blankStep());
        dirty(); draw(kind, a === "del" ? null : j);
      });
      // Enter in the last ingredient's name adds the next row, so a list can be typed without the mouse
      const item = $("[data-k=item]", li);
      if (item) item.onkeydown = (e) => {
        if (e.key !== "Enter") return;
        e.preventDefault();
        if (i === list.length - 1) { list.push(blankLine()); draw(kind, list.length - 1); }
        else { const nx = $(`.erow[data-i="${i + 1}"] input`, ul); if (nx) nx.focus(); }
      };
    });
    if (focus != null) { const el = $(`.erow[data-i="${focus}"] [data-k]`, ul); if (el) el.focus(); }
  };
  draw("ing"); draw("step");
  if (!r || ordinary) wireCapture(params, () => S.dirty, into);
  if (cap) dirty();   // a draft that was read, not yet saved
  $$("[data-add]", form).forEach((b) => b.onclick = () => {
    const [kind, sec] = b.dataset.add.split("-");
    rows[kind].push(sec ? { sec: "" } : kind === "ing" ? blankLine() : blankStep());
    dirty(); draw(kind, rows[kind].length - 1);
  });
  $$("input[name], textarea[name]", form).forEach((el) => el.addEventListener("input", dirty));
  if (ret) {   // the server decides whether the return link may be followed; this only labels the button
    try {
      const c = await api("house/return-check?url=" + encodeURIComponent(ret));
      if (c.ok) $("#rsave").textContent = c.host ? `Save and return to ${c.host}` : "Save and go back";
      else $("#ret-note").textContent = "The link to return to isn't on the allowed list (RETURN_URL_ORIGINS), so saving opens the recipe here.";
    } catch { /* the label stays "Save" */ }
  }
  form.onsubmit = (e) => {
    e.preventDefault();
    busy($("#rsave"), async () => {
      const f = Object.fromEntries(new FormData(form));
      const body = { ...f, methods: f.methods.split(","), equipment: f.equipment.split(","),
        ingredients: fromRows(rows.ing), steps: fromRows(rows.step), ...(ret ? { return: ret } : {}) };
      const empty = !body.ingredients.some((x) => (x.item || "").trim() || (x.quantity_text || "").trim() || (x.unit || "").trim() || (x.prep_note || "").trim())
        && !body.steps.some((x) => (x.text || "").trim());   // blank rows are dropped by the server
      if (ordinary && empty && r.detail
          && !confirm("With no ingredients and no steps, this recipe goes back to an index entry and its notes and times are removed too. Undo (More → Recent changes) brings them back. Continue?")) return;
      if (ordinary && cap && !empty && (hasDetails(r) || (cap.target && cap.target.has_detail))
          && !confirm(`“${r.name}” already has ingredients and steps. Replace them with what is in the form? Undo (More → Recent changes) brings them back.`)) return;
      let saved;
      try {
        saved = await api(ordinary ? `recipes/${r.id}/details` : tbook ? `books/${tbook.id}/recipes/details` : r ? `house/recipes/${r.id}` : "house/recipes",
          { method: r ? "PUT" : "POST", body });
      } catch (err) {   // the form stays open and nothing typed is lost: copy it somewhere, or fix the cause and save again
        if (err.status === 404 && (ordinary || tbook)) throw new Error(`${ordinary ? "That recipe was deleted" : "That book was removed"}, so this can't be saved. Your changes are still in the form.`);
        throw err;
      }
      S.dirty = false; window.onbeforeunload = null;
      const photoNote = r && !ordinary ? "" : await finishCapture(saved.id, $("#cap-attach") && $("#cap-attach").checked);
      if (saved.return_url) { location.assign(saved.return_url); return; }
      toast(photoNote || (saved.return_refused ? "Saved. That return link isn't allowed, so here's the recipe." : "Saved"));
      location.hash = `#/recipe/${saved.uid}`;
    });
  };
  const del = $("#rdel");
  if (del) del.onclick = () => busy(del, async () => {
    if (!confirm(`Delete “${r.name}”? Its ingredients, steps and photos go too. Undo (More → Recent changes) brings back everything but the photos.`)) return;
    await api("recipes/" + r.id, { method: "DELETE" });
    S.dirty = false; window.onbeforeunload = null; toast("Deleted"); location.hash = `#/book/${house.id}`;
  });
}

/* ---------- shelf locations (editor) ---------- */
// <option>s for a location <select>: the full path is the label ("Kitchen › Pantry › Shelf 2"); `skip` is a Set of ids to leave out.
function locationOptions(list, selected, { none = "(none)", skip = null } = {}) {
  const cur = String(selected ?? "");
  return `<option value="">${esc(none)}</option>` + list.filter((l) => !skip || !skip.has(l.id)).map((l) =>
    `<option value="${l.id}" ${String(l.id) === cur ? "selected" : ""}>${esc(l.path)}</option>`).join("");
}
// The picker's "Manage" button: edit the tree in a dialog, then rebuild the <select> (a deleted shelf falls back to "(none)").
function wireLocationPicker(form) {
  const btn = $("#loc-manage", form);
  if (!btn) return;
  btn.onclick = () => locationsManager(async () => {
    const sel = $("#loc-pick", form);
    if (!sel) return;
    try { sel.innerHTML = locationOptions((await api("locations")).locations, sel.value); } catch (e) { toast(e.message); }
  });
}
// Add, rename, move, reorder and delete locations. Tap a location to see its actions. Feedback is drawn inside the
// dialog: the page's toast sits behind a modal. `changed()` runs once on close if anything was edited.
function locationsManager(changed = () => {}) {
  const d = document.createElement("dialog");
  d.className = "locmgr";
  d.setAttribute("aria-label", "Shelf locations");
  let locs = [], sel = null, mode = null, err = "", note = "", dirty = false;
  let keep = null;   // the control that was used: each change redraws the dialog, and focus goes back to it
  const kids = (parent) => locs.filter((l) => l.parent_id === parent);          // tree order, so siblings are in sort order
  const below = (id) => { const s = new Set([id]); for (const l of locs) if (s.has(l.parent_id)) s.add(l.id); return s; };   // id and its descendants
  const books = (n) => `${n} book${n === 1 ? "" : "s"}`;
  const panel = (l) => {
    const sibs = kids(l.parent_id), i = sibs.findIndex((s) => s.id === l.id);
    if (mode === "rename") return `<div class="lm-act"><input id="lm-in" value="${esc(l.name)}" maxlength="80" aria-label="Name">
      <button type="button" class="primary" data-do="rename">Save</button><button type="button" data-do="cancel">Cancel</button></div>`;
    if (mode === "add") return `<div class="lm-act"><input id="lm-in" placeholder="New location inside ${esc(l.name)}" maxlength="80" aria-label="New location name">
      <button type="button" class="primary" data-do="add">Add</button><button type="button" data-do="cancel">Cancel</button></div>`;
    if (mode === "move") return `<div class="lm-act"><select id="lm-in" aria-label="Move to">${locationOptions(locs, l.parent_id, { none: "(top level)", skip: below(l.id) })}</select>
      <button type="button" class="primary" data-do="move">Move</button><button type="button" data-do="cancel">Cancel</button></div>`;
    return `<div class="lm-act">
      <button type="button" data-do="up" aria-label="Move up" ${i === 0 ? "disabled" : ""}>${ic("up")}</button>
      <button type="button" data-do="down" aria-label="Move down" ${i === sibs.length - 1 ? "disabled" : ""}>${ic("down")}</button>
      <button type="button" data-do="addform">Add inside</button><button type="button" data-do="renameform">Rename</button>
      <button type="button" data-do="moveform">Move</button><button type="button" class="danger" data-do="delete">Delete</button></div>`;
  };
  const row = (l) => `<li class="${l.id === sel ? "on" : ""}" style="--d:${+l.depth}">
    <button type="button" class="lm-name" data-sel="${l.id}" aria-expanded="${l.id === sel}"><span>${esc(l.name)}</span><span class="muted small">${books(l.n)}</span></button>
    ${l.id === sel ? panel(l) : ""}</li>`;
  const render = () => {
    d.innerHTML = `<div class="lm-head"><h2>Shelf locations</h2><button type="button" data-do="close">Done</button></div>
      <p class="small muted">Rooms, shelves, anything nested. A book is in one location. Tap a location to change it. Locations that hold a book show on the public catalog.</p>
      ${err ? `<p class="lm-err" role="alert">${esc(err)}</p>` : note ? `<p class="lm-note" role="status">${esc(note)}</p>` : ""}
      <ul class="lm-list">${locs.length ? locs.map(row).join("") : `<li class="empty">No locations yet. Add a room below.</li>`}</ul>
      <div class="lm-add"><input id="lm-top" placeholder="New top-level location" maxlength="80" aria-label="New top-level location">
        <button type="button" class="primary" data-do="addtop">Add</button></div>`;
    const f = $("#lm-in", d);
    if (f) { f.focus(); if (f.select) f.select(); }
    else {   // the same button if it's still there (↑ ↓), else the selected location, else Done
      const k = keep && $(keep, d), other = { '[data-do="up"]': '[data-do="down"]', '[data-do="down"]': '[data-do="up"]' }[keep];
      const k2 = other && $(other, d);   // moved to the end of its shelf: ↓ is disabled now, so ↑
      ((k && !k.disabled && k) || (k2 && !k2.disabled && k2) || (sel != null && $(`[data-sel="${sel}"]`, d)) || $("[data-do=close]", d)).focus();
    }
    keep = null;
    const on = $("li.on", d);
    if (on) on.scrollIntoView({ block: "nearest" });     // the action bar can sit below the fold of a long list
  };
  const reload = async () => { locs = (await api("locations")).locations; };
  const run = async (btn, fn) => {
    if (btn.disabled) return;
    btn.disabled = true;
    try { await fn(); dirty = true; err = ""; }
    catch (e) { err = e.message; note = ""; }
    render();
  };
  d.addEventListener("click", (e) => {
    const t = e.target.closest("button");
    if (!t) return;
    keep = t.dataset.sel ? `[data-sel="${t.dataset.sel}"]` : t.dataset.do === "addtop" ? "#lm-top" : t.dataset.do ? `[data-do="${t.dataset.do}"]` : null;
    if (t.dataset.sel) { const id = +t.dataset.sel; sel = sel === id ? null : id; mode = null; err = note = ""; return render(); }
    const l = locs.find((x) => x.id === sel), v = ($("#lm-in", d) || {}).value, act = t.dataset.do;
    if (act === "close") return d.close();
    if (act === "cancel") { mode = null; err = ""; return render(); }
    if (act === "addform" || act === "renameform" || act === "moveform") { mode = act.replace("form", ""); err = note = ""; return render(); }
    if (act === "addtop") return run(t, async () => {
      const name = $("#lm-top", d).value;
      const r = await api("locations", { method: "POST", body: { name, parent_id: null } });
      await reload(); note = `Added “${r.location.name}”.`;
    });
    if (!l) return;
    if (act === "add") return run(t, async () => {
      const r = await api("locations", { method: "POST", body: { name: v, parent_id: l.id } });
      await reload(); mode = null; note = `Added “${r.location.name}” inside “${l.name}”.`;
    });
    if (act === "rename") return run(t, async () => {
      await api("locations/" + l.id, { method: "PUT", body: { name: v } });
      await reload(); mode = null; note = "Renamed.";
    });
    if (act === "move") return run(t, async () => {
      await api("locations/" + l.id, { method: "PUT", body: { parent_id: v === "" ? null : +v } });
      await reload(); mode = null; note = `Moved “${l.name}”.`;
    });
    if (act === "up" || act === "down") return run(t, async () => {
      const ids = kids(l.parent_id).map((s) => s.id), i = ids.indexOf(l.id), j = i + (act === "up" ? -1 : 1);
      if (j < 0 || j >= ids.length) return;
      [ids[i], ids[j]] = [ids[j], ids[i]];
      locs = (await api("locations/reorder", { method: "POST", body: { parent_id: l.parent_id, ids } })).locations; note = "";
    });
    if (act === "delete") {
      const subs = below(l.id).size - 1;
      const msg = `Delete “${l.path}”?` + (subs ? ` Its ${subs} sub-location${subs === 1 ? "" : "s"} will be deleted too.` : "")
        + (l.n ? ` ${books(l.n)} will become unshelved.` : " No books are shelved there.");
      if (!confirm(msg)) return;
      return run(t, async () => {
        const r = await api("locations/" + l.id, { method: "DELETE" });
        await reload(); sel = null; mode = null;
        note = `Deleted “${l.name}”${r.books_unshelved ? `: ${books(r.books_unshelved)} unshelved` : ""}.`;
      });
    }
  });
  d.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.target.tagName !== "INPUT") return;
    e.preventDefault();
    const go = e.target.id === "lm-top" ? $("[data-do=addtop]", d) : $("button.primary", e.target.parentElement);
    if (go) go.click();
  });
  d.addEventListener("cancel", (e) => { if (mode) { e.preventDefault(); mode = null; render(); } });   // Esc backs out of an open form first
  d.addEventListener("close", () => { d.remove(); if (dirty) changed(); });
  document.body.append(d);
  d.innerHTML = `<p class="muted">Loading…</p>`;
  openModal(d);
  reload().then(render).catch((e) => { err = e.message; render(); });
}

/* ---------- edit / add ---------- */
function bookForm(b = {}) {
  const f = S.facets || { cuisines: [], tags: [], publishers: [] };
  return `<form class="grid2" id="bf" autocomplete="off">
    <label class="f full">Title<input name="title" required value="${esc(b.title)}"></label>
    <label class="f full">Subtitle<input name="subtitle" value="${esc(b.subtitle)}"></label>
    <label class="f full">Authors <span class="small">(separate with semicolons)</span><input name="authors" value="${esc((b.authors || []).join("; "))}"></label>
    <label class="f">Publisher<input name="publisher" list="dl-pub" value="${esc(b.publisher)}"></label>
    <label class="f">Year<input name="year" inputmode="numeric" value="${esc(b.year)}"></label>
    <label class="f">Cuisine<input name="cuisine" list="dl-cuisine" value="${esc(b.cuisine)}"></label>
    <label class="f">ISBN<input name="isbn" inputmode="numeric" value="${esc(b.isbn)}"></label>
    <label class="f">Format<input name="format" list="dl-format" value="${esc(b.format)}"></label>
    <label class="f">Digital copy<select name="digital"><option value="">None</option>${Object.entries(DIGITAL).map(([k, t]) =>
      `<option value="${k}" ${b.digital === k ? "selected" : ""}>${t}</option>`).join("")}</select></label>
    <datalist id="dl-format"><option value="Hardcover"><option value="Paperback"><option value="Spiral-bound"><option value="Ebook"></datalist>
    <label class="f full">Tags <span class="small">(comma separated)</span><input name="tags" list="dl-tags" value="${esc((b.tags || []).join(", "))}"></label>
    <label class="f full">Description <span class="small">(public)</span><textarea name="description">${esc(b.description)}</textarea></label>
    <label class="f">Status<select name="status">${Object.entries(STATUS).map(([k, t]) => `<option value="${k}" ${(b.status || "owned") === k ? "selected" : ""}>${t}</option>`).join("")}</select></label>
    <label class="f">Loaned to<input name="loaned_to" value="${esc(b.loaned_to)}"></label>
    ${b.kind ? "" : wantFields(b)}
    <label class="f">Rating<select name="rating"><option value="">Not rated</option>${Array.from({ length: 21 }, (_, i) => i / 2).map((v) =>
      `<option value="${v}" ${b.rating === v ? "selected" : ""}>${starLabel(v)}</option>`).join("")}</select></label>
    ${b.kind === "online" ? "" : `<label class="f">Visible to<select name="visibility">
      <option value="public" ${(b.visibility || "public") === "public" ? "selected" : ""}>Everyone (public catalog)</option>
      <option value="members" ${b.visibility === "members" ? "selected" : ""}>Signed-in members only</option></select></label>`}
    ${b.kind ? "" : `<div class="fld full"><label for="loc-pick">Location <span class="small">(shown on the public catalog)</span></label>
      <div class="locpick"><select id="loc-pick" name="location_id">${locationOptions(f.locations || [], b.location_id)}</select>
        <button type="button" id="loc-manage">Manage</button></div></div>`}
    <label class="chk" style="align-self:end"><input type="checkbox" name="signed" ${b.signed ? "checked" : ""}> Signed copy</label>
    <label class="f full">Private notes <span class="small">(only visible when signed in)</span><textarea name="private_notes">${esc(b.private_notes)}</textarea></label>
    ${b.needs_review ? `<label class="chk full review"><input type="checkbox" name="clear_review"> Mark reviewed (${esc(b.needs_review)})</label>` : ""}
    <input type="hidden" name="cover_url" value="">
    <datalist id="dl-pub">${(f.publishers || []).map((p) => `<option value="${esc(p)}">`).join("")}</datalist>
    <datalist id="dl-cuisine">${f.cuisines.map((c) => `<option value="${esc(c.name)}">`).join("")}</datalist>
    <datalist id="dl-tags">${f.tags.map((t) => `<option value="${esc(t.name)}">`).join("")}</datalist>
  </form>`;
}
function readForm(form) {
  const fd = new FormData(form);
  const o = Object.fromEntries(fd);
  o.authors = (o.authors || "").split(";").map((s) => s.trim()).filter(Boolean);
  o.tags = (o.tags || "").split(",").map((s) => s.trim()).filter(Boolean);
  o.signed = fd.has("signed");
  if (fd.has("clear_review")) o.needs_review = "";
  delete o.clear_review;
  if (!o.cover_url) delete o.cover_url;
  if (o.status !== "wanted") WANT_KEYS.forEach((k) => delete o[k]);
  else o.exact_edition = fd.has("exact_edition");   // an unchecked box isn't in the form data; a disabled one never is
  return o;
}
function fillForm(form, r, { overwrite = false } = {}) {
  const set = (n, v) => { const el = form.elements[n]; if (el && v != null && v !== "" && (overwrite || !el.value)) el.value = v; };
  const isbnBefore = form.elements.isbn && form.elements.isbn.value;
  set("title", r.title); set("subtitle", r.subtitle); set("publisher", r.publisher || (r.publishers || [])[0]);
  set("year", r.year); set("isbn", r.isbn || (r.isbns || [])[0]);
  if (form.elements.isbn && form.elements.isbn.value !== isbnBefore) form.elements.isbn.dispatchEvent(new Event("input", { bubbles: true }));  // "This edition only" follows it
  if (r.authors && r.authors.length) set("authors", r.authors.join("; "));
  if (r.cover_url) { form.elements.cover_url.value = r.cover_url; showCoverChoice(r.cover_url); }
}
function showCoverChoice(url) {
  const el = $("#newcover");
  if (!el) return;
  el.innerHTML = `<div class="cover"><img src="${esc(url)}" alt=""></div><span class="small muted">Cover will be saved with the book</span>`;
  // a listener, not an inline onerror: the Content-Security-Policy allows no inline script
  $("img", el).addEventListener("error", () => { el.innerHTML = `<span class="muted">No cover image available</span>`; });
}

async function editView(id) {
  if (!S.facets) await loadFacets();
  const b = await api("books/" + id);
  view.innerHTML = `<a class="back" href="#/book/${id}">${ic("left")}${esc(b.title)}</a><h1>Edit book</h1>
    <div class="panel"><div class="coverpick">${coverHTML(b)}
      <div style="display:grid;gap:8px"><label class="btn">${ic("cam")}Take cover photo<input id="cf-snap" type="file" accept="image/*" capture="environment" class="vh"></label>
      <label class="btn">Choose cover image<input id="cf-pick" type="file" accept="image/*" class="vh"></label>
      <button id="ol">Find matches on Open Library</button></div><div id="newcover" class="coverpick"></div></div>
      <div id="cands" class="cands"></div></div>
    ${bookForm(b)}
    <div class="actions formend"><button class="primary" id="save">Save</button><a class="btn" href="#/book/${id}">Cancel</a>
      <button class="danger" id="delete">Delete book</button></div>`;
  const form = $("#bf");
  wireLocationPicker(form);
  wireWantFields(form);
  // camera and gallery are separate inputs: `capture` makes Android skip the gallery
  const uploadCover = async (e) => {
    if (!e.target.files[0]) return;
    const fd = new FormData(); fd.append("file", e.target.files[0]);
    try { await api(`books/${id}/cover`, { method: "POST", body: fd }); toast("Cover updated"); editView(id); } catch (err) { toast(err.message); }
  };
  $("#cf-snap").onchange = uploadCover;
  $("#cf-pick").onchange = uploadCover;
  $("#ol").onclick = () => findMatches(form, $("#cands"));
  $("#save").onclick = () => busy($("#save"), async () => {
    if (!form.reportValidity()) return;
    try { await api("books/" + id, { method: "PUT", body: readForm(form) }); S.facets = null; toast("Saved"); location.hash = `#/book/${id}`; }
    catch (e) { toast(e.message); }
  });
  $("#delete").onclick = () => busy($("#delete"), async () => {
    if (!confirm(`Delete “${b.title}” and its ${b.recipes.length} recipes? You can undo it under More → Recent changes, but its cover and photos are deleted for good.`)) return;
    await api("books/" + id, { method: "DELETE" }); S.facets = null; toast("Deleted"); location.hash = "#/";
  });
}

async function findMatches(form, box) {
  const title = form.elements.title.value, author = form.elements.authors.value.split(";")[0] || "";
  box.innerHTML = `<span class="muted">Searching…</span>`;
  try {
    const { results } = await api(`lookup/search?title=${encodeURIComponent(title)}&author=${encodeURIComponent(author)}`);
    if (!results.length) { box.innerHTML = `<span class="muted">No matches. Try trimming the title or author.</span>`; return; }
    box.innerHTML = results.map((r, i) => `<div class="cand">
      ${r.cover_url ? `<img src="${esc(r.cover_url.replace("-L.", "-S."))}" alt="">` : `<div class="noimg"></div>`}
      <div><strong>${esc(r.title)}</strong>${r.subtitle ? `: ${esc(r.subtitle)}` : ""}<div class="small muted">${esc(r.authors.join(", "))}${r.year ? " · " + r.year : ""}
      ${r.publishers[0] ? " · " + esc(r.publishers[0]) : ""}${r.isbns.length ? ` · ${r.isbns.length} ISBN${r.isbns.length > 1 ? "s" : ""}` : ""}</div></div>
      <button data-i="${i}">Use</button></div>`).join("");
    $$("button[data-i]", box).forEach((btn) => btn.onclick = () => {
      fillForm(form, results[+btn.dataset.i]);
      box.innerHTML = `<span class="small muted">Filled empty fields from Open Library. Review, then Save.</span>`;
    });
  } catch (e) { box.innerHTML = `<span class="muted">${esc(e.message)}</span>`; }
}

async function addView() {
  if (!S.facets) await loadFacets();
  const canScan = "BarcodeDetector" in window && window.isSecureContext;
  view.innerHTML = `<h1>Add a book</h1>
    <div class="panel">
      <p class="small muted" style="margin-top:0">Scan the barcode on the back cover, or type the ISBN. Details and the cover are filled in for you.</p>
      <div class="isbnrow">${canScan ? `<button class="primary" id="scan">${ic("cam")}Scan barcode</button>` : ""}
        <input id="isbn" inputmode="numeric" placeholder="ISBN (10 or 13 digits)" aria-label="ISBN"><button id="look">Look up</button></div>
      ${!canScan ? `<p class="small muted">Barcode scanning needs Chrome on Android over HTTPS (the site's public address, not the LAN IP).</p>` : ""}
      <div id="lookres" class="small" style="margin-top:10px"></div>
      <div id="newcover" class="coverpick" style="margin-top:10px"></div>
    </div>
    <label class="chk panel"><input type="checkbox" id="dont-own"> Don't own it yet: add it to the wanted list (kept off the catalog)</label>
    ${bookForm({})}
    <div class="actions"><button class="primary" id="save">Save book</button><button id="ol">Find matches by title</button></div>
    <div id="cands" class="cands panel hidden"></div>`;
  const form = $("#bf");
  wireLocationPicker(form);
  wireWantFields(form, $("#dont-own"));
  const look = async (raw) => {
    const out = $("#lookres"); out.textContent = "Looking up…";
    try {
      const r = await api("lookup/isbn/" + encodeURIComponent(raw));
      form.elements.isbn.value = r.isbn;
      if (r.existing) { out.innerHTML = `Already in the catalog: <a href="#/book/${r.existing.id}">${esc(r.existing.title)}</a>`; return; }
      if (!r.result) { out.innerHTML = `No details found for ${esc(r.isbn)}. Fill in the form by hand.`; return; }
      fillForm(form, r.result, { overwrite: true });
      out.innerHTML = `Found on ${esc(r.result.source)}. Check the details, add cuisine and tags, then save.`;
    } catch (e) { out.textContent = e.message; }
  };
  $("#look").onclick = () => look($("#isbn").value);
  $("#isbn").onkeydown = (e) => { if (e.key === "Enter") look(e.target.value); };
  if (canScan) $("#scan").onclick = () => scanBarcode().then((code) => { if (code) { $("#isbn").value = code; look(code); } });
  $("#ol").onclick = () => { $("#cands").classList.remove("hidden"); findMatches(form, $("#cands")); };
  $("#save").onclick = () => busy($("#save"), async () => {
    if (!form.reportValidity()) return;
    try {
      const b = await api("books", { method: "POST", body: readForm(form) });
      S.facets = null; toast("Added " + b.title); location.hash = `#/book/${b.id}`;
    } catch (e) {
      toast(e.message);
      if (e.status === 409 && e.data.book_id) $("#lookres").innerHTML = `<a href="#/book/${e.data.book_id}">Open the existing book</a>`;
    }
  });
}

async function scanBarcode() {
  const det = new BarcodeDetector({ formats: ["ean_13", "upc_a"] });
  const ov = document.createElement("div");
  ov.className = "scan";
  ov.innerHTML = `<video playsinline muted></video><div class="reticle"></div><div class="bar"><span>Point at the barcode</span><button>Cancel</button></div>`;
  document.body.append(ov);
  let stream, done = false, onNav;
  const stop = () => { done = true; window.removeEventListener("hashchange", onNav); stream && stream.getTracks().forEach((t) => t.stop()); ov.remove(); };
  return new Promise(async (resolve) => {
    onNav = () => { stop(); resolve(null); };
    window.addEventListener("hashchange", onNav);
    $("button", ov).onclick = () => { stop(); resolve(null); };
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 1280 } } });
    } catch (e) { stop(); toast("Camera unavailable: " + e.message); return resolve(null); }
    if (done) { stream.getTracks().forEach((t) => t.stop()); return resolve(null); }
    const video = $("video", ov); video.srcObject = stream; await video.play();
    const tick = async () => {
      if (done) return;
      try {
        const codes = await det.detect(video);
        const hit = codes.map((c) => c.rawValue).find((v) => /^97[89]\d{10}$/.test(v));
        if (hit) { navigator.vibrate && navigator.vibrate(60); stop(); return resolve(hit); }
      } catch { /* frame not ready */ }
      setTimeout(tick, 180);
    };
    tick();
  });
}

/* ---------- index import ---------- */
async function indexView(id) {
  const b = await api("books/" + id);
  view.innerHTML = `<a class="back" href="#/book/${id}">${ic("left")}${esc(b.title)}</a><h1>Import index</h1>
    <div class="panel">
      <p class="small muted" style="margin-top:0">Photograph every page of the book's index in order with <strong>Take photo</strong>
      (or pick them all with <strong>Choose photos</strong>); the pages are read in the background and merged into one table to check
      and add in one go. Or paste the index text: Google Lens on Android can copy it from a photo. Lines without a page number
      become headings (like “Chicken”), and the lowercase or indented lines under them become sub-entries.</p>
      <div class="actions" style="margin-top:0"><span id="photobtns"><label class="btn primary">${ic("cam")}Take photo<input id="snap" type="file" accept="image/*" capture="environment" class="vh"></label>
        <label class="btn">Choose photos<input id="photos" type="file" accept="image/*" multiple class="vh"></label></span></div>
      <div id="scanpages" class="scanpages hidden"></div>
      <div id="photostatus" class="small muted"></div>
      <details id="pastebox"><summary class="small muted">Paste index text instead</summary>
        <textarea id="txt" rows="8" aria-label="Index text" placeholder="Chicken&#10;  braised with figs, honey, and vinegar, 350&#10;  roast, with bread salad, 342&#10;Zuni Caesar Salad, 154"></textarea>
        <div class="actions"><button id="parse">Preview pasted text</button></div></details>
    </div>
    <div id="prev"></div>`;
  let feat = { photo_import: false };
  try { feat = await api("features"); } catch { /* ignore */ }
  if (!feat.photo_import) {
    $("#photobtns").classList.add("hidden");
    $("#pastebox").open = true;
    $("#photostatus").innerHTML = `Photo import is off. Add <code>ANTHROPIC_API_KEY</code> to <code>/etc/conf.d/cookbooks</code> to read index photos directly.`;
  }
  const here = () => location.hash.startsWith(`#/book/${id}/index`);
  // One scan per visit: a parent job on the server with a page per photo. The browser keeps each photo's File
  // (for the thumbnail and for "Retry"), polls the parent, and shows the merged rows once every page is read.
  const scan = { id: null, pages: [], state: null, polling: false };
  let pasted = [];        // rows from pasted text, kept apart from the scan
  const edits = {};       // key -> the fields the editor changed: corrections survive a re-render
  let rendered = {};      // key -> the row as last shown, to tell an edit from the server's own value
  const rowKey = (r, i) => r.from === "paste" ? `paste:${i}` : `${r.page_no}:${r.name}|${r.page}`;
  const keepEdits = () => {
    $$("#prev tbody tr").forEach((tr) => {
      const k = tr.dataset.k, r = rendered[k];
      if (!r) return;
      const e = edits[k] || {}, was = (f) => e[f] ?? (f === "checked" ? !r.duplicate : r[f] ?? "");
      for (const [f, v] of [["checked", $("input[type=checkbox]", tr).checked], ["heading", $("[name=heading]", tr).value],
        ["name", $("[name=name]", tr).value], ["page", $("[name=page]", tr).value]]) {
        if (v !== was(f)) e[f] = v;
      }
      if (Object.keys(e).length) edits[k] = e;
    });
  };
  const status = (html, bad) => { const st = $("#photostatus"); if (st) st.innerHTML = html ? `<div class="${bad ? "err" : ""}">${html}</div>` : ""; };
  const showPages = () => {
    const box = $("#scanpages");
    if (!box) return;
    box.classList.toggle("hidden", !scan.pages.length);
    const srv = Object.fromEntries((scan.state?.pages || []).map((p) => [p.page_no, p]));
    box.innerHTML = scan.pages.map((pg) => {
      const p = srv[pg.no] || { status: pg.status || "queued" };
      const pill = p.status === "done" ? `${p.rows} entr${p.rows === 1 ? "y" : "ies"}${p.warning ? " ⚠" : ""}`
        : p.status === "error" ? "failed" : p.status === "running" ? `reading… ${p.elapsed ? p.elapsed + "s" : ""}` : "waiting";
      return `<div class="scanpage ${p.status}" data-no="${pg.no}" title="${esc(p.error || p.warning || "")}">
        <img src="${pg.url}" alt="Page ${pg.no}"><div class="pn">Page ${pg.no}</div><div class="ps">${esc(pill)}</div>
        ${p.status === "error" || (p.status === "done" && p.warning) ? `<button type="button" class="retry">Retry</button>` : ""}</div>`;
    }).join("");
    $$("#scanpages .retry").forEach((el) => el.onclick = () => retryPage(+el.closest(".scanpage").dataset.no));
  };
  const summarize = () => {
    const st = scan.state;
    if (!st) return;
    const bad = st.pages.filter((p) => p.status === "error");
    const warned = st.pages.filter((p) => p.status === "done" && p.warning);
    const notes = [];
    if (st.status === "running") notes.push(`Reading ${st.pages.filter((p) => p.status !== "done" && p.status !== "error").length} of ${st.pages.length} pages… a full index page can take a minute or two. Take the next photo meanwhile.`);
    else if (st.pages.length) notes.push(`${st.pages.length} page${st.pages.length === 1 ? "" : "s"} read. Take the next photo, or check the entries below and add them.`);
    for (const p of bad) notes.push(`Page ${p.page_no}: ${p.error} Use Retry under its thumbnail.`);
    for (const p of warned) notes.push(`Page ${p.page_no}: ${p.warning}`);
    status(notes.map(esc).join("<br>"), bad.length > 0);
  };
  const poll = async () => {
    if (scan.polling) return;
    scan.polling = true;
    try {
      const t0 = Date.now();
      for (;;) {
        if (!here()) return;
        let r;
        try { r = await api(`index/scan/${scan.id}`); }
        catch (err) {
          if (err.status === 400 || err.status === 401 || err.status === 404 || Date.now() - t0 > 60 * 60000) { status(esc(err.message), true); return; }
          await new Promise((ok) => setTimeout(ok, 3000)); continue;  // a dropped connection: keep checking
        }
        scan.state = r; showPages(); summarize();
        if (r.status !== "running") { renderPreview(); return; }
        await new Promise((ok) => setTimeout(ok, 3000));
      }
    } finally { scan.polling = false; }
  };
  const sendPages = async (files, put) => {
    const fd = new FormData();
    for (const f of files) fd.append("file", f);
    try {
      if (!scan.id) scan.id = (await api(`books/${id}/index/scan`, { method: "POST" })).scan;
      const r = await api(put ? `index/scan/${scan.id}/pages/${put}` : `index/scan/${scan.id}/pages`, { method: put ? "PUT" : "POST", body: fd });
      return r.pages;
    } catch (err) {
      status(esc(err.message), true);  // the daily page limit, a bad scan id, or the server being away
      return null;
    }
  };
  const addPhotos = async (files) => {
    if (!files.length || !here()) return;
    const nos = await sendPages(files);
    if (!nos) return;
    nos.forEach((no, i) => scan.pages.push({ no, file: files[i], url: URL.createObjectURL(files[i]), status: "queued" }));
    scan.pages.sort((a, b) => a.no - b.no);
    showPages(); status("Reading…");
    poll();
  };
  const retryPage = async (no) => {
    const pg = scan.pages.find((p) => p.no === no);
    if (!pg || !(await sendPages([pg.file], no))) return;
    pg.status = "queued";
    if (scan.state) { const p = scan.state.pages.find((x) => x.page_no === no); if (p) { p.status = "queued"; p.error = null; } }
    showPages(); poll();
  };
  const readPhotos = (e) => { const files = [...e.target.files]; e.target.value = ""; addPhotos(files); };
  $("#snap").onchange = readPhotos;
  $("#photos").onchange = readPhotos;
  $("#parse").onclick = () => busy($("#parse"), async () => {
    const { rows } = await api(`books/${id}/index/parse`, { method: "POST", body: { text: $("#txt").value } });
    if (!rows.length && !scan.pages.length) { $("#prev").innerHTML = `<p class="muted">Couldn't find any entries with page numbers in that text.</p>`; return; }
    keepEdits();
    pasted = rows.map((r) => ({ ...r, from: "paste" }));  // new text replaces the earlier paste; photo rows stay
    renderPreview();
  });
  function renderPreview() {
    if (!here()) return;
    keepEdits();
    const rows = [...(scan.state?.rows || []), ...pasted];
    if (!rows.length) { $("#prev").innerHTML = ""; return; }
    rendered = Object.fromEntries(rows.map((r, i) => [rowKey(r, i), r]));
    const fresh = rows.filter((r) => !r.duplicate).length;
    const flagged = rows.filter((r) => r.warn).length;
    $("#prev").innerHTML = `<div class="section-h"><h2>${fresh} to add</h2><span class="muted small">${rows.length - fresh} already in this book${flagged ? ` · ${flagged} ⚠ page${flagged === 1 ? "" : "s"} to check` : ""}</span></div>
      ${rows.some((r) => r.carried) ? `<p class="small muted" style="margin:0 0 6px">Tinted headings were carried over from the page before; fix any that belong to a new section.</p>` : ""}
      <div class="overflow"><table class="preview"><thead><tr><th></th><th>Heading / recipe</th><th>Page</th></tr></thead><tbody>
      ${rows.map((r, i) => { const k = rowKey(r, i), e = edits[k] || {}; return `<tr class="${r.duplicate ? "dup" : ""} ${r.carried ? "carried" : ""}" data-k="${esc(k)}"><td><input type="checkbox" aria-label="Import this line" ${(e.checked ?? !r.duplicate) ? "checked" : ""}></td>
        <td class="hn"><input type="text" name="heading" placeholder="(no heading)" aria-label="Heading" value="${esc(e.heading ?? r.heading)}"><input type="text" name="name" aria-label="Recipe" value="${esc(e.name ?? r.name)}"></td>
        <td class="pg ${r.warn ? "warn" : ""}" ${r.warn ? `title="Unusual page number: check it"` : ""}><input type="text" name="page" aria-label="Page" value="${esc(e.page ?? r.page)}">${r.warn ? "<span>⚠</span>" : ""}</td></tr>`; }).join("")}</tbody></table></div>
      <div class="actions"><button class="primary" id="commit">Add checked entries</button><button id="again">Start over</button></div>`;
    $("#again").onclick = () => indexView(id);
    $("#commit").onclick = () => busy($("#commit"), async () => {
      const out = $$("#prev tbody tr").filter((tr) => $("input[type=checkbox]", tr).checked).map((tr) => ({
        heading: $("[name=heading]", tr).value, name: $("[name=name]", tr).value, page: $("[name=page]", tr).value }));
      const r = await api(`books/${id}/index/commit`, { method: "POST", body: { rows: out } });
      toast(`Added ${r.added} recipes${r.skipped ? `, skipped ${r.skipped} duplicates` : ""}`);
      S.facets = null;
      indexView(id);
    });
  }
}

/* ---------- editor lists ---------- */
async function tryView() {
  const { recipes, count } = await api("recipes?want=1&limit=500");
  const by = {};
  for (const r of recipes) (by[r.book_title] ||= { id: r.book_id, list: [] }).list.push(r);
  view.innerHTML = `<h1>Want to try <span class="muted small">${count}</span></h1>
    ${Object.entries(by).map(([t, g]) => `<div class="section-h"><h2><a href="#/book/${g.id}">${esc(t)}</a></h2></div>
      <ul class="rlist">${g.list.map((r) => `<li><div class="rn">${r.heading ? `<span class="rh">${esc(r.heading)} · </span>` : ""}${esc(r.name)}</div>
      ${whereHTML(r)}</li>`).join("")}</ul>`).join("") || `<div class="empty">Star recipes on a book's page to add them here.</div>`}`;
}
// Favorites (♥, only what an editor marked) and Highly rated (an average of 8 or more, favorite or not), best first.
// A row opens the book at the recipe; its ♥ adds or removes the favorite in place, so a slip can be tapped back.
const BEST = {
  favorites: { title: "Favorites", api: "favorites", other: ["rated", "Highly rated"],
    intro: "The dishes you trust, marked with ♥ on a book's page or in a recipe's editor. A high rating alone doesn't put a dish here.",
    empty: "Nothing yet. Tap ♡ beside a recipe on its book's page, or on Highly rated, to add it." },
  rated: { title: "Highly rated", api: "highly-rated", other: ["favorites", "Favorites"],
    intro: "Every recipe rated 8 or more: your own rating, or the average of its cookings until it has one. Tap ♡ to make one a favorite.",
    empty: "No recipe is rated 8 or more yet." },
};
function bestRow(r) {
  const made = r.times_made ? `made ${r.times_made}×${r.last_made ? ` · last ${lastText(r.last_made, r.last_made_label)}` : ""}`
    : r.last_made ? `made ${lastText(r.last_made, r.last_made_label)}` : "";
  return `<li data-id="${r.id}"><div class="rn"><a href="#/book/${r.book_id}?recipe=${r.id}">${r.heading ? `<span class="rh">${esc(r.heading)} · </span>` : ""}${esc(r.name)}</a>
    <div class="bk">${esc(r.book_title)}${made ? " · " + made : ""}</div></div>
    ${r.rating != null ? `<span class="rating" title="Rating">${num(r.rating)}/10</span>` : ""}
    ${whereHTML(r)}<span class="acts">${flagButton(r, "fav")}</span></li>`;
}
async function bestView(which) {
  const B = BEST[which];
  const { recipes } = await api(B.api);
  view.innerHTML = `<h1>${B.title} <span class="muted small">${recipes.length || ""}</span></h1>
    <p class="small muted" style="margin-top:0">${B.intro} See also <a href="#/${B.other[0]}">${B.other[1]}</a>.</p>
    ${recipes.length ? `<ul class="rlist" id="best">${recipes.map(bestRow).join("")}</ul>` : `<div class="empty">${B.empty}</div>`}`;
  $$("#best li").forEach((li) => bindFlags(li, recipes.find((r) => r.id === +li.dataset.id)));
}
async function reviewView() {
  const [{ books }, { recipes: garbled, merged }, { books: unindexed }] = await Promise.all([
    api("books?review=1&sort=title"), api("recipes/garbled"), api("books?unindexed=1&sort=title")]);
  const why = (b) => [b.needs_review, !b.isbn && "no ISBN", !b.cover && "no cover"].filter(Boolean).join(" · ");
  const flagged = books.filter((b) => b.needs_review);
  const rest = books.filter((b) => !b.needs_review);
  const list = (arr) => `<ul class="rlist">${arr.map((b) => `<li><div class="rn"><a href="#/book/${b.id}/edit">${esc(b.title)}</a>
    <div class="bk">${esc(byline(b))}</div><div class="small review">${esc(why(b))}</div></div></li>`).join("")}</ul>`;
  view.innerHTML = `<h1>Needs review</h1>
    <p class="muted small">Open a book and use <em>Find matches on Open Library</em> to fill in the ISBN, year and cover in one step.</p>
    ${merged ? `<p class="small">Merged ${merged.n.toLocaleString()} garbled duplicate ${merged.n === 1 ? "recipe into its correctly spelled copy" : "recipes into their correctly spelled copies"} on ${esc(merged.at)}, keeping their ingredient tags, stars and notes.</p>` : ""}
    ${garbled.length ? `<div class="section-h"><h2>Recipes with garbled letters <span class="muted small">${garbled.length}</span></h2></div>
      <p class="muted small">These were imported with “�” where accented letters were lost, and there's no correctly spelled copy to merge them into. Open the book and use Edit in the recipe's menu to type the name in again.</p>
      <ul class="rlist">${garbled.map((r) => `<li><div class="rn"><a href="#/book/${r.book_id}">${esc(r.name)}</a><div class="bk">${esc(r.book_title)}</div></div>
        <span class="pg">${r.page ? "p. " + esc(r.page) : ""}</span></li>`).join("")}</ul>` : ""}
    ${flagged.length ? `<div class="section-h"><h2>Flagged during import <span class="muted small">${flagged.length}</span></h2></div>${list(flagged)}` : ""}
    ${unindexed.length ? `<div class="section-h"><h2>Not indexed yet <span class="muted small">${unindexed.length}</span></h2></div>
      <p class="muted small">Books with no recipes in the catalog yet, so search can't find anything in them. Use <em>Import index</em> to scan or paste the index.</p>
      <ul class="rlist">${unindexed.map((b) => `<li><div class="rn"><a href="#/book/${b.id}">${esc(b.title)}</a><div class="bk">${esc(byline(b))}</div></div>
        <span class="acts"><a class="btn" href="#/book/${b.id}/index">Import index</a></span></li>`).join("")}</ul>` : ""}
    <div class="section-h"><h2>Missing ISBN or cover <span class="muted small">${rest.length}</span></h2></div>${list(rest)}`;
}
async function moreView() {
  let feat = {}; try { feat = await api("features"); } catch { /* ignore */ }
  const mcpUrl = `${location.origin}/mcp`;
  view.innerHTML = `<h1>More</h1>
    <div class="panel"><h3>Colors</h3>
      <p class="small muted" style="margin-top:0">Follow this device's light or dark setting, or pick one for this browser.</p>${themeHTML()}</div>
    <div class="panel"><h3>Import from Eat Your Books</h3>
      <p class="small muted" style="margin-top:0">Bring in your EYB Bookshelf (ISBNs, formats) and indexed recipes, then fetch covers.</p>
      <a class="btn" href="#/eyb">Open importer</a></div>
    <div class="panel"><h3>House recipes</h3>
      <p class="small muted" style="margin-top:0">Our own recipes, with ingredients and steps, in one house book. Only signed-in members see them unless you make the book public.</p>
      <div class="actions" style="margin:0"><a class="btn" href="#/recipe/new">New recipe</a><a class="btn" href="#/house">Open the house book</a></div></div>
    <div class="panel"><h3>Recipes from websites</h3>
      <p class="small muted" style="margin-top:0">Save recipes from NYT Cooking and other sites by their links: your whole Recipe Box at once, or one at a time from your phone's share sheet.</p>
      <a class="btn" href="#/links">Add from links</a></div>
    <div class="panel"><h3>Shelf locations</h3>
      <p class="small muted" style="margin-top:0">Rooms, shelves, anything nested: add, rename, move, reorder or delete. Each book's location shows on the public catalog.</p>
      <button id="loc-more">Manage locations</button></div>
    <div class="panel"><h3>Recent changes</h3>
      <p class="small muted" style="margin-top:0">Who changed which book, recipe or shelf, and when. Undo a change or a whole import from here.</p>
      <a class="btn" href="#/changes">Open recent changes</a></div>
    <div class="panel"><h3>Lists</h3><div class="actions" style="margin:0">
      <a class="btn" href="#/favorites">Favorites</a><a class="btn" href="#/rated">Highly rated</a>
      <a class="btn" href="#/try">Want to try</a><a class="btn" href="#/review">Needs review</a>
      <a class="btn" href="#/stats">Dinner Log matching</a></div></div>
    <div class="panel"><h3>Use with Claude (MCP)</h3>
      <p class="small muted">Add as a custom connector in Claude: <code>${esc(mcpUrl)}</code> gives public search (books, recipes, pages).
      ${feat.mcp_private ? `For ratings, cooking history and suggestions, send <code>MCP_TOKEN</code> as a Bearer header${feat.mcp_url_token ? `, or use the read-only <code>${esc(mcpUrl)}/&lt;MCP_TOKEN&gt;</code> (keep that URL private)` : ""}. The token is in <code>/etc/conf.d/cookbooks</code>.
        ${feat.mcp_write ? "Starring and book fixes are on for the header token." : "Starring and book fixes are off: set <code>MCP_WRITE=1</code> to allow them for the header token."}`
        : `Set <code>MCP_TOKEN</code> in <code>/etc/conf.d/cookbooks</code> to unlock private tools (suggestions, stats; starring with <code>MCP_WRITE=1</code>).`}</p></div>
    <div class="panel"><h3>Export</h3><p class="small muted">Full backup including recipes, ratings and private notes.</p>
      <div class="actions"><a class="btn" href="/admin/api/export.json">Download JSON</a><a class="btn" href="/admin/api/export.csv">Books as CSV</a></div></div>
    <div class="panel"><h3>Public view</h3><p class="small muted">See what visitors see (no ratings, notes or loan details; shelf locations are shown).</p>
      <a class="btn" href="/">Open public catalog</a></div>`;
  $("#loc-more").onclick = () => locationsManager(() => { S.facets = null; });
}

/* ---------- recent changes (change history and undo) ---------- */
// Rows come newest first; rows of one batch (an import, a merge, an undo of several) arrive together and are shown
// as one group with "Undo all". The server says why an undo is refused (changed since, gone, would clash).
const OPS = { "edit": "Edit", "index import": "Index import", "Eat Your Books import": "Eat Your Books import",
  "ingredient import": "Ingredient import", "ingredient zip import": "Ingredient zip import", "ingredient tag delete": "Ingredient tag removed",
  "links from websites": "Links from websites", "fetch details": "Fetched details", "merge": "Merged garbled duplicates",
  "JSON import": "JSON import", "digital-import": "Digital cookbook read", "reorder shelves": "Reordered shelves", "undo": "Undo", "MCP": "Claude (MCP)",
  "remembered": "Made before" };
const whenUTC = (at) => { const t = new Date(String(at).replace(" ", "T") + "Z"); return isNaN(t) ? at : t.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", year: t.getFullYear() === new Date().getFullYear() ? undefined : "numeric" }); };
async function changesView(params) {
  const f = { book: params.get("book") || "", actor: params.get("actor") || "" };
  const qs = (extra = {}) => new URLSearchParams(Object.entries({ ...f, ...extra }).filter(([, v]) => v)).toString();
  let d = await api("changes?" + qs({ limit: 60 }));
  const rows = [...d.changes];
  view.innerHTML = `<a class="back" href="#/more">${ic("left")}More</a><h1>Recent changes</h1>
    <p class="small muted" style="margin-top:0">Edits, imports and merges from the last ${d.keep_days > 0 ? d.keep_days + " days" : "while"}, newest first. Undo puts back what a change replaced, or brings back what it deleted with its original ids, so Dinner Log's links match again. <strong>Photos and covers aren't part of it:</strong> a deleted photo or cover is gone for good. An undo is refused if the row was changed again since; undo the later change first.</p>
    <div class="controls"><select id="ch-book" aria-label="Book"><option value="">All books</option>${d.books.map((b) => `<option value="${esc(b.uid)}" ${b.uid === f.book ? "selected" : ""}>${esc(b.title)}</option>`).join("")}</select>
      <select id="ch-actor" aria-label="Who"><option value="">Everyone</option>${d.actors.map((a) => `<option ${a === f.actor ? "selected" : ""}>${esc(a)}</option>`).join("")}</select></div>
    <div id="ch-list"></div><div class="actions"><button id="ch-more" type="button" style="display:none">Show older</button></div>`;
  const go = () => { location.hash = "#/changes" + (qs() ? "?" + qs() : ""); };
  $("#ch-book").onchange = (e) => { f.book = e.target.value; go(); };
  $("#ch-actor").onchange = (e) => { f.actor = e.target.value; go(); };
  const item = (c) => `<li data-id="${c.id}"><div class="rn"><div>${c.book_id && c.entity !== "location" ? `<a href="#/book/${c.book_id}">${esc(c.summary)}</a>` : esc(c.summary)}</div>
      ${c.details.length ? `<div class="extra">${c.details.map(esc).join(" · ")}</div>` : ""}
      ${c.warning ? `<div class="small review">${esc(c.warning)}</div>` : ""}
      ${!c.batch_id ? `<div class="extra">${esc(whenUTC(c.at))} · ${esc(c.actor)}${c.op && c.op !== "edit" ? " · " + esc(OPS[c.op] || c.op) : ""}${c.undone_by != null ? " · <em>undone</em>" : ""}</div>` : ""}</div>
      ${c.undone_by == null && (!c.batch_id || c.batch_size > 1) ? `<span class="acts"><button class="btn ch-undo" type="button">Undo</button></span>` : ""}</li>`;
  const render = () => {
    const groups = [];
    for (const c of rows) {
      const g = groups[groups.length - 1];
      if (c.batch_id && g && g.batch === c.batch_id) g.items.push(c); else groups.push({ batch: c.batch_id, items: [c] });
    }
    $("#ch-list").innerHTML = groups.map((g) => {
      if (!g.batch) return `<ul class="rlist">${item(g.items[0])}</ul>`;
      const c = g.items[0], open = c.batch_open;
      const head = `${esc(OPS[c.op] || c.op || "Changes")} · ${esc(whenUTC(c.at))} · ${esc(c.actor)} · ${c.batch_size} change${c.batch_size > 1 ? "s" : ""}${g.items.length < c.batch_size ? ` (${g.items.length} shown)` : ""}${open === 0 ? " · <em>undone</em>" : ""}`;
      return `<div class="panel" data-batch="${esc(g.batch)}" style="padding:10px 14px"><div class="section-h" style="margin:0 0 6px"><h2 class="small" style="margin:0">${head}</h2>
        ${open > 0 ? `<button class="btn ch-undo-all" type="button">Undo all${open < c.batch_size ? " remaining" : ""}</button>` : ""}</div>
        <ul class="rlist">${g.items.map(item).join("")}</ul></div>`;
    }).join("") || `<div class="empty">No changes recorded${f.book || f.actor ? " for this filter" : " yet"}.</div>`;
    $$(".ch-undo", view).forEach((b) => b.onclick = () => busy(b, async () => {
      const c = rows.find((x) => x.id === +b.closest("li").dataset.id);
      if (!confirm(`Undo: ${c.summary}?`)) return;
      const r = await api(`changes/${c.id}/undo`, { method: "POST" });
      S.facets = null; toast(r.message); route();
    }));
    $$(".ch-undo-all", view).forEach((b) => b.onclick = () => busy(b, async () => {
      const box = b.closest("[data-batch]"), first = rows.find((x) => x.batch_id === box.dataset.batch);
      if (!confirm(`Undo all ${first.batch_open} change${first.batch_open > 1 ? "s" : ""} of this ${(OPS[first.op] || "batch").toLowerCase()}? It's all or nothing.`)) return;
      const r = await api(`changes/batch/${box.dataset.batch}/undo`, { method: "POST" });
      S.facets = null; toast(r.message); route();
    }));
    const more = $("#ch-more");
    more.style.display = d.next_before ? "" : "none";
    more.onclick = () => busy(more, async () => {
      d = await api("changes?" + qs({ limit: 60, before: d.next_before }));
      rows.push(...d.changes); render();
    });
  };
  render();
}

/* ---------- Dinner Log on a book page ---------- */
async function dinnersPanel(b) {
  let d;
  try { d = (await api(`books/${b.id}/dinners`)).dinners; } catch { return; }
  const box = $("#dinners");
  if (!box || !d.length) return;
  const opts = (sel) => `<option value="">${sel ? "Automatic match" : "Pick the recipe…"}</option>` + b.recipes.map((r) =>
    `<option value="${r.id}" ${r.id === sel ? "selected" : ""}>${r.page ? "p. " + esc(r.page) + " · " : ""}${r.heading ? esc(r.heading) + " · " : ""}${esc(r.name)}</option>`).join("");
  const item = (m) => `<li data-meal="${m.meal_id}"><div class="rn">
      <div>${esc(m.meal_name)} ${m.rating != null ? `<span class="rating">${num(m.rating)}/10</span>` : ""}</div>
      <div class="extra">${fmtDay(m.day)}${m.dl_detail ? " · logged as “" + esc(m.dl_detail) + "”" : ""}
        ${m.how === "book" ? ` · <span class="review">not matched to a recipe</span>` : m.how === "manual" ? " · linked by hand" : ""}</div>
      <div class="dlrow"><select aria-label="Recipe">${opts(m.recipe_id)}</select>
        ${m.how === "book" ? `<button class="mk">Add as recipe</button>` : ""}</div></div></li>`;
  const todo = d.filter((m) => !m.recipe_id), done = d.filter((m) => m.recipe_id);
  box.innerHTML = `<div class="section-h"><h2>From Dinner Log <span class="muted small">${d.length}</span></h2></div>
    ${todo.length ? `<p class="small muted">${todo.length} dinner${todo.length > 1 ? "s" : ""} from this book aren't matched to a recipe yet.</p><ul class="rlist dl">${todo.map(item).join("")}</ul>` : ""}
    ${done.length ? `<details><summary class="small">Matched dinners (${done.length})</summary><ul class="rlist dl">${done.map(item).join("")}</ul></details>` : ""}`;
  $$("li[data-meal]", box).forEach((li) => {
    const meal = d.find((x) => x.meal_id === +li.dataset.meal);
    $("select", li).onchange = (e) => busy(e.target, async () => {
      await api("dinnerlog/link", { method: "POST", body: { meal_id: meal.meal_id, recipe_id: e.target.value ? +e.target.value : null } });
      toast("Linked"); bookView(b.id);
    });
    const mk = $(".mk", li);
    if (mk) mk.onclick = () => busy(mk, async () => {
      const page = (meal.dl_detail || "").match(/\d+/);
      await api("dinnerlog/link", { method: "POST", body: { meal_id: meal.meal_id, create: { book_id: b.id, name: meal.meal_name, page: page ? page[0] : "" } } });
      toast("Recipe added and linked"); bookView(b.id);
    });
  });
}

/* ---------- family wish list ---------- */
/* ---------- wanted books (wanted.py): the list, its fields, and Bought it ---------- */
const WANT_KEYS = ["price", "price_currency", "release_date", "buy_url", "want_priority", "target_price", "exact_edition"];
const PRIORITY = { 1: "★★★ Most wanted", 2: "★★ Want", 3: "★ Maybe" };
const isHttp = (u) => /^https?:\/\//i.test(u || "");   // imported data skips the server's check, so check again here
// '2027' -> '2027-01-01', '2027-03' -> '2027-03-01'; null if it isn't a date (the server counts that as out now)
function releaseStart(s) {
  const m = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/.exec(s || "");
  return m ? `${m[1]}-${m[2] || "01"}-${m[3] || "01"}` : null;
}
function fmtRelease(s) {
  const m = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/.exec(s || "");
  if (!m) return s || "";
  if (!m[2]) return m[1];
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, +(m[3] || 1)));
  return d.toLocaleDateString(undefined, m[3] ? { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }
    : { month: "short", year: "numeric", timeZone: "UTC" });
}
function fmtPrice(cents, cur) {
  if (cents == null) return "";
  try { return new Intl.NumberFormat(undefined, { style: "currency", currency: cur || "USD" }).format(cents / 100); }
  catch { return `${cur} ${(cents / 100).toFixed(2)}`; }   // an imported code Intl doesn't know
}
function wantFields(b) {
  return `<fieldset id="want-fields" class="full want ${b.status === "wanted" ? "" : "hidden"}"><legend>Want to buy</legend>
    <div class="row2"><label class="f">Price<input name="price" inputmode="decimal" placeholder="35.00" value="${b.price_cents != null ? (b.price_cents / 100).toFixed(2) : ""}"></label>
      <label class="f">Currency<input name="price_currency" maxlength="3" autocapitalize="characters" value="${esc(b.price_currency || "USD")}"></label></div>
    <div class="row2"><label class="f">Release date <span class="small">(year, year-month or date)</span><input name="release_date" placeholder="2027-03" value="${esc(b.release_date)}"></label>
      <label class="f">Priority<select name="want_priority"><option value="">—</option>${[1, 2, 3].map((v) =>
        `<option value="${v}" ${b.want_priority === v ? "selected" : ""}>${PRIORITY[v]}</option>`).join("")}</select></label></div>
    <label class="f">Target price, with shipping (US $)<input name="target_price" inputmode="decimal" placeholder="20.00" aria-describedby="target-hint" value="${b.target_price != null ? b.target_price.toFixed(2) : ""}">
      <span class="small" id="target-hint">Leave blank to keep it on the list without watching eBay.</span></label>
    <label class="chk edition"><input type="checkbox" name="exact_edition" aria-describedby="edition-hint" ${b.exact_edition ? "checked" : ""}> This edition only
      <span class="small muted" id="edition-hint"></span></label>
    <label class="f">Buy link<input name="buy_url" type="url" inputmode="url" placeholder="https://publisher.example/book" value="${esc(b.buy_url)}"></label></fieldset>`;
}
// Show the want fields (and hide the shelf) while the status is "Want to buy". `box` is Add's "Don't own it yet".
function wireWantFields(form, box) {
  const st = form.elements.status, wf = $("#want-fields", form), loc = $("#loc-pick", form);
  if (!st || !wf) return;
  const ed = form.elements.exact_edition, isbn = form.elements.isbn, hint = $("#edition-hint", form);
  const syncEdition = () => {   // "This edition only" is the ISBN, so it needs one (the server refuses it otherwise)
    const v = isbn.value.trim();
    if (!v) ed.checked = false;
    ed.disabled = !v;
    hint.textContent = v ? "Only listings for ISBN " + v : "Needs an ISBN";
  };
  if (ed && isbn && hint) { isbn.addEventListener("input", syncEdition); syncEdition(); }
  const sync = () => {
    const w = st.value === "wanted";
    wf.classList.toggle("hidden", !w);
    if (loc) { loc.closest(".fld").classList.toggle("hidden", w); if (w && box) loc.value = ""; }
    if (box) box.checked = w;
  };
  st.addEventListener("change", sync);
  if (box) box.onchange = () => { st.value = box.checked ? "wanted" : "owned"; sync(); };
  sync();
}

const WANTED_SORTS = { priority: "Priority", deals: "Deals first", release: "Release date", price: "Price", added: "Recently added" };
// How far under its target a book's cheapest eBay listing is, in cents; null when it isn't at or under.
const dealGap = (b) => (b.offer && b.offer.meets_target ? Math.round(b.target_price * 100) - Math.round(b.offer.total_price * 100) : null);
function wantedSorted(books, by) {
  const start = (b) => releaseStart(b.release_date) || "9999";
  const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
  const cur = (b) => (!b.price_currency || b.price_currency === "USD" ? "" : b.price_currency);
  const key = {
    priority: (a, b) => (a.want_priority || 4) - (b.want_priority || 4) || cmp(start(a), start(b)),
    deals: (a, b) => (dealGap(a) == null) - (dealGap(b) == null) || (dealGap(b) || 0) - (dealGap(a) || 0)
      || (a.want_priority || 4) - (b.want_priority || 4),
    release: (a, b) => cmp(start(a), start(b)),
    price: (a, b) => (a.price_cents == null) - (b.price_cents == null) || cmp(cur(a), cur(b)) || (a.price_cents || 0) - (b.price_cents || 0),
    added: (a, b) => cmp(b.created_at || "", a.created_at || "") || b.id - a.id,
  }[by];
  return [...books].sort((a, b) => key(a, b) || cmp(fold(a.title), fold(b.title)));
}
// The price watch box under a wanted book's details (list and detail page): one first line, one state per
// data-state: unreleased, unchecked, notfound, above, or deal (at or under the target).
const usd = (dollars) => fmtPrice(Math.round(dollars * 100), "USD");
function priceBox(b) {
  if (b.target_price == null) return "";
  const target = esc(usd(b.target_price));
  if (!b.released) return `<div class="pbox" data-state="unreleased"><span class="pline">Target ${target} · watched from ${esc(fmtRelease(b.release_date))}</span></div>`;
  const o = b.offer;
  if (!o) return `<div class="pbox" data-state="unchecked"><span class="pline">Target ${target} · not checked yet</span></div>`;
  if (!o.found) return `<div class="pbox" data-state="notfound"><span class="pline">No listings found · target ${target}</span></div>`;
  const total = esc(usd(o.total_price));
  const head = o.meets_target ? `${total} with shipping · at or under your ${target}` : `${total} with shipping · target ${target}`;
  const cost = o.shipping_price > 0 ? `${usd(o.item_price)} + ${usd(o.shipping_price)} shipping` : `${usd(o.item_price)}, free shipping`;
  const where = o.ships_from ? ` · ships from ${o.ships_from}` : "";
  const link = /^https:\/\/www\.ebay\.com\//.test(o.url || "")   // only eBay's own listing pages are linked
    ? `<a class="plink" href="${esc(o.url)}" target="_blank" rel="noopener noreferrer">View on eBay ›</a>` : "";
  return `<div class="pbox" data-state="${o.meets_target ? "deal" : "above"}"><span class="pline">${head}</span>
    <span class="ptitle">“${esc(o.listing_title)}”${o.condition ? ` · ${esc(o.condition)}` : ""}</span>
    <div class="pdetail"><span>${esc(cost + where)}</span>${link}</div></div>`;
}
// "Dec 3, 4:10 AM" for the Wanted page's "Prices from eBay, checked …" line.
function checkedLabel(iso) {
  const d = new Date(iso);
  return isNaN(d) ? "" : d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}
function wantedCard(b) {
  const start = releaseStart(b.release_date);
  const sinceAdded = b.released && start && (b.created_at || "").slice(0, 10) < start;
  const bits = [b.release_date ? esc(fmtRelease(b.release_date)) : "", b.price_cents != null ? esc(fmtPrice(b.price_cents, b.price_currency)) : "",
    b.want_priority ? `<span title="Priority ${b.want_priority}">${PRIORITY[b.want_priority].split(" ")[0]}</span>` : ""].filter(Boolean);
  return `<li class="wcard" data-id="${b.id}">
    ${b.cover_url ? `<img class="wcov" loading="lazy" src="${esc(b.cover_url)}" alt="">` : `<div class="wcov" style="background:${spine(b.title)}"></div>`}
    <div><a class="wtitle" href="#/book/${b.id}">${esc(b.title)}</a>
      <div class="small muted">${esc([b.authors.join(", "), b.publisher].filter(Boolean).join(" · "))}</div>
      ${bits.length ? `<div class="small">${bits.join(" · ")}</div>` : ""}
      ${priceBox(b)}
      ${sinceAdded ? `<div class="small new">Out since you added it</div>` : ""}
      ${b.on_wish_lists.length ? `<div class="small muted">On ${b.on_wish_lists.map((n) => esc(n) + "'s").join(", ")} wish list</div>` : ""}
      ${isHttp(b.buy_url) ? `<a class="buy small" href="${esc(b.buy_url)}" target="_blank" rel="noopener noreferrer">Buy page ↗</a>` : ""}</div></li>`;
}
async function wantedView() {
  let by = "priority";
  try { by = localStorage.getItem("wantedSort") || by; } catch { /* private window */ }
  if (!WANTED_SORTS[by]) by = "priority";
  view.innerHTML = `<h1>Wanted</h1>
    <p class="small muted">Cookbooks we want to buy. They stay off the catalog, and out of public view, until you mark them bought.</p>
    <p class="small muted hidden" id="wanted-prices"></p>
    <div class="isbnrow"><input id="wanted-q" type="search" placeholder="Search wanted books" aria-label="Search wanted books">
      <select id="wanted-sort" aria-label="Sort">${Object.entries(WANTED_SORTS).map(([k, t]) => `<option value="${k}" ${k === by ? "selected" : ""}>${t}</option>`).join("")}</select></div>
    <div id="wanted-list"><p class="muted">Loading…</p></div>`;
  let books = [];
  const draw = () => {
    const box = $("#wanted-list");
    if (!books.length) {
      box.innerHTML = `<div class="empty">${$("#wanted-q").value.trim() ? "No wanted books match."
        : "Nothing on the wanted list. Add a book and tick “Don't own it yet”."}</div>`;
      return;
    }
    const sorted = wantedSorted(books, by);
    const group = (id, title, list) => list.length ? `<div class="section-h"><h2>${title} <span class="muted small">${list.length}</span></h2></div>
      <ul class="wlist" id="${id}">${list.map(wantedCard).join("")}</ul>` : "";
    box.innerHTML = group("wanted-coming", "Coming soon", sorted.filter((b) => !b.released))
      + group("wanted-out", "Out now", sorted.filter((b) => b.released));
  };
  const load = async () => {
    const q = $("#wanted-q").value.trim();
    try {
      const r = await api("wanted" + (q ? "?q=" + encodeURIComponent(q) : ""));
      books = r.books;
      const p = r.prices || {}, line = $("#wanted-prices");   // omitted while eBay isn't set up
      const when = p.checked_at ? checkedLabel(p.checked_at) : "";
      line.textContent = p.configured ? (when ? `Prices from eBay, checked ${when}.` : "Prices from eBay, not checked yet.") : "";
      line.classList.toggle("hidden", !p.configured);
    } catch (e) { toast(e.message); }
    draw();
  };
  $("#wanted-q").oninput = debounce(load, 250);
  $("#wanted-sort").onchange = (e) => {
    by = e.target.value;
    try { localStorage.setItem("wantedSort", by); } catch { /* private window */ }
    draw();
  };
  await load();
}
// Bought it: the book joins the catalog in place (same page, same link), optionally on a shelf. If it's on someone's
// wish list, say so: only the wish list app can take it off without spoiling who's buying what.
async function boughtDialog(b) {
  if (!S.facets) { try { await loadFacets(); } catch (e) { toast(e.message); return; } }
  const names = (b.wishes || []).map((w) => w.person_name);
  const url = S.features && isHttp(S.features.wishlist_url) ? S.features.wishlist_url : "";
  const who = names.map((n) => esc(n) + "'s").join(" and ") + (names.length > 1 ? " wish lists" : " wish list");
  const d = document.createElement("dialog");
  d.innerHTML = `<form method="dialog"><h2>Bought it</h2>
    <p class="small muted" style="margin:0">“${esc(b.title)}” joins the catalog. Its price and buy link are kept.</p>
    <label class="f">Shelf (optional)<select name="location_id">${locationOptions(S.facets.locations || [], "")}</select></label>
    ${names.length ? `<p class="small">It's on ${url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${who}</a>` : who}.
      Remove it there so no one buys a second copy.</p>` : ""}
    <div class="actions" style="justify-content:flex-end"><button type="button" data-cancel>Cancel</button><button class="primary" value="bought">Mark bought</button></div></form>`;
  document.body.append(d);
  d.addEventListener("close", async () => {
    if (d.returnValue === "bought") {
      const loc = new FormData($("form", d)).get("location_id");
      try {
        await api(`books/${b.id}/bought`, { method: "POST", body: { location_id: loc ? +loc : null } });
        S.facets = null; toast("On the shelf"); bookView(b.id);
      } catch (e) { toast(e.message); }
    }
    d.remove();
  });
  openModal(d);
}

async function wishDialog(b) {
  let people;
  try { people = (await api("wishlist/people")).people; } catch (e) { toast(e.message); return; }
  const d = document.createElement("dialog");
  d.innerHTML = `<form method="dialog"><h2>Add to a wish list</h2>
    <p class="small muted" style="margin:0">“${esc(b.title)}” goes on that person's list with a shopping link${b.isbn ? " by ISBN" : ""}.</p>
    <div class="people">${people.map((p) => `<label class="person"><input type="radio" name="pid" value="${p.id}" required>
      <span style="--pc:${esc(p.color || "#777")}">${esc(p.name)}</span></label>`).join("")}</div>
    <div class="row2"><label class="f">Price (optional)<input name="price" inputmode="decimal" placeholder="35.00" value="${b.price_cents != null ? (b.price_cents / 100).toFixed(2) : ""}"></label>
      <label class="f">Priority<select name="priority">${[[1, "High"], [2, "Normal"], [3, "Low"]].map(([v, t]) =>
        `<option value="${v}" ${(b.want_priority || 2) === v ? "selected" : ""}>${t}</option>`).join("")}</select></label></div>
    <div class="actions" style="justify-content:flex-end"><button type="button" data-cancel>Cancel</button><button class="primary" value="add">Add</button></div></form>`;
  document.body.append(d);
  d.addEventListener("close", async () => {
    if (d.returnValue === "add") {
      const fd = new FormData($("form", d));
      try {
        const r = await api(`books/${b.id}/wishlist`, { method: "POST", body: { person_id: +fd.get("pid"), price: fd.get("price"), priority: +fd.get("priority") } });
        toast(`Added to ${r.person}'s wish list${r.cover === false ? " (the cover didn't come across)" : ""}`); bookView(b.id);
      } catch (e) { toast(e.message); }
    }
    d.remove();
  });
  openModal(d);
}

/* ---------- Eat Your Books import ---------- */
async function eybView() {
  view.innerHTML = `<a class="back" href="#/more">${ic("left")}More</a><h1>Import from Eat Your Books</h1>
    <div class="panel"><ol class="small steps">
      <li><strong>Bookshelf:</strong> on EYB, My Bookshelf → Export (CSV). Matches your books by ISBN and title, fills in ISBNs and formats, and adds books you don't have here yet.</li>
      <li><strong>Recipes:</strong> EYB's recipe CSV exports, one page at a time or combined into a single file. Recipes already here are skipped, so overlapping files are fine.</li>
      <li><strong>Covers:</strong> once books have ISBNs, fetch covers and details below.</li></ol>
      <label class="btn primary">Choose an EYB CSV file<input id="eybfile" type="file" accept=".csv,text/csv" class="vh"></label>
      <span id="eybname" class="small muted"></span></div>
    <div id="eybprev"></div>
    <div class="panel"><h3>Ingredient lists</h3>
      <p class="small muted" style="margin-top:0">Search an ingredient on EYB (e.g. Chicken), export the results, and import them here.
        Those recipes get tagged, so searching “chicken” here also finds recipes that use chicken without saying so in the title.
        A <strong>search hint</strong> (zucchini, kale…) works the same for search and Claude, but gets no chip on the catalog page.</p>
      <div class="isbnrow"><input id="ingname" placeholder="Ingredient, e.g. Chicken" aria-label="Ingredient" autocomplete="off" list="dl-ing">
        <label class="btn primary">Choose ingredient CSV<input id="ingfile" type="file" accept=".csv,text/csv" class="vh"></label></div>
      <label class="chk"><input type="checkbox" id="inghint" checked> Search hint only (no chip on the catalog page)</label>
      <datalist id="dl-ing"></datalist>
      <div id="ingprev"></div>
      <div class="zipimp"><label class="btn">Choose a zip of CSVs<input id="ingzip" type="file" accept=".zip,application/zip" class="vh"></label>
        <span class="small muted">Many lists at once, one CSV per ingredient. Files given the same tag name are combined into one tag
        (“chicken broth” and “white stock” → Chicken stock). Or add a <code>tags.csv</code> to the zip with columns <code>file,tag,hint</code>.</span></div>
      <div id="zipprev"></div><div id="inglist" style="margin-top:12px"></div></div>
    <div class="panel"><h3>Covers & details</h3><p class="small muted" id="enrichmsg" style="margin-top:0">Checking…</p>
      <div class="actions" style="margin:0"><button id="enrich">Fetch covers & details</button></div></div>`;
  const status = async () => {
    const r = await api("enrich");
    $("#enrichmsg").textContent = r.remaining ? `${r.remaining} books have an ISBN but are missing a cover, year or publisher.` : "Every book with an ISBN has been looked up.";
    $("#enrich").disabled = !r.remaining;
  };
  status().catch((e) => toast(e.message));
  $("#enrich").onclick = () => busy($("#enrich"), async () => {
    let covers = 0, done = 0, last = -1;
    for (;;) {
      const r = await api("enrich", { method: "POST", body: { limit: 5 } });
      done += r.results.length; covers += r.results.filter((x) => x.filled.includes("cover")).length;
      $("#enrichmsg").textContent = `Looked up ${done}… ${covers} covers so far, ${r.remaining} to go.`;
      if (!r.remaining || !r.results.length || r.remaining === last) break;
      last = r.remaining;
    }
    toast(`Done: ${covers} covers added`); S.facets = null; await status();
  });
  let ingNames = [];
  const ingList = async () => {
    const { ingredients } = await api("ingredients");
    ingNames = ingredients.map((i) => i.name);
    $("#dl-ing").innerHTML = ingredients.map((i) => `<option value="${esc(i.name)}">`).join("");
    $("#inglist").innerHTML = ingredients.length ? `<ul class="rlist">${ingredients.map((i) => `<li data-id="${i.id}" data-hint="${i.hint ? 1 : 0}"><div class="rn">
      <a href="#/?ingredient=${encodeURIComponent(i.name)}">${esc(i.name)}</a>${i.hint ? ` <span class="small muted">· search hint</span>` : ""}</div><span class="pg">${i.n.toLocaleString()} recipes</span>
      <span class="acts"><button class="kind" title="${i.hint ? "Show as a chip on the catalog page" : "Make it a search hint: no chip on the catalog page"}">${i.hint ? "Show chip" : "Hide chip"}</button>
      <button class="rm" title="Remove this ingredient tag (recipes stay)" aria-label="Remove the tag ${esc(i.name)} (recipes stay)">${ic("x")}</button></span></li>`).join("")}</ul>` : "";
    $$("#inglist .kind").forEach((b) => b.onclick = async () => {
      const li = b.closest("li");
      try { await api("ingredients/" + li.dataset.id, { method: "PUT", body: { hint: li.dataset.hint !== "1" } }); } catch (e) { toast(e.message); return; }
      S.ingredients = null; ingList();
    });
    $$("#inglist .rm").forEach((b) => b.onclick = () => busy(b, async () => {
      const li = b.closest("li");
      if (!confirm(`Remove the “${li.querySelector("a").textContent}” tag? The recipes themselves stay.`)) return;
      await api("ingredients/" + li.dataset.id, { method: "DELETE" }); S.ingredients = null; ingList();
    }));
  };
  ingList();
  let ingfile = null;
  const ingPreview = async () => {
    const fd = new FormData(); fd.append("file", ingfile); fd.append("ingredient", $("#ingname").value);
    let r;
    try { r = await api("ingredients/preview", { method: "POST", body: fd }); } catch (err) { toast(err.message); return; }
    if (!$("#ingname").value && r.ingredient) $("#ingname").value = r.ingredient;
    if (r.exists) $("#inghint").checked = r.hint;  // an existing tag keeps its kind unless you change it here
    const box = $("#ingprev");
    const sum = (k) => r.groups.reduce((a, g) => a + (g.match ? g[k] : 0), 0);
    const opt = (sel) => `<option value="skip">Skip</option><option value="create">Add as a new book</option>` + r.books.map((b) => `<option value="${b.id}" ${sel && sel.id === b.id ? "selected" : ""}>${esc(b.title)}</option>`).join("");
    const un = r.groups.filter((g) => !g.match);
    const parts = [sum("existing") && `${sum("existing").toLocaleString()} already in your catalog get tagged`,
      sum("new") && `${sum("new").toLocaleString()} new ones get added`,
      sum("already") && `${sum("already").toLocaleString()} are already tagged${sum("existing") + sum("new") ? "" : " (nothing to do)"}`].filter(Boolean);
    box.innerHTML = `<p class="small" style="margin:12px 0 4px"><strong>${r.total.toLocaleString()} recipes</strong> in ${r.groups.length} books: ${parts.join(", ")}.
        ${un.length ? `${un.length} book${un.length > 1 ? "s aren't" : " isn't"} in your catalog (skipped unless you pick one).` : ""}</p>
      ${un.length ? `<div class="overflow"><table class="preview eyb"><tbody>${un.map((g) => `<tr data-t="${esc(g.eyb_title)}"><td><strong>${esc(g.eyb_title)}</strong>
        <div class="small muted">${esc(g.author)} · ${g.count} recipes</div></td><td><select class="dec" aria-label="Which book">${opt(null)}</select></td></tr>`).join("")}</tbody></table></div>` : ""}
      <div class="actions"><button class="primary" id="inggo">Tag recipes</button></div>`;
    $("#inggo").onclick = () => busy($("#inggo"), async () => {
      const name = $("#ingname").value.trim();
      if (!name) { toast("Name the ingredient first"); $("#ingname").focus(); return; }
      const decisions = {};
      r.groups.forEach((g) => { decisions[g.eyb_title] = g.match ? g.match.id : "skip"; });
      $$("#ingprev tr[data-t]").forEach((tr) => { decisions[tr.dataset.t] = $(".dec", tr).value; });
      const fd2 = new FormData(); fd2.append("file", ingfile); fd2.append("ingredient", name); fd2.append("decisions", JSON.stringify(decisions));
      fd2.append("hint", $("#inghint").checked ? "1" : "0");
      try {
        const res = await api("ingredients/commit", { method: "POST", body: fd2 });
        box.innerHTML = `<div class="panel" style="margin:12px 0 0"><strong>${esc(res.ingredient)}${res.hint ? " (search hint)" : ""}:</strong> ${res.tagged.toLocaleString()} recipes tagged${res.added_recipes ? ` (${res.added_recipes} new recipes added)` : ""}, ${res.total.toLocaleString()} in all.
          <a href="#/?ingredient=${encodeURIComponent(res.ingredient)}">Show them</a></div>`;
        S.ingredients = null; S.facets = null; ingList(); $("#ingname").value = ""; ingfile = null;
      } catch (err) { toast(err.message); }
    });
  };
  $("#ingfile").onchange = (e) => { ingfile = e.target.files[0]; e.target.value = ""; if (ingfile) ingPreview(); };
  // A zip of ingredient lists: preview every file with an editable tag name, then tag them all at once.
  const MINOR = /^(.+)\s(stock|broth|fat|paste|sauce|vinegar|wine|flour|starch)$/i;  // see MINOR_FORMS in ingredients.py
  const sing = (w) => w.toLowerCase().replace(/(oe|ie)?s$/, (m, x) => (x === "ie" ? "y" : x === "oe" ? "o" : ""));
  // "Tomato paste" -> "Tomatoes", when that tag exists (only then does it demote anything)
  const minorOf = (tag) => { const m = tag.trim().match(MINOR); return m ? ingNames.find((n) => sing(n) === sing(m[1])) : null; };
  let zipfile = null;
  const zipPreview = async () => {
    const box = $("#zipprev");
    box.innerHTML = `<p class="small muted">Reading the zip…</p>`;
    const fd = new FormData(); fd.append("file", zipfile);
    let r;
    try { r = await api("ingredients/zip/preview", { method: "POST", body: fd }); } catch (err) { box.innerHTML = ""; toast(err.message); return; }
    const short = (f) => f.replace(/\s*-\s*all pages combined/i, "").replace(/\.csv$/i, "");
    const key = (t) => t.trim().toLowerCase();
    box.innerHTML = `<p class="small" id="zipsum"></p>
      ${r.problems.length ? `<p class="small review">${r.problems.map(esc).join("<br>")}</p>` : ""}
      <div class="overflow"><table class="preview zip"><thead><tr><th></th><th>File</th><th>Tag</th><th>Search hint</th><th>Recipes</th></tr></thead><tbody>
      ${r.files.map((f, i) => `<tr data-i="${i}"><td><input type="checkbox" class="zin" checked aria-label="Import this file"></td>
        <td>${esc(short(f.file))}</td>
        <td><input class="ztag" list="dl-ing" value="${esc(f.tag)}" aria-label="Tag name"><div class="small muted zminor"></div></td>
        <td><input type="checkbox" class="zhint" ${f.hint ? "checked" : ""} aria-label="Search hint only"></td>
        <td class="small">${f.recipes.toLocaleString()}: ${(f.existing + f.new).toLocaleString()} to tag${f.new ? ` (${f.new.toLocaleString()} new)` : ""}${f.already ? `, ${f.already.toLocaleString()} already` : ""}${f.skipped ? `, <span title="${esc(f.skipped_books.join(", "))}">${f.skipped.toLocaleString()} skipped</span>` : ""}</td></tr>`).join("")}
      </tbody></table></div>
      <p class="small muted">“Skipped” recipes are from books that aren't in your catalog (hover to see which); a zip import never adds books.</p>
      <div class="actions"><button class="primary" id="zipgo">Tag recipes</button></div>`;
    const rows = $$("#zipprev tr[data-i]");
    const refresh = () => {
      const on = rows.filter((tr) => $(".zin", tr).checked && $(".ztag", tr).value.trim());
      const tags = new Set(on.map((tr) => key($(".ztag", tr).value)));
      $("#zipsum").innerHTML = `<strong>${on.length} of ${rows.length} files</strong> → ${tags.size} tag${tags.size === 1 ? "" : "s"}.`;
      rows.forEach((tr) => { const m = minorOf($(".ztag", tr).value); $(".zminor", tr).textContent = m ? `↓ minor form of ${m}` : ""; });
    };
    rows.forEach((tr) => {
      $(".zin", tr).onchange = refresh;
      $(".ztag", tr).oninput = refresh;
      $(".zhint", tr).onchange = () => {  // one tag is either a hint or a chip: keep its files in step
        const k = key($(".ztag", tr).value);
        rows.forEach((o) => { if (key($(".ztag", o).value) === k) $(".zhint", o).checked = $(".zhint", tr).checked; });
      };
    });
    refresh();
    $("#zipgo").onclick = async () => {
      const plan = rows.filter((tr) => $(".zin", tr).checked && $(".ztag", tr).value.trim())
        .map((tr) => ({ file: r.files[+tr.dataset.i].file, tag: $(".ztag", tr).value.trim(), hint: $(".zhint", tr).checked }));
      if (!plan.length) { toast("Nothing selected"); return; }
      const fd2 = new FormData(); fd2.append("file", zipfile); fd2.append("plan", JSON.stringify(plan));
      $("#zipgo").disabled = true; $("#zipgo").textContent = "Tagging…";
      try {
        const res = await api("ingredients/zip/commit", { method: "POST", body: fd2 });
        box.innerHTML = `<div class="panel" style="margin:12px 0 0"><strong>Done:</strong> ${res.tags.length} tag${res.tags.length === 1 ? "" : "s"} updated.
          <ul class="rlist">${res.tags.map((t) => `<li><div class="rn"><a href="#/?ingredient=${encodeURIComponent(t.tag)}">${esc(t.tag)}</a>${t.hint ? ` <span class="small muted">· search hint</span>` : ""}
            <div class="bk">${t.files.length} file${t.files.length === 1 ? "" : "s"} · ${t.tagged.toLocaleString()} tagged${t.added_recipes ? ` (${t.added_recipes.toLocaleString()} new recipes)` : ""}</div></div>
            <span class="pg">${t.total.toLocaleString()} in all</span></li>`).join("")}</ul></div>`;
        S.ingredients = null; S.facets = null; zipfile = null; ingList();
      } catch (err) { toast(err.message); $("#zipgo").disabled = false; $("#zipgo").textContent = "Tag recipes"; }
    };
  };
  $("#ingzip").onchange = (e) => { zipfile = e.target.files[0]; e.target.value = ""; if (zipfile) zipPreview(); };
  let file = null;
  $("#eybfile").onchange = async (e) => {
    file = e.target.files[0]; e.target.value = "";
    if (!file) return;
    $("#eybname").textContent = file.name;
    const fd = new FormData(); fd.append("file", file);
    try { renderEyb(await api("eyb/preview", { method: "POST", body: fd })); } catch (err) { toast(err.message); }
  };
  function bookRow(x, others) {
    const e = x.eyb, m = x.match;
    const opts = (m ? `<option value="${m.id}" selected>${esc(m.title)} (${esc(x.method)})</option>` : "") +
      `<option value="create" ${m ? "" : "selected"}>Add as a new book</option><option value="skip">Skip</option>` +
      (others.length ? `<optgroup label="Or link to">${others.map((b) => `<option value="${b.id}">${esc(b.title)}</option>`).join("")}</optgroup>` : "");
    return `<tr data-i="${x.i}"><td><strong>${esc(e.title)}</strong><div class="small muted">${esc(e.authors.join(", "))}${e.isbn ? " · " + esc(e.isbn) : ""}${e.format ? " · " + esc(e.format) : ""}</div></td>
      <td><select class="dec" aria-label="Which book">${opts}</select>
      ${x.retitle ? `<label class="chk small"><input type="checkbox" class="rt" ${x.retitle_default ? "checked" : ""}> Use EYB's title</label>` : ""}
      ${x.fills.length ? `<div class="small muted">adds ${esc(x.fills.join(", "))}</div>` : ""}</td></tr>`;
  }
  function renderEyb(r) {
    const box = $("#eybprev");
    if (r.kind === "books") {
      const attention = r.rows.filter((x) => !x.match || !["ISBN", "earlier import", "title + author"].includes(x.method) || x.retitle_default);
      const rest = r.rows.filter((x) => !attention.includes(x));
      const others = r.catalog_unmatched;
      box.innerHTML = `<div class="section-h"><h2>Bookshelf: ${r.total} books</h2><span class="small muted">${r.matched} matched · ${r.total - r.matched} new</span></div>
        <p class="small muted">Check the first list: new books, weaker matches and suggested title fixes. Pick “Or link to” if a new one is really a book you already have here.
          EYB may list books you no longer own; new ones land on Needs review either way.</p>
        ${r.total - r.matched ? `<div class="actions" style="margin:6px 0"><button id="allnew">Add all ${r.total - r.matched} new</button><button id="skipnew">Skip all new</button></div>` : ""}
        <div class="overflow"><table class="preview eyb"><tbody>${attention.map((x) => bookRow(x, others)).join("")}</tbody></table></div>
        <details><summary class="small">Matched by ISBN or title + author (${rest.length})</summary>
        <div class="overflow"><table class="preview eyb"><tbody>${rest.map((x) => bookRow(x, others)).join("")}</tbody></table></div></details>
        ${others.length ? `<p class="small muted">${others.length} books here aren't on your EYB Bookshelf (they stay as they are).</p>` : ""}
        <div class="actions"><button class="primary" id="eybgo">Import bookshelf</button></div>`;
      const setNew = (v) => $$("tr[data-i] select.dec", box).forEach((sel) => {
        if (["create", "skip"].includes(sel.value)) sel.value = v;
      });
      if ($("#allnew")) { $("#allnew").onclick = () => setNew("create"); $("#skipnew").onclick = () => setNew("skip"); }
      $("#eybgo").onclick = () => busy($("#eybgo"), async () => {
        const decisions = {}, retitle = [];
        $$("tr[data-i]", box).forEach((tr) => {
          decisions[tr.dataset.i] = $(".dec", tr).value;
          if ($(".rt", tr) && $(".rt", tr).checked) retitle.push(+tr.dataset.i);
        });
        const fd = new FormData(); fd.append("file", file); fd.append("decisions", JSON.stringify(decisions)); fd.append("retitle", JSON.stringify(retitle));
        const res = await api("eyb/commit", { method: "POST", body: fd });
        S.facets = null;
        box.innerHTML = `<div class="panel"><strong>Bookshelf imported.</strong> ${res.updated} books updated${res.retitled ? ` (${res.retitled} retitled)` : ""}, ${res.created} added${res.skipped ? `, ${res.skipped} skipped` : ""}. New books are on the <a href="#/review">Needs review</a> list for cuisine and tags.</div>`;
        status();
      });
    } else {
      const opt = (sel) => `<option value="skip">Skip</option><option value="create">Add as a new book</option>` + r.books.map((b) => `<option value="${b.id}" ${sel && sel.id === b.id ? "selected" : ""}>${esc(b.title)}</option>`).join("");
      box.innerHTML = `<div class="section-h"><h2>Recipes: ${r.total}</h2><span class="small muted">${r.groups.length} books</span></div>
        <div class="overflow"><table class="preview eyb"><tbody>${r.groups.map((g) => `<tr data-t="${esc(g.eyb_title)}">
          <td><strong>${esc(g.eyb_title)}</strong><div class="small muted">${g.count} recipe${g.count === 1 ? "" : "s"}${g.with_pages < g.count ? ` (${g.count - g.with_pages} without page numbers)` : ""} · ${g.new} new</div></td>
          <td><select class="dec" aria-label="Which book">${opt(g.match)}</select>${g.match ? (g.method === "eyb title" ? "" : `<div class="small muted">matched by ${esc(g.method)}</div>`) : `<div class="small review hint">Not in your catalog: pick the book, add it, or skip</div>`}</td></tr>`).join("")}</tbody></table></div>
        ${r.groups.some((g) => !g.match) ? `<div class="actions" style="margin:6px 0"><button id="unadd">Add all unmatched as new books</button><button id="unskip">Skip all unmatched</button></div>` : ""}
        <div class="actions"><button class="primary" id="eybgo">Import recipes</button></div>`;
      const setUn = (v) => r.groups.forEach((g) => { if (!g.match) { const sel = $(`tr[data-t="${CSS.escape(g.eyb_title)}"] select`, box); if (sel) { sel.value = v; sel.onchange && sel.onchange(); } } });
      if ($("#unadd")) { $("#unadd").onclick = () => setUn("create"); $("#unskip").onclick = () => setUn("skip"); }
      $$("tr[data-t] select", box).forEach((sel) => sel.onchange = () => { const h = $(".hint", sel.closest("td")); if (h) h.hidden = sel.value !== "skip"; });
      $$("tr[data-t] select", box).forEach((sel) => sel.onchange && sel.onchange());
      $("#eybgo").onclick = () => busy($("#eybgo"), async () => {
        const decisions = {};
        $$("tr[data-t]", box).forEach((tr) => { decisions[tr.dataset.t] = $(".dec", tr).value; });
        const fd = new FormData(); fd.append("file", file); fd.append("decisions", JSON.stringify(decisions));
        const res = await api("eyb/commit", { method: "POST", body: fd });
        S.facets = null;
        box.innerHTML = `<div class="panel"><strong>Recipes imported.</strong> ${res.added.toLocaleString()} added to ${res.books} books${res.created_books ? ` (${res.created_books} new books, on <a href="#/review">Needs review</a>)` : ""}${res.duplicates ? `, ${res.duplicates} already here` : ""}${res.skipped ? `, ${res.skipped} skipped` : ""}.</div>`;
      });
    }
  }
}

/* ---------- what should we cook ---------- */
const COOK_MODES = [["any", "Any"], ["new", "Never made"], ["stale", "Not lately"], ["want", "Want to try"], ["neglected", "From a neglected book"]];
const COOK_EMPTY = {
  new: "Everything that fits has been made.", stale: "Nothing you've made is overdue. Try Any or Never made.",
  want: "Nothing starred and unmade fits. Star recipes on a book's page to fill this list.", any: "Nothing fits.",
  neglected: "No cookbook is overdue: every one with an index has been cooked from in the past year.",
};
const newSeed = () => Math.random().toString(36).slice(2, 10);
// rows, sum and next are the suggestions as last loaded (stale: they no longer match the filters, or something was saved);
// at is the one that was opened and where it sat on the screen.
S.cook = { mode: "any", cuisine: "", ing: ["", ""], seed: newSeed(), rows: [], sum: null, next: null, at: null, stale: false };
async function cookView() {
  const [f] = await Promise.all([loadFacets(), loadIngredients()]);
  if (!document.body.classList.contains("s-cook")) return;   // left before it loaded
  const c = S.cook;
  $("#rail").innerHTML = `<form class="cookbar" id="cook-form" autocomplete="off">
      <input id="ci0" type="search" list="dl-cook-ing" placeholder="An ingredient" aria-label="Ingredient" enterkeyhint="search" value="${esc(c.ing[0])}">
      <input id="ci1" type="search" list="dl-cook-ing" placeholder="And another" aria-label="Second ingredient (optional)" enterkeyhint="search" value="${esc(c.ing[1])}">
      <datalist id="dl-cook-ing">${S.ingredients.map((i) => `<option value="${esc(i.name)}">`).join("")}</datalist>
      <div class="seg" role="group" aria-label="Which recipes">${COOK_MODES.map(([k, t]) =>
        `<button type="button" data-m="${k}" aria-pressed="${c.mode === k}" class="${c.mode === k ? "on" : ""}">${t}</button>`).join("")}</div>
      <div class="cook-row">
        <select id="cc" aria-label="Cuisine"><option value="">Any cuisine</option>${f.cuisines.map((x) =>
          `<option value="${esc(x.name)}" ${x.name === c.cuisine ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select>
        <button type="button" class="primary" id="shuffle">${ic("shuf")}Shuffle</button>
      </div>
    </form>`;
  view.innerHTML = `<h1>What should we cook?</h1>
    <p class="muted" id="cook-note" role="status">Loading…</p>
    <ul class="cooklist" id="cook-list"></ul>
    <div class="actions hidden" id="cook-more"><button type="button" id="cook-more-btn">Show more</button></div>`;
  const card = (x) => `<li><a class="idea cook" data-id="${x.id}" href="${x.house ? `#/recipe/${esc(x.uid)}` : `#/book/${x.book_id}?recipe=${x.id}`}">
      <div class="cbody">
        <div class="in">${esc(x.name)}</div>
        <div class="ib">${x.house ? `<span class="pg house">Recipe</span>` : x.page ? `<span class="pg">p. ${esc(x.page)}</span>` : x.url ? `<span class="pg web">Website</span>` : ""}<span class="bk">${esc(x.book_title)} ${awayHTML({ status: x.book_status })}</span></div>
        ${x.heading ? `<div class="rh">${esc(x.heading)}</div>` : ""}
        <div class="extra">${[x.starred ? `<span class="star">want to try</span>` : "",
          x.times_made ? `made ${x.times_made}×${x.last_made || x.last_made_label ? `, last ${lastText(x.last_made, x.last_made_label)}` : ""}`
            : x.last_made ? `made ${lastText(x.last_made, x.last_made_label)}` : "never made",
          x.best_rating != null ? `<span class="rating">${num(x.best_rating)}/10</span>` : "",
          x.in_season && x.in_season.length ? `<span class="season">in season: ${x.in_season.map(esc).join(", ")}</span>` : ""].filter(Boolean).join(" · ")}</div>
      </div>${x.photo ? `<img class="cthumb" loading="lazy" src="${esc(x.photo)}" alt="">` : ""}</a></li>`;
  const list = $("#cook-list"), note = $("#cook-note"), moreBox = $("#cook-more"), seg = $("#cook-form .seg");
  const cardOf = (id) => $(`a[data-id="${id}"]`, list);
  const filtered = () => c.ing.some((x) => x.trim()) || c.cuisine;
  const say = () => {
    const { pool, title_only: bare } = c.sum;
    note.textContent = (pool ? `${pool.toLocaleString()} recipe${pool === 1 ? "" : "s"} fit` : "")
      + (bare.length ? `${pool ? ". " : ""}No ingredient tag for ${bare.join(", ")}: matched on recipe titles only.` : "");
    moreBox.classList.toggle("hidden", c.next == null);
  };
  let seq = 0;
  const load = async (more = false, want = 20) => {
    const mine = ++seq;
    const p = new URLSearchParams({ mode: c.mode, limit: Math.min(want, 50), offset: more ? c.next : 0, seed: c.seed });
    for (const x of c.ing) if (x.trim()) p.append("with", x.trim());
    if (c.cuisine) p.set("cuisine", c.cuisine);
    if (!more) { c.stale = true; list.setAttribute("aria-busy", "true"); }
    let r;
    try { r = await api("cook?" + p); }
    catch (e) {
      if (mine !== seq || !list.isConnected) return;
      if (more) throw e;   // the list stays, and the button's busy() says what went wrong
      c.rows = [];
      list.removeAttribute("aria-busy"); note.textContent = ""; moreBox.classList.add("hidden");
      list.innerHTML = `<li class="empty">${esc(e.message)}<div><button type="button" class="btn">Try again</button></div></li>`;
      $("button", list).onclick = () => load();
      window.scrollTo(0, 0);
      return;
    }
    if (mine !== seq || !list.isConnected) return;  // a newer request, or the page changed
    c.rows = more ? c.rows.concat(r.recipes) : r.recipes; c.sum = { pool: r.pool, title_only: r.title_only }; c.next = r.next_offset;
    if (more) {
      list.insertAdjacentHTML("beforeend", r.recipes.map(card).join(""));
      if (r.recipes.length) cardOf(r.recipes[0].id).focus({ preventScroll: true });   // the button moved below the new ones
    } else {
      c.stale = false; list.removeAttribute("aria-busy");
      list.innerHTML = r.recipes.map(card).join("") || `<li class="empty">${COOK_EMPTY[c.mode]}${filtered() ? ` Try fewer ingredients or another cuisine.<div><button type="button" class="btn">Clear ingredients and cuisine</button></div>` : ""}</li>`;
      const clear = $(".empty button", list);
      if (clear) clear.onclick = () => { c.ing = ["", ""]; c.cuisine = ""; $("#ci0").value = $("#ci1").value = $("#cc").value = ""; load(); };
      window.scrollTo(0, 0);   // a new list starts at its top, wherever Shuffle was tapped
    }
    say();
  };
  // The chosen mode can sit past the edge of the phone's line of pills.
  const showMode = () => { const b = $(".on", seg); seg.scrollLeft = b.offsetLeft - seg.offsetLeft - (seg.clientWidth - b.offsetWidth) / 2; };
  $("#cook-form").onsubmit = (e) => { e.preventDefault(); if (phone()) document.activeElement.blur(); load(); };   // puts the keyboard away
  $$("button", seg).forEach((b) => b.onclick = () => {
    c.mode = b.dataset.m;
    $$("button", seg).forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", x === b); });
    showMode(); load();
  });
  [0, 1].forEach((i) => $("#ci" + i).addEventListener("input", debounce((e) => { c.ing[i] = e.target.value; load(); }, 300)));
  $("#cc").onchange = (e) => { c.cuisine = e.target.value; load(); };
  $("#shuffle").onclick = () => { c.seed = newSeed(); load(); };
  $("#cook-more-btn").onclick = (e) => busy(e.currentTarget, () => load(true));
  list.addEventListener("click", (e) => {
    const a = e.target.closest("a.idea");
    if (a) c.at = { id: a.dataset.id, top: a.getBoundingClientRect().top, n: c.rows.length };
  });
  showMode();
  // Back from a dish: the same list, at the same place. After a save the list is asked for again, so nothing on it is stale.
  const at = c.at; c.at = null;
  if (at && !c.stale && c.rows.length) { list.innerHTML = c.rows.map(card).join(""); say(); }
  else {
    await load(false, at ? at.n : 20);
    while (at && list.isConnected && !c.stale && c.rows.length < at.n && c.next != null) {   // the server sends 50 at most
      try { await load(true, at.n - c.rows.length); } catch { break; }
    }
  }
  const back = at && list.isConnected && cardOf(at.id);
  if (back) { putAt(back, at.top); back.focus({ preventScroll: true }); }
}

/* ---------- stats ---------- */
// Top 12 as bars, with every row in a list underneath when there are more.
function ranked(rows, href, empty) {
  if (!rows.length) return `<p class="small muted">${empty}</p>`;
  const books = (r) => (r.books === 1 ? " book" : " books");
  return hbars(rows.slice(0, 12), (r) => r.name, (r) => r.books, href, books) + (rows.length > 12 ? `
    <details style="margin-top:12px"><summary>All ${rows.length}</summary><ul class="rlist">${rows.map((r) =>
      `<li><div class="rn"><a href="${href(r)}">${esc(r.name)}</a></div><span class="pg">${r.books}</span></li>`).join("")}</ul></details>` : "");
}
function hbars(rows, label, value, href, note) {
  const max = Math.max(1, ...rows.map(value));
  return `<div class="hbars">${rows.map((r) => `<a class="hb" href="${href ? href(r) : "#/stats"}" data-tip="${esc(label(r))}: ${value(r)}${note ? esc(note(r)) : ""}">
    <span class="hl">${esc(label(r))}</span><span class="ht"><span class="hf" style="width:${(value(r) / max) * 100}%"></span></span>
    <span class="hv">${value(r)}</span></a>`).join("")}</div>`;
}
// A short list for Shelf check: the first few, the rest under "more". `right` is the note on the right of a row.
function shelfList(rows, right, empty) {
  if (!rows.length) return `<p class="small muted">${empty}</p>`;
  const li = (b) => `<li><div class="rn"><a href="#/book/${b.id}">${esc(b.title)}</a></div><span class="pg">${right(b)}</span></li>`;
  return `<ul class="rlist">${rows.slice(0, 8).map(li).join("")}</ul>` + (rows.length > 8 ? `
    <details style="margin-top:12px"><summary>${rows.length - 8} more</summary><ul class="rlist">${rows.slice(8).map(li).join("")}</ul></details>` : "");
}
async function statsView() {
  const [s, dl] = await Promise.all([api("stats"), api("dinnerlog?force=1")]);
  const months = [];
  const now = new Date(); now.setDate(1);
  for (let i = 11; i >= 0; i--) {
    const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
    const k = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
    months.push({ k, label: d.toLocaleDateString(undefined, { month: "short" }), n: (s.months.find((m) => m.m === k) || {}).n || 0 });
  }
  const mmax = Math.max(1, ...months.map((m) => m.n));
  let allBooks = null;
  const missing = (k) => s.missing[k] ? `${s.missing[k]} book${s.missing[k] === 1 ? " has" : "s have"} no ${k === "year" ? "publication year" : k} recorded` : "";
  const note = (k) => s.missing[k] ? `<p class="small muted" style="margin-top:0">${missing(k)}.</p>` : "";
  view.innerHTML = `<h1>Stats</h1>
    <dl class="facts totals">
      <div><dt>Cookbooks</dt><dd>${s.books}</dd></div>
      <div><dt>Recipes indexed${s.books_indexed ? ` from ${s.books_indexed} indexes` : ""}</dt><dd>${s.recipes.toLocaleString()}</dd></div>
      <div><dt>Cookbook dinners, last 12 months</dt><dd>${s.dinners_last_year}</dd></div>
      <div><dt>Books cooked from, ever</dt><dd>${s.books_cooked_from}</dd></div>
      ${s.online.length ? `<div><dt>Recipes saved from ${s.online.map((o) => `<a href="#/book/${o.id}">${esc(o.title)}</a>`).join(", ")}</dt><dd>${s.online.reduce((t, o) => t + o.recipes, 0).toLocaleString()}</dd></div>` : ""}
    </dl>
    ${dl.available ? `<div class="panel wide"><h3>Cookbook dinners per month</h3>
      <div class="vbars" role="img" aria-label="Cookbook dinners per month, last 12 months">${months.map((m) => `<div class="vb" tabindex="0" data-tip="${m.label}: ${m.n} dinner${m.n === 1 ? "" : "s"}">
        <span class="vv">${m.n || ""}</span><span class="vf" style="--n:${m.n / mmax}"></span><span class="vl">${m.label}</span></div>`).join("")}</div></div>` : ""}
    <div class="cols">
      <div class="panel"><h3>Most cooked-from books</h3>${s.top_books.length ? hbars(s.top_books, (r) => r.title, (r) => r.n, (r) => `#/book/${r.id}`, (r) => (r.last || r.last_label ? `, last ${lastText(r.last, r.last_label)}` : "")) : `<p class="small muted">Nothing cooked from a book yet.</p>`}</div>
      <div class="panel"><h3>Best-rated recipes <a class="small" href="#/rated">All rated 8+ →</a></h3>${s.top_recipes.length ? `<ul class="rlist">${s.top_recipes.map((r) => `<li><div class="rn"><a href="#/book/${r.book_id}">${esc(r.name)}</a><div class="bk">${esc(r.book_title)}${r.n ? ` · cooked ${r.n}×` : ""}</div></div><span class="rating">${num(r.avg)}</span></li>`).join("")}</ul>` : `<p class="small muted">No ratings yet.</p>`}</div>
      <div class="panel"><h3>Cuisines</h3><p class="small muted" style="margin-top:0">Books per cuisine${(s.cuisines.find((c) => c.name === "(none)") || {}).books ? ` · ${s.cuisines.find((c) => c.name === "(none)").books} books have no cuisine set` : ""}</p>${hbars(s.cuisines.filter((c) => c.name !== "(none)").slice(0, 14), (r) => r.name, (r) => r.books, (r) => r.name === "(none)" ? "#/" : `#/?cuisine=${encodeURIComponent(r.name)}`, (r) => ` books, cooked ${r.cooked}×`)}</div>
      <div class="panel"><h3>Off the shelf <span class="muted small">${s.off_shelf.length}</span></h3>${s.off_shelf.length ? `<ul class="rlist">${s.off_shelf.map((b) => `<li><div class="rn"><a href="#/book/${b.id}">${esc(b.title)}</a></div><span class="pg">since ${fmtDay(b.out_since)}</span></li>`).join("")}</ul>` : `<p class="small muted">Everything's on the shelf. Use “Pulled out” on a book's page.</p>`}</div>
    </div>
    <h2 class="stats-h">Shelf check</h2>
    <p class="small muted" style="margin-top:0">What the collection is neglecting. <a href="#/cook">Cook → From a neglected book</a> draws recipes from the first two lists.</p>
    <div class="cols">
      <div class="panel"><h3>Never cooked from <span class="muted small">${s.never_cooked.length}</span></h3>
        ${shelfList(s.never_cooked, () => "", "Every cookbook has been cooked from at least once.")}</div>
      <div class="panel"><h3>Not cooked from in 12 months <span class="muted small">${s.shelf_check.lapsed.length}</span></h3>
        <p class="small muted" style="margin-top:0">Cooked from before, longest ago first.</p>
        ${shelfList(s.shelf_check.lapsed, (b) => (b.last ? `last ${lastText(b.last, b.last_label)}` : "no date"), "Nothing has gone quiet: every book cooked from before was used this year.")}</div>
      <div class="panel"><h3>Cooked a lot, never rated</h3>
        <p class="small muted" style="margin-top:0">The books we use most that have no stars yet.</p>
        ${shelfList(s.shelf_check.unrated_most_cooked, (b) => `cooked ${b.n}×`, "Every book we cook from has a rating.")}</div>
      <div class="panel"><h3>Index coverage</h3>${(() => {
        const ix = s.shelf_check.index;
        return `<p class="small muted" style="margin-top:0">${ix.indexed} of ${ix.total} cookbooks have an index in the catalog.</p>
          <div class="prog"><span class="bar"><span style="width:${ix.total ? Math.round((ix.indexed / ix.total) * 100) : 0}%"></span></span></div>
          ${ix.not_indexed ? `<p><a class="go" href="#/review">Not indexed yet (${ix.not_indexed}) →</a></p>` : `<p class="small muted">Every cookbook is indexed.</p>`}`;
      })()}</div>
    </div>
    <h2 class="stats-h">The collection</h2>
    <div class="cols">
      <div class="panel"><h3>By author <span class="muted small">${s.by_author.length}</span></h3>
        <p class="small muted" style="margin-top:0">${s.by_author.filter((a) => a.books > 1).length} authors with more than one book. Books by several authors count for each.${s.missing.author ? ` ${missing("author")}.` : ""}</p>
        ${ranked(s.by_author, (r) => `#/?author=${encodeURIComponent(r.name)}`, "No authors yet.")}</div>
      <div class="panel"><h3>By publisher <span class="muted small">${s.by_publisher.length}</span></h3>
        ${note("publisher")}
        ${ranked(s.by_publisher, (r) => `#/?publisher=${encodeURIComponent(r.name)}`, "No publishers recorded yet.")}</div>
      <div class="panel"><h3>By tag <span class="muted small">${s.by_tag.length}</span></h3>
        ${ranked(s.by_tag, (r) => `#/?tag=${encodeURIComponent(r.name)}`, "No tags yet.")}</div>
      <div class="panel"><h3>Book ratings</h3>${s.ratings.length ? `
        <p class="small muted" style="margin-top:0">${s.ratings.reduce((t, r) => t + r.books, 0)} rated, averaging ${num(s.rating_avg)} stars</p>
        ${hbars(s.ratings, (r) => starLabel(r.stars), (r) => r.books, () => "#/?sort=rating", (r) => (r.books === 1 ? " book" : " books"))}`
        : `<p class="small muted">No books rated yet. Rate one with the stars on its page.</p>`}</div>
      ${s.by_decade.length ? `<div class="panel"><h3>By decade published</h3>
        ${note("year")}
        ${hbars(s.by_decade, (r) => r.name, (r) => r.books, null, (r) => (r.books === 1 ? " book" : " books"))}</div>` : ""}
      ${s.by_format.length ? `<div class="panel"><h3>By format</h3>
        ${note("format")}
        ${hbars(s.by_format, (r) => r.name, (r) => r.books, null, (r) => (r.books === 1 ? " book" : " books"))}</div>` : ""}
    </div>
    <div class="panel wide" id="dlpanel"><h3>Dinner Log</h3>${dl.available ? `
      <p class="small muted" style="margin-top:0">${dl.meals} cookbook dinners · ${dl.recipe_matched} matched to a recipe${dl.linked ? ` (${dl.linked} logged from here)` : ""} · ${dl.book_only} matched to a book only · fetched ${esc(dl.pulled || "")}</p>
      ${dl.unmatched_titles.length ? `<p class="small">These cookbook names from Dinner Log don't match a book here. Pick the book once and every dinner with that name follows.</p>
        <ul class="rlist">${dl.unmatched_titles.map((t) => `<li data-title="${esc(t.title)}"><div class="rn">${esc(t.title)} <span class="muted small">${t.n} dinner${t.n > 1 ? "s" : ""}</span></div>
        <select class="alias" aria-label="Which book" style="max-width:55%"><option value="">Pick a book…</option></select></li>`).join("")}</ul>` : `<p class="small">Every cookbook name in Dinner Log matches a book.</p>`}`
      : dl.source ? `<p class="small muted" style="margin-top:0">Couldn't get cooking history from Dinner Log at <code>${esc(dl.source)}</code>${dl.error ? ` (${esc(dl.error)})` : ""}.${dl.pulled ? ` Showing what it sent at ${esc(dl.pulled)}.` : ""}</p>`
      : `<p class="small muted" style="margin-top:0">Cooking history is off. Set <code>DINNERLOG_API_URL</code> and <code>DINNERLOG_TOKEN</code> to Dinner Log's private address and its <code>HISTORY_TOKEN</code>.</p>`}</div>`;
  const sels = $$("select.alias");
  if (sels.length) {
    allBooks = (await api("books?sort=title")).books;
    const o = allBooks.map((b) => `<option value="${b.id}">${esc(b.title)}</option>`).join("");
    sels.forEach((sel) => {
      sel.insertAdjacentHTML("beforeend", o);
      sel.onchange = () => busy(sel, async () => {
        await api("dinnerlog/alias", { method: "POST", body: { title: sel.closest("li").dataset.title, book_id: +sel.value } });
        toast("Matched"); statsView();
      });
    });
  }
}

/* ---------- recipes from websites ---------- */
// Bookmarklet: copies every NYT Cooking recipe link on the page (e.g. your Recipe Box) to the clipboard.
const BOOKMARKLET = String.raw`javascript:(()=>{const s=new Set();document.querySelectorAll('a[href]').forEach(a=>{const h=a.href.split(/[?#]/)[0];if(/cooking\.nytimes\.com\/recipes\/\d+/.test(h))s.add(h)});if(!s.size){alert('No NYT Cooking recipe links on this page.');return}const t=[...s].join('\n');navigator.clipboard.writeText(t).then(()=>alert(s.size+' recipe links copied. Paste them into Cookbook Collection: More, Recipes from websites.'),()=>prompt('Copy these '+s.size+' links:',t))})()`;
// "Spicy Chili With Beans Recipe - NYT Cooking" -> "Spicy Chili With Beans": the title a share sheet passes along.
const sharedTitle = (t) => (t || "").replace(/\s*[-–|]\s*(NYT Cooking|The New York Times|Serious Eats|Bon App[ée]tit|Epicurious|Food52)\b.*$/i, "")
  .replace(/\s+Recipe$/i, "").trim();
async function linksView() {
  const prefill = S.shared ? S.shared.text : "";
  const shareTitle = S.shared ? sharedTitle(S.shared.title) : "";
  S.shared = null;
  view.innerHTML = `<h1>Recipes from websites</h1>
    <p class="muted small">Paste links to recipes from NYT Cooking, Serious Eats or other sites: one or many, in any text. Each is saved with its name and link under its website, like a cookbook's index, and opens on the site where you're signed in. Nothing is downloaded from the site, so the name comes from the link: check it below.</p>
    <div class="panel"><textarea id="lt" rows="6" aria-label="Recipe links" placeholder="https://cooking.nytimes.com/recipes/1017256-french-onion-soup">${esc(prefill)}</textarea>
      <div class="actions"><button class="primary" id="lp">Preview</button></div><div id="lres"></div></div>
    <div class="panel"><h3>Your whole NYT Cooking Recipe Box</h3>
      <ol class="small"><li>On a computer, drag this button to the browser's bookmarks bar: <a class="btn" id="bml" href="${esc(BOOKMARKLET)}">Copy recipe links</a></li>
        <li>Open your Recipe Box on cooking.nytimes.com and scroll to the bottom, so every recipe has loaded.</li>
        <li>Click <b>Copy recipe links</b> in the bookmarks bar, paste here and preview.</li></ol>
      <p class="small muted" style="margin-bottom:0">It only reads the links already on the page, in your own signed-in browser. Saving again skips recipes that are already here, so you can repeat it whenever you've saved more.</p></div>
    <div class="panel"><h3>From your phone</h3>
      <p class="small muted" style="margin:0">Open Cookbook Collection's editor page in Chrome on Android and use <b>Add to Home screen</b> (install). Then <b>Share → Cookbook Collection</b> from the NYT Cooking app or any recipe page brings the link straight here.</p></div>`;
  $("#bml").addEventListener("click", (e) => e.preventDefault());   // it's for dragging to the bookmarks bar, not clicking
  const preview = async () => {
    let r;
    try { r = await api("online/preview", { method: "POST", body: { text: $("#lt").value } }); } catch (e) { toast(e.message); return; }
    const fresh = r.items.filter((x) => !x.recipe_id), saved = r.items.length - fresh.length;
    if (fresh.length === 1 && shareTitle) fresh[0].title = shareTitle;  // the site's own title beats one rebuilt from the link
    const plural = (n, w) => `${n.toLocaleString()} ${w}${n === 1 ? "" : "s"}`;
    $("#lres").innerHTML = `<p class="small">${plural(r.items.length, "recipe link")}${saved ? ` · ${saved.toLocaleString()} already saved` : ""}${r.skipped.length ? ` · ${plural(r.skipped.length, "other link")} skipped (not a recipe page)` : ""}</p>
      ${fresh.length ? `<ul class="rlist links">${fresh.map((x, i) => `<li data-i="${i}"><input type="checkbox" class="inc" checked aria-label="Save this one">
        <div class="rn"><input class="ln" value="${esc(x.title)}" aria-label="Recipe name"><div class="bk">${esc(x.site_name)} · <a href="${esc(x.url)}" target="_blank" rel="noopener">open ↗</a></div></div></li>`).join("")}</ul>
        <label class="chk"><input type="checkbox" id="lw"> Star them as want to try</label>
        <div class="actions"><button class="primary" id="ls">Save ${plural(fresh.length, "recipe")}</button></div>` : ""}`;
    if ($("#ls")) $("#ls").onclick = () => busy($("#ls"), async () => {
      const items = $$("#lres li[data-i]").filter((li) => $(".inc", li).checked)
        .map((li) => ({ url: fresh[+li.dataset.i].url, title: $(".ln", li).value, want_to_try: $("#lw").checked }));
      if (!items.length) { toast("Nothing selected"); return; }
      try {
        const res = await api("online/commit", { method: "POST", body: { items } });
        S.facets = null; S.ingredients = null;
        $("#lres").innerHTML = `<p>Saved ${plural(res.added, "recipe")}${res.duplicates ? ` (${res.duplicates.toLocaleString()} already here)` : ""}.
          ${res.books.map((b) => `<a href="#/book/${b.id}">Open ${esc(b.title)}</a>`).join(" · ")}</p>`;
        $("#lt").value = "";
      } catch (e) { toast(e.message); }
    });
  };
  $("#lp").onclick = preview;
  if (prefill) preview();
}

/* ---------- boot ---------- */
// The offline worker (static/sw.js, served at /sw.js; README, "Offline recipe pages"). Only a signed-in editor
// registers it, so the public site never installs one. The browser fetches /sw.js again on every navigation and
// installs a changed one.
function registerWorker() {
  if (!("serviceWorker" in navigator)) return;
  navigator.serviceWorker.register("/sw.js").catch(() => { /* not allowed here: no offline copies */ });
}
// Opened from the phone's share sheet (manifest share_target): /admin?title=…&text=…&url=…
if (ADMIN) {
  const sp = new URLSearchParams(location.search);
  if (sp.get("url") || sp.get("text")) {
    S.shared = { title: sp.get("title") || "", text: [sp.get("text"), sp.get("url")].filter(Boolean).join("\n") };
    history.replaceState(null, "", location.pathname + "#/links");
  }
}
(async () => {
  if (location.pathname.replace(/\/$/, "") === "/admin/recipe/new") history.replaceState(null, "", "/admin#/recipe/new" + location.search);
  if (!ADMIN) {
    const hit = cachedEditor();
    if (hit) applyEditor(hit);
    else probeEditor().then((p) => { applyEditor(p); renderNav(currentRoute()); });   // after first paint: nobody waits on it
  } else {
    try { S.features = await api("features"); } catch { S.features = {}; }
    try { await api("me"); registerWorker(); } catch (e) {
      // No answer at all (offline at the store) goes on to the page: a recipe opened here before comes from its
      // offline copy, and any other view says it needs a connection.
      if (!e.offline) {
        const why = e.data && e.data.reason;
        view.innerHTML = `<div class="empty">You're not signed in as an editor.${why ? `<p class="small" style="max-width:560px;margin:12px auto">${esc(why)}</p>` : ""} <a href="/">Back to the catalog</a></div>`;
        renderNav(""); show("page"); return;
      }
    }
  }
  route();
})();
