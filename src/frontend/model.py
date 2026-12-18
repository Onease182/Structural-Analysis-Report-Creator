"""Data behind the input front end (TASKS T16): projects, their workbook, config.yaml, images and model lists.

Nothing here invents a value: empty inputs stay empty (UNRESOLVED in the report), invalid ones are refused.
The committed sample projects ("sample", "sample_*") are read-only: their workbook and fixtures are test data.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from src import figure_slots as fs
from src import project_config as pc
from src.input_workbook import InputWorkbook, load_definition

ROOT = pc.ROOT
BUILD = ROOT / "build"
# files of build/<NAME>/ the front end may open (whitelist: nothing else is served)
OUTPUTS = {
    "pdf": "{name}_Structural_Report.pdf",
    "qa": "qa_report.html",
    "unresolved": "context/unresolved.md",
    "conflicts": "context/conflicts.md",
    "build_log": "build_log.md",
}


class FrontendError(ValueError):
    pass


def is_readonly(name: str) -> bool:
    return name == "sample" or name.startswith("sample_")


def project_names() -> list[str]:
    return sorted(p.parent.name for p in pc.PROJECTS.glob("*/config.yaml"))


@dataclass
class Project:
    name: str

    def __post_init__(self) -> None:
        if not self.name or any(c in self.name for c in "\\/:") or self.name.startswith("."):
            raise FrontendError(f"invalid project name {self.name!r}")
        if not (self.folder / "config.yaml").exists():
            raise FrontendError(f"project {self.name!r} not found (projects/{self.name}/config.yaml)")

    @property
    def readonly(self) -> bool:
        return is_readonly(self.name)

    @property
    def folder(self) -> Path:
        return pc.PROJECTS / self.name

    @property
    def workbook(self) -> Path:
        return ROOT / "inputs" / "Project_Input.xlsx" if self.name == "sample" else self.folder / "Project_Input.xlsx"

    @property
    def tables(self) -> Path:
        return ROOT / "tables" if self.name == "sample" else self.folder / "tables"

    @property
    def images(self) -> Path:
        return self.workbook.parent / "images"

    @property
    def out(self) -> Path:
        return BUILD / self.name

    def output(self, what: str) -> Path:
        if what not in OUTPUTS:
            raise FrontendError(f"unknown output {what!r}")
        return self.out / OUTPUTS[what].format(name=self.name)

    def guard(self) -> None:
        if self.readonly:
            raise FrontendError(f"{self.name!r} is a committed sample project (test data): it is read-only here; "
                                "create a project to edit inputs")


# ------------------------------------------------------------------------------------------- config.yaml
SETTINGS = [
    # (name, label, kind, note)
    ("uls_e2k", "ULS model .e2k (repo-relative), only for extraction with the tool's own ETABS", "text",
     "Optional: with ETABS open on the saved model, leave empty."),
    ("uls_x", "ULS seismic load case, X (as named in ETABS)", "text", ""),
    ("uls_y", "ULS seismic load case, Y", "text", ""),
    ("sls_x", "SLS seismic load case, X", "text", ""),
    ("sls_y", "SLS seismic load case, Y", "text", ""),
    ("base_reaction_extra", "Further load cases kept in the base reactions (comma separated)", "list",
     "For example: Dead, Live"),
    ("reaction_combo_keywords", "Load combinations kept in the joint reactions: names containing (comma separated)",
     "list", ""),
    ("rmu", "Ductility factor Rμ (NBC 105:2025 Table 5-2)", "number", ""),
    ("omega_u", "Overstrength factor Ωu, ULS (Table 5-2)", "number", ""),
    ("omega_s", "Overstrength factor Ωs, SLS (Table 5-2)", "number", ""),
    ("apply_kd", "Apply the deflection scale factor kd (NBC 105:2025 cl. 6.5) to ESM deflections", "bool",
     "Engineer's choice."),
    ("building_separation", "Neighbour-building input for the cl. 5.5.2 separation check (repo-relative file)",
     "text", "Optional."),
]


def read_settings(project: Project) -> dict[str, Any]:
    data = yaml.safe_load((project.folder / "config.yaml").read_text(encoding="utf-8")) or {}
    g = lambda *path: _dig(data, path)  # noqa: E731
    return {"uls_e2k": g("model", "uls_e2k"), "uls_x": g("cases", "uls", "X"), "uls_y": g("cases", "uls", "Y"),
            "sls_x": g("cases", "sls", "X"), "sls_y": g("cases", "sls", "Y"),
            "base_reaction_extra": g("cases", "base_reaction_extra") or [],
            "reaction_combo_keywords": g("cases", "reaction_combo_keywords") or [],
            "rmu": g("factors", "rmu"), "omega_u": g("factors", "omega_u"), "omega_s": g("factors", "omega_s"),
            "apply_kd": g("options", "apply_kd") is True, "building_separation": g("options", "building_separation")}


def _dig(data: Any, path: tuple) -> Any:
    for p in path:
        if not isinstance(data, dict):
            return None
        data = data.get(p)
    return data


def parse_settings(form: dict[str, str]) -> tuple[dict[str, Any], list[str]]:
    """Typed settings from the form; errors for numbers that are not positive numbers. Empty stays empty."""
    values: dict[str, Any] = {}
    errors: list[str] = []
    for name, label, kind, _ in SETTINGS:
        raw = (form.get(name) or "").strip()
        if kind == "bool":
            values[name] = form.get(name) in ("on", "true", "1")
        elif kind == "list":
            values[name] = [x.strip() for x in raw.split(",") if x.strip()]
        elif kind == "number":
            if raw == "":
                values[name] = None
                continue
            try:
                number = float(raw)
            except ValueError:
                errors.append(f"{label}: {raw!r} is not a number")
                continue
            if number <= 0:
                errors.append(f"{label}: must be a positive number")
                continue
            values[name] = int(number) if number == int(number) and "." not in raw else number
        else:
            values[name] = raw or None
    return values, errors


def write_settings(project: Project, values: dict[str, Any]) -> str | None:
    """Write config.yaml; returns what pc.load still objects to (None when the settings are complete)."""
    project.guard()
    import main
    main.write_config(project.folder / "config.yaml", project.name, values)
    try:
        pc.load(project.name)
    except pc.ProjectConfigError as exc:
        return str(exc)
    return None


def settings_problem(project: Project) -> str | None:
    try:
        pc.load(project.name)
    except pc.ProjectConfigError as exc:
        return str(exc)
    return None


def create_project(name: str) -> Project:
    import argparse
    import main
    name = name.strip()
    if is_readonly(name):
        raise FrontendError(f"{name!r} is reserved for the committed sample; choose another project name")
    try:
        main.init_project(name, argparse.Namespace(e2k=None, uls_x=None, uls_y=None, sls_x=None, sls_y=None,
                                                   rmu=None, omega_u=None, omega_s=None))
    except main.StepError as exc:
        raise FrontendError(str(exc)) from None
    return Project(name)


# ------------------------------------------------------------------------------------------- workbook
def workbook_sheets() -> list[dict[str, Any]]:
    """Sheets of config/workbook_inputs.yaml with a URL-safe id, in order."""
    out = []
    for i, sheet in enumerate(load_definition()["sheets"]):
        out.append({**sheet, "id": i, "is_table": "rows" in sheet})
    return out


def workbook_state(project: Project) -> dict[str, Any]:
    wb = InputWorkbook()
    if not project.workbook.exists():
        raise FrontendError(f"{project.workbook.relative_to(ROOT)} not found")
    raw = wb.read_raw(project.workbook)
    _, problems = wb.read(project.workbook)
    return {"fields": raw["fields"], "rows": raw["rows"], "problems": problems}


def save_inputs(project: Project, fields: dict[str, Any], rows: dict[str, list[list[Any]]]) -> list[dict[str, str]]:
    project.guard()
    errors = check_labels(project, rows)
    if errors:
        return errors
    return InputWorkbook().write(project.workbook, fields, rows)


# ------------------------------------------------------------------------------------------- model lists
def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as f:
        return list(csv.DictReader(f))


def model_labels(project: Project) -> dict[str, Any]:
    """Labels the inputs refer to, from the extracted ETABS tables (empty when not extracted yet)."""
    t = project.tables
    out: dict[str, Any] = {"extracted": (t / "17_Frame_Assignments.csv").exists(), "stories": [], "beams": set(),
                           "slabs": set()}
    if (t / "17_Frame_Assignments.csv").exists():
        rows = _read_csv(t / "17_Frame_Assignments.csv")
        out["beams"] = {(r["Story"], r["Label"]) for r in rows if r.get("Type") == "Beam"}
        out["stories"] = list(dict.fromkeys(r["Story"] for r in rows))
    if (t / "18_Area_Assignments.csv").exists():
        out["slabs"] = {(r["Story"], r["Label"]) for r in _read_csv(t / "18_Area_Assignments.csv")}
    return out


def base_columns(project: Project) -> tuple[list[dict[str, Any]], str | None]:
    """Base columns (label, x, y, cx, cy in m) for the property-line plan, or ([], reason)."""
    from src import foundation_design as fd
    try:
        cols = fd.base_columns(project.tables)
    except (fd.FoundationInputError, fd.Unresolved, FileNotFoundError, KeyError) as exc:
        return [], str(exc)
    return [{"label": c.label, "x": c.x, "y": c.y, "cx": c.cx, "cy": c.cy} for c in cols.values()], None


def check_labels(project: Project, rows: dict[str, list[list[Any]]]) -> list[dict[str, str]]:
    """Row-table labels that are not in the model (only when the ETABS tables are extracted)."""
    labels = model_labels(project)
    errors: list[dict[str, str]] = []
    if not labels["extracted"]:
        return errors
    known = {"design.beam_support_overrides": ("beam", labels["beams"]),
             "design.slab_edge_overrides": ("slab", labels["slabs"])}
    for key, (what, pairs) in known.items():
        for i, row in enumerate(rows.get(key, []), start=1):
            if row and row[0] not in (None, "") and row[1] not in (None, "") and (str(row[0]), str(row[1])) not in pairs:
                errors.append({"key": key, "row": str(i), "reason": f"{what} {row[1]!r} on {row[0]!r} is not in the model"})
    if "foundation.property_line_columns" in rows:
        cols, reason = base_columns(project)
        names = {c["label"] for c in cols}
        for i, row in enumerate(rows["foundation.property_line_columns"], start=1):
            if row and row[0] not in (None, ""):
                if reason:
                    errors.append({"key": "foundation.property_line_columns", "row": str(i),
                                   "reason": f"base joints cannot be read: {reason}"})
                elif str(row[0]) not in names:
                    errors.append({"key": "foundation.property_line_columns", "row": str(i),
                                   "reason": f"base joint {row[0]!r} has no column in the model"})
    return errors


# ------------------------------------------------------------------------------------------- images
def image_slots() -> list[dict[str, Any]]:
    """User image slots of config/figure_slots.yaml: key, slot id and what it shows."""
    cfg = yaml.safe_load(fs.CONFIG.read_text(encoding="utf-8"))
    out = []
    for slot in cfg["slots"]:
        if slot.get("action") == "user":
            find = slot.get("find") or {}
            where = find.get("caption") or find.get("text") or (f"after '{find['after']}', picture {find.get('nth', 1)}"
                                                                if find.get("after") else slot["id"])
            out.append({"key": slot["key"], "id": slot["id"], "where": where})
    return out


def image_file(project: Project, key: str) -> Path | None:
    _image_key(key)
    return fs.find_user_image(project.images, key)


def _image_key(key: str) -> None:
    if key not in {s["key"] for s in image_slots()}:
        raise FrontendError(f"{key!r} is not a user image slot")


def save_image(project: Project, key: str, data: bytes, filename: str) -> None:
    project.guard()
    _image_key(key)
    suffix = Path(filename).suffix.lower()
    if suffix not in fs.IMAGE_SUFFIXES:
        raise FrontendError(f"{filename}: only {', '.join(fs.IMAGE_SUFFIXES)} files are accepted")
    project.images.mkdir(parents=True, exist_ok=True)
    tmp = project.images / f".upload{suffix}"
    tmp.write_bytes(data)
    try:
        fs.check_image(tmp)
    except fs.ImageFileError as exc:
        tmp.unlink()
        raise FrontendError(str(exc).replace(tmp.name, filename)) from None
    for s in fs.IMAGE_SUFFIXES:
        (project.images / f"{key}{s}").unlink(missing_ok=True)
    tmp.replace(project.images / f"{key}{suffix}")


def delete_image(project: Project, key: str) -> None:
    project.guard()
    _image_key(key)
    for s in fs.IMAGE_SUFFIXES:
        (project.images / f"{key}{s}").unlink(missing_ok=True)


# ------------------------------------------------------------------------------------------- status
def status(project: Project) -> dict[str, Any]:
    tables = list(project.tables.glob("*.csv")) if project.tables.exists() else []
    try:
        problems = workbook_state(project)["problems"]
    except FrontendError as exc:
        problems = [{"key": "", "row": "", "sheet": "", "reason": str(exc)}]
    slots = image_slots()
    have = 0
    for s in slots:
        try:
            have += fs.find_user_image(project.images, s["key"]) is not None
        except fs.ImageFileError:
            pass
    return {"settings": settings_problem(project), "tables": len(tables), "workbook_problems": problems,
            "images": (have, len(slots)),
            "outputs": {k: project.output(k).exists() for k in OUTPUTS}}
