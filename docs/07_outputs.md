# 7. Outputs and how to analyse them

After `ffkit-run` and `ffkit-plot`, `cases/<case_name>/` contains:

```
cases/<case_name>/
├── data.nc               ForeFire landscape input (from ffkit-build)
├── fuels.csv             fuel table used for this case
├── domain.json           domain geometry (size, corners, CRS, fuel codes)
├── run_request.json      exactly what was sent to ForeFire (u, v, ignition in meters, parameters)
├── run_summary.json      status + per-step metrics  <-- start here
└── output/
    ├── perimeter_t01800.geojson   ForeFire's raw output, one per step (t in seconds)
    ├── ...
    ├── perimeters.geojson         all steps, correctly projected lon/lat (for GIS)
    ├── fire_map.png               whole-domain map
    └── fire_map_zoom.png          zoomed on the burned area
```

## `run_summary.json`

```json
{
  "case_name": "example_25km",
  "status": "CLEAN",
  "wall_clock_s": 17.0,
  "start_time_utc": "2026-05-17T22:00:00Z",
  "wind": {"source": "constant", "speed_ms": 10.7635, "direction_deg": 225.9034, "u_ms": 7.73, "v_ms": 7.49},
  "ignition": {"type": "point", "lon": -104.130172, "lat": 35.08289, "x_m": 4000.03, "y_m": 10000.01},
  "dead_fuel_moisture": 0.03,
  "forefire": {"perimeterResolution": 10, "...": "..."},
  "steps": [
    {"t_s": 1800, "area_ha": 73.2, "unburned_islands_ha": 0.0, "max_dist_km": 1.77, "head_run_km": 1.76},
    "..."
  ]
}
```

| field | meaning |
|---|---|
| `status` | `CLEAN`: all steps done. `FAILED@t=Ns(NaN)`: front left the domain at N s ([issue 4](06_known_issues.md#issue-4-the-fire-reaches-the-domain-edge)). `FAILED@t=Ns(EMPTY)`: front collapsed. `TIMEOUT`: ForeFire hung and was killed ([issue 5](06_known_issues.md#issue-5-forefire-can-hang-forever)). Only valid steps are listed in `steps`. |
| `t_s` | seconds since ignition |
| `area_ha` | area inside the outer perimeter(s), hectares (1 ha = 10,000 m² ≈ 2.47 acres). Unburned islands inside are **not** subtracted. |
| `unburned_islands_ha` | area of unburned islands (holes) inside the perimeter. In the example it's 11.2 ha at 5 h (0.13 % of `area_ha`). Subtract it from `area_ha` for the net burned area. |
| `max_dist_km` | distance from the ignition (or the initial perimeter's centroid) to the farthest point on the perimeter |
| `head_run_km` | how far the perimeter reaches **in the downwind direction**, i.e. the head-fire run. With an initial perimeter it's measured from that perimeter's leading edge. With WoFS wind, "downwind" means each member's time-averaged, domain-averaged wind. |

For WoFS ensembles the same fields are written per member, in
`members/<name>/run_summary.json`, and collected in `ensemble_summary.json`
([09_wofs_ensemble.md](09_wofs_ensemble.md#outputs)).

**Rates of spread** come from differences between steps. For example, the
average head-fire rate between 4 h and 5 h is
`(head_run_km[5h] − head_run_km[4h]) / 1 h`. In the example that is
16.91 − 14.02 = 2.9 km/h.

## ForeFire's raw `perimeter_tSSSSS.geojson`

These are GeoJSON `FeatureCollection`s. The perimeter is a `MultiPolygon` in
lon/lat. The kit uses the first ring of the first polygon:

```python
import json, numpy as np
d = json.load(open("cases/example_25km/output/perimeter_t18000.geojson"))
ring = np.array(d["features"][0]["geometry"]["coordinates"][0][0])   # (n, 3): lon, lat, z
print(d["valid_at"], len(ring), "vertices")
```

**Caution:** ForeFire computes these lon/lat values with a linear stretch,
not a real map projection. In the example domain they are **105 m off on
average and up to 371 m** ([02_concepts.md](02_concepts.md#24-coordinate-frames)).
They're fine for converting back to local meters
(`ffkit.geo.forefire_lonlat_to_local`, which `ffkit.runner.read_perimeter`
does for you), but not for overlaying on real maps.

## `perimeters.geojson`: for GIS

One file containing every valid step as a `Polygon` in **correctly projected**
WGS84 lon/lat, with the step's metrics as properties (`t_s`, `area_ha`, ...).
Drag it into QGIS or geojson.io, or load it with
`geopandas.read_file(...)`. Style by `t_s` to colour the perimeters by time.

## Working in local meters (recommended for analysis)

```python
from ffkit import geo
from ffkit.runner import read_perimeter, polygon_area_m2
from pathlib import Path

case = Path("cases/example_25km")
domain = geo.load_domain(case / "domain.json")
xy = read_perimeter(case / "output" / "perimeter_t18000.geojson", domain)   # (n, 2) meters
print(polygon_area_m2(xy) / 1e4, "ha")
```

## Comparing runs

```bash
ffkit-compare cases/A/run_summary.json cases/B/run_summary.json [--tol-pct 2 --tol-km 0.2]
```

This prints area and head run side by side for every output time, and
reports `MATCH` if every step is within the tolerances.

What tolerance makes sense? The measured noise floor
([05](05_forefire_parameters.md#sensitivity-how-much-do-small-changes-matter))
is:

| comparison | max area difference | max head-run difference |
|---|---|---|
| same inputs, same machine | 0 (bit-identical) | 0 |
| same inputs, Intel vs Apple Silicon Mac | 0.88 % | 0.11 km |
| wind changed by 3 × 10⁻⁶ m/s, ignition by 3 cm | 1.0 % | ~0.1 km |

The default tolerances of 2 % and 0.2 km are about twice the noise floor. A
difference larger than that between two configs is a real effect of whatever
you changed.

**Reference result for the example** (`examples/reference_output/`, made on
Apple Silicon):

| time | area (ha) | head run (km) |
|---|---|---|
| 1 h | 334.7 | 3.55 |
| 2 h | 1368.4 | 7.01 |
| 3 h | 3139.9 | 10.78 |
| 4 h | 5564.9 | 14.02 |
| 5 h | 8677.1 | 16.91 |

## The map

- Axes are km from the domain's SW corner. The corner lat/lons are in the
  footer.
- Fuel colours are drawn at 50 % opacity; the legend lists only the fuels
  present.
- Wind barbs are in knots: a full barb is 10 kt, a half barb 5 kt and a
  pennant 50 kt. The barb points toward where the wind comes **from**.
- Perimeters go from light to dark orange with time; the star is the
  ignition.
