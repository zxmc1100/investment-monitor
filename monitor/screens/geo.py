"""GEO — the world as it stands, and where your money sits in it.

A map (vendored MapLibre GL: pan, zoom, globe, fly-to) painted by one of its views — CONTROL (who holds the ground
against whose claim), BLOCS (the camp a country's memberships put it in), WAR (deaths this year, UCDP events),
TENSION (each country's geopolitical-risk index against its own history), SANCTIONS (EU and UN regimes in force in
the EU, US OFAC programs), TARIFFS (US tariff headings naming it), TRADE (who depends on the cursor's country for its imports, UN Comtrade), SHIPPING (chokepoint traffic against a year ago), EXPOSURE (your holdings by home country) — beside the
COUNTRIES table it follows (cursor ↔ click), then CONFLICTS, CHOKEPOINTS and MACRO · TENSION · SOURCES.
Every node names its source; SOURCES says per source when it was fetched, what date its data runs to, how many
records came in and which names matched no country. Private (never exported).

Tiers: daily = monitor.geo.model.gather (every source, each on its own ttl, the last good file kept on a failure);
quote = your holdings by home country and the broker universe's names per country (local, cheap).
"""
from __future__ import annotations

import json
import re

from monitor.geo import blocs, model, sources, tiles, world
from monitor.portfolio import meta, snapshot
from monitor.portfolio.meta import exposure_breakdown
from monitor.screens.base import Ctx, Screen
from monitor.screens.common import PRIV
from monitor.screens.identity import identify
from monitor.universe import lookup

DEPS = ("monitor.screens.geo", "monitor.screens.common", "monitor.screens.base", "monitor.geo.model",
        "monitor.geo.parse", "monitor.geo.sources", "monitor.geo.world", "monitor.geo.blocs", "monitor.geo.control")
VIEWS = ("CONTROL", "BLOCS", "WAR", "TENSION", "SANCTIONS", "TARIFFS", "TRADE WAR", "TRADE", "SHIPPING", "MINERALS", "ENERGY",
         "EXPOSURE")
CONFLICT_ROWS = 150                 # UCDP lists ~500 this year; the deadliest shown, labelled "n OF m"

HELP = [
    {"h": "COUNTRIES", "vis": PRIV, "body": "RISK = the worst that holds: WAR (a state's armed conflict on its soil, "
     "1,000+ battle deaths last year or so far this year, UCDP) · CONFLICT (a smaller one) · VIOLENCE (no such conflict, but 100+ killed this "
     "year: cartels, militias, attacks on civilians) · TENSE (its geopolitical "
     "risk index in the top 10 % of its own history) · SANCTIONED (EU or US sanctions on it). KILLED = UCDP's count this year of deaths ON ITS SOIL, whoever died: Russian soldiers killed in "
     "Ukraine count in Ukraine, Russia's own figure is the fighting inside Russia. UCDP counts deaths it can confirm "
     "(best estimate): far below other estimates for big wars. HELD = your money there. "
     "Ω = broker names listed there (Enter lists them). Sanctions, tariffs, blocs and trade are on the map's card."},
    {"h": "MAP", "vis": PRIV, "body": "Drag to pan, wheel or pinch to zoom, G toggles the globe. Hover a country for "
     "its card, click it to move the COUNTRIES cursor there (and the cursor flies the map). The title's chips pick "
     "what paints it. Solid = who holds the ground; stripes = ground held against another state's claim (holder's "
     "colour); dots = self-administered breakaway (its backer named); hatching = contested or status unknown."},
    {"h": "VIEWS", "vis": PRIV, "body": "CONTROL with no country (it opens so; a click on the sea, the card's ×, or on the country again): the whole world, every country in its own colour, armed groups in theirs, no front lines. CONTROL: the cursor's country in its colour, the ground it holds beyond its border "
     "lighter, ground it claims that another holds hatched, its allies tinted by tie (Union State, EU, NATO, CSTO, AUKUS, "
     "AES; the US and its major non-NATO allies), its bases abroad and the bases on its soil (the Atlynx map's list, else Wikipedia's; flat flags at their real proportions, named when near); other countries muted, their "
     "armed groups faint. BLOCS: WESTERN = only "
     "NATO / EU / G7 / Five Eyes / AUKUS / Quad / US major non-NATO allies, EASTERN = only BRICS / SCO / CSTO / EAEU, "
     "BOTH = some of each, NONE = neither — memberships alone, no score. WAR: UCDP's best estimate of deaths this "
     "year, events as circles. TENSION: where this month's Caldara-Iacoviello index stands in the country's own "
     "history since 1985 (share of months at or below it; 44 countries). SANCTIONS: EU and UN regimes in force in "
     "the EU tied to the country — a regime may protect it (Ukraine's are about the occupied areas) — plus the US "
     "OFAC programs placed on it (by the program's name, or OFAC's tag definition when the name is no country). "
     "TARIFFS: how many headings of the US tariff schedule's chapter 99 (USITC: Sections 232 / 301, reciprocal and "
     "country orders) name the country as origin — the card gives their + % and flat % ranges; the schedule keeps "
     "superseded and future-dated headings beside the ones in force, so a range, never 'the' rate. "
     "TRADE WAR: each country by how many anti-dumping and countervailing measures it has imposed on the cursor "
     "country's goods since 1995 (WTO statistics: imposed, not those still in force; the EU counts as one member and "
     "its EU-wide measures count for every member); the card adds the retaliatory tariffs the country put on US "
     "actions (US Commerce, ITA: rates, since, and whether the page calls them suspended, reduced or removed). "
     "TRADE: each country by the share of its goods imports that come from the cursor's country (UN Comtrade, the "
     "latest year each reported — countries that report nothing stay grey); the card names its three largest "
     "markets and suppliers. SHIPPING: "
     "ships a day through each chokepoint over 7 days against the same week a year before, and the ports by vessels "
     "counted, coloured by their main kind of ship (IMF PortWatch), over where commercial ships sailed 2015–2021 "
     "(World Bank / IMF ship density, faint to white by log of the count). ENERGY: each country by "
     "the fossil share (coal, gas, oil) of its power capacity, its plants of 300 MW or more and every nuclear plant "
     "by fuel (WRI Global Power Plant Database: data to 2019, frozen since 2021 — newer plants are missing); oil and "
     "gas pipelines (solid operating, dashed being built or proposed; route, capacity, owners on hover) and LNG and oil "
     "export terminals (Global Energy Monitor via Atlynx). "
     "EXPOSURE: your book by "
     "home country (funds looked through). Side views: SUPPLY = for each critical good (chips, chipmaking machines, "
     "batteries, lithium, rare earths, copper, oil, gas, uranium, medicines, cars, aircraft, wheat, fertilisers) the "
     "share of what reporting countries export that each one holds (UN Comtrade, the year before last; Taiwan "
     "reports nothing to Comtrade, so its chips are missing); TENSION adds the Trade Policy Uncertainty index "
     "(tariff and trade-war news, Fed Board) beside the GPR lines; UNIV <ISO> (Enter on COUNTRIES) lists every "
     "broker name of a country beside every fact above."},
    {"h": "SOURCES", "vis": PRIV, "body": "Each source is taken from its origin, kept in local/geo/ and asked again "
     "only when its own age limit passes; a failed ask keeps the last good file (STALE). The SOURCES view lists "
     "each with its licence, fetch time, the date its data runs to, record count and every name that matched no "
     "country — check any node against the source page. Natural Earth (countries, disputed areas) and the bloc "
     "memberships (each organisation's own list, monitor/geo/blocs.py) are built in."},
]


