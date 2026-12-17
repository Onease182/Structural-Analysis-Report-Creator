#!/usr/bin/env python3
"""Build the structural report PDF (TASKS T8).

    python -m src.build_report --project sample [--strict]

1. Build the context (src/context_builder.py) from the project's ETABS tables, .e2k and workbook.
2. Check it against the template contract (strict mode stops on any gap).
3. Render templates/master_template.docx with docxtpl -> build/<NAME>/<NAME>_Structural_Report.docx (intermediate).
4. Word (COM, its own instance) opens a temp copy, updates every field (TOC, page numbers, cross-references) and
   exports build/<NAME>/<NAME>_Structural_Report.pdf: the deliverable (D14).
5. Verify the PDF (headings in order, TOC, no template syntax / key names / enum literals, images within margins)
   and write build/<NAME>/build_log.md.

Project folders: `sample` is the committed fixture project (tables/, sls_tables/, inputs/Project_Input.xlsx);
any other NAME reads projects/<NAME>/tables, projects/<NAME>/sls_tables and projects/<NAME>/Project_Input.xlsx.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gc
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.context_builder import (DEFERRED_MARKER_PREFIX, IMAGE_MISSING_PREFIX, UNRESOLVED_VALUE,  # noqa: E402
                                 ContextBuilder)
from src.engineering_checks import OutOfScopeError  # noqa: E402
from src import project_config as pc  # noqa: E402

TEMPLATE = ROOT / "templates" / "master_template.docx"
REGISTRY = ROOT / "config" / "placeholder_registry.yaml"
TEMPLATE_RULES = ROOT / "config" / "template_rules.yaml"
BUILD = ROOT / "build"
TAG_RE = re.compile(r"\{\{|\}\}|\{%|%\}")
MARKER_RE = re.compile(r"\[\[[A-Z]+:[^\]]*\]\]")
WD_EXPORT_PDF = 17          # wdExportFormatPDF
WD_STAT_PAGES = 2           # wdStatisticPages
WD_EXPORT_HEADING_BOOKMARKS = 1


class StrictModeError(RuntimeError):
    """--strict found a gap; no report is produced."""


class ProjectConfigMismatch(RuntimeError):
    """projects/<NAME>/config.yaml disagrees with what the builder computed; no report is produced."""


def project_config_mismatches(cfg: pc.ProjectConfig, builder: ContextBuilder, ctx: dict[str, Any]) -> list[str]:
    """The extraction settings (project config) must equal the builder's own values: Rmu and Omega from
    config/seismic_formulas.yaml for the structural system, case names from the ULS/SLS .e2k load patterns."""
    out = []
    pairs = [("factors.rmu", cfg.rmu, (ctx.get("seismic") or {}).get("response_modification_factor_rmu"), "seismic.response_modification_factor_rmu"),
             ("factors.omega_u", cfg.omega_u, (ctx.get("design") or {}).get("overstrength_ultimate"), "design.overstrength_ultimate"),
             ("factors.omega_s", cfg.omega_s, (ctx.get("design") or {}).get("overstrength_serviceability"), "design.overstrength_serviceability")]
    for key, want, got, ctx_key in pairs:
        try:
            same = got is not None and float(got) == float(want)
        except (TypeError, ValueError):
            same = False
        if not same:
            out.append(f"{pc.rel(cfg.path)} {key} = {want!r} but the builder has {ctx_key} = {got!r}")
    for d in ("X", "Y"):
        for kind, want, got in (("uls", cfg.uls_cases[d], builder._seismic_case(d)), ("sls", cfg.sls_cases[d], builder._sls_case(d))):
            if got != want:
                out.append(f"{pc.rel(cfg.path)} cases.{kind}.{d} = {want!r} but the {kind.upper()} .e2k defines {got!r}")
    return out


@dataclass
class ProjectPaths:
    name: str
    tables: Path
    sls_tables: Path
    e2k: Path
    workbook: Path


def project_paths(name: str) -> ProjectPaths:
    if name == "sample":
        tables, sls, workbook = ROOT / "tables", ROOT / "sls_tables", ROOT / "inputs" / "Project_Input.xlsx"
    else:
        base = ROOT / "projects" / name
        tables, sls, workbook = base / "tables", base / "sls_tables", base / "Project_Input.xlsx"
    for path in (tables, sls, workbook):
        if not path.exists():
            raise FileNotFoundError(f"project {name!r}: {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path} not found")
    e2ks = sorted(tables.glob("*.e2k"))
    if len(e2ks) != 1:
        raise FileNotFoundError(f"project {name!r}: expected exactly one ULS .e2k in {tables}, found {[p.name for p in e2ks]}")
    return ProjectPaths(name, tables, sls, e2ks[0], workbook)


# ------------------------------------------------------------------------------------------------ context checks
def _walk(value: Any, path: str = ""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _walk(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _walk(v, f"{path}[{i}]")
    else:
        yield path, value


def _replace(value: Any, path: str = "") -> Any:
    """Copy of the context with every UNRESOLVED value replaced by a visible [[MISSING: key]] marker."""
    if isinstance(value, dict):
        return {k: _replace(v, f"{path}.{k}" if path else str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace(v, path) for v in value]
    if value == UNRESOLVED_VALUE:
        return f"{IMAGE_MISSING_PREFIX} {path}]]"
    return value


def lenient_context(ctx: dict[str, Any]) -> dict[str, Any]:
    return _replace(ctx)


def contract_status(ctx: dict[str, Any], template: Path = TEMPLATE) -> dict[str, list[str]]:
    """Template references by status (tools/check_contract.py classification) for the given context."""
    sys.path.insert(0, str(ROOT / "tools"))
    import check_contract as cc  # noqa: E402
    refs = cc.template_references(template)
    deferred = set(yaml.safe_load((ROOT / "config" / "deferred.yaml").read_text(encoding="utf-8")).get("deferred") or {})
    out: dict[str, list[str]] = {}
    keys = set(refs.variables) | {loop.path for loop in refs.loops} | set(refs.conditions)
    for key in sorted(keys):
        out.setdefault(cc.classify(cc.lookup(ctx, key), key, deferred), []).append(key)
    return out


def strict_problems(ctx: dict[str, Any], status: dict[str, list[str]]) -> list[str]:
    problems = [f"{s}: {k}" for s in ("MISSING", "EMPTY", "UNRESOLVED") for k in status.get(s, [])]
    codes = ctx.get("codes") or {}
    for path, value in _walk(codes, "codes"):
        if value in (None, "", UNRESOLVED_VALUE):
            problems.append(f"empty codes value: {path}")
    if not codes:
        problems.append("codes.* is empty")
    return problems


# ------------------------------------------------------------------------------------------------ docx render
def fit_box(px: tuple[int, int], box: dict[str, int]) -> tuple[int, int]:
    """(width, height) in EMU of an image of px pixels scaled to fit the sample picture's box, aspect kept."""
    w, h = px
    scale = min(box["width_emu"] / w, box["height_emu"] / h)
    return int(w * scale), int(h * scale)


