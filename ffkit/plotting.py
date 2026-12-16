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
from matplotlib.colors import BoundaryNorm, LinearSegmentedColormap, ListedColormap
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
    slowed = {}
    if cfg["fuel"].get("nonburnable_fill"):        # show the fuels ForeFire actually used
        fbfm, _, slowed = fuels.apply_nonburnable_fill(fbfm, cfg["fuel"]["nonburnable_fill"],
                                                       domain["res_m"][0])
    styles = fuels.styles_with_slowed(fuels.read_fuel_styles(), slowed)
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


def _fill_rings(rings, xs, ys):
    """Boolean (len(ys), len(xs)) mask of grid centres inside the rings
    (even-odd rule), by a scanline fill: one row at a time, the crossings of
    that row with every ring edge, then the cells between pairs of crossings.
    Far faster than testing every point against every edge."""
    edges = []
    for xy in rings:
        edges.append(np.column_stack([xy, np.roll(xy, -1, axis=0)]))
    e = np.vstack(edges)                                  # x1, y1, x2, y2
    e = e[e[:, 1] != e[:, 3]]
    ylo, yhi = np.minimum(e[:, 1], e[:, 3]), np.maximum(e[:, 1], e[:, 3])
    order = np.argsort(ylo)
    e, ylo, yhi = e[order], ylo[order], yhi[order]
    mask = np.zeros((len(ys), len(xs)), dtype=bool)
    for j, y in enumerate(ys):
        hit = (ylo[:np.searchsorted(ylo, y, side="right")] <= y)
        k = np.nonzero(hit)[0]
        k = k[y < yhi[k]]
        if k.size == 0:
            continue
        h = e[k]
        cross = np.sort(h[:, 0] + (y - h[:, 1]) * (h[:, 2] - h[:, 0]) / (h[:, 3] - h[:, 1]))
        mask[j] = np.searchsorted(cross, xs) % 2 == 1
    return mask


def probability_grid(rings_by_member, n_members, xlim, ylim, res_km=0.1):
    """Fraction of members whose fire perimeter (outer rings) contains each
    grid point. Members with no perimeter at that time count as 'not
    burning'. Returns (x centres, y centres, prob[ny, nx])."""
    xs = np.arange(xlim[0] + res_km / 2, xlim[1], res_km)
    ys = np.arange(ylim[0] + res_km / 2, ylim[1], res_km)
    count = np.zeros((len(ys), len(xs)))
    for rings in rings_by_member.values():
        # each member's rings are separate fires: union, not even-odd across rings
        inside = np.zeros_like(count, dtype=bool)
        for xy in rings:
            inside |= _fill_rings([xy], xs, ys)
        count += inside
    return xs, ys, count / n_members


def _view(all_xy_km, Lx_km, Ly_km, zoom, clamp=True):
    """Map limits: the domain, or (zoom) the drawn shapes plus a margin. With
    clamp=False (map backgrounds) the view may extend past the domain."""
    if not zoom or not len(all_xy_km):
        return (0, Lx_km), (0, Ly_km)
    allxy = np.vstack(all_xy_km)
    pad = max(1.0, 0.15 * np.ptp(allxy, axis=0).max())
    lo, hi = allxy.min(axis=0) - pad, allxy.max(axis=0) + pad
    # a view taller than wide would be a thin strip on the landscape figure:
    # widen it to a square (the legend and inset map then go beside it)
    if hi[1] - lo[1] > hi[0] - lo[0]:
        extra = 0.5 * ((hi[1] - lo[1]) - (hi[0] - lo[0]))
        lo[0], hi[0] = lo[0] - extra, hi[0] + extra
    if clamp:
        lo, hi = np.maximum(lo, 0), np.minimum(hi, [Lx_km, Ly_km])
    return (lo[0], hi[0]), (lo[1], hi[1])


def _main_run(summary):
    """Name of the run drawn on the spread maps: the ensemble-mean-wind run
    ("mean") for WoFS, the single run ("run") for a wind schedule."""
    return summary.get("main_run", "mean")


