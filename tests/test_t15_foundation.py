"""TASKS T15: footing design (src/foundation_design.py).

Independent recomputation (pandas sums of the per-case reactions, closed-form statics), the owner footing workbook's
own example numbers where the formulas are the same, and mutation tests. Site inputs below (SBC 120 kN/m2, 50 %
increase, 50 mm cover, 12/16 mm bars, unit rates) are test inputs, not project values.
"""
from __future__ import annotations

import copy
import math
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import src.foundation_design as fd

ROOT = Path(__file__).resolve().parents[1]
T = ROOT / "projects" / "sample_reextract" / "tables"
SAMPLE_T = ROOT / "tables"


def _site(**kw) -> fd.SiteInputs:
    args = dict(sbc=120.0, increase_pct=50.0, cover_mm=50.0, bars_mm=[12.0, 16.0], concrete_rate=None,
                steel_rate=None, property_line=[])
    args.update(kw)
    return fd.SiteInputs(**args)


@pytest.fixture(scope="module")
def model():
    cfg = fd.load_config()
    load = fd.LoadModel.from_tables(fd._csv(T, "24_Load_Patterns"), fd._csv(T, "25_Load_Cases"),
                                    fd._csv(T, "26_Load_Combinations"), cfg)
    react = fd.Reactions(fd._csv(T, "37_Joint_Reactions_Cases"))
    cols = fd.base_columns(T)
    return cfg, load, react, cols


@pytest.fixture(scope="module")
def design(model):
    cfg, load, react, cols = model
    site = _site(property_line=[{"label": "2", "side": "X-", "edge_to_face_mm": 0}],
                 concrete_rate=15000.0, steel_rate=130.0)
    return fd.design_project(cols, load, react, fd.Materials(20, 500, cfg), site, cfg)


def _raw():
    r = pd.read_csv(T / "37_Joint_Reactions_Cases.csv")
    r["Label"] = r["Label"].astype(str)
    return r


# ------------------------------------------------------------------------------------------- loads
def test_case_classes_from_pattern_types(model):
    _, load, _, _ = model
    assert load.case_class == {"Dead": "dead", "Live": "live", "Roof Live": "live",
                               "EQX-ULS": "seismic", "EQY-ULS": "seismic"}
    assert "ENV-ULS" not in load.combos                      # envelopes are not superposed
    assert load.combos["1.5DL+1.5LL"] == {"Dead": 1.5, "Live": 1.5, "Roof Live": 1.5}


def test_superposition_reproduces_etabs_combinations(model):
    cfg, load, react, _ = model
    tol = float(cfg["loads"]["superposition_tolerance"]["value"])
    chk = fd.crosscheck(load, react, pd.read_csv(T / "11_Joint_Reactions.csv"), tol)
    assert chk["rows_checked"] >= 40 and chk["max_difference"] <= tol


def test_superposition_mutation_is_caught(model, tmp_path):
    cfg, load, _, _ = model
    r = _raw()
    i = r.index[(r["OutputCase"] == "Dead") & (r["Label"] == "3")][0]
    r.loc[i, "FZ"] += 1.0
    with pytest.raises(fd.FoundationInputError, match="differs from 11_Joint_Reactions"):
        fd.crosscheck(load, fd.Reactions(r), pd.read_csv(T / "11_Joint_Reactions.csv"),
                      float(cfg["loads"]["superposition_tolerance"]["value"]))


def test_service_dl_ll_is_all_dead_and_live_cases(model):
    cfg, load, react, _ = model
    r = _raw()
    for label in ("1", "3", "7"):
        acts = fd.service_actions(load, react, label, cfg)
        dl_ll = [a for a in acts if a.combo == "DL + LL"]
        assert len(dl_ll) == 1
        expect = r[(r["Label"] == label) & r["OutputCase"].isin(["Dead", "Live", "Roof Live"])]
        assert dl_ll[0].P == pytest.approx(expect["FZ"].sum(), abs=1e-9)
        assert dl_ll[0].mx == pytest.approx(-expect["MY"].sum(), abs=1e-9)
        assert dl_ll[0].my == pytest.approx(expect["MX"].sum(), abs=1e-9)
        # the model's own "DL + LL" combination has no Roof Live (logged in docs/decisions_taken.md, T15)
        model_combo = pd.read_csv(T / "11_Joint_Reactions.csv")
        m = model_combo[(model_combo["Label"].astype(str) == label) & (model_combo["OutputCase"] == "DL + LL")]
        roof = r[(r["Label"] == label) & (r["OutputCase"] == "Roof Live")]["FZ"].sum()
        assert dl_ll[0].P - float(m["FZ"].iloc[0]) == pytest.approx(roof, abs=1e-3)


