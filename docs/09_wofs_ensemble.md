# 9. WoFS ensemble runs from a known perimeter

This chapter covers driving ForeFire with the **WoFS ensemble forecast**
(Warn-on-Forecast System) instead of one constant wind. The fire can start
from a **known perimeter** instead of a point. The kit then does one
ForeFire run per WoFS member (18, plus the ensemble mean). In each run the
10-m wind changes **in space** (across the fire domain) and **in time**
(every 5 min, as the forecast does). The result is a set of perimeters per
member and a map of the **probability** that each point has burned.

```bash
# put (or symlink) ONE forecast's summary files under data/wofs/
mkdir -p data/wofs && ln -s /path/to/wofs/files data/wofs/20260518_2300
# fuel + terrain for the area (here synthetic flat grass, no download)
ffkit-fetch --lat 38.5 --lon -96.5 --size-km 25 --tag flinthills_synthetic --synthetic 102
ffkit-wofs-info config/example_wofs_ensemble.yaml     # is the area inside the WoFS domain?
ffkit-all config/example_wofs_ensemble.yaml            # build + 19 runs + maps
```

If `wofs_dir` is a folder name made of digits and underscores, put it in
quotes (`wofs_dir: "20240227_2100"`): YAML otherwise reads it as a number.

The example config is `config/example_wofs_ensemble.yaml`. The WoFS files
themselves are not in the repository: they're large, and each forecast covers
a different region. Ask your advisor where to find them.

---

## What a WoFS summary file contains

