"""TASKS T4: engineering rules in the builder (scope guard, ESM only, irregularity, clause wording, drift/torsion
single source, kd, building separation). Every test runs the real builder on the committed fixtures or a temp copy;
limits are read from config, never written here as expected values.
"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import nbc105_drift  # noqa: E402
import src.context_builder as cb  # noqa: E402
from src.engineering_checks import (OUT_OF_SCOPE_MESSAGE, OutOfScopeError, mass_irregularity,  # noqa: E402
                                    scope_guard, soft_storey)

TABLES = ROOT / "tables"
E2K = TABLES / "Chatra Bahadur Ramel_ULS.e2k"
WORKBOOK = ROOT / "inputs" / "Project_Input.xlsx"
TEMPLATE = ROOT / "templates" / "master_template.docx"
DRIFT_CFG = yaml.safe_load((ROOT / "config/nbc105_drift.yaml").read_text(encoding="utf-8"))


def build(builder: cb.ContextBuilder | None = None, tables: Path = TABLES, out: Path | None = None) -> cb.ContextBuilder:
    builder = builder or cb.ContextBuilder()
    with tempfile.TemporaryDirectory() as td:
        builder.build(tables, ROOT / "sls_tables", tables / E2K.name, WORKBOOK, out or Path(td))
    return builder


def get(ctx: dict, key: str):
    value = ctx
    for part in key.split("."):
        value = value[part]
    return value


@pytest.fixture(scope="module")
def sample() -> cb.ContextBuilder:
    return build()


def _drift_yaml_copy(tmp: Path, **changes) -> Path:
    cfg = yaml.safe_load((ROOT / "config/nbc105_drift.yaml").read_text(encoding="utf-8"))
    for dotted, value in changes.items():
        node = cfg
        *parents, leaf = dotted.split("__")
        for part in parents:
            node = node[part]
        node[leaf] = value
    path = tmp / "nbc105_drift.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path


# ------------------------------------------------------------------------------------------------ 4a scope guard
def test_scope_guard_both_sides():
    scope_guard(0.999, 1.0)  # below Tc: no error
    with pytest.raises(OutOfScopeError, match=re.escape(OUT_OF_SCOPE_MESSAGE)):
        scope_guard(1.0, 1.0)
    with pytest.raises(OutOfScopeError):
        scope_guard(1.2, 1.0)


def test_sample_is_in_scope(sample):
    t, tc = float(get(sample.ctx, "seismic.design_period_used_s")), float(get(sample.ctx, "seismic.tc"))
    assert t < tc
    assert get(sample.ctx, "analysis.scope_check").startswith(f"T = {t:.3f} s < Tc")


def test_out_of_scope_stops_the_cli_without_a_report(tmp_path, monkeypatch, capsys):
    spectrum = yaml.safe_load((ROOT / "config/nbc105_spectrum.yaml").read_text(encoding="utf-8"))
    sample_t = float(get(build().ctx, "seismic.design_period_used_s"))
    spectrum["soil_classes"]["C"]["Tc"] = sample_t  # T == Tc is outside the scope
    path = tmp_path / "spectrum.yaml"
    path.write_text(yaml.safe_dump(spectrum), encoding="utf-8")
    monkeypatch.setattr(cb, "SPECTRUM", path)
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["context_builder", "--tables", str(TABLES), "--sls-tables", str(ROOT / "sls_tables"),
                                      "--e2k", str(E2K), "--input", str(WORKBOOK), "--output", str(out)])
    assert cb.main() != 0
    assert OUT_OF_SCOPE_MESSAGE in capsys.readouterr().err
    assert not (out / "context.json").exists()


# ------------------------------------------------------------------------------------------------ 4b ESM only
def _template_text() -> str:
    with zipfile.ZipFile(TEMPLATE) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    return re.sub(r"<[^>]+>", "", xml)


def test_scale_factor_not_applicable_and_never_printed(sample):
    assert get(sample.ctx, "analysis.scale_factor_applicable") is False
    assert "esm_modal_scale_factor" not in str(sample.ctx)
    assert "scale factor" not in _template_text().lower()


def test_esm_height_sentence_only_when_true(sample):
    limit = float(get(sample.ctx, "codes.limits.esm_max_height_m"))
    assert float(get(sample.ctx, "building.total_height_m")) <= limit
    assert f"less than {limit:g} m" in get(sample.ctx, "analysis.esm_applicability_statement")
    assert "{{ analysis.esm_applicability_statement }}" in _template_text()
    tall = cb.ContextBuilder()
    tall._put("building.total_height_m", f"{limit + 0.5:.3f}")
    tall._compute_esm_statements()
    assert get(tall.ctx, "analysis.esm_applicability_statement") == "UNRESOLVED"
    assert "cl. 3.2.1" in tall.key_reasons["analysis.esm_applicability_statement"]


# ------------------------------------------------------------------------------------------------ 4c irregularity
def test_soft_storey_compares_with_the_storey_above_only():
    order = ["S4", "S3", "S2", "S1"]
    # a stiff lower storey next to a flexible upper one is not soft (the 2020 'above or below' reading flagged it)
    assert not soft_storey({"X": {"S4": 10.0, "S3": 30.0, "S2": 30.0, "S1": 30.0}}, order, 70, 80)["present"]
    adjacent = soft_storey({"X": {"S4": 10.0, "S3": 10.0, "S2": 10.0, "S1": 6.9}}, order, 70, 80)
    assert adjacent["present"] and adjacent["soft"][0]["story"] == "S1"
    # S1 = 75: 88 % of the storey above (passes 70 %), 79 % of the average of the three above (fails 80 %)
    average = soft_storey({"X": {"S4": 100.0, "S3": 100.0, "S2": 85.0, "S1": 75.0}}, order, 70, 80)
    row = next(r for r in average["rows"] if r["story"] == "S1")
    assert row["pct_of_above"] > 70 and row["pct_of_avg_three_above"] < 80 and average["present"]


def test_mass_irregularity_basis_and_exclusion():
    order = ["S3", "S2", "S1"]
    masses = {"S3": 20.0, "S2": 60.0, "S1": 80.0}
    assert mass_irregularity(masses, order, [], 50, "smaller_mass")["present"]
    kept = mass_irregularity(masses, order, ["S3"], 50, "smaller_mass")
    assert not kept["present"] and kept["governing"]["upper"] == "S2"
    # 60 -> 100: 66.7 % of the smaller mass, 40 % of the larger
    assert mass_irregularity({"S2": 60.0, "S1": 100.0}, ["S2", "S1"], [], 50, "smaller_mass")["present"]
    assert not mass_irregularity({"S2": 60.0, "S1": 100.0}, ["S2", "S1"], [], 50, "larger_mass")["present"]
    with pytest.raises(ValueError, match="not storeys of the model"):
        mass_irregularity(masses, order, ["Roof"], 50, "smaller_mass")


def test_declarations_choose_the_variant(sample):
    statements = yaml.safe_load((ROOT / "config/irregularity_statements.yaml").read_text(encoding="utf-8"))["declarations"]
    for decl, target in (("irregularity.in_plane_discontinuity", "analysis.in_plane_discontinuity_result"),
                         ("irregularity.reentrant_corner", "analysis.reentrant_corner_result"),
                         ("irregularity.diaphragm_discontinuity", "analysis.diaphragm_discontinuity_result"),
                         ("irregularity.out_of_plane_offset", "analysis.out_of_plane_offset_result")):
        assert get(sample.ctx, target) == statements[decl][get(sample.ctx, decl)]
        flipped = cb.ContextBuilder()
        flipped._put(decl, "Yes")
        flipped._compute_declarations()
        assert get(flipped.ctx, target) == statements[decl]["Yes"]


def test_missing_declaration_is_unresolved_not_none_observed():
    empty = cb.ContextBuilder()
    empty._compute_declarations()
    assert get(empty.ctx, "analysis.in_plane_discontinuity_result") == "UNRESOLVED"


# ------------------------------------------------------------------------------------------------ 4e clause wording
def test_template_cites_2025_clauses_only():
    text = _template_text()
    assert "2020" not in text
    for clause in ("5.5.1.2", "5.5.1.4", "5.5.1.5", "5.5.2.1", "5.5.2.2", "5.5.2.3", "5.5.2.4"):
        assert f"clause {clause}" not in text and f"Clause {clause}" not in text, clause
    assert "above or below" not in text  # cl. 5.4.1.2 (2025) compares with the storey above
    assert "{{ analysis.torsional_irregularity_result }}" in text


def test_clause_values_come_from_the_registry(sample):
    registry = {e["key"]: e for e in yaml.safe_load((ROOT / "config/placeholder_registry.yaml").read_text(encoding="utf-8"))["items"]}
    for key in ("codes.clauses.soft_storey", "codes.clauses.torsional_irregularity", "codes.clauses.extreme_torsion",
                "codes.clauses.in_plane_discontinuity", "codes.clauses.out_of_plane_offset"):
        assert get(sample.ctx, key) == str(registry[key]["target_clause_2025"])


# ------------------------------------------------------------------------------------------------ 4g single source
STALE = [
    (re.compile(r"(torsion|extreme)\w*\s*[:=]\s*1\.8\b", re.I), "torsion extreme limit 1.8 (D11: 2.5)"),
    (re.compile(r"^\s*(sls|uls)_drift_ratio\s*:\s*[0-9.]+", re.M), "drift limit outside config/nbc105_drift.yaml"),
    (re.compile(r"^\s*torsional_(ratio|extreme)\s*:\s*[0-9.]+", re.M), "torsion limit outside config/nbc105_drift.yaml"),
]


def test_no_stale_or_duplicate_drift_and_torsion_limits():
    files = [p for p in list(ROOT.glob("*.py")) + list((ROOT / "src").glob("*.py")) + list((ROOT / "tools").glob("*.py"))
             + list((ROOT / "config").glob("*.yaml")) + list(ROOT.glob("*.yaml"))
             if p.name != "nbc105_drift.yaml"]
    hits = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        hits += [f"{path.relative_to(ROOT)}: {why}" for rx, why in STALE if rx.search(text)]
    assert not hits, hits
    builder_src = (ROOT / "src/context_builder.py").read_text(encoding="utf-8")
    for literal in ("0.025", "0.006"):
        assert literal not in builder_src, f"drift limit literal {literal} in src/context_builder.py"
    assert "1.8 times" not in _template_text()


def test_extreme_torsion_text_and_qa_red(sample):
    ratio, category = float(get(sample.ctx, "irregularity.torsion_ratio")), get(sample.ctx, "irregularity.torsion_category")
    lim, ext = DRIFT_CFG["torsion"]["irregular_ratio"], DRIFT_CFG["torsion"]["extreme_ratio"]
    assert category == ("none" if ratio <= lim else "irregular" if ratio <= ext else "extreme")
    text = get(sample.ctx, "analysis.torsional_irregularity_result")
    blocking = get(sample.ctx, "qa.blocking_issues")
    if category == "extreme":
        assert "shall not be permitted" in text and "configuration shall be revised" in text
        assert any("Extreme torsional irregularity" in b for b in blocking)
    else:
        assert blocking == ["none"]


def test_torsion_verdict_flips_with_the_yaml_limit(sample, tmp_path, monkeypatch):
    ratio = float(get(sample.ctx, "irregularity.torsion_ratio"))
    monkeypatch.setattr(nbc105_drift, "CONFIG_PATH", _drift_yaml_copy(tmp_path, torsion__extreme_ratio=ratio + 1.0,
                                                                     torsion__irregular_ratio=ratio + 0.5))
    relaxed = build()
    assert get(relaxed.ctx, "irregularity.torsion_category") == "none"
    assert get(relaxed.ctx, "qa.blocking_issues") == ["none"]
    assert get(relaxed.ctx, "codes.limits.torsional_disp_ratio") == f"{ratio + 0.5:.1f}"


def test_drift_verdict_flips_with_the_yaml_limit(sample, tmp_path, monkeypatch):
    sls = max(float(get(sample.ctx, "drift.sls_drift_x")), float(get(sample.ctx, "drift.sls_drift_y")))
    assert get(sample.ctx, "drift.sls_check") == ("Ok" if sls <= DRIFT_CFG["drift"]["sls_limit"] else "Not Ok")
    monkeypatch.setattr(nbc105_drift, "CONFIG_PATH", _drift_yaml_copy(tmp_path, drift__sls_limit=sls / 2))
    strict = build()
    assert get(strict.ctx, "drift.sls_check") == "Not Ok"
    rows = get(strict.ctx, "table.drift.sls_story_drift_figures_x_y")
    assert {r["limit"] for r in rows} == {sls / 2}


def test_total_displacement_over_height_never_decides_compliance(sample):
    assert DRIFT_CFG["total_displacement_reference"]["mandatory"] is False
    sources = " ".join(str(v) for v in sample.source_details.values())
    assert "total_displacement_reference" not in sources


# ------------------------------------------------------------------------------------------------ 4g kd
def test_kd_is_off_by_default_and_scales_deflections_only(sample):
    assert get(sample.ctx, "drift.kd_applied") is False
    on = build(cb.ContextBuilder(apply_kd=True))
    n = int(get(on.ctx, "building.storeys_above_grade"))
    kd = nbc105_drift.kd_for_stories(DRIFT_CFG, n)
    assert get(on.ctx, "drift.kd_value") == kd and "engineer review" in get(on.ctx, "drift.kd_note")
    assert float(get(on.ctx, "drift.uls_drift_x")) == pytest.approx(float(get(sample.ctx, "drift.uls_drift_x")) * kd)
    assert float(get(on.ctx, "drift.sls_drift_y")) == pytest.approx(float(get(sample.ctx, "drift.sls_drift_y")) * kd)
    # member and design forces are never scaled by kd
    for key in ("modal.base_shear_etabs", "totals.fi", "seismic.spectral_coefficient_cd", "design.column.max_provided_pct"):
        assert get(on.ctx, key) == get(sample.ctx, key), key


# ------------------------------------------------------------------------------------------------ 4g separation
def test_separation_unresolved_without_input(sample):
    assert get(sample.ctx, "drift.separation.status") == "UNRESOLVED"
    assert "never read as project data" in sample.key_reasons["drift.separation.status"]
    assert "needs engineer review" in get(sample.ctx, "drift.separation.review_note")


def test_separation_example_file_is_refused():
    with pytest.raises(ValueError, match="is an example, not project data"):
        build(cb.ContextBuilder(separation_input=ROOT / "inputs/building_separation.example.yaml"))


def test_separation_with_engineer_input(tmp_path):
    own = build()
    rows = get(own.ctx, "table.seismic.vertical_force_dist.rows")
    top_mm = max(float(str(r["hi"])) for r in rows) * 1000.0

    def run(provided: float) -> dict:
        path = tmp_path / f"sep_{provided:g}.yaml"
        path.write_text(yaml.safe_dump({"adjacent_blocks": [{
            "name": "Block B", "separation_mm": {"X": provided, "Y": provided},
            "design_deflection_mm": [{"elevation_mm": top_mm, "X": 30.0, "Y": 30.0}]}]}), encoding="utf-8")
        return build(cb.ContextBuilder(separation_input=path)).ctx

    big, small = run(1000.0), run(1.0)
    assert get(big, "drift.separation.status") == "OK"
    assert get(small, "drift.separation.status") == "NOT OK"
    required = float(get(big, "drift.separation.required_mm"))
    gov = max((c for c in get(big, "drift.separation.checks")), key=lambda c: c["governing"]["required"])["governing"]
    assert required == pytest.approx(nbc105_drift.separation_required(gov["D1"], gov["D2"]))


# ------------------------------------------------------------------------------------------------ 4h
def test_no_key_left_pending_t4(sample):
    pending = {k: r for k, r in sample.key_reasons.items() if "TASKS T4" in r}
    assert not pending, pending


def test_beam_status_keys_resolved(sample):
    for key in ("design.beam.max_status", "design.beam.min_status"):
        assert get(sample.ctx, key) in ("Ok", "Not Ok")


def test_every_value_names_its_file_column_and_filter(sample):
    """4h: each resolved value in context_sources.json carries file, column and filter (or e2k section)."""
    incomplete = {k: v for k, v in sample.source_details.items()
                  if v.get("source") not in ("unresolved", "deferred")
                  and (not v.get("file") or not v.get("column") or v.get("filter") in (None, "", "not specified"))}
    assert not incomplete, list(incomplete)[:10]