def compute(tier: str, ctx: Ctx) -> dict:
    if tier == "daily":
        return model.gather(force=ctx.force)
    if tier == "quote":
        ex, parts = _exposure(ctx)
        return {"exposure": ex, "held_parts": parts, **_universe()}
    raise ValueError(f"GEO has no {tier!r} tier")


def _exposure(ctx: Ctx) -> tuple[dict, dict]:
    """Your book by home country, % of value (funds looked through by their index's countries), and its lines there."""
    try:
        book = snapshot.load_book(ctx.portfolio_csv)
    except Exception:                       # noqa: BLE001 — no or unreadable trades: no EXPOSURE, the rest draws
        return {}, {}
    if not book.get("transactions"):
        return {}, {}
    q = snapshot.quote_tier(book, buffer_dir=ctx.buffer_dir)
    total = sum(p["position_value"] for p in q["positions"])
    if total <= 0:
        return {}, {}
    ident = identify({p["ticker"] for p in q["positions"]}, buffer_dir=ctx.buffer_dir, max_asks=0)
    weights = {p["ticker"]: p["position_value"] / total for p in q["positions"]}
    labels = {t: r["country"] for t, r in ident.items()}
    splits = {t: r["countries"] for t, r in ident.items() if r.get("countries")}
    return by_country(exposure_breakdown(weights, "country", labels, splits), weights, {t: r["name"] for t, r in ident.items()})


def by_country(rows: list[dict], weights: dict[str, float], names: dict[str, str]) -> tuple[dict, dict]:
    """exposure_breakdown's countries → ({iso: % of the book}, {iso: [[name, % of the book, % of the fund there]]}),
    the lines largest first; the last item None for a line that is not a fund looked through. Pure."""
    tot, parts = {}, {}
    for r in rows:
        iso = world.iso3(r["label"])
        if not iso or r["w"] <= 0:
            continue
        tot[iso] = tot.get(iso, 0) + r["w"] * 100
        parts.setdefault(iso, []).extend([names.get(tk) or tk, round(f * 100, 2), round(f / weights[tk] * 100, 1) if etf else None]
                                         for tk, f, etf in r["parts"])
    return tot, {iso: sorted(p, key=lambda x: -x[1]) for iso, p in parts.items()}