def test_seismic_working_load_is_uls_case_over_1_5(model):
    cfg, load, react, _ = model
    r = _raw()
    acts = fd.service_actions(load, react, "1", cfg)
    names = {a.combo for a in acts if a.seismic}
    assert names == {f"{base} {s} {c}/1.5" for base in ("DL + LL", "DL") for s in "+-" for c in ("EQX-ULS", "EQY-ULS")}
    eqx = r[(r["Label"] == "1") & (r["OutputCase"] == "EQX-ULS")].sort_values("StepNumber")["FZ"].to_numpy()
    dead = r[(r["Label"] == "1") & (r["OutputCase"] == "Dead")]["FZ"].sum()
    got = sorted(a.P for a in acts if a.combo == "DL - EQX-ULS/1.5")
    assert got == pytest.approx(sorted(dead - eqx / 1.5), abs=1e-9)


def test_seismic_factor_missing_is_unresolved(model):
    cfg, load, react, _ = model
    bad = copy.deepcopy(cfg)
    bad["loads"]["seismic_factor"]["value"] = None
    with pytest.raises(fd.Unresolved, match="seismic load factor"):
        fd.service_actions(load, react, "1", bad)


def test_mixed_load_case_is_refused(model, tmp_path):
    cfg = model[0]
    cases = pd.read_csv(T / "25_Load_Cases.csv")
    extra = cases.iloc[[0]].copy()
    extra["LoadName"] = "Live"
    extra["Name"] = "Dead"
    with pytest.raises(fd.FoundationInputError, match="mixes"):
        fd.LoadModel.from_tables(pd.read_csv(T / "24_Load_Patterns.csv"), pd.concat([cases, extra]),
                                 pd.read_csv(T / "26_Load_Combinations.csv"), cfg)


# ------------------------------------------------------------------------------------------- statics
@pytest.mark.parametrize("e", [0.0, 0.1, 0.25, 0.45])
def test_line_pressure_equilibrium(e):
    L, P = 2.0, 300.0
    s = np.linspace(0, L, 20001)
    w = fd.line_pressure(P, P * e, L, s)
    assert np.trapezoid(w, s) == pytest.approx(P, rel=1e-4)
    assert np.trapezoid(w * (s - L / 2), s) == pytest.approx(P * e, rel=1e-3, abs=1e-6)
    assert w.min() >= -1e-9


def test_line_pressure_outside_footing_is_unresolved():
    with pytest.raises(fd.Unresolved):
        fd.line_pressure(100.0, 100.0 * 1.2, 2.0, np.linspace(0, 2, 11))
    with pytest.raises(fd.Unresolved, match="uplift"):
        fd.line_pressure(-5.0, 0.0, 2.0, np.linspace(0, 2, 11))


def test_tau_c_table_19_and_punching(model):
    mat = fd.Materials(20, 500, model[0])
    assert mat.tau_c(0.375) == pytest.approx(0.42)            # midway between 0.25 -> 0.36 and 0.50 -> 0.48
    assert mat.tau_c(0.10) == pytest.approx(0.28)             # Table 19 row "<= 0.15"
    with pytest.raises(fd.Unresolved):
        mat.tau_c(1.30)
    assert mat.tau_punch(0.355, 0.355) == pytest.approx(0.25 * math.sqrt(20))
    assert mat.tau_punch(0.3, 0.6) == pytest.approx(0.25 * math.sqrt(20))      # ks = 0.5 + 0.5 = 1
    assert mat.tau_punch(0.2, 0.8) == pytest.approx(0.75 * 0.25 * math.sqrt(20))
    with pytest.raises(fd.Unresolved, match="M25"):
        fd.Materials(25, 500, model[0]).tau_c(0.3)


