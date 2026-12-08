import { esc } from "../dom.js";
import { fmt } from "../fmt.js";
import { sortBy, sortRows } from "../tablesort.js";
import { fitHead } from "./head.js";
import { spark } from "./spark.js";

// A table that follows another table's cursor (`follows` + `rows_by_key`, e.g. OPT's TICKET
// following PORTFOLIOS) shows that key's rows and summary; anything else shows its own. Pure.
export function followed(p, key) {
  const hit = p.follows && key !== null && key !== undefined ? p.rows_by_key?.[key] : null;
  return hit ? { rows: hit.rows ?? [], context: hit.context ?? "" } : { rows: p.rows ?? [], context: p.context?.text ?? "" };
}

// Panels that follow a table drawn AFTER them (a chart above the table it follows): on the first
// draw that table had no cursor yet, so they are drawn again once it has one. Pure.
export const followsLater = (panels) =>
  panels.filter((q, i) => q.follows && panels.findIndex((t) => t.id === q.follows) > i).map((q) => q.id);

// The cursor keeps its row; a new table starts on the payload's hint (`cursor`), else row one.
// Keys compare as strings (the DOM's data-key is one; MKT's board `#` is a number) and the
// row's own key is kept. Pure.
export function startCursor(rows, key, current, hint, top = false) {
  if (top) return rows[0]?.[key] ?? null;            // a new sort shows the top of the new order: page 1
  const find = (v) => (v === null || v === undefined ? undefined : rows.find((r) => String(r[key]) === String(v)));
  const hit = find(current) ?? find(hint);
  return hit ? hit[key] : rows[0]?.[key] ?? null;
}

