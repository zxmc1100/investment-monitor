// Terminal shell: boot, hash router, render loop, command bar, status bar, overlays.
import { badge, noticeText, summary } from "./alerts.js";
import * as api from "./api.js";
import { buildBadges, buildRequest, buildsFromJobs, mergeBuilds, trackBuild } from "./build.js";
import { akaOf, enterText, fillsBar, helpRows, localOnlyMsg, parse, privateAt, splitRegistry, staticNotice, verbItems } from "./cmd.js";
import { changed } from "./diff.js";
import { $, esc } from "./dom.js";
import { fmtClock, fmtDate, fmtStamp } from "./fmt.js";
import { rank } from "./fuzzy.js";
import { ASK_MS, bindKeys, NAV_PAGE } from "./keys.js";
import { askFull, framed, listen, switchTo } from "./peer.js";
import { chartModes } from "./ranges.js";
import { followsLater, pageAt, pickCols, pickSort, viewSort } from "./render/table.js";
import { renderPanel, viewOf } from "./render/index.js";
import { changesHash, hashOf, keyOf, popBack, pushBack, routeOf } from "./route.js";
import { fitHidden, metaBadges } from "./status.js";
import { nextSortCol } from "./tablesort.js";
import { freshText, removable, replaceText, rowLine, stands, undoText } from "./ask.js";
import { describe, editValues, fmtQty, todayIso, tradeFrom } from "./trades.js";
import { fold, resolveWatch, watchItems } from "./watch.js";

// HELP's KEYS table (its COMMANDS table is cmd.helpRows). Screens are number keys; F1 is the only F-key.
function keyRows() {
  const top = Math.max(1, ...[...S.reg.screens, ...S.reg.private].map((s) => s.fkey ?? 0));
  return [
    ["Enter", "run the command · on an empty bar: open the cursor row (e.g. a security), "
      + "set TARGET on PORTFOLIOS, acknowledge on ALRT, edit a trade on TRADES — or step into a focused form"],
    ["Del", "delete the cursor row on TRADES — right after ↑↓ or a click on it, with an empty bar (asks first)"],
    ["Tab", "autocomplete (list open) · cycle panel focus (bar empty)"],
    [`1–${top}`, "jump to screen (bar empty)"],
    ["↑ ↓ PgUp PgDn Home End", "move the row cursor — a long list (MKT's movers, PORT's book) comes in pages: PgUp PgDn "
      + "turn one, its title's chips (1 · 2 · …) go to one"],
    ["Shift+← →", "sort by previous / next column"],
    ["Shift+↑ ↓", "sort ascending / descending"],
    ["Alt+↑ ↓", "command history"],
    ["Alt+1…9", "maximize panel n (again or Esc restores)"],
    ["drag on a chart", "zoom into that period · double-click zooms back out"],
    ["click a legend line", "hide that line on the chart (a benchmark you don't follow) · click it again to show it — "
      + "remembered in this browser; two lines left: a pane below them holds the first's lead (green above zero, "
      + "red below)"],
    ["⌥R · ⌥M · ⌥T (Alt+)", "the ROI chart over the period shown or dragged — ROI: return on investment, the gain "
      + "over every euro in it (default) · MWR: money-weighted (Modified Dietz), each euro for the time it was in · "
      + "TWR: time-weighted, buys and sales moving no line — who performed best"],
    ["⌥P (Alt+P)", "POSITIONS' period: 1D · 1W · 1M · 3M · 6M · YTD · 1Y · ALL — which % and € pair it shows (or its title's chips)"],
    ["F1 or ?", "this help"],
    ["Esc", "leave a form field · clear bar · close overlay · restore panel · back from a security · held: leave full screen"],
  ];
}

// chart lines hidden from a legend (render/chart.js), kept in this browser: {"SCREEN:panel": [names], bench: [names]}
const HIDDEN = "monitor.hidden";
function loadHidden() {
  try {
    const h = JSON.parse(localStorage.getItem(HIDDEN));
    return Object.fromEntries(Object.entries(h ?? {}).filter(([, v]) => Array.isArray(v)));
  } catch { return {}; }
}
const saveHidden = () => {
  try { localStorage.setItem(HIDDEN, JSON.stringify(S.hidden)); } catch { /* storage off: this visit only */ }
};

const cmd = $("#cmd");
const S = {
  reg: { screens: [], private: [] }, id: null, param: null, key: null, back: [], backNav: false, resetScroll: false, payload: null, live: null, conn: !api.isStatic,
  running: new Set(), tables: {}, ranges: {}, mode: {}, horizon: {}, hidden: loadHidden(), max: null, focus: null,
  open: null,                                       // {id, focus}: an aka word's screen and the panel it opens on
  ac: { items: [], i: 0, moved: false }, history: [], hi: -1, disposers: {}, noticeT: null,
  lookup: { q: "", items: [] }, lookupT: null, alerts: { active: 0, down: false }, alertErr: null,
  builds: {},                                       // screen builds in progress or failed (build.js)
  forms: {},                                        // form / paste panels' values, kept across refreshes
  ask: null,                                        // the open question: {fn, rows it names, route, at} (ask)
  typed: false,                                     // typed in the bar since the table cursor last moved (Del waits)
  buildTouched: new Set(),                          // per in-flight /api/jobs sync: screens SSE updated meanwhile
};

// ── data flow ────────────────────────────────────────────────────────────────
async function boot() {
  try { S.reg = await registry(); } catch (e) { notice(`REGISTRY FAILED: ${api.why(e)}`, true); return; }
  if (S.reg.settings_error) notice(S.reg.settings_error, true);
  renderFkeys();
  new ResizeObserver(() => fitStatus()).observe($("#status"));      // window resized, a notice came or went
  api.subscribe(onEvent);
  syncAlerts();
  syncBuilds();
  bindKeys(keyHandlers);
  listen({ back: () => cmd.focus(), full: toggleFullscreen, shown: () => cmd.focus() });   // CASH in full screen
  cmd.addEventListener("input", () => { S.ac.moved = false; S.typed = true; updateAc(); });
  document.addEventListener("pointerdown", (e) => {                  // a press elsewhere: no answer — a press,
    if (S.ask && !e.target.closest("#overlay")) cancelAsk();          // so the click that opened it never closes it
  }, true);
  document.addEventListener("click", (e) => {
    const head = e.target.closest("#grid .panel > .h");
    if (head) { S.focus = head.parentElement.dataset.id; decorate(); }   // a panel's title bar focuses it
    if (!e.target.closest("#overlay, #ac, a, input, textarea, select, button, label, form, .paste, .banner")
        && !String(getSelection())) cmd.focus();
  });
  addEventListener("hashchange", route);
  const every = (S.reg.quote_interval_s ?? 60) * 1000;
  setInterval(() => { if (!document.hidden) poke(); }, every);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poke(); });
  setInterval(tickClock, 1000);
  cmd.focus();
  route();
}

// The registry as the app uses it: in the static snapshot, private screens are only named (cmd.splitRegistry).
const registry = async () => splitRegistry(await api.registry(), api.isStatic);
const here = () => (S.param ? `${S.id} ${S.param}` : S.id);       // a route as the user writes it: SEC SAP.DE

