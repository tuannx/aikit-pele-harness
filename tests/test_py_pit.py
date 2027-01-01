# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Unit tests for tools/py_pit.py AST mutation engine and K-run stability classifier."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import py_pit  # noqa: E402


class PyPitTests(unittest.TestCase):

  def test_k_run_classifier(self):
    self.assertEqual(py_pit.classify_k_runs(["KILLED", "KILLED"]), "KILLED_CONFIRMED")
    self.assertEqual(py_pit.classify_k_runs(["TIMEOUT", "TIMEOUT"]), "KILLED_CONFIRMED")
    self.assertEqual(py_pit.classify_k_runs(["SURVIVED", "SURVIVED"]), "SURVIVED_CONFIRMED")
    self.assertEqual(py_pit.classify_k_runs(["KILLED", "SURVIVED"]), "FLAKY_SUSPECT")
    self.assertEqual(py_pit.classify_k_runs([]), "UNKNOWN")

  def test_mutation_run_achieves_high_score_on_mini_module(self):
    with tempfile.TemporaryDirectory() as d:
      repo = Path(d)
      (repo / "calc.py").write_text(
          '"""doc."""\ndef clamp_pos(x, hi):\n  if x < 0:\n    return 0\n  if x > hi:\n    return hi\n  return x + 1\n',
          encoding="utf-8",
      )
      (repo / "test_calc.py").write_text(
          "import unittest, calc\n"
          "class T(unittest.TestCase):\n"
          "  def test_all(self):\n"
          "    self.assertEqual(calc.clamp_pos(-1, 5), 0)\n"
          "    self.assertEqual(calc.clamp_pos(0, 5), 1)\n"
          "    self.assertEqual(calc.clamp_pos(5, 5), 6)\n"
          "    self.assertEqual(calc.clamp_pos(6, 5), 5)\n"
          "if __name__ == '__main__': unittest.main()\n",
          encoding="utf-8",
      )
      report = py_pit.run_mutation_suite(
          repo_root=repo,
          target_rel="calc.py",
          test_cmd=f"{sys.executable} -m unittest test_calc.py",
          jobs=2,
          k_runs=2,
      )
      self.assertEqual(report["verdict"], "pass")
      self.assertEqual(report["baseline_status"], "PASS")
      self.assertGreater(report["total"], 4)
      self.assertEqual(report["score_bps"], 10000, report)
      md = py_pit.format_markdown(report)
      self.assertIn("10000 bps", md)

  def test_timeout_kills_entire_process_group(self):
    import os
    import time
    with tempfile.TemporaryDirectory() as td:
      pid_file = Path(td) / "child.pid"
      cmd = f"{sys.executable} -c \"import os, time; open('{pid_file}', 'w').write(str(os.getpid())); time.sleep(30)\""
      status = py_pit._run_test_cmd(Path(td), cmd, timeout_sec=0.6)
      self.assertEqual(status, "TIMEOUT")
      if pid_file.is_file():
        child_pid = int(pid_file.read_text().strip())
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
          os.kill(child_pid, 0)

  def test_py_pit_worker_isolation_kruns_and_block_report_table(self):
    """Table-style killers for the surviving tools/py_pit.py mutants:
    - _copy_repo_for_worker dirs_exist_ok=True (L162): copying INTO an existing
      destination dir must merge instead of raising FileExistsError, while the
      ignore patterns still drop .git / *.pyc;
    - _run_test_cmd start_new_session=True (L172): the child must own its own
      session AND process group, never the test runner's;
    - run_mutation_suite k_runs default 1 (L211): a default run reports k_runs=1
      and exactly one run per mutant;
    - block path counters (L241 killed, L242 timeout) stay 0 with survived==total.
    """
    with tempfile.TemporaryDirectory() as td:
      td_p = Path(td)
      # --- L162: pre-existing destination dir must be merged into ---
      repo = td_p / "src"
      (repo / ".git").mkdir(parents=True)
      (repo / ".git" / "HEAD").write_text("ref: x\n", encoding="utf-8")
      (repo / "keep.py").write_text("A = 1\n", encoding="utf-8")
      (repo / "junk.pyc").write_bytes(b"junk")
      dest = td_p / "dest"
      (dest / "pre").mkdir(parents=True)
      py_pit._copy_repo_for_worker(repo, dest)
      self.assertEqual((dest / "keep.py").read_text(encoding="utf-8"), "A = 1\n")
      self.assertTrue((dest / "pre").is_dir(), "existing dest dir kept (dirs_exist_ok=True)")
      self.assertFalse((dest / ".git").exists(), ".git must be ignored")
      self.assertFalse((dest / "junk.pyc").exists(), "*.pyc must be ignored")
      # --- L172: child runs in a brand new session / process group ---
      probe = td_p / "probe.txt"
      script = td_p / "probe.py"
      script.write_text(
          "import os, sys\n"
          "open(sys.argv[1], 'w').write('%d %d' % (os.getsid(0), os.getpgrp()))\n",
          encoding="utf-8",
      )
      cmd = f"{sys.executable} '{script}' '{probe}'"
      self.assertEqual(py_pit._run_test_cmd(td_p, cmd, timeout_sec=30), "SURVIVED")
      sid, pgrp = (int(x) for x in probe.read_text(encoding="utf-8").split())
      self.assertEqual(sid, pgrp, "new session => sid == pgrp")
      self.assertNotEqual(pgrp, os.getpgrp(), "child must not share the runner's pgroup")
      # --- L211 k_runs default, plus L241/L242 block-path counters ---
      calc = td_p / "calc.py"
      calc.write_text("def f(x):\n  return x + 1\n", encoding="utf-8")
      test_calc = td_p / "test_calc.py"
      head = "import unittest, calc\nclass T(unittest.TestCase):\n"
      tail = "if __name__ == '__main__': unittest.main()\n"
      test_cmd = f"{sys.executable} -m unittest test_calc.py"
      test_calc.write_text(head + "  def test_ok(self):\n    self.assertEqual(calc.f(1), 2)\n" + tail,
                          encoding="utf-8")
      ok = py_pit.run_mutation_suite(td_p, "calc.py", test_cmd, jobs=2)
      self.assertEqual(ok["verdict"], "pass", ok)
      self.assertEqual(ok["k_runs"], 1, "default k_runs must be 1, not 0")
      self.assertTrue(ok["mutants"] and all(len(m["runs"]) == 1 for m in ok["mutants"]), ok["mutants"])
      test_calc.write_text(head + "  def test_bad(self):\n    self.assertEqual(calc.f(1), 3)\n" + tail,
                          encoding="utf-8")
      blk = py_pit.run_mutation_suite(td_p, "calc.py", test_cmd, jobs=2)
      self.assertEqual(blk["verdict"], "block", blk)
      self.assertNotEqual(blk["baseline_status"], "PASS", blk)
      self.assertEqual((blk["killed"], blk["timeout"], blk["flaky"]), (0, 0, 0), blk)
      self.assertEqual(blk["survived"], blk["total"], blk)
      self.assertEqual(blk["score_bps"], 0, blk)
      self.assertEqual(blk["mutants"], [], blk)

  def test_main_requires_target_and_jobs_zero_clamps_to_one_worker(self):
    """Killers for the surviving tools/py_pit.py mutants:
    - main --target required=True (L377): omitting --target (or its value) must be
      an argparse usage error (SystemExit 2) and must never reach run_mutation_suite;
      passing --target must be accepted;
    - run_mutation_suite worker_count max(1, ...) (L302): jobs <= 0 must clamp to one
      worker, never zero workers (which would silently report 0 mutants / 10000 bps).
    """
    import io

    with tempfile.TemporaryDirectory() as td:
      td_p = Path(td)
      # --- L377: --target is mandatory and argparse exits 2 before any run ---
      with mock.patch.object(py_pit, "run_mutation_suite", side_effect=AssertionError("must not run")):
        for argv in (
            ["--repo", str(td_p), "--test-cmd", "true"],
            ["--repo", str(td_p), "--test-cmd", "true", "--target"],
        ):
          err = io.StringIO()
          with mock.patch("sys.stderr", err), self.assertRaises(SystemExit) as ctx:
            py_pit.main(argv)
          self.assertEqual(ctx.exception.code, 2, argv)
          self.assertIn("--target", err.getvalue(), argv)
      # positive control: --target accepted, min-score gate honoured
      fake = {
          "target": "calc.py", "verdict": "pass", "baseline_status": "PASS",
          "score_bps": 10000, "score_pct": 100.0, "total": 1, "killed": 1,
          "timeout": 0, "survived": 0, "flaky": 0, "elapsed_s": 0.0,
      }
      with mock.patch.object(py_pit, "run_mutation_suite", return_value=fake) as m, \
          mock.patch("sys.stdout", io.StringIO()):
        rc = py_pit.main(["--repo", str(td_p), "--target", "calc.py", "--test-cmd", "true"])
      self.assertEqual(rc, 0)
      self.assertEqual(m.call_args.kwargs["target_rel"], "calc.py")
      # --- L302: jobs <= 0 still evaluates every mutant ---
      repo = td_p / "repo"
      repo.mkdir()
      (repo / "calc.py").write_text("def f(x):\n  return x + 1\n", encoding="utf-8")
      (repo / "test_calc.py").write_text(
          "import unittest, calc\n"
          "class T(unittest.TestCase):\n"
          "  def test_ok(self):\n"
          "    self.assertEqual(calc.f(1), 2)\n"
          "if __name__ == '__main__': unittest.main()\n",
          encoding="utf-8",
      )
      cmd = f"{sys.executable} -m unittest test_calc.py"
      for jobs in (0, -3):
        rep = py_pit.run_mutation_suite(repo, "calc.py", cmd, jobs=jobs)
        self.assertGreater(rep["total"], 0, jobs)
        self.assertEqual(len(rep["mutants"]), rep["total"], jobs)
        self.assertTrue(all(m["status"] == "KILLED" for m in rep["mutants"]), (jobs, rep["mutants"]))
        self.assertEqual(rep["score_bps"], 10000, jobs)

  def test_vitals_monitor_etime_and_runaway_classification(self):
    import vitals_monitor  # noqa: E402
    self.assertEqual(vitals_monitor.parse_etime_seconds("01:30"), 90)
    self.assertEqual(vitals_monitor.parse_etime_seconds("01:02:03"), 3723)
    self.assertEqual(vitals_monitor.parse_etime_seconds("2-00:00:10"), 172810)
    # Loop controller itself must NEVER be classified as runaway
    self.assertIsNone(vitals_monitor.classify_runaway({
        "pid": 100, "ppid": 1, "pgid": 100, "cpu_pct": 95.0, "etime_s": 600,
        "cmd": "/repo/.venv/bin/python /repo/tools/pele_improve_loop.py",
    }))
    # Orphan py-pit worker (ppid=1) -> kill immediately
    why_orphan = vitals_monitor.classify_runaway({
        "pid": 200, "ppid": 1, "pgid": 200, "cpu_pct": 95.0, "etime_s": 5,
        "cmd": "python /tmp/py-pit-w-abc/repo/run_local.py",
    })
    self.assertIsNotNone(why_orphan)
    self.assertIn("orphan", why_orphan)
    # High-CPU long-running unittest worker -> kill
    why_cpu = vitals_monitor.classify_runaway({
        "pid": 201, "ppid": 100, "pgid": 201, "cpu_pct": 94.5, "etime_s": 50,
        "cmd": "/aikit-pele-harness/.venv/bin/python -m unittest tests/test_auto_improve_and_gates.py",
    })
    self.assertIsNotNone(why_cpu)
    # Normal short unittest worker -> safe
    self.assertIsNone(vitals_monitor.classify_runaway({
        "pid": 202, "ppid": 100, "pgid": 202, "cpu_pct": 68.0, "etime_s": 5,
        "cmd": "/aikit-pele-harness/.venv/bin/python -m unittest tests/test_auto_improve_and_gates.py",
    }))

  def test_vitals_monitor_parse_etime_edge_table(self):
    import vitals_monitor  # noqa: E402
    f = vitals_monitor.parse_etime_seconds
    # Compact edge table pinning every branch of parse_etime_seconds:
    # - blank/None -> 0 (not 1),
    # - unparseable day prefix ('X-') falls back to days=0 (not 1),
    # - unparseable minute/second segment ('aa:bb') -> 0 (not 1),
    # - single-field 'ss' -> days*86400 + ss with Add (not Sub),
    # - 'mm:ss' with nonzero days uses true Multiply (not Divide) on BOTH
    #   days*86400 and mm*60,
    # - 'hh:mm:ss' with a 1-slot guard stays an == comparison (not !=).
    table = [
        ("", 0),
        ("   ", 0),
        (None, 0),
        ("X-00:00:10", 10),
        ("aa:bb", 0),
        ("45", 45),
        ("2-30", 172830),
        ("1-05:30", 86730),
        ("2-00:30", 172830),
        ("1-02:03:04", 93784),
        ("00:00", 0),
        ("-", 0),
        ("1-", 0),
        ("::", 0),
    ]
    for raw, expected in table:
      self.assertEqual(f(raw), expected, raw)
      self.assertIs(type(f(raw)), int, raw)

  def test_vitals_monitor_parse_ps_lines_table(self):
    """Table-driven killers for parse_ps_lines: 7-field width rule, pid/ppid field
    indices, self/monitor skip, keyword filter and bad-row skip."""
    import vitals_monitor  # noqa: E402
    me = os.getpid()
    header = "PID PPID PGID %CPU RSS ETIME COMMAND"
    valid = " 101  1  101  0.5  2048  00:05  /repo/aikit-pele-harness/run_local.py"
    rows = vitals_monitor.parse_ps_lines([
        "",
        "   ",
        header,
        valid,
        " 102  1  102  0.5  2048  00:05  /bin/sleep 30",  # outside keyword filter
        " 103  1  103  0.5",  # too few fields
        " x 1 1 0.5 1024 00:01 /repo/aikit-pele-harness/run.py",  # non-int pid
        f" {me} 1 {me} 1.0 1024 00:05 /repo/aikit-pele-harness/run_local.py",  # self pid
        " 104 1 104 1.0 1024 00:05 /repo/aikit-pele-harness/vitals_monitor.py",  # monitor itself
    ])
    self.assertEqual(rows, [{
        "pid": 101,
        "ppid": 1,
        "pgid": 101,
        "cpu_pct": 0.5,
        "rss_mb": 2.0,
        "etime_s": 5,
        "cmd": "/repo/aikit-pele-harness/run_local.py",
    }])
    self.assertNotIn(me, [r["pid"] for r in rows])

  def test_vitals_monitor_classify_runaway_mutant_killers(self):
    """Table-driven killers pinning classify_runaway defaults, guard precedence,
    conjunction scope and the >= runaway boundary."""
    import vitals_monitor  # noqa: E402
    cr = vitals_monitor.classify_runaway
    # Missing ppid defaults to 0, and missing etime_s defaults to 0 (never 1):
    # a healthy py-pit child must not be misread as an orphan/runaway.
    self.assertIsNone(cr({"cmd": "python /tmp/py-pit-w-abc/repo/run_local.py",
                          "ppid": 2, "etime_s": 5, "cpu_pct": 0.0}))
    self.assertIsNone(cr({"cmd": "python /tmp/py-pit-w-abc/repo/run_local.py",
                          "etime_s": 5, "cpu_pct": 0.0}))
    self.assertIsNone(cr({"cmd": "python /tmp/py-pit-w-abc/repo/run_local.py",
                          "ppid": 2, "cpu_pct": 0.0},
                         max_pit_worker_s=1, max_cpu_pct=99.0, max_high_cpu_s=0))
    # Loop-controller guard needs EITHER name and outranks every other branch.
    for ctrl in ("run-pele-improve-loop.sh", "pele_improve_loop.py"):
      self.assertIsNone(cr({"pid": 1, "ppid": 1, "pgid": 1, "cpu_pct": 99.0, "etime_s": 9999,
                            "cmd": f"/repo/tools/{ctrl} py-pit-w-abc"}, max_harness_s=1))
    # py-pit/unittest match needs the conjunction, not either substring alone.
    self.assertIsNone(cr({"ppid": 1, "cpu_pct": 99.0, "etime_s": 9999,
                          "cmd": "python -m unittest tests/test_x.py"}))
    self.assertIsNone(cr({"ppid": 1, "cpu_pct": 99.0, "etime_s": 9999,
                          "cmd": "/repo/aikit-pele-harness/run_local.py"}))
    # etime_s == max_pit_worker_s is already runaway (>= boundary, not >).
    base = {"ppid": 2, "cpu_pct": 0.0, "cmd": "python /tmp/py-pit-w-abc/repo/run_local.py"}
    self.assertIsNone(cr({**base, "etime_s": 89}))
    why = cr({**base, "etime_s": 90})
    self.assertIsNotNone(why)
    self.assertIn("runaway", why)

  def test_vitals_monitor_prune_stale_pit_dirs_edge_cases(self):
    """Symlinked py-pit-w-* entries are never followed/counted and a dir only
    counts as pruned once it is really gone."""
    import time
    import vitals_monitor  # noqa: E402
    old_tmp = tempfile.tempdir
    with tempfile.TemporaryDirectory() as td:
      td_p = Path(td)
      stale = td_p / "py-pit-w-stale"
      fresh = td_p / "py-pit-w-fresh"
      target = td_p / "target"
      link = td_p / "py-pit-w-link"
      for d in (stale, fresh, target):
        d.mkdir()
      old = time.time() - 7200
      os.utime(stale, (old, old))
      os.utime(target, (old, old))
      os.symlink(str(target), str(link))
      try:
        tempfile.tempdir = td
        self.assertEqual(vitals_monitor.prune_stale_pit_dirs(max_age_s=1800, dry_run=True), 1)
        self.assertTrue(stale.is_dir() and target.is_dir())
        self.assertEqual(vitals_monitor.prune_stale_pit_dirs(max_age_s=1800, dry_run=False), 1)
        self.assertFalse(stale.exists())
        self.assertTrue(fresh.is_dir())
        self.assertTrue(target.is_dir())
        self.assertTrue(link.is_symlink())
      finally:
        tempfile.tempdir = old_tmp

  def test_pele_deliverables_pit_triage_and_paired_summary(self):
    import zipfile
    import pele_deliverables  # noqa: E402
    import pit_triage  # noqa: E402
    import run_paired_bench  # noqa: E402

    with tempfile.TemporaryDirectory() as td:
      td_p = Path(td)
      xlsx = pele_deliverables.write_xlsx(
          td_p / "out.xlsx",
          {"Summary": [["Item", "Value"], ["A", 10.5], ["Total", {"f": "SUM(B2:B2)", "v": 10.5}]]},
      )
      with zipfile.ZipFile(xlsx) as zf:
        xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        self.assertIn("<f>SUM(B2:B2)</f><v>10.5</v>", xml)
      jp = pele_deliverables.write_json_checked(td_p / "results.json", {"a": 1.0}, required_keys=["a"])
      with self.assertRaises(ValueError):
        pele_deliverables.write_json_checked(td_p / "bad.json", {"a": float("nan")})
      zp = pele_deliverables.write_zip_checked(td_p / "sub.zip", {"results.json": jp})
      with zipfile.ZipFile(zp) as zf:
        self.assertIn("results.json", zf.namelist())

      ctx = pit_triage.build_survivor_context(
          ROOT, "verify.py", [{"line": 20, "kind": "compare", "description": "< -> <="}], limit=2, radius=2,
      )
      self.assertIn("verify.py:20", ctx)
      self.assertIn(">", ctx)

      rep = run_paired_bench.summarize_paired(
          [
              {"arm": "b0", "task": "t1", "score": 1.0, "calls": 10, "cost_usd": 0.02},
              {"arm": "v1", "task": "t1", "score": 1.0, "calls": 5, "cost_usd": 0.01},
          ],
          ("t1",),
      )
      self.assertTrue(rep["delta_v1_minus_b0"]["cost_le_baseline"])
      self.assertEqual(rep["delta_v1_minus_b0"]["calls_delta"], -5)

  def test_pele_deliverables_col_letter_and_render_cell_table(self):
    import pele_deliverables  # noqa: E402
    for idx, expected in ((1, "A"), (2, "B"), (26, "Z"), (27, "AA"), (52, "AZ"), (703, "AAA")):
      self.assertEqual(pele_deliverables._col_letter(idx), expected, idx)
    for bad in (0, -1):
      with self.assertRaises(ValueError):
        pele_deliverables._col_letter(bad)
    # Boolean cached formula value and plain boolean cell both serialize true as 1.
    self.assertEqual(
        pele_deliverables._render_cell("B1", {"f": "A1>0", "v": True}),
        '<c r="B1" t="b"><f>A1&gt;0</f><v>1</v></c>',
    )
    self.assertEqual(
        pele_deliverables._render_cell("B2", False),
        '<c r="B2" t="b"><v>0</v></c>',
    )
    self.assertEqual(
        pele_deliverables._render_cell("B3", True),
        '<c r="B3" t="b"><v>1</v></c>',
    )

  def test_pele_deliverables_render_cell_edge_table(self):
    import pele_deliverables  # noqa: E402
    cell = pele_deliverables._render_cell
    cases = [
        # cached False must serialize as 0 (not 1)
        ("C1", {"f": "A1>B1", "v": False}, '<c r="C1" t="b"><f>A1&gt;B1</f><v>0</v></c>'),
        ("C2", {"f": "SUM(A1:A2)", "v": 2}, '<c r="C2"><f>SUM(A1:A2)</f><v>2.0</v></c>'),
        ("C3", {"f": "A1&B1", "v": "x"}, '<c r="C3" t="str"><f>A1&amp;B1</f><v>x</v></c>'),
        ("C4", {"f": "NOW()"}, '<c r="C4"><f>NOW()</f></c>'),
        # "=" prefix is stripped exactly once from plain formula strings
        ("D1", "=SUM(A1:A2)", '<c r="D1"><f>SUM(A1:A2)</f></c>'),
        ("D2", "plain", '<c r="D2" t="inlineStr"><is><t>plain</t></is></c>'),
        ("D3", None, '<c r="D3" t="inlineStr"><is><t></t></is></c>'),
        # non-str, non-bool, non-formula values fall through to inlineStr
        ("D4", {"v": 5}, '<c r="D4" t="inlineStr"><is><t>{\'v\': 5}</t></is></c>'),
        # tab survives, illegal XML 1.0 control char is stripped
        ("D5", "a\tb\x01c", '<c r="D5" t="inlineStr"><is><t>a\tbc</t></is></c>'),
    ]
    for ref, val, expected in cases:
      self.assertEqual(cell(ref, val), expected, (ref, val))
    for bad in (float("nan"), float("inf")):
      with self.assertRaises(ValueError):
        cell("E1", {"f": "A1*2", "v": bad})
      with self.assertRaises(ValueError):
        cell("E2", bad)

  def test_pele_deliverables_xlsx_write_edges(self):
    import xml.etree.ElementTree as ET
    import zipfile
    import pele_deliverables  # noqa: E402
    with tempfile.TemporaryDirectory() as td:
      td_p = Path(td)
      sheets = {
          "Summary": [["Item", 1], [None, None], ["=A1", {"f": "SUM(B1:B2)", "v": False}]],
          "": [["x"]],
      }
      path = td_p / "nested" / "book.xlsx"
      pele_deliverables.write_xlsx(path, sheets)
      # rewriting over an existing workbook/parent dir must stay idempotent
      pele_deliverables.write_xlsx(path, sheets)
      with zipfile.ZipFile(path) as zf:
        s1 = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        s2 = zf.read("xl/worksheets/sheet2.xml").decode("utf-8")
        wb = zf.read("xl/workbook.xml").decode("utf-8")
      self.assertIn(
          '<row r="1"><c r="A1" t="inlineStr"><is><t>Item</t></is></c>'
          '<c r="B1"><v>1.0</v></c></row>',
          s1,
      )
      self.assertIn(
          '<row r="3"><c r="A3"><f>A1</f></c>'
          '<c r="B3" t="b"><f>SUM(B1:B2)</f><v>0</v></c></row>',
          s1,
      )
      self.assertNotIn('<row r="0"', s1)
      self.assertIn('<row r="1"><c r="A1" t="inlineStr"><is><t>x</t></is></c></row>', s2)
      self.assertIn('<sheet name="Summary" sheetId="1" r:id="rId1"/>', wb)
      self.assertIn('<sheet name="Sheet2" sheetId="2" r:id="rId2"/>', wb)
      ET.fromstring(wb)
      ET.fromstring(s1)
      # a '"' in a sheet name must be escaped in the XML attribute
      quoted = td_p / "quoted.xlsx"
      pele_deliverables.write_xlsx(quoted, {'A"B': [["x"]]})
      with zipfile.ZipFile(quoted) as zf:
        qwb = zf.read("xl/workbook.xml").decode("utf-8")
      self.assertIn('<sheet name="A&quot;B" sheetId="1" r:id="rId1"/>', qwb)
      self.assertEqual(ET.fromstring(qwb).findall(".//{*}sheet")[0].get("name"), 'A"B')
      with self.assertRaises(ValueError):
        pele_deliverables.write_xlsx(td_p / "empty.xlsx", {})

  def test_pele_deliverables_nested_parents_zip_members_and_cli_required(self):
    import contextlib
    import io
    import pele_deliverables  # noqa: E402
    with tempfile.TemporaryDirectory() as td:
      td_p = Path(td)
      # parents=True: two missing directory levels must be created by every writer.
      deep_x = td_p / "a" / "b" / "book.xlsx"
      pele_deliverables.write_xlsx(deep_x, {"S": [["x"]]})
      self.assertTrue(deep_x.is_file())
      deep_j = td_p / "c" / "d" / "results.json"
      pele_deliverables.write_json_checked(deep_j, {"a": 1})
      self.assertTrue(deep_j.is_file())
      deep_z = td_p / "e" / "f" / "out.zip"
      pele_deliverables.write_zip_checked(deep_z, {"r.json": deep_j})
      self.assertTrue(deep_z.is_file())
      # Zip member validation: BOTH a missing file and an empty file raise ValueError.
      empty = td_p / "empty.txt"
      empty.write_text("", encoding="utf-8")
      for bad in (td_p / "missing.txt", empty):
        with self.assertRaises(ValueError):
          pele_deliverables.write_zip_checked(td_p / "bad.zip", {"m": bad})
      # CLI contract: subcommand, --spec and --out are all required (SystemExit <=> required).
      for argv in (
          [],
          ["xlsx"],
          ["xlsx", "--out", str(td_p / "o.xlsx")],
          ["xlsx", "--spec", str(deep_j)],
          ["zip"],
          ["zip", "--out", str(td_p / "o.zip")],
          ["zip", str(deep_j)],
      ):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
          pele_deliverables.main(argv)
      # Round-trip sanity: valid invocations exit 0 and write their outputs.
      spec = td_p / "spec.json"
      spec.write_text('{"S": [["x", 1]]}', encoding="utf-8")
      out_x2 = td_p / "cli2.xlsx"
      self.assertEqual(pele_deliverables.main(["xlsx", "--spec", str(spec), "--out", str(out_x2)]), 0)
      self.assertTrue(out_x2.is_file())
      out_z = td_p / "cli.zip"
      self.assertEqual(pele_deliverables.main(["zip", "--out", str(out_z), str(deep_j)]), 0)
      self.assertTrue(out_z.is_file())
      # Unknown subcommand (unreachable via real argparse) must fail closed with exit code 1.
      import argparse
      from unittest import mock
      with mock.patch.object(
          argparse.ArgumentParser, "parse_args",
          return_value=argparse.Namespace(cmd="other", spec=None, out=None, files=[])):
        self.assertEqual(pele_deliverables.main([]), 1)

  def test_module_import_pins_tools_dir_at_sys_path_index_zero(self):
    import subprocess
    tools_dir = os.path.realpath(os.path.join(ROOT, "tools"))
    target = os.path.join(tools_dir, "py_pit.py")
    probe = (
        "import importlib.util, sys;"
        "spec = importlib.util.spec_from_file_location('py_pit_probe', r'%s');"
        "mod = importlib.util.module_from_spec(spec);"
        "sys.modules['py_pit_probe'] = mod;"
        "spec.loader.exec_module(mod);"
        "print(sys.path[0]);"
        "print(mod.proc_tree.__name__)"
    ) % target
    proc = subprocess.run(
        [sys.executable, "-I", "-c", probe],
        capture_output=True, text=True, timeout=60, check=False,
    )
    self.assertEqual(proc.returncode, 0, proc.stderr)
    lines = proc.stdout.strip().splitlines()
    self.assertEqual(lines[0], tools_dir)
    self.assertEqual(lines[1], "proc_tree")

  def test_run_paired_bench_provider_table_and_python_bin(self):
    import run_paired_bench  # noqa: E402
    # Table pins every branch: explicit provider, provider=="auto"/empty falling
    # through, Or->And on `(model or "")`, and In->NotIn on both model checks.
    table = [
        ("openai", "gemini-2.5", "openai"),
        ("gemini", "gpt-4o", "gemini"),
        ("auto", "gemini-2.5-flash", "gemini"),
        ("", "Gemini Pro", "gemini"),
        ("auto", "deepseek-chat", "deepseek"),
        ("", "DeepSeek-V3", "deepseek"),
        ("auto", "gpt-4o-mini", "auto"),
        ("auto", "", "auto"),
    ]
    for provider, model, expected in table:
      self.assertEqual(run_paired_bench._infer_provider(provider, model), expected, (provider, model))
    # _python_bin must resolve the venv interpreter path via true directory joins
    # (a Div->Mult mutation raises TypeError on Path * str).
    root = Path(run_paired_bench.ROOT)
    venv_py = root / ".venv" / "bin" / "python"
    expected_py = str(venv_py) if venv_py.is_file() else sys.executable
    self.assertEqual(run_paired_bench._python_bin(), expected_py)
    self.assertEqual(run_paired_bench._default_min_interval("gemini"), "4.5")
    self.assertEqual(run_paired_bench._default_min_interval("auto"), "0.2")

  def test_run_paired_bench_run_one_command_and_env_table(self):
    import json
    import subprocess
    from unittest import mock
    import run_paired_bench  # noqa: E402
    root = Path(run_paired_bench.ROOT)
    # Each row drives _run_one end-to-end with a stubbed subprocess.run and pins:
    # - `arm == "b0"` picks --no-verify vs the pele-calc --mcp-server spec,
    # - `mcp_mode == "catalog"` is the only branch that sets DIRECT_MCP_CHARS=0,
    # - the NamedTemporaryFile(delete=False) out path still exists when the
    #   subprocess starts (delete=True removes it before the command runs),
    # - every `ROOT / ...` join stays a true Path division (Div->Mult raises).
    cases = [
        # arm, mcp_mode, want_no_verify, want_mcp_server, want_direct_chars
        ("b0", "catalog", True, False, None),
        ("v1", "catalog", False, True, "0"),
        ("v1", "direct", False, True, None),
    ]
    for arm, mcp_mode, want_no_verify, want_mcp, want_chars in cases:
      captured = {}

      def fake_run(cmd, cwd, env, capture_output, text, timeout, _cap=captured):
        out_path = Path(cmd[cmd.index("--out") + 1])
        _cap["cmd"] = list(cmd)
        _cap["env"] = dict(env)
        _cap["out_preexisting"] = out_path.is_file()
        out_path.write_text(json.dumps({
            "grade": {"score": 1.0, "checks": {"c1": True}},
            "tokens": {"calls": 3, "input": 1000, "cached": 250, "output": 100},
        }), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

      with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("DIRECT_MCP_CHARS", None)
        with mock.patch.object(run_paired_bench.subprocess, "run", side_effect=fake_run):
          row = run_paired_bench._run_one(arm, "beam-mini", "gemini-3.5-flash-lite", 15, mcp_mode, provider="auto", timeout_sec=30)
      self.assertEqual(row["score"], 1.0, (arm, mcp_mode))
      self.assertEqual(row["calls"], 3, (arm, mcp_mode))
      self.assertEqual(row["rc"], 0, (arm, mcp_mode))
      self.assertIsNone(row["error"], (arm, mcp_mode))
      self.assertTrue(captured["out_preexisting"], (arm, mcp_mode))
      cmd = captured["cmd"]
      self.assertIn(str(root / "run_local.py"), cmd, (arm, mcp_mode))
      self.assertIn(str(root / "tasks" / "beam-mini"), cmd, (arm, mcp_mode))
      self.assertEqual(cmd[cmd.index("--provider") + 1], "gemini", (arm, mcp_mode))
      self.assertEqual(cmd[cmd.index("--min-interval") + 1], "4.5", (arm, mcp_mode))
      self.assertEqual("--no-verify" in cmd, want_no_verify, (arm, mcp_mode))
      self.assertEqual("--mcp-server" in cmd, want_mcp, (arm, mcp_mode))
      if want_mcp:
        spec = cmd[cmd.index("--mcp-server") + 1]
        self.assertIn(str(root / "tools" / "pele_calc_mcp.py"), spec, (arm, mcp_mode))
      self.assertEqual(captured["env"].get("DIRECT_MCP_CHARS"), want_chars, (arm, mcp_mode))

  def test_run_paired_bench_run_one_failure_paths_table(self):
    import json
    import subprocess
    from unittest import mock
    import run_paired_bench  # noqa: E402
    # Pins every failure branch of _run_one:
    # - capture_output/text must stay True (else proc.stderr is None and the
    #   error tail would explode),
    # - `isfile(out) and getsize(out) > 0`: an EMPTY out file must not be parsed
    #   and a MISSING out file must stay tolerated (Or-mutation raises),
    # - `data.get("error") or (stderr tail if rc != 0 and not data else None)`:
    #   payload error wins, empty payload falls back to the stderr tail,
    # - `tokens.get(k) or 0`: absent/zeroed token keys must coerce to 0 (the
    #   And-mutation yields int(None) -> TypeError),
    # - the temp out file is always unlinked afterwards.
    long_stderr = "E" * 280 + "-tail"
    payload_err = {"grade": {"score": 0.5, "checks": {"c1": False, "c2": True}}, "tokens": {}, "error": "boom"}
    cases = [
        # name, rc, out_mode, payload, stderr, want_err, want_score, want_failed, want_calls, want_inp, want_cac
        ("empty_out_file_uses_stderr_tail", 1, "empty", None, long_stderr, long_stderr[-240:], 0.0, [], 0, 0, 0),
        ("missing_out_file_rc0_is_not_an_error", 0, "absent", None, "noise", None, 0.0, [], 0, 0, 0),
        ("payload_error_field_wins", 0, "json", payload_err, "ignored", "boom", 0.5, ["c1"], 0, 0, 0),
        ("nonzero_rc_with_payload_has_no_error", 3, "json",
         {"grade": {"score": 0.25}, "tokens": {"calls": 2, "input": 1000}}, "stderr noise", None, 0.25, [], 2, 1000, 0),
        ("zeroed_token_values_coerce_to_zero", 0, "json",
         {"grade": {}, "tokens": {"input": 0, "cached": None}}, "", None, 0.0, [], 0, 0, 0),
    ]
    for name, rc, out_mode, payload, stderr, want_err, want_score, want_failed, want_calls, want_inp, want_cac in cases:
      seen = {}

      def fake_run(cmd, cwd, env, capture_output, text, timeout, _seen=seen, _rc=rc, _mode=out_mode, _payload=payload, _stderr=stderr):
        out_path = Path(cmd[cmd.index("--out") + 1])
        _seen["out_path"] = out_path
        _seen["capture_output"] = capture_output
        _seen["text"] = text
        if _mode == "empty":
          out_path.write_text("", encoding="utf-8")
        elif _mode == "json":
          out_path.write_text(json.dumps(_payload), encoding="utf-8")
        elif out_path.exists():
          out_path.unlink()
        return subprocess.CompletedProcess(cmd, _rc, "", _stderr)

      with mock.patch.object(run_paired_bench.subprocess, "run", side_effect=fake_run):
        row = run_paired_bench._run_one("v1", "beam-mini", "gemini-3.5-flash-lite", 15, "catalog", timeout_sec=30)
      self.assertIs(seen["capture_output"], True, name)
      self.assertIs(seen["text"], True, name)
      self.assertEqual(row["rc"], rc, name)
      self.assertEqual(row["score"], want_score, name)
      self.assertEqual(row["failed"], want_failed, name)
      self.assertEqual(row["calls"], want_calls, name)
      self.assertEqual(row["input_tokens"], want_inp, name)
      self.assertEqual(row["cached_tokens"], want_cac, name)
      self.assertEqual(row["error"], want_err, name)
      self.assertFalse(seen["out_path"].exists(), name)
    # A launch failure (missing interpreter / bad cwd) must be recorded as an
    # error row with the non-zero default rc, never crash the whole bench.
    with mock.patch.object(run_paired_bench.subprocess, "run", side_effect=FileNotFoundError(2, "No such file or directory")):
      row = run_paired_bench._run_one("v1", "beam-mini", "gemini-3.5-flash-lite", 15, "catalog", timeout_sec=30)
    self.assertEqual(row["rc"], 1)
    self.assertEqual(row["score"], 0.0)
    self.assertIn("subprocess launch failed", row["error"])

  def test_run_paired_bench_import_pins_tools_dir_at_sys_path_index_zero(self):
    import subprocess
    tools_dir = os.path.realpath(os.path.join(ROOT, "tools"))
    target = os.path.join(tools_dir, "run_paired_bench.py")
    probe = (
        "import importlib.util, sys;"
        "spec = importlib.util.spec_from_file_location('rpb_probe', r'%s');"
        "mod = importlib.util.module_from_spec(spec);"
        "sys.modules['rpb_probe'] = mod;"
        "spec.loader.exec_module(mod);"
        "print(sys.path[0]);"
        "print(mod.colab_batch.__name__)"
    ) % target
    proc = subprocess.run(
        [sys.executable, "-I", "-c", probe],
        capture_output=True, text=True, timeout=60, check=False,
    )
    self.assertEqual(proc.returncode, 0, proc.stderr)
    lines = proc.stdout.strip().splitlines()
    self.assertEqual(lines[0], tools_dir)
    self.assertEqual(lines[1], "colab_batch")

  def test_mutant_spec_dataclass_is_frozen(self):
    import dataclasses
    spec = py_pit.MutantSpec(1, "int_const", 1, 0, "0->1", "x = 1\n")
    with self.assertRaises(dataclasses.FrozenInstanceError):
      setattr(spec, "kind", "binop")

  def test_collect_mutant_sites_default_max_mutants_is_unbounded(self):
    mutants = py_pit._collect_mutant_sites("def f(x):\n  return x + 1\n")
    self.assertEqual(
        [(m.kind, m.description) for m in mutants],
        [("binop", "Add->Sub"), ("int_const", "1->0")],
    )

  def test_collect_mutant_sites_filter_boolop_boolconst_intcap_and_ids_table(self):
    # One table pins every surviving _collect_mutant_sites/_visit mutant:
    # line 101 `line in lines_filter` -> NotIn, line 111 boolop `in` -> NotIn,
    # line 119 dropped `not` on bool consts, line 120 int gate `and` -> `or`,
    # line 126 `max_mutants > 0` -> `> 1`, line 129 1-based enumerate start.
    cases = (
        ("lines_filter", "def f(x):\n  y = x + 1\n  return x or y\n",
         {"lines_filter": {2}},
         [(1, "binop", 2, "Add->Sub"), (2, "int_const", 2, "1->0")]),
        ("boolop_and", "def f(a, b):\n  return a and b\n", {},
         [(1, "boolop", 2, "And->Or")]),
        ("bool_const", "def f():\n  return True\n", {},
         [(1, "bool_const", 2, "True->False")]),
        ("int_outside_0_1", "def f():\n  return 2\n", {}, []),
        ("max_mutants_one", "def f(x):\n  return x + 1\n", {"max_mutants": 1},
         [(1, "binop", 2, "Add->Sub")]),
    )
    for label, source, kwargs, expected in cases:
      with self.subTest(case=label):
        mutants = py_pit._collect_mutant_sites(source, **kwargs)
        self.assertEqual(
            [(m.mutant_id, m.kind, m.line, m.description) for m in mutants],
            expected,
        )
        if label == "bool_const":
          self.assertIn("return False", mutants[0].mutated_source)

  def test_tests_that_read_source_text_get_no_score(self):
    with tempfile.TemporaryDirectory() as d:
      repo = Path(d)
      (repo / "calc.py").write_text('def f(x):\n  return {"a": x + 1}["a"]  # note\n', encoding="utf-8")
      head = "import ast, inspect, pathlib, subprocess, sys, traceback, unittest, calc\nclass T(unittest.TestCase):\n  def test_f(self):\n"
      child = "import calc; print(calc.f(1))"
      reads = "TESTS_READ_SOURCE_TEXT"
      for body, status, score in (
          ("    self.assertIn('{\"a\": x + 1}', open('calc.py').read())\n", reads, 0),
          # The text below is the same after reformatting, so only the read itself gives it away.
          ("    self.assertIn('x + 1', open('calc.py').read())\n", reads, 0),
          ("    p = pathlib.Path(calc.__file__)\n    self.assertIn(b'x + 1', p.read_bytes())\n", reads, 0),
          ("    self.assertIn('Add()', ast.dump(ast.parse(open('calc.py').read())))\n", reads, 0),
          ("    self.assertIn('x + 1', inspect.getsource(calc.f))\n", reads, 0),
          ("    self.assertIn('x + 1', calc.__loader__.get_source('calc'))\n", reads, 0),
          ("    subprocess.run([sys.executable, '-c', \"assert 'x + 1' in open('calc.py').read()\"], check=True)\n", reads, 0),
          # Fine: the tests use the code, in this process or another one, or show an error in it.
          ("    self.assertEqual(calc.f(1), 2)\n", "PASS", 10000),
          (f"    self.assertEqual(subprocess.check_output([sys.executable, '-c', {child!r}]).split(), [b'2'])\n", "PASS", 10000),
          ("    subprocess.run([sys.executable, 'calc.py'], check=True)\n    self.assertEqual(calc.f(1), 2)\n", "PASS", 10000),
          ("    try:\n      calc.f('')\n    except TypeError:\n      traceback.format_exc()\n    self.assertEqual(calc.f(1), 2)\n", "PASS", 10000),
          ("    self.assertEqual(calc.f(1), 3)\n", "BASELINE_FLAKY", 0),
      ):
        with self.subTest(body=body):
          (repo / "test_calc.py").write_text(head + body, encoding="utf-8")
          rep = py_pit.run_mutation_suite(repo, "calc.py", f"{sys.executable} -m unittest test_calc.py")
          self.assertEqual((rep["baseline_status"], rep["score_bps"]), (status, score))
          if status == reads:
            self.assertRegex(rep["source_readers"][0], r"^(test_calc\.py|<string>):\d+$")

  def test_source_guard_keeps_the_computers_own_sitecustomize(self):
    with tempfile.TemporaryDirectory() as d:
      Path(d, "sitecustomize.py").write_text("import sys\nsys.own = True\n", encoding="utf-8")
      code = "import sys; print(getattr(sys, 'own', False), any('pit_guard' in p for p in sys.path))"
      for path, expected in ((str(py_pit.GUARD_DIR), "False False"), (f"{py_pit.GUARD_DIR}{os.pathsep}{d}", "True False")):
        proc = subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": path},
                              capture_output=True, text=True, check=True)
        self.assertEqual((proc.stdout.strip(), proc.stderr), (expected, ""))

  def test_baseline_failure_is_source_text_only_if_the_original_passes_again(self):
    for results, status in (
        (["SURVIVED", "KILLED", "SURVIVED"], "TESTS_READ_SOURCE_TEXT"),
        (["SURVIVED", "KILLED", "KILLED"], "BASELINE_FLAKY"),
        (["SURVIVED", "TIMEOUT"], "BASELINE_FLAKY"),
        (["SURVIVED", "SURVIVED"], "PASS"),
    ):
      texts = []

      def fake(cwd, *_args):
        texts.append((cwd / "m.py").read_text(encoding="utf-8"))
        return results[len(texts) - 1]
      with tempfile.TemporaryDirectory() as d, \
          mock.patch.object(py_pit, "_run_test_cmd", fake):
        repo = Path(d) / "repo"
        repo.mkdir()
        (repo / "m.py").write_text("x = 1  # a\n", encoding="utf-8")
        self.assertEqual(py_pit._check_baseline(repo, "m.py", "x = 1  # a\n", "t", 1, 1)[0], status)
        self.assertEqual(texts, ["x = 1  # a\n", "x = 1\n", "x = 1  # a\n"][:len(results)])

  def test_pit_triage_enclosing_func_lineless_node_falls_back_to_line_zero(self):
    import ast
    import pit_triage  # noqa: E402
    # `lineno` is deliberately absent, so the getattr fallback (0) is the only
    # binder: line 0 must resolve to the node name, not "<module>".
    node = ast.FunctionDef(
        name="ghost",
        args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[], defaults=[]),
        body=[],
        decorator_list=[],
    )
    node.end_lineno = 0
    tree = ast.Module(body=[node], type_ignores=[])
    self.assertEqual(pit_triage._enclosing_func(tree, 0), "ghost")
    self.assertEqual(pit_triage._enclosing_func(tree, 1), "<module>")

  def test_pit_triage_survivor_context_edges(self):
    import pit_triage  # noqa: E402
    src = "a0 = 0\na1 = 1\na2 = 2\na3 = 3\na4 = 4\na5 = 5\n"
    sentinel = "  (no surviving mutants)"
    with tempfile.TemporaryDirectory() as td:
      td_p = Path(td)
      (td_p / "mod.py").write_text(src, encoding="utf-8")
      # Empty survivor list or missing source file -> sentinel message, never a crash.
      self.assertEqual(pit_triage.build_survivor_context(td_p, "mod.py", []), sentinel)
      self.assertEqual(pit_triage.build_survivor_context(td_p, "gone.py", [{"line": 1}]), sentinel)
      # Zero / missing survivor line numbers are skipped entirely (no block emitted).
      self.assertEqual(pit_triage.build_survivor_context(td_p, "mod.py", [{"line": 0}]), "")
      self.assertEqual(pit_triage.build_survivor_context(td_p, "mod.py", [{"line": None}]), "")
      # Line 1 with radius 2 clamps the window to lines 1..3 (never line 0, never a negative range).
      first = pit_triage.build_survivor_context(
          td_p, "mod.py", [{"line": 1, "kind": "int_const", "description": "1->0"}], radius=2,
      )
      self.assertEqual(
          first,
          "  - mod.py:1 in `<module>` [int_const] 1->0\n"
          "    >    1: a0 = 0\n"
          "         2: a1 = 1\n"
          "         3: a2 = 2",
      )
      # Duplicate survivor lines collapse to a single block.
      dup = pit_triage.build_survivor_context(td_p, "mod.py", [{"line": 3}, {"line": 3}], radius=1)
      self.assertEqual(dup.count("mod.py:3"), 1)
      self.assertEqual(
          dup,
          "  - mod.py:3 in `<module>` [?] \n"
          "         2: a1 = 1\n"
          "    >    3: a2 = 2\n"
          "         4: a3 = 3",
      )
      # limit=1 stops after the first block even when more distinct lines survive.
      capped = pit_triage.build_survivor_context(
          td_p, "mod.py", [{"line": 2}, {"line": 5}], limit=1, radius=1,
      )
      self.assertEqual(capped.count("mod.py:"), 1)
      self.assertEqual(
          capped,
          "  - mod.py:2 in `<module>` [?] \n"
          "         1: a0 = 0\n"
          "    >    2: a1 = 1\n"
          "         3: a2 = 2",
      )

  def test_run_paired_bench_run_one_int_and_arith_mutants(self):
    # Kills surviving mutants in tools/run_paired_bench.py:
    #   118 int_const 0->1 (size guard), 135 Or->And (cost proxy), 144 Div->Mult
    #   (cache pct), 145 int_const 0->1 (missing output tokens), 166 Div->Mult
    #   (mean score), 169 int_const 1->0 (error count).
    import json
    from unittest import mock
    import run_paired_bench  # noqa: E402

    class _Proc:
      def __init__(self, rc):
        self.returncode = rc
        self.stderr = ""

    real_getsize = os.path.getsize
    seen = {}

    def _run_with(payload, rc=0):
      def fake_subproc_run(cmd, **kw):
        raw = cmd[cmd.index("--out") + 1]
        Path(raw).write_text(json.dumps(payload), encoding="utf-8")
        seen["out"] = raw  # exact argv string that _run_one later stat()s
        return _Proc(rc)

      def fake_getsize(path):
        # Report 1 byte: original `> 0` accepts it, mutant `> 1` drops the payload.
        if str(path) == seen.get("out"):
          return 1
        return real_getsize(path)

      with mock.patch.object(run_paired_bench.subprocess, "run", fake_subproc_run), \
          mock.patch.object(run_paired_bench.os.path, "getsize", fake_getsize):
        return run_paired_bench._run_one("v1", "beam-mini", "deepseek-chat", 12, "catalog")

    row = _run_with({
        "grade": {"score": 1.0, "checks": {"a": True, "b": False}},
        "tokens": {"input": 400, "cached": 100, "calls": 7, "output": 55},
    })
    self.assertEqual(row["score"], 1.0)
    self.assertEqual(row["rc"], 0)
    self.assertEqual(row["failed"], ["b"])
    self.assertEqual(row["calls"], 7)
    self.assertEqual(row["input_tokens"], 400)
    self.assertEqual(row["cache_pct"], 25.0)  # 100*100/400, not 100*400*100
    self.assertEqual(row["output_tokens"], 55)
    self.assertGreater(row["cost_usd"], 0.0)  # must not collapse to 0.0
    self.assertIsNone(row["error"])

    # Missing "output" token key defaults to 0, never 1.
    row2 = _run_with({
        "grade": {"score": 1.0, "checks": {}},
        "tokens": {"input": 400, "cached": 100, "calls": 1},
    })
    self.assertEqual(row2["output_tokens"], 0)
    self.assertEqual(row2["cache_pct"], 25.0)
    self.assertGreater(row2["cost_usd"], 0.0)

    summary = run_paired_bench.summarize_paired(
        [
            {"arm": "b0", "task": "t1", "score": 1.0, "calls": 4, "cost_usd": 0.01, "rc": 0},
            {"arm": "b0", "task": "t2", "score": 0.5, "calls": 2, "cost_usd": 0.01, "error": "boom"},
            {"arm": "b0", "task": "t3", "score": 1.0, "calls": 3, "cost_usd": 0.02, "rc": 2},
        ],
        ("t1", "t2", "t3"),
    )
    b0 = summary["arms"]["b0"]
    self.assertEqual(b0["tasks"], 3)
    self.assertEqual(b0["mean_score"], 0.8333)  # 2.5/3, not 2.5*3
    self.assertEqual(b0["errors"], 2)  # one via error, one via rc != 0
    self.assertEqual(b0["total_calls"], 9)
    self.assertEqual(b0["total_cost_usd"], 0.04)

  def test_run_paired_bench_cache_pct_and_summary_delta_edges(self):
    # Table of edges that kill the remaining survivors in tools/run_paired_bench.py:
    #   144 int_const 1->0   cache_pct rounds to 1 decimal (not 0)
    #   166 int_const 1->0   max(1, len(vals)) zero-division guard for empty arms
    #   169 compare NotEq->Eq  `rc != 0` counts errors; clean rc=0 rows do not
    #   175 binop Sub->Add   score_delta is v1 - b0
    #   177 binop Sub->Add   cost_delta_usd is v1 - b0
    #   178 compare LtE->Lt  equal totals still satisfy cost_le_baseline
    import json
    from unittest import mock
    import run_paired_bench  # noqa: E402

    class _Proc:
      def __init__(self, rc):
        self.returncode = rc
        self.stderr = ""

    def fake_subproc_run(cmd, **kw):
      raw = cmd[cmd.index("--out") + 1]
      Path(raw).write_text(json.dumps({
          "grade": {"score": 1.0, "checks": {}},
          "tokens": {"input": 3, "cached": 1, "calls": 1, "output": 0},
      }), encoding="utf-8")
      return _Proc(0)

    with mock.patch.object(run_paired_bench.subprocess, "run", fake_subproc_run):
      row = run_paired_bench._run_one("v1", "beam-mini", "deepseek-chat", 12, "catalog")
    # 100 * 1 / 3 == 33.333...; round(..., 1) -> 33.3, a 1->0 mutant gives 33.0.
    self.assertEqual(row["cache_pct"], 33.3)

    # An arm whose rows match no task in the suite keeps tasks=0 and mean 0.0; the
    # `max(1, len(vals))` guard mutated to `max(0, ...)` raises ZeroDivisionError.
    empty = run_paired_bench.summarize_paired(
        [{"arm": "b0", "task": "other", "score": 1.0, "calls": 1, "cost_usd": 0.01, "rc": 0}],
        ("t1",),
    )
    self.assertEqual(empty["arms"]["b0"]["tasks"], 0)
    self.assertEqual(empty["arms"]["b0"]["mean_score"], 0.0)
    self.assertIsNone(empty["delta_v1_minus_b0"])

    def _row(arm, task, score=1.0, calls=1, cost=0.01, rc=0, error=None):
      out = {"arm": arm, "task": task, "score": score, "calls": calls, "cost_usd": cost, "rc": rc}
      if error is not None:
        out["error"] = error
      return out

    # Error counting table: only non-zero rc (or an explicit error) is an error.
    # t2 is always a clean rc=0 row, t1 carries the varying rc/error.
    err_table = [
        # name, b0 t1 rc, v1 t1 rc, v1 t1 error, want b0 errors, want v1 errors
        ("all_clean", 0, 0, None, 0, 0),
        ("single_nonzero_rc", 0, 7, None, 0, 1),
        ("explicit_error_wins", 0, 0, "boom", 0, 1),
    ]
    for name, b0_rc, v1_rc, v1_err, want_b0, want_v1 in err_table:
      rep = run_paired_bench.summarize_paired(
          [_row("b0", "t1", rc=b0_rc), _row("b0", "t2", rc=0),
           _row("v1", "t1", rc=v1_rc, error=v1_err), _row("v1", "t2", rc=0)],
          ("t1", "t2"),
      )
      self.assertEqual(rep["arms"]["b0"]["errors"], want_b0, name)
      self.assertEqual(rep["arms"]["v1"]["errors"], want_v1, name)

    # Delta table: b0/v1 scores and costs are asymmetric so Sub->Add is visible,
    # and the equal-cost row pins `<=` (an Lt mutant flips it to False).
    delta_table = [
        # name, b0 (score, calls, cost), v1 (score, calls, cost),
        # want score_delta, calls_delta, cost_delta, cost_le, calls_le
        ("equal_cost_higher_score", (0.5, 4, 0.5), (0.75, 4, 0.5), 0.25, 0, 0.0, True, True),
        ("strictly_cheaper", (1.0, 6, 0.5), (1.0, 2, 0.25), 0.0, -4, -0.25, True, True),
        ("strictly_more_expensive", (0.25, 2, 0.25), (0.75, 5, 0.75), 0.5, 3, 0.5, False, False),
    ]
    for name, b0_row, v1_row, want_sd, want_cd, want_costd, want_costle, want_callsle in delta_table:
      rep = run_paired_bench.summarize_paired(
          [_row("b0", "t1", *b0_row, rc=0), _row("v1", "t1", *v1_row, rc=0)],
          ("t1",),
      )
      d = rep["delta_v1_minus_b0"]
      self.assertEqual(d["score_delta"], want_sd, name)
      self.assertEqual(d["calls_delta"], want_cd, name)
      self.assertEqual(d["cost_delta_usd"], want_costd, name)
      self.assertIs(d["cost_le_baseline"], want_costle, name)
      self.assertIs(d["calls_le_baseline"], want_callsle, name)

  def test_run_paired_bench_write_report_and_main_default_out(self):
    # Kills the final survivors in tools/run_paired_bench.py:
    #   169 int_const 0->1      missing "rc" defaults to 0 (clean); rc==1 is an error
    #   196 compare In->NotIn   known tasks sort by suite order, unknowns sort last
    #   198 bool_const True->False  nested out dir reused without FileExistsError
    #   199 binop Add->Sub       temp suffix is ".tmp"
    #   200 binop Add->Sub       report text keeps its trailing newline
    #   218 binop Div->Mult      default --out builds ROOT / "runs" / ... at parse time
    import json
    from unittest import mock
    import run_paired_bench  # noqa: E402

    # (a) absent "rc" key must count as rc=0 (not an error); rc==1 must count.
    rep = run_paired_bench.summarize_paired(
        [
            {"arm": "b0", "task": "t1", "score": 1.0, "calls": 1, "cost_usd": 0.01},
            {"arm": "b0", "task": "t2", "score": 1.0, "calls": 1, "cost_usd": 0.01, "rc": 1},
            {"arm": "b0", "task": "t3", "score": 1.0, "calls": 1, "cost_usd": 0.01, "rc": 0},
        ],
        ("t1", "t2", "t3"),
    )
    self.assertEqual(rep["arms"]["b0"]["errors"], 1)

    with tempfile.TemporaryDirectory() as td:
      out = Path(td) / "nested" / "deep" / "rep.json"
      rows = [
          {"arm": "v1", "task": "zzz-unknown", "score": 0.5, "calls": 1, "cost_usd": 0.01, "rc": 0},
          {"arm": "b0", "task": "t2", "score": 1.0, "calls": 2, "cost_usd": 0.02, "rc": 0},
          {"arm": "b0", "task": "t1", "score": 0.0, "calls": 3, "cost_usd": 0.03, "rc": 0},
      ]
      rep = run_paired_bench._write_report(out, rows, ("t1", "t2"), model="m", provider="p")
      raw = out.read_text(encoding="utf-8")
      self.assertTrue(raw.endswith("\n"))
      self.assertEqual(json.loads(raw), rep)
      # Suite order (t1, t2) is kept and the unknown task is pushed to the end.
      self.assertEqual([r["task"] for r in rep["rows"]], ["t1", "t2", "zzz-unknown"])
      self.assertFalse((out.parent / (out.name + ".tmp")).exists())
      # A second write into the same, already existing nested directory must succeed.
      rep2 = run_paired_bench._write_report(out, rows, ("t1", "t2"), model="m", provider="p")
      self.assertEqual(rep2["arms"]["b0"]["tasks"], 2)

      fake_row = {
          "arm": "b0", "task": "beam-mini", "score": 1.0, "calls": 2, "cache_pct": 50.0,
          "cost_usd": 0.01, "failed": 0, "error": None, "rc": 0,
      }
      mock_out = Path(td) / "main_out" / "m.json"
      with mock.patch.object(run_paired_bench, "_run_one", lambda *a, **k: dict(fake_row)):
        rc = run_paired_bench.main([
            "--suite", "quick", "--tasks", "beam-mini", "--arms", "b0",
            "--model", "deepseek-flash", "--out", str(mock_out), "--jobs", "1",
        ])
      self.assertEqual(rc, 0)
      self.assertEqual(json.loads(mock_out.read_text(encoding="utf-8"))["arms"]["b0"]["tasks"], 1)

  def test_run_paired_bench_main_resume_gating_jobs_and_flush_table(self):
    # Table-driven kills for the surviving main() mutants in tools/run_paired_bench.py:
    #   229 boolop And->Or        --resume off must ignore an existing report on disk
    #   232 boolop Or->And        a non-empty rows list must still be read on --resume
    #   234 boolop And->Or        rc!=0 / error rows are never carried over
    #   241 int_const 1->0        --jobs 0 clamps to 1 worker instead of raising
    #   257 bool_const True->False  per-row progress print flushes
    #   261 bool_const True->False  summary print flushes
    import json
    from unittest import mock
    import run_paired_bench  # noqa: E402

    def row(arm, task, rc=0, error=None):
      return {
          "arm": arm, "task": task, "score": 1.0, "failed": [], "calls": 3,
          "input_tokens": 1000, "cached_tokens": 500, "cache_pct": 50.0,
          "output_tokens": 100, "cost_usd": 0.002, "rc": rc, "error": error,
      }

    def drive(out_path, argv, prev_rows=None):
      if out_path.exists():
        out_path.unlink()
      if prev_rows is not None:
        out_path.write_text(json.dumps({"rows": prev_rows}), encoding="utf-8")
      seen, printed = [], []

      def fake_one(arm, task, *rest, **kw):
        seen.append((arm, task))
        return row(arm, task)

      def fake_print(*args, **kw):
        printed.append((" ".join(str(a) for a in args), kw.get("flush")))

      with mock.patch.object(run_paired_bench, "_run_one", side_effect=fake_one), \
          mock.patch("builtins.print", side_effect=fake_print):
        rc = run_paired_bench.main(
            argv + ["--tasks", "beam-mini", "--arms", "b0,v1", "--out", str(out_path)]
        )
      return rc, seen, printed

    with tempfile.TemporaryDirectory() as td:
      out = Path(td) / "report.json"
      good = row("b0", "beam-mini")
      # (argv_extra, prev_rows, b0 must re-run?, label)
      cases = (
          (["--jobs", "1"], [good], True, "no --resume ignores an existing report"),
          (["--jobs", "1", "--resume"], [good], False, "--resume reuses the completed pair"),
          (["--jobs", "1", "--resume"], [row("b0", "beam-mini", rc=1)], True, "rc!=0 rows re-run"),
          (["--jobs", "1", "--resume"], [row("b0", "beam-mini", rc=0, error="boom")], True,
           "error rows re-run"),
          (["--jobs", "1", "--resume"], [row("b1", "beam-mini")], True, "unknown arm ignored"),
          (["--jobs", "1", "--resume"], None, True, "missing report file is a no-op"),
          (["--jobs", "0"], None, True, "--jobs 0 clamps to one worker"),
      )
      for argv, prev_rows, b0_ran, label in cases:
        rc, seen, printed = drive(out, argv, prev_rows=prev_rows)
        self.assertEqual(rc, 0, label)
        self.assertEqual(("b0", "beam-mini") in seen, b0_ran, label)
        self.assertIn(("v1", "beam-mini"), seen, label)
        self.assertTrue(printed, label)
        self.assertTrue(all(flush is True for _, flush in printed), (label, printed))
        self.assertTrue(any("[paired]" in text for text, _ in printed), label)
        self.assertTrue(any("=== SUMMARY ===" in text for text, _ in printed), label)


