import { test } from "node:test";
import assert from "node:assert/strict";
import { isTextCol, pickCols, pickSort, dropOrder, pageChips, findRows } from "../../web/app/render/table.js";

test("only free-text columns are text: they wrap or give way, never cut; numbers, tickers, dates and sparks keep their width", () => {
  assert.equal(isTextCol({ k: "name", fmt: "text" }), true);
  assert.equal(isTextCol({ k: "x" }), true);                       // no fmt = text
  for (const fmt of ["pct+", "num:2", "eur", "int", "mult", "bp+", "tkr", "date", "mark", "side", "spark"])
    assert.equal(isTextCol({ k: "x", fmt }), false, fmt);
});

test("a total row's blank cell keeps its column's classes: a text column never turns into a width:1% column", async () => {
  const { blankCell, colClass } = await import("../../web/app/render/table.js");
  assert.equal(blankCell({ k: "name", fmt: "text" }), '<td class="tx"></td>');
  assert.equal(blankCell({ k: "sector" }), '<td class="tx"></td>');
  assert.equal(blankCell({ k: "etf", fmt: "tkr", lo: true }), '<td class="lo"></td>');   // hides with its column
  assert.equal(blankCell({ k: "wt", fmt: "pct", align: "r" }), '<td class="r"></td>');
  assert.equal(colClass({ k: "x", fmt: "text", align: "r", hl: true, lo: true }), "r hl tx lo");
});

test("several text columns share the free width by how much text each holds, not equally", async () => {
  const { textShares } = await import("../../web/app/render/table.js");
  const cols = [{ k: "id", fmt: "tkr" }, { k: "text", label: "RULE", fmt: "text" }, { k: "state", label: "STATE", fmt: "text" },
                { k: "last", label: "LAST FIRED", fmt: "text" }, { k: "v", label: "V", fmt: "num:2" }];
  const rows = [{ id: "A1", text: "PORT DAY ≤ -2% AND A LONG TAIL OF WORDS", state: "ARMED", last: "—", v: 1 },
                { id: "A2", text: "PORT DRIFT ≥ 10pp", state: "FIRED", last: "03 OCT 19:25", v: 2 }];
  const s = textShares(cols, rows);
  assert.deepEqual(Object.keys(s), ["text", "state", "last"]);                 // text columns only
  assert.ok(s.text > s.last && s.last > s.state, JSON.stringify(s));            // longest text, widest share
  assert.ok(Math.abs(s.text + s.state + s.last - 100) < 0.5);
  assert.deepEqual(textShares(cols.slice(0, 2), rows), {});                      // one text column takes the rest by itself
});

test("period chips: a table shows the chosen period's columns, and a sort on one moves to its twin", () => {
  const cols = [{ k: "tkr" }, { k: "day", pick: "DAY" }, { k: "daye", pick: "DAY" }, { k: "w1", pick: "1W" },
    { k: "w1e", pick: "1W" }, { k: "wt" }];
  assert.deepEqual(pickCols(cols, "1W").map((c) => c.k), ["tkr", "w1", "w1e", "wt"]);
  assert.equal(pickSort(cols, "daye", "DAY", "1W"), "w1e");
  assert.equal(pickSort(cols, "wt", "DAY", "1W"), "wt");                 // not a period column: stays
});

test("a whole table gives way from the right, never its first column nor its name, lo columns already gone", () => {
  const cols = [{ k: "iso", fmt: "tkr" }, { k: "name" }, { k: "a", fmt: "num" }, { k: "b", fmt: "num", lo: true }, { k: "where" }];
  assert.deepEqual(dropOrder(cols), [4, 2]);
  assert.deepEqual(dropOrder([{ k: "name" }, { k: "x", fmt: "num" }]), [1]);
});

