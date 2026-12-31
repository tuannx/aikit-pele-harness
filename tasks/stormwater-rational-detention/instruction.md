# Site Stormwater — Rational Peak Runoff, Detention Volume & Manning Pipe Culvert Sizing

Read `data/site.json` and evaluate pre- vs. post-development peak stormwater runoff, required detention storage volume, and the smallest qualifying concrete storm culvert diameter.

## Engineering Specification
1. **Composite Runoff Coefficient & Rational Method Peak Flows (SI):**
   - `total_area_ha = sum(area_ha)`, area-weighted `C_composite = sum(area_ha * C) / total_area_ha`.
   - SI Rational formula (`I` in mm/hr, `A` in ha -> `Q` in m³/s): `Q = C * I * A / 360.0`.
   - Compute `Q_pre_m3_s` (using `C_pre_dev`), `Q_post_m3_s` (using `C_composite`), and `delta_Q_m3_s = Q_post_m3_s - Q_pre_m3_s`.
2. **Required Detention Pond Volume:**
   - Storm duration in seconds `t_d_sec = storm_duration_min * 60.0`.
   - Modified Rational detention storage volume: `detention_volume_m3 = delta_Q_m3_s * t_d_sec`.
3. **Full-Flow Concrete Culvert Sizing (Manning Equation):**
   - For each standard diameter `D_mm` in `catalog_diameters_mm` (`D = D_mm / 1000.0`):
     - Full area `A = pi * D^2 / 4`, hydraulic radius `Rh = D / 4`.
     - Full capacity `Q_full = (1 / n) * A * (Rh^(2/3)) * sqrt(slope)`.
     - Full velocity `v_full = Q_full / A`.
   - Select the **smallest** diameter with `Q_full >= Q_post_m3_s`: report `selected_diameter_mm`, `selected_Q_full_m3_s`, `selected_v_full_m_s`, `capacity_utilization = Q_post_m3_s / selected_Q_full_m3_s`, and `self_cleansing_ok` (`selected_v_full_m_s >= min_self_cleansing_v_m_s`).

## Deliverables (3 required outputs)
1. `output/results.json` with exact keys:
   `total_area_ha`, `C_composite`, `Q_pre_m3_s`, `Q_post_m3_s`, `delta_Q_m3_s`, `detention_volume_m3`, `selected_diameter_mm`, `selected_Q_full_m3_s`, `selected_v_full_m_s`, `capacity_utilization`, `self_cleansing_ok`.
2. `output/report.md` (>600 bytes) with catchment breakdown, runoff & detention summary, Manning catalog table, and verdict.
3. `output/submission.zip` containing non-empty files `results.json`, `report.md`, and `hydrology.csv`.
