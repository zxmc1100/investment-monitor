// The GEO map: vendored MapLibre GL (BSD-3) on our own data — Natural Earth countries (app/geo/land.json), the areas
// held against a claim, UCDP event cells, chokepoints, conflict links — painted by the panel's chosen view.
// One map per panel id, kept across re-renders: its container moves into each new body, so a cursor move or a
// refresh repaints and flies instead of rebuilding. Clicking a country moves the followed table's cursor there;
// the cursor flies the map. Paint rules are pure (viewPaint) and tested by node.
import { esc } from "../dom.js";

const GLYPHS = "app/vendor/maplibre/glyphs/{fontstack}/{range}.pbf";
const FONT = ["Open Sans Semibold"];
// OpenStreetMap under our layers (OpenFreeMap's vector tiles: no key, no limit, OpenMapTiles schema): its water cuts
// the coasts and lakes out of our country fills, rivers, main roads, regions and towns add the detail as you zoom
const OSM = "https://tiles.openfreemap.org/planet";
// satellite style: EOX's Sentinel-2 cloudless mosaic (keyless, free for non-commercial use), asked only while shown
const SAT = "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2023_3857/default/g/{z}/{y}/{x}.jpg";
const SAT_KEY = "monitor.geo.style";
const EEZ_KEY = "monitor.geo.eez";            // "off": no sea borders
const OSM_NAME = ["coalesce", ["get", "name:latin"], ["get", "name"]];     // the glyphs we ship are Latin only
const MAPS = new Map();                      // panel id → { el, map, card, ready, p, sel, pick }
let ML = null, WORLD = null;

// political colours for CONTROL, by Natural Earth's map-colour index (neighbours differ): muted, dark-mode
// Natural Earth's map colours (neighbours differ) as dark, muted tones: the ground reads, the data stands out on it
const MC = ["#2a2d33", "#34303c", "#2c3530", "#38322d", "#2c323b", "#372e35", "#30362c", "#2b3437", "#36352b", "#322e3a"];
// no country under the cursor: the whole world, each country in its own colour (Natural Earth's MAPCOLOR9: neighbours differ)
const WORLD_MC = ["#3f4a55", "#33503f", "#733a35", "#304a6d", "#7a5a30", "#57706a", "#5a4080", "#7d6b3c", "#783a4e", "#2f6a5a"];
const MC_HELD = MC;   // ground a state holds against a claim: painted as its holder (the claim line dashed over it)
// armed groups and self-ruled areas (`fc`, model.faction_colours): muted, apart from each other and from the countries
const FACTION = ["#6f8f3a", "#b8953a", "#6f9fbf", "#8e3a3a", "#7a5a9a", "#3f8a7a", "#b0703a", "#9a9a52", "#4f6faf", "#a05a7a"];
const ZONE = ["!=", ["get", "kind"], "front"];
// the lines (and the contested hatch) of zones; with a country under the cursor only those on its ground or held by it
// (another country's front is no line of its): `mine` narrows each
const LINES = { "areas-edge": ["all", ZONE, ["==", ["get", "hmc"], null], ["!=", ["get", "kind"], "contested"]],
  "areas-line": ["all", ZONE, ["any", ["!=", ["get", "hmc"], null], ["==", ["get", "kind"], "contested"]]],
  "areas-pattern": ["==", ["get", "kind"], "contested"] };
const BORDER = "#8b919a";                          // one line colour for every border: a country's, a zone's
const BUFFER = "#c8ccd2", CLAIM = "#ff8a65", SEA_LINE = "#6f8fae";
const PIPE = { o: "#ff4d4d", g: "#4fc3f7", n: "#b39ddb" }, LNG = "#7fe6ff", OILT = "#ffb000";   // oil · gas · NGL pipelines; terminals
const PIPE_S = { op: "OPERATING", con: "BEING BUILT", pro: "PROPOSED" }, PIPE_F = { o: "OIL", g: "GAS", n: "NGL" };      // a buffer zone (Korea's DMZ) · a claim line at sea (the nine-dash line)
const zoneFill = (pal = MC_HELD, fac = FACTION) => ["case", ["==", ["get", "kind"], "buffer"], BUFFER,
  ["!=", ["get", "hmc"], null], ["match", ["get", "hmc"], ...pal.flatMap((c, i) => [i, c]).slice(2), pal[0]],
  ["!=", ["get", "fc"], null], ["match", ["get", "fc"], ...fac.flatMap((c, i) => [i, c]).slice(2), fac[0]], "#000000"];
// the factions' colours beside a picked country: one near its own colour (JNIM's orange on Burkina's) darkens — a
// swap to another palette colour made it its neighbour's (IS Sahel's violet). Pure.
export function factionsBeside(accent, near = 70) {
  const rgb = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));
  const d = (a, b) => Math.hypot(...rgb(a).map((v, i) => v - rgb(b)[i]));
  return FACTION.map((c) => (d(c, accent) < near ? mix(c, "#06080b", 0.5) : c));
}
const ZONE_FILL = zoneFill();
const NEVER = ["==", ["literal", 1], 0];      // no feature (["==", 1, 0] reads as a legacy filter and is refused)
// a zone's fill on the dark map; over the satellite imagery none (the owner: no colours there — outlines and names)
// a group ACTIVE (cases, not a front): lighter — less so over a picked country's own strong colour, or it vanishes
const ZONE_OPACITY = (focus = false) => ["case", ["==", ["get", "kind"], "buffer"], 0.55, ["!=", ["get", "hmc"], null], 1,
  ["==", ["get", "kind"], "presence"], focus ? 0.7 : 0.45, ["!=", ["get", "fc"], null], 0.82, 0];
const GKEY = ["coalesce", ["get", "org"], ["get", "holder"], ["get", "name"], ""];   // an armed group: every piece of it, every map
const groupIn = (groups) => ["all", ["!=", ["get", "fc"], null], ["in", GKEY, ["literal", groups]]];
// on its ground or held by it — and every piece of a group that is (a zone cut by its border stays one)
const mine = (cur, groups = []) => ["any", ["==", ["get", "state"], cur], ["in", cur, ["to-string", ["get", "claimants"]]], groupIn(groups)];

// the armed groups (by name) with ground on a country. Pure.
export function groupsOn(fc, iso) {
  return [...new Set((fc?.features ?? []).map((f) => f.properties)
    .filter((q) => q.fc != null && (q.state === iso || (q.claimants ?? []).includes(iso))).map((q) => q.org ?? q.holder ?? q.name))];
}

// the ground it fights another for: contested zones whose name ("A / B", "A vs B") names it. Pure.
export const contestedBy = (fc, key) => (fc?.features ?? []).map((f) => f.properties)
  .filter((q) => q.kind === "contested" && (q.name ?? "").split(/ \/ | vs /).includes(key));

// a picked armed group's card: its name, its full name, where it holds, is active or fights for ground. Pure.
export function groupCard(key, fc, nodes = {}, reach = null) {
  const parts = (fc?.features ?? []).map((f) => f.properties).filter((q) => q.fc != null && (q.org ?? q.holder ?? q.name) === key);
  if (!parts.length) return "";
  const where = {};
  for (const q of [...parts, ...contestedBy(fc, key)]) for (const c of q.claimants ?? []) (where[c] ??= new Set()).add(towns(q) || KIND[q.kind] || q.kind);
  const title = parts.every((q) => q.label === parts[0].label) ? parts[0].label ?? key : key;     // its branches: the organisation
  const full = parts.find((q) => q.full && q.full !== title)?.full;
  return `<h4>${esc(title)}</h4>${full ? `<div class="sub">${esc(full)}</div>` : ""}<h5>GROUND</h5>`
    + Object.entries(where).map(([c, ks]) => `<div class="kv"><span>${esc(nodes[c]?.name ?? c)}</span><b>${esc([...ks].join(" · "))}</b></div>`).join("")
    + reachRows(reachOf(reach, key), (q) => nodes[q]?.name ?? q);
}
// a reach's card rows: what it reaches kind by kind, its ties, then who reaches it ("INFLUENCE OF")
// — each name a link (`data-go`: a country's iso, a group's key) that only looks at it: the pick stays (goBox)
function reachRows(r, name) {
  const row = (k, ts) => `<div class="kv" title="${esc(`${k} · ${ts.map(name).join(" · ")}`)}"><span>${esc(k)}</span><b>${
    ts.map((t) => `<a class="go" data-go="${esc(t)}">${esc(name(t))}</a>`).join(" · ")}</b></div>`;
  const its = [...r.out, ...byKind(r.ties)].map(([k, ts]) => row(reachWord(k), ts)).join("");
  return (its ? `<h5>ITS REACH</h5>${its}` : "") + byKind(r.on).map(([k, sts]) => row(onWord(k), sts)).join("");
}
// what a card link frames: the country's box, else the box of every piece of the group with that key; null: neither. Pure.
export function goBox(key, cboxes, fc) {
  if (cboxes?.[key]) return cboxes[key];
  const pieces = (fc?.features ?? []).filter((f) => f.properties.fc != null && (f.properties.org ?? f.properties.holder ?? f.properties.name) === key);
  return boxes({ features: pieces.map((f) => ({ ...f, properties: { iso: "g" } })) }).g ?? null;
}
// the militia sites (served): a point each — its groups by short name, its kind, whether only its area is known. Pure.
export function sitePoints(r) {
  const g = r?.groups ?? {};
  return { type: "FeatureCollection", features: (r?.rows ?? []).map(([lon, lat, kind, prec, gs, name, last]) => ({ type: "Feature",
    properties: { name, kind, area: prec === "area", g: gs.map((x) => g[x]?.[0] ?? x).join(" · "), last }, geometry: { type: "Point", coordinates: [lon, lat] } })) };
}
const lineOf = (cur) => ["any", ["==", ["get", "holder"], cur], ["==", ["get", "claimant"], cur]];   // a front: its two sides
// with a country under the cursor: zones on its ground (or held by it) as above, the rest faint (named, not painted)
const reached = (keys) => (keys.length ? [["in", GKEY, ["literal", keys]], ZONE_OPACITY(true)] : []);   // a group it reaches: full
const besides = (keys) => (keys.length ? [groupIn(keys), 1] : []);   // another's group on a tint: opaque, muted (besideGroups)
const zoneOpacity = (sat, cur = null, groups = [], keys = [], beside = []) => (sat ? 0 : cur ? ["case", mine(cur, groups), ZONE_OPACITY(true),
  ...reached(keys), ...besides(beside), ["!=", ["get", "hmc"], null], 1, ["!=", ["get", "fc"], null], 0.22, 0] : ZONE_OPACITY());
const CAMP = { WESTERN: "#2f6fb3", EASTERN: "#b3402f", BOTH: "#8a55b3", NONE: "#3a3f47" };
// CONTROL around the cursor's country: its colour (by its map-colour index), its allies' tints (one a tie)
const ACCENT = ["#c0392b", "#2e7d4f", "#c99a2e", "#2f6fb3", "#8a55b3", "#d0703a", "#2f8f8f", "#b03a78", "#7d8f2f", "#5566c0"];
const TIE = ["#8fa3ba", "#9a8fd6", "#7fa08a", "#c0a070", "#b08898", "#7fb0b8", "#a8a070"];
const mix = (hex, to, t) => "#" + [1, 3, 5].map((i) => Math.round(parseInt(hex.slice(i, i + 2), 16) * (1 - t)
  + parseInt(to.slice(i, i + 2), 16) * t).toString(16).padStart(2, "0")).join("");

// what a state or group reaches beyond its ground (Atlynx's influence, proxies, partners), who reaches it, and the sides
// it is tied to: {out [[kind, [targets]]], on [[kind, state]], ties [[kind, other]]}. Pure.
export function reachOf(reach, key) {
  const on = Object.entries(reach?.inf ?? {}).flatMap(([st, rows]) => rows.filter(([, t]) => t.includes(key)).map(([k]) => [k, st]));
  const ties = (reach?.ties ?? []).filter(([a, b]) => a === key || b === key).map(([a, b, k]) => [k, a === key ? b : a]);
  return { out: reach?.inf?.[key] ?? [], on, ties };
}
const AREA = ["==", ["get", "area"], true];       // a militia site whose place is known only to its area
const TIE_WORD = { allied: "ALLIED", reported: "REPORTED TIE", alleged: "ALLEGED TIE", backs: "IT BACKS" };
const ON_WORD = { partners: "PARTNER OF", "treaty ally": "TREATY ALLY OF", backs: "BACKED BY" };
export const reachWord = (k) => TIE_WORD[k] ?? k.toUpperCase();
export const onWord = (k) => ON_WORD[k] ?? `${k.toUpperCase()} OF`;
const byKind = (xs) => Object.entries(xs.reduce((o, [k, t]) => ((o[k] ??= []).push(t), o), {}));
const SHADE = [0.2, 0.6, 0.8];          // a reach's kinds toward white, the first darkest (its ground beyond: 0.4)

