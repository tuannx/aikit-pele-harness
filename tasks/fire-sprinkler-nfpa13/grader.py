# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic hard fire-sprinkler-nfpa13 task (no competition data)."""
import json
import math
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
XLSX_ERRORS = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!")


def reference():
  with open(os.path.join(HERE, "data", "sprinkler.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  hz = d["hazard"]
  pp = d["piping"]
  ws = d["water_supply"]
  fp = d["fire_pump"]

  n_heads = math.ceil(hz["remote_area_ft2"] / hz["coverage_per_head_ft2"])
  q_head = hz["design_density_gpm_ft2"] * hz["coverage_per_head_ft2"]
  p_end = max(hz["min_head_pressure_psi"], (q_head / hz["k_factor_gpm_sqrt_psi"]) ** 2)
  q_sprink = n_heads * q_head
  q_tot = q_sprink + hz["hose_stream_gpm"]

  pf = 4.52 * (q_sprink ** 1.85) / ((pp["hazen_williams_C"] ** 1.85) * (pp["internal_diameter_in"] ** 4.87))
  p_fric = pf * pp["equivalent_length_ft"]
  p_elev = pp["psi_per_ft"] * pp["elevation_rise_ft"]
  p_req = p_end + p_fric + p_elev

  p_avail = ws["static_psi"] - (ws["static_psi"] - ws["residual_psi"]) * ((q_tot / ws["test_flow_gpm"]) ** 1.85)
  boost = max(0.0, p_req - p_avail)
  bhp = (q_tot * boost) / (1714.0 * fp["efficiency"])
  kw = bhp * 0.745699872

  return {
      "num_heads": n_heads,
      "Q_head_gpm": q_head,
      "P_end_psi": p_end,
      "Q_sprinkler_gpm": q_sprink,
      "Q_total_gpm": q_tot,
      "friction_psi_per_ft": pf,
      "P_friction_psi": p_fric,
      "P_elevation_psi": p_elev,
      "P_required_psi": p_req,
      "P_available_psi": p_avail,
      "city_supply_sufficient": p_avail >= p_req,
      "pump_boost_psi": boost,
      "pump_bhp": bhp,
      "pump_kW": kw,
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
    if isinstance(rv, bool) or isinstance(rv, int):
      out["checks"][k] = got.get(k) == rv
    else:
      try:
        out["checks"][k] = abs(float(got[k]) - rv) <= 0.02 * max(1e-9, abs(rv))
      except Exception:
        out["checks"][k] = False
  clean_xlsx, has_f = _check_xlsx(os.path.join(workdir, "output", "hydraulics_nfpa13.xlsx"))
  out["checks"]["nfpa13_xlsx_clean"] = clean_xlsx
  out["checks"]["nfpa13_xlsx_formula"] = has_f
  rep = os.path.join(workdir, "output", "report.md")
  out["checks"]["report_md"] = os.path.isfile(rep) and os.path.getsize(rep) > 600
  out["score"] = round(sum(out["checks"].values()) / len(out["checks"]), 3)
  return out


if __name__ == "__main__":
  print(json.dumps(grade(sys.argv[1]), indent=2))
