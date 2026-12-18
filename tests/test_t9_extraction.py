"""TASKS T9: ETABS extraction integration (project config, ETABS 19 table contract, hard-code audit, re-extraction).

ETABS is needed only by the `etabs`-marked test; everything else runs on the committed fixtures and temp copies.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from src import build_report as br  # noqa: E402
from src import etabs_common as ec  # noqa: E402
from src import project_config as pc  # noqa: E402

PY = sys.executable


def run(*args: str, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([PY, *args], cwd=ROOT, capture_output=True, text=True, **kw)


@pytest.fixture
def temp_project():
    """A throw-away projects/<name>/config.yaml copied from the sample; removed afterwards."""
    name = f"_t9_{uuid.uuid4().hex[:8]}"
    folder = ROOT / "projects" / name
    folder.mkdir(parents=True)
    data = yaml.safe_load((ROOT / "projects" / "sample" / "config.yaml").read_text(encoding="utf-8"))
    data["project"] = name

    def write(mutate=None):
        d = json.loads(json.dumps(data))
        if mutate:
            mutate(d)
        (folder / "config.yaml").write_text(yaml.safe_dump(d), encoding="utf-8")
        return name
    yield write
    shutil.rmtree(folder, ignore_errors=True)


# ------------------------------------------------------------------------------------- ETABS 19 table contract
def test_contract_is_generated_and_up_to_date():
    assert run("tools/generate_etabs_contract.py", "--check").returncode == 0
    c = ec.contract()
    assert c["etabs_version"] == "19.0.0"
    assert set(c["packages"]) == {"uls", "sls"}


def test_fixture_csv_headers_equal_the_contract():
    """Header compatibility on the committed ETABS 19 fixtures (the re-extracted ones: etabs-marked test)."""
    for pkg, folder in (("uls", "tables"), ("sls", "sls_tables")):
        for name, spec in ec.contract()["packages"][pkg]["files"].items():
            if spec.get("csv_header") is None or spec.get("added_after_fixtures"):
                continue  # added tables are not in the fixtures; the re-extraction test checks them
            header = list(pd.read_csv(ROOT / folder / f"{name}.csv", nrows=0).columns)
            ec.check_csv_header(pkg, name, header)


def test_contract_names_are_exact_etabs19_names():
    """Each pinned name is spelled exactly as ETABS 19 listed it (no case-insensitive or starts-with matching)."""
    uls = [l.split("\t")[0] for l in (ROOT / "tables" / "available_tables.txt").read_text(encoding="utf-8").splitlines()]
    sls = list(pd.read_csv(ROOT / "sls_tables" / "available_tables.csv")["table_name"])
    for pkg, names in (("uls", uls), ("sls", sls)):
        for spec in ec.contract()["packages"][pkg]["files"].values():
            if spec.get("etabs_table"):
                assert spec["etabs_table"] in names, spec["etabs_table"]


def test_require_table_fails_with_the_list_of_similar_tables():
    available = {"Story Drifts": "k1", "Joint Drifts": "k2"}
    assert ec.require_table(available, "uls", "04_Story_Drifts") == ("k1", "Story Drifts")
    with pytest.raises(ec.EtabsContractError) as e:
        ec.require_table({"story drifts": "k1", "Joint Drifts": "k2"}, "uls", "04_Story_Drifts")
    assert "story drifts" in str(e.value)   # case differs: not accepted, listed as similar


def test_check_fields_rejects_missing_renamed_or_reordered_fields():
    fields = ec.table_spec("uls", "04_Story_Drifts")["etabs_fields"]
    ec.check_fields("uls", "04_Story_Drifts", fields)
    for bad in (fields[:-1], fields[:-1] + ["Renamed"], fields[1:2] + fields[:1] + fields[2:]):
        with pytest.raises(ec.EtabsContractError):
            ec.check_fields("uls", "04_Story_Drifts", bad)


def test_unexpected_table_without_contract_name_stops():
    assert ec.unexpected_tables({"Story Drifts": "k"}, "uls") == []
    found = ec.unexpected_tables({"Brace Object Connectivity": "k"}, "uls")
    assert len(found) == 1 and "15c_Brace_Connectivity" in found[0]


def test_version_check():
    seen = []
    assert ec.check_version("19.0.0", warn=seen.append) and seen == []
    assert not ec.check_version("20.1.0", warn=seen.append)
    assert "only ETABS 19.x is supported" in seen[0]


# ------------------------------------------------------------------------------------- project config
def test_sample_project_config():
    cfg = pc.load("sample")
    assert cfg.uls_cases == {"X": "EQX-ULS", "Y": "EQY-ULS"} and cfg.sls_cases == {"X": "EQX-SLS", "Y": "EQY-SLS"}
    assert (cfg.rmu, cfg.omega_u, cfg.omega_s) == (4.0, 1.5, 1.25)
    assert cfg.tables_dir == ROOT / "projects" / "sample" / "tables"


def test_project_config_errors(temp_project):
    def drop_rmu(d):
        del d["factors"]["rmu"]
    with pytest.raises(pc.ProjectConfigError, match="factors.rmu"):
        pc.load(temp_project(drop_rmu))
    with pytest.raises(pc.ProjectConfigError, match="positive"):
        pc.load(temp_project(lambda d: d["factors"].update(omega_s=0)))
    with pytest.raises(pc.ProjectConfigError, match="not found"):
        pc.load("no_such_project_t9")
    with pytest.raises(pc.ProjectConfigError, match="invalid"):
        pc.load("../tables")


def test_fixture_folders_are_never_an_output():
    for target in (ROOT / "tables", ROOT / "sls_tables", ROOT / "tables" / "sub"):
        with pytest.raises(pc.ProjectConfigError, match="fixtures"):
            pc.guard_output(target)
    assert pc.guard_output(ROOT / "projects" / "x" / "tables")


def test_cli_override_must_agree_with_config():
    cfg = pc.load("sample")
    assert pc.check_cli_override(cfg, "--rmu", None, 4.0) == 4.0
    assert pc.check_cli_override(cfg, "--rmu", "4", 4.0) == 4.0
    with pytest.raises(pc.ProjectConfigError, match="disagrees"):
        pc.check_cli_override(cfg, "--rmu", 5.0, 4.0)
    with pytest.raises(pc.ProjectConfigError, match="required"):
        pc.check_cli_override(None, "--uls-x", None, None)


def test_scripts_require_a_project():
    for script in ("etabs_extract_tables.py", "etabs_extract_sls_drifts.py", "etabs_open_sls_model.py", "make_sls_e2k.py"):
        r = run(script)
        assert r.returncode == 2 and "--project" in r.stderr, script
    r = run("generate_sls_drift_report.py", "--tables", "sls_tables", "--uls-tables", "tables")
    assert r.returncode != 0 and "required when --project is not given" in (r.stderr + r.stdout)


# ------------------------------------------------------------------------------------- SLS model from the config
def test_make_sls_e2k_from_project_config_reproduces_the_fixture(tmp_path):
    r = run("make_sls_e2k.py", "--project", "sample", "--out", str(tmp_path / "s.e2k"),
            "--compare", "sls_tables/Chatra Bahadur Ramel_SLS.e2k")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "differences vs" in r.stdout and ": 0" in r.stdout


def test_make_sls_e2k_follows_the_config(tmp_path, temp_project):
    name = temp_project(lambda d: d["factors"].update(omega_s=1.0))
    r = run("make_sls_e2k.py", "--project", name, "--out", str(tmp_path / "s.e2k"),
            "--compare", "sls_tables/Chatra Bahadur Ramel_SLS.e2k")
    assert r.returncode == 3, r.stdout + r.stderr   # a different Omega_s gives a different SLS model
    r = run("make_sls_e2k.py", "--project", "sample", "--rmu", "5", "--out", str(tmp_path / "t.e2k"))
    assert r.returncode != 0 and "disagrees" in r.stderr


# ------------------------------------------------------------------------------------- builder cross-check
@pytest.fixture(scope="module")
def sample_build(tmp_path_factory):
    out = tmp_path_factory.mktemp("t9build")
    builder = br.ContextBuilder()
    paths = br.project_paths("sample")
    ctx = builder.build(paths.tables, paths.sls_tables, paths.e2k, paths.workbook, out / "context")
    return builder, ctx


def test_project_config_matches_the_builder(sample_build):
    builder, ctx = sample_build
    assert br.project_config_mismatches(pc.load("sample"), builder, ctx) == []


@pytest.mark.parametrize("path,value,needle", [
    (("factors", "rmu"), 5, "factors.rmu"),
    (("factors", "omega_u"), 1.3, "factors.omega_u"),
    (("factors", "omega_s"), 1.1, "factors.omega_s"),
    (("cases", "uls", "X"), "EQX", "cases.uls.X"),
    (("cases", "sls", "Y"), "EQY", "cases.sls.Y"),
])
def test_project_config_mismatch_is_reported(sample_build, path, value, needle):
    builder, ctx = sample_build
    cfg = pc.load("sample")
    data = json.loads(json.dumps(cfg.data))
    node = data
    for p in path[:-1]:
        node = node[p]
    node[path[-1]] = value
    found = br.project_config_mismatches(pc.ProjectConfig("sample", cfg.path, data), builder, ctx)
    assert len(found) == 1 and needle in found[0]


# ------------------------------------------------------------------------------------- hard-code audit
def test_hardcode_audit_is_clean_and_current():
    r = run("tools/hardcode_audit.py", "--check")
    assert r.returncode == 0, r.stdout
    assert "Findings: 0" in (ROOT / "docs" / "hardcode_audit.md").read_text(encoding="utf-8")


def test_hardcode_audit_finds_constants(tmp_path):
    import hardcode_audit as ha
    py = tmp_path / "x.py"
    py.write_text('"""Docstring mentions EQX-ULS."""\n'
                  'import argparse\n'
                  'p = argparse.ArgumentParser()\n'
                  'p.add_argument("--uls-x", default="EQX-ULS", help="ULS case, e.g. EQX-ULS")\n'
                  'p.add_argument("--rmu", type=float, default=4.0)\n'
                  'CASES = ["EQY-SLS"]  # comment EQX-SLS\n'
                  'n_storeys = 3\n'
                  'top = "Story3"\n', encoding="utf-8")
    found = ha.python_findings(py)
    assert sum("case name" in f for f in found) == 2       # the default and the list; not docstring/help/comment
    assert any("--rmu" in f for f in found)
    assert any("storey count" in f for f in found) and any("storey name" in f for f in found)
    bat = tmp_path / "x.bat"
    bat.write_text('REM EQX-ULS in a remark\nset "RMU=4"\necho EQY-ULS\npython a.py --uls-x EQX-ULS\n', encoding="utf-8")
    found = ha.bat_findings(bat)
    assert len(found) == 2 and any("RMU" in f for f in found)


# ------------------------------------------------------------------------------------- validator
def test_validator_checks_contract_headers_and_version():
    import validate_extraction as ve
    frames = {"04_Story_Drifts": pd.read_csv(ROOT / "tables" / "04_Story_Drifts.csv")}
    ok = ve.contract_checks(frames, {"etabs_version": "19.0.0"})
    assert [c["severity"] for c in ok] == ["PASS"]
    bad = ve.contract_checks({"04_Story_Drifts": frames["04_Story_Drifts"].rename(columns={"Drift": "DriftRatio"})},
                             {"etabs_version": "20.0.0"})
    assert [c["severity"] for c in bad] == ["FAIL", "FAIL"]


# ------------------------------------------------------------------------------------- re-extraction comparison
def test_compare_file_detects_differences(tmp_path):
    import reextract as rx
    ref = tmp_path / "a.csv"
    pd.DataFrame({"Story": ["S1", "S2"], "Drift": [0.001, 0.002]}).to_csv(ref, index=False)
    same = tmp_path / "b.csv"
    pd.DataFrame({"Story": ["S1", "S2"], "Drift": [0.001 + 5e-7, 0.002]}).to_csv(same, index=False)
    assert rx.compare_file(ref, same)["columns"] == []
    off = tmp_path / "c.csv"
    pd.DataFrame({"Story": ["S1", "S9"], "Drift": [0.001 + 2e-6, 0.002]}).to_csv(off, index=False)
    cols = {c["column"]: c for c in rx.compare_file(ref, off)["columns"]}
    assert cols["Drift"]["rows_differing"] == 1 and cols["Story"]["kind"] == "text"
    short = tmp_path / "d.csv"
    pd.DataFrame({"Story": ["S1"], "Drift2": [0.001]}).to_csv(short, index=False)
    issues = rx.compare_file(ref, short)["issues"]
    assert any("header" in i for i in issues) and any("row count" in i for i in issues)
    assert rx.compare_file(ref, tmp_path / "missing.csv")["issues"] == ["not produced by the re-extraction"]


@pytest.mark.etabs
def test_reextraction_matches_contract_and_report():
    """Re-extract the sample with ETABS 19 (unless already done), then: every re-extracted CSV header equals the
    contract, and docs/reextraction_check.md is the current comparison."""
    import reextract as rx
    cfg = pc.load("sample_reextract")
    if not (cfg.project_dir / "tables" / "extraction_manifest.json").exists():
        try:
            import comtypes.client
            comtypes.client.CreateObject("ETABSv1.Helper")
        except (ImportError, OSError) as exc:
            pytest.skip(f"ETABS 19 COM unavailable: {exc}")
        r = run("tools/reextract.py", "--project", "sample_reextract", "--extract", timeout=1800)
        assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    for pkg, sub in (("uls", "tables"), ("sls", "sls_tables")):
        for name, spec in ec.contract()["packages"][pkg]["files"].items():
            if spec.get("csv_header") is not None:
                header = list(pd.read_csv(cfg.project_dir / sub / f"{name}.csv", nrows=0).columns)
                ec.check_csv_header(pkg, name, header)
    manifest = json.loads((cfg.project_dir / "tables" / "extraction_manifest.json").read_text(encoding="utf-8"))
    assert manifest["etabs_version"].startswith("19.")
    expected = rx.render("sample_reextract", rx.compare("sample_reextract"))
    doc = (ROOT / "docs" / "reextraction_check.md").read_text(encoding="utf-8")
    # the run-dependent lines (timestamps) come from the same run file, so the whole document must match
    assert doc == expected
