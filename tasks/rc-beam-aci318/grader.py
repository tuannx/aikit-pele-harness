# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic hard rc-beam-aci318 task (no competition data)."""
import json
import math
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
XLSX_ERRORS = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!")


def reference():
  with open(os.path.join(HERE, "data", "rc_beam.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  g = d["geometry"]
  m = d["materials"]
  ld = d["loads"]
  sh = d["shear_stirrups"]

  wu = max(1.4 * ld["dead_load_kN_per_m"], 1.2 * ld["dead_load_kN_per_m"] + 1.6 * ld["live_load_kN_per_m"])
  L = g["span_L_m"]
  b = g["width_b_mm"]
  dv = g["effective_depth_d_mm"]
  fc = m["fc_MPa"]
  fy = m["fy_MPa"]
  mu = wu * L * L / 8.0
  vu = wu * L / 2.0

  beta1 = max(0.65, min(0.85, 0.85 - 0.05 * (fc - 28.0) / 7.0))
  rn = (mu * 1e6) / (0.90 * b * dv * dv)
  rho_req = (0.85 * fc / fy) * (1.0 - math.sqrt(1.0 - 2.0 * rn / (0.85 * fc)))
  as_req = rho_req * b * dv
  as_min = max(0.25 * math.sqrt(fc) / fy, 1.4 / fy) * b * dv
  as_gov = max(as_req, as_min)

  cands = []
  for bar in d["rebar_catalog"]:
    for n in range(d["min_bars"], d["max_bars"] + 1):
      area = n * bar["area_mm2"]
      if area >= as_gov:
        cands.append((area, n, bar["size"]))
  cands.sort()
  as_prov, n_bars, bar_size = cands[0]

  a_mm = as_prov * fy / (0.85 * fc * b)
  c_mm = a_mm / beta1
  eps_t = 0.003 * (dv - c_mm) / c_mm
  phi_mn = 0.90 * as_prov * fy * (dv - 0.5 * a_mm) / 1e6

  vc = 0.17 * math.sqrt(fc) * b * dv / 1000.0
  vs_req = max(0.0, vu / sh["phi_v"] - vc)
  s_max = min(dv / 2.0, sh["max_spacing_cap_mm"])
  s_req = (sh["Av_2leg_mm2"] * m["fyt_MPa"] * dv) / (vs_req * 1000.0) if vs_req > 0.0 else s_max
  s_gov = min(s_req, s_max)

  return {
      "wu_governing_kN_per_m": wu,
      "Mu_kNm": mu,
      "Vu_kN": vu,
      "beta1": beta1,
      "As_req_mm2": as_req,
      "As_min_mm2": as_min,
      "selected_bar_size": bar_size,
      "selected_bar_count": n_bars,
      "As_prov_mm2": as_prov,
      "a_mm": a_mm,
      "epsilon_t": eps_t,
      "tension_controlled_ok": eps_t >= 0.005,
      "phi_Mn_kNm": phi_mn,
      "Vc_kN": vc,
      "Vs_req_kN": vs_req,
      "s_gov_mm": s_gov,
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
    else:
      try:
        out["checks"][k] = abs(float(got[k]) - rv) <= 0.02 * max(1e-9, abs(rv))
      except Exception:
        out["checks"][k] = False
  clean_xlsx, has_f = _check_xlsx(os.path.join(workdir, "output", "rebar_schedule.xlsx"))
  out["checks"]["rebar_xlsx_clean"] = clean_xlsx
  out["checks"]["rebar_xlsx_formula"] = has_f
  rep = os.path.join(workdir, "output", "report.md")
  out["checks"]["report_md"] = os.path.isfile(rep) and os.path.getsize(rep) > 600
  out["score"] = round(sum(out["checks"].values()) / len(out["checks"]), 3)
  return out


if __name__ == "__main__":
  print(json.dumps(grade(sys.argv[1]), indent=2))
