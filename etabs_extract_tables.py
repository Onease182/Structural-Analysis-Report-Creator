"""
etabs_extract_tables.py
Pull the tables needed for the NBC 105:2025 report from the ETABS model that is
currently open, and save them to one Excel workbook (plus a CSV per table).

Run:   python etabs_extract_tables.py --project NAME
Needs: pip install comtypes pandas openpyxl

Case names and reaction combinations come from projects/NAME/config.yaml; output goes to projects/NAME/tables
(the committed fixtures tables/ and sls_tables/ are refused). Every database table is looked up by its exact
ETABS 19 name in config/etabs19_tables.yaml (generated from the ETABS 19.0.0 fixtures); a missing table or a field
difference stops the extraction with the list of what ETABS offers. The running ETABS version is recorded in the
manifest and anything other than 19.x is warned about loudly (D19).

ULS drift / displacement / torsion package (used by generate_sls_drift_report.py)
--------------------------------------------------------------------------------
Run this script FIRST with the ULS-stiffness model open (beams 0.35, columns 0.70, Table 3-1).
Besides the report tables it writes, for the project's ULS seismic cases only (unscaled, metres):
    04_Story_Drifts.csv                   ETABS Story Drifts
    31_Joint_Drifts.csv                   ETABS Joint Drifts (every joint, every step)
    32_Joint_Displacements.csv            ETABS Joint Displacements
    33_Story_Max_Avg_Displacements.csv    ETABS Story Max Over Avg Displacements (torsion)
    14_Joint_Coordinates.csv              joint X/Y/Z (API point names)
Then open the SLS model and run etabs_extract_sls_drifts.py --project NAME, then
    python generate_sls_drift_report.py --project NAME
"""

import os
import re
import sys
import json
from datetime import datetime
from pathlib import Path
import argparse

import pandas as pd

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src import etabs_common as ec  # noqa: E402
from src import project_config as pc  # noqa: E402

# ----------------------------------------------------------------------------
# Settings: set by configure() from projects/<NAME>/config.yaml (no constants for case names)
# ----------------------------------------------------------------------------
OUT_DIR = None            # projects/<NAME>/tables
E2K_DIR = None            # projects/<NAME>/e2k (never cleaned by these scripts)
UNITS_ENUM = 6                                  # 6 = kN-m-C (restored afterwards)
SEISMIC_CASES: list = []          # ULS ESM cases X, Y (ESM only: no response-spectrum cases)
ULS_CHECK_CASES: list = []        # the cases written to 31 / 32 / 33 (keeps the per-joint tables small)
BASE_REACTION_CASES: list = []
REACTION_COMBO_KEYWORDS: list = []
CASE_FILTER: dict = {}
PACKAGE = "uls"

RUN_ANALYSIS_IF_NEEDED = True        # run analysis if the model is not locked
RUN_DESIGN_IF_NEEDED = True          # run concrete design if design tables are empty
EXPORT_E2K = True                    # also write the model as an .e2k text file into E2K_DIR
# eFileTypeIO values to try, in order, until a valid .e2k comes out. The enum differs
# between ETABS releases, so every result is checked by reading the file header.
E2K_FILETYPE_CANDIDATES = [3, 2, 1]
# Last-resort strategy: File.Save(<path>.e2k). In some ETABS builds this writes the text model,
# but it is a "Save As": ETABS may switch its current file to the .e2k. The code detects that
# and re-saves the model under its original name, which overwrites your .EDB with the open
# model. Off by default - turn on only if you accept that.
E2K_TRY_SAVE_AS = False
USE_API_GEOMETRY_FALLBACK = True     # read joints/frames/areas through the ETABS API if the
                                     # connectivity tables are missing or unreadable

# Output files with an ETABS database table, in contract order (exact ETABS 19 names: config/etabs19_tables.yaml)
def contract_tables():
    files = ec.contract()["packages"][PACKAGE]["files"]
    return [name for name, spec in files.items() if spec.get("etabs_table")]


# tables fetched with the display selection narrowed to ULS_CHECK_CASES (huge otherwise)
NARROW_SELECTION_TABLES = {"31_Joint_Drifts", "32_Joint_Displacements", "33_Story_Max_Avg_Displacements"}



def configure(cfg):
    """Set the module settings from a project config."""
    global OUT_DIR, E2K_DIR, SEISMIC_CASES, ULS_CHECK_CASES, BASE_REACTION_CASES, REACTION_COMBO_KEYWORDS, CASE_FILTER
    OUT_DIR = str(cfg.tables_dir)
    E2K_DIR = str(cfg.e2k_dir)
    SEISMIC_CASES = [cfg.uls_cases["X"], cfg.uls_cases["Y"]]
    ULS_CHECK_CASES = list(SEISMIC_CASES)
    BASE_REACTION_CASES = SEISMIC_CASES + [str(c) for c in cfg.get("cases.base_reaction_extra")]
    REACTION_COMBO_KEYWORDS = [str(c) for c in cfg.get("cases.reaction_combo_keywords")]
    # which tables get filtered by case name, and how
    CASE_FILTER = {
        "03_Base_Reactions": ("exact", BASE_REACTION_CASES),
        "04_Story_Drifts":   ("exact", SEISMIC_CASES),
        "05_Story_Forces":   ("exact", SEISMIC_CASES),
        "11_Joint_Reactions": ("contains", REACTION_COMBO_KEYWORDS),
        "31_Joint_Drifts":   ("exact", ULS_CHECK_CASES),
        "32_Joint_Displacements": ("exact", ULS_CHECK_CASES),
        "33_Story_Max_Avg_Displacements": ("exact", ULS_CHECK_CASES),
    }


