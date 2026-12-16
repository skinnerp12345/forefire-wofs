# 4. Config file reference

A run is described by one YAML file. Start from `config/example_run.yaml`.
Any key you leave out takes the default shown here. Values are checked when
the file is loaded (`ffkit/config.py`); invalid values stop the run with a
message naming the key.

YAML basics: `key: value`, indentation (spaces, not tabs) marks nesting, and
`#` starts a comment.

## Top level

| key | required | type | meaning |
|---|---|---|---|
| `case_name` | yes | text | Output folder name: `cases/<case_name>/`. Letters, digits, `_` and `-` only. Reusing a name overwrites that case. |
| `landfire_tif` | yes | path | 8-band LANDFIRE GeoTIFF. Relative paths are relative to the repo root. |
| `ignition` | yes | mapping | Where the fire starts. See below. |
| `wind` | yes | mapping | Constant wind. See below. |
| `run` | no | mapping | Duration and output timing. |
| `fuel` | no | mapping | Fuel moisture. |
| `forefire` | no | mapping | Model parameters ([05_forefire_parameters.md](05_forefire_parameters.md)). |

## `ignition`

Give **one** of these three forms:

| form | keys | units | notes |
|---|---|---|---|
| geographic | `lat`, `lon` | degrees, WGS84 | West longitudes are negative (New Mexico ≈ −104). Converted with the raster's true map projection. |
| local | `x_m`, `y_m` | meters | Distance east/north of the raster's SW corner; must be strictly inside `0 < x < Lx`, `0 < y < Ly`. |
| perimeter | `perimeter` (+ optional `valid_time_utc`, `forefire_output`) | file path | A known fire perimeter (GeoJSON; shapefile/KML/GeoPackage need `pyogrio`). See [09_wofs_ensemble.md](09_wofs_ensemble.md#initial-perimeter). |

With a point, the fire starts as a tiny circle at that point at t = 0.
Ignitions on non-burnable cells (water, urban, bare ground) don't spread.

Perimeter options:
- `valid_time_utc` (e.g. `"2026-05-18T23:00:00Z"`) is when the perimeter was
  observed. If it's not set, the kit uses the file's `valid_time` /
  `valid_at` / `datetime` property. The run starts at that time unless
  `run.start_time_utc` is set explicitly.
- `forefire_output: true` restarts from a perimeter written by an earlier
  ForeFire run (`output/perimeter_t*.geojson`). Those use ForeFire's own
  linear lon/lat, which is then inverted exactly.

## `wind`

`source` picks the kind of wind: `constant` (the default), `wofs` or `schedule`.

**Constant wind** (`source: constant`, or no `source`). It is the same
everywhere and constant in time.

| key | default | range | meaning |
|---|---|---|---|
| `speed_ms` | (required) | 0–30 | 10-m wind speed, m/s. A warning is printed above 12.5 m/s: runs that windy have failed before ([issue 5](06_known_issues.md#issue-5-forefire-can-hang-forever)). |
| `direction_deg` | (required) | 0–360 | Direction the wind blows **FROM**, clockwise from north (270 = west wind, which pushes the fire east). |

**WoFS ensemble wind** (`source: wofs`). There is one run per member, and
the wind varies in space and time ([09_wofs_ensemble.md](09_wofs_ensemble.md)).

| key | default | range | meaning |
|---|---|---|---|
| `wofs_dir` | (required) | path | Folder of `wofs_ALL_*.nc` summary files from ONE forecast (or a glob pattern). |
| `members` | `all` | `all` or list | Members to run, numbered from 1, e.g. `[1, 5, 9]`. |
| `include_mean` | `true` | bool | Also run with the ensemble-mean wind (vector mean of u and v). |
| `grid_dx_m` | 1000 | 100–3000 | Spacing (m) of the wind grid handed to ForeFire. Each point takes the nearest WoFS (3 km) cell. |
| `pad_m` | 3000 | ≥ grid_dx_m/2 | How far the wind grid extends beyond the fire domain (m). Needed because ForeFire returns NaN wind near a layer's edge. |
| `max_hold_min` | 15 | ≥ 0 | Warn if the run extends more than this before the first or after the last WoFS valid time. The nearest file's wind is held there. |

**Prescribed wind that changes in time** (`source: schedule`). ONE run with
a wind that is the same everywhere but changes through the run, e.g. hourly
winds read from soundings or hodographs when there is no WoFS forecast. It
runs exactly like a WoFS member (a new uniform wind frame every 5 minutes,
swapped in by the worker), so its outputs and maps are the same as a
WoFS mean-wind-only run; the run is called `run`.

| key | default | range | meaning |
|---|---|---|---|
| `schedule` | (one of these two) | list | `[{t_hr, speed_ms, direction_deg}, ...]`, `t_hr` = hours after the run start, increasing. Between entries the wind is blended linearly in u and v (the direction turns the short way); before the first and after the last entry it is held. Each 5-minute frame uses the wind at the middle of its 5 minutes. |
| `blend` | (one of these two) | | `{alpha, low, high}`: the schedule is `low + alpha × (high − low)` in u and v, entry by entry (`low` and `high` are schedules with the same `t_hr` values; `alpha` 0–1). E.g. `low` = surface winds, `high` = low-level-jet winds, `alpha` = the fraction of the jet mixed down. |
| `grid_dx_m`, `pad_m` | 1000, 3000 | | As for WoFS: the (uniform) wind grid handed to ForeFire. |

```yaml
wind:
  source: schedule
  blend:
    alpha: 0.8
    low:  [{t_hr: 3, speed_ms: 6.9, direction_deg: 185}, {t_hr: 5, speed_ms: 6.3, direction_deg: 207}]
    high: [{t_hr: 3, speed_ms: 17.9, direction_deg: 194}, {t_hr: 5, speed_ms: 19.0, direction_deg: 208}]
```

## `run`

| key | default | range | meaning |
|---|---|---|---|
| `duration_hr` | 5 | (0, 24] | Simulated time after ignition. |
| `output_interval_min` | 30 | must divide the duration evenly | How often a perimeter is saved. |
| `start_time_utc` | `"2026-05-17T22:00:00Z"` | ISO 8601, quoted | Clock time of ignition. With constant wind it only labels the output (`valid_at` in ForeFire's GeoJSON), since there is no diurnal cycle. With WoFS wind it decides **which WoFS files are used**. A perimeter's valid time replaces the default unless you set this key explicitly. |
| `timeout_s` | 120 | > 0 | Real (wall-clock) seconds before a stuck ForeFire is stopped (per member for ensembles). A healthy 5-h run on the example takes 5–25 s. Raise it for long runs or large domains. |
| `max_workers` | 4 | 1–32 | Ensembles only: how many member runs go at once (each is its own OS process). |

## `fuel`

| key | default | range | meaning |
|---|---|---|---|
| `dead_fuel_moisture` | 0.03 | 0.01–0.40 | Dead fine-fuel moisture as a **fraction** of dry weight (0.03 = 3 %). Overrides the `Md` column for every burnable fuel. A warning is printed at ≥ 0.15, the moisture of extinction of most grass models; above it they stop burning. Set it to `null` to keep the table's own values. |
| `nonburnable_fill` | `null` (off) | list of rules | Replace non-burnable cells in **this case's** fuel grid. See below. |
| `spread_factors` | `null` (off) | mapping | Make a fuel type spread slower or faster everywhere, e.g. `{101: 0.5}` (GR1 at half speed). See below. |

Rough guide to dead fuel moisture: 2–4 % is critically dry (red-flag
afternoon), 6–8 % is moderate, and ≥ 12 % means fire barely spreads in grass.

Changing `dead_fuel_moisture`, `start_time_utc` or `duration_hr` requires
`ffkit-build` again.

### `fuel.nonburnable_fill`

LANDFIRE marks roads as NB1 (91, urban/developed), and farmland as NB3 (93).
Both stop the fire completely, because this kit has no spotting. This option
replaces them in the fuel grid of one case only; the LANDFIRE file and the
fuel tables are not changed. Rules are applied in order:

```yaml
fuel:
  nonburnable_fill:
    - codes: [93]            # agriculture -> GR2 grass
      fill: 102
    - codes: [91]            # roads only: features narrower than 90 m
      max_width_m: 90
      fill: neighbors
```

| key | meaning |
|---|---|
| `codes` | list of FBFM40 codes to replace |
| `fill` | `neighbors`: each cell takes the most common burnable fuel among its 8 neighbours, working inward. Or a burnable code from `fbfm40_forefire.csv`, e.g. `102`. |
| `max_width_m` | optional. Only replace the parts of features narrower than this (a morphological opening with a square of this width, rounded to an odd number of cells). Roads go; towns and lakes stay. Leave out to replace every cell. |

| `spread_factor` | optional, 0 < f ≤ 1. The replaced cells burn at f × the speed of their new fuel, instead of normally. Use it to let fire cross roads, towns or creeks **slowly** rather than freely: ForeFire has no embers or spotting, so a non-burnable cell is otherwise a wall. |

### Slower fuels: `spread_factor` and `fuel.spread_factors`

ForeFire's Rothermel spread rate is proportional to a fuel's heat content
(`DeltaH`), so a copy of a fuel row with `DeltaH` × f spreads at f × the
speed. `fuel.spread_factors: {code: f}` scales a fuel type everywhere it
occurs. A rule's `spread_factor` gives the cells THAT rule replaced
"slowed copy" codes (600, 601, ...: a copy of the base fuel with `DeltaH`
× f), so the same fuel elsewhere is unaffected. Both only change the case's
own `fuels.csv`.

```yaml
fuel:
  nonburnable_fill:
    - codes: [93]              # farmland -> GR2 grass at half speed
      fill: 102
      spread_factor: 0.5
    - codes: [91]              # roads AND towns -> surrounding fuel at 0.1x
      fill: neighbors
      spread_factor: 0.1
    - codes: [98]              # creeks / narrow rivers at 0.1x; lakes stay walls
      max_width_m: 90
      fill: neighbors
      spread_factor: 0.1
```

Things to know:
- Light grasses in strong wind slow a little more than f: with
  `windReductionFactor` < 1, Rothermel caps the wind effect at
  96.81 I_R^(1/3), and I_R falls with `DeltaH`.
- A strongly slowed strip can stop slow flanks for good: a front point
  slower than `minSpeed` freezes ([05](05_forefire_parameters.md)), while a
  fast head crosses a thin strip in minutes. Roads need a very small factor
  (~0.01–0.05) to hold a head fire.
- The factors are tuning values, not measurements: report them.

`ffkit-build` prints how many cells each rule changed. Cells with no burnable
neighbour at all (e.g. a causeway between two lakes) are left unchanged. The
fire map shows the replaced fuels, and `run_summary.json` records the rules.

## `plot`

Map appearance only; it never changes the fire.

| key | default | meaning |
|---|---|---|
| `wind_barbs` | `true` | Draw wind barbs on the fire maps. `ffkit-plot CONFIG --no-barbs` turns them off for one plot. |
| `background` | `fuels` | Map background: `fuels` (LANDFIRE fuel colours), `basemap` (Census state/county lines, towns, roads, lakes and streams, with a scale bar and a locator map; needs `basemap_dir`), or `none`. |
| `basemap_dir` | `null` | Folder of background layers made once (needs internet) with `python -m ffkit.basemap --landfire <landfire_tif> --tag <tag>`, e.g. `data/basemap/<tag>`. |
| `reference_perimeter` | `null` | A polygon file (lon/lat) outlined on every WoFS map as a wide pale band, e.g. the fire's final perimeter; `reference_label` names it in the legend. |
| `spread_scale` | `fixed` | Colours of the spread maps and animation (black = not moving → red = fastest). `fixed`: the same km/h scale for every map; `percentile`: rank within each perimeter (red = its fastest points). |
| `spread_max_kmh` | 3 | `fixed` scale: full red at this local spread rate or faster. |
| `animation` | `true` | Also write three GIFs with one frame per output step: `ensemble_mean_animation.gif` (spread map; `spread_animation.gif` for a `schedule` run), `ensemble_members_animation.gif` and `ensemble_probability_animation.gif`. Use a short `run.output_interval_min` (e.g. 5) for smooth animations. |
| `animation_frame_ms` | 150 | Time per GIF frame (the last frame is held 2 s). |
| `local_time` | `null` | e.g. `{name: CST, utc_offset_hr: -6}`: adds local clock time to map titles. |
| `title` | `null` | WoFS/schedule maps: the bold first line of every title (default: `case_name`). Below it the kit adds `subtitle`, what the map shows and when (time since the start, UTC and local time), and the run's parameters (spread factor, dead fuel moisture, which non-burnables burn slowed and how much). |
| `subtitle` | `null` | Optional second title line, e.g. where the wind came from. |
| `barb_spacing_km` | 10 | WoFS maps: distance between barbs (1–100 km), drawn light and behind the perimeters. The wind grid is ~1 km, so every point would be thousands of barbs on a large area. `ffkit-plot CONFIG --barb-spacing-km 5` overrides it. Constant-wind maps always use a 9 × 9 grid of barbs. |

## `forefire`

Numerical and physics settings, passed straight to ForeFire. Defaults:

```yaml
forefire:
  perimeterResolution: 10
  spatialIncrement: 3
  propagationSpeedAdjustmentFactor: 0.6
  windReductionFactor: 0.4
  minSpeed: 0.009
```

Meanings, units and the consequences of changing them are in
[05_forefire_parameters.md](05_forefire_parameters.md). Any other ForeFire
numeric parameter can be added here too; it is passed through with
`setDouble`.

## Complete minimal example

```yaml
case_name: west_wind_test
landfire_tif: data/example_landfire/landfire_aoi.tif
ignition: {lat: 35.10, lon: -104.12}
wind: {speed_ms: 8, direction_deg: 270}
```

Everything else takes its default value.
