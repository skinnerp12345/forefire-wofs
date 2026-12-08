"""Plot helpers (no ForeFire needed)."""
import numpy as np

from ffkit.plotting import barb_subset


def test_barb_subset_spacing():
    idx = barb_subset(159, 1.0, 10)          # 1 km wind grid, barbs every ~10 km
    assert idx[0] == 5 and np.all(np.diff(idx) == 10) and idx[-1] < 159
    assert len(barb_subset(31, 1.0, 0.5)) == 31   # finer than the grid -> every point


def test_spread_rate_from_two_perimeters():
    from ffkit.plotting import spread_rates_kmh
    sq = lambda h: np.array([[-h, -h], [h, -h], [h, h], [-h, h]], float)   # km
    # a 2 km square grown to a 3 km square in 30 min: every vertex moved
    # sqrt(2) * 0.5 km (corners) -> 1.41 km/h at the corners
    r = spread_rates_kmh([sq(1.5)], [sq(1.0)], 1800)[0]
    assert np.allclose(r, np.sqrt(2) * 0.5 / 0.5)
    # an unchanged perimeter has zero spread
    assert np.allclose(spread_rates_kmh([sq(1.0)], [sq(1.0)], 300)[0], 0)


def test_percentile_scale_spans_0_to_100():
    from ffkit.plotting import _spread_norm
    vals, norm, _ = _spread_norm({"plot": {"spread_scale": "percentile"}},
                                 [np.array([0.0, 1.0]), np.array([2.0, 3.0])])
    assert np.allclose(np.concatenate(vals), [0, 100 / 3, 200 / 3, 100])


def test_probability_grid_matches_point_in_polygon():
    from matplotlib.path import Path as MplPath
    from ffkit.plotting import probability_grid
    t = np.linspace(0, 2 * np.pi, 300, endpoint=False)
    star = np.column_stack([5 + (3 + np.sin(5 * t)) * np.cos(t), 5 + (3 + np.sin(5 * t)) * np.sin(t)])
    sq = np.array([[1, 1], [4, 1], [4, 4], [1, 4]], float)
    xs, ys, prob = probability_grid({"a": [star], "b": [sq], "c": [star, sq]}, 4, (0, 10), (0, 10), 0.1)
    GX, GY = np.meshgrid(xs, ys)
    pts = np.column_stack([GX.ravel(), GY.ravel()])
    in_star = MplPath(star).contains_points(pts).reshape(GX.shape)
    in_sq = MplPath(sq).contains_points(pts).reshape(GX.shape)
    expect = (in_star.astype(int) + in_sq + (in_star | in_sq)) / 4
    assert (np.abs(prob - expect) < 1e-9).mean() > 0.995     # same except on exact edges


def test_animation_frames_have_one_size(tmp_path, monkeypatch):
    """Regression: frames after the first hour were drawn at a lower dpi, so
    the GIF showed small frames on top of the large first one."""
    import json
    from PIL import Image
    from ffkit import plotting
    sq = lambda h: np.array([[-h, -h], [h, -h], [h, h], [-h, h]], float) + 10
    rings = {("mean", t): [sq(1 + t / 3600)] for t in (1800, 3600, 5400)}
    cfg = {"plot": {"animation_frame_ms": 100, "wind_barbs": False, "barb_spacing_km": 10}}
    case = tmp_path
    (case / "output").mkdir()
    summary = {"case_name": "t", "start_time_utc": "2024-02-27T21:00:00Z"}
    domain = {"Lx": 20000.0, "Ly": 20000.0}
    seen = []
    real_save = Image.Image.save

    def spy(self, fp, *a, **kw):                     # record every frame's size
        seen.extend([self.size] + [f.size for f in kw.get("append_images", [])])
        return real_save(self, fp, *a, **kw)
    monkeypatch.setattr(Image.Image, "save", spy)
    plotting._animate_mean(cfg, case, summary, domain, ("none", None), (0, 20), (0, 20),
                           [sq(1)], [], rings, [1800, 3600, 5400],
                           lambda t: [np.full(4, t / 3600)], 0.5)
    assert len(seen) >= 3 and len(set(seen)) == 1    # frame 3 has an hourly "history" line


def test_elapsed_label():
    from ffkit.plotting import _elapsed
    assert (_elapsed(3600), _elapsed(18300), _elapsed(300)) == ("t+1 h", "t+5:05", "t+0:05")


def test_gif_palette_keeps_member_colours_exactly():
    import matplotlib.pyplot as plt
    from ffkit.plotting import _GifWriter, _key_colors
    w = _GifWriter(18)
    fig, ax = plt.subplots()
    ax.imshow(np.random.default_rng(0).random((50, 50, 3)))     # busy "background"
    w.add(fig)
    pal = w.palette.getpalette()[:768]
    colours = {tuple(pal[i:i + 3]) for i in range(0, 768, 3)}
    assert set(_key_colors(18)) <= colours
