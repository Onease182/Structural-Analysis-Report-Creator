#!/usr/bin/env python3
"""Generate and read the project input workbook (inputs/Project_Input.xlsx), TASKS T2.

The workbook holds only genuine user inputs, defined in config/workbook_inputs.yaml. Each field row has:
Key | Label | Value (yellow, the sample project's own value) | Unit | Example (grey) | Note / source |
Hypothetical sample. Choice fields get dropdowns, numbers get number validation. Table sheets (per-element
overrides) have a header row and one row per element.

read() returns (nested dict, problems): every required empty cell or invalid value is reported with sheet,
row and key; nothing is defaulted.

load_assessment() builds the values of the sample's load-assessment table (template table T6) from the
workbook inputs and the ETABS geometry; missing inputs stay UNRESOLVED.

Usage:
    python -m src.input_workbook generate --output inputs/Project_Input.xlsx
    python -m src.input_workbook read --input inputs/Project_Input.xlsx
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import yaml

try:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.datavalidation import DataValidation
except ImportError:  # pragma: no cover
    openpyxl = None  # type: ignore

ROOT = Path(__file__).resolve().parent.parent
WORKBOOK_CONFIG = ROOT / "config" / "workbook_inputs.yaml"
LOAD_ASSESSMENT_CONFIG = ROOT / "config" / "load_assessment.yaml"
UNRESOLVED = "UNRESOLVED"

HEADERS = ["Key", "Label", "Value", "Unit", "Example", "Note / source", "Hypothetical sample"]


def load_definition(path: Path = WORKBOOK_CONFIG) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def sheet_fields(definition: dict[str, Any] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Field sheets: sheet name -> field definitions (table sheets excluded)."""
    definition = definition or load_definition()
    return {s["name"]: s["fields"] for s in definition["sheets"] if "fields" in s}