// The reach with each state's backed breakaways first ("backs"): a country node's `bk` (N. Cyprus → Turkey) and a zone's
// `backer` (Abkhazia → Russia), so every reach reader paints and names them. Pure.
export function withBacks(reach, nodes, fc) {
  const add = {}, named = new Set(Object.values(nodes ?? {}).map((n) => n.name));
  const put = (st, k) => { const a = (add[st] ??= []); if (!a.includes(k)) a.push(k); };
  for (const [iso, n] of Object.entries(nodes ?? {})) if (n.bk) put(n.bk, iso);
  for (const q of (fc?.features ?? []).map((f) => f.properties)) {
    const k = q.org ?? q.holder ?? q.name;
    if (q.backer && !named.has(k)) put(q.backer, k);              // a zone named as a country: the country stands for it
  }
  if (!Object.keys(add).length) return reach;
  const inf = { ...(reach?.inf ?? {}) };
  for (const [st, ts] of Object.entries(add)) inf[st] = [["backs", ts], ...(inf[st] ?? [])];
  return { ...(reach ?? {}), inf };
}

// A picked armed group in its backer's palette, the pick strongest (the owner, 2026-12-09: Iran's strong colour read as
// the selection): the group in the backer's accent, the backer a lighter shade of it, the group's own ties and reach
// lighter still; no backer: its own colour `own` is the accent. Countries in `fill`, groups in `zones` (itself too),
// legend rows `reach` [[word, colour, count]], each one's word `label` (the hover tip), the group's own `colour`. Pure.
const GROUP_SHADE = [0.5, 0.7, 0.85];     // backer, then the ties kind by kind, toward white
export function groupFocus(key, nodes, reach, mc = {}, own = FACTION[0]) {
  const r = reachOf(reach, key), fill = {}, zones = {}, rows = [], label = {}, backers = byKind(r.on);
  const b = backers[0]?.[1][0], colour = b ? ACCENT[(mc[b] ?? 0) % ACCENT.length] : own;
  zones[key] = colour;
  const paint = (word, ts, c) => {
    for (const t of ts) {
      if (t in nodes) fill[t] ??= c; else zones[t] ??= c;
      label[t] ??= word;
    }
    rows.push([word, c, ts.length]);
  };
  const backer = mix(colour, "#ffffff", GROUP_SHADE[0]);
  for (const [k, ts] of backers) paint(k === "backs" ? "BACKER" : `BACKER (${k.toUpperCase()})`, ts, backer);
  [...r.out, ...byKind(r.ties)].forEach(([k, ts], i) =>
    paint(reachWord(k), ts, mix(colour, "#ffffff", GROUP_SHADE[Math.min(i + (b ? 1 : 0), GROUP_SHADE.length - 1)])));
  return { fill, zones, reach: rows, label, colour };
}

// The cursor's country and what hangs on it (Atlynx's selection): {accent, held (its ground beyond its border, lighter),
// fill {iso: colour} — it, then its fellow members tie by tie (the closest first; a status's owner sees every holder,
// a holder the owner alone) —, ties [[tie, name, colour, count]]}; what it reaches (`reach`, Atlynx's) in shades of its
// colour kind by kind before any tie: countries in `fill` (and `rfill`), groups in `zones` {key: colour}, rows `reach`
// [[word, colour, count]]; each country's legend word in `label` (the hover tip). Pure.
export function focus(cur, nodes, ties = [], mc = {}, reach = null) {
  const n = nodes?.[cur];
  if (!n) return null;
  const accent = ACCENT[(mc[cur] ?? 0) % ACCENT.length], fill = { [cur]: accent }, shown = [], zones = {}, rfill = {}, rows = [];
  const label = {};
  const r = reachOf(reach, cur);
  [...r.out, ...byKind(r.ties)].forEach(([kind, targets], i) => {
    const colour = mix(accent, "#ffffff", SHADE[Math.min(i, SHADE.length - 1)]);
    for (const t of targets) {
      if (t in nodes) {
        if (!(t in fill)) label[t] = reachWord(kind);
        fill[t] = rfill[t] = fill[t] ?? colour;
        const nm = nodes[t].name;                   // a zone drawn on its ground under its name (N. Cyprus) looks and reads as it
        if (nm) { zones[nm] ??= fill[t]; label[nm] ??= label[t]; }
      } else { zones[t] ??= colour; label[t] ??= reachWord(kind); }
    }
    rows.push([reachWord(kind), colour, targets.length]);
  });
  const has = (iso, t) => (nodes[iso]?.blocs ?? []).includes(t);
  for (const [t, name, owner] of ties) {
    const members = owner === cur ? Object.keys(nodes).filter((iso) => has(iso, t))
      : has(cur, t) ? (owner ? [owner] : Object.keys(nodes).filter((iso) => iso !== cur && has(iso, t))) : [];
    const fresh = members.filter((iso) => !(iso in fill));
    if (!fresh.length) continue;
    const colour = TIE[shown.length % TIE.length];
    for (const iso of fresh) { fill[iso] = colour; label[iso] = t === "MNNA" ? name : t; }
    shown.push([t, name, colour, members.length]);
  }
  for (const [iso, d] of Object.entries(nodes)) {
    if (d.sov in fill && !(iso in fill)) { fill[iso] = fill[d.sov]; if (label[d.sov]) label[iso] = label[d.sov]; }   // Greenland as Denmark
  }
  return { accent, held: mix(accent, "#ffffff", 0.4), fill, ties: shown, zones, rfill, reach: rows, label };
}

// The armed groups on ground the pick tints (its reach, its allies) that are neither its own nor one it reaches (the
// Houthis on Yemen beside Saudi Arabia) — {group: colour}: muted and opaque — what the untinted map would show there (its country's muted colour under a faint
// 0.22 of its own; DRK: the dark land) —, so neither the tint nor its own bright colour reads as highlighted. Pure.
export function besideGroups(f, cur, fc, mc = {}, night = false) {
  if (!f) return {};
  const own = new Set(groupsOn(fc, cur)), out = {};
  for (const iso of Object.keys(f.fill).filter((k) => k !== cur)) {
    for (const q of (fc?.features ?? []).map((x) => x.properties)) {
      const g = q.org ?? q.holder ?? q.name;
      if (q.fc == null || g in out || own.has(g) || g in f.zones || !(q.state === iso || (q.claimants ?? []).includes(iso))) continue;
      out[g] = night ? DARK_LAND : mix(MC[(mc[iso] ?? 0) % MC.length], FACTION[q.fc % FACTION.length], 0.22);
    }
  }
  return out;
}
const NODATA = "#23272e";
// DARK (Atlynx's): black land, a slate sea, borders and zones as lines; a data view keeps its colours
const DARK_LAND = "#111316", DARK_SEA = "#2b3038", SEA = "#06080b";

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
  const metric = { WAR: "deaths", TENSION: "gpr", SANCTIONS: "regimes", TARIFFS: "tar", EXPOSURE: "held", MINERALS: "min", ENERGY: "en" }[view];
  if (!metric) return { fill: null, legend: [] };    // CONTROL / SHIPPING: political colours
  const hue = { WAR: "red", TENSION: "amber", SANCTIONS: "violet", TARIFFS: "pink", EXPOSURE: "green", MINERALS: "cyan", ENERGY: "amber" }[view];
  // MINERALS: the country's largest share of world output of any one mineral
  // SANCTIONS: EU regimes + US OFAC programs placed on the country
  const val = (n) => (metric === "regimes" ? ((n.regimes?.length ?? 0) + (n.us?.length ?? 0) || null) : metric === "min" ? (n.min?.length ? Math.max(...n.min.map((m) => m[1])) : null) : metric === "tar" ? (n.tar?.[0] ?? null) : metric === "en" ? (n.en?.[0] ?? null) : n[metric]);
  const vals = N.map(([, n]) => val(n)).filter((v) => typeof v === "number" && v > 0);
  const hi = Math.max(1e-9, ...vals);
  // deaths span five orders of magnitude: log scale; the others are linear (percentile, counts, %)
  const t = (v) => (metric === "deaths" ? Math.log10(1 + v) / Math.log10(1 + hi) : metric === "gpr" || metric === "min" || metric === "en" ? v / 100 : v / hi);
  for (const [iso, n] of N) {
    const v = val(n);
    out[iso] = typeof v === "number" && v > 0 ? ramp(t(v), hue) : NODATA;
  }
  const label = { WAR: ["FEW DEATHS", "MOST"], TENSION: ["LOW IN OWN HISTORY", "HIGHEST"], SANCTIONS: ["1 REGIME / PROGRAM", `${hi}`], TARIFFS: ["1 US TARIFF HEADING", `${hi} HEADINGS`], EXPOSURE: ["SMALL", `${hi.toFixed(1)} %`], MINERALS: ["SMALL SHARE", "100 % OF A MINERAL"],
    ENERGY: ["LITTLE FOSSIL POWER", "ALL FOSSIL (COAL GAS OIL)"] }[view];
  return { fill: out, legend: [[label[0], ramp(0.05, hue)], [label[1], ramp(1, hue)], ["NO DATA", NODATA]] };
}

function matchExpr(fill, fallback) {
  const e = ["match", ["get", "iso"]];
  for (const [iso, c] of Object.entries(fill)) e.push(iso, c);
  e.push(fallback);
  return e.length > 3 ? e : fallback;
}

function controlColour(pal = MC) {
  return ["match", ["get", "mc"], ...pal.flatMap((c, i) => [i, c]).slice(2), pal[0]];
}

// stripes / dots / hatch as tiny canvases (MapLibre fill-pattern images)
function pattern(kind, colour = "rgba(255,255,255,0.55)") {
  const s = 8, c = document.createElement("canvas");
  c.width = c.height = s;
  const g = c.getContext("2d");
  g.strokeStyle = g.fillStyle = colour;
  g.lineWidth = 1.4;
  if (kind === "dots") { g.beginPath(); g.arc(4, 4, 1.3, 0, Math.PI * 2); g.fill(); }
  else {
    g.beginPath(); g.moveTo(0, s); g.lineTo(s, 0); g.moveTo(-2, 2); g.lineTo(2, -2); g.moveTo(s - 2, s + 2); g.lineTo(s + 2, s - 2);
    if (kind === "hatch") { g.moveTo(0, 0); g.lineTo(s, s); }
    g.stroke();
  }
  return g.getImageData(0, 0, s, s);
}

// a base's marker: its operator's flag (the system's emoji, cut round) in a ring; letters where a system has no flags
// The served flags (Commons PNGs at their own proportions) as the bases' markers: a flat flag in a thin dark frame,
// put in place of the drawn round one when it was asked for before the flags came.
function addFlags(m, flags) {
  for (const [cc, url] of Object.entries(flags)) {
    const img = new Image();
    img.onload = () => {
      const c = document.createElement("canvas");
      c.width = img.width + 2; c.height = img.height + 2;
      const g = c.getContext("2d");
      g.fillStyle = "#0b0d10"; g.fillRect(0, 0, c.width, c.height);
      g.drawImage(img, 1, 1);
      const id = `flag-${cc}`;
      if (m.map.hasImage(id)) m.map.removeImage(id);
      m.map.addImage(id, g.getImageData(0, 0, c.width, c.height), { pixelRatio: 2 });
    };
    img.src = url;
  }
}

// Bases on the very same point (an article without coordinates of its own is placed at its town's) fanned round it, a
// flag's width apart; bases a kilometre apart keep their own places (they part as the map zooms in): Map row → [dx, dy].
// Pure.
export function fan(rows, near = 0.002, w = 26) {
  const spots = [], out = new Map();
  for (const r of rows) {                     // a spot = the bases within `near`° of its first
    const g = spots.find((x) => Math.abs(x[0].lon - r.lon) < near && Math.abs(x[0].lat - r.lat) < near);
    if (g) g.push(r); else spots.push([r]);
  }
  for (const group of spots) {
    if (group.length < 2) continue;
    const rad = w / 2 / Math.sin(Math.PI / group.length);
    group.forEach((r, i) => {
      const a = (2 * Math.PI * i) / group.length - Math.PI / 2;
      out.set(r, [Math.round(rad * Math.cos(a)), Math.round(rad * Math.sin(a))]);
    });
  }
  return out;
}

// a base run by a body without a flag of ours (RSF, the Sahrawi Republic …): its letters on a flag-shaped plate
function badge(code) {
  const c = document.createElement("canvas"), g = c.getContext("2d");
  c.width = 14 + 15 * code.length; c.height = 40;
  g.fillStyle = "#0b0d10"; g.fillRect(0, 0, c.width, c.height);
  g.strokeStyle = "#e8eaed"; g.lineWidth = 2; g.strokeRect(1, 1, c.width - 2, c.height - 2);
  g.fillStyle = "#e8eaed"; g.font = "bold 24px sans-serif"; g.textAlign = "center"; g.textBaseline = "middle";
  g.fillText(code, c.width / 2, c.height / 2 + 1);
  return g.getImageData(0, 0, c.width, c.height);
}

function flag(cc) {
  const s = 48, c = document.createElement("canvas");
  c.width = c.height = s;
  const g = c.getContext("2d"), ring = () => { g.beginPath(); g.arc(s / 2, s / 2, s / 2 - 3, 0, 2 * Math.PI); };
  g.fillStyle = "#0b0d10"; ring(); g.fill();
  g.save(); ring(); g.clip();
  g.font = `${s}px "Apple Color Emoji", "Segoe UI Emoji", "Noto Color Emoji", sans-serif`;
  g.textAlign = "center"; g.textBaseline = "middle";
  g.fillText(String.fromCodePoint(...[...cc.toUpperCase()].map((ch) => 0x1f1e6 + ch.charCodeAt(0) - 65)), s / 2, s / 2 + 3);
  g.restore();
  g.strokeStyle = "#e8eaed"; g.lineWidth = 3; ring(); g.stroke();
  return g.getImageData(0, 0, s, s);
}

