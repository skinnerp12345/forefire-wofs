"""
Command-line entry points (installed by `pip install -e .`, see pyproject.toml).

    ffkit-check                          verify the ForeFire install
    ffkit-fetch --lat --lon --size-km --email --tag   download LANDFIRE data
    ffkit-build CONFIG                   build cases/<case_name>/ from LANDFIRE
    ffkit-run   CONFIG                   run ForeFire (one run, or one per WoFS member)
    ffkit-plot  CONFIG [--zoom]          draw the fire map(s)
    ffkit-all   CONFIG                   build + run + plot in one go
    ffkit-compare MINE.json REF.json     compare two runs step by step
    ffkit-wofs-info DIR_OR_CONFIG        describe a WoFS file series (and coverage)

Run any command with -h for help.
"""
import argparse
import sys
import warnings


def _warning_format(message, category, filename, lineno, line=None):
    return f"WARNING: {message}\n"


warnings.formatwarning = _warning_format


def _config_parser(description):
    p = argparse.ArgumentParser(description=description)
    p.add_argument("config", help="path to a run config YAML, e.g. config/example_run.yaml")
    return p


def check():
    from .check import run_check
    argparse.ArgumentParser(description="Verify the ForeFire install on a synthetic domain.").parse_args()
    sys.exit(0 if run_check() else 1)


def fetch():
    from .landfire import FUEL_VERSION, fetch as do_fetch
    p = argparse.ArgumentParser(description="Download LANDFIRE data for a square or rectangular "
                                            "area from LFPS.")
    p.add_argument("--lat", type=float, required=True, help="area centre latitude (deg N)")
    p.add_argument("--lon", type=float, required=True, help="area centre longitude (deg E; negative in the US)")
    p.add_argument("--size-km", type=float, help="side length of a SQUARE area (km)")
    p.add_argument("--width-km", type=float, help="east-west size of a RECTANGULAR area (km; "
                   "use with --height-km instead of --size-km)")
    p.add_argument("--height-km", type=float, help="north-south size of a rectangular area (km)")
    p.add_argument("--email", help="your email (required by LFPS; not needed with --synthetic)")
    p.add_argument("--tag", required=True, help="short name; data goes to data/landfire_<tag>/")
    p.add_argument("--fuel-version", default=FUEL_VERSION,
                   help=f"LANDFIRE fuel version (default {FUEL_VERSION}, matching the fuel table)")
    p.add_argument("--synthetic", type=int, metavar="FBFM40_CODE",
                   help="do NOT download: write flat terrain with this one fuel code "
                        "everywhere (e.g. 102 = GR2 grass)")
    a = p.parse_args()
    if a.size_km is not None and (a.width_km is not None or a.height_km is not None):
        p.error("give EITHER --size-km (square) OR --width-km and --height-km (rectangle)")
    if a.size_km is not None:
        width, height = a.size_km, a.size_km
    elif a.width_km is not None and a.height_km is not None:
        width, height = a.width_km, a.height_km
    else:
        p.error("give --size-km, or both --width-km and --height-km")
    if a.synthetic is not None:
        from .landfire import synthetic
        synthetic(a.lat, a.lon, width, a.tag, fuel_code=a.synthetic, height_km=height)
        return
    if not a.email:
        p.error("--email is required (LFPS needs it), unless you use --synthetic")
    do_fetch(a.lat, a.lon, width, a.email, a.tag, fuel_version=a.fuel_version, height_km=height)


def build():
    from .case_builder import build_case
    from .config import load_config
    build_case(load_config(_config_parser("Build a ForeFire case from LANDFIRE.").parse_args().config))


def run():
    from .config import load_config
    from .runner import run_case
    summary = run_case(load_config(_config_parser("Run ForeFire for one case.").parse_args().config))
    sys.exit(_exit_code(summary))


def _exit_code(summary):
    """0 if every run is CLEAN, 2 otherwise (some runs failed/timed out)."""
    if "members" in summary:
        return 0 if all(m["status"] == "CLEAN" for m in summary["members"]) else 2
    return 0 if summary["status"] == "CLEAN" else 2


def _plot_any(cfg, zoom):
    from .plotting import plot_case, plot_ensemble
    if cfg["wind"]["source"] in ("wofs", "schedule"):
        plot_ensemble(cfg, zoom=True)
    else:
        plot_case(cfg, zoom=zoom)


