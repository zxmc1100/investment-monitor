import { test } from "node:test";
import assert from "node:assert/strict";
import { fan, featureKeys, focus, groupCard, groupsOn, legendRows, viewPaint, zoneTip } from "../../web/app/render/map.js";

const nodes = { UKR: { align: "NONE", deaths: 70000, gpr: 88, regimes: ["a", "b"], held: null },
  DEU: { align: "WESTERN", deaths: null, gpr: 40, regimes: [], held: 12.5 }, RUS: { align: "EASTERN", deaths: 9000, gpr: null, regimes: ["a"], held: null } };

test("BLOCS paints each country by its camp", () => {
  const { fill, legend } = viewPaint("BLOCS", nodes);
  assert.equal(fill.DEU, "#2f6fb3");
  assert.equal(fill.RUS, "#b3402f");
  assert.deepEqual(legend.map((l) => l[0]), ["WESTERN", "EASTERN", "BOTH", "NONE"]);
});

test("WAR ramps deaths on a log scale; no deaths is NO DATA", () => {
  const { fill } = viewPaint("WAR", nodes);
  assert.notEqual(fill.UKR, fill.RUS);
  assert.equal(fill.DEU, "#23272e");
});

test("CONTROL keeps the political colours (no fill map)", () => {
  assert.equal(viewPaint("CONTROL", nodes).fill, null);
});

test("a country's box spans all its shapes", async () => {
  const { boxes } = await import("../../web/app/render/map.js");
  const world = { features: [
    { properties: { iso: "AAA" }, geometry: { type: "Polygon", coordinates: [[[1, 2], [3, 2], [3, 4], [1, 2]]] } },
    { properties: { iso: "AAA" }, geometry: { type: "MultiPolygon", coordinates: [[[[-5, 0], [-4, 0], [-4, 1], [-5, 0]]]] } }] };
  assert.deepEqual(boxes(world).AAA, [-5, 0, 3, 4]);
});

test("MINERALS paints a country by its largest share of any one mineral", () => {
  const { fill, legend } = viewPaint("MINERALS", { COD: { min: [[0, 74.5, 1], [1, 11, 2]] }, IDN: { min: [[0, 11.5, 2]] }, DEU: {} });
  assert.notEqual(fill.COD, fill.IDN);
  assert.equal(fill.DEU, "#23272e");
  assert.equal(legend[1][0], "100 % OF A MINERAL");
});

test("SANCTIONS counts EU regimes and US programs together", () => {
  const n = { IRN: { regimes: ["a"], us: [["IRAN", 9], ["IRGC", 3]] }, CUB: { us: [["CUBA", 1]] }, DEU: { regimes: [] } };
  const { fill, legend } = viewPaint("SANCTIONS", n);
  assert.notEqual(fill.IRN, fill.CUB);
  assert.equal(fill.DEU, "#23272e");
  assert.equal(legend[1][0], "3");
});

test("TARIFFS paints by how many US tariff headings name the country", () => {
  const { fill, legend } = viewPaint("TARIFFS", { CHN: { tar: [22, 7.5, 100, null, null] }, MEX: { tar: [1, 25, 25, null, null] }, DEU: {} });
  assert.notEqual(fill.CHN, fill.MEX);
  assert.equal(fill.DEU, "#23272e");
  assert.equal(legend[1][0], "22 HEADINGS");
});

test("TRADE WAR paints who imposed measures on the cursor's goods; the EU's count for every member", () => {
  const nodes = { CHN: {}, USA: {}, DEU: {}, FRA: {}, IND: {}, BRA: {} };
  const d = { by: { USA: { CHN: 190, EU: 34 }, EU: { CHN: 142 }, IND: { CHN: 257, DEU: 2 } }, eu: ["DEU", "FRA"] };
  const { fill, legend } = viewPaint("TRADE WAR", nodes, d, "CHN");
  assert.equal(fill.DEU, fill.FRA);                       // the EU's 142, on both members
  assert.notEqual(fill.IND, fill.USA);
  assert.equal(fill.BRA, "#23272e");
  assert.equal(fill.CHN, "#23272e");                      // never itself
  assert.equal(legend[1][0], "257 SINCE 1995");
  const de = viewPaint("TRADE WAR", nodes, d, "DEU").fill;   // an EU member: its own + the EU-wide ones
  assert.notEqual(de.USA, "#23272e");
  assert.equal(de.FRA, "#23272e");                        // a fellow member never imposes on it
});

