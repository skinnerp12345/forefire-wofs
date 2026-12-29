"""End-to-end ForeFire smoke test (same as `ffkit-check`). Skipped if
pyforefire is not installed, e.g. in CI."""
import pytest

pytest.importorskip("pyforefire")


def test_install_check():
    from ffkit.check import run_check
    assert run_check()


# ---- time/space-varying wind and perimeter initialisation (v0.2) --------
import json
import subprocess
import sys

import numpy as np

SIZE = 6000.0


def _run(case, request):
    (case / "req.json").write_text(json.dumps(request))
    proc = subprocess.run([sys.executable, "-m", "ffkit.worker", str(case), str(case / "req.json")],
                          cwd=case, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])["status"]


def _frames(case, fields, t_s, dx=1000.0, pad=3000.0):
    """fields: list of (U, V) callables of (X, Y) local m -> m/s."""
    n = int((SIZE + 2 * pad) / dx)
    xc = -pad + (np.arange(n) + 0.5) * dx
    X, Y = np.meshgrid(xc, xc)
    ext = {"x0": -pad, "y0": -pad, "width": n * dx, "height": n * dx, "nx": n, "ny": n, "dx": dx}
    np.savez(case / "frames.npz", t_s=np.array(t_s, float),
             U=np.array([f[0](X, Y) for f in fields]), V=np.array([f[1](X, Y) for f in fields]),
             extent=json.dumps(ext), files=json.dumps(["synthetic"] * len(fields)))
    return str(case / "frames.npz")


def _centroid(case, domain, t):
    from ffkit.runner import read_polygons
    polys = read_polygons(case / "output" / f"perimeter_t{t:05d}.geojson", domain)
    return polys[0][0].mean(axis=0)


BASE = {"start_time_utc": "2026-05-17T22:00:00Z",
        "forefire": {"perimeterResolution": 10, "spatialIncrement": 3,
                     "propagationSpeedAdjustmentFactor": 0.6, "windReductionFactor": 0.4,
                     "minSpeed": 0.009}}


def test_uniform_wind_layer_equals_constant_wind(tmp_path):
    """A uniform single-frame wind layer must give byte-identical output to the
    plain windU/windV parameters (the v0.1 method)."""
    from ffkit.check import make_synthetic_case
    case = tmp_path / "c"
    make_synthetic_case(case, SIZE, window_s=7200)
    req = {**BASE, "ign_x": 1000.0, "ign_y": 3000.0, "output_times_s": [1200]}
    assert _run(case, {**req, "wind_u": 8.0, "wind_v": 0.0}) == "CLEAN"
    a = (case / "output" / "perimeter_t01200.geojson").read_bytes()
    frames = _frames(case, [(lambda X, Y: 8.0 + 0 * X, lambda X, Y: 0 * X)], [0.0])
    assert _run(case, {**req, "wind_frames": frames}) == "CLEAN"
    assert (case / "output" / "perimeter_t01200.geojson").read_bytes() == a


def test_wind_switch_mid_run_turns_the_fire(tmp_path):
    """West wind for 20 min, then south wind: the fire must first move east,
    then north."""
    from ffkit.check import make_synthetic_case
    case = tmp_path / "c"
    dom = make_synthetic_case(case, SIZE, window_s=7200)
    frames = _frames(case, [(lambda X, Y: 8.0 + 0 * X, lambda X, Y: 0 * X),
                            (lambda X, Y: 0 * X, lambda X, Y: 8.0 + 0 * X)], [0.0, 1200.0])
    status = _run(case, {**BASE, "ign_x": 2000.0, "ign_y": 2000.0, "wind_frames": frames,
                         "output_times_s": [1200, 2400]})
    assert status == "CLEAN"
    c0, c1, c2 = np.array([2000.0, 2000.0]), _centroid(case, dom, 1200), _centroid(case, dom, 2400)
    d1, d2 = c1 - c0, c2 - c1
    assert d1[0] > 0 and abs(d1[1]) < 0.25 * d1[0]          # first leg: east
    assert d2[1] > 0 and abs(d2[0]) < 0.25 * d2[1]          # second leg: north


def test_spatially_varying_wind_is_used(tmp_path):
    """Wind 2 m/s in the south half, 10 m/s in the north half: a fire in the
    north half must outrun an identical fire in the south half."""
    from ffkit.check import make_synthetic_case
    case = tmp_path / "c"
    dom = make_synthetic_case(case, SIZE, window_s=7200)
    frames = _frames(case, [(lambda X, Y: np.where(Y < SIZE / 2, 2.0, 10.0), lambda X, Y: 0 * X)], [0.0])
    runs = {}
    for name, y in (("south", 1000.0), ("north", 5000.0)):
        assert _run(case, {**BASE, "ign_x": 1000.0, "ign_y": y, "wind_frames": frames,
                           "output_times_s": [1200]}) == "CLEAN"
        runs[name] = _centroid(case, dom, 1200)[0] - 1000.0
    assert runs["north"] > 2 * runs["south"] > 0


