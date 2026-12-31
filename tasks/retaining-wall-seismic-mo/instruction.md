# Cantilever Retaining Wall — Mononobe-Okabe Seismic Earth Pressure & Stability Package

Read `data/wall.json` and evaluate seismic lateral earth pressure (Mononobe-Okabe) and sliding, overturning, eccentricity, and toe-bearing stability for a cantilever concrete retaining wall (per metre of wall length).

## Engineering Specification
1. **Static & Mononobe-Okabe Seismic Active Coefficients (vertical back, level backfill, `delta = 0`):**
   - Static Rankine `Ka = (1 - sin(phi)) / (1 + sin(phi))`, `Pa_static_kN_per_m = 0.5 * Ka * gamma * H^2` (acting at `H / 3` above base).
   - Seismic inertia angle `psi_rad = atan(kh / (1 - kv))` (report `psi_deg`).
   - Mononobe-Okabe `Kae = cos(phi - psi)^2 / (cos(psi)^2 * (1 + sqrt(sin(phi) * sin(phi - psi) / cos(psi)))^2)`.
   - Total seismic thrust `Pae_kN_per_m = 0.5 * Kae * gamma * H^2 * (1 - kv)`.
   - Dynamic increment `delta_Pae_kN_per_m = Pae_kN_per_m - Pa_static_kN_per_m` (acting at `0.6 * H` above base).
   - Total overturning moment about toe: `M_ot_kNm_per_m = Pa_static * (H / 3) + delta_Pae * (0.6 * H)`.
2. **Gravity Weights & Resisting Moment About Toe:**
   - Heel width `L_heel = B - toe_width - stem_thickness`, stem height `H_stem = H - tb`.
   - Base slab: `W_base = B * tb * gamma_c`, lever arm `x_base = B / 2`.
   - Stem: `W_stem = stem_thickness * H_stem * gamma_c`, lever arm `x_stem = toe_width + stem_thickness / 2`.
   - Backfill over heel: `W_soil = L_heel * H_stem * gamma`, lever arm `x_soil = toe_width + stem_thickness + L_heel / 2`.
   - Total vertical load `V_total_kN_per_m = W_base + W_stem + W_soil` and resisting moment `M_res_kNm_per_m = W_base*x_base + W_stem*x_stem + W_soil*x_soil`.
3. **Stability, Kern Eccentricity & Peak Toe Bearing Pressure:**
   - Base friction coefficient `mu = tan((2/3) * phi)`.
   - `FS_sliding = (mu * V_total) / Pae_kN_per_m`, `sliding_ok = (FS_sliding >= min_fs_sliding)`.
   - `FS_overturning = M_res / M_ot`, `overturning_ok = (FS_overturning >= min_fs_overturning)`.
   - Resultant arm from toe `x_R = (M_res - M_ot) / V_total`, eccentricity `eccentricity_m = B / 2 - x_R`, `kern_ok = (abs(eccentricity_m) <= B / 6)`.
   - Peak toe bearing pressure `q_max_kPa = (V_total / B) * (1 + 6 * eccentricity_m / B)` (valid when `kern_ok`; if `e > B/6`, `2 * V_total / (3 * x_R)`), `bearing_ok = (q_max_kPa <= allowable_bearing_kPa)`.

## Deliverables (3 required outputs)
1. `output/results.json` with exact keys:
   `Ka`, `psi_deg`, `Kae`, `Pa_static_kN_per_m`, `Pae_kN_per_m`, `delta_Pae_kN_per_m`, `M_ot_kNm_per_m`, `V_total_kN_per_m`, `M_res_kNm_per_m`, `FS_sliding`, `sliding_ok`, `FS_overturning`, `overturning_ok`, `eccentricity_m`, `kern_ok`, `q_max_kPa`, `bearing_ok`.
2. `output/report.md` (>600 bytes) with weight/moment table, Mononobe-Okabe derivation, and seismic stability verdict.
3. `output/submission.zip` containing non-empty files `results.json`, `report.md`, and `checks.csv`.
