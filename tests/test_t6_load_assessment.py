"""Load-assessment table (template table T6) built from the committed workbook (TASKS T2).

Expected values are recomputed here independently from the workbook cells (openpyxl) and the ETABS CSVs;
nothing is taken from a hard-coded dict.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.context_builder import ContextBuilder  # noqa: E402
from src.input_workbook import UNRESOLVED, InputWorkbook, load_assessment  # noqa: E402

WORKBOOK = ROOT / "inputs" / "Project_Input.xlsx"


def cells(path: Path = WORKBOOK) -> dict:
    wb = load_workbook(path, data_only=True)
    return {ws.cell(r, 1).value: ws.cell(r, 3).value for ws in wb.worksheets for r in range(2, ws.max_row + 1)
            if ws.cell(r, 1).value}


def geometry() -> tuple[float, float]:
    storey = pd.read_csv(ROOT / "tables" / "12_Story_Definitions.csv")["Height"].iloc[-1]
    sections = pd.read_csv(ROOT / "tables" / "22b_Frame_Sect_Rect.csv").set_index("Name")
    return float(storey), float(sections.loc[cells()["loads.wall_beam_section"], "t3"])


def build(workbook: Path) -> ContextBuilder:
    b = ContextBuilder()
    with tempfile.TemporaryDirectory() as td:
        b.build(ROOT / "tables", ROOT / "sls_tables", ROOT / "tables" / "Chatra Bahadur Ramel_ULS.e2k", workbook, Path(td))
    return b


@pytest.fixture(scope="module")
def context_table() -> dict:
    return build(WORKBOOK).ctx["table"]["loads"]["load_assessment"]


def test_values_follow_the_workbook_and_geometry(context_table):
    c = cells()
    storey, depth = geometry()
    avg = (c["loads.plaster_unit_weight"] + c["loads.brick_unit_weight"]) / 2
    clear = storey - depth
    w250 = 0.250 * clear * avg
    assert context_table["avg_uw"] == f"{avg:.3f}"
    assert context_table["clear_height"] == f"{clear:.3f}"
    assert context_table["wall_350"] == f"{0.350 * clear * avg:.1f}"
    assert context_table["wall_250"] == f"{w250:.1f}"
    assert context_table["wall_125"] == f"{0.125 * clear * avg:.1f}"
    assert context_table["parapet"] == f"{c['loads.parapet_thickness_mm'] / 1000 * c['loads.parapet_height_m'] * avg:.2f}"
    assert context_table["deduct_250"] == f"{0.7 * w250:.1f}"
    assert context_table["deduct_125"] == f"{0.7 * 0.125 * clear * avg:.1f}"
    assert context_table["mortar_load"] == f"{c['loads.mortar_bed_unit_weight'] * c['loads.mortar_bed_thickness_mm'] / 1000:.2f}"
    assert context_table["tile_load"] == f"{c['loads.floor_tile_unit_weight'] * c['loads.floor_tile_thickness_mm'] / 1000:.3f}"
    assert context_table["roof_live"] == f"{c['loads.roof_live_load']:.2f}"
    assert context_table["water_tank"] == f"{c['loads.water_tank_load']:.3f}"
    assert context_table["stair_dl_line"] == f"{c['staircase.dl_line_load']:.2f}"


def test_sample_arithmetic_is_reproduced_with_the_samples_clear_height():
    """With the sample's clear height (3.175 - 0.380 m) the sample's wall arithmetic comes out. The sample's 250 mm
    deduction (7.2, taken from a rat-trap wall) is deliberately not reproduced: no rat-trap walls (owner 2026-12-15)."""
    inputs, problems = InputWorkbook().read(WORKBOOK)
    assert problems == []
    t = load_assessment(inputs, 3.175, 0.380)
    assert (t["wall_350"], t["wall_250"], t["wall_125"], t["parapet"], t["deduct_125"]) == \
        ("19.2", "13.7", "6.9", "1.81", "4.8")
    assert t["deduct_250"] == "9.6"  # 0.7 x 13.7 (solid 250 mm wall)
    assert "wall_250_rat_trap" not in t
    assert (t["mortar_load"], t["tile_load"]) == ("0.41", "0.240")


def test_missing_inputs_stay_unresolved():
    t = load_assessment({"loads": {"plaster_unit_weight": 20.4}}, 3.175, None)
    assert t["avg_uw"] == UNRESOLVED and t["wall_350"] == UNRESOLVED and t["clear_height"] == UNRESOLVED
    assert t["plaster_uw"] == "20.400"


def test_changing_a_workbook_cell_changes_the_table(context_table):
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "Project_Input.xlsx"
        shutil.copy(WORKBOOK, path)
        wb = load_workbook(path)
        ws = wb["Wall & Finish Loads"]
        row = next(r for r in range(2, ws.max_row + 1) if ws.cell(r, 1).value == "loads.brick_unit_weight")
        ws.cell(row, 3).value = 20.0
        wb.save(path)
        mutated = build(path).ctx["table"]["loads"]["load_assessment"]
    assert mutated["brick_uw"] == "20.000" != context_table["brick_uw"]
    assert mutated["wall_350"] != context_table["wall_350"]


def test_unknown_beam_section_leaves_beam_depth_unresolved():
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "Project_Input.xlsx"
        shutil.copy(WORKBOOK, path)
        wb = load_workbook(path)
        ws = wb["Wall & Finish Loads"]
        row = next(r for r in range(2, ws.max_row + 1) if ws.cell(r, 1).value == "loads.wall_beam_section")
        ws.cell(row, 3).value = "No Such Beam"
        wb.save(path)
        b = build(path)
    table = b.ctx["table"]["loads"]["load_assessment"]
    assert table["beam_depth"] == UNRESOLVED and table["wall_350"] == UNRESOLVED
    assert any("No Such Beam" in c for c in b.conflicts)


def test_template_has_no_rat_trap_row():
    from docx import Document
    sample = Document(ROOT / "Chatra Bahadur Ramtel.docx").tables[6]
    from src import figure_slots as fs
    # sample table 6 = the 7th table that comes from the sample (TASKS T7 generated tables are tagged, left out)
    template = [t for t in Document(ROOT / "templates" / "master_template.docx").tables if not fs.t7_tag(t._tbl)][6]
    assert len(template.rows) == len(sample.rows) - 1
    assert not any("rat trap" in r.cells[0].text.lower() for r in template.rows)
    assert any("rat trap" in r.cells[0].text.lower() for r in sample.rows)  # the row the template drops
    assert not any("rat_trap" in k for k in cells())
