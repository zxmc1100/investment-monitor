// uPlot line/marker chart. Uses the global `uPlot` from the vendored IIFE build.
import { esc } from "../dom.js";
import { fmt, fmtDate, timeTicks } from "../fmt.js";
import { chartModes, cutHorizon, defaultRange, expandAt, growthAnchor, HORIZON_MONTHS, lastValue, legendRest, legendValue, MODE_TITLES, normalize, rangeEnd, rangeStart, rebase, regrow, sliceFrom, valueAt, windowMwr, windowRoi } from "../ranges.js";

const PALETTE = ["#ffa028", "#4fc3f7", "#e040fb", "#00e676", "#ffeb3b", "#ff7043", "#9575cd", "#26a69a", "#bdbdbd"];
const ROLE = { primary: "#ffffff", buy: "#00e676", sell: "#ff3d3d" };
const AXIS_FMT = { eur: "eur:0", "eur+": "eur+:0", pct: "pct:0", "pct+": "pct+:0" };
const GAP_FMT = { eur: "eur+", "eur+": "eur+", pct: "pp+", "pct+": "pp+" };   // a gap between two lines: signed, % in points
const LEAD = { up: "#00e676", dn: "#ff3d3d", line: "#d0d0d0" };
const LEVEL = "#ffa028";                    // a price chart's average cost, dashed (tui panels.LEVEL)      // the gap pane's colours
const TAG_W = 56;     // the last-value tags' gutter on the right
// an axis read in whole units (AXIS_FMT's :0, the gap pane's) steps in whole units: a 2.5 step read +23 +20 +18 rounded
const WHOLE = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000, 20000, 25000, 50000, 100000];

const color = (s, i) => s.color ?? ROLE[s.role] ?? PALETTE[i % PALETTE.length];
const axis = () => ({ stroke: "#8a8a8a", grid: { stroke: "#1c1c1c", width: 1 }, ticks: { stroke: "#2b2b2b", width: 1 },
  font: '10px "SF Mono", ui-monospace, Menlo, monospace' });

// What a chart draws: its own x/series, or — following a table — the cursor row's block. A block
// without its own x shares the panel's x and adds the panel's series after its own (the cursor row's
// curve, then the comparisons every row shares), less those it `hide`s (a row that is one of them); its
// `note` says what the row lacks (NO CURVE FOR …, shown in the header); a row without a block, the shared lines alone
// (PORT's ROI chart on a row it has no line for, and in the public view, which drops every row's). An x sent as whole days (`xd`, common.day_steps:
// the first since the epoch, then each point's days after the one before) comes back as epoch seconds. Pure.
export function chartSource(p, key) {
  if (!p.follows) return withX(p);
  const blk = (p.series_by_key ?? {})[key] ?? (p.series?.length ? {} : null);
  if (!blk) return null;
  if (blk.x || blk.xd) return withX(blk);
  const hide = new Set(blk.hide ?? []);
  return { x: p.x, series: [...(blk.series ?? []), ...(p.series ?? []).filter((s) => !hide.has(s.name))], note: blk.note ?? null };
}

function withX(o) {
  if (!o.xd) return o;
  let d = 0;
  return { ...o, x: o.xd.map((s) => (d += s) * 86400) };
}

// Dashed vertical marks with a label (e.g. where a backtest's validation and test windows begin).
function drawMarks(u, xs, labels) {
  const { ctx } = u, { left, top, width, height } = u.bbox, px = devicePixelRatio || 1;
  ctx.save();
  ctx.strokeStyle = "#5a5a5a"; ctx.fillStyle = "#8a8a8a"; ctx.setLineDash([3 * px, 3 * px]);
  ctx.font = `${10 * px}px "SF Mono", ui-monospace, Menlo, monospace`;
  xs.forEach((t, i) => {
    const at = Math.round(u.valToPos(t, "x", true));
    if (at < left || at > left + width) return;
    ctx.beginPath(); ctx.moveTo(at, top); ctx.lineTo(at, top + height); ctx.stroke();
    ctx.fillText(labels?.[i] ?? "", at + 3 * px, top + 10 * px);
  });
  ctx.restore();
}

