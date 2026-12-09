"""The typed panels in cells: what each shows, and the grid they sit in."""

import json

import re
from monitor.tui import panels as P
from monitor.tui.plot import chart_raster, scatter_raster, spark, time_axis
from monitor.tui.term import AMBER, CURSOR, DN, STRIPE, UP, Canvas
from tests.tui.conftest import X, press, screen


def text(lines) -> list:
    return ["".join(s[0] for s in ln) for ln in lines]


def test_grid_places_as_css_auto_placement():
    panels = [
        {"id": "a", "span": 6},
        {"id": "b", "span": 6},
        {"id": "c", "span": 7, "rows_span": 2},
        {"id": "d", "span": 5},
        {"id": "e", "span": 5},
        {"id": "f", "span": 3},
    ]
    assert [(p["id"], r, c) for p, r, c, _, _ in P.place(panels)] == [
        ("a", 0, 0),
        ("b", 0, 6),
        ("c", 1, 0),
        ("d", 1, 7),
        ("e", 2, 7),
        ("f", 3, 0),
    ]


def test_spare_height_goes_to_the_chart_rows_levelled():
    placed = P.place(
        [
            {"id": "k", "span": 12, "type": "kpi"},
            {"id": "c1", "span": 12, "type": "chart"},
            {"id": "c2", "span": 12, "type": "chart"},
        ]
    )
    assert P.row_heights(placed, {"k": 5, "c1": 8, "c2": 12}, 35) == [5, 15, 15]
    assert P.row_heights(placed, {"k": 5, "c1": 8, "c2": 12}, 10) == [5, 8, 12]  # no room: the grid scrolls


def test_no_chart_row_the_last_row_takes_the_spare():
    placed = P.place([{"id": "a", "span": 12, "type": "table"}, {"id": "b", "span": 12, "type": "table"}])
    assert P.row_heights(placed, {"a": 3, "b": 3}, 10) == [3, 7]


def test_a_spanning_panel_gets_its_height():
    placed = P.place(
        [
            {"id": "t", "span": 7, "rows_span": 2, "type": "table"},
            {"id": "a", "span": 5, "type": "ledger"},
            {"id": "b", "span": 5, "type": "ledger"},
        ]
    )
    h = P.row_heights(placed, {"t": 20, "a": 3, "b": 3}, 0)
    assert sum(h) == 20


COLS = [
    {"k": "t", "label": "TKR", "fmt": "tkr"},
    {"k": "n", "label": "NAME", "fmt": "text"},
    {"k": "a", "label": "AAA", "fmt": "num:2", "align": "r", "lo": True},
    {"k": "b", "label": "BBB", "fmt": "num:2", "align": "r"},
]
ROWS = [{"t": "ACME.DE", "n": "A very long company name indeed", "a": 1234.5, "b": 1.0}]


def test_text_takes_what_numbers_leave():
    shown, w, gap = P.col_widths(COLS, ROWS, 60, "t")
    assert [c["k"] for c in shown] == ["t", "n", "a", "b"]
    assert sum(w.values()) + gap * 3 == 60 and w["n"] >= len(ROWS[0]["n"])        # a name is never cut


def test_follower_columns_keep_one_width_over_every_key(app):
    """A table following another's cursor: its columns are as wide on every key as on the widest one."""
    p = {"id": "why", "key": "f", "follows": "names", "cols": [{"k": "f", "label": "F", "fmt": "tkr"},
         {"k": "v", "label": "V", "fmt": "int", "align": "r"}, {"k": "n", "label": "NOTE", "fmt": "text"}],
         "rows": [], "rows_by_key": {"A": {"rows": [{"f": "X", "v": 1, "n": "a"}]},
                                     "B": {"rows": [{"f": "LONGER", "v": 1234567, "n": "b"}]}}}
    heads = []
    for k in ("A", "B"):
        app.follow_key = lambda q, k=k: k
        heads.append(text(P.table_lines(p, 60, app))[0])
    assert heads[0] == heads[1]


def test_lo_columns_give_way_then_the_padding_then_the_right():
    shown, w, gap = P.col_widths(COLS, ROWS, 30, "t")
    assert [c["k"] for c in shown] == ["t", "n"] and gap == 1        # lo, the padding, then BBB: the name never goes
    assert w["n"] == 30 - 7 - 1 and shown[1].get("wrap")             # too narrow even then: the name wraps, never "…"
    assert len(P.col_widths(COLS, ROWS, 8, "t")[0]) == 1               # not even that fits: the first column alone


