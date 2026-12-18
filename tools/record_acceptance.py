"""TASKS T14: final acceptance, run on a fresh clone of the pushed branch.

Clones the branch into a temp folder, installs requirements.txt and runs every T14 check there:
pytest (skip reasons listed), the contract check, the structural and the PDF format round-trip,
`main.py all --project sample`, the hard-coding scan, the tracked-file scan, the decision log and BLOCKERS.md.
Writes docs/acceptance_fresh_clone.txt (raw output of every command) and docs/acceptance_report.md (one line per
criterion, generated from that output). Run it after pushing.

Usage: python tools/record_acceptance.py [--branch autonomous-run]
       python tools/record_acceptance.py --scan-only     # hard-coding and tracked-file scans of this working tree
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.record_fresh_clone_pytest import _force_remove, run  # noqa: E402

# --------------------------------------------------------------------------------------------- hard-coding scan
# Code that runs for a project (main.py all and the scripts it calls). Tools that build the template from the
# sample or compare with it are about the sample by design and are not scanned.
PROJECT_CODE = ["main.py", "qa.py", "src", "nbc105_drift.py", "make_sls_e2k.py", "generate_sls_drift_report.py",
                "etabs_extract_tables.py", "etabs_extract_sls_drifts.py", "etabs_open_sls_model.py",
                "validate_extraction.py", "scwb_critical_joint.py"]
# Sample identity and sample results (CLAUDE.md section 7). Words match inside strings; numbers match a number
# token or a whole number inside a string.
SAMPLE_WORDS = ["Chatra", "Ramtel", "Ramel", "Damak", "EQX-ULS", "EQY-ULS", "EQX-SLS", "EQY-SLS"]
SAMPLE_NUMBERS = ["240.02", "0.1458", "1646.23", "167.87", "0.508", "0.407", "0.602", "0.531", "9.525", "3175",
                  "355", "430"]
# A match that is correct by design, with the reason (the sample report is the format reference, CLAUDE.md 1).
EXPECTED = {("src/format_check.py", "Chatra"): "path of the format reference Chatra Bahadur Ramtel.docx",
            ("src/format_check.py", "Ramtel"): "path of the format reference Chatra Bahadur Ramtel.docx"}


def _docstring_lines(tree: ast.AST) -> set[int]:
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                lines.update(range(first.lineno, first.end_lineno + 1))
    return lines


def scan_file(path: Path, rel: str) -> list[dict]:
    """Sample literals in code tokens of one file (comments and docstrings are text, not values)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    doc_lines = _docstring_lines(ast.parse(text))
    words = re.compile("|".join(re.escape(w) for w in SAMPLE_WORDS))
    numbers = re.compile(r"(?<![\d.])(" + "|".join(re.escape(n) for n in SAMPLE_NUMBERS) + r")(?!\d|\.\d)")
    found = []
    string_kinds = {tokenize.STRING} | {getattr(tokenize, k) for k in ("FSTRING_MIDDLE", "TSTRING_MIDDLE")
                                        if hasattr(tokenize, k)}
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type == tokenize.COMMENT or tok.start[0] in doc_lines:
            continue
        hits = []
        if tok.type in string_kinds:
            hits = words.findall(tok.string) + numbers.findall(tok.string)
        elif tok.type == tokenize.NUMBER and tok.string in SAMPLE_NUMBERS:
            hits = [tok.string]
        for h in hits:
            found.append({"file": rel, "line": tok.start[0], "literal": h,
                          "expected": EXPECTED.get((rel, h)), "code": text.splitlines()[tok.start[0] - 1].strip()})
    return found


def scan_hardcoding(root: Path) -> list[dict]:
    out = []
    for item in PROJECT_CODE:
        p = root / item
        files = sorted(p.rglob("*.py")) if p.is_dir() else [p]
        for f in files:
            if f.exists():
                out += scan_file(f, f.relative_to(root).as_posix())
    return out


FORBIDDEN = re.compile(r"(\.K_|\.Y0|\.msh$|\.LOG$|\.\$et$|(^|/)~\$|^build/|__pycache__|\.EDB$|\.ebk$|\.pyc$)",
                       re.IGNORECASE)


def scan_tracked(root: Path) -> list[str]:
    files = run(["git", "ls-files"], root).stdout.splitlines()
    return [f for f in files if FORBIDDEN.search(f)]


# ------------------------------------------------------------------------------------------------ log checks
def decision_flags(root: Path) -> tuple[int, list[str], list[str]]:
    """Decision lines, the ones without a yes/no review flag, and the ones flagged yes."""
    lines = [l for l in (root / "docs" / "decisions_taken.md").read_text(encoding="utf-8").splitlines()
             if l.startswith("- 20") and l.count("|") >= 3]
    flag = lambda l: l.rstrip().rstrip("|").rsplit("|", 1)[-1].replace("*", "").strip().lower()  # noqa: E731
    missing = [l[:90] for l in lines if not re.match(r"(yes|no)\b", flag(l))]
    yes = [l for l in lines if flag(l).startswith("yes")]
    return len(lines), missing, yes


