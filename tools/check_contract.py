"""Validate the DOCX template against a real ContextBuilder context."""
from __future__ import annotations

import argparse
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path
from zipfile import ZipFile
from xml.sax.saxutils import unescape
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DEFAULT_TEMPLATE = ROOT / "templates" / "master_template.docx"
DEFAULT_DECISIONS = ROOT / "docs" / "needs_my_decision.md"

REF_RE = re.compile(r"\{\{\s*([^}]+?)\s*\}\}")
LOOP_RE = re.compile(r"\{%tr\s+for\s+(\w+)\s+in\s+([^%]+?)%\}")
IF_RE = re.compile(r"\{%p\s+if\s+([^%]+?)%\}")


def template_text(path: Path) -> str:
    with ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    return unescape(re.sub(r"<[^>]+>", "", xml))


def extract_contract(path: Path = DEFAULT_TEMPLATE) -> dict[str, Any]:
    text = template_text(path)
    refs = [x.strip() for x in REF_RE.findall(text)]
    loops = [{"variable": var, "path": path.strip()} for var, path in LOOP_RE.findall(text)]
    conditionals = [x.strip() for x in IF_RE.findall(text)]
    loop_vars = {item["variable"] for item in loops}
    context_refs = sorted({r for r in refs if not any(r == v or r.startswith(v + ".") for v in loop_vars)})
    return {
        "references": context_refs,
        "all_references": refs,
        "loops": loops,
        "conditionals": sorted(set(conditionals)),
    }


def nested_get(context: dict[str, Any], key: str) -> Any:
    value: Any = context
    for part in key.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and (not value.strip() or "UNRESOLVED" in value))


def decision_keys(path: Path = DEFAULT_DECISIONS) -> set[str]:
    if not path.exists():
        return set()
    keys: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        keys.update(re.findall(r"`([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)`", line))
    return keys


def validate_context(contract: dict[str, Any], context: dict[str, Any], decisions: set[str] | None = None) -> list[dict[str, str]]:
    decisions = decisions or set()
    issues: list[dict[str, str]] = []
    for ref in contract["references"]:
        value = nested_get(context, ref)
        if is_empty(value):
            kind = "owner-decision" if ref in decisions else ("unresolved" if value is not None else "missing")
            issues.append({"reference": ref, "kind": kind, "reason": f"value is {value!r}"})
    for loop in contract["loops"]:
        value = nested_get(context, loop["path"])
        if not isinstance(value, list) or not value:
            issues.append({"reference": loop["path"], "kind": "empty-loop", "reason": "loop path is missing or has zero data rows"})
    return issues


def build_real_context(root: Path = ROOT) -> tuple[dict[str, Any], list[str]]:
    from src.context_builder import ContextBuilder

    with tempfile.TemporaryDirectory(prefix="contract-context-") as tmp:
        builder = ContextBuilder()
        context = builder.build(
            root / "tables", root / "sls_tables",
            root / "tables" / "Chatra Bahadur Ramel_ULS.e2k",
            root / "inputs" / "Project_Input.xlsx",
            Path(tmp),
        )
        return context, list(builder.unresolved)


def write_report(contract: dict[str, Any], issues: list[dict[str, str]], unresolved: list[str], output: Path) -> None:
    sections = Counter()
    for issue in issues:
        sections[issue["reference"].split(".", 1)[0]] += 1
    total = len(contract["references"]) + len(contract["loops"])
    satisfied = total - len(issues)
    lines = [
        "# Contract Report (generated)", "",
        f"References: {total}", f"Satisfied: {satisfied}", f"Unresolved: {len(issues)}", "",
        "## Issues by section", "",
        "| Section | Issues |", "|---|---:|",
    ]
    lines += [f"| {section} | {count} |" for section, count in sorted(sections.items())] or ["| None | 0 |"]
    lines += ["", "## Missing, empty, unresolved, or empty-loop references", ""]
    if issues:
        lines += [f"- `{i['reference']}` ({i['kind']}): {i['reason']}" for i in issues]
    else:
        lines.append("None.")
    lines += ["", "## Context-builder unresolved reasons", ""]
    lines += [f"- {item}" for item in unresolved] or ["None."]
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "contract_report.md")
    args = parser.parse_args()
    contract = extract_contract(args.template)
    context, unresolved = build_real_context(ROOT)
    issues = validate_context(contract, context, decision_keys())
    write_report(contract, issues, unresolved, args.output)
    print(f"references={len(contract['references']) + len(contract['loops'])} satisfied={len(contract['references']) + len(contract['loops']) - len(issues)} unresolved={len(issues)}")
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
