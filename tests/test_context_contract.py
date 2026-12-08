from __future__ import annotations

from pathlib import Path

from tools.check_contract import extract_contract, validate_context

ROOT = Path(__file__).resolve().parents[1]


def test_template_contract_finds_all_required_loop_paths() -> None:
    contract = extract_contract(ROOT / "templates" / "master_template.docx")
    assert {loop["path"] for loop in contract["loops"]} == {
        "table.seismic.vertical_force_dist.rows",
        "table.modal.rayleigh_x.rows",
        "table.modal.rayleigh_y.rows",
        "table.modal.periods_mass_part.rows",
    }
    assert "codes.clauses.material_properties" in contract["references"]
    assert "codes.limits.sls_drift_ratio" in contract["references"]


def test_contract_rejects_missing_empty_and_empty_loop_values() -> None:
    contract = {
        "references": ["codes.clauses.example", "building.story_height_m"],
        "loops": [{"variable": "r", "path": "table.modal.rows"}],
    }
    issues = validate_context(
        contract,
        {"codes": {"clauses": {"example": ""}}, "table": {"modal": {"rows": []}}},
    )
    assert {issue["reference"] for issue in issues} == {
        "codes.clauses.example", "building.story_height_m", "table.modal.rows",
    }
    assert any(issue["kind"] == "empty-loop" for issue in issues)


def test_contract_can_accept_real_values_and_loop_rows() -> None:
    contract = {
        "references": ["codes.clauses.example", "building.story_height_m"],
        "loops": [{"variable": "r", "path": "table.modal.rows"}],
    }
    assert validate_context(
        contract,
        {"codes": {"clauses": {"example": "5.4"}}, "building": {"story_height_m": 3.175}, "table": {"modal": {"rows": [{"mode": 1}]}}},
    ) == []