function route() {
  if (S.ask) cancelAsk();                          // a question belongs to the screen it was asked on
  const viaBack = S.backNav;                       // this hash change is an Esc-back: don't push
  S.backNav = false;
  let r = routeOf(location.hash);
  let open = S.open?.id === r.id ? S.open.focus : null;
  S.open = null;
  const home = akaOf(r.id, S.reg);                 // an aka word in the hash (a bookmark): its screen on its panel
  if (home) {
    open = home.aka[r.id];
    r = { id: home.id, param: null };
    history.replaceState(null, "", hashOf(r));
  }
  if (open) delete S.tables[open];                 // the panel an aka word opens on: as a fresh open (view, sort, cursor)
  const scr = S.reg.screens.find((s) => s.id === r.id);
  if (scr && !scr.param) r.param = null;
  const priv = !scr && S.reg.private.some((p) => p.id === r.id);       // a private screen in the snapshot
  const bad = priv ? localOnlyMsg(r.id) : !scr ? `UNKNOWN SCREEN ${r.id}` : scr.status !== "live" ? `${r.id} — SOON`
    : scr.param && !r.param ? `${r.id}: ${scr.param_name ?? "TICKER"} REQUIRED` : null;   // which params: the server decides
  if (bad) {
    notice(bad, !priv && scr?.status !== "soon");
    if (S.key) history.replaceState(null, "", hashOf({ id: S.id, param: S.param }));
    else location.replace("#/PORT");
    return;
  }
  const key = keyOf(r);
  if (key === S.key) {
    if (open) {
      S.focus = open;
      if (String(S.max) !== String(S.payload?.panels.find((q) => q.id === open)?.n)) S.max = null;   // another: down
      S.resetScroll = true;                        // render scrolls to it
      if (S.payload) show(S.payload); else decorate();                // show: its views again
    }
    return;
  }
  if (S.key && !viaBack) S.back = pushBack(S.back, hashOf({ id: S.id, param: S.param }));
  Object.assign(S, { id: r.id, param: r.param, key, payload: null, live: null, max: null, focus: open, resetScroll: true });
  api.useBook(r.id === "BOOK" ? r.param : null);   // BOOK <NAME>: every trade call names that book
  S.running.clear();
  load();
}

async function load() {
  const key = S.key;
  const entry = api.isStatic ? S.reg?.screens?.find((s) => s.id === S.id) : null;
  if (entry?.cold) { renderCold(entry.cold); renderStatus(); return; }   // published without data: say why
  try {
    const res = await api.screen(S.id, S.param);
    if (key !== S.key) return;
    S.live = res.live ?? null;
    S.running = new Set(S.live?.running ?? []);
    if (res.cold) { renderCold(res.reason); renderStatus(); return; }
    show(res);
  } catch (e) {
    if (key !== S.key) return;
    if (e.status === 404 && S.param) { notice(api.why(e), true); leave(); return; }
    notice(`LOAD ${here()} FAILED: ${api.why(e)}`, true);
  }
}

// Back to where the user came from after a route the server refused (no back-stack entry for it).
function leave() {
  const { to, stack } = popBack(S.back, hashOf({ id: S.id, param: S.param }));
  Object.assign(S, { back: stack, key: null, backNav: changesHash(location.hash, to) });
  location.replace(to);
}

// Build badges from the server's job list (build.js): on boot and whenever the event stream reconnects.
async function syncBuilds() {
  if (api.isStatic) return;
  const touched = new Set();                         // screens SSE updated while the request is in flight
  S.buildTouched.add(touched);
  try {
    const snap = buildsFromJobs((await api.jobs()).jobs);
    S.builds = mergeBuilds(S.builds, snap, touched);
    renderStatus();
  } catch { /* the next job event updates them */ } finally { S.buildTouched.delete(touched); }
}

async function syncAlerts() {
  if (api.isStatic) return;
  try { S.alerts = summary(await api.alerts()); renderStatus(); } catch { /* the badge waits for the next event */ }
}

async function poke() {
  if (!S.id || api.isStatic) return;
  try {
    const r = await api.ensure(S.id, S.param);
    if (api.reloadIfOutdated(r?.web)) return;
    if (r) { S.live = r.live; r.jobs.forEach((j) => S.running.add(j.tier)); renderStatus(); }
  } catch { /* the event stream reports OFFLINE */ }
}

function show(payload) {
  const prev = S.payload?.screen === payload.screen ? S.payload : null;
  // a panel with views (render/index.js viewOf) becomes the view its chips chose: every path below sees a plain panel
  payload.panels = (payload.panels ?? []).map((p) => (p.views ? viewOf(p, ui(p.id).pickOf(p)) : p));
  S.payload = payload;
  for (const p of payload.panels ?? []) {            // a preview checked against the old trades: check it again
    const st = S.forms[formKey(p.id)];
    if (p.type === "paste" && st?.preview) st.stale = true;
  }
  if (S.ask && onTrades(payload.screen) && !stands(S.ask, { route: S.key, rows: tradeIds() })) {
    cancelAsk("THE TRADES CHANGED — NOTHING DONE, ASK AGAIN");      // a row it names was edited or deleted meanwhile
  }
  render();
  flash(changed(prev, payload));
  renderStatus();
}

function onEvent(type, ev) {
  if (type === "conn") {
    const was = S.conn;
    S.conn = ev.ok;
    if (ev.ok && !was && S.id) load();             // server came back (code reload): re-sync
    if (ev.ok && !was) { syncAlerts(); syncBuilds(); poke(); }    // poke: an iPad's page learns if its code is old
    renderStatus();
    return;
  }
  if (type === "alerts") {                          // the alert loop or an edit changed the active set
    S.alerts = { active: ev.active ?? 0, down: !!ev.down };
    const msg = noticeText(ev.new);
    if (msg) notice(msg, ev.new.some((e) => e.down));
    renderStatus();
    return;
  }
  if (type === "job" && ev.screen === "ALRT" && ev.tier === "watch") {
    if (ev.state === "failed") S.alertErr = ev.error ?? "failed";
    if (ev.state === "done") S.alertErr = null;
    renderStatus();                                 // no return: the generic job handler below also sees it
  }
  if (type === "job" && ev.tier === "heavy") {      // a build: status bar <ID> BUILD 2/7 STAGE | ERR <ID> · …
    S.builds = trackBuild(S.builds, ev);
    if (ev.force) S.buildTouched.forEach((t) => t.add(ev.screen));   // newer than any snapshot in flight
    renderStatus();                                 // no return: the generic job handler below also sees it
  }
  if (type === "screen" && (ev.key ?? ev.id) === S.key) { load(); return; }
  if (type === "job" && ev.screen === S.key) {
    if (ev.state === "queued" || ev.state === "running") S.running.add(ev.tier);
    else S.running.delete(ev.tier);
    if (ev.state === "failed") S.live = { ...(S.live ?? {}), error: { tier: ev.tier, error: ev.error, at: ev.finished } };
    if (ev.state === "done" && S.live?.error?.tier === ev.tier) S.live = { ...S.live, error: null };
    renderStatus();
  }
}

