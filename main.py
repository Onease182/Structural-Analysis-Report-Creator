#!/usr/bin/env python3
"""Structural report: one command for every step (TASKS T12).

    python main.py init-project NAME     create projects/NAME (folders, blank workbook, config.yaml)
    python main.py extract --project NAME    ETABS tables of the ULS model open in ETABS + generated SLS model
    python main.py inputs  --project NAME    check the Excel workbook (lists the empty required cells)
    python main.py context --project NAME    context.json + unresolved.md (no Word)
    python main.py build   --project NAME    report DOCX -> Word fields -> PDF
    python main.py qa      --project NAME    QA report (green / amber / red)
    python main.py all     --project NAME    the steps above in order

Steps whose inputs have not changed since their last successful run are skipped (fingerprint of the input files
in build/NAME/steps.json); --force runs them again. The order a user acts in:
open ETABS 19 and save the model -> extract -> fill the workbook -> build -> read unresolved.md and the QA report.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import project_config as pc  # noqa: E402

BUILD = ROOT / "build"
STEPS = ("extract", "inputs", "context", "build", "qa")
CONFIG_TEMPLATE = """\
# Project configuration (TASKS T9/T12). Every key is required; the scripts stop and name a key that is empty.
project: {name}
model:
  # ULS model as an .e2k, repo-relative, only for `main.py extract --own-etabs` (re-extraction without the GUI)
  uls_e2k: {uls_e2k}
cases:
  # seismic load cases exactly as named in the ETABS model (equivalent static method only)
  uls: {{X: {uls_x}, Y: {uls_y}}}
  sls: {{X: {sls_x}, Y: {sls_y}}}
  # further load cases kept in 03_Base_Reactions (for example Dead, Live)
  base_reaction_extra: {extra}
  # 11_Joint_Reactions keeps the load combinations whose name contains one of these
  reaction_combo_keywords: {keywords}
factors:
  # NBC 105:2025 Table 5-2 for the structural system (the builder stops if these differ from its own values)
  rmu: {rmu}
  omega_u: {omega_u}
  omega_s: {omega_s}
# ETABS units of the extraction (fixed: the scripts set kN-m-C and the builder accepts nothing else)
units: kN-m-C
options:
  # deflection scale factor kd of NBC 105:2025 cl. 6.5 applied to ESM deflections (engineer's choice)
  apply_kd: {apply_kd}
  # neighbour-building input for the cl. 5.5.2 separation check (repo-relative file), null = none
  building_separation: {separation}