def test_a_name_keeps_its_width_and_whole_columns_go_from_the_right():
    cols = [*COLS[:2], COLS[3], {"k": "s", "label": "SECTOR", "fmt": "text"}]
    rows = [{**ROWS[0], "s": "Consumer Discretionary"}]
    shown, w, gap = P.col_widths(cols, rows, 50, "t")
    assert [c["k"] for c in shown] == ["t", "n", "b"] and w["n"] >= 31 and not any(c.get("wrap") for c in shown)


def test_before_a_column_is_lost_a_long_name_wraps_down_to_its_floor(app):
    cols = [*COLS[:2], COLS[3], {"k": "s", "label": "SECTOR", "fmt": "text"}]
    rows = [{**ROWS[0], "s": "Consumer Discretionary"}]
    shown, w, gap = P.col_widths(cols, rows, 60, "t")                  # whole it needs 67; the name at 24 makes it fit
    assert [c["k"] for c in shown] == ["t", "n", "b", "s"] and shown[1].get("wrap") and w["n"] == P.MIN_WRAP
    assert not shown[3].get("wrap") and w["s"] == len("Consumer Discretionary")
    lines = P.table_lines({"id": "x", "key": "t", "cols": cols, "rows": rows}, 62, app)  # its margins: 60 for columns
    assert len(lines) == 3 and not any("…" in t for t in text(lines))  # header + the row on two lines, nothing cut


SENTENCE = ("estimates being cut for the second quarter running while the price held near its high, the business "
            "and not the market")


def test_a_sentence_wraps_onto_more_lines_of_its_own_row(app):
    p = {"id": "w", "key": "rule", "cols": [{"k": "rule", "label": "RULE", "fmt": "text"},
                                            {"k": "res", "label": "", "fmt": "badge"},
                                            {"k": "why", "label": "WHY", "fmt": "text"}],
         "rows": [{"rule": "R1", "res": "PASS", "why": SENTENCE}, {"rule": "R2", "res": "FAIL", "why": "short"}]}
    lines = P.table_lines(p, 60, app)
    body = lines[1:]
    r1 = [ln for ln in body if ln.key == "R1"]
    assert len(r1) >= 3 and [ln.cont for ln in r1] == [False] + [True] * (len(r1) - 1)
    assert not any("…" in t for t in text(lines))
    assert " ".join(" ".join(t.split()) for t in text(r1)).replace("R1 PASS ", "") == SENTENCE
    assert body[len(r1)].key == "R2"
    paged, pg = P.page_lines(lines, len(r1) + 1, app, "w")          # header + R1's lines: R2 goes to page 2 whole
    assert pg["pages"] == 2 and [ln.key for ln in paged[1:]] == ["R1"] * len(r1)
    app.table_state(p)["cursor"] = "R2"
    paged, pg = P.page_lines(P.table_lines(p, 60, app), len(r1) + 1, app, "w")
    assert pg["page"] == 1 and [ln.key for ln in paged[1:]] == ["R2"] and app.pages["w"]["firsts"] == ["R1", "R2"]


def test_a_title_is_one_line_its_note_gives_way_a_whole_part_at_a_time(app):
    """The owner (2026-12-08): "compact and on one line" — a note too long for the room beside the title loses whole
    " · " parts from the right, never a cut word, and the table keeps every row under one title line."""
    from monitor.tui.term import Canvas
    note = " · ".join(f"PART{i} WORDS" for i in range(12))
    p = {"id": "x", "n": 1, "title": "T", "type": "table", "key": "k", "cols": [{"k": "k", "label": "K", "fmt": "tkr"}],
         "rows": [{"k": "A"}], "context": {"text": note}}
    c = Canvas(40, 8)
    P.draw_panel(c.view(0, 0, 40, 8), p, P.table_lines(p, 40, app), app)
    rows = ["".join(r) for r in c.ch]
    assert rows[0].startswith(" 1) T") and "PART0 WORDS · PART1 WORDS" in rows[0] and "PART11" not in rows[0]
    assert rows[1].split()[0] == "K" and not any("…" in r for r in rows)
    assert P.note_fit("A · BB · CCC", 6) == "A · BB" and P.note_fit("A · BB · CCC", 12) == "A · BB · CCC"
    assert P.note_fit("LONGWORD · B", 3) == "" and P.note_fit("", 9) == ""
    assert P.note_fit("A (B · C) · D", 9) == "A (B · C)" and P.note_fit("A (B · C) · D", 6) == ""   # never a lone "("


