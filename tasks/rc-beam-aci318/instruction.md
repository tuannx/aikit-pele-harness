# ACI 318-19 Reinforced Concrete Beam — Flexural Rebar Optimization & Shear Stirrup Design

Read `data/rc_beam.json` and perform the ACI 318-19 strength design of a simply supported rectangular reinforced concrete beam.

## Engineering Specification
1. **Factored Governing Loads (`1.4D` vs `1.2D + 1.6L`):**
   - Compute `wu_governing_kN_per_m = max(1.4 * wD, 1.2 * wD + 1.6 * wL)`.
   - Compute `Mu_kNm = wu_governing * L^2 / 8` and support shear `Vu_kN = wu_governing * L / 2`.
2. **Required Flexural Steel (`phi = 0.90` tension-controlled assumption):**
   - Whitney factor `beta1 = max(0.65, min(0.85, 0.85 - 0.05 * (fc - 28.0) / 7.0))`.
   - `Rn_MPa = (Mu_kNm * 1e6) / (0.90 * b * d^2)`.
   - `rho_req = (0.85 * fc / fy) * (1 - sqrt(1 - 2 * Rn_MPa / (0.85 * fc)))`, `As_req_mm2 = rho_req * b * d`.
   - `As_min_mm2 = max(0.25 * sqrt(fc) / fy, 1.4 / fy) * b * d`, `As_gov_mm2 = max(As_req_mm2, As_min_mm2)`.
3. **Minimum-Area Rebar Selection & Strain Verification:**
   - Evaluate all single-size bar options `(size, n)` with `min_bars <= n <= max_bars` and `n * area_mm2 >= As_gov_mm2`.
   - Select the option with the **smallest provided steel area `As_prov_mm2`** (break ties by fewer bars).
   - Report `selected_bar_size`, `selected_bar_count`, `As_prov_mm2`.
   - Compute Whitney depth `a_mm = As_prov * fy / (0.85 * fc * b)`, neutral axis `c_mm = a_mm / beta1`, net tensile strain `epsilon_t = 0.003 * (d - c_mm) / c_mm`, `tension_controlled_ok` (`epsilon_t >= 0.005`), and design flexural capacity `phi_Mn_kNm = 0.90 * As_prov * fy * (d - a_mm / 2) / 1e6`.
4. **Shear Design (ACI 318):**
   - Concrete shear strength `Vc_kN = 0.17 * sqrt(fc) * b * d / 1000`.
   - Required steel shear `Vs_req_kN = max(0.0, Vu_kN / phi_v - Vc_kN)`.
   - Required 2-leg stirrup spacing `s_req_mm = (Av_2leg_mm2 * fyt_MPa * d) / (Vs_req_kN * 1000)` (if `Vs_req_kN > 0`), `s_max_mm = min(d / 2, max_spacing_cap_mm)`, governing `s_gov_mm = min(s_req_mm, s_max_mm)`.

## Deliverables (3 required files)
1. `output/results.json` with exact keys:
   `wu_governing_kN_per_m`, `Mu_kNm`, `Vu_kN`, `beta1`, `As_req_mm2`, `As_min_mm2`, `selected_bar_size`, `selected_bar_count`, `As_prov_mm2`, `a_mm`, `epsilon_t`, `tension_controlled_ok`, `phi_Mn_kNm`, `Vc_kN`, `Vs_req_kN`, `s_gov_mm`.
2. `output/rebar_schedule.xlsx`: valid OOXML `.xlsx` workbook containing load combinations, rebar option comparison, and shear stirrup summary with at least one Excel formula (`=SUM(...)` or `=MAX(...)`) and zero Excel formula errors.
3. `output/report.md` (>600 bytes) with complete ACI 318 derivation, catalog table, strain & shear checks, and verdict.
