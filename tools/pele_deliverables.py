#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 AI Kit LLC
"""Zero-dependency deterministic deliverable builders for PELE tasks.

Eliminates multi-turn openpyxl/LibreOffice XML cache-patching loops by writing
spec-compliant OOXML `.xlsx` workbooks (with BOTH live `<f>` formulas and
cached `<v>` values), validated `results.json`, and verified `.zip` bundles
in one deterministic Python call or CLI invocation.
"""
import argparse
import json
import math
import os
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

_XML_ATTR_ESCAPES = {'"': "&quot;"}
_XML_ILLEGAL_ORDINALS = {i: None for i in range(32) if i not in (9, 10, 13)}


def _xml_clean(text: str) -> str:
  """Drops characters illegal in XML 1.0 so the workbook stays zero-error."""
  return text.translate(_XML_ILLEGAL_ORDINALS)


_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
    "{sheet_overrides}"
    "</Types>"
)
_ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
    "</Relationships>"
)


def _col_letter(col_idx: int) -> str:
  """1-indexed column number -> Excel column letters (1 -> A, 27 -> AA)."""
  if col_idx < 1:
    raise ValueError(f"col_idx must be >= 1, got {col_idx}")
  out = []
  n = col_idx
  while n > 0:
    n, rem = divmod(n - 1, 26)
    out.append(chr(ord("A") + rem))
  return "".join(reversed(out))


def _render_cell(ref: str, val) -> str:
  """Renders one OOXML `<c>` cell.

  Supported cell values:
  - `dict` with `{"f": "SUM(B2:B5)", "v": 100.0}`: live formula + cached value.
  - `bool`: OOXML boolean cell.
  - `int`/`float`: numeric cell (rejects NaN/Inf).
  - `str` starting with `=`: formula cell without cached value.
  - any other value: inline string cell (`t="inlineStr"`).
  """
  if isinstance(val, dict) and "f" in val:
    formula = str(val["f"]).lstrip("=")
    cached = val.get("v")
    if cached is None:
      return f'<c r="{ref}"><f>{escape(_xml_clean(formula))}</f></c>'
    if isinstance(cached, bool):
      return f'<c r="{ref}" t="b"><f>{escape(_xml_clean(formula))}</f><v>{1 if cached else 0}</v></c>'
    if isinstance(cached, (int, float)):
      fv = float(cached)
      if not math.isfinite(fv):
        raise ValueError(f"non-finite cached formula value at {ref}: {cached!r}")
      return f'<c r="{ref}"><f>{escape(_xml_clean(formula))}</f><v>{fv}</v></c>'
    return (
        f'<c r="{ref}" t="str"><f>{escape(_xml_clean(formula))}</f>'
        f"<v>{escape(_xml_clean(str(cached)))}</v></c>"
    )
  if isinstance(val, bool):
    return f'<c r="{ref}" t="b"><v>{1 if val else 0}</v></c>'
  if isinstance(val, (int, float)):
    fv = float(val)
    if not math.isfinite(fv):
      raise ValueError(f"non-finite numeric cell value at {ref}: {val!r}")
    return f'<c r="{ref}"><v>{fv}</v></c>'
  if isinstance(val, str) and val.startswith("="):
    return f'<c r="{ref}"><f>{escape(_xml_clean(val[1:]))}</f></c>'
  text = "" if val is None else str(val)
  return f'<c r="{ref}" t="inlineStr"><is><t>{escape(_xml_clean(text))}</t></is></c>'


def _render_sheet_xml(rows: list[list]) -> str:
  row_chunks = []
  for r_idx, row in enumerate(rows, 1):
    cells = [
        _render_cell(f"{_col_letter(c_idx)}{r_idx}", val)
        for c_idx, val in enumerate(row, 1)
        if val is not None
    ]
    if cells:
      row_chunks.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
  return (
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
      f"<sheetData>{''.join(row_chunks)}</sheetData>"
      "</worksheet>"
  )


