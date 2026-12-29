"""WoFS reading, nearest-time schedule and wind-grid mapping (no ForeFire needed).
Uses tiny synthetic WoFS-like files written into a temporary folder."""
import warnings

import netCDF4
import numpy as np
import pyproj
import pytest

from ffkit import wofs

LAT0, LON0 = 38.5, -96.5
EPSG = 32614  # UTM 14N


def write_wofs(path, valid, init="20260518_230000", n=40, ne=3, u_kt=None, v_kt=None):
    """Regular ~3 km lat/lon grid around (LAT0, LON0). u_kt/v_kt: callables
    (member, J, I) -> knots; default u = 10 + member + 0.1*I, v = 2*member."""
    dlat = 3000 / 111320.0
    dlon = 3000 / (111320.0 * np.cos(np.radians(LAT0)))
    J, I = np.mgrid[0:n, 0:n]
    with netCDF4.Dataset(path, "w") as ds:
        ds.init_time, ds.valid_time = init, valid
        ds.createDimension("ne", ne)
        ds.createDimension("lat", n)
        ds.createDimension("lon", n)
        ds.createDimension("NY", n)
        ds.createDimension("NX", n)
        ds.createVariable("xlat", "f4", ("NY", "NX"))[:] = LAT0 + (J - n / 2) * dlat
        ds.createVariable("xlon", "f4", ("NY", "NX"))[:] = LON0 + (I - n / 2) * dlon
        u = ds.createVariable("u_10", "f4", ("ne", "lat", "lon"))
        v = ds.createVariable("v_10", "f4", ("ne", "lat", "lon"))
        for m in range(ne):
            u[m] = (u_kt or (lambda m, J, I: 10 + m + 0.1 * I))(m, J, I)
            v[m] = (v_kt or (lambda m, J, I: 2.0 * m + 0 * J))(m, J, I)


def make_domain(size_m=6000.0, lat=LAT0, lon=LON0):
    crs = pyproj.CRS.from_epsg(EPSG)
    x, y = pyproj.Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform(lon, lat)
    return {"crs_wkt": crs.to_wkt(), "left": x - size_m / 2, "bottom": y - size_m / 2,
            "Lx": size_m, "Ly": size_m}


@pytest.fixture
def series_dir(tmp_path):
    # written out of time order on purpose
    for step, hhmm in [(2, "2310"), (0, "2300"), (1, "2305")]:
        write_wofs(tmp_path / f"wofs_ALL_{step:02d}_20260518_2300_{hhmm}.nc", f"20260518_{hhmm}00")
    return tmp_path


def test_index_series_sorted_by_valid_time(series_dir):
    s = wofs.index_series(series_dir)
    assert [x["valid"].strftime("%H%M") for x in s] == ["2300", "2305", "2310"]
    assert all(x["init"].strftime("%H%M") == "2300" for x in s)


def test_index_series_empty_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        wofs.index_series(tmp_path)


def test_valid_time_after_midnight_rolls_over_to_next_day(tmp_path):
    # file name says _2300_0005: started 23:00 on the 18th, so 00:05 is on the 19th
    write_wofs(tmp_path / "wofs_ALL_13_20260518_2300_0005.nc", "20260519_000500")
    init, valid = wofs.file_times(tmp_path / "wofs_ALL_13_20260518_2300_0005.nc")
    assert (valid - init).total_seconds() == 65 * 60
    assert valid.day == 19


def test_mislabelled_attributes_after_midnight_use_the_name(tmp_path):
    # As in the 2024-02-27 Smokehouse Creek files: after 00 UTC both attributes
    # are one day early. The order must still follow the forecast.
    write_wofs(tmp_path / "wofs_ALL_00_20260518_2300_2300.nc", "20260518_230000")
    write_wofs(tmp_path / "wofs_ALL_12_20260518_2300_0000.nc", "20260518_000000",
               init="20260517_230000")
    with pytest.warns(UserWarning, match="1 of 2 WoFS files have init_time/valid_time"):
        s = wofs.index_series(tmp_path)
    assert [x["valid"].strftime("%d %H%M") for x in s] == ["18 2300", "19 0000"]
    assert {x["init"].strftime("%d %H%M") for x in s} == {"18 2300"}


def test_nonstandard_name_falls_back_to_attributes(tmp_path):
    write_wofs(tmp_path / "my_wofs_file.nc", "20260519_000500")
    init, valid = wofs.file_times(tmp_path / "my_wofs_file.nc")
    assert valid.strftime("%Y%m%d %H%M") == "20260519 0005"


def test_consistent_files_do_not_warn(series_dir):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        wofs.index_series(series_dir)


def test_nearest_schedule_switches_halfway():
    assert wofs.nearest_schedule([0, 300, 600], 600) == [(0.0, 0), (150.0, 1), (450.0, 2)]