"""


class StepError(RuntimeError):
    """A step cannot run or failed; the message says what the user has to do."""


def say(text: str) -> None:
    print(text, flush=True)


# ------------------------------------------------------------------------------------------------ state
def state_path(name: str) -> Path:
    return BUILD / name / "steps.json"


def load_state(name: str) -> dict:
    path = state_path(name)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save_state(name: str, state: dict) -> None:
    path = state_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1), encoding="utf-8")


def fingerprint(paths: list[Path]) -> str:
    """sha256 over the repo-relative name and the bytes of every file (folders expanded, sorted)."""
    h = hashlib.sha256()
    files: list[Path] = []
    for p in paths:
        if p is None:
            continue
        if p.is_dir():
            files += [f for f in p.rglob("*") if f.is_file() and "__pycache__" not in f.parts]
        elif p.is_file():
            files.append(p)
        else:
            h.update(f"missing:{p}".encode())
    for f in sorted(set(files)):
        h.update(pc.rel(f).encode())
        h.update(f.read_bytes())
    return h.hexdigest()


# ------------------------------------------------------------------------------------------- project data
@dataclass
class Project:
    name: str
    cfg: pc.ProjectConfig | None   # None only for the inputs step of a project whose config is not filled yet

    @property
    def is_sample(self) -> bool:
        return self.name == "sample"

    @property
    def folder(self) -> Path:
        return pc.PROJECTS / self.name

    @property
    def tables(self) -> Path:
        return ROOT / "tables" if self.is_sample else self.folder / "tables"

    @property
    def sls_tables(self) -> Path:
        return ROOT / "sls_tables" if self.is_sample else self.folder / "sls_tables"

    @property
    def workbook(self) -> Path:
        return ROOT / "inputs" / "Project_Input.xlsx" if self.is_sample else self.folder / "Project_Input.xlsx"

    @property
    def out(self) -> Path:
        return BUILD / self.name

    def inputs_for(self, step: str) -> list[Path]:
        data = [self.tables, self.sls_tables, self.workbook, self.cfg.path, self.cfg.building_separation,
                ROOT / "config", ROOT / "src"]
        if step == "context":
            return data
        data += [ROOT / "templates" / "master_template.docx"]
        if step == "build":
            return data
        return data + [ROOT / "qa.py", ROOT / "docs" / "decisions_taken.md", ROOT / "docs" / "deferred.md",
                       ROOT / "tools" / "make_template.py", ROOT / "tools" / "generate_evidence.py"]

    def outputs_for(self, step: str) -> list[Path]:
        return {"context": [self.out / "context" / "context.json", self.out / "context" / "unresolved.md"],
                "build": [self.out / "build_info.json", self.out / f"{self.name}_Structural_Report.pdf"],
                "qa": [self.out / "qa_report.html"]}[step]


def open_project(name: str) -> Project:
    try:
        return Project(name, pc.load(name))
    except pc.ProjectConfigError as exc:
        raise StepError(f"{exc}\n  -> edit projects/{name}/config.yaml (or run: python main.py init-project {name})")


# ------------------------------------------------------------------------------------------------- steps
def init_project(name: str, args: argparse.Namespace) -> None:
    if name == "sample" or name.startswith("sample_"):
        raise StepError(f"{name!r} is reserved for the committed sample; choose another project name")
    folder = pc.PROJECTS / name
    if (folder / "config.yaml").exists():
        raise StepError(f"projects/{name}/config.yaml exists already; nothing changed")
    if any(c in name for c in "\\/:") or name.startswith(".") or not name.strip():
        raise StepError(f"invalid project name {name!r}")
    for sub in ("tables", "sls_tables", "e2k"):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    from src.input_workbook import InputWorkbook
    workbook = folder / "Project_Input.xlsx"
    if not workbook.exists():
        InputWorkbook().generate(str(workbook), with_sample_values=False)

    write_config(folder / "config.yaml", name, {
        "uls_e2k": args.e2k, "uls_x": args.uls_x, "uls_y": args.uls_y, "sls_x": args.sls_x, "sls_y": args.sls_y,
        "rmu": args.rmu, "omega_u": args.omega_u, "omega_s": args.omega_s})
    say(f"[OK] created projects/{name}/ (tables, sls_tables, e2k, Project_Input.xlsx, config.yaml)")
    say("Next:\n"
        f"  1. edit projects/{name}/config.yaml: ETABS case names, Rmu / Omega (NBC 105:2025 Table 5-2)\n"
        "  2. open the model in ETABS 19 and save it\n"
        f"  3. python main.py extract --project {name}")


def config_text(name: str, values: dict) -> str:
    """projects/NAME/config.yaml text from CONFIG_TEMPLATE. Empty values stay empty (pc.load names them); the lists
    and options default to the template's own empty list / false / null only when not given."""
    def v(x):
        return '""' if x in (None, "") else json.dumps(x) if isinstance(x, str) else x
    return CONFIG_TEMPLATE.format(
        name=name, uls_e2k="null" if not values.get("uls_e2k") else json.dumps(values["uls_e2k"]),
        uls_x=v(values.get("uls_x")), uls_y=v(values.get("uls_y")),
        sls_x=v(values.get("sls_x")), sls_y=v(values.get("sls_y")),
        rmu=v(values.get("rmu")), omega_u=v(values.get("omega_u")), omega_s=v(values.get("omega_s")),
        extra=json.dumps(list(values.get("base_reaction_extra") or [])),
        keywords=json.dumps(list(values.get("reaction_combo_keywords") or [])),
        apply_kd="true" if values.get("apply_kd") is True else "false",
        separation="null" if not values.get("building_separation") else json.dumps(values["building_separation"]))


def write_config(path: Path, name: str, values: dict) -> None:
    path.write_text(config_text(name, values), encoding="utf-8")


def step_extract(p: Project, args: argparse.Namespace) -> str:
    if p.is_sample:
        return "the sample uses the committed fixtures (tables/, sls_tables/); extraction never writes into them"
    if args.own_etabs:
        from tools import reextract
        reextract.extract(p.name, copy_workbook=False)
    else:
        extract_attached(p, interactive=not args.no_prompt)
    return f"ETABS tables in projects/{p.name}/tables and projects/{p.name}/sls_tables"


