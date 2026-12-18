"""Footing design (TASKS T15; decision D18 lifted for footings, owner 2026-12-16).

Method of the owner's footing workbook ("Chatra (All Complete Excell ).xlsx": "Isolated Footing (3)", "Com1",
"Eccentric footing"), corrected to IS 456:2000 where it differs (owner decision T15). Every value and formula comes
from config/foundation_design.yaml (with its clause); site inputs from the workbook sheets "Foundation" and
"Property Line"; loads from the ETABS joint reactions per load case (37_Joint_Reactions_Cases) combined with the
model's own combinations (26_Load_Combinations). Nothing is defaulted: a missing input raises `Unresolved` with
the reason, an inconsistent input raises `FoundationInputError`.

Units: kN, m, kN/m2 (strengths converted from MPa x 1000). Sign of moments: a reaction moment is converted to the
shift of the column load it causes on the footing: toward +X by -MY / P, toward +Y by +MX / P.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "foundation_design.yaml"
FORCE_COLS = ["FX", "FY", "FZ", "MX", "MY", "MZ"]
GRID = 4001          # points of the numerical shear / moment diagrams


class FoundationInputError(ValueError):
    """An input exists but is inconsistent (wrong column, unknown case, mixed load case)."""


class Unresolved(Exception):
    """A design cannot be completed without an engineer input or a decision; the message is the reason."""


def load_config(path: Path = CONFIG) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _v(node: Any) -> Any:
    return node["value"] if isinstance(node, dict) and "value" in node else node


def _grade_value(node: dict[str, Any], fck_mpa: float, what: str) -> Any:
    key = f"M{fck_mpa:g}"
    if key not in node:
        raise Unresolved(f"{what}: config/foundation_design.yaml has no value for {key} ({node.get('clause', '')}); "
                         "add the printed code value")
    return node[key]


def ceil_to(x: float, step: float) -> float:
    return round(math.ceil(round(x / step, 9)) * step, 6)


# ----------------------------------------------------------------------------------------------- loads
@dataclass
class LoadModel:
    """Load classes of the model's load cases and its Linear Add combinations."""
    case_class: dict[str, str]                   # case -> dead / live / seismic
    combos: dict[str, dict[str, float]]          # combination -> {case: factor} (nested combinations expanded)

    @classmethod
    def from_tables(cls, patterns: pd.DataFrame, cases: pd.DataFrame, combos: pd.DataFrame,
                    cfg: dict[str, Any]) -> "LoadModel":
        for df, need, name in ((patterns, {"Name", "Type"}, "24_Load_Patterns"),
                               (cases, {"Name", "LoadType", "LoadName"}, "25_Load_Cases"),
                               (combos, {"Name", "Type", "LoadName", "SF"}, "26_Load_Combinations")):
            missing = need - set(df.columns)
            if missing:
                raise FoundationInputError(f"{name}: missing columns {sorted(missing)}; has {list(df.columns)}")
        ptype = dict(zip(patterns["Name"].astype(str), patterns["Type"].astype(str)))
        dead, live = set(cfg["loads"]["dead_types"]), set(cfg["loads"]["live_types"])
        case_class: dict[str, str] = {}
        for name, grp in cases.groupby(cases["Name"].astype(str), sort=False):
            loads = grp[grp["LoadType"].astype(str) == "Load"]["LoadName"].astype(str).tolist()
            if not loads:
                continue                                    # modal and other non-load cases
            kinds = set()
            for pat in loads:
                if pat not in ptype:
                    raise FoundationInputError(f"load case {name!r}: pattern {pat!r} not in 24_Load_Patterns")
                t = ptype[pat]
                kinds.add("dead" if t in dead else "live" if t in live else "seismic" if t == "Seismic" else t)
            if len(kinds) != 1 or not kinds <= {"dead", "live", "seismic"}:
                raise FoundationInputError(f"load case {name!r} mixes or has unsupported pattern types {sorted(kinds)}: "
                                           "footing load classes need one class per case")
            case_class[name] = kinds.pop()
        raw: dict[str, tuple[str, list[tuple[str, float]]]] = {}
        current = None
        for _, r in combos.iterrows():
            if pd.notna(r["Name"]) and str(r["Name"]) != "":
                current = str(r["Name"])
            if pd.notna(r.get("Type")) and str(r["Type"]) != "":
                raw.setdefault(current, (str(r["Type"]), []))
            raw.setdefault(current, ("", []))[1].append((str(r["LoadName"]), float(r["SF"])))

        def expand(name: str, depth: int = 0) -> dict[str, float]:
            if depth > 10:
                raise FoundationInputError(f"combination {name!r}: nesting too deep")
            out: dict[str, float] = {}
            for load, sf in raw[name][1]:
                if load in raw:
                    if raw[load][0] != "Linear Add":
                        raise FoundationInputError(f"combination {name!r} contains non-linear combination {load!r}")
                    sub = expand(load, depth + 1)
                elif load in case_class:
                    sub = {load: 1.0}
                else:
                    raise FoundationInputError(f"combination {name!r}: {load!r} is neither a load case nor a combination")
                for k, v in sub.items():
                    out[k] = out.get(k, 0.0) + sf * v
            return out
        linear = {n: expand(n) for n, (t, _) in raw.items() if t == "Linear Add"}
        return cls(case_class=case_class, combos=linear)

    def cases_of(self, kind: str) -> list[str]:
        return [c for c, k in self.case_class.items() if k == kind]


class Reactions:
    """Per-joint reactions of each load case (37_Joint_Reactions_Cases); multi-step cases keep their steps."""

    def __init__(self, df: pd.DataFrame) -> None:
        need = {"Label", "OutputCase"} | set(FORCE_COLS)
        missing = need - set(df.columns)
        if missing:
            raise FoundationInputError(f"37_Joint_Reactions_Cases: missing columns {sorted(missing)}")
        self.data: dict[tuple[str, str], list[np.ndarray]] = {}
        step = df["StepNumber"] if "StepNumber" in df.columns else pd.Series([np.nan] * len(df), index=df.index)
        for (label, case), grp in df.assign(_step=step).groupby([df["Label"].astype(str), df["OutputCase"].astype(str)]):
            grp = grp.sort_values("_step")
            self.data[(label, case)] = [r[FORCE_COLS].to_numpy(dtype=float) for _, r in grp.iterrows()]
        self.labels = sorted({k[0] for k in self.data}, key=lambda s: (len(s), s))

    def combine(self, label: str, terms: dict[str, float]) -> list[np.ndarray]:
        """Every step combination of the terms (ETABS combines the steps of a multi-step case one by one)."""
        lists = []
        for case, f in terms.items():
            if f == 0:
                continue
            if (label, case) not in self.data:
                raise FoundationInputError(f"joint {label}: no reactions for load case {case!r} in 37_Joint_Reactions_Cases")
            lists.append([f * v for v in self.data[(label, case)]])
        if not lists:
            return [np.zeros(6)]
        return [sum(p) for p in itertools.product(*lists)]