def image_slot_boxes(template: Path = TEMPLATE) -> dict[str, dict[str, int]]:
    path = template.with_name("image_slots.json")
    if not path.exists():
        raise FileNotFoundError(f"{path.name} missing next to the template: run python tools/make_template.py")
    return json.loads(path.read_text(encoding="utf-8"))["slots"]


def with_images(ctx: dict[str, Any], tpl: Any, template: Path = TEMPLATE) -> dict[str, Any]:
    """Copy of the context with every user image ({"path": ...}, TASKS T16) as a docxtpl InlineImage that fits the
    box of the sample picture the slot replaced (templates/image_slots.json)."""
    from docx.shared import Emu
    from docxtpl import InlineImage
    from src.figure_slots import check_image
    boxes = image_slot_boxes(template)

    def walk(value: Any, path: str) -> Any:
        if isinstance(value, dict) and set(value) == {"path"}:
            if path not in boxes:
                raise KeyError(f"image value for {path}, which is not a user image slot in templates/image_slots.json")
            file = Path(value["path"]) if Path(value["path"]).is_absolute() else ROOT / value["path"]
            width, height = fit_box(check_image(file), boxes[path])
            return InlineImage(tpl, str(file), width=Emu(width), height=Emu(height))
        if isinstance(value, dict):
            return {k: walk(v, f"{path}.{k}" if path else str(k)) for k, v in value.items()}
        return value
    return walk(ctx, "")


