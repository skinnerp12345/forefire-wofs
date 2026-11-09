"""Plot helpers (no ForeFire needed)."""
import numpy as np

from ffkit.plotting import barb_subset


def test_barb_subset_spacing():
    idx = barb_subset(159, 1.0, 10)          # 1 km wind grid, barbs every ~10 km
    assert idx[0] == 5 and np.all(np.diff(idx) == 10) and idx[-1] < 159
    assert len(barb_subset(31, 1.0, 0.5)) == 31   # finer than the grid -> every point
