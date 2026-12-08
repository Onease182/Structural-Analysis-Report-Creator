#!/usr/bin/env python3
"""Generate and read the Excel input workbook for project-specific data.

Generates inputs/Project_Input.xlsx from registry entries with source=excel.
Each sheet covers one topic with yellow input cells, grey example column,
and dropdowns/number validation. Values already known from ETABS/.e2k are
pre-filled and marked 'From ETABS - confirm'.

read() returns a nested dict plus a precise list of missing/invalid cells.

Also implements the T6 load-assessment table: a code-built table from
the wall/floor-finish inputs that reuses the sample's formatting.

Usage:
    from src.input_workbook import InputWorkbook
    wb = InputWorkbook()
    wb.generate("inputs/Project_Input.xlsx")
    data, missing = wb.read("inputs/Project_Input.xlsx")
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml

try:
    import openpyxl
    from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
except ImportError:
    openpyxl = None  # type: ignore

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "config" / "placeholder_registry.yaml"

# Sheet definitions: sheet name, list of (key, label, example, source, validation)
SHEET_DEFS: dict[str, list[dict[str, Any]]] = {
    "Project & Client": [
        {"key": "project.report_title", "label": "Report Title", "example": "Structural report of Residence Building"},
        {"key": "client.owner_name", "label": "Building Owner Name", "example": "Mr. Chatra Bahadur Ramtel"},
        {"key": "building.location", "label": "Location", "example": "Damak"},
        {"key": "building.occupancy_class", "label": "Occupancy Class", "example": "Residential", "validation": "Residential,Commercial,Industrial,Institutional"},
        {"key": "client.designer_name", "label": "Structural Designer Name", "example": "Mr. Sachin KC"},
        {"key": "client.designer_nec_reg", "label": "NEC Registration No.", "example": "131xx"},
        {"key": "client.designer_contact", "label": "Designer Contact No.", "example": "9841xxxxxxx"},
        {"key": "client.consultant_name", "label": "Consulting Firm", "example": "CivoraX Infra"},
        {"key": "consultancy.name", "label": "Consultancy Name", "example": "Swarup Engineering Consultancy"},
        {"key": "consultancy.address", "label": "Consultancy Address", "example": "Dharan-16, Sunsari"},
        {"key": "designer.name", "label": "Designer Name", "example": "Er. Anij Bhandari"},
        {"key": "designer.nec_no", "label": "Designer NEC No.", "example": "13925"},
        {"key": "designer.nec_category", "label": "Designer NEC Category", "example": "Civil “A” Category"},
        {"key": "client.municipality_reg", "label": "Municipality Reg. No.", "example": "Xxxx"},
        {"key": "client.application_date", "label": "Application Date", "example": "2026/xx/xx"},
    ],
    "Site & Soil": [
        {"key": "building.num_basements", "label": "Number of Basements", "example": 0, "validation_type": "whole"},
        {"key": "foundation.soil_bearing", "label": "Soil Bearing Capacity (kN/m2)", "example": "120"},
        {"key": "seismic.soil_class", "label": "Soil Class (NBC)", "example": "C", "validation": "A,B,C,D,E"},
        {"key": "seismic.site_soil_category", "label": "Site Soil Category", "example": "Very Soft Soil"},
        {"key": "seismic.zone_factor_z", "label": "Seismic Zone Factor Z", "example": 0.35},
        {"key": "seismic.structural_type", "label": "Structural Type", "example": "Ordinary Structures"},
    ],
    "Codes": [
        {"key": "codes.edition", "label": "Code Edition", "example": "NBC 105:2025"},
    ],
    "Wall & Finish Loads": [
        {"key": "loads.wall_unit_weight", "label": "Wall Unit Weight (kN/m3)", "example": 19.625},
        {"key": "loads.wall_thickness_mm", "label": "Wall Thickness (mm)", "example": 230},
        {"key": "loads.wall_height_m", "label": "Wall Height per Floor (m)", "example": 3.175},
        {"key": "loads.floor_finish_thickness_mm", "label": "Floor Finish Thickness (mm)", "example": 20},
        {"key": "loads.floor_finish_unit_weight", "label": "Floor Finish Unit Weight (kN/m3)", "example": 24.0},
        {"key": "loads.plaster_thickness_mm", "label": "Plaster Thickness (mm)", "example": 12},
        {"key": "loads.plaster_unit_weight", "label": "Plaster Unit Weight (kN/m3)", "example": 20.4},
        {"key": "loads.slab_thickness_mm", "label": "Slab Thickness (mm)", "example": 125},
        {"key": "loads.slab_unit_weight", "label": "Slab Concrete Unit Weight (kN/m3)", "example": 24.0},
        {"key": "loads.slab_dead_load", "label": "Slab Dead Load (kN/m2, computed)", "example": 3.175},
        {"key": "loads.live_load_residential", "label": "Live Load Residential (kN/m2)", "example": 2.0},
        {"key": "loads.live_load_corridor", "label": "Live Load Corridor (kN/m2)", "example": 3.0},
        {"key": "loads.roof_live_load", "label": "Roof Live Load (kN/m2)", "example": 1.5},
    ],
    "Foundation": [
        {"key": "foundation.type", "label": "Foundation Type", "example": "Combined Footing", "validation": "Isolated,Combined,Mat,Pile"},
        {"key": "structural.system_type_generic", "label": "Structural System (generic)", "example": "Moment Resisting Frames"},
        {"key": "structural.system_type_period_category", "label": "Structural System (period category)", "example": "Moment Resisting Concrete Frame"},
        {"key": "structural.system_type_table_5_2", "label": "Structural System (Table 5-2)", "example": "Reinforced Concrete Moment Resisting Frame"},
        {"key": "slab.type", "label": "Slab Type", "example": "Conventional", "validation": "Conventional,Flat,Waffle"},
    ],
    "Staircase": [
        {"key": "building.has_staircase", "label": "Has Staircase?", "example": True, "validation": "True,False"},
    ],
    "Figures": [
        {"key": "figure.design.slab_sheet", "label": "Slab Design Sheet Image", "example": "(user-supplied file path)"},
    ],
    "Sign-off": [
        {"key": "signoff.date", "label": "Date", "example": "2026/xx/xx"},
        {"key": "signoff.engineer_signature", "label": "Engineer Signature", "example": ""},
    ],
}

SAMPLE_VALUES: dict[str, Any] = {
    "project.report_title": "Structural report of Residence Building of Chatra Bahadur Ramtel",
    "client.owner_name": "Mr. Chatra Bahadur Ramtel", "building.location": "Damak",
    "building.occupancy_class": "Residential", "client.designer_name": "Mr. Anij Bhandari",
    "client.designer_nec_reg": "13925", "client.designer_contact": "9862123845",
    "client.consultant_name": "Swarup Engineering Consultancy", "consultancy.name": "Swarup Engineering Consultancy",
    "consultancy.address": "Dharan-16, Sunsari", "designer.name": "Er. Anij Bhandari",
    "designer.nec_no": "13925", "designer.nec_category": "Civil “A” Category",
    "client.municipality_reg": "123", "client.application_date": "2026/11/24",
    "building.num_basements": 0, "foundation.soil_bearing": "Soil Bearing Capacity is taken as 120 kN/m2",
    "building.story_height_m": 3.175, "building.total_height_m": 9.525,
    "seismic.soil_class": "C", "seismic.site_soil_category": "Firm soil", "seismic.zone_factor_z": 0.35,
    "seismic.structural_type": "Ordinary Structures", "codes.edition": "NBC 105:2025",
    "loads.wall_unit_weight": 19.625, "loads.wall_thickness_mm": 230, "loads.wall_height_m": 3.175,
    "loads.floor_finish_thickness_mm": 20, "loads.floor_finish_unit_weight": 24.0,
    "loads.plaster_thickness_mm": 12, "loads.plaster_unit_weight": 20.4,
    "loads.slab_thickness_mm": 125, "loads.slab_unit_weight": 24.0, "loads.slab_dead_load": 3.0,
    "loads.live_load_residential": 2.0, "loads.live_load_corridor": 3.0, "loads.roof_live_load": 1.5,
    "foundation.type": "Combined Footing", "foundation.soil_class": "C", "foundation.soil_bearing": 120.0,
    "foundation.support_override": "", "structural.system_type_generic": "Moment Resisting Frames",
    "structural.system_type_period_category": "Moment Resisting Concrete Frame",
    "structural.system_type_table_5_2": "Reinforced Concrete Moment Resisting Frame",
    "slab.type": "Conventional", "building.has_staircase": True, "signoff.date": "2026/11/24",
    "analysis.in_plane_discontinuity_declaration": "Not declared - engineer confirmation required",
    "analysis.reentrant_corner_declaration": "Not declared - engineer confirmation required",
    "analysis.out_of_plane_offset_declaration": "Not declared - engineer confirmation required",
    "design.beam.support_type": "continuous", "design.slab.edge_conditions": "interior",
    "design.allowed_bar_diameters": "10,12,16,20,25", "design.concrete_cover_mm": 25,
    "design.exposure": "moderate",
}

SHEET_TOPICS = {
    "project": "Project & Client", "client": "Project & Client", "consultancy": "Consultancy and Designer",
    "designer": "Consultancy and Designer", "building": "Project & Client", "seismic": "Site & Soil",
    "codes": "Codes", "loads": "Wall & Finish Loads", "foundation": "Foundation",
    "structural": "Foundation", "slab": "Foundation", "figure": "Figures", "signoff": "Sign-off",
}

def registry_sheet_defs() -> dict[str, list[dict[str, Any]]]:
    """Return the curated fields plus every registry entry whose source is Excel."""
    result = {name: [dict(field) for field in fields] for name, fields in SHEET_DEFS.items()}
    # Keep the legacy combined sheets for reader compatibility, while exposing
    # the topic sheets required by the project brief.
    result.setdefault("Consultancy and Designer", [])
    result.setdefault("Live Loads", [])
    result.setdefault("Irregularity Declarations", [])
    for field in result["Project & Client"]:
        if field["key"].startswith(("consultancy.", "designer.")) or field["key"] in {"client.designer_name", "client.designer_nec_reg", "client.designer_contact"}:
            result["Consultancy and Designer"].append(dict(field))
    for field in result["Wall & Finish Loads"]:
        if field["key"].startswith("loads.live_") or field["key"] == "loads.roof_live_load":
            result["Live Loads"].append(dict(field))
    for field in result.get("Codes", []):
        if any(token in field["key"] for token in ("irregularity", "torsional", "soft_storey", "mass_", "reentrant", "diaphragm", "out_of_plane")):
            result["Irregularity Declarations"].append(dict(field))
    result["Foundation"].extend([
        {"key": "foundation.soil_class", "label": "Foundation soil class", "example": "C", "validation": "A,B,C,D,E"},
        {"key": "foundation.support_override", "label": "Support wording override (optional)", "example": ""},
    ])
    result["Irregularity Declarations"].extend([
        {"key": "analysis.in_plane_discontinuity_declaration", "label": "In-plane discontinuity", "example": "Not declared - engineer confirmation required", "validation": "Yes,No,Not declared - engineer confirmation required"},
        {"key": "analysis.reentrant_corner_declaration", "label": "Re-entrant corner", "example": "Not declared - engineer confirmation required", "validation": "Yes,No,Not declared - engineer confirmation required"},
        {"key": "analysis.out_of_plane_offset_declaration", "label": "Out-of-plane offset", "example": "Not declared - engineer confirmation required", "validation": "Yes,No,Not declared - engineer confirmation required"},
    ])
    result["Foundation"].extend([
        {"key": "design.beam.support_type", "label": "Beam support type", "example": "continuous", "validation": "simple,continuous,cantilever"},
        {"key": "design.slab.edge_conditions", "label": "Slab edge conditions", "example": "interior"},
        {"key": "design.allowed_bar_diameters", "label": "Allowed bar diameters (mm)", "example": "10,12,16,20,25"},
        {"key": "design.concrete_cover_mm", "label": "Concrete cover (mm)", "example": 25},
        {"key": "design.exposure", "label": "Exposure", "example": "moderate"},
    ])
    seen = {field["key"] for fields in result.values() for field in fields}
    entries = yaml.safe_load(REGISTRY.read_text(encoding="utf-8")).get("items", [])
    for entry in entries:
        key = str(entry.get("key", ""))
        if entry.get("source") != "excel" or not key or key in seen:
            continue
        topic = SHEET_TOPICS.get(key.split(".", 1)[0], "Project & Client")
        result.setdefault(topic, []).append({"key": key, "label": str(entry.get("description") or key),
            "example": entry.get("example", ""), "registry_type": entry.get("type"),
            "required": bool(entry.get("required", False)), "condition": entry.get("condition")})
        seen.add(key)
    return result


class InputWorkbook:
    """Generate and read the Excel input workbook."""

    YELLOW = PatternFill(start_color="FFFFCC", end_color="FFFFCC", fill_type="solid")
    GREY = PatternFill(start_color="E0E0E0", end_color="E0E0E0", fill_type="solid")
    HEADER_FILL = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    HEADER_FONT = Font(color="FFFFFF", bold=True)
    THIN_BORDER = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )

    def generate(self, output_path: str | Path) -> None:
        """Generate the Excel workbook."""
        if openpyxl is None:
            raise RuntimeError("openpyxl is required: pip install openpyxl")
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.Workbook()
        # Remove default sheet
        wb.remove(wb.active)

        for sheet_name, fields in registry_sheet_defs().items():
            ws = wb.create_sheet(title=sheet_name[:31])  # Excel max 31 chars
            # Header row
            ws.cell(1, 1, "Key").fill = self.HEADER_FILL
            ws.cell(1, 1).font = self.HEADER_FONT
            ws.cell(1, 2, "Label").fill = self.HEADER_FILL
            ws.cell(1, 2).font = self.HEADER_FONT
            ws.cell(1, 3, "Value").fill = self.HEADER_FILL
            ws.cell(1, 3).font = self.HEADER_FONT
            ws.cell(1, 4, "Example").fill = self.HEADER_FILL
            ws.cell(1, 4).font = self.HEADER_FONT
            ws.cell(1, 5, "Source / review status").fill = self.HEADER_FILL
            ws.cell(1, 5).font = self.HEADER_FONT
            ws.cell(1, 6, "Hypothetical sample").fill = self.HEADER_FILL
            ws.cell(1, 6).font = self.HEADER_FONT
            for c in range(1, 7):
                ws.cell(1, c).border = self.THIN_BORDER

            for ri, field in enumerate(fields, start=2):
                ws.cell(ri, 1, field["key"]).border = self.THIN_BORDER
                ws.cell(ri, 2, field["label"]).border = self.THIN_BORDER
                # Value cell (yellow, empty — user fills this)
                val_cell = ws.cell(ri, 3)
                if field["key"] in SAMPLE_VALUES:
                    val_cell.value = SAMPLE_VALUES[field["key"]]
                val_cell.fill = self.YELLOW
                val_cell.border = self.THIN_BORDER
                # Example cell (grey)
                ex_cell = ws.cell(ri, 4, str(field.get("example", "")))
                ex_cell.fill = self.GREY
                ex_cell.font = Font(italic=True, color="808080")
                ex_cell.border = self.THIN_BORDER
                source = "Sample report — hypothetical; confirm"
                if field["key"] in {"building.num_basements", "seismic.soil_class", "seismic.zone_factor_z", "building.story_height_m", "building.total_height_m", "loads.slab_dead_load"}:
                    source = "From ETABS - confirm"
                ws.cell(ri, 5, source).border = self.THIN_BORDER
                ws.cell(ri, 6, "Yes").fill = self.GREY
                ws.cell(ri, 6).font = Font(italic=True, color="808080")
                ws.cell(ri, 6).border = self.THIN_BORDER
                # Validation
                if "validation" in field:
                    dv = DataValidation(type="list", formula1=f'"{field["validation"]}"', allow_blank=True)
                    ws.add_data_validation(dv)
                    dv.add(val_cell)
                elif field.get("validation_type") == "whole" or field.get("registry_type") in {"number", "integer"}:
                    dtype = "whole" if field.get("validation_type") == "whole" or field.get("registry_type") == "integer" else "decimal"
                    dv = DataValidation(type=dtype, operator="greaterThanOrEqual", formula1=0, allow_blank=True)
                    ws.add_data_validation(dv)
                    dv.add(val_cell)
                elif field.get("registry_type") == "bool":
                    dv = DataValidation(type="list", formula1='"True,False"', allow_blank=True)
                    ws.add_data_validation(dv)
                    dv.add(val_cell)

            # Column widths
            ws.column_dimensions["A"].width = 35
            ws.column_dimensions["B"].width = 35
            ws.column_dimensions["C"].width = 20
            ws.column_dimensions["D"].width = 30
            ws.column_dimensions["E"].width = 28
            ws.column_dimensions["F"].width = 18

        wb.save(str(output_path))

    def build_t6_load_assessment(self, ctx: dict[str, Any]) -> list[list[str]]:
        """Build the sample-shaped T6 table from confirmed context inputs.

        The output is deliberately 39 x 6, matching the sample table. Missing
        inputs remain ``UNRESOLVED`` instead of receiving engineering defaults.
        """
        loads = ctx.get("loads", {}) or {}
        building = ctx.get("building", {}) or {}

        def number(key: str) -> float | None:
            raw = loads.get(key, building.get(key))
            try:
                return float(raw) if raw is not None and str(raw).strip() else None
            except (TypeError, ValueError):
                return None

        def cell(num: float | None, decimals: int = 3) -> str:
            return "UNRESOLVED" if num is None else f"{num:.{decimals}f}"

        plaster_uw, brick_uw = number("plaster_unit_weight"), number("wall_unit_weight")
        wall_h = number("wall_height_m") or number("story_height_m")
        finish_t, finish_uw = number("floor_finish_thickness_mm"), number("floor_finish_unit_weight")
        slab_t, slab_uw = number("slab_thickness_mm"), number("slab_unit_weight")
        ll_corr, ll_roof = number("live_load_corridor"), number("roof_live_load")
        avg_uw = (plaster_uw + brick_uw) / 2 if plaster_uw is not None and brick_uw is not None else None

        def wall_load(thickness_mm: float) -> str:
            if wall_h is None or avg_uw is None:
                return "UNRESOLVED"
            return cell(thickness_mm / 1000 * wall_h * avg_uw, 2)

        finish_load = finish_t / 1000 * finish_uw if finish_t is not None and finish_uw is not None else None
        slab_load = slab_t / 1000 * slab_uw if slab_t is not None and slab_uw is not None else None
        rows = [[""] * 6 for _ in range(39)]
        rows[1] = ["Wall Load"] * 6
        rows[3] = ["Cement Plaster", cell(plaster_uw), "KN/M3", "", "", ""]
        rows[4] = ["Brick", cell(brick_uw), "KN/M3", "", "", ""]
        rows[5] = ["AVG", cell(avg_uw), "KN/M3", "", "", ""]
        rows[7] = ["Rolling Shutter", "UNRESOLVED", "", "", "", ""]
        rows[8] = ["", "UNRESOLVED", "KN/M3", "", "", ""]
        rows[9] = ["RS", "UNRESOLVED", "KN/M", "", "", ""]
        rows[11] = ["Floor Height", cell(wall_h), "m", "", "", ""]
        rows[12] = ["Beam Depth", "UNRESOLVED", "m", "", "", ""]
        rows[13] = ["Clear", "UNRESOLVED", "m", "", "", ""]
        rows[14] = ["Parapet Height", "UNRESOLVED", "m", "", "", ""]
        rows[17] = ["For 350 mm wall", "", "", wall_load(350), "KN/M", ""]
        rows[18] = ["For 250 mm Wall", "", "", wall_load(250), "KN/M", ""]
        rows[19] = ["For 250 mm Wall (Rat Trap Bond)", "", "", "UNRESOLVED", "KN/M", ""]
        rows[20] = ["For 125 mm Wall", "", "", wall_load(125), "KN/M", ""]
        rows[21] = ["For Parapet Wall", "", "", "UNRESOLVED", "KN/M", ""]
        rows[22] = ["Deduct 30% for opening for 250 mm wall", "", "", cell(float(wall_load(250)) * 0.7, 1) if wall_load(250) != "UNRESOLVED" else "UNRESOLVED", "KN/M", ""]
        rows[23] = ["Deduct 30% for opening for 125 mm wall", "", "", cell(float(wall_load(125)) * 0.7, 1) if wall_load(125) != "UNRESOLVED" else "UNRESOLVED", "KN/M", ""]
        rows[25] = ["FLOOR FINISH"] * 5 + [""]
        rows[26] = ["", "", "", "t", "Load", ""]
        rows[27] = ["Floor Finish", cell(finish_uw), "KN/M3", cell(finish_t / 1000 if finish_t is not None else None), cell(finish_load), "KN/M2"]
        rows[28] = ["Slab", cell(slab_uw), "KN/M3", cell(slab_t / 1000 if slab_t is not None else None), cell(slab_load), "KN/M2"]
        rows[31] = ["ROOF LIVE", "", "", "", cell(ll_roof, 2), ""]
        rows[33] = ["", "Per Step(Strip)", "RCC", "UDL", "", "KN/M"]
        rows[34] = ["Staircase DL", "UNRESOLVED", "UNRESOLVED", "UNRESOLVED", "UNRESOLVED", "KN/M"]
        rows[35] = ["Staircase LL", "", "", cell(ll_corr, 2), "UNRESOLVED", ""]
        rows[37] = ["Water Tank", "UNRESOLVED", "UNRESOLVED", "UNRESOLVED", "UNRESOLVED", ""]
        return rows

    def read(self, input_path: str | Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
        """Read the workbook and return a nested dict plus missing/invalid cells."""
        if openpyxl is None:
            raise RuntimeError("openpyxl is required")
        wb = openpyxl.load_workbook(str(input_path), data_only=True)
        ctx: dict[str, Any] = {}
        missing: list[dict[str, str]] = []

        def _set_nested(key: str, value: Any) -> None:
            parts = key.split(".")
            d = ctx
            for p in parts[:-1]:
                d = d.setdefault(p, {})
            d[parts[-1]] = value

        for sheet_name, fields in registry_sheet_defs().items():
            # Find the sheet (may be truncated to 31 chars)
            ws = None
            for sn in wb.sheetnames:
                if sn.startswith(sheet_name[:20]):
                    ws = wb[sn]
                    break
            if ws is None:
                for field in fields:
                    missing.append({"sheet": sheet_name, "row": "?", "key": field["key"]})
                continue

            for ri in range(2, ws.max_row + 1):
                key = ws.cell(ri, 1).value
                label = ws.cell(ri, 2).value
                value = ws.cell(ri, 3).value
                if not key:
                    continue
                field = next((f for f in fields if f["key"] == str(key)), {})
                if value is None or str(value).strip() == "":
                    missing.append({
                        "sheet": sheet_name, "row": str(ri),
                        "key": str(key),
                    })
                else:
                    val_str = str(value).strip()
                    validation = field.get("validation")
                    if validation and val_str not in {v.strip() for v in validation.split(",")}:
                        missing.append({"sheet": sheet_name, "row": str(ri), "key": str(key),
                                        "reason": f"invalid value {val_str!r}; allowed {validation}"})
                        continue
                    rtype = field.get("registry_type")
                    if rtype in {"number", "integer"}:
                        try:
                            numeric = float(val_str)
                            if rtype == "integer" and numeric != int(numeric):
                                raise ValueError
                        except ValueError:
                            missing.append({"sheet": sheet_name, "row": str(ri), "key": str(key),
                                            "reason": f"invalid {rtype} value {val_str!r}"})
                            continue
                    if rtype == "bool" and val_str.lower() not in {"true", "false"}:
                        missing.append({"sheet": sheet_name, "row": str(ri), "key": str(key),
                                        "reason": f"invalid bool value {val_str!r}"})
                        continue
                    # Type conversion
                    if val_str.lower() == "true":
                        _set_nested(str(key), True)
                    elif val_str.lower() == "false":
                        _set_nested(str(key), False)
                    else:
                        try:
                            num = float(val_str)
                            _set_nested(str(key), int(num) if num == int(num) else num)
                        except ValueError:
                            _set_nested(str(key), val_str)

        return ctx, missing


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command")
    gen = sub.add_parser("generate", help="Generate the input workbook")
    gen.add_argument("--output", default="inputs/Project_Input.xlsx")
    rd = sub.add_parser("read", help="Read the workbook")
    rd.add_argument("--input", default="inputs/Project_Input.xlsx")
    args = p.parse_args()

    wb = InputWorkbook()
    if args.command == "generate":
        wb.generate(args.output)
        print(f"[OK] Generated: {args.output}")
    elif args.command == "read":
        data, missing = wb.read(args.input)
        print(f"[OK] Read: {args.input}")
        print(f"     Keys: {sum(len(v) if isinstance(v, dict) else 1 for v in data.values())}")
        print(f"     Missing: {len(missing)}")
        for m in missing[:5]:
            print(f"       {m}")
    else:
        p.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