def table_sheets(definition: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    definition = definition or load_definition()
    return {s["name"]: s["rows"] for s in definition["sheets"] if "rows" in s}


def workbook_keys(definition: dict[str, Any] | None = None) -> set[str]:
    definition = definition or load_definition()
    keys = {f["key"] for fields in sheet_fields(definition).values() for f in fields}
    keys |= {t["key"] for t in table_sheets(definition).values()}
    return keys


def exclusion_reason(key: str, definition: dict[str, Any] | None = None) -> str | None:
    """Reason a registry key is deliberately not a workbook row, or None."""
    definition = definition or load_definition()
    for rule in definition.get("exclusions", []):
        if key in rule.get("keys", []) or ("prefix" in rule and key.startswith(rule["prefix"])):
            return rule["reason"]
    return None


def _set_nested(ctx: dict[str, Any], key: str, value: Any) -> None:
    parts = key.split(".")
    d = ctx
    for p in parts[:-1]:
        d = d.setdefault(p, {})
    d[parts[-1]] = value


def _get_nested(ctx: dict[str, Any], key: str) -> Any:
    value: Any = ctx
    for p in key.split("."):
        if not isinstance(value, dict) or p not in value:
            return None
        value = value[p]
    return value


def _convert(field: dict[str, Any], raw: Any) -> tuple[Any, str | None]:
    """Typed value of a cell, or (None, reason) when it is invalid."""
    text = str(raw).strip()
    ftype = field.get("type", "text")
    if ftype == "choice":
        choices = [str(c) for c in field["choices"]]
        return (text, None) if text in choices else (None, f"invalid value {text!r}; allowed {', '.join(choices)}")
    if ftype == "bool":
        if text.lower() in ("true", "false"):
            return text.lower() == "true", None
        return None, f"invalid bool value {text!r}; allowed True, False"
    if ftype in ("number", "integer"):
        try:
            number = float(text)
        except ValueError:
            return None, f"invalid {ftype} value {text!r}"
        if ftype == "integer":
            if number != int(number):
                return None, f"invalid integer value {text!r}"
            return int(number), None
        return (int(number) if number == int(number) and "." not in text else number), None
    return text, None


class InputWorkbook:
    """Generate and read the Excel input workbook."""

    YELLOW = PatternFill(start_color="FFFFCC", end_color="FFFFCC", fill_type="solid")
    GREY = PatternFill(start_color="E0E0E0", end_color="E0E0E0", fill_type="solid")
    HEADER_FILL = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    HEADER_FONT = Font(color="FFFFFF", bold=True)
    THIN = Side(style="thin")
    BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

    def __init__(self, definition_path: Path = WORKBOOK_CONFIG) -> None:
        self.definition = load_definition(definition_path)

    # ------------------------------------------------------------------ generate
    def _header(self, ws, names: list[str]) -> None:
        for c, name in enumerate(names, start=1):
            cell = ws.cell(1, c, name)
            cell.fill, cell.font, cell.border = self.HEADER_FILL, self.HEADER_FONT, self.BORDER

    def _validation(self, ws, field: dict[str, Any], cell) -> None:
        ftype = field.get("type", "text")
        dv = None
        if ftype == "choice":
            dv = DataValidation(type="list", formula1='"' + ",".join(str(c) for c in field["choices"]) + '"', allow_blank=True)
        elif ftype == "bool":
            dv = DataValidation(type="list", formula1='"True,False"', allow_blank=True)
        elif ftype in ("number", "integer"):
            dv = DataValidation(type="whole" if ftype == "integer" else "decimal", operator="greaterThanOrEqual",
                                formula1=0, allow_blank=True)
        if dv is not None:
            ws.add_data_validation(dv)
            dv.add(cell)

    def generate(self, output_path: str | Path, with_sample_values: bool = True) -> None:
        """Write the workbook. with_sample_values=False leaves every value cell empty (blank template)."""
        if openpyxl is None:
            raise RuntimeError("openpyxl is required: pip install openpyxl")
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        note_all = self.definition.get("hypothetical_note", "")
        for sheet in self.definition["sheets"]:
            ws = wb.create_sheet(title=sheet["name"][:31])
            if "fields" in sheet:
                self._header(ws, HEADERS)
                for ri, field in enumerate(sheet["fields"], start=2):
                    sample = field.get("sample") if with_sample_values else None
                    note = "; ".join(x for x in (field.get("note"), f"sample: {field['sample_source']}" if field.get("sample_source") else None,
                                                 "needs engineer review" if field.get("needs_engineer_review") else None,
                                                 "optional" if field.get("required") is False else None) if x)
                    values = [field["key"], field["label"], sample, field.get("unit") or "", field.get("example"), note,
                              note_all if sample is not None else "not stated in the sample"]
                    for c, value in enumerate(values, start=1):
                        cell = ws.cell(ri, c, value)
                        cell.border = self.BORDER
                        cell.alignment = Alignment(wrap_text=c in (2, 6, 7), vertical="top")
                    ws.cell(ri, 3).fill = self.YELLOW
                    ws.cell(ri, 5).fill = self.GREY
                    ws.cell(ri, 5).font = Font(italic=True, color="808080")
                    self._validation(ws, field, ws.cell(ri, 3))
                for col, width in zip("ABCDEFG", (38, 42, 34, 10, 28, 60, 34)):
                    ws.column_dimensions[col].width = width
            else:
                table = sheet["rows"]
                self._header(ws, [c["name"] for c in table["columns"]])
                ws.cell(1, len(table["columns"]) + 2, table.get("note", "")).font = Font(italic=True, color="808080")
                for ci, col in enumerate(table["columns"], start=1):
                    for ri in range(2, 202):
                        ws.cell(ri, ci).fill = self.YELLOW
                    if col.get("type") == "choice":
                        dv = DataValidation(type="list", formula1='"' + ",".join(col["choices"]) + '"', allow_blank=True)
                        ws.add_data_validation(dv)
                        dv.add(f"{ws.cell(2, ci).column_letter}2:{ws.cell(2, ci).column_letter}201")
                    ws.column_dimensions[ws.cell(1, ci).column_letter].width = 26
                if with_sample_values:
                    for ri, row in enumerate(table.get("sample_rows") or [], start=2):
                        for ci, value in enumerate(row, start=1):
                            ws.cell(ri, ci, value)
        wb.save(str(output_path))

    # ------------------------------------------------------------------ read
    def read(self, input_path: str | Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
        """Nested dict of the values, and every missing/invalid cell (sheet, row, key, reason)."""
        if openpyxl is None:
            raise RuntimeError("openpyxl is required")
        wb = openpyxl.load_workbook(str(input_path), data_only=True)
        ctx: dict[str, Any] = {}
        problems: list[dict[str, str]] = []
        pending_conditional: list[tuple[dict[str, Any], str, int]] = []
        for sheet in self.definition["sheets"]:
            name = sheet["name"]
            if name[:31] not in wb.sheetnames:
                keys = [f["key"] for f in sheet.get("fields", [])] or [sheet["rows"]["key"]]
                problems += [{"sheet": name, "row": "?", "key": k, "reason": "sheet missing"} for k in keys]
                continue
            ws = wb[name[:31]]
            if "rows" in sheet:
                ctx_rows, table = [], sheet["rows"]
                for ri in range(2, ws.max_row + 1):
                    raw = [ws.cell(ri, ci).value for ci in range(1, len(table["columns"]) + 1)]
                    if all(v is None or str(v).strip() == "" for v in raw):
                        continue
                    row = {}
                    for col, value in zip(table["columns"], raw):
                        if value is None or str(value).strip() == "":
                            problems.append({"sheet": name, "row": str(ri), "key": table["key"],
                                             "reason": f"column '{col['name']}' is empty"})
                            continue
                        converted, error = _convert(col, value)
                        if error:
                            problems.append({"sheet": name, "row": str(ri), "key": table["key"], "reason": error})
                        else:
                            row[col["name"]] = converted
                    ctx_rows.append(row)
                _set_nested(ctx, table["key"], ctx_rows)
                continue
            by_key = {str(ws.cell(ri, 1).value).strip(): ri for ri in range(2, ws.max_row + 1) if ws.cell(ri, 1).value}
            for field in sheet["fields"]:
                ri = by_key.get(field["key"])
                if ri is None:
                    problems.append({"sheet": name, "row": "?", "key": field["key"], "reason": "row missing"})
                    continue
                value = ws.cell(ri, 3).value
                if value is None or str(value).strip() == "":
                    if field.get("required", True) is False:
                        continue
                    if field.get("required_if"):
                        pending_conditional.append((field, name, ri))
                        continue
                    problems.append({"sheet": name, "row": str(ri), "key": field["key"], "reason": "empty"})
                    continue
                converted, error = _convert(field, value)
                if error:
                    problems.append({"sheet": name, "row": str(ri), "key": field["key"], "reason": error})
                else:
                    _set_nested(ctx, field["key"], converted)
        for field, name, ri in pending_conditional:
            if _get_nested(ctx, field["required_if"]) is True:
                problems.append({"sheet": name, "row": str(ri), "key": field["key"],
                                 "reason": f"empty (required because {field['required_if']} is True)"})
        return ctx, problems

    # ------------------------------------------------------------------ edit in place (TASKS T16 front end)
    def read_raw(self, input_path: str | Path) -> dict[str, Any]:
        """The workbook as typed: {"fields": {key: cell value or None}, "rows": {table key: [[cell, ...], ...]}}.
        A sheet or row that is missing is simply absent (read() reports it)."""
        wb = openpyxl.load_workbook(str(input_path), data_only=True)
        fields: dict[str, Any] = {}
        rows: dict[str, list[list[Any]]] = {}
        for sheet in self.definition["sheets"]:
            if sheet["name"][:31] not in wb.sheetnames:
                continue
            ws = wb[sheet["name"][:31]]
            if "rows" in sheet:
                n = len(sheet["rows"]["columns"])
                rows[sheet["rows"]["key"]] = [
                    raw for raw in ([ws.cell(ri, ci).value for ci in range(1, n + 1)] for ri in range(2, ws.max_row + 1))
                    if not all(v is None or str(v).strip() == "" for v in raw)]
                continue
            for ri in range(2, ws.max_row + 1):
                key = ws.cell(ri, 1).value
                if key:
                    fields[str(key).strip()] = ws.cell(ri, 3).value
        return {"fields": fields, "rows": rows}

    def validate(self, fields: dict[str, Any], rows: dict[str, list[list[Any]]]) -> tuple[dict[str, Any], dict[str, list[list[Any]]], list[dict[str, str]]]:
        """Typed values of what the user entered, and every invalid entry (key, row, reason). Empty values stay
        None (never a default); fully empty table rows are dropped; a partly filled row is an error."""
        by_key = {f["key"]: f for fs_ in sheet_fields(self.definition).values() for f in fs_}
        tables = {t["key"]: t for t in table_sheets(self.definition).values()}
        errors: list[dict[str, str]] = []
        typed_fields: dict[str, Any] = {}
        for key, raw in fields.items():
            if key not in by_key:
                errors.append({"key": key, "row": "", "reason": "not an input of config/workbook_inputs.yaml"})
                continue
            if raw is None or str(raw).strip() == "":
                typed_fields[key] = None
                continue
            value, error = _convert(by_key[key], raw)
            if error:
                errors.append({"key": key, "row": "", "reason": error})
            else:
                typed_fields[key] = value
        typed_rows: dict[str, list[list[Any]]] = {}
        for key, table_rows in rows.items():
            if key not in tables:
                errors.append({"key": key, "row": "", "reason": "not a table of config/workbook_inputs.yaml"})
                continue
            cols = tables[key]["columns"]
            out = []
            for i, raw in enumerate(table_rows, start=1):
                raw = list(raw) + [None] * (len(cols) - len(raw))
                if all(v is None or str(v).strip() == "" for v in raw):
                    continue
                typed = []
                for col, value in zip(cols, raw):
                    if value is None or str(value).strip() == "":
                        errors.append({"key": key, "row": str(i), "reason": f"column '{col['name']}' is empty"})
                        typed.append(None)
                        continue
                    converted, error = _convert(col, value)
                    if error:
                        errors.append({"key": key, "row": str(i), "reason": f"column '{col['name']}': {error}"})
                    typed.append(converted)
                out.append(typed)
            typed_rows[key] = out
        return typed_fields, typed_rows, errors

    def write(self, input_path: str | Path, fields: dict[str, Any], rows: dict[str, list[list[Any]]]) -> list[dict[str, str]]:
        """Validate and write the given values into the existing workbook (formatting and validation kept). Nothing is
        written when any entry is invalid; the errors are returned. Keys and tables not given are left as they are."""
        typed_fields, typed_rows, errors = self.validate(fields, rows)
        if errors:
            return errors
        path = Path(input_path)
        wb = openpyxl.load_workbook(str(path))
        for sheet in self.definition["sheets"]:
            name = sheet["name"][:31]
            wanted = ([sheet["rows"]["key"]] if sheet["rows"]["key"] in typed_rows else []) if "rows" in sheet \
                else [f["key"] for f in sheet["fields"] if f["key"] in typed_fields]
            if not wanted:
                continue
            if name not in wb.sheetnames:
                return [{"key": k, "row": "", "reason": f"sheet '{name}' missing in {path.name}"} for k in wanted]
            ws = wb[name]
            if "rows" in sheet:
                n = len(sheet["rows"]["columns"])
                for ri in range(2, max(ws.max_row, 2) + 1):
                    for ci in range(1, n + 1):
                        ws.cell(ri, ci).value = None
                for ri, row in enumerate(typed_rows[sheet["rows"]["key"]], start=2):
                    for ci, value in enumerate(row, start=1):
                        ws.cell(ri, ci).value = value
                continue
            at = {str(ws.cell(ri, 1).value).strip(): ri for ri in range(2, ws.max_row + 1) if ws.cell(ri, 1).value}
            missing = [k for k in wanted if k not in at]
            if missing:
                return [{"key": k, "row": "", "reason": f"row missing in sheet '{name}' of {path.name}"} for k in missing]
            for key in wanted:
                ws.cell(at[key], 3).value = typed_fields[key]
        tmp = path.with_name(path.stem + ".saving.xlsx")
        wb.save(str(tmp))
        tmp.replace(path)
        return []


# ---------------------------------------------------------------------- load assessment (template table T6)
def load_assessment(inputs: dict[str, Any], storey_height_m: float | None, beam_depth_m: float | None) -> dict[str, Any]:
    """Values of the load-assessment table from workbook inputs and ETABS geometry.

    Returns field -> formatted text (or UNRESOLVED). Formulas: config/load_assessment.yaml.
    """
    cfg = yaml.safe_load(LOAD_ASSESSMENT_CONFIG.read_text(encoding="utf-8"))
    fixed = cfg["fixed_text"]

    def num(key: str) -> float | None:
        value = _get_nested(inputs, key)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def fmt(value: float | None, decimals: int) -> str:
        return UNRESOLVED if value is None else f"{value:.{decimals}f}"

    def mul(*values: float | None) -> float | None:
        if any(v is None for v in values):
            return None
        out = 1.0
        for v in values:
            out *= v
        return out

    plaster, brick = num("loads.plaster_unit_weight"), num("loads.brick_unit_weight")
    avg = (plaster + brick) / 2 if plaster is not None and brick is not None else None
    clear = storey_height_m - beam_depth_m if storey_height_m is not None and beam_depth_m is not None else None
    walls = {name: mul(t / 1000.0, clear, avg) for name, t in fixed["wall_thicknesses_mm"].items()}
    parapet_t = num("loads.parapet_thickness_mm")
    parapet = mul(parapet_t / 1000.0 if parapet_t is not None else None, num("loads.parapet_height_m"), avg)
    keep = 1.0 - float(fixed["opening_deduction_pct"]) / 100.0
    mortar_t, tile_t = num("loads.mortar_bed_thickness_mm"), num("loads.floor_tile_thickness_mm")
    mortar_t_m = mortar_t / 1000.0 if mortar_t is not None else None
    tile_t_m = tile_t / 1000.0 if tile_t is not None else None
    return {
        "plaster_uw": fmt(plaster, 3), "brick_uw": fmt(brick, 3), "avg_uw": fmt(avg, 3),
        "shutter_uw": fmt(num("loads.rolling_shutter_unit_weight"), 1),
        "shutter_line": fmt(num("loads.rolling_shutter_line_load"), 2),
        "floor_height": fmt(storey_height_m, 3), "beam_depth": fmt(beam_depth_m, 3), "clear_height": fmt(clear, 3),
        "parapet_height": fmt(num("loads.parapet_height_m"), 3),
        "wall_350": fmt(walls["wall_350"], 1), "wall_250": fmt(walls["wall_250"], 1),
        "wall_125": fmt(walls["wall_125"], 1), "parapet": fmt(parapet, 2),
        "deduct_250": fmt(mul(keep, walls["wall_250"]), 1), "deduct_125": fmt(mul(keep, walls["wall_125"]), 1),
        "mortar_uw": fmt(num("loads.mortar_bed_unit_weight"), 3), "mortar_t": fmt(mortar_t_m, 3),
        "mortar_load": fmt(mul(num("loads.mortar_bed_unit_weight"), mortar_t_m), 2),
        "tile_uw": fmt(num("loads.floor_tile_unit_weight"), 3), "tile_t": fmt(tile_t_m, 3),
        "tile_load": fmt(mul(num("loads.floor_tile_unit_weight"), tile_t_m), 3),
        "roof_live": fmt(num("loads.roof_live_load"), 2),
        "stair_step": fmt(num("staircase.step_strip"), 2), "stair_rcc_uw": fmt(num("staircase.concrete_unit_weight"), 0),
        "stair_dl_udl": fmt(num("staircase.dl_udl"), 2), "stair_dl_line": fmt(num("staircase.dl_line_load"), 2),
        "stair_ll": fmt(num("staircase.ll_intensity"), 0), "stair_ll_line": fmt(num("staircase.ll_line_load"), 2),
        "water_tank": fmt(num("loads.water_tank_load"), 3),
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command")
    gen = sub.add_parser("generate", help="write the workbook with the sample project's values")
    gen.add_argument("--output", default="inputs/Project_Input.xlsx")
    gen.add_argument("--blank", action="store_true", help="leave all value cells empty")
    rd = sub.add_parser("read", help="read the workbook and list problems")
    rd.add_argument("--input", default="inputs/Project_Input.xlsx")
    args = p.parse_args()
    wb = InputWorkbook()
    if args.command == "generate":
        wb.generate(args.output, with_sample_values=not args.blank)
        print(f"[OK] Generated: {args.output}")
    elif args.command == "read":
        data, problems = wb.read(args.input)
        print(f"[OK] Read: {args.input}; problems: {len(problems)}")
        for item in problems:
            print(f"  {item}")
        return 1 if problems else 0
    else:
        p.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
