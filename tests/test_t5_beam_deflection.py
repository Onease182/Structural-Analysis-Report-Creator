"""TASKS T5: beam deflection check by span/depth ratio per IS 456:2000 cl. 23.2 (src/beam_deflection.py).

Hand-checked arithmetic, the sample report's own Table 14 numbers for the Fig. 4 factor, independent pandas
recomputation of every checked beam, a failing beam printing "Not Ok", and mutation tests on temp copies.
"""
from __future__ import annotations

import math
import shutil
from pathlib import Path

import pandas as pd
import pytest

import src.beam_deflection as bd
from generate_sls_drift_report import DEFAULT_BEAM_LADDER, select_ladder_area

ROOT = Path(__file__).resolve().parents[1]
T = ROOT / "tables"
E2K = T / "Chatra Bahadur Ramel_ULS.e2k"
WB = ROOT / "inputs" / "Project_Input.xlsx"
CFG = bd.load_config()


def pick(a):
    return select_ladder_area(a, DEFAULT_BEAM_LADDER)


def _builder(tables: Path = T, wb: Path = WB):
    from src.context_builder import ContextBuilder
    b = ContextBuilder()
    b._read_excel(wb)
    b._read_e2k(E2K)
    b._tables_dir = tables
    b._build_beam_deflection()
    return b


@pytest.fixture(scope="module")
def built():
    return _builder()


# ------------------------------------------------------------------ formulas
def test_kt_matches_sample_table_14():
    # Sample Table 14: pt = 0.229 %, fs = 239 N/mm2 -> modification factor about 1.68.
    # den = 0.225 + 0.00322*239 - 0.625*log10(1/0.229) = 0.225 + 0.76958 - 0.625*0.64016 = 0.59448 -> 1.682
    assert bd.tension_factor(239, 0.229, CFG) == pytest.approx(1.682, abs=0.001)


def test_kt_grows_as_steel_falls_and_is_capped():
    assert bd.tension_factor(240, 0.3, CFG) > bd.tension_factor(240, 1.0, CFG) > bd.tension_factor(240, 2.0, CFG)
    assert bd.tension_factor(100, 0.1, CFG) == 2.0          # denominator 0.547 - 0.625 < 0 -> cap


def test_hand_checked_continuous_beam():
    # 250 x 430, cover 35 -> d = 395; L = 3836 mm (clear span, cl. 22.2 (b) 1); Ast_req 212, Ast_prov 339 (3-12), fy 500
    # fs = 0.58*500*212/339 = 181.357 N/mm2; pt = 100*339/(250*395) = 0.34329 %
    # den = 0.225 + 0.00322*181.357 - 0.625*log10(1/0.34329) = 0.225 + 0.58397 - 0.29019 = 0.51878 -> Kt = 1.9276
    # permissible = 26 * 1.9276 = 50.12; provided = 3836/395 = 9.711 -> Ok
    r = bd.check_section("Continuous", 3836, 250, 430, 35, 212, 339, 500, CFG)
    assert r["d_mm"] == 395
    assert r["fs"] == pytest.approx(181.357, abs=1e-3)
    assert r["pt"] == pytest.approx(0.34329, abs=1e-5)
    assert r["kt"] == pytest.approx(1.9276, abs=1e-4)
    assert r["permissible"] == pytest.approx(50.12, abs=0.01)
    assert r["provided"] == pytest.approx(9.711, abs=1e-3)
    assert r["ok"] is True


def test_failing_beam_is_not_ok():
    # 6000 mm simply supported, 230 x 300, d = 265: provided 22.64; fs = 0.58*500*1 = 290, pt = 100*1206/(230*265) = 1.979
    # den = 0.225 + 0.9338 + 0.625*log10(1.979) = 1.3442 -> Kt = 0.744; permissible = 20*0.744 = 14.9 < 22.64
    r = bd.check_section("Simply supported", 6000, 230, 300, 35, 1206, 1206, 500, CFG)
    assert r["kt"] == pytest.approx(0.744, abs=1e-3)
    assert r["ok"] is False


def test_span_over_limit_is_unresolved():
    with pytest.raises(bd.Unresolved, match="10"):
        bd.check_section("Continuous", 10500, 300, 600, 35, 500, 600, 500, CFG)