def test_positions_table_marks_cursor_closed_stale(app):
    p = app.panel("positions")
    p["rows"][0]["_stale"] = True
    lines = P.table_lines(p, 80, app)
    assert "WT% ▼" in text(lines)[0]
    cur = next(ln for ln in lines if ln.cur)
    assert cur.bg == CURSOR and cur.key == "ACME.DE"
    assert any(s[0] == " ●" and s[1] == DN for s in lines[1])
    assert text(lines)[-1].strip() == "+ SHOW 1 CLOSED"
    assert "TOTAL" in text(lines)[-2] and all(s[1] == AMBER for s in lines[-2] if s[0].strip())
    press(app, "z", "a")
    assert "− HIDE 1 CLOSED" in screen(app) and "GONE.DE" in screen(app)


def test_a_table_following_another_shows_its_rows_or_says_why_not(app):
    press(app, "2")
    app.count_at = -1e9
    app.tick()
    app.draw()
    assert app.id == "OPT"
    s = screen(app)
    assert "TICKET → HRP" in s and "1 ORDER" in s
    press(app, "gg"[0], "g")
    assert "TICKET → EQUAL" in screen(app) and "NOTHING TO DO" in screen(app)


def test_kpi_two_lines_each_and_years_only_when_maximized(app):
    p = app.panel("summary")
    lines = text(P.kpi_lines(p, 60, app))
    assert "VALUE" in lines[0] and "€1,000.50" in lines[1] and "-1.50%" in lines[1]
    assert not any("YEAR" in t for t in lines)
    press(app, "z", "1")
    assert "YEAR" in screen(app) and "TIME-WEIGHTED" in screen(app)


def test_a_wide_kpi_value_wraps_and_a_long_one_wraps_in_its_cell():
    class Ui:
        def flash_bg(self, _k):
            return None

        def is_max(self, _p):
            return False

    lines = text(P.kpi_lines({"id": "x", "items": [{"k": "WHY", "v": "word " * 30, "wide": True}]}, 40, Ui()))
    assert lines[0].strip() == "WHY" and len(lines) > 3
    lines = text(
        P.kpi_lines(
            {"id": "x", "items": [{"k": "A", "v": "AAAA.DE 0.27, BBBB.DE 0.25"}, {"k": "B", "v": 1.0, "fmt": "num:1"}]},
            40,
            Ui(),
        )
    )
    assert "AAAA.DE" in lines[1] and "1.0" in lines[1] and "BBBB.DE" in lines[-1]


def test_ledger_rule_and_strong(app):
    lines = P.ledger_lines(app.panel("acct"), 40, app)
    assert set(lines[1][0][0]) == {"─"}
    assert lines[2][1][1] == AMBER and "-€2.00" in lines[2][2][0]


def test_banding_skips_header_and_rules_keeps_the_cursor_and_fills_the_panel():
    head, a, rule, b, c = (
        P.line(sticky=True),
        P.line(),
        P.line(rule=True),
        P.line(bg=CURSOR, cur=True),
        P.line(),
    )
    out = P.band([head, a, rule, b, c], 7)
    assert [ln.bg for ln in out] == [None, None, None, CURSOR, None, STRIPE, None]


def test_tables_paint_their_stripes(app):
    assert any(st[1] == STRIPE for row in app.canvas.st for st in row)


def test_bars_compact_then_detail_when_maximized(app):
    assert "ACME.DE 40" not in screen(app)
    press(app, "z", "6")
    s = screen(app)
    assert "SECTORS" in s and "COUNTRIES" in s and "ACME.DE 40" in s
    assert (
        P.bar_text(1.0, 4) == "▄▄▄▄"
        and P.bar_text(0.5, 4) == "▄▄  "
        and P.bar_text(0.125, 4) == "▖   "
        and P.bar_text(0, 2) == "  "
    )


def test_heatmap_colours_diverge():
    assert P.heat_color(1.0) == "#00c464" and P.heat_color(-1.0) == "#d93434" and P.heat_color(None) is None


def test_notes_wrap_and_banner_carries_its_button(app):
    class Ui:
        pass

    lines = text(P.notes_lines({"items": [{"k": "A", "v": "word " * 20}, {"k": "B", "v": None}]}, 30, Ui()))
    assert lines[0].strip() == "A" and len(lines) > 3 and lines[-1].strip() == "—"
    press(app, "6")
    app.count_at = -1e9
    app.tick()
    app.draw()
    s = screen(app)
    assert "EXAMPLE PORTFOLIO — START FRESH clears it" in s and " START FRESH " in s and "A BACKUP IS KEPT" in s


def test_unknown_panel_type_says_so(app):
    assert "UNKNOWN PANEL TYPE sankey" in text(P.panel_lines({"id": "x", "type": "sankey"}, 40, app))[0]


