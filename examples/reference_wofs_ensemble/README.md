# Reference output: WoFS ensemble example (PROOF OF CONCEPT ONLY)

These files are the output of `config/example_wofs_ensemble.yaml`:
- `ensemble_summary.json`
- `ensemble_t1h_members.png`, `ensemble_t2h_members.png`
- `ensemble_t1h_probability.png`, `ensemble_t2h_probability.png`

**They demonstrate that the software works. They are not a fire forecast.**

- **Wind:** the 10-m wind of the Warn-on-Forecast System (WoFS) forecast
  initialised **2026-05-18 23:00 UTC** (18 members, 25 summary files from
  23:00 to 01:00 UTC).
- **Fuels and terrain:** **synthetic**. A flat 25 × 25 km area of uniform
  GR2 grass centred at 38.5 N, 96.5 W, made with `ffkit-fetch --synthetic 102`.
- **Initial perimeter:** a made-up 1.2 × 0.7 km ellipse
  (`data/example_perimeters/flinthills_ellipse.geojson`); there was no real
  fire there.
- **Not validated** against any observed fire. The fire-model settings are
  the kit's defaults ([docs/05](../../docs/05_forefire_parameters.md));
  `propagationSpeedAdjustmentFactor = 0.6` is uncalibrated.

What this example **does** check (see [docs/09](../../docs/09_wofs_ensemble.md)):
- each run's wind comes from the nearest-in-time WoFS file and the nearest
  WoFS grid cell;
- the fire follows the forecast wind turn;
- the probability map is the fraction of members burning each point.

**The WoFS summary files are not part of this repository.** To reproduce
these outputs you need that forecast's files under `data/wofs/20260518_2300/`;
see the comments at the top of `config/example_wofs_ensemble.yaml`.
`ensemble_summary.json` contains only quantities derived from them: each
member's time- and domain-averaged wind, run status and fire metrics, and
the list of file names used.
