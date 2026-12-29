# Best runs: Smokehouse Creek and Ross fire

One forecast per fire, with the same fuel treatment and map style.

| | Smokehouse Creek (TX Panhandle) | Ross fire (TX) |
|---|---|---|
| config | `smokehouse_creek.yaml` | **`ross_a0p7.yaml`** (chosen); `ross_a0p6.yaml`, `ross_a0p8.yaml` kept as sensitivity runs |
| period | 21Z 27 Feb → 03Z 28 Feb 2024 (6 h) | 03Z → 11Z 25 Aug 2026 (10 pm → 6 am CDT, 8 h) |
| start | estimated 21Z perimeter | 10 pm CDT perimeter (Watch Duty, ~6,700 ac) |
| wind | WoFS initialized 2100 UTC: 18 members + ensemble-mean wind (`wind.source: wofs`) | no WoFS: hourly prescribed wind, same everywhere: surface + α × (0.5 km jet − surface) from the DFW HRRR hodographs 06–08Z (`wind.source: schedule`) |
| spread factor | 0.6 | 0.2 (0.6 grows far too large) |
| overlay | final perimeter (NIFC, 1,054,153 ac) | 6 am CDT perimeter (FOX 4, adjusted, ~54,500 ac), i.e. the end of the run |
| front spacing | 40 m | 10 m |

**Non-burnables** (both fires): non-burnable cells burn as a slower copy of
a burnable fuel, made by multiplying its heat content by a factor (spread
rate scales with it):

- farmland (NB3) → GR2 grass × 0.5;
- roads and towns (NB1) → the surrounding fuel × 0.1;
- narrow (< 90 m) bare ground (NB9) and creeks/rivers (NB8) → the surrounding fuel × 0.1;
- lakes and wide water stay walls.

These stack with the spread factor: in the Ross runs, a road through grass
spreads at 0.2 × 0.1 = 0.02 × the plain Rothermel rate.

## Choosing the Ross run

Scores at 6 am CDT against the adjusted 6 am perimeter (~54,500 ac) and the
reported ~50,000 acres (`python -m ffkit.score`, 2026-12-16):

| α | acres at 6 am | vs 50,000 | % of 6 am area burned | % of run inside 6 am perimeter | Jaccard | head run |
|---|---|---|---|---|---|---|
| 0.6 | 50,615 | +1% | 79% | 85% | 0.69 | 15.1 km |
| **0.7** | **58,130** | +16% | 86% | 81% | **0.71** | 17.0 km |
| 0.8 | 66,101 | +32% | 92% | 76% | 0.71 | 19.2 km |

α = 0.7 is the best run: it ties α = 0.8 for the best shape (Jaccard 0.71),
is ~7% larger than the 6 am perimeter itself, and puts less area outside
it. α = 0.6 matches the reported size but falls short of the north end.

## How to run

From `~/forefire-wofs` with `conda activate ffkit`:

```bash
# once: Census background map for the Ross area (needs internet)
python -m ffkit.basemap --landfire data/landfire_ross66p/landfire_aoi.tif --tag ross

# Ross candidates (one run each)
ffkit-all config/best_runs/ross_a0p6.yaml
ffkit-all config/best_runs/ross_a0p7.yaml
ffkit-all config/best_runs/ross_a0p8.yaml
python -m ffkit.score config/best_runs/ross_a0p*.yaml --target-acres 50000

# Smokehouse Creek ensemble (19 runs, 4 at a time)
ffkit-all config/best_runs/smokehouse_creek.yaml
```

## Outputs

Under `cases/<case_name>/`. The fire perimeters are GeoJSON:
`members/<run>/output/perimeters.geojson` holds every 5-minute perimeter in
true lon/lat (one feature per time step, with its area and time), and
`members/<run>/output/perimeter_tSSSSS.geojson` are ForeFire's raw files.
`<run>` is `mean` and `m01`…`m18` for Smokehouse Creek and `run` for Ross.

Maps (`output/`): Smokehouse Creek has hourly members, probability and
spread maps plus three GIFs; Ross has hourly spread maps and
`spread_animation.gif`.
