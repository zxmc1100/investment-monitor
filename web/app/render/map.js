// The GEO map: vendored MapLibre GL (BSD-3) on our own data — Natural Earth countries (app/geo/world.json), the areas
// held against a claim, UCDP event cells, chokepoints, conflict links — painted by the panel's chosen view.
// One map per panel id, kept across re-renders: its container moves into each new body, so a cursor move or a
// refresh repaints and flies instead of rebuilding. Clicking a country moves the followed table's cursor there;
// the cursor flies the map. Paint rules are pure (viewPaint) and tested by node.
import { esc } from "../dom.js";

const GLYPHS = "app/vendor/maplibre/glyphs/{fontstack}/{range}.pbf";
const FONT = ["Open Sans Semibold"];
const MAPS = new Map();                      // panel id → { el, map, card, ready, p, sel, pick }
let ML = null, WORLD = null;

// political colours for CONTROL, by Natural Earth's map-colour index (neighbours differ): muted, dark-mode
const MC = ["#3a3f47", "#5b4a6b", "#4a6b5b", "#6b5b4a", "#4a5b6b", "#6b4a55", "#556b4a", "#4a6b6b", "#6b674a", "#5a4a6b"];
const CAMP = { WESTERN: "#2f6fb3", EASTERN: "#b3402f", BOTH: "#8a55b3", NONE: "#3a3f47" };
const NODATA = "#23272e";

// value → colour on a dark → hot ramp; t in [0, 1]
function ramp(t, hue) {
  const k = Math.max(0, Math.min(1, t));
  const H = { red: [255, 61, 61], amber: [255, 176, 0], green: [0, 230, 118], violet: [190, 120, 255], cyan: [0, 200, 255], blue: [90, 150, 255], pink: [255, 90, 170] }[hue];
  const base = [35, 39, 46];
  return `rgb(${base.map((b, i) => Math.round(b + (H[i] - b) * (0.15 + 0.85 * k))).join(",")})`;
}

// { iso: colour } for a view, and its legend [[label, colour]]. Pure. TRADE reads `trade` (the served shares,
// {iso: {y, x: {partner: %}, m: {…}}}) and `cur`: each country by the share of its imports from `cur`.
export function viewPaint(view, nodes, trade = null, cur = null) {
  const out = {}, N = Object.entries(nodes ?? {});
  if (view === "TRADE") {
    const vals = Object.entries(trade ?? {}).map(([iso, t]) => [iso, t.m?.[cur]]).filter(([iso, v]) => v > 0 && iso !== cur);
    const hi = Math.max(1e-9, ...vals.map(([, v]) => v));
    for (const [iso] of N) out[iso] = NODATA;
    for (const [iso, v] of vals) out[iso] = ramp(v / hi, "blue");
    return { fill: out, legend: [[`LITTLE FROM ${cur ?? "—"}`, ramp(0.05, "blue")], [`${hi.toFixed(1)} % OF ITS IMPORTS`, ramp(1, "blue")], ["NOT REPORTED / NONE", NODATA]] };
  }
  if (view === "TRADE WAR") {        // `trade` here = the served pairs {by: {imposer: {exporter: n}}, eu: [members]}
    const by = trade?.by ?? {}, eu = new Set(trade?.eu ?? []), on = (imp) => (by[imp]?.[cur] ?? 0) + (eu.has(cur) ? by[imp]?.EU ?? 0 : 0);
    const vals = N.map(([iso]) => [iso, iso === cur || (eu.has(iso) && eu.has(cur)) ? 0 : on(eu.has(iso) ? "EU" : iso)]).filter(([, v]) => v > 0);
    const hi = Math.max(1, ...vals.map(([, v]) => v));
    for (const [iso] of N) out[iso] = NODATA;
    for (const [iso, v] of vals) out[iso] = ramp(v / hi, "red");
    return { fill: out, legend: [[`1 MEASURE ON ${cur ?? "—"}`, ramp(1 / hi, "red")], [`${hi} SINCE 1995`, ramp(1, "red")], ["NONE", NODATA]] };
  }
  if (view === "BLOCS") {
    for (const [iso, n] of N) out[iso] = CAMP[n.align] ?? CAMP.NONE;
    return { fill: out, legend: Object.entries(CAMP).map(([k, c]) => [k, c]) };
  }
  const metric = { WAR: "deaths", TENSION: "gpr", SANCTIONS: "regimes", TARIFFS: "tar", EXPOSURE: "held", MINERALS: "min" }[view];
  if (!metric) return { fill: null, legend: [] };    // CONTROL / SHIPPING: political colours
  const hue = { WAR: "red", TENSION: "amber", SANCTIONS: "violet", TARIFFS: "pink", EXPOSURE: "green", MINERALS: "cyan" }[view];
  // MINERALS: the country's largest share of world output of any one mineral
  // SANCTIONS: EU regimes + US OFAC programs placed on the country
  const val = (n) => (metric === "regimes" ? ((n.regimes?.length ?? 0) + (n.us?.length ?? 0) || null) : metric === "min" ? (n.min?.length ? Math.max(...n.min.map((m) => m[1])) : null) : metric === "tar" ? (n.tar?.[0] ?? null) : n[metric]);
  const vals = N.map(([, n]) => val(n)).filter((v) => typeof v === "number" && v > 0);
  const hi = Math.max(1e-9, ...vals);
  // deaths span five orders of magnitude: log scale; the others are linear (percentile, counts, %)
  const t = (v) => (metric === "deaths" ? Math.log10(1 + v) / Math.log10(1 + hi) : metric === "gpr" || metric === "min" ? v / 100 : v / hi);
  for (const [iso, n] of N) {
    const v = val(n);
    out[iso] = typeof v === "number" && v > 0 ? ramp(t(v), hue) : NODATA;
  }
  const label = { WAR: ["FEW DEATHS", "MOST"], TENSION: ["LOW IN OWN HISTORY", "HIGHEST"], SANCTIONS: ["1 REGIME / PROGRAM", `${hi}`], TARIFFS: ["1 US TARIFF HEADING", `${hi} HEADINGS`], EXPOSURE: ["SMALL", `${hi.toFixed(1)} %`], MINERALS: ["SMALL SHARE", "100 % OF A MINERAL"] }[view];
  return { fill: out, legend: [[label[0], ramp(0.05, hue)], [label[1], ramp(1, hue)], ["NO DATA", NODATA]] };
}

