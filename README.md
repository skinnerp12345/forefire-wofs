# forefire-wofs

> This repository grew out of
> [forefire-student-kit](https://github.com/skinnerp12345/forefire-student-kit),
> which runs one fire with a constant wind. It adds wind from the WoFS
> ensemble forecast (Warn-on-Forecast System) and starts from known fire
> perimeters. **The WoFS ensemble capability is a proof of concept**: it has
> been tested only on the example below, not validated against real fires.

Run the **[ForeFire](https://github.com/forefireAPI/forefire)** wildland fire
spread model on real **[LANDFIRE](https://landfire.gov)** fuels and terrain.
Start from a **point ignition** or a **known fire perimeter**, and drive the
fire with either
- a **constant wind speed and direction** that you choose, or
- the **WoFS ensemble forecast** (Warn-on-Forecast System). This runs once
  per member (18 + mean) with wind that varies in space and time, and gives
  a map of the probability of burning
  ([docs/09_wofs_ensemble.md](docs/09_wofs_ensemble.md)). WoFS files are
  **not** included; the example outputs are proof of concept only
  ([examples/reference_wofs_ensemble/](examples/reference_wofs_ensemble/README.md)).

```
 config/my_run.yaml ──► ffkit-build ──► ffkit-run ──► ffkit-plot ──► fire_map.png
 (ignition, wind)       (data.nc)      (perimeters    (map of fuels,
                                        every 30 min)  wind, fire)
```

The kit comes with a 25 × 25 km example area in east-central New Mexico, so
you can run it without downloading anything. `ffkit-fetch` downloads
LANDFIRE data for any other US area.

> **New to all of this?** Read the docs in order. Start with
> [docs/02_concepts.md](docs/02_concepts.md), which explains ForeFire,
> LANDFIRE, fuel models and wind conventions from scratch.

---

## Quickstart (macOS, Apple Silicon or Intel)

You need [Miniforge](https://github.com/conda-forge/miniforge) (or another
conda), `git`, and Apple's command-line compilers (`xcode-select --install`).
Full instructions, with troubleshooting, are in
[docs/01_install_forefire_macos.md](docs/01_install_forefire_macos.md).

```bash
# 1. get the code (--recursive also downloads ForeFire itself)
git clone --recursive https://github.com/skinnerp12345/forefire-wofs.git
cd forefire-wofs

# 2. create and activate the Python environment (~5 min)
conda env create -f environment.yml
conda activate ffkit

# 3. compile ForeFire and install this kit (~3 min)
bash tools/build_forefire_macos.sh
pip install -e .

# 4. check that everything works (~5 s)
ffkit-check

# 5. run the example: build + run + plot (~30 s)
ffkit-all config/example_run.yaml
ffkit-compare cases/example_25km/run_summary.json examples/reference_output/run_summary.json
```

Step 5 writes `cases/example_25km/output/fire_map.png`. It should report
`MATCH`: a 5-hour fire of about 8,700 ha whose head has run about 17 km
toward the north-east.

**Your own run:** copy the example config, then edit the ignition and wind:

```bash
cp config/example_run.yaml config/my_run.yaml
#   edit case_name, ignition (lat/lon), wind (speed_ms, direction_deg)
ffkit-all config/my_run.yaml
```

---

## Commands

| command | what it does | doc |
|---|---|---|
| `ffkit-check` | runs a 20-min synthetic fire; confirms ForeFire works and wind pushes the fire downwind | [01](docs/01_install_forefire_macos.md) |
| `ffkit-fetch --lat --lon --size-km (or --width-km --height-km) --email --tag` | downloads LANDFIRE data for a new area | [03](docs/03_workflow.md#step-1-optional-get-landfire-data-for-a-new-area) |
| `ffkit-build CONFIG` | LANDFIRE GeoTIFF → ForeFire case folder (`data.nc`, `fuels.csv`) | [03](docs/03_workflow.md#step-2-build-the-case) |
| `ffkit-run CONFIG` | runs ForeFire; saves perimeters + `run_summary.json` | [03](docs/03_workflow.md#step-3-run-forefire) |
| `ffkit-plot CONFIG [--zoom]` | draws the fire map | [03](docs/03_workflow.md#step-4-plot) |
| `ffkit-all CONFIG` | build + run + plot (full map and zoomed map) | |
| `ffkit-compare MINE REF` | compares two runs step by step | [07](docs/07_outputs.md#comparing-runs) |
| `ffkit-wofs-info DIR\|CONFIG` | describes a WoFS file series; checks the fire domain is inside it | [09](docs/09_wofs_ensemble.md) |
| `ffkit-fetch ... --synthetic CODE` | writes a flat, single-fuel test area instead of downloading | [09](docs/09_wofs_ensemble.md) |

## Documentation

1. [Installing ForeFire on macOS](docs/01_install_forefire_macos.md)
2. [Concepts: fire spread, fuels, LANDFIRE, coordinates, wind](docs/02_concepts.md)
3. [Workflow, step by step](docs/03_workflow.md)
4. [Config file reference](docs/04_config_reference.md)
5. [ForeFire parameters](docs/05_forefire_parameters.md)
6. [Known issues and how the kit handles them](docs/06_known_issues.md) — **read before changing code**
7. [Outputs and how to analyse them](docs/07_outputs.md)
8. [Extending the kit (new areas, new fuel codes, limitations)](docs/08_extending.md)
9. [WoFS ensemble runs from a known perimeter](docs/09_wofs_ensemble.md)

New to git? See [CONTRIBUTING.md](CONTRIBUTING.md).

## Repository layout

```
config/example_run.yaml   the one file you edit (copy it first)
config/example_wofs_ensemble.yaml  WoFS ensemble + initial perimeter example
config/best_runs/         the Smokehouse Creek and Ross fire runs (config/best_runs/README.md)
ffkit/                    the Python package; every module has a docstring explaining it
  config.py               loads + checks the YAML config
  wind.py                 speed/direction ↔ u/v, prescribed wind schedules
  geo.py                  coordinate frames, ignition placement, domain-edge warning
  landfire.py             LFPS download (ffkit-fetch)
  case_builder.py         GeoTIFF → data.nc + fuels.csv (ffkit-build)
  fuels.py                fuel tables, unknown-code check
  forefire_io.py          data.nc writer (ported from ForeFire)
  runner.py / worker.py   runs ForeFire in a separate process per run (ffkit-run)
  wofs.py                 WoFS files -> nearest-time, nearest-cell wind fields
  basemap.py              Census background map layers (python -m ffkit.basemap)
  perimeter.py            initial fire perimeter -> ForeFire fire fronts
  plotting.py             fire maps, ensemble member + probability maps (ffkit-plot)
  overlap.py / score.py   agreement with an observed perimeter (python -m ffkit.score)
  check.py                install self-test (ffkit-check)
  cli.py                  command-line entry points
data/example_landfire/    bundled LANDFIRE example (25 × 25 km, New Mexico)
fuel_tables/              fuel properties (+ how they were derived) and map colours
examples/reference_output/ expected result of the example config
examples/reference_wofs_ensemble/ result of the WoFS ensemble example
data/example_perimeters/  example initial perimeter (GeoJSON)
data/wofs/                put/symlink WoFS summary files here (not in git)
external/forefire/        ForeFire source code (git submodule, pinned version)
tools/                    ForeFire build script
tests/                    pytest suite
cases/                    created when you run; one folder per case_name (not in git)
```

## Credits and licence

- **ForeFire** (Filippi et al., Université de Corse) does the fire-spread
  modelling. It is included as a submodule pinned to commit `0c0fa26`. If you
  use it in your work, cite it: see `external/forefire/CITATION.cff`.
- **LANDFIRE** fuel and terrain data come from the U.S. Geological Survey and
  U.S. Forest Service (public domain), https://landfire.gov.
- The fuel properties come from Scott & Burgan (2005), *Standard Fire Behavior
  Fuel Models*, USDA Forest Service RMRS-GTR-153. See
  [fuel_tables/README.md](fuel_tables/README.md).

The kit is licensed under the **GNU GPL v3.0 or later** (see `LICENSE`), the
same licence as ForeFire. `ffkit/forefire_io.py` is adapted from ForeFire's
own code.
