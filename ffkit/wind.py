"""
Wind-convention helpers: meteorological speed/direction <-> (u, v) components.

ForeFire wants the wind as Cartesian components:
    u = eastward component  (m/s, positive = blowing TOWARD the east)
    v = northward component (m/s, positive = blowing TOWARD the north)

Meteorologists (and this kit's config file) describe wind by the direction it
blows FROM, in degrees clockwise from north. The two conventions point in
OPPOSITE directions, which is the classic source of sign errors:

    direction_deg | wind blows FROM | fire is pushed TOWARD |   u  |   v
    --------------+-----------------+-----------------------+------+-----
          0       |     north       |        south          |   0  |  -S
         90       |     east        |        west           |  -S  |   0
        180       |     south       |        north          |   0  |  +S
        270       |     west        |        east           |  +S  |   0
        225       |   southwest     |      northeast        | +.71S| +.71S

Formulas:  u = -S * sin(theta),  v = -S * cos(theta)
"""
import math

import numpy as np


def speed_dir_to_uv(speed_ms, direction_deg):
    """Convert speed (m/s) + meteorological direction (deg FROM, clockwise
    from north) to (u, v) in m/s."""
    theta = math.radians(direction_deg)
    return -speed_ms * math.sin(theta), -speed_ms * math.cos(theta)


def uv_to_speed_dir(u, v):
    """Inverse of `speed_dir_to_uv`. Returns (speed_ms, direction_deg) with
    direction in [0, 360)."""
    speed = math.hypot(u, v)
    direction = (270.0 - math.degrees(math.atan2(v, u))) % 360.0
    return speed, direction


# ---------------------------------------------------------------------------
# Prescribed wind that changes in time (config `wind.source: schedule`)
#
# A list of {t_hr, speed_ms, direction_deg} (t_hr = hours after the run
# start), the same everywhere in the domain. Between entries the wind is
# blended linearly in u and v (so the direction turns the short way); before
# the first and after the last entry it is held. The run uses it exactly like
# WoFS wind: one uniform frame every SCHEDULE_DT_S, swapped into ForeFire by
# the worker (wofs.py explains the mechanism).
# ---------------------------------------------------------------------------
SCHEDULE_DT_S = 300.0


def schedule_uv(schedule, t_s):
    """(u, v) at time(s) t_s (seconds since the run start)."""
    times = np.array([e["t_hr"] for e in schedule], float) * 3600
    uv = np.array([speed_dir_to_uv(e["speed_ms"], e["direction_deg"]) for e in schedule])
    t = np.asarray(t_s, float)
    return np.interp(t, times, uv[:, 0]), np.interp(t, times, uv[:, 1])


def blend_schedules(low, high, alpha):
    """low + alpha * (high - low), in u and v, entry by entry (both lists
    must have the same t_hr values). alpha = 0 gives `low`, 1 gives `high`."""
    if [e["t_hr"] for e in low] != [e["t_hr"] for e in high]:
        raise ValueError("wind.blend: low and high must list the same t_hr values")
    out = []
    for lo, hi in zip(low, high):
        ul, vl = speed_dir_to_uv(lo["speed_ms"], lo["direction_deg"])
        uh, vh = speed_dir_to_uv(hi["speed_ms"], hi["direction_deg"])
        speed, direction = uv_to_speed_dir(ul + alpha * (uh - ul), vl + alpha * (vh - vl))
        out.append({"t_hr": lo["t_hr"], "speed_ms": round(speed, 3),
                    "direction_deg": round(direction, 2)})
    return out


def schedule_frames(schedule, duration_s, extent, dt_s=SCHEDULE_DT_S):
    """Uniform wind frames for the worker: {"t_s", "U", "V", "files"} with
    one frame starting every dt_s, holding the wind at the middle of its
    interval. U, V have shape (n_frames, ny, nx) of the grid `extent`."""
    starts = np.arange(0.0, duration_s, dt_s)
    u, v = schedule_uv(schedule, starts + 0.5 * dt_s)
    ones = np.ones((len(starts), extent["ny"], extent["nx"]))
    return {"t_s": starts, "U": u[:, None, None] * ones, "V": v[:, None, None] * ones,
            "files": ["schedule"] * len(starts)}
