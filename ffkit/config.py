"""
Load and validate a run configuration (YAML).

The config file is the ONE thing a student normally edits. See
config/example_run.yaml for a fully commented example and
docs/04_config_reference.md for every key.

Relative paths in the config (e.g. `landfire_tif`) are resolved against the
repository root, NOT the current directory, so commands behave the same no
matter where they are run from.
"""
import copy
import warnings
from pathlib import Path

import yaml

from . import ROOT, fuels
from .wind import blend_schedules

# Known-good ForeFire settings for this fuel/domain setup (30 m LANDFIRE grid,
# Rothermel model). See docs/05_forefire_parameters.md for what each does.
DEFAULT_FOREFIRE = {
    "perimeterResolution": 10,
    "spatialIncrement": 3,
    "propagationSpeedAdjustmentFactor": 0.6,
    "windReductionFactor": 0.4,
    "minSpeed": 0.009,
}

DEFAULTS = {
    "case_name": None,
    "landfire_tif": None,
    "ignition": None,
    "wind": None,
    "run": {
        "duration_hr": 5.0,
        "output_interval_min": 30,
        "start_time_utc": "2026-05-17T22:00:00Z",
        "timeout_s": 120,
        "max_workers": 4,
    },
    "fuel": {"dead_fuel_moisture": 0.03, "nonburnable_fill": None, "spread_factors": None},
    "forefire": DEFAULT_FOREFIRE,
    # Map appearance only (no effect on the fire).
    "plot": {
        "wind_barbs": True, "barb_spacing_km": 10.0,
        "background": "fuels",            # fuels | basemap | none
        "basemap_dir": None,              # data/basemap/<tag> (python -m ffkit.basemap)
        "reference_perimeter": None,      # polygon outlined on every map (e.g. final perimeter)
        "reference_label": "reference perimeter",
        "spread_scale": "fixed",          # fixed | percentile (spread-rate colours)
        "spread_max_kmh": 3.0,            # fixed scale: red at this rate or faster
        "animation": True,                # GIF of the mean-wind run at every output step (WoFS)
        "animation_frame_ms": 150,
        "local_time": None,               # e.g. {name: CST, utc_offset_hr: -6} (labels only)
        "title": None,                    # first title line (default: case_name)
        "subtitle": None,                 # optional second line, e.g. how the wind was made
    },
}

# Above this 10-m wind speed, ForeFire fronts on this setup have been seen
# to collapse or hang (docs/06_known_issues.md, issue 5).
HIGH_WIND_WARN_MS = 12.5


class ConfigError(ValueError):
    """Raised when a config file is missing a key or has an invalid value."""


def _merge(defaults, user):
    out = copy.deepcopy(defaults)
    for key, val in (user or {}).items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], val)
        else:
            out[key] = val
    return out


def resolve_path(p):
    """Absolute paths are kept; relative paths are taken relative to the repo root."""
    p = Path(p).expanduser()
    return p if p.is_absolute() else (ROOT / p)


def case_dir(cfg):
    """Folder holding everything for one case: cases/<case_name>/."""
    return ROOT / "cases" / cfg["case_name"]


def load_config(path):
    """Read a YAML config, fill in defaults, validate it, and return a dict."""
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"config file not found: {path}")
    with open(path) as f:
        user = yaml.safe_load(f) or {}
    cfg = _merge(DEFAULTS, user)
    validate(cfg)
    cfg["landfire_tif"] = str(resolve_path(cfg["landfire_tif"]))
    if "perimeter" in cfg["ignition"]:
        cfg["ignition"]["perimeter"] = str(resolve_path(cfg["ignition"]["perimeter"]))
    if cfg["wind"]["source"] == "wofs":
        cfg["wind"]["wofs_dir"] = str(resolve_path(cfg["wind"]["wofs_dir"]))
    # With a known perimeter the run starts when the perimeter was observed,
    # unless the config sets run.start_time_utc explicitly.
    cfg["run"]["start_time_explicit"] = "start_time_utc" in (user.get("run") or {})
    return cfg


