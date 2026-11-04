"""
Step 00: verify that ForeFire is installed AND that wind actually drives the
fire, using a tiny synthetic domain (no LANDFIRE data needed).

Setup: 3 x 3 km flat domain, uniform GR2 grass (FBFM40 code 102), wind
8 m/s FROM the west (270 deg), ignition 0.6 km from the west edge, 20 min.

Pass criteria (all must hold):
  - pyforefire imports, and the worker finishes with status CLEAN
  - the fire perimeter is non-empty
  - the perimeter centroid moved EAST of the ignition (dx > 0) and much more
    east than north/south (|dy| < 0.25 dx)

The last test catches the most dangerous failure: wind silently not being
applied (docs/06_known_issues.md, issue 1), in which case the fire grows as a
circle and its centroid stays at the ignition point.
"""
import json
import shutil
import subprocess
import sys

import numpy as np

from . import ROOT, fuels
from .config import DEFAULT_FOREFIRE
from .forefire_io import FiretoNC
from .runner import read_perimeter
from .wind import speed_dir_to_uv

SIZE_M = 3000.0
RES_M = 30.0
IGN = (600.0, 1500.0)
TIMES = [600, 1200]


def make_synthetic_case(case, size_m, window_s=3600, fuel_code=102):
    """Write data.nc + fuels.csv for a flat square domain of one fuel code
    (default GR2 grass) into `case`, and return a minimal domain dict
    (Lx, Ly, bbox_wsen) for reading ForeFire's output back. Also used by
    the tests."""
    (case / "output").mkdir(parents=True, exist_ok=True)
    # Approximate WGS84 box near the example area; only used for lon/lat output.
    lat0, lon0 = 35.1, -104.0
    dlat = size_m / 111320.0
    dlon = size_m / (111320.0 * np.cos(np.radians(lat0)))
    domain = {"Lx": size_m, "Ly": size_m, "bbox_wsen": [lon0, lat0, lon0 + dlon, lat0 + dlat]}
    n = int(size_m / RES_M)
    FiretoNC(str(case / "data.nc"),
             {"SWx": np.float32(0), "SWy": np.float32(0), "SWz": np.float32(0),
              "Lx": np.float32(size_m), "Ly": np.float32(size_m), "Lz": np.float32(0),
              "t0": np.float32(0), "Lt": np.float32(window_s),
              "BBoxWSEN": ",".join(str(v) for v in domain["bbox_wsen"])},
             {"date": "2026-05-17_22:00:00", "duration": np.int32(window_s),
              "refYear": np.int32(2026), "refDay": np.int32(137),
              "year": np.int32(2026), "month": np.int32(5), "day": np.int32(17)},
             np.full((n, n), fuel_code, dtype="i4"), elevation=np.zeros((n, n), dtype="f4"))
    fuels.write_case_fuel_table(case / "fuels.csv", 0.03)
    return domain


def run_check():
    try:
        import pyforefire  # noqa: F401
    except ImportError as exc:
        print(f"FAIL: cannot import pyforefire ({exc}). See docs/01_install_forefire_macos.md.")
        return False
    print("ok   pyforefire imports")

    case = ROOT / "cases" / "_install_check"
    shutil.rmtree(case, ignore_errors=True)
    domain = make_synthetic_case(case, SIZE_M)

    u, v = speed_dir_to_uv(8.0, 270.0)
    (case / "run_request.json").write_text(json.dumps({
        "wind_u": u, "wind_v": v, "ign_x": IGN[0], "ign_y": IGN[1],
        "start_time_utc": "2026-05-17T22:00:00Z", "output_times_s": TIMES,
        "forefire": DEFAULT_FOREFIRE}))

    try:
        proc = subprocess.run([sys.executable, "-m", "ffkit.worker", str(case)],
                              cwd=case, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        print("FAIL: ForeFire did not finish within 60 s")
        return False
    if proc.returncode != 0:
        print(f"FAIL: ForeFire worker crashed (exit code {proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
        return False
    status = json.loads(proc.stdout.strip().splitlines()[-1])["status"]
    if status != "CLEAN":
        print(f"FAIL: run status {status}")
        return False
    print(f"ok   ForeFire ran {TIMES[-1] // 60} simulated minutes (status CLEAN)")

    xy = read_perimeter(case / "output" / f"perimeter_t{TIMES[-1]:05d}.geojson", domain)
    if xy is None or len(xy) < 3:
        print("FAIL: final perimeter is empty")
        return False
    dx, dy = xy.mean(axis=0) - np.array(IGN)
    print(f"     perimeter centroid moved dx={dx:+.0f} m (east), dy={dy:+.0f} m (north)")
    if not (dx > 0 and abs(dy) < 0.25 * dx):
        print("FAIL: fire did not move downwind (east). Wind is probably not being applied.")
        return False
    print("ok   fire spread downwind (east) with a west wind")
    print("\nALL CHECKS PASSED -- ForeFire is installed and working.")
    shutil.rmtree(case, ignore_errors=True)
    return True