function matchExpr(fill, fallback) {
  const e = ["match", ["get", "iso"]];
  for (const [iso, c] of Object.entries(fill)) e.push(iso, c);
  e.push(fallback);
  return e.length > 3 ? e : fallback;
}

function controlColour() {
  return ["match", ["get", "mc"], ...MC.flatMap((c, i) => [i, c]).slice(2), MC[0]];
}

// stripes / dots / hatch as tiny canvases (MapLibre fill-pattern images)
function pattern(kind) {
  const s = 8, c = document.createElement("canvas");
  c.width = c.height = s;
  const g = c.getContext("2d");
  g.strokeStyle = g.fillStyle = "rgba(255,255,255,0.55)";
  g.lineWidth = 1.4;
  if (kind === "dots") { g.beginPath(); g.arc(4, 4, 1.3, 0, Math.PI * 2); g.fill(); }
  else {
    g.beginPath(); g.moveTo(0, s); g.lineTo(s, 0); g.moveTo(-2, 2); g.lineTo(2, -2); g.moveTo(s - 2, s + 2); g.lineTo(s + 2, s - 2);
    if (kind === "hatch") { g.moveTo(0, 0); g.lineTo(s, s); }
    g.stroke();
  }
  return g.getImageData(0, 0, s, s);
}

const pts = (rows, props) => ({ type: "FeatureCollection", features: rows.map((r, i) => ({ type: "Feature", id: i, properties: props(r), geometry: { type: "Point", coordinates: [r[0] ?? r.lon, r[1] ?? r.lat] } })) });

function sourcesOf(p) {
  const nodes = p.nodes ?? {};
  const labels = pts(Object.entries(nodes).map(([iso, n]) => [n.lon, n.lat, iso, n.name]), (r) => ({ iso: r[2], name: r[3] }));
  const chokes = pts((p.chokepoints ?? []).map((c) => [c.lon, c.lat, c]), (r) => ({ ...r[2], chg: r[2].chg ?? 0 }));
  const edges = { type: "FeatureCollection", features: (p.edges ?? []).flatMap(([a, b, kind]) => (nodes[a] && nodes[b]
    ? [{ type: "Feature", properties: { kind, a, b }, geometry: { type: "LineString", coordinates: [[nodes[a].lon, nodes[a].lat], [nodes[b].lon, nodes[b].lat]] } }] : [])) };
  return { labels, chokes, edges };      // areas, cells and trade come from p.*_url (too big for the payload)
}

