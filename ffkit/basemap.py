"""
Background map layers (US Census Bureau) for the fire maps: state and county
lines, towns, highways and major roads, lakes and named streams.

Fetch once per area (needs internet), then plotting works offline:

    python -m ffkit.basemap --landfire data/landfire_<tag>/landfire_aoi.tif --tag <tag>
    python -m ffkit.basemap --bbox W S E N --tag <tag>

Writes data/basemap/<tag>/{states,counties,places,roads,water_areas,water_lines}.geojson
(lon/lat, cropped to the area plus a margin; the raw Census zips stay in
data/basemap/<tag>/raw/). Point a config at it with
    plot: {background: basemap, basemap_dir: data/basemap/<tag>}

Sources (public domain), year YEAR below:
  cartographic boundaries  www2.census.gov/geo/tiger/GENZ<YEAR>/shp/
      cb_<YEAR>_us_state_500k, cb_<YEAR>_us_county_500k, cb_<YEAR>_<ST>_place_500k
  TIGER/Line               www2.census.gov/geo/tiger/TIGER<YEAR>/
      PRISECROADS/tl_<YEAR>_<ST>_prisecroads     (interstates, US/state highways)
      AREAWATER/tl_<YEAR>_<COUNTY>_areawater     (lakes, wide rivers)
      LINEARWATER/tl_<YEAR>_<COUNTY>_linearwater (streams; only NAMED ones kept)

Drawing (`draw`) converts lon/lat to the domain's LOCAL km frame with the
raster's true map projection, the same frame the fire perimeters use.
"""
import argparse
import json
import time
import urllib.request
from pathlib import Path

import numpy as np
import pyproj
import shapely
from shapely.geometry import box, mapping, shape

from . import ROOT

YEAR = 2023
BASE = "https://www2.census.gov/geo/tiger"
LAYERS = ("states", "counties", "places", "roads", "water_areas", "water_lines")


SKIPPED = []          # files the server refused (reported at the end of fetch)


