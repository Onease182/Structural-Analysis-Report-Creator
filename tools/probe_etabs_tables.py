"""Read ETABS 19 database tables the fixtures do not have, from a model, in an ETABS instance this script starts.

Used to pin the exact fields of a table before it is added to the extraction contract (never guess a column,
CLAUDE.md section 5). The model is a temporary copy; the ETABS this script starts is closed at the end, and no other
ETABS process is touched.

Usage: python tools/probe_etabs_tables.py --e2k "tables/Chatra Bahadur Ramel_ULS.e2k"
           --table "Area Load Assignments - Uniform" --table "Frame Loads Assignments - Distributed" --out <folder>
Writes <folder>/probe.json (ETABS version, table name, fields, record count) and one CSV per table.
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import etabs_common as ec  # noqa: E402
from tools.reextract import _ok, etabs_pids, start_own_etabs  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--e2k", required=True, type=Path)
    ap.add_argument("--table", action="append", required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--analyse", action="store_true", help="run the analysis first (result tables need it)")
    ap.add_argument("--cases-only", action="store_true",
                    help="show only the model's load cases (no patterns, no combinations), as the T15 export does")
    a = ap.parse_args(argv)
    import etabs_extract_tables as uls_x
    work = Path(tempfile.mkdtemp(prefix="sarc_probe_"))
    model_copy = work / a.e2k.name
    shutil.copy2(a.e2k, model_copy)
    a.out.mkdir(parents=True, exist_ok=True)
    before = etabs_pids()
    etabs = None
    info: dict = {"source_e2k": a.e2k.as_posix(), "date": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                  "tables": {}}
    try:
        etabs = start_own_etabs()
        model = etabs.SapModel
        info["etabs_version"] = ec.etabs_version(model)
        if not ec.check_version(info["etabs_version"]):
            raise SystemExit("stop: not ETABS 19 (D19)")
        _ok(model.InitializeNewModel(), "InitializeNewModel")
        _ok(model.File.OpenFile(str(model_copy)), f"OpenFile {model_copy.name}")
        _ok(model.SetPresentUnits(uls_x.UNITS_ENUM), "SetPresentUnits kN-m-C")  # same units as the extraction
        info["units"] = "kN-m-C"
        if a.analyse:
            # an imported .e2k must be saved as an .EDB in the temp folder before ETABS will analyse it
            _ok(model.File.Save(str(model_copy.with_suffix(".EDB"))), "Save EDB (temp copy)")
            _ok(model.Analyze.RunAnalysis(), "RunAnalysis")
            info["analysed"] = True
        db = model.DatabaseTables
        available = uls_x.available_tables(db)
        uls_x.select_all_outputs(model)
        if a.cases_only:
            info["selection"] = uls_x.select_only_cases(model, list(model.LoadCases.GetNameList()[1] or []))
        for name in a.table:
            if name not in available:
                raise SystemExit(f"'{name}' is not offered by this ETABS; similar: "
                                 f"{[n for n in available if name.split(' - ')[0].lower() in n.lower()]}")
            df = uls_x.fetch(db, available[name])
            fields = list(df.columns) if df is not None else None
            info["tables"][name] = {"table_key": available[name], "fields": fields,
                                    "records": 0 if df is None else len(df)}
            if df is not None:
                df.to_csv(a.out / (name.replace(" - ", "_").replace(" ", "_") + ".csv"), index=False)
    finally:
        if etabs is not None:
            try:
                etabs.ApplicationExit(False)
            except OSError as exc:
                print(f"[WARN] ApplicationExit: {exc}")
        left = etabs_pids() - before
        for pid in left:  # only ETABS processes this run started
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        info["etabs_pids_stopped"] = sorted(left)
        shutil.rmtree(work, ignore_errors=True)
    (a.out / "probe.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
