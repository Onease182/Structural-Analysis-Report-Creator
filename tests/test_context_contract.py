"""Template/context contract (TASKS T1).

The contract is checked on the context the real builder produces from the committed sample data;
every failure rule of tools/check_contract.py is shown to fire on a perturbed copy (mutation tests).
"""
from __future__ import annotations

import copy
import math
import shutil
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pytest
import yaml
from docx import Document

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import check_contract as cc  # noqa: E402
from src.context_builder import DEFERRED_MARKER, UNRESOLVED_VALUE, ContextBuilder, load_deferred  # noqa: E402

TABLES = ROOT / "tables"


@pytest.fixture(scope="module")
def refs() -> cc.TemplateRefs:
    return cc.template_references()


@pytest.fixture(scope="module")
def builder() -> ContextBuilder:
    return cc.build_sample_context()


@pytest.fixture(scope="module")
def deferred_cfg() -> dict:
    return load_deferred(cc.DEFERRED_CFG)


def _evaluate(builder, refs, deferred_cfg, text=None):
    if text is None:
        text = cc.NEEDS_DECISION.read_text(encoding="utf-8")
    return cc.evaluate(builder, refs, deferred_cfg, text)


def _clone(builder: ContextBuilder) -> ContextBuilder:
    other = ContextBuilder.__new__(ContextBuilder)
    other.__dict__.update(copy.deepcopy(builder.__dict__))
    return other


def _drop(ctx: dict, key: str) -> None:
    *parents, last = key.split(".")
    for p in parents:
        ctx = ctx[p]
    del ctx[last]


# ---------------------------------------------------------------- the contract on the real context
def test_contract_holds_for_the_sample_project(builder, refs, deferred_cfg):
    report = _evaluate(builder, refs, deferred_cfg)
    assert report.errors == []
    statuses = {r.status for r in report.results}
    assert statuses <= {"OK", "UNRESOLVED", "IMAGE_MISSING", "DEFERRED"}


def test_template_parse_finds_the_loops_and_conditions(refs):
    loops = {lp.path: lp.fields for lp in refs.loops}
    # the four sample loop tables plus one loop per T7 table of config/figure_slots.yaml (owner gate d, T7)
    from src import figure_slots as fs
    t7 = {k + (".groups" if spec.get("groups") or k in _t7_group_keys() else ".rows")
          for k, spec in fs.load()["tables"].items()}
    assert set(loops) == {"table.seismic.vertical_force_dist.rows", "table.modal.rayleigh_x.rows",
                          "table.modal.rayleigh_y.rows", "table.modal.periods_mass_part.rows"} | t7
    assert loops["table.modal.rayleigh_x.rows"] == {"level", "wi", "di_mm", "di_m", "di2", "fi", "fi_di", "wi_di2"}
    assert "building.has_staircase" in refs.conditions
    assert len(refs.variables) > 100


def test_rayleigh_footer_is_a_placeholder_not_a_sample_number():
    doc = Document(str(cc.TEMPLATE))
    footers = [tbl.rows[-1].cells[-1].text for tbl in doc.tables
               if tbl.rows and "Rayleigh time period" in tbl.rows[-1].cells[0].text]
    assert footers == ["{{ modal.rayleigh_period_x_s }}", "{{ modal.rayleigh_period_y_s }}"]


def _t7_group_keys() -> set[str]:
    from src import figure_slots as fs
    return {s["table"] for s in fs.load()["slots"] if s["action"] == "group"}


def test_every_loop_table_has_data_rows(builder, refs):
    for loop in refs.loops:
        rows = cc.lookup(builder.ctx, loop.path)
        base = loop.path.rsplit(".", 1)[0]
        if base + ".available" in refs.conditions and cc.lookup(builder.ctx, base + ".available") is False:
            # a guarded table (T7 / T15) inside {%p if available %} that the data cannot fill: UNRESOLVED + reason
            assert rows == UNRESOLVED_VALUE and builder.key_reasons.get(loop.path), loop.path
            continue
        assert isinstance(rows, list) and rows, loop.path
        for row in rows:
            assert all(str(row[f]).strip() for f in loop.fields), (loop.path, row)


def test_codes_placeholders_have_values(builder, refs):
    for key in refs.variables:
        if key.startswith("codes."):
            value = cc.lookup(builder.ctx, key)
            assert isinstance(value, str) and value.strip() and value != UNRESOLVED_VALUE, key


