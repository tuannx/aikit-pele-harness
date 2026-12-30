---
name: structural-geotech-engineering
description: Physical-engineering domain skill for Structural (beams, buckling, wind/seismic ASCE 7 diaphragms, chords, collectors) and Geotechnical (bearing capacity, elastic/consolidation settlement, shoring/Rankine) problems mapped to pele_calc_mcp and alien-sci.
---

# Structural & Geotechnical Engineering Domain Skill (PELE Core)

Use this skill for structural analysis, lateral force resisting systems (wind & seismic), shallow/deep foundations, settlement verification, and excavation shoring tasks.

## 1. Structural Beams, Frames & Columns

- **Simply-supported & continuous beams**:
  - Always verify global equilibrium: `R_A + R_B = w*L + sum(P_i)` and `sum(M_A) = 0`.
  - Maximum bending moment occurs at `V(x) = 0` OR directly under a point load discontinuity. Check ALL segment breakpoints + zero-shear roots; never assume midspan for asymmetric loading.
  - Deflection: verify via TWO independent methods (closed-form superposition / Macaulay brackets AND numerical double integration of `v'' = -M(x)/EI` with boundary constants `v(0)=v(L)=0`).
  - Serviceability: verify exact ratio (`L/360` live, `L/240` total, `L/180` roof) in matching units (`mm` vs `mm`).
  - Bending & shear stress: `sigma = M*c / I = M / S`, `tau = V*Q / (I*b)`.
- **Columns & buckling**:
  - Euler elastic load `P_cr = pi^2 * E * I / (K * L)^2`; check governing slenderness `KL/r` and compare `P_cr` against squash/yield load `P_y = F_y * A` (or AISC 360 F_cr inelastic transition `KL/r <= 4.71*sqrt(E/Fy)`).
- **Tools**: `pele_calc_mcp` (`eng_beam_simply_supported`, `eng_beam_cantilever`, `eng_column_euler_buckling`) and `alien-sci` (`lib/struct_frame.aln`, `lib/struct_buckling.aln`, `lib/struct_modal.aln`, `lib/fem_elastic.aln`, `lib/comp_plate.aln`).

## 2. Lateral Wind & Seismic Diaphragm Shear (ASCE 7)

- **ASCE 7 Equivalent Lateral Force (ELF)**:
  - `Cs_raw = S_DS / (R / I_e)`
  - Upper bound: `Cs_max = S_D1 / (T * (R / I_e))` for `T <= T_L`, else `S_D1 * T_L / (T^2 * (R / I_e))`
  - Lower bound: `Cs_min = max(0.044 * S_DS * I_e, 0.01)` (and `>= 0.5 * S_1 / (R / I_e)` when `S_1 >= 0.6`)
  - Base shear `V = Cs * W`; vertical distribution `C_vx = w_x * h_x^k / sum(w_i * h_i^k)` with `k=1` (`T<=0.5s`), `k=2` (`T>=2.5s`), linear in between.
- **Diaphragm design**:
  - Distinguish **flexible** (tributary area) vs **rigid** (relative shear-wall stiffness + accidental 5% torsion).
  - End reaction shear `V_end = w * L / 2`; unit shear `v = V_end / B` (`kN/m` or `plf`).
  - Maximum diaphragm moment `M_max = w * L^2 / 8`; chord force `T = C = M_max / B`.
  - Check diaphragm aspect ratio `L / B` (flag if `> 3:1` for flexible steel/wood diaphragms or code-specific limit) and distinguish ASD (`0.6W`, `0.7E`) vs LRFD (`1.0W`, `1.0E`) load factors explicitly!
- **Tools**: `pele_calc_mcp` (`eng_diaphragm_lateral`, `eng_seismic_elf`), `alien-sci` (`lib/vib_modal.aln`, `lib/seis_disp.aln`).

## 3. Geotechnical Foundations, Settlement & Shoring

- **Bearing capacity (Terzaghi / Meyerhof / Hansen / Vesic)**:
  - `q_u = c*N_c*s_c*d_c + q*N_q*s_q*d_q + 0.5*gamma*B*N_gamma*s_gamma*d_gamma`.
  - Check water table location! If GWT is at/above footing base, use submerged unit weight `gamma' = gamma_sat - gamma_w` (`9.81 kN/m^3` or `62.4 pcf`) in the `0.5*gamma*B*N_gamma` term and effective surcharge `q'`.
  - Confirm `q_applied <= q_allowable = q_u / FS` (typically `FS >= 3.0` for dead+live service loads).
- **Settlement verification**:
  - Immediate elastic: `s_e = q_net * B * (1 - nu^2) * I_s / E_s`.
  - 1D primary consolidation: check overconsolidation ratio (`OCR = sigma'_p / sigma'_0`)!
    - NC (`sigma'_p <= sigma'_0`): `s_c = (C_c * H / (1 + e_0)) * log10((sigma'_0 + dsigma) / sigma'_0)`.
    - OC staying below `sigma'_p`: use `C_r` only.
    - OC crossing `sigma'_p`: split into recompression (`C_r` from `sigma'_0` to `sigma'_p`) + virgin compression (`C_c` from `sigma'_p` to `sigma'_0 + dsigma`).
  - Always use `log10`, NEVER natural `ln`!
- **Shoring & Retaining Walls**:
  - Rankine active `K_a = (1 - sin(phi)) / (1 + sin(phi)) = tan^2(45 - phi/2)`; passive `K_p = 1 / K_a`.
  - Check cohesive tension crack depth `z_c = 2*c / (gamma * sqrt(K_a))`, hydrostatic water thrust behind wall, overturning `FS_OT >= 2.0`, sliding `FS_SL >= 1.5`, and base eccentricity `e <= B/6` (middle third).
- **Tools**: `pele_calc_mcp` (`eng_geotech_bearing`, `eng_footing_settlement`, `eng_shoring_rankine`), `alien-sci` (`lib/geotech_bearing.aln`, `lib/geotech_consol.aln`, `lib/geotech_slope.aln`).
