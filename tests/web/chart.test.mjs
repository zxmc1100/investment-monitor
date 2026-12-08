import { test } from "node:test";
import assert from "node:assert/strict";
import { chart, chartSource, nearestLine, nearestMark, plotData, pointTip, spreadLine, tradeTip } from "../../web/app/render/chart.js";
import { followsLater } from "../../web/app/render/table.js";
import { rebase } from "../../web/app/ranges.js";

const EQ = { follows: "reg", x: [1, 2, 3], series: [{ name: "BOOK", y: [100, 110, 121] }],
  series_by_key: { 7: { series: [{ name: "REC", y: [null, 50, 55] }] }, 8: { x: [5, 6], series: [{ name: "OWN", y: [1, 2] }] } } };

test("a following block without x shares the panel's x and adds the panel's series after its own", () => {
  assert.deepEqual(chartSource(EQ, 7), { x: [1, 2, 3], series: [{ name: "REC", y: [null, 50, 55] }, { name: "BOOK", y: [100, 110, 121] }], note: null });
  assert.deepEqual(chartSource(EQ, "8"), { x: [5, 6], series: [{ name: "OWN", y: [1, 2] }] });
  assert.deepEqual(chartSource(EQ, 9).series, EQ.series);          // a row without a block: the shared lines alone
  assert.equal(chartSource({ follows: "t", series_by_key: {} }, 9), null);   // nothing shared: nothing to draw
  const plain = { x: [1, 2], series: [] };
  assert.equal(chartSource(plain, null), plain);
});
test("rebase starts every series at 100 where the first series starts", () => {
  const out = rebase([{ name: "REC", y: [null, 40, 60] }, { name: "BOOK", y: [100, 200, 300] }, { name: "LATE", y: [null, null, 4] }]);
  assert.deepEqual(out.map((s) => s.y), [[null, 100, 150], [null, 100, 150], [null, null, 100]]);
  assert.equal(out[1].name, "BOOK");
  assert.deepEqual(rebase([{ y: [null, null] }]), [{ y: [null, null] }]);
});
test("a panel following a table drawn after it is drawn again once that table has a cursor", () => {
  const panels = [{ id: "book" }, { id: "equity", follows: "registry" }, { id: "posval", follows: "book" }, { id: "registry" }];
  assert.deepEqual(followsLater(panels), ["equity"]);
});

test("a curve-less row keeps the shared lines with its note; the book's own row does not draw it twice", () => {
  const eq = { ...EQ, series_by_key: { ...EQ.series_by_key, 5: { series: [], note: "NO CURVE FOR Your portfolio" },
    6: { series: [{ name: "ENSEMBLE", role: "primary", y: [100, 110, 121] }], hide: ["BOOK"] } } };
  assert.deepEqual(chartSource(eq, 5), { x: [1, 2, 3], series: [{ name: "BOOK", y: [100, 110, 121] }], note: "NO CURVE FOR Your portfolio" });
  assert.deepEqual(chartSource(eq, 6).series.map((s) => s.name), ["ENSEMBLE"]);
});

test("a band becomes two hidden lines and a filled area; a dashed line keeps its colour", () => {
  const series = [
    { name: "YOU", role: "primary", y: [1, 2] },
    { name: "HRP →", color: "#00e676", dash: true, nolegend: true, y: [null, 3] },
    { name: "HRP 90%", kind: "band", color: "#00e676", y: [null, null], lo: [null, 1], hi: [null, 5] },
  ];
  const { data, specs, bands } = plotData([10, 20], series, (s) => s.color ?? "#fff");
  assert.equal(data.length, 1 + 2 + 2);                                    // x, two lines, lo + hi
  assert.deepEqual(data[3], [null, 1]); assert.deepEqual(data[4], [null, 5]);
  assert.deepEqual(specs[2].dash, [4, 4]); assert.equal(specs[2].stroke, "#00e676");   // specs[0]: uPlot's x
  assert.equal(specs[1].dash, undefined);
  assert.deepEqual(bands, [{ series: [4, 3], fill: "#00e67626" }]);
  assert.equal(specs[1].width, 1.8); assert.equal(specs[2].width, 1);      // YOU bold, the rest thin
  assert.equal(plotData([1], [{ name: "ANNA", role: "book", y: [1] }], () => "#fff").specs[1].width, 1.8);   // a book too
});

test("a legend-less chart's tip reads the first line's point: date, value, and P&L % against a base", () => {
  const lines = [{ name: "PRICE", y: [100, null, 125] }, { name: "AVG COST", y: [80, 80, 80] }];
  const x = [Date.UTC(2026, 9, 1) / 1000, Date.UTC(2026, 9, 2) / 1000, Date.UTC(2026, 9, 5) / 1000];
  const t = pointTip(lines, x, 2, "num", 100);
  assert.equal(t.v, 125);
  assert.match(t.date, /2026|26/);
  assert.equal(t.pct.text, "+25.0%");
  assert.equal(t.pct.cls, "up");
  assert.equal(pointTip(lines, x, 1, "num", 100).v, 100);            // a gap reads the last close before it
  assert.equal(pointTip(lines, x, 0, "num", null).pct, null);        // no base: no %
  assert.equal(pointTip(lines, x, null, "num", 100), null);
  assert.equal(pointTip([], x, 0, "num", 100), null);
});

