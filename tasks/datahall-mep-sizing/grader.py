# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic hard datahall-mep-sizing task (no competition data)."""
import json
import math
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
G = 9.80665
XLSX_ERRORS = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!")


def reference():
  with open(os.path.join(HERE, "data", "network.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  base_kw = 0.0
  for z in d["zones"]:
    base_kw += z.get("it_load_kW", 0.0)
    base_kw += z.get("it_load_TR", 0.0) * 3.5168528420667
    base_kw += z.get("aux_load_kW", 0.0)
    base_kw += z.get("aux_load_BTU_per_hr", 0.0) * 0.00029307107

  wl = d["water_loop"]
  design_kw = base_kw * wl["design_factor"]
  design_tr = design_kw / 3.5168528420667
  dt_k = (wl["return_temp_F"] - wl["supply_temp_F"]) * 5.0 / 9.0
  m_dot = design_kw / (wl["cp_kJ_kgK"] * dt_k)
  q_m3s = m_dot / wl["density_kg_m3"]
  q_gpm = q_m3s / (0.003785411784 / 60.0)

  hp = d["header_pipe"]
  L_m = hp["equivalent_length_ft"] * 0.3048
  eps_m = hp["roughness_mm"] / 1000.0
  sel = None
  for cand in hp["nps_catalog_mm"]:
    D = cand["id_mm"] / 1000.0
    v = q_m3s / (math.pi * D * D / 4.0)
    re_num = wl["density_kg_m3"] * v * D / wl["viscosity_Pa_s"]
    inv_sqrt_f = -1.8 * math.log10(((eps_m / D) / 3.7) ** 1.11 + 6.9 / re_num)
    f_d = 1.0 / (inv_sqrt_f * inv_sqrt_f)
    grad = f_d * (1.0 / D) * 0.5 * wl["density_kg_m3"] * v * v
    hf = f_d * (L_m / D) * (v * v) / (2.0 * G)
    if v <= hp["max_velocity_m_s"] and grad <= hp["max_gradient_Pa_per_m"]:
      sel = (cand["nps"], v, grad, hf)
      break
  sel_nps, sel_v, sel_grad, sel_hf = sel

  pc = d["pump_curve"]
  q_op_m3s = math.sqrt((pc["shutoff_head_H0_m"] - pc["static_and_coil_head_m"]) / (pc["curve_coeff_c_s2_per_m5"] + pc["system_k_s2_per_m5"]))
  h_op = pc["static_and_coil_head_m"] + pc["system_k_s2_per_m5"] * (q_op_m3s ** 2)
  p_op_kw = (wl["density_kg_m3"] * G * q_op_m3s * h_op / 1000.0) / pc["pump_efficiency"]

  return {
      "base_total_kW": base_kw,
      "design_total_kW": design_kw,
      "design_total_TR": design_tr,
      "delta_T_K": dt_k,
      "design_mass_flow_kg_s": m_dot,
      "design_flow_gpm": q_gpm,
      "selected_nps": sel_nps,
      "selected_velocity_m_s": sel_v,
      "selected_gradient_Pa_per_m": sel_grad,
      "header_friction_head_m": sel_hf,
      "Q_op_L_s": q_op_m3s * 1000.0,
      "H_op_m": h_op,
      "operating_pump_kW": p_op_kw,
      "pump_meets_design_flow": q_op_m3s >= q_m3s,
  }


def _check_xlsx(path):
  if not os.path.isfile(path) or os.path.getsize(path) < 100:
    return False, False
  has_formula = False
  clean = True
  try:
    with zipfile.ZipFile(path) as zf:
      sheets = [n for n in zf.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml")]
      if not sheets:
        return False, False
      for n in sheets:
        txt = zf.read(n).decode("utf-8", errors="replace")
        if "<f" in txt:
          has_formula = True
        if any(err in txt for err in XLSX_ERRORS):
          clean = False
  except Exception:
    return False, False
  return clean, has_formula


def grade(workdir):
  ref = reference()
  out = {"checks": {}, "reference": {k: (round(v, 5) if isinstance(v, float) else v) for k, v in ref.items()}}
  try:
    with open(os.path.join(workdir, "output", "results.json"), encoding="utf-8") as fh:
      got = json.load(fh)
  except Exception as exc:
    out.update(score=0.0, error=f"results.json: {type(exc).__name__}")
    return out
  for k, rv in ref.items():
    if isinstance(rv, bool) or isinstance(rv, str):
      out["checks"][k] = got.get(k) == rv
    else:
      try:
        tol = 0.025 if k in ("selected_gradient_Pa_per_m", "header_friction_head_m") else 0.02
        out["checks"][k] = abs(float(got[k]) - rv) <= tol * max(1e-9, abs(rv))
      except Exception:
        out["checks"][k] = False
  clean_xlsx, has_f = _check_xlsx(os.path.join(workdir, "output", "boq_hydraulics.xlsx"))
  out["checks"]["boq_xlsx_clean"] = clean_xlsx
  out["checks"]["boq_xlsx_formula"] = has_f
  rep = os.path.join(workdir, "output", "report.md")
  out["checks"]["report_md"] = os.path.isfile(rep) and os.path.getsize(rep) > 600
  out["score"] = round(sum(out["checks"].values()) / len(out["checks"]), 3)
  return out


if __name__ == "__main__":
  print(json.dumps(grade(sys.argv[1]), indent=2))
