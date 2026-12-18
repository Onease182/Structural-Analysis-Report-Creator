"""TASKS T12: main.py orchestration, project init, resumable steps, project config options."""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import uuid
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import main  # noqa: E402
from src import build_report as br  # noqa: E402
from src import project_config as pc  # noqa: E402


@pytest.fixture()
def project_name():
    """A throw-away project under projects/ and build/, removed afterwards."""
    name = f"t12_{uuid.uuid4().hex[:8]}"
    yield name
    shutil.rmtree(pc.PROJECTS / name, ignore_errors=True)
    shutil.rmtree(main.BUILD / name, ignore_errors=True)


def _init(name, *extra):
    return main.main(["init-project", name, *extra])


FULL = ["--uls-x", "EQX-ULS", "--uls-y", "EQY-ULS", "--sls-x", "EQX-SLS", "--sls-y", "EQY-SLS",
        "--rmu", "4", "--omega-u", "1.5", "--omega-s", "1.25"]


def _with_sample_data(name):
    """Fill a project with copies of the sample fixtures and workbook."""
    folder = pc.PROJECTS / name
    shutil.rmtree(folder / "tables")
    shutil.rmtree(folder / "sls_tables")
    shutil.copytree(ROOT / "tables", folder / "tables")
    shutil.copytree(ROOT / "sls_tables", folder / "sls_tables")
    shutil.copy2(ROOT / "inputs" / "Project_Input.xlsx", folder / "Project_Input.xlsx")


# ----------------------------------------------------------------------------------------------- init-project
def test_init_project_creates_structure_and_blank_inputs(project_name, capsys):
    assert _init(project_name) == 0
    folder = pc.PROJECTS / project_name
    for sub in ("tables", "sls_tables", "e2k"):
        assert (folder / sub).is_dir()
    assert (folder / "Project_Input.xlsx").exists() and (folder / "config.yaml").exists()
    out = capsys.readouterr().out
    assert out.index("config.yaml") < out.index("ETABS 19") < out.index("main.py extract")
    # no case names or factors were given: the config refuses to load and names the key
    with pytest.raises(pc.ProjectConfigError, match="cases.uls.X"):
        pc.load(project_name)
    # the blank workbook lists every required cell
    with pytest.raises(main.StepError, match="workbook cells need a value"):
        main.step_inputs(main.Project(project_name, None), argparse.Namespace())


def test_init_project_with_values_loads(project_name):
    assert _init(project_name, *FULL) == 0
    cfg = pc.load(project_name)
    assert cfg.uls_cases == {"X": "EQX-ULS", "Y": "EQY-ULS"} and (cfg.rmu, cfg.omega_u, cfg.omega_s) == (4, 1.5, 1.25)
    assert cfg.apply_kd is False and cfg.building_separation is None


def test_init_project_refuses_existing_and_sample(project_name):
    assert _init(project_name) == 0
    assert _init(project_name) == 2
    assert main.main(["init-project", "sample"]) == 2


def test_steps_before_extraction_say_what_to_do(project_name, capsys):
    _init(project_name, *FULL)
    assert main.main(["build", "--project", project_name]) == 2
    assert f"main.py extract --project {project_name}" in capsys.readouterr().out


# --------------------------------------------------------------------------------------------- project config
@pytest.mark.parametrize("change, message", [
    (lambda d: d.update(units="kN-mm-C"), "units"),
    (lambda d: d.update(limits={"sls_drift_ratio": 0.01}), "not a project setting"),
    (lambda d: d["options"].update(apply_kd="yes"), "apply_kd"),
    (lambda d: d["options"].update(building_separation="inputs/none.yaml"), "not found"),
])
def test_project_config_options_are_checked(project_name, change, message):
    _init(project_name, *FULL)
    path = pc.PROJECTS / project_name / "config.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(pc.ProjectConfigError, match=message):
        pc.load(project_name)


def test_apply_kd_option_reaches_the_builder(project_name):
    _init(project_name, *FULL)
    _with_sample_data(project_name)
    path = pc.PROJECTS / project_name / "config.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["options"]["apply_kd"] = True
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    p = main.open_project(project_name)
    main.step_context(p, argparse.Namespace())
    import json
    ctx = json.loads((main.BUILD / project_name / "context" / "context.json").read_text(encoding="utf-8"))
    assert ctx["drift"]["kd_applied"] is True


