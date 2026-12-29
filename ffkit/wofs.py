"""
Read a series of WoFS summary files and turn their 10-m wind into the
time-varying, spatially varying wind fields ForeFire runs on.

WoFS (Warn-on-Forecast System) summary files ("ALL" files) look like
    wofs_ALL_<step>_<initdate>_<initHHMM>_<validHHMM>.nc
one file per 5-min forecast step, each holding ONE valid time for all
ensemble members (dimension `ne`, usually 18) on a 3 km Lambert grid
(dimensions lat x lon, 300 x 300). This module uses only:
    xlat, xlon   2-D cell-centre latitude / longitude. xlon is east-positive
                 (negative in the US) even though its units say degrees_west.
    u_10, v_10   10-m wind components, in KNOTS, shape (ne, lat, lon)
    times        from the FILE NAME (forecast start date + time, and the
                 valid clock time, rolled over to the next day after
                 midnight). The global attributes init_time / valid_time
                 are only a cross-check: some files label every time after
                 00 UTC one day early (docs/06_known_issues.md, issue 8).

How the wind gets into ForeFire (docs/09_wofs_ensemble.md):
  1. TIME: for each moment of the run we use the file whose valid time is
     NEAREST. The wind therefore changes in steps half-way between two
     valid times (`nearest_schedule`). ForeFire's own time-interpolating
     layers are buggy (docs/06_known_issues.md, issue 7), so the worker
     replaces a single-frame wind layer at every switch time instead.
  2. SPACE: a regular "wind grid" (default 1 km) covers the fire domain plus
     a margin (default 3 km) on every side; each wind-grid point takes the
     value of the NEAREST WoFS cell (`WindGrid`). ForeFire then interpolates
     bilinearly between wind-grid points. The margin is needed because
     ForeFire returns NaN wind within half a wind-grid cell of the layer edge.
  3. MEMBERS: each member becomes its own set of frames and its own ForeFire
     run; "mean" is the ensemble mean of u and v (not of speed).
"""
import glob
import json
import math
import re
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

import netCDF4
import numpy as np
import pyproj

KT_TO_MS = 0.514444
WOFS_DX_M = 3000.0


def _parse_time(text):
    return datetime.strptime(text, "%Y%m%d_%H%M%S").replace(tzinfo=timezone.utc)


def parse_utc(text):
    """'2026-05-18T23:00:00Z' (or with +00:00) -> aware UTC datetime."""
    return datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(timezone.utc)


NAME_RE = re.compile(r"wofs_ALL_\d+_(\d{8})_(\d{4})_(\d{4})\.nc$")


