"""One picture of the world from every source: each country a node (blocs, wars, sanctions, tension), the edges
between them (conflict sides and their backers, shared blocs), the ground held against a claim, the chokepoints
and the macro series — each value carrying the source it came from, so any node can be checked.

`gather` reads geo.sources (fetching what is stale, keeping the last good file on a failure) and is the GEO
screen's daily part; `audit` says per source what came in, how fresh it is and what failed to match.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from monitor.data.files import write_text_atomic
from monitor.geo import blocs, control, parse, sources, world

# The parsers each source feeds (a parse error is recorded like a fetch error: the rest still draws)
STEPS = {
    "deepstate": lambda raw: parse.deepstate(raw),
    "ucdp_events": lambda raw: parse.ucdp_events(raw),
    "ucdp_acd": lambda raw: parse.ucdp_acd(raw),
    "eu_sanctions": lambda raw: parse.eu_sanctions(raw),
    "gpr": lambda raw: parse.gpr(raw),
    "gpr_daily": lambda raw: parse.gpr_daily(raw),
    "fred": lambda raw: parse.fred(raw, sources.FRED),
    "wiki_control": lambda raw: control.parse(raw),
    "minerals": lambda raw: parse.minerals(raw),
}
AREAS_FILE = "areas.geojson"           # the areas' shapes, beside the sources: the map fetches them (/api/geo/areas)
FACTS_FILE = "facts.json"              # per country what the sources state, for screens that only need to read it
LIGHT = ("name", "kind", "holder", "claimants", "backer", "src", "module", "rev", "towns", "color")


def _parsed(raw: dict[str, bytes | None]) -> tuple[dict, dict]:
    out, errors = {}, {}
    for sid, step in STEPS.items():
        if raw.get(sid) is None:
            continue
        try:
            out[sid] = step(raw[sid])
        except Exception as e:                  # noqa: BLE001 — one bad file never blanks the others
            errors[sid] = f"parse: {type(e).__name__}: {e}"[:200]
    if raw.get("chokepoints") is not None:
        try:
            out["chokepoints"] = parse.chokepoints(raw["chokepoints"], raw.get("transits"))
        except Exception as e:                  # noqa: BLE001
            errors["chokepoints"] = f"parse: {type(e).__name__}: {e}"[:200]
    return out, errors


def areas(p: dict) -> list[dict]:
    """Ground held against a claim: DeepStateMap's daily line where it answers (it replaces Natural Earth's
    Crimea and 2014 Donbas), Natural Earth's (corrected) disputed areas everywhere else."""
    live = p.get("deepstate", {}).get("areas", [])
    out = [{**a, "claimants": [a["claimant"]], "backer": None, "src": "deepstate"} for a in live]
    out += [a for a in world.disputed() if not (live and a.get("superseded_by") == "deepstate")]
    for title, mod in p.get("wiki_control", {}).items():
        out += [{**f["properties"], "geometry": f["geometry"]} for f in control.zones(title, mod)]
    return out


def write_areas(found: list[dict]) -> str:
    """The areas' shapes to local/geo/areas.geojson (when changed); their version for the map's URL."""
    text = json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {k: a.get(k) for k in LIGHT}, "geometry": a["geometry"]} for a in found]},
        separators=(",", ":"), ensure_ascii=False)
    f = sources.GEO_DIR / AREAS_FILE
    if not f.is_file() or f.read_text(encoding="utf-8") != text:
        write_text_atomic(f, text)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def network(p: dict) -> dict[str, dict]:
    """Every country a node; what each source says about it, under that source's id."""
    acd = p.get("ucdp_acd", {}).get("conflicts", [])
    nodes = {}
    for iso, c in world.countries().items():
        n = {"name": c["name"], "region": c.get("region"), "align": blocs.align(iso), "blocs": blocs.of(iso)}
        if (g := p.get("gpr", {}).get(iso)) is not None:
            n["gpr"] = {k: g[k] for k in ("now", "pct", "avg12", "month")}
        if (w := p.get("ucdp_events", {}).get("countries", {}).get(iso)) is not None:
            n["war"] = w
        mine = [c for c in acd if iso in c["where"] or iso in c["a"] or iso in c["b"]]
        backing = [c for c in acd if iso in c["a_backers"] or iso in c["b_backers"]]
        if mine:
            n["conflicts"] = [c["id"] for c in mine]
            n["war_level"] = max(c["intensity"] for c in mine)
        if backing:
            n["backs"] = [c["id"] for c in backing]
        mins = [(name, by[iso][1], rank) for name, m in p.get("minerals", {}).get("minerals", {}).items()
                for rank, by in [(list(m["by"]).index(iso) + 1 if iso in m["by"] else 0, m["by"])] if rank]
        if mins:
            n["minerals"] = sorted(mins, key=lambda x: -x[1])        # (mineral, world share %, producer rank)
        # the EU's blocking statute is filed under the country whose laws it shields EU firms from (the US): its one
        # measure type, "Protection against ...", says it restricts nothing there
        s = [r for r in p.get("eu_sanctions", {}).get("countries", {}).get(iso, [])
             if not r["measures"] or not all(m.startswith("Protection against") for m in r["measures"])]
        if s:
            n["sanctions"] = [r["name"] for r in s]
            n["measures"] = sorted({m for r in s for m in r["measures"]})
        nodes[iso] = n
    return nodes


