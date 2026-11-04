"""
The process that actually runs ForeFire. Students normally never call this
directly -- `ffkit-run` (runner.py) launches it as a separate OS process.

Why a separate process? Two pyforefire.ForeFire() objects in one Python
process silently share/corrupt state (docs/06_known_issues.md, issue 3), and
ForeFire can occasionally hang forever (issue 5), which only a process-level
timeout can stop.

Usage:  python -m ffkit.worker <case_dir> [<request.json>]
Reads   <request.json>, default <case_dir>/run_request.json (written by runner.py)
Writes  <output_dir>/perimeter_tSSSSS.geojson  (one per output step;
        output_dir comes from the request, default <case_dir>/output)
Prints  one JSON line on stdout: {"status": ..., "wall_clock_s": ...}

Two kinds of wind (set by runner.py in the request):
  constant      "wind_u", "wind_v" (m/s)
  WoFS frames   "wind_frames": an .npz file (wofs.save_frames) holding a
                sequence of 2-D u/v fields and the time each one starts.
                The worker installs frame 0, then REPLACES the windU/windV
                layers at every later switch time (wofs.py explains why).
Two kinds of ignition:
  point         "ign_x", "ign_y" (local m)
  perimeter     "fronts_commands": FireFront/FireNode lines (perimeter.py)
"""
import json
import sys
import time
from pathlib import Path

import numpy as np
import pyforefire


def install_wind(ff, extent, U, V):
    """Register single-frame windU/windV layers covering `extent`.
    Registering a layer under an existing name replaces it, and Rothermel
    reads whatever layer is named windU/windV, sampled bilinearly at each
    fire node (docs/09_wofs_ensemble.md)."""
    for name, field in (("windU", U), ("windV", V)):
        ff.addScalarLayer("data", name, extent["x0"], extent["y0"], 0.0,
                          extent["width"], extent["height"], 0.0,
                          np.ascontiguousarray(field, dtype="f8")[None, None])


def main(case_dir, request_path=None):
    case_dir = Path(case_dir).resolve()
    request_path = Path(request_path) if request_path else case_dir / "run_request.json"
    req = json.loads(request_path.read_text())
    out_dir = Path(req.get("output_dir", case_dir / "output"))

    t0 = time.perf_counter()
    ff = pyforefire.ForeFire()
    # ForeFire builds input paths as caseDirectory/ForeFireDataDirectory/file
    # and caseDirectory defaults to the $PWD environment variable, NOT the
    # real working directory; if data.nc isn't found it segfaults. So set
    # caseDirectory explicitly (docs/06_known_issues.md, issue 6).
    ff.setString("caseDirectory", str(case_dir))
    ff.setString("ForeFireDataDirectory", ".")
    ff.setString("fuelsTableFile", "fuels.csv")
    ff.setString("propagationModel", "Rothermel")
    ff.setString("dumpMode", "geojson")
    for name, value in req["forefire"].items():
        ff.setDouble(name, float(value))

    frames = None
    if "wind_frames" in req:
        z = np.load(req["wind_frames"])
        frames = {"t_s": z["t_s"], "U": z["U"], "V": z["V"],
                  "extent": json.loads(str(z["extent"]))}
        u0, v0 = float(frames["U"][0].mean()), float(frames["V"][0].mean())
    else:
        u0, v0 = req["wind_u"], req["wind_v"]
    # Constant wind MUST be set as the plain windU/windV parameters, BEFORE
    # loadData: ForeFire copies them into constant wind layers once, when the
    # domain is built. The `trigger[wind;...]` command does nothing for this
    # setup (docs/06_known_issues.md, issue 1).
    ff.setDouble("windU", u0)
    ff.setDouble("windV", v0)

    ff.execute(f"loadData[data.nc;{req['start_time_utc']}]")
    if frames is not None:
        install_wind(ff, frames["extent"], frames["U"][0], frames["V"][0])

    if "fronts_commands" in req:
        for line in req["fronts_commands"]:
            ff.execute(line)
    else:
        # Ignite with LOCAL meters. `startFire[lonlat=...]` creates an empty
        # front (issue 2).
        ff.execute(f"startFire[loc=({req['ign_x']},{req['ign_y']},0);t=0]")

    # Events in time order: wind switches (after frame 0) and output steps.
    outputs = set(req["output_times_s"])
    switches = {} if frames is None else {float(t): k for k, t in enumerate(frames["t_s"]) if k > 0}
    events = sorted(set(outputs) | set(switches))

    status = "CLEAN"
    for t_event in events:
        ff.execute(f"goTo[t={t_event}]")
        if t_event in switches:
            k = switches[t_event]
            install_wind(ff, frames["extent"], frames["U"][k], frames["V"][k])
        if t_event not in outputs:
            continue
        t_target = int(t_event)
        outpath = out_dir / f"perimeter_t{t_target:05d}.geojson"
        ff.execute(f"print[{outpath}]")
        raw = outpath.read_text()
        if "nan" in raw.lower():
            status = f"FAILED@t={t_target}s(NaN)"
        elif not json.loads(raw)["features"]:
            status = f"FAILED@t={t_target}s(EMPTY)"
        if status != "CLEAN":
            # A collapsed front can make further goTo[] calls spin forever
            # (issue 5): stop immediately.
            break
    print(json.dumps({"status": status, "wall_clock_s": time.perf_counter() - t0}))


if __name__ == "__main__":
    main(*sys.argv[1:3])
