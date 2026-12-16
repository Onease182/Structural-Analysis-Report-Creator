#!/usr/bin/env python3
"""Template/context contract check (TASKS T1).

Parses templates/master_template.docx (body, headers, footers) for every ``{{ dotted.key }}``,
``{%tr for x in dotted.path %}`` and ``{%p if dotted.key %}``, builds the real context from the
sample project's data with src.context_builder, and classifies every reference:

  OK          a real, non-empty value
  MISSING     the key is absent from the context            -> contract failure
  EMPTY       the key renders empty (None, "", [])            -> contract failure
  UNRESOLVED  the builder marked it UNRESOLVED with a reason  -> must be listed in docs/needs_my_decision.md
  DEFERRED    foundation work halted (D18), config/deferred.yaml
  IMAGE_MISSING  a user-supplied image slot without a file    -> shown as [[MISSING: key]], listed too

Loop tables must have at least one data row and every ``r.<field>`` used in the loop body must be a
non-empty value in every row.

Writes (generated, repo-relative paths):
  docs/contract_report.md                  totals by section and every non-OK reference
  docs/deferred.md                         from config/deferred.yaml
  docs/needs_my_decision.md                the section between the GENERATED markers only

Exit code 1 when the contract is violated. ``--no-write`` checks without writing docs.
"""
from __future__ import annotations

import argparse
import re
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.context_builder import (  # noqa: E402
    DEFERRED_MARKER_PREFIX, IMAGE_MISSING_PREFIX, UNRESOLVED_VALUE, ContextBuilder, load_deferred,
)

TEMPLATE = ROOT / "templates" / "master_template.docx"
DEFERRED_CFG = ROOT / "config" / "deferred.yaml"
NEEDS_DECISION = ROOT / "docs" / "needs_my_decision.md"
SAMPLE_INPUTS = {
    "tables_dir": ROOT / "tables",
    "sls_tables_dir": ROOT / "sls_tables",
    "e2k_path": ROOT / "tables" / "Chatra Bahadur Ramel_ULS.e2k",
    "input_xlsx": ROOT / "inputs" / "Project_Input.xlsx",
}
GEN_BEGIN = "<!-- BEGIN GENERATED: contract (tools/check_contract.py) -->"
GEN_END = "<!-- END GENERATED: contract -->"
FOUNDATION_PATTERN = re.compile(r"foundation|footing|bearing|raft|pile|support_condition", re.I)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][\w.]*)\s*\}\}")
TAG_RE = re.compile(r"\{%\s*(tr|p|r|tc)?\s*(.+?)\s*%\}")
FOR_RE = re.compile(r"for\s+(\w+)\s+in\s+([A-Za-z_][\w.]*)$")
IF_RE = re.compile(r"if\s+(?:not\s+)?([A-Za-z_][\w.]*)$")


@dataclass
class Loop:
    var: str
    path: str
    part: str
    fields: set[str] = field(default_factory=set)
    children: list["Loop"] = field(default_factory=list)   # loops over a field of this loop's rows (g.rows)


@dataclass
class TemplateRefs:
    variables: dict[str, list[str]] = field(default_factory=dict)   # key -> parts it appears in
    loops: list[Loop] = field(default_factory=list)
    conditions: dict[str, list[str]] = field(default_factory=dict)


def _paragraph_texts(xml: bytes) -> list[str]:
    tree = etree.fromstring(xml)
    return ["".join(t.text or "" for t in p.iter(f"{W}t")) for p in tree.iter(f"{W}p")]