def extract_attached(p: Project, interactive: bool) -> None:
    """Extraction from the ETABS 19 the user has open with the saved ULS model. The SLS model is generated from the
    exported .e2k, opened in the same ETABS, extracted, and the user's ULS model is opened again at the end."""
    import etabs_extract_sls_drifts as sls_x
    import etabs_extract_tables as uls_x
    import make_sls_e2k
    from src import etabs_common as ec
    try:
        _, model = ec.connect()
    except ec.EtabsContractError as exc:
        raise StepError(f"{exc}\n  -> open ETABS 19 with the model, save it, then run the extract step again")
    version = ec.etabs_version(model)
    if not ec.check_version(version):
        raise StepError(f"ETABS {version} is running; only ETABS 19 is supported (D19)")
    model_file = str(model.GetModelFilename() or "")
    if not model_file.lower().endswith(".edb") or not Path(model_file).exists():
        raise StepError("the model open in ETABS has not been saved as an .EDB file\n  -> save it in ETABS first")
    cfg = p.cfg
    try:
        uls_x.extract(model, cfg, interactive_cr=interactive)
        stem = Path(model_file).stem
        uls_e2k = cfg.e2k_dir / f"{stem}.e2k"
        if not uls_e2k.exists():
            raise StepError(f"the ULS extraction did not export {pc.rel(uls_e2k)}")
        sls_e2k = cfg.e2k_dir / f"{stem}_SLS.e2k"
        code = make_sls_e2k.main(["--project", p.name, "--uls", str(uls_e2k), "--out", str(sls_e2k)])
        if code != 0:
            raise StepError(f"make_sls_e2k.py stopped (exit {code}); see its messages above")
        say(f"[EXTRACT] saving the analysed ULS model {Path(model_file).name}, then opening the SLS model in ETABS")
        if model.File.Save(model_file) != 0:
            raise StepError(f"ETABS could not save {model_file}")
        if model.File.OpenFile(str(sls_e2k)) != 0:
            raise StepError(f"ETABS could not open {pc.rel(sls_e2k)}")
        model.File.Save(str(sls_e2k.with_suffix(".EDB")))
        code = sls_x.extract(model, sls_x.parse_args(["--project", p.name]))
        if code:
            raise StepError(f"the SLS extraction stopped (exit {code}); see its messages above")
        place_e2k(uls_e2k, cfg.tables_dir)
        place_e2k(sls_e2k, cfg.sls_tables_dir)
    finally:
        if str(model.GetModelFilename() or "") != model_file:
            model.File.OpenFile(model_file)
            say(f"[EXTRACT] ETABS shows your model {Path(model_file).name} again")


def place_e2k(src: Path, folder: Path) -> None:
    """The builder expects exactly one .e2k next to the tables: replace the earlier copy."""
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.e2k"):
        if old.name != src.name:
            old.unlink()
    shutil.copy2(src, folder / src.name)


def step_inputs(p: Project, args: argparse.Namespace) -> str:
    from src.input_workbook import InputWorkbook
    if not p.workbook.exists():
        raise StepError(f"{pc.rel(p.workbook)} not found\n  -> run: python main.py init-project {p.name}")
    _, problems = InputWorkbook().read(str(p.workbook))
    if problems:
        lines = [f"  sheet '{x['sheet']}' row {x['row']}: {x['key']} ({x['reason']})" for x in problems[:20]]
        more = f"\n  ... and {len(problems) - 20} more" if len(problems) > 20 else ""
        raise StepError(f"{len(problems)} workbook cells need a value in {pc.rel(p.workbook)}:\n" + "\n".join(lines)
                        + more + "\n  -> fill them in Excel, save, then run the build step")
    return f"{pc.rel(p.workbook)}: every required input is filled"


def _tables_ready(p: Project) -> None:
    for folder in (p.tables, p.sls_tables):
        if not any(folder.glob("*.csv")):
            raise StepError(f"{pc.rel(folder)} has no ETABS tables\n  -> run: python main.py extract --project {p.name}")


def step_context(p: Project, args: argparse.Namespace) -> str:
    from src import build_report as br
    from src.context_builder import ContextBuilder
    _tables_ready(p)
    paths = br.project_paths(p.name)
    builder = ContextBuilder(apply_kd=p.cfg.apply_kd, separation_input=p.cfg.building_separation)
    ctx = builder.build(paths.tables, paths.sls_tables, paths.e2k, paths.workbook, p.out / "context")
    n = len(br.contract_status(ctx).get("UNRESOLVED", []))
    return f"build/{p.name}/context/context.json; {n} template values UNRESOLVED (build/{p.name}/context/unresolved.md)"


