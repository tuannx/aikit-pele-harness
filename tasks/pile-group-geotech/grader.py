# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic hard pile-group-geotech task (no competition data)."""
import json
import math
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))


def reference():
  with open(os.path.join(HERE, "data", "piles.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  g = d["group"]
  s = d["soil"]

  D = g["pile_diameter_D_m"]
  L = g["pile_length_L_m"]
  p = math.pi * D
  ap = math.pi * D * D / 4.0

  qs1 = s["clay_alpha"] * s["clay_su_kPa"] * p * s["clay_length_L1_m"]
  qs2 = s["sand_beta"] * s["sand_sigma_vp_avg_kPa"] * p * s["sand_length_L2_m"]
  qs_tot = qs1 + qs2
  qp_unit = min(s["tip_sigma_vp_kPa"] * s["tip_Nq_star"], s["tip_limit_ql_kPa"])
  qp = qp_unit * ap
  qu_single = qs_tot + qp

  m, n = g["rows_m"], g["cols_n"]
  theta_deg = math.degrees(math.atan(D / g["spacing_s_m"]))
  eta = 1.0 - (theta_deg / 90.0) * (((n - 1) * m + (m - 1) * n) / (m * n))
  qu_grp = eta * (m * n) * qu_single
  qallow_grp = qu_grp / g["required_FS"]
  fs_act = qu_grp / g["working_load_kN"]

  q_sw = g["working_load_kN"] / (m * n)
  delta_mm = ((q_sw * 1000.0) * L / (ap * g["composite_Ep_GPa"] * 1e9)) * g["load_dist_xi"] * 1000.0

  return {
      "Qs_clay_kN": qs1,
      "Qs_sand_kN": qs2,
      "Qs_total_kN": qs_tot,
      "Qp_kN": qp,
      "Qu_single_kN": qu_single,
      "theta_deg": theta_deg,
      "eta_group": eta,
      "Qu_group_kN": qu_grp,
      "Qallow_group_kN": qallow_grp,
      "FS_actual": fs_act,
      "group_capacity_ok": qallow_grp >= g["working_load_kN"],
      "elastic_shortening_mm": delta_mm,
      "shortening_ok": delta_mm <= g["allowable_shortening_mm"],
  }


def _check_zip(path):
  if not os.path.isfile(path):
    return False
  try:
    with zipfile.ZipFile(path) as zf:
      names = {os.path.basename(i.filename): i.file_size for i in zf.infolist() if not i.is_dir()}
      return all(names.get(req, 0) > 10 for req in ("results.json", "report.md", "pile_summary.csv"))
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
