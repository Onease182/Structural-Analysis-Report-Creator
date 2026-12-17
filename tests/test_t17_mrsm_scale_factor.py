"""TASKS T17a: NBC 105:2025 cl. 7.5 scale factor of response spectrum results. The owner's Base Reactions rows
(tests/fixtures/rs_base_reactions.csv) are checked by hand; builder tests run the real builder on a temp copy of the
sample tables with response spectrum rows added (the sample fixtures are never changed).
"""
from __future__ import annotations

import csv
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import qa  # noqa: E402
import src.context_builder as cb  # noqa: E402
from src import mrsm  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "rs_base_reactions.csv"
TABLES = ROOT / "tables"
E2K_NAME = "Chatra Bahadur Ramel_ULS.e2k"
WORKBOOK = ROOT / "inputs" / "Project_Input.xlsx"


def _rows(path: Path = FIXTURE) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


# ------------------------------------------------------------------------------------------- owner's rows
def test_owner_rows_hand_check():
    out = {r.case: r for r in mrsm.check(_rows(), {"X": "EQX", "Y": "EQY"})}
    assert set(out) == {"RSX", "RSY"}
    assert out["RSX"].direction == "X" and out["RSY"].direction == "Y"
    # hand values: V = |-1741.9839|, VR = 1491.6828 (X) and 1490.5044 (Y)
    assert out["RSX"].required and out["RSX"].factor == pytest.approx(1741.9839 / 1491.6828, rel=1e-12)
    assert out["RSY"].required and out["RSY"].factor == pytest.approx(1741.9839 / 1490.5044, rel=1e-12)
    assert round(out["RSX"].factor, 3) == 1.168 and round(out["RSY"].factor, 3) == 1.169


def test_vr_not_less_than_v_needs_no_scaling():
    rows = _rows()
    for r in rows:
        if r["OutputCase"] == "RSX":
            r["FX"] = "1741.9839"          # VR = V exactly: not "less than", factor 1
        if r["OutputCase"] == "RSY":
            r["FY"] = "1900"
    out = {r.case: r for r in mrsm.check(rows, {"X": "EQX", "Y": "EQY"})}
    assert not out["RSX"].required and out["RSX"].factor == 1.0
    assert not out["RSY"].required and out["RSY"].factor == 1.0


def test_no_response_spectrum_case_means_not_applicable():
    rows = [r for r in _rows() if r["CaseType"] != "LinRespSpec"]
    assert mrsm.check(rows, {"X": "EQX", "Y": "EQY"}) == []


def test_missing_equivalent_static_case_is_an_error():
    rows = [r for r in _rows() if r["OutputCase"] != "EQY"]
    with pytest.raises(mrsm.MrsmError, match="EQY"):
        mrsm.check(rows, {"X": "EQX", "Y": "EQY"})
    with pytest.raises(mrsm.MrsmError, match="direction Y"):
        mrsm.check(_rows(), {"X": "EQX", "Y": None})


def test_unclear_direction_and_missing_column_are_errors():
    rows = _rows()
    rows[0]["FY"] = rows[0]["FX"]
    with pytest.raises(mrsm.MrsmError, match="unclear"):
        mrsm.check(rows, {"X": "EQX", "Y": "EQY"})
    no_type = [{k: v for k, v in r.items() if k != "CaseType"} for r in _rows()]
    with pytest.raises(mrsm.MrsmError, match="CaseType"):
        mrsm.check(no_type, {"X": "EQX", "Y": "EQY"})


def test_rescaled_factor_rounds_up_so_vr_reaches_v():
    row = {r.case: r for r in mrsm.check(_rows(), {"X": "EQX", "Y": "EQY"})}["RSX"]
    old = 1634.4417                    # e.g. g x I / (Rmu x Omega_u) in mm/s2
    new = mrsm.rescaled_factor(old, row)
    assert new >= old * row.factor and new - old * row.factor < 1e-4
    # a linear RS case: VR scales with the factor, so VR after the rerun is not below V
    assert row.vr_kn * new / old >= row.v_kn
    ok = mrsm.ScaleRow("R", "X", "E", 2000.0, 1741.98, 1.0, False)
    assert mrsm.rescaled_factor(old, ok) == old


# ------------------------------------------------------------------------------------------- builder
def _build_with_rs(tmp: Path, fx: float, fy: float = 5.0) -> cb.ContextBuilder:
    tables = tmp / "tables"
    shutil.copytree(TABLES, tables)
    path = tables / "03_Base_Reactions.csv"
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        fields, rows = reader.fieldnames, list(reader)
    rs = {k: "" for k in fields}
    rs.update({"OutputCase": "RSX", "CaseType": "LinRespSpec", "StepType": "Max", "FX": str(fx), "FY": str(fy),
               "FZ": "0"})
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows + [rs])
    builder = cb.ContextBuilder()
    with tempfile.TemporaryDirectory() as td:
        builder.build(tables, ROOT / "sls_tables", tables / E2K_NAME, WORKBOOK, Path(td))
    return builder


def _qa_line(ctx: dict):
    res = qa.QAResult("t")
    qa.mrsm_scale_factor(res, ctx)
    return res.checks[0]


def test_sample_has_no_rs_case_and_qa_is_green():
    b = cb.ContextBuilder()
    with tempfile.TemporaryDirectory() as td:
        b.build(TABLES, ROOT / "sls_tables", TABLES / E2K_NAME, WORKBOOK, Path(td))
    assert b.ctx["analysis"]["scale_factor_applicable"] is False
    assert "mrsm" not in b.ctx["analysis"]
    line = _qa_line(b.ctx)
    assert line.status == "green" and line.value == "no response spectrum case"


def test_builder_rs_below_esm_requires_scaling(tmp_path):
    b = _build_with_rs(tmp_path, fx=200.0)
    v = float(b.ctx["modal"]["base_shear_etabs_x"])            # EQX-ULS base reaction from the same table
    sf = b.ctx["analysis"]["mrsm"]["scale_factor"]
    assert b.ctx["analysis"]["scale_factor_applicable"] is True
    (row,) = sf["rows"]
    assert row["case"] == "RSX" and row["eq_case"] == b._seismic_case("X")
    assert row["v_kn"] == pytest.approx(v) and row["vr_kn"] == 200.0
    assert row["factor"] == pytest.approx(v / 200.0) and sf["required"] == ["RSX"]
    trow = b.ctx["table"]["analysis"]["mrsm_scale_factor"]["rows"][0]
    assert trow["factor"] == f"{v / 200.0:.3f}" and trow["status"].startswith("VR < V")
    line = _qa_line(b.ctx)
    assert line.status == "red" and f"{v / 200.0:.4f}" in line.note


def test_builder_mutation_rs_above_esm_is_green(tmp_path):
    b = _build_with_rs(tmp_path, fx=300.0)
    (row,) = b.ctx["analysis"]["mrsm"]["scale_factor"]["rows"]
    assert row["factor"] == 1.0 and not row["required"]
    assert _qa_line(b.ctx).status == "green"


def test_builder_unclear_rs_direction_is_unresolved_and_red(tmp_path):
    b = _build_with_rs(tmp_path, fx=200.0, fy=200.0)
    assert b.ctx["analysis"]["scale_factor_applicable"] is True
    assert "cl. 7.5 check not possible" in b.key_reasons["analysis.mrsm.scale_factor"]
    assert "unclear" in b.key_reasons["analysis.mrsm.scale_factor"]
    assert _qa_line(b.ctx).status == "red"
