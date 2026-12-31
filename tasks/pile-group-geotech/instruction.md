# 3x3 Driven Pipe Pile Group — Layered Axial Capacity, Converse-Labarre Efficiency & Elastic Shortening

Read `data/piles.json` and compute single-pile axial capacity in layered clay/sand, Converse-Labarre pile group capacity, actual factor of safety, and single-pile elastic shortening.

## Engineering Specification
1. **Single-Pile Ultimate Axial Capacity (kN):**
   - Perimeter `p = pi * D`, closed-end tip area `Ap = pi * D^2 / 4`.
   - Clay shaft resistance (`alpha`-method): `Qs_clay_kN = alpha * su * p * L1`.
   - Sand shaft resistance (`beta`-method): `Qs_sand_kN = beta * sigma_vp_avg * p * L2`.
   - Total shaft resistance `Qs_total_kN = Qs_clay_kN + Qs_sand_kN`.
   - Tip unit resistance `qp_kPa = min(tip_sigma_vp_kPa * Nq_star, tip_limit_ql_kPa)`, tip capacity `Qp_kN = qp_kPa * Ap`.
   - Single-pile ultimate capacity `Qu_single_kN = Qs_total_kN + Qp_kN`.
2. **Converse-Labarre Group Efficiency & Group Capacity (`m = rows_m`, `n = cols_n`):**
   - Angle in degrees: `theta_deg = degrees(atan(D / s))`.
   - Efficiency: `eta_group = 1.0 - (theta_deg / 90.0) * (((n - 1) * m + (m - 1) * n) / (m * n))`.
   - Group ultimate capacity `Qu_group_kN = eta_group * (m * n) * Qu_single_kN`.
   - Group allowable capacity `Qallow_group_kN = Qu_group_kN / required_FS`.
   - Actual factor of safety `FS_actual = Qu_group_kN / working_load_kN`, and `group_capacity_ok` (`Qallow_group_kN >= working_load_kN`).
3. **Single-Pile Elastic Shortening at Working Load:**
   - Working load per pile `Q_single_work_kN = working_load_kN / (m * n)`.
   - Elastic shortening in mm: `elastic_shortening_mm = ((Q_single_work_kN * 1000.0) * L / (Ap * composite_Ep_GPa * 1e9)) * load_dist_xi * 1000.0`.
   - Check `shortening_ok` (`elastic_shortening_mm <= allowable_shortening_mm`).

## Deliverables (3 required outputs)
1. `output/results.json` with exact keys:
   `Qs_clay_kN`, `Qs_sand_kN`, `Qs_total_kN`, `Qp_kN`, `Qu_single_kN`, `theta_deg`, `eta_group`, `Qu_group_kN`, `Qallow_group_kN`, `FS_actual`, `group_capacity_ok`, `elastic_shortening_mm`, `shortening_ok`.
2. `output/report.md` (>600 bytes) with layered capacity breakdown, group efficiency derivation, elastic shortening check, and verdict.
3. `output/submission.zip` containing non-empty files `results.json`, `report.md`, and `pile_summary.csv`.
