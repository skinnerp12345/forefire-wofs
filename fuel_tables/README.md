# fbfm40_forefire.csv — provenance (real derivation, 2026-09-01)

Supersedes the earlier placeholder (CLC-analog-row) version. This is a real
FBFM40 -> ForeFire fuel-table derivation, done in two steps:

## 1. Which columns actually matter?

Read `repo/forefire/src/propagation/Rothermel.cpp` (`getSpeed()`) directly.
With `propagationModel=Rothermel` (what this case uses), only **7 of the 23
CSV columns are ever read**: `Rhod`, `Md`, `sd`, `e`, `Sigmad`, `DeltaH`,
`Me`. Everything else (`Rhol`, `Ml`, `sl`, `Sigmal`, `stoch`, `RhoA`, `Ta`,
`Tau0`, `Deltah`, `Cp`, `Cpa`, `Ti`, `X0`, `r00`, `Blai`) is registered but
unused by this model -- presumably consumed by a separate Balbi
implementation sharing the same CSV schema. Those inert columns are carried
over unchanged from the existing shipped reference table (grass/shrub-like
rows) purely for schema compatibility; they have zero effect on this run.

## 2. Deriving the 7 real columns from the official SB40 table

Source: Scott & Burgan 2005, RMRS-GTR-153, Table 7 (fetched and read directly,
not from memory) for the 4 burnable FBFM40 codes present in the AOI:

| Code | Name | 1-hr/10-hr/100-hr/herb/woody load (t/ac) | SAV dead 1-hr (ft⁻¹) | Depth (ft) | Moisture of extinction |
|------|------|---|---|---|---|
| 101 GR1 | Short, sparse, dry-climate grass | 0.10/0/0/0.30/0 | 2200 | 0.4 | 15% |
| 102 GR2 | Low load, dry-climate grass (dominant, ~85% of AOI) | 0.10/0/0/1.00/0 | 2000 | 1.0 | 15% |
| 122 GS2 | Moderate load, dry-climate grass-shrub | 0.50/0.50/0/0.60/1.00 | 2000 | 1.5 | 15% |
| 161 TU1 | Low load, dry-climate timber-grass-shrub (1 pixel) | 0.20/0.90/1.50/0.20/0.90 | 2000 | 0.6 | 20% |

Ovendry fuel particle density (32 lb/ft³) and heat content (8000 BTU/lb) are
SB40 constants across all four models.

Exact unit conversions used, matching `Rothermel.cpp`'s own conversion
factors line-for-line (kg/m³ ↔ lb/ft³ ×0.06, m⁻¹ ↔ ft⁻¹ ×3.2808399, kg/m²
↔ lb/ft² ×0.2048, J/kg ↔ BTU/lb ×2326):
- `Rhod` = 32 lb/ft³ × 16.0185 = 512.59 kg/m³ (all four models; SB40 constant)
- `sd` = SAV(dead 1-hr, ft⁻¹) × 3.28084 m/ft
- `e` = depth(ft) × 0.3048 m/ft
- `Sigmad` = (1hr+10hr+100hr+herb+woody load, t/ac) × 0.224170 kg·m⁻²/(t/ac),
  **fully-cured assumption**: all live herb/woody load folded into dead load.
  Justified because `Rothermel.cpp` has no live-fuel/curing logic at all (no
  `Ml`/live-load terms appear in `getSpeed()`), and treating the fuelbed as
  cured is the standard, defensible choice for a dry/windy "potential
  outbreak" scenario -- same convention the *original* (pre-2005, non-dynamic)
  13 fuel models use.
- `DeltaH` = 8000 BTU/lb × 2326 J/kg per BTU/lb = 1.861e7 J/kg (matches the
  shipped reference table's own grass-row values exactly, which is a good
  independent consistency check that this conversion convention is right)
- `Me` = moisture of extinction / 100

`Md` (dead 1-hr fuel *moisture content* -- not moisture of extinction) is
**not** an SB40 fuel-model property; it's a real-time weather-driven
quantity. Placeholder value 0.03 (3%) used here = the standard "D1 (very
low)" dead-fuel-moisture scenario, chosen for consistency with a dry/windy
outbreak day. In this kit it is overridden per run by the config key
`fuel.dead_fuel_moisture` (applied to every burnable row, i.e. `e > 0`).

Non-burnable codes 91 (NB1, urban) and 99 (NB9, bare ground) keep `e=0`,
which `Rothermel.cpp` checks explicitly (`if (le==0) return 0;`) --
confirmed as the actual no-spread switch, not just a convention.

## Update 2026-09-01: extended for a larger (8x8 km) domain

The larger area exposed 5 more FBFM40 codes not present
in the original 4x4 km tile: 93 (NB3, agricultural, non-burnable), 98 (NB8,
open water, non-burnable), 121 (GS1, low load dry-climate grass-shrub), 147
(SH7, very high load dry-climate shrub), 188 (TL8, long-needle litter).
Added using the identical method above (93/98 -> e=0; 121/147/188 -> SB40
Table 7 values run through the same conversion). GS1/SH7/TL8 SB40 source
values: GS1 1h/herb/woody=0.20/0.50/0.65 t/ac, SAV 2000 ft⁻¹, depth 0.9 ft,
me 15%; SH7 1h/10h/100h/woody=3.50/5.30/2.20/3.40 t/ac, SAV 750 ft⁻¹, depth
6.0 ft, me 15%; TL8 1h/10h/100h=5.80/1.40/1.10 t/ac, SAV 1800 ft⁻¹, depth
0.3 ft, me 35%.