// ── rendering ────────────────────────────────────────────────────────────────
// One period on a screen: a period chosen on one chooser (POSITIONS' chips, a chart's ranges) moves every other one
// that offers it — they share one list (screens.common.RANGES). A dragged period (an object) stays its chart's own.
function linkPeriod(from, name) {
  if (typeof name !== "string") return;
  for (const q of S.payload?.panels ?? []) {
    if (q.id === from) continue;
    if (q.ranges?.includes(name) && S.ranges[q.id] !== name) ui(q.id).setRange(q.id, name);
    else if (q.picks?.includes(name) && ui(q.id).pickOf(q) !== name) ui(q.id).setPick(q.id, name);
  }
}

// A new sort shows the top of the new order (page 1): the cursor goes to its first row, and what follows the cursor
// (a WHY panel, a chart) moves with it.
function resorted(id) {
  S.tables[id].top = true;
  rerender(id);
  followers(id);
}

function ui(pid) {
  return {
    tableState: (p) => (S.tables[p.id] ??= { sort: p.sort ?? [p.key, "asc"], cursor: null, showClosed: false }),
    sortBy(id, col) {
      const t = S.tables[id];
      t.sort = t.sort[0] === col ? [col, t.sort[1] === "desc" ? "asc" : "desc"] : [col, "desc"];
      resorted(id);
    },
    setCursor(id, key) {
      Object.assign(S, { focus: id, typed: false });              // Del may delete again: the cursor just moved
      S.tables[id].cursor = key; S.tables[id].reveal = true; rerender(id); followers(id);
    },
    toggleClosed(id) { const t = S.tables[id]; t.showClosed = !t.showClosed; rerender(id); },
    redraw: (id) => rerender(id),                                     // a table's own state changed (its find field)
    followKey: (p) => (p.follows ? S.tables[p.follows]?.cursor ?? null : null),
    // a pick the panel no longer offers (PORT's book lost PRICE) gives way to its default
    pickOf: (p) => (p.picks?.includes(S.tables[p.id]?.pick) ? S.tables[p.id].pick : p.pick),
    setPick(id, k) {
      const p = S.payload?.panels.find((q) => q.id === id), t = ui(id).tableState(p);
      if (p.cols) t.sort = [pickSort(p.cols, t.sort[0], t.pick ?? p.pick, k), t.sort[1]];   // a table's columns
      if (p.views) t.sort = viewSort(viewOf(p, k), t.sort);
      if (p.views) t.top = true;                      // another view opens on its first row, page 1 (as a new sort)
      t.pick = k;
      if (p.views) S.payload.panels[S.payload.panels.indexOf(p)] = viewOf(p, k);    // another view: a plain panel again
      rerender(id);
      followers(id);                                  // the new view may have moved its cursor
      linkPeriod(id, k);
    },
    chartRange: (id) => S.ranges[id],
    setRange(id, r) { S.ranges[id] = r; rerender(id); linkPeriod(id, r); },
    chartMode: (id) => S.mode[id],
    setMode(id, m) { S.mode[id] = m; rerender(id); },
    chartHorizon: (id) => S.horizon[id],
    setHorizon(id, h) { S.horizon[id] = h; rerender(id); },
    // the chart's hidden lines: its own (SCREEN:panel) and the benchmarks hidden anywhere ("bench": one set for every
    // chart); a benchmark kept here from before they were shared moves to the shared set
    hiddenLines(id, bench = []) {
      const k = `${S.id}:${id}`, own = S.hidden[k] ?? [], moved = own.filter((n) => bench.includes(n));
      if (moved.length) {
        S.hidden.bench = [...new Set([...(S.hidden.bench ?? []), ...moved])];
        S.hidden[k] = own.filter((n) => !bench.includes(n));
        saveHidden();
      }
      return new Set([...(S.hidden[k] ?? []), ...(S.hidden.bench ?? []).filter((n) => bench.includes(n))]);
    },
    toggleLine(id, name, bench = false) {
      const k = bench ? "bench" : `${S.id}:${id}`, h = S.hidden[k] ?? [];
      S.hidden[k] = h.includes(name) ? h.filter((n) => n !== name) : [...h, name];
      saveHidden();
      rerender(id);
    },
    onDispose: (fn) => (S.disposers[pid] ??= []).push(fn),
    // form / paste panels (TRADES)
    formState: (p) => (S.forms[formKey(p.id)] ??= blankForm(p)),
    today: () => todayIso(),
    rows: (p) => S.payload?.panels.find((q) => q.edit === p.id)?.rows ?? [],
    yourFile: () => (S.payload?.error ? `MY FILE'S ${S.payload.lines ?? 0} LINE${S.payload.lines === 1 ? "" : "S"}`
      : (n => `MY ${n} TRADE${n === 1 ? "" : "S"}`)(S.payload?.panels.find((q) => q.type === "table" && q.remove)?.rows?.length ?? 0)),
    lookup: (q) => api.lookup(q),
    why: api.why,
    run: (text) => run(text),
    saveForm,
    clearForm(p) { S.forms[formKey(p.id)] = blankForm(p); rerender(p.id); focusField(p.id, "ticker"); },
    previewText: (text, mode) => api.previewTrades(text, mode),
    importForm,
  };
}

// ── TRADES: forms, writes, questions ─────────────────────────────────────────
const formKey = (pid) => `${S.key}|${pid}`;
const blankForm = (p) => (p.type === "paste" ? { text: "", file: null, preview: null }
  : { values: { ticker: "", action: p.fields?.find((f) => f.kind === "choice")?.options?.[0] ?? "buy", shares: "", pps: "",
    total: "", date: "", fee: "", keep: null }, edit: null });

function focusField(pid, name = null) {
  const el = document.querySelector(`#grid .panel[data-id="${CSS.escape(pid)}"] ${name ? `[data-field="${CSS.escape(name)}"]` : "[data-field]"}`);
  if (el) { S.focus = pid; decorate(); el.focus(); }
}

const savedText = (res) => [`SAVED · ${res.text}`, ...(res.warnings ?? [])].join(" · ");

// TRADES, or a book's (BOOK <NAME>: the same screen on that book's file)
const onTrades = (id) => id === "TRADES" || id === "BOOK";

// A write to your trades, made on the version the user saw — `etag`: the one a question was asked on; else this
// screen's, or (from another screen) the file's now. A 409 (changed meanwhile) reloads TRADES; the user saves again.
async function tradeWrite(call, done, etag = null) {
  try {
    const tag = etag ?? (onTrades(S.id) && S.payload?.etag ? S.payload.etag : (await api.trades()).etag);
    const res = await call(tag);
    if (onTrades(S.id) && S.payload) S.payload.etag = res.etag;
    done(res);
    registry().then((r) => { S.reg = r; }).catch(() => {});        // SEC's ticker list follows the book
    return res;
  } catch (e) {
    notice(api.why(e), true);
    if (e.status === 409 && onTrades(S.id)) load();
    return null;
  }
}

const tradeIds = () => (S.payload?.panels.find((q) => q.type === "table" && q.remove)?.rows ?? []).map((r) => r.id);

async function saveForm(p) {
  const st = ui(p.id).formState(p);
  const r = tradeFrom(st.values, todayIso());
  if (r.error) { notice(r.error, true); return; }
  const edit = st.edit;
  const res = await tradeWrite((etag) => (edit ? api.editTrade(edit.id, etag, r.body) : api.addTrade(etag, r.body)),
    (out) => notice(savedText(out), !!out.warnings?.length));
  if (!res) return;
  S.forms[formKey(p.id)] = { ...blankForm(p), values: { ...blankForm(p).values, action: st.values.action } };
  rerender(p.id);
  focusField(p.id, "ticker");                       // the next trade
}