# ISIN countries that issue for companies at home elsewhere: US / Canadian depositary lines, offshore domiciles
OFFSHORE = frozenset({"US", "CA", "JE", "GG", "KY", "BM", "VG", "IM", "LU", "IE", "NL", "CW", "PA", "MH", "LR", "BS",
                      "GI", "MU", "CY", "AN", "XS", "MT", "LI"})


def home(ticker: str, country) -> str | None:
    """A broker name's home country (ISO-3): your settings [countries] line beats the broker list's."""
    return world.iso3(meta.PORTFOLIO_COUNTRY_MAP.get(ticker) or country)


def isin_elsewhere(isin, iso: str | None) -> str | None:
    """The ISIN's country when it is not the name's home and not an ADR / offshore registry: worth a look."""
    p = str(isin or "")[:2].upper()
    return p if iso and p not in OFFSHORE and world.iso3(p) not in (None, iso) else None


def _universe() -> dict:
    """{universe: the broker universe's live names by home country, most median € turnover first; universe_audit:
    its SOURCES row — live names, and every country spelling no map country answers (those names drawn nowhere)}."""
    try:
        df = lookup.load_universe()
    except Exception:                       # noqa: BLE001 — no universe files yet
        return {}
    live = df[df["live"]] if "live" in df else df
    out: dict[str, list[dict]] = {}
    unplaced: dict[str, int] = {}
    elsewhere = []
    for r in live.sort_values("med_turnover", ascending=False, na_position="last").itertuples():
        iso = home(r.ticker, r.country)
        if (p := isin_elsewhere(getattr(r, "isin", None), iso)):
            elsewhere.append(f"{r.ticker} ISIN {p} ≠ {iso}")
        if not iso:
            unplaced[str(r.country)] = unplaced.get(str(r.country), 0) + 1
        else:
            t = r.med_turnover
            out.setdefault(iso, []).append({"tkr": r.ticker, "name": r.name, "sector": r.sector or None,
                                            "turn": None if t != t or t is None else round(float(t) / 1e6, 1)})
    return {"universe": out, "universe_audit": {"records": len(live), "unplaced": unplaced, "elsewhere": elsewhere}}


def _r(v, nd=1):
    return None if v is None else round(float(v), nd)


def _nodes(d: dict, q: dict) -> dict:
    ex, hp, un = q.get("exposure", {}), q.get("held_parts", {}), q.get("universe", {})
    names = list(d.get("minerals", {}).get("minerals", {}))
    out = {}
    for iso, n in d["nodes"].items():
        c = world.countries()[iso]
        w = n.get("war", {})
        # rk: Natural Earth's label rank, micro-territories (< 200k people) named last
        out[iso] = {"name": n["name"], "lon": c["lon"], "lat": c["lat"], "rk": (c.get("rank") or 6) + (2 if (c.get("pop") or 0) < 200_000 else 0), "align": n["align"], "blocs": n["blocs"], "sov": c.get("sov"),
                    "bk": world.BACKER.get(n["name"]),     # the state backing a breakaway (N. Cyprus: Turkey)
                    "gpr": _r((n.get("gpr") or {}).get("pct")), "deaths": w.get("deaths"),
                    "d90": w.get("deaths_90d"), "war": n.get("war_level"), "mf": n.get("force"), "wh": n.get("war_home"), "sb": w.get("state"), "regimes": n.get("sanctions", []),
                    "us": [list(x) for x in n.get("us", [])],
                    # whose bases it hosts {operator: sites}, how many sites it keeps abroad (Wikipedia's list)
                    "bi": n.get("bases_in"), "bo": n.get("bases_out"), "bs": n.get("bases_shared"),
                    "ms": n.get("sites"),          # militia sites it backs / hosts, per group [[short name, sites]]
                    # its three largest markets / suppliers (% of its goods trade), the year it reported
                    "tx": [[q, round(s, 1)] for q, s in (n.get("trade") or {}).get("x", [])],
                    "tm": [[q, round(s, 1)] for q, s in (n.get("trade") or {}).get("m", [])],
                    "ty": (n.get("trade") or {}).get("year"),
                    # US tariff headings naming it: [count, + % low, + % high, flat % low, flat % high]
                    "tar": [(n.get("tariffs") or {}).get("n"), *((n.get("tariffs") or {}).get("add") or [None, None]),
                            *((n.get("tariffs") or {}).get("flat") or [None, None])] if n.get("tariffs") else None,
                    # WTO anti-dumping + countervailing measures since 1995: [on its goods, its own], top 3 imposers on it
                    "tw": [(n.get("defence") or {}).get("on"), (n.get("defence") or {}).get("by")] if n.get("defence") else None,
                    "twho": [list(x) for x in (n.get("defence") or {}).get("who", [])],
                    "tweu": bool((n.get("defence") or {}).get("as_eu")) or None,     # its own = the EU's measures
                    # its retaliatory tariffs against US actions (ITA): [in force, listed]
                    "ret": [sum(m["state"] == "IN FORCE" for m in n["retaliation"]), len(n["retaliation"])]
                    if n.get("retaliation") else None,
                    "measures": n.get("measures", []), "held": _r(ex.get(iso), 2), "hp": hp.get(iso), "univ": len(un.get(iso) or []) or None,
                    # shares at the card's precision (one decimal): a 0.0 % line says nothing there
                    "min": [[names.index(m), round(s, 1), r] for m, s, r in n.get("minerals", []) if round(s, 1) > 0],
                    "ports": n.get("ports"),            # its three busiest ports [[name, vessels]]
                    # operating pipelines through it [oil, gas] and LNG terminals [export, import] (GEM via Atlynx)
                    "pl": n.get("pipes"), "lt": n.get("lng"),
                    # power capacity (WRI): [fossil % of it, GW, [[fuel, GW] × 4]]
                    "en": [n["power"]["fossil"], round(n["power"]["mw"] / 1000, 1),
                           [[f, round(v / 1000, 1)] for f, v in n["power"]["by"]]] if n.get("power") else None}
    return out