// uPlot's data, series options (after x) and bands for `series`: a line or markers as before, `dash` dotted;
// a band (kind "band": lo / hi) two invisible lines with the area between them filled in its colour, faint.
export function plotData(x, series, colorOf) {
  const data = [x], specs = [{}], bands = [];
  series.forEach((s, i) => {
    const c = colorOf(s, i);
    if (s.kind === "band") {
      data.push(s.lo, s.hi);
      specs.push({ label: `${s.name} lo`, stroke: "transparent", points: { show: false }, spanGaps: false },
                 { label: `${s.name} hi`, stroke: "transparent", points: { show: false }, spanGaps: false });
      bands.push({ series: [data.length - 1, data.length - 2], fill: `${c}26` });
      return;
    }
    data.push(s.y);
    specs.push({ label: s.name, stroke: c, width: ["primary", "book", "row"].includes(s.role) ? 1.8 : 1, spanGaps: false,
      ...(s.dash ? { dash: [4, 4] } : {}),
      ...(s.kind === "markers"
        ? { paths: () => null, points: { show: true, size: 6, fill: c, stroke: c } }
        : { points: { show: false } }) });
  });
  return { data, specs, bands };
}

// The point under a chart's cursor (SEC's price, DRAWDOWN … ; with a legend, nearestLine's): its date, the first line's value
// and, with `base` (SEC: the average cost), the P&L % the right axis reads. Pure (tui panels.draw_chart).
export function pointTip(lines, x, i, yfmt, base) {
  const v = i === null || i === undefined || !lines.length ? null : valueAt(lines[0].y, i);
  if (v === null || v === undefined) return null;
  return { v, date: fmtDate(new Date(x[i] * 1000).toISOString().slice(0, 10)), value: fmt(v, yfmt),
    pct: base ? fmt((v / base - 1) * 100, "pct+") : null };
}

// A trade marker's tip (common.price_chart's `trade`): what was done and at what, then what it did to the holding —
// shares held and average cost before → after (the cost's move in %), a sale's gain over the cost it sold — and, with
// the line's last price `now`, how the price moved since the trade. Pure (tui panels.trade_tip).
export function tradeTip(t, now = null) {
  const has = (v) => v !== null && v !== undefined;
  const move = has(t.avg[0]) && has(t.avg[1]) && t.avg[0] ? ` (${fmt((t.avg[1] / t.avg[0] - 1) * 100, "pct+").text})` : "";
  const cost = has(t.gain) ? t.amount - t.gain : 0;
  return [
    `${t.side} ${fmt(t.shares, "num:4").text} @ ${fmt(t.pps, "num:2").text} = ${fmt(t.amount, "eur").text}`,
    `HELD ${fmt(t.held[0], "num:4").text} → ${fmt(t.held[1], "num:4").text}`,
    `AVG COST ${fmt(t.avg[0], "num:2").text} → ${fmt(t.avg[1], "num:2").text}${move}`,
    ...(has(t.gain) ? [`GAIN ${fmt(t.gain, "eur+").text}${cost > 0 ? ` (${fmt((t.gain / cost) * 100, "pct+").text})` : ""}`] : []),
    ...(has(now) && t.pps ? [`SINCE ${fmt((now / t.pps - 1) * 100, "pct+").text} · NOW ${fmt(now, "num:2").text}`] : []),
  ];
}

// The index of the trade marker (`at`: their points' indices) nearest the pointer at pixel `left`, within `reach`
// pixels (`toPos(i)`: index → pixel); null: none that near. Pure.
export function nearestMark(at, toPos, left, reach) {
  let best = null, gap = reach;
  for (const i of at) {
    const d = i < 0 ? Infinity : Math.abs(toPos(i) - left);
    if (d <= gap) { gap = d; best = i; }
  }
  return best;
}

// Two lines left on a chart with a legend: the first's lead over the second, day by day, in the chart's unit (points
// of ROI) — drawn in a pane of its own below the two. Pure (tui panels.spread_line).
export function spreadLine(a, b) {
  const gap = (v, w) => (v === null || v === undefined || w === null || w === undefined ? null : v - w);
  return { name: `${a.name}−${b.name}`, y: a.y.map((v, i) => gap(v, b.y[i])) };    // no spaces: fits the legend
}

