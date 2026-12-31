# 4-Story Steel Frame — ASCE 7 ELF, Story Drift, P-Delta & Lightest W-Column Selection

Read `data/frame.json` and perform the full multi-story seismic lateral analysis, P-Delta stability check, and lightest qualifying steel column selection.

## Engineering Specification
1. **ASCE 7 Equivalent Lateral Force (ELF) Base Shear:**
   - Total seismic weight `W_total_kN = sum(weight_kN)`.
   - `Cs_raw = Sds / (R / Ie)`, `Cs_max = Sd1 / (T_sec * R / Ie)`, `Cs_min = max(0.044 * Sds * Ie, 0.01)`; if `S1 >= 0.6`, also enforce `Cs_min = max(Cs_min, 0.5 * S1 / (R / Ie))`.
   - Governing `Cs_governing = max(Cs_min, min(Cs_raw, Cs_max))` and `base_shear_kN = Cs_governing * W_total_kN`.
2. **Vertical Force Distribution (`k` exponent):**
   - For `T <= 0.5s`: `k = 1.0`; for `T >= 2.5s`: `k = 2.0`; for `0.5 < T < 2.5`: linear interpolation `k = 1.0 + 0.5 * (T_sec - 0.5)`.
   - Elevation `h_x` is cumulative height from base (`h_1 = 4.5`, `h_2 = 8.3`, `h_3 = 12.1`, `h_4 = 15.9 m`).
   - `C_vx = (w_x * h_x^k) / sum(w_i * h_i^k)`, story lateral force `F_x = C_vx * base_shear_kN`, story shear `V_x = sum_{i >= x} F_i`, and base overturning moment `base_overturning_moment_kNm = sum(F_x * h_x)`.
3. **Inelastic Story Drift & P-Delta Stability:**
   - Elastic story drift `delta_xe = V_x / k_lateral_kN_per_m` (in meters).
   - Amplified inelastic story drift `delta_x = Cd * delta_xe / Ie` (meters), drift ratio `drift_ratio_x = delta_x / height_m`.
   - P-Delta stability coefficient `theta_x = (gravity_P_kN * delta_x) / (V_x * height_m * Cd)`.
   - Report `max_drift_ratio`, `governing_drift_story`, `drift_ok` (`max_drift_ratio <= drift_limit_ratio`), `max_theta`, `p_delta_ok` (`max_theta <= p_delta_theta_max`).
4. **Lightest Qualifying Column Section (AISC Elastic/Inelastic Buckling):**
   - For each section in `column_check.catalog`:
     - `Fe = pi^2 * E / (KL / r)^2` (in MPa, where `r = sqrt(I_min / A)`).
     - `Fy / Fe <= 2.25`: `Fcr = (0.658^(Fy / Fe)) * Fy`; else `Fcr = 0.877 * Fe`.
     - Design axial capacity `phi_Pn_kN = phi_c * Fcr * A` (kN).
   - Select the **lightest** (`min mass_kg_per_m`) section with `phi_Pn_kN >= factored_axial_Pu_kN`: report `selected_section`, `selected_phi_Pn_kN`, and `selected_utilization = Pu / phi_Pn_kN`.

## Deliverables (3 required files)
1. `output/results.json` with exact keys:
   `W_total_kN`, `Cs_governing`, `base_shear_kN`, `k_exponent`, `story_forces_kN` (list of 4 floats, story 1..4), `story_shears_kN` (list of 4 floats, story 1..4), `base_overturning_moment_kNm`, `max_drift_ratio`, `governing_drift_story`, `drift_ok`, `max_theta`, `p_delta_ok`, `selected_section`, `selected_phi_Pn_kN`, `selected_utilization`.
2. `output/schedule.xlsx`: valid OOXML Excel workbook containing a story force/drift/P-Delta summary table with at least one Excel formula (e.g. `=SUM(...)`) and zero Excel formula errors (`#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, `#N/A`, `#NUM!`).
3. `output/report.md` (>600 bytes) with story-by-story table, P-Delta check, column catalog comparison, and engineering verdict.
