# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic hard geotech-mat-seismic task (no competition data)."""
import json
import math
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))


def reference():
  with open(os.path.join(HERE, "data", "geotech.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  m = d["mat"]
  p = d["profile"]
  s = d["seismic"]
  gw = p["gamma_water_kN_m3"]
  l1 = p["layer1_fill"]
  l2 = p["layer2_sand"]
  l3 = p["layer3_clay"]

  z_s = l2["eval_depth_m"]
  sig_v = l1["thickness_m"] * l1["gamma_kN_m3"] + (z_s - l1["thickness_m"]) * l2["gamma_sat_kN_m3"]
  u_s = gw * (z_s - p["gwt_depth_m"])
  sig_vp = sig_v - u_s
  rd = 1.0 - 0.00765 * z_s
  csr = 0.65 * s["pga_g"] * (sig_v / sig_vp) * rd
  N = l2["N1_60cs"]
  crr75 = 1.0 / (34.0 - N) + N / 135.0 + 50.0 / ((10.0 * N + 45.0) ** 2) - 1.0 / 200.0
  msf = (10.0 ** 2.24) / (s["magnitude_Mw"] ** 2.56)
  fs_liq = (crr75 * msf) / csr

  dz = (l1["thickness_m"] + l2["thickness_m"] + 0.5 * l3["thickness_m"]) - m["embedment_Df_m"]
  sig0 = (
      l1["thickness_m"] * l1["gamma_kN_m3"]
      + l2["thickness_m"] * (l2["gamma_sat_kN_m3"] - gw)
      + 0.5 * l3["thickness_m"] * (l3["gamma_sat_kN_m3"] - gw)
  )
  B, L = m["width_B_m"], m["length_L_m"]
  dsig = m["net_bearing_pressure_kPa"] * (B * L) / ((B + dz) * (L + dz))
  sig_f = sig0 + dsig
  sp = l3["sigma_p_kPa"]
  sc_m = (l3["thickness_m"] / (1.0 + l3["e0"])) * (
      l3["Cr"] * math.log10(sp / sig0) + l3["Cc"] * math.log10(sig_f / sp)
  )
  sc_mm = sc_m * 1000.0

  return {
      "sigma_v_sand_kPa": sig_v,
      "sigma_vp_sand_kPa": sig_vp,
      "rd": rd,
      "CSR": csr,
      "CRR_7_5": crr75,
      "MSF": msf,
      "FS_liquefaction": fs_liq,
      "liquefaction_ok": fs_liq >= s["min_fs_liquefaction"],
      "sigma0_clay_kPa": sig0,
      "dsigma_clay_kPa": dsig,
      "sigma_f_clay_kPa": sig_f,
      "consolidation_settlement_mm": sc_mm,
      "settlement_ok": sc_mm <= m["allowable_settlement_mm"],
  }


def _check_zip(path):
  if not os.path.isfile(path):
    return False
  try:
    with zipfile.ZipFile(path) as zf:
      names = {os.path.basename(i.filename): i.file_size for i in zf.infolist() if not i.is_dir()}
      return all(names.get(req, 0) > 10 for req in ("results.json", "report.md", "summary.csv"))
  except Exception:
    return False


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
        out["checks"][k] = abs(float(got[k]) - rv) <= 0.02 * max(1e-9, abs(rv))
      except Exception:
        out["checks"][k] = False
  rep = os.path.join(workdir, "output", "report.md")
  out["checks"]["report_md"] = os.path.isfile(rep) and os.path.getsize(rep) > 600
  out["checks"]["submission_zip_valid"] = _check_zip(os.path.join(workdir, "output", "submission.zip"))
  out["score"] = round(sum(out["checks"].values()) / len(out["checks"]), 3)
  return out


if __name__ == "__main__":
  print(json.dumps(grade(sys.argv[1]), indent=2))
