"""Beam bars: THROUGH bars sized for mid-span, EXTRA bars added at the supports only (generate_sls_drift_report.py).

ETABS 19 beam design envelopes (08b_Beam_Flexure_Env) give the required steel at End-I / Middle / End-J (a text
location, no numeric station). The mid-span demand must come from the Middle rows, so through bars are not forced
up to the support demand. Expectations are recomputed here from the CSV with pandas, independently of the script.
"""
from __future__ import annotations

import math
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import generate_sls_drift_report as g  # noqa: E402

FLEX = ROOT / "tables" / "08b_Beam_Flexure_Env.csv"
needs_tables = pytest.mark.skipif(not FLEX.exists(), reason="needs the committed ETABS tables")


def _cfg(monkeypatch, uls_dir: Path):
    monkeypatch.setattr(sys, "argv", ["x", "--project", "sample", "--tables", "sls_tables", "--uls-tables", str(uls_dir)])
    return g.parse_args()


def _run(monkeypatch, uls_dir: Path):
    cfg = _cfg(monkeypatch, uls_dir)
    stories = pd.DataFrame({"Story": ["Story3", "Story2", "Story1"]})
    content, msg = g.select_beam_details(cfg, uls_dir, stories)
    assert content is not None, msg
    return cfg, {(e["label"], e["story"]): e for e in content["entries"]}


def _demand(flex: pd.DataFrame) -> pd.DataFrame:
    d = flex.copy()
    d["Top"], d["Bot"] = d["AsTop"].abs() * 1e6, d["AsBot"].abs() * 1e6
    d["zone"] = d["Location"].str.strip().str.lower().map(lambda s: "mid" if s == "middle" else "end")
    return d.groupby(["Label", "Story", "zone"])[["Top", "Bot"]].max().unstack("zone")


def test_etabs_location_labels_split_end_and_mid():
    df = pd.DataFrame({"Label": ["B1"] * 3, "Story": ["S1"] * 3, "Station": [float("nan")] * 3,
                       "Zone": g._zone_col(pd.DataFrame({"Location": ["End-I", "Middle", "End-J"]}))})
    m = g._mark_ends(df, 0.25)
    assert m["End"].tolist() == [True, False, True]
    assert m["Mid"].tolist() == [False, True, False]


def test_without_location_or_station_every_row_is_both():
    df = pd.DataFrame({"Label": ["B1"] * 2, "Story": ["S1"] * 2, "Station": [float("nan")] * 2,
                       "Zone": g._zone_col(pd.DataFrame({"Combo": ["A", "B"]}))})
    m = g._mark_ends(df, 0.25)
    assert m["End"].all() and m["Mid"].all()


@needs_tables
def test_through_bars_follow_midspan_and_extra_covers_supports(monkeypatch):
    cfg, res = _run(monkeypatch, ROOT / "tables")
    dem = _demand(pd.read_csv(FLEX))
    checked = with_extra = 0
    for (lab, st), e in res.items():
        b, D = e["b"], e["D"]
        if min(b, D) < cfg.beam_min_size:
            continue
        d = D - cfg.beam_cover
        ast_min = 0.24 * math.sqrt(cfg.fck) / cfg.fy_long * b * d
        top_mid, top_end = dem.loc[(lab, st), ("Top", "mid")], dem.loc[(lab, st), ("Top", "end")]
        if pd.isna(top_mid):          # ETABS left Middle blank: through bars must carry the support demand
            top_mid = top_end
        sel = e["sel"]
        th = g.bar_area(sel["top_through"])
        ex = g.bar_area(sel["top_extra"]) if sel["top_extra"] else 0
        # through bars: sized for mid-span (with the minimums), not for the support
        assert e["req"]["top_through_req"] == pytest.approx(max(top_mid, ast_min))
        assert th >= max(top_mid, ast_min) - 1e-6
        # through + extra: covers the support demand
        assert th + ex >= max(top_end, ast_min) - 1e-6
        if th < top_end:
            assert sel["top_extra"], f"{lab}/{st}: support needs {top_end:.0f} > through {th} but no extra bars"
            with_extra += 1
            # extra bars: one layer together with the through bars (clear spacing rule of max_bars_per_layer)
            n = sum(k for k, _ in sel["top_through"]) + sum(k for k, _ in sel["top_extra"])
            dmax = max(dd for _, dd in sel["top_through"] + sel["top_extra"])
            assert n <= g.max_bars_per_layer(b, dmax, 8)
        checked += 1
    assert checked > 0 and with_extra > 0