def _mean_wind_at(case, t_s, main="mean"):
    """Wind frame of the main run active at t_s: (xc_km, yc_km, U, V, file) or None."""
    from . import wofs
    path = case / "members" / main / "wind_frames.npz"
    if not path.exists():
        return None
    fr = wofs.load_frames(path)
    k = int(np.searchsorted(fr["t_s"], t_s, side="right") - 1)
    e = fr["extent"]
    xc = (e["x0"] + (np.arange(e["nx"]) + 0.5) * e["dx"]) / 1000
    yc = (e["y0"] + (np.arange(e["ny"]) + 0.5) * e["dx"]) / 1000
    return xc, yc, fr["U"][k], fr["V"][k], fr["files"][k]


# ------------------------------------------------- backgrounds, overlays, spread rate

# Spread-rate colours: black (not moving) -> red (fastest). Chosen by the user
# for the ensemble-mean "spread" maps and the animation.
SPREAD_CMAP = LinearSegmentedColormap.from_list(
    "black_red", ["#000000", "#3b0000", "#870000", "#cc0000", "#ff2b1a"])
REFERENCE_COLOR = "#6a3d9a"


def _plot_opts(cfg):
    return cfg.get("plot") or {}


def _load_background(cfg, domain):
    """('fuels', (fbfm, cmap, norm)) | ('basemap', layers) | ('none', None)."""
    kind = _plot_opts(cfg).get("background", "fuels")
    if kind == "basemap":
        from . import basemap
        return "basemap", basemap.load(cfgmod.resolve_path(_plot_opts(cfg)["basemap_dir"]))
    if kind == "none":
        return "none", None
    with rasterio.open(domain["tif"]) as src:
        fbfm = np.flipud(src.read(FBFM40_BAND))
    slowed = {}
    if cfg["fuel"].get("nonburnable_fill"):        # show the fuels ForeFire actually used
        fbfm, _, slowed = fuels.apply_nonburnable_fill(fbfm, cfg["fuel"]["nonburnable_fill"],
                                                       domain["res_m"][0])
    codes = sorted(int(c) for c in np.unique(fbfm))
    cmap, norm = make_fuel_cmap(codes, fuels.styles_with_slowed(fuels.read_fuel_styles(), slowed))
    return "fuels", (fbfm, cmap, norm)


def _draw_background(ax, bg, domain, xlim, ylim, fuel_alpha=0.5):
    kind, data = bg
    if kind == "fuels":
        fbfm, cmap, norm = data
        ax.imshow(fbfm, extent=[0, domain["Lx"] / 1000, 0, domain["Ly"] / 1000], origin="lower",
                  cmap=cmap, norm=norm, interpolation="nearest", alpha=fuel_alpha, zorder=1)
    elif kind == "basemap":
        from . import basemap
        basemap.draw(ax, data, domain, xlim, ylim)


def _side_panel(xlim, ylim):
    """True for square-ish views: the legend and inset map go BESIDE the
    map, where they cannot cover the fire. Wide views keep them inside."""
    return (ylim[1] - ylim[0]) > 0.75 * (xlim[1] - xlim[0])


def _legend(ax, xlim, ylim, **kw):
    if _side_panel(xlim, ylim):
        kw.update(loc="upper left", bbox_to_anchor=(1.02, 1.0), borderaxespad=0)
    else:
        kw.setdefault("loc", "upper left")
    return ax.legend(**kw)


def _finish_map(ax, bg, domain, xlim, ylim):
    _finish(ax, xlim, ylim)
    if bg[0] == "basemap":
        from . import basemap
        basemap.scale_bar(ax, xlim, ylim)
        basemap.locator(ax.figure, ax, bg[1], domain, xlim, ylim, outside=_side_panel(xlim, ylim))