// The line whose point at index i lies nearest the pointer's height `top` (pixels; `toPos(v)` maps a value there) —
// the one a chart with a legend names in its tip. Pure.
export function nearestLine(lines, i, top, toPos) {
  let best = null, gap = Infinity;
  if (i === null || i === undefined) return null;
  for (const s of lines) {
    const v = valueAt(s.y, i);
    const d = v === null || v === undefined ? Infinity : Math.abs(toPos(v, s) - top);
    if (d < gap) [best, gap] = [s, d];
  }
  return best;
}

export function chart(body, p, ui) {
  const raw = chartSource(p, ui.followKey(p));
  if (!raw?.x || raw.x.length < 2 || !raw.series?.length) { body.innerHTML = `<div class="empty">NO DATA</div>`; return; }
  // A chart with a future (OPT's AHEAD): its future lines and bands padded to the x (ranges.expandAt), then
  // cut to the horizon chip — before any range or drag, so today's index still holds.
  const horizon = p.horizons ? (p.horizons.includes(ui.chartHorizon(p.id)) ? ui.chartHorizon(p.id) : p.horizon) : null;
  // a price with an average cost (`pnl_base`: SEC's PRICE) draws that cost
  // as a dashed level; the right axis and the tip read P&L % against it
  const base = raw.pnl_base ?? null;
  const level = base ? [{ name: "AVG COST", kind: "line", color: LEVEL, dash: true, nolegend: true, y: raw.x.map(() => base) }] : [];
  const padded = { ...raw, series: expandAt([...raw.series, ...level], raw.x.length) };
  const src = horizon ? { ...padded, ...cutHorizon(padded.x, padded.series, p.today_idx, HORIZON_MONTHS[horizon]) } : padded;
  // A period dragged on the chart is a range of its own ({from, to, prev}) until a named range or a
  // double-click; a following chart drops it when its row changes (another curve, other dates).
  // a named range this chart does not offer (left by another view of the panel: WHAT IF's FOLLOWED) is not its own
  const key = ui.followKey(p), dflt = defaultRange(p), kept = ui.chartRange(p.id) ?? dflt;
  const saved = typeof kept === "string" && kept !== dflt && !(p.ranges ?? []).includes(kept) ? dflt : kept;
  const range = typeof saved === "object" && saved.key !== key ? saved.prev ?? dflt : saved;
  const dragged = typeof range === "object";
  // The view (PORT's ROI chart: ranges.chartModes), each line measured from the close before the period shown or
  // dragged — ROI (default): the ROI formula on the window (ranges.windowRoi; ALL: the lines as they are) · MWR:
  // money-weighted, Modified Dietz (ranges.windowMwr) · TWR: time-weighted (ranges.normalize).
  const modes = src.x === p.x ? chartModes(p, src.series) : [];
  const mode = modes.includes(ui.chartMode(p.id)) ? ui.chartMode(p.id) : modes[0] ?? null;
  const from = rangeStart(src.x, range), inception = from <= src.x[0];
  const twr = mode === "TWR", mwr = mode === "MWR" && Array.isArray(p.inv);
  const roiWin = mode === "ROI" && range !== "ALL" && Array.isArray(p.inv);
  const grow = p.growth && range !== "ALL";           // a growth chart: from its 0 % — the point before, when that near
  const sliced = sliceFrom(src.x, src.series, from, rangeEnd(range), twr || mwr || roiWin || (grow && growthAnchor(src.x, from)));
  const inv = mwr || roiWin ? p.inv.slice(sliced.start, sliced.start + sliced.x.length) : null;
  const x = sliced.x, series = twr ? normalize(sliced.series, sliced.start === 0)
    : mwr ? windowMwr(sliced.series, inv, x, from, inception)
    : roiWin ? windowRoi(sliced.series, inv, inception)
    : grow ? regrow(sliced.series) : p.rebase ? rebase(sliced.series) : sliced.series;
  const isoAt = (i) => new Date(x[i] * 1000).toISOString().slice(0, 10);
  const lines = series.filter((s) => s.kind !== "markers" && s.kind !== "band" && !s.nolegend);
  // at rest a chart with a past and a future reads today; a future alone (OPT's AHEAD) its horizon's end
  const rest = legendRest(x.length, p.horizons && p.today_idx ? p.today_idx : null, sliced.start);
  const todayAt = p.horizons ? p.today_idx - sliced.start : null;                     // past it: the projections
  const legend = p.legend === "rank"
    ? [...lines].sort((a, b) => (valueAt(b.y, rest) ?? -Infinity) - (valueAt(a.y, rest) ?? -Infinity)) : [];
  const chips = (p.ranges ?? []).map((r) => `<span class="${r === range ? "on" : ""}" data-r="${esc(r)}">${esc(r)}</span>`);
  if (dragged) chips.push(`<span class="on">${esc(fmtDate(isoAt(0)))}–${esc(fmtDate(isoAt(x.length - 1)))}</span>`);
  for (const m of modes) chips.push(`<span class="mode${m === mode ? " on" : ""}" data-mode="${m}" title="${esc(MODE_TITLES[m])}">${m}</span>`);
  for (const h of p.horizons ?? []) chips.push(`<span class="hz${h === horizon ? " on" : ""}" data-h="${esc(h)}">${esc(h)}</span>`);
  const ranges = chips.length ? `<div class="ranges">${chips.join("")}</div>` : "";
  // Fixed-width legend (colgroup + CSS): a value gaining a digit must never resize the plot.
  // A legend line clicked is hidden from the plot (ui.toggleLine; dimmed here, still read): a crowded chart thinned.
  // a benchmark hidden on one chart is hidden on every one (PORT, BOOKS: ui.hiddenLines); any other line on its own
  const off = legend.length ? ui.hiddenLines(p.id, lines.filter((s) => s.role === "bench").map((s) => s.name)) : new Set();
  // a line with a `toggle` (PORT's row line: whichever row is drawn) hides under that one name — it stays hidden as the cursor moves
  for (const s of lines) if (s.toggle && off.has(s.toggle)) off.add(s.name);
  // Two lines left: the first's lead over the second in a pane of their own below — the
  // lines above, the difference below, one cursor and one time axis across both, as Bloomberg's COMP draws it.
  const shown = lines.filter((s) => !off.has(s.name));
  const spread = legend.length && shown.length === 2 ? spreadLine(shown[0], shown[1]) : null;
  // (no alpha here: RISK's ALPHA, annualized, is the one alpha — a window's summed one read as a second)
  const gaps = [spread].filter(Boolean), gfmt = GAP_FMT[p.yfmt] ?? "num+";
  const gapRows = gaps.map((g, i) => `<tr class="gap"><td style="color:${LEAD.line}">${esc(g.name)}</td><td class="r" data-g="${i}"></td></tr>`);
  const legendHtml = legend.length ? `<table class="legend"><colgroup><col><col class="v"></colgroup><tr class="asof"><td colspan="2"></td></tr>${[...legend.filter((s) => !off.has(s.name)), ...legend.filter((s) => off.has(s.name))].map((s) =>
    `<tr${off.has(s.name) ? ' class="off"' : ""} data-name="${esc(s.toggle ?? s.name)}"${s.role === "bench" ? " data-bench" : ""} title="click: ${off.has(s.name) ? "show" : "hide"} this line"><td style="color:${color(s, series.indexOf(s))}">${esc(s.name)}</td><td class="r" data-s="${series.indexOf(s)}"></td></tr>`
  ).join("")}${gapRows.length ? `<tr class="sep"><td colspan="2"></td></tr>${gapRows.join("")}` : ""}</table>` : "";
  body.innerHTML = `${ranges}<div class="plotwrap"><div class="plot"></div>${legendHtml}</div>`;
  const lg = body.querySelector(".legend");
  const paint = (idx) => {
    if (!lg) return;
    lg.querySelector(".asof td").textContent = fmtDate(isoAt(idx ?? rest));
    lg.querySelectorAll("td[data-s]").forEach((td) => {
      const f = fmt(legendValue(series, series[Number(td.dataset.s)], idx ?? rest, todayAt), p.yfmt);
      td.textContent = f.text;
      td.className = `r ${f.cls}`;
    });
    lg.querySelectorAll("td[data-g]").forEach((td) => {
      const f = fmt(valueAt(gaps[Number(td.dataset.g)].y, idx ?? rest), gfmt);
      td.textContent = f.text;
      td.className = `r ${f.cls}`;
    });
  };
  paint(null);
  body.querySelectorAll(".ranges span[data-r]").forEach((el) => el.addEventListener("click", () => ui.setRange(p.id, el.dataset.r)));
  body.querySelectorAll(".ranges [data-mode]").forEach((el) => el.addEventListener("click", () => ui.setMode(p.id, el.dataset.mode)));
  body.querySelectorAll(".ranges [data-h]").forEach((el) => el.addEventListener("click", () => ui.setHorizon(p.id, el.dataset.h)));
  body.querySelectorAll(".legend tr[data-name]").forEach((el) => el.addEventListener("click", () => ui.toggleLine(p.id, el.dataset.name, "bench" in el.dataset)));

  // The dragged period becomes the chart's range — drawn again from the data, so every view restarts at its
  // start and a refresh keeps it. After uPlot's own mouse-up handling (the redraw replaces the plot).
  const back = dragged ? range.prev ?? dflt : range;
  const zoom = (u) => {
    const { left, width } = u.select;
    if (width < 3) return;
    const span = { from: u.posToVal(left, "x"), to: u.posToVal(left + width, "x"), prev: back, key };
    setTimeout(() => ui.setRange(p.id, span), 0);
  };
  const el = body.querySelector(".plot");
  const [top, below] = spread ? [el.appendChild(document.createElement("div")), el.appendChild(document.createElement("div"))] : [el, null];
  const lowH = () => Math.max(80, Math.round(el.clientHeight * 0.4));            // the gap pane: two fifths
  const size = (low) => ({ width: Math.max(el.clientWidth, 100),
    height: !below ? Math.max(el.clientHeight, 60) : low ? lowH() : Math.max(el.clientHeight - lowH(), 40) });
  const yfmt = AXIS_FMT[p.yfmt] ?? "num:0";
  const sync = below ? { key: `chart:${p.id}`, setSeries: false, scales: ["x", null] } : undefined;
  // Bloomberg's last-value tags: each shown line's last value in a box of its colour, in a gutter on the right
  const tagged = legend.length
    ? shown.map((s) => ({ v: lastValue(s.y), color: color(s, series.indexOf(s)), text: fmt(lastValue(s.y), p.yfmt).text }))
    : [];
  const gutter = tagged.length ? [{ side: 1, size: TAG_W, stroke: "transparent", grid: { show: false },
    ticks: { show: false }, values: (u, ticks) => ticks.map(() => "") }] : [];
  const { data, specs, bands } = plotData(x, series.filter((s) => !off.has(s.name)), (s) => color(s, series.indexOf(s)));
  // a dot on the point under the cursor and its tip beside it, turned away from the nearer edges — with a legend,
  // on the shown line nearest the pointer, named in its colour
  const tip = Object.assign(document.createElement("div"), { className: "tip", hidden: true });
  let onTop = !below;                     // the tip reads the pane under the pointer: the gap pane's are in the legend
  // a trade's marker within reach of the pointer takes the tip (a finger's reach on a touch screen: an iPad's tap
  // could never land on the exact day of a dot)
  const now = lastValue(padded.series.find((s) => s.role === "primary")?.y ?? []);   // a trade's tip: the price since
  const marked = series.filter((s) => s.trade).map((s) => [s, s.y.findIndex((v) => v !== null && v !== undefined)]);
  const reach = globalThis.matchMedia?.("(pointer: coarse)").matches ? 24 : 8;
  const snapped = (u) => nearestMark(marked.map(([, i]) => i), (i) => u.valToPos(x[i], "x"), u.cursor.left, reach) ?? u.cursor.idx;
  const showTip = (u) => {
    const idx = u.cursor.left >= 0 ? snapped(u) : u.cursor.idx;
    const line = !legend.length ? lines[0] : nearestLine(shown, idx, u.cursor.top, (v) => u.valToPos(v, "y"));
    const t = u.cursor.left >= 0 && line && onTop ? pointTip([line], x, idx, p.yfmt, base) : null;
    tip.hidden = !t;
    if (!t) return;
    const left = u.valToPos(x[idx], "x"), top = u.valToPos(t.v, "y"), c = color(line, series.indexOf(line));
    Object.assign(tip.style, { left: `${left}px`, top: `${top}px` });
    tip.style.setProperty("--c", legend.length ? c : "");
    // on a trade's marker (a price chart): the trade, and what it did to the holding — one box, a line each
    const trades = marked.filter(([, i]) => i === idx).map(([s]) => s);
    tip.innerHTML = `<div><div>${legend.length ? `<span style="color:${c}">${esc(line.name)}</span> ` : ""}<span class="dim">${
      esc(t.date)}</span> ${esc(t.value.text)}${t.pct ? ` <span class="${t.pct.cls}">${esc(t.pct.text)}</span>` : ""}</div>${
      trades.map((s) => tradeTip(s.trade, now).map((l, k) => `<div${k ? ' class="dim"' : ` style="color:${color(s, series.indexOf(s))}"`}>${
        esc(l)}</div>`).join("")).join("")}</div>`;
    // below the point when the box would not fit above it
    tip.className = `tip${left > u.over.clientWidth / 2 ? " l" : ""}${top < tip.firstElementChild.offsetHeight + 12 ? " b" : ""}`;
  };
  const plot = new uPlot({
    ...size(),
    legend: { show: false },
    hooks: { setCursor: [(u) => { paint(u.cursor.idx); showTip(u); }], setSelect: [zoom],
      draw: [(u) => { if (p.vlines?.length) drawMarks(u, p.vlines, p.vlabels); if (tagged.length) drawTags(u, tagged); }] },
    // Drag across a period to zoom into it (zoom); a double-click goes back to the range before.
    cursor: { points: { show: false }, drag: { x: true, y: false, setScale: false }, sync },
    scales: { x: { time: true } },
    // with the gap pane below, the dates are read once, under it: here only their grid
    axes: [{ ...axis(), ...(below ? { size: 6, values: (u, ticks) => ticks.map(() => "") }
      : { values: (u, ticks, _i, _space, incr) => timeTicks(ticks, incr) }) },
      { ...axis(), size: 58, ...(AXIS_FMT[p.yfmt] ? { incrs: WHOLE } : {}), values: (u, ticks) => ticks.map((t) => fmt(t, yfmt).text) }, ...gutter,
      // a price's: the same scale on the right as P&L % against the average cost (base)
      ...(base ? [{ ...axis(), scale: "y", side: 1, size: 52, grid: { show: false },
        values: (u, ticks) => ticks.map((t) => fmt((t / base - 1) * 100, "pct+:0").text) }] : [])],
    series: specs,
    bands,
  }, data, top);
  plot.over.append(tip);
  if (below) {
    plot.over.addEventListener("mouseenter", () => { onTop = true; });
    plot.over.addEventListener("mouseleave", () => { onTop = false; });
  }
  const low = below && gapPane(below, x, gaps, gfmt, size(true), { sync, paint, zoom, gutter });
  // out past the plot on the right (the axis): the present, not a one-pixel target at the edge
  el.addEventListener("mousemove", (e) => {
    const r = plot.over.getBoundingClientRect();
    if (e.clientX > r.right) plot.setCursor({ left: plot.valToPos(x[rest], "x"), top: Math.min(Math.max(e.clientY - r.top, 0), r.height) });
  });
  // never mid-drag: uPlot has just snapped the selection to the edge it left by — a cursor at -10 dragged it left
  el.addEventListener("mouseleave", (e) => { if (!e.buttons) plot.setCursor({ left: -10, top: -10 }); });
  if (dragged) [plot, low].filter(Boolean).forEach((u) => u.over.addEventListener("dblclick", () => ui.setRange(p.id, back)));
  const ro = new ResizeObserver(() => { plot.setSize(size(false)); low?.setSize(size(true)); });
  ro.observe(el);
  ui.onDispose(() => { ro.disconnect(); plot.destroy(); low?.destroy(); });
}

