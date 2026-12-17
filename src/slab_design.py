"""Slab design per IS 456:2000 (TASKS T6): two-way panels by Annex D Table 26, one-way panels by Table 12,
cantilever slabs (one free edge) by w l^2 / 2; flexure, minimum steel, spacing, shear (cl. 40) and span/depth
(cl. 23.2). Rules and values: config/is456_slab.yaml (+ config/is456.yaml for Fig. 4 and cl. 22.2 spans).

Panels are the floor objects of 16b_Floor_Connectivity.csv (rectangular, axis-aligned; others UNRESOLVED). An edge is
continuous when another floor panel of the storey runs along all of it, supported when every part of it is on a
beam (hidden beams included) or continuous, free otherwise. Loads: self-weight of the slab section and the area
loads (AREALOAD) of the .e2k, by pattern type. A panel that cannot be designed is UNRESOLVED with its reason.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

import src.beam_deflection as bd

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "is456_slab.yaml"
FOUNDATION_CONFIG = ROOT / "config" / "foundation_design.yaml"
FORCE_TO_N = {"N": 1.0, "KN": 1000.0}
LENGTH_TO_MM = {"MM": 1.0, "CM": 10.0, "M": 1000.0}
_EPS = 1e-6


class Unresolved(Exception):
    """A panel that cannot be designed; the message is the reason."""


def load_config(path: Path = CONFIG) -> dict[str, Any]:
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg["tau_c_table_19"] = yaml.safe_load(FOUNDATION_CONFIG.read_text(encoding="utf-8"))["shear"]["tau_c_table_19"]
    return cfg


# ------------------------------------------------------------------ tables and formulas
def _interp(xs: list[float], ys: list[float], x: float) -> float:
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    for (x0, y0), (x1, y1) in zip(zip(xs, ys), zip(xs[1:], ys[1:])):
        if x0 <= x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    raise AssertionError("unreachable")


def table_26(case: int, ratio: float, cfg: dict[str, Any]) -> dict[str, float | None]:
    """alpha_x-, alpha_x+, alpha_y-, alpha_y+ of Table 26 for ly/lx = ratio (1.0 ... 2.0)."""
    t = cfg["table_26"]
    if not 1.0 - _EPS <= ratio <= 2.0 + _EPS:
        raise ValueError(f"Table 26 needs 1.0 <= ly/lx <= 2.0, got {ratio:.3f}")
    c = t["cases"][case]
    ax = lambda v: None if v is None else _interp(t["ratios"], v, ratio)
    return {"ax_neg": ax(c["ax_neg"]), "ax_pos": ax(c["ax_pos"]), "ay_neg": c["ay_neg"], "ay_pos": c["ay_pos"]}


def case_of(short_disc: int, long_disc: int, cfg: dict[str, Any]) -> int:
    """Table 26 case from the number of discontinuous short edges and long edges (adjacent pairs are case 4)."""
    table = {(0, 0): 1, (1, 0): 2, (0, 1): 3, (1, 1): 4, (2, 0): 5, (0, 2): 6, (2, 1): 7, (1, 2): 8, (2, 2): 9}
    return table[(short_disc, long_disc)]


def disc_of_case(case: int) -> tuple[int, int]:
    """(discontinuous short edges, discontinuous long edges) of a Table 26 case."""
    return {1: (0, 0), 2: (1, 0), 3: (0, 1), 4: (1, 1), 5: (2, 0), 6: (0, 2), 7: (2, 1), 8: (1, 2), 9: (2, 2)}[case]


def ast_required(mu_knm: float, b: float, d: float, fck: float, fy: float) -> float:
    """Ast (mm2) from Mu = 0.87 fy Ast d (1 - Ast fy / (b d fck)); Mu in kN m, b and d in mm."""
    q = 4.6 * mu_knm * 1e6 / (fck * b * d * d)
    if q > 1:
        raise ValueError(f"Mu = {mu_knm:.2f} kN m exceeds the singly reinforced capacity of d = {d:g} mm")
    return 0.5 * fck / fy * (1 - math.sqrt(1 - q)) * b * d


def moment_of(ast: float, b: float, d: float, fck: float, fy: float) -> float:
    """Inverse: Mu (kN m) carried by Ast (IS 456 Annex G-1.1 b)."""
    return 0.87 * fy * ast * d * (1 - ast * fy / (b * d * fck)) / 1e6


def mu_lim_factor(fy: float, cfg: dict[str, Any]) -> float:
    x = cfg["flexure"]["xu_max_over_d"]
    key = f"{fy:g}"
    if key not in x:
        raise Unresolved(f"xu,max/d for fy = {fy:g} N/mm2 not in config/is456_slab.yaml")
    r = float(x[key])
    return 0.36 * r * (1 - 0.42 * r)


def tau_c(pt: float, fck: float, cfg: dict[str, Any]) -> float:
    t = cfg["tau_c_table_19"]
    grade = f"M{fck:g}"
    if grade not in t:
        raise Unresolved(f"Table 19 tau_c for {grade} not in config/foundation_design.yaml")
    rows = t[grade]
    if pt > rows[-1][0] + _EPS:
        raise Unresolved(f"pt = {pt:.2f} % above the last Table 19 row in config ({rows[-1][0]} %)")
    return _interp([r[0] for r in rows], [r[1] for r in rows], pt)


def k_slab(depth_mm: float, cfg: dict[str, Any]) -> float:
    k = cfg["shear"]["k_slab"]
    return _interp(k["depths_mm"], k["k"], depth_mm)


def select_bars(ast_req: float, s_max: float, dias: list[float], cfg: dict[str, Any]) -> tuple[float, float, float]:
    """(diameter, spacing, area per m): the first diameter of the list whose spacing, rounded down to the step and
    capped at s_max, is at least the minimum spacing."""
    step = cfg["flexure"]["spacing_step_mm"]["value"]
    s_min = cfg["flexure"]["min_spacing_mm"]["value"]
    for dia in sorted(dias):
        a = math.pi * dia * dia / 4
        s = math.floor(min(1000 * a / ast_req, s_max) / step + _EPS) * step
        if s >= s_min:
            return dia, s, 1000 * a / s
    raise Unresolved(f"no bar of {sorted(dias)} mm gives >= {s_min} mm spacing for Ast {ast_req:.0f} mm2/m")


# ------------------------------------------------------------------ model data
@dataclass
class Edge:
    side: str                 # x0 / x1 / y0 / y1
    length: float             # m
    continuous: bool
    supported: bool
    width_mm: float           # beam width under the edge (0 when only another slab continues)


@dataclass
class Panel:
    story: str
    label: str
    uid: int
    x0: float
    x1: float
    y0: float
    y1: float
    edges: dict[str, Edge] = field(default_factory=dict)


def _csv(tables: Path, name: str, cols: set[str]) -> pd.DataFrame:
    p = tables / f"{name}.csv"
    if not p.exists():
        raise FileNotFoundError(f"{p}: needed by the slab design (TASKS T6)")
    df = pd.read_csv(p)
    miss = cols - set(df.columns)
    if miss:
        raise ValueError(f"{name}.csv: columns {sorted(miss)} missing (has {list(df.columns)})")
    return df


def e2k_data(text: str) -> dict[str, Any]:
    """Units, materials (FC, FY, WEIGHTPERVOLUME, TYPE), slab properties and area loads of the .e2k."""
    u = re.search(r'^\s*UNITS\s+"(\w+)"\s+"(\w+)"', text, re.M)
    if not u:
        raise Unresolved(".e2k has no UNITS line")
    force, length = FORCE_TO_N[u.group(1).upper()], LENGTH_TO_MM[u.group(2).upper()]
    mats: dict[str, dict[str, str]] = {}
    for m in re.finditer(r'^\s*MATERIAL\s+"([^"]+)"\s+(.*)$', text, re.M):
        toks = re.findall(r'"[^"]*"|\S+', m.group(2))
        for k, v in zip(toks[::2], toks[1::2]):
            mats.setdefault(m.group(1), {})[k.upper()] = v.strip('"')
    props = {}
    for m in re.finditer(r'^\s*SHELLPROP\s+"([^"]+)"(.*)$', text, re.M):
        mt = re.search(r'MATERIAL\s+"([^"]+)"', m.group(2))
        th = re.search(r'SLABTHICKNESS\s+([\d.Ee+-]+)', m.group(2))
        if mt and th:
            props[m.group(1)] = {"material": mt.group(1), "thickness_mm": float(th.group(1)) * length}
    loads = []
    for m in re.finditer(r'^\s*AREALOAD\s+"([^"]+)"\s+"([^"]+)"(.*)$', text, re.M):
        kv = dict(zip(*[iter(re.findall(r'"[^"]*"|\S+', m.group(3)))] * 2))
        kv = {k.upper(): v.strip('"') for k, v in kv.items()}
        loads.append({"label": m.group(1), "story": m.group(2), "type": kv.get("TYPE"), "dir": kv.get("DIR"),
                      "pattern": kv.get("LC"), "kn_m2": float(kv["FVAL"]) * force / length ** 2 * 1000.0
                      if "FVAL" in kv else None})
    mpa = force / length ** 2
    return {"mpa": mpa, "kn_m3": force / length ** 3 * 1e6, "materials": mats, "props": props, "loads": loads}


def _on_segment(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float], tol: float = 1e-3) -> bool:
    (px, py), (ax, ay), (bx, by) = p, a, b
    seg = math.hypot(bx - ax, by - ay)
    if seg == 0:
        return False
    t = ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / seg ** 2
    return -1e-9 <= t <= 1 + 1e-9 and abs((bx - ax) * (py - ay) - (by - ay) * (px - ax)) / seg < tol


def panels(tables: Path) -> tuple[list[Panel], list[dict[str, str]]]:
    """Rectangular floor panels with their edge conditions; non-rectangular panels are returned as UNRESOLVED."""
    fl = _csv(tables, "16b_Floor_Connectivity", {"UniqueName", "Story", "FloorBay", "UniquePt1", "UniquePt2", "UniquePt3", "UniquePt4"})
    jt = _csv(tables, "14_Joint_Coordinates", {"Joint", "GlobalX", "GlobalY"})
    conn = _csv(tables, "15_Frame_Connectivity", {"UniqueName", "Story", "UniquePtI", "UniquePtJ"})
    assign = _csv(tables, "17_Frame_Assignments", {"UniqueName", "DesignSect"})
    rect = _csv(tables, "22b_Frame_Sect_Rect", {"Name", "t2"})
    xy = {int(r.Joint): (float(r.GlobalX), float(r.GlobalY)) for r in jt.itertuples()}
    sect = dict(zip(assign["UniqueName"].astype(int), assign["DesignSect"].astype(str)))
    width = {str(r.Name): float(r.t2) * 1000 for r in rect.itertuples()}
    beams: dict[str, list[tuple[tuple[float, float], tuple[float, float], float]]] = {}
    for r in conn.itertuples():
        s = sect.get(int(r.UniqueName))
        beams.setdefault(str(r.Story), []).append((xy[int(r.UniquePtI)], xy[int(r.UniquePtJ)], width.get(s, float("nan"))))
    polys: dict[int, dict[str, Any]] = {}
    for r in fl.itertuples():
        uid = int(r.UniqueName)
        p = polys.setdefault(uid, {"story": None, "label": None, "pts": []})
        if isinstance(r.Story, str) and r.Story:
            p["story"], p["label"] = r.Story, str(r.FloorBay)
        p["pts"] += [int(v) for v in (r.UniquePt1, r.UniquePt2, r.UniquePt3, r.UniquePt4) if pd.notna(v)]
    out, bad = [], []
    for uid, p in polys.items():
        pts = [xy[i] for i in p["pts"]]
        xs, ys = [a for a, _ in pts], [b for _, b in pts]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        on_box = all(min(abs(x - x0), abs(x - x1)) < _EPS or min(abs(y - y0), abs(y - y1)) < _EPS for x, y in pts)
        corners = all(any(abs(x - cx) < _EPS and abs(y - cy) < _EPS for x, y in pts) for cx in (x0, x1) for cy in (y0, y1))
        name = f"{p['story']} {p['label']}"
        if not (on_box and corners) or x1 - x0 < _EPS or y1 - y0 < _EPS:
            bad.append({"panel": name, "reason": "not an axis-aligned rectangle (Table 26 / Table 12 need rectangular panels)"})
            continue
        p.update(x0=x0, x1=x1, y0=y0, y1=y1, uid=uid, segs=list(zip(pts, pts[1:] + pts[:1])))
    rects = {u: p for u, p in polys.items() if "x0" in p}
    for uid, p in rects.items():
        pan = Panel(p["story"], p["label"], uid, p["x0"], p["x1"], p["y0"], p["y1"])
        sides = {"x0": ((p["x0"], p["y0"]), (p["x0"], p["y1"])), "x1": ((p["x1"], p["y0"]), (p["x1"], p["y1"])),
                 "y0": ((p["x0"], p["y0"]), (p["x1"], p["y0"])), "y1": ((p["x0"], p["y1"]), (p["x1"], p["y1"]))}
        for side, (a, b) in sides.items():
            samples = [(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f) for f in (0.1, 0.5, 0.9)]
            def shared(pt):
                return any(_on_segment(pt, s0, s1) for o_uid, o in polys.items() if o_uid != uid and o["story"] == p["story"]
                           for s0, s1 in (o.get("segs") or zip([xy[i] for i in o["pts"]], [xy[i] for i in o["pts"][1:] + o["pts"][:1]])))
            def on_beam(pt):
                return [w for s0, s1, w in beams.get(p["story"], []) if _on_segment(pt, s0, s1)]
            cont = all(shared(s) for s in samples)
            under = [on_beam(s) for s in samples]
            supported = all(u or shared(s) for u, s in zip(under, samples))
            widths = [w for u in under for w in u]
            pan.edges[side] = Edge(side, math.dist(a, b), cont, supported, min(widths) if widths else 0.0)
        out.append(pan)
    return out, bad


# ------------------------------------------------------------------ design of one panel
def design_panel(pan: Panel, D: float, fck: float, fy: float, dl: float, ll: float, cover: float, dias: list[float],
                 case_override: int | None, cfg: dict[str, Any], is456: dict[str, Any]) -> dict[str, Any]:
    """Design of one panel; dl, ll in kN/m2 (dl includes self-weight), lengths in mm."""
    fl = cfg["flexure"]
    if fy < fl["min_steel"]["fy_at_least"]:
        raise Unresolved(f"fy = {fy:g} N/mm2: minimum steel only configured for fy >= {fl['min_steel']['fy_at_least']}")
    e = pan.edges
    dx_m, dy_m = pan.x1 - pan.x0, pan.y1 - pan.y0
    # short span direction: lx spans between the two long edges
    if dx_m <= dy_m:
        span_sides, other_sides = ("x0", "x1"), ("y0", "y1")
    else:
        span_sides, other_sides = ("y0", "y1"), ("x0", "x1")
    long_edges, short_edges = [e[s] for s in span_sides], [e[s] for s in other_sides]
    cc_x, cc_y = min(dx_m, dy_m) * 1000, max(dx_m, dy_m) * 1000
    dia0 = min(dias)
    d_x = D - cover - dia0 / 2
    d_y = d_x - dia0
    free = [s for s, ed in e.items() if not ed.supported]
    wd, wl = cfg["load_factor"]["value"] * dl, cfg["load_factor"]["value"] * ll
    w = wd + wl
    opposite = {"x0": "x1", "x1": "x0", "y0": "y1", "y1": "y0"}
    if free and not (cc_y / cc_x > cfg["one_way_ratio"]["value"] and all(s in other_sides for s in free) and len(free) <= 2):
        if len(free) != 1 or not e[opposite[free[0]]].supported:
            raise Unresolved(f"free edges {free}: only one free edge with the opposite edge supported (cantilever) is designed")
        sup = e[opposite[free[0]]]
        cc = (dx_m if free[0] in ("x0", "x1") else dy_m) * 1000
        L, rule = bd.effective_span("Cantilever", cc, cc - sup.width_mm / 2, d_x, sup.width_mm, None, False, False, is456)
        kind, case, coeffs = "Cantilever Slab", None, None
        m = {"x_neg": cfg["cantilever"]["moment"]["value"] * w * (L / 1000) ** 2, "x_pos": None, "y_neg": None, "y_pos": None}
        basic = cfg["cantilever"]["basic_span_depth"]
        lx, ly, ratio, n_cont = L, None, None, None
        V = w * L / 1000
    else:
        def eff(edges, cc, d):
            a, b = edges
            kind_ = "Continuous" if (a.continuous or b.continuous) else "Simply supported"
            return bd.effective_span(kind_, cc, cc - a.width_mm / 2 - b.width_mm / 2, d, a.width_mm, b.width_mm,
                                     not a.continuous, not b.continuous, is456)
        lx, rule = eff(long_edges, cc_x, d_x)
        ly_trial, _ = eff(short_edges, cc_y, d_x)
        if ly_trial < lx:          # the effective spans decide which span is short (Annex D: lx = shorter span)
            span_sides, other_sides = other_sides, span_sides
            long_edges, short_edges = short_edges, long_edges
            cc_x, cc_y = cc_y, cc_x
            lx, rule = eff(long_edges, cc_x, d_x)
        ly, _ = eff(short_edges, cc_y, d_y)
        ratio = max(ly / lx, 1.0)  # d_y < d_x can make a square panel's ly slightly shorter: Table 26 column 1.0
        n_cont = sum(ed.continuous for ed in long_edges)
        basic = 26 if n_cont else 20
        lxm = lx / 1000
        if ratio > cfg["one_way_ratio"]["value"]:
            kind, case, coeffs = "One Way Slab", None, None
            t12 = cfg["table_12"]
            if n_cont == 0:
                m = {"x_neg": None, "x_pos": t12["single_span"]["value"] * w * lxm ** 2}
            else:
                pos = t12["end_span_positive"] if n_cont == 1 else t12["interior_span_positive"]
                m = {"x_neg": (t12["support_negative"]["dead"] * wd + t12["support_negative"]["live"] * wl) * lxm ** 2,
                     "x_pos": (pos["dead"] * wd + pos["live"] * wl) * lxm ** 2}
            m.update(y_neg=None, y_pos=None)
        else:
            kind = "Two Way Slab"
            case = case_override or case_of(sum(not ed.continuous for ed in short_edges),
                                             sum(not ed.continuous for ed in long_edges), cfg)
            coeffs = table_26(case, ratio, cfg)
            m = {k: (None if coeffs[a] is None else coeffs[a] * w * lxm ** 2)
                 for k, a in (("x_neg", "ax_neg"), ("x_pos", "ax_pos"), ("y_neg", "ay_neg"), ("y_pos", "ay_pos"))}
        V = w * lxm / 2
    if lx / 1000 > is456["span_limit_m"]["value"] + _EPS:
        raise Unresolved(f"span {lx / 1000:.2f} m > {is456['span_limit_m']['value']} m (cl. 23.2.1 (b) not implemented)")
    # flexure
    kf = mu_lim_factor(fy, cfg)
    mu_max = max(v for v in m.values() if v is not None)
    d_req = math.sqrt(mu_max * 1e6 / (kf * fck * 1000))
    depth_ok = d_req <= d_x + _EPS
    ast_min = fl["min_steel"]["pct_of_gross"] / 100 * 1000 * D
    two_way = kind == "Two Way Slab"
    steel = {}
    for k, mu in (("x_neg", m["x_neg"]), ("y_neg", m.get("y_neg")), ("x_pos", m["x_pos"]), ("y_pos", m.get("y_pos"))):
        d = d_x if k.startswith("x") else d_y
        if k.startswith("y") and not two_way:
            if k == "y_neg":
                continue
            mu = None                        # distribution steel of a one-way / cantilever slab: minimum steel
        if mu is None and k.startswith("x"):
            continue
        calc = 0.0 if mu is None else ast_required(mu, 1000, d, fck, fy) if depth_ok else float("nan")
        req = max(calc, ast_min) if not math.isnan(calc) else float("nan")
        main = k.startswith("x") or two_way
        sm = fl["max_spacing_main"] if main else fl["max_spacing_distribution"]
        s_max = min(sm["times_d"] * d, sm["max_mm"])
        if math.isnan(req):
            steel[k] = {"mu": mu, "calc": calc, "min_ok": False, "req": req, "dia": None, "s_suggest": None, "s": None, "prov": None, "d": d}
            continue
        dia, s, prov = select_bars(req, s_max, dias, cfg)
        a = math.pi * dia * dia / 4
        steel[k] = {"mu": mu, "calc": calc, "min_ok": calc >= ast_min, "req": req, "dia": dia,
                    "s_suggest": 1000 * a / req, "s": s, "prov": prov, "d": d, "s_max": s_max}
    if not depth_ok:
        return {"panel": f"{pan.story} {pan.label}", "story": pan.story, "label": pan.label, "kind": kind, "case": case,
                "lx": lx, "ly": ly, "ratio": ratio, "m": m, "steel": steel, "ok": False, "util": d_req / d_x, "depth_ok": False,
                "d_req": d_req, "d": d_x, "reason": "depth insufficient for the moment"}
    # deflection (cl. 23.2): mid-span short-span steel, cantilever: support steel
    # when the check fails, the spacing of that steel is reduced step by step (more steel, lower fs) down to the
    # minimum spacing (config flexure.min_spacing_mm) before the panel is reported Not Ok
    defl_key = "x_neg" if kind == "Cantilever Slab" else "x_pos"
    sd = steel[defl_key]
    actual = lx / d_x
    step, s_min = fl["spacing_step_mm"]["value"], fl["min_spacing_mm"]["value"]
    while True:
        fs = 0.58 * fy * sd["req"] / sd["prov"]
        pt_d = 100 * sd["prov"] / (1000 * d_x)
        gamma = bd.tension_factor(fs, pt_d, is456)
        allowable = basic * 1.0 * gamma
        defl_ok = actual <= allowable + _EPS
        if defl_ok or sd["s"] - step < s_min - _EPS:
            break
        sd["s"] -= step
        sd["prov"] = 1000 * math.pi * sd["dia"] ** 2 / 4 / sd["s"]
        sd["s_for_deflection"] = True
    # shear
    sup_key = "x_neg" if "x_neg" in steel else "x_pos"
    pt_s = 100 * steel[sup_key]["prov"] / (1000 * d_x)
    tv = V * 1000 / (1000 * d_x)
    tc = tau_c(pt_s, fck, cfg)
    k = k_slab(D, cfg)
    shear_ok = tv <= k * tc + _EPS
    util = max(d_req / d_x, tv / (k * tc), actual / allowable)
    return {"panel": f"{pan.story} {pan.label}", "story": pan.story, "label": pan.label, "kind": kind, "case": case,
            "case_name": None if case is None else cfg["table_26"]["cases"][case]["name"], "coeffs": coeffs,
            "lx": lx, "ly": ly, "ratio": ratio, "span_rule": rule, "D": D, "d": d_x, "d_y": d_y, "fck": fck, "fy": fy,
            "dia": dia0, "dl": dl, "ll": ll, "w": w, "m": m, "d_req": d_req, "depth_ok": True, "steel": steel,
            "ast_min": ast_min, "V": V, "tv": tv, "pt_shear": pt_s, "tc": tc, "k": k, "tc_k": k * tc,
            "shear_ok": shear_ok, "fs": fs, "alpha": basic, "beta": 1.0, "gamma": gamma, "allowable": allowable,
            "actual": actual, "defl_ok": defl_ok, "d_defl": lx / allowable, "util": util,
            "ok": shear_ok and defl_ok, "free_edges": free}


def design_project(tables: Path, e2k_text: str, cover: float, dias: list[float], overrides: list[dict[str, Any]],
                   cfg: dict[str, Any] | None = None, is456: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or load_config()
    is456 = is456 or bd.load_config()
    ed = e2k_data(e2k_text)
    pats = _csv(tables, "24_Load_Patterns", {"Name", "Type"})
    ptype = dict(zip(pats["Name"].astype(str), pats["Type"].astype(str)))
    sec = _csv(tables, "18_Area_Assignments", {"UniqueName", "SectProp"})
    sect_of = dict(zip(sec["UniqueName"].astype(int), sec["SectProp"].astype(str)))
    rebars = {n: m for n, m in ed["materials"].items() if m.get("TYPE", "").lower() == "rebar" and "FY" in m}
    over = {}
    for o in overrides or []:
        case = o.get("IS 456 Table 26 case (1-9)")
        if case not in (None, ""):
            if int(case) not in range(1, 10):
                raise ValueError(f"workbook sheet 'Slab Edges' {o}: case must be 1-9")
            over[(str(o.get("Story", "")).strip(), str(o.get("Slab label", "")).strip())] = int(case)
    pans, unresolved = panels(tables)
    rows = []
    for pan in pans:
        name = f"{pan.story} {pan.label}"
        try:
            if len(rebars) != 1:
                raise Unresolved(f"slab rebar fy: the .e2k has {len(rebars)} rebar materials ({sorted(rebars)}); one is needed")
            fy = float(next(iter(rebars.values()))["FY"]) * ed["mpa"]
            prop = ed["props"].get(sect_of.get(pan.uid, ""))
            if prop is None:
                raise Unresolved(f"slab section {sect_of.get(pan.uid)!r} has no SHELLPROP thickness in the .e2k")
            mat = ed["materials"].get(prop["material"], {})
            if "FC" not in mat or "WEIGHTPERVOLUME" not in mat:
                raise Unresolved(f"material {prop['material']!r}: FC / WEIGHTPERVOLUME missing in the .e2k")
            fck = float(mat["FC"]) * ed["mpa"]
            D = prop["thickness_mm"]
            dl = D / 1000 * float(mat["WEIGHTPERVOLUME"]) * ed["kn_m3"]
            sw, ll, sdl_names = dl, 0.0, []
            for ld in ed["loads"]:
                if ld["label"] != pan.label or ld["story"] != pan.story:
                    continue
                if ld["type"] != "UNIFF" or ld["dir"] != "GRAV" or ld["kn_m2"] is None:
                    raise Unresolved(f"area load {ld['pattern']}: only uniform gravity loads (UNIFF, GRAV) are read")
                t = ptype.get(ld["pattern"])
                if t in cfg["dead_types"]:
                    dl += ld["kn_m2"]
                    sdl_names.append(ld["pattern"])
                elif t in cfg["live_types"]:
                    ll += ld["kn_m2"]
                else:
                    raise Unresolved(f"area load pattern {ld['pattern']!r} of type {t!r} is neither dead nor live")
            r = design_panel(pan, D, fck, fy, dl, ll, cover, dias, over.get((pan.story, pan.label)), cfg, is456)
            r.update(self_weight=sw, sdl=dl - sw, sdl_patterns=sdl_names, case_override=(pan.story, pan.label) in over)
            rows.append(r)
        except Unresolved as e:
            unresolved.append({"panel": name, "reason": str(e)})
    governing = max(rows, key=lambda r: r["util"]) if rows else None
    return {"rows": rows, "unresolved": unresolved, "governing": governing}