@dataclass
class Action:
    """Column load on the footing: P (kN, down), shifts sx, sy as moments (kN m) = P x offset of the load."""
    combo: str
    P: float
    mx: float           # P * shift toward +X  (= -MY)
    my: float           # P * shift toward +Y  (= +MX)
    seismic: bool = False

    @classmethod
    def of(cls, combo: str, v: np.ndarray, seismic: bool = False) -> "Action":
        return cls(combo, float(v[2]), float(-v[4]), float(v[3]), seismic)


def service_actions(load: LoadModel, react: Reactions, label: str, cfg: dict[str, Any]) -> list[Action]:
    lc = cfg["loads"]
    el = lc.get("seismic_factor")
    out: list[Action] = []
    seismic = load.cases_of("seismic")
    for spec in lc["service_combinations"]:
        base = {}
        for kind, f in spec["terms"].items():
            for c in load.cases_of(kind):
                base[c] = base.get(c, 0.0) + float(f)
        if not spec.get("seismic"):
            out += [Action.of(spec["name"], v) for v in react.combine(label, base)]
            continue
        if not seismic:
            continue
        if not isinstance(_v(el), (int, float)):
            raise Unresolved("seismic load factor of the working-stress bearing combinations is not set "
                             "(config/foundation_design.yaml loads.seismic_factor: owner decision pending)")
        for c in seismic:
            for sign in (1.0, -1.0):
                terms = dict(base)
                terms[c] = terms.get(c, 0.0) + sign * float(_v(el))
                name = f"{spec['name'].replace(' EL', '')} {'+' if sign > 0 else '-'} {c}/{1 / float(_v(el)):.3g}" \
                    if float(_v(el)) < 1 else f"{spec['name'].replace(' EL', '')} {'+' if sign > 0 else '-'} {float(_v(el)):g} {c}"
                out += [Action.of(name, v, True) for v in react.combine(label, terms)]
    return out


def ultimate_actions(load: LoadModel, react: Reactions, label: str) -> list[Action]:
    out: list[Action] = []
    for name, terms in load.combos.items():
        seismic = any(load.case_class.get(c) == "seismic" for c in terms)
        out += [Action.of(name, v, seismic) for v in react.combine(label, terms)]
    return out


# ----------------------------------------------------------------------------------------------- materials
@dataclass
class Materials:
    fck: float         # MPa
    fy: float          # MPa
    cfg: dict[str, Any]

    @property
    def es(self) -> float:
        return float(_v(self.cfg["materials"]["es_mpa"]))

    @property
    def xu_max(self) -> float:
        return 0.0035 / (0.0055 + 0.87 * self.fy / self.es)

    @property
    def q_lim(self) -> float:            # kN/m2 (Mu,lim = Q b d^2)
        k = self.xu_max
        return 0.36 * self.fck * k * (1 - 0.416 * k) * 1000.0

    def ast_required(self, mu: float, b: float, d: float) -> float:
        """m2 of steel for Mu (kN m) on b x d (m), IS 456 Annex G-1.1(b); raises if Mu > Mu,lim."""
        if mu <= 0:
            return 0.0
        fy, fck = self.fy * 1000.0, self.fck * 1000.0
        if mu > self.q_lim * b * d * d * (1 + 1e-9):
            raise ValueError("Mu exceeds the limiting moment")
        a = 0.87 * fy * fy / (b * fck)
        bq = 0.87 * fy * d
        disc = bq * bq - 4 * a * mu
        return (bq - math.sqrt(max(disc, 0.0))) / (2 * a)

    def tau_c(self, pt: float) -> float:
        """MPa, IS 456 Table 19 (linear interpolation), pt in %."""
        table = _grade_value(self.cfg["shear"]["tau_c_table_19"], self.fck, "IS 456 Table 19 tau_c")
        xs, ys = [r[0] for r in table], [r[1] for r in table]
        if pt > xs[-1]:
            raise Unresolved(f"steel {pt:.2f} % is above the last Table 19 row in config ({xs[-1]} %)")
        return float(np.interp(max(pt, xs[0]), xs, ys))

    def tau_punch(self, c_short: float, c_long: float) -> float:
        ks = min(0.5 + c_short / c_long, 1.0)
        return ks * float(_v(self.cfg["shear"]["punching_coefficient"])) * math.sqrt(self.fck)

    def ld(self, phi_mm: float) -> float:
        """m, IS 456 cl. 26.2.1 with tau_bd of cl. 26.2.1.1 (deformed bars)."""
        dl = self.cfg["development_length"]
        tbd = float(_grade_value(dl["tau_bd_plain_mpa"], self.fck, "IS 456 cl. 26.2.1.1 tau_bd")) * float(_v(dl["deformed_bar_increase"]))
        return phi_mm * 0.87 * self.fy / (4 * tbd) / 1000.0


# ----------------------------------------------------------------------------------------------- statics
def line_pressure(P: float, m: float, L: float, s: np.ndarray) -> np.ndarray:
    """Soil reaction per unit length (kN/m) of a strip of length L under total P with moment m about the centre
    (m = P x e, e toward +s). Linear when |e| <= L/6, triangular partial contact otherwise (no tension)."""
    if P <= 0:
        raise Unresolved(f"uplift: net load {P:.1f} kN")
    e = m / P
    if abs(e) >= L / 2:
        raise Unresolved(f"resultant outside the footing (e = {e:.3f} m, L = {L:.3f} m)")
    if abs(e) <= L / 6 + 1e-12:
        return P / L * (1 + 12 * e * (s - L / 2) / (L * L))
    c = 3 * (L / 2 - abs(e))
    wmax = 2 * P / c
    if e > 0:
        return np.where(s >= L - c, wmax * (s - (L - c)) / c, 0.0)
    return np.where(s <= c, wmax * (c - s) / c, 0.0)


def beam_diagrams(L: float, w: np.ndarray, s: np.ndarray,
                  points: Iterable[tuple[float, float, float]]) -> tuple[np.ndarray, np.ndarray]:
    """Shear V(s) and moment M(s) of a beam with upward line load w(s) and downward point loads P at position
    (with the couple m = P x shift toward +s). M > 0: tension at the bottom."""
    ds = np.diff(s)
    up = np.concatenate([[0.0], np.cumsum((w[1:] + w[:-1]) / 2 * ds)])
    mom = np.concatenate([[0.0], np.cumsum((up[1:] + up[:-1]) / 2 * ds)])
    V, M = up.copy(), mom.copy()
    for pos, P, m in points:
        after = s > pos
        V[after] -= P
        M[after] -= P * (s[after] - pos) - m
    return V, M


# ----------------------------------------------------------------------------------------------- inputs
@dataclass
class Column:
    label: str
    x: float
    y: float
    cx: float          # plan dimension along X (m)
    cy: float          # along Y
    section: str = ""


@dataclass
class SiteInputs:
    sbc: float                                   # kN/m2
    increase_pct: float | None                   # IS 1893 Table 1, engineer's value
    cover_mm: float
    bars_mm: list[float]
    concrete_rate: float | None = None
    steel_rate: float | None = None
    property_line: list[dict[str, Any]] = field(default_factory=list)   # {label, side, edge_to_face_mm}

    def allowable(self, seismic: bool) -> float:
        if not seismic:
            return self.sbc
        if self.increase_pct is None:
            raise Unresolved("foundation.sbc_increase_eq_pct is empty (IS 1893 Part 1:2016 Table 1 increase of the "
                             "allowable bearing pressure with earthquake, engineer's value)")
        return self.sbc * (1 + self.increase_pct / 100.0)