Files are named `wofs_ALL_<step>_<initdate>_<initHHMM>_<validHHMM>.nc`, one
per 5-min forecast step. For example, `wofs_ALL_12_20260518_2300_0000.nc` is
step 12 (60 min) of the 23:00 UTC forecast, valid at 00:00 UTC **the next
day**. The kit takes each file's times from its **name**: the forecast start
date and time, and the valid clock time, rolled over to the next day after
midnight. The global attributes `init_time` / `valid_time`
(`YYYYMMDD_HHMMSS`, UTC) are only a cross-check, because some series label
every time after 00 UTC one day early
([issue 8](06_known_issues.md#issue-8-wofs-time-attributes-one-day-early-after-midnight)).
Files whose names don't follow this pattern fall back to the attributes.

The kit uses only these variables:

| variable | shape | units | note |
|---|---|---|---|
| `xlat`, `xlon` | (NY, NX) | degrees | cell centres of the 3 km Lambert grid. `xlon` is east-positive (negative in the US) even though its units say `degrees_west` |
| `u_10`, `v_10` | (ne, lat, lon) | **knots** | 10-m wind components for each of the `ne` (18) members; converted with 1 kt = 0.514444 m/s |

`ffkit-wofs-info <dir or config>` lists a series: how many files, the time
span, the members and the lat/lon box. Given a config, it also says whether
the fire domain (plus the wind-grid margin) is inside the WoFS domain.

---

## How the wind gets from WoFS into ForeFire

### Time: nearest file, switched half-way

At any moment of the run, each member's wind comes from the file whose valid
time is **nearest**. With files every 5 min, the wind changes 2.5 min after
each valid time, so the 23:05 file is used from 23:02:30 to 23:07:30
(`wofs.nearest_schedule`). Two rules cover the ends of the series:
- **Before the first file or after the last one,** the nearest file is
  held. If that hold exceeds `wind.max_hold_min` (15 min), a warning is
  printed, because the wind there is no longer a forecast for that time.
- **Files outside the run** are never read.

The wind does **not** blend smoothly between files. ForeFire's own
time-interpolating layers are buggy ([issue 7](06_known_issues.md#issue-7-time-varying-wind-layers-interpolate-wrongly)),
so the worker replaces a single-frame wind layer at each switch time. With
5-min files the steps are small.

### Space: nearest WoFS cell on a 1 km wind grid

`wofs.WindGrid` builds a regular grid in the domain's local frame. By
default it has 1 km spacing (`grid_dx_m`) and extends 3 km (`pad_m`) beyond
the fire domain on every side, so a 25 km domain gets a 31 × 31 grid. Each
grid point takes the value of the **nearest WoFS cell**: WoFS cell centres
are projected into the raster's map projection (UTM) and the closest one
wins. ForeFire then interpolates bilinearly between grid points at each
fire node.

- **Why the margin?** ForeFire returns NaN wind within half a grid cell of
  a layer's edge, and a NaN anywhere on the front ruins the run.
- **Why not hand ForeFire the 3 km WoFS grid directly?** The WoFS grid is
  rotated (Lambert) relative to UTM, and ForeFire layers must be aligned
  with the domain. The 1 km nearest-cell grid keeps the WoFS values exactly
  while lining up with ForeFire.
- **What if the domain isn't covered?** If any grid point is farther than
  one WoFS cell diagonal from every WoFS cell centre, the domain is
  (partly) outside the forecast, and the kit stops with an error.

### Members

`wind.members: []` with `include_mean: true` runs only the ensemble-mean
wind (one run): quick for comparing settings. Only the spread maps are made
then (no members or probability maps).

Members are numbered `m01`..`m18` in WoFS order (`ne` index 0..17). `mean`
is the vector mean of u and v over all members at each grid point and
time. It is **not** the mean of the members' fire runs. Each run is its own
OS process ([issue 3](06_known_issues.md#issue-3-two-forefire-objects-in-one-python-process-share-state)).
`run.max_workers` (default 4) of them run at once.

---

## Initial perimeter

`ignition.perimeter` is a polygon file in lon/lat.
- **Formats:** GeoJSON needs nothing extra. Shapefile, KML and GeoPackage
  are read with the `pyogrio` package, which is in `environment.yml`. A
  projected shapefile (e.g. UTM) is converted to lon/lat automatically.
- **Several polygons** (a MultiPolygon, or several features) become
  separate fire fronts.
- **Holes** (unburned islands) are dropped with a warning, so everything
  inside an outer ring starts as burned.

The perimeter's **valid time** sets the run start. It comes from
`ignition.valid_time_utc`, or else from a `valid_time` / `valid_at` /
`datetime` property in the file. The WoFS files are matched to that time.

How it's handed to ForeFire (`perimeter.py`):
1. lon/lat → local meters with the true map projection.
2. The ring is made **clockwise**. ForeFire's fire spreads to the right of
   the direction you walk along the ring, so a counter-clockwise ring burns
   *inward* and the fire shrinks (confirmed by testing).
3. The ring is resampled to about one point every `perimeterResolution`
   (10 m).
4. Each ring becomes ForeFire `FireFront` / `FireNode` commands
   (`perimeter.forefire_commands`).

Every vertex must be inside the fire domain, and you need room downwind for
the whole run ([issue 4](06_known_issues.md#issue-4-the-fire-reaches-the-domain-edge)).
To restart from an earlier ForeFire run's output, set
`ignition.forefire_output: true`, because those files use ForeFire's
approximate lon/lat.

---

## Outputs

Under `cases/<case_name>/`:

| file | contents |
|---|---|
| `ensemble_summary.json` | every member's status, wall clock, time-mean wind, peak domain-mean speed and per-step metrics; `main_run` (the run on the spread maps), and under `wofs` the WoFS schedule (which file is used from when) and the wind grid |
| `members/<name>/run_summary.json` | the same for one member, in the single-run format ([07_outputs.md](07_outputs.md)) |
| `members/<name>/output/perimeter_t*.geojson` | ForeFire's raw perimeters (approximate lon/lat) |
| `members/<name>/output/perimeters.geojson` | all steps in true lon/lat, for GIS |
| `members/<name>/wind_frames.npz` | the exact wind fields the run used: `t_s` (switch times), `U`, `V` (frames × ny × nx, m/s, row 0 = south), `extent`, `files` |
| `output/ensemble_t{H}h_members.png` | every member's perimeter (colours), the ensemble-mean-wind run (black), the initial perimeter (dashed) and ensemble-mean wind barbs (one about every `plot.barb_spacing_km`, default 10 km; `plot.wind_barbs: false` or `ffkit-plot --no-barbs` for none), over the fuels |
| `output/ensemble_t{H}h_spread.png` | the ensemble-mean-wind run only, its perimeter coloured by **local spread rate**: for every point, the distance to the previous output's perimeter divided by the time between them (black = not moving → red = fastest; `plot.spread_scale`, `plot.spread_max_kmh`) |
| `output/ensemble_mean_animation.gif` | with `plot.animation: true` (the default): the spread map at every output step, earlier hourly perimeters in grey |
| `output/ensemble_members_animation.gif`, `output/ensemble_probability_animation.gif` | the members and probability maps at every output step (not made for mean-wind-only runs). GIFs hold 256 colours: the member, spread, probability and reference colours are reserved exactly, the rest come from the first frame |
| `output/ensemble_t{H}h_probability.png` | probability of fire: the fraction of the 18 members whose perimeter contains each 100 m point; < 10 % unshaded |

Members whose run failed or timed out before a given time count as **no
fire** at that time in the probability map. The map title says how many
there were.

A `wind.source: schedule` run (one prescribed wind that changes in time,
[04_config_reference.md](04_config_reference.md#wind)) writes the same files
for its single run `members/run/`: `ensemble_summary.json` (with the
schedule under `wind_schedule`), `output/t{H}h_spread.png` and
`output/spread_animation.gif`. There are no members or probability maps.

### Scoring against an observed perimeter

```bash
python -m ffkit.score config/best_runs/ross_a0p*.yaml --target-acres 50000
```

compares each case's main run (the ensemble-mean-wind run, or the schedule
run) at the END of the run with its `plot.reference_perimeter`, and prints
and saves (`score.json`) the burned acres, the difference from the target
size, the share of the observed area burned, the share of the simulated
area inside the observed perimeter, and the Jaccard index (overlap / union).

---

### Map background

`plot.background: basemap` draws US Census layers instead of fuels: state and
county lines, towns (with names), interstates/US and state highways, lakes
and named streams, plus a scale bar and a locator map. Fetch them once per
area (they are cropped and saved under `data/basemap/<tag>/`):

```bash
python -m ffkit.basemap --landfire data/landfire_<tag>/landfire_aoi.tif --tag <tag>
```

If the Census server refuses a file (it sometimes answers with "Request
Rejected"), that file is skipped with a warning and the map simply lacks it.
`plot.reference_perimeter` (e.g. an observed final perimeter) is outlined on
every map.

## Example result (Flint Hills, synthetic grass)

> **Proof of concept only.** This example checks the plumbing: reading WoFS
> files, swapping the wind mid-run, running the ensemble and building the
> probability maps. Its fuels are synthetic (flat GR2 grass everywhere), and
> nothing here has been validated against a real fire. Don't use these
> numbers or maps as a fire forecast.

- **Setup:** `config/example_wofs_ensemble.yaml`, WoFS forecast initialised
  2026-05-18 23:00 UTC (25 files, 23:00–01:00), 25 km flat GR2 grass domain
  centred at 38.5 N, 96.5 W, 1.2 × 0.7 km ellipse perimeter (66 ha), 2 h run.
  In this forecast the wind at the site turns from southerly to
  west-northwesterly during the run.
- **Runs:** all 19 runs CLEAN, 13 s wall clock in total with 4 workers on
  an M-series Mac (1–3 s per run).
- **Final burned area (2 h):** 1,279–3,487 ha across members; the
  ensemble-mean-wind run gives 1,756 ha.
- **Head run (along each member's mean wind):** 2.9–5.3 km.

The fire follows the forecast wind turn. For the ensemble-mean-wind run,
the perimeter centroid moved:

| interval | centroid moved toward | mean wind blowing toward |
|---|---|---|
| 0–0.5 h | 352° (738 m) | 352° at 9.8 m/s |
| 0.5–1 h | 350° (761 m) | 351° at 9.0 m/s |
| 1–1.5 h | 41° (343 m) | 56° at 5.4 m/s |
| 1.5–2 h | 115° (713 m) | 107° at 8.5 m/s |

Checks made on this example, beyond the unit tests:
- the stored wind frames equal an independent nearest-cell lookup in the
  raw WoFS files to within 3e-7 m/s (float32 rounding);
- the probability map equals an independent per-point member count at 200
  random grid points.

The reference summary and maps are in `examples/reference_wofs_ensemble/`.

---

## Limitations

- **Piecewise-constant wind in time** (5-min steps), and nearest-cell in
  space at WoFS's 3 km resolution. There is no terrain downscaling of the
  wind.
- **Only the 10-m wind is used.** It's reduced to midflame wind by
  `windReductionFactor` (0.4) as for constant wind. WoFS temperature and
  humidity are **not** used for fuel moisture; that stays
  `fuel.dead_fuel_moisture`. A good student project would be to estimate it
  from WoFS `t_2`/`td_2`.
- **Stalled flanks never restart.** A fire node that slows to `minSpeed`
  is frozen for good, so a later wind shift won't revive it
  ([issue 7](06_known_issues.md#issue-7-time-varying-wind-layers-interpolate-wrongly)).
- **High winds still fail.** Strong convective gusts in some members can
  exceed the speeds where ForeFire fronts have collapsed or hung before
  ([issue 5](06_known_issues.md#issue-5-forefire-can-hang-forever)). Those
  members end as `FAILED`/`TIMEOUT`; the others are unaffected.
- **The run length is limited by the forecast length** (2 h for the
  example series); beyond it the last file's wind is held.