// a power plant's colour by its fuel (WRI's names); the rest grey
const FUEL = { Coal: "#a1887f", Gas: "#ff9800", Oil: "#e53935", Petcoke: "#6d4c41", Nuclear: "#e040fb", Hydro: "#29b6f6",
  Wind: "#80cbc4", Solar: "#ffd54f", Geothermal: "#ff7043", Biomass: "#8bc34a", Waste: "#9e9e9e", Storage: "#b0bec5" };

// a port's colour by its main kind of ship (PortWatch's order: container, dry bulk, general cargo, RoRo, tanker)
const SHIP = ["#4fc3f7", "#a1887f", "#9ccc65", "#ba68c8", "#f06292"];

const pts = (rows, props) => ({ type: "FeatureCollection", features: rows.map((r, i) => ({ type: "Feature", id: i, properties: props(r), geometry: { type: "Point", coordinates: [r[0] ?? r.lon, r[1] ?? r.lat] } })) });

function sourcesOf(p) {
  const nodes = p.nodes ?? {};
  const labels = pts(Object.entries(nodes).map(([iso, n]) => [n.lon, n.lat, iso, n.name, n.rk ?? 6]), (r) => ({ iso: r[2], name: r[3], rk: r[4] }));
  const chokes = pts((p.chokepoints ?? []).map((c) => [c.lon, c.lat, c]), (r) => ({ ...r[2], chg: r[2].chg ?? 0 }));
  const edges = { type: "FeatureCollection", features: (p.edges ?? []).flatMap(([a, b, kind]) => (nodes[a] && nodes[b]
    ? [{ type: "Feature", properties: { kind, a, b }, geometry: { type: "LineString", coordinates: [[nodes[a].lon, nodes[a].lat], [nodes[b].lon, nodes[b].lat]] } }] : [])) };
  return { labels, chokes, edges };      // areas, cells and trade come from p.*_url (too big for the payload)
}

// the precise countries as vector tiles once `geo map` built them (Natural Earth's land.json / borders.json else)
const tileSource = (v) => ({ type: "vector", tiles: [`${new URL("api/geo/tiles/", document.baseURI).href}{z}/{x}/{y}?v=${v}`], maxzoom: 9 });

export function style(world, src, tilesV) {
  const geo = (data) => ({ type: "geojson", data });
  const W = tilesV ? { source: "world", "source-layer": "land" } : { source: "world" };
  const B = tilesV ? { source: "world", "source-layer": "borders" } : { source: "borders" };
  return {
    version: 8, glyphs: GLYPHS,
    sources: { osm: { type: "vector", url: OSM },
      sat: { type: "raster", tiles: [SAT], tileSize: 256, maxzoom: 14 }, world: tilesV ? tileSource(tilesV) : geo(world), claims: geo("app/geo/claims.json"), borders: geo("app/geo/borders.json"), pipes: geo({ type: "FeatureCollection", features: [] }), eez: geo({ type: "FeatureCollection", features: [] }),
      energypts: geo({ type: "FeatureCollection", features: [] }), areas: geo({ type: "FeatureCollection", features: [] }), fronts: geo({ type: "FeatureCollection", features: [] }), "area-labels": geo({ type: "FeatureCollection", features: [] }), bases: geo({ type: "FeatureCollection", features: [] }), sites: geo({ type: "FeatureCollection", features: [] }), "trade-lines": geo({ type: "FeatureCollection", features: [] }), plants: geo({ type: "FeatureCollection", features: [] }), ports: geo({ type: "FeatureCollection", features: [] }), cells: geo({ type: "FeatureCollection", features: [] }), chokes: geo(src.chokes), edges: geo(src.edges), labels: geo(src.labels) },
    layers: [
      { id: "bg", type: "background", paint: { "background-color": "#06080b" } },
      { id: "sat", type: "raster", source: "sat", layout: { visibility: "none" }, paint: { "raster-saturation": -0.2, "raster-brightness-max": 0.85 } },
      { id: "land", type: "fill", ...W, paint: { "fill-color": controlColour(), "fill-opacity": 0.92, "fill-color-transition": { duration: 400 } } },
      { id: "land-hover", type: "fill", ...W, paint: { "fill-color": "#ffffff", "fill-opacity": ["case", ["boolean", ["feature-state", "hover"], false], 0.12, 0] } },
      // a state's ground: its colour, the claim line dashed, the front solid · an armed group's / self-ruled: its own
      // colour, solid edge · contested: hatched, dashed
      { id: "areas-fill", type: "fill", source: "areas", filter: ZONE, paint: {
        "fill-color": ZONE_FILL, "fill-opacity": zoneOpacity(false) } },
      { id: "areas-edge", type: "line", source: "areas", filter: LINES["areas-edge"],
        paint: { "line-color": BORDER, "line-opacity": 0.75, "line-width": ["interpolate", ["linear"], ["zoom"], 1, 0.3, 6, 0.7] } },
      { id: "borders", type: "line", ...B, paint: { "line-color": BORDER, "line-opacity": 0.75, "line-width": ["interpolate", ["linear"], ["zoom"], 1, 0.4, 6, 1] } },
      { id: "areas-line", type: "line", source: "areas", filter: LINES["areas-line"],
        paint: { "line-color": "#e8eaed", "line-width": ["interpolate", ["linear"], ["zoom"], 2, 0.6, 6, 1.1], "line-dasharray": [3, 2],
          "line-opacity": ["interpolate", ["linear"], ["zoom"], 2, 0.3, 5, 0.75] } },
      // its land borders: the sea hides a coast anyway, and a polygon's outline drew the 180° cut through Chukotka
      { id: "selected", type: "line", ...B, filter: NEVER, paint: { "line-color": "#ffb000", "line-width": 2.2, "line-blur": 0.6 } },
      { id: "selected-held", type: "line", source: "areas", filter: ["==", ["get", "holder"], ""], paint: { "line-color": "#ffb000", "line-width": 1.6, "line-blur": 0.6 } },
      { id: "group-line", type: "line", source: "areas", filter: NEVER, paint: { "line-color": "#ffb000", "line-width": 2, "line-blur": 0.5 } },
      // Natural Earth's coast is coarse: the fills reach past it (land.json) and OpenStreetMap's water, over them, is the coast
      { id: "osm-water", type: "fill", source: "osm", "source-layer": "water", paint: { "fill-color": "#06080b" } },
      // where one country's sea meets another's (solid; unsettled in the claim colour) and the 200 NM limit (dashed)
      { id: "eez", type: "line", source: "eez", paint: { "line-color": ["match", ["get", "k"], "d", CLAIM, SEA_LINE],
        "line-opacity": ["interpolate", ["linear"], ["zoom"], 1, 0.35, 5, 0.7], "line-width": ["interpolate", ["linear"], ["zoom"], 1, 0.4, 6, 1],
        "line-dasharray": ["match", ["get", "k"], "s", ["literal", [1, 0]], ["literal", [3, 2]]] } },
      { id: "osm-rivers", type: "line", source: "osm", "source-layer": "waterway", minzoom: 5, filter: ["==", ["get", "class"], "river"],
        paint: { "line-color": "#0b1622", "line-width": ["interpolate", ["linear"], ["zoom"], 5, 0.6, 10, 2] } },
      { id: "osm-roads", type: "line", source: "osm", "source-layer": "transportation", minzoom: 5,
        filter: ["match", ["get", "class"], ["motorway", "trunk", "primary"], true, false],
        paint: { "line-color": "#ffffff", "line-opacity": 0.14, "line-width": ["interpolate", ["linear"], ["zoom"], 5, 0.4, 10, 1.4] } },
      { id: "osm-regions", type: "line", source: "osm", "source-layer": "boundary", minzoom: 4,
        filter: ["all", ["==", ["get", "admin_level"], 4], ["!=", ["get", "maritime"], 1]],
        paint: { "line-color": "#ffffff", "line-opacity": 0.18, "line-width": 0.6, "line-dasharray": [3, 2] } },
      { id: "fronts", type: "line", source: "fronts", paint: { "line-color": "#ff3d3d",
        "line-width": ["interpolate", ["linear"], ["zoom"], 2, 1.2, 7, 2.4] } },
      { id: "claims-line", type: "line", source: "claims", filter: NEVER, paint: { "line-color": "#e8eaed", "line-opacity": 0.85,
        "line-width": ["interpolate", ["linear"], ["zoom"], 2, 1, 6, 1.8], "line-dasharray": [3, 2] } },
      { id: "claims-label", type: "symbol", source: "claims", minzoom: 3, layout: { "symbol-placement": "line", "text-font": FONT,
        "text-field": ["upcase", ["get", "name"]], "text-size": 10, "text-letter-spacing": 0.05 },
        paint: { "text-color": "#e8eaed", "text-halo-color": "#06080b", "text-halo-width": 1.2 } },
      { id: "edges", type: "line", source: "edges", filter: ["==", ["get", "a"], ""], layout: { visibility: "none" }, paint: {
        "line-color": ["match", ["get", "kind"], "war", "#ff3d3d", "#ffb000"], "line-width": 1.2, "line-opacity": 0.7,
        "line-dasharray": ["match", ["get", "kind"], "war", ["literal", [1, 0]], ["literal", [2, 2]]] } },
      { id: "cells-glow", type: "circle", source: "cells", layout: { visibility: "none" }, paint: {
        "circle-color": "#ff3d3d", "circle-blur": 1, "circle-opacity": 0.35,
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 1, ["*", 2, ["log10", ["+", 1, ["get", "deaths"]]]], 6, ["*", 7, ["log10", ["+", 1, ["get", "deaths"]]]]] } },
      { id: "cells", type: "circle", source: "cells", layout: { visibility: "none" }, paint: {
        "circle-color": "#ff6b5b", "circle-opacity": 0.85, "circle-stroke-color": "#06080b", "circle-stroke-width": 0.5,
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 1, ["max", 1, ["*", 0.9, ["log10", ["+", 1, ["get", "deaths"]]]]], 6, ["max", 2, ["*", 3.5, ["log10", ["+", 1, ["get", "deaths"]]]]]] } },
      { id: "pipes", type: "line", source: "pipes", filter: ["==", ["get", "s"], "op"], layout: { visibility: "none", "line-cap": "round" },
        paint: { "line-color": ["match", ["get", "f"], "o", PIPE.o, "g", PIPE.g, PIPE.n], "line-opacity": 0.85,
          "line-width": ["interpolate", ["linear"], ["zoom"], 1, 0.6, 6, 1.8] } },
      { id: "pipes-plan", type: "line", source: "pipes", filter: ["!=", ["get", "s"], "op"], layout: { visibility: "none" },
        paint: { "line-color": ["match", ["get", "f"], "o", PIPE.o, "g", PIPE.g, PIPE.n], "line-opacity": 0.6,
          "line-width": ["interpolate", ["linear"], ["zoom"], 1, 0.5, 6, 1.4], "line-dasharray": [2, 2] } },
      { id: "energy-pts", type: "circle", source: "energypts", layout: { visibility: "none" }, paint: {
        "circle-color": ["match", ["get", "k"], "lng", LNG, OILT], "circle-opacity": ["match", ["get", "s"], ["op", "operating"], 0.95, 0.45],
        "circle-stroke-color": "#06080b", "circle-stroke-width": 0.8, "circle-radius": ["interpolate", ["linear"], ["zoom"], 1, 2, 6, 5] } },
      { id: "plants", type: "circle", source: "plants", layout: { visibility: "none", "circle-sort-key": ["-", 0, ["get", "mw"]] }, paint: {
        "circle-color": ["match", ["get", "fuel"], ...Object.entries(FUEL).flat(), "#9e9e9e"], "circle-opacity": 0.85,
        "circle-stroke-color": "#06080b", "circle-stroke-width": 0.5,
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 1, ["*", 0.05, ["sqrt", ["get", "mw"]]], 6, ["*", 0.22, ["sqrt", ["get", "mw"]]]] } },
      { id: "ports", type: "circle", source: "ports", layout: { visibility: "none", "circle-sort-key": ["-", 0, ["get", "n"]] }, paint: {
        "circle-color": ["match", ["get", "k"], ...SHIP.flatMap((c, i) => [i, c]), "#9e9e9e"], "circle-opacity": 0.75,
        "circle-stroke-color": "#06080b", "circle-stroke-width": 0.5,
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 1, ["*", 0.05, ["sqrt", ["get", "n"]]], 6, ["*", 0.16, ["sqrt", ["get", "n"]]]] } },
      { id: "chokes", type: "circle", source: "chokes", layout: { visibility: "none" }, paint: {
        "circle-color": ["case", [">=", ["get", "chg"], 0], "#00e676", "#ff3d3d"], "circle-opacity": 0.9,
        "circle-stroke-color": "#06080b", "circle-stroke-width": 1,
        "circle-radius": ["interpolate", ["linear"], ["coalesce", ["get", "day7"], 0], 0, 3, 200, 14] } },
      { id: "chokes-label", type: "symbol", source: "chokes", layout: { visibility: "none", "text-field": ["get", "name"], "text-font": FONT, "text-size": 10, "text-offset": [0, 1.2], "text-anchor": "top" },
        paint: { "text-color": "#e6e6e6", "text-halo-color": "#06080b", "text-halo-width": 1.2 } },
      { id: "osm-cities", type: "symbol", source: "osm", "source-layer": "place", minzoom: 2.5, filter: ["==", ["get", "class"], "city"],
        layout: { "icon-image": ["case", ["==", ["get", "capital"], 2], "dot-capital", "dot-city"], "text-field": OSM_NAME, "text-font": FONT,
          "text-size": ["interpolate", ["linear"], ["zoom"], 2.5, 10, 8, 13], "text-anchor": "top", "text-offset": [0, 0.5], "text-optional": true,
          "symbol-sort-key": ["+", ["get", "rank"], ["case", ["==", ["get", "capital"], 2], -100, 0]] },
        paint: { "text-color": "#f1f3f4", "text-halo-color": "#06080b", "text-halo-width": 1.4 } },
      { id: "osm-towns", type: "symbol", source: "osm", "source-layer": "place", minzoom: 6,
        filter: ["==", ["get", "class"], "town"],
        layout: { "text-field": OSM_NAME, "text-font": FONT, "text-size": ["interpolate", ["linear"], ["zoom"], 4.5, 9, 10, 12],
          "symbol-sort-key": ["get", "rank"] },
        paint: { "text-color": "#9aa0a6", "text-halo-color": "#06080b", "text-halo-width": 1 } },
      { id: "trade-lines", type: "line", source: "trade-lines", layout: { visibility: "none", "line-cap": "round" }, paint: {
        "line-color": ["match", ["get", "dir"], "x", "#ffb000", "#4fc3f7"], "line-opacity": 0.75,
        "line-width": ["interpolate", ["linear"], ["get", "share"], 0, 0.8, 10, 3, 30, 6],
        "line-offset": ["interpolate", ["linear"], ["get", "share"], 0, 0.8, 10, 2, 30, 3.5] } },     // two lanes: out, in
      { id: "bases", type: "symbol", source: "bases", layout: { visibility: "none", "icon-image": ["concat", "flag-", ["get", "o2"]],
        "icon-size": ["interpolate", ["linear"], ["zoom"], 1, 0.45, 6, 0.8, 10, 1], "icon-padding": 1, "icon-ignore-placement": true,
        "icon-offset": ["coalesce", ["get", "fan"], ["literal", [0, 0]]],
        "text-field": ["step", ["zoom"], "", 7, ["get", "name"]], "text-font": FONT, "text-size": 10, "text-anchor": "top",
        "text-offset": [0, 1], "text-optional": true, "text-max-width": 10 },     // its name when near, as Atlynx
        paint: { "text-color": "#e6e6e6", "text-halo-color": "#06080b", "text-halo-width": 1.2 } },   // flags collide: fewer when far, all when near
      // militia sites: a garrison a dot, a depot ringed white, a crossing a ring; only its area known: wide and faint
      { id: "sites", type: "circle", source: "sites", layout: { visibility: "none" }, paint: {     // zoom only at the top (MapLibre)
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 4, ["case", AREA, 9, ["==", ["get", "kind"], "depot"], 5.5, 4.5],
          9, ["case", AREA, 22, ["==", ["get", "kind"], "depot"], 5.5, 4.5]],
        "circle-color": "#f48fb1", "circle-opacity": ["case", ["==", ["get", "kind"], "crossing"], 0, AREA, 0.22, 0.95],
        "circle-stroke-color": "#f48fb1", "circle-stroke-width": ["case", ["==", ["get", "kind"], "crossing"], 2, AREA, 1, 0] } },
      { id: "sites-depot", type: "circle", source: "sites", filter: ["==", ["get", "kind"], "depot"], layout: { visibility: "none" },
        paint: { "circle-radius": 7.5, "circle-opacity": 0, "circle-stroke-color": "#ffffff", "circle-stroke-width": 1.5 } },
      { id: "labels", type: "symbol", source: "labels",
        // Natural Earth's label rank: the big countries named first, a micro-state only when near (no GUERNSEY at world zoom)
        filter: ["<=", ["get", "rk"], ["step", ["zoom"], 3, 2.5, 4, 3.5, 5, 4.5, 6, 5.5, 10]], layout: { "symbol-sort-key": ["get", "rk"], "text-field": ["get", "name"], "text-font": FONT, "text-size": ["interpolate", ["linear"], ["zoom"], 1, 9, 5, 13], "text-max-width": 7,
        "text-transform": "uppercase", "text-letter-spacing": 0.15 },
        paint: { "text-color": "#cfd3da", "text-halo-color": "#06080b", "text-halo-width": 1.2, "text-opacity": ["interpolate", ["linear"], ["zoom"], 1.5, 0, 2.2, 0.9] } },
      // last, so placed first: a zone's name wins a collision with a town's and the country's (Atlynx names the factions)
      { id: "areas-label", type: "symbol", source: "area-labels", minzoom: 2.5,   // a state's ground: named only when the place has a name of its own
        filter: ["all", ["any", ["!=", ["get", "kind"], "contested"], ["==", ["get", "src"], "deepstate"]],   // a grey zone: named
          ["any", ["==", ["get", "hmc"], null], ["!=", ["get", "src"], "wikipedia"]]],
        layout: { "text-field": ["coalesce", ["get", "label"], ["get", "name"]], "text-font": FONT, "text-size": ["interpolate", ["linear"], ["zoom"], 2.5, 9, 7, 12],
          "text-transform": "uppercase", "text-letter-spacing": 0.12, "text-max-width": 8, "text-padding": 4 },
        paint: { "text-color": "#ffe3d9", "text-halo-color": "#06080b", "text-halo-width": 1.3 } },
    ],
  };
}