def render(ctx: dict[str, Any], out_docx: Path, template: Path = TEMPLATE) -> None:
    from docxtpl import DocxTemplate
    tpl = DocxTemplate(str(template))
    tpl.render(with_images(ctx, tpl, template), autoescape=True)
    out_docx.parent.mkdir(parents=True, exist_ok=True)
    tpl.save(str(out_docx))
    highlight_markers(out_docx)


def highlight_markers(docx: Path) -> int:
    """Yellow highlight on every run that carries a [[...]] marker (lenient mode leaves them visible)."""
    from docx import Document
    from docx.enum.text import WD_COLOR_INDEX
    doc = Document(str(docx))
    count = 0
    paragraphs = list(doc.paragraphs) + [p for t in doc.tables for row in t.rows for c in row.cells for p in c.paragraphs]
    for p in paragraphs:
        for run in p.runs:
            if "[[" in run.text:
                run.font.highlight_color = WD_COLOR_INDEX.YELLOW
                count += 1
    doc.save(str(docx))
    return count


def docx_text(docx: Path) -> str:
    from docx import Document
    doc = Document(str(docx))
    parts = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        for row in t.rows:
            parts += [c.text for c in row.cells]
    return "\n".join(parts)


def headings(docx: Path) -> list[tuple[int, str]]:
    """(level, text) of every non-empty Heading-styled paragraph, in document order."""
    from docx import Document
    out = []
    for p in Document(str(docx)).paragraphs:
        name = p.style.name if p.style is not None else ""
        m = re.match(r"Heading (\d)", name)
        if m and p.text.strip():
            out.append((int(m.group(1)), p.text.strip()))
    return out


def images_outside_margins(docx: Path) -> list[str]:
    """Images wider or taller than the usable page area of their section."""
    from docx import Document
    doc = Document(str(docx))
    sec = doc.sections[0]
    width = sec.page_width - sec.left_margin - sec.right_margin
    height = sec.page_height - sec.top_margin - sec.bottom_margin
    ns = {"wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"}
    bad = []
    for i, extent in enumerate(doc.element.body.iterfind(".//wp:inline/wp:extent", ns)):
        cx, cy = int(extent.get("cx")), int(extent.get("cy"))
        if cx > width or cy > height:
            bad.append(f"inline image {i + 1}: {cx / 914400:.2f} x {cy / 914400:.2f} in > usable "
                       f"{width / 914400:.2f} x {height / 914400:.2f} in")
    return bad


# ------------------------------------------------------------------------------------------------ Word COM
def word_pids() -> set[int]:
    """PIDs of running WINWORD.EXE processes (used to prove the builder leaves none of its own behind)."""
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq WINWORD.EXE", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, check=True).stdout
    return {int(line.split(",")[1].strip('"')) for line in out.splitlines() if line.startswith('"WINWORD')}


WORD_TIMEOUT_S = 600


def word_update_and_export(docx: Path, pdf: Path) -> dict[str, Any]:
    """Run the Word step in a child process (COM faults stay out of this process; a hung Word is stopped by PID
    after WORD_TIMEOUT_S). Records Word processes that appeared during the run and are still alive."""
    before = word_pids()
    with tempfile.TemporaryDirectory(prefix="sarc_info_") as td:
        info_path = Path(td) / "info.json"
        cmd = [sys.executable, "-m", "src.build_report", "--word-step", str(docx), str(pdf), str(info_path)]
        try:
            proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=WORD_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            for pid in word_pids() - before:  # only the instance this build started
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
            raise RuntimeError(f"Word step timed out after {WORD_TIMEOUT_S} s; its Word process was stopped")
        if proc.returncode != 0 or not info_path.exists():
            raise RuntimeError(f"Word step failed (exit {proc.returncode}):\n{proc.stderr.strip()[-2000:]}")
        info = json.loads(info_path.read_text(encoding="utf-8"))
    info["word_pids_left"] = sorted(_wait_for_exit(before))
    return info