CASE_COLUMNS = ["OutputCase", "Case", "LoadCase", "Output Case", "Load Case"]


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def available_tables(db):
    """Return {table_name: table_key} for every table ETABS can show."""
    r = db.GetAvailableTables()
    # (NumberTables, TableKey[], TableName[], ImportType[], ret)
    keys, names = list(r[1]), list(r[2])
    return dict(zip(names, keys))


def save_available_table_diagnostic(name_to_key):
    """Save every table exposed by this ETABS installation for troubleshooting."""
    rows = [
        {"table_name": name, "table_key": key}
        for name, key in sorted(name_to_key.items(), key=lambda item: item[0].lower())
    ]
    pd.DataFrame(rows).to_csv(
        os.path.join(OUT_DIR, "available_tables.csv"), index=False
    )
    with open(os.path.join(OUT_DIR, "available_tables.txt"), "w", encoding="utf-8") as f:
        for row in rows:
            f.write(f"{row['table_name']}\t{row['table_key']}\n")


def select_all_outputs(model):
    db = model.DatabaseTables
    pats = model.LoadPatterns.GetNameList()[1]
    cases = model.LoadCases.GetNameList()[1]
    combos = model.RespCombo.GetNameList()[1]
    db.SetLoadPatternsSelectedForDisplay(list(pats))
    db.SetLoadCasesSelectedForDisplay(list(cases))
    db.SetLoadCombinationsSelectedForDisplay(list(combos))


def select_only_cases(model, wanted):
    """Show only the named load cases (no patterns, no combinations) in the database tables.
    Names are matched case-insensitively against the model; returns the exact names used."""
    db = model.DatabaseTables
    names = list(model.LoadCases.GetNameList()[1] or [])
    lower = {nk(n): n for n in names}
    use = [lower[nk(w)] for w in wanted if nk(w) in lower]
    db.SetLoadCasesSelectedForDisplay(use)
    for setter in (db.SetLoadPatternsSelectedForDisplay, db.SetLoadCombinationsSelectedForDisplay):
        try:
            setter([])
        except Exception:
            pass          # some builds reject an empty list; unwanted rows are filtered out later
    return use


def fetch(db, table_key):
    """Return a DataFrame for one table, or None if ETABS has no data for it."""
    r = db.GetTableForDisplayArray(table_key, [""], "All", 0, [], 0, [])
    # comtypes returns every ByRef argument, so the tuple ends with
    # (..., TableVersion, FieldsKeysIncluded[], NumberRecords, TableData[], ret).
    # Counting from the end keeps this correct whether or not FieldKeyList is echoed.
    ret = r[-1]
    _version, fields, nrec, data = r[-5], list(r[-4]), r[-3], list(r[-2])
    if ret != 0 or nrec == 0 or not fields:
        return None
    n = len(fields)
    rows = [data[i * n:(i + 1) * n] for i in range(nrec)]
    df = pd.DataFrame(rows, columns=fields)
    for c in df.columns:                      # numbers where possible, text otherwise
        try:
            df[c] = pd.to_numeric(df[c])
        except (ValueError, TypeError):
            pass
    return df


def nk(name):
    """Normalised case key: case-insensitive, spaces around dashes ignored ("EQY - ULS" == "EQY-ULS")."""
    return re.sub(r"\s*-\s*", "-", re.sub(r"\s+", " ", str(name).strip().lower()))


def filter_cases(df, mode, wanted):
    col = next((c for c in CASE_COLUMNS if c in df.columns), None)
    if col is None:
        return df, None
    s = df[col].astype(str).map(nk)
    w = [nk(x) for x in wanted]
    if mode == "exact":
        mask = s.isin(w)
    else:
        mask = s.apply(lambda v: any(x in v for x in w))
    return df[mask].reset_index(drop=True), sorted(df[col].astype(str).unique())


def _looks_like_e2k(path):
    """True if the file exists, is non-empty and starts like an ETABS .e2k text model."""
    if not (os.path.exists(path) and os.path.getsize(path) > 0):
        return False
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            head = f.read(20000).upper()
    except OSError:
        return False
    return "$ PROGRAM INFORMATION" in head or "$ CONTROLS" in head or "$ STORIES" in head


def _file_api_methods(model):
    """Public member names of model.File, recorded in the manifest so a failed export shows
    which calls this ETABS version really offers."""
    try:
        return sorted(n for n in dir(model.File) if not n.startswith("_"))
    except Exception:
        return []


