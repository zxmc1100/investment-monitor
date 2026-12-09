"""The typed panels, in cells: web/app/render/* and the panel grid of terminal.css. A flow panel (kpi, table, ledger, bars,
heatmap, notes, form, paste, banner) is a list of Lines, so its height is known before it is placed; a chart or a scatter
fills what it is given. `ui` is the App: it holds what the browser keeps in S (cursors, ranges, forms)."""

from __future__ import annotations

from datetime import datetime, timezone
from itertools import accumulate

from monitor.tui.cmd import sort_by, sort_rows
from monitor.tui.fmt import fmt, fmt_date, js_str
from monitor.tui.geo import legend as map_legend, paint_ctx, pixel
from monitor.tui.plot import GAP_FMT, LEAD, MARK, chart_raster, color_of, scatter_raster
from monitor.tui.ranges import (
    chart_modes,
    cut_horizon,
    default_range,
    expand_at,
    growth_anchor,
    last_value,
    legend_rest,
    legend_value,
    normalize,
    range_end,
    range_start,
    rebase,
    regrow,
    slice_from,
    value_at,
    window_mwr,
    window_roi,
)
from monitor.tui.term import (
    AMBER,
    BG,
    CLS,
    CMD,
    CURSOR,
    DIM,
    DN,
    DN_BG,
    FG,
    FIELD,
    GHOST,
    NOTE_BG,
    RULE,
    SEL_BG,
    STRIPE,
    TEXT,
    UP,
    Canvas,
    blend,
    clip,
    pad,
    style,
    tw,
    wrap,
)
from monitor.tui.trades import form_status, paste_summary

COLS = 12
NARROW = 100  # cells: below it every panel takes the whole width (terminal.css @media)
GROWS = {"chart", "scatter", "map"}  # app.js fitRows: a heatmap is fixed rows — grown, only blank lines
LO_BELOW = 60  # a `lo` column gives way in a panel narrower than this (@container 420px)
SPARK_W, MIN_TEXT = 8, 6
WRAP_AT, MIN_WRAP = 60, 24  # render/table.js WRAP_AT: a text column longer wraps (a sentence); terminal.css th.wr 24ch
CHART_MIN, SCATTER_MIN = 6, 8  # plot rows a chart keeps; terminal rows are dearer than 190px
LEGEND_W = 21
OFF_FG = "#4a4a4a"  # a legend line hidden from its chart (chart.js .legend tr.off)
FIELD_ON = "#1f1f1f"
PREVIEW_ROWS, BOX_ROWS = 8, 6
PLACEHOLDER = (
    "Paste rows here — a header is optional; tab, ; or , between fields:\n"
    "Date,Ticker,Action,Shares,Price,PricePerShare\n2025-01-15,SAP.DE,buy,4,961.00,240.00\n"
    "15.01.2025;SAP.DE;buy;4;@240,00   (@ = price per share)"
)


class Line(list):
    """One row: segments (text, fg, bg, bold, act). `act` on a segment or the line: what a click there does; `bg` fills the
    row; `key` a table row's key; `cur` the cursor's row; `sticky` stays on top when scrolled; `caret` the x of the text
    caret; `pop` (x, lines) a list floating under this row; `rule` a ledger's group rule (outside the banding)."""

    act = bg = key = caret = pop = None
    cur = sticky = rule = cont = False  # cont: a wrapped row's next line (same key, band and page)


def seg(text, fg: str = FG, bg: str | None = None, bold: bool = False, act=None) -> tuple:
    return (text, fg, bg, bold, act)


def line(*segs, **attrs) -> Line:
    ln = Line(segs)
    for k, v in attrs.items():
        setattr(ln, k, v)
    return ln


def seg_w(ln) -> int:
    return sum(tw(s[0]) for s in ln)


def cls_fg(cls: str, default: str = FG) -> str:
    return CLS.get(cls) or default


def paint_lines(v: Canvas, lines: list, ui, pid: str, start: int = 0) -> None:
    for y, ln in enumerate(lines[start : start + v.h]):
        bg = ln.bg or BG
        if ln.bg:
            v.fill(0, y, v.w, 1, style(FG, bg))
        if ln.act:
            ui.hit(v.ox, v.oy + y, v.ox + v.w, v.oy + y + 1, ln.act)
        x = 0
        for text, fg, sbg, bold, act in ln:
            nx = v.put(x, y, text, (fg, sbg or bg, bold))
            if act:
                ui.hit(v.ox + x, v.oy + y, v.ox + min(nx, v.w), v.oy + y + 1, act)
            x = nx
        if ln.key is not None:
            ui.row_ys.setdefault(pid, []).append((v.oy + y, ln.key))
        if ln.caret is not None:
            ui.caret = (v.ox + ln.caret, v.oy + y)
        if ln.pop:
            ui.floats.append((v.ox + ln.pop[0], v.oy + y + 1, ln.pop[1]))


def paint_window(v: Canvas, lines: list, ui, pid: str) -> None:
    """A maximized panel: what does not fit scrolls, around the cursor when it has one, its sticky header staying."""
    head = lines[:1] if lines and lines[0].sticky else []
    body = lines[len(head) :]
    room = max(1, v.h - len(head))
    top = ui.pscroll.get(pid, 0)
    cur = next((i for i, ln in enumerate(body) if ln.cur), None)
    if cur is not None:
        top = cur if cur < top else cur - room + 1 if cur >= top + room else top
    top = max(0, min(top, max(0, len(body) - room)))
    ui.pscroll[pid] = top
    paint_lines(v, head, ui, pid)
    paint_lines(v.view(0, len(head), v.w, room), body, ui, pid, top)


# ── kpi ──────────────────────────────────────────────────────────────────────────────────────────
def years_lines(rows: list, w: int) -> list:
    """The calendar-year table a maximized SUMMARY adds: GROWTH and TIME-WEIGHTED always, the euro columns when the rows
    carry them (the private build)."""
    priv = any("gain" in r for r in rows)
    cols = [
        ("YEAR", 7, False),
        *([("FIRST DAY €", 14, True), ("LAST DAY €", 14, True)] if priv else []),
        ("GROWTH", 10, True),
        ("TIME-WEIGHTED", 15, True),
        *([("GAIN €", 14, True)] if priv else []),
    ]
    out = [line(seg(""))]
    out.append(line(seg(" "), *[seg(pad(n, wd, r) + " ", AMBER) for n, wd, r in cols]))

    def cell(v, spec, wd):
        text, cls = fmt(v, spec)
        return seg(pad(text, wd, True) + " ", cls_fg(cls))

    for r in rows:
        segs = [seg(" "), seg(pad(r.get("label"), 7) + " ")]
        if priv:
            segs += [cell(r.get("first"), "eur", 14), cell(r.get("end"), "eur", 14)]
        segs += [cell(r.get("v"), r.get("fmt"), 10), cell(r.get("v2"), r.get("fmt"), 15)]
        if priv:
            segs.append(cell(r.get("gain"), "eur+", 14))
        out.append(line(*segs))
    return out