WOFS_DEFAULTS = {"members": "all", "include_mean": True, "grid_dx_m": 1000.0,
                 "pad_m": 3000.0, "max_hold_min": 15.0}


def _validate_constant_wind(wind):
    for key in ("speed_ms", "direction_deg"):
        if key not in wind:
            raise ConfigError(f"wind.{key} is required")
    if not 0 <= wind["speed_ms"] <= 30:
        raise ConfigError("wind.speed_ms must be between 0 and 30 m/s")
    if not 0 <= wind["direction_deg"] <= 360:
        raise ConfigError("wind.direction_deg must be between 0 and 360")
    if wind["speed_ms"] > HIGH_WIND_WARN_MS:
        warnings.warn(
            f"wind speed {wind['speed_ms']} m/s > {HIGH_WIND_WARN_MS} m/s: runs this windy "
            "have collapsed or hung before (docs/06_known_issues.md, issue 5). The run is "
            "protected by a timeout, but expect a possible FAILED/TIMEOUT status.")


def _validate_wofs(wind):
    if not wind.get("wofs_dir"):
        raise ConfigError("wind.wofs_dir is required when wind.source is 'wofs'")
    for key, val in WOFS_DEFAULTS.items():
        wind.setdefault(key, val)
    m = wind["members"]
    if not (m == "all" or (isinstance(m, list) and all(isinstance(x, int) for x in m))):
        raise ConfigError("wind.members must be 'all' or a list of member numbers, e.g. [1, 5, 9]")
    if m == [] and not wind["include_mean"]:
        raise ConfigError("wind.members is empty and include_mean is false: nothing to run "
                          "(members: [] with include_mean: true runs only the ensemble-mean wind)")
    if not 100 <= wind["grid_dx_m"] <= 3000:
        raise ConfigError("wind.grid_dx_m must be between 100 and 3000 m")
    if wind["pad_m"] < 0.5 * wind["grid_dx_m"]:
        raise ConfigError("wind.pad_m must be at least half of wind.grid_dx_m")
    if wind["max_hold_min"] < 0:
        raise ConfigError("wind.max_hold_min must be >= 0")


SCHEDULE_DEFAULTS = {"grid_dx_m": 1000.0, "pad_m": 3000.0}


def _validate_entries(entries, where):
    if not isinstance(entries, list) or not entries:
        raise ConfigError(f"{where} must be a list of {{t_hr, speed_ms, direction_deg}}")
    for i, e in enumerate(entries):
        if not isinstance(e, dict) or set(e) != {"t_hr", "speed_ms", "direction_deg"}:
            raise ConfigError(f"{where}[{i}] must have exactly t_hr, speed_ms, direction_deg")
        if not 0 <= e["speed_ms"] <= 30:
            raise ConfigError(f"{where}[{i}].speed_ms must be between 0 and 30 m/s")
        if not 0 <= e["direction_deg"] <= 360:
            raise ConfigError(f"{where}[{i}].direction_deg must be between 0 and 360")
    t = [e["t_hr"] for e in entries]
    if any(b <= a for a, b in zip(t, t[1:])):
        raise ConfigError(f"{where}: t_hr must increase from one entry to the next")


