"""
Step 04: maps of fuels, wind, and fire perimeters.

  plot_case      one run (constant wind): fire_map.png / fire_map_zoom.png
  plot_ensemble  WoFS ensemble: per output hour, a "spaghetti" map of every
                 member's perimeter and a map of the PROBABILITY of burning
                 (fraction of members whose perimeter contains each point)

Everything is drawn in the LOCAL domain frame (km east / km north of the
domain's south-west corner). This is exactly the frame ForeFire computes in,
so fuel cells, wind and perimeters line up with no map-projection fudging.
The lon/lat of the domain corners is printed in the figure footer.

Output: cases/<case_name>/output/fire_map.png (or fire_map_zoom.png), and for
ensembles cases/<case_name>/output/ensemble_t{H}h_members.png and
ensemble_t{H}h_probability.png
"""
import colorsys
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Patch

from . import config as cfgmod
from . import fuels, geo
from .case_builder import FBFM40_BAND
from matplotlib.path import Path as MplPath

from .runner import read_polygons

MS_TO_KT = 1.943844


def make_fuel_cmap(codes, styles):
    """Discrete colormap with one color per FBFM40 code present."""
    colors = [styles[c][1] for c in codes]
    cmap = ListedColormap(colors)
    norm = BoundaryNorm(list(codes) + [codes[-1] + 1], cmap.N)
    return cmap, norm


def _closed(xy):
    return np.append(xy[:, 0], xy[0, 0]), np.append(xy[:, 1], xy[0, 1])


def _initial_fronts_km(cfg, domain):
    from . import perimeter as perim
    rings, _ = perim.read_perimeter(cfg["ignition"]["perimeter"])
    fronts = perim.to_fronts(rings, domain, cfg["forefire"]["perimeterResolution"],
                             forefire_output=bool(cfg["ignition"].get("forefire_output", False)))
    return [xy / 1000 for xy in fronts]


def _plot_initial_perimeter(ax, cfg, domain):
    for j, xy in enumerate(_initial_fronts_km(cfg, domain)):
        ax.plot(*_closed(xy), "--", color="k", lw=1.2, zorder=6,
                label="initial perimeter" if j == 0 else None)


