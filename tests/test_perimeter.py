"""Initial-perimeter reading and conversion to ForeFire fronts (no ForeFire needed)."""
import json
import warnings

import numpy as np
import pyproj
import pytest

from ffkit import perimeter as perim

LAT0, LON0 = 38.5, -96.5
EPSG = 32614


def domain(size_m=6000.0):
    crs = pyproj.CRS.from_epsg(EPSG)
    x, y = pyproj.Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform(LON0, LAT0)
    return {"crs_wkt": crs.to_wkt(), "left": x - size_m / 2, "bottom": y - size_m / 2,
            "Lx": size_m, "Ly": size_m,
            "bbox_wsen": [LON0 - 0.035, LAT0 - 0.027, LON0 + 0.035, LAT0 + 0.027]}


def square_lonlat(dom, x0, y0, side, ccw=True):
    """Closed lon/lat ring of a square with SW corner (x0, y0) local m."""
    xs = [x0, x0 + side, x0 + side, x0, x0]
    ys = [y0, y0, y0 + side, y0 + side, y0]
    if not ccw:
        xs, ys = xs[::-1], ys[::-1]
    to_ll = pyproj.Transformer.from_crs(dom["crs_wkt"], "EPSG:4326", always_xy=True)
    lon, lat = to_ll.transform(np.array(xs) + dom["left"], np.array(ys) + dom["bottom"])
    return [[float(a), float(b)] for a, b in zip(lon, lat)]


def write(tmp_path, geometries, props=None):
    feats = [{"type": "Feature", "properties": props or {}, "geometry": g} for g in geometries]
    p = tmp_path / "perim.geojson"
    p.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    return p


def test_read_polygon_and_valid_time(tmp_path):
    dom = domain()
    p = write(tmp_path, [{"type": "Polygon", "coordinates": [square_lonlat(dom, 2000, 2000, 1000)]}],
              {"valid_time": "2026-05-18T23:00:00Z"})
    rings, t = perim.read_perimeter(p)
    assert len(rings) == 1 and t == "2026-05-18T23:00:00Z"


@pytest.mark.parametrize("ccw", [True, False])
def test_fronts_are_clockwise_and_resampled(tmp_path, ccw):
    dom = domain()
    p = write(tmp_path, [{"type": "Polygon", "coordinates": [square_lonlat(dom, 2000, 2000, 1000, ccw)]}])
    rings, _ = perim.read_perimeter(p)
    (xy,) = perim.to_fronts(rings, dom, spacing=10)
    assert perim.signed_area(xy) < 0                       # clockwise
    assert abs(abs(perim.signed_area(xy)) - 1e6) / 1e6 < 0.01
    step = np.hypot(*np.diff(np.vstack([xy, xy[:1]]), axis=0).T)
    assert 9 < np.median(step) < 11
    assert not np.allclose(xy[0], xy[-1])                  # no repeated closing vertex


def test_multipolygon_gives_one_front_per_part_and_drops_holes(tmp_path):
    dom = domain()
    outer = square_lonlat(dom, 1000, 1000, 1500)
    hole = square_lonlat(dom, 1500, 1500, 300, ccw=False)
    geom = {"type": "MultiPolygon", "coordinates": [[outer, hole], [square_lonlat(dom, 4000, 4000, 800)]]}
    p = write(tmp_path, [geom])
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        rings, _ = perim.read_perimeter(p)
    assert any("hole" in str(x.message) for x in w)
    fronts = perim.to_fronts(rings, dom, spacing=10)
    assert len(fronts) == 2
    assert abs(perim.total_area_m2(fronts) - (1500 ** 2 + 800 ** 2)) / (1500 ** 2 + 800 ** 2) < 0.01


def test_perimeter_outside_domain_raises(tmp_path):
    dom = domain()
    p = write(tmp_path, [{"type": "Polygon", "coordinates": [square_lonlat(dom, 5500, 2000, 1000)]}])
    rings, _ = perim.read_perimeter(p)
    with pytest.raises(ValueError, match="outside the fire domain"):
        perim.to_fronts(rings, dom, spacing=10)


def test_forefire_output_uses_linear_map(tmp_path):
    """Rings in ForeFire's own (linear BBoxWSEN) lon/lat come back exactly."""
    dom = domain()
    W, S, E, N = dom["bbox_wsen"]
    xs = np.array([1000, 2000, 2000, 1000, 1000.0])
    ys = np.array([1000, 1000, 2000, 2000, 1000.0])
    lon = W + xs * (E - W) / dom["Lx"]
    lat = S + ys * (N - S) / dom["Ly"]
    rings = [np.column_stack([lon, lat])]
    (xy,) = perim.to_fronts(rings, dom, spacing=10, forefire_output=True)
    assert abs(abs(perim.signed_area(xy)) - 1e6) < 1e6 * 0.01


def test_forefire_commands_indentation():
    xy = np.array([[0, 10.0], [10, 0], [0, -10], [-10, 0]]) + 500
    lines = perim.forefire_commands([xy])
    assert lines[0].startswith("    FireFront[") and not lines[0].startswith("     ")
    assert all(ln.startswith("        FireNode[") for ln in lines[1:])
    assert len(lines) == 5 and "loc=(500.00,510.00,0)" in lines[1]


@pytest.mark.parametrize("driver,ext", [("ESRI Shapefile", ".shp"), ("KML", ".kml"), ("GPKG", ".gpkg")])
def test_read_gdal_formats(tmp_path, driver, ext):
    """Shapefile / KML / GeoPackage through pyogrio, including a projected
    (UTM) shapefile that must be converted to lon/lat."""
    pyogrio = pytest.importorskip("pyogrio")
    shapely = pytest.importorskip("shapely")
    dom = domain()
    ring = square_lonlat(dom, 2000, 2000, 1000)
    geom = shapely.Polygon(ring)
    crs = "EPSG:4326"
    if driver == "ESRI Shapefile":     # write this one in UTM to test reprojection
        to_utm = pyproj.Transformer.from_crs("EPSG:4326", f"EPSG:{EPSG}", always_xy=True)
        geom = shapely.transform(geom, lambda xy: np.column_stack(to_utm.transform(xy[:, 0], xy[:, 1])))
        crs = f"EPSG:{EPSG}"
    path = tmp_path / f"p{ext}"
    pyogrio.raw.write(path, np.array([shapely.to_wkb(geom)], dtype=object),
                      [np.array(["2026-05-18T23:00:00Z"], dtype=object)], ["valid_time"],
                      driver=driver, crs=crs, geometry_type="Polygon")
    rings, t = perim.read_perimeter(path)
    (xy,) = perim.to_fronts(rings, dom, spacing=10)
    assert abs(abs(perim.signed_area(xy)) - 1e6) / 1e6 < 0.01
    assert xy[:, 0].min() == pytest.approx(2000, abs=6)
    assert t == "2026-05-18T23:00:00Z"
