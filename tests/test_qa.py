"""TASKS T11: qa.py. The QA report recomputes the engineering checks from the source data; every check has a
mutation test on a temp copy of the fixtures (the committed fixtures are never touched)."""
from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import qa  # noqa: E402
from src import build_report as br  # noqa: E402
from src import project_config as pc  # noqa: E402


@pytest.fixture(scope="module")
def sample_run(tmp_path_factory):
    out = tmp_path_factory.mktemp("qa")
    res = qa.run("sample", use_word=False, out_root=out)
    ctx = json.loads((out / "sample" / "context" / "context.json").read_text(encoding="utf-8"))
    return res, ctx, out


@pytest.fixture()
def copy_paths(tmp_path):
    """Temp copies of the sample's ULS/SLS folders as a ProjectPaths."""
    src = br.project_paths("sample")
    tables, sls = tmp_path / "tables", tmp_path / "sls_tables"
    shutil.copytree(src.tables, tables)
    shutil.copytree(src.sls_tables, sls)
    return br.ProjectPaths("sample", tables, sls, tables / src.e2k.name, src.workbook)


def _engineering(ctx, paths):
    res = qa.QAResult("t")
    qa.engineering(res, ctx, paths, pc.load("sample"))
    return res


def _by(res, prefix):
    return [c for c in res.checks if c.name.startswith(prefix)]


# ------------------------------------------------------------------------------------------------ real run
def test_sample_qa_report(sample_run):
    res, ctx, out = sample_run
    reds = [c.name for c in res.checks if c.status == "red"]
    # the sample is extremely irregular in torsion (2.58 > 2.5): the only red lines
    assert reds == ["Torsion delta_max / delta_min", "Blocking issue from the report builder"]
    assert res.overall == "red"
    assert {c.section for c in res.checks} == set(qa.SECTIONS)
    consistency = [c for c in res.checks if c.name.startswith("Consistency:")]
    assert len(consistency) >= 10 and all(c.status == "green" for c in consistency)
    html = (out / "sample" / "qa_report.html").read_text(encoding="utf-8")
    for key, title in qa.SECTIONS.items():
        assert f"({key}) {title}" in html
    assert html.count("class='badge'") == len(res.checks) + 1
    data = json.loads((out / "sample" / "qa_report.json").read_text(encoding="utf-8"))
    assert data["overall"] == "red" and len(data["checks"]) == len(res.checks)


def test_torsion_value_is_recomputed(sample_run):
    res, _, _ = sample_run
    line = _by(res, "Torsion delta_max")[0]
    assert line.value.startswith("2.580 (X, Story2)")
    assert "not permitted" in line.note


def test_unexported_word_step_is_amber_not_green(sample_run):
    res, _, _ = sample_run
    assert _by(res, "Table of contents and PDF")[0].status == "amber"


# -------------------------------------------------------------------------------------- engineering mutations
def test_sample_engineering_lines_green_except_torsion(sample_run, copy_paths):
    _, ctx, _ = sample_run
    res = _engineering(ctx, copy_paths)
    assert [c.name for c in res.checks if c.status == "red"] == [
        "Torsion delta_max / delta_min", "Blocking issue from the report builder"]


def test_mutation_sls_drift_over_limit(sample_run, copy_paths):
    _, ctx, _ = sample_run
    f = copy_paths.sls_tables / "S01_Story_Drifts.csv"
    df = pd.read_csv(f)
    df["Drift"] = df["Drift"] * 3
    df.to_csv(f, index=False)
    res = _engineering(ctx, copy_paths)
    assert _by(res, "SLS drift X")[0].status == "red"
    # the context still holds the old value: the consistency line catches the disagreement
    assert _by(res, "Consistency: SLS drift X")[0].status == "red"


def test_mutation_uls_drift_over_limit(sample_run, copy_paths):
    _, ctx, _ = sample_run
    f = copy_paths.tables / "04_Story_Drifts.csv"
    df = pd.read_csv(f)
    df.loc[df.Direction == "Y", "Drift"] = 0.0070  # x Rmu 4 = 0.028 > 0.025
    df.to_csv(f, index=False)
    assert _by(_engineering(ctx, copy_paths), "ULS drift Y")[0].status == "red"