def kpi_lines(p: dict, w: int, ui) -> list:
    k = p.get("kcols")  # render/kpi.js: a strip of that many columns (MOM's BOOK), room allowing (12 cells each)
    n = k if isinstance(k, int) and k > 0 and w >= 12 * k else 4 if w >= 48 else 2 if w >= 24 else 1
    cw = max(1, (w - 2) // n)
    out, row = [], []

    def cells(it) -> int:  # render/kpi.js `eur`: a € + % pair takes two cells
        return min(2, n) if "eur" in it else 1

    def flush():
        if row:
            # `size` (render/kpi.js): no type sizes here — big is bold, small dim (its plain values too)
            out.append(line(seg(" "), *[seg(pad(it["k"], cw * cells(it)), DIM if it.get("size") == "small" else AMBER,
                                            None, it.get("size") == "big") for it in row]))
            # a value longer than its cell (TOP CORR's names) wraps in it, as the browser's does
            texts = [fmt(it.get("v"), it.get("fmt")) for it in row]
            texts = [(f"({t})", c) if "eur" in it else (t, c) for it, (t, c) in zip(row, texts)]   # € (%), broker-style
            eurs = [fmt(it["eur"], "eur+") if "eur" in it else ("", "") for it in row]
            rows = [wrap(t, max(1, cw * cells(it) - 1 - (tw(e) + 1 if e else 0)))
                    for it, (t, _), (e, _c) in zip(row, texts, eurs)]
            for i in range(max(map(len, rows))):
                vals = [seg(" ")]
                for it, (_t, cls), (e, ecls), lines in zip(row, texts, eurs, rows):
                    plain = DIM if it.get("size") == "small" else FG
                    look = (ui.flash_bg(f"{p['id']}|{it['k']}|v"), it.get("size") != "small")
                    width = cw * cells(it)
                    if e:  # the € first, then the (%)
                        lead = (e + " ") if i == 0 else " " * (tw(e) + 1)
                        vals.append(seg(clip(lead, width), cls_fg(ecls, plain), *look))
                        width = max(0, width - tw(lead))
                    vals.append(seg(pad(lines[i] if i < len(lines) else "", width), cls_fg(cls, plain), *look))
                out.append(line(*vals))
            row.clear()

    for it in p.get("items") or []:
        if it.get("wide"):
            flush()
            out.append(line(seg(" " + clip(it["k"], w - 1), AMBER)))
            text, cls = fmt(it.get("v"), it.get("fmt"))
            out += [line(seg(" " + t, cls_fg(cls))) for t in wrap(text, w - 2)]
            continue
        if sum(map(cells, row)) + cells(it) > n:
            flush()
        row.append(it)
        if sum(map(cells, row)) == n:
            flush()
    flush()
    if p.get("years") and ui.is_max(p):
        out += years_lines(p["years"], w)
    return out


# ── table ────────────────────────────────────────────────────────────────────────────────────────
def followed(p: dict, key) -> tuple:
    """A table following another's cursor shows that key's rows and summary; anything else its own."""
    hit = (p.get("rows_by_key") or {}).get(key) if p.get("follows") and key is not None else None
    if hit:
        return hit.get("rows") or [], hit.get("context") or ""
    return p.get("rows") or [], (p.get("context") or {}).get("text") or ""


def every_row(p: dict) -> list:
    """Every row a table can show (closed ones, each key a follower shows, the total): columns are sized over them all,
    so paging or a leader's cursor never shifts a column sideways (web render/table.js everyRow)."""
    keyed = [r for h in (p.get("rows_by_key") or {}).values() for r in ((h or {}).get("rows") or [])]
    return [*(p.get("rows") or []), *keyed, *([p["total"]] if p.get("total") else [])]


def start_cursor(rows: list, key: str, current, hint, top: bool = False):
    if top:  # a new sort shows the top of the new order: page 1
        return rows[0].get(key) if rows else None

    def find(v):
        return None if v is None else next((r for r in rows if js_str(r.get(key)) == js_str(v)), None)

    hit = find(current) or find(hint)
    return hit[key] if hit else rows[0].get(key) if rows else None


def is_text(c: dict) -> bool:
    return not c.get("fmt") or c.get("fmt") == "text"


def cell_fmt(r: dict, c: dict):
    return (r.get("_fmt") or {}).get(c["k"]) or c.get("fmt")


def text_shares(cols: list, rows: list) -> dict:
    """Two or more text columns share the width the numbers leave in proportion to the longest text each holds."""
    tx = [c for c in cols if is_text(c)]
    if len(tx) < 2:
        return {}
    need = [
        max([tw(c.get("label") or "") + 2, *(tw(fmt(r[c["k"]], cell_fmt(r, c))[0]) for r in rows if c["k"] in r)]) + 2
        for c in tx
    ]
    return {c["k"]: n / sum(need) for c, n in zip(tx, need)}


def wrap_cols(cols: list, wide: dict) -> list:
    """render/table.js wrapCols: the text columns longer than WRAP_AT wrap (sentences, not names)."""
    return [c["k"] for c in cols if is_text(c) and (wide.get(c["k"]) or 0) > WRAP_AT]


def drop_order(cols: list) -> list:
    """render/table.js dropOrder: the columns that give way, from the right — never the first, the first text column
    (what a row is) nor a wrapping one (what a row says); `lo` columns went before. Indices."""
    keep = {0, next((i for i, c in enumerate(cols) if is_text(c)), -1)}
    return [i for i in reversed(range(len(cols))) if i not in keep and not cols[i].get("lo") and not cols[i].get("wrap")]


def col_widths(cols: list, rows: list, w: int, sort_col: str, extra_first: int = 0) -> tuple:
    """Which columns show and how wide, in `w` cells: a table never scrolls sideways and never cuts text (web
    render/table.js fitWidth). Every column keeps its widest cell's width (a sentence, wrap_cols, wraps and takes the
    slack); too wide, `lo` columns go first, then the padding, then long text wraps down to MIN_WRAP, then whole columns
    by drop_order; still too wide, every text column wraps; past that, the rightmost go. (columns — a wrapping one flagged `wrap` —, widths, gap)"""
    need = {}
    for c in cols:
        head = tw(c.get("label") or "") + (2 if sort_col == c["k"] else 0)
        if c.get("fmt") == "spark":
            need[c["k"]] = max(SPARK_W, head)
        else:
            need[c["k"]] = max([head, *(tw(fmt(r[c["k"]], cell_fmt(r, c))[0]) for r in rows if c["k"] in r)])
    if cols:
        need[cols[0]["k"]] += extra_first
    wraps = set(wrap_cols(cols, need))
    cols = [{**c, "wrap": True} if c["k"] in wraps else c for c in cols]

    def size(cs, gap, least=MIN_WRAP):
        return sum(least if c.get("wrap") else need[c["k"]] for c in cs) + gap * max(0, len(cs) - 1)

    shown = [c for c in cols if not c.get("lo")] if w < LO_BELOW else list(cols)
    gap = 2
    if size(shown, gap) > w:
        shown = [c for c in shown if not c.get("lo")]
        gap = 1
    order = [shown[i]["k"] for i in drop_order(shown)]  # what gives way, decided before names wrap
    over = size(shown, gap) > w  # long text (names, notes) wraps down to MIN_WRAP before a whole column is lost
    soft = {c["k"] for c in shown if over and is_text(c) and not c.get("wrap") and need[c["k"]] > MIN_WRAP}
    shown = [{**c, "wrap": True} if c["k"] in soft else c for c in shown]
    for k in order:
        if size(shown, gap) <= w:
            break
        shown = [c for c in shown if c["k"] != k]
    if size(shown, gap) > w:  # even so too wide: every text column wraps
        shown = [{**c, "wrap": True} if is_text(c) else c for c in shown]
    while len(shown) > 1 and size(shown, gap, MIN_TEXT) > w:
        shown = shown[:-1]
    wrapping = [c for c in shown if c.get("wrap")]
    fixed = sum(need[c["k"]] for c in shown if not c.get("wrap")) + gap * max(0, len(shown) - 1)
    room = max(0, w - fixed)
    widths = {c["k"]: need[c["k"]] for c in shown if not c.get("wrap")}
    takers = wrapping or [c for c in shown if is_text(c)]  # the slack: to the sentences, else to the names
    if takers:
        share = text_shares(takers, rows)
        for c in takers:
            widths[c["k"]] = widths.get(c["k"], 0) + (int(room * share[c["k"]]) if share else 0)
        widths[takers[-1]["k"]] += max(0, room - sum(int(room * share[c["k"]]) for c in takers) if share else room)
        for c in wrapping:
            widths[c["k"]] = max(MIN_TEXT, widths[c["k"]])
    elif shown:  # numbers only: spread them across the panel, as a 100% table does
        spare = room // len(shown)
        for c in shown:
            widths[c["k"]] += spare
    # a name that wrapped to save a column but got its whole width after all (a column went anyway) stays one line
    shown = [{**c, "wrap": False} if c["k"] in soft and widths[c["k"]] >= need[c["k"]] else c for c in shown]
    return shown, widths, gap


def view_of(p: dict, pick) -> dict:
    """render/index.js viewOf: a panel with views (OPT's WHAT IF: AHEAD · FOLLOWED) is the one its chips chose."""
    views = p.get("views") or {}
    v = views.get(pick) or views.get(p.get("pick")) or next(iter(views.values()), None)
    return {**v, "picks": p.get("picks"), "pick": p.get("pick"), "views": views} if v else p


def pick_cols(cols: list, pick) -> list:
    """render/table.js pickCols: a table with period chips shows the chosen period's columns only."""
    return [c for c in cols if not c.get("pick") or c["pick"] == pick]


def pick_sort(cols: list, sort_key, old, new):
    """render/table.js pickSort: a sort on one of the old period's columns moves to its twin in the new one."""
    a, b = [c for c in cols if c.get("pick") == old], [c for c in cols if c.get("pick") == new]
    i = next((n for n, c in enumerate(a) if c["k"] == sort_key), None)
    return b[i]["k"] if i is not None and i < len(b) else sort_key


def view_sort(view: dict, sort: list) -> list:
    """render/table.js viewSort: another view keeps the sort while it has that column, else sorts by its own."""
    if any(c.get("k") == sort[0] for c in view.get("cols") or []):
        return sort
    return list(view.get("sort") or [view.get("key"), "asc"])


def shown_rows(p: dict, st: dict, key) -> list:
    """The rows a table shows, in its order: the followed key's (or its own), closed ones only when shown, sorted."""
    src = followed(p, key)[0]
    return sort_rows([r for r in src if st["show_closed"] or not r.get("_closed")], sort_by(p.get("cols"), st["sort"][0]), st["sort"][1])


def table_lines(p: dict, w: int, ui) -> list:
    st = ui.table_state(p)
    src, context = followed(p, ui.follow_key(p))
    closed = sum(1 for r in src if r.get("_closed"))
    rows = shown_rows(p, st, ui.follow_key(p))
    st["cursor"] = start_cursor(rows, p["key"], st["cursor"], p.get("cursor"))
    st["rows"] = rows
    if not rows and (p.get("follows") or p.get("empty")):
        return [
            line(seg(" " + t, DIM)) for t in wrap((p.get("follows") and context) or p.get("empty") or "NO ROWS", w - 2)
        ]
    total = p.get("total")
    pid, cols = p["id"], p.get("cols") or []
    if p.get("picks"):
        cols = pick_cols(cols, ui.pick_of(p))
    every = every_row(p)
    stale = any(r.get("_stale") for r in every)
    shown, widths, gap = col_widths(cols, every, w - 2, st["sort"][0], 2 if stale else 0)
    st["hidden"] = {c["k"] for c in cols} - {c["k"] for c in shown}
    sep = seg(" " * gap)
    head = line(seg(" "), sticky=True)
    for i, c in enumerate(shown):
        on = st["sort"][0] == c["k"]
        label = (c.get("label") or "") + ((" ▼" if st["sort"][1] == "desc" else " ▲") if on else "")
        head.append(
            seg(
                pad(label, widths[c["k"]], c.get("align") == "r"),
                CMD if on or c.get("hl") else AMBER,
                act=("sort", pid, c["k"]),
            )
        )
        if i < len(shown) - 1:
            head.append(sep)
    out = [head]

    def cell(r, c, row_key, row_fg, first):
        wd = widths[c["k"]]
        if c.get("fmt") == "spark":
            text, up = ui.spark_of(r.get(c["k"]), min(wd, SPARK_W))
            return seg(pad(text, wd), UP if up else DN)
        text, cls = fmt(r.get(c["k"]), cell_fmt(r, c))
        fg = CMD if c.get("hl") else row_fg or cls_fg(cls)
        flash = ui.flash_bg(f"{pid}|{js_str(row_key)}|{c['k']}")
        if first and r.get("_stale"):
            return [seg(pad(text, wd - 2), fg, flash), seg(" ●", DN)]
        return seg(pad(text, wd, c.get("align") == "r"), fg, flash)

    def cells(ln, r, row_key, row_fg):
        ln.append(seg(" "))
        for i, c in enumerate(shown):
            s = cell(r, c, row_key, row_fg, i == 0)
            ln.extend(s if isinstance(s, list) else [s])
            if i < len(shown) - 1:
                ln.append(sep)
        return ln

    for r in rows:
        k = r.get(p["key"])
        cur = js_str(k) == js_str(st["cursor"])
        fg = DIM if r.get("_closed") else CMD if r.get("_hot") else DN if r.get("_dn") else None
        # a wrapping column's text over as many lines of this row as it needs (web td.wr): never cut
        parts = {c["k"]: wrap(fmt(r[c["k"]], cell_fmt(r, c))[0], widths[c["k"]]) for c in shown if c.get("wrap") and c["k"] in r}
        first = {**r, **{c: v[0] for c, v in parts.items()}, "_fmt": {**(r.get("_fmt") or {}), **{c: "text" for c in parts}}}
        out.append(cells(line(act=("row", pid, k), key=k, cur=cur, bg=CURSOR if cur else None), first, k, fg))
        for i in range(1, max((len(v) for v in parts.values()), default=1)):
            ln = line(seg(" "), act=("row", pid, k), key=k, cur=cur, bg=CURSOR if cur else None, cont=True)
            for j, c in enumerate(shown):
                more = parts.get(c["k"]) or []
                ln.append(seg(pad(more[i] if i < len(more) else "", widths[c["k"]]), fg or FG))
                if j < len(shown) - 1:
                    ln.append(sep)
            out.append(ln)
    if total:
        ln = line(seg(" "))
        for i, c in enumerate(shown):
            if c["k"] in total:
                s = cell(total, c, "__total__", AMBER, False)
                ln.extend(s if isinstance(s, list) else [s])
            else:
                ln.append(seg(" " * widths[c["k"]]))
            if i < len(shown) - 1:
                ln.append(sep)
        out.append(ln)
    if closed:
        out.append(
            line(seg(f" {'− HIDE' if st['show_closed'] else '+ SHOW'} {closed} CLOSED", DIM), act=("closed", pid))
        )
    return out


# ── ledger, bars, heatmap, notes, banner ─────────────────────────────────────────────────────────
def ledger_lines(p: dict, w: int, ui) -> list:
    rows = [(ln, *fmt(ln.get("v"), ln.get("fmt"))) for ln in p.get("lines") or [] if not ln.get("sep")]
    vw = max((tw(t) for _, t, _ in rows), default=0)
    out = []
    for ln in p.get("lines") or []:
        if ln.get("sep"):
            out.append(line(seg("─" * w, RULE), rule=True))
            continue
        text, cls = fmt(ln.get("v"), ln.get("fmt"))
        fg = AMBER if ln.get("strong") else FG
        out.append(
            line(
                seg(" " + pad(ln.get("op") or "", 2), DIM),
                seg(pad(ln.get("label"), max(1, w - vw - 4)), fg),
                seg(
                    pad(text, vw, True),
                    AMBER if ln.get("strong") else cls_fg(cls),
                    ui.flash_bg(f"{p['id']}|{ln.get('label')}|v"),
                ),
            )
        )
    return out


def bar_text(frac: float, w: int) -> str:
    """A thin bar, half a cell tall as the browser's 7px one, to the half cell."""
    halves = round(max(0.0, min(1.0, frac)) * w * 2)
    return ("▄" * (halves // 2) + ("▖" if halves % 2 else "")).ljust(w)


def _bar_rows(pid: str, rows: list, w: int, ui, flash: bool, parts: bool) -> list:
    top = max([1e-9, *(abs(r.get("v") or 0) for r in rows)])     # a loss is drawn by its size, red (render/bars.js)
    texts = [fmt(r.get("v"), r.get("fmt"))[0] for r in rows]
    vw = max((tw(t) for t in texts), default=0)
    lw = min(max((tw(r.get("label")) for r in rows), default=0), max(8, (w - vw - 3) // 2))
    bw = max(1, (w - lw - vw - 3) if not parts else min(12, (w - lw - vw - 3) // 3))
    out = []
    for r, text in zip(rows, texts):
        zero = (r.get("v") or 0) == 0
        fg = DIM if zero else FG
        ln = line(
            seg(" " + pad(r.get("label"), lw) + " ", fg),
            seg(pad(text, vw, True), fg, ui.flash_bg(f"{pid}|{r.get('label')}|v") if flash else None),
            seg(" "),
            seg(bar_text(abs(r.get("v") or 0) / top, bw), r.get("color") or (DN if (r.get("v") or 0) < 0 else AMBER)),
        )
        if parts and r.get("text"):
            indent = lw + vw + bw + 3
            room = max(8, w - indent - 1)
            first, *more = wrap(r["text"], room)
            ln.append(seg(" " + first, DIM))
            out.append(ln)
            out += [line(seg(" " * (indent + 1) + t, DIM)) for t in more]
        else:
            out.append(ln)
    return out


def bars_lines(p: dict, w: int, ui) -> list:
    sectors, countries, regions = p.get("sectors") or [], p.get("countries") or [], p.get("regions") or []
    if not ui.is_max(p) or (not sectors and not countries):
        return _bar_rows(p["id"], p.get("items") or [], w, ui, True, False)
    half = (w - 2) // 2

    def titled(name, rows):
        return [line(seg(f" {name}", AMBER)), *_bar_rows(p["id"], rows, half, ui, False, True)]

    left = titled("SECTORS", sectors)
    right = [*(titled("REGIONS", regions) if regions else []), *titled("COUNTRIES", countries)]
    out = []
    for i in range(max(len(left), len(right))):
        a = left[i] if i < len(left) else line()
        b = right[i] if i < len(right) else line()
        out.append(line(*a, seg(" " * max(0, half + 2 - seg_w(a))), *b))
    return out


def heat_color(v) -> str | None:
    """Diverging green / red over black, up to 85 %: render/heatmap.js heatColor."""
    if v is None or (isinstance(v, float) and v != v):
        return None
    a = round(min(1, abs(v)) * 85) / 100
    return blend("#00e676" if v >= 0 else "#ff3d3d", a)


def heatmap_lines(p: dict, w: int, ui) -> list:
    labels, cells = p.get("labels") or [], p.get("cells") or []
    if not labels:
        return [line(seg(" NO DATA", DIM))]
    lw = min(max(tw(x) for x in labels), max(6, w // 5))
    cw = max(4, (w - lw - 2) // len(labels))
    out = [line(seg(" " + " " * lw), *[seg(pad(x, cw, True), AMBER) for x in labels])]
    for i, r in enumerate(labels):
        ln = line(seg(" " + pad(r, lw), AMBER))
        for j, c in enumerate(labels):
            v = cells[i][j] if i < len(cells) and j < len(cells[i]) else None
            ln.append(
                seg(
                    pad(fmt(v, p.get("fmt") or "num:2")[0], cw, True),
                    FG,
                    ui.flash_bg(f"{p['id']}|{r}|{c}") or heat_color(v),
                )
            )
        out.append(ln)
    return out


def notes_lines(p: dict, w: int, _ui) -> list:
    out = []
    for it in p.get("items") or []:
        out.append(line(seg(" " + clip(it.get("k"), w - 1), AMBER)))
        out += [line(seg("   " + t, TEXT)) for t in wrap("—" if it.get("v") is None else it.get("v"), max(8, w - 4))]
    return out


def banner_lines(p: dict, w: int, ui) -> list:
    dn = p.get("tone") == "dn"
    fg, bg = (DN, DN_BG) if dn else (AMBER, NOTE_BG)
    text = str(p.get("text") or "")
    title = p.get("title") if p.get("title") and not text.startswith(p["title"]) else None
    right = (p.get("context") or {}).get("text") or ""
    button = seg(f" {p.get('button') or p.get('run')} ", BG, AMBER, True, ("run", p["run"])) if p.get("run") else None
    room = w - 2 - (tw(button[0]) + 1 if button else 0)
    msg = [seg(" ")]
    if title:
        msg += [seg(title, DN if dn else CMD, None, True), seg(" — ", fg)]
    indent = seg_w(msg)
    parts = wrap(text, room - indent) if tw(text) > room - indent else [text]  # never cut: more lines (web .banner .msg)
    msg.append(seg(parts[0], fg))
    msg += [seg(" "), button] if button else []
    out = [line(*msg, bg=bg), *(line(seg(" " * indent), seg(t, fg), bg=bg) for t in parts[1:])]
    if right:
        last = out[-1]
        gap = w - seg_w(last) - 1
        if tw(right) <= gap - 2:
            last += [seg(" " * (gap - tw(right))), seg(right, DIM)]
        else:
            out += [line(seg(" " * max(0, w - 1 - tw(t))), seg(t, DIM), bg=bg) for t in wrap(right, w - 2)]
    return out


# ── form, paste ──────────────────────────────────────────────────────────────────────────────────
def button(text: str, act, ghost: bool = False, on: bool = False) -> tuple:
    if on:
        return seg(f" {text} ", BG, CMD, True, act)
    return seg(f" {text} ", FG, GHOST, False, act) if ghost else seg(f" {text} ", BG, AMBER, True, act)


def _input(ln: Line, x: int, w: int, value: str, on: bool, caret: int, placeholder: str, act) -> None:
    """A one-line text box at x: its text scrolled to keep the caret in view; the placeholder while it is empty."""
    bg = FIELD_ON if on else FIELD
    w = max(1, w)
    if not value and not on:
        ln.append(seg(pad(placeholder, w), DIM, bg, False, act))
        return
    off = max(0, caret - w + 1) if on else 0
    ln.append(seg(pad(value[off:], w) if tw(value[off:]) <= w else value[off : off + w], FG, bg, False, act))
    if on:
        ln.caret = x + caret - off


def form_lines(p: dict, w: int, ui) -> list:
    st, pid = ui.form_state(p), p["id"]
    fields = p.get("fields") or []
    by = {f["k"]: f for f in fields}
    order = [f["k"] for f in fields]
    edit = st.get("edit")
    status = form_status(st["values"], ui.today(), ui.rows_of(p), edit.get("id") if edit else None)
    out = [line(seg(" " + clip(f"EDITING {edit['label']} — SAVE REPLACES IT", w - 2), CMD))] if edit else []
    shown = [f for f in fields if not (f.get("pair") and order.index(f["pair"]) < order.index(f["k"]))]
    lw = max((tw(f.get("label")) for f in shown), default=0) + 1

    def box(ln, f, x, width):
        k = f["k"]
        on, act = ui.field == (pid, k), ("field", pid, k)
        if f.get("kind") == "choice":
            value = str(st["values"].get(k) or (f.get("options") or [""])[0]).upper()
            ln.append(seg(pad(f"{value} ▾", width), CMD, FIELD_ON if on else FIELD, False, act))
            return
        hint = status["derived"].get(k)
        _input(
            ln,
            x,
            width,
            str(st["values"].get(k) or ""),
            on,
            st.get("caret", 0),
            f"= {hint}" if hint else f.get("placeholder") or "",
            act,
        )

    for f in shown:
        ln = line(seg(" " + pad(f.get("label"), lw), AMBER))
        x = 1 + lw
        room = w - x - 1
        if f.get("pair"):
            other = by[f["pair"]]
            word = f" or {other.get('label')} "
            one = max(4, (room - tw(word)) // 2)
            box(ln, f, x, one)
            ln.append(seg(word, AMBER))
            box(ln, other, x + one + tw(word), room - one - tw(word))
        else:
            box(ln, f, x, room)
        sug = st.get("sug") or {}
        if ui.field == (pid, f["k"]) and sug.get("items"):
            ln.pop = (x, suggestion_lines(pid, sug, room))
        out.append(ln)
    if status["text"]:
        fg = DN if status["cls"] == "err" else CMD if status["cls"] == "warn" else DIM if status["cls"] == "dim" else FG
        out += [line(seg(" " + t, fg)) for t in wrap(status["text"], w - 2)]
    else:
        out.append(line())
    field = ui.field
    out.append(
        line(
            seg(" "),
            button("SAVE CHANGES ↵" if edit else "SAVE ↵", ("btn", pid, "@save"), on=field == (pid, "@save")),
            seg(" "),
            button("CANCEL EDIT" if edit else "CLEAR", ("btn", pid, "@clear"), True, field == (pid, "@clear")),
        )
    )
    return out


def suggestion_lines(pid: str, sug: dict, w: int) -> list:
    out = []
    for i, s in enumerate(sug["items"]):
        on = i == sug.get("i", -1)
        bg, fg, hi = (AMBER, BG, BG) if on else (FIELD, FG, CMD)
        tk = pad(s["ticker"], 10)
        out.append(
            line(
                seg(tk + " ", hi, bg),
                seg(pad(s.get("name") or "", max(1, w - 11 - min(tw(s.get("note") or ""), w // 3))), fg, bg),
                seg(clip(s.get("note") or "", w // 3), BG if on else DIM, bg),
                act=("sug", pid, i),
                bg=bg,
            )
        )
    return out


def preview_lines(res: dict, w: int) -> list:
    """The paste preview: one row per pasted row — what will be stored, or the error; warnings in amber."""
    widths = [
        ("LINE", 4, True),
        ("", 1, False),
        ("DATE", 9, False),
        ("TKR", 10, False),
        ("ACTION", 6, False),
        ("SHARES", 10, True),
        ("€/SHARE", 9, True),
        ("TOTAL €", 11, True),
    ]
    used = sum(wd for _, wd, _ in widths) + len(widths) + 2
    note_w = max(4, w - used)
    out = [line(seg(" "), *[seg(pad(n, wd, r) + " ", AMBER) for n, wd, r in widths], seg("NOTE", AMBER))]
    for r in res.get("rows") or []:
        t, err, warn = r.get("trade"), r.get("error"), r.get("warnings") or []
        note = err or " · ".join(warn)
        base = DN if err else CMD if warn else FG
        ln = line(seg(" "), seg(pad(r.get("line"), 4, True) + " ", DIM), seg(("✗" if err else "✓") + " ", base))
        if t:
            ln += [
                seg(pad(fmt(t["date"], "date")[0], 9) + " ", DIM),
                seg(pad(t["ticker"], 10) + " ", base),
                seg(pad(t["action"].upper(), 6) + " ", base),
                seg(pad(fmt(t["shares"], "qty")[0], 10, True) + " ", base),
                seg(pad(fmt(t["pps"], "px")[0], 9, True) + " ", base),
                seg(pad(fmt(t["price"], "eur")[0], 11, True) + " ", base),
            ]
        else:
            ln.append(seg(pad(r.get("text") or "", 9 + 10 + 6 + 10 + 9 + 11 + 5) + " ", base))
        ln.append(seg(clip(note, note_w), base))
        out.append(ln)
    return out


def paste_lines(p: dict, w: int, ui) -> list:
    st, pid = ui.form_state(p), p["id"]
    field = ui.field
    on = field == (pid, "text")
    text, caret = st.get("text") or "", st.get("caret", 0)
    rows = text.split("\n")
    before = text[:caret].split("\n")
    row, col = len(before) - 1, len(before[-1])
    top = st.get("top", 0)
    top = row if row < top else row - BOX_ROWS + 1 if row >= top + BOX_ROWS else top
    st["top"] = top = max(0, min(top, max(0, len(rows) - BOX_ROWS)))
    box_w = max(4, w - 2)
    bg = FIELD_ON if on else FIELD
    act = ("field", pid, "text")
    out = []
    hints = PLACEHOLDER.split("\n") if not text and not on else []
    for i in range(BOX_ROWS):
        ln = line(seg(" "))
        if hints:
            ln.append(seg(pad(hints[i] if i < len(hints) else "", box_w), DIM, bg, False, act))
        else:
            k = top + i
            content = rows[k] if k < len(rows) else ""
            off = max(0, col - box_w + 1) if on and k == row else 0
            ln.append(seg(pad(content[off:], box_w), FG, bg, False, act))
            if on and k == row:
                ln.caret = 1 + col - off
        out.append(ln)
    src = f"FROM {st['file']}" if st.get("file") else ""
    out.append(
        line(
            seg(" "),
            button("PREVIEW", ("btn", pid, "@preview"), on=field == (pid, "@preview")),
            seg(" "),
            button("IMPORT CSV FILE…", ("btn", pid, "@file"), True, field == (pid, "@file")),
            seg(" " + clip(src, max(0, w - 30)), DIM),
        )
    )
    res = st.get("preview")
    if res:
        out += [line(seg(" " + t, DN if res.get("error") else DIM)) for t in wrap(paste_summary(res), w - 2)]
        if not res.get("error"):
            table = preview_lines(res, w)
            if len(table) > PREVIEW_ROWS + 1 and not ui.is_max(p):
                more = len(table) - PREVIEW_ROWS - 1
                table = [*table[: PREVIEW_ROWS + 1], line(seg(f" + {more} MORE — z{p.get('n')} SHOWS THEM ALL", DIM))]
            out += table
        if res.get("ok"):
            n = res["ok"]
            btns = [
                seg(" "),
                button(f"ADD {n} TRADE{'' if n == 1 else 'S'}", ("btn", pid, "@add"), on=field == (pid, "@add")),
            ]
            if st.get("file"):
                btns += [
                    seg(" "),
                    button(
                        f"REPLACE {ui.your_file()} WITH THESE {n}",
                        ("btn", pid, "@replace"),
                        True,
                        field == (pid, "@replace"),
                    ),
                ]
            out.append(line(*btns))
    return out


TIE_WORD = {"allied": "ALLIED", "reported": "REPORTED TIE", "alleged": "ALLEGED TIE", "backs": "IT BACKS"}      # web map.js reachWord / onWord
ON_WORD = {"partners": "PARTNER OF", "treaty ally": "TREATY ALLY OF", "backs": "BACKED BY"}


def reach_lines(p: dict, cur) -> list[str]:
    """The cursor's reach (Atlynx's influence, proxies, partners), its ties, who reaches it, the militia sites it backs
    or hosts: one line a kind."""
    r, nodes = p.get("reach") or {}, p.get("nodes") or {}
    if cur not in nodes:
        return []
    nm = lambda q: (nodes.get(q) or {}).get("name") or q
    kinds: dict[str, list] = {}
    if backs := [iso for iso, n in nodes.items() if n.get("bk") == cur]:      # breakaways it backs (zones: the browser)
        kinds[TIE_WORD["backs"]] = backs
    if bk := nodes[cur].get("bk"):
        kinds[ON_WORD["backs"]] = [bk]
    for kind, targets in (r.get("inf") or {}).get(cur, []):
        kinds.setdefault(TIE_WORD.get(kind, kind.upper()), []).extend(targets)
    for a, b, kind in r.get("ties") or []:
        if cur in (a, b):
            kinds.setdefault(TIE_WORD.get(kind, kind.upper()), []).append(b if a == cur else a)
    for st, rows in (r.get("inf") or {}).items():
        for kind, targets in rows:
            if cur in targets:
                kinds.setdefault(ON_WORD.get(kind, f"{kind.upper()} OF"), []).append(st)
    out = [f"{cur} {k}: {' · '.join(map(nm, v))}" for k, v in kinds.items()]
    if ms := nodes[cur].get("ms"):
        out.append(f"{cur} MILITIA SITES: " + " · ".join(f"{g} {k}" for g, k in ms))
    return out


MAP_MIN_W = 20       # narrower: the card alone
MAP_MIN = 10         # rows the map keeps in the grid (like CHART_MIN)
MAP_MAX_W = 400      # the server's widest grid
CARD_MAX = 6         # card lines under the picture (legend + the cursor's), the rest counted
LEGEND_MAX = 3       # legend lines, the rest counted


def _wrapped(text: str, w: int, fg: str) -> list:
    """A card line wrapped at words within the panel (never "…"), the continuation indented."""
    parts = wrap(text, max(8, w - 2))
    rest = wrap(" ".join(parts[1:]), max(8, w - 4)) if len(parts) > 1 else []
    return [line(seg(" " + parts[0], fg)), *[line(seg("   " + q, fg)) for q in rest]]


def _ground(p: dict, cur) -> str | None:
    """The ground the cursor's country does not hold (web map.js card): who holds it, counted."""
    seen: dict = {}
    for a in p.get("areas") or []:
        if cur not in (a.get("claimants") or []):
            continue
        holder = a.get("holder") or (a.get("label") if a.get("kind") != "self" else None)   # the payload drops it when the label says it
        who = (holder or "contested" if a.get("kind") == "contested" else f"{'active:' if a.get('kind') == 'presence' else 'held by'} {holder or 'self-rule'}"
               + (f", backed by {a['backer']}" if a.get("backer") else ""))
        seen[who] = seen.get(who, 0) + 1
    if not seen:
        return None
    return f"{cur} GROUND IT DOES NOT HOLD: " + " · ".join(f"{k} ({n})" if n > 1 else k for k, n in seen.items())


def map_lines(p: dict, w: int, ui) -> list:
    """The card under GEO's map: the cursor's country's own lines for the view (web map.js card) — CONTROL what it
    reaches and the ground it does not hold, TRADE / TRADE WAR its record, SHIPPING its ports, a data view its value."""
    view = ui.pick_of(p) or p.get("pick")
    nodes, cur = p.get("nodes") or {}, ui.follow_key(p)
    n = nodes.get(cur) or {}
    texts: list = []                         # (text, colour)
    if view == "CONTROL":
        texts += [(t, AMBER) for t in reach_lines(p, cur)]
        if ground := _ground(p, cur):
            texts.append((ground, TEXT))
    elif view == "TRADE":
        pairs = lambda xs: " · ".join(f"{q} {s:.1f} %" for q, s in xs or []) or "not reported"   # noqa: E731
        texts += [(f"{cur or '—'} EXPORTS {n.get('ty') or ''} → {pairs(n.get('tx'))}", AMBER),
                  (f"{cur or '—'} IMPORTS ← {pairs(n.get('tm'))}", AMBER)]
    elif view == "TRADE WAR":
        on, mine = (n.get("tw") or [None, None])
        who = " · ".join(f"{q} {k}" for q, k in n.get("twho") or []) or "—"
        texts += [(f"{cur or '—'}: {on or 0} WTO TRADE-DEFENCE MEASURES ON ITS GOODS SINCE 1995 · {who}", AMBER),
                  (f"ITS OWN: {mine or 0} · RETALIATES VS US: "
                   + (f"{n['ret'][0]} OF {n['ret'][1]} IN FORCE (ITA)" if n.get("ret") else "—"), TEXT)]
    elif view == "SHIPPING":
        texts += [(f"{cur} port {name} · {k:,} vessels", AMBER) for name, k in n.get("ports") or []]   # PortWatch
    elif cur in nodes:
        key = {"WAR": "deaths", "TENSION": "gpr", "SANCTIONS": "regimes", "TARIFFS": "tar", "EXPOSURE": "held", "BLOCS": "align",
               "MINERALS": "min", "ENERGY": "en"}.get(view)
        names = p.get("mineral_names") or []
        v = n.get(key)
        if key == "min":                     # the largest world share of any one mineral (web map.js viewPaint)
            v = max((m[1] for m in v), default=None) if v else None
        elif key in ("en", "tar"):           # the fossil share of its power / US tariff headings naming it
            v = v[0] if v else None
        elif key == "regimes":               # EU regimes + US OFAC programs
            v = len(n.get("regimes") or []) + len(n.get("us") or []) or None
        text = (v or "—") if key == "align" else fmt(v, "int" if key in ("deaths", "regimes", "tar") else "num:1")[0]
        tail = (" · ".join(f"{names[i] if i < len(names) else '?'} #{r}" for i, _, r in (n.get("min") or [])[:3])
                if key == "min" else f"% fossil of {n['en'][1]} GW · " + " ".join(f"{f} {gw}" for f, gw in n["en"][2])
                if key == "en" and n.get("en") else "" if key == "en" else " ".join(n.get("blocs") or []))
        texts.append((f"{cur} {n.get('name') or ''}  {text}  {tail}".rstrip(), AMBER))
        if key == "held":                    # what makes up the share, a fund with how much of it is there
            for nm, pct, there in n.get("hp") or []:
                texts.append((f"   {nm} {pct:.1f} %" + (f" · ETF, {there:.1f} % of it in {n.get('name')}" if there is not None else ""), TEXT))
    return [ln for text, fg in texts for ln in _wrapped(text, w, fg)]


def _legend_lines(rows: list, w: int, most: int) -> list:
    """■ swatches of what was drawn, whole items wrapped onto at most `most` lines; what does not fit counted (+N)."""
    width = lambda items: 1 + sum(tw(label) + 4 for label, _ in items)   # noqa: E731
    packed: list = [[]]
    for item in rows:
        if packed[-1] and width([*packed[-1], item]) > w:
            packed.append([])
        packed[-1].append(item)
    keep, hidden = packed[:most], sum(map(len, packed[most:]))
    while hidden and keep[-1] and width(keep[-1]) + len(f"+{hidden}") > w:
        keep[-1].pop()
        hidden += 1
    out = [line(seg(" "), *[x for label, colour in items for x in (seg("■ ", colour), seg(label + "  ", DIM))]) for items in keep]
    if hidden:
        out[-1].append(seg(f"+{hidden}", DIM))
    return out


def _picture(p: dict, view: str, cur, g: dict) -> tuple:
    """(rows of (text, fg, bg) runs, legend rows) for the server's grid: ▀ = the upper pixel on the lower one."""
    isos, zones = g.get("isos") or [], g.get("zones") or []
    ctx = paint_ctx(view, p, cur, g.get("mc") or {}, zones)
    runs = lambda rows: [[i for i, k in row for _ in range(k)] for row in rows]   # noqa: E731
    colour = [[pixel(ctx, isos[c] if c >= 0 else None, zones[z] if z >= 0 else None) for c, z in zip(cr, zr)]
              for cr, zr in zip(runs(g.get("c") or []), runs(g.get("z") or []))]
    out = []
    for top, bottom in zip(colour[0::2], colour[1::2]):
        row: list = []
        for fg, bg in zip(top, bottom):
            if row and row[-1][1] == fg and row[-1][2] == bg:
                row[-1] = (row[-1][0] + "▀", fg, bg)
            else:
                row.append(("▀", fg, bg))
        out.append(row)
    return out, map_legend(ctx)


def draw_map(v: Canvas, p: dict, ui) -> None:
    """GEO's map (web render/map.js): the server's pixel grid (geo/raster.py) boxed to the cursor's country, filling
    the panel, coloured as the browser colours it (tui/geo.py), a card under it — the legend of what was drawn, then the
    cursor's own lines."""
    view, cur = ui.pick_of(p) or p.get("pick"), ui.follow_key(p)
    info = map_lines(p, v.w, ui)
    budget = max(1, min(CARD_MAX, v.h // 3))       # the card: the legend first, then the cursor's lines
    rows = v.h - 1 - min(len(info), budget - 1)
    g = ui.map_raster(cur, min(v.w, MAP_MAX_W), 2 * rows) if v.w >= MAP_MIN_W and rows >= 3 else None
    pic, legend = [], []
    if g:
        memo = ("map", p.get("id"), ui.gen, tuple(g.get("box") or ()), g.get("w"), g.get("h"), view, js_str(cur))
        if memo not in ui.memo:
            ui.memo[memo] = _picture(p, view, cur, g)
        pic, legend = ui.memo[memo]
    leg = _legend_lines(legend, v.w, min(LEGEND_MAX, budget))
    room = max(0, budget - len(leg))
    if len(info) > room:
        info = [*info[: max(0, room - 1)], line(seg(f" +{len(info) - max(0, room - 1)} LINES · z MAXIMIZES", DIM))][:room]
    rows = v.h - len(leg) - len(info)
    top = max(0, len(pic) - rows) // 2             # a longer legend: the picture gives way evenly, its country kept central
    for y, row in enumerate(pic[top : top + rows]):
        x = 0
        for text, fg, bg in row:
            v.put(x, y, text, style(fg, bg))
            x += len(text)
    if not g and v.w >= MAP_MIN_W:
        v.put(1, 0, "NO MAP YET", style(DIM))
    paint_lines(v.view(0, rows, v.w, v.h - rows), [*leg, *info], ui, p.get("id"))


LINES = {
    "kpi": kpi_lines,
    "table": table_lines,
    "ledger": ledger_lines,
    "bars": bars_lines,
    "heatmap": heatmap_lines,
    "notes": notes_lines,
    "banner": banner_lines,
    "form": form_lines,
    "paste": paste_lines,
    "map": map_lines,
}


def panel_lines(p: dict, w: int, ui) -> list | None:
    """A flow panel's lines; None for a chart or a scatter; a line saying so for a type this client does not know."""
    if p.get("type") in ("chart", "scatter", "map"):
        return None
    render = LINES.get(p.get("type"))
    if render is None:
        return [line(seg(f" UNKNOWN PANEL TYPE {p.get('type')}", DIM))]
    return render(p, w, ui)


def failed_text(p: dict, e: Exception) -> str:
    return f"PANEL {p.get('id')} FAILED: {type(e).__name__}: {e}"


def safe_lines(p: dict, w: int, ui) -> list | None:
    """One panel that cannot draw (a payload this client does not understand) says so; the rest of the screen stands."""
    try:
        return panel_lines(p, w, ui)
    except Exception as e:
        if ui.strict:
            raise
        return [line(seg(" " + failed_text(p, e), DN))]


# ── chart ────────────────────────────────────────────────────────────────────────────────────────
def chart_source(p: dict, key):
    """What a chart draws: its own x/series, or — following a table — the cursor row's block. An x sent as whole days
    (`xd`, common.day_steps) comes back as epoch seconds (render/chart.js)."""
    if not p.get("follows"):
        return _with_x(p)
    blk = (p.get("series_by_key") or {}).get(key)
    if blk is None and p.get("series"):
        blk = {}  # a row without a block: the shared lines alone (PORT's ROI chart; the public view drops every row's)
    if blk is None:
        return None
    if blk.get("x") or blk.get("xd"):
        return _with_x(blk)
    hide = set(blk.get("hide") or [])
    return {
        "x": p.get("x"),
        "series": [*(blk.get("series") or []), *(s for s in p.get("series") or [] if s.get("name") not in hide)],
        "note": blk.get("note"),
    }


def _with_x(o: dict) -> dict:
    return {**o, "x": [d * 86400 for d in accumulate(o["xd"])]} if o.get("xd") else o


LEVEL = "#ffa028"  # a price chart's average cost, dashed (chart.js LEVEL)


def trade_tip(t: dict, now=None) -> list:
    """render/chart.js tradeTip: a trade marker's tip — the trade, then the shares held and average cost before → after
    (the cost's move in %), a sale's gain over the cost it sold — and, with the line's last price `now`, its move since."""
    avg = t["avg"]
    move = f" ({fmt((avg[1] / avg[0] - 1) * 100, 'pct+')[0]})" if avg[0] is not None and avg[1] is not None and avg[0] else ""
    gain = t.get("gain")
    cost = t["amount"] - gain if gain is not None else 0
    return [
        f"{t['side']} {fmt(t['shares'], 'num:4')[0]} @ {fmt(t['pps'], 'num:2')[0]} = {fmt(t['amount'], 'eur')[0]}",
        f"HELD {fmt(t['held'][0], 'num:4')[0]} → {fmt(t['held'][1], 'num:4')[0]}",
        f"AVG COST {fmt(avg[0], 'num:2')[0]} → {fmt(avg[1], 'num:2')[0]}{move}",
        *([f"GAIN {fmt(gain, 'eur+')[0]}" + (f" ({fmt(gain / cost * 100, 'pct+')[0]})" if cost > 0 else "")]
          if gain is not None else []),
        *([f"SINCE {fmt((now / t['pps'] - 1) * 100, 'pct+')[0]} · NOW {fmt(now, 'num:2')[0]}"] if now is not None and t["pps"] else []),
    ]


def spread_line(a: dict, b: dict) -> dict:
    """render/chart.js spreadLine: two lines left — the first's lead over the second, day by day, in the chart's unit."""
    yb = b.get("y") or []
    gap = [None if v is None or i >= len(yb) or yb[i] is None else v - yb[i] for i, v in enumerate(a.get("y") or [])]
    return {"name": f"{a['name']}−{b['name']}", "y": gap}  # no spaces: fits the legend


def chart_model(p: dict, ui) -> dict | None:
    """render/chart.js's data stage: horizon, range, view. Kept until the payload, the row or a chip changes."""
    pid, key = p["id"], ui.follow_key(p)
    drawn = (chart_source(p, key) or {}).get("series") or []
    bench = [s.get("name") for s in drawn if s.get("role") == "bench"]
    hid = ui.hidden_lines(pid, bench) if p.get("legend") == "rank" else set()
    # a line with a `toggle` (PORT's row line, whichever row) hides under that one name: hidden as the cursor moves
    off = frozenset(hid | {s.get("name") for s in drawn if s.get("toggle") in hid})
    memo = ("model", pid, ui.gen, key, repr(ui.ranges.get(pid)), ui.modes.get(pid), ui.horizons.get(pid), off)
    if memo in ui.memo:
        return ui.memo[memo]
    m = ui.memo[memo] = _chart_model(p, ui, key, off)
    return m


def _chart_model(p: dict, ui, key, off: frozenset) -> dict | None:
    raw = chart_source(p, key)
    if not raw or not raw.get("x") or len(raw["x"]) < 2 or not raw.get("series"):
        return None
    pid = p["id"]
    horizon = None
    if p.get("horizons"):
        horizon = ui.horizons.get(pid) if ui.horizons.get(pid) in p["horizons"] else p.get("horizon")
    # a price with an average cost (`pnl_base`: SEC's PRICE): that cost as a dashed level
    base = raw.get("pnl_base")
    level = [{"name": "AVG COST", "kind": "line", "color": LEVEL, "dash": True, "nolegend": True, "y": [base] * len(raw["x"])}]
    src = {**raw, "series": expand_at([*raw["series"], *(level if base else [])], len(raw["x"]))}
    if horizon:
        src = {
            **src,
            **cut_horizon(src["x"], src["series"], p.get("today_idx"), {"6M": 6, "1Y": 12, "3Y": 36}[horizon]),
        }
    dflt = default_range(p)
    saved = ui.ranges.get(pid, dflt)
    if isinstance(saved, str) and saved != dflt and saved not in (p.get("ranges") or []):
        saved = dflt  # a named range another view of the panel left (WHAT IF's FOLLOWED): not this chart's
    rng = (saved.get("prev") or dflt) if isinstance(saved, dict) and saved.get("key") != key else saved
    dragged = isinstance(rng, dict)
    modes = chart_modes(p, src["series"]) if src["x"] is p.get("x") else []
    mode = ui.modes.get(pid) if ui.modes.get(pid) in modes else modes[0] if modes else None
    start = range_start(src["x"], rng)
    inception = start <= src["x"][0]
    has_inv = isinstance(p.get("inv"), list)
    twr, mwr = mode == "TWR", mode == "MWR" and has_inv
    roi_win = mode == "ROI" and rng != "ALL" and has_inv
    grow = p.get("growth") and rng != "ALL"  # a growth chart: from its 0 % — the point before, when that near
    sliced = slice_from(src["x"], src["series"], start, range_end(rng),
                        twr or mwr or roi_win or (grow and growth_anchor(src["x"], start)))
    x = sliced["x"]
    inv = p["inv"][sliced["start"] : sliced["start"] + len(x)] if mwr or roi_win else None
    series = (
        normalize(sliced["series"], sliced["start"] == 0)
        if twr
        else window_mwr(sliced["series"], inv, x, start, inception)
        if mwr
        else window_roi(sliced["series"], inv, inception)
        if roi_win
        else regrow(sliced["series"])
        if grow
        else rebase(sliced["series"])
        if p.get("rebase")
        else sliced["series"]
    )
    lines = [s for s in series if s.get("kind") not in ("markers", "band") and not s.get("nolegend")]
    today = p.get("today_idx") if p.get("horizons") and p.get("today_idx") else None  # a future alone: its end
    rest = legend_rest(len(x), today, sliced["start"])
    legend = []
    if p.get("legend") == "rank":
        legend = sorted(
            lines, key=lambda s: -(value_at(s["y"], rest) if value_at(s["y"], rest) is not None else float("-inf"))
        )
    # two lines left: the first's lead over the second in a pane below (chart.js; no alpha: RISK's is the one)
    shown = [s for s in lines if s.get("name") not in off]
    gfmt = GAP_FMT.get(p.get("yfmt"), "num+")
    spread = spread_line(*shown) if legend and len(shown) == 2 else None
    return {
        "off": off,
        "gaps": [spread] if spread else [],
        "gfmt": gfmt,
        "x": x,
        "series": series,
        "start": sliced["start"],
        "rest": rest,
        "today": today - sliced["start"] if today is not None else None,
        "legend": legend,
        "lines": lines,
        "base": base,
        "now": next((last_value(s["y"]) for s in src["series"] if s.get("role") == "primary"), None),  # a trade's tip
        "range": rng,
        "dragged": dragged,
        "default": dflt,
        "modes": modes,
        "mode": mode,
        "horizon": horizon,
        "key": key,
    }


def iso_at(x: float) -> str:
    return datetime.fromtimestamp(x, timezone.utc).date().isoformat()


def chips_line(p: dict, m: dict) -> Line | None:
    pid = p["id"]
    segs: list = []
    for r in p.get("ranges") or []:
        on = r == m["range"]
        segs += [seg(f" {r} ", FG if on else DIM, GHOST if on else None, False, ("range", pid, r)), seg(" ")]
    if m["dragged"]:
        segs += [seg(f" {fmt_date(iso_at(m['x'][0]))}–{fmt_date(iso_at(m['x'][-1]))} ", FG, GHOST), seg(" ")]
    if segs and (m["modes"] or p.get("horizons")):
        segs.append(seg(" "))
    for mode in m["modes"]:
        on = mode == m["mode"]
        segs += [seg(f" {mode} ", BG if on else DIM, AMBER if on else None, False, ("mode", pid, mode)), seg(" ")]
    if m["modes"] and p.get("horizons"):
        segs.append(seg(" "))
    for h in p.get("horizons") or []:
        on = h == m["horizon"]
        segs += [seg(f" {h} ", BG if on else DIM, AMBER if on else None, False, ("hz", pid, h)), seg(" ")]
    return line(*segs) if segs else None


def blit(v: Canvas, x: int, y: int, cells: list) -> None:
    for r, row in enumerate(cells):
        if y + r >= v.h:
            return
        chs, sts, i = v.ch[v.oy + y + r], v.st[v.oy + y + r], v.ox + x
        for c, (ch, fg, bg) in enumerate(row[: max(0, v.w - x)]):
            chs[i + c], sts[i + c] = ch, (fg, bg, False)


def draw_chart(v: Canvas, p: dict, ui) -> None:
    pid = p["id"]
    m = chart_model(p, ui)
    if not m:
        v.put(1, 0, "NO DATA", style(DIM))
        return
    top = 0
    chips = chips_line(p, m)
    if chips:
        paint_lines(v.view(0, 0, v.w, 1), [chips], ui, pid)
        top = 1
    legend_w = LEGEND_W if m["legend"] and v.w >= 44 else 0
    w, h = v.w - legend_w, v.h - top
    low_h = max(5, round(h * 0.4)) if m["gaps"] and h >= 12 else 0  # the gap pane: two fifths, under the lines
    memo = ("raster", pid, ui.gen, m["key"], repr(m["range"]), m["mode"], m["horizon"], w, h, m["off"])
    rasters = ui.memo.get(memo)
    if rasters is None:
        rasters = ui.memo[memo] = _rasters(p, m, w, h - low_h, low_h)
    raster, low = rasters
    if raster is None:
        v.put(1, top, "NO DATA", style(DIM))
        return
    panes = [(v.view(0, top, w, h - low_h), raster)] + ([(v.view(0, top + h - low_h, w, low_h), low)] if low else [])
    ui.plots[pid] = {"raster": raster, "x": v.ox, "model": m}
    idx = ui.cross.get(pid)
    idx = None if idx is None else min(idx, len(m["x"]) - 1)
    sel = ui.sel.get(pid)
    for plot, ras in panes:
        blit(plot, 0, 0, ras.cells)
        ui.hit(plot.ox + ras.left, plot.oy, plot.ox + ras.left + ras.pw, plot.oy + ras.ph, ("plot", pid))
        if sel:
            a, b = sorted(ras.col_of(min(i, len(m["x"]) - 1)) for i in sel)
            for r in range(ras.ph):
                plot.paint_bg(a, r, b - a + 1, SEL_BG)
        if idx is not None:
            col = ras.col_of(idx)
            for r in range(ras.ph):
                if plot.ch[plot.oy + r][plot.ox + col] == " ":
                    plot.put(col, r, "│", style(AMBER))
                plot.paint_bg(col, r, 1, "#2a2015")
    at = m["rest"] if idx is None else idx
    if legend_w:
        lv = v.view(w, top, legend_w, h)
        lv.put(0, 0, fmt_date(iso_at(m["x"][at])), style(DIM))
        vw = 9
        cur = ui.legend_at.get(pid) if ui.focus == pid else None  # j k pick a line on a focused chart, x hides it
        rows = ([s for s in m["legend"] if s.get("name") not in m["off"]]
                + [s for s in m["legend"] if s.get("name") in m["off"]])[: h - 1]  # the hidden under the shown
        for r, s in enumerate(rows, 1):
            name, off = s.get("name"), s.get("name") in m["off"]
            bg = CURSOR if name == cur else BG
            lv.put(0, r, pad(name, legend_w - vw - 1), style(OFF_FG if off else color_of(s, m["series"].index(s)), bg))
            text, cls = fmt(legend_value(m["series"], s, at, m["today"]), p.get("yfmt"))
            lv.put(legend_w - vw - 1, r, pad(text, vw, True), style(OFF_FG if off else cls_fg(cls), bg))
            ui.hit(lv.ox, lv.oy + r, lv.ox + legend_w, lv.oy + r + 1, ("legend", pid, name))
        for i, g in enumerate(m["gaps"]):  # the gap pane's lines, a row apart
            r = len(rows) + 2 + i
            if r < h:
                lv.put(0, r, pad(g["name"], legend_w - vw - 1), style(LEAD["line"]))
                text, cls = fmt(value_at(g["y"], at), m["gfmt"])
                lv.put(legend_w - vw - 1, r, pad(text, vw, True), style(cls_fg(cls)))
    elif idx is not None and m["lines"]:  # no legend to read it from: the point under the cursor, in the plot
        y, base = value_at(m["lines"][0]["y"], idx), m["base"]  # with a base: its P&L % too (chart.js pointTip)
        pct = f"{fmt((y / base - 1) * 100, 'pct+')[0]} " if base and y is not None else ""
        text = f" {fmt_date(iso_at(m['x'][idx]))} {fmt(y, p.get('yfmt'))[0]} {pct}"
        # on a trade's marker (a price chart): the trade, and what it did to the holding, on the rows below
        trades = [s["trade"] for s in m["series"] if s.get("trade") and idx < len(s["y"]) and s["y"][idx] is not None]
        for r, line in enumerate([text, *(f" {t_} " for t in trades for t_ in trade_tip(t, m["now"]))]):
            if r < raster.ph:
                plot.put(max(raster.left, w - tw(line)), r, line, style(AMBER, "#1a1200"))


def _rasters(p: dict, m: dict, w: int, h: int, low_h: int) -> tuple:
    """The lines' raster (a hidden one drawn as nothing, so every other keeps its colour) and, with `low_h`, the gap
    pane's under it: the lead green above zero and red below, over an area of the same colours, zero
    dashed — the time labels under it alone, both plots starting at the same column (render/chart.js)."""
    drawn = [
        {**s, "y": []}
        if s.get("name") in m["off"] and s.get("kind") not in ("markers", "band") and not s.get("nolegend")
        else s
        for s in m["series"]
    ]
    # each shown line's last value tagged on the right (crowded ones nudged apart), the gap pane's as well
    shown = [s for s in m["lines"] if s.get("name") not in m["off"]]
    tags = (
        [(last_value(s["y"]), color_of(s, m["series"].index(s)), fmt(last_value(s["y"]), p.get("yfmt"))[0]) for s in shown]
        if m["legend"]
        else []
    )
    gap = m["gaps"][0] if m["gaps"] else None
    low_tags = [
        (v, LEAD["dn"] if v < 0 else LEAD["up"], fmt(v, m["gfmt"])[0])
        for g in (gap,)
        if g and (v := last_value(g["y"])) is not None
    ] if low_h and tags else []
    right = max((len(t[2]) + 3 for t in tags + low_tags if t[0] is not None), default=0)
    args = (m["x"], drawn, w, h, p.get("yfmt"), p.get("vlines"), p.get("vlabels"), m["base"])
    raster = chart_raster(*args, dates=not low_h, tags=tags, right_min=right)
    if not low_h or raster is None:
        return raster, None
    part = lambda f: [None if v is None else f(v, 0) for v in gap["y"]]  # noqa: E731
    zero = [None if v is None else 0 for v in gap["y"]]
    side = lambda keep: [v if v is not None and keep(v) else None for v in gap["y"]]  # noqa: E731
    low_series = [
        {"kind": "band", "lo": zero, "hi": part(max), "color": LEAD["up"]},
        {"kind": "band", "lo": part(min), "hi": zero, "color": LEAD["dn"]},
        {"kind": "line", "y": [0] * len(gap["y"]), "color": MARK, "dash": True},
        {"kind": "line", "y": side(lambda v: v >= 0), "color": LEAD["up"]},
        {"kind": "line", "y": side(lambda v: v <= 0), "color": LEAD["dn"]},
    ]
    low = chart_raster(m["x"], low_series, w, low_h, m["gfmt"], left_min=raster.left, tags=low_tags, right_min=right)
    if low and low.left > raster.left:  # the wider labels set both
        raster = chart_raster(*args, dates=False, left_min=low.left, tags=tags, right_min=right)
    return raster, low


def draw_scatter(v: Canvas, p: dict, ui) -> None:
    """render/scatter.js: a scatter following a table adds the cursor row's series (OPT's frontier: the move to it)."""
    key = ui.follow_key(p) if p.get("follows") else None
    extra = ((p.get("series_by_key") or {}).get(key) or {}).get("series") or [] if key is not None else []
    memo = ("scatter", p["id"], ui.gen, v.w, v.h, js_str(key) if key is not None else None)
    if memo not in ui.memo:
        ui.memo[memo] = scatter_raster([*(p.get("series") or []), *extra], v.w, v.h, p.get("xfmt"), p.get("yfmt"),
                                       p.get("xlabel"), p.get("ylabel"))
    raster = ui.memo[memo]
    if raster is None:
        v.put(1, 0, "NO DATA", style(DIM))
        return
    blit(v, 0, 0, raster.cells)


# ── the grid ─────────────────────────────────────────────────────────────────────────────────────
def place(panels: list, cols: int = COLS) -> list:
    """CSS grid auto-placement, sparse: each panel at the first spot after the last that holds its span. (panel, row, col,
    span, rows) in the panels' order."""
    taken: set = set()
    r = c = 0
    out = []
    for p in panels:
        span = min(cols, int(p.get("span") or cols))
        rows = int(p.get("rows_span") or 1)
        while True:
            if c + span > cols:
                r, c = r + 1, 0
                continue
            if all((r + i, c + j) not in taken for i in range(rows) for j in range(span)):
                break
            c += 1
        taken |= {(r + i, c + j) for i in range(rows) for j in range(span)}
        out.append((p, r, c, span, rows))
        c += span
    return out


def row_heights(placed: list, needs: dict, room: int) -> list:
    """Every row at least what its panels need; spare height to rows holding a chart, frontier or heatmap (none: the last
    row), levelled as 1fr rows are. app.js fitRows, terminal.css #grid."""
    n = max((r + rows for _, r, _, _, rows in placed), default=0)
    h = [0] * n
    for p, r, _, _, rows in placed:
        if rows == 1:
            h[r] = max(h[r], needs[p["id"]])
    for p, r, _, _, rows in placed:
        short = needs[p["id"]] - sum(h[r : r + rows])
        for i in range(rows if short > 0 else 0):
            h[r + i] += short // rows + (1 if i < short % rows else 0)
    grow = [False] * n
    for p, r, _, _, _ in placed:
        grow[r] = grow[r] or bool(p.get("grow")) or (p.get("type") in GROWS and not p.get("fit"))
    if n and not any(grow):
        grow[-1] = True
    spare = room - sum(h)
    while spare > 0 and any(grow):
        rows_up = [i for i in range(n) if grow[i]]
        low = min(h[i] for i in rows_up)
        lowest = [i for i in rows_up if h[i] == low]
        above = min((h[i] for i in rows_up if h[i] > low), default=None)
        step = max(1, min(spare // len(lowest), (above - low) if above is not None else spare))
        for i in lowest:
            if spare <= 0:
                break
            h[i] += step
            spare -= step
    return h


def layout(panels: list, w: int, room: int, ui) -> tuple:
    """Where every panel goes and what it holds: ([(panel, x, y, w, h, lines)], total height)."""
    cols = COLS if w >= NARROW else 1
    single = [{**p, "span": 1, "rows_span": 1} for p in panels] if cols == 1 else panels
    placed = place(single, cols)
    edge = [round(i * (w + 1) / cols) for i in range(cols + 1)]

    def width(c, span):
        return edge[c + span] - edge[c] - 1

    # tables a chart or a table follows first: they need their cursor
    first = sorted(
        range(len(placed)), key=lambda i: placed[i][0].get("type") != "table" or bool(placed[i][0].get("follows"))
    )
    lines, needs = {}, {}
    for i in first:
        p, _, c, span, _ = placed[i]
        pid = p["id"]
        lines[pid] = safe_lines(p, width(c, span), ui)
        head = 0 if p.get("type") == "banner" else 1
        if lines[pid] is not None:
            needs[pid] = head + len(lines[pid])
        elif p.get("type") == "scatter":
            needs[pid] = head + SCATTER_MIN + 1
        elif p.get("type") == "map":
            needs[pid] = head + MAP_MIN
        else:
            needs[pid] = head + CHART_MIN + 1 + (1 if p.get("ranges") or p.get("horizons") or p.get("inv") else 0)
        if p.get("fit") and cols > 1:  # terminal.css .panel.fit: its neighbours set the row; it shows what fits
            needs[pid] = head + min(8, max(1, len(lines[pid] or []) or 1))
    h = row_heights(placed, needs, room)
    top = [sum(h[:i]) for i in range(len(h) + 1)]
    out = [
        (p, edge[c], top[r], width(c, span), top[r + rows] - top[r], lines[p["id"]]) for p, r, c, span, rows in placed
    ]
    return out, sum(h)


BANDED = {"table", "ledger", "bars"}


def band(lines: list, h: int) -> list:
    """Bloomberg banding (terminal.css): under the header, rows alternate black / grey — a ledger's rules don't count —
    and blank grey/black rows carry the pattern down to the panel's bottom. A row with its own bg (the cursor) keeps it."""
    out = [*lines, *(line() for _ in range(h - len(lines)))]
    n = 0
    for ln in out:
        if ln.sticky or ln.rule:
            continue
        n -= 1 if ln.cont else 0  # a wrapped row's next line keeps its row's band
        if n % 2 and ln.bg is None:
            ln.bg = STRIPE
        n += 1
    return out


def page_starts(heights: list, room: float) -> list:
    """render/table.js pageStarts: each page's first row — rows fill a page while their heights (lines) fit `room`; a
    wrapped row is never split, one taller than the room alone on its page."""
    starts, used = [0], 0.0
    for i, h in enumerate(heights):
        if i > starts[-1] and used + h > room + 0.05 * h:
            starts.append(i)
            used = 0.0
        used += h
    return starts


def page_at(starts: list, i: int) -> int:
    """render/table.js pageAt: the page holding row i."""
    return max(0, max((k for k, s in enumerate(starts) if s <= i), default=0))


def page_lines(lines: list, h: int, ui, pid: str) -> tuple:
    """A fit table (MKT's movers, PORT's book) never scrolls and never cuts: its rows (a wrapped one's lines kept
    together) in pages of what fits under its header, the cursor's page shown. ui.pages[pid]: the rows on the cursor's
    page (PgDn's step), the pages and each page's first row (title chips)."""
    head = lines[:1] if lines and lines[0].sticky else []
    rows: list = []
    for ln in lines[len(head) :]:
        if ln.cont and rows:
            rows[-1].append(ln)
        else:
            rows.append([ln])
    starts = page_starts([len(r) for r in rows], h - len(head))
    page = page_at(starts, next((i for i, r in enumerate(rows) if r[0].cur), 0))
    end = starts[page + 1] if page + 1 < len(starts) else len(rows)
    pg = {"per": max(1, end - starts[page]), "pages": len(starts), "page": page}
    ui.pages[pid] = {**pg, "firsts": [rows[s][0].key for s in starts if s < len(rows)]}
    return [*head, *(ln for r in rows[starts[page] : end] for ln in r)], pg


def title_parts(p: dict, key) -> tuple:
    """A panel's title row: its title (" n) TITLE") and its note (the followed key's context, a chart's note)."""
    title = str(p.get("title") or "").replace("{key}", js_str(key) if key is not None else "—")
    note = (chart_source(p, key) or {}).get("note") if p.get("follows") and p.get("series_by_key") else None
    base = followed(p, key)[1] if p.get("follows") and p.get("rows_by_key") else (p.get("context") or {}).get("text") or ""
    return f" {p.get('n')}) {title}", f"{note} · {base}" if note else base


def note_parts(note: str) -> list:
    """A note's " · " parts, split outside brackets only — a part never loses its ")" (web render/head.js noteParts)."""
    out, depth, start, i = [], 0, 0, 0
    while i < len(note or ""):
        c = note[i]
        if c in "([":
            depth += 1
        elif c in ")]" and depth:
            depth -= 1
        elif not depth and note.startswith(" · ", i):
            out.append(note[start:i])
            start, i = i + 3, i + 3
            continue
        i += 1
    return [*out, note[start:]] if note else []


def note_fit(note: str, room: int) -> str:
    """The title note on the title's one line (the owner, 2026-12-08: "compact and on one line"): its whole " · "
    parts that fit in `room` columns, from the left — never a cut word; "" when not even the first fits (web
    render/index.js notePartsKept)."""
    kept = []
    for part in note_parts(note):
        if tw(" · ".join([*kept, part])) > room:
            break
        kept.append(part)
    return " · ".join(kept)


def draw_panel(v: Canvas, p: dict, lines: list | None, ui, windowed: bool = False) -> None:
    pid = p["id"]
    key = ui.follow_key(p)
    pg = None
    paged = lines is not None and p.get("fit") and p.get("type") == "table" and not windowed
    rows = lines
    if paged:
        lines, pg = page_lines(rows, v.h - 1, ui, pid)
    if p.get("type") != "banner":
        left, ctx = title_parts(p, key)
        bg = CMD if ui.focus == pid else AMBER

        def head(pg) -> tuple:  # the title row: title, chips; its click targets and where the chips end
            v.fill(0, 0, v.w, 1, style(BG, bg))
            hits = [(v.ox, v.oy, v.ox + v.w, v.oy + 1, ("head", pid))]
            x = v.put(0, 0, clip(left, v.w), style(BG, bg, True))
            pick = ui.pick_of(p) if p.get("picks") else None
            for i, k in enumerate(p.get("picks") or []):  # a table's period chips (POSITIONS: 1D 1W … ALL)
                chip = f" {k} "
                if x + (2 if i == 0 else 0) + tw(chip) > v.w - 2:
                    break
                x += 2 if i == 0 else 0
                nx = v.put(x, 0, chip, style(AMBER, BG) if k == pick else style(BG, bg))
                hits.append((v.ox + x, v.oy, v.ox + nx, v.oy + 1, ("pick", pid, k)))
                x = nx
            for k in range(pg["pages"] if pg and pg["pages"] > 1 else 0):  # a paged table's pages: the usual menu
                chip = f" {k + 1} "
                if x + (2 if k == 0 else 0) + tw(chip) > v.w - 2:
                    break
                x += 2 if k == 0 else 0
                nx = v.put(x, 0, chip, style(AMBER, BG) if k == pg["page"] else style(BG, bg))
                hits.append((v.ox + x, v.oy, v.ox + nx, v.oy + 1, ("page", pid, k)))
                x = nx
            return x, hits

        x, hits = head(pg)
        for h in hits:
            ui.hit(*h)
        if shown := note_fit(ctx, v.w - x - 2):    # one title line: whole parts that fit (web render/index.js fitHead)
            v.put(v.w - tw(shown) - 1, 0, shown, style(BG, bg))
        body = v.view(0, 1, v.w, v.h - 1)
    else:
        body = v
    if p.get("type") == "chart":
        draw_chart(body, p, ui)
        return
    if p.get("type") == "scatter":
        draw_scatter(body, p, ui)
        return
    if p.get("type") == "map":
        draw_map(body, p, ui)
        return
    if p.get("type") in BANDED:
        lines = band(lines or [], body.h)
    if windowed:
        paint_window(body, lines or [], ui, pid)
    else:
        paint_lines(body, lines or [], ui, pid)
