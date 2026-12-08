"""Fuel tables: every code in the example raster is known, unknown codes are caught."""
import csv

import numpy as np
import pytest
import rasterio

from ffkit import ROOT, fuels

TIF = ROOT / "data" / "example_landfire" / "landfire_aoi.tif"


def test_tables_have_same_codes():
    _, rows = fuels.read_fuel_table()
    assert {int(r["Index"]) for r in rows} == set(fuels.read_fuel_styles())


def test_example_raster_codes_known():
    with rasterio.open(TIF) as src:
        codes = np.unique(src.read(4)).tolist()
    fuels.check_codes(codes)   # must not raise


def test_unknown_code_is_reported():
    with pytest.raises(ValueError, match=r"\[165\]"):
        fuels.check_codes([102, 165])


def test_moisture_override_only_touches_burnable(tmp_path):
    out = tmp_path / "fuels.csv"
    fuels.write_case_fuel_table(out, 0.08)
    with open(out) as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    for r in rows:
        if float(r["e"]) > 0:
            assert float(r["Md"]) == 0.08
        else:
            assert float(r["Md"]) != 0.08


def test_no_override_is_identical_copy(tmp_path):
    out = tmp_path / "fuels.csv"
    fuels.write_case_fuel_table(out, None)
    assert out.read_text() == fuels.FUEL_TABLE.read_text()


def test_fill_replaces_narrow_road_with_neighbours_but_keeps_wide_patch():
    grid = np.full((20, 20), 102)
    grid[:, 2:12] = 122            # grass-shrub on the left half
    grid[5, :] = 91                # 1-cell road across everything
    grid[12:18, 12:18] = 91        # 6x6 "town"
    out, report, _ = fuels.apply_nonburnable_fill(
        grid, [{"codes": [91], "max_width_m": 90, "fill": "neighbors"}], cell_m=30)
    assert (out[12:18, 12:18] == 91).all()       # wide patch untouched
    assert out[5, 5] == 122 and out[5, 15] == 102  # road takes the fuel around it
    assert report[0]["cells_replaced"] == 20 and report[0]["cells_unfilled"] == 0
    assert (grid[5, :] == 91).all()              # input not modified


def test_fill_with_fixed_code_replaces_every_cell():
    grid = np.full((10, 10), 102)
    grid[3:9, 3:9] = 93
    out, report, _ = fuels.apply_nonburnable_fill(grid, [{"codes": [93], "fill": 101}], cell_m=30)
    assert (out[3:9, 3:9] == 101).all() and report[0]["cells_replaced"] == 36


def test_fill_leaves_cells_with_no_burnable_neighbour():
    grid = np.full((5, 5), 98)       # all water...
    grid[2, :] = 91                  # ...with a road through it
    out, report, _ = fuels.apply_nonburnable_fill(
        grid, [{"codes": [91], "max_width_m": 90, "fill": "neighbors"}], cell_m=30)
    assert (out[2, :] == 91).all() and report[0]["cells_unfilled"] == 5


def test_spread_factor_gives_slowed_copies_only_where_replaced():
    grid = np.full((20, 20), 102)
    grid[:, 2:12] = 122            # grass-shrub on the left half
    grid[5, :] = 91                # 1-cell road across everything
    grid[12:18, 12:18] = 93        # a field
    rules = [{"codes": [93], "fill": 102, "spread_factor": 0.5},
             {"codes": [91], "max_width_m": 90, "fill": "neighbors", "spread_factor": 0.1}]
    out, report, slowed = fuels.apply_nonburnable_fill(grid, rules, cell_m=30)
    assert slowed == {600: (102, 0.5), 601: (102, 0.1), 602: (122, 0.1)}
    assert (out[12:18, 12:18] == 600).all()               # field: slowed GR2 x0.5
    assert out[5, 5] == 602 and out[5, 15] == 601          # road: its neighbours' fuel x0.1
    assert out[0, 0] == 102 and out[0, 5] == 122           # ordinary cells untouched
    assert report[1]["slowed_codes"] == [601, 602]
    assert fuels.base_codes(np.unique(out), slowed) == [102, 122]


def test_case_fuel_table_scales_deltah(tmp_path):
    out = tmp_path / "fuels.csv"
    fuels.write_case_fuel_table(out, 0.05, spread_factors={101: 0.5},
                                slowed={600: (102, 0.1), 601: (101, 0.2)})
    with open(out) as f:
        rows = {int(r["Index"]): r for r in csv.DictReader(f, delimiter=";")}
    _, master = fuels.read_fuel_table()
    dh = {int(r["Index"]): float(r["DeltaH"]) for r in master}
    assert float(rows[102]["DeltaH"]) == pytest.approx(dh[102])          # unchanged
    assert float(rows[101]["DeltaH"]) == pytest.approx(0.5 * dh[101])    # spread_factors
    assert float(rows[600]["DeltaH"]) == pytest.approx(0.1 * dh[102])    # slowed copy
    assert float(rows[601]["DeltaH"]) == pytest.approx(0.2 * 0.5 * dh[101])  # both
    assert rows[600]["Md"] == "0.05" and rows[600]["e"] == rows[102]["e"]
