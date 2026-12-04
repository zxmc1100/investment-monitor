// Transport: the live server (/api + SSE) or a static export (data/*.json).
const mode = globalThis.document?.querySelector('meta[name="im-mode"]')?.content ?? "live";
export const isStatic = mode === "static";

// The server's one-line message for a failed request: monitor/server/app.py puts it in detail.error;
// Starlette's own errors carry a plain string; anything else is the HTTP status. Pure.
export function detailText(body, status) {
  const d = body?.detail;
  if (typeof d === "string" && d) return d.toUpperCase();
  if (typeof d?.error === "string" && d.error) return d.error;
  return `HTTP ${status}`;
}

// What a failed request tells the user: the server's message, never the request URL. Pure.
export const why = (e) => e?.detail ?? String(e?.message ?? e).toUpperCase();

async function json(url, init) {
  let r;
  try {
    r = await fetch(url, { cache: "no-store", ...init });
  } catch (e) {
    throw Object.assign(new Error(`${url}: ${e?.message ?? e}`), { status: 0, detail: "SERVER UNREACHABLE" });
  }
  if (!r.ok && r.status !== 202) {
    let body = null;
    try { body = await r.json(); } catch { /* not JSON: the status says it */ }
    const msg = detailText(body, r.status);
    throw Object.assign(new Error(`${url}: ${msg}`), { status: r.status, detail: msg });
  }
  return r.json();
}

export const registry = () => json(isStatic ? "data/screens.json" : "api/screens");
const path = (base, id, param) => `${base}/${id}${param ? `/${encodeURIComponent(param)}` : ""}`;

export const screen = (id, param) => json(isStatic ? `data/${id}.json` : path("api/screen", id, param));
export const ensure = (id, param) => (isStatic ? Promise.resolve(null) : json(path("api/ensure", id, param), { method: "POST" }));
export const refresh = (id, tier, param) =>
  json(`${path("api/refresh", id, param)}${tier ? `?tier=${encodeURIComponent(tier)}` : ""}`, { method: "POST" });
export const build = (id) => json(path("api/build", id), { method: "POST" });
export const prefs = () => (isStatic ? Promise.resolve(null) : json("api/prefs"));
export const setTarget = (name) => json("api/prefs", {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ target: name }) });
export const jobs = () => json("api/jobs");
const send = (url, method, body) => json(url, {
  method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
export const lookup = (q) => json(`api/lookup?q=${encodeURIComponent(q)}`);
export const watch = (ticker) => send("api/watchlist", "POST", { ticker });
export const unwatch = (ticker) => send(`api/watchlist/${encodeURIComponent(ticker)}`, "DELETE");

export const alerts = () => (isStatic ? Promise.resolve(null) : json("api/alerts"));
export const addAlert = (text) => send("api/alerts", "POST", { text });
export const delAlert = (id) => send(`api/alerts/${encodeURIComponent(id)}`, "DELETE");
export const ack = (body) => send("api/alerts/ack", "POST", body);

// TRADES: every write names the file version (etag) it was made on — 409 when the file changed meanwhile. On
// BOOK <NAME> every call names that book (app.js route: useBook) — a trade typed there goes into it.
let book = null;
export const useBook = (name) => { book = name || null; };
const tradeUrl = (rest = "") => `api/trades${rest}${book ? `?book=${encodeURIComponent(book)}` : ""}`;
const tradePath = (id) => tradeUrl(`/${encodeURIComponent(id)}`);
export const trades = () => json(tradeUrl());
export const addTrade = (etag, trade) => send(tradeUrl(), "POST", { etag, trade });
export const editTrade = (id, etag, trade) => send(tradePath(id), "PUT", { etag, trade });
export const delTrade = (id, etag) => send(tradePath(id), "DELETE", { etag });
export const previewTrades = (text, mode) => send(tradeUrl("/preview"), "POST", { text, mode });
export const importTrades = (etag, text, mode) => send(tradeUrl("/import"), "POST", { etag, text, mode });
export const resetTrades = (etag) => send(tradeUrl("/reset"), "POST", { etag });
export const undoTrades = (etag) => send(tradeUrl("/undo"), "POST", { etag });

// On another device (an iPad over Tailscale: https, settings remote_host) the service worker web/sw.js keeps every
// screen it fetched, so with the Mac asleep the terminal still opens on the last ones. Never on this Mac
// (loopback) or the static snapshot: nothing changes there. True when it registered.
export function keepOffline(nav = globalThis.navigator, loc = globalThis.location) {
  if (isStatic || !nav?.serviceWorker || ["localhost", "127.0.0.1"].includes(loc?.hostname)) return false;
  nav.serviceWorker.register("sw.js").catch(() => {});
  return true;
}

// The page code's version as the server stamped it into index.html (app.py web_version); null on a copy from before.
export const webVersion = globalThis.document?.querySelector('meta[name="im-web"]')?.content ?? null;
export let remote = false;                           // the service worker runs here (an iPad): set by subscribe

// An iPad's page runs the code it loaded: days old in a home-screen app, or sw.js's kept copies when the Mac took
// longer than its 4 s to start. Once the server names other code (ensure's web): reload, once per version, so a
// kept copy served again never loops. True when it reloads.
export function reloadIfOutdated(web, page = webVersion, on = remote,
  store = globalThis.sessionStorage, loc = globalThis.location) {
  if (!on || !web || web === page) return false;
  try {
    if (store.getItem("monitor.reloaded") === web) return false;
    store.setItem("monitor.reloaded", web);
  } catch { return false; }                          // no storage: no guard against a loop, so no reload
  loc.reload();
  return true;
}

export function subscribe(onEvent) {
  if (isStatic) return () => {};
  remote = keepOffline();
  const es = new EventSource("api/stream");
  es.addEventListener("screen", (e) => onEvent("screen", JSON.parse(e.data)));
  es.addEventListener("job", (e) => onEvent("job", JSON.parse(e.data)));
  es.addEventListener("alerts", (e) => onEvent("alerts", JSON.parse(e.data)));
  es.onopen = () => onEvent("conn", { ok: true });
  es.onerror = () => onEvent("conn", { ok: false });
  return () => es.close();
}
