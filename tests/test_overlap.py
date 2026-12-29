"""Overlap scores between simulated and observed perimeters."""
import numpy as np
import pytest

from ffkit.overlap import overlap_stats, rasterize_rings


def square(x0, y0, s):
    return np.array([[x0, y0], [x0 + s, y0], [x0 + s, y0 + s], [x0, y0 + s]], float)


def test_known_overlap_of_two_squares():
    # 3 x 3 km squares offset by 1 km east: overlap 2 x 3 km = 600 ha
    r = overlap_stats([square(0, 0, 3000)], [square(1000, 0, 3000)], cell=30)
    assert r["sim_ha"] == pytest.approx(900, rel=0.01)
    assert r["overlap_ha"] == pytest.approx(600, rel=0.01)
    assert r["pct_sim_in_obs"] == pytest.approx(66.7, abs=0.5)
    assert r["pct_obs_covered"] == pytest.approx(66.7, abs=0.5)
    assert r["jaccard"] == pytest.approx(600 / 1200, abs=0.01)


def test_identical_and_disjoint():
    assert overlap_stats([square(0, 0, 900)], [square(0, 0, 900)], 30)["jaccard"] == pytest.approx(1)
    assert overlap_stats([square(0, 0, 900)], [square(5000, 0, 900)], 30)["overlap_ha"] == 0


def test_multipart_and_hole_and_orientation():
    outer, hole = square(0, 0, 3000), square(1000, 1000, 1000)[::-1]   # hole wound the other way
    m = rasterize_rings([outer, hole, square(5000, 0, 900)], 0, 0, 200, 100, 30)
    assert m.sum() * 0.09 == pytest.approx(900 - 100 + 81, rel=0.01)    # ha


def test_irregular_polygon_matches_shoelace():
    t = np.linspace(0, 2 * np.pi, 400, endpoint=False)
    r = 5000 + 1500 * np.sin(5 * t)                                      # star-like, concave
    ring = np.column_stack([r * np.cos(t), r * np.sin(t)])
    x, y = ring[:, 0], ring[:, 1]
    shoelace_ha = 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 1e4
    assert overlap_stats([ring], [ring], 30)["sim_ha"] == pytest.approx(shoelace_ha, rel=0.005)