def _lean(row: dict, *drop: str) -> dict:
    """Without empty fields (and `drop`): the map reads a missing key as no data."""
    return {k: v for k, v in row.items() if k not in drop and v not in (None, [], "")}


def _map(d: dict, q: dict, nodes: dict) -> dict:
    chokes = [{**{k: c[k] for k in ("id", "name", "lon", "lat", "chg", "day7", "tanker_share")}, "goods": ", ".join(c["goods"])}
              for c in d["chokepoints"].get("chokepoints", [])]
    picks = [v for v in VIEWS if v != "EXPOSURE" or q.get("exposure")]
    ev = d["events"]
    return {"id": "map", "n": 1, "title": "WORLD · {key}", "type": "map", "span": 9, "vis": PRIV, "follows": "countries",
            "picks": picks, "pick": "CONTROL",
            "nodes": {iso: _lean(n, "measures") for iso, n in nodes.items()},
            # lean: a name or holder the label already says, a source date only where the card shows it (ACTIVE)
            "areas": [_lean({**a, "name": None if a.get("name") in (a.get("holder"), a.get("label")) else a.get("name"),
                             "holder": None if a.get("holder") == a.get("label") else a.get("holder"),
                             "rev": a.get("rev") if a.get("kind") == "presence" else None}) for a in d["areas"]], "areas_url": f"api/geo/areas?v={d.get('areas_v', '')}",
            "trade_url": f"api/geo/trade?v={d.get('trade_v', '')}",
            "defence_url": f"api/geo/defence?v={d.get('defence_v', '')}",
            "defence_since": (d.get("defence_period") or [None])[0],
            "cells_url": f"api/geo/cells?v={d.get('cells_v', '')}", "chokepoints": chokes,
            "bases_url": f"api/geo/bases?v={d.get('bases_v', '')}",
            # who reaches beyond its ground (Atlynx): {inf: {state: [[kind, [targets]]]}, ties: [[a, b, kind]]}; the sites
            "reach": d.get("reach") or {"inf": {}, "ties": []}, "reach_url": f"api/geo/reach?v={d.get('reach_v', '')}",
            "sea_url": f"api/geo/sea?v={d.get('sea_v', '')}", "plants_url": f"api/geo/plants?v={d.get('plants_v', '')}",
            "energy_url": f"api/geo/energy?v={d.get('energy_v', '')}",
            "eez_url": f"api/geo/eez?v={d.get('eez_v', '')}" if d.get("eez_v") else None,
            "ports_url": f"api/geo/ports?v={d.get('ports_v', '')}",
            "flags_url": f"api/geo/flags?v={d.get('flags_v', '')}" if d.get("flags_v") else None,
            # the precise countries as vector tiles once `geo map` wrote them (else the map draws land.json)
            "tiles_v": (f := sources.GEO_DIR / tiles.FILE).is_file() and f.stat().st_mtime_ns // 1_000_000 or None,
            "density_url": f"api/geo/density?v={d.get('density_v', '')}" if d.get("density_v") else None,
            "edges": [[e["a"], e["b"], e["kind"]] for e in d["edges"]], "acd_year": d["acd"].get("year"),
            "mineral_names": list(d.get("minerals", {}).get("minerals", {})), "mineral_year": d.get("minerals", {}).get("year"),
            "blocs": {b: [name, kind, len(m)] for b, (name, kind, m, _, _) in blocs.BLOCS.items()},
            "ties": [[t, blocs.BLOCS[t][0], blocs.OWNER.get(t)] for t in blocs.TIES],
            "context": {"text": f"EVENTS TO {ev.get('last', '—')}"}}


