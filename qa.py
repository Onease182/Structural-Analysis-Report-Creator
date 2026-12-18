#!/usr/bin/env python3
"""QA report (TASKS T11): python qa.py --project NAME -> build/<NAME>/qa_report.html (green / amber / red).

Sections: (a) integrity of the generated report, (b) template contract and consistency (every engineering value
recomputed from the ETABS CSVs / .e2k / config and compared with the report context), (c) engineering checks,
(d) ULS/SLS model consistency, (e) ETABS version, (f) items needing engineer review, (g) DEFERRED items.

Engineering values are recomputed here from the source data, not copied from the context, so a builder error shows
as a red consistency line. Limits come from config/ (code_limits.yaml, nbc105_drift.yaml, nbc105_spectrum.yaml).
red = a limit exceeded, a blocking issue or a broken report; amber = needs attention or review; green = ok.
Exit code 0 when the report was written; with --strict, 1 when any line is red.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import build_report as br  # noqa: E402
from src import project_config as pc  # noqa: E402
from src.e2k_parser import E2KParser  # noqa: E402

CONFIG = ROOT / "config"
DECISIONS = ROOT / "docs" / "decisions_taken.md"
DEFERRED_MD = ROOT / "docs" / "deferred.md"
G = 9.80665  # m/s2, ETABS converts mass (t) to weight (kN) with standard gravity
ORDER = {"green": 0, "amber": 1, "red": 2}
SECTIONS = {
    "a": "Integrity of the generated report",
    "b": "Contract and consistency (recomputed from the source data)",
    "c": "Engineering checks",
    "d": "ULS / SLS model consistency (SLS model is for serviceability only)",
    "e": "ETABS version",
    "f": "Items needing engineer review",
    "g": "DEFERRED items",
    "h": "Footing design (TASKS T15, recomputed from 37_Joint_Reactions_Cases)",
}


@dataclass
class Check:
    section: str
    name: str
    status: str            # green | amber | red
    value: str = ""
    limit: str = ""
    source: str = ""
    note: str = ""


@dataclass
class QAResult:
    project: str
    checks: list[Check] = field(default_factory=list)
    html: Path | None = None

    def add(self, *args, **kw) -> Check:
        c = Check(*args, **kw)
        if c.status not in ORDER:
            raise ValueError(f"bad status {c.status!r}")
        self.checks.append(c)
        return c

    @property
    def overall(self) -> str:
        return max((c.status for c in self.checks), key=ORDER.__getitem__, default="green")


# ---------------------------------------------------------------------------------------------------- inputs
def _yaml(name: str) -> dict[str, Any]:
    return yaml.safe_load((CONFIG / name).read_text(encoding="utf-8"))


def code_limit(key: str) -> float:
    """codes.limits.* from config/code_limits.yaml (value, or from: file#dotted.path)."""
    entry = _yaml("code_limits.yaml")["limits"][f"codes.limits.{key}"]
    if "value" in entry:
        return float(entry["value"])
    file, path = entry["from"].split("#")
    cur: Any = _yaml(file)
    for part in path.split("."):
        cur = cur[part]
    return float(cur)


def _csv(folder: Path, name: str) -> pd.DataFrame:
    path = folder / name
    if not path.exists():
        raise FileNotFoundError(f"{path.relative_to(ROOT) if path.is_relative_to(ROOT) else path} not found")
    return pd.read_csv(path)


def _ctx(ctx: dict[str, Any], dotted: str) -> Any:
    cur: Any = ctx
    for part in dotted.split("."):
        cur = cur[part]
    return cur


def _num(value: Any) -> float:
    return float(str(value).replace(",", "").strip())


def _same(a: float, b: float, places: int | None = None) -> bool:
    """Equal numbers; with places, equal after rounding the recomputed value to the context's printed precision."""
    if places is not None:
        return round(a, places) == round(b, places)
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)


def _places(text: Any) -> int | None:
    s = str(text)
    return len(s.split(".")[1]) if "." in s and isinstance(text, str) else None


def e2k_version(path: Path) -> str | None:
    m = re.search(r'PROGRAM\s+"ETABS"\s+VERSION\s+"([^"]+)"', path.read_text(encoding="utf-8", errors="replace"))
    return m.group(1) if m else None