class VitalsMonitorWatchdogTests(unittest.TestCase):
  """Table-driven regression tests for tools/vitals_monitor.py classify/terminate."""

  PIT_CMD = "python -m unittest tests/test_py_pit.py aikit-pele-harness"
  HARNESS_CMD = "python alien-harness serve.py aikit-pele-harness"

  def test_classify_runaway_boundary_table(self):
    import vitals_monitor as vm
    # (proc, expected_substring or None, label)
    cases = (
        # line 115: etime_s >= max_pit_worker_s is inclusive.
        ({"cmd": self.PIT_CMD, "ppid": 2, "etime_s": 90, "cpu_pct": 1.0},
         "runaway", "pit worker etime==max_pit_worker_s"),
        # line 117: cpu >= max_cpu_pct AND etime_s >= max_high_cpu_s are inclusive.
        ({"cmd": self.PIT_CMD, "ppid": 2, "etime_s": 45, "cpu_pct": 85.0},
         "high-CPU", "cpu==max_cpu_pct with etime==max_high_cpu_s"),
        # line 120: BOTH 'alien-harness' and 'aikit-pele-harness' must appear in cmd.
        ({"cmd": "python aikit-pele-harness serve.py", "ppid": 2, "etime_s": 600, "cpu_pct": 1.0},
         None, "aikit-pele-harness without alien-harness is not a harness process"),
        # line 121: etime_s >= max_harness_s is inclusive.
        ({"cmd": self.HARNESS_CMD, "ppid": 2, "etime_s": 960, "cpu_pct": 1.0},
         "stuck", "harness etime==max_harness_s"),
        ({"cmd": "aikit-pele-harness/python -m unittest discover -s tests", "ppid": 2, "etime_s": 359, "cpu_pct": 99.0},
         None, "complete suite below max_suite_s"),
        ({"cmd": "aikit-pele-harness/python -m unittest discover -s tests", "ppid": 2, "etime_s": 360, "cpu_pct": 1.0},
         "stuck test suite", "complete suite at max_suite_s"),
        ({"cmd": "aikit-pele-harness/python -m unittest discover -s tests", "ppid": 1, "etime_s": 1, "cpu_pct": 1.0},
         "orphan", "orphaned complete suite"),
        ({"cmd": self.HARNESS_CMD, "ppid": 2, "etime_s": 959, "cpu_pct": 1.0},
         None, "harness etime below max_harness_s"),
        # loop controllers are never classified.
        ({"cmd": "bash run-pele-improve-loop.sh alien-harness aikit-pele-harness",
          "ppid": 1, "etime_s": 9999, "cpu_pct": 99.0}, None, "loop controller exempt"),
    )
    defaults = vm.classify_runaway.__kwdefaults__
    self.assertEqual(
        (defaults["max_pit_worker_s"], defaults["max_cpu_pct"],
         defaults["max_high_cpu_s"], defaults["max_harness_s"], defaults["max_suite_s"]),
        (90, 85.0, 45, 960, 360),
        "keyword-only defaults pinned",
    )
    for proc, expect, label in cases:
      got = vm.classify_runaway(proc)
      if expect is None:
        self.assertIsNone(got, (label, got))
      else:
        self.assertIsNotNone(got, label)
        self.assertIn(expect, got, label)

  def test_terminate_process_signal_routing_table(self):
    import signal as sig_mod
    from unittest import mock
    import vitals_monitor as vm
    own_pgrp = os.getpgrp()
    foreign_pg = max(own_pgrp + 1, 2)
    # (pgid, pass_dry_run, dry_run, use_killpg, use_kill, expected_rc, label)
    cases = (
        (foreign_pg, True, False, True, False, True,
         "pgid>1 and != own pgroup routes to killpg"),
        (1, True, False, False, True, True, "pgid==1 falls back to kill(pid)"),
        (own_pgrp, True, False, False, True, True, "own pgroup falls back to kill(pid)"),
        (foreign_pg, True, True, False, False, True, "dry_run signals nothing yet returns True"),
        (foreign_pg, False, False, True, False, True,
         "default dry_run is False so signals are sent"),
    )
    for pgid, pass_dry, dry_run, use_pg, use_k, exp_rc, label in cases:
      with mock.patch.object(vm.os, "killpg") as m_pg, \
          mock.patch.object(vm.os, "kill") as m_k, \
          mock.patch.object(vm.time, "sleep") as m_sl:
        rc = (vm.terminate_process(4242, pgid, dry_run=dry_run) if pass_dry
              else vm.terminate_process(4242, pgid))
      self.assertIs(rc, exp_rc, label)
      if use_pg:
        self.assertEqual([c.args[1] for c in m_pg.call_args_list],
                         [sig_mod.SIGTERM, sig_mod.SIGKILL], label)
        self.assertTrue(all(c.args[0] == pgid for c in m_pg.call_args_list), label)
        m_k.assert_not_called()
        self.assertEqual(m_sl.call_count, 1, label)
      elif use_k:
        self.assertEqual([c.args[1] for c in m_k.call_args_list],
                         [sig_mod.SIGTERM, sig_mod.SIGKILL], label)
        self.assertTrue(all(c.args[0] == 4242 for c in m_k.call_args_list), label)
        m_pg.assert_not_called()
        self.assertEqual(m_sl.call_count, 1, label)
      else:
        m_pg.assert_not_called()
        m_k.assert_not_called()
        m_sl.assert_not_called()

  def test_terminate_process_failure_paths_and_sleep_order(self):
    import signal as sig_mod
    from unittest import mock
    import vitals_monitor as vm
    foreign_pg = max(os.getpgrp() + 1, 2)

    # sleep(0.5) belongs strictly between SIGTERM and SIGKILL (not after SIGKILL).
    for use_pg in (True, False):
      events = []

      def record(*args):
        events.append(("signal", args[-1]))

      def record_sleep(_s):
        events.append(("sleep", None))

      pgid = foreign_pg if use_pg else 1
      with mock.patch.object(vm.os, "killpg", side_effect=record) as m_pg, \
          mock.patch.object(vm.os, "kill", side_effect=record) as m_k, \
          mock.patch.object(vm.time, "sleep", side_effect=record_sleep):
        self.assertIs(vm.terminate_process(4242, pgid), True)
      if use_pg:
        m_k.assert_not_called()
      else:
        m_pg.assert_not_called()
      self.assertEqual(
          events,
          [("signal", sig_mod.SIGTERM), ("sleep", None), ("signal", sig_mod.SIGKILL)],
          f"SIGTERM -> sleep -> SIGKILL order (use_pg={use_pg})")

    # ProcessLookupError means the worker already exited -> True, no fallback/sleep.
    with mock.patch.object(vm.os, "killpg", side_effect=ProcessLookupError) as m_pg, \
        mock.patch.object(vm.os, "kill") as m_k, \
        mock.patch.object(vm.time, "sleep") as m_sl:
      self.assertIs(vm.terminate_process(4242, foreign_pg), True)
    self.assertEqual(m_pg.call_count, 1)
    m_k.assert_not_called()
    m_sl.assert_not_called()

    # PermissionError on the group falls back to kill(pid); if that fallback
    # also fails the kill did NOT succeed -> False and no sleep.
    for err in (PermissionError, ProcessLookupError):
      with mock.patch.object(vm.os, "killpg", side_effect=PermissionError) as m_pg, \
          mock.patch.object(vm.os, "kill", side_effect=err) as m_k, \
          mock.patch.object(vm.time, "sleep") as m_sl:
        self.assertIs(vm.terminate_process(4242, foreign_pg), False, err.__name__)
      self.assertEqual(m_pg.call_count, 1)
      self.assertEqual(m_k.call_count, 1)
      m_sl.assert_not_called()

  def test_prune_stale_pit_dirs_defaults_boundary_and_rmtree_flags(self):
    from unittest import mock
    import vitals_monitor as vm
    now = 1_800_000_000.0
    old_tmp = tempfile.tempdir
    with tempfile.TemporaryDirectory() as td:
      td_p = Path(td)
      stale = td_p / "py-pit-w-stale"
      exact = td_p / "py-pit-w-exact"
      for d in (stale, exact):
        d.mkdir()
      # exactly max_age_s old is still stale: only age < max_age_s is skipped.
      os.utime(stale, (now - 7200, now - 7200))
      os.utime(exact, (now - 1800, now - 1800))
      try:
        tempfile.tempdir = td
        with mock.patch.object(vm.time, "time", return_value=now), \
            mock.patch.object(vm.shutil, "rmtree",
                              wraps=vm.shutil.rmtree) as m_rm:
          # default dry_run is False: stale dirs are really removed.
          n = vm.prune_stale_pit_dirs(max_age_s=1800)
        self.assertEqual(n, 2)
        self.assertFalse(stale.exists())
        self.assertFalse(exact.exists())
        self.assertEqual(m_rm.call_count, 2)
        self.assertTrue(
            all(c.kwargs.get("ignore_errors") is True for c in m_rm.call_args_list),
            "rmtree must be called with ignore_errors=True")
      finally:
        tempfile.tempdir = old_tmp


  def test_collect_vitals_defaults_kwargs_and_aggregates(self):
    """Pins collect_vitals keyword defaults, subprocess capture flags, worktree
    line counting, the cpu_count() fallback and 1-decimal rounding of the sums."""
    from types import SimpleNamespace
    from unittest import mock
    import vitals_monitor as vm
    d = vm.collect_vitals.__kwdefaults__
    self.assertEqual(
        (d["dry_run"], d["max_pit_worker_s"], d["max_cpu_pct"], d["max_high_cpu_s"]),
        (False, 90, 85.0, 45), "collect_vitals keyword-only defaults pinned")
    # pids far from the test's own pid so parse_ps_lines' self-skip cannot apply.
    p1, p2 = os.getpid() + 100000, os.getpid() + 100001
    ps_out = "\n".join([
        "PID PPID PGID %CPU RSS ETIME COMMAND",
        f" {p1}  2 {p1} 1.25 1024 00:05 /repo/aikit-pele-harness/run_local.py",
        f" {p2}  2 {p2} 2.32 1536 00:05 /repo/aikit-pele-harness/run_local.py",
    ])
    wt_out = "worktree /repo\nHEAD aaa\n\nworktree /repo/wt\nHEAD bbb\n"
    seen = []

    def fake_run(argv, **kw):
      seen.append((list(argv), kw))
      return SimpleNamespace(stdout=ps_out if argv[0] == "ps" else wt_out, returncode=0)

    # (collect_vitals kwargs, os.cpu_count() value, expected dry_run, expected cpu_count)
    cases = (
        ({}, 8, False, 8),
        ({"dry_run": True}, 8, True, 8),
        ({}, None, False, 1),  # os.cpu_count() may return None -> fall back to 1
    )
    for call_kw, cpu_n, exp_dry, exp_cpu in cases:
      seen.clear()
      with mock.patch.object(vm.subprocess, "run", side_effect=fake_run), \
          mock.patch.object(vm, "prune_stale_pit_dirs", return_value=3) as m_prune, \
          mock.patch.object(vm.os, "cpu_count", return_value=cpu_n), \
          mock.patch.object(vm.os, "getloadavg", return_value=(1.234, 0.5, 0.25), create=True):
        snap = vm.collect_vitals(**call_kw)
      m_prune.assert_called_once_with(dry_run=exp_dry)
      self.assertIs(snap["dry_run"], exp_dry, call_kw)
      self.assertEqual(snap["cpu_count"], exp_cpu, call_kw)
      self.assertEqual(snap["pele_proc_count"], 2, call_kw)
      self.assertEqual(snap["pele_cpu_pct_total"], 3.6, call_kw)  # 3.57 -> 3.6 (not 4.0)
      self.assertEqual(snap["pele_rss_mb_total"], 2.5, call_kw)  # 1.0 + 1.5
      self.assertEqual(snap["worktree_count"], 2, call_kw)
      self.assertEqual(snap["stale_pit_dirs_pruned"], 3, call_kw)
      self.assertEqual(snap["killed_runaways"], [], call_kw)
      self.assertEqual(snap["load_avg"], [1.23, 0.5, 0.25], call_kw)
      self.assertEqual([c[0][0] for c in seen], ["ps", "git"], call_kw)
      for (argv, kw), exp_timeout in zip(seen, (15, 10)):
        self.assertIs(kw.get("capture_output"), True, argv)
        self.assertIs(kw.get("text"), True, argv)
        self.assertEqual(kw.get("timeout"), exp_timeout, argv)

  def test_collect_vitals_degrades_on_subprocess_failure_and_kills_runaways(self):
    """A missing/slow/failing ps or git must degrade to an empty snapshot
    instead of aborting the watchdog loop; detected runaways are still reported."""
    import subprocess as sp
    from types import SimpleNamespace
    from unittest import mock
    import vitals_monitor as vm
    failures = (
        OSError("ps not found"),
        sp.TimeoutExpired("ps", 15),
        sp.SubprocessError("git worktree failed"),
        [SimpleNamespace(stdout=None, returncode=1)] * 2,
        [SimpleNamespace(stdout="", returncode=0)] * 2,
    )
    for effect in failures:
      with mock.patch.object(vm.subprocess, "run", side_effect=effect), \
          mock.patch.object(vm, "prune_stale_pit_dirs", return_value=0), \
          mock.patch.object(vm.os, "cpu_count", return_value=2):
        snap = vm.collect_vitals()
      self.assertEqual(
          (snap["pele_proc_count"], snap["pele_rss_mb_total"], snap["worktree_count"],
           snap["killed_runaways"]),
          (0, 0.0, 0, []), repr(effect))

    rp = os.getpid() + 100002
    ps_out = "\n".join([
        "PID PPID PGID %CPU RSS ETIME COMMAND",
        f" {rp}  1 {rp} 95.0 1024 00:05 python /tmp/py-pit-w-abc/repo/run_local.py",
    ])
    with mock.patch.object(
        vm.subprocess, "run",
        side_effect=[SimpleNamespace(stdout=ps_out), SimpleNamespace(stdout="worktree /repo\n")]), \
        mock.patch.object(vm, "prune_stale_pit_dirs", return_value=0), \
        mock.patch.object(vm, "terminate_process", return_value=True) as m_term, \
        mock.patch.object(vm.os, "cpu_count", return_value=2):
      snap = vm.collect_vitals(dry_run=True)
    m_term.assert_called_once_with(rp, rp, dry_run=True)
    self.assertEqual(snap["worktree_count"], 1)
    self.assertEqual(len(snap["killed_runaways"]), 1)
    self.assertIn("orphan", snap["killed_runaways"][0]["reason"])
    self.assertIs(snap["killed_runaways"][0]["killed"], True)

  def test_main_creates_nested_out_dir_writes_newline_jsonl_and_prints_flushed(self):
    """Pins tools/vitals_monitor.py main() end-to-end behaviour in one table:
    nested --out parents are created (parents=True), a second run on the same
    path is idempotent (exist_ok=True) and appends, the JSONL record is
    json.dumps(snap) terminated by a real "\\n", the summary line reports
    load_avg[0] (not [1]), every print() call is flush=True, each runaway gets
    its own KILLED line, and the process exits 0."""
    import json as _json
    from unittest import mock
    import vitals_monitor as vm

    runaway = {"pid": 4242, "pgid": 4200, "reason": "orphan pit worker", "killed": True, "cmd": "x"}
    # (killed_runaways, expected status token, expected extra print lines)
    cases = (
        ([], "OK", 0),
        ([runaway, dict(runaway, pid=4343, pgid=4300, reason="high cpu")], "ALERT_KILLED", 2),
    )
    for killed, exp_status, exp_extra in cases:
      snap = {
          "timestamp": "2026-01-01T00:00:00+00:00",
          "load_avg": [1.23, 4.56, 7.89],  # distinct so index [1] is detectable
          "cpu_count": 8,
          "pele_proc_count": 2,
          "pele_cpu_pct_total": 51.5,
          "pele_rss_mb_total": 2048.0,
          "worktree_count": 3,
          "stale_pit_dirs_pruned": 4,
          "killed_runaways": list(killed),
          "dry_run": True,
      }
      with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "missing" / "nested" / "vitals.jsonl"  # two absent parents
        # Rep 1 proves parents=True (nested mkdir); rep 2 on the SAME path proves
        # exist_ok=True (no FileExistsError) and append-mode JSONL growth.
        for rep in (1, 2):
          calls = []
          with mock.patch.object(vm, "collect_vitals", return_value=snap) as m_collect, \
              mock.patch("builtins.print", lambda *a, **kw: calls.append(("".join(str(x) for x in a), kw))):
            rc = vm.main(["--dry-run", "--out", str(out), "--max-cpu-pct", "77.5"])
          self.assertEqual(rc, 0, killed)
          m_collect.assert_called_once_with(
              dry_run=True, max_pit_worker_s=90, max_cpu_pct=77.5, max_high_cpu_s=45)
          raw = out.read_text(encoding="utf-8")
          self.assertTrue(raw.endswith("\n"), repr(raw))
          self.assertEqual(raw.count("\n"), rep, raw)
          self.assertEqual([_json.loads(ln) for ln in raw.splitlines()], [snap] * rep)
          self.assertEqual(len(calls), 1 + exp_extra, calls)
          for text, kw in calls:
            self.assertIs(kw.get("flush"), True, text)
          self.assertIn(f"[vitals] {exp_status} ", calls[0][0], killed)
          self.assertIn("load=1.23/8 ", calls[0][0], killed)
          self.assertIn("killed=" + str(len(killed)) + " ", calls[0][0], killed)
          self.assertIn("cpu=51.5%", calls[0][0], killed)
          for k, (text, _) in zip(killed, calls[1:]):
            self.assertIn(f"KILLED pid={k['pid']} pgid={k['pgid']}: {k['reason']}", text)