def _risk(n: dict) -> str | None:
    """One word, the worst that holds: WAR = a state's armed conflict on its soil with 1,000+ battle deaths, last
    year (UCDP/PRIO) or so far this year (UCDP's events), CONFLICT = a smaller one, VIOLENCE = no such conflict but 100+ killed this year in organised violence
    (cartels, militias, attacks on civilians), TENSE = its GPR index at or above the 90th percentile of its own history,
    SANCTIONED = EU or US sanctions on it (many are listings of a few persons: below an acute reading). Fighting abroad (the US and UK over the Red Sea) is not its risk."""
    now = n.get("sb") or 0                      # this year's deaths in fighting with a state, on its soil (UCDP events)
    if n.get("wh") == 2 or now >= 1000:
        return "WAR"
    if n.get("wh") or now >= 25:
        return "CONFLICT"
    if (n.get("deaths") or 0) >= 100:
        return "VIOLENCE"
    if (n.get("gpr") or 0) >= 90:
        return "TENSE"
    return "SANCTIONED" if n.get("regimes") or n.get("us") else None


RISKS = ("WAR", "CONFLICT", "VIOLENCE", "TENSE", "SANCTIONED", None)      # _risk's words, worst first


# COUNTRIES' short names (the owner: a compact panel): whole names first, then words; the card keeps the full name
SHORT = {"United Arab Emirates": "UAE", "United States of America": "USA", "United States": "USA", "United Kingdom": "UK",
         "Central African Republic": "C. African Rep.", "Heard I. and McDonald Is.": "Heard & McDonald Is.",
         "U.S. Minor Outlying Is.": "US Minor Is.", "Br. Indian Ocean Ter.": "Br. Indian Ocean", "S. Geo. and the Is.": "S. Georgia Is.",
         "Fr. S. Antarctic Lands": "Fr. Antarctic Lands", "Cyprus U.N. Buffer Zone": "Cyprus UN Buffer",
         "Southern Patagonian Ice Field": "Patagonian Ice Field", "USNB Guantanamo Bay": "Guantanamo (US)"}
WORDS = ((r"\bRepublic\b", "Rep."), (r"\bDemocratic\b", "Dem."), (r"\bIslands\b", "Is."), (r"\bIsland\b", "I."),
         (r"\bTerritor(?:y|ies)\b", "Ter."), (r"\bSaint\b", "St."), (r" and ", " & "), (r"\bU\.S\.", "US"), (r"\bU\.N\.", "UN"))


def short_name(name: str) -> str:
    """A country's name as COUNTRIES writes it: UAE, USA, Dominican Rep., Trinidad & Tobago. Pure."""
    if name in SHORT:
        return SHORT[name]
    for a, b in WORDS:
        name = re.sub(a, b, name)
    return name


def _countries(nodes: dict, held: bool) -> dict:
    # what an investor reads at a glance: how bad, how deadly, what you hold there, what you could buy there; the
    # detail (GPR, sanctions, tariffs, blocs, trade) is on the map's card. Every country keeps its row (a map click
    # moves the cursor there); after the deadliest, by risk, holding, stocks — the ones with nothing, last, A → Z
    rows = sorted(({"iso": iso, "name": short_name(n["name"]), "risk": (rk := _risk(n)), "sev": len(RISKS) - 1 - RISKS.index(rk) if rk else None, "deaths": n["deaths"] or None,
                    "held": n["held"], "univ": n["univ"], **({"_find": n["name"]} if short_name(n["name"]) != n["name"] else {})}
                   for iso, n in nodes.items()),
                  key=lambda r: (RISKS.index(r["risk"]), -(r["held"] or 0), -(r["univ"] or 0), r["name"]))
    cols = [{"k": "iso", "label": "ISO", "fmt": "tkr", "vis": PRIV},
            {"k": "name", "label": "COUNTRY", "fmt": "text", "vis": PRIV},
            {"k": "risk", "label": "RISK", "fmt": "text", "vis": PRIV, "by": "sev"},      # sorts worst first, not A → Z
            {"k": "deaths", "label": "KILLED", "fmt": "int", "vis": PRIV, "align": "r"},
            *([{"k": "held", "label": "HELD", "fmt": "pct:1", "vis": PRIV, "align": "r"}] if held else []),
            {"k": "univ", "label": "Ω", "fmt": "int", "vis": PRIV, "align": "r"}]
    return {"id": "countries", "n": 2, "title": "COUNTRIES", "type": "table", "span": 3, "vis": PRIV, "fit": True, "whole": True,
            "key": "iso", "sort": ["deaths", "desc"], "cols": cols, "rows": rows, "enter": "UNIV {key}",
            "find": "FIND A COUNTRY · ISO OR NAME",          # a field over the table: 250 rows on 7 pages (the owner)
            "context": {"text": "ENTER → ITS STOCKS"}}


