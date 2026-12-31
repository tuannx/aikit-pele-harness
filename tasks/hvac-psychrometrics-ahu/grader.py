# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic hard hvac-psychrometrics-ahu task (no competition data)."""
import json
import math
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
XLSX_ERRORS = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!")


def _psych(t_c, rh_pct, p_kpa):
  p_ws = 0.61078 * math.exp((17.27 * t_c) / (t_c + 237.3))
  p_w = (rh_pct / 100.0) * p_ws
  w = 0.621945 * p_w / (p_kpa - p_w)
  h = 1.006 * t_c + w * (2501.0 + 1.86 * t_c)
  v = 0.287042 * (t_c + 273.15) * (1.0 + 1.607858 * w) / p_kpa
  return w, h, v


def reference():
  with open(os.path.join(HERE, "data", "ahu.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  P = d["pressure_kPa"]
  m_da = d["supply_dry_air_mass_flow_kg_s"]
  f = d["outdoor_air_fraction"]

  w_oa, h_oa, _ = _psych(d["outdoor_air"]["temp_C"], d["outdoor_air"]["rh_pct"], P)
  w_ra, h_ra, _ = _psych(d["return_air"]["temp_C"], d["return_air"]["rh_pct"], P)
  w_sa, h_sa, v_sa = _psych(d["supply_air"]["temp_C"], d["supply_air"]["rh_pct"], P)

  w_mix = f * w_oa + (1.0 - f) * w_ra
  h_mix = f * h_oa + (1.0 - f) * h_ra
  t_mix = (h_mix - 2501.0 * w_mix) / (1.006 + 1.86 * w_mix)

  q_tot = m_da * (h_mix - h_sa)
  q_tr = q_tot / 3.5168528420667
  q_sens = m_da * 1.006 * (t_mix - d["supply_air"]["temp_C"])
  q_lat = q_tot - q_sens
  shr = q_sens / q_tot
  cond = m_da * (w_mix - w_sa) * 3600.0

  q_vol = m_da * v_sa
  fan = d["fan"]
  fan_kw = (q_vol * fan["total_pressure_Pa"] / 1000.0) / (fan["fan_efficiency"] * fan["motor_efficiency"])

  return {
      "W_OA_kg_kg": w_oa,
      "h_OA_kJ_kg": h_oa,
      "W_RA_kg_kg": w_ra,
      "h_RA_kJ_kg": h_ra,
      "W_mix_kg_kg": w_mix,
      "h_mix_kJ_kg": h_mix,
      "T_mix_C": t_mix,
      "W_SA_kg_kg": w_sa,
      "h_SA_kJ_kg": h_sa,
      "coil_total_load_kW": q_tot,
      "coil_total_load_TR": q_tr,
      "coil_sensible_load_kW": q_sens,
      "coil_latent_load_kW": q_lat,
      "SHR": shr,
      "condensate_kg_per_hr": cond,
      "dehumidifying_ok": w_mix > w_sa,
      "supply_airflow_m3_s": q_vol,
      "fan_electrical_kW": fan_kw,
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
    if isinstance(rv, bool):
      out["checks"][k] = got.get(k) is rv
    else:
      try:
        out["checks"][k] = abs(float(got[k]) - rv) <= 0.025 * max(1e-9, abs(rv))
      except Exception:
        out["checks"][k] = False
  clean_xlsx, has_f = _check_xlsx(os.path.join(workdir, "output", "ahu_balance.xlsx"))
  out["checks"]["ahu_xlsx_clean"] = clean_xlsx
  out["checks"]["ahu_xlsx_formula"] = has_f
  rep = os.path.join(workdir, "output", "report.md")
  out["checks"]["report_md"] = os.path.isfile(rep) and os.path.getsize(rep) > 600
  out["score"] = round(sum(out["checks"].values()) / len(out["checks"]), 3)
  return out


if __name__ == "__main__":
  print(json.dumps(grade(sys.argv[1]), indent=2))
