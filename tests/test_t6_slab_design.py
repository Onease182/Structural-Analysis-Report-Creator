"""TASKS T6: slab design per IS 456:2000 (src/slab_design.py).

Table anchors, a hand-checked two-way panel, the Ast formula inverse check, independent recomputation of the
loads from the .e2k text, a failing panel and mutation tests on temp copies.
"""
from __future__ import annotations

import math
import re
import shutil
from pathlib import Path

import pandas as pd
import pytest

import src.beam_deflection as bd
import src.slab_design as sd

ROOT = Path(__file__).resolve().parents[1]
T = ROOT / "tables"
E2K = T / "Chatra Bahadur Ramel_ULS.e2k"
CFG = sd.load_config()
IS456 = bd.load_config()
TXT = E2K.read_text(encoding="utf-8", errors="replace")


@pytest.fixture(scope="module")
def project():
    return sd.design_project(T, TXT, 20, [8], [])


# ------------------------------------------------------------------ tables and formulas
def test_table_26_anchor_interior_square():
    c = sd.table_26(1, 1.0, CFG)
    assert (c["ax_neg"], c["ax_pos"], c["ay_neg"], c["ay_pos"]) == (0.032, 0.024, 0.032, 0.024)


def test_table_26_interpolation_and_missing_moments():
    # case 4 between 1.2 (0.060) and 1.3 (0.065): 1.25 -> 0.0625
    assert sd.table_26(4, 1.25, CFG)["ax_neg"] == pytest.approx(0.0625)
    assert sd.table_26(6, 1.0, CFG)["ax_neg"] is None and sd.table_26(9, 1.0, CFG)["ay_neg"] is None
    with pytest.raises(ValueError):
        sd.table_26(1, 2.2, CFG)


def test_case_from_edges_round_trip():
    for case in range(1, 10):
        assert sd.case_of(*sd.disc_of_case(case), CFG) == case


def test_ast_formula_inverse():
    # plug Ast back into Mu = 0.87 fy Ast d (1 - Ast fy / (b d fck)); the IS closed form uses 4.6 for 4/0.87 = 4.598,
    # so the round trip agrees to about 0.05 %, not exactly
    for mu in (2.0, 5.0, 11.2, 20.0):
        ast = sd.ast_required(mu, 1000, 101, 20, 500)
        assert sd.moment_of(ast, 1000, 101, 20, 500) == pytest.approx(mu, rel=1e-3)
    exact = lambda mu: 1000 * 101 * 20 / (2 * 500) * (1 - math.sqrt(1 - 4 * mu * 1e6 / (0.87 * 20 * 1000 * 101 ** 2)))
    assert sd.moment_of(exact(11.2), 1000, 101, 20, 500) == pytest.approx(11.2, rel=1e-12)
    with pytest.raises(ValueError):
        sd.ast_required(80.0, 1000, 101, 20, 500)


def test_mu_lim_and_shear_tables():
    # Fe500: xu,max/d = 0.46 -> 0.36*0.46*(1 - 0.42*0.46) = 0.13361; sample "d = 64.74" for 11.2 kN m
    assert sd.mu_lim_factor(500, CFG) == pytest.approx(0.13361, abs=1e-5)
    assert math.sqrt(11.2e6 / (sd.mu_lim_factor(500, CFG) * 20 * 1000)) == pytest.approx(64.74, abs=0.01)
    # Table 19 M20 between 0.25 (0.36) and 0.50 (0.48): pt 0.34 -> 0.4032 (sample 0.40); k = 1.30 for D <= 150
    assert sd.tau_c(0.34, 20, CFG) == pytest.approx(0.4032, abs=1e-4)
    assert sd.k_slab(125, CFG) == 1.30 and sd.k_slab(300, CFG) == 1.00


def test_bar_selection_spacing_rules():
    # 8 mm bars, Ast 273 mm2/m: 1000*50.27/273 = 184 -> 175 mm (25 mm steps), area 287
    dia, s, prov = sd.select_bars(273, 300, [8], CFG)
    assert (dia, s) == (8, 175) and prov == pytest.approx(287.2, abs=0.1)
    # capped by the maximum spacing
    assert sd.select_bars(150, 300, [8], CFG)[1] == 300
    # 8 mm would need < 100 mm: the next diameter of the list is used
    assert sd.select_bars(600, 300, [8, 10], CFG)[0] == 10