# ---------------------------------------------------------------------------------------------- (a) integrity
def integrity(res: QAResult, build: br.BuildResult, use_word: bool) -> None:
    docx = build.docx
    text = br.docx_text(docx)
    left = br.leftover_problems(text)
    res.add("a", "No template tags, key names or variant literals left", "red" if left else "green",
            f"{len(left)} found", "0", br._rel(docx) if hasattr(br, "_rel") else docx.name, "; ".join(left[:5]))
    heads = br.headings(docx)
    kept = br.template_headings_kept(br.headings(br.TEMPLATE), heads)
    res.add("a", "Headings: same count, levels and order as the template", "red" if kept else "green",
            f"{len(heads)} headings", "template", "", "; ".join(kept[:5]))
    imgs = br.images_outside_margins(docx)
    res.add("a", "Images inside the page margins", "red" if imgs else "green", f"{len(imgs)} outside", "0", "",
            "; ".join(imgs[:5]))
    markers = build.info.get("markers", [])
    kinds: dict[str, int] = {}
    for m in markers:
        kinds[m[2:].split(":", 1)[0]] = kinds.get(m[2:].split(":", 1)[0], 0) + 1
    res.add("a", "Visible markers in the report", "amber" if markers else "green",
            ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())) or "none", "", "",
            "MISSING = user image or input not supplied yet; UNRESOLVED = value the data cannot give; "
            "DEFERRED = halted work (foundation)")
    if not use_word:
        res.add("a", "Table of contents and PDF (Word step)", "amber", "not run", "", "",
                "run without --no-word to update the TOC and export the PDF")
        return
    toc = br.toc_missing(heads, build.info["toc_text"], build.info["toc_levels"])
    res.add("a", "Table of contents lists every heading", "red" if toc else "green",
            f"{len(toc)} missing", "0", "Word TOC", "; ".join(toc[:5]))
    ptext, pages = br.pdf_text(build.pdf)
    order = br.headings_in_order(heads, ptext) + [f"PDF: {p}" for p in br.leftover_problems(ptext)]
    res.add("a", "PDF: headings in order, no leftover tags", "red" if order else "green", f"{pages} pages", "",
            build.pdf.name, "; ".join(order[:5]))
    pids = build.info.get("word_pids_left", [])
    res.add("a", "Word processes started by the build are closed", "red" if pids else "green", str(pids or "none"))


# --------------------------------------------------------------------------------- (b) contract, consistency
def contract(res: QAResult, ctx: dict[str, Any], docx: Path, context_json: Path) -> None:
    from src import format_check as fc
    status = br.contract_status(ctx)
    for kind, keys in sorted(status.items()):
        colour = "green" if kind == "OK" else "amber" if kind in ("UNRESOLVED", "DEFERRED", "IMAGE_MISSING") else "red"
        res.add("b", f"Template references: {kind}", colour, str(len(keys)), "", "src/build_report.contract_status",
                ", ".join(keys[:12]) + (" ..." if len(keys) > 12 else "") if kind != "OK" else "")
    diffs = fc.compare_all(docx, context_json)
    bad = [d for d in diffs if d.unexpected]
    res.add("b", "Structural round-trip (sample -> template -> report)", "red" if bad else "green",
            f"{len(bad)} unexpected of {len(diffs)}", "0", "src/format_check.compare_all",
            "; ".join(f"{d.kind} {d.location}" for d in bad[:5]))


def consistency(res: QAResult, name: str, label: str, recomputed: float, ctx_value: Any, source: str) -> None:
    try:
        printed = _num(ctx_value)
    except (TypeError, ValueError):
        res.add("b", f"Consistency: {label}", "red", f"recomputed {recomputed:g}", "", source,
                f"context value {ctx_value!r} is not a number")
        return
    ok = _same(recomputed, printed, _places(ctx_value))
    res.add("b", f"Consistency: {label}", "green" if ok else "red", f"recomputed {recomputed:.6g}",
            f"context {ctx_value}", source, "" if ok else f"context key {name} disagrees with the source data")