def export_e2k(model, model_filename):
    """Export the open model to <E2K_DIR>/<model>.e2k and verify it is really an .e2k.

    The API export is written to a temporary name and only replaces <model>.e2k once it has been
    verified, so an .e2k that you placed in E2K_DIR yourself is never deleted by a failed export.

    Strategies, in order (each result is checked by reading the file header, because a wrong
    call can silently write another format under the .e2k name):
      1. File.ExportFile(path, FileType) for every type in E2K_FILETYPE_CANDIDATES
      2. any other File method whose name contains "export" or "e2k", called with (path,)
      3. File.Save(path) - only if E2K_TRY_SAVE_AS is True (see its comment)
    Returns a manifest dict; on failure it lists the File methods ETABS exposes.
    """
    os.makedirs(E2K_DIR, exist_ok=True)
    stem = os.path.splitext(os.path.basename(str(model_filename or "model")))[0] or "model"
    final = os.path.join(E2K_DIR, f"{stem}.e2k")
    path = os.path.join(E2K_DIR, f"{stem}__api_export.e2k")      # temporary name
    methods = _file_api_methods(model)
    attempts = []

    def drop_tmp():
        if os.path.exists(path):
            os.remove(path)

    def done(strategy):
        os.replace(path, final)                  # atomic: the verified export becomes <model>.e2k
        size = os.path.getsize(final)
        print(f"[E2K]     {final} ({size / 1024:.0f} KB, {strategy})")
        return {"status": "ok", "path": os.path.basename(final), "strategy": strategy,
                "size_bytes": size, "attempts": attempts}

    def try_call(label, fn):
        drop_tmp()
        try:
            ret = fn()
            ret = ret[-1] if isinstance(ret, (tuple, list)) else ret
        except Exception as exc:
            attempts.append({"call": label, "result": f"exception: {exc}"})
            drop_tmp()
            return False
        ok = ret in (0, None) and _looks_like_e2k(path)
        attempts.append({"call": label, "return_code": ret, "valid_e2k": ok})
        if not ok:
            drop_tmp()                    # do not leave a wrong-format file behind
        return ok

    # 1. documented call
    for ftype in E2K_FILETYPE_CANDIDATES:
        if try_call(f"File.ExportFile(path, {ftype})", lambda t=ftype: model.File.ExportFile(path, t)):
            return done(f"ExportFile type {ftype}")

    # 2. any other export-like method this ETABS build exposes
    for name in methods:
        low = name.lower()
        if name == "ExportFile" or not ("export" in low or "e2k" in low):
            continue
        if try_call(f"File.{name}(path)", lambda n=name: getattr(model.File, n)(path)):
            return done(f"File.{name}")

    # 3. Save-as fallback (opt-in)
    if E2K_TRY_SAVE_AS and "Save" in methods:
        before = str(model.GetModelFilename() or "")
        ok = try_call("File.Save(path.e2k)", lambda: model.File.Save(path))
        after = str(model.GetModelFilename() or "")
        if after and before and os.path.normcase(after) != os.path.normcase(before):
            try:
                model.File.Save(before)   # point ETABS back at the original model file
                attempts.append({"call": "restore File.Save(original)", "result": "done"})
            except Exception as exc:
                attempts.append({"call": "restore File.Save(original)", "result": f"exception: {exc}"})
        if ok:
            return done("File.Save as .e2k")

    if _looks_like_e2k(final):
        print(f"[E2K]     API export not available; keeping your existing {final}")
        return {"status": "kept_existing", "path": os.path.basename(final), "attempts": attempts}
    print("[E2K]     export failed - use File > Export > ETABS .e2k Text File manually "
          f"and save it into {E2K_DIR}.")
    print(f"[E2K]     File methods exposed by this ETABS: {methods or 'not readable'}")
    return {"status": "failed", "file_methods": methods, "attempts": attempts}

# ----------------------------------------------------------------------------
# Geometry package for the 3D figure (generate_etabs_figures.py)
#   14_Joint_Coordinates.csv  Joint, GlobalX, GlobalY, GlobalZ (+ Story/Label)
#   29_Frame_Members.csv      Frame, Type, JointI, JointJ, Story, Section, Width, Depth
#   30_Slab_Panels.csv        Area, Type, Story, Joint1 .. JointN
# ----------------------------------------------------------------------------
import re


def _norm(c):
    return re.sub(r"[^a-z0-9]", "", str(c).lower())