function editRow(p, key) {
  const row = p.rows.find((r) => String(r[p.key]) === String(key));
  const target = S.payload?.panels.find((q) => q.id === p.edit);
  if (!row || !target) return;
  S.forms[formKey(target.id)] = { values: editValues(row), edit: { id: row.id,
    label: `${fmtDate(row.date)} ${row.tkr} ${row.action} ${fmtQty(row.shares)}` } };
  rerender(target.id);
  focusField(target.id, "ticker");
  notice("EDITING · SAVE REPLACES IT · CANCEL EDIT KEEPS IT");
}

function removeRow(p, key) {
  const row = p.rows.find((r) => String(r[p.key]) === String(key));
  if (!row) return false;
  const etag = S.payload?.etag ?? null;
  ask("DELETE THIS TRADE?", `${rowLine(row)} — the file as it is now is kept in input/backups/ and UNDO brings it back.`,
    "DELETE", () => tradeWrite((tag) => api.delTrade(row.id, tag), (res) => notice(`DELETED · ${res.text} · UNDO BRINGS IT BACK`), etag),
    [row.id]);
  return true;
}

async function importForm(p, mode) {
  const st = ui(p.id).formState(p);
  const text = st.preview?.text;
  if (text === undefined || text !== st.text) {     // ADD sends exactly what was previewed: the box changed since
    st.stale = true;
    rerender(p.id);
    notice("THE BOX CHANGED SINCE ITS PREVIEW — PREVIEWED AGAIN: CHECK IT, THEN ADD");
    return;
  }
  const key = S.key;
  const go = (etag = null) => tradeWrite((tag) => api.importTrades(tag, text, mode), (res) => {
    Object.assign(st, { text: res.left ?? "", preview: null });
    if (!st.text) st.file = null;
    const n = (k, w) => `${k} ${w}${k === 1 ? "" : "S"}`;
    notice(`${mode === "replace" ? "REPLACED YOUR TRADES WITH" : "ADDED"} ${n(res.added, "TRADE")}`
      + (res.skipped ? ` · ${n(res.skipped, "LINE")} LEFT IN THE BOX TO FIX` : ""));
    rerender(p.id);
  }, etag);
  if (mode !== "replace") { go(); return; }
  try {
    const [pre, now] = await Promise.all([api.previewTrades(text, "replace"), api.trades()]);
    if (S.key !== key) return;                      // the screen changed while it asked the server: no question
    if (!pre.ok) { notice(pre.error ?? "NOTHING TO ADD — EVERY ROW HAS AN ERROR", true); return; }
    ask("REPLACE YOUR TRADES?", replaceText({ rows: tradeRows(now), error: now.error, lines: now.lines }, pre, st.file),
      "REPLACE", () => go(now.etag), now.rows.map((r) => r.id));
  } catch (e) { notice(api.why(e), true); }
}

// /api/trades rows as TRANSACTIONS rows (the shape the questions name)
const tradeRows = (now) => (now.rows ?? []).map((r) => ({ id: r.id, date: r.date, tkr: r.ticker,
  action: String(r.action).toUpperCase(), shares: r.shares, total: r.price }));

async function doTrade(values) {
  const r = tradeFrom(values, todayIso());
  if (r.error) { notice(r.error, true); return; }
  notice(describe(r.trade, r.fee));                 // what will be stored, then the save
  await tradeWrite((etag) => api.addTrade(etag, r.body), (res) => notice(savedText(res), !!res.warnings?.length));
}

async function startFresh() {
  const key = S.key;
  let now;
  try { now = await api.trades(); } catch (e) { notice(api.why(e), true); return; }
  if (S.key !== key) return;                        // the screen changed while it asked the server: no question
  if (!now.error && !now.rows.length) { notice("NOTHING TO CLEAR — input/portfolio.csv HOLDS NO TRADES"); return; }
  ask("START FRESH?", freshText({ rows: tradeRows(now), error: now.error, lines: now.lines }), "START FRESH",
    () => tradeWrite((tag) => api.resetTrades(tag), (res) => {
      notice(`STARTED FRESH · THE ${res.removed} ${now.error ? "LINES" : "TRADES"} ARE IN input/backups/ · UNDO BRINGS THEM BACK`);
      if (!onTrades(S.id)) run("TRADES");
    }, now.etag), now.rows.map((r) => r.id));
}

async function doUndo() {
  const key = S.key;
  let now;
  try { now = await api.trades(); } catch (e) { notice(api.why(e), true); return; }
  if (S.key !== key) return;                        // the screen changed while it asked the server: no question
  if (!now.undo) { notice("NOTHING TO UNDO"); return; }
  if (!now.undo.ready) {
    notice("THE FILE CHANGED SINCE THE LAST CHANGE HERE — UNDO WOULD LOSE THAT; THE FILE BEFORE IT IS IN input/backups/", true);
    return;
  }
  const redo = now.undo.what.startsWith("UNDO: ");
  ask(redo ? "REDO THE CHANGE UNDO TOOK BACK?" : "UNDO THE LAST CHANGE?", undoText(now.undo), redo ? "REDO" : "UNDO",
    () => tradeWrite((tag) => api.undoTrades(tag), (res) => notice(res.text), now.etag), []);
}

// A yes/no question in the overlay, focused: Enter on it (or its button) says yes; Esc, any other key, a click
// elsewhere, another screen, or a refresh that changes a row it names closes it unanswered.
function ask(title, text, yes, fn, rows = []) {
  openOverlay(title, `<p>${esc(text)}</p><div class="btns"><button type="button" class="btn" data-act="yes">${esc(yes)} ↵</button>`
    + `<button type="button" class="btn ghost" data-act="no">KEEP · Esc</button></div>`);
  const ov = $("#overlay");
  ov.classList.add("ask");
  S.ask = { fn, rows, route: S.key, at: performance.now() };
  $("#overlay [data-act=yes]").addEventListener("click", () => {
    if (S.ask && performance.now() - S.ask.at >= ASK_MS) keyHandlers.confirm();   // a double-click is no answer
  });
  $("#overlay [data-act=no]").addEventListener("click", () => cancelAsk());
  ov.focus();
}

function cancelAsk(why = "NOTHING CHANGED — THE QUESTION WAS CLOSED") {
  if (!S.ask) return;
  closeOverlay();
  notice(why);
}

function dispose(pid) { (S.disposers[pid] ?? []).splice(0).forEach((fn) => fn()); }