// The gap pane: the lead one line, green above zero and red below, over an area of the same colours;
// zero dashed; a caption naming it top left, a rule above, the last values tagged on the right as above. Its own
// scale (always holding zero, finer ticks) on the left like the pane above, so the two line up; the time axis. One
// cursor with the pane above (`sync`); a drag zooms both.
function gapPane(el, x, [gap], gfmt, size, { sync, paint, zoom, gutter }) {
  const px = devicePixelRatio || 1;
  const signed = (a) => (u) => {        // a gradient switching colour where the scale crosses zero
    const { top, height } = u.bbox, f = Math.min(1, Math.max(0, (u.valToPos(0, "y", true) - top) / (height || 1)));
    const g = u.ctx.createLinearGradient(0, top, 0, top + height);
    [[0, LEAD.up], [f, LEAD.up], [f, LEAD.dn], [1, LEAD.dn]].forEach(([at, c]) => g.addColorStop(at, c + a));
    return g;
  };
  const decor = (u) => {
    const { ctx } = u, { left, top, width } = u.bbox, y = Math.round(u.valToPos(0, "y", true));
    ctx.save();
    ctx.fillStyle = "#2b2b2b"; ctx.fillRect(0, 0, ctx.canvas.width, px);                     // the rule above
    ctx.strokeStyle = "#5a5a5a"; ctx.setLineDash([3 * px, 3 * px]);
    ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(left + width, y); ctx.stroke();
    ctx.font = `${10 * px}px "SF Mono", ui-monospace, Menlo, monospace`; ctx.textBaseline = "top";
    let at = left + 6 * px;
    const label = (swatch, text, color) => {
      swatch(at, top + 4 * px); at += 14 * px;
      ctx.fillStyle = color; ctx.fillText(text, at, top + 3 * px); at += ctx.measureText(text).width + 14 * px;
    };
    label((cx, cy) => { ctx.fillStyle = LEAD.up; ctx.fillRect(cx, cy, 4 * px, 8 * px); ctx.fillStyle = LEAD.dn; ctx.fillRect(cx + 4 * px, cy, 4 * px, 8 * px); },
      gap.name, LEAD.line);
    ctx.restore();
    const v = lastValue(gap.y);
    if (gutter.length) drawTags(u, [{ v, color: v < 0 ? LEAD.dn : LEAD.up, text: fmt(v, gfmt).text }]);
  };
  const hold0 = (u, lo, hi) => {
    const a = Math.min(lo ?? 0, 0), b = Math.max(hi ?? 0, 0), pad = (b - a) * 0.12 || 1;
    return [a - pad, b + pad * 2];                                        // headroom for the caption
  };
  return new uPlot({
    ...size,
    legend: { show: false },
    hooks: { setCursor: [(u) => paint(u.cursor.idx)], setSelect: [zoom], draw: [decor] },
    cursor: { points: { show: false }, drag: { x: true, y: false, setScale: false }, sync },
    scales: { x: { time: true }, y: { range: hold0 } },
    axes: [{ ...axis(), values: (u, ticks, _i, _space, incr) => timeTicks(ticks, incr) },
      { ...axis(), size: 58, space: 14, incrs: WHOLE,
        values: (u, ticks) => ticks.map((t) => fmt(t, `${gfmt}:0`).text) }, ...gutter],
    series: [{}, { stroke: signed(""), fill: signed("33"), fillTo: 0, width: 1.2, points: { show: false }, spanGaps: false }],
  }, [x, gap.y], el);
}

// Last-value tags in the right gutter: a box of the line's colour at its last value, dark text, nudged apart where
// two would overlap.
function drawTags(u, tags) {
  const { ctx } = u, px = devicePixelRatio || 1, h = 14 * px, { left, top, width, height } = u.bbox;
  const at = tags.filter((t) => t.v !== null && t.v !== undefined)
    .map((t) => ({ ...t, y: u.valToPos(t.v, "y", true) })).sort((a, b) => a.y - b.y);
  let prev = -Infinity;
  for (const t of at) prev = t.y = Math.max(t.y, prev + h);
  const over = at.length ? at[at.length - 1].y + h / 2 - (top + height) : 0;
  if (over > 0) at.forEach((t) => { t.y -= over; });
  ctx.save();
  ctx.font = `${10 * px}px "SF Mono", ui-monospace, Menlo, monospace`; ctx.textBaseline = "middle";
  for (const t of at) {
    ctx.fillStyle = t.color; ctx.fillRect(left + width + 3 * px, t.y - h / 2, ctx.measureText(t.text).width + 8 * px, h);
    ctx.fillStyle = "#000"; ctx.fillText(t.text, left + width + 7 * px, t.y + px);
  }
  ctx.restore();
}
