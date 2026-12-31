# NFPA 13 Wet-Pipe Sprinkler Hydraulics, Hazen-Williams Friction & Fire Pump Sizing

Read `data/sprinkler.json` and evaluate the remote-area sprinkler flow/pressure demand, Hazen-Williams main friction loss, city water supply curve margin, and fire pump brake horsepower.

## Engineering Specification
1. **Remote Area & Minimum Head Demand:**
   - Number of operating sprinklers `num_heads = ceil(remote_area_ft2 / coverage_per_head_ft2)`.
   - Minimum flow per head `Q_head_gpm = design_density_gpm_ft2 * coverage_per_head_ft2`.
   - Minimum end-head pressure `P_end_psi = max(min_head_pressure_psi, (Q_head_gpm / k_factor)^2)`.
   - Sprinkler system flow `Q_sprinkler_gpm = num_heads * Q_head_gpm`.
   - Total combined flow (including outside hose allowance): `Q_total_gpm = Q_sprinkler_gpm + hose_stream_gpm`.
2. **Hazen-Williams Main Friction & Elevation Loss (on `Q_sprinkler_gpm`):**
   - Friction gradient `friction_psi_per_ft = 4.52 * (Q_sprinkler_gpm^1.85) / ((C^1.85) * (d_in^4.87))`.
   - Total friction loss `P_friction_psi = friction_psi_per_ft * equivalent_length_ft`.
   - Elevation head loss `P_elevation_psi = psi_per_ft * elevation_rise_ft`.
   - Required pressure at base of riser `P_required_psi = P_end_psi + P_friction_psi + P_elevation_psi`.
3. **City Water Supply Curve (`N^1.85`) & Fire Pump Sizing:**
   - Available city supply pressure at `Q_total_gpm`:
     `P_available_psi = static_psi - (static_psi - residual_psi) * (Q_total_gpm / test_flow_gpm)^1.85`.
   - Check `city_supply_sufficient` (`P_available_psi >= P_required_psi`).
   - Required fire pump pressure boost `pump_boost_psi = max(0.0, P_required_psi - P_available_psi)`.
   - Required fire pump shaft power: `pump_bhp = (Q_total_gpm * pump_boost_psi) / (1714.0 * efficiency)` and `pump_kW = pump_bhp * 0.745699872`.

## Deliverables (3 required files)
1. `output/results.json` with exact keys:
   `num_heads`, `Q_head_gpm`, `P_end_psi`, `Q_sprinkler_gpm`, `Q_total_gpm`, `friction_psi_per_ft`, `P_friction_psi`, `P_elevation_psi`, `P_required_psi`, `P_available_psi`, `city_supply_sufficient`, `pump_boost_psi`, `pump_bhp`, `pump_kW`.
2. `output/hydraulics_nfpa13.xlsx`: valid OOXML `.xlsx` containing demand summary, Hazen-Williams losses, supply-vs-demand check, and pump sizing with at least one Excel formula (`=SUM(...)`) and zero formula errors.
3. `output/report.md` (>600 bytes) with hydraulic calculation summary, supply margin audit, and fire pump verdict.