def template_references(path: Path = TEMPLATE) -> TemplateRefs:
    """Every placeholder, loop and condition in the template, in document order."""
    refs = TemplateRefs()
    with zipfile.ZipFile(path) as z:
        parts = [n for n in z.namelist() if re.fullmatch(r"word/(document|header\d*|footer\d*)\.xml", n)]
        for part in sorted(parts, key=lambda n: (n != "word/document.xml", n)):
            stack: list[Loop] = []
            for text in _paragraph_texts(z.read(part)):
                tokens = sorted([(m.start(), "var", m) for m in VAR_RE.finditer(text)]
                                + [(m.start(), "tag", m) for m in TAG_RE.finditer(text)], key=lambda x: x[0])
                for _, kind, m in tokens:
                    if kind == "var":
                        key = m.group(1)
                        head, _, rest = key.partition(".")
                        loop = next((lp for lp in reversed(stack) if lp.var == head), None)
                        if loop is not None:
                            loop.fields.add(rest)
                        else:
                            refs.variables.setdefault(key, []).append(part)
                        continue
                    body = m.group(2).strip()
                    if fm := FOR_RE.match(body):
                        loop = Loop(fm.group(1), fm.group(2), part)
                        head, _, rest = loop.path.partition(".")
                        outer = next((lp for lp in reversed(stack) if lp.var == head), None)
                        if outer is not None:      # nested loop over a field of the enclosing loop's rows
                            loop.path = rest
                            outer.fields.add(rest)
                            outer.children.append(loop)
                        else:
                            refs.loops.append(loop)
                        stack.append(loop)
                    elif body == "endfor":
                        if not stack:
                            raise ValueError(f"{part}: endfor without for")
                        stack.pop()
                    elif im := IF_RE.match(body):
                        refs.conditions.setdefault(im.group(1), []).append(part)
                    elif body in ("endif", "else") or body.startswith("elif "):
                        continue
                    else:
                        raise ValueError(f"{part}: unsupported template tag {{% {body} %}}")
            if stack:
                raise ValueError(f"{part}: unclosed loop(s): {[lp.path for lp in stack]}")
    return refs


_ABSENT = object()


def lookup(ctx: dict[str, Any], key: str) -> Any:
    value: Any = ctx
    for part in key.split("."):
        if not isinstance(value, dict) or part not in value:
            return _ABSENT
        value = value[part]
    return value


def classify(value: Any, key: str, deferred: set[str]) -> str:
    if value is _ABSENT:
        return "MISSING"
    if isinstance(value, str):
        if value == UNRESOLVED_VALUE:
            return "UNRESOLVED"
        if value.startswith(DEFERRED_MARKER_PREFIX):
            return "DEFERRED" if key in deferred else "MISSING"
        if value.startswith(IMAGE_MISSING_PREFIX):
            return "IMAGE_MISSING"
        return "OK" if value.strip() else "EMPTY"
    if value is None or value == [] or value == {}:
        return "EMPTY"
    if isinstance(value, dict) and "path" in value:  # image slot supplied by the user
        return "OK" if str(value["path"]).strip() else "EMPTY"
    return "OK"


@dataclass
class Result:
    key: str
    kind: str          # variable | loop | condition | loop-field
    status: str
    detail: str = ""

    @property
    def section(self) -> str:
        return self.key.split(".")[0]


@dataclass
class ContractReport:
    results: list[Result]
    reasons: dict[str, str]
    deferred: dict[str, dict[str, Any]]
    errors: list[str]

    def by_status(self, status: str) -> list[Result]:
        return [r for r in self.results if r.status == status]


def build_sample_context(output_dir: Path | None = None) -> ContextBuilder:
    builder = ContextBuilder()
    with tempfile.TemporaryDirectory() as td:
        builder.build(output_dir=output_dir or Path(td), **SAMPLE_INPUTS)
    return builder