def _sid(v):
    """Stable string id: 12.0 -> '12', ' A1 ' -> 'A1', NaN -> ''."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _col(df, *names):
    """First column whose normalised name equals one of `names`."""
    m = {_norm(c): c for c in df.columns}
    for n in names:
        if _norm(n) in m:
            return m[_norm(n)]
    return None


def _end_col(df, *suffixes):
    """First column whose normalised name ends with a suffix; 'unique...' preferred."""
    cands = [c for c in df.columns if any(_norm(c).endswith(x) for x in suffixes)]
    cands.sort(key=lambda c: not _norm(c).startswith("unique"))
    return cands[0] if cands else None


def normalise_joints(df):
    if df is None:
        return None
    x, y, z = _col(df, "GlobalX", "X"), _col(df, "GlobalY", "Y"), _col(df, "GlobalZ", "Z")
    idc = _col(df, "UniqueName", "Joint", "Name", "Label")
    if None in (x, y, z, idc):
        return None
    out = pd.DataFrame({
        "Joint": df[idc].map(_sid),
        "GlobalX": pd.to_numeric(df[x], errors="coerce"),
        "GlobalY": pd.to_numeric(df[y], errors="coerce"),
        "GlobalZ": pd.to_numeric(df[z], errors="coerce"),
    })
    for extra in ("Story", "Label"):
        c = _col(df, extra)
        if c is not None:
            out[extra] = df[c].values
    return out.dropna(subset=["GlobalX", "GlobalY", "GlobalZ"]).drop_duplicates("Joint").reset_index(drop=True)


def frames_from_tables(results):
    rows = []
    for key, kind in (("15_Frame_Connectivity", "beam"), ("15b_Column_Connectivity", "column"),
                      ("15c_Brace_Connectivity", "brace")):
        df = results.get(key)
        if df is None:
            continue
        idc = _col(df, "UniqueName", "Name", "Frame", "Beam", "Column", "Brace", "Label")
        ci = _end_col(df, "pti", "jointi", "pointi")
        cj = _end_col(df, "ptj", "jointj", "pointj")
        if None in (idc, ci, cj):
            print(f"[WARN] {key}: cannot find frame id / I / J columns in {list(df.columns)}")
            continue
        stc = _col(df, "Story")
        for _, r in df.iterrows():
            rows.append({"Frame": _sid(r[idc]), "Type": kind, "JointI": _sid(r[ci]),
                         "JointJ": _sid(r[cj]), "Story": r[stc] if stc else ""})
    return pd.DataFrame(rows, columns=["Frame", "Type", "JointI", "JointJ", "Story"]) if rows else None


def areas_from_tables(results):
    rows = []
    for key, kind in (("16b_Floor_Connectivity", "floor"), ("16c_Wall_Connectivity", "wall")):
        df = results.get(key)
        if df is None:
            continue
        idc = _col(df, "UniqueName", "Name", "Floor", "Wall", "Label")
        pts = [c for c in df.columns if re.fullmatch(r"(unique)?(pt|point|joint)\d+", _norm(c))]
        pts.sort(key=lambda c: int(re.search(r"\d+", _norm(c)).group()))
        if idc is None or len(pts) < 3:
            print(f"[WARN] {key}: cannot find area id / point columns in {list(df.columns)}")
            continue
        stc = _col(df, "Story")
        for _, r in df.iterrows():
            p = [_sid(r[c]) for c in pts if _sid(r[c]) not in ("", "0")]
            if len(p) >= 3:
                rows.append({"Area": _sid(r[idc]), "Type": kind, "Story": r[stc] if stc else "",
                             **{f"Joint{i + 1}": v for i, v in enumerate(p)}})
    return pd.DataFrame(rows) if rows else None


def add_section_sizes(frames, results):
    """Add Section / Width / Depth to the frame table where the tables allow it."""
    frames["Section"], frames["Width"], frames["Depth"] = "", float("nan"), float("nan")
    asg = results.get("17_Frame_Assignments")
    if asg is None:
        return frames
    idc = _col(asg, "UniqueName", "Name", "Frame")
    sc = _col(asg, "AnalSect", "AnalysisSection", "Section", "DesignSect", "DesignSection")
    if idc is None or sc is None:
        return frames
    sec_of = {_sid(a): _sid(b) for a, b in zip(asg[idc], asg[sc])}
    dims = {}
    rect = results.get("22b_Frame_Sect_Rect")
    if rect is not None:
        n, t3, t2 = _col(rect, "Name"), _col(rect, "t3", "Depth"), _col(rect, "t2", "Width")
        if None not in (n, t3, t2):
            for a, d, w in zip(rect[n], rect[t3], rect[t2]):
                dims[_sid(a)] = (w, d)
    circ = results.get("22c_Frame_Sect_Circ")
    if circ is not None:
        n, dc = _col(circ, "Name"), _col(circ, "Diameter", "t3", "D")
        if None not in (n, dc):
            for a, d in zip(circ[n], circ[dc]):
                dims[_sid(a)] = (d, d)
    frames["Section"] = frames["Frame"].map(sec_of).fillna("")
    for i, sec in frames["Section"].items():
        if sec in dims:
            frames.loc[i, "Width"], frames.loc[i, "Depth"] = dims[sec]
    return frames


# --- ETABS API fallbacks (used only when the tables above are unavailable) ---
def api_joints(model):
    po = model.PointObj
    names = list(po.GetNameList()[1] or [])
    rows = []
    for n in names:
        r = po.GetCoordCartesian(n, 0.0, 0.0, 0.0)
        if r[-1] == 0:
            rows.append({"Joint": _sid(n), "GlobalX": r[0], "GlobalY": r[1], "GlobalZ": r[2]})
    return pd.DataFrame(rows) if rows else None


def api_frames(model, joints):
    fo = model.FrameObj
    names = list(fo.GetNameList()[1] or [])
    xyz = joints.set_index("Joint")[["GlobalX", "GlobalY", "GlobalZ"]]
    rows = []
    for n in names:
        p = fo.GetPoints(n, "", "")
        if p[-1] != 0:
            continue
        a, b = _sid(p[0]), _sid(p[1])
        if a not in xyz.index or b not in xyz.index:
            continue
        sec = fo.GetSection(n, "", "")
        pa, pb = xyz.loc[a], xyz.loc[b]
        horiz = ((pa.GlobalX - pb.GlobalX) ** 2 + (pa.GlobalY - pb.GlobalY) ** 2) ** .5
        kind = "column" if abs(pa.GlobalZ - pb.GlobalZ) > horiz else "beam"
        w = d = float("nan")
        try:
            rect = model.PropFrame.GetRectangle(sec[0], "", "", 0.0, 0.0, 0, "", "")
            if rect[-1] == 0:
                d, w = rect[2], rect[3]          # T3 = depth, T2 = width
        except Exception:
            pass
        rows.append({"Frame": _sid(n), "Type": kind, "JointI": a, "JointJ": b, "Story": "",
                     "Section": sec[0] if sec[-1] == 0 else "", "Width": w, "Depth": d})
    return pd.DataFrame(rows) if rows else None


def api_areas(model, joints):
    ao = model.AreaObj
    names = list(ao.GetNameList()[1] or [])
    known = set(joints["Joint"])
    z = joints.set_index("Joint")["GlobalZ"]
    rows = []
    for n in names:
        r = ao.GetPoints(n, 0, [])
        if r[-1] != 0:
            continue
        p = [_sid(x) for x in r[1]]
        if len(p) < 3 or not set(p) <= known:
            continue
        kind = "floor" if max(z[k] for k in p) - min(z[k] for k in p) < 1e-6 else "wall"
        rows.append({"Area": _sid(n), "Type": kind, "Story": "",
                     **{f"Joint{i + 1}": v for i, v in enumerate(p)}})
    return pd.DataFrame(rows) if rows else None


def refine_areas_with_api(model, areas):
    """Floor tables can truncate polygons; replace them with the full point list from the API."""
    ao, new = model.AreaObj, {}
    jcols = [c for c in areas.columns if c.startswith("Joint")]
    for i, name in areas["Area"].items():
        try:
            r = ao.GetPoints(name, 0, [])
        except Exception:
            break
        if r[-1] != 0:
            continue
        pts = [_sid(x) for x in r[1]]
        cur = [v for v in (_sid(areas.at[i, c]) for c in jcols) if v]
        if len(pts) >= 3 and pts != cur:
            new[i] = pts
    if not new:
        return areas, 0
    for k in range(1, max(len(p) for p in new.values()) + 1):   # add every column first
        if f"Joint{k}" not in areas.columns:
            areas[f"Joint{k}"] = ""
    jcols = [c for c in areas.columns if c.startswith("Joint")]
    for i, pts in new.items():
        for c in jcols:
            areas.at[i, c] = ""
        for k, p in enumerate(pts, start=1):
            areas.at[i, f"Joint{k}"] = p
    return areas, len(new)


def build_column_locations(model, results, manifest):
    """34_Column_Locations.csv: ETABS column label -> plan position (X, Y in m).

    generate_sls_drift_report.py matches these to the grid lines in 13_Grid_Definitions to name
    columns by grid ID (B5, A3, ...)."""
    frames, joints = results.get("29_Frame_Members"), results.get("14_Joint_Coordinates")
    if frames is None or joints is None or "Joint" not in joints.columns:
        print("[COLUMNS] no frame/joint geometry - 34_Column_Locations.csv not written")
        manifest["column_locations"] = {"status": "skipped"}
        return
    xyz = joints.set_index("Joint")
    rows = []
    for _, r in frames[frames["Type"] == "column"].iterrows():
        a = r["JointI"]
        if a not in xyz.index:
            continue
        label, story = "", ""
        try:
            res = model.FrameObj.GetLabelFromName(r["Frame"], "", "")
            if res[-1] == 0:
                label, story = res[0], res[1]
        except Exception:
            pass
        rows.append({"Label": label, "Story": story, "UniqueName": r["Frame"],
                     "X": float(xyz.at[a, "GlobalX"]), "Y": float(xyz.at[a, "GlobalY"])})
    if not rows:
        print("[COLUMNS] no columns found")
        manifest["column_locations"] = {"status": "empty"}
        return
    df = pd.DataFrame(rows)
    results["34_Column_Locations"] = df
    df.to_csv(os.path.join(OUT_DIR, "34_Column_Locations.csv"), index=False)
    unlabeled = int((df["Label"] == "").sum())
    print(f"[COLUMNS] {len(df)} columns located" + (f" ({unlabeled} without an ETABS label)" if unlabeled else ""))
    if "13_Grid_Definitions" not in results:
        print("[COLUMNS] WARNING 13_Grid_Definitions missing - columns cannot be named by grid ID")
    manifest["column_locations"] = {"status": "ok", "columns": int(len(df)), "unlabeled": unlabeled}


def build_geometry_package(model, results, manifest):
    """Write 14 / 29 / 30 so generate_etabs_figures.py can draw the extruded 3D view."""
    src = {}
    # The API point names are the ones the connectivity tables refer to, so they are
    # the source of truth.  The raw joint table can list extra rows with other ids.
    raw_joints = results.get("14_Joint_Coordinates")
    joints, src["joints"] = None, "api"
    if USE_API_GEOMETRY_FALLBACK:
        try:
            joints = api_joints(model)
        except Exception as exc:
            print(f"[GEOMETRY] API joint read failed: {exc}")
    if joints is None:
        joints = normalise_joints(raw_joints); src["joints"] = "table"
        if joints is None and raw_joints is not None:
            print(f"[GEOMETRY] joint table has no usable id/X/Y/Z columns: {list(raw_joints.columns)}")
    if joints is None:
        print("[GEOMETRY] no joint coordinates - 3D figure will not be possible")
        manifest["geometry_package"] = {"status": "failed", "reason": "no joints"}
        return
    results["14_Joint_Coordinates"] = joints

    frames = frames_from_tables(results)
    src["frames"] = "table"
    if frames is not None:
        frames = add_section_sizes(frames, results)
    elif USE_API_GEOMETRY_FALLBACK:
        frames = api_frames(model, joints); src["frames"] = "api"
    areas = areas_from_tables(results)
    src["areas"] = "table"
    if areas is not None and USE_API_GEOMETRY_FALLBACK:
        areas, n_fix = refine_areas_with_api(model, areas)
        if n_fix:
            src["areas"] = f"table (+{n_fix} polygons completed from API)"
    if areas is None and USE_API_GEOMETRY_FALLBACK:
        areas = api_areas(model, joints); src["areas"] = "api"

    # keep only members whose joints exist; classify beams/columns by geometry if needed
    known = set(joints["Joint"])
    if frames is not None:
        frames = frames[frames["JointI"].isin(known) & frames["JointJ"].isin(known)].reset_index(drop=True)
        xyz = joints.set_index("Joint")
        dz = (xyz.loc[frames["JointI"], "GlobalZ"].values - xyz.loc[frames["JointJ"], "GlobalZ"].values)
        dh = ((xyz.loc[frames["JointI"], "GlobalX"].values - xyz.loc[frames["JointJ"], "GlobalX"].values) ** 2 +
              (xyz.loc[frames["JointI"], "GlobalY"].values - xyz.loc[frames["JointJ"], "GlobalY"].values) ** 2) ** .5
        geo_kind = pd.Series(["column" if abs(a) > b else "beam" for a, b in zip(dz, dh)])
        frames["Type"] = frames["Type"].where(frames["Type"] == "brace", geo_kind)
        results["29_Frame_Members"] = frames
        frames.to_csv(os.path.join(OUT_DIR, "29_Frame_Members.csv"), index=False)
    if areas is not None:
        jc = [c for c in areas.columns if c.startswith("Joint")]
        areas = areas[areas[jc].apply(lambda r: all(v in known for v in r.dropna() if v != ""), axis=1)]
        results["30_Slab_Panels"] = areas.reset_index(drop=True)
        areas.to_csv(os.path.join(OUT_DIR, "30_Slab_Panels.csv"), index=False)
    joints.to_csv(os.path.join(OUT_DIR, "14_Joint_Coordinates.csv"), index=False)

    manifest["geometry_package"] = {
        "status": "ok", "sources": src,
        "joints": int(len(joints)),
        "frames": 0 if frames is None else int(len(frames)),
        "areas": 0 if areas is None else int(len(areas)),
        "sized_frames": 0 if frames is None else int(frames["Width"].notna().sum()),
    }
    print(f"[GEOMETRY] joints={len(joints)}  frames={0 if frames is None else len(frames)}  "
          f"areas={0 if areas is None else len(areas)}  source={src}")
    if frames is None:
        print("[GEOMETRY] WARNING no frame data - figures script will infer members from joints")


# ----------------------------------------------------------------------------
# Quick checks printed to the console
# ----------------------------------------------------------------------------
def modal_checks(periods, mass):
    print("\n--- MODAL CHECKS ---")
    if periods is not None and "Period" in periods.columns:
        p = periods.copy()
        print(f"Modes found: {len(p)}   T1 = {p['Period'].iloc[0]:.4f} s")
    if mass is not None:
        m = mass.copy()
        for i, row in m.iterrows():
            ux, uy, rz = row.get("UX", 0), row.get("UY", 0), row.get("RZ", 0)
            dom = max([("UX", ux), ("UY", uy), ("RZ", rz)], key=lambda t: t[1])[0]
            m.loc[i, "Dominant"] = {"UX": "Translation X", "UY": "Translation Y",
                                    "RZ": "Torsion"}[dom]
        cols = [c for c in ["Mode", "Period", "UX", "UY", "RZ", "SumUX", "SumUY",
                            "SumRZ", "Dominant"] if c in m.columns]
        print(m[cols].to_string(index=False))
        for s in ("SumUX", "SumUY"):
            if s in m.columns:
                hit = m[m[s] >= 0.90]
                msg = f"mode {int(hit['Mode'].iloc[0])}" if len(hit) else "NOT reached"
                print(f"90% check {s}: {msg}  (final = {m[s].iloc[-1]:.3f})")


def torsion_check(df):
    print("\n--- TORSION CHECK (max/avg and max/min) ---")
    if df is None or df.empty:
        print("no data")
        return
    cols = [c for c in df.columns]
    ratio_col = next((c for c in cols if c.lower() == "ratio"), None)
    if ratio_col:
        # ETABS 'Ratio' is Max/Avg.  Max/Min = Max / (2*Avg - Max)  =>  r/(2-r)
        r = pd.to_numeric(df[ratio_col], errors="coerce")
        df["Max/Min (derived)"] = r / (2 - r)
        worst = df.loc[df["Max/Min (derived)"].idxmax()]
        print(f"worst Max/Avg = {r.max():.3f}  ->  Max/Min = "
              f"{worst['Max/Min (derived)']:.3f}  "
              f"(limit 1.5 irregular, 2.5 not permitted)")
        print("note: Max/Min derived assuming Min = 2*Avg - Max (two-point avg).")


def uls_summary(results):
    """Console look at the ULS package (values are unscaled ETABS results; the report applies Rmu)."""
    print("\n--- ULS PACKAGE (unscaled) ---")
    sm = results.get("33_Story_Max_Avg_Displacements")
    cc = next((c for c in CASE_COLUMNS if sm is not None and c in sm.columns), None)
    if sm is not None and cc and "Maximum" in sm.columns:
        for case, g in sm.groupby(cc):
            mx = pd.to_numeric(g["Maximum"], errors="coerce").abs().max() * 1000
            print(f"{case}: max story displacement {mx:.4f} mm")
        torsion_check(sm.copy())
    else:
        print("33_Story_Max_Avg_Displacements not extracted: the report will compute torsion from table 32.")
    for key in ("31_Joint_Drifts", "32_Joint_Displacements"):
        print(f"{key}: {'ok, ' + str(len(results[key])) + ' rows' if key in results else 'NOT extracted'}")


# ----------------------------------------------------------------------------
def ensure_centres_of_rigidity(model, interactive=True):
    """XCR / YCR stay blank unless ETABS computed them during the analysis. ETABS 19 has no API method and no
    editable database table for that option (checked 2026-12-16), so ask the engineer to tick it, then read the
    table again before anything is extracted. interactive=False (automated runs) does not ask: it returns False
    and the manifest records that CR was not computed."""
    db = model.DatabaseTables
    while True:
        key, _ = ec.require_table(available_tables(db), PACKAGE, "09_Centers_Mass_Rigid")
        df = fetch(db, key)
        if df is not None and {"XCR", "YCR"}.issubset(df.columns) and \
                df[["XCR", "YCR"]].apply(pd.to_numeric, errors="coerce").notna().all().all():
            print("[OK]      centres of rigidity available")
            return True
        if not interactive:
            print("[WARN]    centres of rigidity not computed (automated run; ETABS 19 has no API switch for it)")
            return False
        print("\n[ACTION]  Centre of rigidity (XCR / YCR) is missing. In ETABS:\n"
              "          1. Unlock the model.\n"
              "          2. Analyze > Set Load Cases to Run > tick 'Calculate Diaphragm Centers of Rigidity' > Run Now.\n"
              "          3. Save. (CR is only reported for RIGID diaphragms.)")
        try:
            answer = input("          Press Enter when done, or type s to continue without CR: ")
        except EOFError:
            answer = "s"
        if answer.strip().lower() == "s":
            print("[WARN]    continuing without centres of rigidity")
            return False
        if not model.GetModelIsLocked():
            print("Running analysis...")
            model.Analyze.RunAnalysis()


def extract(model, cfg, interactive_cr=True):
    """Extract the ULS package of project cfg from the open, analysed-or-not ETABS model."""
    configure(cfg)
    os.makedirs(OUT_DIR, exist_ok=True)
    for stale in ("14_Joint_Coordinates.csv", "29_Frame_Members.csv", "30_Slab_Panels.csv", "34_Column_Locations.csv",
                  "31_Joint_Drifts.csv", "32_Joint_Displacements.csv", "33_Story_Max_Avg_Displacements.csv"):
        p = os.path.join(OUT_DIR, stale)          # never mix files from different runs
        if os.path.exists(p):
            os.remove(p)
    model_filename = model.GetModelFilename()
    print("Model:", model_filename)
    version = ec.etabs_version(model)
    version_ok = ec.check_version(version)
    print("ETABS version:", version)
    model_case_names = list(model.LoadCases.GetNameList()[1] or [])
    model_cases = {nk(c) for c in model_case_names}
    missing_uls = [c for c in ULS_CHECK_CASES if nk(c) not in model_cases]
    if missing_uls:
        raise SystemExit(f"ULS seismic case(s) {missing_uls} from {pc.rel(cfg.path)} are not in this model. "
                         f"Cases in the model: {model_case_names}")

    analysis_ran = False
    if not model.GetModelIsLocked() and RUN_ANALYSIS_IF_NEEDED:
        print("Model not analysed - running analysis...")
        model.Analyze.RunAnalysis()
        analysis_ran = True

    cr_available = ensure_centres_of_rigidity(model, interactive=interactive_cr)

    original_units = model.GetPresentUnits()
    model.SetPresentUnits(UNITS_ENUM)
    results = {}
    geometry_manifest = {}
    e2k_manifest = {"status": "disabled"}
    design_ran = False
    table_manifest = {}
    available_table_count = 0
    try:
        if EXPORT_E2K:
            try:
                e2k_manifest = export_e2k(model, model_filename)
            except Exception as exc:
                print(f"[E2K]     failed: {exc}")
                e2k_manifest = {"status": "failed", "reason": str(exc)}
        db = model.DatabaseTables
        select_all_outputs(model)
        name_to_key = available_tables(db)
        available_table_count = len(name_to_key)
        save_available_table_diagnostic(name_to_key)

        unexpected = ec.unexpected_tables(name_to_key, PACKAGE)
        if unexpected:
            raise ec.EtabsContractError("\n".join(unexpected))

        design_ran = False
        for sheet in contract_tables():
            # Design tables are not offered until concrete design has run: run it once, refresh, look again.
            wanted = ec.table_spec(PACKAGE, sheet)["etabs_table"]
            if wanted not in name_to_key and sheet.startswith(("07", "08")) \
                    and RUN_DESIGN_IF_NEEDED and not design_ran:
                print("Design tables unavailable - running concrete design...")
                model.DesignConcrete.StartDesign()
                design_ran = True
                select_all_outputs(model)
                name_to_key = available_tables(db)
                available_table_count = len(name_to_key)
                save_available_table_diagnostic(name_to_key)
            key, used = ec.require_table(name_to_key, PACKAGE, sheet)
            if sheet in NARROW_SELECTION_TABLES:
                select_only_cases(model, ULS_CHECK_CASES)
                try:
                    df = fetch(db, key)
                finally:
                    select_all_outputs(model)
            elif ec.table_spec(PACKAGE, sheet).get("selection") == "load_cases_only":
                # TASKS T15: the same ETABS table with only the model's load cases shown (no combinations);
                # rows of linear static cases kept (the modal case's per-mode reactions are not loads)
                select_only_cases(model, list(model.LoadCases.GetNameList()[1] or []))
                try:
                    df = fetch(db, key)
                finally:
                    select_all_outputs(model)
                if df is not None:
                    if "CaseType" not in df.columns:
                        raise ec.EtabsContractError(f"{sheet}: no CaseType column; fields: {list(df.columns)}")
                    df = df[df["CaseType"].astype(str) == "LinStatic"].reset_index(drop=True)
            else:
                df = fetch(db, key)

            if df is None and sheet.startswith(("07", "08")) \
                    and RUN_DESIGN_IF_NEEDED and not design_ran:
                print("Design tables empty - running concrete design...")
                model.DesignConcrete.StartDesign()
                design_ran = True
                select_all_outputs(model)
                df = fetch(db, key)

            if df is None:
                print(f"[EMPTY]   {sheet} ({used})")
                table_manifest[sheet] = {
                    "status": "empty",
                    "etabs_table_name": used,
                    "table_key": key,
                }
                continue

            filter_info = None
            if sheet in CASE_FILTER:
                mode, wanted = CASE_FILTER[sheet]
                df, available = filter_cases(df, mode, wanted)
                filter_info = {
                    "mode": mode,
                    "requested": wanted,
                    "available_in_table": available,
                }
                if df.empty:
                    print(f"[NO MATCH] {sheet}: none of {wanted} found. "
                          f"Case names in model: {available}")
                    table_manifest[sheet] = {
                        "status": "no_case_match",
                        "etabs_table_name": used,
                        "table_key": key,
                        "filter": filter_info,
                    }
                    continue

            ec.check_fields(PACKAGE, sheet, list(df.columns))
            df, restored = ec.restore_fields(PACKAGE, sheet, df)
            if restored:
                print(f"[NOTE]    {sheet}: {restored} not shown by ETABS for this model; written empty "
                      "(conditional field, config/etabs19_tables.yaml)")
            results[sheet] = df
            suffix = "_raw" if sheet == "14_Joint_Coordinates" else ""
            df.to_csv(os.path.join(OUT_DIR, f"{sheet}{suffix}.csv"), index=False)
            print(f"[OK]      {sheet} ({used}): {len(df)} rows")
            table_manifest[sheet] = {
                "status": "ok",
                "etabs_table_name": used,
                "table_key": key,
                "rows": int(len(df)),
                "columns": list(df.columns),
                "filter": filter_info,
            }

        # slab sections: keep every "Area Section Property Definitions - ..." table (rib/waffle data)
        for tname, tkey in sorted(name_to_key.items()):
            if tname.lower().startswith("area section property definitions") and tname not in \
                    {v.get("etabs_table_name") for v in table_manifest.values()}:
                df = fetch(db, tkey)
                if df is not None:
                    safe = "23x_" + re.sub(r"[^A-Za-z0-9]+", "_", tname)[:60].strip("_")
                    results[safe] = df
                    df.to_csv(os.path.join(OUT_DIR, f"{safe}.csv"), index=False)
                    print(f"[OK]      {safe} ({tname}): {len(df)} rows")

        # normalise geometry for the 3D figure (needs the model open, so inside try)
        geometry_manifest = {}
        try:
            build_geometry_package(model, results, geometry_manifest)
            build_column_locations(model, results, geometry_manifest)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            print(f"[GEOMETRY] failed: {exc}")
            geometry_manifest = {"status": "failed", "reason": str(exc)}
    finally:
        model.SetPresentUnits(original_units)

    if results:
        xlsx = os.path.join(OUT_DIR, "etabs_tables.xlsx")
        with pd.ExcelWriter(xlsx, engine="openpyxl") as xw:
            for sheet, df in results.items():
                df.to_excel(xw, sheet_name=sheet[:31], index=False)
        print("\nSaved:", xlsx)

    modal_checks(results.get("01_Modal_Periods"), results.get("02_Modal_Mass_Ratios"))
    uls_summary(results)

    # written CSV headers must equal the contract (derived files included)
    for name, spec in ec.contract()["packages"][PACKAGE]["files"].items():
        path = os.path.join(OUT_DIR, f"{name}.csv")
        if spec.get("csv_header") is not None and os.path.exists(path):
            ec.check_csv_header(PACKAGE, name, list(pd.read_csv(path, nrows=0).columns))

    manifest = {
        "extraction_timestamp": datetime.now().astimezone().isoformat(),
        "model_filename": model_filename,
        "etabs_version": version,
        "etabs_version_supported": version_ok,
        "project": cfg.name,
        "centres_of_rigidity": "computed" if cr_available else
            "not computed: 'Calculate Diaphragm Centers of Rigidity' was not set in ETABS (no ETABS 19 API switch); XCR/YCR are blank",
        "project_config": pc.rel(cfg.path),
        "table_contract": pc.rel(ec.CONTRACT_PATH),
        "present_units_enum": UNITS_ENUM,
        "analysis_ran": analysis_ran,
        "concrete_design_ran": design_ran,
        "available_table_count": available_table_count,
        "diagnostic_files": ["available_tables.csv", "available_tables.txt"],
        "configuration": {
            "seismic_cases": SEISMIC_CASES,
            "base_reaction_cases": BASE_REACTION_CASES,
            "reaction_combo_keywords": REACTION_COMBO_KEYWORDS,
            "uls_check_cases": ULS_CHECK_CASES,
            "uls_tables": ["04_Story_Drifts", "31_Joint_Drifts", "32_Joint_Displacements",
                           "33_Story_Max_Avg_Displacements", "14_Joint_Coordinates"],
        },
        "e2k_export": e2k_manifest,
        "geometry_package": geometry_manifest.get("geometry_package", geometry_manifest),
        "column_locations": geometry_manifest.get("column_locations"),
        "tables": table_manifest,
    }
    manifest_path = os.path.join(OUT_DIR, "extraction_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print("Saved:", manifest_path)
    return manifest


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project", required=True, help="project name: reads projects/NAME/config.yaml, writes projects/NAME/tables")
    args = p.parse_args(argv)
    cfg = pc.load(args.project)
    _etabs, model = ec.connect()
    extract(model, cfg)


if __name__ == "__main__":
    main()
