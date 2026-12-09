# web/app/geo/ — the map's data

These files are data, not code: the repository's MIT licence does not cover them.

| file | what | from |
|------|------|------|
| `world.json`, `land.json`, `borders.json` | country outlines, land fill, shared land borders | see below |
| `claims.json` | claim lines at sea (the nine-dash line) | Natural Earth 1:10m maritime indicator (public domain) |

`world.json`, `land.json` and `borders.json` are built by `python -m monitor geo map` from:

- **OpenStreetMap** — country outlines through the Overture Maps Foundation's divisions theme, and a few units
  (Cyprus north / buffer zone / UK bases, Hong Kong, Macau, Gibraltar, Kosovo, Guantánamo) through Overpass.
  Data © OpenStreetMap contributors, available under the
  [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/) — https://www.openstreetmap.org/copyright.
- **geoBoundaries CGAZ** (William & Mary geoLab; Runfola et al., PLOS ONE 2020) — the ground no OpenStreetMap country
  row covers (Greenland, Svalbard, the French overseas regions, …). CC BY 4.0; per-boundary terms at
  https://www.geoboundaries.org.
- **Natural Earth** 1:10m admin-0 countries (public domain) — the de facto calls (who holds Crimea, the Kurils, …)
  and the islands.

Because they contain OpenStreetMap data, these three files are a derivative database of OpenStreetMap and are made
available under the ODbL 1.0: you may use, share and adapt them under its terms (attribute, share alike, keep open).