test("the card follows the view: one fact a line, a single rate once", async () => {
  const { cardHtml } = await import("../../web/app/render/map.js");
  const n = { name: "Spain", align: "WESTERN", blocs: ["NATO", "EU"], tar: [7, 20, 20, 15, 15], tw: [191, 463], tweu: true,
    twho: [["IND", 59], ["CHN", 33]], ret: [0, 4], tx: [["FRA", 14.1]], tm: [["CHN", 11.1]], ty: 2025, deaths: 4, war: 0 };
  const p = { nodes: { FRA: { name: "France" }, CHN: { name: "China" }, IND: { name: "India" } }, blocs: { NATO: ["North Atlantic Treaty Organization"] } };
  const tariffs = cardHtml("ESP", n, "TARIFFS", p);
  assert.match(tariffs, /DUTY ADDED<\/span><b>\+20 %/);           // not "+20–20 %"
  assert.match(tariffs, /FLAT DUTY<\/span><b>15 %/);
  assert.doesNotMatch(tariffs, /EXPORTS/);                          // another view's facts stay off
  const tw = cardHtml("ESP", n, "TRADE WAR", p);
  assert.match(tw, /BY India<\/span><b>59/);
  assert.match(tw, /BY THE EU \(FOR IT\)<\/span><b>463/);
  assert.match(tw, /IN FORCE<\/span><b>0 OF 4 LISTED/);
  assert.match(cardHtml("ESP", n, "TRADE", p), /France<\/span><b>14\.1 %/);
  assert.match(cardHtml("ESP", n, "BLOCS", p), /NATO<\/span><b>North Atlantic Treaty Organization/);
  assert.equal(cardHtml("ESP", null, "TRADE", p), "");
});

test("TRADE draws its lines to the top partners each way, on great circles that never jump the map", async () => {
  const { tradeLines } = await import("../../web/app/render/map.js");
  const nodes = { USA: { lon: -98, lat: 39 }, CHN: { lon: 104, lat: 35 }, MEX: { lon: -102, lat: 23 }, JPN: { lon: 138, lat: 36 } };
  const trade = { USA: { y: 2024, x: { MEX: 15.9, CHN: 7.1, ZZZ: 3 }, m: { CHN: 13.4, MEX: 15.5 } } };
  const fc = tradeLines("USA", nodes, trade, 1);
  assert.deepEqual(fc.features.map((f) => [f.properties.dir, f.properties.partner]), [["x", "MEX"], ["m", "MEX"]]);
  const all = tradeLines("USA", nodes, trade).features;
  assert.equal(all.length, 4);                                   // ZZZ: not on the map
  const toChina = all.find((f) => f.properties.dir === "x" && f.properties.partner === "CHN").geometry.coordinates;
  assert.deepEqual(toChina[0], [-98, 39]);
  for (let i = 1; i < toChina.length; i++) assert.ok(Math.abs(toChina[i][0] - toChina[i - 1][0]) < 30);   // over the Pacific
  assert.ok(toChina.at(-1)[0] < -180 && Math.abs(toChina.at(-1)[0] + 360 - 104) < 1e-6);
  assert.deepEqual(tradeLines("FRA", nodes, trade).features, []);
});

test("TRADE's lines follow the sea lanes from the nearest coast, name the passages, and go overland to neighbours", async () => {
  const { tradeLines } = await import("../../web/app/render/map.js");
  const nodes = { AAA: { lon: 0, lat: 0 }, BBB: { lon: 40, lat: 0 }, NNN: { lon: 1, lat: 1 }, FFF: { lon: 3, lat: 3 } };
  const net = {                                    // AAA's coast: 0 (near) and 3 (far); BBB's: 2
    nodes: [[1, 0], [20, 5], [39, 0], [10, 40]],
    edges: [[0, 1, 2300, 0, [[1, 0], [20, 5]]], [2, 1, 2300, -1, [[39, 0], [20, 5]]], [3, 2, 100, -1, [[10, 40], [39, 0]]]],
    passages: ["SUEZ CANAL"], coast: { AAA: [0, 3], BBB: [2], FFF: [2] }, adj: { AAA: ["NNN"] } };
  const fc = tradeLines("AAA", nodes, { AAA: { x: { BBB: 9, NNN: 5, FFF: 1 }, m: { BBB: 4 } } }, 10, net).features;
  const x = fc.find((f) => f.properties.dir === "x" && f.properties.partner === "BBB");
  assert.deepEqual(x.geometry.coordinates, [[0, 0], [1, 0], [20, 5], [20, 5], [39, 0], [40, 0]]);   // not via the far end 3
  assert.equal(x.properties.via, "SUEZ CANAL");
  const m = fc.find((f) => f.properties.dir === "m");
  assert.deepEqual(m.geometry.coordinates, [...x.geometry.coordinates].reverse());               // from the supplier
  assert.equal(fc.find((f) => f.properties.partner === "NNN").properties.via, "OVERLAND");
  assert.equal(fc.find((f) => f.properties.partner === "FFF").properties.via, "OVERLAND");                  // a detour
});

