# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic hard wind-load-asce7 task (no competition data)."""
import json
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
XLSX_ERRORS = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!")


def reference():
  with open(os.path.join(HERE, "data", "wind.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  b = d["building"]
  w = d["wind"]

  kzs = []
  qzs = []
  for band in b["bands"]:
    z_eff = max(band["z_top_m"], w["z_min_m"])
    kz = 2.01 * ((z_eff / w["zg_m"]) ** (2.0 / w["alpha"]))
    qz = 0.613 * kz * w["Kzt"] * w["Kd"] * w["Ke"] * (w["V_m_s"] ** 2) / 1000.0
    kzs.append(kz)
    qzs.append(qz)
  qh = qzs[-1]
  p_lee = qh * w["G"] * w["Cp_leeward"]
  p_nets = [qz * w["G"] * w["Cp_windward"] - p_lee for qz in qzs]
  forces = [pn * b["width_B_m"] * band["band_height_m"] for pn, band in zip(p_nets, b["bands"])]
  v_base = sum(forces)
  otm = sum(f * band["centroid_z_m"] for f, band in zip(forces, b["bands"]))
  max_ww = qh * w["G"] * w["Cp_windward"] + qh * w["GCpi"]
  roof_up = abs(qh * w["G"] * w["Cp_roof"]) + qh * w["GCpi"]

  return {
      "Kz_levels": kzs,
      "qz_levels_kPa": qzs,
      "qh_kPa": qh,
      "p_leeward_kPa": p_lee,
      "band_net_pressures_kPa": p_nets,
      "band_forces_kN": forces,
      "base_shear_kN": v_base,
      "base_overturning_moment_kNm": otm,
      "base_shear_ok": v_base <= d["criteria"]["allowable_base_shear_kN"],
      "max_windward_net_kPa": max_ww,
      "roof_net_uplift_kPa": roof_up,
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
  clean_xlsx, has_f = _check_xlsx(os.path.join(workdir, "output", "wind_schedule.xlsx"))
  out["checks"]["wind_xlsx_clean"] = clean_xlsx
  out["checks"]["wind_xlsx_formula"] = has_f
  rep = os.path.join(workdir, "output", "report.md")
  out["checks"]["report_md"] = os.path.isfile(rep) and os.path.getsize(rep) > 600
  out["score"] = round(sum(out["checks"].values()) / len(out["checks"]), 3)
  return out


if __name__ == "__main__":
  print(json.dumps(grade(sys.argv[1]), indent=2))