WORD_EXIT_WAIT_S = 30


def _wait_for_exit(before: set[int]) -> set[int]:
    """Word processes that appeared during the step and are still running after WORD_EXIT_WAIT_S. Quit() returns
    before WINWORD.EXE has exited, so an immediate check can see a process that is shutting down (T11 log)."""
    deadline = time.monotonic() + WORD_EXIT_WAIT_S
    left = word_pids() - before
    while left and time.monotonic() < deadline:
        time.sleep(0.5)
        left = word_pids() - before
    return left


def _update_and_export(doc: Any, pdf: Path) -> dict[str, Any]:
    """Field/TOC update and PDF export on an open document. Kept in its own function so every COM proxy it makes
    (story ranges, fields, TOCs) is released when it returns, before Word quits."""
    for _ in range(2):  # twice: page numbers settle after the TOC has its final length
        for story in doc.StoryRanges:
            rng = story
            while rng is not None:
                rng.Fields.Update()
                rng = rng.NextStoryRange
        for toc in doc.TablesOfContents:
            toc.Update()
        for tof in doc.TablesOfFigures:
            tof.Update()
        doc.Repaginate()
    info: dict[str, Any] = {"pages_word": int(doc.ComputeStatistics(WD_STAT_PAGES))}
    tocs = [doc.TablesOfContents(i + 1) for i in range(doc.TablesOfContents.Count)]
    info["toc_text"] = "\n".join(str(t.Range.Text) for t in tocs)
    info["toc_levels"] = [(int(t.UpperHeadingLevel), int(t.LowerHeadingLevel)) for t in tocs]
    pdf.parent.mkdir(parents=True, exist_ok=True)
    doc.ExportAsFixedFormat(str(pdf), WD_EXPORT_PDF, False, 0, CreateBookmarks=WD_EXPORT_HEADING_BOOKMARKS)
    # Word can return from the export before (or without) writing the file (fresh-clone run of ae0b615): wait for it;
    # a missing file is an export failure, retried once by the caller like a COM error
    deadline = time.monotonic() + PDF_WAIT_S
    while not (pdf.exists() and pdf.stat().st_size > 0) and time.monotonic() < deadline:
        time.sleep(0.5)
    if not (pdf.exists() and pdf.stat().st_size > 0):
        raise PdfNotWritten(f"Word reported the PDF export done but {pdf} was not written within {PDF_WAIT_S} s")
    return info


PDF_WAIT_S = 20


class PdfNotWritten(RuntimeError):
    """Word's ExportAsFixedFormat returned without writing the PDF."""


def _word_update_and_export(docx: Path, pdf: Path) -> dict[str, Any]:
    """Own Word instance on a temp copy: update all fields and TOCs, export PDF, close. One retry on COM errors."""
    try:
        import pythoncom
        import pywintypes
        import win32com.client
    except ImportError as exc:  # pragma: no cover - Windows/Word only
        raise RuntimeError("pywin32 is required for the Word step (D3/D14)") from exc
    last: Exception | None = None
    for attempt in (1, 2):
        tmpdir = Path(tempfile.mkdtemp(prefix="sarc_word_"))
        work = tmpdir / f"report_{uuid.uuid4().hex}.docx"
        shutil.copy2(docx, work)
        word = doc = None
        pythoncom.CoInitialize()
        try:
            word = win32com.client.DispatchEx("Word.Application")  # a new instance: the user's documents are untouched
            word.Visible = False
            word.DisplayAlerts = 0
            doc = word.Documents.Open(str(work), False, False, False)  # ConfirmConversions, ReadOnly, AddToRecentFiles
            info = _update_and_export(doc, pdf)
            info["word_version"] = str(word.Version)
            info["attempts"] = attempt
            return info
        except (pywintypes.com_error, PdfNotWritten) as exc:
            last = exc
        finally:
            if doc is not None:
                try:
                    doc.Close(0)  # wdDoNotSaveChanges
                except pywintypes.com_error:  # closing our own instance; the error that matters is re-raised
                    pass
                doc = None  # release the document proxy while Word is still running
                gc.collect()
            if word is not None:
                try:
                    word.Quit()
                except pywintypes.com_error:
                    pass
            doc = word = None  # release the proxies before COM is uninitialised
            gc.collect()
            pythoncom.CoUninitialize()
            shutil.rmtree(tmpdir, ignore_errors=True)
    raise RuntimeError(f"Word step failed twice: {last}")