# ------------------------------------------------------------------------------------------- (c) engineering
def engineering(res: QAResult, ctx: dict[str, Any], paths: br.ProjectPaths, cfg: pc.ProjectConfig) -> None:
    t, s = paths.tables, paths.sls_tables
    drift_cfg = _yaml("nbc105_drift.yaml")
    spectrum = _yaml("nbc105_spectrum.yaml")
    formulas = _yaml("seismic_formulas.yaml")
    e2k = E2KParser().parse_file(str(paths.e2k))

    # storey heights: ETABS table vs .e2k (mm)
    st = _csv(t, "12_Story_Definitions.csv")
    csv_h = {r.Story: round(float(r.Height) * 1000) for r in st.itertuples()}
    e2k_h = {r["Story"]: round(float(r["StoryHt"])) for r in e2k["stories"] if "StoryHt" in r}
    res.add("c", "Storey heights: ETABS table equal the .e2k", "green" if csv_h == e2k_h else "red",
            ", ".join(f"{k} {v} mm" for k, v in csv_h.items()), ".e2k " + ", ".join(f"{k} {v}" for k, v in e2k_h.items()),
            "12_Story_Definitions.csv / .e2k STORY")
    height = sum(e2k_h.values()) / 1000.0
    consistency(res, "building.total_height_m", "total height H (m)", height, ctx["building"]["total_height_m"], ".e2k")

    # period and scope T < Tc
    soil = str(ctx["seismic"]["soil_class"])
    tc = float(spectrum["soil_classes"][soil]["Tc"])
    kt = float(formulas[next(k for k in formulas if isinstance(formulas[k], dict) and "Ct" in formulas[k])]["Ct"])
    amp = float(formulas[next(k for k in formulas if isinstance(formulas[k], dict) and "Ct" in formulas[k])]
                ["amplification_factor"])
    t_emp = kt * height ** 0.75 * amp
    consistency(res, "modal.empirical_period_s", "empirical period 1.25 kt H^0.75 (s)", t_emp,
                ctx["modal"]["empirical_period_s"], "config/seismic_formulas.yaml + .e2k heights")
    t_used = _num(ctx["seismic"]["design_period_used_s"])
    res.add("c", "Scope: design period T < Tc of the soil class", "green" if t_used < tc else "red",
            f"T = {t_used:g} s", f"Tc = {tc:g} s (soil {soil})", "config/nbc105_spectrum.yaml",
            "" if t_used < tc else "OUT OF SCOPE: T >= Tc; spectrum decay branch not supported")

    # base shear: coefficient in the model vs Cd from config, ETABS V vs coefficient x seismic weight
    z, imp = _num(ctx["seismic"]["zone_factor_z"]), _num(ctx["seismic"]["importance_factor_i"])
    ch = float(spectrum["soil_classes"][soil]["constant_shape_factor"])
    cd = ch * z * imp / (cfg.rmu * cfg.omega_u)
    pats = {r.get("LoadPat"): r for r in e2k.get("load_patterns", [])}
    coeffs = {}
    for direction, case in cfg.uls_cases.items():
        seismic_rows = [l for l in paths.e2k.read_text(encoding="utf-8", errors="replace").splitlines()
                        if re.match(rf'\s*SEISMIC\s+"{re.escape(case)}"', l)]
        m = re.search(r"SHEARCOEFF\s+([0-9.Ee+-]+)", seismic_rows[0]) if seismic_rows else None
        coeffs[direction] = float(m.group(1)) if m else None
    for direction, coeff in coeffs.items():
        if coeff is None:
            res.add("c", f"Base shear coefficient {direction} in the model", "red", "not found", f"Cd = {cd:.5f}",
                    ".e2k SEISMIC", f"case {cfg.uls_cases[direction]} has no SHEARCOEFF")
            continue
        decimals = len(repr(coeff).split(".")[1]) if "." in repr(coeff) else 0
        ok = round(cd, decimals) == coeff
        res.add("c", f"Base shear coefficient {direction}: model = C(T)/(Rmu Omega_u)", "green" if ok else "red",
                f"{coeff:g} ({cfg.uls_cases[direction]})", f"Cd = {ch:g}*{z:g}*{imp:g}/({cfg.rmu:g}*{cfg.omega_u:g}) = {cd:.5f}",
                ".e2k SEISMIC / config", f"model value is Cd rounded to {decimals} decimals ({(coeff / cd - 1) * 100:+.3f} %)"
                if ok else "the model's coefficient is not the code value")
    cm = _csv(t, "09_Centers_Mass_Rigid.csv")
    mass_t = float(cm["MassX"].sum())
    weight = mass_t * G
    base = _csv(t, "03_Base_Reactions.csv")
    for direction, case in cfg.uls_cases.items():
        col = "FX" if direction == "X" else "FY"
        rows = base[base.OutputCase == case]
        if rows.empty or coeffs.get(direction) is None:
            res.add("c", f"Base shear {direction}", "red", "no base reaction", "", "03_Base_Reactions.csv", case)
            continue
        v_etabs = float(rows[col].abs().max())
        v_calc = coeffs[direction] * weight
        # CSV masses carry 4 decimals (t): the recomputation is exact up to that rounding
        bound = coeffs[direction] * G * 0.00005 * len(cm)
        ok = abs(v_etabs - v_calc) <= bound + 0.00005
        res.add("c", f"Base shear {direction}: ETABS = coefficient x seismic weight", "green" if ok else "red",
                f"ETABS {v_etabs:.2f} kN", f"{coeffs[direction]:g} x {weight:.2f} kN = {v_calc:.2f} kN",
                "03_Base_Reactions.csv, 09_Centers_Mass_Rigid.csv", f"difference {v_etabs - v_calc:+.3f} kN")
    consistency(res, "modal.base_shear_etabs", "ETABS base shear (kN)", float(base[base.OutputCase == cfg.uls_cases["X"]]
                ["FX"].abs().max()), ctx["modal"]["base_shear_etabs"], "03_Base_Reactions.csv")

    # modal mass participation
    mm = _csv(t, "02_Modal_Mass_Ratios.csv")
    need = code_limit("modal_mass_part_pct") / 100.0
    included = int(ctx["modal"]["modes_included_count"])
    for col in ("SumUX", "SumUY"):
        reach = mm[mm[col] >= need]
        n_need = int(reach["Mode"].iloc[0]) if not reach.empty else None
        at_incl = float(mm[mm["Mode"] <= included][col].max())
        if n_need is None:
            status, note = "red", f"{need:.0%} never reached with {len(mm)} modes"
        elif at_incl >= need:
            status, note = "green", f"{need:.0%} reached at mode {n_need}"
        else:
            status, note = "amber", (f"the report's modal table shows {included} modes ({at_incl:.1%}); {need:.0%} is "
                                     f"reached at mode {n_need} of {len(mm)} (ESM report: modal mass is information)")
        res.add("c", f"Modal mass participation {col[-1]}", status, f"{float(mm[col].max()):.1%} with {len(mm)} modes",
                f">= {need:.0%}", "02_Modal_Mass_Ratios.csv", note)

    # drifts
    rmu, kd = cfg.rmu, 1.0
    if ctx["drift"].get("kd_applied") is True:
        storeys = len(e2k_h)
        kd = float(drift_cfg["kd"]["by_storeys"][min(storeys, 6)])
    uls = _csv(t, "04_Story_Drifts.csv")
    sls = _csv(s, "S01_Story_Drifts.csv")
    uls_lim, sls_lim = code_limit("ultimate_story_drift_ratio"), code_limit("sls_drift_ratio")
    for direction in ("X", "Y"):
        u = uls[(uls.OutputCase == cfg.uls_cases[direction]) & (uls.Direction == direction)]["Drift"]
        v = sls[(sls.OutputCase == cfg.sls_cases[direction]) & (sls.Direction == direction)]["Drift"]
        if u.empty or v.empty:
            res.add("c", f"Drift {direction}", "red", "no rows", "", "04 / S01", "case or direction missing")
            continue
        ud, sd = float(u.max()) * rmu * kd, float(v.max())
        res.add("c", f"ULS drift {direction} (x Rmu{' x kd' if kd != 1 else ''})", "green" if ud <= uls_lim else "red",
                f"{ud:.5f}", f"<= {uls_lim:g}", "04_Story_Drifts.csv", f"max ETABS drift {float(u.max()):g} x {rmu:g}")
        res.add("c", f"SLS drift {direction}", "green" if sd <= sls_lim else "red", f"{sd:.5f}", f"<= {sls_lim:g}",
                "S01_Story_Drifts.csv (SLS model)")
        consistency(res, f"drift.uls_drift_{direction.lower()}", f"ULS drift {direction}", ud,
                    ctx["drift"][f"uls_drift_{direction.lower()}"], "04_Story_Drifts.csv")
        consistency(res, f"drift.sls_drift_{direction.lower()}", f"SLS drift {direction}", sd,
                    ctx["drift"][f"sls_drift_{direction.lower()}"], "S01_Story_Drifts.csv")

    # torsion: delta_max / delta_min of the floor joints, load at the centre of mass (step of the e2k DIR list)
    jd = _csv(t, "32_Joint_Displacements.csv")
    irr, ext = float(drift_cfg["torsion"]["irregular_ratio"]), float(drift_cfg["torsion"]["extreme_ratio"])
    details = ctx["irregularity"]["torsion_details"]
    worst = (0.0, "", "")
    for direction, case in cfg.uls_cases.items():
        d = details.get(direction) or {}
        step = d.get("cm_step")
        if step is None:
            res.add("c", f"Torsion {direction}", "amber", "UNRESOLVED", "", "", "centre-of-mass step not resolved")
            continue
        col = "Ux" if direction == "X" else "Uy"
        rows = jd[(jd.OutputCase == case) & (jd.StepNumber == step) & (jd.Story.isin(e2k_h))]
        for story, grp in rows.groupby("Story"):
            a = grp[col].abs()
            ratio = float(a.max() / a.min())
            if ratio > worst[0]:
                worst = (ratio, direction, story)
            ctx_story = next((x for x in d.get("stories", []) if x["story"] == story), None)
            if ctx_story is not None:
                consistency(res, f"irregularity.torsion_details.{direction}.{story}", f"torsion ratio {direction} {story}",
                            ratio, ctx_story["ratio"], "32_Joint_Displacements.csv")
    ratio, direction, story = worst
    status = "red" if ratio > ext else "amber" if ratio > irr else "green"
    note = ("extreme torsional irregularity: not permitted, revise the configuration (cl. 5.4.2.2)" if ratio > ext
            else "torsional irregularity (cl. 5.4.2.1)" if ratio > irr else "regular in torsion")
    res.add("c", "Torsion delta_max / delta_min", status, f"{ratio:.3f} ({direction}, {story})",
            f"irregular > {irr:g}, not permitted > {ext:g}", "32_Joint_Displacements.csv, config/nbc105_drift.yaml", note)

    # column steel: ETABS required ratio (independent) and provided bars (bar ladder, D10)
    cmin, cmax = code_limit("column_steel_min_pct"), code_limit("column_steel_max_pct")
    col = _csv(t, "07_Column_Design.csv")
    req = col["RatioRebar"].astype(str).str.replace("%", "").astype(float)
    res.add("c", "Column steel required by ETABS", "green" if req.max() <= cmax else "red",
            f"{req.min():g} % to {req.max():g} %", f"<= {cmax:g} % (below {cmin:g} % the minimum governs)",
            "07_Column_Design.csv RatioRebar")
    pmin, pmax = float(ctx["design"]["column"]["min_provided_pct"]), float(ctx["design"]["column"]["max_provided_pct"])
    ok = cmin <= pmin and pmax <= cmax
    res.add("c", "Column steel provided", "green" if ok else "red", f"{pmin:.3f} % to {pmax:.3f} %",
            f"{cmin:g} % to {cmax:g} %", "bar selection (generate_sls_drift_report.py, D10)")
    # beam steel
    bmin, bmax = code_limit("beam_steel_min_pct"), code_limit("beam_steel_max_pct")
    beam = _csv(t, "08_Beam_Design.csv")
    dims = beam["DesignSect"].astype(str).str.findall(r"\d+(?:\.\d+)?").apply(lambda x: float(x[0]) * float(x[1]))
    as_req = beam[["AsTop", "AsBot"]].max(axis=1) * 1e6  # m2 -> mm2
    ratio_req = float((as_req / dims * 100).max())
    res.add("c", "Beam steel required by ETABS (gross section)", "green" if ratio_req <= bmax else "red",
            f"max {ratio_req:.3f} %", f"<= {bmax:g} %", "08_Beam_Design.csv AsTop/AsBot")
    qmin, qmax = float(ctx["design"]["beam"]["min_provided_pct"]), float(ctx["design"]["beam"]["max_provided_pct"])
    ok = bmin <= qmin and qmax <= bmax
    res.add("c", "Beam steel provided", "green" if ok else "red", f"{qmin:.3f} % to {qmax:.3f} %",
            f"{bmin:g} % to {bmax:g} %", "bar selection (generate_sls_drift_report.py, D10)",
            "minimum 0.26 % needs engineer review (config/code_limits.yaml)")

    for issue in ctx.get("qa", {}).get("blocking_issues", []):
        res.add("c", "Blocking issue from the report builder", "red", issue, "", "context qa.blocking_issues")