test("CONTROL around the cursor: it, then its allies tie by tie, the closest first; an owner and its status holders", () => {
  const n = { RUS: { blocs: ["UNION", "CSTO"] }, BLR: { blocs: ["UNION", "CSTO"] }, KAZ: { blocs: ["CSTO"] },
    USA: { blocs: ["NATO"] }, DEU: { blocs: ["EU", "NATO"] }, FRA: { blocs: ["EU", "NATO"] }, JPN: { blocs: ["MNNA"] }, KOR: { blocs: ["MNNA"] } };
  const ties = [["UNION", "Union State", null], ["EU", "European Union", null], ["NATO", "NATO", null], ["CSTO", "CSTO", null], ["MNNA", "US major non-NATO allies", "USA"]];
  const r = focus("RUS", n, ties, { RUS: 1 });
  assert.equal(r.fill.RUS, r.accent);
  assert.notEqual(r.fill.BLR, r.fill.KAZ);                       // Belarus: the Union State, not just the CSTO
  assert.deepEqual(r.ties.map((t) => t[0]), ["UNION", "CSTO"]);  // CSTO counts its members, Belarus coloured once
  assert.equal(r.fill.USA, undefined);
  const us = focus("USA", n, ties);
  assert.deepEqual(us.ties.map((t) => t[0]), ["NATO", "MNNA"]);
  assert.ok(us.fill.JPN && us.fill.KOR && us.fill.DEU);
  const jp = focus("JPN", n, ties);
  assert.deepEqual(Object.keys(jp.fill).sort(), ["JPN", "USA"]);  // a holder sees the owner, not the other holders
  assert.equal(focus("XXX", n, ties), null);
  const dk = focus("DNK", { DNK: { blocs: [] }, GRL: { sov: "DNK", blocs: [] }, ISL: { blocs: [] } }, [], { DNK: 2 });
  assert.equal(dk.fill.GRL, dk.fill.DNK);                 // a territory wears its state's colour
  assert.equal(dk.fill.ISL, undefined);
});

test("bases on the very same point fan round it a flag apart; bases a kilometre apart keep their places", () => {
  const a = { lon: 43.1450, lat: 11.5880 }, b = { lon: 43.1450, lat: 11.5880 }, c = { lon: 43.1455, lat: 11.5884 };
  const lemonnier = { lon: 43.159, lat: 11.547 }, ba188 = { lon: 43.150, lat: 11.553 };
  const off = fan([a, b, c, lemonnier, ba188]);
  assert.equal(off.get(lemonnier), undefined);
  assert.equal(off.get(ba188), undefined);
  const pts = [a, b, c].map((r) => off.get(r));
  for (let i = 0; i < 3; i++) for (let k = i + 1; k < 3; k++) assert.ok(Math.hypot(pts[i][0] - pts[k][0], pts[i][1] - pts[k][1]) >= 25);
});

test("a faction coloured near the picked country's own colour takes the palette's farthest instead", async () => {
  const { factionsBeside } = await import("../../web/app/render/map.js");
  const pal = factionsBeside("#d0703a");
  assert.notEqual(pal[6], "#b0703a");              // JNIM's orange beside Burkina's
  assert.ok(!pal.slice(0, 6).concat(pal.slice(7)).includes(pal[6]));   // and no other faction's colour
  assert.equal(pal[2], "#6f9fbf");                 // a far one keeps its own
});

test("an armed group is one across borders: a country's groups by name, a picked group's card lists all its ground", () => {
  const z = (holder, claimants, kind = "held", extra = {}) => ({ properties: { holder, claimants, kind, fc: 1, ...extra } });
  const fc = { features: [z("CNEB", ["COL"]), z("CNEB", ["PER"]), z("ELN", ["VEN"], "presence", { towns: 2, src: "ucdp" }),
    { properties: { holder: "RUS", claimants: ["UKR"], kind: "held", hmc: 3, fc: null } }] };
  assert.deepEqual(groupsOn(fc, "COL"), ["CNEB"]);                 // its Peru piece is drawn as Colombia's too
  assert.deepEqual(groupsOn(fc, "UKR"), []);                       // a state's ground is no group
  const card = groupCard("CNEB", fc, { PER: { name: "Peru" } });
  assert.match(card, /<h4>CNEB<\/h4>/);
  assert.match(card, /COL<\/span><b>HELD/);
  assert.match(card, /Peru<\/span><b>HELD/);
  assert.equal(groupCard("NONE", fc), "");
  fc.features.push({ properties: { name: "Clan del Golfo / CNEB", kind: "contested", claimants: ["ECU"] } });
  assert.match(groupCard("CNEB", fc), /ECU<\/span><b>CONTESTED/);     // ground it fights another for
  assert.doesNotMatch(groupCard("ELN", fc), /ECU/);
  const mz = "Islamic State – Mozambique Province";
  const is = { features: [z("IS", ["MOZ"], "presence", { org: mz, full: mz }),
    z("Islamic State Mozambique", ["MOZ"], "held", { org: mz, label: "Islamic State Mozambique", full: mz }),
    z("Islamic State in Somalia", ["SOM"], "held", { org: "Islamic State – Somalia Province" })] };
  assert.match(groupCard(mz, is), new RegExp(`<h4>${mz}</h4>`));          // UCDP's IS and Atlynx's branch: one province
  assert.doesNotMatch(groupCard(mz, is), /SOM/);                            // another province is another group
});

