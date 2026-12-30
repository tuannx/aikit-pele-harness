# Data Hall MEP Cooling, Pipe Hydraulics & ASTM E119 Fire-Barrier Audit

Read `data/mep_hall.json` and perform the coupled thermal, hydraulic, and fire-barrier calculations for Data Hall A.

## Requirements
1. **Sensible Cooling Load & Chilled-Water Flow:**
   - Compute base sensible load `base_load_kW = num_racks * kw_per_rack + misc_heat_gain_kW`.
   - Apply `design_safety_factor` to obtain `design_load_kW` and `design_load_TR` (`1 TR = 3.5168528420667 kW`).
   - Using `delta_T_K = return_temp_C - supply_temp_C`, `cp_kJ_kgK`, and `density_kg_m3`, compute the required chilled-water `mass_flow_kg_s`, `volumetric_flow_L_s`, and `volumetric_flow_gpm` (`1 US gal = 0.003785411784 m^3`).
2. **Main Header Pipe Hydraulics & Pump Power:**
   - Compute pipe cross-sectional area $A = \pi D^2 / 4$ and fluid velocity `pipe_velocity_m_s = Q_vol / A`.
   - Compute `reynolds_number`, Darcy friction factor `darcy_friction_factor` (Haaland or Colebrook-White), major friction head loss `friction_head_loss_m`, and `total_dynamic_head_m = friction_head_loss_m + minor_and_coil_head_m`.
   - Compute total pressure drop `total_pressure_drop_kPa = rho * g * total_dynamic_head_m / 1000` (`g = 9.80665 m/s^2`).
   - Compute pump shaft power `pump_shaft_power_kW = (rho * g * Q_vol * total_dynamic_head_m / 1000) / pump_efficiency`.
   - Check `velocity_ok`: `pipe_velocity_m_s <= max_velocity_m_s`.
3. **ASTM E119 2-Hour Fire Barrier Reference:**
   - Compute the ASTM E119 standard time-temperature curve value at `duration_minutes` (`t_hr = duration_minutes / 60`):
     `T(t) = T0 + 750 * (1 - exp(-3.79553 * sqrt(t_hr))) + 170.41 * sqrt(t_hr)`.
   - Report `astm_e119_temp_C` and `astm_e119_temp_F`.

## Deliverables
Write two files:
1. `output/results.json` with exact keys:
   `base_load_kW`, `design_load_kW`, `design_load_TR`, `mass_flow_kg_s`, `volumetric_flow_L_s`, `volumetric_flow_gpm`, `pipe_velocity_m_s`, `reynolds_number`, `darcy_friction_factor`, `friction_head_loss_m`, `total_dynamic_head_m`, `total_pressure_drop_kPa`, `pump_shaft_power_kW`, `velocity_ok`, `astm_e119_temp_C`, `astm_e119_temp_F`.
2. `output/report.md` (>300 bytes) containing the calculation summary table, dimensional/unit check, and pass/fail engineering verdict.
