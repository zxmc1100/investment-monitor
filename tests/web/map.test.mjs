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

test("a zone's tip names it: its holder, else its own name; the kind in words", () => {
  assert.deepEqual(zoneTip({ name: "Somaliland", kind: "self", claimants: '["SOM"]' }),
    ["Somaliland", null, "SELF-RULED · IN / CLAIMED BY SOM"]);         // it said SELF-RULED / SELF
  assert.deepEqual(zoneTip({ holder: "Hezbollah", full: "Party of God", kind: "held" }), ["Hezbollah", "Party of God", "HELD"]);
  assert.deepEqual(zoneTip({ kind: "contested" }), ["CONTESTED", null, "CONTESTED"]);
});

test("EXPOSURE's card names what makes up the share held, a fund with how much of it is there", async () => {
  const { cardHtml } = await import("../../web/app/render/map.js");
  const card = cardHtml("ITA", { name: "Italy", held: 6.5, hp: [["Alpha Bank", 6.0, null], ["World Index ETF", 0.5, 1.0]] }, "EXPOSURE", { nodes: {} });
  assert.match(card, /HELD<\/span><b>6\.5 % OF YOUR BOOK/);
  assert.match(card, /Alpha Bank<\/span><b>6\.0 %<\/b>/);
  assert.match(card, /World Index ETF<\/span><b>0\.5 % · ETF, 1\.0 % OF IT IN ITALY/);
});