test("CONTROL's card names the bases a country serves in as a partner, and who runs them", async () => {
  const { cardHtml } = await import("../../web/app/render/map.js");
  const p = { nodes: { MDA: { name: "Moldova", bs: 1 }, ITA: { name: "Italy" }, KOS: { name: "Kosovo" } } };
  const card = cardHtml("MDA", p.nodes.MDA, "CONTROL", p, [{ name: "Camp Villaggio Italia", op: "ITA", host: "KOS", partners: ["AUT", "MDA"] }]);
  assert.match(card, /Camp Villaggio Italia<\/span><b>KOS · ITA/);
  assert.match(cardHtml("MDA", p.nodes.MDA, "CONTROL", p), /SHARED, AS A PARTNER<\/span><b>1 SITE/);   // before the bases load
});

test("legend: a row with a probe shows only while something it names is drawn (Lesotho: no fronts, no groups, no flags)", () => {
  const rows = [["LESOTHO", "#f00"], ["FRONT · AT WAR", "#ff3d3d", "front"], ["FLAG: WHOSE BASE", "#0b0d10", "flag"],
    ["WIND · SOLAR", "#80cbc4", ["fuel:Wind", "fuel:Solar"]], ["CAMP: WESTERN", "#2f6fb3", "c:#2f6fb3"]];
  assert.deepEqual(legendRows(rows, new Set()).map((r) => r[0]), ["LESOTHO"]);
  assert.deepEqual(legendRows(rows, new Set(["front", "fuel:Solar", "c:#2f6fb3"])).map((r) => r[0]),
    ["LESOTHO", "FRONT · AT WAR", "WIND · SOLAR", "CAMP: WESTERN"]);
});

test("legend: what each drawn feature stands for", () => {
  assert.deepEqual(featureKeys("areas-fill", { kind: "held", fc: 2 }), ["group"]);                    // an armed group's ground
  assert.deepEqual(featureKeys("areas-fill", { kind: "presence", fc: 2 }), []);                       // ACTIVE: the dots say it
  assert.deepEqual(featureKeys("areas-fill", { kind: "held", hmc: 1, state: "RUS" }, "RUS"), ["beyond"]);
  assert.deepEqual(featureKeys("areas-fill", { kind: "held", hmc: 1, state: "RUS" }, "UKR"), []);
  assert.deepEqual(featureKeys("areas-fill", { kind: "buffer" }), ["buffer"]);
  assert.deepEqual(featureKeys("eez", { k: "d" }), ["unsettled"]);
  assert.deepEqual(featureKeys("eez", { k: "s" }), ["eez"]);
  assert.deepEqual(featureKeys("chokes", { chg: null }), ["fewer"]);                                  // drawn red, as the layer does
  assert.deepEqual(featureKeys("chokes", { chg: 0 }), ["more"]);
  assert.deepEqual(featureKeys("pipes-plan", { f: "x" }), ["pipe:n", "planned"]);
  assert.deepEqual(featureKeys("land", { iso: "LSO" }, "LSO", (i) => (i === "LSO" ? "#abc" : null)), ["c:#abc"]);
  assert.deepEqual(featureKeys("osm-water", {}), []);
});

test("a zone's tip names it: its holder, else its own name; the kind in words and from whom (the owner: 'HELD from what')", () => {
  const nodes = { MLI: { name: "Mali" }, SOM: { name: "Somalia" }, COL: { name: "Colombia" } };
  assert.deepEqual(zoneTip({ holder: "Azawad", kind: "held", claimants: ["MLI"] }, nodes), ["Azawad", null, "HELD FROM MALI"]);   // an array (MapLibre)
  assert.deepEqual(zoneTip({ name: "Somaliland", kind: "self", claimants: '["SOM"]' }, nodes),
    ["Somaliland", null, "SELF-RULED · CLAIMED BY SOMALIA"]);           // a JSON string too
  assert.deepEqual(zoneTip({ holder: "ELN", kind: "presence", claimants: ["COL"] }, nodes), ["ELN", null, "ACTIVE IN COLOMBIA"]);
  assert.deepEqual(zoneTip({ holder: "Hezbollah", full: "Party of God", kind: "held" }), ["Hezbollah", "Party of God", "HELD"]);
  assert.deepEqual(zoneTip({ kind: "contested", claimants: ["XXX"] }), ["CONTESTED", null, "CONTESTED IN XXX"]);   // no name: its code
});