def _download(url, dest, tries=2):
    """Download url to dest (kept for reuse). The Census server sometimes
    answers too-fast requests with an HTML "Request Rejected" page (HTTP 200),
    so the content is checked to be a zip; otherwise wait and retry."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.read_bytes()[:2] == b"PK":
        return dest
    for attempt in range(1, tries + 1):
        print(f"  downloading {url}")
        with urllib.request.urlopen(url, timeout=300) as r:
            data = r.read()
        if data[:2] == b"PK":
            dest.write_bytes(data)
            time.sleep(1.0)                  # be gentle with the server
            return dest
        wait = 10 * attempt
        print(f"    not a zip (server said: {data[:80]!r}...); retrying in {wait} s")
        time.sleep(wait)
    print(f"    SKIPPED: the server refused {url}")
    SKIPPED.append(url)
    return None


def _read_zip(path):
    if path is None:                 # download was refused: no features
        return []
    return _read_zip_file(path)


def _read_zip_file(path):
    """Features of the one shapefile in a Census zip: list of (geometry in
    lon/lat, properties dict). Census files are NAD83 lon/lat, which is
    within ~1 m of WGS84 here."""
    import pyogrio
    meta, _, wkb, fields = pyogrio.raw.read(f"/vsizip/{path}")
    geoms = shapely.from_wkb(wkb)
    out = []
    for k, g in enumerate(geoms):
        if g is None:
            continue
        out.append((g, {name: (None if col[k] is None else col[k].item() if hasattr(col[k], "item")
                               else col[k]) for name, col in zip(meta["fields"], fields)}))
    return out


def _write(path, feats, keep):
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {k: p.get(k) for k in keep}, "geometry": mapping(g)}
        for g, p in feats if not g.is_empty]}
    path.write_text(json.dumps(fc))
    print(f"  wrote {path} ({len(fc['features'])} features)")


def fetch(bbox_wsen, tag, margin_deg=0.25):
    """Download the Census layers covering bbox_wsen (+ margin) and write the
    cropped GeoJSON files to data/basemap/<tag>/. Returns that folder."""
    W, S, E, N = bbox_wsen
    clip = box(W - margin_deg, S - margin_deg, E + margin_deg, N + margin_deg)
    out = ROOT / "data" / "basemap" / tag
    raw = out / "raw"
    gz = f"{BASE}/GENZ{YEAR}/shp"
    tl = f"{BASE}/TIGER{YEAR}"

    # States: kept WHOLE (simplified) for the locator map; region states = those touching the area.
    states = _read_zip(_download(f"{gz}/cb_{YEAR}_us_state_500k.zip", raw / "states.zip"))
    states = [(g, p) for g, p in states if p["STUSPS"] not in ("AK", "HI", "PR", "GU", "VI", "MP", "AS")]
    region = [p["STATEFP"] for g, p in states if g.intersects(clip)]
    _write(out / "states.geojson", [(shapely.simplify(g, 0.01), p) for g, p in states],
           ("STATEFP", "STUSPS", "NAME"))

    counties = _read_zip(_download(f"{gz}/cb_{YEAR}_us_county_500k.zip", raw / "counties.zip"))
    counties = [(g, p) for g, p in counties if g.intersects(clip)]
    _write(out / "counties.geojson", [(g.intersection(clip), p) for g, p in counties],
           ("STATEFP", "COUNTYFP", "NAME"))

    places, roads, wa, wl = [], [], [], []
    for st in region:
        for g, p in _read_zip(_download(f"{gz}/cb_{YEAR}_{st}_place_500k.zip", raw / f"place_{st}.zip")):
            if g.intersects(clip) and p.get("LSAD") != "57":       # 57 = CDP (not a town)
                places.append((g.intersection(clip), p))
        for g, p in _read_zip(_download(f"{tl}/PRISECROADS/tl_{YEAR}_{st}_prisecroads.zip",
                                        raw / f"roads_{st}.zip")):
            if g.intersects(clip):
                roads.append((g.intersection(clip), p))
    for g, p in counties:
        fips = p["STATEFP"] + p["COUNTYFP"]
        for gg, pp in _read_zip(_download(f"{tl}/AREAWATER/tl_{YEAR}_{fips}_areawater.zip",
                                          raw / f"areawater_{fips}.zip")):
            if gg.intersects(clip) and gg.area > 2e-6:             # drop stock ponds (< ~2 ha)
                wa.append((gg.intersection(clip), pp))
        for gg, pp in _read_zip(_download(f"{tl}/LINEARWATER/tl_{YEAR}_{fips}_linearwater.zip",
                                          raw / f"linearwater_{fips}.zip")):
            if gg.intersects(clip) and pp.get("FULLNAME"):
                wl.append((gg.intersection(clip), pp))
    _write(out / "places.geojson", places, ("NAME", "LSAD", "STATEFP"))
    _write(out / "roads.geojson", roads, ("FULLNAME", "RTTYP", "MTFCC"))
    _write(out / "water_areas.geojson", wa, ("FULLNAME", "MTFCC"))
    _write(out / "water_lines.geojson", wl, ("FULLNAME", "MTFCC"))
    if SKIPPED:
        print(f"WARNING: {len(SKIPPED)} file(s) refused by the Census server and left out "
              "(the map simply lacks those features):\n  " + "\n  ".join(SKIPPED))
    return out


def load(basemap_dir):
    """{layer: [(shapely geometry in lon/lat, properties)]} for the layers present."""
    d = Path(basemap_dir)
    layers = {}
    for name in LAYERS:
        p = d / f"{name}.geojson"
        if p.exists():
            fc = json.loads(p.read_text())
            layers[name] = [(shape(f["geometry"]), f["properties"]) for f in fc["features"]]
    if not layers:
        raise FileNotFoundError(f"no basemap layers in {d}; run python -m ffkit.basemap first")
    return layers


def _lines_km(geom, to_local):
    """Every line (or polygon boundary) of geom as (n, 2) arrays in local km."""
    if geom.geom_type in ("Polygon", "MultiPolygon"):
        geom = geom.boundary
    parts = getattr(geom, "geoms", [geom])
    out = []
    for g in parts:
        if g.geom_type in ("LineString", "LinearRing") and len(g.coords) > 1:
            xy = np.asarray(g.coords)[:, :2]
            out.append(np.column_stack(to_local(xy[:, 0], xy[:, 1])))
    return out


def local_converter(domain):
    """lon/lat arrays -> local km (true projection, as geo.lonlat_to_local)."""
    t = pyproj.Transformer.from_crs("EPSG:4326", domain["crs_wkt"], always_xy=True)

    def f(lon, lat):
        x, y = t.transform(lon, lat)
        return (np.asarray(x) - domain["left"]) / 1000, (np.asarray(y) - domain["bottom"]) / 1000
    return f


def draw(ax, layers, domain, xlim, ylim, labels=True):
    """Draw the background in the local km frame, below the fire (zorder < 2)."""
    from matplotlib.collections import LineCollection, PolyCollection
    to_local = local_converter(domain)
    ax.set_facecolor("#f7f6f2")

    def lines(name, **kw):
        segs = [xy for g, _ in layers.get(name, []) for xy in _lines_km(g, to_local)]
        if segs:
            ax.add_collection(LineCollection(segs, **kw))

    # lakes (filled), named streams
    polys = []
    for g, _ in layers.get("water_areas", []):
        for p in getattr(g, "geoms", [g]):
            if p.geom_type == "Polygon":
                xy = np.asarray(p.exterior.coords)[:, :2]
                polys.append(np.column_stack(to_local(xy[:, 0], xy[:, 1])))
    if polys:
        ax.add_collection(PolyCollection(polys, facecolors="#a9c8e8", edgecolors="none", zorder=0.2))
    lines("water_lines", colors="#7fa9d4", linewidths=0.6, zorder=0.3)
    # towns (light fill) and roads
    tp = []
    for g, _ in layers.get("places", []):
        for p in getattr(g, "geoms", [g]):
            if p.geom_type == "Polygon":
                xy = np.asarray(p.exterior.coords)[:, :2]
                tp.append(np.column_stack(to_local(xy[:, 0], xy[:, 1])))
    if tp:
        ax.add_collection(PolyCollection(tp, facecolors="#dedad2", edgecolors="#b5afa3",
                                         linewidths=0.4, zorder=0.4))
    major = [(g, p) for g, p in layers.get("roads", []) if p.get("RTTYP") in ("I", "U")]
    minor = [(g, p) for g, p in layers.get("roads", []) if p.get("RTTYP") not in ("I", "U")]
    for subset, kw in ((minor, dict(colors="#c9a77a", linewidths=0.5, zorder=0.5)),
                       (major, dict(colors="#b07c3c", linewidths=1.0, zorder=0.6))):
        segs = [xy for g, _ in subset for xy in _lines_km(g, to_local)]
        if segs:
            ax.add_collection(LineCollection(segs, **kw))
    # county and state lines on top of the background
    lines("counties", colors="#8a8578", linewidths=0.6, linestyles=(0, (4, 2)), zorder=0.8)
    lines("states", colors="#4a463e", linewidths=1.4, zorder=0.9)

    if labels:
        x0, x1 = xlim
        y0, y1 = ylim
        for g, p in layers.get("places", []):
            c = g.representative_point()
            x, y = to_local(c.x, c.y)
            if x0 < x < x1 and y0 < y < y1:
                ax.text(float(x), float(y), p["NAME"], fontsize=6.5, color="#3d3a33",
                        ha="center", va="center", zorder=7,
                        bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="none", alpha=0.6))
        for g, p in layers.get("counties", []):
            c = g.representative_point()
            x, y = to_local(c.x, c.y)
            if x0 < x < x1 and y0 < y < y1:
                ax.text(float(x), float(y), p["NAME"].upper() + " CO.", fontsize=6, color="#8a8578",
                        ha="center", va="center", style="italic", zorder=0.95)


def scale_bar(ax, xlim, ylim):
    """A km scale bar in the lower-left corner of the view."""
    width = xlim[1] - xlim[0]
    length = next(v for v in (100, 50, 20, 10, 5, 2, 1) if v <= width / 4)
    x0 = xlim[0] + 0.04 * width
    y0 = ylim[0] + 0.05 * (ylim[1] - ylim[0])
    ax.plot([x0, x0 + length], [y0, y0], color="k", lw=3, solid_capstyle="butt", zorder=8)
    ax.text(x0 + length / 2, y0 + 0.012 * width, f"{length} km", ha="center", va="bottom",
            fontsize=8, zorder=8, bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.7))


def locator(fig, ax, layers, domain, xlim, ylim, outside=False):
    """Inset map of the region's states with the view outlined: in the
    lower-right corner of the map, or (outside=True) beside it, larger."""
    to_ll = pyproj.Transformer.from_crs(domain["crs_wkt"], "EPSG:4326", always_xy=True)
    cx, cy = (np.mean(xlim) * 1000 + domain["left"], np.mean(ylim) * 1000 + domain["bottom"])
    clon, clat = to_ll.transform(cx, cy)
    near = box(clon - 9, clat - 6, clon + 9, clat + 6)
    ins = ax.inset_axes([1.02, 0.0, 0.5, 0.42] if outside else [0.75, 0.02, 0.24, 0.34])
    for g, p in layers.get("states", []):
        if g.intersects(near):
            for part in getattr(g, "geoms", [g]):
                xy = np.asarray(part.exterior.coords)
                ins.fill(xy[:, 0], xy[:, 1], fc="#f2efe8", ec="#6b665c", lw=0.5)
            c = g.representative_point()
            if near.contains(c):
                ins.text(c.x, c.y, p["STUSPS"], fontsize=6, ha="center", va="center", color="#6b665c")
    corners = [(xlim[i] * 1000 + domain["left"], ylim[j] * 1000 + domain["bottom"])
               for i, j in ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0))]
    ll = np.array([to_ll.transform(x, y) for x, y in corners])
    ins.fill(ll[:, 0], ll[:, 1], fc="#d62728", alpha=0.35, ec="#d62728", lw=1)
    ins.set_xlim(clon - 9, clon + 9)
    ins.set_ylim(clat - 6, clat + 6)
    ins.set_aspect(1 / np.cos(np.radians(clat)))
    ins.set_xticks([])
    ins.set_yticks([])
    ins.set_facecolor("#dfe9f3")
    for s in ins.spines.values():
        s.set_edgecolor("#6b665c")


def main():
    p = argparse.ArgumentParser(description="Download Census background map layers for an area.")
    p.add_argument("--tag", required=True, help="folder name: data/basemap/<tag>/")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--landfire", help="LANDFIRE GeoTIFF whose area to cover")
    g.add_argument("--bbox", nargs=4, type=float, metavar=("W", "S", "E", "N"),
                   help="lon/lat box to cover")
    p.add_argument("--margin-deg", type=float, default=0.25,
                   help="extra margin around the area, degrees (default 0.25)")
    a = p.parse_args()
    if a.landfire:
        from . import geo
        bbox = geo.read_domain(a.landfire)["bbox_wsen"]
    else:
        bbox = a.bbox
    fetch(bbox, a.tag, a.margin_deg)


if __name__ == "__main__":
    main()