# ------------------------------------------------------------------------- owner workbook examples
def test_workbook_isolated_sheet_numbers(model):
    """'Isolated Footing (3)': Pu 687 kN (458 x 1.5), Mu 4 kN m, 1.9812 m square, d 0.41 m, column 0.304 m."""
    mat = fd.Materials(20, 500, model[0])
    L = 1.9812
    s = np.linspace(0, L, 40001)
    w = 1.1 * fd.line_pressure(1.5 * 458, 1.5 * 2.666, L, s) / L       # kN/m2 (per metre of width)
    assert w[-1] == pytest.approx(195.9214939901536, rel=1e-4)         # C27
    assert w[0] == pytest.approx(189.13351675103164, rel=1e-4)         # C28
    face = L / 2 + 0.304 / 2
    m = np.trapezoid(np.where(s >= face, w * (s - face), 0.0), s)
    c27, c33, c32 = 195.9214939901536, 193.04828698796922, 0.8386
    assert m == pytest.approx((c27 + c33) / 2 * c32 * (c32 / 3) * (c33 + 2 * c27) / (c33 + c27), rel=1e-4)
    # C43: 12 mm @ 150 (753.982 mm2/m) on d = 410 mm resists 128.29 kN m/m; the inverse gives the steel back
    assert mat.ast_required(128.29, 1.0, 0.41) * 1e6 == pytest.approx(753.982, rel=1e-4)
    assert mat.xu_max == pytest.approx(0.0035 / (0.0055 + 0.87 * 500 / 200000))
    assert mat.q_lim / 1000 == pytest.approx(2.66, abs=0.005)          # C9 (workbook rounds k down to 0.456)


def test_workbook_eccentric_sheet_numbers(model):
    """'Eccentric footing': P 230 kN factored, L = B = 1.5 m, p 0.15 m, column 0.3 m, S 4.36 m."""
    cfg = model[0]
    dz = fd.Designer(cfg, fd.Materials(20, 500, cfg), _site(sbc=150.0))
    e = 1.5 / 2 - (0.3 / 2 + 0.15)
    assert e == pytest.approx(0.45)                                    # D25
    act = fd.Action("1.5(DL+LL)/1.5", 230 / 1.5, 0.0, 0.0)
    rep = dz._strap_service([act], 1.5, e, 4.36, "x", 1, 1.1)
    assert rep["q_max_gravity"] == pytest.approx(83.59041394335513, rel=1e-9)   # D28 (R = 188.078 kN, D27)


# ------------------------------------------------------------------------------------- isolated pads
def _service_pressures(act: fd.Action, lx: float, ly: float, sw: float) -> tuple[float, float]:
    P = sw * act.P
    ex, ey = abs(act.mx / act.P), abs(act.my / act.P)
    return P / (lx * ly) * (1 + 6 * ex / lx + 6 * ey / ly), P / (lx * ly) * (1 - 6 * ex / lx - 6 * ey / ly)


def test_pads_meet_bearing_and_no_tension_and_are_minimal(model, design):
    cfg, load, react, cols = model
    sw, inc = 1.1, 0.05
    site = _site()
    assert len(design["isolated"]) == 7                                 # 8 base columns, joint 2 on the line
    for pad in design["isolated"]:
        acts = fd.service_actions(load, react, pad["label"], cfg)

        def ok(lx, ly):
            for a in acts:
                qmax, qmin = _service_pressures(a, lx, ly, sw)
                if qmax > site.allowable(a.seismic) + 1e-9 or qmin < -1e-9:
                    return False
            return True
        assert ok(pad["Lx"], pad["Ly"]), pad["label"]
        assert not ok(pad["Lx"] - inc, pad["Ly"] - inc), pad["label"]


def _face_moment(P, m, L, c, sw):
    """Closed-form moment at the column face of the more loaded cantilever (full or partial contact)."""
    e, a = m / P, (L - c) / 2
    if abs(e) <= L / 6:
        q0, k = P / L, 12 * P * abs(e) / L ** 3                         # w(x) = q0 + k x, x from the centre
        return sw * ((q0 + k * c / 2) * a * a / 2 + k * a ** 3 / 3)
    cl = 3 * (L / 2 - abs(e))                                           # triangular contact length
    wmax = 2 * P / cl
    # contact from the loaded edge: w = wmax (1 - t / cl), t from the edge; moment about the face at t = a
    t = np.linspace(0, min(a, cl), 20001)
    return sw * np.trapezoid(wmax * (1 - t / cl) * (a - t), t)