test("EXPOSURE's card names what makes up the share held, a fund with how much of it is there", async () => {
  const { cardHtml } = await import("../../web/app/render/map.js");
  const card = cardHtml("ITA", { name: "Italy", held: 6.5, hp: [["Alpha Bank", 6.0, null], ["World Index ETF", 0.5, 1.0]] }, "EXPOSURE", { nodes: {} });
  assert.match(card, /HELD<\/span><b>6\.5 % OF YOUR BOOK/);
  assert.match(card, /Alpha Bank<\/span><b>6\.0 %<\/b>/);
  assert.match(card, /World Index ETF<\/span><b>0\.5 %<\/b>/);
  assert.match(card, /class="kv note"><span>↳ ETF · 1\.0 % OF IT IS IN ITALY/);           // its own line, under the fund
  assert.doesNotMatch(cardHtml("ITA", { name: "Italy", univ: 3 }, "CONTROL", { nodes: {} }), /UNIV|BROKER/);
});

const REACH = { inf: { ARE: [["influence", ["KEN", "TCD", "Libyan National Army"]], ["minor influence", ["MAR"]]],
  SAU: [["influence", ["SDN", "EGY"]]], IRN: [["proxy", ["Houthis", "Hezbollah"]]] },
ties: [["SDN", "ERI", "allied"], ["Rapid Support Forces (Sudan)", "ETH", "reported"]] };

test("reach: what a state or group reaches, who reaches it, and its ties both ways", async () => {
  const { reachOf } = await import("../../web/app/render/map.js");
  assert.deepEqual(reachOf(REACH, "ARE").out, [["influence", ["KEN", "TCD", "Libyan National Army"]], ["minor influence", ["MAR"]]]);
  assert.deepEqual(reachOf(REACH, "SDN"), { out: [], on: [["influence", "SAU"]], ties: [["allied", "ERI"]] });
  assert.deepEqual(reachOf(REACH, "ETH").ties, [["reported", "Rapid Support Forces (Sudan)"]]);
  assert.deepEqual(reachOf(REACH, "Houthis").on, [["proxy", "IRN"]]);
  assert.deepEqual(reachOf(undefined, "ARE"), { out: [], on: [], ties: [] });
});

test("CONTROL around a state: what it reaches in shades of its colour, kind by kind, countries and groups alike", () => {
  const n = { ARE: { blocs: [] }, KEN: { blocs: [] }, TCD: { blocs: [] }, MAR: { blocs: [] }, SDN: { blocs: [] }, ERI: { blocs: [] } };
  const f = focus("ARE", n, [], { ARE: 2 }, REACH);
  assert.equal(f.fill.KEN, f.fill.TCD);
  assert.equal(f.zones["Libyan National Army"], f.fill.KEN);           // a group it reaches: the same shade as a country
  assert.notEqual(f.fill.MAR, f.fill.KEN);                             // minor influence: another shade
  assert.ok(![f.accent, f.held].includes(f.fill.KEN) && ![f.accent, f.held].includes(f.fill.MAR));
  assert.deepEqual(f.reach.map(([k, , c]) => [k, c]), [["INFLUENCE", 3], ["MINOR INFLUENCE", 1]]);
  const s = focus("SDN", n, [], {}, REACH);
  assert.ok(s.fill.ERI && s.reach[0][0] === "ALLIED");                 // a tie tints the other side
  assert.equal(focus("KEN", n, [], {}, REACH).fill.ARE, undefined);    // who reaches it: on the card, not painted
  assert.deepEqual(focus("ARE", n, [], {}).zones, {});
});

test("CONTROL's card says what a state reaches and what reaches it", async () => {
  const { cardHtml } = await import("../../web/app/render/map.js");
  const p = { reach: REACH, nodes: { ARE: { name: "United Arab Emirates" }, KEN: { name: "Kenya" }, TCD: { name: "Chad" },
    MAR: { name: "Morocco" }, SDN: { name: "Sudan" }, SAU: { name: "Saudi Arabia" }, ERI: { name: "Eritrea" } } };
  const are = cardHtml("ARE", p.nodes.ARE, "CONTROL", p).replace(/<a [^>]*>|<\/a>/g, "");   // names as text (links: data-go)
  assert.match(are, /ITS REACH/);
  assert.match(are, /INFLUENCE<\/span><b>Kenya · Chad · Libyan National Army/);
  assert.match(are, /MINOR INFLUENCE<\/span><b>Morocco/);
  const sdn = cardHtml("SDN", p.nodes.SDN, "CONTROL", p).replace(/<a [^>]*>|<\/a>/g, "");
  assert.match(sdn, /ALLIED<\/span><b>Eritrea/);
  assert.match(sdn, /INFLUENCE OF<\/span><b>Saudi Arabia/);
  assert.doesNotMatch(cardHtml("KEN", { name: "Kenya" }, "CONTROL", { nodes: p.nodes }), /REACH/);
});