def _conflicts(d: dict) -> dict:
    allc = d["events"].get("conflicts", [])
    rows = [{"id": c["id"], "name": c["name"] if not c["name"].startswith("XXX") else
             f"UNATTRIBUTED · {', '.join(c['countries']) or '?'}", "kind": c["violence"], "deaths": c["deaths"],
             "last": c["last"], "where": " ".join(c["countries"]),
             "trend": list(c["monthly"].values())} for c in allc[:CONFLICT_ROWS]]
    return {"id": "conflicts", "n": 3, "title": "CONFLICTS", "type": "table", "span": 4, "vis": PRIV, "fit": True, "whole": True,
            "key": "id", "sort": ["deaths", "desc"], "rows": rows,
            "cols": [{"k": "name", "label": "CONFLICT", "fmt": "text", "vis": PRIV},
                     {"k": "deaths", "label": "DEATHS YTD", "fmt": "int", "vis": PRIV, "align": "r"},
                     {"k": "trend", "label": "BY MONTH", "fmt": "spark", "vis": PRIV},
                     {"k": "where", "label": "WHERE", "fmt": "tkr", "vis": PRIV},
                     {"k": "kind", "label": "KIND", "fmt": "text", "vis": PRIV, "lo": True},
                     {"k": "last", "label": "LAST", "fmt": "date", "vis": PRIV, "lo": True}],
            "context": {"text": f"UCDP · SHOWING {len(rows)} OF {len(allc)} · TO {d['events'].get('last', '—')}"}}


def _chokepoints(d: dict) -> dict:
    cp = d["chokepoints"]
    rows = [{"id": c["id"], "name": c["name"], "day7": c["day7"], "chg": c["chg"], "tanker": c["tanker_share"],
             "trend": c["weekly"]} for c in cp.get("chokepoints", [])]
    return {"id": "chokepoints", "n": 4, "title": "CHOKEPOINTS", "type": "table", "span": 4, "vis": PRIV, "fit": True, "whole": True,
            "key": "id", "sort": ["day7", "desc"], "rows": rows,
            "cols": [{"k": "name", "label": "CHOKEPOINT", "fmt": "text", "vis": PRIV},
                     {"k": "day7", "label": "SHIPS/DAY", "fmt": "num:1", "vis": PRIV, "align": "r"},
                     {"k": "chg", "label": "VS YEAR AGO", "fmt": "pct+:1", "vis": PRIV, "align": "r"},
                     {"k": "trend", "label": "52 WEEKS", "fmt": "spark", "vis": PRIV},
                     {"k": "tanker", "label": "TANKERS", "fmt": "pct:0", "vis": PRIV, "align": "r"}],
            "context": {"text": f"IMF PORTWATCH · 7 DAYS TO {cp.get('last') or '—'}"}}


def _chg(a, b):
    return None if a is None or b is None else a - b


UNIVERSE_BYTES = 40_000          # the UNIVERSE view's share of the payload (< 300 KB in all): a display limit, labelled


def _names(un: dict[str, list[dict]]) -> dict:
    """The side panel's UNIVERSE view: the COUNTRIES cursor's names in the broker universe, as many per country as
    UNIVERSE_BYTES holds (the same count for every country), Enter → SEC."""
    by = {}
    for n in range(30, 0, -1):
        by = {iso: {"rows": [{**r, "_i": i} for i, r in enumerate(rows[:n])],
                    "context": f"{min(n, len(rows))} OF {len(rows)} LIVE NAMES · MOST TRADED FIRST · ENTER → SEC"}
              for iso, rows in un.items()}
        if len(json.dumps(by)) <= UNIVERSE_BYTES:
            break
    return {"id": "side", "n": 5, "title": "Ω → {key}", "type": "table", "span": 4, "vis": PRIV, "fit": True, "whole": True,
            "key": "tkr", "follows": "countries", "rows_by_key": by, "rows": [], "sort": ["_i", "asc"],
            "enter": "SEC {key}",
            "cols": [{"k": "tkr", "label": "TICKER", "fmt": "tkr", "vis": PRIV},
                     {"k": "name", "label": "NAME", "fmt": "text", "vis": PRIV},
                     {"k": "sector", "label": "SECTOR", "fmt": "text", "vis": PRIV, "lo": True},
                     {"k": "turn", "label": "€M/DAY", "fmt": "num:1", "vis": PRIV, "align": "r"}],
            # a followed table without the cursor's key shows this (web table.js followed, tui the same)
            "context": {"text": "NONE OF ITS COMPANIES IN Ω"}}