def evaluate(builder: ContextBuilder, refs: TemplateRefs, deferred_cfg: dict[str, dict[str, Any]],
             needs_decision_text: str | None) -> ContractReport:
    ctx = builder.ctx
    deferred = set(deferred_cfg)
    results: list[Result] = []
    errors: list[str] = []

    for key in sorted(refs.variables):
        status = classify(lookup(ctx, key), key, deferred)
        results.append(Result(key, "variable", status))
    for key in sorted(refs.conditions):
        value = lookup(ctx, key)
        status = "MISSING" if value is _ABSENT else ("OK" if isinstance(value, bool) else "EMPTY")
        detail = "" if status == "OK" else f"condition value must be a boolean, got {value!r}"
        results.append(Result(key, "condition", status, detail))
    for loop in refs.loops:
        value = lookup(ctx, loop.path)
        if value is _ABSENT:
            results.append(Result(loop.path, "loop", "MISSING"))
            continue
        if value == UNRESOLVED_VALUE:
            results.append(Result(loop.path, "loop", "UNRESOLVED"))
            continue
        if not isinstance(value, list) or not value:
            results.append(Result(loop.path, "loop", "EMPTY", "loop table has zero data rows"))
            continue
        bad = loop_row_problems(loop, value)
        results.append(Result(loop.path, "loop", "EMPTY" if bad else "OK",
                              "; ".join(bad[:8]) + (" ..." if len(bad) > 8 else "") if bad
                              else f"{len(value)} rows, fields {', '.join(sorted(loop.fields))}"))

    for r in results:
        if r.section == "codes" and r.status not in ("OK",):
            errors.append(f"codes placeholder {r.key} renders {r.status}")
        if r.status in ("MISSING", "EMPTY"):
            errors.append(f"{r.kind} {r.key}: {r.status}{' (' + r.detail + ')' if r.detail else ''}")

    for key, entry in deferred_cfg.items():
        if not FOUNDATION_PATTERN.search(key):
            errors.append(f"config/deferred.yaml: {key} is not foundation-related (only foundation work is halted, D18)")
        if not str(entry.get("reason", "")).strip():
            errors.append(f"config/deferred.yaml: {key} has no reason")
        value = lookup(ctx, key)
        if value is not _ABSENT and not (isinstance(value, str) and value.startswith(DEFERRED_MARKER_PREFIX)):
            errors.append(f"deferred key {key} was also supplied a value: {value!r}")

    reasons = builder.unresolved_reasons()
    listed = needs_decision_listing(needs_decision_text or "")
    for r in results:
        if r.status in ("UNRESOLVED", "IMAGE_MISSING"):
            reason = reasons.get(r.key, "")
            if not reason:
                errors.append(f"{r.key} is {r.status} but the builder recorded no reason")
            if needs_decision_text is not None and not listed.get(r.key):
                errors.append(f"{r.key} is {r.status} but is not listed with a reason in docs/needs_my_decision.md")
    return ContractReport(results, reasons, deferred_cfg, errors)


def loop_row_problems(loop: Loop, rows: list, where: str = "") -> list[str]:
    """Fields of every row that do not render (and, for nested loops, of every inner row)."""
    bad = []
    for i, row in enumerate(rows):
        for f in sorted(loop.fields):
            st = classify(row.get(f, _ABSENT) if isinstance(row, dict) else _ABSENT, f, set())
            if st != "OK":
                bad.append(f"{where}row {i + 1} {loop.var}.{f}: {st}")
        for child in loop.children:
            inner = row.get(child.path) if isinstance(row, dict) else None
            if isinstance(inner, list) and inner:
                bad += loop_row_problems(child, inner, f"{where}row {i + 1} {loop.var}.{child.path} ")
            else:
                bad.append(f"{where}row {i + 1} {loop.var}.{child.path}: no rows")
    return bad


LISTING_RE = re.compile(r"^- `([^`]+)` \((UNRESOLVED|IMAGE_MISSING)\): (.+)$", re.M)


def needs_decision_listing(text: str) -> dict[str, str]:
    """key -> reason, from the generated section of docs/needs_my_decision.md."""
    if GEN_BEGIN not in text or GEN_END not in text:
        return {}
    section = text.split(GEN_BEGIN, 1)[1].split(GEN_END, 1)[0]
    return {m.group(1): m.group(3).strip() for m in LISTING_RE.finditer(section)}


def render_needs_decision_section(report: ContractReport) -> str:
    lines = [GEN_BEGIN, "", "## Unresolved template references (generated)", "",
             "Generated by `tools/check_contract.py` from the real context of the sample project. Do not edit by hand.",
             "Each entry is a template reference that has no value yet, with the reason the builder recorded.", ""]
    rows = [r for r in report.results if r.status in ("UNRESOLVED", "IMAGE_MISSING")]
    for r in sorted(rows, key=lambda r: (r.status, r.key)):
        lines.append(f"- `{r.key}` ({r.status}): {report.reasons.get(r.key, '').strip() or 'NO REASON RECORDED'}")
    if not rows:
        lines.append("None.")
    lines += ["", GEN_END]
    return "\n".join(lines)