def test_pad_moments_match_closed_form(model, design):
    cfg, load, react, cols = model
    for pad in design["isolated"][:3]:
        col = cols[pad["label"]]
        acts = [a for a in fd.ultimate_actions(load, react, pad["label"]) if a.P > 0]
        mx = max(_face_moment(a.P, a.mx, pad["Lx"], col.cx, 1.1) for a in acts)
        my = max(_face_moment(a.P, a.my, pad["Ly"], col.cy, 1.1) for a in acts)
        assert pad["mu_x"] == pytest.approx(mx, rel=2e-3)
        assert pad["mu_y"] == pytest.approx(my, rel=2e-3)


def test_pad_steel_shear_and_anchorage(model, design):
    cfg = model[0]
    mat = fd.Materials(20, 500, cfg)
    for pad in design["isolated"]:
        d, D = pad["d"], pad["D"]
        assert D >= 0.15 and d == pytest.approx(D - 0.05 - 1.5 * pad["phi"] / 1000)
        for key, width in (("x", pad["Ly"]), ("y", pad["Lx"])):
            assert pad[f"ast_{key}_prov"] >= pad[f"ast_{key}_req"] - 1e-12
            assert pad[f"ast_{key}_req"] >= 0.0012 * width * D - 1e-12
            spacing = float(pad[f"bars_{key}"].split("@")[1].split("mm")[0])
            assert 100 <= spacing <= min(3 * d * 1000, 300)
        assert pad["tau_one_way"] <= mat.tau_c(pad["pt"]) + 1e-12
        assert pad["tau_punch"] <= mat.tau_punch(0.355, 0.355) + 1e-12
        assert pad["ld_required"] == pytest.approx(pad["phi"] * 0.87 * 500 / (4 * 1.2 * 1.6) / 1000)
        assert pad["ld_required"] <= pad["ld_available"]
        assert pad["mu_x"] <= mat.q_lim * pad["Ly"] * d * d


def test_lower_sbc_gives_larger_pads(model, design):
    cfg, load, react, cols = model
    small = fd.design_project(cols, load, react, fd.Materials(20, 500, cfg), _site(sbc=90.0), cfg)
    base = {p["label"]: p["Lx"] for p in design["isolated"]}
    got = {p["label"]: p["Lx"] for p in small["isolated"]}
    assert all(got[k] >= base[k] for k in base)
    assert any(got[k] > base[k] for k in base)


def test_missing_increase_is_unresolved(model):
    cfg, load, react, cols = model
    res = fd.design_project(cols, load, react, fd.Materials(20, 500, cfg), _site(increase_pct=None), cfg)
    assert not res["isolated"] and len(res["unresolved"]) == 8
    assert all("sbc_increase_eq_pct" in u["reason"] for u in res["unresolved"])


# ------------------------------------------------------------------------------------- property line
def test_property_line_options(model, design):
    cfg, load, react, cols = model
    (opt,) = design["property_line"]
    assert opt["partner"] == "6" and opt["side"] == "X-"
    comb, strap = opt["combined"], opt["strap"]
    S = cols["6"].x - cols["2"].x
    assert comb["s2"] - comb["s1"] == pytest.approx(S)
    assert comb["L"] >= comb["s2"] + 0.355 / 2 - 1e-9                   # reaches the interior column (owner T15)
    assert comb["q_max_gravity"] <= 120 + 1e-9 and comb["q_max_eq"] <= 180 + 1e-9
    assert strap["q_max_gravity"] <= 120 + 1e-9 and strap["e"] == pytest.approx(strap["L"] / 2 - 0.355 / 2)
    assert strap["interior"]["label"] == "6"
    cost = {k: opt[k]["concrete_m3"] * 15000 + opt[k]["steel_kg"] * 130 for k in ("combined", "strap")}
    assert opt["recommendation"] == min(cost, key=cost.get)


def test_combined_footing_statics_close(model, design):
    cfg, load, react, cols = model
    comb = design["property_line"][0]["combined"]
    a = [x for x in fd.ultimate_actions(load, react, "2") if x.combo == "1.5DL+1.5LL"][0]
    b = [x for x in fd.ultimate_actions(load, react, "6") if x.combo == "1.5DL+1.5LL"][0]
    L, s1, s2 = comb["L"], comb["s1"], comb["s2"]
    s = np.linspace(0, L, 20001)
    ms1, ms2 = a.mx, b.mx
    mc = a.P * s1 + b.P * s2 + ms1 + ms2 - (a.P + b.P) * L / 2
    w = fd.line_pressure(a.P + b.P, mc, L, s)
    V, M = fd.beam_diagrams(L, w, s, [(s1, a.P, ms1), (s2, b.P, ms2)])
    assert abs(V[-1]) < 1e-3 * (a.P + b.P) and abs(M[-1]) < 1e-3 * (a.P + b.P) * L