def name_times(path):
    """(init, valid) from a standard file name
    wofs_ALL_<step>_<YYYYMMDD>_<initHHMM>_<validHHMM>.nc, or None if the name
    does not match. The name gives the forecast start date; the valid time is
    the first time at or after the start with the valid HH:MM, so it rolls
    over to the next day after midnight (forecasts are much shorter than
    24 h)."""
    m = NAME_RE.search(Path(path).name)
    if not m:
        return None
    day, init_hm, valid_hm = m.groups()
    init = datetime.strptime(day + init_hm, "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
    valid = init.replace(hour=int(valid_hm[:2]), minute=int(valid_hm[2:]))
    if valid < init:
        valid += timedelta(days=1)
    return init, valid


def attribute_times(path):
    """(init, valid) from the global attributes init_time / valid_time."""
    with netCDF4.Dataset(path) as ds:
        return _parse_time(ds.getncattr("init_time")), _parse_time(ds.getncattr("valid_time"))


def file_times(path):
    """(init_time, valid_time) of one WoFS summary file, as UTC datetimes:
    from the file name when it has the standard form, else from the global
    attributes. (Attributes are not trusted first: in some series every file
    after 00 UTC has init_time and valid_time one day early, issue 8.)"""
    return name_times(path) or attribute_times(path)


def index_series(source):
    """List the WoFS files in a directory (or matching a glob pattern),
    sorted by valid time. Returns a list of dicts {path, init, valid}.
    Raises if no files are found or two files share a valid time; warns if
    the files come from more than one forecast (init time) or if the time
    step is irregular."""
    source = str(source)
    pattern = str(Path(source) / "wofs_ALL_*.nc") if Path(source).is_dir() else source
    paths = sorted(glob.glob(pattern))
    if not paths:
        raise FileNotFoundError(f"no WoFS summary files found for {pattern}")
    series, disagree = [], []
    for p in paths:
        init, valid = file_times(p)
        if name_times(p) is not None:
            try:
                if attribute_times(p) != (init, valid):
                    disagree.append(Path(p).name)
            except (AttributeError, KeyError, ValueError):
                pass                                   # no usable attributes: the name decides
        series.append({"path": str(Path(p).resolve()), "init": init, "valid": valid})
    if disagree:
        warnings.warn(f"{len(disagree)} of {len(paths)} WoFS files have init_time/valid_time "
                      f"attributes that disagree with their file names (first: {disagree[0]}); "
                      "using the times in the file names (docs/06_known_issues.md, issue 8)")
    series.sort(key=lambda s: s["valid"])
    valids = [s["valid"] for s in series]
    if len(set(valids)) != len(valids):
        raise ValueError("two WoFS files have the same valid time; use files from ONE forecast")
    inits = {s["init"] for s in series}
    if len(inits) > 1:
        warnings.warn(f"WoFS files come from {len(inits)} different forecasts (init times); "
                      "normally all files should be from one forecast")
    steps = {(b - a).total_seconds() for a, b in zip(valids, valids[1:])}
    if len(steps) > 1:
        warnings.warn(f"irregular WoFS time steps {sorted(steps)} s (missing files?)")
    return series


def nearest_schedule(valid_offsets_s, duration_s, max_hold_s=900.0):
    """Which file drives the wind when.

    valid_offsets_s: valid time of each file, in seconds after the run start,
                     sorted ascending (may be negative or beyond the run).
    Returns a list of (switch_time_s, file_index): file `file_index` is used
    from `switch_time_s` until the next entry's switch time. The first entry
    always starts at 0. Each file is used while it is the NEAREST in time;
    the switch happens half-way between two valid times.

    Before the first file / after the last one, the nearest file is simply
    held. Holding longer than `max_hold_s` triggers a warning, because the
    wind there is not a forecast for that time."""
    offs = list(valid_offsets_s)
    if offs != sorted(offs):
        raise ValueError("valid_offsets_s must be sorted")
    if offs[0] > max_hold_s:
        warnings.warn(f"run starts {offs[0] / 60:.0f} min before the first WoFS valid time; "
                      "the first file's wind is held over that period")
    if duration_s - offs[-1] > max_hold_s:
        warnings.warn(f"run ends {(duration_s - offs[-1]) / 60:.0f} min after the last WoFS valid "
                      "time; the last file's wind is held over that period")
    schedule = []
    for k in range(len(offs)):
        start = -math.inf if k == 0 else 0.5 * (offs[k - 1] + offs[k])
        end = math.inf if k == len(offs) - 1 else 0.5 * (offs[k] + offs[k + 1])
        if end <= 0 or start >= duration_s:
            continue
        schedule.append((max(start, 0.0), k))
    return schedule


class Grid:
    """Regular grid of wind points in the LOCAL domain frame, centred on the
    domain and `pad_m` larger on every side.

    Attributes: x0, y0 (local m of the SW corner of the grid), width, height
    (m), nx, ny, dx, xc, yc (cell centres)."""

    def __init__(self, domain, dx_m=1000.0, pad_m=3000.0):
        if pad_m < 0.5 * dx_m:
            raise ValueError("pad_m must be at least half of dx_m (ForeFire NaN edge)")
        self.dx = float(dx_m)
        self.nx = int(math.ceil((domain["Lx"] + 2 * pad_m) / dx_m))
        self.ny = int(math.ceil((domain["Ly"] + 2 * pad_m) / dx_m))
        self.width, self.height = self.nx * self.dx, self.ny * self.dx
        # centre the grid on the domain
        self.x0 = 0.5 * (domain["Lx"] - self.width)
        self.y0 = 0.5 * (domain["Ly"] - self.height)
        self.xc = self.x0 + (np.arange(self.nx) + 0.5) * self.dx
        self.yc = self.y0 + (np.arange(self.ny) + 0.5) * self.dx

    def extent(self):
        return {"x0": self.x0, "y0": self.y0, "width": self.width, "height": self.height,
                "nx": self.nx, "ny": self.ny, "dx": self.dx}


class WindGrid(Grid):
    """A Grid plus the nearest-WoFS-cell lookup for every point: jj, ii (WoFS
    row/column of the nearest WoFS cell, shape (ny, nx))."""

    def __init__(self, domain, wofs_path, dx_m=1000.0, pad_m=3000.0):
        super().__init__(domain, dx_m, pad_m)
        with netCDF4.Dataset(wofs_path) as ds:
            xlat = np.asarray(ds["xlat"][:], dtype=float)
            xlon = np.asarray(ds["xlon"][:], dtype=float)
        # WoFS cell centres -> local domain meters (true projection)
        to_proj = pyproj.Transformer.from_crs("EPSG:4326", domain["crs_wkt"], always_xy=True)
        wx, wy = to_proj.transform(xlon, xlat)
        wx, wy = wx - domain["left"], wy - domain["bottom"]
        # only cells near the grid matter (fast brute-force nearest search)
        margin = 3 * WOFS_DX_M
        near = ((wx > self.x0 - margin) & (wx < self.x0 + self.width + margin) &
                (wy > self.y0 - margin) & (wy < self.y0 + self.height + margin))
        if not near.any():
            raise ValueError("the fire domain is outside the WoFS domain")
        cj, ci = np.nonzero(near)
        cx, cy = wx[near], wy[near]
        gx, gy = np.meshgrid(self.xc, self.yc)
        d2 = (gx.ravel()[:, None] - cx[None, :]) ** 2 + (gy.ravel()[:, None] - cy[None, :]) ** 2
        best = d2.argmin(axis=1)
        dist = np.sqrt(d2[np.arange(best.size), best])
        # a grid point farther than one WoFS cell diagonal from any cell centre
        # is off the edge of the WoFS domain
        if dist.max() > WOFS_DX_M * math.sqrt(2):
            raise ValueError(
                f"part of the wind grid is outside the WoFS domain (nearest WoFS cell up to "
                f"{dist.max() / 1000:.1f} km away). Move the fire domain at least "
                f"{(pad_m + WOFS_DX_M) / 1000:.0f} km inside the WoFS domain.")
        self.jj = cj[best].reshape(self.ny, self.nx)
        self.ii = ci[best].reshape(self.ny, self.nx)
        self.wofs_shape = xlat.shape


def member_names(n_members, members="all", include_mean=True):
    """['m01', ..., 'm18'] (+ 'mean'), or the selected subset.
    `members` is 'all' or a list of 1-based member numbers."""
    nums = list(range(1, n_members + 1)) if members == "all" else [int(m) for m in members]
    bad = [m for m in nums if not 1 <= m <= n_members]
    if bad:
        raise ValueError(f"members {bad} do not exist (files have {n_members} members)")
    names = [f"m{m:02d}" for m in nums]
    return names + (["mean"] if include_mean else [])


def n_members(path):
    with netCDF4.Dataset(path) as ds:
        return ds.dimensions["ne"].size


def read_fields(path, grid, names):
    """u, v (m/s) on the wind grid for each member name, from ONE file.
    Returns {name: (U, V)}, each array (ny, nx) with row 0 = south."""
    with netCDF4.Dataset(path) as ds:
        u_all = np.ma.filled(ds["u_10"][:], np.nan)[:, grid.jj, grid.ii] * KT_TO_MS
        v_all = np.ma.filled(ds["v_10"][:], np.nan)[:, grid.jj, grid.ii] * KT_TO_MS
    out = {}
    for name in names:
        if name == "mean":
            U, V = u_all.mean(axis=0), v_all.mean(axis=0)
        else:
            k = int(name[1:]) - 1
            U, V = u_all[k], v_all[k]
        if not (np.isfinite(U).all() and np.isfinite(V).all()):
            raise ValueError(f"missing (NaN) wind in {path} for {name} inside the wind grid")
        out[name] = (U.astype("f8"), V.astype("f8"))
    return out


def build_member_frames(series, schedule, grid, names):
    """Read every scheduled file once and return {name: {"t_s", "U", "V",
    "files"}} with U, V of shape (n_frames, ny, nx)."""
    frames = {n: {"t_s": [], "U": [], "V": [], "files": []} for n in names}
    for t_s, k in schedule:
        fields = read_fields(series[k]["path"], grid, names)
        for n in names:
            frames[n]["t_s"].append(float(t_s))
            frames[n]["U"].append(fields[n][0])
            frames[n]["V"].append(fields[n][1])
            frames[n]["files"].append(Path(series[k]["path"]).name)
    for n in names:
        frames[n]["U"] = np.array(frames[n]["U"])
        frames[n]["V"] = np.array(frames[n]["V"])
        frames[n]["t_s"] = np.array(frames[n]["t_s"])
    return frames


def save_frames(path, member_frames, grid):
    """Write one member's frames to the .npz file the worker reads."""
    ext = grid.extent()
    np.savez(path, t_s=member_frames["t_s"], U=member_frames["U"], V=member_frames["V"],
             extent=json.dumps(ext), files=json.dumps(member_frames["files"]))


def load_frames(path):
    z = np.load(path)
    return {"t_s": z["t_s"], "U": z["U"], "V": z["V"],
            "extent": json.loads(str(z["extent"])), "files": json.loads(str(z["files"]))}


def frame_mean_wind(member_frames, schedule_end_s):
    """Time-weighted, domain-mean (u, v) of one member's frames over
    [0, schedule_end_s]: used for the head-run metric and edge warning."""
    t = list(member_frames["t_s"]) + [schedule_end_s]
    w = np.diff(t)
    u = float(np.sum(w * member_frames["U"].mean(axis=(1, 2))) / np.sum(w))
    v = float(np.sum(w * member_frames["V"].mean(axis=(1, 2))) / np.sum(w))
    return u, v


def series_info(source, domain=None):
    """Human-readable summary for `ffkit-wofs-info`."""
    series = index_series(source)
    first = series[0]["path"]
    with netCDF4.Dataset(first) as ds:
        xlat, xlon = ds["xlat"][:], ds["xlon"][:]
        ne = ds.dimensions["ne"].size
    lines = [
        f"{len(series)} files, init {series[0]['init']:%Y-%m-%d %H:%M} UTC, valid "
        f"{series[0]['valid']:%Y-%m-%d %H:%M} -> {series[-1]['valid']:%Y-%m-%d %H:%M} UTC",
        f"{ne} members, grid {xlat.shape[0]} x {xlat.shape[1]}",
        f"lat {float(xlat.min()):.2f} .. {float(xlat.max()):.2f}, "
        f"lon {float(xlon.min()):.2f} .. {float(xlon.max()):.2f}",
    ]
    if domain is not None:
        try:
            g = WindGrid(domain, first)
            lines.append(f"fire domain is inside the WoFS domain; wind grid {g.nx} x {g.ny} "
                         f"at {g.dx:g} m")
        except ValueError as exc:
            lines.append(f"PROBLEM: {exc}")
    return "\n".join(lines)