def test_spark():
    t, up = spark([1, 2, 3, 4], 4)
    assert len(t) == 4 and up and all(0x2800 <= ord(c) <= 0x28FF for c in t)
    assert spark([4, 3], 4)[1] is False
    assert spark([1], 4)[0] == "" and spark(None, 4)[0] == ""


def test_time_axis_picks_what_fits():
    ticks, incr = time_axis(X[0], X[-1], 8)
    assert 2 <= len(ticks) <= 9 and incr >= 28 * 86400
    ticks, incr = time_axis(X[0], X[10], 12)
    assert incr <= 7 * 86400 and ticks


def test_chart_raster_draws_lines_markers_band_labels():
    r = chart_raster(
        X[:50],
        [
            {"name": "a", "role": "primary", "y": [float(i) for i in range(50)]},
            {"name": "m", "role": "buy", "kind": "markers", "y": [10.0 if i == 20 else None for i in range(50)]},
            {"name": "b", "kind": "band", "color": "#4fc3f7", "lo": [5.0] * 50, "hi": [15.0] * 50},
        ],
        60,
        12,
        "eur",
        [X[25]],
        ["TODAY"],
    )
    flat = [c for row in r.cells for c in row]
    assert any(c[0] == "●" and c[1] == "#00e676" for c in flat)
    assert any(0x2801 <= ord(c[0]) <= 0x28FF and c[1] == "#ffffff" for c in flat)
    assert any(c[2] != "#000000" for c in flat)  # the band
    assert "TODAY" in "".join(c[0] for c in r.cells[0])
    assert "€" in "".join(row[0][0] + row[1][0] + row[2][0] for row in r.cells)
    assert r.index_at(r.left) == 0 and r.index_at(r.left + r.pw - 1) == 49
    assert r.col_of(0) == r.left


def test_chart_right_axis_reads_pnl_against_the_base():
    r = chart_raster(X[:50], [{"name": "a", "y": [100.0 + i for i in range(50)]}], 60, 12, "num", pnl_base=100.0)
    right = ["".join(c[0] for c in row[r.left + r.pw :]).strip() for row in r.cells[: r.ph]]
    assert "+40%" in right and all(t.endswith("%") for t in right if t)
    assert r.left + r.pw < 60


