# 3. Workflow, step by step

Every command takes a **config file** (see
[04_config_reference.md](04_config_reference.md)) and works from any folder.
Paths inside the config are relative to the repository root. Make sure your
environment is active first: `conda activate ffkit`.

```
            (optional)
config ──► 1 ffkit-fetch ──► data/landfire_<tag>/landfire_aoi.tif
   │                                   │
   └──────────────► 2 ffkit-build ◄────┘ ──► cases/<case_name>/data.nc, fuels.csv, domain.json
                         │
                    3 ffkit-run  ──► cases/<case_name>/output/perimeter_t*.geojson
                         │                                  run_summary.json
                    4 ffkit-plot ──► cases/<case_name>/output/fire_map.png
```

`ffkit-all CONFIG` runs steps 2–4 in one go. The steps below are described
one at a time so you know what each produces.

---

## Step 0: make your own config

```bash
cp config/example_run.yaml config/my_run.yaml
```

At minimum, change:
- `case_name`, so you don't overwrite the example;
- `ignition`, a lat/lon inside the LANDFIRE area;
- `wind`, the speed (m/s) and the direction it blows FROM.

The bundled area covers **34.99–35.22 °N, 104.17–103.89 °W**. An ignition
outside that box is rejected with a clear error.

**Choosing an ignition point:** put it **upwind** of the domain centre,
leaving room for the fire to run. If the fire reaches the downwind edge, the
run fails (see [issue 4](06_known_issues.md#issue-4-the-fire-reaches-the-domain-edge)).
`ffkit-run` warns you if your choice looks too close.

## Step 1 (optional): get LANDFIRE data for a new area

Skip this if you're using the bundled example area.

```bash
ffkit-fetch --lat 35.10 --lon -104.03 --size-km 25 --email you@university.edu --tag nm25
```

| argument | meaning |
|---|---|
| `--lat`, `--lon` | centre of the area (west longitudes are negative) |
| `--size-km` | side of a square area. 25 km suits 5-h runs in grass at ≤ 12 m/s winds |
| `--width-km`, `--height-km` | instead of `--size-km`: a rectangle, east–west × north–south (km). Up to 300 km per side; above 100 km a warning reminds you that building, running and plotting get slow |
| `--email` | required by the LANDFIRE service; used for nothing else |
| `--tag` | short name; the data go to `data/landfire_<tag>/landfire_aoi.tif` |
| `--fuel-version` | LANDFIRE fuel edition (default `LF2024`, matching the bundled data) |

For a long, narrow fire, a rectangle saves a lot of cells over a square:
```bash
ffkit-fetch --lat 35.81 --lon -100.685 --width-km 150 --height-km 70 --email you@university.edu --tag smokehouse150x70
```
The box is built in UTM and then covered by a lon/lat request, so the file
you get is slightly larger than asked (about 2–3 km on a 150 km box).

The service queues the job. Expect 1–10 minutes; progress is printed every
10 s. The GeoTIFF arrives in the local UTM zone at 30 m resolution with the
8-band layout described in [02_concepts.md](02_concepts.md#23-landfire). The
request format is documented in the docstring of `ffkit/landfire.py`.

Then point your config at it:

```yaml
landfire_tif: data/landfire_nm25/landfire_aoi.tif
```

## Step 2: build the case

```bash
ffkit-build config/my_run.yaml
```

What happens (`ffkit/case_builder.py`):

1. Reads bands 1 (elevation) and 4 (FBFM40) from the GeoTIFF.
2. **Flips them north–south.** Rasters store the northern row first, while
   ForeFire expects the southern row first.
3. **Checks fuel codes.** Every code in the raster must exist in
   `fuel_tables/`; if not, you get a list of the missing codes (see
   [08_extending.md](08_extending.md#adding-a-fuel-code)).
4. Writes `cases/<case_name>/data.nc`: the fuel and elevation grids plus the
   domain description, `SWx = SWy = 0` (local frame), `Lx`/`Ly` and the
   lon/lat bounding box.
5. Writes `fuels.csv`, a copy of the fuel table with your `dead_fuel_moisture`
   applied to every burnable fuel.
6. Writes `domain.json`, the domain geometry reused by the run and plot steps.

Success looks like this (example):

```
built case .../cases/example_25km
  domain 25.53 x 25.02 km, grid 834 x 851 cells @ 30 m
  WGS84 box W=-104.17495 S=34.99303 E=-103.89220 N=35.21638
  fuel codes present: [91, 93, 98, 99, 101, 102, ...]
```

You only need to rebuild after changing `landfire_tif`, `dead_fuel_moisture`,
`start_time_utc` or `duration_hr`, or after editing the fuel table. Changing
only the wind or ignition needs just `ffkit-run`.

## Step 3: run ForeFire

```bash
ffkit-run config/my_run.yaml
```

What happens (`ffkit/runner.py` and `ffkit/worker.py`):

1. Wind speed and direction are converted to `u`, `v`.
2. The ignition is converted to local meters and checked against the domain
   and the downwind edge.
3. ForeFire is started **in a separate process** with a time limit
   (`run.timeout_s`, default 120 s). Both are safeguards against real
   ForeFire bugs ([issues 3 and 5](06_known_issues.md)).
4. The fire is lit at the ignition point at t = 0. ForeFire advances to each
   output time (every 30 min by default) and saves the perimeter as
   `output/perimeter_tSSSSS.geojson`, where `SSSSS` is seconds since ignition.
5. If the front breaks (NaN or empty), the run stops early. Steps already
   saved are kept.
6. Burned area and spread distance are measured for every saved step and
   written to `run_summary.json`.

Example output:

```
status: CLEAN   wall clock: 17.0 s
    time   area (ha)  head run (km)
   0.50h        73.2           1.76
   ...
   5.00h      8677.1          16.91
```

`status` values: `CLEAN` (all good), `FAILED@t=...` (front broke at that
time) or `TIMEOUT` (ForeFire hung and was stopped). See
[07_outputs.md](07_outputs.md). Typical run time for 5 h in this area is
5–25 s.

## Step 4: plot

```bash
ffkit-plot config/my_run.yaml          # whole domain -> output/fire_map.png
ffkit-plot config/my_run.yaml --zoom   # burned area only -> output/fire_map_zoom.png
```

The map shows:
- fuels as colours (legend below the map);
- the prescribed wind as barbs in knots, all identical because the wind is
  uniform;
- one perimeter per output time, from light to dark orange;
- the ignition as a black star.

Axes are km from the domain's south-west corner (see
[02_concepts.md](02_concepts.md#24-coordinate-frames)).

## Step 5: check against the reference (example only)

```bash
ffkit-compare cases/example_25km/run_summary.json examples/reference_output/run_summary.json
```

You should get `MATCH`. Exact numbers vary slightly between computers (see
[07_outputs.md](07_outputs.md#comparing-runs)).

---

## WoFS ensemble runs and initial perimeters

The same steps work for an ensemble driven by WoFS forecast wind, starting
from a known perimeter: set `wind.source: wofs` and `ignition.perimeter` in
the config. `ffkit-run` then runs every member, and `ffkit-plot` draws
member and probability maps. See [09_wofs_ensemble.md](09_wofs_ensemble.md)
and `config/example_wofs_ensemble.yaml`.

## Recipes

**Change only the wind** (no rebuild needed): edit `wind:` in the config,
then run

```bash
ffkit-run config/my_run.yaml && ffkit-plot config/my_run.yaml --zoom
```

**Compare two wind speeds:** use two config files with different
`case_name`s, run both, then
`ffkit-compare cases/caseA/run_summary.json cases/caseB/run_summary.json`.
The tolerance check will (correctly) report `DIFFERENT`; the table shows by
how much.

**Run from Python** (e.g. in a notebook):

```python
from ffkit.config import load_config
from ffkit.case_builder import build_case
from ffkit.runner import run_case
from ffkit.plotting import plot_case

cfg = load_config("config/my_run.yaml")
cfg["wind"]["speed_ms"] = 6.0          # edit in memory
build_case(cfg)
summary = run_case(cfg)
plot_case(cfg, zoom=True)
```

Each `run_case` call already starts its own ForeFire process, so looping over
many winds this way is safe. **Never** create `pyforefire.ForeFire()` objects
yourself in a loop ([issue 3](06_known_issues.md#issue-3-two-forefire-objects-in-one-python-process-share-state)).
