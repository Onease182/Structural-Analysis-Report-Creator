#!/usr/bin/env python3
"""Re-extract a project from its ETABS model and compare with the committed fixtures (TASKS T9).

    python tools/reextract.py --project sample_reextract --extract   # needs ETABS 19; writes projects/<NAME>/...
    python tools/reextract.py --project sample_reextract --compare   # no ETABS; writes docs/reextraction_check.md

--extract starts its OWN ETABS 19 instance (it never attaches to an ETABS the user has open), imports a temp copy of
the project's `model.uls_e2k`, runs the ULS extraction (analysis + concrete design), generates the SLS .e2k with
make_sls_e2k.py, opens it in the same instance and runs the SLS extraction, then closes the instance. ETABS
processes that appeared during the run and are still alive afterwards are stopped by PID (only those).
The model .e2k files and inputs/Project_Input.xlsx are copied into the project folder so that
`python -m src.build_report --project <NAME>` builds it like the sample.

--compare reads the committed fixtures (tables/, sls_tables/) and the re-extracted package and reports, per file and
column, differences above 1e-6 (numbers) or any text difference, header changes and row-count changes.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import etabs_common as ec  # noqa: E402
from src import project_config as pc  # noqa: E402

TOL = 1e-6
DOC = ROOT / "docs" / "reextraction_check.md"
PACKAGES = {"uls": ("tables", "tables", "extraction_manifest.json"),
            "sls": ("sls_tables", "sls_tables", "sls_extraction_manifest.json")}


def etabs_pids() -> set[int]:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq ETABS.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, check=True).stdout
    return {int(line.split(",")[1].strip('"')) for line in out.splitlines() if line.startswith('"ETABS')}


def start_own_etabs():
    import comtypes.client
    helper = comtypes.client.CreateObject("ETABSv1.Helper")
    import comtypes.gen.ETABSv1 as v1
    helper = helper.QueryInterface(v1.cHelper)
    etabs = helper.CreateObjectProgID(ec.ETABS_PROGID)
    etabs.ApplicationStart()
    return etabs


def _ok(ret, what: str) -> None:
    code = ret[-1] if isinstance(ret, (tuple, list)) else ret
    if code not in (0, None):
        raise RuntimeError(f"ETABS {what} returned {code}")


def extract(name: str, copy_workbook: bool = True) -> dict:
    import etabs_extract_sls_drifts as sls_x
    import etabs_extract_tables as uls_x
    import make_sls_e2k

    cfg = pc.load(name)
    source = cfg.model_e2k()
    if source is None or not source.exists():
        raise SystemExit(f"{pc.rel(cfg.path)}: model.uls_e2k is missing or not found")
    for folder in (cfg.tables_dir, cfg.sls_tables_dir):
        folder.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="sarc_etabs_"))
    uls_e2k = work / "uls" / source.name
    uls_e2k.parent.mkdir()
    shutil.copy2(source, uls_e2k)
    sls_e2k = work / "sls" / source.name.replace("_ULS", "_SLS")
    before = etabs_pids()
    etabs = None
    info: dict = {"source_e2k": pc.rel(source), "started": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
    try:
        etabs = start_own_etabs()
        model = etabs.SapModel
        info["etabs_version"] = ec.etabs_version(model)
        if not ec.check_version(info["etabs_version"]):
            raise SystemExit("stop: not ETABS 19 (D19); ask the owner")
        _ok(model.InitializeNewModel(), "InitializeNewModel")
        _ok(model.File.OpenFile(str(uls_e2k)), f"OpenFile {uls_e2k.name}")
        _ok(model.File.Save(str(uls_e2k.with_suffix(".EDB"))), "Save ULS EDB")
        uls_x.extract(model, cfg, interactive_cr=False)
        code = make_sls_e2k.main(["--project", name, "--uls", str(uls_e2k), "--out", str(sls_e2k)])
        if code != 0:
            raise RuntimeError(f"make_sls_e2k.py exit {code}")
        _ok(model.File.OpenFile(str(sls_e2k)), f"OpenFile {sls_e2k.name}")
        _ok(model.File.Save(str(sls_e2k.with_suffix(".EDB"))), "Save SLS EDB")
        code = sls_x.extract(model, sls_x.parse_args(["--project", name]))
        info["sls_extract_exit"] = code
    finally:
        if etabs is not None:
            try:
                etabs.ApplicationExit(False)
            except OSError as exc:
                print(f"[WARN] ApplicationExit: {exc}")
        etabs = None
        left = etabs_pids() - before
        for pid in left:   # only ETABS processes that this run started
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        info["etabs_pids_stopped"] = sorted(left)
    shutil.copy2(source, cfg.tables_dir / source.name)
    shutil.copy2(sls_e2k, cfg.sls_tables_dir / sls_e2k.name)
    if copy_workbook:  # the re-extraction check reuses the sample workbook; a real project keeps its own
        shutil.copy2(ROOT / "inputs" / "Project_Input.xlsx", cfg.project_dir / "Project_Input.xlsx")
    shutil.rmtree(work, ignore_errors=True)
    info["finished"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    (cfg.project_dir / "reextraction_run.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    return info


# ------------------------------------------------------------------------------------------------ compare
def _num(s: pd.Series) -> pd.Series | None:
    v = pd.to_numeric(s, errors="coerce")
    return v if v.notna().sum() == s.notna().sum() and s.notna().any() else None


def compare_file(ref: Path, new: Path) -> dict:
    out: dict = {"file": ref.name, "issues": [], "columns": []}
    if not new.exists():
        out["issues"].append("not produced by the re-extraction")
        return out
    a, b = pd.read_csv(ref), pd.read_csv(new)
    if list(a.columns) != list(b.columns):
        out["issues"].append(f"header differs: fixture {list(a.columns)} vs re-extracted {list(b.columns)}")
    if len(a) != len(b):
        out["issues"].append(f"row count differs: fixture {len(a)} vs re-extracted {len(b)}")
    n = min(len(a), len(b))
    for c in [c for c in a.columns if c in b.columns]:
        x, y = a[c].iloc[:n].reset_index(drop=True), b[c].iloc[:n].reset_index(drop=True)
        xn, yn = _num(x), _num(y)
        if xn is not None and yn is not None:
            d = (xn - yn).abs()
            both_nan = xn.isna() & yn.isna()
            bad = (d > TOL) | (xn.isna() ^ yn.isna())
            bad &= ~both_nan
            if bad.any():
                out["columns"].append({"column": c, "kind": "numeric", "rows_differing": int(bad.sum()),
                                       "max_abs_diff": float(d[bad].max()) if d[bad].notna().any() else None,
                                       "first_row": int(bad.idxmax())})
        else:
            xs, ys = x.astype(object).fillna("").astype(str).str.strip(), y.astype(object).fillna("").astype(str).str.strip()
            bad = xs != ys
            if bad.any():
                i = int(bad.idxmax())
                out["columns"].append({"column": c, "kind": "text", "rows_differing": int(bad.sum()),
                                       "example": f"row {i}: {xs[i]!r} vs {ys[i]!r}"})
    return out


def compare(name: str) -> list[dict]:
    cfg = pc.load(name)
    results = []
    for pkg, (fixture_dir, project_sub, _manifest) in PACKAGES.items():
        files = ec.contract()["packages"][pkg]["files"]
        for fname, spec in files.items():
            if spec.get("empty_in_sample"):
                continue
            ref = ROOT / fixture_dir / f"{fname}.csv"
            if not ref.exists():
                continue
            r = compare_file(ref, cfg.project_dir / project_sub / f"{fname}.csv")
            r["package"] = pkg
            results.append(r)
    return results


def render(name: str, results: list[dict]) -> str:
    cfg = pc.load(name)
    run = cfg.project_dir / "reextraction_run.json"
    run_info = json.loads(run.read_text(encoding="utf-8")) if run.exists() else {}
    man = cfg.project_dir / "tables" / "extraction_manifest.json"
    manifest = json.loads(man.read_text(encoding="utf-8")) if man.exists() else {}
    differing = [r for r in results if r["issues"] or r["columns"]]
    lines = ["# Re-extraction check (generated)", "",
             f"Generated by `tools/reextract.py --compare` for project `{name}`: the committed fixtures (`tables/`, "
             f"`sls_tables/`) against `{pc.rel(cfg.project_dir)}/tables` and `{pc.rel(cfg.project_dir)}/sls_tables`. "
             f"Numbers differ when |a - b| > {TOL:g}; text when not identical; rows are compared in file order.", "",
             f"- Source model: `{run_info.get('source_e2k', 'not run')}` (imported into a temp folder by a new ETABS instance)",
             f"- ETABS version of the re-extraction: {run_info.get('etabs_version', 'not run')}",
             f"- Run: {run_info.get('started', '-')} to {run_info.get('finished', '-')}",
             f"- Centres of rigidity: {manifest.get('centres_of_rigidity', 'not recorded')}",
             f"- Files compared: {len(results)}; files with differences: {len(differing)}", "",
             "| Package | File | Result |", "|---|---|---|"]
    for r in results:
        n = len(r["issues"]) + len(r["columns"])
        lines.append(f"| {r['package'].upper()} | `{r['file']}` | {'identical within tolerance' if n == 0 else f'{n} difference(s)'} |")
    for r in differing:
        lines += ["", f"## {r['package'].upper()} `{r['file']}`", ""]
        lines += [f"- {i}" for i in r["issues"]]
        if r["columns"]:
            lines += ["", "| Column | Kind | Rows differing | Max abs diff / example |", "|---|---|---:|---|"]
            for c in r["columns"]:
                detail = f"{c['max_abs_diff']:.3g} (first at row {c['first_row']})" if c["kind"] == "numeric" and c.get("max_abs_diff") is not None \
                    else c.get("example", "one side blank")
                lines.append(f"| {c['column']} | {c['kind']} | {c['rows_differing']} | {detail} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project", required=True)
    p.add_argument("--extract", action="store_true")
    p.add_argument("--compare", action="store_true")
    a = p.parse_args()
    if not (a.extract or a.compare):
        p.error("give --extract and/or --compare")
    if a.extract:
        print(json.dumps(extract(a.project), indent=2))
    if a.compare:
        results = compare(a.project)
        DOC.write_text(render(a.project, results), encoding="utf-8")
        n = sum(1 for r in results if r["issues"] or r["columns"])
        print(f"wrote {pc.rel(DOC)}: {len(results)} files, {n} with differences")
    return 0


if __name__ == "__main__":
    sys.exit(main())