function style(world, src) {
  const geo = (data) => ({ type: "geojson", data });
  return {
    version: 8, glyphs: GLYPHS,
    sources: { world: geo(world), areas: geo({ type: "FeatureCollection", features: [] }), cells: geo({ type: "FeatureCollection", features: [] }), chokes: geo(src.chokes), edges: geo(src.edges), labels: geo(src.labels) },
    layers: [
      { id: "bg", type: "background", paint: { "background-color": "#06080b" } },
      { id: "land", type: "fill", source: "world", paint: { "fill-color": controlColour(), "fill-opacity": 0.92, "fill-color-transition": { duration: 400 } } },
      { id: "land-hover", type: "fill", source: "world", paint: { "fill-color": "#ffffff", "fill-opacity": ["case", ["boolean", ["feature-state", "hover"], false], 0.12, 0] } },
      { id: "borders", type: "line", source: "world", paint: { "line-color": "#06080b", "line-width": 0.7 } },
      { id: "areas-fill", type: "fill", source: "areas", paint: { "fill-color": ["coalesce", ["get", "color"], "#c0392b"], "fill-opacity": 0.55 } },
      { id: "areas-line", type: "line", source: "areas", paint: { "line-color": "#ffd2c8", "line-width": 0.8, "line-dasharray": [2, 1.5], "line-opacity": 0.8 } },
      { id: "edges", type: "line", source: "edges", filter: ["==", ["get", "a"], ""], layout: { visibility: "none" }, paint: {
        "line-color": ["match", ["get", "kind"], "war", "#ff3d3d", "#ffb000"], "line-width": 1.2, "line-opacity": 0.7,
        "line-dasharray": ["match", ["get", "kind"], "war", ["literal", [1, 0]], ["literal", [2, 2]]] } },
      { id: "cells-glow", type: "circle", source: "cells", layout: { visibility: "none" }, paint: {
        "circle-color": "#ff3d3d", "circle-blur": 1, "circle-opacity": 0.35,
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 1, ["*", 2, ["log10", ["+", 1, ["get", "deaths"]]]], 6, ["*", 7, ["log10", ["+", 1, ["get", "deaths"]]]]] } },
      { id: "cells", type: "circle", source: "cells", layout: { visibility: "none" }, paint: {
        "circle-color": "#ff6b5b", "circle-opacity": 0.85, "circle-stroke-color": "#06080b", "circle-stroke-width": 0.5,
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 1, ["max", 1, ["*", 0.9, ["log10", ["+", 1, ["get", "deaths"]]]]], 6, ["max", 2, ["*", 3.5, ["log10", ["+", 1, ["get", "deaths"]]]]]] } },
      { id: "chokes", type: "circle", source: "chokes", layout: { visibility: "none" }, paint: {
        "circle-color": ["case", [">=", ["get", "chg"], 0], "#00e676", "#ff3d3d"], "circle-opacity": 0.9,
        "circle-stroke-color": "#06080b", "circle-stroke-width": 1,
        "circle-radius": ["interpolate", ["linear"], ["coalesce", ["get", "day7"], 0], 0, 3, 200, 14] } },
      { id: "chokes-label", type: "symbol", source: "chokes", layout: { visibility: "none", "text-field": ["get", "name"], "text-font": FONT, "text-size": 10, "text-offset": [0, 1.2], "text-anchor": "top" },
        paint: { "text-color": "#e6e6e6", "text-halo-color": "#06080b", "text-halo-width": 1.2 } },
      { id: "selected", type: "line", source: "world", filter: ["==", ["get", "iso"], ""], paint: { "line-color": "#ffb000", "line-width": 2.2, "line-blur": 0.6 } },
      { id: "labels", type: "symbol", source: "labels", layout: { "text-field": ["get", "name"], "text-font": FONT, "text-size": ["interpolate", ["linear"], ["zoom"], 1, 9, 5, 13], "text-max-width": 7 },
        paint: { "text-color": "#cfd3da", "text-halo-color": "#06080b", "text-halo-width": 1.2, "text-opacity": ["interpolate", ["linear"], ["zoom"], 1.5, 0, 2.2, 0.9] } },
    ],
  };
}

