"""
Step 03: run ForeFire for one case.

Three wind sources (config `wind.source`):
  constant  one run with one prescribed wind speed + direction (run_case)
  wofs      one run PER WoFS ENSEMBLE MEMBER with wind that changes in space
            and time, read from a series of WoFS summary files
            (run_ensemble; see wofs.py and docs/09_wofs_ensemble.md)
  schedule  one run with a prescribed wind that changes in time (an hourly
            list, the same everywhere), run the same way as a WoFS member
            (run_ensemble with a single run called "run")
Two ignition types (config `ignition`): a point (lat/lon or local x/y), or a
known perimeter polygon (perimeter.py).

What run_case does (constant wind):
  1. converts the config's wind (speed + direction FROM) into u/v (wind.py)
  2. converts the ignition (lat/lon or local x/y) to local meters (geo.py)
     and warns if the fire could reach the downwind domain edge
  3. writes cases/<case_name>/run_request.json and launches worker.py in a
     NEW OS process with a hard timeout (docs/06_known_issues.md, issues 3 + 5)
  4. reads the perimeter files back and writes run_summary.json with
     per-step burned area and spread distance, plus output/perimeters.geojson
     (all perimeters, correctly projected lon/lat, for GIS use)

Status values in run_summary.json:
  CLEAN               every requested output step finished
  FAILED@t=...(NaN)   front hit the domain edge / became invalid at that time
  FAILED@t=...(EMPTY) front collapsed to zero nodes at that time
  TIMEOUT             worker hung and was killed; steps already on disk are kept
"""
import json
import math
import subprocess
import sys
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import ROOT
from . import config as cfgmod
from . import geo
from . import perimeter as perim
from . import wofs
from .wind import schedule_frames, speed_dir_to_uv, uv_to_speed_dir

SCHEDULE_RUN = "run"      # the single run of a wind.source: schedule case


def output_times_s(cfg):
    step = int(cfg["run"]["output_interval_min"] * 60)
    n = int(round(cfg["run"]["duration_hr"] * 3600 / step))
    return [step * i for i in range(1, n + 1)]


def read_perimeter(path, domain):
    """Return the perimeter as an (n, 2) array of LOCAL meters, or None if the
    file is empty/invalid. ForeFire writes lon/lat; we invert its linear map.
    Only the first polygon ring is used (one connected fire)."""
    raw = path.read_text()
    if "nan" in raw.lower():
        return None
    d = json.loads(raw)
    if not d["features"]:
        return None
    ring = np.array(d["features"][0]["geometry"]["coordinates"][0][0])[:, :2]
    x, y = geo.forefire_lonlat_to_local(domain, ring[:, 0], ring[:, 1])
    return np.column_stack([x, y])


