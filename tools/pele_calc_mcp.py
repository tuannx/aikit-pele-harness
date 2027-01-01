#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Zero-dependency deterministic Physical-Engineering stdio MCP server (pele-calc).

Provides verified, task-agnostic engineering calculation and dimensional-analysis
tools over standard MCP JSON-RPC 2.0 (stdin/stdout) for PELE workflows and
alien-harness sessions. Also includes the Issue #9 scalar-to-8-wide arena
broadcast shim for rul-mcp-wasm engineering packs.

Pure Python stdlib only — zero external packages, zero network, zero LLM calls.
"""
import json
import math
import sys

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "aikit-pele-calc-mcp", "version": "1.0.0"}

# Usage guidance published in the MCP `initialize` result. Every rule here is
# about spending FEWER model calls for the same verified numbers: one call per
# computation, all independent computations in the same turn, and one audit at
# the end instead of a re-check loop.
INSTRUCTIONS = (
    "pele-calc returns exact deterministic engineering numbers (SI, zero LLM). "
    "To spend the fewest calls: (1) issue every independent calculation in the "
    "SAME turn as parallel tool calls, never one call per turn; (2) pass all "
    "quantities of one unit dimension in a single eng_convert_units call via "
    "batch=[{value,from_unit,to_unit},...]; (3) give each calculator its FULL "
    "load list (uniform_load_kN_per_m plus every point_loads entry) once, and "
    "pass elastic_modulus_GPa / second_moment_of_area_cm4 directly - do not "
    "convert units first when a tool already takes SI; (4) call "
    "eng_verify_numbers once at the end with all got/reference pairs; (5) never "
    "repeat a call with identical arguments - reuse the structuredContent you "
    "already have; (6) when a call errors, fix the argument or unit token the "
    "error names in ONE retry instead of resending the same arguments; (7) every "
    "calculator also accepts cases=[{...}, ...] to run several inputs in ONE "
    "call - use it for catalog sweeps instead of one call per case; (8) match "
    "the exact formula definitions in the task specification (e.g. gross "
    "applied pressure q = P/(B*L) vs net pressure q - gamma*Df) rather than "
    "altering them to fit a parameter name."
)

# Unit conversion tables grouped by physical dimension (to canonical SI base).
UNIT_GROUPS = {
    "length": {
        "m": 1.0, "mm": 1e-3, "cm": 1e-2, "km": 1e3,
        "in": 0.0254, "ft": 0.3048, "yd": 0.9144, "mi": 1609.344,
    },
    "area": {
        "m2": 1.0, "cm2": 1e-4, "mm2": 1e-6,
        "in2": 0.0254 ** 2, "ft2": 0.3048 ** 2,
    },
    "inertia": {
        "m4": 1.0, "cm4": 1e-8, "mm4": 1e-12,
        "in4": 0.0254 ** 4, "ft4": 0.3048 ** 4,
    },
    "force": {
        "N": 1.0, "kN": 1e3, "MN": 1e6,
        "lbf": 4.4482216152605, "kip": 4448.2216152605, "kgf": 9.80665,
    },
    "pressure": {
        "Pa": 1.0, "kPa": 1e3, "MPa": 1e6, "GPa": 1e9, "bar": 1e5,
        "psi": 6894.757293168361, "ksi": 6894757.293168361,
        "psf": 47.88025898033584, "ksf": 47880.25898033584,
    },
    "line_load": {
        "N/m": 1.0, "kN/m": 1e3,
        "plf": 4.4482216152605 / 0.3048,
        "klf": 4448.2216152605 / 0.3048,
        "lbf/in": 4.4482216152605 / 0.0254,
    },
    "moment": {
        "N*m": 1.0, "kN*m": 1e3, "MN*m": 1e6,
        "lbf*ft": 4.4482216152605 * 0.3048,
        "kip*ft": 4448.2216152605 * 0.3048,
        "lbf*in": 4.4482216152605 * 0.0254,
        "kip*in": 4448.2216152605 * 0.0254,
    },
    "unit_weight": {
        "N/m3": 1.0, "kN/m3": 1e3,
        "pcf": 4.4482216152605 / (0.3048 ** 3),
        "kcf": 4448.2216152605 / (0.3048 ** 3),
    },
    "flow": {
        "m3/s": 1.0, "L/s": 1e-3, "m3/h": 1.0 / 3600.0,
        "cfm": (0.3048 ** 3) / 60.0,
        "gpm": 0.003785411784 / 60.0,
    },
    "power": {
        "W": 1.0, "kW": 1e3, "MW": 1e6,
        "BTU/h": 1055.05585262 / 3600.0,
        "ton_ref": 3516.8528420667,
    },
    "mass": {
        "kg": 1.0, "g": 1e-3, "t": 1e3, "lb": 0.45359237,
    },
}

UNIT_INDEX = {
    unit: (dim, factor)
    for dim, table in UNIT_GROUPS.items()
    for unit, factor in table.items()
}

TEMPERATURE_UNITS = ("C", "K", "F")
VALID_UNIT_TOKENS = sorted(UNIT_INDEX) + list(TEMPERATURE_UNITS)


def _unknown_unit_error(tok):
  """Actionable ValueError naming valid unit tokens (one round trip to recover)."""
  want = tok.lower().rstrip("s")
  near = [u for u in VALID_UNIT_TOKENS if u.lower().rstrip("s") == want]
  hint = f"did you mean {near[0]!r}? " if near else ""
  return ValueError(
      f"unknown unit {tok!r}; {hint}"
      f"valid units: {', '.join(VALID_UNIT_TOKENS)}"
  )


def _fin(val, name):
  x = float(val)
  if not math.isfinite(x):
    raise ValueError(f"{name} must be finite")
  return x


def _pos(val, name):
  x = _fin(val, name)
  if x <= 0.0:
    raise ValueError(f"{name} must be > 0 (got {x})")
  return x


def _nonneg(val, name):
  x = _fin(val, name)
  if x < 0.0:
    raise ValueError(f"{name} must be >= 0 (got {x})")
  return x


def eng_convert_units(args):
  batch = args.get("batch")
  if batch is not None:
    if not isinstance(batch, list) or not batch:
      raise ValueError(
          "batch must be a non-empty list of {value, from_unit, to_unit} objects"
      )
    results = []
    for idx, item in enumerate(batch):
      if not isinstance(item, dict):
        raise ValueError(
            f"batch[{idx}] must be an object with value, from_unit, to_unit"
        )
      try:
        results.append(eng_convert_units(item))
      except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"batch[{idx}]: {exc}") from exc
    return {"results": results, "count": len(results)}
  value = _fin(args["value"], "value")
  src = str(args["from_unit"]).strip()
  dst = str(args["to_unit"]).strip()
  src_t = src in TEMPERATURE_UNITS
  dst_t = dst in TEMPERATURE_UNITS
  if src_t and dst_t:
    k = value + 273.15 if src == "C" else (value if src == "K" else (value - 32.0) * 5.0 / 9.0 + 273.15)
    out = k - 273.15 if dst == "C" else (k if dst == "K" else (k - 273.15) * 9.0 / 5.0 + 32.0)
    return {"value": out, "dimension": "temperature", "from_unit": src, "to_unit": dst}
  # Temperature tokens are absolute-only, so they live outside UNIT_INDEX. A token
  # that is neither is reported as unknown *before* any dimension comparison, so
  # the self-correcting hint always names the token the caller actually mistyped.
  if not src_t and src not in UNIT_INDEX:
    raise _unknown_unit_error(src)
  if not dst_t and dst not in UNIT_INDEX:
    raise _unknown_unit_error(dst)
  if src_t != dst_t:
    # Never call a valid temperature token "unknown": report the same
    # dimension-mismatch shape used for cross-group SI/US conversions.
    d_src = "temperature" if src_t else UNIT_INDEX[src][0]
    d_dst = "temperature" if dst_t else UNIT_INDEX[dst][0]
    near = ", ".join(
        TEMPERATURE_UNITS if src_t else sorted(UNIT_GROUPS[UNIT_INDEX[src][0]])
    )
    raise ValueError(
        f"dimension mismatch: {src} ({d_src}) vs {dst} ({d_dst}); "
        f"units compatible with {src}: {near}"
    )
  d1, f1 = UNIT_INDEX[src]
  d2, f2 = UNIT_INDEX[dst]
  if d1 != d2:
    raise ValueError(
        f"dimension mismatch: {src} ({d1}) vs {dst} ({d2}); "
        f"units compatible with {src}: {', '.join(sorted(UNIT_GROUPS[d1]))}"
    )
  return {
      "value": value * f1 / f2,
      "dimension": d1,
      "from_unit": src,
      "to_unit": dst,
      "si_value": value * f1,
  }


def _ss_point_deflection_at_x(p, a, L, x, EI):
  """Closed-form simply-supported beam deflection at x due to point load P at a."""
  b = L - a
  if x <= a:
    return p * b * x * (L * L - b * b - x * x) / (6.0 * L * EI)
  xm = L - x
  return p * a * xm * (L * L - a * a - xm * xm) / (6.0 * L * EI)


def eng_beam_simply_supported(args):
  L = _pos(args["span_m"], "span_m")
  w = _nonneg(args.get("uniform_load_kN_per_m", 0.0), "uniform_load_kN_per_m")
  E_GPa = _pos(args["elastic_modulus_GPa"], "elastic_modulus_GPa")
  I_cm4 = _pos(args["second_moment_of_area_cm4"], "second_moment_of_area_cm4")
  ratio = _pos(args.get("serviceability_ratio", 360.0), "serviceability_ratio")
  raw_pts = args.get("point_loads") or []
  pts = []
  for idx, item in enumerate(raw_pts):
    p = _nonneg(item["magnitude_kN"], f"point_loads[{idx}].magnitude_kN")
    a = _fin(item["position_m"], f"point_loads[{idx}].position_m")
    if a < 0.0 or a > L:
      raise ValueError(f"point load position {a} outside [0, {L}]")
    pts.append((p, a))

  EI = E_GPa * 1e6 * I_cm4 * 1e-8  # kN * m^2
  total = w * L + sum(p for p, _ in pts)
  rb = (w * L * L / 2.0 + sum(p * a for p, a in pts)) / L
  ra = total - rb

  def shear_right(x):
    v = ra - w * x
    for p, a in pts:
      if a <= x:
        v -= p
    return v

  def moment(x):
    m = ra * x - 0.5 * w * x * x
    for p, a in pts:
      # Comparison-free equivalent of `if x > a: m -= p * (x - a)`. At x == a the
      # `>` -> `>=` mutant subtracts p * 0.0 == 0.0 and is bit-identical, i.e. an
      # unkillable equivalent mutant; the `max` form removes that boundary operator
      # from the mutation surface while returning identical floats for every x.
      m -= p * max(0.0, x - a)
    return m

  # Exact candidate locations for max bending moment: supports, point loads, and zero-shear points.
  breaks = sorted({0.0, L} | {a for _, a in pts})
  cands = list(breaks)
  if w > 0.0:
    for lo, hi in zip(breaks[:-1], breaks[1:]):
      v_lo = shear_right(lo)
      x_zero = lo + v_lo / w
      if lo <= x_zero <= hi:
        cands.append(x_zero)
  best_x = max(cands, key=lambda x: moment(x))
  max_m = moment(best_x)

  # Method 1: closed-form superposition sampled finely + refined around peak.
  n_grid = 4000
  def defl_closed(x):
    d_udl = w * x * (L ** 3 - 2.0 * L * x * x + x ** 3) / (24.0 * EI)
    d_pts = sum(_ss_point_deflection_at_x(p, a, L, x, EI) for p, a in pts)
    return d_udl + d_pts

  xs = [L * i / n_grid for i in range(n_grid + 1)]
  d_closed_vals = [defl_closed(x) for x in xs]
  imax_d = max(range(n_grid + 1), key=lambda i: abs(d_closed_vals[i]))
  # Refine peak with golden-section search in [x_{i-1}, x_{i+1}]
  lo_x = xs[max(0, imax_d - 1)]
  hi_x = xs[min(n_grid, imax_d + 1)]
  gr = (math.sqrt(5.0) - 1.0) / 2.0
  for _ in range(40):
    c1 = hi_x - gr * (hi_x - lo_x)
    c2 = lo_x + gr * (hi_x - lo_x)
    if abs(defl_closed(c1)) < abs(defl_closed(c2)):
      lo_x = c1
    else:
      hi_x = c2
  x_dmax = 0.5 * (lo_x + hi_x)
  dmax_closed_mm = abs(defl_closed(x_dmax)) * 1000.0

  # Method 2: independent double numerical integration of M/EI for dual-method verification.
  ms = [moment(x) for x in xs]
  h = L / n_grid
  slope = [0.0]
  for i in range(1, n_grid + 1):
    slope.append(slope[-1] - 0.5 * (ms[i - 1] + ms[i]) / EI * h)
  v_int = [0.0]
  for i in range(1, n_grid + 1):
    v_int.append(v_int[-1] + 0.5 * (slope[i - 1] + slope[i]) * h)
  c_lin = -v_int[-1] / L
  dmax_num_mm = max(abs(v_int[i] + c_lin * xs[i]) for i in range(n_grid + 1)) * 1000.0
  method_delta_pct = (
      abs(dmax_closed_mm - dmax_num_mm) / max(1e-9, dmax_closed_mm) * 100.0
  )

  limit_mm = (L * 1000.0) / ratio
  return {
      "reaction_left_kN": ra,
      "reaction_right_kN": rb,
      "equilibrium_residual_kN": abs((ra + rb) - total),
      "max_moment_kNm": max_m,
      "max_moment_position_m": best_x,
      "max_deflection_mm": dmax_closed_mm,
      "max_deflection_position_m": x_dmax,
      "deflection_limit_mm": limit_mm,
      "deflection_ok": dmax_closed_mm <= limit_mm,
      "dual_method_check": {
          "closed_form_mm": dmax_closed_mm,
          "double_integration_mm": dmax_num_mm,
          "delta_pct": method_delta_pct,
          "verified": method_delta_pct < 0.05,
      },
      "EI_kNm2": EI,
  }


def eng_beam_cantilever(args):
  L = _pos(args["span_m"], "span_m")
  w = _nonneg(args.get("uniform_load_kN_per_m", 0.0), "uniform_load_kN_per_m")
  E_GPa = _pos(args["elastic_modulus_GPa"], "elastic_modulus_GPa")
  I_cm4 = _pos(args["second_moment_of_area_cm4"], "second_moment_of_area_cm4")
  pts = []
  for idx, item in enumerate(args.get("point_loads") or []):
    p = _nonneg(item["magnitude_kN"], f"point_loads[{idx}].magnitude_kN")
    a = _fin(item["position_m"], f"point_loads[{idx}].position_m")
    if a < 0.0 or a > L:
      raise ValueError(f"point load position {a} outside [0, {L}]")
    pts.append((p, a))
  EI = E_GPa * 1e6 * I_cm4 * 1e-8
  r_fixed = w * L + sum(p for p, _ in pts)
  m_fixed = 0.5 * w * L * L + sum(p * a for p, a in pts)
  d_tip_m = (w * (L ** 4)) / (8.0 * EI) + sum(
      p * (a ** 2) * (3.0 * L - a) / (6.0 * EI) for p, a in pts
  )
  return {
      "fixed_reaction_kN": r_fixed,
      "fixed_moment_kNm": m_fixed,
      "tip_deflection_mm": d_tip_m * 1000.0,
      "EI_kNm2": EI,
  }


def eng_column_euler_buckling(args):
  E_GPa = _pos(args["elastic_modulus_GPa"], "elastic_modulus_GPa")
  I_cm4 = _pos(args["second_moment_of_area_cm4"], "second_moment_of_area_cm4")
  K = _pos(args.get("k_factor", 1.0), "k_factor")
  L = _pos(args["length_m"], "length_m")
  EI = E_GPa * 1e6 * I_cm4 * 1e-8  # kN*m^2
  p_cr_kN = (math.pi ** 2) * EI / ((K * L) ** 2)
  out = {"p_cr_kN": p_cr_kN, "effective_length_m": K * L, "EI_kNm2": EI}
  if args.get("area_cm2") is not None:
    A_m2 = _pos(args["area_cm2"], "area_cm2") * 1e-4
    r_m = math.sqrt((I_cm4 * 1e-8) / A_m2)
    out["slenderness_KL_over_r"] = (K * L) / r_m
    out["critical_stress_MPa"] = (p_cr_kN * 1e-3) / A_m2
    if args.get("fy_MPa") is not None:
      fy = _pos(args["fy_MPa"], "fy_MPa")
      phi_c = _pos(args.get("phi_c", 0.90), "phi_c")
      p_y_kN = fy * 1e3 * A_m2
      fe_mpa = (p_cr_kN * 1e-3) / A_m2
      fcr_aisc = (
          (0.658 ** (fy / fe_mpa)) * fy
          if (fy / fe_mpa) <= 2.25
          else 0.877 * fe_mpa
      )
      out["yield_load_kN"] = p_y_kN
      out["governing_load_kN"] = min(p_cr_kN, p_y_kN)
      out["governing_mode"] = "elastic_buckling" if p_cr_kN <= p_y_kN else "yielding"
      out["aisc_Fcr_MPa"] = fcr_aisc
      out["aisc_phi_Pn_kN"] = phi_c * fcr_aisc * 1e3 * A_m2
  return out


def eng_diaphragm_lateral(args):
  L = _pos(args["span_L_m"], "span_L_m")
  B = _pos(args["depth_B_m"], "depth_B_m")
  lf = _pos(args.get("load_factor", 1.0), "load_factor")
  if args.get("uniform_load_kN_per_m") is not None:
    w = _nonneg(args["uniform_load_kN_per_m"], "uniform_load_kN_per_m") * lf
    v_end = 0.5 * w * L
    m_max = w * L * L / 8.0
    total_load = w * L
  else:
    total_load = _nonneg(args["total_shear_kN"], "total_shear_kN") * lf
    w = total_load / L
    v_end = 0.5 * total_load
    m_max = total_load * L / 8.0
  unit_shear = v_end / B
  chord_force = m_max / B
  aspect = L / B
  return {
      "factored_total_load_kN": total_load,
      "factored_uniform_load_kN_per_m": w,
      "end_reaction_shear_kN": v_end,
      "unit_shear_kN_per_m": unit_shear,
      "max_diaphragm_moment_kNm": m_max,
      "chord_force_kN": chord_force,
      "aspect_ratio_L_over_B": aspect,
      "aspect_ratio_gt_3_warning": aspect > 3.0,
  }


def eng_seismic_elf(args):
  sds = _nonneg(args["sds"], "sds")
  sd1 = _nonneg(args["sd1"], "sd1")
  R = _pos(args["R"], "R")
  Ie = _pos(args.get("Ie", 1.0), "Ie")
  T = _pos(args["T_sec"], "T_sec")
  W = _pos(args["weight_kN"], "weight_kN")
  tl = _pos(args.get("tl_sec", 8.0), "tl_sec")
  s1 = _nonneg(args.get("s1", 0.0), "s1")

  cs_raw = sds / (R / Ie)
  cs_max = (sd1 / (T * (R / Ie))) if T <= tl else (sd1 * tl / (T * T * (R / Ie)))
  cs_min = max(0.044 * sds * Ie, 0.01)
  if s1 >= 0.6:
    cs_min = max(cs_min, 0.5 * s1 / (R / Ie))
  cs = max(cs_min, min(cs_raw, cs_max))
  base_shear = cs * W

  out = {
      "Cs_raw": cs_raw,
      "Cs_max": cs_max,
      "Cs_min": cs_min,
      "Cs_governing": cs,
      "base_shear_kN": base_shear,
  }
  ws = args.get("story_weights_kN")
  hs = args.get("story_heights_m")
  if ws and hs:
    if len(ws) != len(hs):
      raise ValueError("story_weights_kN and story_heights_m must have same length")
    k = 1.0 if T <= 0.5 else (2.0 if T >= 2.5 else 1.0 + 0.5 * (T - 0.5))
    whk = [_nonneg(wi, "wi") * (_pos(hi, "hi") ** k) for wi, hi in zip(ws, hs)]
    denom = sum(whk)
    if denom <= 0.0:
      raise ValueError("sum(w_i * h_i^k) must be > 0")
    cvx = [v / denom for v in whk]
    fx = [c * base_shear for c in cvx]
    otm = sum(f * float(h) for f, h in zip(fx, hs))
    out.update(k_exponent=k, Cvx=cvx, story_forces_kN=fx, overturning_moment_kNm=otm)
  return out


def eng_geotech_bearing(args):
  c = _nonneg(args.get("cohesion_kPa", 0.0), "cohesion_kPa")
  phi_deg = _nonneg(args.get("friction_angle_deg", 0.0), "friction_angle_deg")
  if phi_deg >= 60.0:
    raise ValueError("friction_angle_deg must be in [0, 60)")
  gamma = _nonneg(args["unit_weight_kN_m3"], "unit_weight_kN_m3")
  df = _nonneg(args.get("depth_m", 0.0), "depth_m")
  B = _pos(args["width_B_m"], "width_B_m")
  L = _pos(args.get("length_L_m", B), "length_L_m") if args.get("length_L_m") is not None else B
  shape = str(args.get("shape", "strip")).lower()
  method = str(args.get("method", "vesic")).lower()
  fs = _pos(args.get("fs", 3.0), "fs")

  phi = math.radians(phi_deg)
  s = math.sin(phi)
  tan_phi = math.tan(phi)
  kp = (1.0 + s) / (1.0 - s)
  nq = math.exp(math.pi * tan_phi) * kp
  nc = (2.0 + math.pi) if phi_deg == 0.0 else (nq - 1.0) / tan_phi
  if method == "meyerhof":
    ng = (nq - 1.0) * math.tan(1.4 * phi)
  elif method == "hansen":
    ng = 1.5 * (nq - 1.0) * tan_phi
  else:  # vesic / general Prandtl-Vesic
    ng = 2.0 * (nq + 1.0) * tan_phi

  if shape == "strip":
    sc, sq, sg = 1.0, 1.0, 1.0
  elif shape == "square":
    sc = 1.0 + (nq / nc)
    sq = 1.0 + tan_phi
    sg = 0.6
  elif shape == "circle":
    sc = 1.0 + (nq / nc)
    sq = 1.0 + tan_phi
    sg = 0.6
  elif shape == "rectangular":
    bl = min(B / L, 1.0)
    sc = 1.0 + bl * (nq / nc)
    sq = 1.0 + bl * tan_phi
    sg = max(0.6, 1.0 - 0.4 * bl)
  else:
    raise ValueError(f"unsupported shape {shape!r}")

  q_surcharge = gamma * df
  term_c = c * nc * sc
  term_q = q_surcharge * nq * sq
  term_g = 0.5 * gamma * B * ng * sg
  qu = term_c + term_q + term_g
  q_allow = qu / fs
  return {
      "method": method,
      "shape": shape,
      "Nc": nc,
      "Nq": nq,
      "Ngamma": ng,
      "shape_factors": {"sc": sc, "sq": sq, "sg": sg},
      "surcharge_kPa": q_surcharge,
      "components_kPa": {"cohesion": term_c, "surcharge": term_q, "weight": term_g},
      "q_ultimate_kPa": qu,
      "q_allowable_kPa": q_allow,
      "factor_of_safety": fs,
  }


def eng_footing_settlement(args):
  raw_q = args.get("bearing_pressure_kPa")
  if raw_q is None:
    raw_q = args["net_pressure_kPa"]
  q_net = _nonneg(raw_q, "bearing_pressure_kPa")
  B = _pos(args["width_B_m"], "width_B_m")
  nu = _nonneg(args["poisson_ratio"], "poisson_ratio")
  if nu > 0.5:
    raise ValueError("poisson_ratio must be in [0, 0.5]")
  i_s = _pos(args.get("influence_factor_Is", 0.88), "influence_factor_Is")
  e_s = _pos(args["elastic_modulus_Es_kPa"], "elastic_modulus_Es_kPa")

  se_m = q_net * B * (1.0 - nu * nu) * i_s / e_s
  sc_m = 0.0
  layer_details = []
  for idx, lyr in enumerate(args.get("clay_layers") or []):
    H = _pos(lyr["thickness_m"], f"clay_layers[{idx}].thickness_m")
    e0 = _nonneg(lyr["e0"], f"clay_layers[{idx}].e0")
    cc = _nonneg(lyr["Cc"], f"clay_layers[{idx}].Cc")
    cr = _nonneg(lyr.get("Cr", 0.0), f"clay_layers[{idx}].Cr")
    s0 = _pos(lyr["sigma0_kPa"], f"clay_layers[{idx}].sigma0_kPa")
    ds = _nonneg(lyr["dsigma_kPa"], f"clay_layers[{idx}].dsigma_kPa")
    sp = _pos(lyr.get("sigma_p_kPa", s0), f"clay_layers[{idx}].sigma_p_kPa")
    s_final = s0 + ds
    if s_final <= s0:
      dsc = 0.0
      regime = "zero_load"
    elif sp <= s0 + 1e-9:
      dsc = (cc * H / (1.0 + e0)) * math.log10(s_final / s0)
      regime = "NC"
    elif s_final <= sp:
      dsc = (cr * H / (1.0 + e0)) * math.log10(s_final / s0)
      regime = "OC_recompression"
    else:
      dsc = (
          (cr * H / (1.0 + e0)) * math.log10(sp / s0)
          + (cc * H / (1.0 + e0)) * math.log10(s_final / sp)
      )
      regime = "OC_to_NC"
    sc_m += dsc
    layer_details.append({"layer": idx, "regime": regime, "settlement_mm": dsc * 1000.0})

  total_mm = (se_m + sc_m) * 1000.0
  allow_mm = _pos(args.get("allowable_settlement_mm", 25.0), "allowable_settlement_mm")
  return {
      "elastic_settlement_mm": se_m * 1000.0,
      "consolidation_settlement_mm": sc_m * 1000.0,
      "total_settlement_mm": total_mm,
      "allowable_settlement_mm": allow_mm,
      "settlement_ok": total_mm <= allow_mm,
      "layers": layer_details,
  }


def eng_shoring_rankine(args):
  H = _pos(args["height_m"], "height_m")
  phi_deg = _nonneg(args["friction_angle_deg"], "friction_angle_deg")
  if phi_deg >= 60.0:
    raise ValueError("friction_angle_deg must be in [0, 60)")
  c = _nonneg(args.get("cohesion_kPa", 0.0), "cohesion_kPa")
  q_sur = _nonneg(args.get("surcharge_kPa", 0.0), "surcharge_kPa")
  phi = math.radians(phi_deg)
  s = math.sin(phi)
  ka = (1.0 - s) / (1.0 + s)
  kp = (1.0 + s) / (1.0 - s)
  zw_raw = args.get("gwt_depth_zw_m")
  if zw_raw is not None:
    # Layered groundwater mode: one call returns the moist/submerged active
    # thrusts, hydrostatic water thrust, driving force, dredge-line overturning
    # moment, submerged passive thrust and the sliding/moment checks, so the
    # model does not need a second (hand-rolled) calculation turn.
    if c > 0.0:
      raise ValueError(
          "gwt_depth_zw_m layered mode supports cohesionless soil; set cohesion_kPa=0"
      )
    zw = _nonneg(zw_raw, "gwt_depth_zw_m")
    if zw > H:
      raise ValueError("gwt_depth_zw_m must be <= height_m")
    raw_moist = args.get("gamma_moist_kN_m3", args.get("unit_weight_kN_m3"))
    if raw_moist is None:
      raise ValueError(
          "gwt_depth_zw_m needs gamma_moist_kN_m3 (or unit_weight_kN_m3), "
          "gamma_sat_kN_m3 and optionally gamma_water_kN_m3"
      )
    gamma_moist = _pos(raw_moist, "gamma_moist_kN_m3")
    gamma_sat = _pos(args["gamma_sat_kN_m3"], "gamma_sat_kN_m3")
    gamma_w = _pos(args.get("gamma_water_kN_m3", 9.81), "gamma_water_kN_m3")
    g_eff = gamma_sat - gamma_w
    if g_eff <= 0.0:
      raise ValueError("gamma_sat_kN_m3 must be > gamma_water_kN_m3")
    h2 = H - zw
    pa_above = 0.5 * ka * gamma_moist * zw * zw
    pa_rect = ka * gamma_moist * zw * h2
    pa_tri = 0.5 * ka * g_eff * h2 * h2
    pa_below = pa_rect + pa_tri
    pa_sur = ka * q_sur * H
    pw_hydro = 0.5 * gamma_w * h2 * h2
    p_drive = pa_above + pa_below + pa_sur + pw_hydro
    m_dredge = (
        pa_above * (h2 + zw / 3.0)
        + pa_rect * (h2 / 2.0)
        + pa_tri * (h2 / 3.0)
        + pa_sur * (H / 2.0)
        + pw_hydro * (h2 / 3.0)
    )
    out = {
        "Ka": ka,
        "Kp": kp,
        "gamma_eff_kN_m3": g_eff,
        "Pa_above_gwt_kN_per_m": pa_above,
        "Pa_below_gwt_kN_per_m": pa_below,
        "Pa_surcharge_kN_per_m": pa_sur,
        "Pw_hydrostatic_kN_per_m": pw_hydro,
        "total_driving_force_kN_per_m": p_drive,
        "dredge_overturning_moment_kNm_per_m": m_dredge,
    }
    if args.get("embedment_depth_D_m") is not None:
      D = _pos(args["embedment_depth_D_m"], "embedment_depth_D_m")
      pp = 0.5 * kp * g_eff * D * D
      fs = pp / p_drive if p_drive > 0.0 else 0.0
      min_fs = _pos(args.get("min_fs_sliding", 1.5), "min_fs_sliding")
      out["passive_thrust_kN_per_m"] = pp
      out["fs_sliding"] = fs
      out["sliding_ok"] = fs >= min_fs
      if args.get("allowable_dredge_moment_kNm_per_m") is not None:
        allow_m = _pos(
            args["allowable_dredge_moment_kNm_per_m"],
            "allowable_dredge_moment_kNm_per_m",
        )
        out["wall_moment_ok"] = m_dredge <= allow_m
    return out
  gamma = _pos(args["unit_weight_kN_m3"], "unit_weight_kN_m3")
  sqrt_ka = math.sqrt(ka)
  zc = (2.0 * c / (gamma * sqrt_ka)) if c > 0.0 else 0.0
  pa_soil = 0.5 * gamma * H * H * ka
  pa_sur = q_sur * H * ka
  pa_coh = max(0.0, 2.0 * c * sqrt_ka * H)
  pa_net = max(0.0, pa_soil + pa_sur - pa_coh)
  otm_soil = pa_soil * (H / 3.0)
  otm_sur = pa_sur * (H / 2.0)
  return {
      "Ka": ka,
      "Kp": kp,
      "tension_crack_depth_m": zc,
      "active_thrust_soil_kN_per_m": pa_soil,
      "active_thrust_surcharge_kN_per_m": pa_sur,
      "active_thrust_net_kN_per_m": pa_net,
      "overturning_moment_about_toe_kNm_per_m": otm_soil + otm_sur,
  }


def eng_mep_hydraulics_cooling(args):
  mode = str(args["mode"]).lower()
  if mode == "cooling":
    cp = _pos(args.get("cp_kJ_kgK", 1.005), "cp_kJ_kgK")
    dt = _nonneg(args["delta_T_K"], "delta_T_K")
    rho = _pos(args.get("density_kg_m3", 1.2), "density_kg_m3")
    if args.get("mass_flow_kg_s") is None and args.get("sensible_cooling_kW") is None:
      raise ValueError(
          "mode=cooling needs mass_flow_kg_s, or sensible_cooling_kW plus "
          "delta_T_K > 0 to solve for mass_flow_kg_s"
      )
    if args.get("mass_flow_kg_s") is not None:
      m_dot = _nonneg(args["mass_flow_kg_s"], "mass_flow_kg_s")
      q_kw = m_dot * cp * dt
    else:
      # Reverse direction: the task states the sensible load and the temperature
      # difference and asks for the flow. Solving Q = m_dot * cp * dT for the
      # mass flow here keeps that algebra inside the verified calculator instead
      # of a hand-rolled division in bash (same call, no extra round trip).
      q_kw = _nonneg(args["sensible_cooling_kW"], "sensible_cooling_kW")
      if dt <= 0.0:
        raise ValueError(
            "delta_T_K must be > 0 when solving sensible_cooling_kW for mass_flow_kg_s"
        )
      m_dot = q_kw / (cp * dt)
    vol_m3s = m_dot / rho
    return {
        "mode": "cooling",
        "mass_flow_kg_s": m_dot,
        "sensible_cooling_kW": q_kw,
        "sensible_cooling_TR": q_kw / 3.5168528420667,
        "volumetric_flow_m3_s": vol_m3s,
        "volumetric_flow_L_s": vol_m3s * 1000.0,
        "volumetric_flow_cfm": vol_m3s / ((0.3048 ** 3) / 60.0),
        "volumetric_flow_gpm": vol_m3s / (0.003785411784 / 60.0),
    }
  if mode == "pipe":
    rho = _pos(args.get("density_kg_m3", 998.2), "density_kg_m3")
    mu = _pos(args.get("viscosity_Pa_s", 1.002e-3), "viscosity_Pa_s")
    D = _pos(args["diameter_m"], "diameter_m")
    L = _nonneg(args["length_m"], "length_m")
    if args.get("velocity_m_s") is not None:
      vel = _nonneg(args["velocity_m_s"], "velocity_m_s")
    elif args.get("volumetric_flow_m3_s") is not None:
      q_m3s = _nonneg(args["volumetric_flow_m3_s"], "volumetric_flow_m3_s")
      vel = q_m3s / (math.pi * D * D / 4.0)
    else:
      raise ValueError("mode=pipe needs velocity_m_s or volumetric_flow_m3_s")
    eps = _nonneg(args.get("roughness_m", 4.5e-5), "roughness_m")
    re_num = rho * vel * D / mu
    if re_num == 0.0:
      f_d, regime = 0.0, "stagnant"
    elif re_num < 2300.0:
      f_d, regime = 64.0 / re_num, "laminar"
    else:
      # Haaland explicit equation (~1.5% of Colebrook-White across turbulent range)
      inv_sqrt_f = -1.8 * math.log10(((eps / D) / 3.7) ** 1.11 + 6.9 / re_num)
      f_d = 1.0 / (inv_sqrt_f * inv_sqrt_f)
      regime = "transitional" if re_num < 4000.0 else "turbulent"
    hf = f_d * (L / D) * (vel * vel) / (2.0 * 9.80665)
    dp_kpa = rho * 9.80665 * hf / 1000.0
    grad_pa_m = f_d * (1.0 / D) * 0.5 * rho * vel * vel
    return {
        "mode": "pipe",
        "velocity_m_s": vel,
        "reynolds_number": re_num,
        "regime": regime,
        "darcy_friction_factor": f_d,
        "pressure_gradient_Pa_per_m": grad_pa_m,
        "head_loss_m": hf,
        "pressure_drop_kPa": dp_kpa,
    }
  if mode == "psychrometrics":
    t_c = _fin(args["temp_C"], "temp_C")
    rh_pct = _nonneg(args["rh_pct"], "rh_pct")
    if rh_pct > 100.0:
      raise ValueError("rh_pct must be in [0, 100]")
    p_kpa = _pos(args.get("pressure_kPa", 101.325), "pressure_kPa")
    # Magnus-Tetens saturation vapor pressure (kPa) for T >= 0 C.
    p_ws = 0.61078 * math.exp((17.27 * t_c) / (t_c + 237.3))
    p_w = (rh_pct / 100.0) * p_ws
    if p_w >= p_kpa:
      raise ValueError("vapor pressure must be < total pressure_kPa")
    w_ratio = 0.621945 * p_w / (p_kpa - p_w)
    h_kj_kg = 1.006 * t_c + w_ratio * (2501.0 + 1.86 * t_c)
    v_spec = 0.287042 * (t_c + 273.15) * (1.0 + 1.607858 * w_ratio) / p_kpa
    return {
        "mode": "psychrometrics",
        "temp_C": t_c,
        "rh_pct": rh_pct,
        "pressure_kPa": p_kpa,
        "p_ws_kPa": p_ws,
        "p_w_kPa": p_w,
        "humidity_ratio_kg_kg": w_ratio,
        "enthalpy_kJ_kg": h_kj_kg,
        "specific_volume_m3_kg": v_spec,
        "moist_air_density_kg_m3": (1.0 + w_ratio) / v_spec,
    }
  if mode == "fire_astm_e119":
    t0 = _fin(args.get("t0_C", 20.0), "t0_C")
    t_hr = (
        _nonneg(args["time_hours"], "time_hours")
        if args.get("time_hours") is not None
        else _nonneg(args["time_minutes"], "time_minutes") / 60.0
    )
    st = math.sqrt(t_hr)
    temp_c = t0 + 750.0 * (1.0 - math.exp(-3.79553 * st)) + 170.41 * st
    return {
        "mode": "fire_astm_e119",
        "time_hours": t_hr,
        "temp_C": temp_c,
        "temp_F": temp_c * 9.0 / 5.0 + 32.0,
    }
  raise ValueError(f"unsupported mode {mode!r}; expected cooling|pipe|psychrometrics|fire_astm_e119")


RUL_SHIM_FORMULAS = {
    "beam_midpoint_deflection": (
        ["P", "L", "E", "I"],
        lambda a: a[0] * (a[1] ** 3) / (48.0 * a[2] * a[3]),
    ),
    "beam_uniform_deflection": (
        ["w", "L", "E", "I"],
        lambda a: 5.0 * a[0] * (a[1] ** 4) / (384.0 * a[2] * a[3]),
    ),
    "beam_uniform_max_moment": (
        ["w", "L"],
        lambda a: a[0] * (a[1] ** 2) / 8.0,
    ),
    "beam_bending_stress": (
        ["M", "c", "I"],
        lambda a: a[0] * a[1] / a[2],
    ),
    "column_euler_buckling": (
        ["E", "I", "K", "L"],
        lambda a: (math.pi ** 2) * a[0] * a[1] / ((a[2] * a[3]) ** 2),
    ),
    "diaphragm_unit_shear": (
        ["V", "B"],
        lambda a: a[0] / a[1],
    ),
    "diaphragm_chord_force": (
        ["M", "B"],
        lambda a: a[0] / a[1],
    ),
    "seismic_base_shear": (
        ["Cs", "W"],
        lambda a: a[0] * a[1],
    ),
    "elastic_settlement": (
        ["q", "B", "nu", "Is", "Es"],
        lambda a: a[0] * a[1] * (1.0 - a[2] * a[2]) * a[3] / a[4],
    ),
    "darcy_weisbach_headloss": (
        ["f", "L", "D", "v"],
        lambda a: a[0] * (a[1] / a[2]) * (a[3] ** 2) / (2.0 * 9.80665),
    ),
    "reynolds_number": (
        ["rho", "v", "D", "mu"],
        lambda a: a[0] * a[1] * a[2] / a[3],
    ),
    "sensible_cooling_kw": (
        ["m_dot", "cp", "delta_T"],
        lambda a: a[0] * a[1] * a[2],
    ),
}


def eng_rul_broadcast_shim(args):
  """Builds the 8-wide broadcast arena frame for rul-mcp-wasm (Issue #9) + reference scalar."""
  fn = str(args["function_name"]).strip()
  if fn not in RUL_SHIM_FORMULAS:
    raise ValueError(f"unknown pack function {fn!r}; available: {sorted(RUL_SHIM_FORMULAS)}")
  param_names, eval_fn = RUL_SHIM_FORMULAS[fn]
  raw = args["scalar_args"]
  if isinstance(raw, dict):
    vals = [_fin(raw[p], p) for p in param_names]
  elif isinstance(raw, list) and len(raw) == len(param_names):
    vals = [_fin(v, param_names[i]) for i, v in enumerate(raw)]
  else:
    raise ValueError(f"{fn} requires {len(param_names)} args ({param_names})")
  arenas = [[v] * 8 for v in vals]
  ref = eval_fn(vals)
  if not math.isfinite(ref):
    raise ValueError(f"{fn} produced non-finite result")
  return {
      "function_name": fn,
      "param_names": param_names,
      "scalar_args": vals,
      "rul_frame_8wide": arenas,
      "reference_scalar": ref,
  }


def eng_verify_numbers(args):
  """Dual-method tolerance audit across named engineering quantities."""
  got = args["got"]
  ref = args["reference"]
  rel_tol = _nonneg(args.get("rel_tol", 0.01), "rel_tol")
  if not isinstance(got, dict) or not isinstance(ref, dict):
    raise ValueError("got and reference must be JSON objects")
  checks = {}
  all_ok = True
  for key, rval in ref.items():
    if key not in got:
      checks[key] = {"ok": False, "reason": "missing"}
      all_ok = False
      continue
    gval = got[key]
    if isinstance(rval, bool):
      ok = (gval is rval)
      checks[key] = {"ok": ok, "got": gval, "ref": rval}
    else:
      gv, rv = _fin(gval, f"got.{key}"), _fin(rval, f"ref.{key}")
      rel = abs(gv - rv) / max(1e-9, abs(rv))
      ok = rel <= rel_tol
      checks[key] = {"ok": ok, "got": gv, "ref": rv, "rel_err": rel}
    if not ok:
      all_ok = False
  return {"all_ok": all_ok, "rel_tol": rel_tol, "checks": checks}


HANDLERS = {
    "eng_convert_units": eng_convert_units,
    "eng_beam_simply_supported": eng_beam_simply_supported,
    "eng_beam_cantilever": eng_beam_cantilever,
    "eng_column_euler_buckling": eng_column_euler_buckling,
    "eng_diaphragm_lateral": eng_diaphragm_lateral,
    "eng_seismic_elf": eng_seismic_elf,
    "eng_geotech_bearing": eng_geotech_bearing,
    "eng_footing_settlement": eng_footing_settlement,
    "eng_shoring_rankine": eng_shoring_rankine,
    "eng_mep_hydraulics_cooling": eng_mep_hydraulics_cooling,
    "eng_rul_broadcast_shim": eng_rul_broadcast_shim,
    "eng_verify_numbers": eng_verify_numbers,
}

TOOL_DEFS = [
    {
        "name": "eng_convert_units",
        "description": (
            "Exact SI <-> US Customary dimensional unit conversion with dimension-mismatch rejection; "
            "temperatures C/K/F are converted as absolute temperatures. "
            "Single conversion: pass value + from_unit + to_unit. "
            "Batch (ONE call for many quantities, saves round trips): pass "
            "batch=[{value, from_unit, to_unit}, ...] instead. Accepted tokens: "
            + ", ".join(sorted(UNIT_INDEX))
            + "; temperature: C, K, F. No guessing needed: pass one of these exact tokens."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "value": {"type": "number"},
                "from_unit": {"type": "string"},
                "to_unit": {"type": "string"},
                "batch": {
                    "type": "array",
                    "description": (
                        "Batch mode: list of {value, from_unit, to_unit} objects converted in one call."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "value": {"type": "number"},
                            "from_unit": {"type": "string"},
                            "to_unit": {"type": "string"},
                        },
                        "required": ["value", "from_unit", "to_unit"],
                    },
                },
            },
            "required": [],
        },
    },
    {
        "name": "eng_beam_simply_supported",
        "description": "Simply-supported beam exact reactions, max bending moment & location, dual-method deflection, and L/ratio serviceability check.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "span_m": {"type": "number"},
                "uniform_load_kN_per_m": {"type": "number"},
                "point_loads": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"magnitude_kN": {"type": "number"}, "position_m": {"type": "number"}},
                        "required": ["magnitude_kN", "position_m"],
                    },
                },
                "elastic_modulus_GPa": {"type": "number"},
                "second_moment_of_area_cm4": {"type": "number"},
                "serviceability_ratio": {"type": "number"},
            },
            "required": ["span_m", "elastic_modulus_GPa", "second_moment_of_area_cm4"],
        },
    },
    {
        "name": "eng_beam_cantilever",
        "description": "Cantilever beam fixed-end reaction, moment, and tip deflection under UDL + point loads.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "span_m": {"type": "number"},
                "uniform_load_kN_per_m": {"type": "number"},
                "point_loads": {
                    "type": "array",
                    "description": "Downward point loads; position_m measured from the fixed end.",
                    "items": {
                        "type": "object",
                        "properties": {"magnitude_kN": {"type": "number"}, "position_m": {"type": "number"}},
                        "required": ["magnitude_kN", "position_m"],
                    },
                },
                "elastic_modulus_GPa": {"type": "number"},
                "second_moment_of_area_cm4": {"type": "number"},
            },
            "required": ["span_m", "elastic_modulus_GPa", "second_moment_of_area_cm4"],
        },
    },
    {
        "name": "eng_column_euler_buckling",
        "description": (
            "Euler elastic buckling load P_cr, slenderness KL/r, yield vs buckling mode, plus AISC "
            "aisc_Fcr_MPa and aisc_phi_Pn_kN when area_cm2 & fy_MPa are given. Pass cases=[{...}, ...] "
            "to evaluate an entire section catalog in ONE call."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "elastic_modulus_GPa": {"type": "number"},
                "second_moment_of_area_cm4": {"type": "number"},
                "k_factor": {"type": "number"},
                "length_m": {"type": "number"},
                "area_cm2": {"type": "number"},
                "fy_MPa": {"type": "number"},
                "phi_c": {"type": "number", "description": "AISC compression phi factor, default 0.90."},
                "cases": {"type": "array", "items": {"type": "object"}, "description": "Batch list of section cases to evaluate in ONE call."},
            },
        },
    },
    {
        "name": "eng_diaphragm_lateral",
        "description": "Wind/seismic flexible diaphragm end shear, unit shear v=V/B, max moment, chord force T=C=M/B, and L/B aspect check.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "span_L_m": {"type": "number"},
                "depth_B_m": {"type": "number"},
                "total_shear_kN": {"type": "number"},
                "uniform_load_kN_per_m": {"type": "number"},
                "load_factor": {"type": "number"},
            },
            "required": ["span_L_m", "depth_B_m"],
        },
    },
    {
        "name": "eng_seismic_elf",
        "description": "ASCE 7 Equivalent Lateral Force Cs bounds, base shear V=Cs*W, vertical distribution Cvx, story forces Fx, and overturning moment.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sds": {"type": "number"},
                "sd1": {"type": "number"},
                "R": {"type": "number"},
                "Ie": {"type": "number"},
                "T_sec": {"type": "number"},
                "weight_kN": {"type": "number"},
                "tl_sec": {"type": "number"},
                "s1": {"type": "number"},
                "story_weights_kN": {"type": "array", "items": {"type": "number"}},
                "story_heights_m": {"type": "array", "items": {"type": "number"}},
            },
            "required": ["sds", "sd1", "R", "T_sec", "weight_kN"],
        },
    },
    {
        "name": "eng_geotech_bearing",
        "description": "Shallow footing bearing capacity (Vesic/Meyerhof/Hansen) with shape factors, q_u, and q_allow.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cohesion_kPa": {"type": "number"},
                "friction_angle_deg": {"type": "number"},
                "unit_weight_kN_m3": {"type": "number"},
                "depth_m": {"type": "number"},
                "width_B_m": {"type": "number"},
                "length_L_m": {"type": "number"},
                "shape": {"type": "string"},
                "method": {"type": "string"},
                "fs": {"type": "number"},
            },
            "required": ["unit_weight_kN_m3", "width_B_m"],
        },
    },
    {
        "name": "eng_footing_settlement",
        "description": (
            "Immediate elastic settlement s_e = q*B*(1-nu^2)*I_s/E_s + multi-layer 1D NC/OC clay "
            "consolidation settlement and allowable check. Pass the exact contact pressure q defined "
            "by the task formula (gross/applied q = P/(B*L) unless the task explicitly asks for "
            "net pressure q - gamma*Df)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "bearing_pressure_kPa": {
                    "type": "number",
                    "description": (
                        "Contact pressure q (kPa) used directly in s_e = q*B*(1-nu^2)*I_s/E_s. "
                        "Use the exact q specified in the task (e.g. applied pressure P/(B*L); "
                        "do NOT subtract gamma*Df unless the specification explicitly defines net pressure)."
                    ),
                },
                "net_pressure_kPa": {
                    "type": "number",
                    "description": (
                        "Backward-compatible alias for bearing_pressure_kPa. Pass the exact pressure q "
                        "used in the task formula without subtracting gamma*Df unless requested."
                    ),
                },
                "width_B_m": {"type": "number"},
                "poisson_ratio": {"type": "number"},
                "influence_factor_Is": {"type": "number", "description": "default 0.88."},
                "elastic_modulus_Es_kPa": {"type": "number"},
                "clay_layers": {
                    "type": "array",
                    "description": "One object per clay sublayer, top down.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "thickness_m": {"type": "number"},
                            "e0": {"type": "number"},
                            "Cc": {"type": "number"},
                            "Cr": {"type": "number", "description": "recompression index, default 0 (NC)."},
                            "sigma0_kPa": {"type": "number", "description": "effective overburden at layer mid-depth."},
                            "dsigma_kPa": {"type": "number", "description": "net stress increment from the footing."},
                            "sigma_p_kPa": {"type": "number", "description": "preconsolidation pressure, defaults to sigma0."},
                        },
                        "required": ["thickness_m", "e0", "Cc", "sigma0_kPa", "dsigma_kPa"],
                    },
                },
                "allowable_settlement_mm": {"type": "number", "description": "default 25."},
            },
            "required": ["width_B_m", "poisson_ratio", "elastic_modulus_Es_kPa"],
        },
    },
    {
        "name": "eng_shoring_rankine",
        "description": (
            "Rankine shoring wall calculator. Dry wall: pass height_m, unit_weight_kN_m3, "
            "friction_angle_deg (optional cohesion_kPa, surcharge_kPa) -> Ka/Kp, tension_crack_depth_m, "
            "active thrusts and toe overturning moment. Groundwater wall: also pass gwt_depth_zw_m, "
            "gamma_moist_kN_m3 (or unit_weight_kN_m3), gamma_sat_kN_m3, optional gamma_water_kN_m3 "
            "(default 9.81), embedment_depth_D_m, min_fs_sliding (default 1.5) and "
            "allowable_dredge_moment_kNm_per_m -> Ka, Kp, gamma_eff_kN_m3, Pa_above_gwt_kN_per_m, "
            "Pa_below_gwt_kN_per_m, Pa_surcharge_kN_per_m, Pw_hydrostatic_kN_per_m, "
            "total_driving_force_kN_per_m, dredge_overturning_moment_kNm_per_m, "
            "passive_thrust_kN_per_m, fs_sliding, sliding_ok, wall_moment_ok in ONE call."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "height_m": {"type": "number", "description": "Retained height H above the dredge line."},
                "unit_weight_kN_m3": {"type": "number", "description": "Moist/bulk unit weight above the water table (dry wall)."},
                "friction_angle_deg": {"type": "number"},
                "cohesion_kPa": {"type": "number", "description": "Dry wall only; groundwater mode is cohesionless."},
                "surcharge_kPa": {"type": "number", "description": "Uniform surface surcharge (key surcharge_q_kPa maps here)."},
                "gwt_depth_zw_m": {"type": "number", "description": "Depth to groundwater table from the wall top; switches on the layered GWT mode."},
                "gamma_moist_kN_m3": {"type": "number", "description": "GWT mode: moist unit weight above the water table (alias of unit_weight_kN_m3)."},
                "gamma_sat_kN_m3": {"type": "number", "description": "GWT mode: saturated unit weight below the water table."},
                "gamma_water_kN_m3": {"type": "number", "description": "GWT mode: water unit weight, default 9.81."},
                "embedment_depth_D_m": {"type": "number", "description": "Embedment depth D for submerged passive thrust and fs_sliding."},
                "min_fs_sliding": {"type": "number", "description": "Required sliding FS, default 1.5."},
                "allowable_dredge_moment_kNm_per_m": {"type": "number", "description": "Allowable dredge-line overturning moment for wall_moment_ok."},
            },
            "required": ["height_m", "friction_angle_deg"],
        },
    },
    {
        "name": "eng_mep_hydraulics_cooling",
        "description": (
            "Unified MEP / psychrometrics / fire calculator: pass mode plus ONLY that mode's args, "
            "or cases=[{...}, ...] to sweep an entire NPS pipe catalog or air-state table in ONE call. "
            "mode=cooling takes mass_flow_kg_s and delta_T_K, OR sensible_cooling_kW and delta_T_K. "
            "mode=pipe takes diameter_m, length_m, and velocity_m_s OR volumetric_flow_m3_s -> velocity_m_s, "
            "Reynolds, Darcy f, pressure_gradient_Pa_per_m, head_loss_m, pressure_drop_kPa. "
            "mode=psychrometrics takes temp_C, rh_pct (optional pressure_kPa=101.325) -> p_ws_kPa, p_w_kPa, "
            "humidity_ratio_kg_kg, enthalpy_kJ_kg, specific_volume_m3_kg, moist_air_density_kg_m3. "
            "mode=fire_astm_e119 takes time_hours OR time_minutes (optional t0_C) -> temp_C, temp_F."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["cooling", "pipe", "psychrometrics", "fire_astm_e119"],
                    "description": "Which sub-calculation to run; selects the required args below.",
                },
                "mass_flow_kg_s": {"type": "number", "description": "cooling: air/fluid mass flow rate."},
                "sensible_cooling_kW": {"type": "number", "description": "cooling: given sensible load, solves mass_flow_kg_s = load / (cp * delta_T_K)."},
                "delta_T_K": {"type": "number", "description": "cooling: temperature rise/drop."},
                "cp_kJ_kgK": {"type": "number", "description": "cooling: specific heat, default 1.005 (air)."},
                "density_kg_m3": {"type": "number", "description": "cooling/pipe: fluid density."},
                "diameter_m": {"type": "number", "description": "pipe: internal diameter."},
                "length_m": {"type": "number", "description": "pipe: pipe length."},
                "velocity_m_s": {"type": "number", "description": "pipe: mean velocity."},
                "volumetric_flow_m3_s": {"type": "number", "description": "pipe: volumetric flow (alternative to velocity_m_s)."},
                "viscosity_Pa_s": {"type": "number", "description": "pipe: dynamic viscosity, default 1.002e-3."},
                "roughness_m": {"type": "number", "description": "pipe: absolute roughness, default 4.5e-5."},
                "temp_C": {"type": "number", "description": "psychrometrics: dry-bulb temperature in C."},
                "rh_pct": {"type": "number", "description": "psychrometrics: relative humidity in [0, 100]."},
                "pressure_kPa": {"type": "number", "description": "psychrometrics: barometric pressure, default 101.325 kPa."},
                "time_hours": {"type": "number", "description": "fire_astm_e119: exposure hours."},
                "time_minutes": {"type": "number", "description": "fire_astm_e119: exposure minutes (instead of hours)."},
                "t0_C": {"type": "number", "description": "fire_astm_e119: ambient start temperature, default 20 C."},
                "cases": {"type": "array", "items": {"type": "object"}, "description": "Batch list of mode calls to evaluate in ONE tool call."},
            },
        },
    },
    {
        "name": "eng_rul_broadcast_shim",
        "description": (
            "Scalar-to-8-wide arena broadcast shim for Issue #9 PELE rul-mcp-wasm engineering pack + exact reference scalar. "
            "scalar_args accepts an object keyed by the param names, or a list in this exact order: "
            + "; ".join(f"{name}({', '.join(params)})" for name, (params, _) in sorted(RUL_SHIM_FORMULAS.items()))
            + ". Returns rul_frame_8wide (8 lanes per param) and reference_scalar."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "function_name": {"type": "string", "enum": sorted(RUL_SHIM_FORMULAS)},
                "scalar_args": {
                    "type": ["array", "object"],
                    "description": "Object of param->value, or positional list in the documented order.",
                },
            },
            "required": ["function_name", "scalar_args"],
        },
    },
    {
        "name": "eng_verify_numbers",
        "description": "Independent numeric tolerance audit comparing got vs reference engineering dictionaries.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "got": {"type": "object"},
                "reference": {"type": "object"},
                "rel_tol": {"type": "number"},
            },
            "required": ["got", "reference"],
        },
    },
]