def write_xlsx(path: str | Path, sheets: dict[str, list[list]]) -> Path:
  """Writes a valid, zero-error OOXML `.xlsx` workbook from `{sheet_name: rows}`."""
  if not sheets:
    raise ValueError("sheets must be a non-empty dict of {sheet_name: rows}")
  out_path = Path(path)
  out_path.parent.mkdir(parents=True, exist_ok=True)
  sheet_names = list(sheets.keys())
  overrides = []
  wb_sheets = []
  wb_rels = []
  with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for idx, name in enumerate(sheet_names, 1):
      safe_name = str(name)[:31] or f"Sheet{idx}"
      part = f"xl/worksheets/sheet{idx}.xml"
      overrides.append(
          f'<Override PartName="/{part}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
      )
      wb_sheets.append(
          f'<sheet name="{escape(_xml_clean(safe_name), _XML_ATTR_ESCAPES)}" sheetId="{idx}" r:id="rId{idx}"/>'
      )
      wb_rels.append(
          f'<Relationship Id="rId{idx}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{idx}.xml"/>'
      )
      zf.writestr(part, _render_sheet_xml(sheets[name]))
    zf.writestr("[Content_Types].xml", _CONTENT_TYPES.format(sheet_overrides="".join(overrides)))
    zf.writestr("_rels/.rels", _ROOT_RELS)
    zf.writestr(
        "xl/workbook.xml",
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{''.join(wb_sheets)}</sheets></workbook>",
    )
    zf.writestr(
        "xl/_rels/workbook.xml.rels",
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{''.join(wb_rels)}</Relationships>",
    )
  return out_path


def write_json_checked(path: str | Path, data: dict, required_keys: list[str] | None = None) -> Path:
  """Writes JSON rejecting NaN/Inf and asserting all required keys exist."""
  if required_keys:
    missing = [k for k in required_keys if k not in data]
    if missing:
      raise ValueError(f"missing required keys: {missing}")
  text = json.dumps(data, indent=2, allow_nan=False) + "\n"
  out_path = Path(path)
  out_path.parent.mkdir(parents=True, exist_ok=True)
  out_path.write_text(text, encoding="utf-8")
  return out_path


def write_zip_checked(path: str | Path, files: dict[str, str | Path]) -> Path:
  """Packages `{arcname: file_path}` into a deterministic zip verifying non-empty members."""
  if not files:
    raise ValueError("files must be non-empty")
  out_path = Path(path)
  out_path.parent.mkdir(parents=True, exist_ok=True)
  with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for arcname, src in files.items():
      src_path = Path(src)
      if not src_path.is_file() or src_path.stat().st_size == 0:
        raise ValueError(f"zip member {arcname!r} missing or empty at {src_path}")
      zf.write(src_path, arcname=arcname)
  return out_path


def main(argv=None) -> int:
  ap = argparse.ArgumentParser(description=__doc__)
  sub = ap.add_subparsers(dest="cmd", required=True)
  p_x = sub.add_parser("xlsx", help="build .xlsx from JSON spec {sheet_name: rows}")
  p_x.add_argument("--spec", required=True)
  p_x.add_argument("--out", required=True)
  p_z = sub.add_parser("zip", help="package files into verified .zip")
  p_z.add_argument("--out", required=True)
  p_z.add_argument("files", nargs="+", help="file paths to package by basename")
  args = ap.parse_args(argv)
  if args.cmd == "xlsx":
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    write_xlsx(args.out, spec)
    print(f"wrote {args.out} ({os.path.getsize(args.out)} bytes)")
    return 0
  if args.cmd == "zip":
    mapping = {os.path.basename(f): f for f in args.files}
    write_zip_checked(args.out, mapping)
    print(f"wrote {args.out} ({os.path.getsize(args.out)} bytes)")
    return 0
  return 1


if __name__ == "__main__":
  sys.exit(main())