def test_mutation_storey_height(sample_run, copy_paths):
    _, ctx, _ = sample_run
    f = copy_paths.tables / "12_Story_Definitions.csv"
    df = pd.read_csv(f)
    df.loc[df.Story == "Story2", "Height"] = 3.2
    df.to_csv(f, index=False)
    assert _by(_engineering(ctx, copy_paths), "Storey heights")[0].status == "red"


def test_mutation_base_shear(sample_run, copy_paths):
    _, ctx, _ = sample_run
    f = copy_paths.tables / "03_Base_Reactions.csv"
    df = pd.read_csv(f)
    df.loc[df.OutputCase == "EQX-ULS", "FX"] = -250.0
    df.to_csv(f, index=False)
    res = _engineering(ctx, copy_paths)
    assert _by(res, "Base shear X")[0].status == "red"
    assert _by(res, "Base shear Y")[0].status == "green"


def test_mutation_column_steel_required(sample_run, copy_paths):
    _, ctx, _ = sample_run
    f = copy_paths.tables / "07_Column_Design.csv"
    df = pd.read_csv(f)
    df.loc[0, "RatioRebar"] = "4.5 %"
    df.to_csv(f, index=False)
    assert _by(_engineering(ctx, copy_paths), "Column steel required")[0].status == "red"


def test_mutation_modal_mass_never_reaches_90(sample_run, copy_paths):
    _, ctx, _ = sample_run
    f = copy_paths.tables / "02_Modal_Mass_Ratios.csv"
    df = pd.read_csv(f)
    df["SumUY"] = df["SumUY"].clip(upper=0.85)
    df.to_csv(f, index=False)
    res = _engineering(ctx, copy_paths)
    assert _by(res, "Modal mass participation Y")[0].status == "red"
    assert _by(res, "Modal mass participation X")[0].status == "green"


def test_mutation_torsion_below_limits(sample_run, copy_paths):
    _, ctx, _ = sample_run
    f = copy_paths.tables / "32_Joint_Displacements.csv"
    df = pd.read_csv(f)
    sel = (df.OutputCase == "EQX-ULS") & (df.StepNumber == 1)
    df.loc[sel, "Ux"] = df.loc[sel].groupby("Story")["Ux"].transform(lambda s: s.abs().max())
    df.to_csv(f, index=False)
    ctx = copy.deepcopy(ctx)
    ctx["qa"]["blocking_issues"] = []
    res = _engineering(ctx, copy_paths)
    line = _by(res, "Torsion delta_max")[0]
    assert line.status == "green" and line.value.startswith("1.0")


def test_mutation_period_out_of_scope(sample_run, copy_paths):
    _, ctx, _ = sample_run
    ctx = copy.deepcopy(ctx)
    ctx["seismic"]["design_period_used_s"] = "1.05"
    line = _by(_engineering(ctx, copy_paths), "Scope: design period")[0]
    assert line.status == "red" and "OUT OF SCOPE" in line.note


def test_mutation_context_disagrees_with_source(sample_run, copy_paths):
    _, ctx, _ = sample_run
    ctx = copy.deepcopy(ctx)
    ctx["drift"]["uls_drift_x"] = 0.0172
    ctx["irregularity"]["torsion_details"]["X"]["stories"][1]["ratio"] = 2.4
    res = _engineering(ctx, copy_paths)
    assert _by(res, "Consistency: ULS drift X")[0].status == "red"
    assert [c.name for c in res.checks if c.name.startswith("Consistency: torsion") and c.status == "red"] == [
        "Consistency: torsion ratio X Story2"]


# ----------------------------------------------------------------------------------------- version, review
def test_etabs_version_lines(copy_paths):
    res = qa.QAResult("t")
    qa.etabs_version(res, copy_paths)
    uls, sls = _by(res, "ULS data")[0], _by(res, "SLS data")[0]
    assert uls.status == "amber" and uls.value == "19.0.0" and "not recorded" in uls.note
    assert sls.status == "green" and sls.value == "19.0.0"
    m = copy_paths.sls_tables / "sls_extraction_manifest.json"
    data = json.loads(m.read_text(encoding="utf-8"))
    data["etabs_version"] = "20.1.0"
    m.write_text(json.dumps(data), encoding="utf-8")
    res = qa.QAResult("t")
    qa.etabs_version(res, copy_paths)
    assert _by(res, "SLS data")[0].status == "red"
    assert _by(res, "ULS and SLS data from the same")[0].status == "amber"