def test_no_rates_no_choice(model):
    cfg, load, react, cols = model
    res = fd.design_project(cols, load, react, fd.Materials(20, 500, cfg),
                            _site(property_line=[{"label": "2", "side": "X-", "edge_to_face_mm": 0}]), cfg)
    assert res["property_line"][0]["recommendation"] is None
    text, why = fd.foundation_type(res)
    assert text is None and "unit rates" in why


def test_unknown_property_line_joint_is_refused(model):
    cfg, load, react, cols = model
    with pytest.raises(fd.FoundationInputError, match="not a base column joint"):
        fd.design_project(cols, load, react, fd.Materials(20, 500, cfg),
                          _site(property_line=[{"label": "99", "side": "X-", "edge_to_face_mm": 0}]), cfg)


def test_overlap_flag():
    assert fd.overlaps([("A", 0, 2, 0, 2), ("B", 1.5, 3, 0, 2), ("C", 5, 6, 5, 6)]) == [
        {"a": "A", "b": "B", "overlap_x": 0.5, "overlap_y": 2}]


# ------------------------------------------------------------------------------------------- builder
def test_sample_fixtures_leave_footings_unresolved():
    from src.context_builder import ContextBuilder, UNRESOLVED_VALUE
    b = ContextBuilder()
    b._read_excel(ROOT / "inputs" / "Project_Input.xlsx")
    b._tables_dir = SAMPLE_T
    b._build_foundation()
    assert b.ctx["foundation"]["soil_bearing"] == "Soil Bearing Capacity is taken as 120 kN/m2"
    assert b.ctx["foundation"]["type"] == UNRESOLVED_VALUE
    reason = b.key_reasons["foundation.type"]
    assert "37_Joint_Reactions_Cases.csv not in tables" in reason and "owner decision T15" in reason
    assert b.ctx["table"]["foundation"]["pads"]["available"] is False


def test_builder_tables_match_engine(tmp_path, model):
    """Context tables from the builder on sample_reextract with a filled workbook equal an independent engine run."""
    import openpyxl
    from src.context_builder import ContextBuilder
    wb_path = tmp_path / "wb.xlsx"
    shutil.copy(ROOT / "projects" / "sample_reextract" / "Project_Input.xlsx", wb_path)
    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Foundation"]
    for r in range(2, ws.max_row + 1):
        if ws.cell(r, 1).value == "foundation.sbc_increase_eq_pct":
            ws.cell(r, 3).value = 50
    wb.save(wb_path)
    b = ContextBuilder()
    e2k = T / "Chatra Bahadur Ramel_ULS.e2k"
    b._read_excel(wb_path)
    b._read_e2k(e2k)
    b._tables_dir = T
    b._build_foundation()
    pads = b.ctx["table"]["foundation"]["pads"]["rows"]
    cfg, load, react, cols = model
    res = fd.design_project(cols, load, react, fd.Materials(20, 500, cfg), _site(), cfg)
    assert [p["footing"] for p in pads] == [f"F-{r['label']}" for r in res["isolated"]]
    assert [p["size"] for p in pads] == [f"{r['Lx']:.2f} x {r['Ly']:.2f}" for r in res["isolated"]]
    assert b.ctx["foundation"]["type"] == "Isolated Footing"
    # printed DL + LL pressure recomputed with pandas from the CSV
    r = _raw()
    grav = r[r["OutputCase"].isin(["Dead", "Live", "Roof Live"])].groupby("Label")[["FZ", "MX", "MY"]].sum()
    for row, bear in zip(pads, b.ctx["table"]["foundation"]["bearing"]["rows"]):
        lab = row["footing"][2:]
        lx, ly = (float(v) for v in row["size"].split(" x "))
        P, mx, my = grav.loc[lab, "FZ"], grav.loc[lab, "MX"], grav.loc[lab, "MY"]
        q = 1.1 * P / (lx * ly) * (1 + 6 * abs(my) / P / lx + 6 * abs(mx) / P / ly)
        assert f"{q:.1f}" == bear["q_gravity"]