@dataclass
class Designer:
    cfg: dict[str, Any]
    mat: Materials
    site: SiteInputs

    # -- shared helpers
    def g(self, *path: str) -> float:
        node: Any = self.cfg
        for p in path:
            node = node[p]
        return float(_v(node))

    def bars(self, phi: float, ast: float, width: float, d: float) -> dict[str, Any] | None:
        """Bars of diameter phi (mm) for ast (m2) over width (m): spacing rounded down, capped by IS 456 cl. 26.3.3;
        None when the spacing falls below the practical minimum (a larger bar is then tried)."""
        smax = min(self.g("flexure", "max_spacing_times_d") * d * 1000, self.g("flexure", "max_spacing_mm"))
        step = self.g("flexure", "spacing_round_down_mm")
        area = math.pi * phi * phi / 4.0
        sp = area * width * 1000.0 / (ast * 1e6) if ast > 0 else smax
        sp = math.floor(min(sp, smax) / step) * step
        if sp < self.g("flexure", "min_practical_spacing_mm"):
            return None
        return {"phi": phi, "spacing": sp, "ast_prov": area * width * 1000.0 / sp / 1e6,
                "text": f"{phi:g} mm @ {sp:g} mm c/c"}

    def ast_design(self, mu: float, b: float, d: float, D: float) -> float:
        return max(self.mat.ast_required(mu, b, d), self.g("flexure", "min_steel_ratio_gross") * b * D)

    def depth_range(self) -> Iterable[float]:
        D = self.g("geometry", "min_edge_depth_mm") / 1000.0
        step = self.g("geometry", "depth_increment_m")
        D = ceil_to(D, step)
        while D <= 3.0 + 1e-9:
            yield D
            D = round(D + step, 6)

    def d_eff(self, D: float, phi: float) -> float:
        # both directions are designed with the inner layer (conservative): D - cover - 1.5 phi
        return D - self.site.cover_mm / 1000.0 - 1.5 * phi / 1000.0

    # -- isolated pad ------------------------------------------------------------------------------------
    def isolated(self, col: Column, service: list[Action], ultimate: list[Action]) -> dict[str, Any]:
        sw = self.g("loads", "self_weight_factor")
        inc = self.g("geometry", "plan_increment_m")
        c_short = min(col.cx, col.cy)
        L = ceil_to(c_short, inc)
        bearing_ok = False
        # smallest pad meeting the bearing / no-tension check; enlarged further only when no depth passes flexure,
        # shear and anchorage (the bar anchorage length depends on the projection, not on the depth)
        while L <= 8.0 + 1e-9:
            Lx, Ly = (L, L + col.cy - col.cx) if col.cx <= col.cy else (L + col.cx - col.cy, L)
            svc = self._pad_service(Lx, Ly, service, sw)
            L = round(L + inc, 6)
            if not svc["ok"]:
                continue
            bearing_ok = True
            if self._ld_fits(min((Lx - col.cx) / 2, (Ly - col.cy) / 2)):
                design = next((r for D in self.depth_range()
                               if (r := self._pad_depth(col, Lx, Ly, D, ultimate, sw)) is not None), None)
                if design is not None:
                    break
        else:
            raise Unresolved(f"column {col.label}: no isolated pad up to 8 m meets the "
                             + ("flexure / shear / anchorage checks" if bearing_ok else "bearing / no-tension check"))
        return {"type": "isolated", "label": col.label, "x": col.x, "y": col.y, "column": f"{col.cx*1000:g} x {col.cy*1000:g}",
                "Lx": Lx, "Ly": Ly, **svc["report"], **design}

    def _ld_fits(self, projection: float) -> bool:
        return self.mat.ld(min(self.site.bars_mm)) <= projection - self.site.cover_mm / 1000.0

    def _pad_service(self, Lx: float, Ly: float, actions: list[Action], sw: float) -> dict[str, Any]:
        A = Lx * Ly
        rep: dict[str, Any] = {}
        ok = True
        for kind in (False, True):
            acts = [a for a in actions if a.seismic == kind]
            if not acts:
                continue
            allow = self.site.allowable(kind)
            qmax_g, qmin_g, gov = -1e9, 1e9, None
            for a in acts:
                if a.P <= 0:
                    return {"ok": False}
                P = sw * a.P
                ex, ey = abs(a.mx) / a.P, abs(a.my) / a.P
                qmax = P / A * (1 + 6 * ex / Lx + 6 * ey / Ly)
                qmin = P / A * (1 - 6 * ex / Lx - 6 * ey / Ly)
                if qmax > qmax_g:
                    qmax_g, gov = qmax, a.combo
                qmin_g = min(qmin_g, qmin)
            ok &= qmax_g <= allow + 1e-9 and qmin_g >= -1e-9
            tag = "eq" if kind else "gravity"
            rep.update({f"q_max_{tag}": qmax_g, f"q_min_{tag}": qmin_g, f"q_allow_{tag}": allow, f"q_combo_{tag}": gov})
        return {"ok": ok, "report": rep}

    def _pad_depth(self, col: Column, Lx: float, Ly: float, D: float, ultimate: list[Action], sw: float) -> dict[str, Any] | None:
        for phi in sorted(self.site.bars_mm):
            d = self.d_eff(D, phi)
            if d <= 0:
                continue
            res = self._pad_checks(col, Lx, Ly, D, d, ultimate, sw)
            if res is None:
                continue
            bx = self.bars(phi, res["ast_x_req"], Ly, d)     # bars along X, spread over Ly
            by = self.bars(phi, res["ast_y_req"], Lx, d)
            if bx is None or by is None:
                continue
            pt = 100 * min(bx["ast_prov"] / (Ly * d), by["ast_prov"] / (Lx * d))
            tc = self.mat.tau_c(pt)
            if res["tau_one_way"] > tc:
                continue
            tp = self.mat.tau_punch(min(col.cx, col.cy), max(col.cx, col.cy))
            if res["tau_punch"] > tp:
                continue
            a_min = min((Lx - col.cx) / 2, (Ly - col.cy) / 2)
            ld_av = a_min - self.site.cover_mm / 1000.0
            ld_req = self.mat.ld(phi)
            if ld_req > ld_av:                      # IS 456 cl. 34.2.4.3: try a deeper pad with a smaller bar
                continue
            return {"D": D, "d": d, "bars_x": bx["text"], "bars_y": by["text"], "ast_x_prov": bx["ast_prov"],
                    "ast_y_prov": by["ast_prov"], "phi": phi, "pt": pt, "tau_c": tc, "tau_c_punch": tp,
                    "ld_required": ld_req, "ld_available": ld_av, "ld_ok": ld_av >= ld_req, **res,
                    "concrete_m3": Lx * Ly * D,
                    "steel_kg": (bx["ast_prov"] * Lx + by["ast_prov"] * Ly) * self.g("quantities", "steel_density_kg_m3")}
        return None

    def _pad_checks(self, col: Column, Lx: float, Ly: float, D: float, d: float,
                    ultimate: list[Action], sw: float) -> dict[str, Any] | None:
        out = {"mu_x": 0.0, "mu_y": 0.0, "v_one_way": 0.0, "v_punch": 0.0, "mu_combo": None, "v_combo": None,
               "punch_combo": None}
        A = Lx * Ly
        for a in ultimate:
            if a.P <= 0:
                out.setdefault("uplift_combos", set()).add(a.combo)
                continue
            for L, c, m, W, key in ((Lx, col.cx, a.mx, Ly, "x"), (Ly, col.cy, a.my, Lx, "y")):
                s = np.linspace(0, L, GRID)
                try:
                    w = sw * line_pressure(a.P, m, L, s)
                except Unresolved as exc:
                    raise Unresolved(f"column {col.label}, {a.combo}: {exc}") from None
                faces = ((L - c) / 2, (L + c) / 2)
                mom = max(np.trapezoid(np.where(s <= faces[0], w * (faces[0] - s), 0), s),
                          np.trapezoid(np.where(s >= faces[1], w * (s - faces[1]), 0), s))
                v = max(np.trapezoid(np.where(s <= faces[0] - d, w, 0), s) if faces[0] > d else 0.0,
                        np.trapezoid(np.where(s >= faces[1] + d, w, 0), s) if faces[0] > d else 0.0)
                if mom > out[f"mu_{key}"]:
                    out[f"mu_{key}"] = mom
                    out["mu_combo"] = a.combo
                if v / W > out["v_one_way"]:
                    out["v_one_way"] = v / W
                    out["v_combo"] = a.combo
            ain = (col.cx + d) * (col.cy + d)
            full = abs(a.mx / a.P) <= Lx / 6 and abs(a.my / a.P) <= Ly / 6
            vp = sw * a.P * (1 - ain / A) if full else sw * a.P          # partial contact: no deduction
            if vp > out["v_punch"]:
                out["v_punch"], out["punch_combo"] = vp, a.combo
        ql = self.mat.q_lim
        if out["mu_x"] > ql * Ly * d * d or out["mu_y"] > ql * Lx * d * d:
            return None
        out["ast_x_req"] = self.ast_design(out["mu_x"], Ly, d, D)
        out["ast_y_req"] = self.ast_design(out["mu_y"], Lx, d, D)
        out["tau_one_way"] = out["v_one_way"] / (d * 1000.0)               # kN/m / mm -> MPa
        b0 = 2 * (col.cx + d) + 2 * (col.cy + d)
        out["b0"] = b0
        out["tau_punch"] = out["v_punch"] / (b0 * d) / 1000.0
        return out

    # -- property-line columns --------------------------------------------------------------------------
    def combined(self, ext: Column, intr: Column, axis: str, sign: int, p: float,
                 svc1: list[Action], svc2: list[Action], ult1: list[Action], ult2: list[Action]) -> dict[str, Any]:
        sw = self.g("loads", "self_weight_factor")
        inc = self.g("geometry", "plan_increment_m")
        c1s, c1t = (ext.cx, ext.cy) if axis == "x" else (ext.cy, ext.cx)
        c2s, c2t = (intr.cx, intr.cy) if axis == "x" else (intr.cy, intr.cx)
        S = abs((intr.x - ext.x) if axis == "x" else (intr.y - ext.y))
        s1, s2 = p + c1s / 2, p + c1s / 2 + S
        pairs = _pair(svc1, svc2)
        grav = [(a, b) for a, b in pairs if not a.seismic]
        if not grav:
            raise Unresolved("no gravity service combination")
        a, b = max(grav, key=lambda ab: ab[0].P + ab[1].P)
        ms1, mt1 = _local(a, axis, sign)
        ms2, mt2 = _local(b, axis, sign)
        sR = (a.P * s1 + b.P * s2 + ms1 + ms2) / (a.P + b.P)
        # length from the resultant of the gravity service loads; extended to the interior column's far face when
        # shorter (owner workbook Com1: L = spacing + column; owner decision T15): the non-uniform pressure is then
        # checked in every combination
        L = ceil_to(max(2 * sR, s2 + c2s / 2), inc)
        B = ceil_to(max(c1t, c2t), inc)
        upairs = _pair(ult1, ult2)
        bearing_ok = False
        while B <= 8.0 + 1e-9:
            rep = self._comb_service(pairs, L, B, s1, s2, axis, sign, sw)
            if rep is not None:
                bearing_ok = True
                if self._ld_fits((B - max(c1t, c2t)) / 2):
                    for D in self.depth_range():
                        for phi in sorted(self.site.bars_mm):
                            d = self.d_eff(D, phi)
                            if d <= 0:
                                continue
                            r = self._comb_ultimate(upairs, L, B, D, d, phi, s1, s2, c1s, c1t, c2s, c2t, p, axis, sign)
                            if r is not None:
                                return {"type": "combined", "L": L, "B": B, "s1": s1, "s2": s2, **rep, **r,
                                        "concrete_m3": L * B * D,
                                        "steel_kg": r["steel_m3_per"] * self.g("quantities", "steel_density_kg_m3")}
            B = round(B + inc, 6)
        raise Unresolved(f"combined footing {ext.label}-{intr.label}: no width up to 8 m meets the "
                         + ("flexure / shear / anchorage checks" if bearing_ok else "bearing check"))

    def _comb_service(self, pairs, L, B, s1, s2, axis, sign, sw) -> dict[str, Any] | None:
        rep: dict[str, Any] = {}
        for kind in (False, True):
            acts = [(a, b) for a, b in pairs if a.seismic == kind]
            if not acts:
                continue
            allow = self.site.allowable(kind)
            qmax_g, gov = -1e9, None
            for a, b in acts:
                P = a.P + b.P
                if P <= 0:
                    return None
                ms1, mt1 = _local(a, axis, sign)
                ms2, mt2 = _local(b, axis, sign)
                es = (a.P * s1 + b.P * s2 + ms1 + ms2) / P - L / 2
                et = (mt1 + mt2) / P
                qmax = sw * P / (L * B) * (1 + 6 * abs(es) / L + 6 * abs(et) / B)
                qmin = sw * P / (L * B) * (1 - 6 * abs(es) / L - 6 * abs(et) / B)
                if qmin < -1e-9 or qmax > allow + 1e-9:
                    return None
                if qmax > qmax_g:
                    qmax_g, gov = qmax, a.combo
            tag = "eq" if kind else "gravity"
            rep.update({f"q_max_{tag}": qmax_g, f"q_allow_{tag}": allow, f"q_combo_{tag}": gov})
        return rep

    def _comb_ultimate(self, pairs, L, B, D, d, phi, s1, s2, c1s, c1t, c2s, c2t, p, axis, sign) -> dict[str, Any] | None:
        s = np.linspace(0, L, GRID)
        m_pos = m_neg = v_max = 0.0
        punch = [0.0, 0.0]
        mt = [0.0, 0.0]
        for a, b in pairs:
            P = a.P + b.P
            if P <= 0:
                continue
            ms1, _ = _local(a, axis, sign)
            ms2, _ = _local(b, axis, sign)
            mc = a.P * s1 + b.P * s2 + ms1 + ms2 - P * L / 2
            try:
                w = line_pressure(P, mc, L, s)
            except Unresolved:
                return None
            V, M = beam_diagrams(L, w, s, [(s1, a.P, ms1), (s2, b.P, ms2)])
            outside = ~(((s > s1 - c1s / 2) & (s < s1 + c1s / 2)) | ((s > s2 - c2s / 2) & (s < s2 + c2s / 2)))
            m_pos, m_neg = max(m_pos, M[outside].max()), max(m_neg, -M[outside].min())
            for pos in (s1 + c1s / 2 + d, s2 - c2s / 2 - d, s2 + c2s / 2 + d):
                if 0 < pos < L and (pos < s2 - c2s / 2 or pos > s2 + c2s / 2):
                    v_max = max(v_max, abs(float(np.interp(pos, s, V))))
            for i, (act, si, cs, ct, edge) in enumerate(((a, s1, c1s, c1t, p), (b, s2, c2s, c2t, None))):
                q = float(np.interp(si, s, w)) / B
                if edge is not None and edge < d / 2:
                    ain, b0 = (edge + cs + d / 2) * (ct + d), 2 * (edge + cs + d / 2) + (ct + d)
                else:
                    ain, b0 = (cs + d) * (ct + d), 2 * (cs + d) + 2 * (ct + d)
                punch[i] = max(punch[i], (act.P - q * ain) / (b0 * d) / 1000.0)
                at = (B - ct) / 2
                mt[i] = max(mt[i], act.P / B * at * at / 2)
        ql = self.mat.q_lim
        if max(m_pos, m_neg) > ql * B * d * d:
            return None
        ast_b = self.ast_design(m_pos, B, d, D)
        ast_t = self.ast_design(m_neg, B, d, D)
        bb, bt = self.bars(phi, ast_b, B, d), self.bars(phi, ast_t, B, d)
        strips = []
        for i, (si, cs, ct) in enumerate(((s1, c1s, c1t), (s2, c2s, c2t))):
            # transverse strip under each column: column width + d each side (owner workbook Com1 "2d + c")
            width = min(si + cs / 2 + d, L) - max(si - cs / 2 - d, 0.0)
            if mt[i] > ql * width * d * d:
                return None
            strips.append((width, self.bars(phi, self.ast_design(mt[i], width, d, D), width, d)))
        if bb is None or bt is None or any(x[1] is None for x in strips):
            return None
        pt = 100 * min(bb["ast_prov"], bt["ast_prov"]) / (B * d)
        tc = self.mat.tau_c(pt)
        tau = v_max / (B * d) / 1000.0
        tp = [self.mat.tau_punch(min(c1s, c1t), max(c1s, c1t)), self.mat.tau_punch(min(c2s, c2t), max(c2s, c2t))]
        if tau > tc or punch[0] > tp[0] or punch[1] > tp[1]:
            return None
        # transverse cantilever bars anchored beyond the column faces (IS 456 cl. 34.2.4.3)
        ld_req, ld_av = self.mat.ld(phi), (B - max(c1t, c2t)) / 2 - self.site.cover_mm / 1000.0
        if ld_req > ld_av:
            return None
        rest = L - sum(x[0] for x in strips)
        trans_min = self.bars(phi, self.g("flexure", "min_steel_ratio_gross") * max(rest, 0.0) * D, max(rest, 1e-6), d)
        steel = (bb["ast_prov"] + bt["ast_prov"]) * L + sum(x[1]["ast_prov"] for x in strips) * B \
            + (trans_min["ast_prov"] * B if trans_min and rest > 0 else 0.0)
        return {"D": D, "d": d, "phi": phi, "mu_bottom": m_pos, "mu_top": m_neg, "bars_bottom_long": bb["text"],
                "bars_top_long": bt["text"], "mu_transverse": max(mt), "bars_transverse": strips[0][1]["text"]
                if mt[0] >= mt[1] else strips[1][1]["text"], "bars_transverse_rest": trans_min["text"] if trans_min else "-",
                "tau_one_way": tau, "tau_c": tc, "pt": pt, "tau_punch": max(punch), "tau_c_punch": min(tp),
                "ld_required": ld_req, "ld_available": ld_av, "steel_m3_per": steel}

    def strap(self, ext: Column, intr: Column, axis: str, sign: int, p: float,
              svc1: list[Action], ult1: list[Action], ult2: list[Action], interior_pad: dict[str, Any]) -> dict[str, Any]:
        sw = self.g("loads", "self_weight_factor")
        inc = self.g("geometry", "plan_increment_m")
        c1s, c1t = (ext.cx, ext.cy) if axis == "x" else (ext.cy, ext.cx)
        c2s = intr.cx if axis == "x" else intr.cy
        S = abs((intr.x - ext.x) if axis == "x" else (intr.y - ext.y))
        s1 = p + c1s / 2
        L1 = ceil_to(2 * s1, inc)
        if L1 / 2 - s1 <= 1e-9:
            L1 = round(L1 + inc, 6)
        bs = c1t
        dens = self.g("quantities", "steel_density_kg_m3")
        bearing_ok = False
        while L1 <= 6.0 + 1e-9 and L1 / 2 - s1 < S:
            e = L1 / 2 - s1
            B1 = L1                                       # square exterior footing (owner workbook L = B)
            rep = self._strap_service(svc1, L1, e, S, axis, sign, sw)
            if rep is not None:
                bearing_ok = True
                if self._ld_fits((B1 - bs) / 2):
                    for D in self.depth_range():
                        for phi in sorted(self.site.bars_mm):
                            d = self.d_eff(D, phi)
                            if d <= 0:
                                continue
                            r = self._strap_slab(ult1, L1, B1, D, d, phi, e, S, p, c1s, c1t, bs, axis, sign, sw)
                            if r is None:
                                continue
                            beam = self._strap_beam(ult1, L1, e, S, s1, c1s, c2s, bs, D, axis, sign)
                            strap_len = S - c1s / 2 - c2s / 2
                            conc = L1 * B1 * D + bs * beam["D"] * strap_len + interior_pad["concrete_m3"]
                            steel = r["steel_m3_per"] * dens + beam["steel_m3"] * dens + interior_pad["steel_kg"]
                            return {"type": "strap", "L": L1, "B": B1, "e": e, "D": D, "d": d, **rep, **r,
                                    "beam": beam, "interior": interior_pad, "concrete_m3": conc, "steel_kg": steel}
            L1 = round(L1 + inc, 6)
        raise Unresolved(f"strap footing {ext.label}: no exterior footing up to 6 m meets the "
                         + ("flexure / shear / anchorage checks" if bearing_ok else "bearing check"))

    def _strap_service(self, acts, L1, e, S, axis, sign, sw) -> dict[str, Any] | None:
        rep: dict[str, Any] = {}
        for kind in (False, True):
            sub = [a for a in acts if a.seismic == kind]
            if not sub:
                continue
            allow = self.site.allowable(kind)
            qmax_g, gov = -1e9, None
            for a in sub:
                ms, mt = _local(a, axis, sign)
                R = (a.P * S - ms) / (S - e)
                if R <= 0:
                    return None
                et = mt / R
                qmax = sw * R / (L1 * L1) * (1 + 6 * abs(et) / L1)
                qmin = sw * R / (L1 * L1) * (1 - 6 * abs(et) / L1)
                if qmin < -1e-9 or qmax > allow + 1e-9:
                    return None
                if qmax > qmax_g:
                    qmax_g, gov = qmax, a.combo
            tag = "eq" if kind else "gravity"
            rep.update({f"q_max_{tag}": qmax_g, f"q_allow_{tag}": allow, f"q_combo_{tag}": gov})
        return rep

    def _strap_slab(self, ult, L1, B1, D, d, phi, e, S, p, c1s, c1t, bs, axis, sign, sw) -> dict[str, Any] | None:
        mt = vt = vl = vp = 0.0
        for a in ult:
            ms, _ = _local(a, axis, sign)
            R = (a.P * S - ms) / (S - e)
            if R <= 0:
                continue
            w = sw * R / (L1 * B1)
            at = (B1 - bs) / 2
            mt = max(mt, w * at * at / 2 * L1)                      # transverse cantilever from the strap faces
            vt = max(vt, w * max(at - d, 0.0))                       # per m, along B
            vl = max(vl, w * max(L1 - p - c1s - d, 0.0))             # per m, along L (owner workbook D36)
            if p < d / 2:
                ain = (p + c1s + d / 2) * (c1t + d)
            else:
                ain = (c1s + d) * (c1t + d)
            vp = max(vp, w * (L1 * B1 - ain))
        ql = self.mat.q_lim
        if mt > ql * L1 * d * d:
            return None
        ast_t = self.ast_design(mt, L1, d, D)
        bt = self.bars(phi, ast_t, L1, d)
        bl = self.bars(phi, self.g("flexure", "min_steel_ratio_gross") * B1 * D, B1, d)
        if bt is None or bl is None:
            return None
        pt = 100 * min(bt["ast_prov"] / (L1 * d), bl["ast_prov"] / (B1 * d))
        tc = self.mat.tau_c(pt)
        tau = max(vt, vl) / d / 1000.0
        b0 = 2 * (p + c1s + d / 2) + (c1t + d) if p < d / 2 else 2 * (c1s + d) + 2 * (c1t + d)
        tpun = vp / (b0 * d) / 1000.0
        tp = self.mat.tau_punch(min(c1s, c1t), max(c1s, c1t))
        if tau > tc or tpun > tp:
            return None
        ld_req, ld_av = self.mat.ld(phi), (B1 - bs) / 2 - self.site.cover_mm / 1000.0
        if ld_req > ld_av:
            return None
        return {"phi": phi, "ld_required": ld_req, "ld_available": ld_av, "mu_transverse": mt, "bars_transverse": bt["text"], "bars_long": bl["text"],
                "tau_one_way": tau, "tau_c": tc, "pt": pt, "tau_punch": tpun, "tau_c_punch": tp,
                "steel_m3_per": bt["ast_prov"] * B1 + bl["ast_prov"] * L1}

    def _strap_beam(self, ult, L1, e, S, s1, c1s, c2s, b, D_footing, axis, sign) -> dict[str, Any]:
        sb = self.cfg["strap_beam"]
        cover = float(_v(sb["cover_to_bar_centroid_mm"])) / 1000.0
        s2 = s1 + S
        s = np.linspace(0, s2, GRID)
        m_max = v_max = 0.0
        gov = None
        for a in ult:
            ms, _ = _local(a, axis, sign)
            R = (a.P * S - ms) / (S - e)
            if R <= 0:
                continue
            w = np.where(s <= L1, R / L1, 0.0)
            V, M = beam_diagrams(s2, w, s, [(s1, a.P, ms)])
            zone = (s >= s1 + c1s / 2) & (s <= s2 - c2s / 2)
            mm = float(np.abs(M[zone]).max())
            if mm > m_max:
                m_max, gov = mm, a.combo
            v_max = max(v_max, float(np.abs(V[zone]).max()))
        ql = self.mat.q_lim
        d = math.sqrt(m_max / (ql * b)) if m_max > 0 else 0.0
        D = max(ceil_to(d + cover, float(_v(sb["depth_increment_m"]))), D_footing)
        d = D - cover
        while True:
            fy = self.mat.fy
            ast = max(self.mat.ast_required(m_max, b, d),
                      float(_v(self.cfg["strap_beam_limits"]["min_tension_steel_coefficient"])) * b * d / fy)
            tau = v_max / (b * d) / 1000.0
            tmax = float(_grade_value(self.cfg["strap_beam_limits"]["tau_c_max_table_20"], self.mat.fck, "IS 456 Table 20"))
            pt = 100 * ast / (b * d)
            if tau <= tmax and pt <= 1.25:
                break
            D = round(D + float(_v(sb["depth_increment_m"])), 6)
            d = D - cover
            if D > 3.0:
                raise Unresolved("strap beam deeper than 3 m")
        phi = max(self.site.bars_mm)
        abar = math.pi * (phi / 1000) ** 2 / 4
        n = max(2, math.ceil(ast / abar))
        prov = n * abar
        ast_min = float(_v(self.cfg["strap_beam_limits"]["min_tension_steel_coefficient"])) * b * d / self.mat.fy
        nb = max(2, math.ceil(ast_min / abar))
        tc = self.mat.tau_c(100 * prov / (b * d))
        st = sb["stirrup"]
        asv = st["legs"] * math.pi * (st["diameter_mm"] / 1000) ** 2 / 4
        smax = min(float(_v(sb["max_stirrup_spacing_times_d"])) * d, float(_v(sb["max_stirrup_spacing_mm"])) / 1000)
        s_min_reinf = asv * 0.87 * self.mat.fy / (float(_v(sb["min_shear_reinf_coefficient"])) * b)
        vus = max(v_max - tc * 1000 * b * d, 0.0)
        s_req = asv * 0.87 * self.mat.fy * 1000 * d / vus if vus > 0 else smax
        sv = math.floor(min(smax, s_min_reinf, s_req) * 1000 / 25) * 25 / 1000
        if sv <= 0:
            raise Unresolved("strap beam: stirrup spacing below 25 mm")
        length = S - c1s / 2 - c2s / 2
        n_st = math.ceil(length / sv) + 1
        perim = 2 * (b + D) - 8 * cover                           # one closed 2-legged stirrup
        steel = (n + nb) * abar * S + n_st * (asv / st["legs"]) * perim
        return {"b": b, "D": D, "d": d, "mu": m_max, "vu": v_max, "combo": gov, "ast_req": ast,
                "bars": f"top {n} - {phi:g} mm, bottom {nb} - {phi:g} mm", "tau_v": tau, "tau_c": tc,
                "stirrups": f"{st['legs']}-legged {st['diameter_mm']} mm @ {sv*1000:g} mm c/c", "steel_m3": steel}