test("page chips: all when few, else first, last and a window round the cursor's page", () => {
  assert.deepEqual(pageChips(4, 2), [0, 1, 2, 3]);
  assert.deepEqual(pageChips(22, 0), [0, 1, 2, 3, 4, 5, null, 21]);
  assert.deepEqual(pageChips(22, 10), [0, null, 8, 9, 10, 11, 12, null, 21]);
  assert.deepEqual(pageChips(22, 21), [0, null, 16, 17, 18, 19, 20, 21]);
});

test("find: a row by its key or a text column, word starts first, case and accents ignored", () => {
  const cols = [{ k: "iso", fmt: "tkr" }, { k: "name", fmt: "text" }, { k: "deaths", fmt: "int" }];
  const rows = [{ iso: "BIH", name: "Bosnia and Herz.", deaths: 12 }, { iso: "NER", name: "Niger" }, { iso: "CUW", name: "Curaçao" },
    { iso: "PRK", name: "N. Korea" }, { iso: "KOR", name: "S. Korea" }];
  const iso = (q) => findRows(rows, cols, "iso", q).map((r) => r.iso);
  assert.deepEqual(iso("ni"), ["NER", "BIH"]);           // Niger starts with it; Bosnia only holds it
  assert.deepEqual(iso("CURACAO"), ["CUW"]);
  assert.deepEqual(iso("korea"), ["PRK", "KOR"]);         // a word of the name, the table's order kept
  assert.deepEqual(iso("ner"), ["NER"]);                  // the ISO
  assert.deepEqual(iso("12"), []);                        // numbers are not searched
  assert.equal(findRows(rows, cols, "iso", "  ").length, 5);
});

test("find: a row's _find text counts too (the full name behind a short one)", () => {
  const cols = [{ k: "iso", fmt: "tkr" }, { k: "name", fmt: "text" }];
  const rows = [{ iso: "ARE", name: "UAE", _find: "United Arab Emirates" }, { iso: "GBR", name: "UK", _find: "United Kingdom" }];
  assert.deepEqual(findRows(rows, cols, "iso", "emir").map((r) => r.iso), ["ARE"]);
  assert.deepEqual(findRows(rows, cols, "iso", "united").map((r) => r.iso), ["ARE", "GBR"]);
});

test("a column takes one width over every row the table can show: all pages, the rows a find hides, each key a follower shows", async () => {
  const { colWidths, everyRow } = await import("../../web/app/render/table.js");
  const cols = [{ k: "iso", label: "ISO", fmt: "tkr" }, { k: "name", label: "COUNTRY", fmt: "text" },
                { k: "killed", label: "KILLED", fmt: "int", align: "r" }, { k: "trend", label: "2Y", fmt: "spark" }];
  const rows = [{ iso: "UKR", name: "Ukraine", killed: 70219, trend: [1, 2] }, { iso: "PNG", name: "Papua New Guinea", killed: 58 }];
  const w = colWidths(cols, rows);
  assert.deepEqual(w, { iso: 3, name: 16, killed: 6 });               // "70,219" on page 1 holds KILLED's width on page 9 too
  assert.ok(!("trend" in w));                                          // a sparkline has its own fixed width
  assert.equal(colWidths(cols, [...rows, { iso: "SDN", _stale: true }]).iso, 5);   // " ●" on a stale row's first cell
  const p = { follows: "events", rows: [{ a: 1 }], rows_by_key: { X: { rows: [{ a: 22 }] }, Y: { rows: [{ a: 333 }], context: "" } },
              total: { a: 4444 } };
  assert.deepEqual(everyRow(p).map((r) => r.a), [1, 22, 333, 4444]);
  assert.deepEqual(everyRow({ rows: [{ a: 1 }] }), [{ a: 1 }]);
});

test("a sort shows the top: the cursor goes to the first row of the new order (its page 1)", async () => {
  const { startCursor } = await import("../../web/app/render/table.js");
  const rows = [{ k: "A" }, { k: "B" }, { k: "C" }];
  assert.equal(startCursor(rows, "k", "C", null), "C");                 // a re-render keeps the cursor where it was
  assert.equal(startCursor(rows, "k", "C", null, true), "A");           // a new sort: the top row
  assert.equal(startCursor([], "k", "C", null, true), null);
});