# --------------------------------------------------------------------------------- (d) model consistency
def model_consistency(res: QAResult, paths: br.ProjectPaths) -> None:
    from tools.generate_evidence import model_differences
    sls_e2k = sorted(paths.sls_tables.glob("*.e2k"))
    if len(sls_e2k) != 1:
        res.add("d", "SLS model (.e2k)", "red", f"{len(sls_e2k)} files", "exactly 1", br.ROOT.name)
        return
    uls, sls = E2KParser().parse_file(str(paths.e2k)), E2KParser().parse_file(str(sls_e2k[0]))
    diffs = model_differences(uls, sls)
    if not diffs:
        res.add("d", "ULS and SLS models", "green", "no differences")
    for d in diffs:
        res.add("d", "ULS vs SLS difference", "amber", d.lstrip("- ").replace("`", ""), "", "parsed .e2k",
                "expected for stiffness modifiers, SLS cases and coefficients; otherwise check the SLS model")


# --------------------------------------------------------------------------------------- (e) ETABS version
def etabs_version(res: QAResult, paths: br.ProjectPaths) -> None:
    found = {}
    for label, folder, manifest, e2k in (("ULS", paths.tables, "extraction_manifest.json", paths.e2k),
                                         ("SLS", paths.sls_tables, "sls_extraction_manifest.json",
                                          next(iter(sorted(paths.sls_tables.glob("*.e2k"))), None))):
        mpath = folder / manifest
        ver = json.loads(mpath.read_text(encoding="utf-8")).get("etabs_version") if mpath.exists() else None
        ev = e2k_version(e2k) if e2k else None
        shown = ver or ev
        found[label] = shown
        if shown is None:
            res.add("e", f"{label} data: ETABS version", "red", "unknown", "19.x", manifest, "not in the manifest or the .e2k")
            continue
        status = "red" if not str(shown).startswith("19.") else "green" if ver else "amber"
        note = ("" if ver else f"not recorded in {manifest} (extraction before T9); taken from the .e2k "
                "PROGRAM line") + ("" if str(shown).startswith("19.") else "; only ETABS 19 is supported (D19)")
        res.add("e", f"{label} data: ETABS version", status, str(shown), "19.x",
                f"{manifest}" + ("" if ver else " / .e2k"), note)
    if all(found.values()) and found["ULS"] != found["SLS"]:
        res.add("e", "ULS and SLS data from the same ETABS version", "amber", f"ULS {found['ULS']}, SLS {found['SLS']}",
                "same version")