def blockers(root: Path) -> list[str]:
    text = (root / "docs" / "BLOCKERS.md").read_text(encoding="utf-8")
    return [l for l in text.splitlines() if l.startswith(("- ", "| ", "## ")) and not l.startswith("| ---")]


def skipped_tasks(root: Path) -> list[str]:
    rows = (root / "docs" / "PROGRESS.md").read_text(encoding="utf-8").splitlines()
    return [m.group(1) for r in rows if (m := re.match(r"\| (T\d+) [^|]*\| SKIPPED", r))]


def unresolved_owner_items(clone: Path, skipped: list[str]) -> list[tuple[str, str, bool]]:
    """(key, reason, owner decision?) for every UNRESOLVED template reference of the sample build."""
    sys.path.insert(0, str(clone))
    ctx = json.loads((clone / "build" / "sample" / "context" / "context.json").read_text(encoding="utf-8"))
    reasons = {}
    for line in (clone / "build" / "sample" / "context" / "unresolved.md").read_text(encoding="utf-8").splitlines():
        m = re.match(r"- UNRESOLVED: ([\w.]+): (.*)", line)
        if m:
            reasons[m.group(1)] = m.group(2)
    keys = json.loads(run([sys.executable, "-c",
                           "import json,sys; from src import build_report as br; "
                           "ctx=json.load(open(sys.argv[1],encoding='utf-8')); "
                           "print(json.dumps(br.contract_status(ctx)['UNRESOLVED']))",
                           str(clone / "build" / "sample" / "context" / "context.json")], clone).stdout)
    del ctx
    out = []
    for k in keys:
        reason = reasons.get(k, "")
        # an owner decision: the reason names a task the owner skipped, or cites a recorded owner decision
        # ("owner decision T7 ..." in docs/decisions_taken.md, e.g. the sample fixtures are never re-extracted)
        owner = any(re.search(rf"TASKS {t}\b", reason) for t in skipped) or bool(re.search(r"owner decision T\d+\b", reason))
        out.append((k, reason, owner))
    return out


