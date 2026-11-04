"""
ffkit -- a small toolkit for running the ForeFire wildland fire model on
LANDFIRE fuels with a prescribed (constant) wind.

Pipeline (each step is a console command installed by `pip install -e .`):

    ffkit-check   -> 00: verify the ForeFire install on a synthetic domain
    ffkit-fetch   -> 01: (optional) download LANDFIRE data for a new area
    ffkit-build   -> 02: LANDFIRE GeoTIFF -> ForeFire case (data.nc + fuels.csv)
    ffkit-run     -> 03: run ForeFire from a point ignition with constant wind
    ffkit-plot    -> 04: map of fuels, wind and fire perimeters

See README.md and docs/03_workflow.md for the full walkthrough.
"""
from pathlib import Path

#: Repository root (the folder that contains README.md). All relative paths
#: in config files are resolved against this, so commands work from any cwd.
ROOT = Path(__file__).resolve().parents[1]

__version__ = "0.2.0"