def test_effective_span_rules():
    # narrow supports: min(clear + d, c/c)
    assert bd.effective_span("Continuous", 9000, 8700, 500, 300, 300, False, False, CFG)[0] == 9000
    # wide supports, intermediate span: clear span
    assert bd.effective_span("Continuous", 4216, 3861, 395, 355, 355, False, False, CFG)[0] == 3861
    # wide supports, one end discontinuous: clear + min(d/2, w/2) = 3861 + 177.5
    assert bd.effective_span("Continuous", 4216, 3861, 395, 355, 355, True, False, CFG)[0] == 4038.5
    # simply supported: min(clear + d, c/c)
    assert bd.effective_span("Simply supported", 4216, 3966, 215, 250, 250, False, False, CFG)[0] == 4181
    # cantilever: max(clear + d/2, c/c) with clear = c/c - w/2
    assert bd.effective_span("Cantilever", 1219, 1041.5, 395, 355, None, False, False, CFG)[0] == 1239


# ------------------------------------------------------------------ project run vs independent recomputation
def test_every_beam_recomputed_with_pandas(built):
    res = built.ctx["design"]["beam_deflection"]
    rect = pd.read_csv(T / "22b_Frame_Sect_Rect.csv").set_index("Name")
    des = pd.read_csv(T / "08_Beam_Design.csv")
    hidden = des[des["DesignSect"].str.contains("Hidden")][["Story", "Label"]].drop_duplicates()
    beams = des[["Story", "Label"]].drop_duplicates()
    assert len(res["rows"]) + len(res["excluded"]) + len(res["unresolved"]) == len(beams)
    assert len(res["excluded"]) == len(hidden)
    assert res["unresolved"] == []
    for r in res["rows"]:
        b = rect.loc[r["section"], "t2"] * 1000
        d = rect.loc[r["section"], "t3"] * 1000 - 35
        sel = des[(des["Story"] == r["story"]) & (des["Label"] == r["beam"])]
        if r["support"] == "Cantilever":
            req = sel["AsTop"].max() * 1e6
        else:
            req = sel.loc[sel["Location"] == "Middle", "AsBot"].max() * 1e6
        assert r["ast_req"] == pytest.approx(req, abs=0.1)
        assert r["d_mm"] == pytest.approx(d)
        pt = 100 * r["ast_prov"] / (b * d)
        fs = 0.58 * 500 * req / r["ast_prov"]
        den = 0.225 + 0.00322 * fs - 0.625 * math.log10(1 / pt)
        kt = 2.0 if den <= 0 else min(2.0, 1 / den)
        basic = {"Cantilever": 7, "Simply supported": 20, "Continuous": 26}[r["support"]]
        assert r["permissible"] == pytest.approx(basic * kt, abs=1e-3)
        assert r["provided"] == pytest.approx(r["L_mm"] / d, abs=1e-3)
        assert r["ok"] == (r["provided"] <= r["permissible"])
    worst = max(res["rows"], key=lambda r: r["provided"] / r["permissible"])
    assert res["governing"] == f"{worst['story']} {worst['beam']}"


def test_table_14_prints_governing_beam(built):
    t = built.ctx["table"]["design"]
    gov = built.ctx["design"]["beam_deflection"]["governing"]
    row = next(r for r in built.ctx["design"]["beam_deflection"]["rows"] if f"{r['story']} {r['beam']}" == gov)
    story, beam = gov.split()
    assert t["beam_boundary"] == f"{row['support']} (beam {beam}, {story})"
    assert t["beam_effective_span"] == f"{row['L_mm']:.0f} mm"
    assert t["beam_provided_ld"] == f"{row['provided']:.2f}"
    assert t["beam_permissible_ld"] == f"{row['permissible']:.1f}"
    assert t["beam_check_result"].endswith(", Ok")
    assert [r["value"] for r in t["beam_deflection_check"]] == [
        t[k.rsplit(".", 1)[1]] for k in __import__("src.context_builder", fromlist=["x"]).ContextBuilder.BEAM_DEFLECTION_KEYS]