def plot():
    from .config import load_config
    p = _config_parser("Plot fuels, wind and fire perimeters for one case.")
    p.add_argument("--zoom", action="store_true", help="zoom in on the burned area")
    p.add_argument("--no-barbs", action="store_true",
                   help="draw no wind barbs (overrides plot.wind_barbs in the config)")
    p.add_argument("--barb-spacing-km", type=float,
                   help="distance between wind barbs on WoFS maps (overrides plot.barb_spacing_km)")
    a = p.parse_args()
    cfg = load_config(a.config)
    if a.no_barbs:
        cfg["plot"]["wind_barbs"] = False
    if a.barb_spacing_km is not None:
        if not 1 <= a.barb_spacing_km <= 100:
            p.error("--barb-spacing-km must be between 1 and 100")
        cfg["plot"]["barb_spacing_km"] = a.barb_spacing_km
    _plot_any(cfg, a.zoom)


def all_steps():
    from .case_builder import build_case
    from .config import load_config
    from .runner import run_case
    cfg = load_config(_config_parser("Build, run and plot one case.").parse_args().config)
    build_case(cfg)
    summary = run_case(cfg)
    if cfg["wind"]["source"] in ("wofs", "schedule"):
        _plot_any(cfg, True)
    else:
        _plot_any(cfg, False)
        _plot_any(cfg, True)
    sys.exit(_exit_code(summary))


def wofs_info():
    from pathlib import Path
    from .wofs import series_info
    p = argparse.ArgumentParser(
        description="Describe a series of WoFS summary files. Given a run config (.yaml), also "
                    "checks that its fire domain is inside the WoFS domain (run ffkit-build first).")
    p.add_argument("source", help="directory of wofs_ALL_*.nc files, or a run config YAML")
    a = p.parse_args()
    domain = None
    if a.source.endswith((".yaml", ".yml")):
        from . import geo
        from .config import case_dir, load_config
        cfg = load_config(a.source)
        if cfg["wind"]["source"] != "wofs":
            p.error("that config does not use wind.source: wofs")
        src = cfg["wind"]["wofs_dir"]
        dj = case_dir(cfg) / "domain.json"
        domain = geo.load_domain(dj) if dj.exists() else geo.read_domain(cfg["landfire_tif"])
    else:
        src = a.source
    print(series_info(Path(src), domain))


def compare():
    import json
    p = argparse.ArgumentParser(description="Compare two run_summary.json files step by step.")
    p.add_argument("summary", help="your run, e.g. cases/example_25km/run_summary.json")
    p.add_argument("reference", help="e.g. examples/reference_output/run_summary.json")
    p.add_argument("--tol-pct", type=float, default=2.0, help="allowed burned-area difference (%%)")
    p.add_argument("--tol-km", type=float, default=0.2, help="allowed head-run difference (km)")
    a = p.parse_args()
    mine = {s["t_s"]: s for s in json.load(open(a.summary))["steps"]}
    ref = {s["t_s"]: s for s in json.load(open(a.reference))["steps"]}
    ok = set(mine) == set(ref)
    if not ok:
        print(f"different output times: yours {sorted(mine)} vs reference {sorted(ref)}")
    print(f"{'time':>6} {'area (ha)':>10} {'ref':>10} {'diff':>8} {'head (km)':>10} {'ref':>7} {'diff':>7}")
    for t in sorted(set(mine) & set(ref)):
        m, r = mine[t], ref[t]
        da = (m["area_ha"] / r["area_ha"] - 1) * 100
        dh = m["head_run_km"] - r["head_run_km"]
        flag = "" if abs(da) <= a.tol_pct and abs(dh) <= a.tol_km else "  <-- outside tolerance"
        ok &= not flag
        print(f"{t / 3600:5.1f}h {m['area_ha']:10.1f} {r['area_ha']:10.1f} {da:+7.2f}% "
              f"{m['head_run_km']:10.2f} {r['head_run_km']:7.2f} {dh:+7.2f}{flag}")
    print("MATCH (within tolerance)" if ok else "DIFFERENT (see docs/07_outputs.md, 'Comparing runs')")
    sys.exit(0 if ok else 1)
