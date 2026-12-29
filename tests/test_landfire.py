"""LANDFIRE area helpers: square or rectangular boxes, size limits, synthetic areas."""
import pyproj
import pytest
import rasterio

from ffkit import landfire


def test_rectangle_box_has_the_requested_size():
    W, S, E, N = landfire.aoi_bounds(35.8, -100.7, 150, 70)
    to_utm = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:32614", always_xy=True)
    (x0, y_mid), (x1, _) = to_utm.transform(W, 35.8), to_utm.transform(E, 35.8)
    (_, y0), (_, y1) = to_utm.transform(-100.7, S), to_utm.transform(-100.7, N)
    # The lon/lat envelope covers the whole UTM box, which is turned ~1 degree
    # here (grid convergence), so it is a little bigger than requested.
    assert 150 <= (x1 - x0) / 1000 <= 153
    assert 70 <= (y1 - y0) / 1000 <= 73


def test_square_is_the_default():
    assert landfire.aoi_bounds(35.8, -100.7, 25) == landfire.aoi_bounds(35.8, -100.7, 25, 25)


def test_size_limits():
    with pytest.raises(ValueError):
        landfire.check_size(400, 50)
    with pytest.raises(ValueError):
        landfire.check_size(50, 0)
    with pytest.warns(UserWarning, match="large area"):
        landfire.check_size(150, 70)


def test_synthetic_rectangle(tmp_path, monkeypatch):
    monkeypatch.setattr(landfire, "ROOT", tmp_path)
    path = landfire.synthetic(35.8, -100.7, 6, "t", fuel_code=102, height_km=3)
    with rasterio.open(path) as src:
        assert (src.width, src.height) == (200, 100)          # 6 x 3 km at 30 m
        assert int(src.read(4).max()) == 102
