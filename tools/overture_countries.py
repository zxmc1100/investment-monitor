"""OpenStreetMap's countries from Overture Maps' latest release → local/geo/osm_countries.sqlite, which
`python -m monitor geo map` draws the map's borders from (without it, geoBoundaries' CGAZ). A step for whoever rebuilds
the map, run from the repository: `python -m tools.overture_countries`. It needs pyarrow, which the terminal itself does
not (`pip install pyarrow`). Overture's bucket is public and keyless; ~10 min for the ~90 MB of rows it reads.
Data © OpenStreetMap contributors, ODbL."""
import shapely

from monitor.geo import cli, sources, world

OVERTURE = "overturemaps-us-west-2/release"


def shapes_of(rows) -> dict:
    """Overture rows ({country: ISO alpha-2, geometry: WKB}) → code → one shape (a country's rows made valid, joined)."""
    parts: dict = {}
    for r in rows:
        parts.setdefault(r["country"], []).append(world._poly(shapely.make_valid(shapely.from_wkb(r["geometry"]))))
    return {k: world._poly(world.union_all(v)) for k, v in parts.items()}


def main() -> None:
    import pyarrow.compute as pc
    import pyarrow.dataset as ds
    import pyarrow.fs as pfs
    s3 = pfs.S3FileSystem(anonymous=True, region="us-west-2")
    release = max(i.path for i in s3.get_file_info(pfs.FileSelector(OVERTURE)))
    table = ds.dataset(f"{release}/theme=divisions/type=division_area", filesystem=s3, format="parquet").to_table(
        columns=["country", "geometry"], filter=(pc.field("subtype") == "country") & (pc.field("class") == "land"))
    shapes = shapes_of(table.to_pylist())
    world.save_precise(sources.GEO_DIR / cli.OSM_COUNTRIES_FILE, shapes)
    print(f"{len(shapes)} countries from {release} → {sources.GEO_DIR / cli.OSM_COUNTRIES_FILE}")


if __name__ == "__main__":
    main()