function cardHtml(iso, n, year, minNames) {
  if (!n) return "";
  const row = (k, v) => (v === null || v === undefined || v === "" ? "" : `<div><span>${esc(k)}</span><b>${esc(v)}</b></div>`);
  return `<h4>${esc(n.name)} <i>${esc(iso)}</i></h4>`
    + row("CAMP", n.align) + row("BLOCS", n.blocs?.join(" ") || "—")
    + row("GPR %ILE", n.gpr ?? null) + row("DEATHS YTD", n.deaths?.toLocaleString("en-US") ?? null)
    + row("LAST 90D", n.d90?.toLocaleString("en-US") ?? null) + row(`ARMED CONFLICT ${year ?? ""}`.trim(), n.war ? (n.war === 2 ? "WAR (1000+/YR)" : "MINOR (25-999/YR)") : null)
    + row("EU REGIMES", n.regimes?.length || null) + row("US PROGRAMS", n.us?.length || null)
    + row("TRADE DEFENCE ON IT", n.tw?.[0] ? `${n.tw[0]} SINCE 1995 · ${(n.twho ?? []).map(([q, k]) => `${esc(q)} ${k}`).join(" · ")}` : null)
    + row("ITS OWN (WTO)", n.tw?.[1] || null) + row("RETALIATES VS US", n.ret ? `${n.ret[0]} OF ${n.ret[1]} IN FORCE (ITA)` : null)
    + row("US TARIFF LINES", n.tar ? [n.tar[0], n.tar[1] != null ? `+${n.tar[1]}–${n.tar[2]} %` : "", n.tar[3] != null ? `FLAT ${n.tar[3]}–${n.tar[4]} %` : ""].filter(Boolean).join(" · ") : null) + row("HELD", n.held != null ? `${n.held.toFixed(1)} %` : null)
    + row("UNIVERSE", n.univ ?? null)
    + (n.tx?.length ? `<p>EXPORTS ${n.ty ?? ""} → ${n.tx.map(([q, s]) => `${esc(q)} <b>${s.toFixed(1)} %</b>`).join(" · ")}<br>IMPORTS ← ${(n.tm ?? []).map(([q, s]) => `${esc(q)} <b>${s.toFixed(1)} %</b>`).join(" · ")}</p>` : "")
    + (n.min?.length ? `<p>${n.min.slice(0, 6).map(([i, s, r]) => `${esc(minNames?.[i] ?? "?")} <b>${s.toFixed(1)} %</b> #${r}`).join("<br>")}${n.min.length > 6 ? `<br>+${n.min.length - 6} MORE` : ""}</p>` : "")
    + (n.regimes?.length ? `<p>${n.regimes.map((r) => esc(r)).join("<br>")}</p>` : "")
    + (n.us?.length ? `<p>${n.us.map(([t, k]) => `US ${esc(t)} <b>${k.toLocaleString("en-US")}</b>`).join("<br>")}</p>` : "")
    + `<small>UCDP · CALDARA-IACOVIELLO · EU SANCTIONS MAP · US OFAC · USITC · ITA · WTO · UN COMTRADE · WORLD MINING DATA · BLOCS: OWN LISTS</small>`;
}

function legendHtml(view, legend) {
  const extra = { CONTROL: [["HELD vs CLAIM", "stripes"], ["SELF-RULED", "dots"], ["CONTESTED", "hatch"]], WAR: [["DEATHS (CIRCLES, 1° CELLS)", "#ff6b5b"], ["AT WAR WITH (CURSOR)", "#ff3d3d"], ["BACKER", "#ffb000"]], SHIPPING: [["MORE THAN A YEAR AGO", "#00e676"], ["FEWER", "#ff3d3d"]] }[view] ?? [];
  return [...legend, ...extra].map(([k, c]) => `<span><i class="${c.startsWith("#") || c.startsWith("rgb") ? "" : `pat ${c}`}" style="${c.startsWith("#") || c.startsWith("rgb") ? `background:${c}` : ""}"></i>${esc(k)}</span>`).join("");
}

function paint(m, p, view, iso) {
  const map = m.map;
  const { fill, legend } = viewPaint(view, p.nodes, view === "TRADE WAR" ? m.defence : m.trade, iso);
  map.setPaintProperty("land", "fill-color", fill ? matchExpr(fill, NODATA) : controlColour());
  const show = (id, on) => map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
  for (const id of ["areas-fill", "areas-pattern", "areas-line"]) show(id, view === "CONTROL" || view === "WAR");
  for (const id of ["cells", "cells-glow", "edges"]) show(id, view === "WAR");
  for (const id of ["chokes", "chokes-label"]) show(id, view === "SHIPPING");
  m.legend.innerHTML = legendHtml(view, legend);
}

function select(m, p, iso, fly) {
  m.map.setFilter("selected", ["==", ["get", "iso"], iso ?? ""]);
  m.map.setFilter("edges", ["any", ["==", ["get", "a"], iso ?? ""], ["==", ["get", "b"], iso ?? ""]]);
  const n = iso ? p.nodes?.[iso] : null;
  m.card.innerHTML = cardHtml(iso, n, p.acd_year, p.mineral_names);
  m.card.hidden = !n;
  if (!n || !fly) return;
  const box = m.boxes?.[iso];                  // the whole country in view, clear of the card; across the antimeridian: its label point
  if (box && box[2] - box[0] < 180) {
    m.map.fitBounds([[box[0], box[1]], [box[2], box[3]]], { padding: { top: 50, bottom: 50, left: m.card.offsetWidth + 40, right: 70 }, maxZoom: 6.5, duration: 1600, essential: true });
  } else m.map.flyTo({ center: [n.lon, n.lat], zoom: 2.4, speed: 1.2, curve: 1.6, essential: true });
}

// iso → [west, south, east, north] of its shapes. Pure.
export function boxes(world) {
  const out = {};
  for (const f of world?.features ?? []) {
    const g = f.geometry, polys = g.type === "Polygon" ? [g.coordinates] : g.coordinates;
    const b = out[f.properties.iso] ?? [180, 90, -180, -90];
    for (const ring of polys.flat()) for (const [x, y] of ring) { b[0] = Math.min(b[0], x); b[1] = Math.min(b[1], y); b[2] = Math.max(b[2], x); b[3] = Math.max(b[3], y); }
    out[f.properties.iso] = b;
  }
  return out;
}

async function create(p, ui) {
  if (!document.querySelector("link[data-maplibre]")) {   // its stylesheet only once a map is drawn
    document.head.insertAdjacentHTML("beforeend", '<link rel="stylesheet" href="app/vendor/maplibre/maplibre-gl.css" data-maplibre>');
  }
  ML ??= await import("../vendor/maplibre/maplibre-gl.mjs");
  WORLD ??= fetch("app/geo/world.json").then((r) => r.json());
  const el = document.createElement("div");
  el.className = "geomap";
  el.innerHTML = `<div class="mapbox"></div><div class="legend"></div><div class="card" hidden></div><div class="tip" hidden></div>`;
  const m = { el, card: el.querySelector(".card"), legend: el.querySelector(".legend"), tip: el.querySelector(".tip"), p, sel: null, pick: null, hover: null, areas: null };
  m.boxes = boxes(await WORLD);
  m.map = new ML.Map({ container: el.querySelector(".mapbox"), style: style(await WORLD, sourcesOf(p)), center: [20, 25], zoom: 1.3,
    attributionControl: false, renderWorldCopies: false, dragRotate: false, maxPitch: 0 });
  m.map.addControl(new ML.NavigationControl({ showCompass: false }), "top-right");
  m.map.addControl(new ML.GlobeControl(), "top-right");
  m.map.addControl(new ML.AttributionControl({ compact: true, customAttribution: "Natural Earth · UCDP · DeepStateMap · Wikipedia contributors (CC BY-SA 4.0) · IMF PortWatch · EU Sanctions Map · US Treasury OFAC · USITC HTS · US ITA · WTO · UN Comtrade · Caldara-Iacoviello GPR · World Mining Data" }));
  m.ready = new Promise((res) => m.map.on("load", () => {   // the area patterns exist before the layer using them
    for (const k of ["stripes", "dots", "hatch"]) m.map.addImage(k, pattern(k), { pixelRatio: 2 });
    m.map.addLayer({ id: "areas-pattern", type: "fill", source: "areas",
      paint: { "fill-pattern": ["match", ["get", "kind"], "held", "stripes", "self", "dots", "hatch"] } }, "areas-line");
    res();
  }));
  m.map.on("mousemove", "land", (e) => {
    const f = e.features?.[0];
    if (!f || f.id === m.hover) return;
    if (m.hover !== null) m.map.setFeatureState({ source: "world", id: m.hover }, { hover: false });
    m.hover = f.id;
    m.map.setFeatureState({ source: "world", id: f.id }, { hover: true });
    m.map.getCanvas().style.cursor = "pointer";
  });
  m.map.on("mouseleave", "land", () => {
    if (m.hover !== null) m.map.setFeatureState({ source: "world", id: m.hover }, { hover: false });
    m.hover = null;
    m.map.getCanvas().style.cursor = "";
  });
  m.map.on("mousemove", "areas-fill", (e) => {   // who holds it, by which source, as of when
    const a = e.features?.[0]?.properties;
    if (!a) return;
    const claim = (() => { try { return JSON.parse(a.claimants ?? "[]").join(" "); } catch { return ""; } })();
    m.tip.innerHTML = `<b>${esc(a.holder || (a.kind === "contested" ? "CONTESTED" : "SELF-RULED"))}</b>`
      + `<span>${esc([a.kind?.toUpperCase(), claim && `IN / CLAIMED BY ${claim}`].filter(Boolean).join(" · "))}</span>`
      + `<small>${esc([AREA_SRC[a.src] ?? a.src, a.rev, a.towns ? `${a.towns} TOWNS` : ""].filter(Boolean).join(" · "))}</small>`;
    m.tip.style.left = `${e.point.x + 14}px`;
    m.tip.style.top = `${e.point.y + 14}px`;
    m.tip.hidden = false;
  });
  m.map.on("mouseleave", "areas-fill", () => { m.tip.hidden = true; });
  m.map.on("click", "land", (e) => {
    const iso = e.features?.[0]?.properties?.iso;
    if (iso && m.p.nodes?.[iso] && m.ui) m.ui.setCursor(m.p.follows, iso);
  });
  new ResizeObserver(() => m.map.resize()).observe(el);
  return m;
}

const CREATING = new Map();                  // panel id → the newest call while its map loads: { holder, p, ui }
const AREA_SRC = { deepstate: "DEEPSTATEMAP", naturalearth: "NATURAL EARTH", wikipedia: "WIKIPEDIA CONFLICT MAP (TOWNS → ZONE DRAWN HERE)" };

function loadOnce(m, key, url, done) {    // a served file, fetched once per version; a failure keeps what is drawn
  m.urls ??= {};
  if (!url || m.urls[key] === url) return;
  m.urls[key] = url;
  fetch(url).then((r) => (r.ok ? r.json() : null)).then((v) => { if (v && m.urls[key] === url) done(v); })
    .catch(() => { if (m.urls[key] === url) m.urls[key] = null; });
}

async function apply(m, p, ui) {
  m.ui = ui;
  await m.ready;
  const view = ui.pickOf(p) ?? p.pick, iso = ui.followKey(p);
  if (m.p !== p) {                             // a fresh payload: new data, same map
    const src = sourcesOf(p);
    for (const k of Object.keys(src)) m.map.getSource(k)?.setData(src[k]);
    m.p = p;
    m.pick = null;
  }
  loadOnce(m, "areas", p.areas_url, (fc) => m.map.getSource("areas")?.setData(fc));
  loadOnce(m, "cells", p.cells_url, (c) => m.map.getSource("cells")?.setData(pts(c.cells ?? [], (r) => ({ deaths: r[2], events: r[3], top: c.names?.[r[4]] ?? "" }))));
  if (view === "TRADE") loadOnce(m, "trade", p.trade_url, (t) => { m.trade = t; if (m.pick === "TRADE") paint(m, m.p, "TRADE", m.sel); });
  if (view === "TRADE WAR") loadOnce(m, "defence", p.defence_url, (t) => { m.defence = t; if (m.pick === "TRADE WAR") paint(m, m.p, "TRADE WAR", m.sel); });
  if (m.pick !== view || ((view === "TRADE" || view === "TRADE WAR") && m.sel !== iso)) { paint(m, p, view, iso); m.pick = view; }
  if (m.sel !== iso) { select(m, p, iso, true); m.sel = iso; }
}

export function map(body, p, ui) {
  body.classList.add("mapbody");
  const m = MAPS.get(p.id);
  if (m) {
    body.appendChild(m.el);
    apply(m, p, ui);
    return;
  }
  const holder = document.createElement("div");
  holder.className = "empty";
  holder.textContent = "LOADING MAP…";
  body.appendChild(holder);
  const first = !CREATING.has(p.id);
  CREATING.set(p.id, { holder, p, ui });
  if (!first) return;
  create(p, ui).then((mm) => {
    const last = CREATING.get(p.id);
    CREATING.delete(p.id);
    MAPS.set(p.id, mm);
    mm.sel = null;
    if (last.holder.isConnected) last.holder.replaceWith(mm.el);
    return apply(mm, last.p, last.ui);
  }).catch((e) => {
    const last = CREATING.get(p.id);
    CREATING.delete(p.id);
    if (last) last.holder.textContent = `MAP FAILED: ${e?.message ?? e}`;
  });
}