def _validate_schedule(wind):
    """wind.source: schedule. Either `schedule` (the winds themselves) or
    `blend` ({alpha, low, high}: low + alpha * (high - low) in u/v, e.g. the
    surface wind plus a fraction of the low-level jet). Fills in
    wind["schedule"] either way."""
    has_s, has_b = "schedule" in wind, "blend" in wind
    if has_s == has_b:
        raise ConfigError("wind.source: schedule needs exactly ONE of wind.schedule or wind.blend")
    if has_b:
        b = wind["blend"]
        if not isinstance(b, dict) or set(b) != {"alpha", "low", "high"}:
            raise ConfigError("wind.blend must have exactly alpha, low, high")
        if not (isinstance(b["alpha"], (int, float)) and 0 <= b["alpha"] <= 1):
            raise ConfigError("wind.blend.alpha must be between 0 and 1")
        _validate_entries(b["low"], "wind.blend.low")
        _validate_entries(b["high"], "wind.blend.high")
        try:
            wind["schedule"] = blend_schedules(b["low"], b["high"], b["alpha"])
        except ValueError as exc:
            raise ConfigError(str(exc)) from None
    _validate_entries(wind["schedule"], "wind.schedule")
    for key, val in SCHEDULE_DEFAULTS.items():
        wind.setdefault(key, val)
    if wind["pad_m"] < 0.5 * wind["grid_dx_m"]:
        raise ConfigError("wind.pad_m must be at least half of wind.grid_dx_m")
    peak = max(e["speed_ms"] for e in wind["schedule"])
    if peak > HIGH_WIND_WARN_MS:
        warnings.warn(
            f"wind.schedule reaches {peak:.1f} m/s > {HIGH_WIND_WARN_MS} m/s: runs this windy "
            "have collapsed or hung before (docs/06_known_issues.md, issue 5). The run is "
            "protected by a timeout, but expect a possible FAILED/TIMEOUT status.")


def validate(cfg):
    """Check required keys and value ranges. Raises ConfigError on problems,
    issues warnings for values that are legal but risky."""
    for key in ("case_name", "landfire_tif", "ignition", "wind"):
        if cfg.get(key) in (None, ""):
            raise ConfigError(f"missing required key '{key}'")

    name = str(cfg["case_name"])
    if not name.replace("_", "").replace("-", "").isalnum():
        raise ConfigError("case_name may only contain letters, digits, '_' and '-'")

    ign = cfg["ignition"]
    has_ll = "lat" in ign and "lon" in ign
    has_xy = "x_m" in ign and "y_m" in ign
    has_perim = "perimeter" in ign
    if has_ll + has_xy + has_perim != 1:
        raise ConfigError("ignition needs exactly ONE of {lat, lon}, {x_m, y_m} or {perimeter}")
    if has_perim and not resolve_path(ign["perimeter"]).exists():
        raise ConfigError(f"ignition.perimeter file not found: {resolve_path(ign['perimeter'])}")

    wind = cfg["wind"]
    source = wind.get("source", "constant")
    if source not in ("constant", "wofs", "schedule"):
        raise ConfigError("wind.source must be 'constant', 'wofs' or 'schedule'")
    wind["source"] = source
    if source == "wofs":
        _validate_wofs(wind)
    elif source == "schedule":
        _validate_schedule(wind)
    else:
        _validate_constant_wind(wind)

    run = cfg["run"]
    if not 0 < run["duration_hr"] <= 24:
        raise ConfigError("run.duration_hr must be in (0, 24]")
    interval_s = run["output_interval_min"] * 60
    total_s = run["duration_hr"] * 3600
    if interval_s <= 0 or abs(total_s / interval_s - round(total_s / interval_s)) > 1e-9:
        raise ConfigError("run.output_interval_min must divide run.duration_hr evenly")
    if run["timeout_s"] <= 0:
        raise ConfigError("run.timeout_s must be positive")
    if not 1 <= int(run["max_workers"]) <= 32:
        raise ConfigError("run.max_workers must be between 1 and 32")

    md = cfg["fuel"].get("dead_fuel_moisture")
    if md is not None and not 0.01 <= md <= 0.40:
        raise ConfigError("fuel.dead_fuel_moisture must be a FRACTION between 0.01 and 0.40")
    if md is not None and md >= 0.15:
        warnings.warn(
            f"dead_fuel_moisture={md} is at/above the moisture of extinction of most grass "
            "fuels in fuels.csv (0.15): those fuels will not burn.")

    validate_fill_rules(cfg["fuel"].get("nonburnable_fill"))
    validate_spread_factors(cfg["fuel"].get("spread_factors"))

    plot = cfg["plot"]
    if not isinstance(plot["wind_barbs"], bool):
        raise ConfigError("plot.wind_barbs must be true or false")
    if not 1 <= plot["barb_spacing_km"] <= 100:
        raise ConfigError("plot.barb_spacing_km must be between 1 and 100 km")
    if plot["background"] not in ("fuels", "basemap", "none"):
        raise ConfigError("plot.background must be fuels, basemap or none")
    if plot["background"] == "basemap":
        if not plot["basemap_dir"] or not resolve_path(plot["basemap_dir"]).is_dir():
            raise ConfigError("plot.background: basemap needs plot.basemap_dir, a folder made by "
                              "python -m ffkit.basemap (e.g. data/basemap/<tag>)")
    if plot["reference_perimeter"] and not resolve_path(plot["reference_perimeter"]).exists():
        raise ConfigError(f"plot.reference_perimeter not found: {plot['reference_perimeter']}")
    if plot["spread_scale"] not in ("fixed", "percentile"):
        raise ConfigError("plot.spread_scale must be fixed or percentile")
    if not plot["spread_max_kmh"] > 0:
        raise ConfigError("plot.spread_max_kmh must be positive")
    if not isinstance(plot["animation"], bool):
        raise ConfigError("plot.animation must be true or false")
    if not 20 <= plot["animation_frame_ms"] <= 5000:
        raise ConfigError("plot.animation_frame_ms must be between 20 and 5000")
    for key in ("title", "subtitle"):
        if plot[key] is not None and not isinstance(plot[key], str):
            raise ConfigError(f"plot.{key} must be text (put it in quotes)")
    lt = plot["local_time"]
    if lt is not None and (not isinstance(lt, dict) or set(lt) != {"name", "utc_offset_hr"}):
        raise ConfigError("plot.local_time must be {name: CST, utc_offset_hr: -6}")


