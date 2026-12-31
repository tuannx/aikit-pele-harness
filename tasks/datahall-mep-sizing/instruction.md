# Multi-Zone Data Hall — Mixed-Unit Cooling, NPS Pipe Selection & Nonlinear Pump Operating Point

Read `data/network.json` and solve the mixed-unit cooling load aggregation, standard NPS header sizing, and nonlinear pump-vs-system curve operating point.

## Engineering Specification
1. **Mixed-Unit Zone Load Aggregation (`1 TR = 3.5168528420667 kW`, `1 BTU/hr = 0.00029307107 kW`):**
   - Convert all 3 zones to kW, sum to `base_total_kW`, and apply `design_factor` -> `design_total_kW` and `design_total_TR`.
   - Convert `supply_temp_F` and `return_temp_F` to Celsius (`delta_T_K = (return_F - supply_F) * 5 / 9`).
   - Compute `design_mass_flow_kg_s`, `design_flow_m3_s`, and `design_flow_gpm` (`1 US gal = 0.003785411784 m^3`).
2. **Minimum Qualifying Standard NPS Pipe Selection:**
   - Convert `equivalent_length_ft` to meters (`1 ft = 0.3048 m`), `roughness_mm` to meters.
   - For each candidate in `nps_catalog_mm` (smallest to largest) at `design_flow_m3_s`:
     - Velocity `v = Q / (pi * D^2 / 4)`, `Re = rho * v * D / mu`, Darcy `f` via Haaland (`1/sqrt(f) = -1.8 * log10(((eps/D)/3.7)^1.11 + 6.9/Re)`).
     - Pressure gradient `grad_Pa_per_m = f * (1/D) * 0.5 * rho * v^2`.
   - Select the **smallest** NPS meeting BOTH `v <= max_velocity_m_s` AND `grad_Pa_per_m <= max_gradient_Pa_per_m`.
   - Report `selected_nps`, `selected_velocity_m_s`, `selected_gradient_Pa_per_m`, and `header_friction_head_m`.
3. **Nonlinear Pump Curve vs. System Curve Operating Point:**
   - Pump curve: `H_pump(Q) = H0 - c * Q^2`.
   - System curve: `H_sys(Q) = H_static + k_sys * Q^2`.
   - Solve `H_pump(Q_op) = H_sys(Q_op)` for exact operating flow `Q_op_m3_s` (`Q_op_L_s = Q_op_m3_s * 1000`), operating head `H_op_m`, operating shaft power `operating_pump_kW = (rho * g * Q_op_m3_s * H_op_m / 1000) / pump_efficiency` (`g = 9.80665`), and check `pump_meets_design_flow` (`Q_op_m3_s >= design_flow_m3_s`).

## Deliverables (3 required files)
1. `output/results.json` with exact keys:
   `base_total_kW`, `design_total_kW`, `design_total_TR`, `delta_T_K`, `design_mass_flow_kg_s`, `design_flow_gpm`, `selected_nps`, `selected_velocity_m_s`, `selected_gradient_Pa_per_m`, `header_friction_head_m`, `Q_op_L_s`, `H_op_m`, `operating_pump_kW`, `pump_meets_design_flow`.
2. `output/boq_hydraulics.xlsx`: valid OOXML `.xlsx` containing zone loads, NPS comparison, and pump operating summary with at least one Excel formula (`=SUM(...)`) and zero Excel formula errors.
3. `output/report.md` (>600 bytes) with unit conversion audit, NPS selection table, pump operating point derivation, and verdict.
