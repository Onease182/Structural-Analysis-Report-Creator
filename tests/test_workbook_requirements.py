"""Input workbook requirements (TASKS T2): only genuine user inputs, sample values, declarations, design inputs."""
from __future__ import annotations

import tempfile
from pathlib import Path

import yaml
from openpyxl import load_workbook

from src.input_workbook import InputWorkbook, exclusion_reason, load_definition, workbook_keys

ROOT = Path(__file__).resolve().parents[1]
COMMITTED = ROOT / "inputs" / "Project_Input.xlsx"


def test_every_excel_registry_entry_is_a_workbook_row_or_an_explained_exclusion():
    registry = yaml.safe_load((ROOT / "config/placeholder_registry.yaml").read_text(encoding="utf-8"))
    rows = workbook_keys()
    unexplained = [item["key"] for item in registry["items"]
                   if item.get("source") == "excel" and item["key"] not in rows and not exclusion_reason(item["key"])]
    assert unexplained == []


def test_workbook_lists_no_table_code_or_foundation_keys():
    banned = ("table.", "codes.clauses.", "codes.limits.", "figure.")
    assert [k for k in workbook_keys() if k.startswith(banned)] == []
    # foundation rows: only the footing-design inputs of TASKS T15 (D18 lifted for footings); the still-halted
    # support-condition items (D8) never become workbook rows
    assert {k for k in workbook_keys() if k.startswith("foundation.")} == {
        "foundation.sbc_kn_m2", "foundation.sbc_increase_eq_pct", "foundation.clear_cover_mm",
        "foundation.bar_diameters_mm", "foundation.concrete_rate_per_m3", "foundation.steel_rate_per_kg",
        "foundation.property_line_columns"}
    for key in ("seismic.importance_factor_i", "building.num_basements"):  # derivable
        assert key not in workbook_keys()


def test_workbook_has_required_topic_sheets_and_visual_controls():
    required = {
        "Project & Client", "Consultancy and Designer", "Site & Soil", "Codes", "Structural System",
        "Wall & Finish Loads", "Live Loads", "Staircase", "Design Inputs", "Beam Supports", "Slab Edges",
        "Irregularity Declarations",
    }
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "Project_Input.xlsx"
        InputWorkbook().generate(path)
        wb = load_workbook(path)
        assert required <= set(wb.sheetnames)
        assert {"Foundation", "Property Line"} <= set(wb.sheetnames)      # TASKS T15 footing inputs
        assert any(ws.data_validations.dataValidation for ws in wb.worksheets)
        ws = wb["Project & Client"]
        assert ws["C2"].fill.fgColor.rgb in {"00FFFFCC", "FFFFCC"}
        assert ws["E2"].fill.fgColor.rgb in {"00E0E0E0", "E0E0E0"}
        assert "hypothetical" in str(ws["G2"].value).lower()


def test_committed_workbook_is_the_generated_sample_and_reads_without_problems():
    data, problems = InputWorkbook().read(COMMITTED)
    assert problems == []
    definition = load_definition()
    wb = load_workbook(COMMITTED)
    for sheet in definition["sheets"]:
        for ri, field in enumerate(sheet.get("fields", []), start=2):
            cell = wb[sheet["name"]].cell(ri, 3).value
            assert wb[sheet["name"]].cell(ri, 1).value == field["key"]
            assert cell == field.get("sample"), (field["key"], cell, field.get("sample"))


def test_no_stale_example_values():
    for sheet in load_definition()["sheets"]:
        for field in sheet.get("fields", []):
            assert "Sachin" not in str(field.get("example")), field["key"]


def test_irregularity_declarations_have_dropdowns_and_sample_answers():
    wb = load_workbook(COMMITTED)
    ws = wb["Irregularity Declarations"]
    keys = {ws.cell(r, 1).value: ws.cell(r, 3).value for r in range(2, ws.max_row + 1)}
    assert keys == {"irregularity.in_plane_discontinuity": "No", "irregularity.reentrant_corner": "No",
                    "irregularity.out_of_plane_offset": "No", "irregularity.diaphragm_discontinuity": "No",
                    # owner, 2026-12-16: Story3 is the stair-cover roof, not considered for mass irregularity
                    "irregularity.mass_excluded_storeys": "Story3"}
    lists = [dv.formula1 for dv in ws.data_validations.dataValidation]
    assert lists and all(f == '"Yes,No"' for f in lists)


def test_read_reports_precise_invalid_cell():
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "Project_Input.xlsx"
        InputWorkbook().generate(path)
        wb = load_workbook(path)
        ws = wb["Project & Client"]
        ws["C5"] = "Not an occupancy"
        wb.save(path)
        _, missing = InputWorkbook().read(path)
        assert any(item["sheet"] == "Project & Client" and item["row"] == "5" and item["key"] == "building.occupancy_class"
                   and "invalid" in item.get("reason", "") for item in missing)


def test_empty_required_cell_is_reported_and_optional_cell_is_not():
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "Project_Input.xlsx"
        InputWorkbook().generate(path)
        wb = load_workbook(path)
        ws = wb["Wall & Finish Loads"]
        row = next(r for r in range(2, ws.max_row + 1) if ws.cell(r, 1).value == "loads.brick_unit_weight")
        ws.cell(row, 3).value = None
        wb.save(path)
        data, problems = InputWorkbook().read(path)
    assert [p["key"] for p in problems] == ["loads.brick_unit_weight"]
    assert "brick_unit_weight" not in data["loads"]
    assert "exposure_condition" not in data["design"]  # optional and empty in the sample: not a problem


def test_staircase_inputs_are_required_only_with_a_staircase():
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "Project_Input.xlsx"
        InputWorkbook().generate(path)
        wb = load_workbook(path)
        ws = wb["Staircase"]
        for r in range(2, ws.max_row + 1):
            if ws.cell(r, 1).value == "staircase.dl_line_load":
                ws.cell(r, 3).value = None
        wb.save(path)
        assert [p["key"] for p in InputWorkbook().read(path)[1]] == ["staircase.dl_line_load"]
        for r in range(2, ws.max_row + 1):
            if ws.cell(r, 1).value == "building.has_staircase":
                ws.cell(r, 3).value = "False"
        wb.save(path)
        assert InputWorkbook().read(path)[1] == []


def test_override_tables_read_rows():
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "Project_Input.xlsx"
        InputWorkbook().generate(path)
        wb = load_workbook(path)
        ws = wb["Beam Supports"]
        for row in ws.iter_rows(min_row=2, max_col=3):   # generated sample rows (T5) removed: the test reads its own row
            for cell in row:
                cell.value = None
        for ci, value in enumerate(["Story1", "B12", "Cantilever"], start=1):
            ws.cell(2, ci, value)
        wb.save(path)
        data, problems = InputWorkbook().read(path)
    assert problems == []
    assert data["design"]["beam_support_overrides"] == [{"Story": "Story1", "Beam label": "B12", "Support type": "Cantilever"}]