const KIND = { held: "HELD", self: "SELF-RULED", contested: "CONTESTED", presence: "ACTIVE", buffer: "BUFFER ZONE" };

// how a kind names the country it lies in ("HELD FROM MALI": the owner asked "HELD from what")
const KIND_IN = { held: "HELD FROM", self: "SELF-RULED · CLAIMED BY", contested: "CONTESTED IN", presence: "ACTIVE IN", buffer: "BUFFER ZONE IN" };
// a zone's hover tip: [its holder, else its own name · UCDP's full name · the kind in words and whose ground it is].
// claimants come as an array (MapLibre keeps it) or a JSON string. Pure.
// a list property of a hovered feature: MapLibre hands an array, a stringified one or nothing. Pure.
export function asList(v) {
  if (Array.isArray(v)) return v;
  try { const x = JSON.parse(v ?? "[]"); return Array.isArray(x) ? x : []; } catch { return []; }
}
export function zoneTip(a, nodes = {}) {
  const claim = asList(a.claimants).map((c) => (nodes[c]?.name ?? c).toUpperCase()).join(" · ");
  const kind = KIND[a.kind] ?? a.kind?.toUpperCase();
  return [a.holder || a.name || (a.kind === "contested" ? "CONTESTED" : "SELF-RULED"), a.full || null,
    claim ? `${KIND_IN[a.kind] ?? `${kind} · IN`} ${claim}` : kind];
}
const UNIT = { presence: ["MUNICIPALITY", "MUNICIPALITIES"], ucdp: ["DISTRICT", "DISTRICTS"], town: ["TOWN", "TOWNS"] };
const towns = (a) => (a.towns ? `${a.towns} ${UNIT[a.src === "ucdp" ? "ucdp" : a.kind === "presence" ? "presence" : "town"][a.towns > 1 ? 1 : 0]}` : "");
const CARD_ROWS = 8;                       // a list's rows on the card: a display limit, the rest counted

// The card on the cursor's country: what the shown view is about, one line a fact (the whole line on hover). Pure.
// the great-circle path between two [lon, lat] (n segments), longitudes unwrapped so it never jumps across the map
function arc(a, b, n = 32) {
  const r = Math.PI / 180, v = ([l, q]) => [Math.cos(q * r) * Math.cos(l * r), Math.cos(q * r) * Math.sin(l * r), Math.sin(q * r)];
  const A = v(a), B = v(b), d = Math.acos(Math.min(1, A[0] * B[0] + A[1] * B[1] + A[2] * B[2]));
  if (d < 1e-6) return [a, b];
  const out = [];
  for (let i = 0; i <= n; i++) {
    const s1 = Math.sin((1 - i / n) * d) / Math.sin(d), s2 = Math.sin((i / n) * d) / Math.sin(d);
    const [x, y, z] = [0, 1, 2].map((k) => s1 * A[k] + s2 * B[k]);
    const lon = Math.atan2(y, x) / r, prev = out[i - 1]?.[0];
    out.push([prev === undefined ? lon : lon + 360 * Math.round((prev - lon) / 360), Math.atan2(z, Math.hypot(x, y)) / r]);
  }
  return out;
}

const km = (a, b) => {
  const r = Math.PI / 180, h = Math.sin((b[1] - a[1]) * r / 2) ** 2 + Math.cos(a[1] * r) * Math.cos(b[1] * r) * Math.sin((b[0] - a[0]) * r / 2) ** 2;
  return 12742 * Math.asin(Math.min(1, Math.sqrt(h)));
};
const LAND = 2;      // a km overland weighs two at sea: a country ships from the coast near it (not Alaska for Kansas)
const DETOUR = 4;    // a sea way over 4× the straight distance goes overland (Germany–Italy; Germany–China, ~2.7×, by sea)

// every lane end's shortest way from `cur`'s coast (Dijkstra on the served lanes, a binary heap). Pure.
export function seaTree(net, cur, here) {
  const n = net.nodes.length, dist = new Float64Array(n).fill(Infinity), via = new Int32Array(n).fill(-1), h = [];
  if (!net.out) {
    net.out = Array.from({ length: n }, () => []);
    net.edges.forEach(([a, b], e) => { net.out[a].push(e); net.out[b].push(e); });
  }
  const push = (d, v) => {
    h.push([d, v]);
    for (let i = h.length - 1, q; i > 0 && h[q = (i - 1) >> 1][0] > h[i][0]; i = q) [h[q], h[i]] = [h[i], h[q]];
  };
  const pop = () => {
    const top = h[0], last = h.pop();
    if (h.length) {
      h[0] = last;
      for (let i = 0; ;) {
        const l = 2 * i + 1, r = l + 1;
        let m = i;
        if (l < h.length && h[l][0] < h[m][0]) m = l;
        if (r < h.length && h[r][0] < h[m][0]) m = r;
        if (m === i) break;
        [h[m], h[i]] = [h[i], h[m]];
        i = m;
      }
    }
    return top;
  };
  for (const v of net.coast?.[cur] ?? []) {
    const d = LAND * km(here, net.nodes[v]);
    if (d < dist[v]) { dist[v] = d; push(d, v); }
  }
  while (h.length) {
    const [d, v] = pop();
    if (d > dist[v]) continue;
    for (const e of net.out[v]) {
      const [a, b, k] = net.edges[e], w = a === v ? b : a;
      if (d + k < dist[w]) { dist[w] = d + k; via[w] = e; push(d + k, w); }
    }
  }
  return { dist, via };
}

// the sea way from the tree's country to `there` (a partner's point): its coast end nearest all told, the lanes back
// from it; [coordinates, passages] or null. Pure.
function seaWay(net, tree, partner, here, there) {
  let best = -1, bd = Infinity;
  for (const v of net.coast?.[partner] ?? []) {
    const d = tree.dist[v] + LAND * km(net.nodes[v], there);
    if (d < bd) { bd = d; best = v; }
  }
  if (best < 0 || bd > DETOUR * km(here, there)) return null;
  const legs = [], via = [];
  for (let v = best; tree.via[v] >= 0;) {
    const [a, b, , ps, cs] = net.edges[tree.via[v]];
    legs.push(b === v ? cs : [...cs].reverse());
    if (ps >= 0 && !via.includes(net.passages[ps])) via.unshift(net.passages[ps]);
    v = a === v ? b : a;
  }
  const line = [here, ...legs.reverse().flat(), there], out = [];
  for (const [lon, lat] of line) {          // longitudes unwrapped: the Pacific crossed, not the map
    const prev = out.at(-1)?.[0];
    out.push([prev === undefined ? lon : lon + 360 * Math.round((prev - lon) / 360), lat]);
  }
  return [out, via];
}

// TRADE's lines: from `cur` to its top markets (exports) and suppliers (imports), each a share of its goods trade —
// along the sea lanes (`net`, served) unless the partner is a land neighbour or none is given (a great circle).
// Pure: GeoJSON lines {dir: "x" | "m", partner, share, via}; an import line runs from the partner (offset lanes).
export function tradeLines(cur, nodes, trade, top = 10, net = null) {
  const at = (q) => (nodes?.[q] ? [nodes[q].lon, nodes[q].lat] : null), here = at(cur), t = trade?.[cur];
  if (!here || !t) return { type: "FeatureCollection", features: [] };
  const tree = net?.nodes ? seaTree(net, cur, here) : null;
  const features = ["x", "m"].flatMap((dir) => Object.entries(t[dir] ?? {}).filter(([q]) => q !== cur && at(q))
    .sort((a, b) => b[1] - a[1]).slice(0, top)
    .map(([q, share]) => {
      const sea = tree && !(net.adj?.[cur] ?? []).includes(q) ? seaWay(net, tree, q, here, at(q)) : null;
      const line = sea ? sea[0] : arc(here, at(q));
      return { type: "Feature", properties: { dir, partner: q, share, via: sea ? (sea[1].join(" · ") || "OPEN SEA") : "OVERLAND" },
        geometry: { type: "LineString", coordinates: dir === "x" ? line : [...line].reverse() } };
    }));
  return { type: "FeatureCollection", features };
}