def _run_cases(handler, name, cases):
  """Runs one handler over a list of argument objects in a SINGLE tool call.

  Catalog sweeps (every NPS candidate, every column section, every clay layer)
  otherwise cost one model call per case; `cases=[{...}, ...]` answers the whole
  sweep at once, and any failing case is reported with its index so one retry
  fixes it.
  """
  if not isinstance(cases, list) or not cases:
    raise ValueError("cases must be a non-empty list of argument objects")
  results = []
  for idx, case in enumerate(cases):
    if not isinstance(case, dict):
      raise ValueError(f"cases[{idx}] must be an object of tool arguments")
    try:
      results.append(handler(dict(case)))
    except (KeyError, TypeError, ValueError) as exc:
      raise ValueError(f"cases[{idx}]: {exc}") from exc
  return {"tool": name, "results": results, "count": len(results)}


def handle_rpc(msg: dict):
  method = msg.get("method")
  mid = msg.get("id")
  if method == "notifications/initialized":
    return None
  if method == "initialize":
    return {
        "jsonrpc": "2.0",
        "id": mid,
        "result": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS,
        },
    }
  if method == "tools/list":
    return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOL_DEFS}}
  if method == "tools/call":
    params = msg.get("params") or {}
    name = params.get("name")
    arguments = params.get("arguments") or {}
    handler = HANDLERS.get(name)
    if handler is None:
      return {
          "jsonrpc": "2.0",
          "id": mid,
          "result": {
              "isError": True,
              "content": [{"type": "text", "text": f"unknown tool: {name}"}],
          },
      }
    try:
      cases = arguments.get("cases") if isinstance(arguments, dict) else None
      data = (
          _run_cases(handler, name, cases) if cases is not None else handler(arguments)
      )
      return {
          "jsonrpc": "2.0",
          "id": mid,
          "result": {
              "content": [{"type": "text", "text": json.dumps(data, sort_keys=True)}],
              "structuredContent": data,
          },
      }
    except Exception as exc:
      return {
          "jsonrpc": "2.0",
          "id": mid,
          "result": {
              "isError": True,
              "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
          },
      }
  if mid is not None:
    return {
        "jsonrpc": "2.0",
        "id": mid,
        "error": {"code": -32601, "message": f"method not found: {method}"},
    }
  return None


def main():
  for raw in sys.stdin:
    line = raw.strip()
    if not line:
      continue
    try:
      msg = json.loads(line)
    except ValueError:
      continue
    if not isinstance(msg, dict):
      continue
    reply = handle_rpc(msg)
    if reply is not None:
      sys.stdout.write(json.dumps(reply) + "\n")
      sys.stdout.flush()


if __name__ == "__main__":
  main()
