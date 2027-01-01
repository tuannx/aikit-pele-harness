# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Offline checks for archive and Office deliverable validation."""
import os
import tempfile
import unittest
import zipfile

import verify
from local_session import LocalSession


class NoPythonSession(LocalSession):
  """Simulates a task container whose python3 is unavailable."""

  async def exec(self, command, timeout_sec=120):
    if command.startswith("python3 -c"):
      return {
          "exit_code": 127,
          "output": "python3: command not found\n",
          "truncated": False,
          "timed_out": False,
      }
    return await super().exec(command, timeout_sec=timeout_sec)


def write_zip(path, names):
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with zipfile.ZipFile(path, "w") as archive:
    for name in names:
      body = "<root/>" if name.endswith((".xml", ".rels")) else "content"
      archive.writestr(name, body)


class OfficeFormatTests(unittest.IsolatedAsyncioTestCase):

  async def test_pptx_is_a_recognized_deliverable_and_needs_office_parts(self):
    spec = verify.spec_from_instruction(
        "Write `output/slides.pptx`.", "/app")
    self.assertEqual(spec["files"], ["/app/output/slides.pptx"])
    with tempfile.TemporaryDirectory() as d:
      path = os.path.join(d, "slides.pptx")
      write_zip(path, ["junk.txt"])
      gaps = await verify.check(
          LocalSession("x", d, quiet=True),
          {"files": [path], "dirs": [], "members": []},
      )
      self.assertTrue(any("standard Office parts" in gap for gap in gaps), gaps)

  async def test_valid_docx_xlsx_and_pptx_parts_pass(self):
    cases = {
        "a.docx": ["[Content_Types].xml", "word/document.xml"],
        "a.xlsx": ["[Content_Types].xml", "xl/workbook.xml"],
        "a.pptx": ["[Content_Types].xml", "ppt/presentation.xml"],
    }
    with tempfile.TemporaryDirectory() as d:
      for name, members in cases.items():
        path = os.path.join(d, name)
        write_zip(path, members)
        self.assertEqual(await verify.check(
            LocalSession("x", d, quiet=True),
            {"files": [path], "dirs": [], "members": []},
        ), [], name)

  async def test_zip_with_missing_named_member_still_reports_a_gap(self):
    with tempfile.TemporaryDirectory() as d:
      path = os.path.join(d, "submission.zip")
      write_zip(path, ["results.json"])
      gaps = await verify.check(
          LocalSession("x", d, quiet=True),
          {"files": [path], "dirs": [], "members": ["results.json", "report.md"]},
      )
      self.assertTrue(any("report.md" in gap for gap in gaps), gaps)

  async def test_malformed_office_xml_is_reported(self):
    with tempfile.TemporaryDirectory() as d:
      path = os.path.join(d, "broken.xlsx")
      with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "this is not XML")
        archive.writestr("xl/workbook.xml", "<root/>")
      gaps = await verify.check(
          LocalSession("x", d, quiet=True),
          {"files": [path], "dirs": [], "members": []},
      )
      self.assertTrue(any("malformed XML" in gap for gap in gaps), gaps)

  async def test_no_python_fallback_still_checks_directory_deliverables(self):
    with tempfile.TemporaryDirectory() as d:
      out = os.path.join(d, "output")
      os.makedirs(out)
      spec = {"files": [], "dirs": [out + "/"], "members": []}
      gaps = await verify.check(NoPythonSession("x", d, quiet=True), spec)
      self.assertTrue(any("no non-empty" in gap for gap in gaps), gaps)
      with open(os.path.join(out, "report.md"), "w") as handle:
        handle.write("done")
      self.assertEqual(
          await verify.check(NoPythonSession("x", d, quiet=True), spec), [])

  async def test_xlsx_formula_error_is_flagged_and_clean_passes(self):
    with tempfile.TemporaryDirectory() as d:
      bad = os.path.join(d, "calc.xlsx")
      with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            "<worksheet><sheetData><row><c t='e'><v>#DIV/0!</v></c></row></sheetData></worksheet>",
        )
      gaps = await verify.check(
          LocalSession("x", d, quiet=True),
          {"files": [bad], "dirs": [], "members": []},
      )
      self.assertTrue(any("#DIV/0!" in g for g in gaps), gaps)

      good = os.path.join(d, "clean.xlsx")
      with zipfile.ZipFile(good, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            "<worksheet><sheetData><row><c><v>42.5</v></c></row></sheetData></worksheet>",
        )
      self.assertEqual(
          await verify.check(
              LocalSession("x", d, quiet=True),
              {"files": [good], "dirs": [], "members": []},
          ),
          [],
      )

  async def test_xlsx_live_formula_requirement_enforced_only_when_requested(self):
    with tempfile.TemporaryDirectory() as d:
      no_formula = os.path.join(d, "static.xlsx")
      with zipfile.ZipFile(no_formula, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            "<worksheet><sheetData><row><c><v>42.5</v></c></row></sheetData></worksheet>",
        )
      # Requested live formulas, none present -> gap
      gaps = await verify.check(
          LocalSession("x", d, quiet=True),
          {"files": [no_formula], "dirs": [], "members": [], "xlsx_formulas": True},
      )
      self.assertTrue(any("no live Excel formulas" in g for g in gaps), gaps)
      # Not requested -> passes
      self.assertEqual(
          await verify.check(
              LocalSession("x", d, quiet=True),
              {"files": [no_formula], "dirs": [], "members": [], "xlsx_formulas": False},
          ),
          [],
      )

      # With a live <f> formula -> passes when requested
      with_formula = os.path.join(d, "dynamic.xlsx")
      with zipfile.ZipFile(with_formula, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            "<worksheet><sheetData><row><c><f>SUM(A1:A2)</f><v>42.5</v></c></row></sheetData></worksheet>",
        )
      self.assertEqual(
          await verify.check(
              LocalSession("x", d, quiet=True),
              {"files": [with_formula], "dirs": [], "members": [], "xlsx_formulas": True},
          ),
          [],
      )

      # Non-.xlsx file must ignore xlsx_formulas even when True
      json_file = os.path.join(d, "ok.json")
      with open(json_file, "w") as fh:
        fh.write('{"v": 1}')
      self.assertEqual(
          await verify.check(
              LocalSession("x", d, quiet=True),
              {"files": [json_file], "dirs": [], "members": [], "xlsx_formulas": True},
          ),
          [],
      )

  async def test_json_malformed_nan_placeholder_and_py_syntax_flagged(self):
    with tempfile.TemporaryDirectory() as d:
      cases = [
          ("bad.json", "{not valid", "not valid JSON"),
          ("nan.json", '{"x": NaN}', "non-finite float"),
          ("todo.json", '{"x": "TODO"}', "placeholder string"),
          ("broken.py", "def f(:\n  pass\n", "Python syntax error"),
      ]
      for fname, body, needle in cases:
        p = os.path.join(d, fname)
        with open(p, "w") as fh:
          fh.write(body)
        gaps = await verify.check(
            LocalSession("x", d, quiet=True),
            {"files": [p], "dirs": [], "members": []},
        )
        self.assertTrue(any(needle in g for g in gaps), (fname, gaps))
      good_py = os.path.join(d, "good.py")
      with open(good_py, "w") as fh:
        fh.write("def f(x):\n  return x + 1\n")
      self.assertEqual(
          await verify.check(
              LocalSession("x", d, quiet=True),
              {"files": [good_py], "dirs": [], "members": []},
          ),
          [],
      )

  async def test_dir_check_empty_and_nonempty_and_zip_all_missing_or_empty_member(self):
    with tempfile.TemporaryDirectory() as d:
      out = os.path.join(d, "output")
      os.makedirs(out)
      spec_dir = {"files": [], "dirs": [out + "/"], "members": []}
      # n == 0 -> gap
      gaps0 = await verify.check(LocalSession("x", d, quiet=True), spec_dir)
      self.assertTrue(any("no non-empty" in g for g in gaps0), gaps0)
      # n == 1 -> pass
      with open(os.path.join(out, "a.txt"), "w") as fh:
        fh.write("ok")
      self.assertEqual(await verify.check(LocalSession("x", d, quiet=True), spec_dir), [])
      # n == 2 -> pass
      with open(os.path.join(out, "b.txt"), "w") as fh:
        fh.write("ok2")
      self.assertEqual(await verify.check(LocalSession("x", d, quiet=True), spec_dir), [])

      # Zip with ALL requested members missing AND an empty member
      zpath = os.path.join(d, "bundle.zip")
      with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("zero.txt", "")
      gaps_z = await verify.check(
          LocalSession("x", d, quiet=True),
          {"files": [zpath], "dirs": [], "members": ["a.json", "b.md"]},
      )
      self.assertTrue(any("a.json" in g for g in gaps_z), gaps_z)
      self.assertTrue(any("empty files" in g for g in gaps_z), gaps_z)

      # Non-zip regular file does not trigger zip member check
      txt = os.path.join(d, "plain.txt")
      with open(txt, "w") as fh:
        fh.write("hello")
      self.assertEqual(
          await verify.check(
              LocalSession("x", d, quiet=True),
              {"files": [txt], "dirs": [], "members": ["other.json"]},
          ),
          [],
      )

  async def test_valid_json_with_no_bad_value_passes(self):
    """A clean .json deliverable must produce no gap at all.

    Kills the `f.endswith('.json') or r.get('json_bad_val')` mutant: with `or`
    every .json file is flagged as holding an invalid value.
    """
    with tempfile.TemporaryDirectory() as d:
      p = os.path.join(d, "ok.json")
      with open(p, "w") as fh:
        fh.write('{"results": [1, 2], "note": "fine"}')
      self.assertEqual(
          await verify.check(
              LocalSession("x", d, quiet=True),
              {"files": [p], "dirs": [], "members": []},
          ),
          [],
      )

  async def test_zip_reports_every_missing_member_and_ignores_nested_zip_names(self):
    """A partial miss reports each absent member; `.zip` names are never required.

    Pins the exact `missing` guard after the tautological
    `len(missing) < len(want) + 1` bound was removed: one, several, and
    all-but-one missing members must each produce a gap, while a spec member
    that is itself a `.zip` is filtered out of `want` and never reported.
    """
    with tempfile.TemporaryDirectory() as d:
      path = os.path.join(d, "submission.zip")
      write_zip(path, ["results.json"])
      spec = {
          "files": [path], "dirs": [],
          "members": ["results.json", "report.md", "metrics.csv", "inner.zip"],
      }
      gaps = await verify.check(LocalSession("x", d, quiet=True), spec)
      joined = " | ".join(gaps)
      self.assertTrue(any("report.md" in g for g in gaps), gaps)
      self.assertTrue(any("metrics.csv" in g for g in gaps), gaps)
      self.assertNotIn("inner.zip", joined, gaps)
      self.assertNotIn("results.json", joined, gaps)

      # want empty (only nested .zip names requested) -> no member gap at all.
      self.assertEqual(
          await verify.check(
              LocalSession("x", d, quiet=True),
              {"files": [path], "dirs": [], "members": ["inner.zip"]},
          ),
          [],
      )

  async def test_zip_with_all_named_members_present_passes(self):
    """Every named member present -> no gap.

    Kills the `missing or len(missing) < len(want) + 1` mutant: with `or`, an
    empty `missing` list still trips the bound and reports a phantom gap.
    """
    with tempfile.TemporaryDirectory() as d:
      path = os.path.join(d, "submission.zip")
      write_zip(path, ["results.json", "report.md"])
      self.assertEqual(
          await verify.check(
              LocalSession("x", d, quiet=True),
              {"files": [path], "dirs": [], "members": ["results.json", "report.md"]},
          ),
          [],
      )

  async def test_office_file_is_not_asked_for_zip_members(self):
    """`members` applies to .zip bundles only; a valid .xlsx ignores them.

    Kills the `f.endswith('.zip') or 'members' in r` mutant: Office files carry
    `members` in the check payload, so with `or` a valid .xlsx reports missing
    archive members it was never required to hold.
    """
    with tempfile.TemporaryDirectory() as d:
      path = os.path.join(d, "book.xlsx")
      write_zip(path, ["[Content_Types].xml", "xl/workbook.xml"])
      self.assertEqual(
          await verify.check(
              LocalSession("x", d, quiet=True),
              {"files": [path], "dirs": [], "members": ["ghost.csv"]},
          ),
          [],
      )

  async def test_noisy_stdout_json_is_parsed_from_the_last_line_only(self):
    """A banner before the JSON line must not demote the check to the ls fallback.

    Kills the `splitlines()[-1]` -> `splitlines()[0]` mutant: index 0 is the
    banner, JSON parsing fails, and the `test -s` fallback silently drops the
    invalid-value gap the python check reports.
    """

    class NoisySession(LocalSession):
      async def exec(self, command, timeout_sec=120):
        res = await super().exec(command, timeout_sec=timeout_sec)
        res["output"] = "warning: banner line\n" + res["output"]
        return res

    with tempfile.TemporaryDirectory() as d:
      p = os.path.join(d, "todo.json")
      with open(p, "w") as fh:
        fh.write('{"x": "TODO"}')
      gaps = await verify.check(
          NoisySession("x", d, quiet=True),
          {"files": [p], "dirs": [], "members": []},
      )
      self.assertTrue(any("placeholder string" in g for g in gaps), gaps)

  async def test_no_python_find_without_exit_code_is_an_empty_dir_not_a_tool_error(self):
    """Missing `exit_code` in a find result defaults to success (0).

    Kills the `r.get('exit_code', 0) != 0` default-value mutant: with a default
    of 1 an empty directory is misreported as 'could not be inspected'.
    """

    class NoExitCodeSession(NoPythonSession):
      async def exec(self, command, timeout_sec=120):
        if "find " in command:
          return {"output": "", "truncated": False, "timed_out": False}
        return await super().exec(command, timeout_sec=timeout_sec)

    with tempfile.TemporaryDirectory() as d:
      out = os.path.join(d, "output")
      os.makedirs(out)
      gaps = await verify.check(
          NoExitCodeSession("x", d, quiet=True),
          {"files": [], "dirs": [out + "/"], "members": []},
      )
      self.assertTrue(any("no non-empty" in g for g in gaps), gaps)
      self.assertFalse(any("could not be inspected" in g for g in gaps), gaps)

  async def test_nopython_file_fallback_and_find_error_and_noisy_stdout(self):
    class NoisySession(LocalSession):
      async def exec(self, command, timeout_sec=120):
        res = await super().exec(command, timeout_sec=timeout_sec)
        res["output"] = "warning: banner line\n" + res["output"]
        return res

    class BrokenFindSession(NoPythonSession):
      async def exec(self, command, timeout_sec=120):
        if "find " in command:
          return {"exit_code": 2, "output": "", "truncated": False, "timed_out": False}
        return await super().exec(command, timeout_sec=timeout_sec)

    with tempfile.TemporaryDirectory() as d:
      f = os.path.join(d, "out.txt")
      # No-python explicit file missing -> gap; then present -> pass
      gaps_m = await verify.check(
          NoPythonSession("x", d, quiet=True),
          {"files": [f], "dirs": [], "members": []},
      )
      self.assertTrue(any("missing or empty" in g for g in gaps_m), gaps_m)
      with open(f, "w") as fh:
        fh.write("data")
      self.assertEqual(
          await verify.check(
              NoPythonSession("x", d, quiet=True),
              {"files": [f], "dirs": [], "members": []},
          ),
          [],
      )
      # Noisy stdout before JSON still parses last line
      self.assertEqual(
          await verify.check(
              NoisySession("x", d, quiet=True),
              {"files": [f], "dirs": [], "members": []},
          ),
          [],
      )
      # Broken find exit code reported clearly
      gaps_bf = await verify.check(
          BrokenFindSession("x", d, quiet=True),
          {"files": [], "dirs": [d + "/"], "members": []},
      )
      self.assertTrue(any("could not be inspected" in g for g in gaps_bf), gaps_bf)


if __name__ == "__main__":
  unittest.main()