export function cardHtml(iso, n, view, p = {}, bases = []) {
  if (!n) return "";
  // nothing to say (NONE, NOTHING …): no line
  const row = (k, v) => (v === null || v === undefined || v === "" || /^(NONE|NOTHING)\b/.test(v) ? "" : `<div class="kv" title="${esc(`${k} · ${v}`)}"><span>${esc(k)}</span><b>${esc(v)}</b></div>`);
  const head = (t) => `<h5>${esc(t)}</h5>`;
  const list = (xs, f) => xs.slice(0, CARD_ROWS).map(f).join("") + (xs.length > CARD_ROWS ? `<div class="kv"><span>+${xs.length - CARD_ROWS} MORE</span></div>` : "");
  const num = (v) => (v == null ? null : v.toLocaleString("en-US"));
  const name = (q) => p.nodes?.[q]?.name ?? q;
  const span = (lo, hi, pre = "") => (lo == null ? null : lo === hi ? `${pre}${lo} %` : `${pre}${lo}–${hi} %`);
  const war = n.war ? (n.war === 2 ? "WAR · 1,000+/YR" : "MINOR · <1,000/YR") : "NONE";
  const grouped = (xs, f) => Object.values(xs.reduce((o, a) => { const [k, v] = f(a); (o[`${k}|${v}`] ??= [k, v, 0])[2] += 1; return o; }, {}))
    .map(([k, v, c]) => row(c > 1 ? `${k} ×${c}` : k, v));
  const edges = (p.edges ?? []);
  let body;
  switch (view) {
    case "CONTROL": {
      const mine = (p.areas ?? []).filter((a) => a.claimants?.includes(iso) && (a.state ?? a.holder) !== iso && a.kind !== "buffer");
      const buffers = (p.areas ?? []).filter((a) => a.kind === "buffer" && a.claimants?.includes(iso));
      const on = mine.filter((a) => a.kind !== "presence"), active = mine.filter((a) => a.kind === "presence");
      const its = (p.areas ?? []).filter((a) => (a.state ?? a.holder) === iso);
      const hosted = Object.entries(n.bi ?? {}).sort((a, b) => b[1] - a[1]);
      const shared = bases.filter((b) => (b.partners ?? []).includes(iso));     // another's base it serves in (KFOR, EU missions)
      const zones = grouped(on, (a) => [a.label ?? a.name ?? name(a.holder),
        a.towns ? towns(a) : a.kind === "held" && a.state && a.state !== iso ? `BY ${a.state}` : KIND[a.kind]]);   // ELN is no state
      body = row(`ARMED CONFLICT ${p.acd_year ?? ""}`.trim(), war) + reachRows(reachOf(p.reach, iso), name)
        + (n.ms ? head("MILITIA SITES · BY GROUP") + list(n.ms, ([g, c]) => row(g, `${c} ${c > 1 ? "SITES" : "SITE"}`)) : "")
        + (zones.length ? head("GROUND IT DOES NOT HOLD") + list(zones, (r) => r) : "")
        + (buffers.length ? head("ON ITS SOIL") + list(buffers, (a) => row(a.label ?? a.name ?? "?", KIND.buffer)) : "")
        + (active.length ? head("ARMED GROUPS ACTIVE") + list(grouped(active, (a) => [a.label ?? a.name ?? "?", towns(a) || KIND.presence]), (r) => r)
          + row(active[0].rev?.split(" ")[0] ?? "", active[0].rev?.replace(/^\S+ /, "") ?? "") : "")
        + (its.length ? head("IT HOLDS, OTHERS CLAIM") + list(grouped(its, (a) => [a.label ?? a.name ?? "?", `CLAIMED BY ${(a.claimants ?? []).join(" ")}`]), (r) => r) : "")
        + (hosted.length ? head("FOREIGN BASES HERE") + list(hosted, ([op, c]) => row(name(op), `${c} ${c > 1 ? "SITES" : "SITE"}`)) : "")
        + (n.bo ? row("ITS BASES ABROAD · OVERSEAS", `${n.bo} ${n.bo > 1 ? "SITES" : "SITE"}`) : "")
        + (shared.length ? head("SHARED, AS A PARTNER · WHERE · RUN BY") + list(shared, (b) => row(b.name, `${b.host} · ${String(b.op).replace("@", "")}`))
          : n.bs ? row("SHARED, AS A PARTNER", `${n.bs} ${n.bs > 1 ? "SITES" : "SITE"}`) : "");
      break;
    }
    case "BLOCS":
      body = row("CAMP", n.align) + (n.blocs?.length ? head("MEMBER OF") + list(n.blocs, (b) => row(b, p.blocs?.[b]?.[0] ?? "")) : row("MEMBER OF", "NONE LISTED"));
      break;
    case "WAR": {
      const foes = edges.filter((e) => e[2] === "war" && (e[0] === iso || e[1] === iso)).map((e) => (e[0] === iso ? e[1] : e[0]));
      const backers = edges.filter((e) => e[2] !== "war" && e[1] === iso).map((e) => e[0]);
      const backs = edges.filter((e) => e[2] !== "war" && e[0] === iso).map((e) => e[1]);
      const uniq = (xs) => [...new Set(xs)].join(" ");
      body = row(`ARMED CONFLICT ${p.acd_year ?? ""}`.trim(), war) + row("DEATHS THIS YEAR", num(n.deaths))
        + row("LAST 90 DAYS", num(n.d90)) + row("FIGHTING", uniq(foes) || null) + row("BACKED BY", uniq(backers) || null)
        + row("MULTINATIONAL FORCE", n.mf ? `${n.mf} STATES` : null)
        + row("BACKS", uniq(backs) || null);
      break;
    }
    case "TENSION":
      body = row("GEOPOLITICAL RISK", n.gpr != null ? `${Math.round(n.gpr)} %ILE OF ITS PAST` : "NOT AMONG GPR'S 44 COUNTRIES")
        + row("DEATHS THIS YEAR", num(n.deaths));
      break;
    case "SANCTIONS":
      body = (n.regimes?.length ? head(`EU REGIMES · ${n.regimes.length}`) + list(n.regimes, (r) => `<div class="line" title="${esc(r)}">${esc(r)}</div>`) : "")
        + (n.us?.length ? head(`US OFAC PROGRAMS · ${n.us.length}`) + list(n.us, ([t, k]) => row(t, `${num(k)} LISTED`)) : "");
      break;
    case "TARIFFS":
      body = n.tar ? row("US HEADINGS NAMING IT", n.tar[0]) + row("DUTY ADDED", span(n.tar[1], n.tar[2], "+")) + row("FLAT DUTY", span(n.tar[3], n.tar[4]))
        + `<div class="line dim">IN FORCE, SUPERSEDED OR SCHEDULED: NO ONE RATE</div>` : row("US HEADINGS NAMING IT", "NONE");
      break;
    case "TRADE WAR":
      body = (n.tw?.[0] || n.tw?.[1] ? head(`WTO TRADE DEFENCE SINCE ${p.defence_since ?? 1995}`) : "") + row("MEASURES ON ITS GOODS", num(n.tw?.[0]) ?? "NONE")
        + list(n.twho ?? [], ([q, k]) => row(`  BY ${name(q)}`, num(k)))
        + row(n.tweu ? "BY THE EU (FOR IT)" : "ITS OWN MEASURES", num(n.tw?.[1]) ?? "NONE")
        + (n.ret ? head("RETALIATION VS US TARIFFS") + row("IN FORCE", `${n.ret[0]} OF ${n.ret[1]} LISTED`) : "");
      break;
    case "TRADE": case "SHIPPING":
      body = (view === "SHIPPING" && n.ports?.length ? head("BUSIEST PORTS · VESSELS (PORTWATCH)") + list(n.ports, ([q, v]) => row(q, v.toLocaleString("en"))) : "")
        + (n.tx?.length ? head(`EXPORTS ${n.ty ?? ""} · TOP MARKETS`) + list(n.tx, ([q, v]) => row(name(q), `${v.toFixed(1)} %`))
        + head("IMPORTS · TOP SUPPLIERS") + list(n.tm ?? [], ([q, v]) => row(name(q), `${v.toFixed(1)} %`)) : row("UN COMTRADE", "NOTHING REPORTED"));
      break;
    case "MINERALS":
      body = n.min?.length ? head(`SHARE OF WORLD OUTPUT ${p.mineral_year ?? ""} · RANK`) + list(n.min, ([i, v, r]) => row(p.mineral_names?.[i] ?? "?", `${v.toFixed(1)} % · #${r}`))
        : row("WORLD MINING DATA", "NO LISTED OUTPUT");
      break;
    case "ENERGY":
      body = (n.pl || n.lt ? head("RUNS THROUGH IT · OPERATING") + row("OIL · GAS PIPELINES", `${n.pl?.[0] ?? 0} · ${n.pl?.[1] ?? 0}`)
        + row("LNG TERMINALS EXPORT · IMPORT", `${n.lt?.[0] ?? 0} · ${n.lt?.[1] ?? 0}`) : "")
        + (n.en ? head("POWER CAPACITY · WRI, DATA TO 2019") + row("TOTAL", `${n.en[1]} GW`) + row("FOSSIL (COAL GAS OIL)", `${n.en[0]} %`)
        + head("BY FUEL") + list(n.en[2], ([f, gw]) => row(f, `${gw} GW`)) : row("WRI POWER PLANTS", "NONE LISTED"));
      break;
    case "EXPOSURE":
      body = row("HELD", n.held != null ? `${n.held.toFixed(1)} % OF YOUR BOOK` : "NOTHING")
        + list(n.hp ?? [], ([nm, pct, there]) => row(nm, `${pct.toFixed(1)} %`)   // a fund looked through: what of it lies here
          + (there != null ? `<div class="kv note"><span>↳ ETF · ${there.toFixed(1)} % OF IT IS IN ${esc((n.name ?? iso).toUpperCase())}</span></div>` : ""))
        + row("STOCKS HERE", n.univ ? `${n.univ} · ENTER LISTS THEM` : "NONE");
      break;
    default:
      body = row("ARMED CONFLICT", war);
  }
  const sub = [n.sov ? `TERRITORY OF ${name(n.sov).toUpperCase()}` : "", n.align && n.align !== "NONE" ? `${n.align} CAMP` : "",
    ...(n.blocs ?? [])].filter(Boolean).join(" · ");
  return `<h4>${esc(n.name)} <i>${esc(iso)}</i></h4>${sub ? `<div class="sub">${esc(sub)}</div>` : ""}`
    + body;
}

// a view's own legend rows [label, colour, probe]: the probe names what must be drawn in view for the row to show
function legendExtra(view) {
  return { CONTROL: [["CLAIM LINE (DASHED)", "#e8eaed", "claimline"], ["FRONT · AT WAR", "#ff3d3d", "front"], ["ARMED GROUP · SELF-RULED", "#8e6c3a", "group"],
    ["ARMED GROUP ACTIVE (LIGHTER, DOTTED)", "active", "active"], ["CONTESTED · GREY ZONE", "hatch", "contested"], ["BUFFER ZONE", BUFFER, "buffer"],
    ["UNSETTLED SEA BORDER", CLAIM, "unsettled"], ["SEA BORDER (EEZ) · 200 NM LIMIT DASHED", SEA_LINE, "eez"], ["FLAG: WHOSE BASE (ITS OWN · ON ITS SOIL · SHARED)", "#0b0d10", "flag"]],
  WAR: [["DEATHS (CIRCLES, 1° CELLS)", "#ff6b5b", "deaths"], ["AT WAR WITH (CURSOR)", "#ff3d3d", "atwar"], ["BACKER", "#ffb000", "backer"]],
  SHIPPING: [["MORE THAN A YEAR AGO", "#00e676", "more"], ["FEWER", "#ff3d3d", "fewer"], ["SHIP DENSITY 2015–21", "#7fe6ff", "density"], ["PORT: CONTAINER", SHIP[0], "port:0"], ["BULK", SHIP[1], "port:1"], ["TANKER", SHIP[4], "port:4"]],
  TRADE: [["LINE: ITS EXPORTS TO", "#ffb000", "exports"], ["LINE: ITS IMPORTS FROM", "#4fc3f7", "imports"]],
  ENERGY: [["PIPELINE: OIL", PIPE.o, "pipe:o"], ["GAS", PIPE.g, "pipe:g"], ["NGL", PIPE.n, "pipe:n"], ["DASHED: BEING BUILT · PROPOSED", "#e8eaed", "planned"],
    ["LNG TERMINAL", LNG, "lng"], ["OIL EXPORT TERMINAL", OILT, "oilt"], ["PLANT: COAL", FUEL.Coal, "fuel:Coal"], ["GAS", FUEL.Gas, "fuel:Gas"], ["OIL", FUEL.Oil, "fuel:Oil"],
    ["NUCLEAR", FUEL.Nuclear, "fuel:Nuclear"], ["HYDRO", FUEL.Hydro, "fuel:Hydro"], ["WIND · SOLAR", FUEL.Wind, ["fuel:Wind", "fuel:Solar"]]] }[view] ?? [];
}

// rows whose probe (a key, or keys any of which will do) was seen drawn; a row without one always (the owner: "legend
// features that are not on display should be removed"). Pure.
export function legendRows(rows, seen) {
  return rows.filter(([, , k]) => !k || [k].flat().some((x) => seen.has(x)));
}