def write_needs_decision(report: ContractReport, path: Path = NEEDS_DECISION) -> None:
    text = path.read_text(encoding="utf-8") if path.exists() else "# Needs My Decision\n"
    section = render_needs_decision_section(report)
    if GEN_BEGIN in text and GEN_END in text:
        before = text.split(GEN_BEGIN, 1)[0]
        after = text.split(GEN_END, 1)[1]
        text = before + section + after
    else:
        text = text.rstrip("\n") + "\n\n" + section + "\n"
    path.write_text(text, encoding="utf-8")


def render_contract_report(report: ContractReport, refs: TemplateRefs) -> str:
    totals = Counter(r.status for r in report.results)
    by_section: dict[str, Counter] = defaultdict(Counter)
    for r in report.results:
        by_section[r.section][r.status] += 1
    statuses = ["OK", "UNRESOLVED", "IMAGE_MISSING", "DEFERRED", "MISSING", "EMPTY"]
    lines = [
        "# Template/context contract report (generated)",
        "",
        "Generated by `tools/check_contract.py`: `templates/master_template.docx` against the context built from",
        "`tables/`, `sls_tables/`, `tables/Chatra Bahadur Ramel_ULS.e2k` and `inputs/Project_Input.xlsx`.",
        "",
        f"References: {len(report.results)} ({len(refs.variables)} variables, {len(refs.loops)} loops, "
        f"{len(refs.conditions)} conditions). "
        + ", ".join(f"{s}: {totals.get(s, 0)}" for s in statuses),
        "",
        f"Contract: **{'PASS' if not report.errors else 'FAIL'}** ({len(report.errors)} violation(s)).",
        "",
        "## By section",
        "",
        "| Section | " + " | ".join(statuses) + " |",
        "|---|" + "---|" * len(statuses),
    ]
    for section in sorted(by_section):
        lines.append(f"| {section} | " + " | ".join(str(by_section[section].get(s, 0)) for s in statuses) + " |")
    lines += ["", "## Loop tables", ""]
    for r in report.results:
        if r.kind == "loop":
            lines.append(f"- `{r.key}`: {r.status} ({r.detail})")
    lines += ["", "## References that are not OK", ""]
    not_ok = [r for r in report.results if r.status != "OK"]
    for r in sorted(not_ok, key=lambda r: (r.status, r.key)):
        reason = report.reasons.get(r.key) or report.deferred.get(r.key, {}).get("reason") or r.detail
        lines.append(f"- `{r.key}` ({r.status}){': ' + reason if reason else ''}")
    if not not_ok:
        lines.append("None.")
    lines += ["", "## Violations", ""]
    lines += [f"- {e}" for e in report.errors] or ["None."]
    return "\n".join(lines) + "\n"


def render_deferred(deferred_cfg: dict[str, dict[str, Any]]) -> str:
    lines = ["# Deferred items (generated)", "",
             "Generated by `tools/check_contract.py` from `config/deferred.yaml`. Foundation design and checks are",
             "halted (CLAUDE.md decision D18); these template references render as `[[DEFERRED: foundation]]`.", "",
             "| Key | Reason |", "|---|---|"]
    for key in sorted(deferred_cfg):
        lines.append(f"| `{key}` | {deferred_cfg[key].get('reason', '')} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-write", action="store_true", help="check only, do not write docs")
    args = parser.parse_args()
    refs = template_references()
    deferred_cfg = load_deferred(DEFERRED_CFG)
    builder = build_sample_context()
    # First evaluate without the listing check so the generated section can be written from it.
    report = evaluate(builder, refs, deferred_cfg, None)
    if not args.no_write:
        write_needs_decision(report)
        (ROOT / "docs" / "contract_report.md").write_text(render_contract_report(report, refs), encoding="utf-8")
        (ROOT / "docs" / "deferred.md").write_text(render_deferred(deferred_cfg), encoding="utf-8")
    report = evaluate(builder, refs, deferred_cfg, NEEDS_DECISION.read_text(encoding="utf-8"))
    totals = Counter(r.status for r in report.results)
    print(f"references: {len(report.results)}; " + ", ".join(f"{k}: {v}" for k, v in sorted(totals.items())))
    for e in report.errors[:60]:
        print(f"VIOLATION: {e}")
    if len(report.errors) > 60:
        print(f"... {len(report.errors) - 60} more")
    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