def barb_subset(n, dx_km, spacing_km):
    """Indices of every k-th point of a regular axis with spacing dx_km, so
    that drawn barbs are about spacing_km apart (k >= 1), starting half a
    step in so they sit away from the edges."""
    k = max(1, int(round(spacing_km / dx_km)))
    return np.arange(k // 2, n, k)


def plot_case(cfg, zoom=False, fuel_alpha=0.5, barbs_per_side=9):
    case = cfgmod.case_dir(cfg)
    summary_path = case / "run_summary.json"
    if not summary_path.exists():
        raise FileNotFoundError(f"{summary_path} not found -- run `ffkit-run` first")
    summary = json.loads(summary_path.read_text())
    domain = geo.load_domain(case / "domain.json")
    Lx_km, Ly_km = domain["Lx"] / 1000, domain["Ly"] / 1000

    with rasterio.open(domain["tif"]) as src:
        fbfm = np.flipud(src.read(FBFM40_BAND))   # row 0 = south, like ForeFire
    if cfg["fuel"].get("nonburnable_fill"):        # show the fuels ForeFire actually used
        fbfm, _ = fuels.apply_nonburnable_fill(fbfm, cfg["fuel"]["nonburnable_fill"],
                                               domain["res_m"][0])
    styles = fuels.read_fuel_styles()
    codes = sorted(int(c) for c in np.unique(fbfm))
    cmap, norm = make_fuel_cmap(codes, styles)

    if cfg["wind"]["source"] == "wofs":
        raise ValueError("this is a WoFS ensemble case: use plot_ensemble (ffkit-plot does this)")
    perims = []
    for step in summary["steps"]:
        polys = read_polygons(case / "output" / f"perimeter_t{step['t_s']:05d}.geojson", domain)
        perims.append((step["t_s"], [rings[0] / 1000 for rings in polys]))

    fig, ax = plt.subplots(figsize=(9, 9.6), dpi=140)
    ax.imshow(fbfm, extent=[0, Lx_km, 0, Ly_km], origin="lower", cmap=cmap, norm=norm,
              interpolation="nearest", alpha=fuel_alpha, zorder=1)

    # Uniform wind field: the same barb everywhere (wind is spatially constant).
    w = summary["wind"]
    gx = np.linspace(0, Lx_km, barbs_per_side + 2)[1:-1]
    gy = np.linspace(0, Ly_km, barbs_per_side + 2)[1:-1]
    GX, GY = np.meshgrid(gx, gy)
    if cfg["plot"]["wind_barbs"]:
        ax.barbs(GX, GY, np.full_like(GX, w["u_ms"] * MS_TO_KT), np.full_like(GY, w["v_ms"] * MS_TO_KT),
                 length=6, linewidth=0.7, color="#1a2f4a", zorder=3)

    tcmap = plt.get_cmap("Oranges")
    n = len(perims)
    for i, (t_s, rings) in enumerate(perims):
        for j, xy in enumerate(rings):
            ax.plot(*_closed(xy), "-", color=tcmap(0.35 + 0.6 * i / max(n - 1, 1)),
                    lw=1.6, zorder=4, label=f"{t_s / 3600:g} h" if j == 0 else None)
    ign = summary["ignition"]
    if ign.get("type") == "perimeter":
        _plot_initial_perimeter(ax, cfg, domain)
    else:
        ax.plot(ign["x_m"] / 1000, ign["y_m"] / 1000, "k*", ms=13, zorder=5, label="ignition")

    if zoom and perims:
        allxy = np.vstack([xy for _, rings in perims for xy in rings])
        pad = max(0.5, 0.15 * np.ptp(allxy, axis=0).max())
        ax.set_xlim(max(0, allxy[:, 0].min() - pad), min(Lx_km, allxy[:, 0].max() + pad))
        ax.set_ylim(max(0, allxy[:, 1].min() - pad), min(Ly_km, allxy[:, 1].max() + pad))
    else:
        ax.set_xlim(0, Lx_km)
        ax.set_ylim(0, Ly_km)
    ax.set_aspect("equal")
    ax.set_xlabel("km east of domain SW corner")
    ax.set_ylabel("km north of domain SW corner")
    ax.legend(loc="upper left", fontsize=7.5, ncol=2, framealpha=0.9, title="Time since ignition")

    title = (f"{summary['case_name']}: wind {w['speed_ms']:.1f} m/s "
             f"({w['speed_ms'] * MS_TO_KT:.0f} kt) from {w['direction_deg']:.0f}°, "
             f"status {summary['status']}")
    if summary["steps"]:
        last = summary["steps"][-1]
        title += f"\nt+{last['t_s'] / 3600:g} h: {last['area_ha']:.0f} ha burned, head run {last['head_run_km']:.1f} km"
    ax.set_title(title, fontsize=11)

    W, S, E, N = domain["bbox_wsen"]
    fig.text(0.5, 0.005, f"Domain SW corner {S:.4f}°N {W:.4f}°E, NE corner {N:.4f}°N {E:.4f}°E. "
             "Wind barbs in knots (full barb = 10 kt).", ha="center", fontsize=7.5, color="#444")
    handles = [Patch(facecolor=styles[c][1], alpha=fuel_alpha, label=styles[c][0]) for c in codes]
    fig.legend(handles=handles, loc="lower center", ncol=4, fontsize=8.5, frameon=False,
               bbox_to_anchor=(0.5, 0.02))
    plt.tight_layout(rect=[0, 0.11, 1, 1])

    out = case / "output" / ("fire_map_zoom.png" if zoom else "fire_map.png")
    plt.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"wrote {out}")
    return out


# ---------------------------------------------------------------- ensembles

# Probability colors: the WoFS "wz" 9-color table (light blue -> dark red),
# one color per 10 % bin from 10 % to 100 %; < 10 % is left unshaded.
PROB_COLORS = [(222, 235, 247), (198, 219, 239), (158, 202, 225), (254, 224, 210),
               (252, 187, 161), (252, 146, 114), (251, 106, 74), (239, 59, 44), (203, 24, 29)]
PROB_LEVELS = np.arange(0.1, 1.01, 0.1)


def member_colors(n):
    """Fixed dark, well-separated colors (pastel maps wash out over fuels)."""
    return [colorsys.hsv_to_rgb(i / n, 0.85, 0.62) for i in range(n)]


def probability_grid(rings_by_member, n_members, xlim, ylim, res_km=0.1):
    """Fraction of members whose fire perimeter (outer rings) contains each
    grid point. Members with no perimeter at that time count as 'not
    burning'. Returns (x centres, y centres, prob[ny, nx])."""
    xs = np.arange(xlim[0] + res_km / 2, xlim[1], res_km)
    ys = np.arange(ylim[0] + res_km / 2, ylim[1], res_km)
    GX, GY = np.meshgrid(xs, ys)
    pts = np.column_stack([GX.ravel(), GY.ravel()])
    count = np.zeros(pts.shape[0])
    for rings in rings_by_member.values():
        inside = np.zeros(pts.shape[0], dtype=bool)
        for xy in rings:
            inside |= MplPath(xy).contains_points(pts)
        count += inside
    return xs, ys, (count / n_members).reshape(GY.shape)