# ------------------------------------------------------------------------------------------ resumable steps
def test_steps_skip_until_inputs_change(project_name, monkeypatch, capsys):
    _init(project_name, *FULL)
    _with_sample_data(project_name)
    p = main.open_project(project_name)
    calls = []

    def fake(step):
        def run(proj, args):
            calls.append(step)
            for o in proj.outputs_for(step):
                o.parent.mkdir(parents=True, exist_ok=True)
                o.write_text("x", encoding="utf-8")
            return "done"
        return run
    for step in main.FINGERPRINTED:
        monkeypatch.setitem(main.RUNNERS, step, fake(step))
    args = argparse.Namespace(force=False, command="all")
    state = {}
    for step in main.FINGERPRINTED:
        main.run_step(step, p, args, state)
    assert calls == ["context", "build", "qa"]
    state = main.load_state(project_name)
    for step in main.FINGERPRINTED:
        main.run_step(step, p, args, state)
    assert calls == ["context", "build", "qa"]  # all skipped
    # an input file changes: context and everything after it run again
    csv = pc.PROJECTS / project_name / "tables" / "04_Story_Drifts.csv"
    csv.write_text(csv.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    for step in main.FINGERPRINTED:
        main.run_step(step, p, args, state)
    assert calls[3:] == ["context", "build", "qa"]
    # --force runs a step although nothing changed
    main.run_step("qa", p, argparse.Namespace(force=True, command="qa"), state)
    assert calls[-1] == "qa" and len(calls) == 7
    # a missing output also makes the step run
    (main.BUILD / project_name / "qa_report.html").unlink()
    main.run_step("qa", p, args, state)
    assert len(calls) == 8


def test_fingerprint_follows_file_content(tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("1", encoding="utf-8")
    a = main.fingerprint([tmp_path])
    assert main.fingerprint([tmp_path]) == a
    f.write_text("2", encoding="utf-8")
    assert main.fingerprint([tmp_path]) != a


def test_sample_extraction_is_refused_and_fixtures_untouched():
    p = main.open_project("sample")
    msg = main.step_extract(p, argparse.Namespace(own_etabs=False, no_prompt=True))
    assert "never writes into them" in msg and main.extract_done(p)


# ------------------------------------------------------------------------------------------ attached extract
class FakeFile:
    def __init__(self, model):
        self.model = model

    def Save(self, path):
        self.model.log.append(("save", Path(path).name))
        return 0

    def OpenFile(self, path):
        self.model.log.append(("open", Path(path).name))
        self.model.current = str(path)
        return 0


class FakeModel:
    def __init__(self, edb):
        self.current = str(edb)
        self.log = []
        self.File = FakeFile(self)

    def GetModelFilename(self):
        return self.current


def test_extract_attached_sequence(project_name, monkeypatch, tmp_path):
    _init(project_name, *FULL)
    p = main.open_project(project_name)
    edb = tmp_path / "MyModel.EDB"
    edb.write_text("edb", encoding="utf-8")
    model = FakeModel(edb)
    import etabs_extract_sls_drifts as sls_x
    import etabs_extract_tables as uls_x
    import make_sls_e2k
    from src import etabs_common as ec
    monkeypatch.setattr(ec, "connect", lambda: (None, model))
    monkeypatch.setattr(ec, "etabs_version", lambda m: "19.0.0")

    def uls(m, cfg, interactive_cr):
        (cfg.e2k_dir / "MyModel.e2k").write_text("$ uls", encoding="utf-8")
        m.log.append(("uls-extract", interactive_cr))
    monkeypatch.setattr(uls_x, "extract", uls)

    def sls_gen(argv):
        Path(argv[argv.index("--out") + 1]).write_text("$ sls", encoding="utf-8")
        return 0
    monkeypatch.setattr(make_sls_e2k, "main", sls_gen)
    monkeypatch.setattr(sls_x, "extract", lambda m, a: m.log.append(("sls-extract", a.project)) or 0)
    old = pc.PROJECTS / project_name / "tables" / "Old.e2k"
    old.write_text("old", encoding="utf-8")
    main.extract_attached(p, interactive=False)
    assert model.log == [("uls-extract", False), ("save", "MyModel.EDB"), ("open", "MyModel_SLS.e2k"),
                         ("save", "MyModel_SLS.EDB"), ("sls-extract", project_name), ("open", "MyModel.EDB")]
    assert [f.name for f in (pc.PROJECTS / project_name / "tables").glob("*.e2k")] == ["MyModel.e2k"]
    assert [f.name for f in (pc.PROJECTS / project_name / "sls_tables").glob("*.e2k")] == ["MyModel_SLS.e2k"]


def test_extract_attached_needs_a_saved_model(project_name, monkeypatch):
    _init(project_name, *FULL)
    from src import etabs_common as ec
    model = FakeModel("")
    monkeypatch.setattr(ec, "connect", lambda: (None, model))
    monkeypatch.setattr(ec, "etabs_version", lambda m: "19.0.0")
    with pytest.raises(main.StepError, match="save it in ETABS"):
        main.extract_attached(main.open_project(project_name), interactive=False)
    monkeypatch.setattr(ec, "etabs_version", lambda m: "20.1.0")
    with pytest.raises(main.StepError, match="only ETABS 19"):
        main.extract_attached(main.open_project(project_name), interactive=False)


# ------------------------------------------------------------------------------------------ build info reuse
def test_qa_reads_the_saved_build(tmp_path):
    res = br.build("sample", out_root=tmp_path, use_word=False)
    again = br.load_build("sample", tmp_path)
    assert again.docx == res.docx and again.info["markers"] == res.info["markers"] and again.pdf is None


def test_inputs_step_runs_before_the_config_is_filled(project_name, capsys):
    _init(project_name)  # config without case names
    assert main.main(["inputs", "--project", project_name]) == 2
    out = capsys.readouterr().out
    assert "workbook cells need a value" in out and "cases.uls.X" not in out
    assert main.main(["context", "--project", project_name]) == 2
    assert "cases.uls.X" in capsys.readouterr().out


# ------------------------------------------------------------------------------------- T13 version stamp, docs
def test_template_carries_the_version_stamp_into_the_report(tmp_path):
    from docx import Document
    from tools import make_template as mt
    tpl = Document(str(br.TEMPLATE)).core_properties
    assert tpl.version == mt.TEMPLATE_VERSION and mt.TEMPLATE_VERSION in tpl.comments
    res = br.build("sample", out_root=tmp_path, use_word=False)
    assert br.template_version(res.docx) == mt.TEMPLATE_VERSION
    assert f"version {mt.TEMPLATE_VERSION}" in res.log.read_text(encoding="utf-8")
    # the changelog lists the current template version
    assert f"| {mt.TEMPLATE_VERSION} |" in (ROOT / "docs" / "CHANGELOG.md").read_text(encoding="utf-8")


def test_documentation_links_and_commands_exist():
    import re
    docs = ["README.md", "docs/USER_GUIDE.md", "docs/DEVELOPER_GUIDE.md", "docs/KNOWN_LIMITATIONS.md",
            "docs/CHANGELOG.md"]
    for name in docs:
        text = (ROOT / name).read_text(encoding="utf-8")
        for link in re.findall(r"\]\(([^)#]+)\)", text):
            assert (ROOT / name).parent.joinpath(link).exists(), (name, link)
        for path in re.findall(r"`((?:tools|src|config|tests)/[\w./-]+\.(?:py|yaml))`", text):
            assert (ROOT / path).exists(), (name, path)
    # every main.py subcommand the guides use exists
    guide = (ROOT / "docs" / "USER_GUIDE.md").read_text(encoding="utf-8")
    for cmd in set(re.findall(r"python main\.py ([a-z-]+)", guide)):
        assert cmd in ("init-project",) + main.STEPS + ("all",), cmd


# ----------------------------------------------------------------------------------------- T14 acceptance scans
def test_hardcoding_scan_finds_a_planted_sample_value(tmp_path):
    from tools import record_acceptance as ra
    code = tmp_path / "x.py"
    code.write_text('"""Docstring: EQX-ULS and 240.02 are text here."""\n# comment 0.1458\n'
                    'case = "EQX-ULS"\nv = 240.02\nok = 2400.2\nalso = "355x355"\nf = f"{x} Damak"\n', encoding="utf-8")
    hits = ra.scan_file(code, "x.py")
    assert sorted((h["line"], h["literal"]) for h in hits) == [(3, "EQX-ULS"), (4, "240.02"), (6, "355"),
                                                                (6, "355"), (7, "Damak")]
    # the project code of this branch has no unexpected sample literal
    assert [h for h in ra.scan_hardcoding(ROOT) if not h["expected"]] == []


def test_tracked_file_scan_and_decision_flags(tmp_path):
    from tools import record_acceptance as ra
    assert ra.FORBIDDEN.search("tables/model.K_I") and ra.FORBIDDEN.search("~$report.docx")
    assert ra.FORBIDDEN.search("build/sample/x.pdf") and not ra.FORBIDDEN.search("src/build_report.py")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "decisions_taken.md").write_text(
        "- 2026-12-16 | T1 | a | b | no\n- 2026-12-16 | T2 | c | d | **yes** (clause)\n- 2026-12-16 | T3 | e | f |\n",
        encoding="utf-8")
    n, missing, review = ra.decision_flags(tmp_path)
    assert n == 3 and len(missing) == 1 and missing[0].startswith("- 2026-12-16 | T3") and len(review) == 1


def test_unresolved_keys_are_matched_to_owner_skipped_tasks():
    """Reads the real sample build (made by the build test above if missing) and the real PROGRESS.md."""
    from tools import record_acceptance as ra
    if not (ROOT / "build" / "sample" / "context" / "unresolved.md").exists():
        br.build("sample", use_word=False)
    items = ra.unresolved_owner_items(ROOT, ra.skipped_tasks(ROOT))
    assert items and all(reason for _, reason, _ in items)
    assert all(owner for _, _, owner in items), [k for k, _, o in items if not o]
    # a task that was not skipped does not count as an owner decision; a reason citing a recorded owner
    # decision ("owner decision T7") does (owner gate d, T7)
    fake = ra.unresolved_owner_items(ROOT, ["T99"])
    assert not any(owner for _, reason, owner in fake if not re.search(r"owner decision T\d+\b", reason))
    cited = [(k, owner) for k, reason, owner in fake if re.search(r"owner decision T\d+\b", reason)]
    assert cited and all(owner for _, owner in cited)