# --------------------------------------------------------------------------------- (f) review, (g) deferred
# --------------------------------------------------------------------------------- (c) beam deflection (T5)
def beam_deflection(res: QAResult, ctx: dict[str, Any]) -> None:
    """Span/depth check of every beam (IS 456 cl. 23.2): red when a beam is Not Ok, amber when a beam is unchecked;
    the printed Table 14 must be the beam with the largest provided / permissible ratio."""
    bdf = ctx.get("design", {}).get("beam_deflection")
    if not isinstance(bdf, dict):
        res.add("c", "Beam deflection (span/depth, IS 456 cl. 23.2)", "amber", "not computed", "",
                "context design.beam_deflection", "UNRESOLVED: see docs/unresolved.md")
        return
    rows = bdf["rows"]
    worst = max(rows, key=lambda r: r["provided"] / r["permissible"], default=None)
    printed = ctx.get("table", {}).get("design", {}).get("beam_provided_ld")
    same = worst is not None and printed == f"{worst['provided']:.2f}" and bdf["governing"] == f"{worst['story']} {worst['beam']}"
    status = "red" if bdf["not_ok"] or not same else "amber" if bdf["unresolved"] else "green"
    res.add("c", "Beam deflection (span/depth, IS 456 cl. 23.2)", status,
            f"{len(rows) - len(bdf['not_ok'])} of {len(rows)} Ok; governing {bdf['governing']}"
            + (f" {worst['provided']:.2f} / {worst['permissible']:.1f}" if worst else ""),
            "provided L/d <= permissible", "src/beam_deflection.py, config/is456.yaml",
            "; ".join(filter(None, ["Not Ok: " + ", ".join(bdf["not_ok"]) if bdf["not_ok"] else "",
                                    "printed Table 14 is not the governing beam" if not same else "",
                                    f"{len(bdf['unresolved'])} beams unchecked (docs/unresolved.md)" if bdf["unresolved"] else "",
                                    f"{len(bdf['excluded'])} hidden beams excluded (owner 2026-12-17)" if bdf["excluded"] else ""])))


