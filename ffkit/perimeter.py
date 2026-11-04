"""
Start a run from a KNOWN fire perimeter instead of a point ignition.

Input: a polygon file in lon/lat (WGS84):
  - GeoJSON (.geojson / .json): read directly, no extra packages
  - anything GDAL/OGR can read (shapefile .shp, .kml/.kmz, .gpkg, ...):
    read through the optional `pyogrio` package (conda install -c conda-forge pyogrio)
Polygon and MultiPolygon features are accepted; every polygon part becomes
its own fire front. HOLES (unburned islands) are dropped with a warning.

The perimeter's valid time (when it was observed) is taken from the config
(`ignition.valid_time_utc`) or, failing that, from a feature property named
`valid_time`, `valid_at` or `datetime`.

How it is handed to ForeFire (docs/09_wofs_ensemble.md, "Initial perimeter"):
  lon/lat -> local meters with the TRUE map projection (geo.lonlat_to_local),
  then each part becomes
        FireFront[id=..;domain=0;t=0]
            FireNode[loc=(x,y,0);vel=(0,0,0);t=0;...]   (one per vertex)
  Nodes MUST go CLOCKWISE (x east, y north): ForeFire's outward direction is
  the tangent turned right, so a counter-clockwise ring burns INWARD and the
  fire shrinks. `to_fronts` enforces clockwise order. Vertices are resampled
  to about `perimeterResolution` meters apart.

ForeFire's own output (perimeters written by an earlier run) is also
accepted; pass `forefire_output=True` so its LINEAR lon/lat map is inverted
exactly (geo.forefire_lonlat_to_local) instead of the true projection.
"""
import json
import warnings
from pathlib import Path

import numpy as np
import pyproj

from . import geo

TIME_PROPERTIES = ("valid_time", "valid_at", "datetime")


def _polygons_from_geometry(geom):
    """GeoJSON geometry -> list of polygons, each a list of rings (lists of [lon, lat])."""
    if geom is None:
        return []
    if geom["type"] == "Polygon":
        return [geom["coordinates"]]
    if geom["type"] == "MultiPolygon":
        return list(geom["coordinates"])
    if geom["type"] == "GeometryCollection":
        return [p for g in geom["geometries"] for p in _polygons_from_geometry(g)]
    raise ValueError(f"unsupported geometry type {geom['type']} (need Polygon/MultiPolygon)")


def _features(path):
    path = Path(path)
    if path.suffix.lower() in (".geojson", ".json"):
        d = json.loads(path.read_text())
        if d.get("type") == "FeatureCollection":
            return d["features"]
        if d.get("type") == "Feature":
            return [d]
        return [{"type": "Feature", "properties": {}, "geometry": d}]
    try:
        import pyogrio
        import shapely
    except ImportError as exc:
        raise ImportError(f"reading {path.suffix} files needs pyogrio and shapely: "
                          "conda install -c conda-forge pyogrio shapely  "
                          "(or convert the file to GeoJSON)") from exc
    meta, _, wkb, fields = pyogrio.raw.read(path)
    geoms = shapely.from_wkb(wkb)
    crs = meta.get("crs")
    if crs and pyproj.CRS.from_user_input(crs) != pyproj.CRS.from_epsg(4326):
        to_ll = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        geoms = shapely.transform(geoms, lambda xy: np.column_stack(to_ll.transform(xy[:, 0], xy[:, 1])))
    feats = []
    for k, g in enumerate(geoms):
        props = {name: (None if col[k] is None else str(col[k]))
                 for name, col in zip(meta["fields"], fields)}
        feats.append({"type": "Feature", "properties": props,
                      "geometry": None if g is None else json.loads(shapely.to_geojson(g))})
    return feats


def read_perimeter(path):
    """Return (polygons, valid_time_or_None). `polygons` is a list of outer
    rings, each an (n, 2) array of lon/lat, holes removed."""
    polys, times, n_holes = [], set(), 0
    for f in _features(path):
        for poly in _polygons_from_geometry(f.get("geometry")):
            ring = np.asarray(poly[0], dtype=float)[:, :2]
            polys.append(ring)
            n_holes += len(poly) - 1
        for key in TIME_PROPERTIES:
            val = (f.get("properties") or {}).get(key)
            if val:
                times.add(str(val))
    if not polys:
        raise ValueError(f"no polygons found in {path}")
    if n_holes:
        warnings.warn(f"{n_holes} hole(s) (unburned islands) in {path} were ignored: "
                      "the whole area inside each outer ring starts as burned")
    if len(times) > 1:
        warnings.warn(f"features in {path} have different valid times {sorted(times)}; "
                      "set ignition.valid_time_utc in the config")
    return polys, (times.pop() if len(times) == 1 else None)