# ----------------------------------------------------------------------------------------------------- main
def _cmd(clone: Path, raw: list[str], title: str, command: list[str]) -> subprocess.CompletedProcess[str]:
    res = run(command, clone)
    raw += [f"## {title}", f"$ {' '.join(command[1:] if command[0] == sys.executable else command)}",
            f"exit code: {res.returncode}", res.stdout.rstrip(), ""]
    print(f"{title}: exit {res.returncode}", flush=True)
    return res


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--branch", default="autonomous-run")
    parser.add_argument("--scan-only", action="store_true")
    args = parser.parse_args()
    if args.scan_only:
        hits = scan_hardcoding(ROOT)
        for h in hits:
            print(f"{h['file']}:{h['line']}: {h['literal']} {'(expected: ' + h['expected'] + ')' if h['expected'] else ''}"
                  f"  {h['code'][:100]}")
        print("tracked forbidden:", scan_tracked(ROOT))
        return 1 if any(not h["expected"] for h in hits) or scan_tracked(ROOT) else 0

    remote = run(["git", "config", "--get", "remote.origin.url"], ROOT).stdout.strip()
    tmp = Path(tempfile.mkdtemp(prefix="structural-report-accept-"))
    raw: list[str] = []
    try:
        clone = tmp / "repo"
        res = run(["git", "clone", "--quiet", "--depth", "1", "--single-branch", "--branch", args.branch, remote, str(clone)])
        if res.returncode:
            raise SystemExit(f"error: clone failed:\n{res.stdout}")
        commit = run(["git", "rev-parse", "HEAD"], clone).stdout.strip()
        _cmd(clone, raw, "pip install", [sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"])
        tests = _cmd(clone, raw, "pytest", [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider"])
        contract = _cmd(clone, raw, "contract", [sys.executable, "tools/check_contract.py"])
        structural = _cmd(clone, raw, "structural round-trip", [sys.executable, "tools/roundtrip.py", "--structural"])
        fmt = _cmd(clone, raw, "format round-trip (PDF)", [sys.executable, "tools/roundtrip.py", "--format-pdf"])
        everything = _cmd(clone, raw, "main.py all --project sample",
                          [sys.executable, "main.py", "all", "--project", "sample", "--no-prompt"])
        build = clone / "build" / "sample"
        outputs = {n: (build / n).exists() for n in ("sample_Structural_Report.pdf", "qa_report.html")}
        hits = scan_hardcoding(clone)
        tracked = scan_tracked(clone)
        n_dec, no_flag, review = decision_flags(clone)
        block = blockers(clone)
        skipped = skipped_tasks(clone)
        unresolved = unresolved_owner_items(clone, skipped)
        qa = json.loads((build / "qa_report.json").read_text(encoding="utf-8")) if (build / "qa_report.json").exists() else {}
        fmt_doc = (clone / "docs" / "format_comparison.md").exists()
        # keep the documents generated in the clone
        for name in ("format_comparison.md", "roundtrip_structure.md", "contract_report.md"):
            if (clone / "docs" / name).exists():
                shutil.copy2(clone / "docs" / name, ROOT / "docs" / name)
    finally:
        shutil.rmtree(tmp, onexc=_force_remove)

    tail = tests.stdout.strip().splitlines()[-1] if tests.stdout.strip() else ""
    failed = re.search(r"(\d+) (failed|error)", tail)
    skip_lines = [l for l in tests.stdout.splitlines() if l.startswith("SKIPPED")]
    bad_skips = [l for l in skip_lines if "etabs" not in l.lower()]
    contract_line = next((l for l in contract.stdout.splitlines() if l.lower().startswith("references")), "")
    counts = {k: sum(c["status"] == k for c in qa.get("checks", [])) for k in ("red", "amber", "green")}
    crit = [
        ("pytest on the fresh clone: 0 failures, only etabs-marked skips",
         tests.returncode == 0 and not failed and not bad_skips,
         f"{tail}; skips: {len(skip_lines)} ({len(bad_skips)} not etabs-marked)"),
        ("contract: only owner-decision items UNRESOLVED",
         contract.returncode == 0 and all(o for _, _, o in unresolved),
         f"{contract_line}; UNRESOLVED owner-decision {sum(o for _, _, o in unresolved)} / {len(unresolved)}"),
        ("structural round-trip: 0 unexpected differences", structural.returncode == 0,
         structural.stdout.strip().splitlines()[-1] if structural.stdout.strip() else ""),
        ("format comparison generated (docs/format_comparison.md)", fmt.returncode == 0 and fmt_doc,
         fmt.stdout.strip().splitlines()[-1] if fmt.stdout.strip() else ""),
        ("main.py all --project sample produces the PDF and qa_report.html", all(outputs.values()),
         f"exit {everything.returncode}; " +
         ", ".join(f"{k}: {'yes' if v else 'NO'}" for k, v in outputs.items())),
        ("no sample-specific hard-coding in project code", not [h for h in hits if not h["expected"]],
         f"{len(hits)} sample literal(s) in code tokens, {sum(1 for h in hits if h['expected'])} expected by design"),
        ("no committed solver / lock files / build/", not tracked, ", ".join(tracked) or "none tracked"),
        ("decision log flags every decision; BLOCKERS.md empty", not no_flag and not block,
         f"{n_dec} decisions, {len(no_flag)} without a flag, {len(review)} need engineer review; "
         f"BLOCKERS entries: {len(block)}"),
    ]
    raw_head = [f"commit: {commit}", f"branch: {args.branch}",
                f"date_utc: {dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}", f"remote: {remote}",
                f"python: {sys.version.splitlines()[0]}", ""]
    (ROOT / "docs" / "acceptance_fresh_clone.txt").write_text("\n".join(raw_head + raw), encoding="utf-8")

    md = ["# Final acceptance (TASKS T14)", "",
          f"Generated by `tools/record_acceptance.py` on a fresh clone of `{args.branch}` at commit `{commit[:7]}` "
          f"({raw_head[2][10:]}). Raw output of every command: `docs/acceptance_fresh_clone.txt`.", "",
          "| # | Criterion | Result | Evidence |", "|---|---|---|---|"]
    md += [f"| {i} | {c} | {'PASS' if ok else 'FAIL'} | {ev} |" for i, (c, ok, ev) in enumerate(crit, 1)]
    md += ["", "## Hard-coding scan", "",
           f"Scanned: {', '.join(PROJECT_CODE)}. Code tokens only (comments and docstrings are text).", ""]
    md += [f"- `{h['file']}:{h['line']}` `{h['literal']}`: " + (f"expected ({h['expected']})" if h["expected"] else
                                                                 f"**not expected**: `{h['code'][:100]}`") for h in hits] or ["- none"]
    md += ["", "## UNRESOLVED keys of the sample", "", "| Key | Owner decision | Reason |", "|---|---|---|"]
    md += [f"| `{k}` | {'yes' if o else 'NO'} | {r} |" for k, r, o in unresolved]
    md += ["", f"Owner-skipped tasks (docs/PROGRESS.md): {', '.join(skipped) or 'none'}.", "",
           "## QA summary of the sample build", "",
           f"Overall: {qa.get('overall', 'not produced')}; " + ", ".join(f"{k} {v}" for k, v in counts.items()), ""]
    md += [f"- red: {c['section']} {c['name']}: {c['value'][:160]}" for c in qa.get("checks", []) if c["status"] == "red"]
    md += ["", "## Items that need engineer review", ""]
    md += [f"- {c['name']}: {c['value'][:200]}" for c in qa.get("checks", []) if c["section"] == "f"]
    (ROOT / "docs" / "acceptance_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"commit {commit[:7]}: " + "; ".join(f"{i} {'PASS' if ok else 'FAIL'}" for i, (_, ok, _) in enumerate(crit, 1)))
    return 0 if all(ok for _, ok, _ in crit) else 1


if __name__ == "__main__":
    raise SystemExit(main())