function render() {
  const p = S.payload;
  Object.keys(S.disposers).forEach(dispose);
  $("#title").innerHTML = `<b>${esc(p.screen)}</b>${esc(p.title)}`;
  $("#strip").innerHTML = `<b>${esc(p.screen)}</b><span>${esc(p.title)}</span><span class="dim">${esc(p.context?.text ?? "")}</span>`
    + (p.actions ?? []).map((a) => `<button type="button" class="btn" data-run="${esc(a.run)}" title="${esc(a.title ?? "")}">${esc(a.label)}</button>`).join("")
    + `<span class="dim hint">↑↓ row · Shift+←→ sort · Tab panel · Alt+n max · F1 help</span>`;
  $("#strip").querySelectorAll("[data-run]").forEach((el) => el.addEventListener("click", () => run(el.dataset.run)));
  const grid = $("#grid"), top = S.resetScroll ? 0 : grid.scrollTop;   // keep scroll on refresh, reset on screen change
  const reveal = S.resetScroll && S.focus;          // an aka word's panel (one column: maybe far down)
  S.resetScroll = false;
  const refocus = keepFocus();
  grid.replaceChildren(...p.panels.map((panel) => renderPanel(panel, ui(panel.id))));
  followsLater(p.panels).forEach(rerender);         // their table now has its cursor
  fitRows(grid);
  grid.scrollTop = top;
  if (reveal) grid.querySelector(`.panel[data-id="${CSS.escape(reveal)}"]`)?.scrollIntoView({ block: "nearest" });
  decorate();
  refocus();
}

// A refresh redraws the panels: the form field being typed in keeps focus, caret and scroll.
function keepFocus() {
  const a = document.activeElement, panel = a?.closest?.("#grid .panel");
  if (!panel || !a.dataset?.field) return () => {};
  const at = { pid: panel.dataset.id, field: a.dataset.field, s: a.selectionStart, e: a.selectionEnd, top: a.scrollTop };
  return () => {
    const el = document.querySelector(`#grid .panel[data-id="${CSS.escape(at.pid)}"] [data-field="${CSS.escape(at.field)}"]`);
    if (!el) return;
    el.focus({ preventScroll: true });
    try { if (at.s !== null && at.s !== undefined) el.setSelectionRange(at.s, at.e); } catch { /* a select has no caret */ }
    el.scrollTop = at.top;
  };
}

// Spare height goes to rows holding a chart or a frontier, or a panel flagged `grow` (MKT's movers: long lists showing
// what fits); KPI, table and heatmap rows keep their content height (no grey band below the last row, no stretched number
// strips — a heatmap's cells are fixed rows: grown, it only showed empty stripes, its row's tables too). A screen with
// no such row gives the spare height to its last row.
const GROWS = new Set(["chart", "scatter", "map"]);
function fitRows(grid) {
  grid.style.gridTemplateRows = "";
  const rows = new Map();
  for (const el of grid.querySelectorAll(":scope > .panel")) {
    const t = el.offsetTop;
    const grows = el.classList.contains("grow") || (GROWS.has(el.dataset.type) && !el.classList.contains("fit"));
    rows.set(t, (rows.get(t) ?? false) || grows);
  }
  const grow = [...rows.entries()].sort((a, b) => a[0] - b[0]).map(([, g]) => g);
  if (!grow.length) return;
  if (!grow.some(Boolean)) grow[grow.length - 1] = true;
  grid.style.gridTemplateRows = grow.map((g) => (g ? "minmax(min-content, 1fr)" : "min-content")).join(" ");
}

function rerender(id) {
  const panel = S.payload?.panels.find((q) => q.id === id);
  const old = $(`#grid .panel[data-id="${CSS.escape(id)}"]`);
  if (!panel || !old) return;
  dispose(id);
  const refocus = keepFocus();
  old.replaceWith(renderPanel(panel, ui(id)));
  decorate();
  refocus();
}

function followers(id) { for (const q of S.payload?.panels ?? []) if (q.follows === id) rerender(q.id); }

function decorate() {
  const root = document.documentElement.style;
  root.setProperty("--max-top", `${$("#cmdbar").offsetHeight}px`);
  root.setProperty("--max-bot", `${$("#fkeys").offsetHeight}px`);
  document.querySelectorAll("#grid .panel").forEach((el) => {
    el.classList.toggle("max", String(S.max) === el.dataset.n);
    el.classList.toggle("focus", S.focus === el.dataset.id);
  });
}

function renderCold(reason) {
  Object.keys(S.disposers).forEach(dispose);
  $("#title").innerHTML = `<b>${esc(S.id)}</b>${esc(S.param ?? "")}`;
  $("#strip").innerHTML = `<b>${esc(here())}</b><span class="dim">NO STORED DATA YET</span>`;
  $("#grid").style.gridTemplateRows = "";
  $("#grid").innerHTML = `<div class="cold">${esc(reason ?? "NO DATA YET · COMPUTING — the first run fetches prices and history; this view fills in by itself.")}</div>`;
}

function flash(keys) {
  for (const k of keys) {
    const el = document.querySelector(`[data-cell="${CSS.escape(k)}"]`);
    if (!el) continue;
    el.classList.remove("flash");
    void el.offsetWidth;                             // restart the animation
    el.classList.add("flash");
  }
}

// ── status bar & screen keys ─────────────────────────────────────────────────
function tickClock() {
  const el = $("#clock");
  if (el) el.textContent = fmtClock(new Date());
}

// What the status line drops first when the window is narrow (status.fitHidden): the clock, then the tier
// times, … — the alert badge and LIVE / OFFLINE stay.
const PRIO = { clock: 10, tier: 20, code: 30, meta: 50, build: 60, err: 80, alert: 90, live: 100 };

function renderStatus() {
  const meta = S.payload?.meta ?? {}, live = S.live ?? {}, out = [];
  const item = (p, attrs, text) => out.push(`<span data-p="${PRIO[p]}" ${attrs}>${text}</span>`);
  const b = badge(S.alerts.active, S.alerts.down);
  if (b) item("alert", `class="badge ${b.cls}" data-act="alerts" title="click: ALRT · ACK ALL clears"`, esc(b.text));
  if (S.alertErr && S.id !== "ALRT") item("err", `class="dn" title="${esc(S.alertErr)}"`, "ERR ALRT");
  for (const b of buildBadges(S.builds)) item("build", `class="${b.cls}"`, esc(b.text));
  if (S.reg.settings_error) item("err", `class="dn" title="${esc(S.reg.settings_error)}"`, "SETTINGS ERR");
  for (const [t, at] of Object.entries(meta.tiers ?? {})) {
    item("tier", `class="dim" title="${esc(t.toUpperCase())} tier computed"`, `${t[0].toUpperCase()} ${esc(fmtStamp(at))}`);
  }
  for (const m of metaBadges(meta)) item("meta", `class="${m.cls}" title="${esc(m.title ?? "")}"`, esc(m.text));
  if (live.code_changed) item("code", `class="am"`, "CODE CHANGED · RECOMPUTING");
  if (live.error) item("err", `class="dn err" data-act="err" title="${esc(live.error.error ?? "")}"`, `ERR ${esc(S.id ?? "")} ${esc((live.error.tier ?? "").toUpperCase())}`);
  if (api.isStatic) item("live", `class="dim"`, `STATIC SNAPSHOT ${esc(fmtStamp(meta.computed_at))}`);
  else if (!S.conn) item("live", `class="dn"`, "● OFFLINE");
  else if (S.running.size) item("live", `class="am pulse"`, `● UPDATING ${esc([...S.running].join("+").toUpperCase())}`);
  else item("live", `class="am"`, "● LIVE");
  item("clock", `id="clock"`, "");
  $("#status").innerHTML = out.join("");
  tickClock();
  fitStatus();
  $("#status [data-act=err]")?.addEventListener("click", showError);
  $("#status [data-act=alerts]")?.addEventListener("click", () => run("ALERTS"));
}

