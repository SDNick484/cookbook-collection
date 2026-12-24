// Which colours to use: the device's own setting, or Light or Dark picked on this device. This runs in the head, before
// anything is drawn, so the page never flashes the other theme; style.css only looks at <html data-theme>.
(() => {
  const KEY = "theme", GROUND = { light: "#f4efe6", dark: "#1c1a17" };
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  let picked = "system";
  const read = () => { try { picked = localStorage.getItem(KEY); } catch { /* no storage: kept for this page only */ } if (!GROUND[picked]) picked = "system"; };
  const apply = () => {
    const now = picked === "system" ? (system.matches ? "dark" : "light") : picked;
    document.documentElement.dataset.theme = now;
    document.querySelectorAll("meta[name=theme-color]").forEach((m) => { m.content = GROUND[now]; });   // the phone's own bar
    document.dispatchEvent(new Event("themechange"));
  };
  window.theme = {
    get: () => picked,
    set(v) {
      picked = GROUND[v] ? v : "system";
      try { if (picked === "system") localStorage.removeItem(KEY); else localStorage.setItem(KEY, picked); } catch { /* as above */ }
      apply();
    },
  };
  system.addEventListener("change", apply);
  window.addEventListener("storage", (e) => { if (e.key === KEY || e.key === null) { read(); apply(); } });   // another tab
  read(); apply();
})();