def _reference_rings_km(cfg, domain):
    """Outer rings of plot.reference_perimeter (e.g. the final fire
    perimeter), in local km, or []."""
    path = _plot_opts(cfg).get("reference_perimeter")
    if not path:
        return []
    from . import basemap
    from . import perimeter as perim
    rings, _ = perim.read_perimeter(cfgmod.resolve_path(path))
    to_local = basemap.local_converter(domain)
    return [np.column_stack(to_local(r[:, 0], r[:, 1])) for r in rings]


def _draw_reference(ax, rings, cfg):
    """A wide, pale band BEHIND the fire lines: members use every hue, so a
    thin coloured line could be mistaken for a member."""
    label = _plot_opts(cfg).get("reference_label", "reference perimeter")
    for j, xy in enumerate(rings):
        ax.plot(*_closed(xy), "-", color=REFERENCE_COLOR, lw=4.0, alpha=0.4, zorder=3,
                solid_capstyle="round", label=label if j == 0 else None)


def spread_rates_kmh(curr_rings, prev_rings, dt_s):
    """Local spread rate at every vertex of the current perimeter: the
    distance (along the shortest line) from the vertex to the PREVIOUS
    perimeter, divided by the time between them. Rings in km; result in km/h,
    one array per current ring. A vertex that has not moved gets ~0."""
    import shapely
    segs = []
    for xy in prev_rings:
        closed = np.vstack([xy, xy[:1]])
        segs.append(np.stack([closed[:-1], closed[1:]], axis=1))
    tree = shapely.STRtree(shapely.linestrings(np.concatenate(segs)))
    out = []
    for xy in curr_rings:
        _, d = tree.query_nearest(shapely.points(xy), return_distance=True, all_matches=False)
        out.append(d / (dt_s / 3600.0))
    return out


def _spread_norm(cfg, rates):
    """(values to colour, Normalize, colourbar label) for the spread colours."""
    from matplotlib.colors import Normalize
    opts = _plot_opts(cfg)
    if opts.get("spread_scale", "fixed") == "percentile":
        allr = np.concatenate(rates) if rates else np.zeros(1)
        ranks = np.argsort(np.argsort(allr))
        pct = 100.0 * ranks / max(len(allr) - 1, 1)
        split = np.cumsum([len(r) for r in rates])[:-1]
        return (np.split(pct, split), Normalize(0, 100),
                "spread rate, percentile within this perimeter (red = fastest)")
    vmax = float(opts.get("spread_max_kmh", 3.0))
    return rates, Normalize(0, vmax), f"local spread rate (km/h; red = {vmax:g} or more)"


def _draw_gradient(ax, rings, values, norm, lw=2.0):
    from matplotlib.collections import LineCollection
    for xy, v in zip(rings, values):
        closed = np.vstack([xy, xy[:1]])
        vv = np.append(v, v[:1])
        segs = np.stack([closed[:-1], closed[1:]], axis=1)
        lc = LineCollection(segs, cmap=SPREAD_CMAP, norm=norm, linewidths=lw, zorder=6.5,
                            capstyle="round")
        lc.set_array(0.5 * (vv[:-1] + vv[1:]))
        ax.add_collection(lc)
    return ax.collections[-1] if rings else None


def _barbs(ax, cfg, case, t, main="mean"):
    """Thinned wind barbs of the main run (behind the fire). Returns True if drawn."""
    wind = _mean_wind_at(case, t, main) if cfg["plot"]["wind_barbs"] else None
    if wind is None:
        return False
    xc, yc, U, V, fname = wind
    spacing = cfg["plot"]["barb_spacing_km"]
    ii = barb_subset(len(xc), xc[1] - xc[0], spacing)
    jj = barb_subset(len(yc), yc[1] - yc[0], spacing)
    ax.barbs(*np.meshgrid(xc[ii], yc[jj]), U[np.ix_(jj, ii)] * MS_TO_KT,
             V[np.ix_(jj, ii)] * MS_TO_KT, length=5.5, linewidth=0.7,
             color="#5b6b7d", alpha=0.6, zorder=2)
    return True


# Plain names of the non-burnable FBFM40 codes, for the parameter line of the titles.
NB_NAMES = {91: "roads/towns", 92: "snow/ice", 93: "farmland", 98: "water", 99: "bare ground"}


