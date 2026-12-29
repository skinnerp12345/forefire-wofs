"""
Step 02: turn a LANDFIRE GeoTIFF into a ForeFire "case" folder.

Input : config -> landfire_tif (8-band LANDFIRE LFPS GeoTIFF, projected CRS)
Output: cases/<case_name>/
          data.nc      ForeFire landscape (fuel + altitude grids, domain box)
          fuels.csv    fuel properties (copy of the master table, Md override)
          domain.json  domain geometry used later by the run + plot steps

LANDFIRE band order (as requested by ffkit-fetch and in the bundled example):
    1 Elev  2 SlpD  3 Asp  4 FBFM40  5 CC  6 CH  7 CBH  8 CBD
Only Elev (altitude, m) and FBFM40 (fuel model code) are used by ForeFire here.
"""
from datetime import datetime

import numpy as np
import rasterio

from . import config as cfgmod
from .perimeter import read_perimeter
from . import fuels, geo
from .forefire_io import FiretoNC

ELEV_BAND = 1
FBFM40_BAND = 4


def parse_utc(s):
    """'2026-05-17T22:00:00Z' -> aware datetime."""
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def run_start_time_utc(cfg):
    """run.start_time_utc, unless the run starts from a perimeter whose valid
    time is known and the config does not set run.start_time_utc itself."""
    ign = cfg["ignition"]
    if "perimeter" in ign and not cfg["run"].get("start_time_explicit", False):
        valid = ign.get("valid_time_utc") or read_perimeter(ign["perimeter"])[1]
        if valid:
            return str(valid)
    return cfg["run"]["start_time_utc"]


def build_case(cfg):
    """Build the case folder for `cfg`. Returns the case folder path."""
    out = cfgmod.case_dir(cfg)
    out.mkdir(parents=True, exist_ok=True)
    tif = cfg["landfire_tif"]

    with rasterio.open(tif) as src:
        if src.count < FBFM40_BAND:
            raise ValueError(f"{tif} has {src.count} bands; expected the 8-band LANDFIRE layout")
        if src.crs is None or not src.crs.is_projected:
            raise ValueError(f"{tif} must be in a projected (meters) CRS such as UTM, got {src.crs}")
        elev = src.read(ELEV_BAND).astype("f4")
        fbfm40 = src.read(FBFM40_BAND).astype("i4")
        nodata = src.nodata

    # Missing-data cells (LANDFIRE uses -9999, e.g. outside its coverage)
    # would reach ForeFire as a 9 km cliff (elevation) or an unknown fuel.
    if nodata is not None:
        for label, band in (("elevation (band 1)", elev), ("FBFM40 fuel (band 4)", fbfm40)):
            bad = band == nodata
            if bad.any():
                rows, cols = np.nonzero(bad)
                raise ValueError(
                    f"{tif}: {bad.sum()} cells of {label} are missing (nodata={nodata:g}), "
                    f"rows {rows.min()}-{rows.max()}, columns {cols.min()}-{cols.max()} "
                    "(row 0 = north). Choose an area fully inside LANDFIRE coverage.")

    # Rasters store row 0 = NORTH edge; ForeFire's grid has row 0 = SOUTH edge
    # (matching SWx, SWy = 0, 0 at the south-west corner). Flip once, here.
    elev = np.flipud(elev)
    fbfm40 = np.flipud(fbfm40)

    domain = geo.read_domain(tif)

    # Optional: replace roads/farmland/etc. in THIS case's fuel grid only.
    fill_report, slowed = [], {}
    if cfg["fuel"].get("nonburnable_fill"):
        fbfm40, fill_report, slowed = fuels.apply_nonburnable_fill(
            fbfm40, cfg["fuel"]["nonburnable_fill"], domain["res_m"][0])

    codes = sorted(int(c) for c in np.unique(fbfm40))
    fuels.check_codes(fuels.base_codes(codes, slowed))

    W, S, E, N = domain["bbox_wsen"]
    start = parse_utc(run_start_time_utc(cfg))
    # Simulation window: the requested run plus one hour of slack.
    window_s = int(cfg["run"]["duration_hr"] * 3600) + 3600

    # SWx = SWy = 0 is REQUIRED: ForeFire's lon/lat conversion does not
    # subtract the origin (docs/06_known_issues.md, "Coordinate frame").
    domain_props = {
        "SWx": np.float32(0.0), "SWy": np.float32(0.0), "SWz": np.float32(0),
        "Lx": np.float32(domain["Lx"]), "Ly": np.float32(domain["Ly"]), "Lz": np.float32(0),
        "t0": np.float32(0), "Lt": np.float32(window_s),
        "BBoxWSEN": f"{W},{S},{E},{N}",
    }
    param_props = {
        "date": start.strftime("%Y-%m-%d_%H:%M:%S"),
        "duration": np.int32(window_s),
        "refYear": np.int32(start.year), "refDay": np.int32(start.timetuple().tm_yday),
        "year": np.int32(start.year), "month": np.int32(start.month), "day": np.int32(start.day),
    }
    FiretoNC(str(out / "data.nc"), domain_props, param_props, fbfm40, elevation=elev)
    fuels.write_case_fuel_table(out / "fuels.csv", cfg["fuel"].get("dead_fuel_moisture"),
                                spread_factors=cfg["fuel"].get("spread_factors"), slowed=slowed)

    domain["fuel_codes"] = codes
    domain["nonburnable_fill"] = fill_report
    domain["slowed_fuels"] = {str(c): list(v) for c, v in slowed.items()}
    geo.save_domain(domain, out / "domain.json")

    print(f"built case {out}")
    print(f"  domain {domain['Lx'] / 1000:.2f} x {domain['Ly'] / 1000:.2f} km, "
          f"grid {domain['shape'][0]} x {domain['shape'][1]} cells @ {domain['res_m'][0]:g} m")
    print(f"  WGS84 box W={W:.5f} S={S:.5f} E={E:.5f} N={N:.5f}")
    print(f"  fuel codes present: {codes}")
    for r in fill_report:
        width = f" narrower than {r['max_width_m']} m" if r.get("max_width_m") else ""
        slow = (f", spread x{r['spread_factor']:g}" if r.get("spread_factor") not in (None, 1) else "")
        print(f"  nonburnable_fill: codes {r['codes']}{width} -> {r['fill']}{slow}: "
              f"{r['cells_replaced']} cells replaced, {r['cells_unfilled']} left unchanged")
    for code, f in (cfg["fuel"].get("spread_factors") or {}).items():
        print(f"  spread_factors: fuel {code} spreads at x{f:g} everywhere")
    return out
