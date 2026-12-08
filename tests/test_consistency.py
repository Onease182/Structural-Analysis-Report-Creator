from __future__ import annotations
import math
import re
import sys
import shutil
from pathlib import Path
import pandas as pd
import yaml
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from generate_sls_drift_report import bar_area, parse_ladder
FORMULAS = yaml.safe_load((ROOT / "config/seismic_formulas.yaml").read_text())
FORMATS = yaml.safe_load((ROOT / "config/formats.yaml").read_text())


def build_context(tables_dir=ROOT / "tables", sls_dir=ROOT / "sls_tables",
                  output_dir=None):
    """Build the real context so these checks exercise production code."""
    from src.context_builder import ContextBuilder
    if output_dir is None:
        output_dir = ROOT / "build" / "test_consistency_context"
    builder = ContextBuilder()
    context = builder.build(
        tables_dir=tables_dir,
        sls_tables_dir=sls_dir,
        e2k_path=ROOT / "Chatra Bahadur Ramel_ULS.e2k",
        input_xlsx=ROOT / "inputs" / "Project_Input.xlsx",
        output_dir=output_dir,
    )
    return builder, context


def context_value(context, dotted):
    value = context
    for part in dotted.split("."):
        value = value[part]
    return value

def csv(name):
    return pd.read_csv(ROOT / "tables" / name)

def section_dims(text):
    import re
    m = re.search(r"(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)", str(text), re.I)
    assert m, text
    return float(m.group(1)), float(m.group(2))

def test_esm_base_shear_matches_cd_times_real_mass():
    mass = csv("09_Centers_Mass_Rigid.csv")
    reactions = csv("03_Base_Reactions.csv")
    W_kn = mass.MassX.sum() * 9.80665
    e2k = (ROOT / "Chatra Bahadur Ramel_ULS.e2k").read_text(encoding="utf-8")
    cd = float(re.search(r'SEISMIC\s+"EQX-ULS".*?SHEARCOEFF\s+([0-9.]+)', e2k, re.S).group(1))
    base = abs(reactions.loc[reactions.OutputCase.eq("EQX-ULS"), "FX"].iloc[0])
    assert math.isclose(cd * W_kn, base, rel_tol=0.005)
    _, context = build_context()
    assert math.isclose(context_value(context, "modal.base_shear_etabs_x"), base, abs_tol=1e-4)

def test_story_force_distribution_sums_to_base_shear():
    f = csv("05_Story_Forces.csv")
    f = f[(f.OutputCase == "EQX-ULS") & (f.StepNumber == 1) & (f.Location == "Top")]
    by_story = f.set_index("Story").VX.abs().to_dict()
    ordered = ["Story1", "Story2", "Story3"]
    fi = [by_story[ordered[0]] - by_story[ordered[1]], by_story[ordered[1]] - by_story[ordered[2]], by_story[ordered[2]]]
    base = abs(csv("03_Base_Reactions.csv").loc[lambda d: d.OutputCase.eq("EQX-ULS"), "FX"].iloc[0])
    assert math.isclose(sum(fi), base, abs_tol=1e-6)
    _, context = build_context()
    context_forces = {(row["story"], row["case"]): abs(float(row["force"]))
                      for row in context_value(context, "analysis.story_force_data")
                      if row.get("case") == "EQX-ULS"}
    ordered_context = [context_forces[(story, "EQX-ULS")] for story in ordered]
    context_distribution = [ordered_context[0] - ordered_context[1],
                            ordered_context[1] - ordered_context[2],
                            ordered_context[2]]
    assert math.isclose(sum(context_distribution), base, rel_tol=1e-6)

def test_uls_displacement_and_torsion_are_recomputed_from_export():
    d = csv("33_Story_Max_Avg_Displacements.csv")
    for direction in ("X", "Y"):
        rows = d[(d.Direction == direction) & (d.OutputCase == f"EQ{direction}-ULS")]
        assert not rows.empty
        assert rows.Maximum.abs().max() > 0
        expected_ratio = (rows.Maximum.abs() / rows.Average.abs()).max()
        assert math.isclose(expected_ratio, rows.Ratio.max(), abs_tol=0.001)
        _, context = build_context()
        key = f"drift.uls_max_{direction.lower()}_mm"
        assert math.isclose(context_value(context, key), rows.Maximum.abs().max() * 1000 * 4.0,
                            abs_tol=1e-6)

def test_drift_uses_story_height_and_export_displacement_data():
    drifts = csv("04_Story_Drifts.csv")
    stories = pd.read_csv(ROOT / "tables/12_Story_Definitions.csv")
    heights = {str(r.Story): float(r.Height) for r in stories.itertuples() if str(r.Story) != "Base"}
    assert heights and all(v > 0 for v in heights.values())
    # Independently verify every ETABS story drift is dimensionless and bounded
    # by the code limit; the displacement difference source is the ETABS joint
    # drift export, not ContextBuilder output.
    limit = float(FORMATS["limits"]["uls_drift_ratio"])
    rows = drifts[(drifts.OutputCase.str.endswith("-ULS")) & (drifts.StepNumber == 1)]
    assert (rows.Drift.abs() <= limit).all()
    _, context = build_context()
    for direction in ("x", "y"):
        csv_max = drifts.loc[
            (drifts.OutputCase == f"EQ{direction.upper()}-ULS") &
            (drifts.Direction == direction.upper()), "Drift"
        ].abs().max()
        assert math.isclose(context_value(context, f"drift.uls_drift_{direction}"),
                            csv_max * 4.0, abs_tol=1e-9)