class PyPitRunSuiteBehaviourTests(unittest.TestCase):
  """Behavioural tests for run_mutation_suite baseline, K-run, worker and flaky paths."""

  def _mini_repo(self, tmp):
    repo = Path(tmp) / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text("def f(x):\n  return x + 1\n", encoding="utf-8")
    return repo

  def test_k_runs_zero_runs_baseline_and_mutant_once(self):
    with tempfile.TemporaryDirectory() as d:
      repo = self._mini_repo(d)
      counter = Path(d) / "count.txt"
      cmd = (f"{sys.executable} -c \"open({str(counter)!r}, 'a').write('x')\"")
      rep = py_pit.run_mutation_suite(repo, "calc.py", cmd, jobs=1, k_runs=0, max_mutants=1)
      self.assertEqual(rep["baseline_status"], "PASS")
      self.assertEqual((rep["total"], rep["survived"], rep["killed"], rep["flaky"]), (1, 1, 0, 0))
      self.assertEqual([r["runs"] for r in rep["mutants"]], [["SURVIVED"]])
      # One baseline run, one ast.unparse baseline run, one mutant run.
      self.assertEqual(len(counter.read_text(encoding="utf-8")), 3)

  def test_elapsed_s_is_elapsed_not_clock_sum(self):
    import types
    from unittest import mock
    with tempfile.TemporaryDirectory() as d:
      repo = self._mini_repo(d)
      fake_time = types.SimpleNamespace(monotonic=iter([1000.0, 1000.5]).__next__)
      failing = f"{sys.executable} -c \"raise SystemExit(1)\""
      with mock.patch.object(py_pit, "time", fake_time):
        rep = py_pit.run_mutation_suite(repo, "calc.py", failing, jobs=1, k_runs=1)
      self.assertEqual(rep["baseline_status"], "BASELINE_FLAKY")
      self.assertEqual(rep["elapsed_s"], 0.5)

  def test_jobs_zero_clamped_to_one_worker(self):
    with tempfile.TemporaryDirectory() as d:
      repo = self._mini_repo(d)
      passing = f"{sys.executable} -c \"pass\""
      rep = py_pit.run_mutation_suite(repo, "calc.py", passing, jobs=0, k_runs=1, max_mutants=1)
      self.assertEqual(rep["baseline_status"], "PASS")
      self.assertEqual((rep["total"], rep["survived"], rep["killed"], rep["flaky"]), (1, 1, 0, 0))

  def test_flaky_k_runs_not_counted_as_killed(self):
    with tempfile.TemporaryDirectory() as d:
      repo = self._mini_repo(d)
      seq = Path(d) / "seq.txt"
      runner = Path(d) / "scripted_runner.py"
      runner.write_text(
          "import pathlib, sys\n"
          f"p = pathlib.Path({str(seq)!r})\n"
          "n = int(p.read_text()) if p.exists() else 0\n"
          "p.write_text(str(n + 1))\n"
          "sys.exit(0 if n in (0, 1, 2, 4) else 1)\n",
          encoding="utf-8",
      )
      cmd = f"{sys.executable} {runner}"
      rep = py_pit.run_mutation_suite(repo, "calc.py", cmd, jobs=1, k_runs=2, max_mutants=1)
      self.assertEqual(rep["baseline_status"], "PASS")
      self.assertEqual((rep["killed"], rep["survived"], rep["flaky"]), (0, 0, 1))
      self.assertEqual(rep["verdict"], "warn")
      self.assertEqual(rep["survivors"], [])
      self.assertEqual(rep["score_bps"], 0)
      self.assertEqual(
          [(r["runs"], r["stability"], r["status"]) for r in rep["mutants"]],
          [(["KILLED", "SURVIVED"], "FLAKY_SUSPECT", "KILLED")],
      )

  def test_jobs_scales_worker_pool_to_mutant_count(self):
    import concurrent.futures
    from unittest import mock
    with tempfile.TemporaryDirectory() as d:
      repo = Path(d) / "repo"
      repo.mkdir()
      (repo / "calc.py").write_text(
          "def f(x):\n  return x + 1\n\ndef g(y):\n  return y * 2\n", encoding="utf-8")
      real = concurrent.futures.ThreadPoolExecutor
      seen = []

      def spy(*a, **kw):
        seen.append(kw.get("max_workers", a[0] if a else None))
        return real(*a, **kw)

      with mock.patch.object(py_pit.concurrent.futures, "ThreadPoolExecutor", spy):
        rep = py_pit.run_mutation_suite(repo, "calc.py", f"{sys.executable} -c pass", jobs=3, k_runs=1)
      self.assertEqual(rep["baseline_status"], "PASS")
      self.assertEqual(rep["total"], 3)
      # jobs=3 with 3 mutants means 3 workers; the pool is never wider than the mutant list.
      self.assertEqual(seen, [min(3, rep["total"])])
      # Every mutant survives: 0 bps / 0.0 %, and the survivor list is exactly the mutant list.
      self.assertEqual((rep["killed"], rep["timeout"], rep["survived"], rep["flaky"]), (0, 0, 3, 0))
      self.assertEqual(rep["score_bps"], 0)
      self.assertEqual(rep["score_pct"], 0.0)
      self.assertEqual(rep["verdict"], "pass")
      self.assertEqual(rep["flaky_mutants"], [])
      self.assertEqual([s["id"] for s in rep["survivors"]], [m["id"] for m in rep["mutants"]])

  def test_elapsed_s_on_passing_suite_is_elapsed_not_clock_sum(self):
    import types
    from unittest import mock
    with tempfile.TemporaryDirectory() as d:
      repo = self._mini_repo(d)
      fake_time = types.SimpleNamespace(monotonic=iter([1000.0, 1000.5]).__next__)
      with mock.patch.object(py_pit, "time", fake_time):
        rep = py_pit.run_mutation_suite(
            repo, "calc.py", f"{sys.executable} -c pass", jobs=1, k_runs=1, max_mutants=1)
      self.assertEqual(rep["baseline_status"], "PASS")
      self.assertEqual((rep["total"], rep["survived"]), (1, 1))
      self.assertEqual(rep["elapsed_s"], 0.5)

  def test_timeout_mutants_are_counted_and_scored_as_killed(self):
    with tempfile.TemporaryDirectory() as d:
      repo = self._mini_repo(d)
      (repo / "runner.py").write_text(
          "import sys, time\n"
          "import calc\n"
          "if calc.f(3) != 4:\n"
          "  time.sleep(30)\n"
          "sys.exit(0)\n",
          encoding="utf-8",
      )
      rep = py_pit.run_mutation_suite(
          repo, "calc.py", f"{sys.executable} runner.py",
          jobs=1, timeout_sec=1.0, max_mutants=1, k_runs=1)
      self.assertEqual(rep["baseline_status"], "PASS")
      self.assertEqual(
          (rep["total"], rep["killed"], rep["timeout"], rep["survived"], rep["flaky"]),
          (1, 0, 1, 0, 0),
      )
      self.assertEqual(
          [(r["stability"], r["status"]) for r in rep["mutants"]],
          [("KILLED_CONFIRMED", "TIMEOUT")],
      )
      self.assertEqual(rep["survivors"], [])
      self.assertEqual((rep["score_bps"], rep["score_pct"], rep["verdict"]), (10000, 100.0, "pass"))

  def test_no_mutants_reports_full_score_and_no_survivors(self):
    with tempfile.TemporaryDirectory() as d:
      repo = Path(d) / "repo"
      repo.mkdir()
      (repo / "noop.py").write_text('"""doc."""\n', encoding="utf-8")
      rep = py_pit.run_mutation_suite(
          repo, "noop.py", f"{sys.executable} -c pass", jobs=1, k_runs=1)
      self.assertEqual(rep["baseline_status"], "PASS")
      self.assertEqual(rep["total"], 0)
      self.assertEqual((rep["score_bps"], rep["score_pct"]), (10000, 100.0))
      self.assertEqual((rep["survivors"], rep["flaky_mutants"], rep["verdict"]), ([], [], "pass"))


