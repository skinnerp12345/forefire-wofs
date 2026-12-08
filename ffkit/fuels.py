"""
Fuel-table helpers.

Two files in fuel_tables/ describe fuels, keyed by the FBFM40 code found in
LANDFIRE band 4:

  fbfm40_forefire.csv  -- physical properties ForeFire's Rothermel model reads
                          (';'-separated, `Index` column = FBFM40 code).
                          See fuel_tables/README.md for how each value was derived.
  fuel_styles.csv      -- display name + map color for each code (plotting only).

Every code present in a LANDFIRE raster MUST have a row in both files.
`check_codes` enforces this before a case is built.

`apply_nonburnable_fill` optionally replaces non-burnable cells (roads,
farmland, ...) in the fuel GRID of one case, driven by the config key
`fuel.nonburnable_fill`. The LANDFIRE file and the tables are never changed.

Slowing fuels down (config `fuel.spread_factors` and the `spread_factor` of a
fill rule): ForeFire's Rothermel spread rate is proportional to a fuel's heat
content `DeltaH` (propagation/Rothermel.cpp: R ~ I_R ~ DeltaH), so a copy of a
fuel row with DeltaH x f spreads at f x the speed. Exception: with
windReductionFactor < 1 the wind effect is capped at 96.81 I_R^(1/3), so
light grasses in strong wind slow a little MORE than f. A fill rule's
replaced cells get "slowed copy" codes from SLOW_CODE_START up (ForeFire
accepts fuel codes < 1024), each a copy of its base fuel with DeltaH x f.
"""
import csv

import numpy as np

from . import ROOT

FUEL_TABLE = ROOT / "fuel_tables" / "fbfm40_forefire.csv"
FUEL_STYLES = ROOT / "fuel_tables" / "fuel_styles.csv"


def read_fuel_table(path=FUEL_TABLE):
    """Return (header list, list of row dicts) from the ';'-separated table."""
    with open(path) as f:
        reader = csv.DictReader(f, delimiter=";")
        return reader.fieldnames, list(reader)


def read_fuel_styles(path=FUEL_STYLES):
    """Return {code: (name, color)}."""
    with open(path) as f:
        return {int(r["code"]): (r["name"], r["color"]) for r in csv.DictReader(f)}


def check_codes(codes_present):
    """Raise ValueError listing any FBFM40 code missing from either table."""
    _, rows = read_fuel_table()
    in_table = {int(r["Index"]) for r in rows}
    in_styles = set(read_fuel_styles())
    problems = []
    missing_table = sorted(set(codes_present) - in_table)
    missing_styles = sorted(set(codes_present) - in_styles)
    if missing_table:
        problems.append(f"  not in {FUEL_TABLE.name}: {missing_table}")
    if missing_styles:
        problems.append(f"  not in {FUEL_STYLES.name}: {missing_styles}")
    if problems:
        raise ValueError(
            "The LANDFIRE raster contains FBFM40 fuel codes this kit doesn't know yet:\n"
            + "\n".join(problems)
            + "\nAdd a row for each (see docs/08_extending.md, 'Adding a fuel code') and rebuild.")


SLOW_CODE_START = 600
MAX_FUEL_CODE = 1023          # ForeFire's FuelDataLayer: MAXNUMFUELS = 1024