def test_perimeter_start_grows_outward(tmp_path):
    """A 500 m circle with no wind grows (also when given counter-clockwise,
    because to_fronts makes it clockwise)."""
    from ffkit import perimeter as perim
    from ffkit.check import make_synthetic_case
    from ffkit.runner import polygon_area_m2, read_polygons
    case = tmp_path / "c"
    dom = make_synthetic_case(case, SIZE, window_s=7200)
    a = np.linspace(0, 2 * np.pi, 60, endpoint=False)
    ccw = np.column_stack([3000 + 500 * np.cos(a), 3000 + 500 * np.sin(a)])
    # to_fronts expects lon/lat; feed ForeFire-linear lon/lat so the round trip is exact
    W, S, E, N = dom["bbox_wsen"]
    ring = np.column_stack([W + ccw[:, 0] * (E - W) / SIZE, S + ccw[:, 1] * (N - S) / SIZE])
    fronts = perim.to_fronts([ring], dom, 10, forefire_output=True)
    status = _run(case, {**BASE, "wind_u": 0.0, "wind_v": 0.0, "output_times_s": [1800],
                         "fronts_commands": perim.forefire_commands(fronts)})
    assert status == "CLEAN"
    xy = read_polygons(case / "output" / "perimeter_t01800.geojson", dom)[0][0]
    r = np.hypot(xy[:, 0] - 3000, xy[:, 1] - 3000)
    assert polygon_area_m2(xy) > np.pi * 500 ** 2 * 1.05
    assert r.max() / r.min() < 1.15


def test_spread_factor_slows_the_fire(tmp_path, monkeypatch):
    """A flat area of farmland turned into GR2 grass at full speed vs at 0.25x:
    the head must run about 4x less far (Rothermel spread ~ DeltaH)."""
    import yaml

    from ffkit import config, landfire
    from ffkit.case_builder import build_case
    from ffkit.runner import run_case

    monkeypatch.setattr(landfire, "ROOT", tmp_path)
    tif = landfire.synthetic(35.0, -101.0, 6, "farm", fuel_code=93)
    heads = {}
    for f in (1.0, 0.25):
        name = f"farm_{f:g}".replace(".", "p")
        p = tmp_path / f"{name}.yaml"
        p.write_text(yaml.safe_dump({
            "case_name": name, "landfire_tif": str(tif),
            "ignition": {"x_m": 1500, "y_m": 3000}, "wind": {"speed_ms": 6, "direction_deg": 270},
            "run": {"duration_hr": 0.5, "output_interval_min": 30},
            "fuel": {"nonburnable_fill": [{"codes": [93], "fill": 102, "spread_factor": f}]}}))
        monkeypatch.setattr(config, "case_dir", lambda cfg: tmp_path / cfg["case_name"])
        cfg = config.load_config(p)
        build_case(cfg)
        s = run_case(cfg)
        assert s["status"] == "CLEAN"
        heads[f] = s["steps"][-1]["head_run_km"]
    assert 0.15 < heads[0.25] / heads[1.0] < 0.4


def test_schedule_wind_run_plot_and_score(tmp_path, monkeypatch):
    """wind.source: schedule -> one run called "run", driven by uniform frames
    that turn from a west wind to a south wind; plotted as a spread map + GIF
    and scored against a reference perimeter."""
    import yaml

    from ffkit import config, geo, landfire
    from ffkit.case_builder import build_case
    from ffkit.plotting import plot_ensemble
    from ffkit.runner import run_case
    from ffkit.score import score_case

    monkeypatch.setattr(landfire, "ROOT", tmp_path)
    monkeypatch.setattr(config, "case_dir", lambda cfg: tmp_path / cfg["case_name"])
    tif = landfire.synthetic(35.0, -101.0, 8, "grass", fuel_code=102)
    p = tmp_path / "sched.yaml"
    p.write_text(yaml.safe_dump({
        "case_name": "sched", "landfire_tif": str(tif), "ignition": {"x_m": 3000, "y_m": 3000},
        "wind": {"source": "schedule", "schedule": [
            {"t_hr": 0.25, "speed_ms": 6, "direction_deg": 270},
            {"t_hr": 0.5, "speed_ms": 6, "direction_deg": 180}]},
        "run": {"duration_hr": 1, "output_interval_min": 15},
        "plot": {"title": "Schedule test", "subtitle": "west wind turning to south"}}))
    cfg = config.load_config(p)
    build_case(cfg)
    s = run_case(cfg)
    assert s["main_run"] == "run" and [m["member"] for m in s["members"]] == ["run"]
    run = s["members"][0]
    assert run["status"] == "CLEAN" and len(run["steps"]) == 4

    case = tmp_path / "sched"
    domain = geo.load_domain(case / "domain.json")
    from ffkit.runner import read_polygons
    xy = read_polygons(case / "members" / "run" / "output" / "perimeter_t03600.geojson", domain)[0][0]
    assert xy[:, 0].max() - 3000 > 300 and xy[:, 1].max() - 3000 > 300   # pushed east, then north

    # reference: a 2 x 2 km square around the ignition
    sq = np.array([[2000, 2000], [4000, 2000], [4000, 4000], [2000, 4000], [2000, 2000]], float)
    lon, lat = geo.local_to_lonlat(domain, sq[:, 0], sq[:, 1])
    ref = tmp_path / "ref.geojson"
    ref.write_text(json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {},
                   "geometry": {"type": "Polygon", "coordinates": [[[a, b] for a, b in zip(lon, lat)]]}}]}))
    cfg["plot"]["reference_perimeter"] = str(ref)
    written = plot_ensemble(cfg)
    names = {w.name for w in written}
    assert "spread_animation.gif" in names and "t1h_spread.png" in names
    sc = score_case(cfg, target_acres=500)
    assert 0 < sc["jaccard"] <= 1 and (case / "score.json").exists()