def polygon_area_m2(xy):
    """Shoelace formula."""
    x, y = xy[:, 0], xy[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def read_polygons(path, domain):
    """All fire polygons in a ForeFire perimeter file, in LOCAL meters:
    a list of polygons, each a list of rings ((n, 2) arrays; ring 0 is the
    outer edge, any further rings are unburned holes). None if the file is
    empty or invalid (NaN)."""
    raw = path.read_text()
    if "nan" in raw.lower():
        return None
    polys = []
    for feat in json.loads(raw)["features"]:
        for poly in perim._polygons_from_geometry(feat["geometry"]):
            rings = []
            for ring in poly:
                r = np.asarray(ring, dtype=float)[:, :2]
                x, y = geo.forefire_lonlat_to_local(domain, r[:, 0], r[:, 1])
                rings.append(np.column_stack([x, y]))
            polys.append(rings)
    return polys or None


def polygons_area_m2(polys):
    """(area inside the outer perimeters, area of unburned holes inside them), m2."""
    outer = sum(polygon_area_m2(rings[0]) for rings in polys)
    holes = sum(polygon_area_m2(h) for rings in polys for h in rings[1:])
    return outer, holes


def head_projection(xy, u, v):
    """Farthest advance of the points `xy` along the wind direction (u, v), m."""
    speed = math.hypot(u, v)
    if speed == 0:
        return float("nan")
    return float(np.max((xy[:, 0] * u + xy[:, 1] * v) / speed))


def step_metrics(polys, origin, u, v, start_xy):
    """Area inside the fire perimeter(s) (ha, unburned islands NOT
    subtracted, as in v0.1) and the area of those islands (ha); farthest
    perimeter point from `origin` (km); and head-fire run (km) = how far the
    leading edge has advanced in the direction (u, v), relative to the
    starting geometry `start_xy` (the ignition point, or the initial
    perimeter's vertices)."""
    allxy = np.vstack([r for rings in polys for r in rings[:1]])
    d = np.hypot(allxy[:, 0] - origin[0], allxy[:, 1] - origin[1])
    outer, holes = polygons_area_m2(polys)
    return {
        "area_ha": outer / 1e4,
        "unburned_islands_ha": holes / 1e4,
        "max_dist_km": float(np.max(d)) / 1000,
        "head_run_km": (head_projection(allxy, u, v) - head_projection(start_xy, u, v)) / 1000,
    }


def true_lonlat_feature(polys, domain, properties):
    """GeoJSON (Multi)Polygon of local-meter perimeters in TRUE lon/lat (via
    the raster's map projection). ForeFire's own GeoJSON uses a linear
    lon/lat stretch that is off by up to a few hundred meters (docs/07_outputs.md)."""
    out = []
    for rings in polys:
        gj_rings = []
        for xy in rings:
            lon, lat = geo.local_to_lonlat(domain, xy[:, 0], xy[:, 1])
            ring = [[round(float(a), 6), round(float(b), 6)] for a, b in zip(lon, lat)]
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            gj_rings.append(ring)
        out.append(gj_rings)
    geom = ({"type": "Polygon", "coordinates": out[0]} if len(out) == 1
            else {"type": "MultiPolygon", "coordinates": out})
    return {"type": "Feature", "properties": properties, "geometry": geom}


def write_gis_geojson(path, features):
    """All perimeters in one GIS-ready file (QGIS, ArcGIS, geopandas...)."""
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))


def _display_path(p):
    """Path relative to the repository root when inside it (keeps summaries
    free of machine-specific absolute paths)."""
    p = Path(p)
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        return str(p)


def prepare_ignition(cfg, domain):
    """Turn the config's ignition into what the worker needs.
    Returns a dict with: request (worker fields), origin (x, y) for the
    distance metric, start_xy (starting geometry for the head-run metric),
    fronts (perimeter rings or None), description (dict for run_summary),
    valid_time (perimeter observation time or None)."""
    ign = cfg["ignition"]
    if "perimeter" in ign:
        rings, file_time = perim.read_perimeter(ign["perimeter"])
        fronts = perim.to_fronts(rings, domain, cfg["forefire"]["perimeterResolution"],
                                 forefire_output=bool(ign.get("forefire_output", False)))
        cx, cy = perim.centroid(fronts)
        lon, lat = geo.local_to_lonlat(domain, cx, cy)
        return {
            "request": {"fronts_commands": perim.forefire_commands(fronts)},
            "origin": (cx, cy), "start_xy": np.vstack(fronts), "fronts": fronts,
            "valid_time": ign.get("valid_time_utc") or file_time,
            "description": {"type": "perimeter", "file": _display_path(ign["perimeter"]), "n_fronts": len(fronts),
                            "initial_area_ha": perim.total_area_m2(fronts) / 1e4,
                            "centroid_lon": lon, "centroid_lat": lat, "x_m": cx, "y_m": cy},
        }
    x, y, lon, lat = geo.resolve_ignition(cfg, domain)
    return {"request": {"ign_x": x, "ign_y": y}, "origin": (x, y),
            "start_xy": np.array([[x, y]]), "fronts": None, "valid_time": None,
            "description": {"type": "point", "lon": lon, "lat": lat, "x_m": x, "y_m": y}}


def start_time(cfg, ign):
    """Run start (UTC ISO string): run.start_time_utc if the config sets it,
    else the perimeter's valid time, else the default."""
    if ign["valid_time"] and not cfg["run"].get("start_time_explicit", False):
        t = wofs.parse_utc(ign["valid_time"])
    else:
        t = wofs.parse_utc(cfg["run"]["start_time_utc"])
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def run_worker(case, request_path, timeout):
    """Launch ONE ForeFire run in its own OS process (issues 3 + 5)."""
    try:
        proc = subprocess.run([sys.executable, "-m", "ffkit.worker", str(case), str(request_path)],
                              cwd=case, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"status": "TIMEOUT", "wall_clock_s": float(timeout)}
    if proc.returncode != 0:
        return {"status": f"CRASHED(exit {proc.returncode})", "wall_clock_s": float("nan"),
                "log": (proc.stdout[-2000:] + "\n" + proc.stderr[-2000:])}
    return json.loads([ln for ln in proc.stdout.splitlines() if ln.startswith("{")][-1])


