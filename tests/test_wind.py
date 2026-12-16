"""Wind convention: direction is where the wind blows FROM (meteorological)."""
import pytest

from ffkit.wind import speed_dir_to_uv, uv_to_speed_dir


@pytest.mark.parametrize("direction, expected_uv", [
    (0, (0.0, -10.0)),     # north wind blows toward the south
    (90, (-10.0, 0.0)),    # east wind blows toward the west
    (180, (0.0, 10.0)),    # south wind blows toward the north
    (270, (10.0, 0.0)),    # west wind blows toward the east
])
def test_cardinal_directions(direction, expected_uv):
    u, v = speed_dir_to_uv(10.0, direction)
    assert u == pytest.approx(expected_uv[0], abs=1e-9)
    assert v == pytest.approx(expected_uv[1], abs=1e-9)


@pytest.mark.parametrize("speed, direction", [(5, 10), (10.7635, 225.9034), (13.75, 300), (2, 359.5)])
def test_round_trip(speed, direction):
    s, d = uv_to_speed_dir(*speed_dir_to_uv(speed, direction))
    assert s == pytest.approx(speed)
    assert d == pytest.approx(direction)


def test_example_matches_reference_run():
    # The reference run used u=7.73, v=7.49 m/s directly.
    u, v = speed_dir_to_uv(10.7635, 225.9034)
    assert u == pytest.approx(7.73, abs=1e-3)
    assert v == pytest.approx(7.49, abs=1e-3)


# ---- prescribed wind schedule (wind.source: schedule)
import numpy as np  # noqa: E402

from ffkit.wind import blend_schedules, schedule_frames, schedule_uv  # noqa: E402

SCHED = [{"t_hr": 1, "speed_ms": 10, "direction_deg": 180},
         {"t_hr": 2, "speed_ms": 10, "direction_deg": 270}]


def test_schedule_held_outside_and_blended_between():
    u, v = schedule_uv(SCHED, [0, 3600, 5400, 7200, 9000])
    assert np.allclose(u, [0, 0, 5, 10, 10], atol=1e-9)        # u/v blend, not speed/direction
    assert np.allclose(v, [10, 10, 5, 0, 0], atol=1e-9)


def test_blend_end_points_and_middle():
    low = [{"t_hr": 0, "speed_ms": 5, "direction_deg": 180}]
    high = [{"t_hr": 0, "speed_ms": 15, "direction_deg": 180}]
    assert blend_schedules(low, high, 0)[0]["speed_ms"] == pytest.approx(5)
    assert blend_schedules(low, high, 1)[0]["speed_ms"] == pytest.approx(15)
    assert blend_schedules(low, high, 0.8)[0]["speed_ms"] == pytest.approx(13)
    with pytest.raises(ValueError):
        blend_schedules(low, [{"t_hr": 1, "speed_ms": 15, "direction_deg": 180}], 0.5)


def test_schedule_frames_every_5_min_at_interval_middle():
    ext = {"nx": 4, "ny": 3}
    fr = schedule_frames(SCHED, 3 * 3600, ext)
    assert len(fr["t_s"]) == 36 and fr["t_s"][1] == 300
    assert fr["U"].shape == (36, 3, 4)
    k = 12                                                     # 3600-3900 s: wind at 3750 s
    u, v = schedule_uv(SCHED, 3750)
    assert np.allclose(fr["U"][k], u) and np.allclose(fr["V"][k], v)
