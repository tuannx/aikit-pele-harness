# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Reference grader for the synthetic mep-cooling-mini task (no competition data)."""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
G = 9.80665


def reference():
  with open(os.path.join(HERE, "data", "mep_hall.json"), encoding="utf-8") as fh:
    d = json.load(fh)
  c = d["cooling"]
  p = d["pipe"]
  f = d["fire_barrier"]

  base_kw = c["num_racks"] * c["kw_per_rack"] + c["misc_heat_gain_kW"]
  design_kw = base_kw * c["design_safety_factor"]
  design_tr = design_kw / 3.5168528420667
  dt = c["return_temp_C"] - c["supply_temp_C"]
  m_dot = design_kw / (c["cp_kJ_kgK"] * dt)
  q_m3s = m_dot / c["density_kg_m3"]
  q_ls = q_m3s * 1000.0
  q_gpm = q_m3s / (0.003785411784 / 60.0)

  D = p["internal_diameter_m"]
  area = math.pi * D * D / 4.0
  vel = q_m3s / area
  re_num = c["density_kg_m3"] * vel * D / c["viscosity_Pa_s"]
  inv_sqrt_f = -1.8 * math.log10(((p["roughness_m"] / D) / 3.7) ** 1.11 + 6.9 / re_num)
  f_d = 1.0 / (inv_sqrt_f * inv_sqrt_f)
  hf = f_d * (p["equivalent_length_m"] / D) * (vel * vel) / (2.0 * G)
  tdh = hf + p["minor_and_coil_head_m"]
  dp_kpa = c["density_kg_m3"] * G * tdh / 1000.0
  pump_kw = (c["density_kg_m3"] * G * q_m3s * tdh / 1000.0) / p["pump_efficiency"]

  t_hr = f["duration_minutes"] / 60.0
  st = math.sqrt(t_hr)
  t_c = f["initial_temp_C"] + 750.0 * (1.0 - math.exp(-3.79553 * st)) + 170.41 * st
  t_f = t_c * 9.0 / 5.0 + 32.0

  return {
      "base_load_kW": base_kw,
      "design_load_kW": design_kw,
      "design_load_TR": design_tr,
      "mass_flow_kg_s": m_dot,
      "volumetric_flow_L_s": q_ls,
      "volumetric_flow_gpm": q_gpm,
      "pipe_velocity_m_s": vel,
      "reynolds_number": re_num,
      "darcy_friction_factor": f_d,
      "friction_head_loss_m": hf,
      "total_dynamic_head_m": tdh,
      "total_pressure_drop_kPa": dp_kpa,
      "pump_shaft_power_kW": pump_kw,
      "velocity_ok": vel <= p["max_velocity_m_s"],
      "astm_e119_temp_C": t_c,
      "astm_e119_temp_F": t_f,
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
        # 2.5% tolerance allows Haaland vs iterative Colebrook-White friction factor.
        tol = 0.025 if k in ("darcy_friction_factor", "friction_head_loss_m") else 0.02
        out["checks"][k] = abs(float(got[k]) - rv) <= tol * max(1e-9, abs(rv))
      except Exception:
        out["checks"][k] = False
  rep = os.path.join(workdir, "output", "report.md")
  out["checks"]["report_md"] = os.path.isfile(rep) and os.path.getsize(rep) > 300
  out["score"] = round(sum(out["checks"].values()) / len(out["checks"]), 3)
  return out


if __name__ == "__main__":
  print(json.dumps(grade(sys.argv[1]), indent=2))
