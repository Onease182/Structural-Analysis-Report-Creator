"""NBC 105:2025 drift / displacement / torsion / building-separation logic (clauses 5.5, 5.4.2, 6.5).

Pure calculation, no rendering. Every number comes from ETABS tables, the .e2k, or config/nbc105_drift.yaml.
Nothing is assumed: when a needed input is missing the function raises or returns an explicit
"UNRESOLVED" status instead of falling back to a default.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "nbc105_drift.yaml"


def nk(s: Any) -> str:
    """Normalise a case / pattern name so 'EQY - ULS' and 'EQY-ULS' match."""
    return re.sub(r"[\s_\-]+", "", str(s)).lower()


def load_config(path: Path | None = None) -> dict:
    p = Path(path) if path else CONFIG_PATH
    if not p.exists():
        raise SystemExit(f"NBC 105 drift configuration not found: {p}")
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def kd_for_stories(cfg: dict, n_stories: int) -> float:
    """Deflection scale factor kd of Table 6-1 for the number of stories (6 = '6 or more')."""
    if n_stories < 1:
        raise ValueError("number of stories must be >= 1")
    table = {int(k): float(v) for k, v in cfg["kd"]["by_storeys"].items()}
    return table[min(n_stories, max(table))]


# ----------------------------------------------------------------------------
# Accidental-eccentricity steps (which ETABS step is the load at the centre of mass?)
# ----------------------------------------------------------------------------
_SEISMIC = re.compile(r'^\s*SEISMIC\s+"(?P<name>[^"]+)"\s+"[^"]*"\s+.*?DIR\s+"(?P<dir>[^"]+)"(?:\s+ECC\s+(?P<ecc>[\d.]+))?', re.M)
_LOADPAT = re.compile(r'^\s*LOADCASE\s+"(?P<case>[^"]+)"\s+LOADPAT\s+"(?P<pat>[^"]+)"', re.M)


def parse_eccentricity_steps(e2k_text: str) -> dict[str, dict]:
    """{normalised load case: {pattern, tokens, ecc, cm_step}} from the .e2k.

    `DIR "X X+ECC X-ECC"` lists the result steps in order; the token without +ECC/-ECC is the load applied
    at the centre of mass. cm_step is its 1-based position (None if there is not exactly one such token).
    """
    patterns = {}
    for m in _SEISMIC.finditer(e2k_text):
        tokens = m["dir"].split()
        plain = [i + 1 for i, t in enumerate(tokens) if not re.search(r"[+\-]|ECC", t, re.I)]
        patterns[nk(m["name"])] = {"pattern": m["name"], "tokens": tokens,
                                   "ecc": float(m["ecc"]) if m["ecc"] else None,
                                   "cm_step": plain[0] if len(plain) == 1 else None}
    pats_by_case: dict[str, list[str]] = {}
    for m in _LOADPAT.finditer(e2k_text):
        pats_by_case.setdefault(nk(m["case"]), []).append(nk(m["pat"]))
    out = {}
    for case, pats in pats_by_case.items():
        if len(pats) == 1 and pats[0] in patterns:
            out[case] = patterns[pats[0]]
    for key, info in patterns.items():                       # a case named like its pattern
        out.setdefault(key, info)
    return out


def find_e2k(model_filename: str | None, search_dirs: list[Path]) -> Path | None:
    """The .e2k whose stem equals the stem of the extracted model file (no guessing between several)."""
    if not model_filename:
        return None
    stem = Path(str(model_filename).replace("\\", "/")).stem.lower()
    hits = [p for d in search_dirs if d.is_dir() for p in d.glob("*.e2k") if p.stem.lower() == stem]
    return hits[0] if len(hits) == 1 else None


def cm_step_from_data(jdisp: pd.DataFrame, case: str, comp: str, tol_mm: float = 0.01) -> dict:
    """Identify the zero-eccentricity step from the results themselves.

    For a case with steps (X, X+ECC, X-ECC) the linear results satisfy u1 = (u2 + u3) / 2 at every joint.
    Returns {"step", "err_mm", "other_err_mm"}; step is None when the case does not have exactly 3 steps
    or no step satisfies the relation within tol_mm.
    """
    sub = jdisp[(jdisp["OutputCase"].map(nk) == nk(case)) & (jdisp["Story"].astype(str).str.lower() != "base")]
    piv = sub.pivot_table(index="UniqueName", columns="StepNumber", values=comp)
    if piv.shape[1] != 3:
        return {"step": None, "err_mm": None, "other_err_mm": None}
    errs = {}
    for k in piv.columns:
        o = [c for c in piv.columns if c != k]
        errs[int(k)] = float((piv[k] - (piv[o[0]] + piv[o[1]]) / 2).abs().max() * 1000)
    best = min(errs, key=errs.get)
    others = min(v for k, v in errs.items() if k != best)
    ok = errs[best] <= tol_mm and others > 10 * max(errs[best], 1e-9)
    return {"step": best if ok else None, "err_mm": errs[best], "other_err_mm": others}


# ----------------------------------------------------------------------------
# Torsion (clauses 5.4.2.1 / 5.4.2.2)
# ----------------------------------------------------------------------------
def end_displacements(jdisp: pd.DataFrame, case: str, comp: str) -> pd.DataFrame:
    """Per story and step: maximum and MINIMUM joint displacement (mm) along the load direction.

    Both come from the joint displacement table (every joint of the story), not from ETABS' average.
    The sign is taken so that the dominant displacement of the story is positive.
    """
    sub = jdisp[(jdisp["OutputCase"].map(nk) == nk(case)) & (jdisp["Story"].astype(str).str.lower() != "base")]
    rows = []
    for (story, step), g in sub.groupby(["Story", "StepNumber"], sort=False):
        u = pd.to_numeric(g[comp], errors="coerce") * 1000
        ok = u.notna()
        if ok.sum() < 2:
            continue
        g, u = g[ok], u[ok]
        if u.mean() < 0:
            u = -u
        imax, imin = u.idxmax(), u.idxmin()
        rows.append({"Story": str(story), "Step": int(step), "Max": float(u.max()), "Min": float(u.min()),
                     "MaxJoint": str(g.loc[imax, "UniqueName"]), "MinJoint": str(g.loc[imin, "UniqueName"]),
                     "N": int(ok.sum()), "Ratio": float(u.max() / u.min()) if u.min() > 0 else math.inf})
    return pd.DataFrame(rows, columns=["Story", "Step", "Max", "Min", "MaxJoint", "MinJoint", "N", "Ratio"])


def torsion_check(jdisp: pd.DataFrame, story_avg: pd.DataFrame | None, cases: dict[str, str], cfg: dict,
                  ecc_map: dict[str, dict] | None) -> dict[str, dict]:
    """Torsional irregularity per direction, on the centre-of-mass step (clause 5.4.2.1)."""
    lim, ext = cfg["torsion"]["irregular_ratio"], cfg["torsion"]["extreme_ratio"]
    out: dict[str, dict] = {}
    for d, case in cases.items():
        comp = "Ux" if d == "X" else "Uy"
        df = end_displacements(jdisp, case, comp)
        if df.empty:
            continue
        data = cm_step_from_data(jdisp, case, comp)
        e2k = (ecc_map or {}).get(nk(case))
        n_steps = int(df["Step"].nunique())
        cm, basis, resolved = None, "", True
        if e2k and e2k["cm_step"] is not None:
            cm = e2k["cm_step"]
            basis = f".e2k DIR \"{' '.join(e2k['tokens'])}\" step {cm}"
            if data["step"] is not None and data["step"] != cm:
                basis += f"; WARNING data check points to step {data['step']}"
                resolved = False
            elif data["step"] == cm:
                basis += f"; confirmed by results (u1 = (u2+u3)/2, max error {data['err_mm']:.4f} mm)"
        elif data["step"] is not None:
            cm, basis = data["step"], f"results only (u1 = (u2+u3)/2, max error {data['err_mm']:.4f} mm); no .e2k map"
        elif n_steps == 1 and e2k and e2k["ecc"] is None:
            cm, basis = int(df["Step"].iloc[0]), "single step, .e2k case has no eccentricity"
        else:
            resolved = False
            basis = "UNRESOLVED: the centre-of-mass step could not be identified (provide the .e2k)"
        stories = []
        for story, g in df.groupby("Story", sort=False):
            env = g.loc[g["Ratio"].idxmax()]
            row = {"story": story, "env_ratio": float(env["Ratio"]), "env_step": int(env["Step"]),
                   "env_dmax": float(env["Max"]), "env_dmin": float(env["Min"])}
            c = g[g["Step"] == cm] if cm is not None else g.iloc[0:0]
            if not c.empty:
                c = c.iloc[0]
                row.update(dmax=float(c["Max"]), dmin=float(c["Min"]), ratio=float(c["Ratio"]),
                           max_joint=c["MaxJoint"], min_joint=c["MinJoint"], n_joints=int(c["N"]))
                if story_avg is not None and not story_avg.empty:      # cross-check with ETABS Max / Avg
                    s = story_avg[(story_avg["OutputCase"].map(nk) == nk(case)) & (story_avg["Story"].astype(str) == story)
                                  & (story_avg["StepNumber"] == cm) & (story_avg["Direction"].astype(str).str.upper().str[0] == d)]
                    if len(s):
                        mx, av = float(s["Maximum"].abs().iloc[0]) * 1000, float(s["Average"].abs().iloc[0]) * 1000
                        mn = 2 * av - mx
                        row.update(etabs_dmax=mx, etabs_dmin=mn, etabs_ratio=mx / mn if mn > 0 else math.inf)
            stories.append(row)
        rated = [s for s in stories if "ratio" in s]
        rec: dict[str, Any] = {"case": case, "cm_step": cm, "basis": basis, "resolved": resolved, "stories": stories,
                               "n_steps": n_steps, "limit": lim, "extreme": ext}
        if rated and resolved:
            g = max(rated, key=lambda s: s["ratio"])
            r = g["ratio"]
            rec.update(story=g["story"], dmax=g["dmax"], dmin=g["dmin"], ratio=r,
                       status="OK" if r <= lim else "NOT OK",
                       category="none" if r <= lim else ("irregular" if r <= ext else "extreme"))
        else:
            rec.update(status="UNRESOLVED", category=None)
        out[d] = rec
    return out


# ----------------------------------------------------------------------------
# Design deflection profile and building separation (clauses 5.5.1, 5.5.2)
# ----------------------------------------------------------------------------
def design_deflection_profile(jdisp: pd.DataFrame, case: str, comp: str, scale: float,
                              elevations_mm: dict[str, float]) -> dict[float, float]:
    """{elevation (mm): design horizontal deflection (mm)}: the maximum joint displacement of the story over all
    steps (so the accidental-eccentricity steps are included), multiplied by `scale` (Rmu for ULS, 1 for SLS).
    The base is 0. Raises KeyError when a story has no displacement result (nothing is filled in)."""
    sub = jdisp[(jdisp["OutputCase"].map(nk) == nk(case)) & (jdisp["Story"].astype(str).str.lower() != "base")]
    prof = {0.0: 0.0}
    for story, z in elevations_mm.items():
        g = sub[sub["Story"].astype(str) == story]
        if g.empty:
            raise KeyError(f"no displacement result for {story} / {case}")
        prof[float(z)] = float(pd.to_numeric(g[comp], errors="coerce").abs().max() * 1000 * scale)
    return dict(sorted(prof.items()))


def _interp(profile: dict[float, float], z: float) -> float:
    zs = sorted(profile)
    if z <= zs[0]:
        return profile[zs[0]]
    for a, b in zip(zs, zs[1:]):
        if a <= z <= b:
            return profile[a] + (profile[b] - profile[a]) * (z - a) / (b - a) if b > a else profile[a]
    raise ValueError("elevation above the top of the building")


def separation_required(d1: float, d2: float) -> float:
    """Clause 5.5.2: minimum separation, SRSS of the two design deflections."""
    return math.sqrt(d1 * d1 + d2 * d2)


def separation_check(prof_a: dict[float, float], prof_b: dict[float, float], provided_mm: float | None) -> dict:
    """Required separation at every floor level of either building up to the lower roof (pounding is only
    possible where both buildings exist); displacements between floor levels are linearly interpolated."""
    top = min(max(prof_a), max(prof_b))
    levels = sorted({z for z in list(prof_a) + list(prof_b) if 0 < z <= top})
    rows = []
    for z in levels:
        da, db = _interp(prof_a, z), _interp(prof_b, z)
        rows.append({"elevation_mm": z, "D1": da, "D2": db, "required": separation_required(da, db)})
    gov = max(rows, key=lambda r: r["required"]) if rows else None
    status = "UNRESOLVED" if (provided_mm is None or gov is None) else ("OK" if provided_mm >= gov["required"] else "NOT OK")
    return {"rows": rows, "governing": gov, "provided_mm": provided_mm, "status": status}


# ----------------------------------------------------------------------------
# Adjacent blocks (inputs/building_separation.yaml) and force-input cross-check
# ----------------------------------------------------------------------------
def story_elevations_mm(story_defs: pd.DataFrame) -> dict[str, float]:
    """{story: elevation of its top (mm)} from ETABS Story Definitions (rows listed top -> bottom, Height in m)."""
    d = story_defs.iloc[::-1]
    z, out = 0.0, {}
    for s, h in zip(d["Story"], d["Height"]):
        z += float(h) * 1000
        out[str(s)] = z
    return out


def load_adjacent_blocks(yaml_path: Path | None, base_dir: Path) -> list[dict]:
    """Adjacent blocks declared by the engineer. Nothing is invented: a block without tables or an explicit
    design-deflection list is rejected. Returns [{name, profiles{X,Y}, provided{X,Y}, source}]."""
    if yaml_path is None or not Path(yaml_path).exists():
        return []
    data = yaml.safe_load(Path(yaml_path).read_text(encoding="utf-8")) or {}
    out = []
    for b in data.get("adjacent_blocks") or []:
        name = b.get("name") or "Adjacent block"
        provided = {d: (None if (b.get("separation_mm") or {}).get(d) is None else float(b["separation_mm"][d])) for d in "XY"}
        if b.get("uls_tables"):
            if b.get("rmu") is None:
                raise SystemExit(f"{name}: 'rmu' (ductility factor of that block, cl. 5.5.1.1) must be given with uls_tables")
            folder = (base_dir / b["uls_tables"]) if not Path(b["uls_tables"]).is_absolute() else Path(b["uls_tables"])
            jd = pd.read_csv(folder / "32_Joint_Displacements.csv")
            sd = pd.read_csv(folder / "12_Story_Definitions.csv")
            elev = story_elevations_mm(sd)
            missing = [k for k in ("case_x", "case_y") if not b.get(k)]
            if missing:
                raise SystemExit(f"{name}: {', '.join(missing)} (ETABS load case names of that block's model) "
                                 "must be given with uls_tables")
            cases = {"X": b["case_x"], "Y": b["case_y"]}
            profiles = {d: design_deflection_profile(jd, cases[d], "Ux" if d == "X" else "Uy", float(b["rmu"]), elev) for d in "XY"}
            src = f"{folder} (ULS tables x Rmu = {b['rmu']:g})"
        elif b.get("design_deflection_mm"):
            profiles = {d: {0.0: 0.0} for d in "XY"}
            for r in b["design_deflection_mm"]:
                for d in "XY":
                    profiles[d][float(r["elevation_mm"])] = float(r[d])
            profiles = {d: dict(sorted(p.items())) for d, p in profiles.items()}
            src = "design deflections supplied by the engineer (inputs/building_separation.yaml)"
        else:
            raise SystemExit(f"{name}: give either 'uls_tables' (+ 'rmu') or 'design_deflection_mm'")
        out.append({"name": name, "profiles": profiles, "provided": provided, "source": src})
    return out


_SHEARCOEFF = re.compile(r'^\s*SEISMIC\s+"(?P<name>[^"]+)".*?SHEARCOEFF\s+(?P<c>[\d.Ee+\-]+)', re.M)


def uls_coefficient_crosscheck(e2k_text: str, rmu: float, omega_u: float, ch: float, z_i_config: float) -> list[dict]:
    """Advisory: ETABS 'User Coefficient' Cd = Ch * Z * I / (Rmu * Omega_u) implies Z*I; compare with the project Z*I."""
    rows = []
    for m in _SHEARCOEFF.finditer(e2k_text):
        cd = float(m["c"])
        zi = cd * rmu * omega_u / ch
        rows.append({"pattern": m["name"], "cd": cd, "implied_zi": zi, "config_zi": z_i_config,
                     "differs": abs(zi - z_i_config) / z_i_config > 0.03})
    return rows