def _local(a: Action, axis: str, sign: int) -> tuple[float, float]:
    """Load-shift moments along the footing axis (toward the interior column) and across it."""
    return (sign * a.mx, a.my) if axis == "x" else (sign * a.my, a.mx)


def _pair(acts1: list[Action], acts2: list[Action]) -> list[tuple[Action, Action]]:
    """Actions of two joints for the same combination and step (same order: both lists come from one generator)."""
    if len(acts1) != len(acts2) or any(a.combo != b.combo for a, b in zip(acts1, acts2)):
        raise FoundationInputError("the two columns of a combined / strap footing have different load combinations")
    return list(zip(acts1, acts2))


# ----------------------------------------------------------------------------------------------- project
SIDES = {"X-": ("x", 1), "X+": ("x", -1), "Y-": ("y", 1), "Y+": ("y", -1)}


def partner(col: Column, side: str, columns: dict[str, Column], tol: float) -> Column | None:
    axis, sign = SIDES[side]
    best = None
    for c in columns.values():
        if c.label == col.label:
            continue
        along, across = ((c.x - col.x), (c.y - col.y)) if axis == "x" else ((c.y - col.y), (c.x - col.x))
        if abs(across) <= tol and along * sign > tol and (best is None or abs(along) < best[0]):
            best = (abs(along), c)
    return best[1] if best else None