def signed_area(xy):
    """Shoelace area, POSITIVE for counter-clockwise rings."""
    x, y = xy[:, 0], xy[:, 1]
    return 0.5 * (np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def resample_ring(xy, spacing):
    """Points every ~`spacing` meters along a closed ring (original vertices
    are not kept; corners are cut by at most spacing/2)."""
    closed = np.vstack([xy, xy[:1]])
    seg = np.hypot(*np.diff(closed, axis=0).T)
    s = np.concatenate([[0], np.cumsum(seg)])
    n = max(int(round(s[-1] / spacing)), 8)
    t = np.linspace(0, s[-1], n, endpoint=False)
    return np.column_stack([np.interp(t, s, closed[:, 0]), np.interp(t, s, closed[:, 1])])


def to_fronts(rings_lonlat, domain, spacing, forefire_output=False, min_area_m2=100.0):
    """lon/lat outer rings -> list of CLOCKWISE (n, 2) local-meter rings,
    resampled to `spacing`. Raises if any vertex is outside the domain."""
    fronts = []
    for ring in rings_lonlat:
        if forefire_output:
            x, y = geo.forefire_lonlat_to_local(domain, ring[:, 0], ring[:, 1])
        else:
            x, y = geo.lonlat_to_local(domain, ring[:, 0], ring[:, 1])
        xy = np.column_stack([x, y])
        if np.allclose(xy[0], xy[-1]):
            xy = xy[:-1]                      # drop GeoJSON's repeated closing vertex
        if abs(signed_area(xy)) < min_area_m2:
            warnings.warn(f"skipped a polygon smaller than {min_area_m2:g} m2")
            continue
        if signed_area(xy) > 0:
            xy = xy[::-1]                     # make it clockwise
        xy = resample_ring(xy, spacing)
        if signed_area(xy) > 0:
            xy = xy[::-1]
        if (xy[:, 0].min() <= 0 or xy[:, 1].min() <= 0 or
                xy[:, 0].max() >= domain["Lx"] or xy[:, 1].max() >= domain["Ly"]):
            raise ValueError("the initial perimeter extends outside the fire domain; "
                             "use a bigger LANDFIRE area (docs/03_workflow.md)")
        fronts.append(xy)
    if not fronts:
        raise ValueError("no usable polygons in the initial perimeter")
    return fronts


def forefire_commands(fronts):
    """ForeFire script lines that create the fronts (indentation matters:
    4 spaces for FireFront, 8 for FireNode, as ForeFire uses it to nest them)."""
    lines, node_id = [], 1
    for k, xy in enumerate(fronts):
        fid = 2 * (k + 1)
        lines.append(f"    FireFront[id={fid};domain=0;t=0]")
        for x, y in xy:
            lines.append(f"        FireNode[domain=0;id={node_id};loc=({x:.2f},{y:.2f},0);"
                         f"vel=(0,0,0);t=0;state=init;frontId={fid}]")
            node_id += 1
    return lines


def centroid(fronts):
    """Area-weighted centroid of all fronts (local m)."""
    total, cx, cy = 0.0, 0.0, 0.0
    for xy in fronts:
        a = abs(signed_area(xy))
        total += a
        cx += a * xy[:, 0].mean()
        cy += a * xy[:, 1].mean()
    return cx / total, cy / total


def total_area_m2(fronts):
    return float(sum(abs(signed_area(xy)) for xy in fronts))


def nearest_edge_m(fronts, domain):
    """Smallest distance (m) from any perimeter vertex to the domain edge."""
    allxy = np.vstack(fronts)
    return float(min(allxy[:, 0].min(), allxy[:, 1].min(),
                     domain["Lx"] - allxy[:, 0].max(), domain["Ly"] - allxy[:, 1].max()))