@needs_tables
def test_blank_midspan_steel_is_not_read_as_zero(monkeypatch, tmp_path):
    uls = tmp_path / "tables"
    shutil.copytree(ROOT / "tables", uls)
    flex = pd.read_csv(uls / FLEX.name)
    rows = (flex["Label"] == "B1") & (flex["Story"] == "Story1")
    support = flex.loc[rows, "AsTop"].abs().max() * 1e6
    flex.loc[rows & (flex["Location"] == "Middle"), "AsTop"] = float("nan")
    flex.to_csv(uls / FLEX.name, index=False)
    _, res = _run(monkeypatch, uls)
    e = res[("B1", "Story1")]
    assert e["req"]["top_through_req"] == pytest.approx(support)
    assert g.bar_area(e["sel"]["top_through"]) >= support - 1e-6


@needs_tables
def test_mutation_midspan_demand_raised_to_support_removes_extra(monkeypatch, tmp_path):
    uls = tmp_path / "tables"
    shutil.copytree(ROOT / "tables", uls)
    _, before = _run(monkeypatch, uls)
    assert before[("B1", "Story1")]["sel"]["top_extra"], "precondition: B1/Story1 has extra top bars"
    flex = pd.read_csv(uls / FLEX.name)
    rows = (flex["Label"] == "B1") & (flex["Story"] == "Story1")
    flex.loc[rows & (flex["Location"] == "Middle"), "AsTop"] = flex.loc[rows, "AsTop"].abs().max()
    flex.to_csv(uls / FLEX.name, index=False)
    _, after = _run(monkeypatch, uls)
    e = after[("B1", "Story1")]
    assert not e["sel"]["top_extra"]
    assert g.bar_area(e["sel"]["top_through"]) >= flex.loc[rows, "AsTop"].abs().max() * 1e6 - 1e-6


def test_clear_gap_follows_is456_and_config(monkeypatch):
    import yaml
    rule = yaml.safe_load((ROOT / "config" / "is456_detailing.yaml").read_text(encoding="utf-8"))["bar_clear_spacing"]
    assert "26.3.2" in rule["clause"] and rule["needs_engineer_review"] is True
    agg = rule["nominal_max_aggregate_mm"] + rule["aggregate_margin_mm"]
    for dia in (12, 16, 20, 25, 32):
        assert g.min_clear_gap(dia) == max(dia, agg)
    # b = 250, 25 mm cover, 8 mm stirrup: n bars fit when (n-1) gaps + n bars <= width inside the stirrups
    inner = 250 - 2 * (25 + 8)
    for dia in (12, 16, 20):
        n = g.max_bars_per_layer(250, dia, 8)
        assert n * dia + (n - 1) * g.min_clear_gap(dia) <= inner
        assert (n + 1) * dia + n * g.min_clear_gap(dia) > inner


def test_mutation_larger_aggregate_fits_fewer_bars(monkeypatch):
    base = g.max_bars_per_layer(250, 12, 8)
    monkeypatch.setattr(g, "_BAR_GAP_RULE", {"nominal_max_aggregate_mm": 40, "aggregate_margin_mm": 5, "clause": "x"})
    assert g.min_clear_gap(12) == 45
    assert g.max_bars_per_layer(250, 12, 8) < base