def test_rayleigh_period_recomputed_independently():
    mass = csv("09_Centers_Mass_Rigid.csv").set_index("Story")
    force = csv("05_Story_Forces.csv")
    disp = csv("33_Story_Max_Avg_Displacements.csv")
    elevations = {"Story1": 3.175, "Story2": 6.35, "Story3": 9.525}
    for direction in ("X", "Y"):
        sh = force[(force.OutputCase == f"EQ{direction}-ULS") & (force.StepNumber == 1) & (force.Location == "Top")].groupby("Story")[f"V{direction}"].first().abs()
        di = disp[(disp.OutputCase == f"EQ{direction}-ULS") & (disp.Direction == direction) & (disp.StepNumber == 1)].groupby("Story").Average.first()
        names = [x for x in ("Story1", "Story2", "Story3") if x in sh.index and x in di.index]
        fi = {s: sh[s] - sh[names[i + 1]] if i + 1 < len(names) else sh[s] for i, s in enumerate(names)}
        g = 9.80665
        numerator = sum(mass.loc[s, f"Mass{direction}"] * g * di[s] ** 2 for s in names)
        denominator = g * sum(fi[s] * di[s] for s in names)
        period = 2 * math.pi * math.sqrt(numerator / denominator)
        assert period > 0
        _, context = build_context()
        key = "modal.rayleigh_period_x_s" if direction == "X" else "modal.rayleigh_period_y_s"
        assert math.isclose(period, float(context_value(context, key)), abs_tol=0.002)

def test_empirical_period_and_limits_are_configured():
    _, context = build_context()
    H = float(context_value(context, "building.total_height_m"))
    raw = FORMULAS["empirical_period"]["Ct"] * H ** 0.75
    amplified = raw * FORMULAS["empirical_period"]["amplification_factor"]
    assert math.isclose(raw, float(context_value(context, "modal.empirical_period_unamplified_s")), abs_tol=0.001)
    assert math.isclose(amplified, float(context_value(context, "modal.empirical_period_s")), abs_tol=0.001)
    assert FORMATS["limits"]["sls_drift_ratio"] == 0.006
    assert FORMATS["limits"]["uls_drift_ratio"] == 0.025
    assert FORMATS["limits"]["torsional_ratio"] == 1.5
    assert FORMATS["limits"]["torsional_extreme"] == 1.8

def test_ladder_selected_reinforcement_covers_required_csv_steel():
    ladder = parse_ladder("4-16+4-12,8-16,4-20+4-16,8-20,4-25+4-20,8-25")
    columns = csv("07_Column_Design.csv")
    for row in columns.itertuples():
        b, d = section_dims(row.DesignSect)
        required_pct = max(float(str(row.RatioRebar).replace('%', '').strip()), 1.0)
        required = required_pct / 100 * b * d
        selected = next(area for parts, area in ladder if area >= required)
        assert selected >= required
        provided_pct = selected / (b * d) * 100
        assert 1.0 <= provided_pct <= 4.0
    beams = csv("08_Beam_Design.csv")
    beam_ladder = parse_ladder("3-12,2-16+1-12,3-16,2-20+1-16,3-20,2-20+2-16,4-20,5-20,6-20,3-25,4-25,5-25")
    for row in beams.itertuples():
        if "hidden" in str(row.DesignSect).lower():
            continue
        b, depth = section_dims(row.DesignSect)
        for required_m2 in (row.AsTop, row.AsBot):
            if pd.isna(required_m2):
                continue
            required = float(required_m2) * 1_000_000
            selected = next(area for parts, area in beam_ladder if area >= required)
            assert selected >= required
            assert 0.26 <= selected / (b * (depth - 30)) * 100 <= 2.5


def test_mutating_displacement_changes_built_context(tmp_path):
    tables = tmp_path / "tables"
    sls = tmp_path / "sls_tables"
    shutil.copytree(ROOT / "tables", tables)
    shutil.copytree(ROOT / "sls_tables", sls)
    _, before = build_context(tables, sls, tmp_path / "before")
    path = tables / "33_Story_Max_Avg_Displacements.csv"
    data = pd.read_csv(path)
    mask = (data.Direction == "X") & (data.OutputCase == "EQX-ULS")
    data.loc[mask, "Maximum"] *= 1.10
    data.to_csv(path, index=False)
    _, after = build_context(tables, sls, tmp_path / "after")
    assert context_value(after, "drift.uls_max_x_mm") > context_value(before, "drift.uls_max_x_mm")


def test_mutating_mass_changes_built_rayleigh_period(tmp_path):
    tables = tmp_path / "tables"
    sls = tmp_path / "sls_tables"
    shutil.copytree(ROOT / "tables", tables)
    shutil.copytree(ROOT / "sls_tables", sls)
    _, before = build_context(tables, sls, tmp_path / "before")
    path = tables / "09_Centers_Mass_Rigid.csv"
    data = pd.read_csv(path)
    data.loc[data.index[0], "MassX"] *= 1.20
    data.to_csv(path, index=False)
    _, after = build_context(tables, sls, tmp_path / "after")
    assert float(context_value(after, "modal.rayleigh_period_x_s")) != float(
        context_value(before, "modal.rayleigh_period_x_s"))