def validate_fill_rules(rules):
    """Check fuel.nonburnable_fill: a list of {codes, fill, max_width_m}."""
    if rules is None:
        return
    if not isinstance(rules, list):
        raise ConfigError("fuel.nonburnable_fill must be a list of rules (each starting with '- ')")
    burnable = fuels.burnable_codes()
    for i, rule in enumerate(rules):
        where = f"fuel.nonburnable_fill[{i}]"
        if not isinstance(rule, dict) or "codes" not in rule or "fill" not in rule:
            raise ConfigError(f"{where} needs 'codes' and 'fill'")
        unknown = set(rule) - {"codes", "fill", "max_width_m", "spread_factor"}
        if unknown:
            raise ConfigError(f"{where}: unknown key(s) {sorted(unknown)}")
        codes = rule["codes"]
        if not isinstance(codes, list) or not codes or not all(isinstance(c, int) for c in codes):
            raise ConfigError(f"{where}.codes must be a list of FBFM40 codes, e.g. [91, 93]")
        fill = rule["fill"]
        if fill != "neighbors" and fill not in burnable:
            raise ConfigError(f"{where}.fill must be 'neighbors' or a burnable fuel code "
                              f"in fbfm40_forefire.csv, got {fill!r}")
        width = rule.get("max_width_m")
        if width is not None and not (isinstance(width, (int, float)) and width > 0):
            raise ConfigError(f"{where}.max_width_m must be a positive number of meters or null")
        sf = rule.get("spread_factor")
        if sf is not None and not (isinstance(sf, (int, float)) and 0 < sf <= 1):
            raise ConfigError(f"{where}.spread_factor must be > 0 and <= 1 (1 = normal speed)")


def validate_spread_factors(factors):
    """Check fuel.spread_factors: {burnable FBFM40 code: factor}."""
    if factors is None:
        return
    if not isinstance(factors, dict) or not factors:
        raise ConfigError("fuel.spread_factors must be a mapping {fuel code: factor}, e.g. {101: 0.5}")
    burnable = fuels.burnable_codes()
    for code, f in factors.items():
        if not isinstance(code, int) or code not in burnable:
            raise ConfigError(f"fuel.spread_factors: {code!r} is not a burnable fuel code in "
                              "fbfm40_forefire.csv")
        if not (isinstance(f, (int, float)) and 0 < f <= 5):
            raise ConfigError(f"fuel.spread_factors[{code}] must be > 0 and <= 5, got {f!r}")