# --------------------------------------------------------------------------------- (c) MRSM scale factor (T17)
def mrsm_scale_factor(res: QAResult, ctx: dict[str, Any]) -> None:
    """NBC 105:2025 cl. 7.5: red when a response spectrum case has VR < V (its forces must be scaled by V/VR in ETABS
    and the model rerun); green when every RS case has VR >= V or the model has no RS case."""
    name = "Response spectrum base shear VR >= ESM V (NBC 105:2025 cl. 7.5)"
    an = ctx.get("analysis", {})
    sf = an.get("mrsm", {}).get("scale_factor") if isinstance(an.get("mrsm"), dict) else None
    if an.get("scale_factor_applicable") is False:
        res.add("c", name, "green", "no response spectrum case", "", "Base Reactions (CaseType)", "not applicable")
        return
    if not isinstance(sf, dict):
        res.add("c", name, "red", "not computed", "VR >= V", "context analysis.mrsm.scale_factor",
                "UNRESOLVED: see docs/unresolved.md")
        return
    req = [r for r in sf["rows"] if r["required"]]
    res.add("c", name, "red" if req else "green",
            "; ".join(f"{r['case']}: VR {r['vr_kn']:.2f} / V {r['v_kn']:.2f} kN" for r in sf["rows"]),
            "VR >= V", "src/mrsm.py, config/nbc105_mrsm.yaml",
            "; ".join(f"scale {r['case']} by {r['factor']:.4f} in ETABS and rerun (drifts not scaled)" for r in req))


# --------------------------------------------------------------------------------- (c) slab design (T6)
def slab_design(res: QAResult, ctx: dict[str, Any]) -> None:
    """Every slab panel (IS 456): red when a panel fails or the printed sheet is not the governing panel, amber when a
    panel is not designed (UNRESOLVED)."""
    sdx = ctx.get("design", {}).get("slab_design")
    if not isinstance(sdx, dict):
        res.add("c", "Slab design (IS 456 Annex D / Table 12)", "amber", "not computed", "",
                "context design.slab_design", "UNRESOLVED: see docs/unresolved.md")
        return
    rows = sdx["rows"]
    worst = max(rows, key=lambda r: r["util"], default=None)
    sheet = ctx.get("table", {}).get("design", {}).get("slab_design_output")
    same = worst is not None and isinstance(sheet, dict) and sdx["governing"] == worst["panel"] and \
        sheet.get("kind", "").endswith(f"(panel {worst['panel'].split()[1]}, {worst['panel'].split()[0]})")
    status = "red" if sdx["not_ok"] or not same else "amber" if sdx["unresolved"] else "green"
    res.add("c", "Slab design (IS 456 Annex D / Table 12)", status,
            f"{len(rows) - len(sdx['not_ok'])} of {len(rows)} Ok; governing {sdx['governing']}"
            + (f" utilisation {worst['util']:.3f}" if worst else ""),
            "depth, shear, L/d <= 1", "src/slab_design.py, config/is456_slab.yaml",
            "; ".join(filter(None, ["Not Ok: " + ", ".join(sdx["not_ok"]) if sdx["not_ok"] else "",
                                    "printed slab sheet is not the governing panel" if not same else "",
                                    f"{len(sdx['unresolved'])} panels not designed (docs/unresolved.md)" if sdx["unresolved"] else ""])))