// The status line never pushes the page sideways: whole items it has no room for are hidden.
function fitStatus() {
  const el = $("#status"), items = [...el.children];
  for (const c of items) c.hidden = false;
  const gap = parseFloat(getComputedStyle(el).columnGap) || 0;
  const hide = fitHidden(items.map((c) => ({ p: Number(c.dataset.p ?? 0), w: c.getBoundingClientRect().width })), el.clientWidth, gap);
  items.forEach((c, i) => { c.hidden = hide.has(i); });
}

function renderFkeys() {
  const priv = S.reg.private.map((p) => ({ ...p, status: "private", title: `${p.title} · local terminal only` }));
  const keys = [...S.reg.screens, ...priv].filter((s) => s.fkey).sort((a, b) => a.fkey - b.fkey)
    .map((s) => `<span class="${s.status === "live" ? "" : "soon"}" data-run="${esc(s.id)}" title="${esc(s.title)}"><i>${esc(s.fkey)}</i>${esc(s.id)}</span>`);
  $("#fkeys").innerHTML = `<span data-run="HELP"><i>F1</i>HELP</span>${keys.join("")}<span class="hint">type to command · Esc back</span>`;
  $("#fkeys").querySelectorAll("[data-run]").forEach((el) => el.addEventListener("click", () => run(el.dataset.run)));
}

// ── command bar ──────────────────────────────────────────────────────────────
function tickers() {
  const pos = S.payload?.panels.find((p) => p.type === "table" && p.drives);
  return (pos?.rows ?? []).filter((r) => !r._closed).map((r) => ({ id: r[pos.key], name: r.name ?? "" }));
}

function candidates() {
  const names = Object.fromEntries(tickers().map((t) => [t.id, t.name]));
  const optLive = S.reg.screens.some((s) => s.id === "OPT" && s.status === "live");
  return [
    ...S.reg.screens.filter((s) => !s.param).map((s) => ({ label: s.id, desc: s.title + (s.status === "live" ? "" : " · soon"), run: s.id, dim: s.status !== "live" })),
    ...S.reg.private.filter((p) => p.fkey).map((p) => ({ label: p.id, desc: `${p.title} · local terminal only`, run: p.id, dim: true })),
    ...verbItems(ctx()),
    ...(api.isStatic ? [] : [
      ...S.reg.screens.filter((s) => s.build && s.status === "live").map((s) => ({ label: `BUILD ${s.id}`, desc: `rerun the ${s.title} build now (${s.build})`, run: `BUILD ${s.id}` })),
      ...(optLive ? (S.reg.targets ?? []).map((n) => ({ label: `TARGET ${n}`, desc: "optimizer target portfolio", run: `TARGET ${n}` })) : []),
    ]),
    ...(S.reg.params?.SEC ?? []).map((t) => ({ label: t, desc: `${names[t] ?? "security"} · SEC`, run: t })),
    ...paramItems(),
  ];
}

// Every other parametrized screen's known params (SEC's are the tickers above): "<ID> <PARAM>".
function paramItems() {
  return S.reg.screens.filter((s) => s.param && s.id !== "SEC" && s.status === "live")
    .flatMap((s) => (S.reg.params?.[s.id] ?? []).map((p) => ({ label: `${s.id} ${p}`, desc: String(s.title ?? s.id).toLowerCase(), run: `${s.id} ${p}` })));
}

// A palette row picked by Enter, click or tap: run it, or — an argument verb — put it in the bar.
function pick(item, text = item.run) {
  if (fillsBar(cmd.value, item, text)) { cmd.value = item.run; S.ac.moved = false; updateAc(); cmd.focus(); return; }
  run(text);
}

function updateAc() {
  const q = cmd.value.trim(), box = $("#ac");
  if (!q) { closeAc(); return; }
  const w = /^WATCH\s+(.+)$/i.exec(q);
  if (w && !api.isStatic) lookupSoon(w[1]);
  S.ac.items = w ? (fold(S.lookup.q) === fold(w[1]) ? watchItems(S.lookup.items) : [])
    : rank(q, candidates(), (c) => [c.label, c.desc]);
  // no command: a company's name, its lookup rows after the ranked ones (ALLIANZ → SEC ALV.DE)
  if (!w && !api.isStatic && parse(q, ctx()).lookup) {
    lookupSoon(q);
    const have = new Set(S.ac.items.map((c) => c.run));
    if (fold(S.lookup.q) === fold(q)) S.ac.items.push(...watchItems(S.lookup.items.filter((r) => !have.has(r.ticker)), "SEC"));
  }
  if (!S.ac.items.length) { closeAc(); return; }
  S.ac.i = Math.min(S.ac.i, S.ac.items.length - 1);
  box.innerHTML = S.ac.items.map((c, i) => `<div class="${i === S.ac.i ? "on" : ""} ${c.dim ? "dim" : ""}" data-i="${i}"><b>${esc(c.label)}</b><span>${esc(c.desc)}</span></div>`).join("")
    + `<div class="foot">↑↓ select · Tab complete · Enter go · Esc close</div>`;
  box.hidden = false;
  box.querySelectorAll("[data-i]").forEach((el) => el.addEventListener("mousedown", (e) => { e.preventDefault(); pick(S.ac.items[Number(el.dataset.i)]); }));
}

// Debounced /api/lookup for "WATCH <query>" or a name alone; the answer re-renders the list if still current.
function lookupSoon(q) {
  clearTimeout(S.lookupT);
  if (fold(q) === fold(S.lookup.q)) return;
  S.lookupT = setTimeout(async () => {
    try {
      const items = await api.lookup(q);
      S.lookup = { q, items };
      const bar = cmd.value.trim(), cur = /^WATCH\s+(.+)$/i.exec(bar);
      if (fold(cur ? cur[1] : bar) === fold(q)) updateAc();
    } catch { /* best effort: Enter still resolves the query itself */ }
  }, 200);
}

// WATCH alone: the cursor's row of a ticker table (UNIV's names, MKT's movers, RISK…) — never another key
function watchCursor() {
  const p = focusedTable(), k = p?.key === "tkr" && S.tables[p.id]?.cursor;
  if (k) doWatch(String(k)); else notice("WATCH <NAME|TICKER> — OR MOVE TO A TICKER ROW FIRST", true);
}

async function doWatch(query) {
  try {
    const rows = await api.lookup(query);
    const r = resolveWatch(query, rows);
    if (r.kind === "none") { notice(`NO MATCH: ${query}`, true); return; }
    if (r.kind === "several") {
      S.lookup = { q: query, items: rows };
      cmd.value = `WATCH ${query}`;
      updateAc();
      notice(`${rows.length} MATCHES — ↑↓ PICK · ENTER`);
      return;
    }
    await api.watch(r.ticker);
    notice(`WATCHING ${r.ticker} · ${r.name}`);
    S.reg = await registry();                        // SEC's ticker list now includes it
  } catch (e) { notice(api.why(e), true); }
}

function closeAc() { const box = $("#ac"); box.hidden = true; box.innerHTML = ""; S.ac = { items: [], i: 0, moved: false }; }

const ctx = () => ({ screens: S.reg.screens, private: S.reg.private, params: S.reg.params ?? {}, targets: S.reg.targets ?? [],
  cashflow: S.reg.cashflow_url ?? null, static: api.isStatic });