def overlaps(rects: list[tuple[str, float, float, float, float]]) -> list[dict[str, Any]]:
    """rects: (name, xmin, xmax, ymin, ymax); pairs whose plan areas overlap."""
    out = []
    for (n1, a0, a1, b0, b1), (n2, c0, c1, d0, d1) in itertools.combinations(rects, 2):
        ox, oy = min(a1, c1) - max(a0, c0), min(b1, d1) - max(b0, d0)
        if ox > 1e-6 and oy > 1e-6:
            out.append({"a": n1, "b": n2, "overlap_x": ox, "overlap_y": oy})
    return out


def design_project(columns: dict[str, Column], load: LoadModel, react: Reactions, mat: Materials,
                   site: SiteInputs, cfg: dict[str, Any]) -> dict[str, Any]:
    dz = Designer(cfg, mat, site)
    tol = float(_v(cfg["geometry"]["same_line_tolerance_m"]))
    svc, ult = {}, {}
    for lab in columns:
        svc[lab] = service_actions(load, react, lab, cfg)
        ult[lab] = ultimate_actions(load, react, lab)
    pl = {}
    for row in site.property_line:
        lab = str(row["label"])
        if lab not in columns:
            raise FoundationInputError(f"Property Line: base joint {lab!r} is not a base column joint "
                                       f"(known: {sorted(columns, key=lambda s: (len(s), s))})")
        if row["side"] not in SIDES:
            raise FoundationInputError(f"Property Line {lab}: side {row['side']!r} not one of {list(SIDES)}")
        if lab in pl:
            pl[lab] = None                                   # two sides: corner column
        else:
            pl[lab] = row
    isolated, unresolved = {}, []
    for lab, col in columns.items():
        if lab in pl:
            continue
        try:
            isolated[lab] = dz.isolated(col, svc[lab], ult[lab])
        except Unresolved as exc:
            unresolved.append({"element": f"isolated {lab}", "reason": str(exc)})
    options = []
    for lab, row in pl.items():
        if row is None:
            unresolved.append({"element": f"property line {lab}",
                               "reason": "two property-line sides on one column (corner): not supported, engineer design"})
            continue
        col = columns[lab]
        mate = partner(col, row["side"], columns, tol)
        if mate is None:
            unresolved.append({"element": f"property line {lab}", "reason": "no interior column on the same line"})
            continue
        axis, sign = SIDES[row["side"]]
        p = float(row["edge_to_face_mm"]) / 1000.0
        entry: dict[str, Any] = {"label": lab, "side": row["side"], "partner": mate.label}
        for kind in ("combined", "strap"):
            try:
                if kind == "combined":
                    entry[kind] = dz.combined(col, mate, axis, sign, p, svc[lab], svc[mate.label], ult[lab], ult[mate.label])
                else:
                    pad = isolated.get(mate.label) or dz.isolated(mate, svc[mate.label], ult[mate.label])
                    entry[kind] = dz.strap(col, mate, axis, sign, p, svc[lab], ult[lab], ult[mate.label], pad)
            except Unresolved as exc:
                entry[kind] = None
                unresolved.append({"element": f"{kind} {lab}-{mate.label}", "reason": str(exc)})
        entry["recommendation"], entry["recommendation_reason"] = _economic(entry, site)
        options.append(entry)
    rects = [(f"F-{lab}", r["x"] - r["Lx"] / 2, r["x"] + r["Lx"] / 2, r["y"] - r["Ly"] / 2, r["y"] + r["Ly"] / 2)
             for lab, r in isolated.items()]
    return {"isolated": [isolated[k] for k in sorted(isolated, key=lambda s: (len(s), s))], "property_line": options,
            "overlaps": overlaps(rects), "unresolved": unresolved,
            "materials": {"fck": mat.fck, "fy": mat.fy, "xu_max_d": mat.xu_max, "q_lim": mat.q_lim / 1000.0}}