# ---------------------------------------------------------------- independent recomputation from the CSVs
def _step(direction: str) -> tuple[str, int, float]:
    text = (TABLES / "Chatra Bahadur Ramel_ULS.e2k").read_text(encoding="utf-8", errors="replace")
    import re
    m = re.search(rf'SEISMIC\s+"([^"]+)".*?DIR\s+"({direction}[^"]*)".*?HEIGHTEXPONENT\s+([0-9.]+)', text)
    case, dirs, k = m.group(1), m.group(2).split(), float(m.group(3))
    return case, dirs.index(direction) + 1, k


def test_loop_totals_match_an_independent_pandas_recomputation(builder):
    g = yaml.safe_load((ROOT / "config/seismic_formulas.yaml").read_text(encoding="utf-8"))["rayleigh_period"]["gravity_m_s2"]
    mass = pd.read_csv(TABLES / "09_Centers_Mass_Rigid.csv").set_index("Story")
    heights = pd.read_csv(TABLES / "12_Story_Definitions.csv")
    elev = heights["Height"][::-1].cumsum()[::-1]
    elev.index = heights["Story"]
    forces = pd.read_csv(TABLES / "05_Story_Forces.csv")
    disps = pd.read_csv(TABLES / "33_Story_Max_Avg_Displacements.csv")
    totals = builder.ctx["totals"]
    for direction in ("X", "Y"):
        case, step, k = _step(direction)
        f = forces[(forces.OutputCase == case) & (forces.StepNumber == step) & (forces.Location == "Top")]
        v = f.set_index("Story")[f"V{direction}"].abs()
        fi = v - v.shift(1).fillna(0.0)  # rows are top-down
        d = disps[(disps.OutputCase == case) & (disps.StepNumber == step) & (disps.Direction == direction)].set_index("Story")["Average"]
        w = mass[f"Mass{direction}"] * g
        t = 2 * math.pi * math.sqrt((w * d ** 2).sum() / (g * (fi * d).sum()))
        assert builder.ctx["modal"][f"rayleigh_period_{direction.lower()}_s"] == f"{t:.3f}"
        assert totals[f"fi_di_{direction.lower()}"] == f"{(fi * d).sum():.3f}"
        assert totals[f"wi_di2_{direction.lower()}"] == f"{(w * d ** 2).sum():.4f}"
        if direction == "X":
            wkg = mass["MassX"] * 1000.0
            assert totals["wi_kg"] == f"{wkg.sum():,.2f}"
            assert totals["wi_hik"] == f"{(wkg * elev.reindex(wkg.index) ** k).sum():,.2f}"
            assert totals["fi"] == f"{fi.sum():.2f}"
    modal = pd.read_csv(TABLES / "02_Modal_Mass_Ratios.csv", dtype=str)
    rows = builder.ctx["table"]["modal"]["periods_mass_part"]["rows"]
    assert [r["period"] for r in rows] == list(modal["Period"])


def test_perturbed_mass_changes_the_loop_table_and_totals(builder):
    with tempfile.TemporaryDirectory() as td:
        tables = Path(td) / "tables"
        shutil.copytree(TABLES, tables)
        path = tables / "09_Centers_Mass_Rigid.csv"
        df = pd.read_csv(path)
        df.loc[df.Story == "Story3", "MassX"] *= 1.10
        df.to_csv(path, index=False)
        mutated = ContextBuilder()
        mutated.build(tables, ROOT / "sls_tables", tables / "Chatra Bahadur Ramel_ULS.e2k",
                      ROOT / "inputs" / "Project_Input.xlsx", Path(td) / "out")
    before = builder.ctx["table"]["seismic"]["vertical_force_dist"]["rows"][0]["wi"]
    after = mutated.ctx["table"]["seismic"]["vertical_force_dist"]["rows"][0]["wi"]
    assert before != after
    assert mutated.ctx["totals"]["wi_kg"] != builder.ctx["totals"]["wi_kg"]
    assert mutated.ctx["modal"]["rayleigh_period_x_s"] != builder.ctx["modal"]["rayleigh_period_x_s"]