# --------------------------------------------------------------------------------- (h) footings
def footings(res: QAResult, ctx: dict[str, Any], paths: br.ProjectPaths) -> None:
    """Service pressure under DL + LL recomputed from the per-case reactions with pandas (independent of
    src/foundation_design.py) for every printed pad, plus the design-check results the report prints."""
    tab = ctx.get("table", {}).get("foundation", {})
    pads = tab.get("pads", {})
    if not pads.get("available"):
        res.add("h", "Footing design", "amber", str(pads.get("rows")), "", "context table.foundation.pads",
                "UNRESOLVED: see docs/unresolved.md")
        return
    fcfg = _yaml("foundation_design.yaml")
    sw = float(fcfg["loads"]["self_weight_factor"]["value"])
    t = paths.tables
    pat = _csv(t, "24_Load_Patterns.csv")
    cases = _csv(t, "25_Load_Cases.csv")
    react = _csv(t, "37_Joint_Reactions_Cases.csv")
    types = set(fcfg["loads"]["dead_types"]) | set(fcfg["loads"]["live_types"])
    gravity_pat = set(pat.loc[pat["Type"].isin(types), "Name"].astype(str))
    loads = cases[cases["LoadType"] == "Load"]
    gravity_cases = [c for c, g in loads.groupby("Name") if set(g["LoadName"].astype(str)) <= gravity_pat]
    sub = react[react["OutputCase"].isin(gravity_cases)].groupby(react["Label"].astype(str))[["FZ", "MX", "MY"]].sum()
    sbc = float(ctx["foundation"]["sbc_kn_m2"])
    bearing = {r["footing"]: r for r in tab["bearing"]["rows"]}
    worst, mism = 0.0, []
    for row in pads["rows"]:
        label = row["footing"].removeprefix("F-")
        lx, ly = (float(v) for v in row["size"].split(" x "))
        P, mx, my = float(sub.loc[label, "FZ"]), float(sub.loc[label, "MX"]), float(sub.loc[label, "MY"])
        q = sw * P / (lx * ly) * (1 + 6 * abs(my) / P / lx + 6 * abs(mx) / P / ly)
        worst = max(worst, q / sbc)
        if not _same(q, _num(bearing[row["footing"]]["q_gravity"]), 1):
            mism.append(f"{row['footing']}: recomputed {q:.1f}, printed {bearing[row['footing']]['q_gravity']}")
    res.add("h", "Soil pressure DL + LL (recomputed)", "green" if worst <= 1 + 1e-9 and not mism else "red",
            f"max {worst * sbc:.1f} kN/m2 over {len(pads['rows'])} pads" + (f"; mismatch {mism}" if mism else ""),
            f"<= SBC {sbc:g} kN/m2", "37_Joint_Reactions_Cases.csv, 24/25, config/foundation_design.yaml")
    eq = [r for r in tab["bearing"]["rows"] if r["q_eq"] != "-"]
    over = [r["footing"] for r in eq if _num(r["q_eq"]) > _num(r["q_allow_eq"])]
    res.add("h", "Soil pressure with EL (report)", "green" if not over else "red",
            f"max {max((_num(r['q_eq']) for r in eq), default=0):.1f} kN/m2", "allowable increased per IS 1893 Table 1",
            "table.foundation.bearing", ", ".join(over))
    neg = [r["footing"] for r in tab["bearing"]["rows"] if _num(r["q_min"]) < 0]
    res.add("h", "No tension under footings (report)", "green" if not neg else "red",
            f"min {min(_num(r['q_min']) for r in tab['bearing']['rows']):.1f} kN/m2", ">= 0", "table.foundation.bearing",
            ", ".join(neg))
    bad = [r["footing"] for r in tab["pad_checks"]["rows"] if r["result"] != "OK"]
    res.add("h", "Pad flexure / shear / anchorage (report)", "green" if not bad else "red",
            f"{len(tab['pad_checks']['rows']) - len(bad)} of {len(tab['pad_checks']['rows'])} OK", "IS 456",
            "table.foundation.pad_checks", ", ".join(bad))
    summ = ctx["foundation"].get("design_summary", {})
    if isinstance(summ, dict):
        res.add("h", "Overlapping isolated footings", "green" if not summ.get("overlaps") else "amber",
                str(summ.get("overlaps", 0)), "0", "src/foundation_design.py overlaps", "see docs/conflicts.md")
        chk = summ.get("superposition_check")
        if chk:
            res.add("h", "Case superposition vs 11_Joint_Reactions", "green", f"max difference {chk['max_difference']:.4f}",
                    f"{chk['rows_checked']} rows", "11_Joint_Reactions.csv")
    if ctx["foundation"].get("type") == "UNRESOLVED":
        res.add("h", "Type of foundation", "amber", "UNRESOLVED", "", "foundation.type", "see docs/unresolved.md")


def review_items(res: QAResult) -> None:
    n = 0
    for line in DECISIONS.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if "|" in line else []
        if len(cells) >= 4 and cells[-1].replace("*", "").strip().lower().startswith("yes"):  # flag may be **yes**
            n += 1
            res.add("f", f"Decision {cells[0].lstrip('- ').strip()} {cells[1]}", "amber", cells[2][:300], "",
                    "docs/decisions_taken.md")
    for file in ("code_limits.yaml", "nbc105_drift.yaml", "foundation_design.yaml"):
        text = yaml.safe_load((CONFIG / file).read_text(encoding="utf-8"))
        for path, node in _walk_review(text):
            n += 1
            text = "; ".join(f"{k}: {v}" for k, v in node.items()
                             if k != "needs_engineer_review" and not isinstance(v, (dict, list)))
            res.add("f", f"config/{file}: {path}", "amber", text[:400], "", f"config/{file} needs_engineer_review")
    if n == 0:
        res.add("f", "Items needing engineer review", "green", "none")


def _walk_review(node: Any, path: str = ""):
    if isinstance(node, dict):
        if node.get("needs_engineer_review") is True:
            yield path, node
        for k, v in node.items():
            yield from _walk_review(v, f"{path}.{k}" if path else str(k))