def collect_steps(out_dir, times, domain, ign, u, v):
    """Read back the perimeter files that exist (stopping at the first
    missing/invalid one) -> (steps, GIS features)."""
    steps, features = [], []
    for t in times:
        path = out_dir / f"perimeter_t{t:05d}.geojson"
        if not path.exists():
            break
        polys = read_polygons(path, domain)
        if polys is None:
            break
        metrics = {"t_s": t, **step_metrics(polys, ign["origin"], u, v, ign["start_xy"])}
        steps.append(metrics)
        features.append(true_lonlat_feature(polys, domain, metrics))
    return steps, features


def _clear_outputs(out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("perimeter_t*.geojson"):
        old.unlink()


def _edge_warning(cfg, domain, ign, u, v):
    if ign["fronts"] is None:
        return geo.edge_clearance_warning(domain, *ign["origin"], u, v, cfg["run"]["duration_hr"])
    # perimeter: distance from the nearest perimeter vertex to the edge
    dist_km = perim.nearest_edge_m(ign["fronts"], domain) / 1000
    reach_km = geo.SPREAD_KMH_PER_MS * math.hypot(u, v) * cfg["run"]["duration_hr"]
    if dist_km < reach_km:
        return (f"the initial perimeter is {dist_km:.1f} km from the domain edge, but the fire may "
                f"travel up to ~{reach_km:.1f} km in {cfg['run']['duration_hr']:g} h at this wind. "
                "If the front reaches the edge the run fails (docs/06_known_issues.md, issue 4).")
    return None


def run_case(cfg):
    """Constant wind -> one run. WoFS or schedule wind -> run_ensemble()."""
    if cfg["wind"]["source"] in ("wofs", "schedule"):
        return run_ensemble(cfg)
    case = cfgmod.case_dir(cfg)
    if not (case / "data.nc").exists():
        raise FileNotFoundError(f"{case}/data.nc not found -- run `ffkit-build` first")
    domain = geo.load_domain(case / "domain.json")

    speed, direction = cfg["wind"]["speed_ms"], cfg["wind"]["direction_deg"]
    u, v = speed_dir_to_uv(speed, direction)
    ign = prepare_ignition(cfg, domain)
    msg = _edge_warning(cfg, domain, ign, u, v)
    if msg:
        warnings.warn(msg)

    times = output_times_s(cfg)
    out_dir = case / "output"
    _clear_outputs(out_dir)
    t_start = start_time(cfg, ign)
    request = {
        "wind_u": u, "wind_v": v, **ign["request"],
        "start_time_utc": t_start,
        "output_times_s": times,
        "forefire": cfg["forefire"],
    }
    (case / "run_request.json").write_text(json.dumps(request, indent=2))

    d = ign["description"]
    where = (f"ignition lon={d['lon']:.5f} lat={d['lat']:.5f} (local x={d['x_m']:.0f} m, "
             f"y={d['y_m']:.0f} m)" if d["type"] == "point" else
             f"initial perimeter {d['initial_area_ha']:.1f} ha in {d['n_fronts']} part(s)")
    print(f"running {cfg['case_name']}: wind {speed:g} m/s from {direction:g} deg "
          f"(u={u:.3f}, v={v:.3f}), {where}, {cfg['run']['duration_hr']:g} h")
    result = run_worker(case, case / "run_request.json", cfg["run"]["timeout_s"])
    if result["status"].startswith("CRASHED"):
        raise RuntimeError(f"ForeFire worker crashed:\n{result['log']}")

    steps, features = collect_steps(out_dir, times, domain, ign, u, v)
    write_gis_geojson(out_dir / "perimeters.geojson", features)

    summary = {
        "case_name": cfg["case_name"],
        "status": result["status"],
        "wall_clock_s": result["wall_clock_s"],
        "start_time_utc": t_start,
        "wind": {"source": "constant", "speed_ms": speed, "direction_deg": direction,
                 "u_ms": u, "v_ms": v},
        "ignition": d,
        "dead_fuel_moisture": cfg["fuel"].get("dead_fuel_moisture"),
        "nonburnable_fill": cfg["fuel"].get("nonburnable_fill"),
        "spread_factors": cfg["fuel"].get("spread_factors"),
        "forefire": cfg["forefire"],
        "steps": steps,
    }
    (case / "run_summary.json").write_text(json.dumps(summary, indent=2))

    print(f"status: {summary['status']}   wall clock: {summary['wall_clock_s']:.1f} s")
    print(f"{'time':>8} {'area (ha)':>11} {'head run (km)':>14}")
    for s in steps:
        print(f"{s['t_s'] / 3600:7.2f}h {s['area_ha']:11.1f} {s['head_run_km']:14.2f}")
    print(f"wrote {case / 'run_summary.json'}")
    return summary


def prepare_wofs_frames(cfg, domain, t_start):
    """Index the WoFS files, decide which file is active when, build the
    wind grid and read every member's frames. Returns (series, schedule,
    grid, names, frames)."""
    w = cfg["wind"]
    series = wofs.index_series(w["wofs_dir"])
    t0 = wofs.parse_utc(t_start)
    offsets = [(s["valid"] - t0).total_seconds() for s in series]
    duration_s = cfg["run"]["duration_hr"] * 3600
    schedule = wofs.nearest_schedule(offsets, duration_s, w["max_hold_min"] * 60)
    grid = wofs.WindGrid(domain, series[0]["path"], w["grid_dx_m"], w["pad_m"])
    names = wofs.member_names(wofs.n_members(series[0]["path"]), w["members"], w["include_mean"])
    frames = wofs.build_member_frames(series, schedule, grid, names)
    return series, schedule, grid, names, frames


def prepare_schedule_frames(cfg, domain):
    """wind.source: schedule -> (grid, names, frames) for the single run:
    one uniform frame every 5 min (wind.schedule_frames)."""
    w = cfg["wind"]
    grid = wofs.Grid(domain, w["grid_dx_m"], w["pad_m"])
    frames = schedule_frames(w["schedule"], cfg["run"]["duration_hr"] * 3600, grid.extent())
    return grid, [SCHEDULE_RUN], {SCHEDULE_RUN: frames}


def run_ensemble(cfg):
    """One ForeFire run per WoFS member (each in its own OS process), with
    wind that changes in space and time; or, for wind.source: schedule, ONE
    run called "run" with the scheduled wind. Writes, under cases/<case_name>/:
        members/<name>/output/perimeter_t*.geojson, perimeters.geojson
        members/<name>/run_summary.json
        ensemble_summary.json   (all runs, plus where the wind came from)"""
    case = cfgmod.case_dir(cfg)
    if not (case / "data.nc").exists():
        raise FileNotFoundError(f"{case}/data.nc not found -- run `ffkit-build` first")
    domain = geo.load_domain(case / "domain.json")
    ign = prepare_ignition(cfg, domain)
    t_start = start_time(cfg, ign)
    duration_s = cfg["run"]["duration_hr"] * 3600
    times = output_times_s(cfg)
    source = cfg["wind"]["source"]
    if source == "wofs":
        series, schedule, grid, names, frames = prepare_wofs_frames(cfg, domain, t_start)
        schedule_info = [{"from_t_s": t, "file": Path(series[k]["path"]).name,
                          "valid_utc": series[k]["valid"].strftime("%Y-%m-%dT%H:%M:%SZ")}
                         for t, k in schedule]
        wind_info = {"wofs": {"dir": _display_path(cfg["wind"]["wofs_dir"]),
                              "schedule": schedule_info, "grid": grid.extent()}}
        where = (f"{len(schedule)} wind frames from {schedule_info[0]['file']} .. "
                 f"{schedule_info[-1]['file']}")
    else:
        grid, names, frames = prepare_schedule_frames(cfg, domain)
        wind_info = {"wind_schedule": {"schedule": cfg["wind"]["schedule"],
                                       "blend": cfg["wind"].get("blend"), "grid": grid.extent()}}
        where = (f"{len(frames[SCHEDULE_RUN]['t_s'])} uniform wind frames from a "
                 f"{len(cfg['wind']['schedule'])}-entry schedule")
    print(f"{cfg['case_name']}: {len(names)} run(s) ({', '.join(names)}), start {t_start}, "
          f"{cfg['run']['duration_hr']:g} h, {where}, wind grid {grid.nx} x {grid.ny} at {grid.dx:g} m")

    jobs, risky = [], []
    for name in names:
        mdir = case / "members" / name
        out_dir = mdir / "output"
        _clear_outputs(out_dir)
        wofs.save_frames(mdir / "wind_frames.npz", frames[name], grid)
        u, v = wofs.frame_mean_wind(frames[name], duration_s)
        peak = float(np.max(np.hypot(frames[name]["U"], frames[name]["V"]).mean(axis=(1, 2))))
        # wind direction changes during the run, so for the edge check use the
        # time-mean wind direction with the PEAK domain-mean speed
        su, sv = (u * peak / math.hypot(u, v), v * peak / math.hypot(u, v)) if math.hypot(u, v) else (peak, 0.0)
        if _edge_warning(cfg, domain, ign, su, sv):
            risky.append(name)
        request = {"wind_frames": str(mdir / "wind_frames.npz"), **ign["request"],
                   "start_time_utc": t_start, "output_times_s": times,
                   "output_dir": str(out_dir), "forefire": cfg["forefire"]}
        (mdir / "run_request.json").write_text(json.dumps(request, indent=2))
        jobs.append((name, mdir, out_dir, u, v, peak))
    if risky:
        warnings.warn(f"members {', '.join(risky)} may reach the domain edge (fire could travel "
                      f"~{geo.SPREAD_KMH_PER_MS:.2f} km/h per m/s of wind); those runs may FAIL")

    def _one(job):
        name, mdir, out_dir, u, v, peak = job
        return job, run_worker(case, mdir / "run_request.json", cfg["run"]["timeout_s"])

    with ThreadPoolExecutor(max_workers=int(cfg["run"]["max_workers"])) as pool:
        results = list(pool.map(_one, jobs))

    members = []
    for (name, mdir, out_dir, u, v, peak), result in results:
        steps, features = collect_steps(out_dir, times, domain, ign, u, v)
        write_gis_geojson(out_dir / "perimeters.geojson", features)
        spd, drn = uv_to_speed_dir(u, v)
        rec = {"member": name, "status": result["status"], "wall_clock_s": result["wall_clock_s"],
               "mean_wind": {"u_ms": u, "v_ms": v, "speed_ms": spd, "direction_deg": drn},
               "peak_domain_mean_speed_ms": peak, "steps": steps}
        if "log" in result:
            rec["log"] = result["log"]
        members.append(rec)
        (mdir / "run_summary.json").write_text(json.dumps(
            {"case_name": f"{cfg['case_name']}/{name}", "start_time_utc": t_start,
             "ignition": ign["description"], "forefire": cfg["forefire"],
             "wind": {"source": source, **rec["mean_wind"]}, **rec}, indent=2))

    summary = {
        "case_name": cfg["case_name"], "start_time_utc": t_start,
        "duration_hr": cfg["run"]["duration_hr"], "ignition": ign["description"],
        "wind_source": source, "main_run": "mean" if source == "wofs" else SCHEDULE_RUN,
        **wind_info,
        "dead_fuel_moisture": cfg["fuel"].get("dead_fuel_moisture"),
        "nonburnable_fill": cfg["fuel"].get("nonburnable_fill"),
        "spread_factors": cfg["fuel"].get("spread_factors"),
        "forefire": cfg["forefire"], "members": members,
    }
    (case / "ensemble_summary.json").write_text(json.dumps(summary, indent=2))

    print(f"{'member':>7} {'status':>22} {'wall (s)':>9} {'mean wind':>14} {'final ha':>9} {'head km':>8}")
    for m in members:
        last = m["steps"][-1] if m["steps"] else {"area_ha": float("nan"), "head_run_km": float("nan"), "t_s": 0}
        w = m["mean_wind"]
        print(f"{m['member']:>7} {m['status']:>22} {m['wall_clock_s']:9.1f} "
              f"{w['speed_ms']:5.1f} m/s {w['direction_deg']:3.0f}d {last['area_ha']:9.1f} "
              f"{last['head_run_km']:8.2f}")
    n_clean = sum(m["status"] == "CLEAN" for m in members)
    print(f"{n_clean}/{len(members)} runs CLEAN; wrote {case / 'ensemble_summary.json'}")
    return summary
