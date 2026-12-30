You are working in `{workdir}`. This is a self-contained lateral diaphragm shear check.

A single-story rectangular building roof diaphragm spans between two end shear walls.
The diaphragm geometry, ASCE 7 seismic parameters, and allowable unit shear capacity are
given in `data/diaphragm.json`.

Compute, using code (not by hand):

1. Governing ASCE 7 seismic response coefficient `Cs_governing` and base shear `base_shear_kN = Cs_governing * weight_kN`.
2. Diaphragm end reaction shear `end_reaction_shear_kN = base_shear_kN / 2` and
   unit shear `unit_shear_kN_per_m = end_reaction_shear_kN / depth_B_m`.
3. Maximum diaphragm bending moment `max_diaphragm_moment_kNm = base_shear_kN * span_L_m / 8`
   and chord force `chord_force_kN = max_diaphragm_moment_kNm / depth_B_m`.
4. Boolean check `shear_ok` (`unit_shear_kN_per_m <= allowable_unit_shear_kN_per_m`).

Write `output/results.json` with exactly these keys:
`Cs_governing`, `base_shear_kN`, `end_reaction_shear_kN`, `unit_shear_kN_per_m`,
`max_diaphragm_moment_kNm`, `chord_force_kN`, `shear_ok`.

Also write `output/report.md`: a concise lateral design summary memo with method, table,
and shear adequacy conclusion.
