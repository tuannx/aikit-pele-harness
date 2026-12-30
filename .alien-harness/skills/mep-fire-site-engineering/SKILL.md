---
name: mep-fire-site-engineering
description: Physical-engineering domain skill for Data Hall MEP routing, HVAC cooling & psychrometrics, pipe/duct hydraulics, ASTM E119/NFPA fire-test validation memos, and site/landscape/CAD/IFC/OOXML deliverable QA.
---

# MEP, Fire Protection, Thermal-Hydraulics & Site Engineering Skill (PELE Core)

Use this skill for MEP routing, data center cooling/HVAC, pressurized piping/hydraulics, fire-resistance test validation memos, and site/landscape/BIM/CAD sheet revisions.

## 1. Data Hall MEP Routing & Cooling Loads

- **Sensible cooling & mass balance**:
  - `Q_kW = m_dot (kg/s) * c_p (kJ/kg-K) * delta_T (K)`.
  - Air properties at standard sea-level dry air: `rho ≈ 1.20 kg/m^3`, `c_p ≈ 1.005 kJ/(kg*K)` (`Q_BTU/h = 1.08 * CFM * delta_T_F`).
  - Chilled water: `rho ≈ 998.2 kg/m^3`, `c_p ≈ 4.186 kJ/(kg*K)` (`Q_BTU/h = 500 * GPM * delta_T_F`; `1 TR = 3.51685 kW = 12,000 BTU/h`).
- **Routing, clearances & IFC/BIM reconciliation**:
  - Check spatial clashes (3D bounding-box / cylinder intersection against structural columns, beams, cable trays, sprinkler mains, hot/cold aisle containment).
  - Verify minimum bend radius, gravity drain slope (typically `1%`–`2%`), and reconciliation counts between generated Python/IFC geometry (`model.ifc`), schedules, and `reconciliation.json`.
  - Never leave unreferenced or orphan IFC elements when the task asks for reconciled model + JSON.
- **Tools**: `pele_calc_mcp` (`eng_mep_hydraulics_cooling` mode=`cooling`), `alien-sci` (`lib/atmo_psychro.aln`, `lib/heat_exch.aln`, `lib/spatial_rtree.aln`, `lib/geom3d_gjk.aln`).

## 2. Pressurized Pipe & Duct Hydraulics

- **Reynolds number & flow regime**:
  - `Re = rho * v * D / mu`. Laminar `Re < 2300` (`f = 64 / Re`), transitional `2300 <= Re < 4000`, turbulent `Re >= 4000` (Colebrook-White or Haaland explicit approximation).
- **Darcy-Weisbach head loss & pressure drop**:
  - `h_f = f * (L / D) * (v^2 / (2*g))`, `Delta_P = rho * g * h_f`.
  - Include minor losses `sum(K_i) * v^2 / (2*g)` for elbows, tees, valves, and equipment coils, plus static elevation head `Delta_z`.
  - Check velocity limits (chilled water typically `1.2–2.5 m/s` to avoid erosion/noise; main ducts `6–10 m/s`).
- **Tools**: `pele_calc_mcp` (`eng_mep_hydraulics_cooling` mode=`pipe`), `alien-sci` (`lib/hydro_pipe.aln`, `lib/cfd_ns.aln`, `lib/acoust_duct.aln`).

## 3. Fire-Test Validation Memos (ASTM E119 / UL 263 / NFPA)

- **ASTM E119 standard time-temperature curve**:
  - `T(t) = T_0 + 750 * (1 - exp(-3.79553 * sqrt(t))) + 170.41 * sqrt(t)` (`t` in hours, `T` in `C`).
  - Reference checkpoints (`T_0 = 20 C`): `5 min -> 538 C`, `30 min -> 843 C`, `1 hr -> 924 C`, `2 hr -> 1010 C`, `4 hr -> 1093 C`.
- **Acceptance criteria audit (never skip!)**:
  - Furnace temperature area-under-curve tolerance (ASTM E119 Section 5.3: within `10%` at `<= 1h`, `7.5%` for `1–2h`, `5%` for `> 2h`).
  - Unexposed surface temperature rise limits: average `<= +139 C (+250 F)` above initial ambient; any single thermocouple `<= +181 C (+325 F)`.
  - Structural steel limiting temperatures (if restrained/unrestrained): average `<= 538 C (1000 F)` / max single `<= 649 C (1200 F)` for columns (check task-specific assembly criteria!).
  - Hose-stream / cotton-pad ignition / flame-passage failure criteria: separate **measured test data** from **inferred engineering judgment** explicitly!
- **Tools**: `pele_calc_mcp` (`eng_mep_hydraulics_cooling` mode=`fire_astm_e119`), `alien-sci` (`lib/heat_cond.aln`, `lib/heat_rad.aln`, `lib/combust_flame.aln`).

## 4. Site, Landscape, CAD & OOXML Deliverable QA

- Verify coordinate systems, stationing, contours/slopes (`min/max` ADA & drainage slopes), cut/fill volumes, plant/material takeoff counts against drawing schedules.
- Before finishing any `.xlsx`, `.docx`, `.pptx`, `.pdf`, `.dxf`, `.ifc`, or `.zip` deliverable:
  - Inspect archive members (`unzip -l`), confirm every requested file name exists and is non-empty.
  - Validate XML well-formedness and zero spreadsheet formula error tokens (`#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, `#N/A`, `#NUM!`).
- **Tools**: `alien-sci` (`lib/geo.aln`, `lib/geo_proj.aln`, `lib/poly2d_bool.aln`, `lib/poly2d_offset.aln`), `verify.py`.
