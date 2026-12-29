# 8. Extending the kit

## Running a new area

1. Pick a centre point and size. **Size it for your fire**: in grass at
   10-m wind S (m/s), the head can run up to about `0.4 × S` km/h. A 5-h run
   at 10 m/s therefore needs about 20 km of room downwind of the ignition.
2. Download the data:
   ```bash
   ffkit-fetch --lat 39.5 --lon -105.2 --size-km 30 --email you@uni.edu --tag colorado30
   ```
3. In your config, set `landfire_tif: data/landfire_colorado30/landfire_aoi.tif`
   and an ignition inside the new area.
4. Run `ffkit-build`. If it stops with *"contains FBFM40 fuel codes this kit
   doesn't know yet"*, add those codes (next section).

Notes:
- LANDFIRE covers the U.S. only (CONUS, Alaska, Hawaii, Puerto Rico). The
  fetch default `LF2024` is a CONUS product.
- Area bigger than ~50 km? Rendering and runs slow down. ForeFire itself
  copes, but raise `run.timeout_s`. For long, narrow fires use a rectangle
  (`--width-km` / `--height-km`, up to 300 km per side) instead of a square.
- If `ffkit-build` reports a code of `-9999`, the raster has *no-data* cells,
  usually because part of the box is outside LANDFIRE coverage (e.g. over
  the ocean or across the border). Choose a box fully inside coverage.

## Adding a fuel code

Each FBFM40 code needs a row in **two** files:

1. **`fuel_tables/fuel_styles.csv`**: `code,name,color` (plotting only).
2. **`fuel_tables/fbfm40_forefire.csv`**: the physics, `;`-separated.

For the physics row, copy an existing row of the same family (for example,
copy 102 for a new GR model), set `Index` to the new code, and replace the 7
columns Rothermel uses, using the values for that model from Scott & Burgan
(2005), RMRS-GTR-153, Table 7:

| column | formula (SB40 units → ForeFire units) |
|---|---|
| `Rhod` | 512.59 (32 lb/ft³, the same for all SB40 models) |
| `Md` | 0.03 (overridden by the config anyway) |
| `sd` | SAV of 1-h dead fuel (1/ft) × 3.28084 |
| `e` | fuel-bed depth (ft) × 0.3048. **Use 0 for non-burnable codes** (91–99); this is what turns spread off. |
| `Sigmad` | (1-h + 10-h + 100-h + live herb + live woody load, tons/acre) × 0.224170 |
| `DeltaH` | 1.8608E7 (8000 BTU/lb, the same for all SB40 models) |
| `me` | dead-fuel moisture of extinction (%) / 100 |

Leave the other 16 columns as copied; Rothermel never reads them. Worked
examples for every existing code are in
[fuel_tables/README.md](../fuel_tables/README.md). Then rebuild and re-run
`pytest`. `tests/test_fuels.py` checks that the two files list the same codes.

## Changing fuel moisture realistically

`dead_fuel_moisture` is one number for the whole domain. To estimate it
from weather, the standard approach is the Fosberg/NFDRS 1-h fuel moisture
table, which uses temperature, relative humidity, shading and time of day.
A dry, sunny afternoon at 30 °C and 10 % RH gives roughly 3 %. A
spatially varying moisture would need a separate fuel code per moisture
class. That's a good extension project.

## Current limitations (and possible projects)

| limitation | effect | possible extension |
|---|---|---|
| **Wind has no terrain effects** (constant wind, or WoFS at 3 km) | no channelling around ridges or valleys | downscale the WoFS wind onto the 1 km wind grid (`wofs.WindGrid`) before it is handed to ForeFire; [09](09_wofs_ensemble.md). Note that changing `setDouble("windU")` mid-run has **no** effect; replace the layer instead ([issue 7](06_known_issues.md#issue-7-time-varying-wind-layers-interpolate-wrongly)) |
| **One fuel moisture everywhere, fixed in time** | no shading/aspect effects, no drying/recovery with the forecast weather | moisture per fuel class; or estimate dead fuel moisture from WoFS `t_2`/`td_2` |
| **Fully cured fuels** | live fuel never slows the fire | needs a different ROS model in ForeFire |
| **Surface fire only** | no crown fire, no spotting | LANDFIRE canopy bands (5–8) are already downloaded |
| **`propagationSpeedAdjustmentFactor = 0.6` uncalibrated** | absolute spread rates are uncertain | calibrate against an observed fire perimeter |
| **Symmetric slope effect** | downhill runs are too fast ([06](06_known_issues.md#also-worth-knowing-not-bugs-but-surprising)) | patch `Rothermel.cpp` to use the sign of the slope |
| **Unburned islands in an initial perimeter are ignored** | an island starts as burned | add inner `FireFront`s for holes (`perimeter.forefire_commands`); ForeFire nests fronts by indentation |

## Changing the code

- Run `pytest` after every change. It takes about 2 s.
- Re-run the example and `ffkit-compare` it against `examples/reference_output/`
  to confirm you didn't change the physics by accident.
- Read [06_known_issues.md](06_known_issues.md) before touching
  `worker.py` or `runner.py`.