def _view(all_xy_km, Lx_km, Ly_km, zoom):
    if not zoom or not len(all_xy_km):
        return (0, Lx_km), (0, Ly_km)
    allxy = np.vstack(all_xy_km)
    pad = max(1.0, 0.15 * np.ptp(allxy, axis=0).max())
    return ((max(0, allxy[:, 0].min() - pad), min(Lx_km, allxy[:, 0].max() + pad)),
            (max(0, allxy[:, 1].min() - pad), min(Ly_km, allxy[:, 1].max() + pad)))


def _mean_wind_at(case, t_s):
    """Ensemble-mean wind frame active at t_s: (xc_km, yc_km, U, V) or None."""
    from . import wofs
    path = case / "members" / "mean" / "wind_frames.npz"
    if not path.exists():
        return None
    fr = wofs.load_frames(path)
    k = int(np.searchsorted(fr["t_s"], t_s, side="right") - 1)
    e = fr["extent"]
    xc = (e["x0"] + (np.arange(e["nx"]) + 0.5) * e["dx"]) / 1000
    yc = (e["y0"] + (np.arange(e["ny"]) + 0.5) * e["dx"]) / 1000
    return xc, yc, fr["U"][k], fr["V"][k], fr["files"][k]


def plot_ensemble(cfg, zoom=True, fuel_alpha=0.5, hours_only=True):
    """Two maps per output time (every whole hour, plus the last step):
    members_*.png (every member's perimeter, ensemble mean in black) and
    probability_*.png. Returns the list of files written."""
    case = cfgmod.case_dir(cfg)
    summary_path = case / "ensemble_summary.json"
    if not summary_path.exists():
        raise FileNotFoundError(f"{summary_path} not found -- run `ffkit-run` first")
    summary = json.loads(summary_path.read_text())
    domain = geo.load_domain(case / "domain.json")
    Lx_km, Ly_km = domain["Lx"] / 1000, domain["Ly"] / 1000
    with rasterio.open(domain["tif"]) as src:
        fbfm = np.flipud(src.read(FBFM40_BAND))
    if cfg["fuel"].get("nonburnable_fill"):        # show the fuels ForeFire actually used
        fbfm, _ = fuels.apply_nonburnable_fill(fbfm, cfg["fuel"]["nonburnable_fill"],
                                               domain["res_m"][0])
    styles = fuels.read_fuel_styles()
    codes = sorted(int(c) for c in np.unique(fbfm))
    cmap, norm = make_fuel_cmap(codes, styles)
    initial = _initial_fronts_km(cfg, domain) if summary["ignition"]["type"] == "perimeter" else []

    members = [m for m in summary["members"] if m["member"] != "mean"]
    colors = member_colors(len(members))
    times = sorted({s["t_s"] for m in summary["members"] for s in m["steps"]} |
                   set(_requested_times(cfg)))
    if hours_only:
        times = [t for t in times if t % 3600 == 0 or t == times[-1]]

    # every member's outer rings at every time (km)
    rings = {}
    for m in summary["members"]:
        for t in times:
            path = case / "members" / m["member"] / "output" / f"perimeter_t{t:05d}.geojson"
            polys = read_polygons(path, domain) if path.exists() else None
            if polys and any(s["t_s"] == t for s in m["steps"]):
                rings[(m["member"], t)] = [p[0] / 1000 for p in polys]

    all_xy = [xy for rr in rings.values() for xy in rr] + initial
    xlim, ylim = _view(all_xy, Lx_km, Ly_km, zoom)
    written = []
    for t in times:
        label = f"t+{t / 3600:g} h"
        valid = _valid_label(summary["start_time_utc"], t)
        n_avail = sum((m["member"], t) in rings for m in members)

        # ---- members ("spaghetti") map
        fig, ax = plt.subplots(figsize=(9, 9.6), dpi=140)
        ax.imshow(fbfm, extent=[0, Lx_km, 0, Ly_km], origin="lower", cmap=cmap, norm=norm,
                  interpolation="nearest", alpha=fuel_alpha, zorder=1)
        wind = _mean_wind_at(case, t) if cfg["plot"]["wind_barbs"] else None
        if wind is not None:
            # Thinned to ~barb_spacing_km (the wind grid is ~1 km: on a large
            # domain every point would be thousands of barbs) and drawn light,
            # BEHIND the perimeters.
            xc, yc, U, V, fname = wind
            spacing = cfg["plot"]["barb_spacing_km"]
            ii = barb_subset(len(xc), xc[1] - xc[0], spacing)
            jj = barb_subset(len(yc), yc[1] - yc[0], spacing)
            ax.barbs(*np.meshgrid(xc[ii], yc[jj]), U[np.ix_(jj, ii)] * MS_TO_KT,
                     V[np.ix_(jj, ii)] * MS_TO_KT, length=5.5, linewidth=0.7,
                     color="#5b6b7d", alpha=0.6, zorder=2)
        for m, c in zip(members, colors):
            for j, xy in enumerate(rings.get((m["member"], t), [])):
                ax.plot(*_closed(xy), "-", color=c, lw=1.0, zorder=4,
                        label=m["member"] if j == 0 else None)
        for j, xy in enumerate(rings.get(("mean", t), [])):
            ax.plot(*_closed(xy), "-", color="k", lw=2.2, zorder=5,
                    label="ens. mean wind" if j == 0 else None)
        for j, xy in enumerate(initial):
            ax.plot(*_closed(xy), "--", color="k", lw=1.0, zorder=6,
                    label="initial perimeter" if j == 0 else None)
        _finish(ax, xlim, ylim)
        ax.legend(loc="upper left", fontsize=6.5, ncol=3, framealpha=0.9)
        barb_note = (f"; barbs = ensemble-mean 10-m wind (kt), every ~"
                     f"{cfg['plot']['barb_spacing_km']:g} km" if wind is not None else "")
        ax.set_title(f"{summary['case_name']}: WoFS members, {label} (valid {valid})\n"
                     f"{n_avail}/{len(members)} members have a valid perimeter{barb_note}",
                     fontsize=10)
        out = case / "output" / f"ensemble_t{t / 3600:g}h_members.png"
        out.parent.mkdir(exist_ok=True)
        plt.tight_layout()
        plt.savefig(out, bbox_inches="tight")
        plt.close(fig)
        written.append(out)

        # ---- probability map
        by_member = {m["member"]: rings[(m["member"], t)] for m in members if (m["member"], t) in rings}
        xs, ys, prob = probability_grid(by_member, len(members), xlim, ylim)
        fig, ax = plt.subplots(figsize=(9, 9.6), dpi=140)
        pcm = ax.pcolormesh(xs, ys, np.ma.masked_less(prob, 0.1),
                            cmap=ListedColormap(np.array(PROB_COLORS) / 255.0),
                            norm=BoundaryNorm(PROB_LEVELS, 9), shading="nearest", zorder=2)
        for j, xy in enumerate(rings.get(("mean", t), [])):
            ax.plot(*_closed(xy), "-", color="k", lw=1.6, zorder=5,
                    label="ens. mean wind" if j == 0 else None)
        for j, xy in enumerate(initial):
            ax.plot(*_closed(xy), "--", color="k", lw=1.0, zorder=6,
                    label="initial perimeter" if j == 0 else None)
        _finish(ax, xlim, ylim)
        if initial or ("mean", t) in rings:
            ax.legend(loc="upper left", fontsize=8, framealpha=0.9)
        cb = fig.colorbar(pcm, ax=ax, orientation="horizontal", fraction=0.045, pad=0.08,
                          ticks=PROB_LEVELS)
        cb.ax.set_xticklabels([f"{int(round(v * 100))}%" for v in PROB_LEVELS])
        cb.set_label(f"probability of fire (fraction of {len(members)} members)")
        ax.set_title(f"{summary['case_name']}: probability of fire, {label} (valid {valid})\n"
                     f"members without a valid perimeter at this time count as no fire "
                     f"({len(members) - n_avail} of {len(members)})", fontsize=10)
        out = case / "output" / f"ensemble_t{t / 3600:g}h_probability.png"
        plt.tight_layout()
        plt.savefig(out, bbox_inches="tight")
        plt.close(fig)
        written.append(out)
    for p in written:
        print(f"wrote {p}")
    return written


def _requested_times(cfg):
    from .runner import output_times_s
    return output_times_s(cfg)


def _valid_label(start_utc, t_s):
    from datetime import timedelta
    from .wofs import parse_utc
    return (parse_utc(start_utc) + timedelta(seconds=int(t_s))).strftime("%H:%M UTC")


def _finish(ax, xlim, ylim):
    ax.set_xlim(*xlim)
    ax.set_ylim(*ylim)
    ax.set_aspect("equal")
    ax.set_xlabel("km east of domain SW corner")
    ax.set_ylabel("km north of domain SW corner")