test("a chart with a legend names the line nearest the pointer at the cursor's index", () => {
  const a = { name: "A", y: [10, 20, null] }, b = { name: "B", y: [0, 5, 6] }, toPos = (v) => 100 - v;   // up = smaller px
  assert.equal(nearestLine([a, b], 0, 97, toPos), b);               // 3 px from B (at 100), 7 from A (at 90)
  assert.equal(nearestLine([a, b], 1, 82, toPos), a);               // A at 80 px, B at 95
  assert.equal(nearestLine([a, b], 2, 82, toPos), a);               // a gap reads the last point before it
  assert.equal(nearestLine([a, b], null, 82, toPos), null);
  assert.equal(nearestLine([], 1, 82, toPos), null);
});

test("two lines left: the first's lead over the second, a gap where either has none", () => {
  assert.deepEqual(spreadLine({ name: "YOU", y: [1, 5, null, 8] }, { name: "SPX", y: [1, 2, 3, null] }),
    { name: "YOU−SPX", y: [0, 3, null, null] });
});


test("a trade marker within reach takes the tip — the nearest; none that near: the cursor's own point", () => {
  const toPos = (i) => i * 3;                              // 3 px a day
  assert.equal(nearestMark([10, 20], toPos, 35, 8), 10);   // 5 px off the first
  assert.equal(nearestMark([10, 20], toPos, 52, 24), 20);  // a finger's reach: the nearer of two
  assert.equal(nearestMark([10, 20], toPos, 45, 8), null);
  assert.equal(nearestMark([-1], toPos, 0, 8), null);      // a marker outside the window shown
});

test("a trade's tip: the trade, the holding before → after, a sale's gain over the cost it sold", () => {
  assert.deepEqual(tradeTip({ side: "SELL", shares: 2, amount: 250, pps: 125, held: [6, 4], avg: [100, 110], gain: 50 }), [
    "SELL 2.0000 @ 125.00 = €250.00", "HELD 6.0000 → 4.0000", "AVG COST 100.00 → 110.00 (+10.0%)", "GAIN +€50.00 (+25.0%)"]);
  assert.equal(tradeTip({ side: "BUY", shares: 1, amount: 100, pps: 100, held: [0, 1], avg: [null, 100] }, 112).at(-1),
    "SINCE +12.0% · NOW 112.00");                          // the price since the trade
});

test("an x sent as whole days comes back as epoch seconds", () => {
  assert.deepEqual(chartSource({ xd: [20000, 1, 3], series: [] }, null).x, [20000 * 86400, 20001 * 86400, 20004 * 86400]);
  const plain = { x: [5], series: [] };
  assert.equal(chartSource(plain, null), plain);          // epochs: the panel itself
});

test("a growth chart on YTD over quarter ends draws from the year before's last point at 0 %, its band one lo and one hi", () => {
  // chart() with the DOM and uPlot stubbed: what it hands uPlot is what it draws
  let drawn;
  const node = () => ({ style: {}, appendChild: (c) => c, append() {}, addEventListener() {}, querySelector: () => null,
    querySelectorAll: () => [], clientWidth: 400, clientHeight: 200 });
  Object.assign(globalThis, { document: { createElement: node }, ResizeObserver: class { observe() {} },
    uPlot: class { constructor(_o, data) { drawn = data; this.over = node(); } } });
  const plot = node(), body = { querySelector: (s) => (s === ".plot" ? plot : null), querySelectorAll: () => [] };
  const d = (s) => Date.parse(s) / 1000;
  const x = ["2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"].map(d);
  const p = { id: "t", growth: true, range: "YTD", ranges: ["YTD", "1Y", "ALL"], x, series: [
    { name: "B", kind: "band", lo: x.map(() => -9), hi: x.map(() => 99) },
    { name: "L", kind: "line", y: x.map((_, i) => (1.1 ** i - 1) * 100) }] };
  let range = null;
  const ui = { followKey: () => null, chartRange: () => range, chartMode: () => null, chartHorizon: () => null,
    hiddenLines: () => new Set(), onDispose() {} };
  const near = (a, b) => assert.ok(a.length === b.length && a.every((v, i) => Math.abs(v - b[i]) < 1e-9), `${a} vs ${b}`);
  chart(body, p, ui);
  assert.equal(drawn[0][0], d("2025-12-31"));
  near(drawn[3], [0, 10, 21, 33.1]);
  near(drawn[1], [0, 0, 0, 0]); near(drawn[2], [33.1, 33.1, 33.1, 33.1]);
  range = "ALL";                                            // ALL: the lines as sent
  chart(body, p, ui);
  near(drawn[3], p.series[1].y);
  near(drawn[1], p.series[0].lo);
});