test("a group's card says whose proxy it is and whom it is tied to", () => {
  const fc = { features: [{ properties: { holder: "Houthis", claimants: ["YEM"], kind: "held", fc: 1 } },
    { properties: { holder: "Rapid Support Forces (Sudan)", claimants: ["SDN"], kind: "held", fc: 2 } }] };
  const nd = { IRN: { name: "Iran" }, ETH: { name: "Ethiopia" } };
  assert.match((groupCard("Houthis", fc, nd, REACH)).replace(/<a [^>]*>|<\/a>/g, ""), /PROXY OF<\/span><b>Iran/);
  assert.match(groupCard("Rapid Support Forces (Sudan)", fc, nd, REACH).replace(/<a [^>]*>|<\/a>/g, ""), /REPORTED TIE<\/span><b>Ethiopia/);
});

test("legend: a reached group's zone is probed by its shade", () => {
  const zoneOf = (k) => ({ Houthis: "#abcdef" })[k] ?? null;
  assert.ok(featureKeys("areas-fill", { holder: "Houthis", fc: 1, kind: "held" }, "IRN", () => null, zoneOf).includes("c:#abcdef"));
  assert.ok(!featureKeys("areas-fill", { holder: "ELN", fc: 1, kind: "held" }, "IRN", () => null, zoneOf).some((k) => k.startsWith("c:")));
});

test("militia sites: a point each, its groups by short name, the kind and how precisely it is placed", async () => {
  const { sitePoints } = await import("../../web/app/render/map.js");
  const fc = sitePoints({ rows: [[44.6, 34.0, "depot", "base", ["badr", "kh"], "Camp A", "2026-07-29"], [45.9, 33.5, "crossing", "area", ["zz"], "B", "2026-05-01"]],
    groups: { badr: ["Badr", "Badr Organization", 1], kh: ["KH", "Kataib Hezbollah", 1] } });
  assert.deepEqual(fc.features[0].geometry.coordinates, [44.6, 34.0]);
  assert.deepEqual(fc.features[0].properties, { name: "Camp A", kind: "depot", area: false, g: "Badr · KH", last: "2026-07-29" });
  assert.equal(fc.features[1].properties.area, true);
  assert.equal(fc.features[1].properties.g, "zz");                    // a group the list does not name: its id
});

test("every layer's expressions are ones MapLibre takes: zoom only atop an interpolate or step, a case's conditions boolean", async () => {
  // a zoom nested in a case, or a bare ["get", …] as a condition, and MapLibre drops the style: the map never loads
  const { style } = await import("../../web/app/render/map.js");
  const fc = { type: "FeatureCollection", features: [] };
  const BOOL = new Set(["==", "!=", "<", ">", "<=", ">=", "all", "any", "!", "in", "has", "boolean", "to-boolean", "within"]);
  const bad = [];
  const walk = (e, top, where) => {
    if (!Array.isArray(e) || typeof e[0] !== "string") return Array.isArray(e) && e.forEach((x) => walk(x, false, where));
    if (e[0] === "zoom" && !top && !where.endsWith(".filter")) bad.push(`${where}: zoom nested`);   // a filter's step: taken (labels)
    if (e[0] === "case") for (let i = 1; i < e.length - 1; i += 2) if (!Array.isArray(e[i]) || !BOOL.has(e[i][0])) bad.push(`${where}: case condition ${JSON.stringify(e[i])}`);
    const zoomIn = (e[0] === "interpolate" || e[0] === "step") && top;
    e.slice(1).forEach((x, i) => walk(x, zoomIn && i === (e[0] === "interpolate" ? 1 : 0), where));
  };
  for (const l of style(fc, { labels: fc, chokes: fc, edges: fc }, null).layers) {
    for (const [k, v] of Object.entries({ ...l.paint, ...l.layout, filter: l.filter })) walk(v, true, `${l.id}.${k}`);
  }
  assert.deepEqual(bad, []);
});