def deferred(res: QAResult, ctx: dict[str, Any]) -> None:
    status = br.contract_status(ctx)
    reasons = {}
    for line in DEFERRED_MD.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\|\s*`([^`]+)`\s*\|\s*(.*?)\s*\|$", line)
        if m:
            reasons[m.group(1)] = m.group(2)
    keys = status.get("DEFERRED", [])
    for key in keys:
        res.add("g", key, "amber", reasons.get(key, "(no reason in docs/deferred.md)"), "", "docs/deferred.md")
    for key in sorted(set(reasons) - set(keys)):
        res.add("g", key, "amber", reasons[key], "", "docs/deferred.md", "listed, not referenced by this report")
    if not reasons and not keys:
        res.add("g", "DEFERRED items", "green", "none")


# ------------------------------------------------------------------------------------------------ report
def render_html(res: QAResult, meta: dict[str, Any]) -> str:
    colours = {"green": "#1e7b34", "amber": "#b26a00", "red": "#b00020"}
    out = ["<!DOCTYPE html><html><head><meta charset='utf-8'>",
           f"<title>QA report - {html.escape(res.project)}</title><style>",
           "body{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#222}"
           "table{border-collapse:collapse;width:100%;margin-bottom:20px;font-size:13px}"
           "th,td{border:1px solid #ccc;padding:4px 6px;vertical-align:top;text-align:left}"
           "th{background:#f2f2f2}.badge{color:#fff;padding:1px 6px;border-radius:3px;font-weight:600}",
           "</style></head><body>",
           f"<h1>QA report: {html.escape(res.project)}</h1>",
           f"<p>Overall: <span class='badge' style='background:{colours[res.overall]}'>{res.overall.upper()}</span> "
           f"&nbsp; red {sum(c.status == 'red' for c in res.checks)}, amber {sum(c.status == 'amber' for c in res.checks)}, "
           f"green {sum(c.status == 'green' for c in res.checks)}</p>",
           "<p>" + " &middot; ".join(f"{html.escape(k)}: {html.escape(str(v))}" for k, v in meta.items()) + "</p>"]
    for key, title in SECTIONS.items():
        rows = [c for c in res.checks if c.section == key]
        out.append(f"<h2>({key}) {html.escape(title)}</h2><table><tr><th>Status</th><th>Check</th><th>Value</th>"
                   "<th>Limit / reference</th><th>Source</th><th>Note</th></tr>")
        for c in rows:
            out.append(f"<tr><td><span class='badge' style='background:{colours[c.status]}'>{c.status}</span></td>"
                       + "".join(f"<td>{html.escape(str(x))}</td>" for x in (c.name, c.value, c.limit, c.source, c.note))
                       + "</tr>")
        out.append("</table>")
    out.append("</body></html>")
    return "\n".join(out)


def run(project: str, use_word: bool = True, out_root: Path = br.BUILD, existing: bool = False) -> QAResult:
    """Build the report (or, with existing=True, use the last build of build/<NAME>) and write the QA report."""
    cfg = pc.load(project)
    paths = br.project_paths(project)
    if existing:
        build = br.load_build(project, out_root)
        use_word = build.pdf is not None
    else:
        build = br.build(project, out_root=out_root, use_word=use_word)
    out = out_root / project
    context_json = out / "context" / "context.json"
    ctx = json.loads(context_json.read_text(encoding="utf-8"))
    res = QAResult(project)
    integrity(res, build, use_word)
    contract(res, ctx, build.docx, context_json)
    engineering(res, ctx, paths, cfg)
    mrsm_scale_factor(res, ctx)
    beam_deflection(res, ctx)
    slab_design(res, ctx)
    footings(res, ctx, paths)
    model_consistency(res, paths)
    etabs_version(res, paths)
    review_items(res)
    deferred(res, ctx)
    meta = {"report": build.docx.name, "pdf": build.pdf.name if build.pdf else "not built (--no-word)",
            "template version": br.template_version(build.docx),
            "commit": br._git("rev-parse", "--short", "HEAD")}
    res.html = out / "qa_report.html"
    res.html.write_text(render_html(res, meta), encoding="utf-8")
    (out / "qa_report.json").write_text(json.dumps({"project": project, "overall": res.overall, "meta": meta,
                                                    "checks": [asdict(c) for c in res.checks]}, indent=1),
                                        encoding="utf-8")
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="QA report for one project (TASKS T11)")
    ap.add_argument("--project", required=True, help="project name: sample or a folder under projects/")
    ap.add_argument("--no-word", action="store_true", help="skip the Word step (TOC and PDF are not checked)")
    ap.add_argument("--strict", action="store_true", help="exit 1 when any line is red")
    args = ap.parse_args(argv)
    res = run(args.project, use_word=not args.no_word)
    counts = {k: sum(c.status == k for c in res.checks) for k in ORDER}
    print(f"[{res.overall.upper()}] {res.html.relative_to(ROOT).as_posix()}: red {counts['red']}, "
          f"amber {counts['amber']}, green {counts['green']}")
    for c in res.checks:
        if c.status == "red":
            print(f"  RED ({c.section}) {c.name}: {c.value} {c.note}".rstrip())
    return 1 if args.strict and res.overall == "red" else 0


if __name__ == "__main__":
    raise SystemExit(main())