## Update: codes 103, 104, 142, 183, 185 (25x25 km domain)

Added when the domain grew to 25 km. Same method. Each row was checked on
2026-10-06 by back-converting it to SB40 units; all values match Table 7:

| Code | 1h/10h/100h/herb/woody (t/ac) | total × 0.224170 = `Sigmad` | SAV (ft⁻¹) → `sd` | depth (ft) → `e` | `me` |
|---|---|---|---|---|---|
| 103 GR3 | 0.10/0.40/0/1.50/0 | 2.00 → 0.44834 | 1500 → 4921.3 | 2.0 → 0.6096 | 0.30 |
| 104 GR4 | 0.25/0/0/1.90/0 | 2.15 → 0.48197 | 2000 → 6561.7 | 2.0 → 0.6096 | 0.15 |
| 142 SH2 | 1.35/2.40/0.75/0/3.85 | 8.35 → 1.87182 | 2000 → 6561.7 | 1.0 → 0.3048 | 0.15 |
| 183 TL3 | 0.50/2.20/2.80/0/0 | 5.50 → 1.23294 | 2000 → 6561.7 | 0.3 → 0.0914 | 0.20 |
| 185 TL5 | 1.15/2.50/4.40/0/0 | 8.05 → 1.80457 | 2000 → 6561.7 | 0.6 → 0.1829 | 0.25 |

Together these cover <0.02 % of the bundled example area (it is 72 % GR2,
15 % GS2, 11 % GR1).

`DeltaH` appears as both 1.861E7 and 1.8608E7 in the table; both are
8000 BTU/lb × 2326 (= 1.8608E7) at different rounding, and the 0.02 %
difference is negligible.

## Update: codes 144, 145, 162, 181, 182, 186, 189 (Smokehouse Creek, Texas panhandle)

Added when a 150 x 70 km LANDFIRE area around the Smokehouse Creek fire
contained them (together < 0.5 % of the area). Same method; values read from
Table 7 of Scott & Burgan (2005), RMRS-GTR-153. 162, 181, 182, 186 and 189
are the rows derived for the Ross fire in forefire-student-kit.

| Code | 1h/10h/100h/herb/woody (t/ac) | total × 0.224170 = `Sigmad` | SAV (ft⁻¹) → `sd` | depth (ft) → `e` | `me` |
|---|---|---|---|---|---|
| 144 SH4 | 0.85/1.15/0.20/0.00/2.55 | 4.75 → 1.06481 | 2000 → 6561.7 | 3.0 → 0.9144 | 0.30 |
| 145 SH5 | 3.60/2.10/0.00/0.00/2.90 | 8.60 → 1.92786 | 750 → 2460.6 | 6.0 → 1.8288 | 0.15 |
| 162 TU2 | 0.95/1.80/1.25/0.00/0.20 | 4.20 → 0.94151 | 2000 → 6561.7 | 1.0 → 0.3048 | 0.30 |
| 181 TL1 | 1.00/2.20/3.60/0/0 | 6.80 → 1.52436 | 2000 → 6561.7 | 0.2 → 0.061 | 0.30 |
| 182 TL2 | 1.40/2.30/2.20/0/0 | 5.90 → 1.32260 | 2000 → 6561.7 | 0.2 → 0.061 | 0.25 |
| 186 TL6 | 2.40/1.20/1.20/0/0 | 4.80 → 1.07602 | 2000 → 6561.7 | 0.3 → 0.0914 | 0.25 |
| 189 TL9 | 6.65/3.30/4.15/0/0 | 14.10 → 3.16080 | 1800 → 5905.5 | 0.6 → 0.1829 | 0.35 |

As for every row, live load is folded into dead load (fully cured).

## Update: codes 141, 162, 181, 182, 184, 186, 189 (Ross fire, Texas, 60x60 km domain)

Added 2026-10-14 when a LANDFIRE area around the Ross fire ignition
(32.76 N, 98.34 W) exposed them. Same method; values read from Table 7 of
the RMRS-GTR-153 PDF (fs.usda.gov) text, not from memory.

| Code | 1h/10h/100h/herb/woody (t/ac) | total × 0.224170 = `Sigmad` | SAV (ft⁻¹) → `sd` | depth (ft) → `e` | `me` |
|---|---|---|---|---|---|
| 141 SH1 | 0.25/0.25/0.00/0.15/1.30 | 1.95 → 0.43713 | 2000 → 6561.7 | 1.0 → 0.3048 | 0.15 |
| 162 TU2 | 0.95/1.80/1.25/0.00/0.20 | 4.20 → 0.94151 | 2000 → 6561.7 | 1.0 → 0.3048 | 0.30 |
| 181 TL1 | 1.00/2.20/3.60/0/0 | 6.80 → 1.52436 | 2000 → 6561.7 | 0.2 → 0.061 | 0.30 |
| 182 TL2 | 1.40/2.30/2.20/0/0 | 5.90 → 1.32260 | 2000 → 6561.7 | 0.2 → 0.061 | 0.25 |
| 184 TL4 | 0.50/1.50/4.20/0/0 | 6.20 → 1.38985 | 2000 → 6561.7 | 0.4 → 0.1219 | 0.25 |
| 186 TL6 | 2.40/1.20/1.20/0/0 | 4.80 → 1.07602 | 2000 → 6561.7 | 0.3 → 0.0914 | 0.25 |
| 189 TL9 | 6.65/3.30/4.15/0/0 | 14.10 → 3.16080 | 1800 → 5905.5 | 0.6 → 0.1829 | 0.35 |

As for every row, live load is folded into dead load (fully cured
assumption; see section 2).