test("a state's backed breakaways join its reach: IT BACKS on its side, BACKED BY on theirs (N. Cyprus, Abkhazia)", async () => {
  const { withBacks, reachOf, cardHtml } = await import("../../web/app/render/map.js");
  const nodes = { TUR: { blocs: [], name: "Turkey" }, CYN: { blocs: [], bk: "TUR", name: "N. Cyprus" }, RUS: { blocs: [] }, GEO: { blocs: [] } };
  const fc = { features: [{ properties: { name: "Abkhazia", kind: "self", backer: "RUS", claimants: ["GEO"], fc: 3 } }] };
  const r = withBacks(REACH, nodes, fc);
  assert.deepEqual(reachOf(r, "TUR").out, [["backs", ["CYN"]]]);
  assert.deepEqual(reachOf(r, "CYN").on, [["backs", "TUR"]]);
  assert.deepEqual(reachOf(r, "RUS").out, [["backs", ["Abkhazia"]]]);
  assert.deepEqual(reachOf(r, "ARE"), reachOf(REACH, "ARE"));            // the rest as it was
  const f = focus("TUR", nodes, [], {}, r);
  assert.ok(f.fill.CYN && f.reach[0][0] === "IT BACKS" && f.label.CYN === "IT BACKS");
  assert.ok(focus("RUS", nodes, [], {}, r).zones.Abkhazia);
  assert.match(cardHtml("CYN", nodes.CYN, "CONTROL", { reach: r, nodes }), /BACKED BY<\/span><b><a class="go" data-go="TUR"[^>]*>Turkey<\/a>/);
  assert.match(cardHtml("TUR", nodes.TUR, "CONTROL", { reach: r, nodes }), /IT BACKS<\/span><b><a class="go" data-go="CYN"[^>]*>N\. Cyprus<\/a>/);
  assert.deepEqual(reachOf(withBacks(undefined, nodes, null), "TUR").out, [["backs", ["CYN"]]]);
});

