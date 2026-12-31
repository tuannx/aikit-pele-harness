# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic hard steel-frame-opt task (no competition data)."""
import json
import math
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
XLSX_ERRORS = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!")


def reference():
  with open(os.path.join(HERE, "data", "frame.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  s = d["seismic"]
  stories = d["stories"]
  w_total = sum(st["weight_kN"] for st in stories)
  r_ie = s["R"] / s["Ie"]
  cs_raw = s["Sds"] / r_ie
  cs_max = s["Sd1"] / (s["T_sec"] * r_ie)
  cs_min = max(0.044 * s["Sds"] * s["Ie"], 0.01)
  if s["S1"] >= 0.6:
    cs_min = max(cs_min, 0.5 * s["S1"] / r_ie)
  cs = max(cs_min, min(cs_raw, cs_max))
  v_base = cs * w_total

  T = s["T_sec"]
  k_exp = 1.0 if T <= 0.5 else (2.0 if T >= 2.5 else 1.0 + 0.5 * (T - 0.5))

  elevs = []
  cum = 0.0
  for st in stories:
    cum += st["height_m"]
    elevs.append(cum)
  denom = sum(st["weight_kN"] * (h ** k_exp) for st, h in zip(stories, elevs))
  forces = [v_base * (st["weight_kN"] * (h ** k_exp)) / denom for st, h in zip(stories, elevs)]
  shears = [sum(forces[i:]) for i in range(len(forces))]
  otm = sum(f * h for f, h in zip(forces, elevs))

  drifts = []
  thetas = []
  for st, vx in zip(stories, shears):
    d_xe = vx / st["k_lateral_kN_per_m"]
    d_x = s["Cd"] * d_xe / s["Ie"]
    drifts.append(d_x / st["height_m"])
    thetas.append((st["gravity_P_kN"] * d_x) / (vx * st["height_m"] * s["Cd"]))

  max_drift = max(drifts)
  gov_story = drifts.index(max_drift) + 1
  max_theta = max(thetas)

  cc = d["column_check"]
  E_MPa = cc["E_GPa"] * 1000.0
  Fy = cc["fy_MPa"]
  KL_mm = cc["k_factor"] * cc["unbraced_length_m"] * 1000.0
  qualifying = []
  for sec in cc["catalog"]:
    A_mm2 = sec["area_cm2"] * 100.0
    I_mm4 = sec["I_min_cm4"] * 1e4
    r_mm = math.sqrt(I_mm4 / A_mm2)
    slend = KL_mm / r_mm
    Fe = (math.pi ** 2) * E_MPa / (slend ** 2)
    Fcr = ((0.658 ** (Fy / Fe)) * Fy) if (Fy / Fe <= 2.25) else (0.877 * Fe)
    phi_pn = cc["phi_c"] * Fcr * A_mm2 / 1000.0
    if phi_pn >= cc["factored_axial_Pu_kN"]:
      qualifying.append((sec["mass_kg_per_m"], sec["section"], phi_pn))
  qualifying.sort()
  _, sel_sec, sel_pn = qualifying[0]

  return {
      "W_total_kN": w_total,
      "Cs_governing": cs,
      "base_shear_kN": v_base,
      "k_exponent": k_exp,
      "story_forces_kN": forces,
      "story_shears_kN": shears,
      "base_overturning_moment_kNm": otm,
      "max_drift_ratio": max_drift,
      "governing_drift_story": gov_story,
      "drift_ok": max_drift <= d["drift_limit_ratio"],
      "max_theta": max_theta,
      "p_delta_ok": max_theta <= d["p_delta_theta_max"],
      "selected_section": sel_sec,
      "selected_phi_Pn_kN": sel_pn,
      "selected_utilization": cc["factored_axial_Pu_kN"] / sel_pn,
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
    if isinstance(rv, bool) or isinstance(rv, str) or isinstance(rv, int):
      out["checks"][k] = got.get(k) == rv
    elif isinstance(rv, list):
      gv = got.get(k)
      out["checks"][k] = (
          isinstance(gv, list)
          and len(gv) == len(rv)
          and all(abs(float(a) - b) <= 0.02 * max(1e-9, abs(b)) for a, b in zip(gv, rv))
      )
    else:
      try:
        out["checks"][k] = abs(float(got[k]) - rv) <= 0.02 * max(1e-9, abs(rv))
      except Exception:
        out["checks"][k] = False
  clean_xlsx, has_f = _check_xlsx(os.path.join(workdir, "output", "schedule.xlsx"))
  out["checks"]["schedule_xlsx_clean"] = clean_xlsx
  out["checks"]["schedule_xlsx_formula"] = has_f
  rep = os.path.join(workdir, "output", "report.md")
  out["checks"]["report_md"] = os.path.isfile(rep) and os.path.getsize(rep) > 600
  out["score"] = round(sum(out["checks"].values()) / len(out["checks"]), 3)
  return out


if __name__ == "__main__":
  print(json.dumps(grade(sys.argv[1]), indent=2))