def _param_line(cfg):
    """'spread factor 0.2 · dead fuel moisture 3% · non-burnables burn slowed: ...'"""
    ff, fuel = cfg.get("forefire") or {}, cfg.get("fuel") or {}
    parts = []
    if "propagationSpeedAdjustmentFactor" in ff:
        parts.append(f"spread factor {ff['propagationSpeedAdjustmentFactor']:g}")
    md = fuel.get("dead_fuel_moisture")
    if md is not None:
        parts.append(f"dead fuel moisture {md * 100:g}%")
    by_factor = {}
    for rule in fuel.get("nonburnable_fill") or []:
        names = [NB_NAMES.get(c, f"NB {c}") for c in rule["codes"]]
        if rule.get("max_width_m"):
            names = [f"narrow {n}" for n in names]
        by_factor.setdefault(rule.get("spread_factor", 1), []).extend(names)
    if by_factor:
        groups = [f"{', '.join(n)} {f:g}×" for f, n in sorted(by_factor.items(), reverse=True)]
        parts.append("non-burnables burn slowed: " + "; ".join(groups))
    return " · ".join(parts)


def _wrap(text, ax, fontsize, bold=False):
    """Wrap text to (about) the map's width, so titles never stick out past
    the map (fixed-size GIF frames would cut them off)."""
    import textwrap
    ax.apply_aspect()
    width_pt = ax.get_position().width * ax.figure.get_figwidth() * 72
    if _side_panel(ax.get_xlim(), ax.get_ylim()):
        width_pt *= 1.45                       # the title may run over the side panel too
    chars = max(40, int(width_pt / (fontsize * (0.62 if bold else 0.53))))
    return textwrap.wrap(text, chars)


def _title(ax, cfg, summary, what, t, note=""):
    """Map title: plot.title (default case_name) in bold, then the optional
    plot.subtitle, what is shown and when, and the run's parameters, wrapped
    to the map's width. Call after the map limits are set."""
    opts = _plot_opts(cfg)
    when = f"{_elapsed(t)} · {_time_label(cfg, summary['start_time_utc'], t)}"
    parts = [opts.get("subtitle"), f"{what} · {when}" if what else when, _param_line(cfg), note]
    lines = [ln for part in parts if part for ln in _wrap(part, ax, 8.5)]
    ax.text(0, 1.012, "\n".join(lines), transform=ax.transAxes, ha="left", va="bottom",
            fontsize=8.5, linespacing=1.4)
    ax.set_title("\n".join(_wrap(opts.get("title") or summary["case_name"], ax, 12.5, bold=True)),
                 fontsize=12.5, fontweight="bold", loc="left", pad=8 + 12.5 * len(lines))


def _barb_note(cfg, summary, barbs):
    if not barbs:
        return ""
    what = "ensemble-mean 10-m wind" if _main_run(summary) == "mean" else "wind"
    return f"barbs: {what} (kt), every ~{cfg['plot']['barb_spacing_km']:g} km"