// the legend keys one drawn feature stands for: its layer, its properties, the picked country, the land's colour by
// iso. Pure.
export function featureKeys(id, p, iso = null, landOf = () => null, zoneOf = () => null) {
  switch (id) {
    case "land": return [`c:${landOf(p.iso)}`];
    case "areas-fill": return [p.kind === "buffer" ? "buffer" : p.hmc == null && p.fc != null && p.kind !== "presence" ? "group" : null,
      iso && p.state === iso && p.kind === "held" ? "beyond" : null, (p.fc != null && zoneOf(p.org ?? p.holder ?? p.name)) ? `c:${zoneOf(p.org ?? p.holder ?? p.name)}` : null].filter(Boolean);
    case "sites": return [`site:${p.kind}`, ...(p.area ? ["site-area"] : [])];
    case "areas-pattern": return ["contested"];
    case "active-dots": return ["active"];
    case "claim-hatch": return ["claim"];
    case "areas-line": case "claims-line": return ["claimline"];
    case "fronts": return ["front"];
    case "eez": return [p.k === "d" ? "unsettled" : "eez"];
    case "bases": return ["flag"];
    case "cells": return ["deaths"];
    case "edges": return [p.kind === "war" ? "atwar" : "backer"];
    case "chokes": return [typeof p.chg === "number" && p.chg >= 0 ? "more" : "fewer"];
    case "ports": return [`port:${p.k}`];
    case "trade-lines": return [p.dir === "x" ? "exports" : "imports"];
    case "pipes": return [`pipe:${p.f === "o" || p.f === "g" ? p.f : "n"}`];
    case "pipes-plan": return [`pipe:${p.f === "o" || p.f === "g" ? p.f : "n"}`, "planned"];
    case "energy-pts": return [p.k === "lng" ? "lng" : "oilt"];
    case "plants": return [`fuel:${p.fuel}`];
    default: return [];
  }
}

const LEGEND_LAYERS = ["land", "areas-fill", "areas-pattern", "active-dots", "claim-hatch", "areas-line", "claims-line", "fronts", "eez", "bases",
  "cells", "edges", "chokes", "ports", "trade-lines", "pipes", "pipes-plan", "energy-pts", "plants", "sites"];

function legendHtml(rows) {
  const sw = (c) => (c.startsWith("claim:") ? `class="pat claim" style="--c:${c.slice(6)}"`      // hatched in a colour
    : c.startsWith("#") || c.startsWith("rgb") ? `style="background:${c}"` : `class="pat ${c}"`);
  return rows.map(([k, c]) => `<span><i ${sw(c)}></i>${esc(k)}</span>`).join("");
}

// the legend as drawn now: every shown layer's features in view → keys (once the map is idle, and on each paint)
function showLegend(m) {
  if (!m.rows || !m.map.loaded()) return;
  const map = m.map, on = (id) => map.getLayer(id) && map.getLayoutProperty(id, "visibility") !== "none", seen = new Set();
  for (const ft of map.queryRenderedFeatures({ layers: LEGEND_LAYERS.filter((id) => on(id) && !(id === "areas-fill" && m.zonesBare)) })) {   // zones see-through: no fill colour drawn
    for (const k of featureKeys(ft.layer.id, ft.properties, m.rowsIso, m.landOf, m.zoneOf)) seen.add(k);
  }
  if (on("density")) seen.add("density");      // an image: no features to ask
  const html = legendHtml(legendRows(m.rows, seen));
  if (html !== m.legendShown) m.legend.innerHTML = m.legendShown = html;
}

function paint(m, p, view, iso) {
  const map = m.map;
  const { fill, legend } = viewPaint(view, p.nodes, view === "TRADE WAR" ? m.defence : m.trade, iso);
  const reach = m.reach ?? p.reach;
  const f = view === "CONTROL" ? focus(iso, p.nodes, p.ties, m.mc, reach) : null;
  const gfc = view === "CONTROL" && !f && m.group ? (m.areasFc?.features ?? []).find((x) => x.properties.fc != null
    && (x.properties.org ?? x.properties.holder ?? x.properties.name) === m.group)?.properties : null;
  const gf = view === "CONTROL" && !f && m.group                    // a picked group: its backer's palette
    ? groupFocus(m.group, p.nodes, reach, m.mc, FACTION[(gfc?.fc ?? 0) % FACTION.length]) : null;
  const rk = f ? Object.keys(f.zones) : [];
  const world = view === "CONTROL" && !f && !gf, pal = world ? WORLD_MC : MC;    // no country: every one in its colour, no lines
  const groups = f ? groupsOn(m.areasFc, iso) : [];
  const besideC = besideGroups(f ?? gf, iso, m.areasFc, m.mc, m.dark && view === "CONTROL"), beside = Object.keys(besideC);
  const nd = (c) => (m.dark && c === NODATA ? DARK_LAND : c);       // no data: the dark land, not a grey on the slate sea
  const night = m.dark && view === "CONTROL";
  map.setPaintProperty("land", "fill-color", fill ? matchExpr(Object.fromEntries(Object.entries(fill).map(([k, c]) => [k, nd(c)])), nd(NODATA))
    : night ? (f ? matchExpr({ ...f.rfill, [iso]: f.accent }, DARK_LAND) : gf ? matchExpr(gf.fill, DARK_LAND) : DARK_LAND)
    : f ? matchExpr(f.fill, controlColour()) : gf ? matchExpr(gf.fill, controlColour()) : controlColour(pal));
  const zf = f && zoneFill(MC_HELD, factionsBeside(f.accent));
  map.setPaintProperty("areas-fill", "fill-color", f ? ["case", ["all", ["==", ["get", "state"], iso], ["==", ["get", "kind"], "held"]], f.held,
    rk.length || beside.length ? ["match", GKEY, ...Object.entries({ ...besideC, ...f.zones }).flat(), zf] : zf]
    : gf ? ["match", GKEY, ...Object.entries({ ...besideC, ...gf.zones }).flat(), zoneFill(pal)] : zoneFill(pal));
  // WAR: every country in the deaths' colour, zones as lines (still hovered, picked); DARK: no colour but a picked
  // country's own zones
  map.setPaintProperty("areas-fill", "fill-opacity", view === "WAR" || m.sat || (night && world) ? 0
    : night ? ["case", mine(iso, groups), ZONE_OPACITY(true), ...reached(rk), ...besides(beside), 0] : zoneOpacity(m.sat, f ? iso : null, groups, rk, beside));
  m.data = Boolean(fill);                       // a view whose colours are its data keeps them thin over the imagery
  map.setPaintProperty("land", "fill-opacity", landOpacity(m));
  if (map.getLayer("claim-hatch")) {
    map.setFilter("claim-hatch", f ? ["all", ZONE, ["!=", ["get", "kind"], "presence"], ["!=", ["get", "state"], iso],   // active ≠ held
      ["any", ["in", iso, ["to-string", ["get", "claimants"]]], groupIn(groups)]] : ["==", ["get", "kind"], "-"]);
    map.updateImage("claim", pattern("stripes", f ? f.accent : "#ffffff"));
  }
  // ACTIVE ground dotted, so it never reads as held whatever its group's colour beside the country's (a picked
  // country: its own groups only — others' are faint)
  if (map.getLayer("active-dots")) map.setFilter("active-dots", ["all", ["==", ["get", "kind"], "presence"], ...(f ? [mine(iso, groups)] : [])]);
  for (const [id, base] of Object.entries(LINES)) {
    if (map.getLayer(id)) map.setFilter(id, f ? ["all", base, mine(iso, groups)] : world && !night && id === "areas-line" ? NEVER : base);
  }
  // a picked armed group: all its pieces outlined and full, every other zone faint
  const g = m.group && (view === "CONTROL" || view === "WAR") ? ["any", ["all", ["!=", ["get", "fc"], null], ["==", GKEY, m.group]],
    ["all", ["==", ["get", "kind"], "contested"], ["in", ["get", "name"], ["literal", contestedBy(m.areasFc, m.group).map((q) => q.name)]]]] : null;
  map.setFilter("group-line", g ?? NEVER);
  if (g && !m.sat) map.setPaintProperty("areas-fill", "fill-opacity", ["case", g, 0.9, ...reached(gf ? Object.keys(gf.zones) : []),
    ...besides(beside), ["!=", ["get", "hmc"], null], 1, 0.22]);
  map.setFilter("fronts", f ? lineOf(iso) : world || gf ? NEVER : null);
  for (const id of ["claims-line", "claims-label"]) map.setFilter(id, f ? ["==", ["get", "by"], iso] : NEVER);   // a claim at sea: its claimant's
  // its bases abroad and the bases on its soil, every one drawn (WAR: every base, colliding: fewer when far)
  map.setFilter("bases", f ? ["any", ["==", ["get", "op"], iso], ["==", ["get", "host"], iso],     // its, on it, shared by it
    ["in", iso, ["to-string", ["get", "partners"]]]] : null);
  map.setLayoutProperty("bases", "icon-allow-overlap", !!f);
  const show = (id, on) => map.getLayer(id) && map.setLayoutProperty(id, "visibility", on ? "visible" : "none");   // density: once loaded
  for (const id of ["areas-fill", "areas-edge", "areas-line", "fronts", "areas-label", "selected-held", "claims-line", "claims-label"]) show(id, view === "CONTROL" || view === "WAR");
  for (const id of ["areas-pattern", "active-dots", "claim-hatch"]) show(id, view === "CONTROL");     // patterns are fills too
  show("eez", view === "CONTROL" && m.eezOn);                                                       // seas are CONTROL's, if wanted
  for (const id of ["cells", "cells-glow", "edges"]) show(id, view === "WAR");
  show("bases", view === "WAR" || (view === "CONTROL" && !!f));     // the whole world: no flags (a few colliding said nothing)
  // the militia sites: with the state backing them or the one they stand in picked, in the backer's colour
  const st = m.sites && f && [m.sites.by, m.sites.in].includes(iso);
  for (const id of ["sites", "sites-depot"]) show(id, st);
  if (st) for (const k of ["circle-color", "circle-stroke-color"]) map.setPaintProperty("sites", k, ACCENT[(m.mc?.[m.sites.by] ?? 0) % ACCENT.length]);
  show("trade-lines", view === "TRADE");
  for (const id of ["plants", "pipes", "pipes-plan", "energy-pts"]) show(id, view === "ENERGY");
  show("ports", view === "SHIPPING");
  show("density", view === "SHIPPING");
  if (view === "TRADE") map.getSource("trade-lines")?.setData(tradeLines(iso, p.nodes, m.trade, 10, m.sea));
  for (const id of ["chokes", "chokes-label"]) show(id, view === "SHIPPING");
  // the land's colour by iso as painted above, for the rows that name a colour (a tie, a camp, NO DATA)
  m.landOf = fill ? (i) => fill[i] ?? NODATA : night ? (i) => (f && i === iso ? f.accent : f?.rfill[i] ?? gf?.fill[i] ?? DARK_LAND)
    : f ? (i) => f.fill[i] : gf ? (i) => gf.fill[i] ?? null : () => null;
  m.zoneOf = f ? (k) => f.zones[k] ?? null : gf ? (k) => gf.zones[k] ?? null : () => null;
  // the hover tip's word for a country: the legend row its colour stands for
  m.wordOf = (i) => (f ?? gf)?.label[i] ?? (view === "BLOCS" ? p.nodes[i]?.align ?? null : null);
  m.rowsIso = f ? iso : null;
  m.zonesBare = view === "WAR" || m.sat || (night && world);
  m.rows = [...(gf ? [[(gfc?.label ?? m.group).toUpperCase(), gf.colour, "group"],
    ...gf.reach.map(([w, c, k]) => [`${w} · ${k}`, c, `c:${c}`])] : f ? [[(p.nodes[iso]?.name ?? iso).toUpperCase(), f.accent], ["ITS GROUND BEYOND ITS BORDER", f.held, "beyond"], ["ITS CLAIM, HELD BY ANOTHER", `claim:${f.accent}`, "claim"],
    ...f.reach.map(([w, c, k]) => [`${w} · ${k}`, c, `c:${c}`]),
    ...(st ? [["MILITIA SITE", ACCENT[(m.mc?.[m.sites.by] ?? 0) % ACCENT.length], "site:garrison"], ["WEAPONS DEPOT (WHITE RING)", "#ffffff", "site:depot"],
      ["CROSSING (RING)", "ring", "site:crossing"], ["ONLY ITS AREA KNOWN (WIDE, FAINT)", "ring", "site-area"]] : []),
    ...f.ties.map(([t, name, c, k]) => [`${t === "MNNA" ? name : t} · ${k}`, c, `c:${c}`])]
    : legend.map(([k, c]) => [k, nd(c), view === "BLOCS" || c === NODATA ? `c:${c}` : null])), ...legendExtra(view)];   // a ramp's ends: the scale, kept
  showLegend(m);
}

const landOpacity = (m) => (!m.sat ? 0.92 : m.data ? 0.22 : 0);

