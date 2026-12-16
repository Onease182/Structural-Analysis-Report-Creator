"""NBC 105:2025 cl. 5.5 / 5.4.2 drift, torsion and separation logic (nbc105_drift.py)."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import nbc105_drift as nd  # noqa: E402

CFG = nd.load_config()
E2K = """
  SEISMIC "EQX-ULS"  "User Coefficient"    DIR "X X+ECC X-ECC"  ECC 0.05  TOPSTORY "S2"  SHEARCOEFF 0.166
  SEISMIC "EQY-ULS"  "User Coefficient"    DIR "Y+ECC Y Y-ECC"  ECC 0.05  TOPSTORY "S2"  SHEARCOEFF 0.166
  LOADCASE "EQX-ULS"  LOADPAT  "EQX-ULS"  SF  1
  LOADCASE "EQY - ULS"  LOADPAT  "EQY-ULS"  SF  1
"""


def jd(rows):
    return pd.DataFrame(rows, columns=["Story", "UniqueName", "OutputCase", "StepNumber", "Ux", "Uy"])


def test_kd_table_by_number_of_storeys():
    assert [nd.kd_for_stories(CFG, n) for n in (1, 2, 3, 4, 5, 6, 9)] == [1.0, 0.97, 0.94, 0.91, 0.88, 0.85, 0.85]
    with pytest.raises(ValueError):
        nd.kd_for_stories(CFG, 0)


def test_limits_come_from_config_with_clauses():
    assert CFG["drift"]["uls_limit"] == 0.025 and CFG["drift"]["sls_limit"] == 0.006
    assert CFG["torsion"]["irregular_ratio"] == 1.5 and CFG["torsion"]["extreme_ratio"] == 2.5
    assert CFG["total_displacement_reference"]["mandatory"] is False


def test_eccentricity_step_order_is_read_from_e2k():
    m = nd.parse_eccentricity_steps(E2K)
    assert m[nd.nk("EQX-ULS")]["cm_step"] == 1
    assert m[nd.nk("EQY - ULS")]["cm_step"] == 2          # DIR "Y+ECC Y Y-ECC": the plain token is the 2nd step
    assert m[nd.nk("EQX-ULS")]["ecc"] == 0.05


def _three_steps(base, twist):
    """u(step1) = base, u(step2) = base + twist, u(step3) = base - twist for two joints at opposite ends."""
    rows = []
    for j, (b, t) in enumerate(zip(base, twist)):
        for step, v in ((1, b), (2, b + t), (3, b - t)):
            rows.append(["S1", str(j + 1), "EQX-ULS", step, v / 1000, 0.0])
    return jd(rows)


def test_cm_step_is_identified_from_results():
    df = _three_steps([10.0, 12.0], [1.0, -1.0])
    r = nd.cm_step_from_data(df, "EQX-ULS", "Ux")
    assert r["step"] == 1 and r["err_mm"] < 1e-9


def test_minimum_is_the_measured_joint_minimum_not_2avg_minus_max():
    # three joints: the interior one is the smallest, so 2*mean(extremes)-max would be wrong
    rows = [["S1", "1", "EQX-ULS", 1, 0.020, 0], ["S1", "2", "EQX-ULS", 1, 0.016, 0], ["S1", "3", "EQX-ULS", 1, 0.012, 0]]
    e = nd.end_displacements(jd(rows), "EQX-ULS", "Ux")
    assert e.loc[0, "Max"] == pytest.approx(20.0) and e.loc[0, "Min"] == pytest.approx(12.0)
    assert e.loc[0, "MinJoint"] == "3" and e.loc[0, "Ratio"] == pytest.approx(20 / 12)


@pytest.mark.parametrize("hi, lo, cat", [(15.0, 10.1, "none"), (16.0, 10.0, "irregular"), (26.0, 10.0, "extreme")])
def test_torsion_categories_use_1_5_and_2_5(hi, lo, cat):
    df = _three_steps([(hi + lo) / 2 * 0 + hi, lo], [0.0, 0.0])
    t = nd.torsion_check(df, None, {"X": "EQX-ULS"}, CFG, nd.parse_eccentricity_steps(E2K))["X"]
    assert t["cm_step"] == 1 and t["category"] == cat and t["ratio"] == pytest.approx(hi / lo)


def test_torsion_uses_centre_of_mass_step_not_the_accidental_eccentricity_envelope():
    df = _three_steps([10.0, 9.0], [2.0, -2.0])           # step 2 spreads the ends (12 / 7), step 1 is 10 / 9
    t = nd.torsion_check(df, None, {"X": "EQX-ULS"}, CFG, nd.parse_eccentricity_steps(E2K))["X"]
    assert t["ratio"] == pytest.approx(10 / 9)
    assert t["stories"][0]["env_ratio"] > t["ratio"]


def test_torsion_is_unresolved_when_the_cm_step_cannot_be_identified():
    rows = [["S1", "1", "EQX-ULS", s, 0.010 + s * 1e-3, 0] for s in (1, 2)] + [["S1", "2", "EQX-ULS", s, 0.008 + s * 2e-3, 0] for s in (1, 2)]
    t = nd.torsion_check(jd(rows), None, {"X": "EQX-ULS"}, CFG, None)["X"]
    assert t["status"] == "UNRESOLVED" and not t["resolved"]


def test_separation_is_srss_of_the_two_design_deflections():
    assert nd.separation_required(30, 40) == pytest.approx(50)
    a = {0.0: 0.0, 3000.0: 20.0, 6000.0: 60.0}
    b = {0.0: 0.0, 3000.0: 30.0}                          # lower building: only levels up to 3000 are checked
    r = nd.separation_check(a, b, 40.0)
    assert [q["elevation_mm"] for q in r["rows"]] == [3000.0]
    assert r["governing"]["required"] == pytest.approx(math.hypot(20, 30)) and r["status"] == "OK"     # 40 >= 36.06
    assert nd.separation_check(a, b, 36.0)["status"] == "NOT OK" and nd.separation_check(a, b, 37.0)["status"] == "OK"
    assert nd.separation_check(a, b, None)["status"] == "UNRESOLVED"


def test_separation_interpolates_between_floor_levels():
    a = {0.0: 0.0, 4000.0: 40.0}
    b = {0.0: 0.0, 2000.0: 10.0, 4000.0: 20.0}
    r = nd.separation_check(a, b, None)
    assert {q["elevation_mm"]: q["D1"] for q in r["rows"]}[2000.0] == pytest.approx(20.0)


def test_adjacent_block_needs_rmu_and_data(tmp_path):
    y = tmp_path / "b.yaml"
    y.write_text("adjacent_blocks:\n  - name: B\n    uls_tables: x\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        nd.load_adjacent_blocks(y, tmp_path)
    y.write_text("adjacent_blocks:\n  - name: B\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        nd.load_adjacent_blocks(y, tmp_path)
    assert nd.load_adjacent_blocks(tmp_path / "missing.yaml", tmp_path) == []


def test_adjacent_block_case_names_are_never_assumed(tmp_path):
    """T14: the block's case names are required with uls_tables (they were defaulted to the sample's names)."""
    import shutil
    shutil.copytree(ROOT / "tables", tmp_path / "blk")
    y = tmp_path / "b.yaml"
    y.write_text("adjacent_blocks:\n  - name: B\n    uls_tables: blk\n    rmu: 4\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="case_x, case_y"):
        nd.load_adjacent_blocks(y, tmp_path)
    y.write_text("adjacent_blocks:\n  - name: B\n    uls_tables: blk\n    rmu: 4\n    case_x: EQX-ULS\n"
                 "    case_y: EQY-ULS\n", encoding="utf-8")
    block = nd.load_adjacent_blocks(y, tmp_path)[0]
    assert max(block["profiles"]["X"].values()) > 0 and max(block["profiles"]["Y"].values()) > 0


def test_rmu_is_not_hard_coded_in_the_script(monkeypatch, tmp_path):
    """Rmu comes from projects/<NAME>/config.yaml (TASKS T9; owner approved the changed assertion 2026-12-16)."""
    import shutil
    import uuid
    import yaml
    import generate_sls_drift_report as g
    out = str(tmp_path / "x.jpg")
    monkeypatch.setattr(sys, "argv", ["x", "--project", "sample", "--output", out])
    cfg = g.parse_args()
    assert cfg.uls_scale == 4.0 and "factors.rmu" in cfg.uls_scale_src
    name = f"_t9_rmu_{uuid.uuid4().hex[:8]}"
    folder = ROOT / "projects" / name
    folder.mkdir(parents=True)
    try:
        data = yaml.safe_load((ROOT / "projects/sample/config.yaml").read_text(encoding="utf-8"))
        data["factors"]["rmu"] = 3
        (folder / "config.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["x", "--project", name, "--output", out])
        assert g.parse_args().uls_scale == 3.0                      # follows the project config
    finally:
        shutil.rmtree(folder)
    monkeypatch.setattr(sys, "argv", ["x", "--project", "sample", "--output", out, "--uls-scale", "3.5"])
    with pytest.raises(SystemExit, match="disagrees"):
        g.parse_args()
    explicit = ["x", "--tables", "sls_tables", "--uls-tables", "tables", "--output", out, "--case-x", "EQX-SLS",
                "--case-y", "EQY-SLS", "--uls-x", "EQX-ULS", "--uls-y", "EQY-ULS"]
    monkeypatch.setattr(sys, "argv", explicit)
    with pytest.raises(SystemExit, match="--uls-scale is required"):
        g.parse_args()
    monkeypatch.setattr(sys, "argv", explicit + ["--uls-scale", "3.5"])
    assert g.parse_args().uls_scale == 3.5


@pytest.mark.skipif(not (ROOT / "tables/32_Joint_Displacements.csv").exists(), reason="needs the committed ETABS tables")
def test_real_etabs_tables_centre_of_mass_ratio_matches_raw_joint_values():
    j = pd.read_csv(ROOT / "tables/32_Joint_Displacements.csv")
    t = nd.torsion_check(j, pd.read_csv(ROOT / "tables/33_Story_Max_Avg_Displacements.csv"),
                         {"X": "EQX-ULS", "Y": "EQY-ULS"}, CFG, None)
    raw = j[(j.OutputCase == "EQX-ULS") & (j.Story == "Story2") & (j.StepNumber == 1)].Ux
    assert t["X"]["cm_step"] == 1                          # found from the results alone
    s2 = next(s for s in t["X"]["stories"] if s["story"] == "Story2")
    assert s2["dmax"] == pytest.approx(raw.max() * 1000) and s2["dmin"] == pytest.approx(raw.min() * 1000)
    assert s2["ratio"] == pytest.approx(raw.max() / raw.min())