def _economic(entry: dict[str, Any], site: SiteInputs) -> tuple[str | None, str]:
    c, s = entry.get("combined"), entry.get("strap")
    if c is None or s is None:
        return None, "only one option could be designed" if (c or s) else "neither option could be designed"
    if site.concrete_rate is None or site.steel_rate is None:
        return None, "unit rates (foundation.concrete_rate_per_m3, foundation.steel_rate_per_kg) not given"
    for opt in (c, s):
        opt["cost"] = opt["concrete_m3"] * site.concrete_rate + opt["steel_kg"] * site.steel_rate
    return ("combined" if c["cost"] <= s["cost"] else "strap"), "lower cost at the given unit rates"


# ----------------------------------------------------------------------------------------------- tables
def _csv(folder: Path, name: str) -> pd.DataFrame:
    path = folder / f"{name}.csv"
    if not path.exists():
        try:
            where = path.parent.resolve().relative_to(ROOT).as_posix()
        except ValueError:
            where = path.parent.name
        extra = (": the extraction of this project predates TASKS T15 (the sample fixtures are never re-extracted, "
                 "D17; owner decision T15 2026-12-16); re-run main.py extract") if name == "37_Joint_Reactions_Cases" else ""
        raise Unresolved(f"{path.name} not in {where}{extra}")
    return pd.read_csv(path, encoding="utf-8", encoding_errors="replace")


