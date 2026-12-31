# AHU-01 Humid-Air Psychrometrics, Adiabatic Mixing, Cooling/Dehumidification Coil & Fan Power

Read `data/ahu.json` and evaluate the complete moist-air psychrometric balance, cooling/dehumidification coil loads, condensate removal, and supply fan electrical power.

## Engineering Specification
1. **Moist-Air State Properties (at `pressure_kPa = 101.325 kPa`):**
   - Use Magnus-Tetens saturation vapor pressure `p_ws(T) = 0.61078 * exp(17.27 * T / (T + 237.3))` (kPa), `p_w = (RH/100) * p_ws`.
   - Humidity ratio `W = 0.621945 * p_w / (P - p_w)` (kg water / kg dry air).
   - Moist-air enthalpy `h = 1.006 * T + W * (2501.0 + 1.86 * T)` (kJ/kg dry air).
   - Specific volume `v = 0.287042 * (T + 273.15) * (1 + 1.607858 * W) / P` (m³/kg dry air).
   - Evaluate OA (`outdoor_air`), RA (`return_air`), and SA (`supply_air`).
2. **Adiabatic Mixing State (`f = outdoor_air_fraction`):**
   - `W_mix_kg_kg = f * W_OA + (1 - f) * W_RA`, `h_mix_kJ_kg = f * h_OA + (1 - f) * h_RA`.
   - `T_mix_C = (h_mix_kJ_kg - 2501.0 * W_mix_kg_kg) / (1.006 + 1.86 * W_mix_kg_kg)`.
3. **Cooling & Dehumidification Coil Balance (`m_da = supply_dry_air_mass_flow_kg_s`):**
   - Total coil load `coil_total_load_kW = m_da * (h_mix - h_SA)` and `coil_total_load_TR = coil_total_load_kW / 3.5168528420667`.
   - Sensible load `coil_sensible_load_kW = m_da * 1.006 * (T_mix - T_SA)`.
   - Latent load `coil_latent_load_kW = coil_total_load_kW - coil_sensible_load_kW`.
   - Sensible heat ratio `SHR = coil_sensible_load_kW / coil_total_load_kW`.
   - Condensate removal `condensate_kg_per_hr = m_da * (W_mix - W_SA) * 3600.0`, and `dehumidifying_ok` (`W_mix > W_SA`).
4. **Supply Fan Volumetric Flow & Electrical Power:**
   - Supply volumetric airflow `supply_airflow_m3_s = m_da * v_SA`.
   - Fan electrical input power `fan_electrical_kW = (supply_airflow_m3_s * total_pressure_Pa / 1000.0) / (fan_efficiency * motor_efficiency)`.

## Deliverables (3 required files)
1. `output/results.json` with exact keys:
   `W_OA_kg_kg`, `h_OA_kJ_kg`, `W_RA_kg_kg`, `h_RA_kJ_kg`, `W_mix_kg_kg`, `h_mix_kJ_kg`, `T_mix_C`, `W_SA_kg_kg`, `h_SA_kJ_kg`, `coil_total_load_kW`, `coil_total_load_TR`, `coil_sensible_load_kW`, `coil_latent_load_kW`, `SHR`, `condensate_kg_per_hr`, `dehumidifying_ok`, `supply_airflow_m3_s`, `fan_electrical_kW`.
2. `output/ahu_balance.xlsx`: valid OOXML `.xlsx` containing the OA/RA/Mix/SA state table and coil/fan energy balance with at least one Excel formula (`=SUM(...)`) and zero formula errors.
3. `output/report.md` (>600 bytes) with state-point table, enthalpy/mass conservation check, coil & fan summary, and verdict.