// rows whose key or a text column holds the query — case and accents ignored (Curaçao), a word starting with it first
// (Niger before Bosnia for "ni"), else the table's order; an empty query keeps every row. Pure.
export function findRows(rows, cols, key, q) {
  const norm = (s) => String(s ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  const want = norm(q).trim();
  if (!want) return rows;
  const ks = [key, ...cols.filter(isTextCol).map((c) => c.k), "_find"];     // _find: a full name behind a short one
  const score = (r) => Math.min(...ks.map((k) => { const v = ` ${norm(r[k])}`; return v.includes(` ${want}`) ? 0 : v.includes(want) ? 1 : 2; }));
  return rows.map((r) => [score(r), r]).filter(([s]) => s < 2).sort((a, b) => a[0] - b[0]).map(([, r]) => r);
}

// A row may override a column's format (MKT: FX at 4 decimals, the US 10Y in basis points). Pure.
export const cellFmt = (r, c) => r?._fmt?.[c.k] ?? c.fmt;

// Free-text columns (names, sectors, rules, messages) are never cut: each keeps the width of its longest cell (a
// sentence longer than WRAP_AT wraps instead); a table too wide for its panel drops whole columns from the right.
// Numbers, tickers, dates, marks and sparklines keep their full width — a table never scrolls sideways. Pure.
export const isTextCol = (c) => !c.fmt || c.fmt === "text";
export const WRAP_AT = 60;
// The text columns that wrap: those whose widest cell (colWidths) is longer than WRAP_AT — sentences, not names. Keys.
export const wrapCols = (cols, wide) => cols.filter((c) => isTextCol(c) && (wide[c.k] ?? 0) > WRAP_AT).map((c) => c.k);

// The classes every cell of a column carries — header, rows and the blank cells of a total row
// alike: a text column stays one (a bare blank <td> would make it a width:1% column and starve
// it), and a `lo` column hides in every row. Pure.
export const colClass = (c) => [c.align === "r" ? "r" : "", c.hl ? "hl" : "", isTextCol(c) ? "tx" : "", c.wrap ? "wr" : "",
  c.lo ? "lo" : ""]
  .filter(Boolean).join(" ");
export const blankCell = (c) => `<td class="${colClass(c)}"></td>`;

// A table with period chips (`picks`) shows the columns of the chosen period only; the rest always. Pure.
export const pickCols = (cols, pick) => cols.filter((c) => !c.pick || c.pick === pick);

// Another period: a sort on one of the old period's columns moves to the new one's column in the same place. Pure.
export function pickSort(cols, sortKey, from, to) {
  const old = cols.filter((c) => c.pick === from), now = cols.filter((c) => c.pick === to);
  const i = old.findIndex((c) => c.k === sortKey);
  return i >= 0 && now[i] ? now[i].k : sortKey;
}

// Another view of a panel (one table state for all): the sort stays while the view has that column, else its own. Pure.
export const viewSort = (view, sort) => ((view.cols ?? []).some((c) => c.k === sort[0]) ? sort
  : [...(view.sort ?? [view.key, "asc"])]);

// Two or more text columns share the width the numbers leave in proportion to the longest text
// each holds (header and sort mark included, plus ~2ch of padding) — equal shares would clip a long
// RULE while a short STATE sits half empty. {k: percent} for the text columns; {} for one. Pure.
export function textShares(cols, rows) {
  const tx = cols.filter(isTextCol);
  if (tx.length < 2) return {};
  const len = (c) => Math.max(String(c.label ?? "").length + 2,
    ...rows.map((r) => (r && Object.hasOwn(r, c.k) ? fmt(r[c.k], cellFmt(r, c)).text.length : 0))) + 2;
  const need = tx.map(len), sum = need.reduce((a, b) => a + b, 0);
  return Object.fromEntries(tx.map((c, i) => [c.k, Math.round((need[i] / sum) * 1000) / 10]));
}

// Every row a table can show — all its pages, the rows a find hides, the closed ones, each key a follower shows, the
// total: its columns are sized over them all, so turning a page, typing or moving a leader's cursor never shifts a
// column sideways. Pure.
export const everyRow = (p) => [...(p.rows ?? []), ...Object.values(p.rows_by_key ?? {}).flatMap((h) => h?.rows ?? []),
  ...(p.total ? [p.total] : [])];

// Each column's widest cell in characters over `rows` (the header shows on every page and counts itself); none for a
// sparkline, which has its own width; a stale row's " ●" counts on the first. {k: ch}, sent as the header's --w
// (terminal.css: its min-width). Pure.
export function colWidths(cols, rows) {
  const out = {};
  for (const c of cols) {
    if (c.fmt === "spark") continue;
    let n = isTextCol(c) ? (c.label ?? "").length + 2 : 0;   // a text header clips: it and its sort arrow fit (a number's grows)
    for (const r of rows) if (r && Object.hasOwn(r, c.k)) n = Math.max(n, fmt(r[c.k], cellFmt(r, c)).text.length);
    out[c.k] = n;
  }
  if (cols[0] && Object.hasOwn(out, cols[0].k) && rows.some((r) => r?._stale)) out[cols[0].k] += 2;
  return out;
}

// A table's columns that give way, first to last, when its text would not fit whole: from the right, never the first
// column nor the first text column (what a row is) nor a wrapping one (what a row says); `lo` columns already went
// with .tight. Indices. Pure.
export function dropOrder(cols) {
  const keep = new Set([0, cols.findIndex(isTextCol)]);
  return cols.map((_, i) => i).filter((i) => !keep.has(i) && !cols[i].lo && !cols[i].wrap).reverse();
}

// The page chips a title shows: all up to `max`, else the first, the last and a window around the cursor's page, a
// gap (null) between — 22 chips ran off a span-4 title. Page indices. Pure.
export function pageChips(pages, page, max = 9) {
  if (pages <= max) return Array.from({ length: pages }, (_, k) => k);
  const w = max - 4, lo = Math.max(1, Math.min(page - Math.floor(w / 2), pages - 1 - w)), out = [0];
  if (lo > 1) out.push(null);
  for (let k = lo; k < lo + w; k++) out.push(k);
  if (lo + w < pages - 1) out.push(null);
  return [...out, pages - 1];
}

// Each page's first row: rows fill a page while their measured heights fit `room` (a twentieth of a row's slack —
// 44 rows of 15.17 px measured 43.99); a wrapped row is taller and never split, one taller than the room alone. Pure.
export function pageStarts(heights, room) {
  const starts = [0];
  let used = 0;
  heights.forEach((h, i) => {
    if (i > starts.at(-1) && used + h > room + 0.05 * h) { starts.push(i); used = 0; }
    used += h;
  });
  return starts;
}
// The page holding row i. Pure.
export const pageAt = (starts, i) => Math.max(0, starts.findLastIndex((s) => s <= i));

// A `fit` table (MKT's movers, PORT's book) never scrolls and never cuts: its rows come in pages of what fits whole
// in its panel — the title's chips (the usual menu: 1 · 2 · …) go to a page, PgDn / PgUp turn one, and the cursor
// carries the page with it. Measured again on every resize (maximized: fewer, longer pages).
function paginate(body, t, st, p, ui) {
  const trs = [...t.tBodies[0]?.rows ?? []];
  trs.forEach((tr) => { tr.hidden = false; });
  const h = (el) => el?.getBoundingClientRect().height ?? 0;  // fractional: a 15.17px row is not 15 (offsetHeight)
  const room = body.getBoundingClientRect().height - h(t.tHead) - h(t.tFoot) - h(body.querySelector(".more")) - h(body.querySelector(".find"));
  const starts = pageStarts(trs.map(h), room);           // a wrapped row is taller: pages by the rows' own heights
  const pages = starts.length, page = pageAt(starts, trs.findIndex((tr) => tr.classList.contains("cur")));
  const end = starts[page + 1] ?? trs.length;
  st.starts = starts;
  trs.forEach((tr, i) => { tr.hidden = i < starts[page] || i >= end; });
  if (!t.tFoot && !body.querySelector(".more")) {        // the filler carries the banding on from the page's last row
    const grey = (end - 1) % 2 === 1;
    body.style.setProperty("--band-a", grey ? "var(--bg)" : "var(--stripe)");
    body.style.setProperty("--band-b", grey ? "var(--stripe)" : "var(--bg)");
  }
  const head = body.parentElement?.querySelector(":scope > .h");
  head?.querySelector(".pages")?.remove();
  if (!head || pages < 2) return fitHead(head);          // chips gone: the note may have room again
  const chips = document.createElement("span");
  chips.className = "picks pages";
  chips.innerHTML = pageChips(pages, page).map((k) => (k === null ? `<span class="gap">·</span>`
    : `<span class="${k === page ? "on" : ""}" data-page="${k}">${k + 1}</span>`)).join("");
  chips.querySelectorAll("[data-page]").forEach((c) => c.addEventListener("click", (e) => {
    e.stopPropagation();                                 // a chip, not the title bar: no maximize on a tap
    ui.setCursor(p.id, trs[starts[Number(c.dataset.page)]]?.dataset.key);
  }));
  head.insertBefore(chips, head.querySelector(".ctx"));
  fitHead(head);
}

// No table cuts its text: every text column is at least as wide as its longest cell (colWidths → the header's
// min-width; a sentence column wraps). A `whole` table sits at that natural width (its slack in an empty last cell),
// any other gives its slack to its text. Wider than its panel, `lo` columns give way (.tight), then long text wraps down
// to 24ch (.soft: names and notes on two lines rather than a column lost), then whole columns by dropOrder — the title
// counts them and a click on it maximizes the panel, where they come back. Only when even the essential columns are
// too wide does every text column wrap (.squeeze): longer rows, never "…".
function fitWidth(body, t, cols, whole) {   // every page has the same widths (colWidths): measured once
  t.classList.toggle("natural", !!whole);
  t.classList.remove("tight", "soft", "squeeze");
  t.querySelectorAll(".gone").forEach((c) => c.classList.remove("gone"));
  const over = () => t.scrollWidth > body.clientWidth + 1;
  if (over()) t.classList.add("tight");
  if (over()) t.classList.add("soft");
  let gone = t.classList.contains("tight") ? cols.filter((c) => c.lo).length : 0;
  for (const i of dropOrder(cols)) {
    if (!over()) break;
    for (const row of t.rows) row.cells[i]?.classList.add("gone");
    gone++;
  }
  if (over()) { t.classList.remove("natural", "soft"); t.classList.add("squeeze"); }   // .soft's 24ch floor would outrank it
  const head = body.parentElement?.querySelector(":scope > .h");
  head?.querySelector(".hid")?.remove();
  if (head && gone) {
    const hint = document.createElement("span");
    hint.className = "hid";
    hint.title = "CLICK THE TITLE: THE PANEL WHOLE, EVERY COLUMN";
    hint.textContent = `+${gone} COL${gone > 1 ? "S" : ""}`;
    head.insertBefore(hint, head.querySelector(".ctx"));
  }
  fitHead(head);
}

export function table(body, p, ui) {
  const st = ui.tableState(p);
  let cols = p.picks ? pickCols(p.cols, ui.pickOf(p)) : p.cols;
  const src = followed(p, ui.followKey(p));
  const closed = src.rows.filter((r) => r._closed).length;
  const all = sortRows(src.rows.filter((r) => st.showClosed || !r._closed), sortBy(p.cols, st.sort[0]), st.sort[1]);
  let rows = p.find ? findRows(all, cols, p.key, st.find) : all;        // a `find` table: the field's matches only
  if (rows !== all && st.reveal && st.cursor != null && !rows.some((r) => String(r[p.key]) === String(st.cursor))) {
    st.find = "";                                    // the cursor sent to a row the field hides (a map click): it gives way
    rows = all;
  }
  st.cursor = startCursor(rows, p.key, st.cursor, p.cursor, st.top);   // a new sort: the top row, page 1
  st.top = false;
  if (!rows.length && (p.follows || p.empty)) { body.innerHTML = `<div class="empty">${esc((p.follows && src.context) || p.empty || "NO ROWS")}</div>`; return; }

  const cell = (r, c, rowKey) => {
    if (c.fmt === "spark") return `<td class="${colClass(c)}">${spark(r[c.k])}</td>`;
    const f = fmt(r[c.k], cellFmt(r, c));
    return `<td class="${`${colClass(c)} ${f.cls}`.trim()}" data-cell="${esc(`${p.id}|${rowKey}|${c.k}`)}"${isTextCol(c) ? ` title="${esc(f.text)}"` : ""}>${esc(f.text)}</td>`;
  };
  const every = everyRow(p), share = textShares(cols, every), wide = colWidths(cols, every);
  const wraps = wrapCols(cols, wide);
  if (wraps.length) cols = cols.map((c) => (wraps.includes(c.k) ? { ...c, wrap: true } : c));   // sentences wrap
  const head = cols.map((c) => {
    const on = st.sort[0] === c.k;
    const css = [Object.hasOwn(share, c.k) ? `width:${share[c.k]}%` : "", Object.hasOwn(wide, c.k) && !c.wrap ? `--w:${wide[c.k]}ch` : ""];
    const w = css.some(Boolean) ? ` style="${css.filter(Boolean).join(";")}"` : "";
    return `<th class="${`${colClass(c)} ${on ? "sorted" : ""}`.trim()}"${w} data-col="${esc(c.k)}">${esc(c.label)}${on ? (st.sort[1] === "desc" ? " ▼" : " ▲") : ""}</th>`;
  }).join("");
  const fill = p.whole && !wraps.length ? '<td class="fill"></td>' : "";   // a whole table's slack goes last (else to its sentence)
  const tbody = rows.map((r) => {
    const k = r[p.key];
    const cls = [k === st.cursor ? "cur" : "", r._closed ? "closed" : "", r._stale ? "stale" : "", r._hot ? "hot" : "", r._dn ? "dn" : ""].join(" ").trim();
    return `<tr class="${cls}" data-key="${esc(k)}">${cols.map((c) => cell(r, c, k)).join("")}${fill}</tr>`;
  }).join("");
  const foot = p.total
    ? `<tfoot><tr class="tot">${cols.map((c) => (c.k in p.total ? cell(p.total, c, "__total__") : blankCell(c))).join("")}${fill}</tr></tfoot>`
    : "";
  const more = closed ? `<div class="more" data-act="closed">${st.showClosed ? "− HIDE" : "+ SHOW"} ${closed} CLOSED</div>` : "";
  const find = p.find ? `<label class="find"><input data-field="find" value="${esc(st.find ?? "")}" placeholder="${esc(p.find)}" spellcheck="false" autocomplete="off">`
    + `${st.find?.trim() ? `<span>${rows.length} OF ${all.length}</span>` : ""}</label>` : "";
  body.innerHTML = `${find}<table class="grid-table"><thead><tr>${head}${fill.replaceAll("td", "th")}</tr></thead><tbody>${tbody}</tbody>${foot}</table>${more}`;

  body.querySelectorAll("th[data-col]").forEach((th) => th.addEventListener("click", () => ui.sortBy(p.id, th.dataset.col)));
  body.querySelectorAll("tbody tr").forEach((tr) => tr.addEventListener("click", () => ui.setCursor(p.id, tr.dataset.key)));
  body.querySelector('[data-act="closed"]')?.addEventListener("click", () => ui.toggleClosed(p.id));
  // typing: the rows narrow and the cursor (the map follows it) goes to the best match; Esc empties the field, then
  // leaves it; Enter leaves it on the match (Enter again: the row's own action)
  const box = body.querySelector(".find input");
  box?.addEventListener("input", () => {
    st.find = box.value;
    const hit = st.find.trim() ? findRows(all, cols, p.key, st.find)[0] : null;      // emptied: the cursor stays where it is
    if (hit && String(hit[p.key]) !== String(st.cursor)) ui.setCursor(p.id, hit[p.key]);
    else ui.redraw(p.id);
  });
  box?.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && box.value) { e.preventDefault(); e.stopPropagation(); box.value = ""; box.dispatchEvent(new Event("input")); }
    else if (e.key === "Enter") { e.preventDefault(); box.blur(); }
  });
  // Widths first (fitWidth: lo columns, then whole columns give way; a wrapped sentence makes its row taller), then the
  // pages by the rows' measured heights — measured again on every resize.
  const t = body.querySelector("table.grid-table");
  if (t) {
    const fit = () => {
      if (p.fit) [...t.tBodies[0]?.rows ?? []].forEach((tr) => { tr.hidden = false; });
      fitWidth(body, t, cols, p.whole);
      if (p.fit) paginate(body, t, st, p, ui);
    };
    const ro = new ResizeObserver(fit);
    ro.observe(body);
    ui.onDispose(() => ro.disconnect());
  }
  if (st.reveal) {                                   // only when the cursor moved, not on every refresh
    st.reveal = false;                               // a fit table pages instead (paginate): never scrolled
    if (!p.fit) requestAnimationFrame(() => body.querySelector("tr.cur")?.scrollIntoView({ block: "nearest" }));
  }
}