def edges(p: dict) -> list[dict]:
    """Country-to-country links the sources state: opposing sides of an armed conflict, and a backer to the side
    it backs. (Shared blocs are in each node's `blocs`.)"""
    out = []
    for c in p.get("ucdp_acd", {}).get("conflicts", []):
        for a in c["a"]:
            out += [{"a": a, "b": b, "kind": "war", "conflict": c["id"], "intensity": c["intensity"]} for b in c["b"]]
        for side, backers in ((c["a"], c["a_backers"]), (c["b"], c["b_backers"])):
            for x in backers:
                out += [{"a": x, "b": s, "kind": "backs", "conflict": c["id"]} for s in (side or c["where"][:1])]
    return out


def audit(p: dict, errors: dict) -> list[dict]:
    """Per source: when it was fetched, the date its data runs to, how many records, what failed to match."""
    m = sources.meta()
    asof = {"deepstate": p.get("deepstate", {}).get("asof"), "ucdp_events": p.get("ucdp_events", {}).get("last"),
            "ucdp_acd": str(p.get("ucdp_acd", {}).get("year") or "") or None,
            "eu_sanctions": p.get("eu_sanctions", {}).get("last"),
            "gpr": (p.get("gpr", {}).get("WORLD") or {}).get("month"),
            "gpr_daily": (p.get("gpr_daily", {}).get("x") or [None])[-1],
            "transits": p.get("chokepoints", {}).get("last"),
            "fred": max((s["day"] for s in p.get("fred", {}).values()), default=None),
            "minerals": str(p.get("minerals", {}).get("year") or "") or None,
            "wiki_control": min((m["rev"][:10] for m in p.get("wiki_control", {}).values() if m.get("rev")), default=None)}
    count = {"deepstate": len(p.get("deepstate", {}).get("areas", [])),
             "ucdp_events": sum(c["events"] for c in p.get("ucdp_events", {}).get("countries", {}).values()),
             "ucdp_acd": len(p.get("ucdp_acd", {}).get("conflicts", [])),
             "eu_sanctions": sum(len(v) for v in p.get("eu_sanctions", {}).get("countries", {}).values()),
             "gpr": len(p.get("gpr", {})), "gpr_daily": len(p.get("gpr_daily", {}).get("x", [])),
             "chokepoints": len(p.get("chokepoints", {}).get("chokepoints", [])),
             "transits": sum(len(c["weekly"]) for c in p.get("chokepoints", {}).get("chokepoints", [])),
             "fred": len(p.get("fred", {})),
             "minerals": len(p.get("minerals", {}).get("minerals", {})),
             "wiki_control": sum(len(m["marks"]) for m in p.get("wiki_control", {}).values())}
    out = []
    for sid, s in sources.SOURCES.items():
        rec = m.get(sid, {})
        err = errors.get(sid) or (rec.get("error") if rec.get("error_at", "") > rec.get("fetched", "") else None)
        unmatched = p.get(sid, {}).get("unmatched", []) if isinstance(p.get(sid), dict) else []
        if sid == "wiki_control":               # per module: the mark files its legend does not name
            tally: dict[str, int] = {}
            for m in p.get(sid, {}).values():
                for f, n in m["unmatched"].items():
                    tally[f] = tally.get(f, 0) + n
            unmatched = [f"{f} ×{n}" for f, n in sorted(tally.items(), key=lambda x: -x[1])]
        state = "MISSING" if not count.get(sid) else "STALE" if err else "OK"   # STALE: the last good file
        out.append({"id": sid, "title": s.title, "what": s.what, "url": s.url, "licence": s.licence,
                    "state": state, "fetched": rec.get("fetched"), "asof": asof.get(sid),
                    "records": count.get(sid, 0), "unmatched": unmatched, "error": err})
    return out


