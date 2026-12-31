# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""The notebook checker must catch the failures it exists for."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import check_notebook  # noqa: E402


class CheckNotebook(unittest.TestCase):

  def _run(self, mutate):
    nb = json.load(open(os.path.join(ROOT, "notebooks", "colab_quickstart.ipynb")))
    mutate(nb)
    cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as d:
      os.makedirs(os.path.join(d, "notebooks"))
      json.dump(nb, open(os.path.join(d, "notebooks", "colab_quickstart.ipynb"), "w"))
      os.chdir(d)
      try:
        return check_notebook.check("notebooks/colab_quickstart.ipynb")
      finally:
        os.chdir(cwd)

  def test_committed_notebook_is_clean(self):
    self.assertEqual(self._run(lambda nb: None), [])

  def test_secret_literal_is_rejected(self):
    def m(nb):
      nb["cells"][3]["source"].append("key = 'AIza" + "A" * 30 + "'\n")
    self.assertTrue(any("secret" in e for e in self._run(m)))

  def test_outputs_are_rejected(self):
    def m(nb):
      nb["cells"][1]["outputs"] = [{"output_type": "stream", "name": "stdout", "text": ["x"]}]
    self.assertTrue(any("outputs" in e for e in self._run(m)))

  def test_syntax_error_is_rejected(self):
    def m(nb):
      nb["cells"][4]["source"] = ["def broken(:\n"]
    self.assertTrue(any("syntax" in e for e in self._run(m)))

  def _main(self, nb=None):
    """Run check_notebook.main() in a temp cwd; return (exit_code, stdout)."""
    cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as d:
      os.makedirs(os.path.join(d, "notebooks"))
      if nb is not None:
        path = os.path.join(d, "notebooks", "colab_quickstart.ipynb")
        with open(path, "w") as fh:
          json.dump(nb, fh)
      os.chdir(d)
      buf = io.StringIO()
      try:
        with contextlib.redirect_stdout(buf):
          rc = check_notebook.main()
      finally:
        os.chdir(cwd)
    return rc, buf.getvalue()

  def _clean_nb(self):
    with open(os.path.join(ROOT, "notebooks", "colab_quickstart.ipynb")) as fh:
      return json.load(fh)

  def test_main_table(self):
    clean = self._clean_nb()
    dirty = self._clean_nb()
    dirty["cells"][1]["outputs"] = [{"output_type": "stream", "name": "stdout", "text": ["x"]}]
    cases = [
        (None, 1, "no notebooks found", None),
        (clean, 0, "ok   notebooks/colab_quickstart.ipynb", "FAIL"),
        (dirty, 1, "FAIL notebooks/colab_quickstart.ipynb", "ok   "),
    ]
    for nb, want_rc, want_out, forbid in cases:
      rc, out = self._main(nb)
      self.assertEqual(rc, want_rc, out)
      self.assertIn(want_out, out)
      if forbid is not None:
        self.assertNotIn(forbid, out)

  def test_script_entrypoint(self):
    """Running the file as a script must dispatch main() through sys.exit()."""
    script = os.path.join(ROOT, "tools", "check_notebook.py")
    with tempfile.TemporaryDirectory() as d:
      os.makedirs(os.path.join(d, "notebooks"))
      empty = subprocess.run([sys.executable, script], cwd=d, capture_output=True, text=True)
      self.assertEqual(empty.returncode, 1, empty.stdout + empty.stderr)
      self.assertIn("no notebooks found", empty.stdout)
      with open(os.path.join(d, "notebooks", "colab_quickstart.ipynb"), "w") as fh:
        json.dump(self._clean_nb(), fh)
      ok = subprocess.run([sys.executable, script], cwd=d, capture_output=True, text=True)
      self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
      self.assertIn("ok   notebooks/colab_quickstart.ipynb", ok.stdout)

  def test_notebook_pins_match_requirements(self):
    with open(os.path.join(ROOT, "requirements.txt")) as fh:
      pins = [line.strip() for line in fh if "==" in line and not line.startswith("#")]
    with open(os.path.join(ROOT, "notebooks", "colab_quickstart.ipynb")) as fh:
      nb = json.load(fh)
    text = "\n".join("".join(c["source"]) for c in nb["cells"])
    for pin in pins:
      self.assertIn(pin, text)


if __name__ == "__main__":
  unittest.main()