def test_review_items_come_from_the_decision_log(tmp_path, monkeypatch):
    log = tmp_path / "decisions.md"
    log.write_text("- 2026-12-16 | T99 | A decision to review | other | yes\n"
                   "- 2026-12-16 | T99 | A settled decision | other | no\n"
                   "- 2026-12-16 | T99 | A bold-flagged decision | other | **yes** (basis)\n", encoding="utf-8")
    monkeypatch.setattr(qa, "DECISIONS", log)
    res = qa.QAResult("t")
    qa.review_items(res)
    decisions = [c for c in res.checks if c.name.startswith("Decision")]
    assert [c.value for c in decisions] == ["A decision to review", "A bold-flagged decision"]
    assert any("building_separation" in c.name for c in res.checks)  # config flags carry through (D16)


def test_deferred_items_listed(sample_run):
    res, _, _ = sample_run
    keys = [c.name for c in res.checks if c.section == "g"]
    assert "foundation.support_condition" in keys and "foundation.type" not in keys and all(c.status == "amber" for c in res.checks if c.section == "g")


# ------------------------------------------------------------------------------------------------- with Word
def test_qa_with_word_checks_toc_and_pdf(tmp_path):
    res = qa.run("sample", use_word=True, out_root=tmp_path)
    a = {c.name: c.status for c in res.checks if c.section == "a"}
    assert a["Table of contents lists every heading"] == "green"
    assert a["PDF: headings in order, no leftover tags"] == "green"
    assert a["Word processes started by the build are closed"] == "green"


# ------------------------------------------------------------------------------------ beam deflection (TASKS T5)
def _beam_line(ctx):
    res = qa.QAResult("t")
    qa.beam_deflection(res, ctx)
    return res.checks[0]


def test_beam_deflection_line_green_on_sample(sample_run):
    res, ctx, _ = sample_run
    line = _by(res, "Beam deflection")[0]
    assert line.status == "green"
    assert line.value.startswith(f"{len(ctx['design']['beam_deflection']['rows'])} of ")


def test_mutation_beam_not_ok_is_red(sample_run):
    _, ctx, _ = sample_run
    bad = copy.deepcopy(ctx)
    bad["design"]["beam_deflection"]["not_ok"] = ["Story1 B17"]
    assert _beam_line(bad).status == "red"


def test_mutation_printed_table_not_governing_is_red(sample_run):
    _, ctx, _ = sample_run
    bad = copy.deepcopy(ctx)
    bad["table"]["design"]["beam_provided_ld"] = "1.00"
    line = _beam_line(bad)
    assert line.status == "red" and "not the governing beam" in line.note


# ------------------------------------------------------------------------------------ slab design (TASKS T6)
def _slab_line(ctx):
    res = qa.QAResult("t")
    qa.slab_design(res, ctx)
    return res.checks[0]


def test_slab_line_amber_on_sample_with_unresolved_panels(sample_run):
    res, ctx, _ = sample_run
    line = _by(res, "Slab design")[0]
    # two sample panels are not rectangles (UNRESOLVED): amber, not green
    assert ctx["design"]["slab_design"]["unresolved"] and line.status == "amber"


def test_mutation_slab_not_ok_is_red(sample_run):
    _, ctx, _ = sample_run
    bad = copy.deepcopy(ctx)
    bad["design"]["slab_design"]["not_ok"] = ["Story1 F15"]
    assert _slab_line(bad).status == "red"


def test_mutation_printed_slab_sheet_not_governing_is_red(sample_run):
    _, ctx, _ = sample_run
    bad = copy.deepcopy(ctx)
    bad["table"]["design"]["slab_design_output"]["kind"] = "Two Way Slab (panel F15, Story1)"
    line = _slab_line(bad)
    assert line.status == "red" and "not the governing panel" in line.note