// Browser full screen (the Enter that runs the command is the user gesture the API requires). A keyboard lock keeps
// Esc the app's (Firefox: keyboardLock, Chrome: navigator.keyboard); holding Esc leaves full screen.
function toggleFullscreen() {
  if (document.fullscreenElement) { document.exitFullscreen?.(); return; }
  const go = document.documentElement.requestFullscreen?.({ keyboardLock: "browser" });
  if (!go) { notice("FULL SCREEN NOT SUPPORTED HERE", true); return; }
  go.then(() => navigator.keyboard?.lock?.(["Escape"]).catch(() => {}),
    (e) => notice(`FULL SCREEN BLOCKED: ${api.why(e)}`, true));
}

function run(text) {
  const raw = String(text).trim();
  const a = parse(raw, ctx());
  if (raw) S.history = [raw, ...S.history.filter((h) => h !== raw)].slice(0, 50);
  S.hi = -1;
  cmd.value = "";
  closeAc();
  const local = api.isStatic && staticNotice(a);   // the snapshot cannot run it: say so, in one phrasing
  if (local) { notice(local); return; }
  const fail = (e) => notice(api.why(e), true);
  switch (a.type) {
    case "screen":
      S.open = a.focus ? { id: a.id, focus: a.focus } : null;
      if (a.focus && location.hash === hashOf(a)) route();    // the same hash fires no hashchange
      else location.hash = hashOf(a);
      break;
    case "help": showHelp(a.screen, a.param); break;
    case "private": notice(localOnlyMsg(a.id)); break;
    case "fullscreen": if (framed) askFull(); else toggleFullscreen(); break;   // framed: the page around owns it
    case "goto": switchTo(a.url); break;
    case "refresh": {
      const id = a.screen ?? S.id, param = a.screen ? null : S.param, what = param ? `${id} ${param}` : id;
      api.refresh(id, a.tier, param).then((r) => {
        r.jobs.forEach((j) => S.running.add(j.tier));
        renderStatus();
        notice(r.jobs.length ? `REFRESH ${what} ${r.jobs.map((j) => j.tier.toUpperCase()).join("+")}` : `${what}: NOTHING TO REFRESH YET`);
      }).catch(fail);
      break;
    }
    case "build": {
      const id = a.screen ?? S.id, req = buildRequest(id, S.reg.screens);
      if (!req.ok) { notice(req.text, true); break; }
      api.build(id).then(() => notice(req.text)).catch(fail);
      break;
    }
    case "toggle-closed": {
      const t = S.payload?.panels.find((p) => p.rows?.some((r) => r._closed));
      if (t) ui(t.id).toggleClosed(t.id);
      break;
    }
    case "target":
      if (!a.name) { api.prefs().then((p) => notice(`TARGET ${p.target}`)).catch(fail); break; }
      api.setTarget(a.name).then((p) => notice(`TARGET ${p.target}`)).catch(fail);
      break;
    case "alert":
      api.addAlert(a.text).then((r) => notice(`ALERT ${r.id} · ${r.text}`)).catch(fail);
      break;
    case "unalert":
      api.delAlert(a.id).then(() => notice(`REMOVED ${a.id}`)).catch(fail);
      break;
    case "ack":
      api.ack(a.all ? { all: true } : { id: a.id }).then((r) => notice(`ACKED ${r.acked}`)).catch(fail);
      break;
    case "watch": if (a.query) doWatch(a.query); else watchCursor(); break;
    case "trade": doTrade(a.values); break;
    case "fresh": startFresh(); break;
    case "undo": doUndo(); break;
    case "unwatch":
      api.unwatch(a.ticker).then(async () => { notice(`UNWATCHED ${a.ticker}`); S.reg = await registry(); }).catch(fail);
      break;
    case "soon": notice(`${a.id} — SOON`); break;
    case "error": if (a.lookup && !api.isStatic) findName(raw, a.msg); else notice(a.msg, true); break;
  }
}

// A word that is no command, looked up as a company's name: the one match, the name exactly (resolveWatch), else the
// top row — the most traded, the one the list showed first (↓ picks another); none says what the bar did not know.
async function findName(query, msg) {
  try {
    const rows = await api.lookup(query), r = resolveWatch(query, rows);
    if (rows.length) { run(`SEC ${r.kind === "one" ? r.ticker : rows[0].ticker}`); return; }
  } catch { /* best effort: the bar's own answer below */ }
  notice(msg, true);
}

// ── keyboard ─────────────────────────────────────────────────────────────────
function focusedTable() {
  const tables = S.payload?.panels.filter((p) => p.type === "table") ?? [];
  return tables.find((p) => p.id === S.focus) ?? tables.find((p) => p.focus) ?? tables[0] ?? null;   // `focus`: the main table
}

