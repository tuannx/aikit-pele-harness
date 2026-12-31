# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic hard stormwater-rational-detention task (no competition data)."""
import json
import math
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))


def reference():
  with open(os.path.join(HERE, "data", "site.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  subs = d["subcatchments"]
  hy = d["hydrology"]
  cv = d["culvert"]

  a_tot = sum(s["area_ha"] for s in subs)
  c_comp = sum(s["area_ha"] * s["C"] for s in subs) / a_tot
  q_pre = hy["C_pre_dev"] * hy["intensity_mm_per_hr"] * a_tot / 360.0
  q_post = c_comp * hy["intensity_mm_per_hr"] * a_tot / 360.0
  dq = q_post - q_pre
  v_det = dq * (hy["storm_duration_min"] * 60.0)

  sel = None
  for d_mm in cv["catalog_diameters_mm"]:
    D = d_mm / 1000.0
    area = math.pi * D * D / 4.0
    rh = D / 4.0
    q_full = (1.0 / cv["manning_n"]) * area * (rh ** (2.0 / 3.0)) * math.sqrt(cv["slope_m_per_m"])
    v_full = q_full / area
    if q_full >= q_post:
      sel = (d_mm, q_full, v_full)
      break
  sel_d, sel_q, sel_v = sel

  return {
      "total_area_ha": a_tot,
      "C_composite": c_comp,
      "Q_pre_m3_s": q_pre,
      "Q_post_m3_s": q_post,
      "delta_Q_m3_s": dq,
      "detention_volume_m3": v_det,
      "selected_diameter_mm": sel_d,
      "selected_Q_full_m3_s": sel_q,
      "selected_v_full_m_s": sel_v,
      "capacity_utilization": q_post / sel_q,
      "self_cleansing_ok": sel_v >= cv["min_self_cleansing_v_m_s"],
  }


def _check_zip(path):
  if not os.path.isfile(path):
    return False
  try:
    with zipfile.ZipFile(path) as zf:
      names = {os.path.basename(i.filename): i.file_size for i in zf.infolist() if not i.is_dir()}
      return all(names.get(req, 0) > 10 for req in ("results.json", "report.md", "hydrology.csv"))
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
    if isinstance(rv, bool) or isinstance(rv, int):
      out["checks"][k] = got.get(k) == rv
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