def step_build(p: Project, args: argparse.Namespace) -> str:
    from src import build_report as br
    _tables_ready(p)
    try:
        res = br.build(p.name, strict=args.strict)
    except (br.StrictModeError, br.ProjectConfigMismatch) as exc:
        raise StepError(str(exc))
    probs = f"; {len(res.problems)} PDF/format problems (see build/{p.name}/build_log.md)" if res.problems else ""
    return f"{pc.rel(res.pdf)}{probs}"


def step_qa(p: Project, args: argparse.Namespace) -> str:
    import qa
    res = qa.run(p.name, existing=True)
    counts = {k: sum(c.status == k for c in res.checks) for k in qa.ORDER}
    reds = [f"  RED: {c.name}: {c.value}" for c in res.checks if c.status == "red"]
    text = (f"{pc.rel(res.html)}: {res.overall.upper()} (red {counts['red']}, amber {counts['amber']}, "
            f"green {counts['green']})" + ("\n" + "\n".join(reds) if reds else ""))
    if args.strict and res.overall == "red":
        raise StepError(text)
    return text


RUNNERS: dict[str, Callable[[Project, argparse.Namespace], str]] = {
    "extract": step_extract, "inputs": step_inputs, "context": step_context, "build": step_build, "qa": step_qa}
FINGERPRINTED = ("context", "build", "qa")


def extract_done(p: Project) -> bool:
    return p.is_sample or ((p.tables / "extraction_manifest.json").exists()
                           and (p.sls_tables / "sls_extraction_manifest.json").exists())


def run_step(step: str, p: Project, args: argparse.Namespace, state: dict) -> None:
    if not args.force:
        if step == "extract" and extract_done(p) and args.command == "all":
            say(f"[SKIP] extract: already done ({'committed fixtures' if p.is_sample else 'manifests present'}; "
                "--force to extract again)")
            return
        if step in FINGERPRINTED:
            fp = fingerprint(p.inputs_for(step))
            prev = state.get(step, {})
            if prev.get("fingerprint") == fp and all(o.exists() for o in p.outputs_for(step)):
                say(f"[SKIP] {step}: inputs unchanged since {prev.get('finished')} (--force to run again)")
                return
    say(f"[RUN] {step}")
    message = RUNNERS[step](p, args)
    if step in FINGERPRINTED:
        state[step] = {"fingerprint": fingerprint(p.inputs_for(step)),
                       "finished": datetime.now().isoformat(timespec="seconds")}
        # a rerun of a step invalidates the steps after it
        for later in STEPS[STEPS.index(step) + 1:]:
            state.pop(later, None)
        save_state(p.name, state)
    say(f"[OK] {step}: {message}")


NEXT = {
    "extract": "fill the Excel workbook, then: python main.py build --project {n}",
    "inputs": "python main.py build --project {n}",
    "context": "read build/{n}/context/unresolved.md, then: python main.py build --project {n}",
    "build": "python main.py qa --project {n}",
    "qa": "read build/{n}/context/unresolved.md and build/{n}/qa_report.html before issuing the report",
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    ip = sub.add_parser("init-project", help="create projects/NAME")
    ip.add_argument("name")
    for flag in ("--uls-x", "--uls-y", "--sls-x", "--sls-y", "--e2k"):
        ip.add_argument(flag, default=None)
    for flag in ("--rmu", "--omega-u", "--omega-s"):
        ip.add_argument(flag, type=float, default=None)
    for step in STEPS + ("all",):
        sp = sub.add_parser(step, help=f"run the {step} step" if step != "all" else "run every step in order")
        sp.add_argument("--project", required=True)
        sp.add_argument("--force", action="store_true", help="run even if the inputs have not changed")
        sp.add_argument("--strict", action="store_true", help="build: stop on UNRESOLVED; qa: fail on red")
        sp.add_argument("--own-etabs", action="store_true",
                        help="extract: start a separate ETABS and import model.uls_e2k of the config")
        sp.add_argument("--no-prompt", action="store_true", help="extract: do not ask about centres of rigidity")
    args = ap.parse_args(argv)
    try:
        if args.command == "init-project":
            init_project(args.name, args)
            return 0
        try:
            p = open_project(args.project)
        except StepError:
            # the workbook can be checked before the config is complete
            if args.command != "inputs" or not (pc.PROJECTS / args.project / "Project_Input.xlsx").exists():
                raise
            p = Project(args.project, None)
        state = load_state(p.name)
        steps = STEPS if args.command == "all" else (args.command,)
        for step in steps:
            run_step(step, p, args, state)
        say("Next: " + NEXT[steps[-1]].format(n=p.name))
        return 0
    except StepError as exc:
        say(f"[STOP] {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
