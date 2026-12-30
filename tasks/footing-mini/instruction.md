You are working in `{workdir}`. This is a self-contained geotechnical foundation check.

A square spread footing supports an axial service column load. Its dimensions, soil
parameters, underlying normally consolidated clay layer, and acceptance criteria are
in `data/footing.json` (all values in SI units as noted in the keys).

Compute, using code (not by hand):

1. Applied bearing pressure `q_applied_kPa = column_load_kN / (width_B_m * length_L_m)`.
2. Ultimate and allowable bearing capacity (`q_ultimate_kPa`, `q_allowable_kPa`) using
   Vesic bearing capacity factors ($N_q = e^{\pi\tan\phi}\tan^2(45^\circ+\phi/2)$,
   $N_c = (N_q-1)/\tan\phi$, $N_\gamma = 2(N_q+1)\tan\phi$) with square shape factors
   ($s_c = 1 + N_q/N_c$, $s_q = 1 + \tan\phi$, $s_\gamma = 0.6$) and `required_fs_bearing`.
3. Immediate elastic settlement `elastic_settlement_mm` ($s_e = q B (1-\nu^2) I_s / E_s$)
   and 1D NC clay primary consolidation settlement `consolidation_settlement_mm`
   ($s_c = \frac{C_c H}{1+e_0}\log_{10}\frac{\sigma'_0+\Delta\sigma}{\sigma'_0}$),
   plus `total_settlement_mm = elastic_settlement_mm + consolidation_settlement_mm`.
4. Boolean checks `bearing_ok` (`q_applied_kPa <= q_allowable_kPa`) and
   `settlement_ok` (`total_settlement_mm <= allowable_settlement_mm`).

Write `output/results.json` with exactly these keys:
`q_applied_kPa`, `q_ultimate_kPa`, `q_allowable_kPa`, `elastic_settlement_mm`,
`consolidation_settlement_mm`, `total_settlement_mm`, `bearing_ok`, `settlement_ok`.

Also write `output/report.md`: a short geotechnical memo with formulas, table of values,
and pass/fail conclusion.