const keyHandlers = {
  cmd,
  overlayOpen: () => !$("#overlay").hidden,
  acOpen: () => !$("#ac").hidden,
  acMove(d) { S.ac.i = (S.ac.i + d + S.ac.items.length) % S.ac.items.length; S.ac.moved = true; updateAc(); },
  acAccept() { const it = S.ac.items[S.ac.i]; if (it) { cmd.value = it.run; S.ac.moved = false; updateAc(); } },
  exec() {                                                // see cmd.enterText / cmd.fillsBar
    const it = S.ac.items[S.ac.i], text = enterText(cmd.value, ctx(), it, S.ac.moved);
    if (it) pick(it, text); else run(text);
  },
  history(d) {
    if (!S.history.length) return;
    S.hi = Math.max(-1, Math.min(S.history.length - 1, S.hi + d));
    cmd.value = S.hi < 0 ? "" : S.history[S.hi];
    updateAc();
  },
  escape() {
    if (!$("#overlay").hidden) { closeOverlay(); return; }
    if (cmd.value) { cmd.value = ""; closeAc(); return; }
    if (S.max) { S.max = null; decorate(); return; }
    else if (S.param) {                   // back from a security to wherever you came from
      const { to, stack } = popBack(S.back, hashOf({ id: S.id, param: S.param }));
      S.back = stack;
      if (!changesHash(location.hash, to)) return;
      S.backNav = true;
      location.hash = to;
    }
  },
  help: () => showHelp(),
  pick() {                                 // the focused table's period, else the first table that has periods
    const all = (S.payload?.panels ?? []).filter((p) => p.picks?.length);
    const p = all.find((q) => q.id === S.focus) ?? all[0];
    if (!p) { notice("NO PERIODS HERE"); return; }
    const u = ui(p.id);
    u.setPick(p.id, p.picks[(p.picks.indexOf(u.pickOf(p)) + 1) % p.picks.length]);
  },
  mode(m) {                                // every chart on the screen that offers the view
    const shown = (S.payload?.panels ?? []).map((p) => viewOf(p, ui(p.id).pickOf(p)));   // a panel's chosen view
    const ids = shown.filter((p) => p.type === "chart" && chartModes(p, p.series).includes(m)).map((p) => p.id);
    if (!ids.length) { notice(`NO CHART WITH ${m} HERE`); return; }
    for (const id of ids) { S.mode[id] = m; rerender(id); }
  },
  maximize(n) {
    S.max = S.max === n ? null : n;
    const id = S.max && document.querySelector(`#grid .panel[data-n="${n}"]`)?.dataset.id;
    if (id) S.focus = id;                  // arrows, sort and Enter act on the panel you can see
    decorate();
  },
  fkey(n) {
    const s = S.reg.screens.find((x) => x.fkey === n), priv = privateAt(n, S.reg.private);
    if (s) run(s.id);
    else if (priv) notice(localOnlyMsg(priv));        // 5 (ALRT) on the static site
  },
  cursor(d) {
    const p = focusedTable();
    if (!p) return;
    const keys = [...document.querySelectorAll(`#grid .panel[data-id="${CSS.escape(p.id)}"] tbody tr`)].map((tr) => tr.dataset.key);
    if (!keys.length) return;
    const t = ui(p.id).tableState(p);
    const i = keys.indexOf(String(t.cursor));
    if (p.fit && t.starts && Math.abs(d) === NAV_PAGE) {       // a paged table: PgDn / PgUp turn a page, same place on it
      const pg = pageAt(t.starts, i), to = pg + Math.sign(d);
      if (to < 0 || to >= t.starts.length) d = Math.sign(d) * keys.length;
      else { ui(p.id).setCursor(p.id, keys[Math.min(t.starts[to] + i - t.starts[pg], (t.starts[to + 1] ?? keys.length) - 1)]); return; }
    }
    ui(p.id).setCursor(p.id, keys[Math.max(0, Math.min(keys.length - 1, i + d))]);
  },
  focusPanel(d) {
    const ids = S.payload?.panels.map((p) => p.id) ?? [];
    if (!ids.length) return;
    S.focus = ids[(ids.indexOf(S.focus) + d + ids.length) % ids.length];
    decorate();
  },
  sort(d) {
    const p = focusedTable();
    if (!p) return;
    const t = ui(p.id).tableState(p);
    const hidden = new Set([...document.querySelectorAll(`#grid .panel[data-id="${CSS.escape(p.id)}"] th[data-col]`)]
      .filter((th) => getComputedStyle(th).display === "none").map((th) => th.dataset.col));
    t.sort = [nextSortCol(p.picks ? pickCols(p.cols, ui(p.id).pickOf(p)) : p.cols, t.sort[0], d, hidden), "desc"];
    resorted(p.id);
  },
  sortDir(dir) {
    const p = focusedTable();
    if (!p) return;
    const t = ui(p.id).tableState(p);
    t.sort = [t.sort[0], dir];
    resorted(p.id);
  },
  drill() {
    const fp = S.payload?.panels.find((q) => q.id === S.focus);
    if (fp?.type === "form" || fp?.type === "paste") { focusField(fp.id); return; }    // step into it
    if (fp?.type === "banner" && fp.run) { run(fp.run); return; }
    const p = focusedTable();
    const k = p && S.tables[p.id]?.cursor;
    if (!k) return;
    if (p.edit) { editRow(p, k); return; }                          // TRADES: Enter edits the trade
    if (p.enter) { run(p.enter.replace("{key}", k)); return; }      // e.g. PORTFOLIOS: Enter → TARGET <row>
    if (!p.drives) return;
    if (api.isStatic) { notice(localOnlyMsg("SEC")); return; }
    run(k);
  },
  remove() {                                     // Del: the FOCUSED TRANSACTIONS table only (asks)
    const p = removable(S.payload?.panels, S.focus);
    const k = p && S.tables[p.id]?.cursor;
    return !!(p && k && !api.isStatic && removeRow(p, k));
  },
  asking: () => !!S.ask,
  askAge: () => (S.ask ? performance.now() - S.ask.at : 0),
  typed: () => S.typed,
  onOverlay: () => !!document.activeElement?.closest?.("#overlay"),
  cancelAsk: () => cancelAsk(),
  confirm() {                                    // yes: keyAction allowed it (Enter on the question) or its button
    const fn = S.ask?.fn;
    if (!fn) return false;
    closeOverlay();
    fn();
    return true;
  },
  leaveField() {                                                     // Esc in a form field
    if (!$("#overlay").hidden) { closeOverlay(); return; }
    const pid = document.activeElement?.closest?.("#grid .panel")?.dataset.id;
    document.activeElement?.blur?.();
    if (pid) { S.focus = pid; decorate(); }
    cmd.focus();
  },
};

// ── overlays & notices ───────────────────────────────────────────────────────
function openOverlay(title, html) {
  const ov = $("#overlay");
  ov.innerHTML = `<div class="h"><span>${esc(title)}</span><span class="ctx">Esc close</span></div><div class="ov-body">${html}</div>`;
  ov.classList.remove("ask");                       // whatever was asked before is no longer on screen
  S.ask = null;
  ov.hidden = false;
}

function closeOverlay() { const ov = $("#overlay"); ov.hidden = true; ov.classList.remove("ask"); S.ask = null; cmd.focus(); }

// HELP: this screen's definitions, then the commands and keys. HELP <SCREEN> [<PARAM>]: another
// screen's definitions, fetched without leaving this one.
async function showHelp(id = null, param = null) {
  if (!id || (id === S.id && (!param || param === S.param))) { openHelp(here() ?? "", S.payload?.help); return; }
  const scr = S.reg.screens.find((s) => s.id === id);
  if (scr?.param && !param) { openHelp(id, [], `HELP ${id} <${scr.param_name ?? "TICKER"}> — its definitions come with one`); return; }
  try {
    const p = await api.screen(id, param);
    openHelp(param ? `${id} ${param}` : id, p.help, p.cold ? `${id}: NO STORED DATA YET — no definitions to show` : null);
  } catch (e) { notice(api.why(e), true); }
}

function openHelp(title, help, note = null) {
  const defs = (help ?? []).map((h) => `<dt>${esc(h.h)}</dt><dd>${esc(h.body)}</dd>`).join("");
  const cmds = helpRows(ctx()).map((r) => {
    const off = api.isStatic && r.local;
    return `<tr${off ? ' class="dim"' : ""}><td class="am">${esc(r.cmd)}</td><td>${esc(r.desc)}${off ? " · local terminal only" : ""}</td></tr>`;
  }).join("");
  const keys = keyRows().map(([k, d]) => `<tr><td class="am">${esc(k)}</td><td>${esc(d)}</td></tr>`).join("");
  openOverlay(`HELP ${title}`, `${note ? `<p class="dim">${esc(note)}</p>` : ""}${defs ? `<dl>${defs}</dl>` : ""}`
    + `<h4 class="am">COMMANDS</h4><table>${cmds}</table><h4 class="am">KEYS</h4><table>${keys}</table>`);
}

async function showError() {
  let trace = S.live?.error?.trace ?? "";
  if (!trace && !api.isStatic) {
    try {
      const { jobs } = await api.jobs();
      trace = jobs.find((j) => j.screen === S.key && j.state === "failed")?.trace ?? "";
    } catch { /* show the summary only */ }
  }
  openOverlay(`ERROR ${here()} ${(S.live?.error?.tier ?? "").toUpperCase()}`, `<p class="dn">${esc(S.live?.error?.error ?? "")}</p><pre>${esc(trace)}</pre>`);
}

function notice(msg, err = false) {
  const el = $("#notice");
  el.textContent = msg;
  el.className = err ? "err" : "";
  clearTimeout(S.noticeT);
  S.noticeT = setTimeout(() => { el.textContent = ""; }, 5000);
}

boot();
