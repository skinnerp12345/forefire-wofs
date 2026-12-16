"""
Score finished runs against an observed perimeter (plot.reference_perimeter).

For each config, the main run's LAST perimeter (the ensemble-mean-wind run
for WoFS, the single run for a wind schedule) is compared with the
config's plot.reference_perimeter (overlap.py), e.g. the Ross fire's 6 am
perimeter, observed at the end of the run.

Usage:
    python -m ffkit.score CONFIG.yaml [CONFIG.yaml ...] [--target-acres 50000]

Prints one row per config and writes cases/<case_name>/score.json:
  acres          burned area at the end of the run (islands not subtracted)
  vs target      % difference from --target-acres (if given)
  % obs burned   share of the observed area the run reached
  % sim inside   share of the run's area inside the observed perimeter
  Jaccard        overlap / union (0 = no overlap, 1 = identical)
"""
import argparse
import json

import numpy as np

from . import config as cfgmod
from . import geo
from . import perimeter as perim
from .overlap import overlap_stats
from .runner import read_polygons

HA_PER_ACRE = 0.40468564224


def score_case(cfg, target_acres=None):
    """Scores of one finished case (dict); also written to score.json."""
    case = cfgmod.case_dir(cfg)
    ref = cfg["plot"].get("reference_perimeter")
    if not ref:
        raise ValueError(f"{cfg['case_name']}: plot.reference_perimeter is not set")
    summary = json.loads((case / "ensemble_summary.json").read_text())
    main = summary.get("main_run", "mean")
    run = next(m for m in summary["members"] if m["member"] == main)
    if not run["steps"]:
        return {"case": cfg["case_name"], "status": run["status"]}
    last = run["steps"][-1]
    domain = geo.load_domain(case / "domain.json")
    polys = read_polygons(case / "members" / main / "output" / f"perimeter_t{last['t_s']:05d}.geojson",
                          domain)
    sim = [r for rings in polys for r in rings]                 # holes too (even-odd fill)
    obs_ll, _ = perim.read_perimeter(cfgmod.resolve_path(ref))
    obs = [np.column_stack(geo.lonlat_to_local(domain, r[:, 0], r[:, 1])) for r in obs_ll]
    stats = overlap_stats(sim, obs, cell=domain.get("dx", 30.0))
    row = {"case": cfg["case_name"], "status": run["status"], "t_end_h": last["t_s"] / 3600,
           "acres": last["area_ha"] / HA_PER_ACRE, "obs_acres": stats["obs_ha"] / HA_PER_ACRE,
           "reference": str(ref), **{k: stats[k] for k in
                                     ("overlap_ha", "pct_obs_covered", "pct_sim_in_obs", "jaccard")}}
    if target_acres:
        row["target_acres"] = target_acres
        row["vs_target_pct"] = 100 * (row["acres"] / target_acres - 1)
    (case / "score.json").write_text(json.dumps(row, indent=2))
    return row


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("configs", nargs="+")
    p.add_argument("--target-acres", type=float, help="observed size at the end of the run")
    a = p.parse_args()
    print(f"{'case':<34} {'status':>10} {'acres':>9} {'vs target':>9} {'% obs burned':>12} "
          f"{'% sim inside':>12} {'Jaccard':>7}")
    for path in a.configs:
        r = score_case(cfgmod.load_config(path), a.target_acres)
        if "acres" not in r:
            print(f"{r['case']:<34} {r['status']:>10}  (no perimeter)")
            continue
        vs = f"{r['vs_target_pct']:+.0f}%" if "vs_target_pct" in r else ""
        print(f"{r['case']:<34} {r['status'][:10]:>10} {r['acres']:9,.0f} {vs:>9} "
              f"{r['pct_obs_covered']:11.0f}% {r['pct_sim_in_obs']:11.0f}% {r['jaccard']:7.2f}")


if __name__ == "__main__":
    main()
