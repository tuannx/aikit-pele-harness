# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic footing-mini task (no competition data)."""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def reference():
  d = json.load(open(os.path.join(HERE, "data", "footing.json")))
  B, L, df = d["width_B_m"], d["length_L_m"], d["depth_m"]
  q_app = d["column_load_kN"] / (B * L)
  s = d["soil"]
  phi = math.radians(s["friction_angle_deg"])
  tan_phi = math.tan(phi)
  kp = (1.0 + math.sin(phi)) / (1.0 - math.sin(phi))
  nq = math.exp(math.pi * tan_phi) * kp
  nc = (nq - 1.0) / tan_phi
  ng = 2.0 * (nq + 1.0) * tan_phi
  sc, sq, sg = 1.0 + (nq / nc), 1.0 + tan_phi, 0.6
  q_sur = s["unit_weight_kN_m3"] * df
  qu = s["cohesion_kPa"] * nc * sc + q_sur * nq * sq + 0.5 * s["unit_weight_kN_m3"] * B * ng * sg
  q_all = qu / d["required_fs_bearing"]
  se_mm = (q_app * B * (1.0 - s["poisson_ratio"] ** 2) * s["influence_factor_Is"] / s["elastic_modulus_Es_kPa"]) * 1000.0
  c = d["clay_layer"]
  sc_mm = (c["Cc"] * c["thickness_m"] / (1.0 + c["e0"])) * math.log10((c["sigma0_kPa"] + c["dsigma_kPa"]) / c["sigma0_kPa"]) * 1000.0
  tot_mm = se_mm + sc_mm
  return {
      "q_applied_kPa": q_app,
      "q_ultimate_kPa": qu,
      "q_allowable_kPa": q_all,
      "elastic_settlement_mm": se_mm,
      "consolidation_settlement_mm": sc_mm,
      "total_settlement_mm": tot_mm,
      "bearing_ok": q_app <= q_all,
      "settlement_ok": tot_mm <= d["allowable_settlement_mm"],
  }


def grade(workdir):
  ref = reference()
  out = {"checks": {}, "reference": {k: (round(v, 3) if isinstance(v, float) else v) for k, v in ref.items()}}
  try:
    got = json.load(open(os.path.join(workdir, "output", "results.json")))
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
  out["checks"]["report_md"] = os.path.isfile(rep) and os.path.getsize(rep) > 200
  out["score"] = round(sum(out["checks"].values()) / len(out["checks"]), 3)
  return out


if __name__ == "__main__":
  print(json.dumps(grade(sys.argv[1]), indent=2))