def write_case_fuel_table(out_path, dead_fuel_moisture=None, spread_factors=None, slowed=None):
    """Copy the master fuel table into a case folder, optionally overriding
    the dead fuel moisture `Md` for every BURNABLE fuel (fuel depth e > 0).
    Non-burnable rows (e = 0) are left untouched: ForeFire never spreads
    fire through them regardless of moisture.

    spread_factors: {code: f} scales that fuel's DeltaH (its spread rate) by f
                    everywhere it occurs (config fuel.spread_factors).
    slowed:         {new_code: (base_code, f)} from apply_nonburnable_fill:
                    adds a copy of base_code's row (after spread_factors)
                    with DeltaH x f under new_code."""
    header, rows = read_fuel_table()
    for r in rows:
        f = (spread_factors or {}).get(int(r["Index"]))
        if f is not None:
            r["DeltaH"] = repr(float(r["DeltaH"]) * f)
    by_code = {int(r["Index"]): r for r in rows}
    for new_code, (base, f) in sorted((slowed or {}).items()):
        r = dict(by_code[base])
        r["Index"] = str(new_code)
        r["DeltaH"] = repr(float(r["DeltaH"]) * f)
        rows.append(r)
    if dead_fuel_moisture is not None:
        for r in rows:
            if float(r["e"]) > 0:
                r["Md"] = repr(float(dead_fuel_moisture))
    with open(out_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=header, delimiter=";", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def burnable_codes():
    """Codes whose fuel-bed depth `e` is > 0 (ForeFire spreads fire through them)."""
    _, rows = read_fuel_table()
    return {int(r["Index"]) for r in rows if float(r["e"]) > 0}


def _window_reduce(mask, k, op, pad):
    """Combine every cell of `mask` with its k x k neighbourhood (k odd) using
    `op` (np.logical_and = erosion, np.logical_or = dilation)."""
    r = k // 2
    p = np.pad(mask, r, constant_values=pad)
    out = np.full(mask.shape, pad)
    h, w = mask.shape
    for dy in range(k):
        for dx in range(k):
            out = op(out, p[dy:dy + h, dx:dx + w])
    return out


def narrow_parts(mask, width_cells):
    """Cells of `mask` that are NOT covered by any width_cells x width_cells
    square lying entirely inside `mask`, i.e. the parts of features narrower
    than width_cells (a morphological opening). Roads 1-2 cells wide go;
    lakes and towns stay."""
    k = width_cells if width_cells % 2 else width_cells + 1
    opened = _window_reduce(_window_reduce(mask, k, np.logical_and, True), k, np.logical_or, False)
    return mask & ~opened


def _fill_from_neighbors(grid, todo, burnable, max_iter=200):
    """Give each `todo` cell the most common burnable code among its 8
    neighbours, working inward from the edges until nothing changes. Ties go
    to the lowest code. Returns the number of cells left unfilled (cells with
    no burnable cell anywhere nearby, e.g. a road between two lakes)."""
    burn = np.array(sorted(burnable))
    h, w = grid.shape
    for _ in range(max_iter):
        ys, xs = np.nonzero(todo)
        if ys.size == 0:
            break
        cand = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == dx == 0:
                    continue
                yy, xx = ys + dy, xs + dx
                inside = (yy >= 0) & (yy < h) & (xx >= 0) & (xx < w)
                yy, xx = np.clip(yy, 0, h - 1), np.clip(xx, 0, w - 1)
                code = grid[yy, xx]
                ok = inside & ~todo[yy, xx] & np.isin(code, burn)
                cand.append(np.where(ok, code, 0))
        cand = np.stack(cand)
        codes = np.unique(cand[cand > 0])
        if codes.size == 0:
            break
        counts = np.stack([(cand == c).sum(axis=0) for c in codes])
        has = counts.max(axis=0) > 0
        grid[ys[has], xs[has]] = codes[counts.argmax(axis=0)][has]
        todo[ys[has], xs[has]] = False
    return int(todo.sum())


def apply_nonburnable_fill(fbfm, rules, cell_m):
    """Apply the `fuel.nonburnable_fill` rules (in order) to a fuel grid.

    Each rule: {codes: [..], fill: "neighbors" | <burnable code>,
                max_width_m: <m> | None, spread_factor: <f> | None}
    With max_width_m, only parts of features narrower than that are replaced
    (rounded to a whole, odd number of cells). With spread_factor < 1 the
    replaced cells burn at that fraction of their new fuel's speed: they get
    slowed-copy codes. Slowing happens after ALL rules are filled, so a
    "neighbors" fill sees ordinary fuel codes.

    Returns (new grid, report, slowed): report has one dict per rule with
    the cells changed; slowed is {new_code: (base_code, factor)} for
    write_case_fuel_table."""
    grid = np.array(fbfm, copy=True)
    burnable = burnable_codes()
    report, replaced = [], []
    for rule in rules or []:
        mask = np.isin(grid, rule["codes"])
        width = rule.get("max_width_m")
        if width is not None:
            mask = narrow_parts(mask, max(1, int(round(width / cell_m))))
        n = int(mask.sum())
        unfilled = 0
        if rule["fill"] == "neighbors":
            todo = mask.copy()
            unfilled = _fill_from_neighbors(grid, todo, burnable)
            replaced.append(mask & ~todo)
        else:
            grid[mask] = int(rule["fill"])
            replaced.append(mask)
        report.append({**rule, "cells_replaced": n - unfilled, "cells_unfilled": unfilled})

    # slowed copies: one new code per (base fuel, factor), in a fixed order so
    # plotting reproduces exactly the codes the build used
    pairs = set()
    for rule, cells in zip(rules or [], replaced):
        f = rule.get("spread_factor")
        if f is not None and f != 1:
            pairs |= {(int(b), float(f)) for b in np.unique(grid[cells])}
    slowed = {}
    for k, (base, f) in enumerate(sorted(pairs, key=lambda p: (-p[1], p[0]))):
        code = SLOW_CODE_START + k
        if code > MAX_FUEL_CODE:
            raise ValueError(f"too many slowed fuel copies ({len(pairs)}): ForeFire accepts fuel "
                             f"codes up to {MAX_FUEL_CODE}")
        slowed[code] = (base, f)
    code_of = {v: c for c, v in slowed.items()}
    for rule, cells, rep in zip(rules or [], replaced, report):
        f = rule.get("spread_factor")
        if f is None or f == 1:
            continue
        sub = grid[cells]
        for b in np.unique(sub):
            sub[sub == b] = code_of[(int(b), float(f))]
        grid[cells] = sub
        rep["slowed_codes"] = sorted(c for c, (b, ff) in slowed.items() if ff == float(f))
    return grid, report, slowed


def base_codes(codes, slowed):
    """Map slowed-copy codes back to the fuel they copy."""
    return sorted({slowed[c][0] if c in slowed else c for c in codes})


def styles_with_slowed(styles, slowed):
    """Fuel styles plus an entry for every slowed copy (base colour, name
    marked with the factor)."""
    out = dict(styles)
    for code, (base, f) in slowed.items():
        name, color = styles[base]
        out[code] = (f"{name} (spread x{f:g})", color)
    return out