test("text is never cut: a column longer than WRAP_AT wraps, every other text column keeps its width", async () => {
  const { wrapCols, colClass, WRAP_AT } = await import("../../web/app/render/table.js");
  const cols = [{ k: "tkr", fmt: "tkr" }, { k: "name" }, { k: "why", fmt: "text" }, { k: "n", fmt: "num" }];
  assert.deepEqual(wrapCols(cols, { tkr: 99, name: WRAP_AT, why: WRAP_AT + 1, n: 200 }), ["why"]);   // text only
  assert.equal(colClass({ k: "why", wrap: true }), "tx wr");
});

test("a sentence column never gives way: dropOrder skips it", () => {
  const cols = [{ k: "rule" }, { k: "res", fmt: "badge" }, { k: "why", wrap: true }, { k: "src", fmt: "badge" }];
  assert.deepEqual(dropOrder(cols), [3, 1]);
});

test("pages break where the rows' measured heights fill the room — a wrapped row is taller, never split", async () => {
  const { pageStarts, pageAt } = await import("../../web/app/render/table.js");
  assert.deepEqual(pageStarts([1, 1, 1, 1, 1], 2), [0, 2, 4]);         // uniform rows: what fits, whole
  assert.deepEqual(pageStarts([1, 2, 1, 1, 3, 1], 3), [0, 2, 4, 5]);    // a 3-line row alone on its page
  assert.deepEqual(pageStarts([15.17, 15.17, 15.17], 45.5), [0]);      // a twentieth of a row's slack
  assert.deepEqual(pageStarts([], 10), [0]);
  assert.equal(pageAt([0, 2, 4, 5], 3), 1);
  assert.equal(pageAt([0, 2, 4, 5], 5), 3);
  assert.equal(pageAt([0, 2, 4, 5], -1), 0);
});

test("a text column is never narrower than its header and the sort arrow: HORIZON over 6M, 1Y, 3Y is not cut", async () => {
  const { colWidths } = await import("../../web/app/render/table.js");
  const cols = [{ k: "h", label: "HORIZON", fmt: "text" }, { k: "n", label: "N", fmt: "num:0" }];
  assert.deepEqual(colWidths(cols, [{ h: "6M", n: 12345 }]), { h: 9, n: 6 });   // "12,345"; a number's header grows its column itself
});

test("a title note keeps the whole parts that fit, from the left: one line, never a cut word", async () => {
  const { notePartsKept } = await import("../../web/app/render/index.js");
  assert.equal(notePartsKept([10, 5, 8], 3, 20), 2);      // 10 + 3 + 5 = 18 fits, + 3 + 8 does not
  assert.equal(notePartsKept([10, 5, 8], 3, 29), 3);
  assert.equal(notePartsKept([30, 5], 3, 20), 0);         // the first part alone is too wide: no note at all
  assert.equal(notePartsKept([], 3, 20), 0);
});

test("view chips farthest from the chosen one give way first, the chosen never", async () => {
  const { chipsGiveWay } = await import("../../web/app/render/head.js");
  assert.deepEqual(chipsGiveWay(5, 0), [4, 3, 2, 1]);
  assert.deepEqual(chipsGiveWay(5, 2), [4, 0, 3, 1]);      // equal distance: the right one first
  assert.deepEqual(chipsGiveWay(1, 0), []);
});

test("a note splits on ' · ' outside brackets only: a part never loses its ')'", async () => {
  const { noteParts } = await import("../../web/app/render/head.js");
  assert.deepEqual(noteParts("L0 = HELD + DAX (LISTS AS OF NDX 1 · DAX 2) · CUT 50"), ["L0 = HELD + DAX (LISTS AS OF NDX 1 · DAX 2)", "CUT 50"]);
  assert.deepEqual(noteParts("A · B"), ["A", "B"]);
  assert.deepEqual(noteParts(""), []);
});