def test_nearest_schedule_skips_files_outside_run():
    # file at -600 s is never nearest during [0, 300]; file at -300 s is nearest until -150 s
    assert wofs.nearest_schedule([-600, -300, 0, 300, 600], 300) == [(0.0, 2), (150.0, 3)]


def test_nearest_schedule_warns_when_holding():
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        sched = wofs.nearest_schedule([1200, 1500], 3600, max_hold_s=900)
    assert sched == [(0.0, 0), (1350.0, 1)]
    assert len(w) == 2      # held before the first file AND after the last


def test_member_names():
    assert wofs.member_names(3) == ["m01", "m02", "m03", "mean"]
    assert wofs.member_names(18, [2, 18], include_mean=False) == ["m02", "m18"]
    with pytest.raises(ValueError):
        wofs.member_names(18, [19])


def test_wind_grid_covers_domain_with_padding(series_dir):
    dom = make_domain()
    g = wofs.WindGrid(dom, sorted(series_dir.glob("*.nc"))[0], dx_m=1000, pad_m=3000)
    assert g.x0 <= -3000 and g.y0 <= -3000
    assert g.x0 + g.width >= dom["Lx"] + 3000 and g.y0 + g.height >= dom["Ly"] + 3000
    assert g.jj.shape == (g.ny, g.nx)


def test_wind_grid_picks_nearest_cell(series_dir):
    path = sorted(series_dir.glob("*.nc"))[0]
    dom = make_domain()
    g = wofs.WindGrid(dom, path, dx_m=1000, pad_m=3000)
    with netCDF4.Dataset(path) as ds:
        xlat, xlon = ds["xlat"][:], ds["xlon"][:]
    to_ll = pyproj.Transformer.from_crs(dom["crs_wkt"], "EPSG:4326", always_xy=True)
    geod = pyproj.Geod(ellps="WGS84")
    for jy, ix in [(0, 0), (6, 6), (g.ny - 1, g.nx - 1), (2, g.nx - 3)]:
        lon, lat = to_ll.transform(g.xc[ix] + dom["left"], g.yc[jy] + dom["bottom"])
        _, _, d = geod.inv(np.full(xlat.shape, lon), np.full(xlat.shape, lat), xlon, xlat)
        j, i = np.unravel_index(np.argmin(d), d.shape)
        dist = d[j, i]
        chosen = d[g.jj[jy, ix], g.ii[jy, ix]]
        assert chosen <= dist + 1.0     # same cell, or an equally near one (< 1 m)


def test_read_fields_units_and_mean(series_dir):
    path = sorted(series_dir.glob("*.nc"))[0]
    g = wofs.WindGrid(make_domain(), path)
    f = wofs.read_fields(path, g, ["m01", "m03", "mean"])
    expect_u1 = (10 + 0 + 0.1 * g.ii) * wofs.KT_TO_MS
    np.testing.assert_allclose(f["m01"][0], expect_u1, rtol=1e-6)
    np.testing.assert_allclose(f["m03"][1], 4.0 * wofs.KT_TO_MS, rtol=1e-6)   # v = 2*member, member index 2
    # mean over all 3 members: u = 10 + mean(0, 1, 2) + 0.1*I
    np.testing.assert_allclose(f["mean"][0], (11 + 0.1 * g.ii) * wofs.KT_TO_MS, rtol=1e-6)


def test_domain_outside_wofs_raises(series_dir):
    far = make_domain(lat=LAT0 + 5.0)        # ~550 km north of the synthetic WoFS grid
    with pytest.raises(ValueError, match="outside"):
        wofs.WindGrid(far, sorted(series_dir.glob("*.nc"))[0])


def test_domain_near_wofs_edge_raises(series_dir):
    # synthetic grid spans ~ +-60 km; a domain centred 58 km north pokes out with the 3 km padding
    edge = make_domain(lat=LAT0 + 58000 / 111320.0)
    with pytest.raises(ValueError, match="outside the WoFS domain"):
        wofs.WindGrid(edge, sorted(series_dir.glob("*.nc"))[0])


def test_frames_follow_schedule(series_dir):
    s = wofs.index_series(series_dir)
    g = wofs.WindGrid(make_domain(), s[0]["path"])
    sched = wofs.nearest_schedule([0, 300, 600], 600)
    fr = wofs.build_member_frames(s, sched, g, ["m02"])["m02"]
    assert list(fr["t_s"]) == [0.0, 150.0, 450.0]
    assert fr["files"] == ["wofs_ALL_00_20260518_2300_2300.nc", "wofs_ALL_01_20260518_2300_2305.nc",
                           "wofs_ALL_02_20260518_2300_2310.nc"]
    assert fr["U"].shape == (3, g.ny, g.nx)
    u, v = wofs.frame_mean_wind(fr, 600)
    np.testing.assert_allclose(v, 2.0 * wofs.KT_TO_MS, rtol=1e-6)