def _elapsed(t_s):
    """'t+5 h' on the hour, else 't+5:05' (hours:minutes since the start)."""
    t_s = int(round(t_s))
    h, m = divmod(t_s // 60, 60)
    return f"t+{h} h" if m == 0 else f"t+{h}:{m:02d}"


def _time_label(cfg, start_utc, t_s):
    from datetime import timedelta
    from .wofs import parse_utc
    t = parse_utc(start_utc) + timedelta(seconds=int(t_s))
    lab = t.strftime("%H:%M UTC")
    lt = _plot_opts(cfg).get("local_time")
    if lt:
        lab += (t + timedelta(hours=lt["utc_offset_hr"])).strftime(f" (%-I:%M %p {lt['name']})")
    return lab


def plot_ensemble(cfg, zoom=True, fuel_alpha=0.5, hours_only=True):
    """Three maps per output hour (plus the last step), and (plot.animation)
    three GIFs with one frame per output step:
      ensemble_t{H}h_members.png      every member's perimeter, mean-wind run in black
      ensemble_t{H}h_probability.png  fraction of members burning each point
      ensemble_t{H}h_spread.png       mean-wind run only, coloured by local spread
                                      rate (black = not moving -> red = fastest)
      ensemble_mean_animation.gif         the spread map at EVERY output step
      ensemble_members_animation.gif      the members map at every output step
      ensemble_probability_animation.gif  the probability map at every output step
    Background: plot.background (fuels | basemap | none). plot.reference_perimeter
    (e.g. the final fire perimeter) is outlined on every map."""
    case = cfgmod.case_dir(cfg)
    summary_path = case / "ensemble_summary.json"
    if not summary_path.exists():
        raise FileNotFoundError(f"{summary_path} not found -- run `ffkit-run` first")
    summary = json.loads(summary_path.read_text())
    domain = geo.load_domain(case / "domain.json")
    Lx_km, Ly_km = domain["Lx"] / 1000, domain["Ly"] / 1000
    bg = _load_background(cfg, domain)
    initial = _initial_fronts_km(cfg, domain) if summary["ignition"]["type"] == "perimeter" else []
    reference = _reference_rings_km(cfg, domain)

    main = _main_run(summary)
    members = [m for m in summary["members"] if m["member"] != main]
    prefix = "ensemble_" if members or main == "mean" else ""
    colors = member_colors(len(members))
    all_times = sorted({s["t_s"] for m in summary["members"] for s in m["steps"]} |
                       set(_requested_times(cfg)))
    times = [t for t in all_times if t % 3600 == 0 or t == all_times[-1]] if hours_only else all_times

    # every member's outer rings at the map times (km); the mean-wind run at EVERY step
    rings = {}
    for m in summary["members"]:
        steps = {s["t_s"] for s in m["steps"]}
        want = all_times if m["member"] == main else times
        for t in want:
            path = case / "members" / m["member"] / "output" / f"perimeter_t{t:05d}.geojson"
            polys = read_polygons(path, domain) if (path.exists() and t in steps) else None
            if polys:
                rings[(m["member"], t)] = [p[0] / 1000 for p in polys]
    mean_times = sorted(t for (n, t) in rings if n == main)

    def mean_rates(t):
        """Spread rate along the mean-wind run's perimeter at time t (vs the step before)."""
        k = mean_times.index(t)
        prev, t_prev = (rings[(main, mean_times[k - 1])], mean_times[k - 1]) if k else (initial, 0)
        if not prev:
            return None
        return spread_rates_kmh(rings[(main, t)], prev, t - t_prev)

    all_xy = [xy for rr in rings.values() for xy in rr] + initial + reference
    clamp = bg[0] == "fuels"
    xlim, ylim = _view(all_xy, Lx_km, Ly_km, zoom, clamp=clamp)
    written = []
    for t in times:
        label = _elapsed(t)
        valid = _time_label(cfg, summary["start_time_utc"], t)

        if not members:              # one run only (mean wind or schedule): just the spread map
            if (main, t) in rings:
                fig, ax = _spread_frame(cfg, case, summary, domain, bg, xlim, ylim, initial, reference,
                                        rings[(main, t)], mean_rates(t), t, label, valid, fuel_alpha)
                written.append(_save(fig, case / "output" / f"{prefix}t{t / 3600:g}h_spread.png"))
            continue

        # ---- members ("spaghetti") map
        rings_t = {m["member"]: rings[(m["member"], t)] for m in members if (m["member"], t) in rings}
        fig = _members_figure(cfg, case, summary, domain, bg, xlim, ylim, initial, reference,
                              members, colors, rings_t, rings.get((main, t), []), t, fuel_alpha)
        written.append(_save(fig, case / "output" / f"ensemble_t{t / 3600:g}h_members.png"))

        # ---- probability map
        fig = _probability_figure(cfg, summary, domain, bg, xlim, ylim, initial, reference,
                                  members, rings_t, rings.get((main, t), []), t, fuel_alpha)
        written.append(_save(fig, case / "output" / f"ensemble_t{t / 3600:g}h_probability.png"))

        # ---- spread map: the ensemble-mean-wind run, coloured by local spread rate
        if (main, t) in rings:
            fig, ax = _spread_frame(cfg, case, summary, domain, bg, xlim, ylim, initial, reference,
                                    rings[(main, t)], mean_rates(t), t, label, valid, fuel_alpha)
            written.append(_save(fig, case / "output" / f"ensemble_t{t / 3600:g}h_spread.png"))

    if _plot_opts(cfg).get("animation") and mean_times:
        written.append(_animate_mean(cfg, case, summary, domain, bg, xlim, ylim, initial, reference,
                                     rings, mean_times, mean_rates, fuel_alpha))
    if _plot_opts(cfg).get("animation") and members:
        written += _animate_members_probability(cfg, case, summary, domain, bg, xlim, ylim, initial,
                                                reference, members, colors, rings, all_times,
                                                fuel_alpha)
    for p in written:
        print(f"wrote {p}")
    return written


def _members_figure(cfg, case, summary, domain, bg, xlim, ylim, initial, reference,
                    members, colors, rings_t, mean_rings, t, fuel_alpha, dpi=140):
    """Members ("spaghetti") map at time t. rings_t: {member: [rings km]}."""
    fig, ax = plt.subplots(figsize=(11, 7), dpi=dpi)
    _draw_background(ax, bg, domain, xlim, ylim, fuel_alpha)
    barbs = _barbs(ax, cfg, case, t, _main_run(summary))
    for m, c in zip(members, colors):
        for j, xy in enumerate(rings_t.get(m["member"], [])):
            ax.plot(*_closed(xy), "-", color=c, lw=1.0, zorder=4,
                    label=m["member"] if j == 0 else None)
    for j, xy in enumerate(mean_rings):
        ax.plot(*_closed(xy), "-", color="k", lw=2.2, zorder=5,
                label="ens. mean wind" if j == 0 else None)
    _draw_reference(ax, reference, cfg)
    for j, xy in enumerate(initial):
        ax.plot(*_closed(xy), "--", color="k", lw=1.0, zorder=6,
                label="initial perimeter" if j == 0 else None)
    _finish_map(ax, bg, domain, xlim, ylim)
    side = _side_panel(xlim, ylim)
    _legend(ax, xlim, ylim, fontsize=6.5, ncol=2 if side else 3, framealpha=0.9)
    _title(ax, cfg, summary, f"WoFS members ({len(rings_t)} of {len(members)} with a valid perimeter)",
           t, _barb_note(cfg, summary, barbs))
    return fig


def _probability_figure(cfg, summary, domain, bg, xlim, ylim, initial, reference,
                        members, rings_t, mean_rings, t, fuel_alpha, dpi=140):
    """Probability-of-fire map at time t (fraction of members burning each point)."""
    xs, ys, prob = probability_grid(rings_t, len(members), xlim, ylim)
    fig, ax = plt.subplots(figsize=(11, 7.6), dpi=dpi)
    _draw_background(ax, bg, domain, xlim, ylim, fuel_alpha)
    pcm = ax.pcolormesh(xs, ys, np.ma.masked_less(prob, 0.1),
                        cmap=ListedColormap(np.array(PROB_COLORS) / 255.0),
                        norm=BoundaryNorm(PROB_LEVELS, 9), shading="nearest", zorder=2,
                        alpha=0.85 if bg[0] == "basemap" else 1.0)
    for j, xy in enumerate(mean_rings):
        ax.plot(*_closed(xy), "-", color="k", lw=1.6, zorder=5,
                label="ens. mean wind" if j == 0 else None)
    _draw_reference(ax, reference, cfg)
    for j, xy in enumerate(initial):
        ax.plot(*_closed(xy), "--", color="k", lw=1.0, zorder=6,
                label="initial perimeter" if j == 0 else None)
    _finish_map(ax, bg, domain, xlim, ylim)
    _legend(ax, xlim, ylim, fontsize=8, framealpha=0.9)
    cb = fig.colorbar(pcm, ax=ax, orientation="horizontal", fraction=0.045, pad=0.1,
                      ticks=PROB_LEVELS)
    cb.ax.set_xticklabels([f"{int(round(v * 100))}%" for v in PROB_LEVELS])
    cb.set_label(f"probability of fire (fraction of {len(members)} members)")
    n_missing = len(members) - len(rings_t)
    what = f"Probability of fire from {len(members)} WoFS members"
    if n_missing:
        what += f" ({n_missing} without a valid perimeter count as no fire)"
    _title(ax, cfg, summary, what, t)
    return fig


def _key_colors(n_members):
    """Colours a GIF palette must contain EXACTLY (0-255 RGB tuples): the
    member colours, black/white, the spread ramp, the probability colours
    and the reference band. Otherwise the palette, chosen mostly from the
    large background areas, merges thin member lines into greys."""
    cols = [tuple(int(round(255 * c)) for c in rgb) for rgb in member_colors(max(n_members, 1))]
    cols += [(0, 0, 0), (255, 255, 255), (85, 85, 85), (140, 140, 140)]
    cols += [tuple(int(round(255 * c)) for c in SPREAD_CMAP(x)[:3]) for x in np.linspace(0, 1, 16)]
    cols += [tuple(c) for c in PROB_COLORS]
    ref = matplotlib.colors.to_rgb(REFERENCE_COLOR)
    cols += [tuple(int(round(255 * c)) for c in ref),
             tuple(int(round(255 * (0.4 * c + 0.6 * 0.97))) for c in ref)]   # band over the map
    return list(dict.fromkeys(cols))


class _GifWriter:
    """Collects animation frames with ONE fixed size and ONE palette: the key
    colours exactly, the rest chosen from the first frame."""

    def __init__(self, n_members=18):
        self.frames, self.size, self.palette = [], None, None
        self.key = _key_colors(n_members)

    def add(self, fig):
        import io
        from PIL import Image
        buf = io.BytesIO()
        plt.tight_layout()
        fig.savefig(buf, format="png", dpi=ANIMATION_DPI)   # fixed size: no bbox_inches="tight"
        plt.close(fig)
        buf.seek(0)
        img = Image.open(buf).convert("RGB")
        if self.size is None:
            self.size = img.size
            n_free = 256 - len(self.key)
            free = img.quantize(colors=n_free, method=Image.Quantize.MEDIANCUT).getpalette()[:3 * n_free]
            free += [0, 0, 0] * (n_free - len(free) // 3)
            self.palette = Image.new("P", (1, 1))
            self.palette.putpalette(free + [v for c in self.key for v in c])
        elif img.size != self.size:                        # safety net: equal-size frames
            img = img.resize(self.size)
        self.frames.append(img.quantize(palette=self.palette, dither=Image.Dither.NONE))

    def write(self, out, cfg):
        ms = int(_plot_opts(cfg).get("animation_frame_ms", 150))
        durations = [ms] * (len(self.frames) - 1) + [max(ms, 2000)]   # hold the last frame
        self.frames[0].save(out, save_all=True, append_images=self.frames[1:], duration=durations,
                            loop=0, optimize=False)
        return out


def _animate_members_probability(cfg, case, summary, domain, bg, xlim, ylim, initial, reference,
                                 members, colors, rings, all_times, fuel_alpha):
    """Members and probability GIFs, one frame per output step. Each step's
    member perimeters are read, drawn and dropped (not all kept in memory)."""
    steps = {m["member"]: {s["t_s"] for s in m["steps"]} for m in members}
    mem_gif, prob_gif = _GifWriter(len(members)), _GifWriter(len(members))
    for t in all_times:
        rings_t = {}
        for m in members:
            name = m["member"]
            if (name, t) in rings:
                rings_t[name] = rings[(name, t)]
                continue
            path = case / "members" / name / "output" / f"perimeter_t{t:05d}.geojson"
            polys = read_polygons(path, domain) if (path.exists() and t in steps[name]) else None
            if polys:
                rings_t[name] = [p[0] / 1000 for p in polys]
        mean_rings = rings.get((_main_run(summary), t), [])
        fig = _members_figure(cfg, case, summary, domain, bg, xlim, ylim, initial, reference,
                              members, colors, rings_t, mean_rings, t, fuel_alpha, dpi=ANIMATION_DPI)
        mem_gif.add(fig)
        fig = _probability_figure(cfg, summary, domain, bg, xlim, ylim, initial, reference,
                                  members, rings_t, mean_rings, t, fuel_alpha, dpi=ANIMATION_DPI)
        prob_gif.add(fig)
    out = case / "output"
    return [mem_gif.write(out / "ensemble_members_animation.gif", cfg),
            prob_gif.write(out / "ensemble_probability_animation.gif", cfg)]


def _save(fig, out):
    out.parent.mkdir(exist_ok=True)
    plt.tight_layout()
    plt.savefig(out, bbox_inches="tight")
    plt.close(fig)
    return out


ANIMATION_DPI = 100      # every GIF frame must have the SAME pixel size


def _spread_frame(cfg, case, summary, domain, bg, xlim, ylim, initial, reference,
                  mean_rings, rates, t, label, valid, fuel_alpha, history=(), dpi=140):
    """One spread map (also one animation frame, with dpi=ANIMATION_DPI)."""
    fig, ax = plt.subplots(figsize=(11, 7.6), dpi=dpi)
    _draw_background(ax, bg, domain, xlim, ylim, fuel_alpha)
    barbs = _barbs(ax, cfg, case, t, _main_run(summary))
    for j, xy in enumerate(history):                       # earlier hourly perimeters (animation)
        ax.plot(*_closed(xy), "-", color="#8c8c8c", lw=0.6, zorder=4,
                label="earlier perimeters (hourly)" if j == 0 else None)
    _draw_reference(ax, reference, cfg)
    for j, xy in enumerate(initial):
        ax.plot(*_closed(xy), "--", color="#555555", lw=0.9, zorder=6,
                label="initial perimeter" if j == 0 else None)
    if rates is not None:
        values, norm, cb_label = _spread_norm(cfg, rates)
        lc = _draw_gradient(ax, mean_rings, values, norm)
        cb = fig.colorbar(lc, ax=ax, orientation="horizontal", fraction=0.045, pad=0.1,
                          extend="max" if _plot_opts(cfg).get("spread_scale", "fixed") == "fixed" else "neither")
        cb.set_label(cb_label)
    else:
        for xy in mean_rings:
            ax.plot(*_closed(xy), "-", color="k", lw=2.0, zorder=6.5)
    _finish_map(ax, bg, domain, xlim, ylim)
    _legend(ax, xlim, ylim, fontsize=8, framealpha=0.9)
    what = "Ensemble-mean-wind run" if _main_run(summary) == "mean" else ""
    _title(ax, cfg, summary, what, t, _barb_note(cfg, summary, barbs))
    return fig, ax


def _animate_mean(cfg, case, summary, domain, bg, xlim, ylim, initial, reference,
                  rings, mean_times, mean_rates, fuel_alpha):
    """GIF of the spread map at every output step of the mean-wind run."""
    gif, history, main = _GifWriter(), [], _main_run(summary)
    for t in mean_times:
        fig, ax = _spread_frame(cfg, case, summary, domain, bg, xlim, ylim, initial, reference,
                                rings[(main, t)], mean_rates(t), t, _elapsed(t),
                                _time_label(cfg, summary["start_time_utc"], t), fuel_alpha,
                                history=list(history), dpi=ANIMATION_DPI)
        gif.add(fig)
        if t % 3600 == 0:
            history.extend(rings[(main, t)])
    name = "ensemble_mean_animation.gif" if main == "mean" else "spread_animation.gif"
    return gif.write(case / "output" / name, cfg)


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