def test_chart_gaps_stay_gaps():
    r = chart_raster(X[:40], [{"name": "a", "y": [1.0] * 10 + [None] * 20 + [1.0] * 10}], 42, 6, "num")
    row = max(r.cells, key=lambda cs: sum(0x2800 < ord(c[0]) <= 0x28FF for c in cs))
    mid = row[r.left + r.pw // 2]
    assert not 0x2800 < ord(mid[0]) <= 0x28FF


def test_chart_too_small_or_empty_is_none():
    assert chart_raster(X[:5], [{"y": [None] * 5}], 40, 8, "num") is None
    assert chart_raster(X[:5], [{"y": [1.0] * 5}], 5, 8, "num") is None


def test_scatter_labels_overlapping_markers_as_one():
    p = {
        "series": [
            {"name": "front", "role": "frontier", "kind": "line", "x": [10, 20], "y": [5, 15]},
            {"name": "NOW", "role": "now", "kind": "marker", "x": [15], "y": [9]},
            {"name": "HRP", "role": "target", "kind": "marker", "x": [15.01], "y": [9.01]},
        ]
    }
    r = scatter_raster(p["series"], 60, 14, "pct", "pct")
    all_text = "\n".join("".join(c[0] for c in row) for row in r.cells)
    assert "NOW · HRP" in all_text or "HRP · NOW" in all_text
    assert scatter_raster([], 60, 14, None, None) is None


def test_every_panel_type_draws_at_every_size(app, api):
    """The grid never raises and never writes outside itself, however small the window."""
    for sid in ("PORT", "OPT", "TRADES"):
        app.go(sid)
        for size in ((200, 60), (120, 40), (99, 30), (60, 20), (30, 10), (12, 4), (1, 1)):
            app.size = size
            app.draw()
            assert len(app.canvas.ch) == size[1] and all(len(r) == size[0] for r in app.canvas.ch)


def test_a_name_with_escapes_never_reaches_the_terminal(api, clock):
    """Names come from Yahoo: the bytes painted hold no ESC but those the painter itself writes."""
    from monitor.tui.app import App

    out = []
    bad = "Evil\x1b]52;c;aGk=\x07\x1b[2J\x9b31m"
    api.screens["PORT"]["panels"][2]["rows"][0]["name"] = bad
    api.screens["PORT"]["panels"][0]["items"][0]["k"] = bad
    api.screens["PORT"]["title"] = bad
    a = App(api, sync=True, strict=True)
    a.painter.write = out.append
    a.size = (160, 48)
    a.start()
    a.draw()
    assert "]52;" in out[0].replace("\x1b]52;", "")  # the words stay, harmless
    assert "\x1b]52" not in out[0] and "\x07" not in out[0] and "\x9b" not in out[0]


def test_payload_fixture_is_valid_json():
    from tests.tui.conftest import PORT

    assert json.loads(json.dumps(PORT))["screen"] == "PORT"


def test_cells_outside_a_view_are_untouched():
    c = Canvas(10, 3)
    v = c.view(2, 1, 4, 1)
    P.paint_lines(v, [P.line(P.seg("abcdefgh"))], type("U", (), {"hit": lambda *a: None, "row_ys": {}})(), "p")
    assert "".join(c.ch[0]) == " " * 10 and "".join(c.ch[1]) == "  abcd    " and "".join(c.ch[2]) == " " * 10
    assert UP != DN


def test_period_chips_switch_the_pair_and_carry_the_sort(app):
    p = app.panel("positions")
    p["picks"], p["pick"] = ["DAY", "1W"], "DAY"
    p["cols"][2:2] = [
        {"k": "d", "label": "DAY%", "fmt": "pct+", "align": "r", "pick": "DAY"},
        {"k": "w", "label": "WEEK%", "fmt": "pct+", "align": "r", "pick": "1W"},
    ]
    app.table_state(p)["sort"] = ["d", "desc"]
    app.draw()
    assert "DAY%" in screen(app) and "WEEK%" not in screen(app) and " DAY  1W " in screen(app)
    press(app, "p")
    assert "WEEK%" in screen(app) and "DAY%" not in screen(app)
    assert app.table_state(p)["sort"] == ["w", "desc"]          # the sort moved to the new period's column
    press(app, "π")
    assert "DAY%" in screen(app)


def test_a_future_alone_rests_its_legend_at_the_horizons_end(app):
    """OPT's AHEAD has no past: at rest its legend reads the horizon's end (the outcome), not today (all 0)."""
    p = {"id": "ahead", "type": "chart", "legend": "rank", "horizons": ["6M", "1Y"], "horizon": "6M", "today_idx": 0,
         "x": [1_700_000_000 + k * 2_629_800 for k in range(13)],
         "series": [{"name": "ALT", "kind": "line", "y": [float(k) for k in range(13)]}]}
    m = P.chart_model(p, app)
    assert len(m["x"]) == 7 and m["rest"] == 6 and m["legend"][0]["name"] == "ALT"


def test_a_price_follows_its_rows_average_cost_as_a_dashed_level(app):
    """A price chart following a table (as SEC's PRICE would for a row): the row's own `pnl_base` drawn as a dashed AVG COST level (chart.js does the same),
    read in the tip and on the right axis as P&L %."""
    p = {"id": "pv", "type": "chart", "follows": "positions", "yfmt": "num", "series_by_key": {k: {
         "x": [1_700_000_000 + i * 86_400 for i in range(5)], "pnl_base": 101.5,
         "series": [{"name": "PRICE", "role": "primary", "kind": "line", "y": [100.0, 102, 101, 103, 104]}]}
         for k in ("ACME.DE", "GLOBEX.F")}}
    app.table_state(app.panel("positions"))["cursor"] = "ACME.DE"
    m = P.chart_model(p, app)
    lvl = next(s for s in m["series"] if s["name"] == "AVG COST")
    assert m["base"] == 101.5 and lvl["dash"] and lvl["nolegend"] and lvl["y"] == [101.5] * 5
    assert [s["name"] for s in m["lines"]] == ["PRICE"]                     # the tip reads the price


def test_a_scatter_names_its_axes():
    """The frontier's axis names: x on its own row under the ticks, y in the plot's top-left corner."""
    s = [{"name": "F", "kind": "line", "role": "frontier", "x": [10.0, 30.0], "y": [8.0, 16.0]}]
    r = scatter_raster(s, 60, 12, "pct", "pct", "VOLATILITY", "EXPECTED RETURN")
    rows = ["".join(c[0] for c in row) for row in r.cells]
    assert rows[-1].strip() == "VOLATILITY" and "EXPECTED RETURN" in rows[0]
    assert "%" in rows[-2]                                     # the ticks keep their row above the name


def test_a_grow_row_takes_the_spare_height_not_the_table_rows():
    """MKT's movers (`grow`, `fit`): their row takes what the others leave; a table row keeps its content's height."""
    placed = P.place([{"id": "a", "span": 12, "type": "table"}, {"id": "m", "span": 12, "type": "table", "grow": True}])
    assert P.row_heights(placed, {"a": 5, "m": 3}, 20) == [5, 15]


def test_kpi_size_is_bold_when_big_and_dim_when_small(app):
    """render/kpi.js sets big / small type sizes; a terminal has one: big is bold, small dim, plain values too."""
    items = [{"k": "B", "v": 1.0, "fmt": "num:0", "size": "big"}, {"k": "N", "v": 1.0, "fmt": "num:0"},
             {"k": "S", "v": 1.0, "fmt": "num:0", "size": "small"}, {"k": "U", "v": 1.0, "fmt": "pct+", "size": "small"}]
    labels, values = P.kpi_lines({"id": "k", "items": items}, 80, app)
    assert [(s[1], s[3]) for s in labels[1:]] == [(P.AMBER, True), (P.AMBER, False), (P.DIM, False), (P.DIM, False)]
    assert [(s[1], s[3]) for s in values[1:]] == [(P.FG, True), (P.FG, True), (P.DIM, False), (P.UP, False)]


def test_a_kpi_pair_shows_euros_then_percent_across_two_cells(app):
    """render/kpi.js `eur`: one figure in € and %, its cell two columns wide — four columns hold the pair and two."""
    items = [{"k": "A", "v": 1.0, "fmt": "num:0"}, {"k": "DAY", "v": 0.59, "fmt": "pct+:2", "eur": 54.22},
             {"k": "B", "v": 2.0, "fmt": "num:0"}, {"k": "C", "v": 3.0, "fmt": "num:0"}]
    lines = P.kpi_lines({"id": "k", "items": items}, 82, app)       # four 20-cell columns
    text = ["".join(s[0] for s in ln) for ln in lines]
    assert len(lines) == 4                                          # A DAY·· B | C
    assert text[0].index("B") - text[0].index("DAY") == 40
    assert "+€54.22 (+0.59%)" in text[1] and [s[1] for s in lines[1] if "€" in s[0] or "%" in s[0]] == [P.UP, P.UP]


def test_a_kpi_strip_takes_a_column_per_kpi_room_allowing(app):
    """render/kpi.js `kcols`: MOM's BOOK across the window is one row of ten, not three of four."""
    items = [{"k": f"K{i}", "v": float(i), "fmt": "num:0"} for i in range(10)]
    assert len(P.kpi_lines({"id": "b", "items": items, "kcols": 10}, 200, app)) == 2       # labels, values
    assert len(P.kpi_lines({"id": "b", "items": items, "kcols": 10}, 80, app)) == 6        # too narrow: four a row
    assert len(P.kpi_lines({"id": "b", "items": items}, 200, app)) == 6


def test_chart_tags_each_lines_last_value_on_the_right_nudged_apart():
    """render/chart.js drawTags: a block of the line's colour at its last value, in the right gutter; two at one height
    take a row each."""
    x = [1_700_000_000 + 86_400 * i for i in range(10)]
    s = [{"name": "A", "kind": "line", "y": [float(i) for i in range(10)]},
         {"name": "B", "kind": "line", "y": [float(i) * 0.99 for i in range(10)]}]
    r = chart_raster(x, s, 60, 12, "pct+", tags=[(9.0, "#ffffff", "+9.0%"), (8.91, "#4fc3f7", "+8.9%")])
    rows = ["".join(c[0] for c in row) for row in r.cells]
    a = next(i for i, t in enumerate(rows) if "+9.0%" in t)
    b = next(i for i, t in enumerate(rows) if "+8.9%" in t)
    assert b == a + 1                                              # one height: a row apart
    col = rows[a].index("+9.0%")
    assert col > r.left + r.pw and r.cells[a][col][2] == "#ffffff"  # in the gutter, on the line's colour
    assert chart_raster(x, s, 60, 12, "pct+", right_min=12).pw == chart_raster(x, s, 60, 12, "pct+", tags=[(9.0, "#fff", "+9.0%")], right_min=12).pw


def test_bars_with_losses_scale_by_size_and_draw_a_loss_red():
    class Ui:
        def flash_bg(self, k):
            return None

    rows = [{"label": "A", "v": 0.1, "fmt": "pct"}, {"label": "B", "v": -0.2, "fmt": "pct"},
            {"label": "C", "v": 0.05, "fmt": "pct", "color": "#26c6da"}]
    a, b, c = (ln[-1] for ln in P._bar_rows("q", rows, 30, Ui(), False, False))
    halves = lambda x: 2 * x[0].count("▄") + x[0].count("▖")  # noqa: E731
    assert halves(b) == 2 * halves(a) > 0 and b[1] == DN and c[1] == "#26c6da" and a[1] == AMBER


def test_regrow_restarts_growth_lines_at_zero():
    from monitor.tui.ranges import regrow

    out = regrow([
        {"y": [10, 21, 5, None, None]}, {"y": [None, 50, 65, None, None]}, {"y": [20, 32, None, 0, 5]},
        {"y": [-100, -50, 0, None, None]},
        {"kind": "band", "lo": [None, -9, 9, 1, None], "hi": [None, 99, 9, 1, None]},
    ])  # fmt: skip
    want = [
        [0, 10, -4.545454545454545, None, None], [None, 0, 10, None, None], [0, 10, None, 0, 5],
        [-100, -50, 0, None, None],  # a total loss has no base: as sent
    ]  # fmt: skip
    for s, w in zip(out, want):
        assert all((x is None) == (y is None) and (x is None or abs(x - y) < 1e-9) for x, y in zip(s["y"], w))
    assert out[4]["lo"] == [None, -50, -50, -50, None]           # one lo, one hi over the shaded points: no fan
    assert out[4]["hi"][::4] == [None, None] and all(abs(v - 10) < 1e-9 for v in out[4]["hi"][1:4])


def _days(*ds):
    from datetime import datetime, timezone

    return [datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp() for d in ds]


def test_a_growth_period_opens_on_the_point_before_it_within_3_days(app):
    """YTD over quarter ends starts at the year before's last point (its 0 %), 6M ending Dec 31 at Jun 30, a daily line at
    the close before; 1Y and 3M keep their first point (the one before is a quarter back). ALL: the lines as sent."""
    from monitor.tui.ranges import growth_anchor, range_start, slice_from

    def first(x, r):
        start = range_start(x, r)
        return slice_from(x, [], start, float("inf"), growth_anchor(x, start))["x"][0]

    sep = _days("2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")
    assert [first(sep, r) for r in ("YTD", "1Y", "3M", "6M")] == _days("2025-12-31", "2025-09-30", "2026-06-30", "2026-03-31")
    assert first(_days("2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30", "2026-12-31"), "6M") == _days("2026-06-30")[0]
    days = _days("2025-12-29", "2025-12-30", "2025-12-31", "2026-01-02", "2026-01-05", "2026-01-06")
    assert [first(days, r) for r in ("YTD", "1W")] == _days("2025-12-31", "2025-12-29")
    assert growth_anchor(days, float("-inf")) is False
    p = {"id": "gr", "type": "chart", "growth": True, "range": "YTD", "ranges": ["YTD", "1Y", "ALL"], "x": sep,
         "series": [{"name": "B", "kind": "band", "lo": [-9.0] * 6, "hi": [99.0] * 6},
                    {"name": "L", "kind": "line", "y": [(1.1**i - 1) * 100 for i in range(6)]}]}
    m = P.chart_model(p, app)
    band, line = m["series"]
    assert m["x"][0] == sep[2] and all(abs(a - b) < 1e-9 for a, b in zip(line["y"], [0, 10, 21, 33.1]))
    assert band["lo"] == [0] * 4 and all(abs(v - 33.1) < 1e-9 for v in band["hi"])
    app.ranges["gr"] = "ALL"
    assert P.chart_model(p, app)["series"] == p["series"]


def test_a_banner_too_long_wraps_never_cut(app):
    msg = " ".join(f"part{i}" for i in range(30))
    lines = text(P.banner_lines({"type": "banner", "text": msg, "context": {"text": "AS OF TODAY"}}, 40, app))
    assert len(lines) > 2 and not any("…" in t for t in lines)
    assert " ".join(" ".join(lines).split()) == f"{msg} AS OF TODAY"


# ── GEO's map: the picture fills the panel, a card closes it (web render/map.js) ─────────────────
from monitor.tui import geo as G  # noqa: E402
from monitor.tui.term import blend  # noqa: E402

MAP = {"id": "map", "type": "map", "pick": "CONTROL", "follows": "countries", "ties": [], "reach": {},
       "nodes": {"AAA": {"name": "Aland", "deaths": 10}, "BBB": {"name": "Bland"}},
       "areas": [{"kind": "held", "holder": "CCC", "label": "CCC", "claimants": ["AAA"]},
                 {"kind": "held", "holder": "CCC", "label": "CCC", "claimants": ["AAA"]},
                 {"kind": "contested", "label": "Grey zone", "claimants": ["AAA"]},
                 {"kind": "held", "holder": "DDD", "label": "DDD", "claimants": ["BBB"]}], "chokepoints": []}


def _grid(w, h):
    """AAA (the cursor) on the left half, the sea on the right; another's armed group on the top-left pixel."""
    half = w // 2
    return {"w": w, "h": h, "box": [0, 0, 1, 1], "isos": ["BBB", "AAA"], "mc": {"AAA": 3, "BBB": 1},
            "c": [[[1, half], [-1, w - half]] for _ in range(h)],
            "zones": [{"kind": "held", "hmc": None, "fc": 0, "state": None, "claimants": ["BBB"], "g": "G", "backer": None, "label": "G"},
                      {"kind": "held", "hmc": None, "fc": 3, "state": None, "claimants": ["AAA"], "g": "Ours", "backer": None,
                       "label": "Our Front"}],
            "z": [[[0, 1], [-1, w - 2], [1, 1]]] + [[[-1, w]] for _ in range(h - 1)]}


def test_the_map_fills_its_panel_and_a_card_closes_it(app):
    asked = []
    app.follow_key = lambda q: "AAA"
    app.map_raster = lambda fit, w, h: asked.append((fit, w, h)) or _grid(w, h)
    v = Canvas(64, 20)
    P.draw_map(v, MAP, app)
    rows = ["".join(r) for r in v.ch]
    card = [r for r in rows if "▀" not in r]
    assert len(card) == 2 and asked == [("AAA", 64, 2 * 18)]                     # the picture takes all but the card
    assert all(r == "▀" * 64 for r in rows[:18])
    assert "■ ALAND" in card[0] and "■ Our Front" in card[0]                    # the legend: what was drawn, zones by name
    assert "■ G " not in card[0] + " "                                           # another's group, faint: unnamed
    assert "BLAND" not in card[0]
    assert card[1].startswith(" AAA GROUND IT DOES NOT HOLD: held by CCC (2) · Grey zone")
    accent = blend(G.ACCENT[3], 0.92, G.SEA)
    fg, bg, _ = v.st[0][0]
    assert bg == accent and fg == blend(G.factions_beside(G.ACCENT[3])[0], 0.22, accent)   # another's group: faint
    assert v.st[1][63][:2] == (G.SEA, G.SEA)


def test_without_a_grid_the_map_says_so_and_keeps_its_card(app):
    app.follow_key = lambda q: "AAA"
    app.map_raster = lambda *a: None
    v = Canvas(64, 12)
    P.draw_map(v, MAP, app)
    rows = ["".join(r) for r in v.ch]
    assert rows[0].startswith(" NO MAP YET") and rows[-1].startswith(" AAA GROUND IT DOES NOT HOLD")


def test_a_narrow_map_asks_for_no_picture(app):
    asked = []
    app.follow_key = lambda q: "AAA"
    app.map_raster = lambda *a: asked.append(a) or _grid(18, 12)
    P.draw_map(Canvas(18, 12), MAP, app)
    assert asked == []


def test_the_map_is_drawn_like_a_chart_and_takes_the_spare_height():
    assert P.panel_lines(MAP, 40, None) is None and "map" in P.GROWS


def test_a_long_legend_wraps_whole_items_and_the_picture_gives_way_evenly(app):
    m = {**MAP, "nodes": {"AAA": {"name": "Aland"}}}
    zones = [{"kind": "held", "hmc": None, "fc": i % 10, "state": None, "claimants": ["AAA"], "g": f"Group {i}", "backer": None,
              "label": f"Group number {i}"} for i in range(12)]

    def grid(fit, w, h):
        g = _grid(w, h)
        g["zones"] = zones
        g["z"] = [[[i % 12, 1] for i in range(w)] for _ in range(h)]
        return g
    app.follow_key = lambda q: "AAA"
    app.map_raster = grid
    v = Canvas(60, 30)
    P.draw_map(v, m, app)
    rows = ["".join(r) for r in v.ch]
    pic = [r for r in rows if "▀" in r]
    legend = [r for r in rows if "■" in r]
    assert 2 <= len(legend) <= 3 and rows[len(pic):len(pic) + len(legend)] == legend   # under the picture, up to 3 lines
    assert len(pic) == 30 - len(legend) - 1                                             # the picture gave the room
    text = " ".join(legend)
    shown = re.findall(r"■ Group number \d+", text)
    assert len(shown) == text.count("Group number") and 0 < len(shown) < 12               # whole items only
    assert text.split()[-1] == f"+{12 - len(shown)}"                                      # the rest counted