def _macro(d: dict, q: dict | None = None) -> dict:
    rows = [{"id": sid, "name": s["label"], "last": s["last"], "d1m": _chg(s["last"], s["m1"]),
             "d1y": _chg(s["last"], s["y1"]), "trend": s["weekly"][-104:], "day": s["day"]}
            for sid, s in d["fred"].items()]
    macro = {"id": "side", "n": 5, "title": "MACRO", "type": "table", "span": 4, "vis": PRIV, "fit": True, "whole": True,
             "key": "id", "sort": ["i", "asc"], "rows": [{**r, "i": i} for i, r in enumerate(rows)],
             "cols": [{"k": "name", "label": "SERIES", "fmt": "text", "vis": PRIV},
                      {"k": "last", "label": "LAST", "fmt": "num:2", "vis": PRIV, "align": "r"},
                      {"k": "d1m", "label": "1M Δ", "fmt": "num+:2", "vis": PRIV, "align": "r"},
                      {"k": "d1y", "label": "1Y Δ", "fmt": "num+:2", "vis": PRIV, "align": "r"},
                      {"k": "trend", "label": "2Y", "fmt": "spark", "vis": PRIV},
                      {"k": "day", "label": "AS OF", "fmt": "date", "vis": PRIV}],
             "context": {"text": "FRED · WEEKLY CLOSES"}}
    g = {**d["gpr"], **({"TPU": d["tpu"]} if d.get("tpu") else {})}
    trows = [{"id": k, "name": "TRADE POLICY (TPU)" if k == "TPU" else k if k in ("WORLD", "THREATS", "ACTS")
              else world.countries().get(k, {}).get("name", k),
              "now": _r(v["now"], 2), "pct": _r(v["pct"], 0), "vs12": _r(v["now"] / v["avg12"] * 100 - 100, 0)
              if v.get("avg12") else None, "trend": [x[1] for x in v["series"][-60:]], "month": v["month"]}
             for k, v in g.items()]
    tension = {"id": "side", "n": 5, "title": "TENSION", "type": "table", "span": 4, "vis": PRIV, "fit": True, "whole": True,
               "key": "id", "sort": ["pct", "desc"], "rows": trows,
               "cols": [{"k": "name", "label": "INDEX", "fmt": "text", "vis": PRIV},
                        {"k": "now", "label": "NOW", "fmt": "num:2", "vis": PRIV, "align": "r"},
                        {"k": "pct", "label": "%ILE", "fmt": "num:0", "vis": PRIV, "align": "r"},
                        {"k": "vs12", "label": "VS 12M", "fmt": "pct+:0", "vis": PRIV, "align": "r"},
                        {"k": "trend", "label": "5Y", "fmt": "spark", "vis": PRIV},
                        {"k": "month", "label": "MONTH", "fmt": "date", "vis": PRIV}],
               "context": {"text": "CALDARA-IACOVIELLO GPR · TRADE POLICY UNCERTAINTY (FED BOARD) · %ILE = OWN HISTORY"}}
    arows = [{"id": a["id"], "name": a["title"], "state": a["state"], "asof": a["asof"], "records": a["records"],
              "fetched": (a["fetched"] or "")[:16].replace("T", " ") or None,
              "unmatched": len(a["unmatched"]) or None,
              "note": a["error"] or (("UNMATCHED: " + ", ".join(a["unmatched"])) if a["unmatched"] else a["licence"])}
             for a in d["audit"]]
    if (ua := (q or {}).get("universe_audit")):       # the broker's names: every one placed on a country, or named here
        bad = [f"{c} ×{k}" for c, k in sorted(ua["unplaced"].items(), key=lambda x: -x[1])]
        far = ua.get("elsewhere") or []
        arows.append({"id": "universe", "name": "Ω · broker universe", "state": "OK" if ua["records"] else "MISSING",
                      "asof": None, "records": ua["records"], "fetched": None, "unmatched": len(bad) or None,
                      "note": " · ".join(x for x in (
                          ("UNPLACED: " + ", ".join(bad)) if bad else "python -m monitor universe refresh",
                          f"{len(far)} WITH AN ISIN FROM ANOTHER COUNTRY (NOT ADR / OFFSHORE), CHECK: " + ", ".join(far)
                          + " · FIX ONE WITH [countries] IN settings.toml" if far else "") if x)})
    audit = {"id": "side", "n": 5, "title": "SOURCES", "type": "table", "span": 4, "vis": PRIV, "fit": True, "whole": True,
             "key": "id", "sort": ["i", "asc"], "rows": [{**r, "i": i} for i, r in enumerate(arows)],
             "cols": [{"k": "name", "label": "SOURCE", "fmt": "text", "vis": PRIV},
                      {"k": "state", "label": "STATE", "fmt": "text", "vis": PRIV},
                      {"k": "asof", "label": "DATA TO", "fmt": "text", "vis": PRIV},
                      {"k": "records", "label": "RECORDS", "fmt": "int", "vis": PRIV, "align": "r"},
                      {"k": "unmatched", "label": "UNMATCHED", "fmt": "int", "vis": PRIV, "align": "r"},
                      {"k": "fetched", "label": "FETCHED (UTC)", "fmt": "text", "vis": PRIV, "lo": True},
                      {"k": "note", "label": "LICENCE · ISSUE", "fmt": "text", "vis": PRIV}],
             "context": {"text": "EVERY NODE NAMES ONE OF THESE · " + " · ".join(f"{s[0]} ({s[3]})" for s in sources.STATIC)}}
    mrows = []
    for name, m in d.get("minerals", {}).get("minerals", {}).items():
        top = list(m["by"].items())
        mrows.append({"id": name, "name": name, "top": top[0][0] if top else None,
                      "share": top[0][1][1] if top else None, "top3": round(sum(v[1] for _, v in top[:3]), 1) if top else None,
                      "n": len(top), "year": m["year"],
                      "who": " · ".join(f"{iso} {v[1]:.0f}" for iso, v in top[1:3]) if top else None})
    years = {str(r["year"]) for r in mrows if r["year"]}
    mins = {"id": "side", "n": 5, "title": "MINERALS", "type": "table", "span": 4, "vis": PRIV, "fit": True, "whole": True,
            "key": "id", "sort": ["share", "desc"], "rows": sorted(mrows, key=lambda r: -(r["share"] or 0)),
            "cols": [{"k": "name", "label": "MINERAL", "fmt": "text", "vis": PRIV},
                     {"k": "top", "label": "LEADER", "fmt": "tkr", "vis": PRIV},
                     {"k": "share", "label": "%", "fmt": "num:0", "vis": PRIV, "align": "r"},
                     {"k": "who", "label": "NEXT %", "fmt": "text", "vis": PRIV},
                     {"k": "top3", "label": "TOP 3 %", "fmt": "num:0", "vis": PRIV, "align": "r", "lo": True},
                     {"k": "n", "label": "PRODUCERS", "fmt": "int", "vis": PRIV, "align": "r", "lo": True},
                     *([{"k": "year", "label": "YEAR", "fmt": "text", "vis": PRIV, "lo": True}] if len(years) > 1 else [])],
            "context": {"text": f"WORLD MINING DATA {' / '.join(sorted(years)) or ''} · SHARE OF WORLD PRODUCTION"}}
    su = d.get("supply") or {}
    who = lambda xs: " · ".join(f"{iso} {s:.0f}" for iso, s in xs[:3])       # display limit: the first 3, labelled
    srows = [{"id": hs, "name": g["label"] + (" *" if g["partial"] else ""), "top": g["x"][0][1] if g["x"] else None,
              "top3": round(sum(s for _, s in g["x"][:3]), 1) if g["x"] else None, "n": g["n"],
              "x": who(g["x"]) or None, "m": who(g["m"]) or None} for hs, g in su.get("goods", {}).items()]
    supply = {"id": "side", "n": 5, "title": "SUPPLY", "type": "table", "span": 4, "vis": PRIV, "fit": True, "whole": True,
              "key": "id", "sort": ["top3", "desc"], "rows": srows,
              "cols": [{"k": "name", "label": "GOOD", "fmt": "text", "vis": PRIV},
                       {"k": "top", "label": "TOP %", "fmt": "num:0", "vis": PRIV, "align": "r"},
                       {"k": "top3", "label": "TOP 3 %", "fmt": "num:0", "vis": PRIV, "align": "r", "lo": True},
                       {"k": "n", "label": "EXPORTERS", "fmt": "int", "vis": PRIV, "align": "r", "lo": True},
                       {"k": "x", "label": "TOP 3 EXPORT %", "fmt": "text", "vis": PRIV},
                       {"k": "m", "label": "TOP 3 IMPORT %", "fmt": "text", "vis": PRIV, "lo": True}],
              "context": {"text": f"UN COMTRADE {su.get('year') or ''} · SHARE OF WHAT REPORTING COUNTRIES DECLARE · "
                                  "RUSSIA, IRAN, UAE, TAIWAN REPORT NOTHING · HUBS (HKG SGP NLD) INCLUDE RE-EXPORTS · "
                                  "* = ANSWER CUT SHORT"}}
    return {"id": "side", "n": 5, "span": 4, "vis": PRIV,
            "picks": ["MACRO", "TENSION", "MINERALS", "SUPPLY", "Ω", "SOURCES"], "pick": "MACRO",
            "views": {"MACRO": macro, "TENSION": tension, "MINERALS": mins, "SUPPLY": supply,
                      "Ω": _names((q or {}).get("universe") or {}), "SOURCES": audit}}


def assemble(parts: dict, meta: dict) -> dict:
    d, q = parts["daily"], parts.get("quote") or {}
    nodes = _nodes(d, q)
    bad = [a["title"] for a in d["audit"] if a["state"] != "OK"]
    return {"screen": "GEO", "title": "World", "meta": meta, "help": HELP,
            "context": {"text": f"{len(nodes)} COUNTRIES · {len(d['edges'])} LINKS · {len(d['audit'])} SOURCES"
                        + (f" · NOT CURRENT: {', '.join(bad)}" if bad else " · ALL CURRENT")},
            "panels": [_map(d, q, nodes), _countries(nodes, bool(q.get("exposure"))), _conflicts(d),
                       _chokepoints(d), _macro(d, q)]}


SCREEN = Screen(id="GEO", title="World", fkey=None, status="live", public=False, tiers=("quote", "daily"),
                deps=DEPS, compute=compute, assemble=assemble, uses_inputs=True,
                daily_h=24 * 7,   # sources gathered once a week (light on the machine); REFRESH any time
                own_net=("daily",))   # its sources' own client, never Yahoo: PORT & co. never wait behind a gather