test("another group on ground the pick tints keeps its own colour (Houthis on Yemen beside Saudi Arabia)", async () => {
  const { besideGroups } = await import("../../web/app/render/map.js");
  const fc = { features: [{ properties: { holder: "Houthis", claimants: ["YEM"], state: "YEM", kind: "held", fc: 1 } },
    { properties: { holder: "AQAP", claimants: ["YEM"], state: "YEM", kind: "held", fc: 2 } },
    { properties: { holder: "ELN", claimants: ["COL"], state: "COL", kind: "held", fc: 3 } }] };
  const reach = { inf: { SAU: [["influence", ["YEM"]]], IRN: [["proxy", ["Houthis"]]] } };
  const n = { SAU: { blocs: [] }, YEM: { blocs: [] }, IRN: { blocs: [] }, COL: { blocs: [] } };
  const f = focus("SAU", n, [], {}, reach), b = besideGroups(f, "SAU", fc);
  assert.deepEqual(Object.keys(b).sort(), ["AQAP", "Houthis"]);                      // ELN: Colombia is not tinted
  assert.match(b.Houthis, /^#[0-9a-f]{6}$/);
  assert.notEqual(b.Houthis, f.fill.YEM);                                           // muted, opaque: never the tint
  assert.notEqual(b.Houthis, b.AQAP);                                               // each its own faint hue
  assert.equal(besideGroups(f, "SAU", fc, {}, true).Houthis, "#111316");            // DRK: the dark land
  assert.deepEqual(besideGroups(focus("IRN", n, [], {}, reach), "IRN", fc), {});     // Iran's own shade covers them
});

test("a picked group in its backer's palette, the pick strongest: the group in the backer's accent, the backer lighter, its ties lighter still", async () => {
  const { groupFocus } = await import("../../web/app/render/map.js");
  const n = { IRN: { blocs: [] }, ETH: { blocs: [] }, SAU: { blocs: [] }, ARE: { blocs: [] }, KEN: { blocs: [] } };
  const mc = { IRN: 4, ARE: 2 }, iran = focus("IRN", n, [], mc, REACH);
  const h = groupFocus("Houthis", n, REACH, mc);
  assert.equal(h.zones.Houthis, iran.accent);                                    // the pick in the strong colour (Iran's purple)
  assert.equal(h.colour, iran.accent);
  assert.ok(h.fill.IRN && h.fill.IRN !== iran.accent);                           // the backer a lighter shade of it
  assert.ok(!h.fill.SAU && !h.zones.Hezbollah);                                  // Iran's other proxies: not this group's
  assert.deepEqual(h.reach.map(([w, c, k]) => [w, c, k]), [["BACKER (PROXY)", h.fill.IRN, 1]]);
  assert.equal(h.label.IRN, "BACKER (PROXY)");
  const R = { ...REACH, inf: { ...REACH.inf, ARE: [["influence", ["KEN", "Rapid Support Forces (Sudan)"]]] } };
  const uae = focus("ARE", n, [], mc, R), rsf = groupFocus("Rapid Support Forces (Sudan)", n, R, mc);
  assert.equal(rsf.colour, uae.accent);
  assert.ok(rsf.fill.ARE && rsf.fill.ARE !== uae.accent);
  assert.equal(rsf.label.ETH, "REPORTED TIE");
  assert.ok(![uae.accent, rsf.fill.ARE].includes(rsf.fill.ETH) && !rsf.fill.KEN);  // a tie: lighter than the backer
  const eln = groupFocus("ELN", n, R, mc, "#6f8f3a");                            // no backer, no tie: its own colour
  assert.deepEqual(eln, { fill: {}, zones: { ELN: "#6f8f3a" }, reach: [], label: {}, colour: "#6f8f3a" });
});

test("hover over a country: its name and the legend's word for its colour", () => {
  const n = { SDN: { blocs: [], name: "Sudan" }, ERI: { blocs: [] }, EGY: { blocs: [] } };
  const f = focus("SDN", n, [], {}, REACH);
  assert.equal(f.label.ERI, "ALLIED");
  assert.equal(focus("SAU", { ...n, SAU: { blocs: [] } }, [], {}, REACH).label.EGY, "INFLUENCE");
  const t = focus("FRA", { FRA: { blocs: ["NATO"] }, DEU: { blocs: ["NATO"] }, GRL: { blocs: [], sov: "DNK" }, DNK: { blocs: ["NATO"] } },
    [["NATO", "NATO"]], {});
  assert.equal(t.label.DEU, "NATO");
  assert.equal(t.label.GRL, "NATO");                                    // Greenland as Denmark
  assert.equal(f.label.SDN, undefined);                                 // the pick itself: its name says it
});

test("a zone that is a reach-tinted country's own ground takes its colour and its word (the N. Cyprus zone over CYN)", async () => {
  const { withBacks } = await import("../../web/app/render/map.js");
  const nodes = { TUR: { blocs: [], name: "Turkey" }, CYN: { blocs: [], bk: "TUR", name: "N. Cyprus" } };
  const fc = { features: [{ properties: { name: "N. Cyprus", org: "N. Cyprus", kind: "self", backer: "TUR", claimants: ["CYP"], fc: 1 } }] };
  const f = focus("TUR", nodes, [], {}, withBacks(null, nodes, fc));
  assert.equal(f.zones["N. Cyprus"], f.fill.CYN);
  assert.equal(f.label["N. Cyprus"], "IT BACKS");
  assert.deepEqual(f.reach.map(([w, , k]) => [w, k]), [["IT BACKS", 1]]);       // counted once
});

test("a name in the card's reach rows is a link to look at it: a country by its iso, a group by its zones' key", async () => {
  const { cardHtml, groupCard, goBox } = await import("../../web/app/render/map.js");
  const reach = { inf: { ISR: [["partners", ["SOL", "Suwayda Druze Insurgency"]]] } };
  const nodes = { ISR: { blocs: [], name: "Israel" }, SOL: { blocs: [], name: "Somaliland" } };
  const html = cardHtml("ISR", nodes.ISR, "CONTROL", { reach, nodes });
  assert.match(html, /PARTNERS<\/span><b><a class="go" data-go="SOL"[^>]*>Somaliland<\/a> · <a class="go" data-go="Suwayda Druze Insurgency"[^>]*>Suwayda Druze Insurgency<\/a><\/b>/);
  assert.match(html, /title="PARTNERS · Somaliland · Suwayda Druze Insurgency"/);
  const fc = { features: [{ properties: { org: "Suwayda Druze Insurgency", fc: 2 }, geometry: { type: "Polygon", coordinates: [[[36, 32], [37, 32], [37, 33], [36, 32]]] } },
    { properties: { org: "Suwayda Druze Insurgency", fc: 2 }, geometry: { type: "Polygon", coordinates: [[[36.5, 32.5], [38, 32.5], [38, 32.8], [36.5, 32.5]]] } },
    { properties: { name: "Golan Heights", fc: null }, geometry: { type: "Polygon", coordinates: [[[35, 33], [36, 33], [36, 34], [35, 33]]] } }] };
  assert.deepEqual(goBox("Suwayda Druze Insurgency", { SOL: [43, 8, 49, 11] }, fc), [36, 32, 38, 33]);
  assert.deepEqual(goBox("SOL", { SOL: [43, 8, 49, 11] }, fc), [43, 8, 49, 11]);
  assert.equal(goBox("Golan Heights", {}, fc), null);                                // no group's zone, no country
  assert.match(groupCard("Houthis", { features: [{ properties: { org: "Houthis", fc: 1, state: "YEM", kind: "held" } }] }, { IRN: { name: "Iran" } }, { inf: { IRN: [["proxy", ["Houthis"]]] } }),
    /PROXY OF<\/span><b><a class="go" data-go="IRN"[^>]*>Iran<\/a>/);
});

test("a hovered feature's list property reads the same as an array, a JSON string or nothing (base partners, claimants)", async () => {
  const { asList } = await import("../../web/app/render/map.js");
  assert.deepEqual(asList(["UN", "FRA"]), ["UN", "FRA"]);
  assert.deepEqual(asList('["UN","FRA"]'), ["UN", "FRA"]);
  assert.deepEqual(asList(undefined), []);
  assert.deepEqual(asList("TUR"), []);
});