# ------------------------------------------------------------------------------------------------ PDF checks
def pdf_text(pdf: Path) -> tuple[str, int]:
    from pypdf import PdfReader
    reader = PdfReader(str(pdf))
    return "\n".join(page.extract_text() or "" for page in reader.pages), len(reader.pages)


def _squash(text: str) -> str:
    return re.sub(r"[^0-9a-z]", "", text.lower())


def headings_in_order(heads: list[tuple[int, str]], text: str) -> list[str]:
    """Headings missing from the text, or found only before the previous heading (order broken)."""
    body, pos, problems = _squash(text), 0, []
    for _, h in heads:
        needle = _squash(h)
        if not needle:
            continue
        at = body.find(needle, pos)
        if at < 0:
            problems.append(f"heading not found in order: {h!r}")
        else:
            pos = at + len(needle)
    return problems


def template_headings_kept(template_heads: list[tuple[int, str]], rendered: list[tuple[int, str]]) -> list[str]:
    """The rendered document has the template's headings, same count, levels and order; placeholders inside a
    heading are matched as wildcards against the rendered text."""
    if len(template_heads) != len(rendered):
        return [f"heading count changed: template {len(template_heads)}, report {len(rendered)}"]
    problems = []
    for (tl, th), (rl, rh) in zip(template_heads, rendered):
        parts = re.split(r"\{\{.*?\}\}|\{%.*?%\}", th)
        pattern = ".*".join(re.escape(x) for x in parts)
        if tl != rl or not re.fullmatch(pattern, rh, flags=re.S):
            problems.append(f"heading changed: template {th[:60]!r} (level {tl}) vs report {rh[:60]!r} (level {rl})")
    return problems


def toc_missing(heads: list[tuple[int, str]], toc_text: str, levels: list[tuple[int, int]]) -> list[str]:
    if not levels:
        return ["the document has no table of contents"]
    lo, hi = min(l[0] for l in levels), max(l[1] for l in levels)
    toc = _squash(toc_text)
    return [f"TOC lacks heading: {h!r}" for lvl, h in heads if lo <= lvl <= hi and _squash(h) not in toc]


def enum_literals() -> set[str]:
    """Variant names that must never be printed (registry examples and template-rule variants of the form a_b)."""
    words: set[str] = set()
    for e in yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))["items"]:
        ex = e.get("example")
        if isinstance(ex, str) and re.fullmatch(r"[a-z]+(?:_[a-z]+)+", ex):
            words.add(ex)
    for rule in yaml.safe_load(TEMPLATE_RULES.read_text(encoding="utf-8"))["rules"]:
        for v in (rule.get("action") or {}).get("variants") or []:
            if isinstance(v, str) and "_" in v:
                words.add(v)
    return words


