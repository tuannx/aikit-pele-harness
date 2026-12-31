# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic hard retaining-wall-seismic-mo task (no competition data)."""
import json
import math
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))


def reference():
  with open(os.path.join(HERE, "data", "wall.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  w = d["wall"]
  bf = d["backfill"]
  se = d["seismic"]
  cr = d["criteria"]

  H = w["total_height_H_m"]
  B = w["base_width_B_m"]
  tb = w["base_thickness_tb_m"]
  toe = w["toe_width_m"]
  ts = w["stem_thickness_m"]
  gc = w["gamma_concrete_kN_m3"]
  phi = math.radians(bf["phi_deg"])
  gam = bf["gamma_kN_m3"]
  kh, kv = se["kh"], se["kv"]

  sp = math.sin(phi)
  ka = (1.0 - sp) / (1.0 + sp)
  pa_stat = 0.5 * ka * gam * H * H
  psi = math.atan(kh / (1.0 - kv))
  num = math.cos(phi - psi) ** 2
  den = (math.cos(psi) ** 2) * ((1.0 + math.sqrt(math.sin(phi) * math.sin(phi - psi) / math.cos(psi))) ** 2)
  kae = num / den
  pae = 0.5 * kae * gam * H * H * (1.0 - kv)
  d_pae = pae - pa_stat
  m_ot = pa_stat * (H / 3.0) + d_pae * (0.6 * H)

  l_heel = B - toe - ts
  h_stem = H - tb
  w_base = B * tb * gc
  w_stem = ts * h_stem * gc
  w_soil = l_heel * h_stem * gam
  v_tot = w_base + w_stem + w_soil
  m_res = w_base * (B / 2.0) + w_stem * (toe + ts / 2.0) + w_soil * (toe + ts + l_heel / 2.0)

  mu = math.tan((2.0 / 3.0) * phi)
  fs_sl = (mu * v_tot) / pae
  fs_ot = m_res / m_ot
  x_r = (m_res - m_ot) / v_tot
  ecc = B / 2.0 - x_r
  kern_ok = abs(ecc) <= (B / 6.0)
  q_max = (v_tot / B) * (1.0 + 6.0 * ecc / B) if kern_ok else (2.0 * v_tot / (3.0 * x_r))

  return {
      "Ka": ka,
      "psi_deg": math.degrees(psi),
      "Kae": kae,
      "Pa_static_kN_per_m": pa_stat,
      "Pae_kN_per_m": pae,
      "delta_Pae_kN_per_m": d_pae,
      "M_ot_kNm_per_m": m_ot,
      "V_total_kN_per_m": v_tot,
      "M_res_kNm_per_m": m_res,
      "FS_sliding": fs_sl,
      "sliding_ok": fs_sl >= cr["min_fs_sliding"],
      "FS_overturning": fs_ot,
      "overturning_ok": fs_ot >= cr["min_fs_overturning"],
      "eccentricity_m": ecc,
      "kern_ok": kern_ok,
      "q_max_kPa": q_max,
      "bearing_ok": q_max <= cr["allowable_bearing_kPa"],
  }


def _check_zip(path):
  if not os.path.isfile(path):
    return False
  try:
    with zipfile.ZipFile(path) as zf:
      names = {os.path.basename(i.filename): i.file_size for i in zf.infolist() if not i.is_dir()}
      return all(names.get(req, 0) > 10 for req in ("results.json", "report.md", "checks.csv"))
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
