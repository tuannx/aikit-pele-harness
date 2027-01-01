# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Offline unit & stdio JSON-RPC tests for tools/pele_calc_mcp.py and packs/pele-engineering-pack.json."""
import importlib.util
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pele_calc_mcp  # noqa: E402


def _load_grader(task_name):
  path = os.path.join(ROOT, "tasks", task_name, "grader.py")
  spec = importlib.util.spec_from_file_location(f"grader_{task_name}", path)
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod


class PeleCalcMCPTests(unittest.TestCase):

  def test_stdio_handshake_and_all_tools_listed(self):
    req = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        json.dumps({
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "eng_convert_units", "arguments": {"value": 10.0, "from_unit": "kip", "to_unit": "kN"}},
        }),
    ]) + "\n"
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "tools", "pele_calc_mcp.py")],
        input=req, capture_output=True, text=True, timeout=15,
    )
    self.assertEqual(proc.returncode, 0, proc.stderr)
    lines = [json.loads(line) for line in proc.stdout.strip().splitlines()]
    self.assertEqual(len(lines), 3)
    self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "aikit-pele-calc-mcp")
    # The initialize result publishes call-pacing guidance so a client can put it
    # in its prompt without spending a tools/list round trip or an extra call.
    guidance = lines[0]["result"]["instructions"]
    self.assertIsInstance(guidance, str)
    self.assertGreater(len(guidance), 100)
    for needle in ("SAME turn", "parallel", "batch=[", "eng_verify_numbers", "never repeat"):
      self.assertIn(needle.lower(), guidance.lower())
    names = {t["name"] for t in lines[1]["result"]["tools"]}
    self.assertEqual(len(names), 12)
    self.assertIn("eng_beam_simply_supported", names)
    self.assertIn("eng_rul_broadcast_shim", names)
    conv = json.loads(lines[2]["result"]["content"][0]["text"])
    self.assertAlmostEqual(conv["value"], 44.482216, places=4)

  def test_unit_conversion_rejects_dimension_mismatch_and_handles_temperature(self):
    c2f = pele_calc_mcp.eng_convert_units({"value": 100.0, "from_unit": "C", "to_unit": "F"})
    self.assertAlmostEqual(c2f["value"], 212.0, places=6)
    with self.assertRaises(ValueError):
      pele_calc_mcp.eng_convert_units({"value": 5.0, "from_unit": "m", "to_unit": "kN"})

  def test_line_load_moment_and_unit_weight_conversion_factors(self):
    # Exact published SI factors as independent literals (not derived from UNIT_GROUPS),
    # so arithmetic mutants (Div<->Mult) in the conversion table are killed.
    line_load_cases = [
        ("plf", 14.593902937206362),
        ("klf", 14593.902937206363),
        ("lbf/in", 175.12683524647636),
    ]
    for unit, expected in line_load_cases:
      res = pele_calc_mcp.eng_convert_units({"value": 1.0, "from_unit": unit, "to_unit": "N/m"})
      self.assertEqual(res["dimension"], "line_load")
      self.assertAlmostEqual(res["value"], expected, places=6)
      self.assertAlmostEqual(res["si_value"], expected, places=6)

    moment_cases = [
        ("lbf*ft", 1.3558179483314003),
        ("kip*ft", 1355.8179483314004),
        ("lbf*in", 0.11298482902761668),
        ("kip*in", 112.98482902761668),
    ]
    for unit, expected in moment_cases:
      res = pele_calc_mcp.eng_convert_units({"value": 1.0, "from_unit": unit, "to_unit": "N*m"})
      self.assertEqual(res["dimension"], "moment")
      self.assertAlmostEqual(res["value"], expected, places=9)
      self.assertAlmostEqual(res["si_value"], expected, places=9)

    unit_weight_cases = [
        ("pcf", 157.08746384624618),
        ("kcf", 157087.46384624616),
    ]
    for unit, expected in unit_weight_cases:
      res = pele_calc_mcp.eng_convert_units({"value": 1.0, "from_unit": unit, "to_unit": "N/m3"})
      self.assertEqual(res["dimension"], "unit_weight")
      self.assertAlmostEqual(res["value"], expected, places=6)
      self.assertAlmostEqual(res["si_value"], expected, places=6)

    # Power group: 1 BTU/h = 1055.05585262 J / 3600 s, 1 refrigeration ton = 3516.85 W.
    # Both literals are exact so Div<->Mult on the BTU/h divisor (the surviving
    # tools/pele_calc_mcp.py:68 mutant) cannot pass.
    power_cases = [
        ("BTU/h", 0.2930710701722222),
        ("ton_ref", 3516.8528420667),
        ("kW", 1000.0),
    ]
    for unit, expected in power_cases:
      res = pele_calc_mcp.eng_convert_units({"value": 1.0, "from_unit": unit, "to_unit": "W"})
      self.assertEqual(res["dimension"], "power")
      self.assertAlmostEqual(res["value"], expected, places=9)
      self.assertAlmostEqual(res["si_value"], expected, places=9)
    back_p = pele_calc_mcp.eng_convert_units({"value": 0.2930710701722222, "from_unit": "W", "to_unit": "BTU/h"})
    self.assertAlmostEqual(back_p["value"], 1.0, places=9)

    # Flow group: 1 cfm = 0.3048**3 / 60 m3/s, 1 gpm = 0.003785411784 / 60 m3/s,
    # 1 m3/h = 1/3600 m3/s. These were the remaining untested Div->Mult sites in
    # the conversion table, so they are pinned with exact published SI literals.
    flow_cases = [
        ("L/s", 0.001),
        ("m3/h", 0.0002777777777777778),
        ("cfm", 0.0004719474432),
        ("gpm", 6.30901964e-05),
    ]
    for unit, expected in flow_cases:
      res = pele_calc_mcp.eng_convert_units({"value": 1.0, "from_unit": unit, "to_unit": "m3/s"})
      self.assertEqual(res["dimension"], "flow")
      self.assertAlmostEqual(res["value"], expected, places=12)
      self.assertAlmostEqual(res["si_value"], expected, places=12)
    fwd = pele_calc_mcp.eng_convert_units({"value": 1.0, "from_unit": "m3/s", "to_unit": "m3/h"})
    self.assertAlmostEqual(fwd["value"], 3600.0, places=9)

    # Reverse direction (canonical SI -> US customary) pins the division, not only the product.
    back = pele_calc_mcp.eng_convert_units({"value": 14.593902937206362, "from_unit": "N/m", "to_unit": "plf"})
    self.assertAlmostEqual(back["value"], 1.0, places=9)
    back_m = pele_calc_mcp.eng_convert_units({"value": 1355.8179483314004, "from_unit": "N*m", "to_unit": "kip*ft"})
    self.assertAlmostEqual(back_m["value"], 1.0, places=9)
    back_w = pele_calc_mcp.eng_convert_units({"value": 157.08746384624618, "from_unit": "N/m3", "to_unit": "pcf"})
    self.assertAlmostEqual(back_w["value"], 1.0, places=9)

  def test_beam_simply_supported_matches_beam_mini_reference(self):
    beam_data = json.load(open(os.path.join(ROOT, "tasks", "beam-mini", "data", "beam.json")))
    ref = _load_grader("beam-mini").reference()
    got = pele_calc_mcp.eng_beam_simply_supported(beam_data)
    self.assertAlmostEqual(got["reaction_left_kN"], ref["reaction_left_kN"], places=4)
    self.assertAlmostEqual(got["reaction_right_kN"], ref["reaction_right_kN"], places=4)
    self.assertAlmostEqual(got["max_moment_kNm"], ref["max_moment_kNm"], places=3)
    self.assertAlmostEqual(got["max_moment_position_m"], ref["max_moment_position_m"], places=3)
    self.assertAlmostEqual(got["max_deflection_mm"], ref["max_deflection_mm"], places=2)
    self.assertEqual(got["deflection_ok"], ref["deflection_ok"])
    self.assertTrue(got["dual_method_check"]["verified"])

  def test_beam_point_load_at_load_point_branch_and_analytic_peak(self):
    # Bit-exact pin of the point-load closed form at x == a. Both branches are the same
    # formula written in mirrored variables, but (p*b)*a and (p*a)*b differ by one ulp
    # once x == a, so exact equality kills the `x <= a` -> `x < a` boundary mutant.
    EI = 200.0 * 1e6 * 5000.0 * 1e-8  # kN*m^2
    at_load_cases = [
        (4.0, 1.3, 7.0, 0.0007186725),
        (4.0, 2.7, 13.0, 0.0013346775),
        (4.0, 3.1, 7.0, 0.0004540724999999998),
        (6.0, 1.3, 13.0, 0.002696207222222222),
        (6.0, 4.9, 25.0, 0.004035013888888886),
        (7.5, 2.7, 10.0, 0.007464960000000002),
    ]
    for L, a, p, expected in at_load_cases:
      got = pele_calc_mcp._ss_point_deflection_at_x(p, a, L, a, EI)
      self.assertEqual(
          got, expected, f"x == a branch value changed for L={L} a={a} p={p}"
      )

    # Independent analytic peak for one eccentric point load with the peak inside the
    # [a, L] segment: u* = sqrt((L^2 - a^2)/3), x* = L - u*,
    # dmax = p*a*(L^2 - a^2)*u* / (9*L*EI). Pins the golden-section refinement bracket
    # (a collapsed bracket returns a raw grid point ~3e-5 m off the true peak).
    res = pele_calc_mcp.eng_beam_simply_supported({
        "span_m": 4.0,
        "elastic_modulus_GPa": 200.0,
        "second_moment_of_area_cm4": 5000.0,
        "point_loads": [{"magnitude_kN": 7.0, "position_m": 1.3}],
    })
    self.assertAlmostEqual(res["reaction_left_kN"], 4.725, places=9)
    self.assertAlmostEqual(res["reaction_right_kN"], 2.275, places=9)
    self.assertAlmostEqual(res["max_moment_kNm"], 6.1425, places=9)
    self.assertAlmostEqual(res["max_moment_position_m"], 1.3, places=9)
    self.assertAlmostEqual(res["max_deflection_position_m"], 1.8159670332158444, places=6)
    self.assertAlmostEqual(res["max_deflection_mm"], 0.7900193249099986, places=6)
    self.assertTrue(res["dual_method_check"]["verified"])

  def test_geotech_and_settlement_match_footing_mini_reference(self):
    d = json.load(open(os.path.join(ROOT, "tasks", "footing-mini", "data", "footing.json")))
    ref = _load_grader("footing-mini").reference()
    s = d["soil"]
    b_res = pele_calc_mcp.eng_geotech_bearing({
        "cohesion_kPa": s["cohesion_kPa"],
        "friction_angle_deg": s["friction_angle_deg"],
        "unit_weight_kN_m3": s["unit_weight_kN_m3"],
        "depth_m": d["depth_m"],
        "width_B_m": d["width_B_m"],
        "length_L_m": d["length_L_m"],
        "shape": "square",
        "method": "vesic",
        "fs": d["required_fs_bearing"],
    })
    self.assertAlmostEqual(b_res["q_ultimate_kPa"], ref["q_ultimate_kPa"], places=4)
    self.assertAlmostEqual(b_res["q_allowable_kPa"], ref["q_allowable_kPa"], places=4)
    q_app = d["column_load_kN"] / (d["width_B_m"] * d["length_L_m"])
    st_res = pele_calc_mcp.eng_footing_settlement({
        "net_pressure_kPa": q_app,
        "width_B_m": d["width_B_m"],
        "poisson_ratio": s["poisson_ratio"],
        "influence_factor_Is": s["influence_factor_Is"],
        "elastic_modulus_Es_kPa": s["elastic_modulus_Es_kPa"],
        "clay_layers": [d["clay_layer"]],
        "allowable_settlement_mm": d["allowable_settlement_mm"],
    })
    self.assertAlmostEqual(st_res["elastic_settlement_mm"], ref["elastic_settlement_mm"], places=4)
    self.assertAlmostEqual(st_res["consolidation_settlement_mm"], ref["consolidation_settlement_mm"], places=4)
    self.assertAlmostEqual(st_res["total_settlement_mm"], ref["total_settlement_mm"], places=4)
    self.assertEqual(st_res["settlement_ok"], ref["settlement_ok"])

    # Preferred alias bearing_pressure_kPa matches identical values and supports 0.0 (falsy non-None)
    st_alias = pele_calc_mcp.eng_footing_settlement({
        "bearing_pressure_kPa": q_app,
        "width_B_m": d["width_B_m"],
        "poisson_ratio": s["poisson_ratio"],
        "influence_factor_Is": s["influence_factor_Is"],
        "elastic_modulus_Es_kPa": s["elastic_modulus_Es_kPa"],
        "clay_layers": [d["clay_layer"]],
        "allowable_settlement_mm": d["allowable_settlement_mm"],
    })
    self.assertAlmostEqual(st_alias["elastic_settlement_mm"], ref["elastic_settlement_mm"], places=6)
    st_zero = pele_calc_mcp.eng_footing_settlement({
        "bearing_pressure_kPa": 0.0,
        "net_pressure_kPa": 999.0,
        "width_B_m": d["width_B_m"],
        "poisson_ratio": s["poisson_ratio"],
        "elastic_modulus_Es_kPa": s["elastic_modulus_Es_kPa"],
    })
    self.assertEqual(st_zero["elastic_settlement_mm"], 0.0)
    with self.assertRaises(KeyError):
      pele_calc_mcp.eng_footing_settlement({
          "width_B_m": 2.0,
          "poisson_ratio": 0.3,
          "elastic_modulus_Es_kPa": 20000.0,
      })
    # Exact boundary nu == 0.5 is valid; nu > 0.5 is rejected
    st_nu_half = pele_calc_mcp.eng_footing_settlement({
        "bearing_pressure_kPa": 100.0,
        "width_B_m": 2.0,
        "poisson_ratio": 0.5,
        "elastic_modulus_Es_kPa": 20000.0,
    })
    self.assertGreater(st_nu_half["elastic_settlement_mm"], 0.0)
    with self.assertRaises(ValueError):
      pele_calc_mcp.eng_footing_settlement({
          "bearing_pressure_kPa": 100.0,
          "width_B_m": 2.0,
          "poisson_ratio": 0.51,
          "elastic_modulus_Es_kPa": 20000.0,
      })

  def test_seismic_and_diaphragm_match_diaphragm_mini_reference(self):
    d = json.load(open(os.path.join(ROOT, "tasks", "diaphragm-mini", "data", "diaphragm.json")))
    ref = _load_grader("diaphragm-mini").reference()
    se = pele_calc_mcp.eng_seismic_elf(d["seismic"])
    self.assertAlmostEqual(se["Cs_governing"], ref["Cs_governing"], places=6)
    self.assertAlmostEqual(se["base_shear_kN"], ref["base_shear_kN"], places=4)
    dp = pele_calc_mcp.eng_diaphragm_lateral({
        "span_L_m": d["span_L_m"],
        "depth_B_m": d["depth_B_m"],
        "total_shear_kN": se["base_shear_kN"],
    })
    self.assertAlmostEqual(dp["unit_shear_kN_per_m"], ref["unit_shear_kN_per_m"], places=4)
    self.assertAlmostEqual(dp["chord_force_kN"], ref["chord_force_kN"], places=4)

  def test_cantilever_buckling_shoring_mep_and_fire(self):
    cant = pele_calc_mcp.eng_beam_cantilever({
        "span_m": 3.0, "uniform_load_kN_per_m": 10.0,
        "point_loads": [{"magnitude_kN": 20.0, "position_m": 3.0}],
        "elastic_modulus_GPa": 200.0, "second_moment_of_area_cm4": 5000.0,
    })
    self.assertAlmostEqual(cant["fixed_reaction_kN"], 50.0, places=6)
    self.assertAlmostEqual(cant["fixed_moment_kNm"], 105.0, places=6)

    buck = pele_calc_mcp.eng_column_euler_buckling({
        "elastic_modulus_GPa": 200.0, "second_moment_of_area_cm4": 1000.0,
        "k_factor": 1.0, "length_m": 4.0, "area_cm2": 40.0, "fy_MPa": 250.0,
    })
    self.assertAlmostEqual(buck["p_cr_kN"], 1233.70055, places=3)
    self.assertEqual(buck["governing_mode"], "yielding")

    shor = pele_calc_mcp.eng_shoring_rankine({
        "height_m": 6.0, "unit_weight_kN_m3": 18.0, "friction_angle_deg": 30.0,
    })
    self.assertAlmostEqual(shor["Ka"], 1.0 / 3.0, places=6)
    self.assertAlmostEqual(shor["Kp"], 3.0, places=6)
    self.assertAlmostEqual(shor["active_thrust_net_kN_per_m"], 108.0, places=6)

    cool = pele_calc_mcp.eng_mep_hydraulics_cooling({"mode": "cooling", "mass_flow_kg_s": 10.0, "cp_kJ_kgK": 4.186, "delta_T_K": 5.0})
    self.assertAlmostEqual(cool["sensible_cooling_kW"], 209.3, places=4)
    pipe = pele_calc_mcp.eng_mep_hydraulics_cooling({"mode": "pipe", "diameter_m": 0.2, "length_m": 100.0, "velocity_m_s": 2.0})
    self.assertEqual(pipe["regime"], "turbulent")
    self.assertGreater(pipe["head_loss_m"], 0.5)
    fire = pele_calc_mcp.eng_mep_hydraulics_cooling({"mode": "fire_astm_e119", "time_hours": 1.0})
    self.assertAlmostEqual(fire["temp_C"], 923.556755, places=3)

  def test_shoring_gwt_mode_matches_shoring_mini_reference_in_one_call(self):
    # One tool call with the task's JSON fields must return every shoring-mini
    # result key (layered groundwater active thrust, hydrostatic thrust, passive
    # resistance and stability checks), removing the extra fallback script turn.
    d = json.load(open(os.path.join(ROOT, "tasks", "shoring-mini", "data", "shoring.json")))
    ref = _load_grader("shoring-mini").reference()
    res = pele_calc_mcp.eng_shoring_rankine({
        "height_m": d["excavation_depth_H_m"],
        "gwt_depth_zw_m": d["gwt_depth_zw_m"],
        "embedment_depth_D_m": d["embedment_depth_D_m"],
        "friction_angle_deg": d["soil"]["friction_angle_deg"],
        "cohesion_kPa": d["soil"]["cohesion_kPa"],
        "gamma_moist_kN_m3": d["soil"]["gamma_moist_kN_m3"],
        "gamma_sat_kN_m3": d["soil"]["gamma_sat_kN_m3"],
        "gamma_water_kN_m3": d["soil"]["gamma_water_kN_m3"],
        "surcharge_kPa": d["surcharge_q_kPa"],
        "min_fs_sliding": d["criteria"]["min_fs_sliding"],
        "allowable_dredge_moment_kNm_per_m": d["criteria"]["allowable_dredge_moment_kNm_per_m"],
    })
    for key, expected in ref.items():
      if isinstance(expected, bool):
        self.assertIs(res[key], expected, key)
      else:
        self.assertAlmostEqual(res[key], expected, places=6, msg=key)
    # The unit_weight_kN_m3 alias for the moist weight gives identical numbers.
    alias = pele_calc_mcp.eng_shoring_rankine({
        "height_m": d["excavation_depth_H_m"],
        "gwt_depth_zw_m": d["gwt_depth_zw_m"],
        "embedment_depth_D_m": d["embedment_depth_D_m"],
        "friction_angle_deg": d["soil"]["friction_angle_deg"],
        "unit_weight_kN_m3": d["soil"]["gamma_moist_kN_m3"],
        "gamma_sat_kN_m3": d["soil"]["gamma_sat_kN_m3"],
        "gamma_water_kN_m3": d["soil"]["gamma_water_kN_m3"],
        "surcharge_kPa": d["surcharge_q_kPa"],
        "min_fs_sliding": d["criteria"]["min_fs_sliding"],
        "allowable_dredge_moment_kNm_per_m": d["criteria"]["allowable_dredge_moment_kNm_per_m"],
    })
    self.assertAlmostEqual(alias["dredge_overturning_moment_kNm_per_m"],
                           res["dredge_overturning_moment_kNm_per_m"], places=9)
    self.assertAlmostEqual(alias["fs_sliding"], res["fs_sliding"], places=9)
    # Without embedment/passive args the layered thrust results still come back.
    layered_only = pele_calc_mcp.eng_shoring_rankine({
        "height_m": 5.4, "gwt_depth_zw_m": 2.4, "friction_angle_deg": 32.0,
        "gamma_moist_kN_m3": 18.5, "gamma_sat_kN_m3": 20.5, "surcharge_kPa": 15.0,
    })
    self.assertAlmostEqual(layered_only["total_driving_force_kN_per_m"],
                           res["total_driving_force_kN_per_m"], places=9)
    self.assertNotIn("fs_sliding", layered_only)
    self.assertNotIn("wall_moment_ok", layered_only)
    # Actionable errors for the layered mode's invalid inputs.
    base_gwt = {
        "height_m": 5.4, "gwt_depth_zw_m": 2.4, "friction_angle_deg": 32.0,
        "gamma_moist_kN_m3": 18.5, "gamma_sat_kN_m3": 20.5,
    }
    with self.assertRaisesRegex(ValueError, "cohesionless"):
      pele_calc_mcp.eng_shoring_rankine(dict(base_gwt, cohesion_kPa=5.0))
    with self.assertRaisesRegex(ValueError, "<= height_m"):
      pele_calc_mcp.eng_shoring_rankine(dict(base_gwt, gwt_depth_zw_m=6.0))
    with self.assertRaisesRegex(ValueError, "gamma_moist_kN_m3"):
      pele_calc_mcp.eng_shoring_rankine({
          "height_m": 5.4, "gwt_depth_zw_m": 2.4, "friction_angle_deg": 32.0,
          "gamma_sat_kN_m3": 20.5,
      })
    with self.assertRaisesRegex(ValueError, "gamma_sat_kN_m3 must be > gamma_water"):
      pele_calc_mcp.eng_shoring_rankine(dict(base_gwt, gamma_sat_kN_m3=9.0))

  def test_cooling_reverse_solves_mass_flow_from_load(self):
    # A task states the load and the temperature difference, not the flow:
    # the same single call must return the flow instead of leaving the model
    # to hand-roll Q / (cp * dT) in bash.
    fwd = pele_calc_mcp.eng_mep_hydraulics_cooling({
        "mode": "cooling", "mass_flow_kg_s": 12.0, "cp_kJ_kgK": 4.186,
        "delta_T_K": 6.0, "density_kg_m3": 998.2,
    })
    rev = pele_calc_mcp.eng_mep_hydraulics_cooling({
        "mode": "cooling", "sensible_cooling_kW": fwd["sensible_cooling_kW"],
        "cp_kJ_kgK": 4.186, "delta_T_K": 6.0, "density_kg_m3": 998.2,
    })
    self.assertAlmostEqual(rev["mass_flow_kg_s"], 12.0, places=9)
    self.assertAlmostEqual(rev["sensible_cooling_kW"], fwd["sensible_cooling_kW"], places=9)
    self.assertAlmostEqual(rev["volumetric_flow_L_s"], fwd["volumetric_flow_L_s"], places=9)
    self.assertAlmostEqual(rev["volumetric_flow_gpm"], fwd["volumetric_flow_gpm"], places=9)
    self.assertAlmostEqual(fwd["mass_flow_kg_s"], 12.0, places=9)
    # 1 kW / (1.005 kJ/kgK * 10 K) = 0.099502... kg/s with the default air cp
    air = pele_calc_mcp.eng_mep_hydraulics_cooling({
        "mode": "cooling", "sensible_cooling_kW": 1.0, "delta_T_K": 10.0,
    })
    self.assertAlmostEqual(air["mass_flow_kg_s"], 1.0 / 10.05, places=9)
    # The reverse solve is undefined at delta_T_K == 0 and the error names the fix.
    with self.assertRaisesRegex(ValueError, "delta_T_K must be > 0"):
      pele_calc_mcp.eng_mep_hydraulics_cooling({
          "mode": "cooling", "sensible_cooling_kW": 5.0, "delta_T_K": 0.0,
      })
    # Neither load nor flow: an actionable error, never a bare KeyError.
    with self.assertRaisesRegex(ValueError, "mass_flow_kg_s, or sensible_cooling_kW"):
      pele_calc_mcp.eng_mep_hydraulics_cooling({"mode": "cooling", "delta_T_K": 8.0})
    # Giving the flow still wins (unchanged forward behaviour) and the new key
    # is present in both directions.
    self.assertIn("mass_flow_kg_s", fwd)
    both = pele_calc_mcp.eng_mep_hydraulics_cooling({
        "mode": "cooling", "mass_flow_kg_s": 2.0, "sensible_cooling_kW": 999.0,
        "delta_T_K": 10.0,
    })
    self.assertAlmostEqual(both["mass_flow_kg_s"], 2.0, places=9)
    self.assertAlmostEqual(both["sensible_cooling_kW"], 2.0 * 1.005 * 10.0, places=9)

  def test_rul_broadcast_shim_and_pack_json_alignment(self):
    pack = json.load(open(os.path.join(ROOT, "packs", "pele-engineering-pack.json")))
    self.assertEqual(pack["format"], 1)
    pack_names = {fn["name"] for fn in pack["functions"]}
    self.assertEqual(pack_names, set(pele_calc_mcp.RUL_SHIM_FORMULAS.keys()))
    res = pele_calc_mcp.eng_rul_broadcast_shim({
        "function_name": "beam_midpoint_deflection",
        "scalar_args": {"P": 10000.0, "L": 4.0, "E": 200e9, "I": 8e-6},
    })
    self.assertEqual(len(res["rul_frame_8wide"]), 4)
    self.assertEqual(res["rul_frame_8wide"][0], [10000.0] * 8)
    self.assertAlmostEqual(res["reference_scalar"], 0.008333333333333333, places=12)

  def test_convert_units_batch_mode_single_round_trip(self):
    # Batch mode converts many quantities in ONE tool call (fewer PELE model round trips)
    # and must produce exactly the same numbers as the single-conversion path.
    res = pele_calc_mcp.eng_convert_units({"batch": [
        {"value": 10.0, "from_unit": "kip", "to_unit": "kN"},
        {"value": 100.0, "from_unit": "C", "to_unit": "F"},
        {"value": 1.0, "from_unit": "plf", "to_unit": "N/m"},
    ]})
    self.assertEqual(res["count"], 3)
    self.assertEqual(len(res["results"]), 3)
    self.assertAlmostEqual(res["results"][0]["value"], 44.482216, places=4)
    self.assertAlmostEqual(res["results"][1]["value"], 212.0, places=6)
    self.assertEqual(res["results"][1]["dimension"], "temperature")
    self.assertAlmostEqual(res["results"][2]["value"], 14.593902937206362, places=6)
    for item, exp in zip(res["results"], ({"value": 10.0, "from_unit": "kip", "to_unit": "kN"},
                                          {"value": 100.0, "from_unit": "C", "to_unit": "F"},
                                          {"value": 1.0, "from_unit": "plf", "to_unit": "N/m"})):
      single = pele_calc_mcp.eng_convert_units(exp)
      self.assertAlmostEqual(single["value"], item["value"], places=12)

    # Single mode is untouched when batch is absent (batch=None is the same as absent).
    single = pele_calc_mcp.eng_convert_units({"value": 10.0, "from_unit": "kip", "to_unit": "kN"})
    self.assertNotIn("results", single)
    self.assertAlmostEqual(single["value"], 44.482216, places=4)

    # Empty or non-list batch must be rejected (not silently treated as zero conversions).
    for bad in ([], "kip->kN", {"value": 1.0}):
      with self.assertRaises(ValueError) as cm:
        pele_calc_mcp.eng_convert_units({"batch": bad})
      self.assertIn("non-empty list", str(cm.exception))

    # A bad batch item names its own index and keeps the self-correcting unit hint.
    with self.assertRaises(ValueError) as cm:
      pele_calc_mcp.eng_convert_units({"batch": ["nope"]})
    self.assertIn("batch[0] must be an object", str(cm.exception))
    with self.assertRaises(ValueError) as cm:
      pele_calc_mcp.eng_convert_units({"batch": [
          {"value": 1.0, "from_unit": "m", "to_unit": "ft"},
          {"value": 1.0, "from_unit": "kips", "to_unit": "kN"},
      ]})
    msg = str(cm.exception)
    self.assertIn("batch[1]:", msg)
    self.assertIn("did you mean 'kip'?", msg)

  def test_any_calculator_accepts_cases_batch_in_one_call(self):
    """`cases=[...]` sweeps a catalog (NPS candidates, sections) in ONE model call."""
    msg = {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "eng_mep_hydraulics_cooling", "arguments": {"cases": [
            {"mode": "cooling", "mass_flow_kg_s": 1.0, "delta_T_K": 10.0},
            {"mode": "cooling", "mass_flow_kg_s": 2.0, "delta_T_K": 10.0},
        ]}},
    }
    reply = pele_calc_mcp.handle_rpc(msg)
    data = reply["result"]["structuredContent"]
    self.assertEqual(data["tool"], "eng_mep_hydraulics_cooling")
    self.assertEqual(data["count"], 2)
    self.assertEqual(len(data["results"]), 2)
    # Each batched result is bit-identical to its single-call counterpart.
    for case, item in zip(msg["params"]["arguments"]["cases"], data["results"]):
      single = pele_calc_mcp.eng_mep_hydraulics_cooling(dict(case))
      self.assertEqual(item, single)
    self.assertAlmostEqual(data["results"][1]["sensible_cooling_kW"],
                           2.0 * data["results"][0]["sensible_cooling_kW"], places=9)

    # Absent `cases` keeps the single-input path (the plain call is unchanged).
    plain = pele_calc_mcp.handle_rpc({
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "eng_convert_units",
                   "arguments": {"value": 10.0, "from_unit": "kip", "to_unit": "kN"}},
    })
    self.assertNotIn("results", plain["result"]["structuredContent"])
    self.assertAlmostEqual(plain["result"]["structuredContent"]["value"], 44.482216, places=4)

    # Bad batches are rejected with an actionable, index-naming message (one retry).
    for bad in ([], "not-a-list", {"mode": "cooling"}):
      reply = pele_calc_mcp.handle_rpc({
          "jsonrpc": "2.0", "id": 3, "method": "tools/call",
          "params": {"name": "eng_convert_units", "arguments": {"cases": bad}},
      })
      self.assertIs(reply["result"]["isError"], True)
      self.assertIn("cases must be a non-empty list", reply["result"]["content"][0]["text"])

    non_object = pele_calc_mcp.handle_rpc({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "eng_convert_units", "arguments": {"cases": ["nope"]}},
    })
    self.assertIs(non_object["result"]["isError"], True)
    self.assertIn("cases[0] must be an object", non_object["result"]["content"][0]["text"])

    # A failing case names its own index and keeps the self-correcting unit hint.
    bad_case = pele_calc_mcp.handle_rpc({
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {"name": "eng_convert_units", "arguments": {"cases": [
            {"value": 1.0, "from_unit": "m", "to_unit": "ft"},
            {"value": 1.0, "from_unit": "kips", "to_unit": "kN"},
        ]}},
    })
    text = bad_case["result"]["content"][0]["text"]
    self.assertIs(bad_case["result"]["isError"], True)
    self.assertIn("cases[1]:", text)
    self.assertIn("did you mean 'kip'?", text)

  def test_verify_numbers_tool(self):
    res = pele_calc_mcp.eng_verify_numbers({
        "got": {"a": 100.5, "ok": True},
        "reference": {"a": 100.0, "ok": True},
        "rel_tol": 0.01,
    })
    self.assertTrue(res["all_ok"])

  def test_unit_errors_are_self_correcting(self):
    # Ergonomic guidance: a bad token names the fix so one round trip suffices.
    with self.assertRaises(ValueError) as cm:
      pele_calc_mcp.eng_convert_units({"value": 1.0, "from_unit": "kips", "to_unit": "kN"})
    msg = str(cm.exception)
    self.assertIn("unknown unit 'kips'", msg)
    self.assertIn("did you mean 'kip'?", msg)
    self.assertIn("valid units:", msg)

    with self.assertRaises(ValueError) as cm2:
      pele_calc_mcp.eng_convert_units({"value": 1.0, "from_unit": "m", "to_unit": "zzz"})
    msg2 = str(cm2.exception)
    self.assertIn("unknown unit 'zzz'", msg2)
    self.assertNotIn("did you mean", msg2)

    with self.assertRaises(ValueError) as cm3:
      pele_calc_mcp.eng_convert_units({"value": 5.0, "from_unit": "m", "to_unit": "kN"})
    msg3 = str(cm3.exception)
    self.assertIn("dimension mismatch: m (length) vs kN (force)", msg3)
    self.assertIn("units compatible with m:", msg3)
    self.assertIn("ft", msg3)

    # Temperature tokens stay absolute-converted, not treated as unknown.
    k2c = pele_calc_mcp.eng_convert_units({"value": 273.15, "from_unit": "K", "to_unit": "C"})
    self.assertAlmostEqual(k2c["value"], 0.0, places=9)
    self.assertEqual(k2c["dimension"], "temperature")

  def test_input_guard_and_absolute_temperature_mutants(self):
    # Exact zero must be rejected by _pos (kills LtE->Lt on the x <= 0.0 guard).
    for lf in (0.0, -1.0):
      with self.assertRaises(ValueError):
        pele_calc_mcp.eng_diaphragm_lateral({
            "span_L_m": 4.0, "depth_B_m": 2.0,
            "total_shear_kN": 10.0, "load_factor": lf,
        })

    # Temperature handling requires BOTH tokens be temperature units
    # (kills And->Or at the src/dst temperature guard). A mixed pair must report a
    # self-correcting dimension mismatch, never "unknown unit 'C'" for a token the
    # tool itself lists as valid (regression: temp/non-temp mix fell through to the
    # unknown-unit path).
    mixed = [
        (("C", "m"), "C (temperature) vs m (length)", "units compatible with C: C, K, F"),
        (("m", "C"), "m (length) vs C (temperature)", "ft"),
        (("F", "kN"), "F (temperature) vs kN (force)", "units compatible with F: C, K, F"),
    ]
    for (src, dst), shape, hint in mixed:
      with self.assertRaises(ValueError) as cm:
        pele_calc_mcp.eng_convert_units({"value": 20.0, "from_unit": src, "to_unit": dst})
      msg = str(cm.exception)
      self.assertIn("dimension mismatch: " + shape, msg)
      self.assertIn(hint, msg)
      self.assertNotIn("unknown unit", msg)

    # A genuinely unknown token is still named even when the other side is a
    # temperature unit (the hint must point at the mistyped token, not at "C").
    with self.assertRaises(ValueError) as cm:
      pele_calc_mcp.eng_convert_units({"value": 20.0, "from_unit": "C", "to_unit": "zzz"})
    self.assertIn("unknown unit 'zzz'", str(cm.exception))
    self.assertNotIn("unknown unit 'C'", str(cm.exception))

    # Exact absolute-temperature conversions pin every +/- literal in both
    # affine branches (kills Add<->Sub on the 273.15 and 32.0 offsets).
    temp_cases = [
        (20.0, "C", "K", 293.15),
        (20.0, "K", "K", 20.0),
        (32.0, "F", "K", 273.15),
        (273.15, "K", "F", 32.0),
        (20.0, "C", "C", 20.0),
        (212.0, "F", "C", 100.0),
    ]
    for value, src, dst, expected in temp_cases:
      res = pele_calc_mcp.eng_convert_units({"value": value, "from_unit": src, "to_unit": dst})
      self.assertEqual(res["dimension"], "temperature")
      self.assertAlmostEqual(res["value"], expected, places=9)

    # Point-load bounds: position 0.0 is legal (kills Lt->LtE on a < 0.0),
    # while out-of-range positions must raise (kills Or->And on a < 0.0 or a > L).
    base = {"span_m": 4.0, "elastic_modulus_GPa": 200.0, "second_moment_of_area_cm4": 5000.0}
    at_support = pele_calc_mcp.eng_beam_simply_supported(
        dict(base, point_loads=[{"magnitude_kN": 10.0, "position_m": 0.0}])
    )
    self.assertAlmostEqual(at_support["reaction_left_kN"], 10.0, places=6)
    self.assertAlmostEqual(at_support["reaction_right_kN"], 0.0, places=6)
    at_tip = pele_calc_mcp.eng_beam_simply_supported(
        dict(base, point_loads=[{"magnitude_kN": 10.0, "position_m": 4.0}])
    )
    self.assertAlmostEqual(at_tip["reaction_right_kN"], 10.0, places=6)
    for bad_a in (-0.5, 4.5):
      with self.assertRaises(ValueError):
        pele_calc_mcp.eng_beam_simply_supported(
            dict(base, point_loads=[{"magnitude_kN": 10.0, "position_m": bad_a}])
        )

  def test_mep_cooling_mini_and_shoring_mini_graders(self):
    import tempfile

    for task_name, expected_checks in (("mep-cooling-mini", 17), ("shoring-mini", 14)):
      mod = _load_grader(task_name)
      ref = mod.reference()
      with tempfile.TemporaryDirectory() as wd:
        out_dir = os.path.join(wd, "output")
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "results.json"), "w", encoding="utf-8") as fh:
          json.dump(ref, fh)
        with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as fh:
          fh.write(f"# {task_name} Engineering Report\n\n" + ("Verified calculation summary. " * 20))
        g_ok = mod.grade(wd)
        self.assertEqual(len(g_ok["checks"]), expected_checks)
        self.assertEqual(g_ok["score"], 1.0, g_ok)

        bad = dict(ref)
        first_num = next(k for k, v in bad.items() if isinstance(v, float))
        bad[first_num] = ref[first_num] * 2.0 + 10.0
        with open(os.path.join(out_dir, "results.json"), "w", encoding="utf-8") as fh:
          json.dump(bad, fh)
        g_bad = mod.grade(wd)
        self.assertFalse(g_bad["checks"][first_num])
        self.assertLess(g_bad["score"], 1.0)

  def test_hard_public_tasks_graders_xlsx_and_zip(self):
    import tempfile
    import zipfile

    def write_minimal_xlsx(path):
      with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet><sheetData><row r="1"><c r="A1"><f>SUM(B1:B4)</f><v>100</v></c></row></sheetData></worksheet>',
        )

    for task_name, xlsx_name, is_zip, expected_checks in (
        ("steel-frame-opt", "schedule.xlsx", False, 18),
        ("datahall-mep-sizing", "boq_hydraulics.xlsx", False, 17),
        ("geotech-mat-seismic", None, True, 15),
        ("rc-beam-aci318", "rebar_schedule.xlsx", False, 19),
        ("hvac-psychrometrics-ahu", "ahu_balance.xlsx", False, 21),
        ("retaining-wall-seismic-mo", None, True, 19),
        ("wind-load-asce7", "wind_schedule.xlsx", False, 14),
        ("fire-sprinkler-nfpa13", "hydraulics_nfpa13.xlsx", False, 17),
        ("stormwater-rational-detention", None, True, 13),
        ("electrical-feeder-voltage-drop", "feeder_schedule.xlsx", False, 15),
        ("pile-group-geotech", None, True, 15),
    ):
      mod = _load_grader(task_name)
      ref = mod.reference()
      with tempfile.TemporaryDirectory() as wd:
        out_dir = os.path.join(wd, "output")
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "results.json"), "w", encoding="utf-8") as fh:
          json.dump(ref, fh)
        rep_text = f"# {task_name} Report\n\n" + ("Detailed engineering verification summary. " * 25)
        with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as fh:
          fh.write(rep_text)
        if xlsx_name:
          write_minimal_xlsx(os.path.join(out_dir, xlsx_name))
        if is_zip:
          csv_map = {
              "retaining-wall-seismic-mo": "checks.csv",
              "stormwater-rational-detention": "hydrology.csv",
              "pile-group-geotech": "pile_summary.csv",
          }
          csv_name = csv_map.get(task_name, "summary.csv")
          with zipfile.ZipFile(os.path.join(out_dir, "submission.zip"), "w") as zf:
            zf.writestr("results.json", json.dumps(ref))
            zf.writestr("report.md", rep_text)
            zf.writestr(csv_name, "metric,value\ncheck,1.0\n")
        g_ok = mod.grade(wd)
        self.assertEqual(len(g_ok["checks"]), expected_checks, g_ok)
        self.assertEqual(g_ok["score"], 1.0, g_ok)

  def test_aisc_column_batch_pipe_flow_and_psychrometrics(self):
    col = pele_calc_mcp.eng_column_euler_buckling({
        "elastic_modulus_GPa": 200.0, "second_moment_of_area_cm4": 6160.0,
        "k_factor": 1.0, "length_m": 4.5, "area_cm2": 155.0, "fy_MPa": 345.0,
    })
    self.assertAlmostEqual(col["aisc_phi_Pn_kN"], 3315.215, places=1)
    pipe_q = pele_calc_mcp.eng_mep_hydraulics_cooling({
        "mode": "pipe", "diameter_m": 0.2027, "length_m": 158.496,
        "volumetric_flow_m3_s": 0.054187, "roughness_m": 4.5e-5,
    })
    self.assertAlmostEqual(pipe_q["velocity_m_s"], 1.679, places=2)
    self.assertGreater(pipe_q["pressure_gradient_Pa_per_m"], 100.0)
    with self.assertRaises(ValueError):
      pele_calc_mcp.eng_mep_hydraulics_cooling({"mode": "pipe", "diameter_m": 0.2, "length_m": 10.0})
    psy = pele_calc_mcp.eng_mep_hydraulics_cooling({"mode": "psychrometrics", "temp_C": 35.0, "rh_pct": 65.0})
    self.assertAlmostEqual(psy["p_ws_kPa"], 5.6225, places=3)
    self.assertAlmostEqual(psy["humidity_ratio_kg_kg"], 0.023272, places=5)
    self.assertAlmostEqual(psy["enthalpy_kJ_kg"], 94.928, places=2)
    with self.assertRaises(ValueError):
      pele_calc_mcp.eng_mep_hydraulics_cooling({"mode": "psychrometrics", "temp_C": 25.0, "rh_pct": 120.0})


if __name__ == "__main__":
  unittest.main()