class PyPitReportFormatAndLinesFilterTests(unittest.TestCase):
  """Table-driven behaviour tests for format_markdown defaults/survivors and _parse_lines."""

  _BASE_REPORT = {
      "target": "pkg/mod.py",
      "verdict": "warn",
      "baseline_status": "PASS",
      "score_bps": 5000,
      "total": 4,
      "killed": 2,
      "timeout": 0,
      "survived": 2,
      "flaky": 0,
      "elapsed_s": 1.25,
  }

  def test_format_markdown_k_runs_default_and_survivor_table(self):
    survivor = {"line": 7, "col": 9, "kind": "int_const", "description": "1 -> 0"}
    table = [
        ("missing_k_runs_renders_one", {}, ["K=1"], ["K=0", "## Survivors"]),
        ("explicit_k_runs_is_rendered", {"k_runs": 3}, ["K=3"], ["K=1", "## Survivors"]),
        ("empty_survivor_list_omits_section", {"survivors": []}, ["K=1"], ["## Survivors"]),
        (
            "survivor_entry_renders_line_kind_description",
            {"survivors": [survivor]},
            ["## Survivors (top 20)", "- L7:9 `int_const` `1 -> 0`"],
            [],
        ),
        (
            "survivor_section_capped_at_twenty",
            {"survivors": [dict(survivor, line=i) for i in range(25)]},
            ["- L0:9 `int_const` `1 -> 0`", "- L19:9 `int_const` `1 -> 0`"],
            ["- L20:9 `int_const` `1 -> 0`"],
        ),
    ]
    for name, extra, must_have, must_not in table:
      md = py_pit.format_markdown(dict(self._BASE_REPORT, **extra))
      for needle in must_have:
        self.assertIn(needle, md, f"{name}: missing {needle!r} in:\n{md}")
      for needle in must_not:
        self.assertNotIn(needle, md, f"{name}: unexpected {needle!r} in:\n{md}")

  def test_parse_lines_cli_filter_table(self):
    table = [
        ("empty_spec_is_none", "", None),
        ("none_spec_is_none", None, None),
        ("single_line", "12", {12}),
        ("inclusive_range", "3-5", {3, 4, 5}),
        ("list_with_blank_part_and_trailing_comma", "10, , 12,", {10, 12}),
        ("whitespace_around_range_and_number", "  7 - 8 , 1 ", {7, 8, 1}),
        ("duplicates_collapse_to_set", "4,4-5", {4, 5}),
    ]
    for name, spec, expected in table:
      self.assertEqual(py_pit._parse_lines(spec), expected, name)

  def test_jobs_zero_uses_a_one_worker_pool(self):
    import concurrent.futures
    from unittest import mock
    with tempfile.TemporaryDirectory() as d:
      repo = Path(d) / "repo"
      repo.mkdir()
      (repo / "calc.py").write_text("def f(x):\n  return x + 1\n", encoding="utf-8")
      real = concurrent.futures.ThreadPoolExecutor
      seen = []

      def spy(*a, **kw):
        seen.append(kw.get("max_workers", a[0] if a else None))
        return real(*a, **kw)

      with mock.patch.object(py_pit.concurrent.futures, "ThreadPoolExecutor", spy):
        rep = py_pit.run_mutation_suite(
            repo, "calc.py", f"{sys.executable} -c pass", jobs=0, k_runs=1, max_mutants=1)
      self.assertEqual(seen, [1])
      self.assertEqual((rep["baseline_status"], rep["total"], rep["survived"]), ("PASS", 1, 1))

  def test_worker_count_clamp_table_on_zero_mutant_target(self):
    """Killers for both `int_const 1->0` sites of the worker-count clamp (L302:
    `worker_count = max(1, min(jobs, len(mutants) or 1))`):
    - the `max(1, ...)` floor: with a zero-mutable-site target OR jobs <= 0 the
      pool must still be built with exactly one worker (a 0-worker pool raises
      ValueError and would silently report zero mutants / 10000 bps);
    - the `len(mutants) or 1` clamp: on a zero-mutant target the worker count is
      still compared against the 1 floor, never against 0.
    """

    class _SpyJobs:
      """Comparable stand-in for `jobs` that records every int it is compared with."""

      def __init__(self):
        self.compared = []

      def __gt__(self, other):
        self.compared.append(other)
        return False

      def __lt__(self, other):
        self.compared.append(other)
        return True

    with tempfile.TemporaryDirectory() as td:
      td_p = Path(td)
      # `plain.py` has no mutable AST site: no int 0/1, bool, binop, compare or boolop.
      (td_p / "plain.py").write_text('def f():\n  return "ok"\n', encoding="utf-8")
      (td_p / "test_plain.py").write_text(
          "import unittest, plain\n"
          "class T(unittest.TestCase):\n"
          "  def test_ok(self):\n"
          "    self.assertEqual(plain.f(), 'ok')\n"
          "if __name__ == '__main__': unittest.main()\n",
          encoding="utf-8",
      )
      plain_cmd = f"{sys.executable} -m unittest test_plain.py"
      # (a) jobs <= 0 and a positive jobs value all keep the 1-worker floor
      for jobs in (0, -2, 3):
        rep = py_pit.run_mutation_suite(td_p, "plain.py", plain_cmd, jobs=jobs)
        self.assertEqual(rep["verdict"], "pass", (jobs, rep))
        self.assertEqual((rep["total"], rep["mutants"]), (0, []), (jobs, rep))
        self.assertEqual(rep["score_bps"], 10000, (jobs, rep))
      # (b) the zero-mutant clamp feeds the comparison with 1, not with 0
      spy = _SpyJobs()
      rep = py_pit.run_mutation_suite(td_p, "plain.py", plain_cmd, jobs=spy)
      self.assertEqual(rep["verdict"], "pass", rep)
      self.assertEqual((rep["total"], rep["mutants"]), (0, []), rep)
      self.assertIn(1, spy.compared, "worker count must be compared against the 1 floor")
      self.assertNotIn(0, spy.compared, "zero-mutant clamp must not degrade to 0")
      # (a) repeated on a mutable target: jobs <= 0 still evaluates every mutant
      (td_p / "calc.py").write_text("def f(x):\n  return x + 1\n", encoding="utf-8")
      (td_p / "test_calc.py").write_text(
          "import unittest, calc\n"
          "class T(unittest.TestCase):\n"
          "  def test_ok(self):\n"
          "    self.assertEqual(calc.f(1), 2)\n"
          "if __name__ == '__main__': unittest.main()\n",
          encoding="utf-8",
      )
      calc_cmd = f"{sys.executable} -m unittest test_calc.py"
      for jobs in (0, -2):
        rep = py_pit.run_mutation_suite(td_p, "calc.py", calc_cmd, jobs=jobs, max_mutants=1)
        self.assertEqual(rep["verdict"], "pass", (jobs, rep))
        self.assertEqual((rep["total"], len(rep["mutants"])), (1, 1), (jobs, rep))
        self.assertEqual(rep["score_bps"], 10000, (jobs, rep))