# ---------------------------------------------------------------- limits come from the sample's own words
def test_code_limits_values_are_stated_in_the_sample_text(builder):
    limits = yaml.safe_load((ROOT / "config/code_limits.yaml").read_text(encoding="utf-8"))["limits"]
    paragraphs = [p.text for p in Document(str(ROOT / "Chatra Bahadur Ramtel.docx")).paragraphs]
    for key, spec in limits.items():
        if "sample_text" in spec:
            quote = spec["sample_text"]["quote"]
            assert quote in paragraphs[spec["sample_text"]["paragraph"]], key
            assert str(spec["value"]) in quote, key
        else:
            assert spec["from"].startswith("nbc105_drift.yaml#"), key
        assert float(cc.lookup(builder.ctx, key)) == pytest.approx(
            float(spec["value"]) if "value" in spec else
            float(cc.lookup(yaml.safe_load((ROOT / "config/nbc105_drift.yaml").read_text(encoding="utf-8")),
                            spec["from"].split("#")[1])))


# ---------------------------------------------------------------- each failure rule fires (mutation tests)
def test_missing_reference_fails(builder, refs, deferred_cfg):
    b = _clone(builder)
    _drop(b.ctx, "building.location")
    assert any("building.location: MISSING" in e for e in _evaluate(b, refs, deferred_cfg).errors)


def test_empty_loop_table_fails(builder, refs, deferred_cfg):
    b = _clone(builder)
    b.ctx["table"]["modal"]["rayleigh_x"]["rows"] = []
    errors = _evaluate(b, refs, deferred_cfg).errors
    assert any("table.modal.rayleigh_x.rows: EMPTY" in e for e in errors)


def test_empty_loop_field_fails(builder, refs, deferred_cfg):
    b = _clone(builder)
    b.ctx["table"]["seismic"]["vertical_force_dist"]["rows"][1]["hik"] = ""
    errors = _evaluate(b, refs, deferred_cfg).errors
    assert any("vertical_force_dist.rows: EMPTY" in e and "r.hik" in e for e in errors)


def test_empty_codes_placeholder_fails(builder, refs, deferred_cfg):
    b = _clone(builder)
    b.ctx["codes"]["clauses"]["soft_storey"] = ""
    assert any("codes placeholder codes.clauses.soft_storey" in e for e in _evaluate(b, refs, deferred_cfg).errors)


def test_unresolved_codes_placeholder_fails(builder, refs, deferred_cfg):
    b = _clone(builder)
    b.ctx["codes"]["limits"]["reentrant_proj_pct"] = UNRESOLVED_VALUE
    assert any("codes.limits.reentrant_proj_pct renders UNRESOLVED" in e for e in _evaluate(b, refs, deferred_cfg).errors)


def test_unlisted_unresolved_key_fails(builder, refs, deferred_cfg):
    unresolved = [r.key for r in _evaluate(builder, refs, deferred_cfg).results if r.status == "UNRESOLVED"]
    assert unresolved, "the sample has UNRESOLVED keys; this mutation needs one"
    text = cc.NEEDS_DECISION.read_text(encoding="utf-8")
    stripped = "\n".join(line for line in text.splitlines() if f"`{unresolved[0]}`" not in line)
    errors = _evaluate(builder, refs, deferred_cfg, stripped).errors
    assert any(unresolved[0] in e and "not listed" in e for e in errors)


def test_non_foundation_deferred_key_fails(builder, refs, deferred_cfg):
    cfg = dict(deferred_cfg)
    cfg["seismic.soil_class"] = {"reason": "not allowed"}
    errors = _evaluate(builder, refs, cfg).errors
    assert any("seismic.soil_class is not foundation-related" in e for e in errors)


def test_deferred_key_with_a_value_fails(builder, refs, deferred_cfg):
    cfg = dict(deferred_cfg)
    cfg["foundation.modeling_software"] = {"reason": "test"}
    errors = _evaluate(builder, refs, cfg).errors
    assert any("deferred key foundation.modeling_software was also supplied a value" in e for e in errors)


def test_builder_never_gives_a_deferred_key_a_value(builder, deferred_cfg):
    for key in deferred_cfg:
        assert cc.lookup(builder.ctx, key) == DEFERRED_MARKER, key
    # a source that supplies a deferred key is ignored and recorded, never stored
    fresh = ContextBuilder()
    fresh._set("foundation.support_condition", "fixed supports", "excel")
    assert fresh._raw_get("foundation.support_condition") is None
    assert fresh.deferred_ignored and fresh.deferred_ignored[0].startswith("foundation.support_condition")


def test_deferred_doc_is_generated_from_the_config(deferred_cfg):
    text = (ROOT / "docs" / "deferred.md").read_text(encoding="utf-8")
    assert text == cc.render_deferred(deferred_cfg)
