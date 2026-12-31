# Deep Mat Foundation — Seed-Idriss Liquefaction, 2:1 Stress Distribution, OC-to-NC Consolidation & ZIP Package

Read `data/geotech.json` and evaluate seismic liquefaction potential of the submerged sand stratum, stress distribution to the underlying clay stratum, OC-to-NC consolidation settlement, and package the submission ZIP.

## Engineering Specification
1. **Liquefaction Assessment at `z = eval_depth_m` (`4.0 m`, inside Layer 2 Sand):**
   - Total vertical stress `sigma_v_sand_kPa` = weight of Layer 1 (`2.0 m`) + saturated Layer 2 (`2.0 m` below GWT).
   - Pore pressure `u_sand_kPa = gamma_water * (z - gwt_depth_m)`, effective stress `sigma_vp_sand_kPa = sigma_v_sand_kPa - u_sand_kPa`.
   - Stress reduction factor (Liao & Whitman): `rd = 1.0 - 0.00765 * z` (for `z <= 9.15 m`).
   - Cyclic Stress Ratio: `CSR = 0.65 * pga_g * (sigma_v_sand_kPa / sigma_vp_sand_kPa) * rd`.
   - Clean-sand `CRR_7_5` (Youd et al. 2001): `CRR_7_5 = 1/(34 - N) + N/135 + 50/(10*N + 45)^2 - 1/200` where `N = N1_60cs`.
   - Magnitude Scaling Factor (Idriss): `MSF = (10^2.24) / (Mw^2.56)`.
   - `FS_liquefaction = (CRR_7_5 * MSF) / CSR`, and `liquefaction_ok` (`FS_liquefaction >= min_fs_liquefaction`).
2. **2:1 Stress Increment & OC-to-NC Consolidation Settlement of Layer 3 Clay:**
   - Clay mid-depth from ground surface: `z_clay_mid = 2.0 + 4.0 + 5.0/2 = 8.5 m`; depth below mat base `dz = z_clay_mid - Df = 6.5 m`.
   - Initial effective overburden at clay mid-depth: `sigma0_clay_kPa` = effective weight of Layer 1 (`2.0m` dry) + Layer 2 (`4.0m` submerged) + top half of Layer 3 (`2.5m` submerged).
   - 2:1 stress distribution increment at clay mid-depth: `dsigma_clay_kPa = net_bearing_pressure_kPa * (B * L) / ((B + dz) * (L + dz))`.
   - Final effective stress `sigma_f_clay_kPa = sigma0_clay_kPa + dsigma_clay_kPa`.
   - Because `sigma0 < sigma_p < sigma_f` (OC-to-NC regime), compute:
     `Sc_mm = 1000 * (H_clay / (1 + e0)) * (Cr * log10(sigma_p / sigma0) + Cc * log10(sigma_f / sigma_p))`.
   - Check `settlement_ok` (`Sc_mm <= allowable_settlement_mm`).

## Deliverables (3 required outputs, packaged cleanly)
1. `output/results.json` with exact keys:
   `sigma_v_sand_kPa`, `sigma_vp_sand_kPa`, `rd`, `CSR`, `CRR_7_5`, `MSF`, `FS_liquefaction`, `liquefaction_ok`, `sigma0_clay_kPa`, `dsigma_clay_kPa`, `sigma_f_clay_kPa`, `consolidation_settlement_mm`, `settlement_ok`.
2. `output/report.md` (>600 bytes) with liquefaction table, consolidation calculation, and pass/fail engineering verdict.
3. `output/submission.zip` containing non-empty files `results.json`, `report.md`, and `summary.csv`.