class PyPitSiteFilterAndDeadlineTests(unittest.TestCase):
  """Kills the surviving `only=` filter, deadline guard and `unchecked` mutants of
  `run_mutation_suite` (L260 `... in only`, L295 `stop.is_set() or (deadline ...)`,
  L349 `m.mutant_id not in done`) using observable report fields only."""

  _MODULE = (
      "def f(x):\n"
      "  return x + 1\n"
      "\n"
      "def g(y):\n"
      "  return y * 2\n"
      "\n"
      "def h(z):\n"
      "  return z - 3\n"
  )

  def _repo(self, tmp):
    repo = Path(tmp) / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text(self._MODULE, encoding="utf-8")
    return repo

  @staticmethod
  def _keys():
    """Site keys (line, col, kind, description) of every mutable site in the fixture."""
    sites = py_pit._collect_mutant_sites(PyPitSiteFilterAndDeadlineTests._MODULE)
    return [(m.line, m.col, m.kind, m.description) for m in sites]

  def test_only_filter_keeps_exactly_the_selected_site(self):
    keys = self._keys()
    self.assertGreaterEqual(len(keys), 3, "fixture must expose several distinct sites")
    self.assertEqual(len(set(keys)), len(keys), "fixture site keys must be unique")
    chosen = {keys[0]}
    with tempfile.TemporaryDirectory() as d:
      repo = self._repo(d)
      rep = py_pit.run_mutation_suite(
          repo, "calc.py", f"{sys.executable} -c pass", jobs=1, k_runs=1, only=chosen)
      self.assertEqual(rep["baseline_status"], "PASS")
      # `in only` keeps exactly the selected site; `not in only` would keep the other N-1.
      self.assertEqual(rep["total"], len(chosen), rep)
      self.assertEqual([py_pit.site_key(r) for r in rep["mutants"]], [keys[0]], rep)
      # Filtered-out sites are dropped before scoring, so nothing is left unchecked.
      self.assertEqual(rep["unchecked"], [], rep)
      self.assertEqual((rep["killed"], rep["survived"], rep["flaky"]), (0, 1, 0), rep)
      self.assertEqual((rep["score_bps"], rep["verdict"]), (0, "pass"), rep)

  def test_deadline_guard_skips_remaining_mutants_and_lists_them_unchecked(self):
    import time
    keys = self._keys()
    self.assertGreaterEqual(len(keys), 2, "fixture must expose several distinct sites")
    # (case name, deadline offset in seconds, expected total, expected unchecked site keys)
    cases = [
        ("expired_deadline_skips_every_mutant", -60.0, 0, keys),
        ("future_deadline_evaluates_every_mutant", 600.0, len(keys), []),
    ]
    for name, offset, exp_total, exp_unchecked in cases:
      with tempfile.TemporaryDirectory() as d:
        repo = self._repo(d)
        rep = py_pit.run_mutation_suite(
            repo, "calc.py", f"{sys.executable} -c pass",
            jobs=1, k_runs=1, deadline=time.monotonic() + offset)
        self.assertEqual(rep["baseline_status"], "PASS", name)
        # An already-past deadline stops before every mutant; a future one starts them all.
        self.assertEqual(rep["total"], exp_total, (name, rep))
        self.assertEqual(len(rep["mutants"]), exp_total, name)
        # `unchecked` is exactly the set of mutants that never started, never the finished ones.
        self.assertEqual([py_pit.site_key(u) for u in rep["unchecked"]], exp_unchecked, name)
        self.assertEqual(
            [u["kind"] for u in rep["unchecked"]], [k[2] for k in exp_unchecked], name)
        self.assertEqual(rep["score_bps"], 10000 if exp_total == 0 else 0, name)
        self.assertEqual(rep["verdict"], "pass", name)

  def test_deadline_guard_is_inclusive_at_the_exact_deadline_instant(self):
    """A deadline equal to the clock is already expired (`>=`, never `>`).

    The frozen clock makes the boundary deterministic: `time.monotonic() >= deadline`
    must break before the first mutant, so all sites are reported as unchecked.
    """
    import types
    keys = self._keys()
    self.assertGreaterEqual(len(keys), 2, "fixture must expose several distinct sites")
    frozen = types.SimpleNamespace(monotonic=lambda: 1000.0)
    with tempfile.TemporaryDirectory() as d:
      repo = self._repo(d)
      with mock.patch.object(py_pit, "time", frozen):
        rep = py_pit.run_mutation_suite(
            repo, "calc.py", f"{sys.executable} -c pass",
            jobs=1, k_runs=1, deadline=1000.0)
    self.assertEqual(rep["baseline_status"], "PASS", rep)
    self.assertEqual(rep["total"], 0, rep)
    self.assertEqual(rep["mutants"], [], rep)
    self.assertEqual([py_pit.site_key(u) for u in rep["unchecked"]], keys, rep)
    self.assertEqual((rep["killed"], rep["timeout"], rep["survived"], rep["flaky"]), (0, 0, 0, 0), rep)
    self.assertEqual((rep["score_bps"], rep["verdict"]), (10000, "pass"), rep)


if __name__ == "__main__":
  unittest.main()