def leftover_problems(text: str) -> list[str]:
    """Template syntax, registry key names and enum literals in the final text ([[...]] markers excluded)."""
    clean = MARKER_RE.sub(" ", text)
    problems = [f"template syntax left: {m!r}" for m in sorted(set(TAG_RE.findall(clean)))]
    keys = {e["key"] for e in yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))["items"]}
    found_keys = {k for k in keys if re.search(rf"(?<![\w.]){re.escape(k)}(?![\w.])", clean)}
    problems += [f"registry key name in text: {k}" for k in sorted(found_keys)]
    problems += [f"enum literal in text: {w}" for w in sorted(enum_literals()) if re.search(rf"\b{w}\b", clean)]
    return problems


# ------------------------------------------------------------------------------------------------ build
@dataclass
class BuildResult:
    docx: Path
    pdf: Path | None
    log: Path
    problems: list[str] = field(default_factory=list)
    info: dict[str, Any] = field(default_factory=dict)


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def build(name: str, strict: bool = False, out_root: Path = BUILD, use_word: bool = True) -> BuildResult:
    paths = project_paths(name)
    out = out_root / name
    out.mkdir(parents=True, exist_ok=True)
    cfg = pc.load(name)
    builder = ContextBuilder(apply_kd=cfg.apply_kd, separation_input=cfg.building_separation)
    ctx = builder.build(paths.tables, paths.sls_tables, paths.e2k, paths.workbook, out / "context")
    mismatches = project_config_mismatches(cfg, builder, ctx)
    if mismatches:
        conflicts = out / "context" / "conflicts.md"
        conflicts.write_text(conflicts.read_text(encoding="utf-8").rstrip("\n") + "\n"
                             + "".join(f"- PROJECT CONFIG: {m}\n" for m in mismatches), encoding="utf-8")
        raise ProjectConfigMismatch("project config disagrees with the model/builder, no report written:\n  "
                                    + "\n  ".join(mismatches))
    status = contract_status(ctx)
    problems = strict_problems(ctx, status)
    if strict and problems:
        raise StrictModeError("strict build stopped, no report written:\n  " + "\n  ".join(problems))
    docx = out / f"{name}_Structural_Report.docx"
    render(lenient_context(ctx), docx)
    text = docx_text(docx)
    leftovers = leftover_problems(text)
    if strict and leftovers:
        raise StrictModeError("strict build stopped:\n  " + "\n  ".join(leftovers))
    result = BuildResult(docx, None, out / "build_log.md", info={"contract": {k: len(v) for k, v in status.items()}})
    result.problems += leftovers
    heads = headings(docx)
    result.problems += template_headings_kept(headings(TEMPLATE), heads)
    result.problems += images_outside_margins(docx)
    if use_word:
        pdf = out / f"{name}_Structural_Report.pdf"
        info = word_update_and_export(docx, pdf)
        result.pdf = pdf
        result.info.update(info)
        ptext, pages = pdf_text(pdf)
        result.info["pages_pdf"] = pages
        result.problems += headings_in_order(heads, ptext)
        result.problems += toc_missing(heads, info["toc_text"], info["toc_levels"])
        result.problems += [f"PDF: {p}" for p in leftover_problems(ptext)]
        result.problems += [f"Word process {pid} started by the build is still running" for pid in info["word_pids_left"]]
    result.info["markers"] = sorted(set(MARKER_RE.findall(text)))
    result.info["headings"] = len(heads)
    write_log(result, builder, ctx, status, paths, strict)
    (out / "build_info.json").write_text(json.dumps(
        {"docx": str(docx), "pdf": str(result.pdf) if result.pdf else None, "problems": result.problems,
         "info": result.info}, indent=1, default=str), encoding="utf-8")
    if strict and result.problems:
        raise StrictModeError("strict build: PDF checks failed:\n  " + "\n  ".join(result.problems))
    return result


def load_build(name: str, out_root: Path = BUILD) -> BuildResult:
    """The BuildResult a previous build() of this project saved in build/<NAME>/build_info.json."""
    path = out_root / name / "build_info.json"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: build the report first")
    data = json.loads(path.read_text(encoding="utf-8"))
    result = BuildResult(Path(data["docx"]), Path(data["pdf"]) if data["pdf"] else None, out_root / name / "build_log.md",
                         info=data["info"])
    result.problems = data["problems"]
    return result


