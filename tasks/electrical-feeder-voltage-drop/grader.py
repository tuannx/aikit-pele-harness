# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic hard electrical-feeder-voltage-drop task (no competition data)."""
import json
import math
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
XLSX_ERRORS = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!")


def reference():
  with open(os.path.join(HERE, "data", "feeder.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  sy = d["system"]
  tx = d["upstream_transformer"]

  v_ll = sy["voltage_LL_V"]
  pf = sy["power_factor"]
  sin_t = math.sqrt(1.0 - pf * pf)
  s_kva = sy["active_load_kW"] / pf
  i_fl = (sy["active_load_kW"] * 1000.0) / (math.sqrt(3.0) * v_ll * pf)
  i_req = sy["continuous_factor"] * i_fl
  sets = sy["parallel_sets_per_phase"]
  l_km = sy["one_way_length_m"] / 1000.0

  sel = None
  for cond in d["conductors"]:
    i_eff = sets * cond["base_ampacity_A"] * sy["temp_derating_Ft"] * sy["bundling_derating_Fa"]
    dv = math.sqrt(3.0) * i_fl * l_km * (cond["R_ohm_per_km"] * pf + cond["X_ohm_per_km"] * sin_t) / sets
    vd_pct = 100.0 * dv / v_ll
    loss_kw = 3.0 * (i_fl ** 2) * (cond["R_ohm_per_km"] * l_km / sets) / 1000.0
    if i_eff >= i_req and vd_pct <= sy["max_voltage_drop_pct"]:
      sel = (cond["size"], i_eff, dv, vd_pct, loss_kw)
      break
  sel_size, sel_amp, sel_dv, sel_vd_pct, sel_loss = sel

  i_tx_fl = (tx["rating_kVA"] * 1000.0) / (math.sqrt(3.0) * v_ll)
  i_sc_ka = (i_tx_fl / (tx["impedance_pct"] / 100.0)) / 1000.0

  return {
      "S_kVA": s_kva,
      "I_FL_A": i_fl,
      "I_required_A": i_req,
      "selected_conductor": sel_size,
      "selected_ampacity_A": sel_amp,
      "selected_vd_V": sel_dv,
      "selected_vd_pct": sel_vd_pct,
      "ampacity_ok": sel_amp >= i_req,
      "vd_ok": sel_vd_pct <= sy["max_voltage_drop_pct"],
      "copper_loss_kW": sel_loss,
      "I_sc_kA": i_sc_ka,
      "aic_ok": i_sc_ka <= tx["breaker_aic_kA"],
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
        out["checks"][k] = abs(float(got[k]) - rv) <= 0.02 * max(1e-9, abs(rv))
      except Exception:
        out["checks"][k] = False
  clean_xlsx, has_f = _check_xlsx(os.path.join(workdir, "output", "feeder_schedule.xlsx"))
  out["checks"]["feeder_xlsx_clean"] = clean_xlsx
  out["checks"]["feeder_xlsx_formula"] = has_f
  rep = os.path.join(workdir, "output", "report.md")
  out["checks"]["report_md"] = os.path.isfile(rep) and os.path.getsize(rep) > 600
  out["score"] = round(sum(out["checks"].values()) / len(out["checks"]), 3)
  return out


if __name__ == "__main__":
  print(json.dumps(grade(sys.argv[1]), indent=2))