# ------------------------------------------------------------------ hand-checked panel
def test_hand_checked_interior_square_panel():
    # 4.0 x 4.0 m c/c, all edges continuous on 250 mm beams, D 125, cover 20, 8 mm: d = 101
    # clear = 3750; narrow-support limit min(3750/12, 600) = 312.5 > 250 -> L = min(3750 + 101, 4000) = 3851
    # w = 1.5 (3.0 + 2.0) = 7.5 kN/m2; case 1, ly = 3750 + 93 (d_y) = 3843 < lx -> ratio taken as 1.0
    pan = sd.Panel("S", "P", 1, 0, 4, 0, 4)
    pan.edges = {s: sd.Edge(s, 4, True, True, 250) for s in ("x0", "x1", "y0", "y1")}
    r = sd.design_panel(pan, 125, 20, 500, 3.0, 2.0, 20, [8], 1, CFG, IS456)
    assert r["lx"] == pytest.approx(3851) and r["d"] == pytest.approx(101)
    # Mx- = 0.032 * 7.5 * 3.851^2 = 3.559 kN m (ratio clamps to the 1.0 column)
    assert r["m"]["x_neg"] == pytest.approx(0.032 * 7.5 * 3.851 ** 2, rel=1e-3)
    # Ast,min = 0.12 % of 1000 x 125 = 150 mm2/m governs Mx- (Ast calc about 82 mm2/m)
    assert r["steel"]["x_neg"]["req"] == pytest.approx(150)
    # shear V = 7.5 * 3.851 / 2 = 14.44 kN/m -> tau_v = 0.143 N/mm2
    assert r["tv"] == pytest.approx(7.5 * 3.851 / 2 / 101, rel=1e-6)
    assert r["alpha"] == 26 and r["ok"]


def test_failing_panel_is_not_ok():
    # 5.5 x 9 m single panel, all edges discontinuous on narrow beams, D 125, heavy load: L/d fails
    pan = sd.Panel("S", "P", 1, 0, 5.5, 0, 9)
    pan.edges = {s: sd.Edge(s, 1, False, True, 230) for s in ("x0", "x1", "y0", "y1")}
    r = sd.design_panel(pan, 125, 20, 500, 4.0, 4.0, 20, [8, 10], None, CFG, IS456)
    assert r["kind"] == "Two Way Slab" and r["case"] == 9
    assert r["ok"] is False


# ------------------------------------------------------------------ project run vs independent recomputation
def test_panels_and_loads_recomputed(project):
    pats = pd.read_csv(T / "24_Load_Patterns.csv").set_index("Name")["Type"]
    loads = re.findall(r'AREALOAD\s+"([^"]+)"\s+"([^"]+)".*LC\s+"([^"]+)"\s+FVAL\s+([\d.Ee+-]+)', TXT)
    for r in project["rows"]:
        dead = sum(float(v) * 1000 for lab, st, lc, v in loads if (lab, st) == (r["label"], r["story"])
                   and pats[lc] in ("Dead", "Super Dead"))
        live = sum(float(v) * 1000 for lab, st, lc, v in loads if (lab, st) == (r["label"], r["story"])
                   and pats[lc] in ("Live", "Roof Live"))
        assert r["dl"] == pytest.approx(0.125 * 24.99 + dead, abs=0.01)   # 125 mm x M20 weight per volume
        assert r["ll"] == pytest.approx(live)
        assert r["w"] == pytest.approx(1.5 * (r["dl"] + r["ll"]))
        for k, st in r["steel"].items():
            assert st["prov"] >= st["req"] - 1e-9 and st["req"] >= r["ast_min"] - 1e-9
            if st["mu"]:
                assert sd.moment_of(st["calc"], 1000, st["d"], 20, 500) == pytest.approx(st["mu"], rel=1e-3)
    floors = pd.read_csv(T / "16b_Floor_Connectivity.csv")
    assert len(project["rows"]) + len(project["unresolved"]) == floors["UniqueName"].nunique()
    assert project["governing"] is max(project["rows"], key=lambda r: r["util"])


def test_cantilever_balcony_and_one_way_panels(project):
    by = {r["panel"]: r for r in project["rows"]}
    f8 = by["Story3 F8"]
    assert f8["kind"] == "Cantilever Slab" and f8["alpha"] == 7 and f8["free_edges"] == ["y1"]
    assert f8["m"]["x_neg"] == pytest.approx(0.5 * f8["w"] * (f8["lx"] / 1000) ** 2)
    f2 = by["Story2 F2"]
    assert f2["kind"] == "One Way Slab" and f2["ratio"] > 2