def template_version(docx: Path = TEMPLATE) -> str:
    """Version stamp of a template or report (docx core property `version`, set by tools/make_template.py)."""
    from docx import Document
    return Document(str(docx)).core_properties.version or "not stamped"


def write_log(result: BuildResult, builder: ContextBuilder, ctx: dict[str, Any], status: dict[str, list[str]],
              paths: ProjectPaths, strict: bool) -> None:
    rel = lambda p: str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)  # noqa: E731
    sha = hashlib.sha256(TEMPLATE.read_bytes()).hexdigest()[:16]
    info = result.info
    reasons = builder.unresolved_reasons()
    lines = [f"# Build log: {paths.name}", "",
             "Generated by `src/build_report.py` from the build just made.", "",
             f"- Date (UTC): {dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}",
             f"- Commit: {_git('rev-parse', '--short', 'HEAD')}" + (" (working tree has changes)" if _git("status", "--porcelain") else ""),
             f"- Mode: {'strict' if strict else 'lenient'}",
             f"- Inputs: {rel(paths.tables)}, {rel(paths.sls_tables)}, {rel(paths.e2k)}, {rel(paths.workbook)}",
             f"- ETABS version (.e2k): {ctx.get('analysis', {}).get('etabs_version', 'UNRESOLVED')}",
             f"- Template: {rel(TEMPLATE)} version {template_version()}, sha256 {sha}, last commit "
             f"{_git('log', '-1', '--format=%h', '--', rel(TEMPLATE))}",
             f"- Word version: {info.get('word_version', 'not run')}",
             f"- Intermediate DOCX: {rel(result.docx)}",
             f"- PDF (deliverable): {rel(result.pdf) if result.pdf else 'not produced'}",
             f"- Pages: PDF {info.get('pages_pdf', '-')}, Word {info.get('pages_word', '-')}",
             f"- Headings checked: {info.get('headings', 0)}", "",
             "## Template references", "",
             "| Status | Count |", "|---|---|"]
    lines += [f"| {k} | {len(v)} |" for k, v in sorted(status.items())]
    blocking = (ctx.get("qa") or {}).get("blocking_issues") or []
    lines += ["", "## QA blocking issues", ""] + [f"- {b}" for b in blocking]
    lines += ["", "## Checks", ""] + ([f"- FAIL: {p}" for p in result.problems] or ["- all PDF checks passed"])
    lines += ["", "## Markers left in the report", ""]
    for m in info.get("markers", []):
        key = m.split(":", 1)[1].rstrip("]").strip()
        lines.append(f"- `{m}`" + (f": {reasons[key]}" if key in reasons else ""))
    lines += ["", "## Sources of the values used by the template", "", "| Key | Source | File | Column | Filter |",
              "|---|---|---|---|---|"]
    for key in sorted(k for s, ks in status.items() for k in ks if s == "OK"):
        d = builder.source_details.get(key)
        if d:
            cells = [str(d.get(c, "")).replace("|", "/") for c in ("source", "file", "column", "filter")]
            lines.append(f"| `{key}` | " + " | ".join(cells) + " |")
    result.log.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    if len(sys.argv) == 5 and sys.argv[1] == "--word-step":  # internal: child process of word_update_and_export
        info = _word_update_and_export(Path(sys.argv[2]), Path(sys.argv[3]))
        Path(sys.argv[4]).write_text(json.dumps(info), encoding="utf-8")
        return 0
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project", required=True, help="'sample' or a folder name under projects/")
    p.add_argument("--strict", action="store_true", help="stop on any missing/UNRESOLVED value or failed PDF check")
    args = p.parse_args()
    try:
        result = build(args.project, strict=args.strict)
    except OutOfScopeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (StrictModeError, ProjectConfigMismatch, pc.ProjectConfigError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"[OK] PDF: {result.pdf}\n     Log: {result.log}\n     Pages: {result.info.get('pages_pdf')}; "
          f"check failures: {len(result.problems)}")
    return 0 if not result.problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