def base_columns(tables: Path) -> dict[str, Column]:
    """Columns standing on restrained Base joints: plan position (14_Joint_Coordinates), section (17, 22b).
    Section depth t3 lies along the local 2 axis, which is global X for a column at angle 0 (the .e2k writes ANG only
    when it is not 0; a rotated rectangular column is refused)."""
    rest = _csv(tables, "20_Joint_Restraints")
    base = rest[rest["Story"].astype(str).str.lower() == "base"]
    coords = _csv(tables, "14_Joint_Coordinates").set_index("Joint")
    conn = _csv(tables, "15b_Column_Connectivity")
    assign = _csv(tables, "17_Frame_Assignments")
    rect = _csv(tables, "22b_Frame_Sect_Rect").set_index("Name")
    out: dict[str, Column] = {}
    for _, r in base.iterrows():
        uid = int(r["UniqueName"])
        frames = conn[conn["UniquePtI"] == uid]
        if frames.empty:
            continue
        if len(frames) > 1:
            raise FoundationInputError(f"base joint {r['Label']}: {len(frames)} columns start there")
        f = frames.iloc[0]
        a = assign[(assign["UniqueName"] == f["UniqueName"])]
        if a.empty:
            raise FoundationInputError(f"column {f['ColumnBay']} ({f['Story']}): no row in 17_Frame_Assignments")
        sect = str(a.iloc[0]["AnalysisSect"])
        if sect not in rect.index:
            raise Unresolved(f"column {f['ColumnBay']}: section {sect!r} is not rectangular (22b_Frame_Sect_Rect)")
        t3, t2 = float(rect.loc[sect, "t3"]), float(rect.loc[sect, "t2"])
        c = coords.loc[uid]
        out[str(r["Label"])] = Column(str(r["Label"]), float(c["GlobalX"]), float(c["GlobalY"]), t3, t2, sect)
    return out


