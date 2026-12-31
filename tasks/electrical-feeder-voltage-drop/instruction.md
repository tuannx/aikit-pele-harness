# 3-Phase 480V Data Center Feeder — NEC Ampacity Derating, Voltage Drop & Short-Circuit Check

Read `data/feeder.json` and size the smallest qualifying parallel copper feeder conductor for the 3-phase 480 V critical UPS load, plus check bolted short-circuit current and copper $I^2 R$ loss.

## Engineering Specification
1. **Load Current & NEC Continuous Ampacity:**
   - Full-load current `I_FL_A = (active_load_kW * 1000) / (sqrt(3) * voltage_LL_V * power_factor)`.
   - Required NEC continuous ampacity `I_required_A = continuous_factor * I_FL_A`.
   - Apparent power `S_kVA = active_load_kW / power_factor`.
2. **Parallel Conductor Selection (`sets = parallel_sets_per_phase`):**
   - Let `cos_theta = power_factor` and `sin_theta = sqrt(1 - power_factor^2)`.
   - For each conductor in `conductors` (smallest to largest):
     - Effective derated ampacity: `I_eff_A = sets * base_ampacity_A * Ft * Fa`.
     - 3-phase line-to-line voltage drop:
       `delta_V_V = sqrt(3) * I_FL_A * (one_way_length_m / 1000.0) * (R_ohm_per_km * cos_theta + X_ohm_per_km * sin_theta) / sets`.
     - Percent voltage drop: `vd_pct = 100.0 * delta_V_V / voltage_LL_V`.
   - Select the **smallest** conductor satisfying BOTH `I_eff_A >= I_required_A` AND `vd_pct <= max_voltage_drop_pct`.
   - Report `selected_conductor`, `selected_ampacity_A`, `selected_vd_V`, `selected_vd_pct`, `vd_ok`, `ampacity_ok`, and full-load 3-phase copper loss `copper_loss_kW = 3 * (I_FL_A^2) * (R_ohm_per_km * (one_way_length_m / 1000.0) / sets) / 1000.0`.
3. **Transformer Bolted 3-Phase Short-Circuit Check:**
   - Transformer full-load secondary current `I_tx_FL_A = (rating_kVA * 1000) / (sqrt(3) * voltage_LL_V)`.
   - Bolted 3-phase symmetrical fault current `I_sc_kA = (I_tx_FL_A / (impedance_pct / 100.0)) / 1000.0`.
   - Check `aic_ok` (`I_sc_kA <= breaker_aic_kA`).

## Deliverables (3 required files)
1. `output/results.json` with exact keys:
   `S_kVA`, `I_FL_A`, `I_required_A`, `selected_conductor`, `selected_ampacity_A`, `selected_vd_V`, `selected_vd_pct`, `ampacity_ok`, `vd_ok`, `copper_loss_kW`, `I_sc_kA`, `aic_ok`.
2. `output/feeder_schedule.xlsx`: valid OOXML `.xlsx` containing load summary, all 5 conductor options (ampacity & voltage drop), and fault-current check with at least one Excel formula (`=SUM(...)` or `=MAX(...)`) and zero formula errors.
3. `output/report.md` (>600 bytes) with conductor comparison table, voltage drop & $I^2 R$ loss audit, fault check, and verdict.
