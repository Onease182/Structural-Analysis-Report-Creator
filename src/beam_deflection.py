"""Beam deflection check by span/depth ratio per IS 456:2000 cl. 23.2 (TASKS T5).

Every beam of 15_Frame_Connectivity.csv (except the excluded sections, config/is456.yaml) is checked:
effective span per cl. 22.2, basic L/d per cl. 23.2.1 (a), tension modification factor Kt (Fig. 4) from
fs = 0.58 fy Ast_req / Ast_prov, compression and flange factors 1.0 (owner 2026-12-17), permissible L/d =
basic x factors, check provided L/d <= permissible. Ast required = AsBot at mid-span (AsTop at the support end
for a cantilever) from 08_Beam_Design.csv; Ast provided = the bar ladder of generate_sls_drift_report.py (D10).

A beam whose data is missing or ambiguous is UNRESOLVED with its reason, never guessed. Support types: the
workbook default applies to beams with a column at both ends; any other beam needs a row on the workbook sheet
'Beam Supports'.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Callable

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "is456.yaml"
SUPPORT_TYPES = ("Simply supported", "Continuous", "Cantilever")
_TOL = 1e-6


def load_config(path: Path = CONFIG) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["beam_deflection"]


# ------------------------------------------------------------------ formulas (config/is456.yaml)
def tension_factor(fs: float, pt: float, cfg: dict[str, Any]) -> float:
    """Kt of IS 456 Fig. 4 (cl. 23.2.1 c), capped at cfg max."""
    t = cfg["tension_factor"]
    if pt <= 0:
        raise ValueError(f"pt must be > 0, got {pt}")
    den = t["a"] + t["b"] * fs - t["c"] * math.log10(1.0 / pt)
    return float(t["max"]) if den <= 0 else min(float(t["max"]), 1.0 / den)


def effective_span(kind: str, cc: float, clear: float, d: float, w_i: float | None, w_j: float | None,
                   disc_i: bool, disc_j: bool, cfg: dict[str, Any]) -> tuple[float, str]:
    """Effective span (mm) per cl. 22.2 and the rule used. Widths in mm (None = free end, cantilever only)."""
    es = cfg["effective_span"]
    if kind == "Cantilever":
        w = w_i if w_i is not None else w_j
        return max(clear + d / 2.0, clear + w / 2.0), "cl. 22.2 (c): max(clear + d/2, to centre of support)"
    if kind == "Simply supported":
        return min(clear + d, cc), "cl. 22.2 (a): min(clear + d, c/c)"
    limit = min(clear / es["narrow_support"]["clear_span_fraction"], es["narrow_support"]["max_width_mm"])
    if max(w_i, w_j) < limit:
        return min(clear + d, cc), "cl. 22.2 (b): narrow supports, min(clear + d, c/c)"
    if disc_i and disc_j:
        return clear + max(min(d / 2.0, w_i / 2.0), min(d / 2.0, w_j / 2.0)), \
            "cl. 22.2 (b) 2: single span, clear + min(d/2, support/2)"
    if disc_i or disc_j:
        w = w_i if disc_i else w_j
        return clear + min(d / 2.0, w / 2.0), "cl. 22.2 (b) 2: end span, clear + min(d/2, support/2)"
    return clear, "cl. 22.2 (b) 1: intermediate span, clear span"


class Unresolved(Exception):
    """A beam that cannot be checked; the message is the reason."""


def check_section(kind: str, L: float, b: float, D: float, cover: float, ast_req: float, ast_prov: float,
                  fy: float, cfg: dict[str, Any]) -> dict[str, Any]:
    """Span/depth check of one rectangular section (all lengths mm, areas mm2, fy N/mm2)."""
    if L / 1000.0 > cfg["span_limit_m"]["value"] + _TOL:
        raise Unresolved(f"effective span {L / 1000:.2f} m > {cfg['span_limit_m']['value']} m "
                         f"({cfg['span_limit_m']['clause']} reduction not implemented)")
    d = D - cover
    basic = float(cfg["basic_span_depth"]["values"][kind])
    fs = cfg["steel_stress"]["factor"] * fy * ast_req / ast_prov
    pt = 100.0 * ast_prov / (b * d)
    kt = tension_factor(fs, pt, cfg)
    kc = float(cfg["compression_factor"]["value"])
    kf = float(cfg["flange_factor"]["value"])
    perm = basic * kt * kc * kf
    prov = L / d
    return {"support": kind, "L_mm": L, "b_mm": b, "D_mm": D, "d_mm": d, "basic": basic, "ast_req": ast_req,
            "ast_prov": ast_prov, "pt": pt, "fs": fs, "kt": kt, "kc": kc, "kf": kf, "permissible": perm,
            "provided": prov, "ratio": prov / perm, "ok": prov <= perm}


# ------------------------------------------------------------------ geometry from the ETABS tables
def _csv(tables: Path, name: str) -> pd.DataFrame:
    p = tables / f"{name}.csv"
    if not p.exists():
        raise FileNotFoundError(f"{p}: needed by the beam deflection check (TASKS T5)")
    return pd.read_csv(p)


def _need(df: pd.DataFrame, cols: set[str], name: str) -> None:
    miss = cols - set(df.columns)
    if miss:
        raise ValueError(f"{name}.csv: columns {sorted(miss)} missing (has {list(df.columns)})")


def column_angles(e2k_text: str) -> dict[tuple[str, str], float]:
    """(story, column label) -> LINEASSIGN ANG in degrees, only where the .e2k states one (ETABS default 0)."""
    out = {}
    for m in re.finditer(r'^\s*LINEASSIGN\s+"([^"]+)"\s+"([^"]+)"(.*)$', e2k_text, re.M):
        a = re.search(r'\bANG\s+(-?[\d.]+)', m.group(3))
        if a:
            out[(m.group(2), m.group(1))] = float(a.group(1))
    return out


def check_project(tables: Path, e2k_text: str, fy_by_section: dict[str, float], default_support: str | None,
                  overrides: list[dict[str, Any]], cover_mm: float, pick: Callable[[float], tuple[Any, int] | None],
                  cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Check every beam. Returns {rows, unresolved, excluded, governing}."""
    cfg = cfg or load_config()
    conn = _csv(tables, "15_Frame_Connectivity"); _need(conn, {"UniqueName", "Story", "BeamBay", "UniquePtI", "UniquePtJ", "Length"}, "15_Frame_Connectivity")
    cols = _csv(tables, "15b_Column_Connectivity"); _need(cols, {"UniqueName", "Story", "ColumnBay", "UniquePtI", "UniquePtJ"}, "15b_Column_Connectivity")
    assign = _csv(tables, "17_Frame_Assignments"); _need(assign, {"UniqueName", "DesignSect"}, "17_Frame_Assignments")
    rect = _csv(tables, "22b_Frame_Sect_Rect"); _need(rect, {"Name", "t2", "t3"}, "22b_Frame_Sect_Rect")
    joints = _csv(tables, "14_Joint_Coordinates"); _need(joints, {"Joint", "GlobalX", "GlobalY"}, "14_Joint_Coordinates")
    design = _csv(tables, "08_Beam_Design"); _need(design, {"Story", "Label", "Location", "AsTop", "AsBot"}, "08_Beam_Design")

    sect_of = dict(zip(assign["UniqueName"].astype(int), assign["DesignSect"].astype(str)))
    dims = {str(r.Name): (float(r.t2) * 1000.0, float(r.t3) * 1000.0) for r in rect.itertuples()}
    xy = {int(r.Joint): (float(r.GlobalX), float(r.GlobalY)) for r in joints.itertuples()}
    angles = column_angles(e2k_text)
    excluded_words = [w.lower() for w in cfg["excluded_section_words"]]

    def excluded(section: str) -> bool:
        return any(w in section.lower() for w in excluded_words)

    beams = []
    for r in conn.itertuples():
        sect = sect_of.get(int(r.UniqueName))
        if sect is None:
            raise ValueError(f"17_Frame_Assignments.csv: no row for beam UniqueName {r.UniqueName}")
        beams.append({"story": str(r.Story), "label": str(r.BeamBay), "uid": int(r.UniqueName), "section": sect,
                      "i": int(r.UniquePtI), "j": int(r.UniquePtJ), "cc": float(r.Length) * 1000.0})
    checked = [b for b in beams if not excluded(b["section"])]
    out_excluded = [f"{b['story']} {b['label']} ({b['section']})" for b in beams if excluded(b["section"])]

    def unit(b: dict[str, Any]) -> tuple[float, float]:
        (x1, y1), (x2, y2) = xy[b["i"]], xy[b["j"]]
        n = math.hypot(x2 - x1, y2 - y1)
        if n == 0:
            raise Unresolved("beam ends have the same plan coordinates")
        return (x2 - x1) / n, (y2 - y1) / n

    col_at: dict[int, list[Any]] = {}
    for c in cols.itertuples():
        for pt in (int(c.UniquePtI), int(c.UniquePtJ)):
            col_at.setdefault(pt, []).append(c)

    def column_width(c: Any, u: tuple[float, float]) -> float:
        sect = sect_of.get(int(c.UniqueName))
        if sect not in dims:
            raise Unresolved(f"column {c.Story} {c.ColumnBay}: section {sect!r} not in 22b_Frame_Sect_Rect.csv")
        t2, t3 = dims[sect]
        if abs(t2 - t3) < _TOL:
            return t2
        a = math.radians(angles.get((str(c.Story), str(c.ColumnBay)), 0.0))
        dot = abs(u[0] * math.cos(a) + u[1] * math.sin(a))
        if abs(dot - 1) < 1e-3:
            return t3
        if dot < 1e-3:
            return t2
        raise Unresolved(f"column {c.Story} {c.ColumnBay} ({sect}) is not aligned with the beam axis")

    def support(b: dict[str, Any], pt: int, u: tuple[float, float]) -> tuple[float | None, bool, bool]:
        """(width mm or None, has column, discontinuous) at end joint pt."""
        others = [o for o in checked if o is not b and pt in (o["i"], o["j"]) and o["story"] == b["story"]]
        inline = [o for o in others if abs(abs(sum(p * q for p, q in zip(u, unit(o)))) - 1) < 1e-3]
        across = [o for o in others if o not in inline]
        if pt in col_at:
            return min(column_width(c, u) for c in col_at[pt]), True, not inline
        # a beam whose span passes through this point carries it (ETABS meshes at intersections without a joint)
        px, py = xy[pt]
        for o in checked:
            if o is b or o["story"] != b["story"] or o in others:
                continue
            (x1, y1), (x2, y2) = xy[o["i"]], xy[o["j"]]
            seg = math.hypot(x2 - x1, y2 - y1)
            if seg == 0:
                continue
            t = ((px - x1) * (x2 - x1) + (py - y1) * (y2 - y1)) / seg ** 2
            if 0 < t < 1 and abs((x2 - x1) * (py - y1) - (y2 - y1) * (px - x1)) / seg < 1e-3:
                across.append(o)
        widths = [dims[o["section"]][0] for o in across if o["section"] in dims]
        return (min(widths) if widths else None), False, not inline

    over = {(str(o.get("Story", "")).strip(), str(o.get("Beam label", "")).strip()): str(o.get("Support type", "")).strip()
            for o in overrides or []}
    for key, kind in over.items():
        if kind not in SUPPORT_TYPES:
            raise ValueError(f"workbook sheet 'Beam Supports' {key}: support type {kind!r} not one of {SUPPORT_TYPES}")

    def as_mm2(story: str, label: str, loc: str, col: str) -> float:
        rows = design[(design["Story"].astype(str) == story) & (design["Label"].astype(str) == label)
                      & (design["Location"].astype(str) == loc)]
        if rows.empty or rows[col].isna().all():
            raise Unresolved(f"08_Beam_Design.csv: no {col} at {loc}")
        return float(rows[col].max()) * 1e6

    rows, unresolved = [], []
    for b in checked:
        name = f"{b['story']} {b['label']}"
        try:
            if b["section"] not in dims:
                raise Unresolved(f"section {b['section']!r} not in 22b_Frame_Sect_Rect.csv")
            bw, D = dims[b["section"]]
            fy = fy_by_section.get(b["section"])
            if fy is None:
                raise Unresolved(f"no rebar fy for section {b['section']!r} in the .e2k")
            u = unit(b)
            wi, ci, disc_i = support(b, b["i"], u)
            wj, cj, disc_j = support(b, b["j"], u)
            kind = over.get((b["story"], b["label"]))
            if kind is None:
                if not (ci and cj):
                    raise Unresolved("an end is not on a column (cantilever or beam on a beam): declare the support "
                                     "type on the workbook sheet 'Beam Supports'")
                if default_support not in SUPPORT_TYPES:
                    raise Unresolved(f"workbook design.beam_support_default {default_support!r} not one of {SUPPORT_TYPES}")
                kind = default_support
            d = D - cover_mm
            if kind == "Cantilever":
                if ci == cj:
                    raise Unresolved("declared Cantilever but not exactly one end is on a column")
                wi, wj = (wi, None) if ci else (None, wj)
                w = wi if ci else wj
                clear = b["cc"] - w / 2.0
                ast_req = as_mm2(b["story"], b["label"], "End-I" if ci else "End-J", "AsTop")
            else:
                if wi is None or wj is None:
                    raise Unresolved(f"declared {kind} but end {'I' if wi is None else 'J'} has no support")
                clear = b["cc"] - wi / 2.0 - wj / 2.0
                ast_req = as_mm2(b["story"], b["label"], "Middle", "AsBot")
            L, rule = effective_span(kind, b["cc"], clear, d, wi, wj, disc_i, disc_j, cfg)
            p = pick(ast_req)
            if p is None:
                raise Unresolved(f"no bar ladder combination covers Ast {ast_req:.0f} mm2")
            res = check_section(kind, L, bw, D, cover_mm, ast_req, float(p[1]), fy, cfg)
            res.update({"story": b["story"], "beam": b["label"], "section": b["section"], "cc_mm": b["cc"],
                        "clear_mm": clear, "span_rule": rule, "bars": p[0], "fy": fy})
            rows.append(res)
        except Unresolved as e:
            unresolved.append({"beam": name, "reason": str(e)})
    governing = max(rows, key=lambda r: r["ratio"]) if rows else None
    return {"rows": rows, "unresolved": unresolved, "excluded": out_excluded, "governing": governing}
