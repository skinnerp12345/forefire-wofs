"""
Agreement between a simulated fire perimeter and an observed one.

Both shapes are rasterized onto the same grid (cell size = the LANDFIRE cell,
30 m) with an even-odd scanline fill, so holes and multi-part polygons work
and no extra geometry library is needed. Areas are therefore exact to about
one cell along the edges.

Scores (all from cell counts):
  overlap_ha          burned in the simulation AND inside the observed perimeter
  pct_sim_in_obs      share of the simulated area that lies inside the observed
                      perimeter (low = the simulation burned where the real
                      fire did not)
  pct_obs_covered     share of the observed area the simulation reached
                      (low = the real fire burned where the simulation did not)
  jaccard             overlap / union, 0 (no overlap) to 1 (identical); a
                      common single-number score for fire-spread models
"""
import numpy as np


def rasterize_rings(rings, x0, y0, nx, ny, cell):
    """Boolean (ny, nx) mask of cells whose CENTRE is inside the rings
    (even-odd rule). Row 0 is the SOUTH edge. Rings are (n, 2) arrays in the
    same units as x0, y0, cell; they need not be closed."""
    edges = []
    for r in rings:
        r = np.asarray(r, dtype=float)
        edges.append(np.column_stack([r, np.roll(r, -1, axis=0)]))
    e = np.vstack(edges)                                 # x1, y1, x2, y2
    e = e[e[:, 1] != e[:, 3]]                            # horizontal edges never cross
    ylo, yhi = np.minimum(e[:, 1], e[:, 3]), np.maximum(e[:, 1], e[:, 3])
    xc = x0 + (np.arange(nx) + 0.5) * cell
    mask = np.zeros((ny, nx), dtype=bool)
    first = max(0, int(np.floor((ylo.min() - y0) / cell)))
    last = min(ny - 1, int(np.ceil((yhi.max() - y0) / cell)))
    for j in range(first, last + 1):
        y = y0 + (j + 0.5) * cell
        hit = (ylo <= y) & (y < yhi)
        if not hit.any():
            continue
        h = e[hit]
        xs = np.sort(h[:, 0] + (y - h[:, 1]) * (h[:, 2] - h[:, 0]) / (h[:, 3] - h[:, 1]))
        # cells between crossings 0-1, 2-3, ... are inside
        inside = np.searchsorted(xs, xc) % 2 == 1
        mask[j] |= inside
    return mask


def overlap_stats(sim_rings, obs_rings, cell):
    """Scores for one simulated perimeter against an observed one. Rings are
    (n, 2) arrays in local meters; `cell` is the grid size in meters."""
    allxy = np.vstack(list(sim_rings) + list(obs_rings))
    x0, y0 = allxy.min(axis=0) - cell
    nx, ny = (np.ceil((allxy.max(axis=0) + cell - (x0, y0)) / cell)).astype(int)
    sim = rasterize_rings(sim_rings, x0, y0, nx, ny, cell)
    obs = rasterize_rings(obs_rings, x0, y0, nx, ny, cell)
    ha = cell * cell / 1e4
    n_sim, n_obs = int(sim.sum()), int(obs.sum())
    n_both, n_union = int((sim & obs).sum()), int((sim | obs).sum())
    return {
        "sim_ha": n_sim * ha,
        "obs_ha": n_obs * ha,
        "overlap_ha": n_both * ha,
        "pct_sim_in_obs": 100 * n_both / n_sim if n_sim else float("nan"),
        "pct_obs_covered": 100 * n_both / n_obs if n_obs else float("nan"),
        "jaccard": n_both / n_union if n_union else float("nan"),
    }
