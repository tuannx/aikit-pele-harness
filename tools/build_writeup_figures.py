#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Zero-dependency SVG figure generator for the Kaggle PELE Stage 1 Writeup.

Generates the Media Gallery cover image plus all three required figures:
  0. fig0_cover.svg             - Competition writeup cover banner (1200x630)
  1. fig1_architecture.svg      - AI Kit PELE harness architecture diagram
  2. fig2_score_vs_cost.svg     - Score vs. cost proxy paired trajectories
  3. fig3_failure_breakdown.svg - Failure mode & cross-model breakdown

Reads verified measurements from `results/summary.json`, optional local paired
runs (`runs/paired_all16_*.json`), and an optional 29-task `ple` `results.json`
(`--ple-results`). Pure Python stdlib only.
"""
import argparse
import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _esc(text: str) -> str:
  return html.escape(str(text), quote=True)


def _svg_wrap(w: int, h: int, body: str, bg: str = "#0f172a") -> str:
  return (
      f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
      f'width="{w}" height="{h}" font-family="Inter, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif">\n'
      f'  <rect width="{w}" height="{h}" fill="{bg}" rx="12"/>\n'
      f"{body}\n"
      "</svg>\n"
  )


def _load_json(path: Path) -> dict | None:
  if not path or not path.is_file():
    return None
  try:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else None
  except (OSError, ValueError):
    return None


def build_cover_svg(summary: dict | None) -> str:
  agg = ((summary or {}).get("aggregates") or {}).get("eight_tasks_n1") or {}
  b0 = agg.get("baseline_mean", 0.312)
  v1 = agg.get("harness_mean", 0.326)
  dcost = agg.get("cost_proxy_delta_pct", -16.6)
  body = f"""
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0b1220"/>
      <stop offset="100%" stop-color="#172554"/>
    </linearGradient>
    <linearGradient id="accent" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#38bdf8"/>
      <stop offset="100%" stop-color="#34d399"/>
    </linearGradient>
  </defs>
  <rect width="1200" height="630" fill="url(#bg)" rx="16"/>
  <rect x="64" y="64" width="230" height="34" rx="17" fill="#1e293b" stroke="#38bdf8" stroke-width="1.5"/>
  <text x="179" y="86" fill="#7dd3fc" font-size="14" font-weight="600" text-anchor="middle">KAGGLE PLE · AI KIT LLC</text>
  <text x="64" y="170" fill="#f8fafc" font-size="48" font-weight="700">Task-Agnostic Verification &amp;</text>
  <text x="64" y="230" fill="url(#accent)" font-size="48" font-weight="700">Adaptive MCP Routing for PLE</text>
  <text x="64" y="286" fill="#cbd5e1" font-size="22">Script-first engineering harness with OOXML/formula auditing, budget-aware</text>
  <text x="64" y="318" fill="#cbd5e1" font-size="22">VERIFY_EXTRA unlock, and mutation-hardened (10,000 bps PIT) core modules.</text>
  <g transform="translate(64, 385)">
    <rect width="330" height="160" rx="12" fill="#1e293b" stroke="#334155"/>
    <text x="24" y="42" fill="#94a3b8" font-size="15" font-weight="600">8-TASK PAIRED DEV SUBSET (n=1)</text>
    <text x="24" y="96" fill="#34d399" font-size="42" font-weight="700">{b0:.3f} → {v1:.3f}</text>
    <text x="24" y="134" fill="#cbd5e1" font-size="16">Cost proxy {dcost:+.1f}% vs. baseline (spend $0)</text>
  </g>
  <g transform="translate(434, 385)">
    <rect width="330" height="160" rx="12" fill="#1e293b" stroke="#334155"/>
    <text x="24" y="42" fill="#94a3b8" font-size="15" font-weight="600">DELIVERABLE INTEGRITY GATE</text>
    <text x="24" y="96" fill="#38bdf8" font-size="42" font-weight="700">OOXML + &lt;f&gt;</text>
    <text x="24" y="134" fill="#cbd5e1" font-size="16">ZIP, XLSX live formulas, JSON, .py, IFC/submission</text>
  </g>
  <g transform="translate(804, 385)">
    <rect width="332" height="160" rx="12" fill="#1e293b" stroke="#334155"/>
    <text x="24" y="42" fill="#94a3b8" font-size="15" font-weight="600">MUTATION HARDENING (PIT)</text>
    <text x="24" y="96" fill="#fbbf24" font-size="42" font-weight="700">10,000 bps</text>
    <text x="24" y="134" fill="#cbd5e1" font-size="16">16/16 Python modules + Pure-Alien kernel</text>
  </g>"""
  return _svg_wrap(1200, 630, body)


def build_architecture_svg() -> str:
  body = """
  <text x="48" y="50" fill="#f8fafc" font-size="26" font-weight="700">Figure 1. AI Kit PELE Harness Architecture (Container + Protocol + Verification Loop)</text>
  <text x="48" y="76" fill="#94a3b8" font-size="14">Zero hardcoded task logic; identical WebSocket protocol (taskbridge.py) across local Docker kit and Stage 2 hidden test containers.</text>
  <defs>
    <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#38bdf8"/>
    </marker>
    <marker id="arrg" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#34d399"/>
    </marker>
  </defs>

  <!-- Serve container -->
  <rect x="40" y="105" width="610" height="440" rx="14" fill="#1e293b" stroke="#38bdf8" stroke-width="2"/>
  <text x="64" y="136" fill="#7dd3fc" font-size="16" font-weight="700">SERVE CONTAINER (2 CPU · 4 GB RAM · RO rootfs · /opt/harness)</text>

  <rect x="64" y="156" width="260" height="110" rx="10" fill="#0f172a" stroke="#475569"/>
  <text x="80" y="184" fill="#f8fafc" font-size="15" font-weight="700">serve.py — Script-First Loop</text>
  <text x="80" y="206" fill="#cbd5e1" font-size="12">• Call budget MAX_CALLS + VERIFY_EXTRA</text>
  <text x="80" y="224" fill="#cbd5e1" font-size="12">• RPM/TPM pacer + exponential backoff</text>
  <text x="80" y="242" fill="#cbd5e1" font-size="12">• Repeat-call loop guard + context trim</text>
  <text x="80" y="258" fill="#cbd5e1" font-size="12">• Claude cache_control / Gemini signatures</text>

  <rect x="356" y="156" width="270" height="110" rx="10" fill="#0f172a" stroke="#34d399"/>
  <text x="372" y="184" fill="#34d399" font-size="15" font-weight="700">verify.py — Deliverable Auditor</text>
  <text x="372" y="206" fill="#cbd5e1" font-size="12">• Parses instruction paths (output/ &amp; submission/)</text>
  <text x="372" y="224" fill="#cbd5e1" font-size="12">• 60% budget checkpoint + pre-finish check</text>
  <text x="372" y="242" fill="#cbd5e1" font-size="12">• OOXML parts, XML parse, live &lt;f&gt; formulas</text>
  <text x="372" y="258" fill="#cbd5e1" font-size="12">• ZIP members, JSON NaN/TODO, .py AST</text>

  <rect x="64" y="294" width="260" height="110" rx="10" fill="#0f172a" stroke="#f59e0b"/>
  <text x="80" y="322" fill="#fbbf24" font-size="15" font-weight="700">Adaptive MCP Gateway</text>
  <text x="80" y="344" fill="#cbd5e1" font-size="12">• Discovers task Streamable-HTTP MCPs</text>
  <text x="80" y="362" fill="#cbd5e1" font-size="12">• Small catalog → direct &lt;srv&gt;__&lt;tool&gt;</text>
  <text x="80" y="380" fill="#cbd5e1" font-size="12">• Large catalog / HTTP 400 → mcp_find/call</text>
  <text x="80" y="396" fill="#cbd5e1" font-size="12">• Non-fatal server timeout isolation</text>

  <rect x="356" y="294" width="270" height="110" rx="10" fill="#0f172a" stroke="#a78bfa"/>
  <text x="372" y="322" fill="#c4b5fd" font-size="15" font-weight="700">taskbridge.py (Upstream Protocol)</text>
  <text x="372" y="344" fill="#cbd5e1" font-size="12">• Byte-identical Apache-2.0 bridge</text>
  <text x="372" y="362" fill="#cbd5e1" font-size="12">• WebSocket 0.0.0.0:$PORT (&lt;120s)</text>
  <text x="372" y="380" fill="#cbd5e1" font-size="12">• Streams exec/read/write/http/usage</text>
  <text x="372" y="396" fill="#cbd5e1" font-size="12">• Graceful wrap-up &amp; done frame</text>

  <rect x="64" y="432" width="562" height="90" rx="10" fill="#0b1220" stroke="#334155"/>
  <text x="84" y="460" fill="#f8fafc" font-size="14" font-weight="700">Closed-Loop Gap Feedback Policy (VERIFY_EXTRA Unlock)</text>
  <text x="84" y="484" fill="#cbd5e1" font-size="13">Gap found at 60% checkpoint, call-cap boundary, or final reply → unlocks +VERIFY_EXTRA calls once</text>
  <text x="84" y="505" fill="#94a3b8" font-size="12">Eliminates silent "nothing written to disk" and "static spreadsheet without formulas" failures without inflating clean runs.</text>

  <!-- Arrows inside serve container -->
  <line x1="324" y1="210" x2="354" y2="210" stroke="#34d399" stroke-width="2" marker-end="url(#arrg)"/>
  <line x1="194" y1="266" x2="194" y2="292" stroke="#38bdf8" stroke-width="2" marker-end="url(#arr)"/>
  <line x1="491" y1="266" x2="491" y2="292" stroke="#38bdf8" stroke-width="2" marker-end="url(#arr)"/>

  <!-- Right column: Egress Proxy & Task Container -->
  <rect x="705" y="105" width="455" height="190" rx="14" fill="#1e293b" stroke="#f59e0b" stroke-width="2"/>
  <text x="729" y="138" fill="#fbbf24" font-size="16" font-weight="700">EGRESS PROXY → SPONSORED MODEL</text>
  <text x="729" y="168" fill="#f8fafc" font-size="14" font-weight="600">google-cloud/&lt;model_id&gt; (Stage 2 Proxy)</text>
  <text x="729" y="194" fill="#cbd5e1" font-size="13">• TLS SNI allowlist: model host only (no web search)</text>
  <text x="729" y="216" fill="#cbd5e1" font-size="13">• Key injected by evaluator (zero secrets in repo)</text>
  <text x="729" y="238" fill="#cbd5e1" font-size="13">• Cross-model tested: Gemini 3.5 Flash Lite, Gemini</text>
  <text x="729" y="258" fill="#cbd5e1" font-size="13">  Helium, DeepSeek-Flash via OpenAI Chat Completions</text>

  <rect x="705" y="335" width="455" height="210" rx="14" fill="#1e293b" stroke="#34d399" stroke-width="2"/>
  <text x="729" y="368" fill="#34d399" font-size="16" font-weight="700">ISOLATED TASK CONTAINER (No Internet)</text>
  <text x="729" y="398" fill="#f8fafc" font-size="14" font-weight="600">Project Files · Engineering Solvers · Local MCPs</text>
  <text x="729" y="424" fill="#cbd5e1" font-size="13">• Built-in tools: bash, read_file, write_file, edit_file</text>
  <text x="729" y="446" fill="#cbd5e1" font-size="13">• Task MCP servers: CAD, docs, spreadsheets, email</text>
  <text x="729" y="468" fill="#cbd5e1" font-size="13">• Deliverables: .ifc, .xlsx, .docx, .zip, .json, .md</text>
  <text x="729" y="490" fill="#cbd5e1" font-size="13">• Graded offline by checks + Claude Opus 5.5 rubric</text>

  <!-- External arrows -->
  <line x1="650" y1="200" x2="703" y2="200" stroke="#38bdf8" stroke-width="2.5" marker-end="url(#arr)" marker-start="url(#arr)"/>
  <line x1="650" y1="410" x2="703" y2="410" stroke="#34d399" stroke-width="2.5" marker-end="url(#arrg)" marker-start="url(#arrg)"/>
  <text x="676" y="188" fill="#7dd3fc" font-size="11" text-anchor="middle">HTTPS</text>
  <text x="676" y="398" fill="#6ee7b7" font-size="11" text-anchor="middle">WS</text>"""
  return _svg_wrap(1200, 580, body)


def build_score_vs_cost_svg(summary: dict | None, ple_results: dict | None) -> str:
  pairs = (summary or {}).get("pairs") or []
  # Also allow plotting 29-task ple eval/run.py results if provided
  extra_points = []
  if ple_results:
    tasks_obj = ple_results.get("tasks") or ple_results.get("results") or []
    if isinstance(tasks_obj, dict):
      for tid, tv in tasks_obj.items():
        if isinstance(tv, dict) and isinstance(tv.get("score"), (int, float)):
          extra_points.append((tid, float(tv["score"]), float(tv.get("cost_usd") or 0.0)))
    elif isinstance(tasks_obj, list):
      for tv in tasks_obj:
        if isinstance(tv, dict) and isinstance(tv.get("score"), (int, float)):
          extra_points.append((str(tv.get("task") or tv.get("id") or "?"), float(tv["score"]), float(tv.get("cost_usd") or 0.0)))

  W, H = 1200, 620
  px0, py0, pw, ph = 90, 105, 760, 420
  max_cost = 0.40
  for p in pairs:
    max_cost = max(max_cost, float(p.get("baseline_cost_proxy_usd") or 0) * 1.15, float(p.get("harness_cost_proxy_usd") or 0) * 1.15)
  for _, _, c in extra_points:
    max_cost = max(max_cost, c * 1.15)

  def sx(cost: float) -> float:
    return px0 + (min(max(cost, 0.0), max_cost) / max_cost) * pw

  def sy(score: float) -> float:
    return py0 + ph - min(max(score, 0.0), 1.0) * ph

  grid_lines = []
  for i in range(6):
    sc = i * 0.2
    y = sy(sc)
    grid_lines.append(f'<line x1="{px0}" y1="{y:.1f}" x2="{px0+pw}" y2="{y:.1f}" stroke="#1e293b" stroke-width="1"/>')
    grid_lines.append(f'<text x="{px0-12}" y="{y+4:.1f}" fill="#94a3b8" font-size="12" text-anchor="end">{sc:.1f}</text>')
  for i in range(5):
    co = max_cost * i / 4.0
    x = sx(co)
    grid_lines.append(f'<line x1="{x:.1f}" y1="{py0}" x2="{x:.1f}" y2="{py0+ph}" stroke="#1e293b" stroke-width="1"/>')
    grid_lines.append(f'<text x="{x:.1f}" y="{py0+ph+22}" fill="#94a3b8" font-size="12" text-anchor="middle">${co:.2f}</text>')

  plot_items = []
  legend_rows = []
  for idx, p in enumerate(pairs):
    bc = float(p.get("baseline_cost_proxy_usd") or 0.0)
    bs = float(p.get("baseline_score") or 0.0)
    vc = float(p.get("harness_cost_proxy_usd") or 0.0)
    vs = float(p.get("harness_score") or 0.0)
    x1, y1, x2, y2 = sx(bc), sy(bs), sx(vc), sy(vs)
    color = "#34d399" if vs >= bs and vc <= bc else ("#38bdf8" if vs > bs else "#f59e0b")
    plot_items.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{color}" stroke-width="2" stroke-dasharray="4,3"/>')
    plot_items.append(f'<circle cx="{x1:.1f}" cy="{y1:.1f}" r="6" fill="#0f172a" stroke="#94a3b8" stroke-width="2"/>')
    plot_items.append(f'<circle cx="{x2:.1f}" cy="{y2:.1f}" r="7" fill="{color}" stroke="#f8fafc" stroke-width="1.5"/>')
    short = p["task"].replace("-verification", "").replace("-validation-memo", "")[:22]
    plot_items.append(f'<text x="{x2+10:.1f}" y="{y2+4:.1f}" fill="#e2e8f0" font-size="11">{idx+1}. {_esc(short)}</text>')
    legend_rows.append(
        f'<text x="890" y="{175 + idx*32}" fill="#cbd5e1" font-size="12">'
        f'{idx+1}. {_esc(short[:18]):18s}</text>'
        f'<text x="1155" y="{175 + idx*32}" fill="{color}" font-size="12" text-anchor="end">'
        f'{bs:.2f}→{vs:.2f} (${bc:.2f}→${vc:.2f})</text>'
    )

  for tid, sc, co in extra_points[:29]:
    plot_items.append(f'<rect x="{sx(co)-4:.1f}" y="{sy(sc)-4:.1f}" width="8" height="8" fill="#c084fc" opacity="0.85"/>')

  agg = ((summary or {}).get("aggregates") or {}).get("eight_tasks_n1") or {}
  mean_note = (
      f"8-task dev mean: b0={agg.get('baseline_mean', 0.312):.3f} (${agg.get('baseline_cost_proxy_usd', 1.75):.2f}) "
      f"→ v1={agg.get('harness_mean', 0.326):.3f} (${agg.get('harness_cost_proxy_usd', 1.46):.2f}, {agg.get('cost_proxy_delta_pct', -16.6):+.1f}%)"
  )
  body = f"""
  <text x="48" y="46" fill="#f8fafc" font-size="24" font-weight="700">Figure 2. Score vs. Cost Proxy — Paired Baseline (b0) → Harness (v1)</text>
  <text x="48" y="72" fill="#94a3b8" font-size="14">{_esc(mean_note)} · Upper-left is better (higher score, lower cost).</text>
  <rect x="{px0}" y="{py0}" width="{pw}" height="{ph}" fill="#0b1220" stroke="#334155"/>
  {"".join(grid_lines)}
  {"".join(plot_items)}
  <text x="{px0 + pw/2:.1f}" y="{py0 + ph + 52}" fill="#cbd5e1" font-size="14" font-weight="600" text-anchor="middle">Hypothetical Cost Proxy per Task (USD, Free-Tier Actual Spend = $0)</text>
  <text x="28" y="{py0 + ph/2:.1f}" fill="#cbd5e1" font-size="14" font-weight="600" text-anchor="middle" transform="rotate(-90 28 {py0 + ph/2:.1f})">Normalized Task Score (0.0 – 1.0)</text>

  <rect x="874" y="105" width="296" height="420" rx="10" fill="#1e293b" stroke="#334155"/>
  <text x="890" y="135" fill="#f8fafc" font-size="14" font-weight="700">Paired Dev Tasks (n=1)</text>
  <text x="890" y="153" fill="#94a3b8" font-size="11">○ Baseline (b0)  →  ● Harness (v1)</text>
  {"".join(legend_rows)}
  <text x="890" y="468" fill="#34d399" font-size="12">● Green: score ≥ b0 &amp; cost ≤ b0</text>
  <text x="890" y="488" fill="#38bdf8" font-size="12">● Blue: score &gt; b0</text>
  <text x="890" y="508" fill="#f59e0b" font-size="12">● Amber: score &lt; b0 (variance)</text>"""
  return _svg_wrap(W, H, body)


def build_failure_breakdown_svg(
    summary: dict | None,
    gemini_pub: dict | None,
    deepseek_pub: dict | None,
) -> str:
  # Left panel: observed failure categories across dev + public ablations
  categories = [
      ("Missing deliverable / early stop (fixed by verify.py)", 4, "#34d399"),
      ("Call budget cap before VERIFY_EXTRA unlock (fixed PR #6)", 4, "#38bdf8"),
      ("Unexposed task MCP tools on 12 world tasks (fixed PR #6)", 12, "#a78bfa"),
      ("Static .xlsx without live <f> formulas (fixed PR #61)", 1, "#fbbf24"),
      ("MCP schema net vs. gross pressure mismatch (fixed PR #61)", 1, "#f97316"),
      ("Domain/CAD reasoning ceiling on small free model", 5, "#f43f5e"),
  ]
  max_v = max(v for _, v, _ in categories)
  left_bars = []
  for idx, (label, val, col) in enumerate(categories):
    y = 148 + idx * 64
    bw = (val / max_v) * 430.0
    left_bars.append(f'<text x="58" y="{y}" fill="#e2e8f0" font-size="13">{_esc(label)}</text>')
    left_bars.append(f'<rect x="58" y="{y+10}" width="440" height="22" rx="5" fill="#0b1220"/>')
    left_bars.append(f'<rect x="58" y="{y+10}" width="{bw:.1f}" height="22" rx="5" fill="{col}"/>')
    left_bars.append(f'<text x="{58+bw+10:.1f}" y="{y+26}" fill="#f8fafc" font-size="13" font-weight="700">{val}</text>')

  # Right panel: cross-model comparison table (16 public tasks + 8 dev tasks)
  g_arms = (gemini_pub or {}).get("arms") or {}
  d_arms = (deepseek_pub or {}).get("arms") or {}
  rows = [
      ("Gemini 3.5 Flash Lite (8 dev, b0)", "0.312", "—", "$1.748", "#94a3b8"),
      ("Gemini 3.5 Flash Lite (8 dev, v1)", "0.326", "-16.6% $", "$1.457", "#34d399"),
      (
          "Gemini 3.5 Flash Lite (16 pub, b0)",
          f"{(g_arms.get('b0') or {}).get('mean_score', 0.993):.3f}",
          f"{(g_arms.get('b0') or {}).get('total_calls', 181)} calls",
          f"${(g_arms.get('b0') or {}).get('total_cost_usd', 0.695):.3f}",
          "#94a3b8",
      ),
      (
          "Gemini 3.5 Flash Lite (16 pub, v1*)",
          f"{(g_arms.get('v1') or {}).get('mean_score', 0.976):.3f}→1.000",
          f"{(g_arms.get('v1') or {}).get('total_calls', 198)} calls",
          f"${(g_arms.get('v1') or {}).get('total_cost_usd', 0.562):.3f}",
          "#38bdf8",
      ),
      (
          "DeepSeek-Flash (16 pub, b0)",
          f"{(d_arms.get('b0') or {}).get('mean_score', 1.000):.3f}",
          f"{(d_arms.get('b0') or {}).get('total_calls', 113)} calls",
          f"${(d_arms.get('b0') or {}).get('total_cost_usd', 0.287):.3f}",
          "#94a3b8",
      ),
      (
          "DeepSeek-Flash (16 pub, v1)",
          f"{(d_arms.get('v1') or {}).get('mean_score', 1.000):.3f}",
          f"{(d_arms.get('v1') or {}).get('total_calls', 137)} calls",
          f"${(d_arms.get('v1') or {}).get('total_cost_usd', 0.320):.3f}",
          "#34d399",
      ),
  ]
  right_rows = []
  for idx, (name, sc, calls, cost, col) in enumerate(rows):
    y = 195 + idx * 54
    right_rows.append(f'<rect x="616" y="{y-24}" width="534" height="42" rx="8" fill="#0b1220" stroke="#334155"/>')
    right_rows.append(f'<text x="632" y="{y+2}" fill="#e2e8f0" font-size="13">{_esc(name)}</text>')
    right_rows.append(f'<text x="955" y="{y+2}" fill="{col}" font-size="13" font-weight="700" text-anchor="end">{_esc(sc)}</text>')
    right_rows.append(f'<text x="1050" y="{y+2}" fill="#cbd5e1" font-size="12" text-anchor="end">{_esc(calls)}</text>')
    right_rows.append(f'<text x="1136" y="{y+2}" fill="#fbbf24" font-size="12" text-anchor="end">{_esc(cost)}</text>')

  body = f"""
  <text x="48" y="46" fill="#f8fafc" font-size="24" font-weight="700">Figure 3. Failure Breakdown &amp; Cross-Model Ablation Summary</text>
  <text x="48" y="72" fill="#94a3b8" font-size="14">Every harness patch maps to a measured failure mode; *PR #61 fixed footing-mini (0.667→1.000) &amp; fire-sprinkler-nfpa13 (0.941→1.000).</text>

  <rect x="40" y="96" width="535" height="465" rx="12" fill="#1e293b" stroke="#334155"/>
  <text x="58" y="124" fill="#7dd3fc" font-size="15" font-weight="700">A. Root-Cause Failure Breakdown (Count of Tasks Affected)</text>
  {"".join(left_bars)}

  <rect x="598" y="96" width="568" height="465" rx="12" fill="#1e293b" stroke="#334155"/>
  <text x="616" y="124" fill="#34d399" font-size="15" font-weight="700">B. Cross-Model Generalizability (Gemini vs. DeepSeek)</text>
  <text x="632" y="156" fill="#94a3b8" font-size="12" font-weight="600">Configuration</text>
  <text x="955" y="156" fill="#94a3b8" font-size="12" font-weight="600" text-anchor="end">Score</text>
  <text x="1050" y="156" fill="#94a3b8" font-size="12" font-weight="600" text-anchor="end">Calls / Δ</text>
  <text x="1136" y="156" fill="#94a3b8" font-size="12" font-weight="600" text-anchor="end">Proxy $</text>
  {"".join(right_rows)}
  <text x="616" y="534" fill="#94a3b8" font-size="12">Note: Re-run with --ple-results &lt;ple/runs/.../results.json&gt; after full 29-task dev run.</text>"""
  return _svg_wrap(1200, 590, body)


def generate_all(
    out_dir: Path,
    summary_path: Path = ROOT / "results" / "summary.json",
    gemini_pub_path: Path = ROOT / "runs" / "paired_all16_gemini_3_5_flash_lite.json",
    deepseek_pub_path: Path = ROOT / "runs" / "paired_all16_report.json",
    ple_results_path: Path | None = None,
) -> list[Path]:
  out_dir.mkdir(parents=True, exist_ok=True)
  summary = _load_json(summary_path)
  gemini_pub = _load_json(gemini_pub_path)
  deepseek_pub = _load_json(deepseek_pub_path)
  ple_results = _load_json(ple_results_path) if ple_results_path else None

  outputs = {
      "fig0_cover.svg": build_cover_svg(summary),
      "fig1_architecture.svg": build_architecture_svg(),
      "fig2_score_vs_cost.svg": build_score_vs_cost_svg(summary, ple_results),
      "fig3_failure_breakdown.svg": build_failure_breakdown_svg(summary, gemini_pub, deepseek_pub),
  }
  written = []
  for name, content in outputs.items():
    p = out_dir / name
    p.write_text(content, encoding="utf-8")
    written.append(p)
  return written


def main(argv=None) -> int:
  ap = argparse.ArgumentParser(description=__doc__)
  ap.add_argument("--out-dir", default=str(ROOT / "runs" / "writeup_figures"))
  ap.add_argument("--summary", default=str(ROOT / "results" / "summary.json"))
  ap.add_argument("--gemini-public", default=str(ROOT / "runs" / "paired_all16_gemini_3_5_flash_lite.json"))
  ap.add_argument("--deepseek-public", default=str(ROOT / "runs" / "paired_all16_report.json"))
  ap.add_argument("--ple-results", default="", help="Optional path to ple eval/run.py results.json")
  args = ap.parse_args(argv)
  files = generate_all(
      out_dir=Path(args.out_dir),
      summary_path=Path(args.summary),
      gemini_pub_path=Path(args.gemini_public),
      deepseek_pub_path=Path(args.deepseek_public),
      ple_results_path=Path(args.ple_results) if args.ple_results else None,
  )
  for f in files:
    print(f"[figures] wrote {f} ({f.stat().st_size} bytes)")
  return 0


if __name__ == "__main__":
  sys.exit(main())
