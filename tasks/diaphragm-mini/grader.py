# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic diaphragm-mini task (no competition data)."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def reference():
  d = json.load(open(os.path.join(HERE, "data", "diaphragm.json")))
  s = d["seismic"]
  r_ie = s["R"] / s["Ie"]
  cs_raw = s["sds"] / r_ie
  cs_max = s["sd1"] / (s["T_sec"] * r_ie)
  cs_min = max(0.044 * s["sds"] * s["Ie"], 0.01)
  if s["s1"] >= 0.6:
    cs_min = max(cs_min, 0.5 * s["s1"] / r_ie)
  cs = max(cs_min, min(cs_raw, cs_max))
  v_base = cs * s["weight_kN"]
  v_end = 0.5 * v_base
  unit_v = v_end / d["depth_B_m"]
  m_max = v_base * d["span_L_m"] / 8.0
  chord = m_max / d["depth_B_m"]
  return {
      "Cs_governing": cs,
      "base_shear_kN": v_base,
      "end_reaction_shear_kN": v_end,
      "unit_shear_kN_per_m": unit_v,
      "max_diaphragm_moment_kNm": m_max,
      "chord_force_kN": chord,
      "shear_ok": unit_v <= d["allowable_unit_shear_kN_per_m"],
  }


def grade(workdir):
  ref = reference()
  out = {"checks": {}, "reference": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in ref.items()}}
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