def country_facts(nodes: dict, found: list[dict], asof: dict, acd: list[dict] = (),
                  fought: dict[int, list[str]] | None = None) -> dict:
    """{iso: facts} — only what a source states, each with that source's date; no score, no threshold:
    war = UCDP/PRIO intensity of armed conflict ON its territory (1 = 25-999 battle deaths a year, 2 = 1000+) —
    ACD's location of an interstate conflict is its parties' countries (US + UK vs Yemen over the Red Sea lists both),
    so where this year's georeferenced events of that conflict happened (`fought`, conflict id → countries) decides;
    a conflict without events this year keeps ACD's location. abroad = where it fights as a side elsewhere.
    deaths = UCDP candidate events this
    year, sanctions = EU regimes naming the country, gpr_pct = its GPR against its own history, contested = areas
    inside or claimed by it held by another, top_minerals = minerals where it is the world's #1 producer."""
    held: dict[str, list[str]] = {}
    for a in found:
        for iso in a.get("claimants") or []:
            held.setdefault(iso, []).append(a.get("holder") or a.get("name") or "")
    out = {}
    for iso, n in nodes.items():
        ground = {c["id"]: (fought or {}).get(c["id"]) or c["where"] for c in acd}
        home = [c["intensity"] for c in acd if iso in c["where"] and iso in ground[c["id"]]]
        away = {w for c in acd if (iso in c["a"] or iso in c["b"]) and iso not in ground[c["id"]]
                for w in ground[c["id"]]}
        f = {"war": max(home) if home else None, "abroad": sorted(away), "deaths": (n.get("war") or {}).get("deaths"),
             "sanctions": n.get("sanctions") or [], "gpr_pct": (n.get("gpr") or {}).get("pct"),
             "contested": sorted(set(held.get(iso, []))),
             "top_minerals": [m for m, _, r in n.get("minerals", []) if r == 1]}
        if any(v not in (None, []) for v in f.values()):
            out[iso] = f
    return {"asof": asof, "countries": out}


def facts() -> dict:
    """The last gathered country facts (local/geo/facts.json); empty before the first gather."""
    f = sources.GEO_DIR / FACTS_FILE
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {"asof": {}, "countries": {}}


def gather(*, force: bool = False) -> dict:
    """The GEO screen's daily part (picklable)."""
    raw = sources.fetch_all(force=force)
    p, errors = _parsed(raw)
    found = areas(p)
    nodes, checked = network(p), audit(p, errors)
    write_text_atomic(sources.GEO_DIR / FACTS_FILE, json.dumps(
        country_facts(nodes, found, {a["id"]: a["asof"] for a in checked}, p.get("ucdp_acd", {}).get("conflicts", []),
                      {c["id"]: c["countries"] for c in p.get("ucdp_events", {}).get("conflicts", [])}),
        ensure_ascii=False))
    return {"asof": datetime.now(timezone.utc).isoformat(timespec="seconds"), "nodes": nodes, "edges": edges(p),
            "areas": [{k: a.get(k) for k in LIGHT} for a in found], "areas_v": write_areas(found), "acd": p.get("ucdp_acd", {}), "events": p.get("ucdp_events", {}),
            "chokepoints": p.get("chokepoints", {}), "fred": p.get("fred", {}), "gpr": p.get("gpr", {}),
            "gpr_daily": p.get("gpr_daily", {}), "sanctions": p.get("eu_sanctions", {}),
            "minerals": p.get("minerals", {}),
            "audit": checked}