def test_table_14_item_texts_carry_the_governing_beam(built):
    t = built.ctx["table"]["design"]
    gov = built.ctx["design"]["beam_deflection"]["governing"]
    row = next(r for r in built.ctx["design"]["beam_deflection"]["rows"] if f"{r['story']} {r['beam']}" == gov)
    assert t["beam_item_prov"] == f"Provided L/d = {row['L_mm']:.0f} / {row['d_mm']:g}"
    assert t["beam_item_perm"] == f"Permissible L/d = {row['basic']:g} × {row['kt']:.2f}"
    assert row["support"].lower() in t["beam_item_basic"]
    assert f"({row['ast_req']:.0f}/{row['ast_prov']:.0f})" in t["beam_item_fs"]
    for text in (t["beam_item_d"], t["beam_item_pt"], t["beam_item_ast_prov"]):
        assert "430" not in text and "226" not in text and "2-12" not in text   # no sample numbers left


def test_generated_workbook_has_sample_beam_supports(tmp_path):
    from src.input_workbook import InputWorkbook
    path = tmp_path / "wb.xlsx"
    InputWorkbook().generate(path)
    data, _ = InputWorkbook().read(path)
    rows = data["design"]["beam_support_overrides"]
    assert {"Story": "Story1", "Beam label": "B17", "Support type": "Simply supported"} in rows and len(rows) == 14


def test_beam_without_column_needs_declaration():
    txt = E2K.read_text(encoding="utf-8", errors="replace")
    res = bd.check_project(T, txt, {"Beam 250 x 430": 500.0, "S. Beam 250X250": 500.0}, "Continuous", [], 35, pick)
    reasons = {u["beam"]: u["reason"] for u in res["unresolved"]}
    assert "Story3 B11" in reasons and "Beam Supports" in reasons["Story3 B11"]
    assert "Story1 B17" in reasons
    assert all(f"{r['story']} {r['beam']}" not in reasons for r in res["rows"])


def test_unknown_override_type_is_refused():
    txt = E2K.read_text(encoding="utf-8", errors="replace")
    with pytest.raises(ValueError, match="support type"):
        bd.check_project(T, txt, {}, "Continuous", [{"Story": "Story1", "Beam label": "B1", "Support type": "Fixed"}], 35, pick)


# ------------------------------------------------------------------ mutation tests (temp copies)
def _copy_tables(tmp_path: Path) -> Path:
    dst = tmp_path / "tables"
    shutil.copytree(T, dst)
    return dst


def test_mutation_shallow_secondary_beam_prints_not_ok(tmp_path):
    t = _copy_tables(tmp_path)
    rect = pd.read_csv(t / "22b_Frame_Sect_Rect.csv")
    rect.loc[rect["Name"] == "S. Beam 250X250", "t3"] = 0.12      # d = 85 mm: L/d about 47.7
    rect.to_csv(t / "22b_Frame_Sect_Rect.csv", index=False)
    b = _builder(t)
    res = b.ctx["design"]["beam_deflection"]
    assert "Story1 B17" in res["not_ok"]
    assert b.ctx["table"]["design"]["beam_check_result"].endswith(", Not Ok")
    assert ">" in b.ctx["table"]["design"]["beam_check_result"]


def test_mutation_required_steel_changes_output(tmp_path, built):
    t = _copy_tables(tmp_path)
    des = pd.read_csv(t / "08_Beam_Design.csv")
    m = (des["Story"] == "Story1") & (des["Label"] == "B17") & (des["Location"] == "Middle")
    des.loc[m, "AsBot"] = 0.000330                               # 330 mm2 -> same 3-12 bars, higher fs
    des.to_csv(t / "08_Beam_Design.csv", index=False)
    res = _builder(t).ctx["design"]["beam_deflection"]
    row = next(r for r in res["rows"] if r["story"] == "Story1" and r["beam"] == "B17")
    base = next(r for r in built.ctx["design"]["beam_deflection"]["rows"] if r["story"] == "Story1" and r["beam"] == "B17")
    assert row["ast_req"] == pytest.approx(330)
    assert row["fs"] > base["fs"] and row["permissible"] < base["permissible"]


def test_mutation_missing_cover_unresolves_table(tmp_path):
    import openpyxl
    wb_path = tmp_path / "wb.xlsx"
    shutil.copy(WB, wb_path)
    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Design Inputs"]
    for r in range(2, ws.max_row + 1):
        if ws.cell(r, 1).value == "design.beam_effective_cover_mm":
            ws.cell(r, 3).value = None
    wb.save(wb_path)
    b = _builder(wb=wb_path)
    assert b.ctx["table"]["design"]["beam_check_result"] == "UNRESOLVED"
    assert "beam_effective_cover_mm" in b.key_reasons["table.design.beam_check_result"]
