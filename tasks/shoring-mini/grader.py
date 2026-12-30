# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic shoring-mini task (no competition data)."""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def reference():
  with open(os.path.join(HERE, "data", "shoring.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  H = d["excavation_depth_H_m"]
  zw = d["gwt_depth_zw_m"]
  D = d["embedment_depth_D_m"]
  h2 = H - zw
  s = d["soil"]
  phi = math.radians(s["friction_angle_deg"])
  sp = math.sin(phi)
  ka = (1.0 - sp) / (1.0 + sp)
  kp = (1.0 + sp) / (1.0 - sp)
  g_moist = s["gamma_moist_kN_m3"]
  g_sat = s["gamma_sat_kN_m3"]
  g_w = s["gamma_water_kN_m3"]
  g_eff = g_sat - g_w
  q = d["surcharge_q_kPa"]

  pa1 = 0.5 * ka * g_moist * zw * zw
  pa2_rect = (ka * g_moist * zw) * h2
  pa2_tri = 0.5 * ka * g_eff * h2 * h2
  pa2 = pa2_rect + pa2_tri
  pa_q = ka * q * H
  pw = 0.5 * g_w * h2 * h2

  p_drive = pa1 + pa2 + pa_q + pw
  m_ot = (
      pa1 * (h2 + zw / 3.0)
      + pa2_rect * (h2 / 2.0)
      + pa2_tri * (h2 / 3.0)
      + pa_q * (H / 2.0)
      + pw * (h2 / 3.0)
  )
  pp = 0.5 * kp * g_eff * D * D
  fs_slide = pp / p_drive
  crit = d["criteria"]
  return {
      "Ka": ka,
      "Kp": kp,
      "gamma_eff_kN_m3": g_eff,
      "Pa_above_gwt_kN_per_m": pa1,
      "Pa_below_gwt_kN_per_m": pa2,
      "Pa_surcharge_kN_per_m": pa_q,
      "Pw_hydrostatic_kN_per_m": pw,
      "total_driving_force_kN_per_m": p_drive,
      "dredge_overturning_moment_kNm_per_m": m_ot,
      "passive_thrust_kN_per_m": pp,
      "fs_sliding": fs_slide,
      "sliding_ok": fs_slide >= crit["min_fs_sliding"],
      "wall_moment_ok": m_ot <= crit["allowable_dredge_moment_kNm_per_m"],
  }


def grade(workdir):
  ref = reference()
  out = {
      "checks": {},
      "reference": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in ref.items()},
  }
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
  out["checks"]["report_md"] = os.path.isfile(rep) and os.path.getsize(rep) > 300
  out["score"] = round(sum(out["checks"].values()) / len(out["checks"]), 3)
  return out


if __name__ == "__main__":
  print(json.dumps(grade(sys.argv[1]), indent=2))