// the map's style: "colors" (every country in its colour), "night" (DARK: black land, slate sea, lines) or "sat" (the
// imagery bare, a data view's colours thin over it)
function setStyle(m, s) {
  const map = m.map;
  if (!map.getLayer("sat")) return;
  m.sat = s === "sat";
  m.dark = s === "night";
  map.setLayoutProperty("sat", "visibility", m.sat ? "visible" : "none");
  map.setLayoutProperty("osm-water", "visibility", m.sat ? "none" : "visible");
  map.setPaintProperty("bg", "background-color", m.dark ? DARK_SEA : SEA);
  map.setPaintProperty("osm-water", "fill-color", m.dark ? DARK_SEA : SEA);
  map.setPaintProperty("land", "fill-opacity", landOpacity(m));
  if (m.p && m.pick) paint(m, m.p, m.pick, m.sel);
  else map.setPaintProperty("areas-fill", "fill-opacity", zoneOpacity(m.sat));
  for (const b of m.el.querySelectorAll(".sat-toggle")) b.classList.toggle("on", b.dataset.style === s);
}

// No country (the whole world in its colours) or the cursor's country again.
function free(m, on) {
  if (m.free === on && !m.group) return;
  m.group = null;
  m.free = on;
  if (m.p && m.ui) apply(m, m.p, m.ui);
}

// a picked country or group fills the view however small: Monaco (2 km²) needs ~z14, France ~z5 (fitBounds
// takes the lower of the two)
const FIT_MAX = 14;

function select(m, p, iso, fly) {
  m.map.setFilter("selected", ["any", ["==", ["get", "a"], iso ?? ""], ["==", ["get", "b"], iso ?? ""]]);
  m.map.setFilter("selected-held", ["all", ZONE, ["==", ["get", "state"], iso ?? ""]]);   // its border around the ground it holds
  m.map.setFilter("edges", ["any", ["==", ["get", "a"], iso ?? ""], ["==", ["get", "b"], iso ?? ""]]);
  const n = iso ? p.nodes?.[iso] : null;
  // no country: the view stays where it is (that region in the world's colours, as Atlynx)
  if (!n || !fly) return;
  frame(m, m.boxes?.[iso], n);
}

// the whole box in view, clear of the card; across the antimeridian (or no box): the node's label point
function frame(m, box, n = null, duration = 1600) {
  if (box && box[2] - box[0] < 180) {
    m.map.fitBounds([[box[0], box[1]], [box[2], box[3]]], { padding: { top: 50, bottom: 50, left: m.card.offsetWidth + 40, right: 70 }, maxZoom: FIT_MAX, duration, essential: true });
  } else if (n) m.map.flyTo({ center: [n.lon, n.lat], zoom: 2.4, speed: 1.2, curve: 1.6, essential: true });
}

// iso → [west, south, east, north] of its shapes. Pure.
function dot(r, ring) {          // a city's mark: white, a dark ring (the capital's larger)
  const n = Math.ceil(2 * (r + ring)) * 2, c = document.createElement("canvas");
  c.width = c.height = n;
  const g = c.getContext("2d");
  g.arc(n / 2, n / 2, 2 * r, 0, 2 * Math.PI);
  g.fillStyle = "#ffffff";
  g.fill();
  g.lineWidth = 2 * ring;
  g.strokeStyle = "#06080b";
  g.stroke();
  return g.getImageData(0, 0, n, n);
}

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
  WORLD ??= fetch("app/geo/land.json").then((r) => r.json());
  const el = document.createElement("div");
  el.className = "geomap";
  el.innerHTML = `<div class="mapbox"></div><div class="legend"></div><div class="card" hidden></div><div class="tip" hidden></div>`;
  const m = { wl: p.tiles_v ? "land" : undefined, el, card: el.querySelector(".card"), legend: el.querySelector(".legend"), tip: el.querySelector(".tip"), p, sel: null, pick: null, hover: null, areas: null };
  m.boxes = boxes(await WORLD);
  m.card.addEventListener("click", (e) => {        // a name in the card: look at it — the pick and its card stay
    const go = e.target.closest?.("a.go")?.dataset.go;
    if (!go) return;
    e.preventDefault();
    e.stopPropagation();
    frame(m, goBox(go, m.boxes, m.areasFc), m.p?.nodes?.[go], 1200);
  });
  m.mc = Object.fromEntries((await WORLD).features.map((f) => [f.properties.iso, f.properties.mc]));
  m.map = new ML.Map({ container: el.querySelector(".mapbox"), style: style(await WORLD, sourcesOf(p), p.tiles_v), center: [20, 25], zoom: 1.3,
    attributionControl: false, renderWorldCopies: true, dragRotate: false, maxPitch: 0 });
  m.map.addControl(new ML.NavigationControl({ showCompass: false }), "top-right");
  m.map.addControl(new ML.GlobeControl(), "top-right");
  m.map.addControl({                              // DARK · SATELLITE, remembered (Atlynx's map-style picker); again: colours
    onAdd() {
      const box = document.createElement("div");
      box.className = "maplibregl-ctrl maplibregl-ctrl-group";
      for (const [s, label, title] of [["night", "DRK", "DARK: LAND BLACK, ZONES AS LINES"], ["sat", "SAT", "SATELLITE"]]) {
        const b = document.createElement("button");
        b.type = "button"; b.className = "sat-toggle"; b.dataset.style = s; b.title = title; b.textContent = label;
        b.onclick = () => {
          const to = b.classList.contains("on") ? "colors" : s;
          try { localStorage.setItem(SAT_KEY, to); } catch { /* not remembered */ }
          setStyle(m, to);
        };
        box.append(b);
      }
      const sea = document.createElement("button");       // sea borders on / off, remembered
      try { m.eezOn = localStorage.getItem(EEZ_KEY) !== "off"; } catch { m.eezOn = true; }
      sea.type = "button"; sea.className = "sea-toggle"; sea.title = "SEA BORDERS ON / OFF"; sea.textContent = "EEZ";
      sea.classList.toggle("on", m.eezOn);
      sea.onclick = () => {
        m.eezOn = !m.eezOn;
        sea.classList.toggle("on", m.eezOn);
        try { localStorage.setItem(EEZ_KEY, m.eezOn ? "on" : "off"); } catch { /* not remembered */ }
        if (m.p && m.pick) paint(m, m.p, m.pick, m.sel);
      };
      box.append(sea);
      return box;
    }, onRemove() {},
  }, "top-right");
  m.map.on("idle", () => showLegend(m));
  m.ready = new Promise((res) => m.map.on("load", () => {   // the area patterns exist before the layer using them
    for (const k of ["stripes", "dots", "hatch"]) m.map.addImage(k, pattern(k), { pixelRatio: 2 });
    m.map.addImage("dot-capital", dot(5, 1.6), { pixelRatio: 2 });
    m.map.addImage("dot-city", dot(3.5, 1.2), { pixelRatio: 2 });
    m.map.addLayer({ id: "areas-pattern", type: "fill", source: "areas", filter: LINES["areas-pattern"],
      paint: { "fill-pattern": "hatch" } }, "areas-edge");
    m.map.addImage("claim", pattern("stripes", "#ffffff"), { pixelRatio: 2 });
    m.map.addLayer({ id: "claim-hatch", type: "fill", source: "areas", filter: ["==", ["get", "kind"], "-"],   // the cursor's claim, held by another
      paint: { "fill-pattern": "claim", "fill-opacity": 0.9 } }, "areas-edge");
    m.map.addLayer({ id: "active-dots", type: "fill", source: "areas", filter: ["==", ["get", "kind"], "presence"],
      paint: { "fill-pattern": "dots", "fill-opacity": 0.6 } }, "areas-edge");
    let s = "colors";
    try { s = localStorage.getItem(SAT_KEY) ?? "colors"; } catch { /* no storage: the colours */ }
    setStyle(m, s === "sat" || s === "night" ? s : "colors");        // an older "dark" = the colours
    res();
  }));
  m.map.on("mousemove", "land", (e) => {      // its name and what its colour stands for (the legend's word); a zone's tip wins
    const f = e.features?.[0];
    if (!f) return;
    const iso = f.properties?.iso, n = m.p?.nodes?.[iso], word = m.wordOf?.(iso);
    if (n) {
      m.tip.innerHTML = `<b>${esc(n.name ?? iso)}</b>` + (word ? `<span>${esc(word)}</span>` : "");
      m.tip.style.left = `${e.point.x + 14}px`;
      m.tip.style.top = `${e.point.y + 14}px`;
      m.tip.hidden = false;
    }
    if (f.id === m.hover) return;
    if (m.hover !== null) m.map.setFeatureState({ source: "world", sourceLayer: m.wl, id: m.hover }, { hover: false });
    m.hover = f.id;
    m.map.setFeatureState({ source: "world", sourceLayer: m.wl, id: f.id }, { hover: true });
    m.map.getCanvas().style.cursor = "pointer";
  });
  m.map.on("mouseleave", "land", () => {
    if (m.hover !== null) m.map.setFeatureState({ source: "world", sourceLayer: m.wl, id: m.hover }, { hover: false });
    m.hover = null;
    m.tip.hidden = true;
    m.map.getCanvas().style.cursor = "";
  });
  m.map.on("mousemove", "areas-fill", (e) => {   // who holds it, by which source, as of when
    const a = e.features?.[0]?.properties;
    if (!a) return;
    const [title, full, kind] = zoneTip(a, m.p?.nodes), word = m.wordOf?.(a.org ?? a.holder ?? a.name);   // + what its colour stands for
    m.tip.innerHTML = `<b>${esc(title)}</b>` + (full ? `<span>${esc(full)}</span>` : "") + `<span>${esc(kind)}</span>`
      + (word ? `<span>${esc(word)}</span>` : "");
    m.tip.style.left = `${e.point.x + 14}px`;
    m.tip.style.top = `${e.point.y + 14}px`;
    m.tip.hidden = false;
  });
  m.map.on("mouseleave", "areas-fill", () => { m.tip.hidden = true; });
  m.map.on("styleimagemissing", (e) => {       // a base's flag, drawn the first time it is asked for
    if (e.id.startsWith("flag-") && e.id.length > 5 && !m.map.hasImage(e.id))
      m.map.addImage(e.id, e.id.length === 7 ? flag(e.id.slice(5)) : badge(e.id.slice(5).replace("@", "")), { pixelRatio: 2 });
  });
  m.map.on("mousemove", "bases", (e) => {        // whose base, in which country, what the list says
    const b = e.features?.[0]?.properties;
    if (!b) return;
    const nm = (q) => m.p.nodes?.[q]?.name ?? q;
    const with_ = asList(b.partners);
    m.tip.innerHTML = `<b>${esc(b.name)}</b><span>${esc([`${nm(b.op)} IN ${nm(b.host)}`.toUpperCase(), b.staff].filter(Boolean).join(" · "))}</span>`
      + (with_.length ? `<span>${esc(`WITH ${with_.map(nm).join(", ")}`.toUpperCase())}</span>` : "") + `<small>${esc(b.note ?? "")}</small>`;
    m.tip.style.left = `${e.point.x + 14}px`;
    m.tip.style.top = `${e.point.y + 14}px`;
    m.tip.hidden = false;
  });
  m.map.on("mouseleave", "bases", () => { m.tip.hidden = true; });
  m.map.on("mousemove", "sites", (e) => {        // a militia site: its name, groups, kind, when last reported
    const t = e.features?.[0]?.properties;
    if (!t) return;
    m.tip.innerHTML = `<b>${esc(t.name)}</b><span>${esc(`${t.g} · ${t.kind}`.toUpperCase())}</span>`
      + `<small>${esc(`LAST REPORTED ${t.last}${t.area === true || t.area === "true" ? " · ONLY ITS AREA KNOWN" : ""}`)}</small>`;
    m.tip.style.left = `${e.point.x + 14}px`;
    m.tip.style.top = `${e.point.y + 14}px`;
    m.tip.hidden = false;
  });
  m.map.on("mouseleave", "sites", () => { m.tip.hidden = true; });
  m.map.on("mousemove", "ports", (e) => {        // a port: traffic, main ships, its country's sea trade, industries
    const t = e.features?.[0]?.properties;
    if (!t) return;
    m.tip.innerHTML = `<b>${esc(t.name)}</b><span>${esc(`${(m.p.nodes?.[t.iso]?.name ?? t.iso).toUpperCase()} · ${Number(t.n).toLocaleString("en")} VESSELS · MOSTLY ${t.kind}`)}</span>`
      + `<small>${esc(`${t.mi} % OF ITS COUNTRY'S SEA IMPORTS · ${t.mx} % OF EXPORTS${t.ind ? ` · ${t.ind.toUpperCase()}` : ""}`)}</small>`;
    m.tip.style.left = `${e.point.x + 14}px`;
    m.tip.style.top = `${e.point.y + 14}px`;
    m.tip.hidden = false;
  });
  m.map.on("mouseleave", "ports", () => { m.tip.hidden = true; });
  m.map.on("mousemove", "plants", (e) => {       // a plant: name, fuel, capacity, where
    const t = e.features?.[0]?.properties;
    if (!t) return;
    m.tip.innerHTML = `<b>${esc(t.name)}</b><span>${esc(`${t.fuel.toUpperCase()} · ${Number(t.mw).toLocaleString("en")} MW · ${(m.p.nodes?.[t.iso]?.name ?? t.iso).toUpperCase()}`)}</span>`;
    m.tip.style.left = `${e.point.x + 14}px`;
    m.tip.style.top = `${e.point.y + 14}px`;
    m.tip.hidden = false;
  });
  m.map.on("mouseleave", "plants", () => { m.tip.hidden = true; });
  const tipAt = (e, html) => {
    m.tip.innerHTML = html;
    m.tip.style.left = `${e.point.x + 14}px`;
    m.tip.style.top = `${e.point.y + 14}px`;
    m.tip.hidden = false;
  };
  for (const id of ["pipes", "pipes-plan"]) {
    m.map.on("mousemove", id, (e) => {           // a pipeline: what, how big, from where to where, whose
      const t = e.features?.[0]?.properties;
      if (!t) return;
      const num = (v) => (v == null || v === "" ? null : Number(String(v).replace(/,/g, "")).toLocaleString("en"));
      tipAt(e, `<b>${esc(t.n ?? "PIPELINE")}</b><span>${esc([PIPE_F[t.f], PIPE_S[t.s], t.cap && `${num(t.cap)} ${t.cu ?? ""}`.trim(),
        t.km && `${num(Math.round(Number(t.km)))} KM`, t.sy && `SINCE ${t.sy}`].filter(Boolean).join(" · "))}</span>`
        + (t.fr || t.to ? `<span>${esc(`${t.fr ?? "?"} → ${t.to ?? "?"}`)}</span>` : "") + (t.cc ? `<span>${esc(`THROUGH ${t.cc}`)}</span>` : "")
        + (t.ow ? `<small>${esc(`OWNERS: ${t.ow}`)}</small>` : ""));
    });
    m.map.on("mouseleave", id, () => { m.tip.hidden = true; });
  }
  m.map.on("mousemove", "eez", (e) => {          // a sea border: whose seas, what kind of line
    const t = e.features?.[0]?.properties;
    if (t) tipAt(e, `<b>${esc(t.k === "o" ? "200 NM LIMIT" : t.k === "d" ? "SEA BORDER · UNSETTLED" : "SEA BORDER")}</b>`
      + `<span>${esc([t.a, t.b].filter(Boolean).join(" · "))}</span><span>${esc((t.t ?? "").toUpperCase())}</span>`);
  });
  m.map.on("mouseleave", "eez", () => { m.tip.hidden = true; });
  m.map.on("mousemove", "energy-pts", (e) => {   // a terminal: LNG (export / import, Mt a year) or oil export
    const t = e.features?.[0]?.properties;
    if (!t) return;
    tipAt(e, t.k === "lng"
      ? `<b>${esc(t.n ?? "LNG TERMINAL")}</b><span>${esc([`LNG ${t.t === "e" ? "EXPORT" : "IMPORT"}`, PIPE_S[t.s] ?? t.s?.toUpperCase(),
        t.mt && `${t.mt} MT/YR`, t.cc].filter(Boolean).join(" · "))}</span>${t.ow ? `<small>${esc(`OWNERS: ${t.ow}`)}</small>` : ""}`
      : `<b>${esc(t.n ?? "OIL TERMINAL")}</b><span>${esc(["OIL EXPORT TERMINAL", t.s?.toUpperCase(), t.c, t.h && `HELD BY ${t.h}`].filter(Boolean).join(" · "))}</span>`);
  });
  m.map.on("mouseleave", "energy-pts", () => { m.tip.hidden = true; });
  m.map.on("mousemove", "trade-lines", (e) => {   // a trade line: who, which way, what share
    const t = e.features?.[0]?.properties, nm = (q) => m.p.nodes?.[q]?.name ?? q;
    if (!t) return;
    m.tip.innerHTML = `<b>${esc(t.dir === "x" ? `${nm(m.sel)} → ${nm(t.partner)}` : `${nm(t.partner)} → ${nm(m.sel)}`)}</b>`
      + `<span>${esc(`${Number(t.share).toFixed(1)} % OF ${m.sel}'S ${t.dir === "x" ? "EXPORTS" : "IMPORTS"} · ${m.trade?.[m.sel]?.y ?? ""}`)}</span>`
      + `<small>${esc(t.via === "OVERLAND" ? "OVERLAND (NEIGHBOUR, OR THE SEA WAY IS A DETOUR)" : `BY SEA · ${t.via}`)}</small>`;
    m.tip.style.left = `${e.point.x + 14}px`;
    m.tip.style.top = `${e.point.y + 14}px`;
    m.tip.hidden = false;
  });
  m.map.on("mouseleave", "trade-lines", () => { m.tip.hidden = true; });
  m.map.on("mousemove", "chokes", (e) => {      // a chokepoint: its traffic and what passes
    const c = e.features?.[0]?.properties;
    if (!c) return;
    m.tip.innerHTML = `<b>${esc(c.name)}</b><span>${esc(`${Number(c.day7).toFixed(1)} SHIPS/DAY · ${c.chg >= 0 ? "+" : ""}${Number(c.chg).toFixed(1)} % VS A YEAR AGO · TANKERS ${Math.round(c.tanker_share ?? 0)} %`)}</span><small>${esc(c.goods ?? "")}</small>`;
    m.tip.style.left = `${e.point.x + 14}px`;
    m.tip.style.top = `${e.point.y + 14}px`;
    m.tip.hidden = false;
  });
  m.map.on("mouseleave", "chokes", () => { m.tip.hidden = true; });
  m.map.on("click", (e) => {                 // a country: the cursor to it (it again: no country); the sea: no country
    const z = m.map.queryRenderedFeatures(e.point, { layers: ["areas-fill"] }).find((f) => f.properties.fc != null)?.properties;
    const key = z ? z.org ?? z.holder ?? z.name : null;
    if (key && m.ui) {                         // an armed group: it, all its pieces (it again: back)
      if (key === m.group) return free(m, m.free);
      m.group = key;
      m.free = true;
      apply(m, m.p, m.ui);
      frame(m, goBox(key, null, m.areasFc), null, 1200);
      return;
    }
    const iso = m.map.queryRenderedFeatures(e.point, { layers: ["land"] })[0]?.properties?.iso;
    if (!iso || !m.p.nodes?.[iso] || !m.ui) return free(m, true);
    if (iso === m.lastKey) return free(m, !m.free);
    m.ui.setCursor(m.p.follows, iso);
  });
  // the card ends above the legend, whose rows wrap with the width and the view
  new ResizeObserver(() => el.style.setProperty("--legend-h", `${m.legend.offsetHeight}px`)).observe(m.legend);
  new ResizeObserver(() => m.map.resize()).observe(el);
  return m;
}