def test_non_rectangular_panels_unresolved(project):
    reasons = {u["panel"]: u["reason"] for u in project["unresolved"]}
    assert "rectangle" in reasons["Story2 F12"]


def test_edge_override_changes_case(project):
    base = next(r for r in project["rows"] if r["panel"] == "Story1 F7")
    res = sd.design_project(T, TXT, 20, [8], [{"Story": "Story1", "Slab label": "F7", "IS 456 Table 26 case (1-9)": 9}])
    r = next(r for r in res["rows"] if r["panel"] == "Story1 F7")
    assert base["case"] == 4 and r["case"] == 9 and r["m"]["x_neg"] is None


# ------------------------------------------------------------------ mutation tests (temp copies)
def test_mutation_live_load_raises_moments(project, tmp_path):
    txt = TXT.replace('"F15"  "Story1"  TYPE "UNIFF"  DIR "GRAV"  LC "Live"  FVAL 0.002',
                      '"F15"  "Story1"  TYPE "UNIFF"  DIR "GRAV"  LC "Live"  FVAL 0.005')
    assert txt != TXT
    res = sd.design_project(T, txt, 20, [8], [])
    a = next(r for r in project["rows"] if r["panel"] == "Story1 F15")
    b = next(r for r in res["rows"] if r["panel"] == "Story1 F15")
    assert b["ll"] == pytest.approx(5.0) and b["m"]["x_neg"] > a["m"]["x_neg"]


def test_mutation_thin_slab_fails(tmp_path):
    txt = TXT.replace('SLABTHICKNESS 125', 'SLABTHICKNESS 80')
    res = sd.design_project(T, txt, 20, [8], [])
    assert any(not r["ok"] for r in res["rows"])


def test_mutation_removed_neighbour_makes_edge_discontinuous(project, tmp_path):
    t = tmp_path / "tables"
    shutil.copytree(T, t)
    fl = pd.read_csv(t / "16b_Floor_Connectivity.csv")
    fl = fl[~((fl["Story"] == "Story1") & (fl["FloorBay"] == "F9"))]
    fl.to_csv(t / "16b_Floor_Connectivity.csv", index=False)
    res = sd.design_project(t, TXT, 20, [8], [])
    a = next(r for r in project["rows"] if r["panel"] == "Story1 F7")
    b = next(r for r in res["rows"] if r["panel"] == "Story1 F7")
    assert b["case"] != a["case"]


# ------------------------------------------------------------------ builder (context) and template
def _builder(wb: Path = ROOT / "inputs" / "Project_Input.xlsx", tables: Path = T):
    from src.context_builder import ContextBuilder
    b = ContextBuilder()
    b._read_excel(wb)
    b._read_e2k(E2K)
    b._tables_dir = tables
    b._build_slab_design()
    return b


def test_builder_prints_governing_panel(project):
    b = _builder()
    sheet = b.ctx["table"]["design"]["slab_design_output"]
    g = project["governing"]
    assert sheet["kind"] == f"{g['kind']} (panel {g['label']}, {g['story']})"
    assert sheet["lx"] == f"{g['lx'] / 1000:.2f}" and sheet["d"] == f"{g['d']:.0f}"
    assert sheet["allowable"] == f"{g['allowable']:.1f}" and sheet["actual"] == f"{g['actual']:.1f}"
    assert sheet["x_neg_prov"] == f"{g['steel']['x_neg']['prov']:.0f}"
    assert b.ctx["design"]["slab_design"]["governing"] == g["panel"]


def test_template_maps_every_sheet_field():
    from tools import make_template as mt
    b = _builder()
    assert set(mt.SLAB_SHEET_CELLS.values()) <= set(b.ctx["table"]["design"]["slab_design_output"])
    assert mt.REPLACED_TABLES == {}


def test_mutation_missing_cover_unresolves_sheet(tmp_path):
    import openpyxl
    wb_path = tmp_path / "wb.xlsx"
    shutil.copy(ROOT / "inputs" / "Project_Input.xlsx", wb_path)
    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Design Inputs"]
    for r in range(2, ws.max_row + 1):
        if ws.cell(r, 1).value == "design.slab_clear_cover_mm":
            ws.cell(r, 3).value = None
    wb.save(wb_path)
    b = _builder(wb_path)
    assert b.ctx["table"]["design"]["slab_design_output"] == "UNRESOLVED"
    assert "slab_clear_cover_mm" in b.key_reasons["table.design.slab_design_output"]
