# ASCE 7-22 MWFRS Wind Loads — Velocity Pressure Profile, Wall Pressures, Base Shear & Roof Uplift

Read `data/wind.json` and perform the ASCE 7-22 Main Wind Force Resisting System (MWFRS) wind load analysis for the enclosed rigid building (wind acting normal to face `width_B_m = 24.0 m`).

## Engineering Specification
1. **Exposure Coefficient `Kz` & Velocity Pressure `qz` (kPa):**
   - For each level's `z_top_m` (clamped at `z_eff = max(z_top_m, z_min_m)`):
     `Kz = 2.01 * (z_eff / zg_m)^(2 / alpha)`.
   - Velocity pressure in kPa: `qz_kPa = 0.613 * Kz * Kzt * Kd * Ke * V^2 / 1000.0`.
   - Roof-level velocity pressure `qh_kPa` equals `qz_kPa` at `z = total_height_H_m` (`18.0 m`).
2. **External Wall Pressures & Band Lateral Forces:**
   - Windward pressure at each band (using `qz_kPa` at that band's `z_top_m`): `p_windward_i = qz_i * G * Cp_windward` (kPa).
   - Leeward suction (constant over height, using `qh_kPa`): `p_leeward = qh_kPa * G * Cp_leeward` (negative = suction away from leeward face, so net horizontal pressure across the building at band `i` is `p_net_i = p_windward_i - p_leeward`, since internal pressures cancel on opposite walls).
   - Band horizontal wind force: `F_i = p_net_i * width_B_m * band_height_m` (kN), acting at `centroid_z_m`.
   - Total wind base shear `base_shear_kN = sum(F_i)` and overturning moment `base_overturning_moment_kNm = sum(F_i * centroid_z_m)`.
   - Check `base_shear_ok` (`base_shear_kN <= allowable_base_shear_kN`).
3. **Peak Net Windward Wall & Roof Uplift Pressures (with Internal Pressure `±GCpi`):**
   - Peak inward windward pressure (negative internal pressure adds): `max_windward_net_kPa = qh_kPa * G * Cp_windward + qh_kPa * GCpi`.
   - Peak roof uplift suction (positive internal pressure adds; report as positive uplift magnitude): `roof_net_uplift_kPa = abs(qh_kPa * G * Cp_roof) + qh_kPa * GCpi`.

## Deliverables (3 required files)
1. `output/results.json` with exact keys:
   `Kz_levels` (list of 3 floats), `qz_levels_kPa` (list of 3 floats), `qh_kPa`, `p_leeward_kPa`, `band_net_pressures_kPa` (list of 3 floats), `band_forces_kN` (list of 3 floats), `base_shear_kN`, `base_overturning_moment_kNm`, `base_shear_ok`, `max_windward_net_kPa`, `roof_net_uplift_kPa`.
2. `output/wind_schedule.xlsx`: valid OOXML `.xlsx` containing the level-by-level `Kz`, `qz`, net pressures, band forces, and overturning moments with at least one Excel formula (`=SUM(...)`) and zero formula errors.
3. `output/report.md` (>600 bytes) with ASCE 7-22 derivation, band summary table, uplift check, and verdict.