def crosscheck(load: LoadModel, react: Reactions, table11: pd.DataFrame, tol: float) -> dict[str, Any]:
    """Rebuild every combination present in 11_Joint_Reactions from the case reactions; returns the largest
    difference (kN, kN m) and raises when it exceeds tol."""
    worst, checked = 0.0, 0
    for (label, combo), grp in table11.groupby([table11["Label"].astype(str), table11["OutputCase"].astype(str)]):
        if combo not in load.combos:
            continue
        vals = np.array(react.combine(label, load.combos[combo]))
        rows = {str(t): g[FORCE_COLS].to_numpy(dtype=float)[0] for t, g in grp.groupby(grp["StepType"].fillna(""))}
        if "Max" in rows:
            diff = max(np.abs(vals.max(axis=0) - rows["Max"]).max(), np.abs(vals.min(axis=0) - rows["Min"]).max())
        else:
            if len(vals) != 1:
                raise FoundationInputError(f"{combo} at {label}: steps rebuilt but 11_Joint_Reactions has one row")
            diff = np.abs(vals[0] - rows[""]).max()
        worst, checked = max(worst, float(diff)), checked + 1
    if checked and worst > tol:
        raise FoundationInputError(f"superposition of 37_Joint_Reactions_Cases differs from 11_Joint_Reactions by "
                                   f"{worst:.4f} (> {tol}): case and combination tables do not belong together")
    return {"rows_checked": checked, "max_difference": worst}


# ----------------------------------------------------------------------------------------------- report rows
def _mm(x: float) -> str:
    return f"{x * 1000:.0f}"


def report_rows(res: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Rows of the report tables (config/figure_slots.yaml tables table.foundation.*)."""
    pads, bearing, checks, sched, pl = [], [], [], [], []
    for r in res["isolated"]:
        name = f"F-{r['label']}"
        size = f"{r['Lx']:.2f} x {r['Ly']:.2f}"
        pads.append({"footing": name, "column": r["column"], "size": size, "depth": r["D"] * 1000,
                     "bars_x": r["bars_x"], "bars_y": r["bars_y"]})
        has_eq = "q_max_eq" in r
        eq_governs = has_eq and r["q_max_eq"] / r["q_allow_eq"] >= r["q_max_gravity"] / r["q_allow_gravity"]
        bearing.append({"footing": name, "q_gravity": r["q_max_gravity"], "q_allow_gravity": r["q_allow_gravity"],
                        "q_eq": r["q_max_eq"] if has_eq else "-", "q_allow_eq": r["q_allow_eq"] if has_eq else "-",
                        "q_min": min(r["q_min_gravity"], r["q_min_eq"]) if has_eq else r["q_min_gravity"],
                        "combo": r["q_combo_eq"] if eq_governs else r["q_combo_gravity"]})
        checks.append({"footing": name, "mu": max(r["mu_x"], r["mu_y"]),
                       "one_way": f"{r['tau_one_way']:.3f} / {r['tau_c']:.3f}",
                       "punching": f"{r['tau_punch']:.3f} / {r['tau_c_punch']:.3f}",
                       "ld": f"{r['ld_required']*1000:.0f} / {r['ld_available']*1000:.0f}",
                       "result": "OK" if r["ld_ok"] else "Ld NOT OK"})
        sched.append({"footing": name, "type": "Isolated", "size": f"{size} x {r['D']:.3f}",
                      "bars": f"X: {r['bars_x']}; Y: {r['bars_y']}"})
    for o in res["property_line"]:
        col = f"{o['label']} ({o['side']}) with {o['partner']}"
        for kind in ("combined", "strap"):
            d = o.get(kind)
            choice = "yes" if o.get("recommendation") == kind else "no" if o.get("recommendation") else "UNRESOLVED"
            if d is None:
                pl.append({"column": col, "option": kind, "size": "-", "bars": "not designed (see unresolved)",
                           "concrete": "-", "steel": "-", "choice": "no"})
                continue
            if kind == "combined":
                bars = (f"bottom long. {d['bars_bottom_long']}; top long. {d['bars_top_long']}; transverse under "
                        f"columns {d['bars_transverse']}, elsewhere {d['bars_transverse_rest']}")
            else:
                bm = d["beam"]
                bars = (f"footing transverse {d['bars_transverse']}, longitudinal {d['bars_long']}; strap beam "
                        f"{_mm(bm['b'])} x {_mm(bm['D'])} mm, {bm['bars']}, {bm['stirrups']}; interior footing "
                        f"F-{d['interior']['label']} {d['interior']['Lx']:.2f} x {d['interior']['Ly']:.2f} x {d['interior']['D']:.3f}")
            pl.append({"column": col, "option": kind, "size": f"{d['L']:.2f} x {d['B']:.2f} x {d['D']:.3f}",
                       "bars": bars, "concrete": d["concrete_m3"], "steel": d["steel_kg"], "choice": choice})
            if o.get("recommendation") == kind:
                sched.append({"footing": f"F-{o['label']}", "type": "Combined" if kind == "combined" else "Strap",
                              "size": f"{d['L']:.2f} x {d['B']:.2f} x {d['D']:.3f}", "bars": bars})
    return {"table.foundation.pads": pads, "table.foundation.bearing": bearing, "table.foundation.pad_checks": checks,
            "table.foundation.property_line": pl, "table.foundation.schedule": sched}


def foundation_type(res: dict[str, Any]) -> tuple[str | None, str]:
    """Text of Table 3 'Type of Foundation'; None + reason when it cannot be stated."""
    if res["unresolved"]:
        return None, "; ".join(f"{u['element']}: {u['reason']}" for u in res["unresolved"])
    kinds = ["Isolated Footing"] if res["isolated"] else []
    for o in res["property_line"]:
        if o.get("recommendation") is None:
            return None, (f"property-line column {o['label']}: combined or strap footing not chosen "
                          f"({o['recommendation_reason']})")
        name = "Combined Footing" if o["recommendation"] == "combined" else "Strap Footing"
        if name not in kinds:
            kinds.append(name)
    return ", ".join(kinds), "designed footing types (TASKS T15)"
