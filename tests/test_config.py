"""Config loading and validation."""
import pytest
import yaml

from ffkit import ROOT
from ffkit.config import ConfigError, load_config

EXAMPLE = ROOT / "config" / "example_run.yaml"


def write(tmp_path, **overrides):
    cfg = yaml.safe_load(EXAMPLE.read_text())
    cfg.update(overrides)
    p = tmp_path / "c.yaml"
    p.write_text(yaml.safe_dump(cfg))
    return p


def test_example_loads():
    cfg = load_config(EXAMPLE)
    assert cfg["case_name"] == "example_25km"
    assert cfg["landfire_tif"].startswith(str(ROOT))
    assert cfg["forefire"]["minSpeed"] == 0.009


def test_defaults_fill_in(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(yaml.safe_dump({
        "case_name": "x", "landfire_tif": "data/example_landfire/landfire_aoi.tif",
        "ignition": {"x_m": 4000, "y_m": 10000}, "wind": {"speed_ms": 5, "direction_deg": 270}}))
    cfg = load_config(p)
    assert cfg["run"]["duration_hr"] == 5.0
    assert cfg["forefire"]["windReductionFactor"] == 0.4


@pytest.mark.parametrize("overrides", [
    {"ignition": {"lat": 35.0}},                                         # incomplete
    {"ignition": {"lat": 35, "lon": -104, "x_m": 1, "y_m": 1}},          # both forms
    {"wind": {"speed_ms": 50, "direction_deg": 0}},                     # too fast
    {"wind": {"speed_ms": 5, "direction_deg": 400}},                    # bad direction
    {"run": {"duration_hr": 5, "output_interval_min": 7}},              # doesn't divide
    {"fuel": {"dead_fuel_moisture": 3}},                                # percent, not fraction
    {"case_name": "bad name/with slash"},
])
def test_invalid(tmp_path, overrides):
    with pytest.raises(ConfigError):
        load_config(write(tmp_path, **overrides))


def test_high_wind_warns(tmp_path):
    with pytest.warns(UserWarning, match="collapsed or hung"):
        load_config(write(tmp_path, wind={"speed_ms": 14, "direction_deg": 270}))


WOFS_EXAMPLE = ROOT / "config" / "example_wofs_ensemble.yaml"


def test_wofs_example_loads():
    cfg = load_config(WOFS_EXAMPLE)
    assert cfg["wind"]["source"] == "wofs"
    assert cfg["wind"]["members"] == "all" and cfg["wind"]["grid_dx_m"] == 1000
    assert cfg["ignition"]["perimeter"].startswith(str(ROOT))
    assert cfg["run"]["start_time_explicit"] is False


def test_constant_is_default_source():
    assert load_config(EXAMPLE)["wind"]["source"] == "constant"


def _wofs_cfg(tmp_path, **wind):
    cfg = yaml.safe_load(WOFS_EXAMPLE.read_text())
    cfg["wind"].update(wind)
    p = tmp_path / "w.yaml"
    p.write_text(yaml.safe_dump(cfg))
    return p


def test_wofs_needs_dir(tmp_path):
    with pytest.raises(ConfigError, match="wofs_dir"):
        load_config(_wofs_cfg(tmp_path, wofs_dir=None))


def test_wofs_bad_members(tmp_path):
    with pytest.raises(ConfigError, match="members"):
        load_config(_wofs_cfg(tmp_path, members="some"))


def test_ignition_point_and_perimeter_conflict(tmp_path):
    cfg = yaml.safe_load(WOFS_EXAMPLE.read_text())
    cfg["ignition"]["lat"], cfg["ignition"]["lon"] = 38.5, -96.5
    p = tmp_path / "w.yaml"
    p.write_text(yaml.safe_dump(cfg))
    with pytest.raises(ConfigError, match="exactly ONE"):
        load_config(p)


def test_missing_perimeter_file(tmp_path):
    cfg = yaml.safe_load(WOFS_EXAMPLE.read_text())
    cfg["ignition"]["perimeter"] = "data/nope.geojson"
    p = tmp_path / "w.yaml"
    p.write_text(yaml.safe_dump(cfg))
    with pytest.raises(ConfigError, match="not found"):
        load_config(p)


@pytest.mark.parametrize("rules", [
    {"codes": [91], "fill": 102},                                  # not a list
    [{"codes": [91]}],                                             # no fill
    [{"codes": [91], "fill": 98}],                                 # fill is non-burnable
    [{"codes": 91, "fill": "neighbors"}],                          # codes not a list
    [{"codes": [91], "fill": "neighbors", "max_width_m": -5}],     # bad width
    [{"codes": [91], "fill": "neighbors", "width": 90}],           # typo'd key
    [{"codes": [91], "fill": "neighbors", "spread_factor": 0}],    # factor must be > 0
    [{"codes": [91], "fill": "neighbors", "spread_factor": 2}],    # and <= 1
])
def test_bad_nonburnable_fill_rejected(tmp_path, rules):
    cfg = yaml.safe_load(EXAMPLE.read_text())
    cfg["fuel"]["nonburnable_fill"] = rules
    p = tmp_path / "c.yaml"
    p.write_text(yaml.safe_dump(cfg))
    with pytest.raises(ConfigError, match="nonburnable_fill"):
        load_config(p)


def test_plot_options(tmp_path):
    cfg = load_config(write(tmp_path))
    assert cfg["plot"]["wind_barbs"] is True and cfg["plot"]["barb_spacing_km"] == 10.0
    assert cfg["plot"]["background"] == "fuels" and cfg["plot"]["spread_scale"] == "fixed"
    cfg = load_config(write(tmp_path, plot={"wind_barbs": False, "barb_spacing_km": 5}))
    assert cfg["plot"]["wind_barbs"] is False and cfg["plot"]["barb_spacing_km"] == 5
    for bad in ({"wind_barbs": "no"}, {"barb_spacing_km": 0.1}, {"background": "satellite"},
                {"background": "basemap"},                      # no basemap_dir
                {"spread_scale": "log"}, {"spread_max_kmh": 0}, {"animation": "yes"},
                {"reference_perimeter": "nope.geojson"}, {"local_time": {"name": "CST"}}):
        with pytest.raises(ConfigError, match="plot"):
            load_config(write(tmp_path, plot=bad))


@pytest.mark.parametrize("factors", [{98: 0.5}, {101: 0}, {101: "half"}, [101]])
def test_bad_spread_factors_rejected(tmp_path, factors):
    cfg = yaml.safe_load(EXAMPLE.read_text())
    cfg["fuel"]["spread_factors"] = factors
    p = tmp_path / "c.yaml"
    p.write_text(yaml.safe_dump(cfg))
    with pytest.raises(ConfigError, match="spread_factors"):
        load_config(p)


def test_wofs_mean_only(tmp_path):
    cfg = load_config(_wofs_cfg(tmp_path, members=[], include_mean=True))
    assert cfg["wind"]["members"] == []
    with pytest.raises(ConfigError, match="nothing to run"):
        load_config(_wofs_cfg(tmp_path, members=[], include_mean=False))