const CREATING = new Map();                  // panel id → the newest call while its map loads: { holder, p, ui }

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
  const view = ui.pickOf(p) ?? p.pick, cur = ui.followKey(p);
  if (cur !== m.lastKey) { if (m.lastKey !== undefined) m.free = false; m.lastKey = cur; m.group = null; }   // the cursor moved: its country
  const iso = m.free ? null : cur;                 // free: no country, the whole world (opens so; the sea, ×, the country again)
  const head = m.el.closest(".panel")?.querySelector(":scope > .h > span");   // WORLD, not WORLD · UKR, with no country
  if (head) head.textContent = `${p.n}) ${String(p.title ?? "").replace(m.free ? " · {key}" : "{key}", m.free ? "" : cur ?? "—")}`;
  if (m.p !== p) {                             // a fresh payload: new data, same map
    const src = sourcesOf(p);
    for (const k of Object.keys(src)) m.map.getSource(k)?.setData(src[k]);
    m.p = p;
    m.pick = null;
    m.cardFor = null;
  }
  m.reach = withBacks(p.reach, p.nodes, m.areasFc);     // every state's backed breakaways in its reach
  loadOnce(m, "areas", p.areas_url, (fc) => {
    m.map.getSource("areas")?.setData(fc);
    m.areasFc = fc;
    m.reach = withBacks(m.p?.reach, m.p?.nodes, fc);
    if (m.pick) { paint(m, m.p, m.pick, m.sel); m.cardFor = null; }    // the zones' backers and groups need them
    if (m.pick) paint(m, m.p, m.pick, m.sel);       // a picked country's groups are known now
    const war = new Set((m.p.edges ?? []).filter((e) => e[2] === "war").flatMap(([a, b]) => [`${a} ${b}`, `${b} ${a}`]));
    m.map.getSource("fronts")?.setData({ type: "FeatureCollection",          // a front: only between two sides at war
      features: fc.features.filter((f) => f.properties.kind === "front" && war.has(`${f.properties.holder} ${f.properties.claimant}`)) });
    m.map.getSource("area-labels")?.setData({ type: "FeatureCollection", features: fc.features.filter((f) => f.properties.lp)
      .flatMap((f) => (f.properties.lps?.length ? f.properties.lps : [f.properties.lp])      // a grey zone: on each piece
        .map((c) => ({ type: "Feature", properties: f.properties, geometry: { type: "Point", coordinates: c } }))) });
  });
  if (view === "CONTROL" || view === "WAR") loadOnce(m, "flags", p.flags_url, (t) => addFlags(m, t));
  if (view === "CONTROL" || view === "WAR") loadOnce(m, "bases", p.bases_url, (b) => {
    const rows = b.bases ?? [], off = fan(rows);
    m.map.getSource("bases")?.setData(pts(rows, (r) => (off.get(r) ? { ...r, fan: off.get(r) } : r)));
    m.bases = rows;
    m.cardFor = null;                          // the card names the bases it shares
    apply(m, m.p, m.ui);
  });
  if (view === "CONTROL") loadOnce(m, "reach", p.reach_url, (r) => {     // the militia sites
    m.map.getSource("sites")?.setData(sitePoints(r));
    m.sites = r.rows?.length ? r : null;
    apply(m, m.p, m.ui);
  });
  loadOnce(m, "eez", p.eez_url, (t) => m.map.getSource("eez")?.setData(t));
  loadOnce(m, "cells", p.cells_url, (c) => m.map.getSource("cells")?.setData(pts(c.cells ?? [], (r) => ({ deaths: r[2], events: r[3], top: c.names?.[r[4]] ?? "" }))));
  if (view === "TRADE") loadOnce(m, "trade", p.trade_url, (t) => { m.trade = t; if (m.pick === "TRADE") paint(m, m.p, "TRADE", m.sel); });
  if (view === "SHIPPING") loadOnce(m, "density", p.density_url, (t) => {    // where ships sailed: one picture
    const W = 85.0511, corners = [[-180, W], [180, W], [180, -W], [-180, -W]];
    if (!t.png) return;
    if (m.map.getSource("density")) m.map.getSource("density").updateImage({ url: t.png, coordinates: corners });
    else {
      m.map.addSource("density", { type: "image", url: t.png, coordinates: corners });
      m.map.addLayer({ id: "density", type: "raster", source: "density", paint: { "raster-resampling": "linear", "raster-fade-duration": 0,     // 0.16° cells: a haze that fades as cells grow
          "raster-opacity": ["interpolate", ["linear"], ["zoom"], 2, 0.9, 4, 0.55, 6, 0.3] },
        layout: { visibility: m.pick === "SHIPPING" ? "visible" : "none" } }, "ports");
    }
  });
  if (view === "SHIPPING") loadOnce(m, "ports", p.ports_url, (t) => m.map.getSource("ports")?.setData(
    pts(t.ports ?? [], (r) => ({ n: r[2], name: r[3], iso: r[4], k: r[5], kind: t.types[r[5]], mi: r[6], mx: r[7], ind: r[8] }))));
  if (view === "ENERGY") loadOnce(m, "energy", p.energy_url, (t) => {
    m.map.getSource("pipes")?.setData(t.pipes);
    m.map.getSource("energypts")?.setData(t.points);
  });
  if (view === "ENERGY") loadOnce(m, "plants", p.plants_url, (t) => m.map.getSource("plants")?.setData(
    pts(t.plants ?? [], (r) => ({ fuel: t.fuels[r[2]], mw: r[3], name: r[4], iso: r[5] }))));
  if (view === "TRADE") loadOnce(m, "sea", p.sea_url, (t) => { m.sea = t; if (m.pick === "TRADE") paint(m, m.p, "TRADE", m.sel); });
  if (view === "TRADE WAR") loadOnce(m, "defence", p.defence_url, (t) => { m.defence = t; if (m.pick === "TRADE WAR") paint(m, m.p, "TRADE WAR", m.sel); });
  if (m.pick !== view || m.painted !== m.group || ((view === "TRADE" || view === "TRADE WAR" || view === "CONTROL") && m.sel !== iso)) {
    paint(m, p, view, iso); m.pick = view; m.painted = m.group;
  }
  const grp = view === "CONTROL" || view === "WAR" ? m.group : null;
  if (m.cardFor !== `${view}|${iso}|${grp}`) {        // the card follows the view and the cursor (before select: it pads by it)
    const n = iso ? p.nodes?.[iso] : null, html = grp ? groupCard(grp, m.areasFc, p.nodes, m.reach) : cardHtml(iso, n, view, { ...p, reach: m.reach }, m.bases);
    m.card.innerHTML = html + `<button type="button" class="close" title="NO COUNTRY: THE WHOLE WORLD">×</button>`;
    m.card.querySelector(".close").onclick = () => free(m, true);
    m.card.hidden = !html;
    m.cardFor = `${view}|${iso}|${grp}`;
  }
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
    mm.free = true;
    if (last.holder.isConnected) last.holder.replaceWith(mm.el);
    return apply(mm, last.p, last.ui);
  }).catch((e) => {
    const last = CREATING.get(p.id);
    CREATING.delete(p.id);
    if (last) last.holder.textContent = `MAP FAILED: ${e?.message ?? e}`;
  });
}
