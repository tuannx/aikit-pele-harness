# Cantilever Shoring Wall with Groundwater Table & Surface Surcharge

Read `data/shoring.json` and evaluate lateral earth pressures, hydrostatic water pressure, driving moment at the dredge line (`z = H`), and passive sliding stability for a cohesionless sand excavation.

## Requirements
1. **Rankine Coefficients & Effective Unit Weight:**
   - Compute `Ka = (1 - sin(phi)) / (1 + sin(phi))` and `Kp = (1 + sin(phi)) / (1 - sin(phi))`.
   - Compute submerged effective unit weight `gamma_eff_kN_m3 = gamma_sat_kN_m3 - gamma_water_kN_m3`.
   - Let `h2 = H - zw` be the submerged retained height above the dredge line.
2. **Active Driving Forces Above Dredge Line (`0 <= z <= H`):**
   - Soil above GWT (`0 -> zw`): `Pa_above_gwt_kN_per_m = 0.5 * Ka * gamma_moist * zw^2`, lever arm above dredge line `= h2 + zw / 3`.
   - Soil below GWT (`zw -> H`):
     - Rectangular overburden part: `Pa_below_rect = (Ka * gamma_moist * zw) * h2`, lever arm `= h2 / 2`.
     - Triangular submerged part: `Pa_below_tri = 0.5 * Ka * gamma_eff * h2^2`, lever arm `= h2 / 3`.
     - Report `Pa_below_gwt_kN_per_m = Pa_below_rect + Pa_below_tri`.
   - Uniform surface surcharge (`0 -> H`): `Pa_surcharge_kN_per_m = Ka * q * H`, lever arm `= H / 2`.
   - Hydrostatic water thrust (`zw -> H`): `Pw_hydrostatic_kN_per_m = 0.5 * gamma_water * h2^2`, lever arm `= h2 / 3`.
   - Total driving horizontal force: `total_driving_force_kN_per_m = Pa_above_gwt + Pa_below_gwt + Pa_surcharge + Pw_hydrostatic`.
   - Total overturning moment about dredge line (`z = H`): `dredge_overturning_moment_kNm_per_m` (sum of each component force times its lever arm above `z = H`).
3. **Passive Resistance & Stability Checks:**
   - Submerged passive earth thrust over embedment depth `D`: `passive_thrust_kN_per_m = 0.5 * Kp * gamma_eff * D^2`.
   - Sliding factor of safety: `fs_sliding = passive_thrust_kN_per_m / total_driving_force_kN_per_m`.
   - Check `sliding_ok` (`fs_sliding >= min_fs_sliding`) and `wall_moment_ok` (`dredge_overturning_moment_kNm_per_m <= allowable_dredge_moment_kNm_per_m`).

## Deliverables
Write two files:
1. `output/results.json` with exact keys:
   `Ka`, `Kp`, `gamma_eff_kN_m3`, `Pa_above_gwt_kN_per_m`, `Pa_below_gwt_kN_per_m`, `Pa_surcharge_kN_per_m`, `Pw_hydrostatic_kN_per_m`, `total_driving_force_kN_per_m`, `dredge_overturning_moment_kNm_per_m`, `passive_thrust_kN_per_m`, `fs_sliding`, `sliding_ok`, `wall_moment_ok`.
2. `output/report.md` (>300 bytes) with force/moment breakdown table, unit verification, and stability verdict.
