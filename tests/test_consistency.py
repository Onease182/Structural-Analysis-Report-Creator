"""Consistency of the builder's context with independent pandas recomputations from the ETABS CSVs (TASKS T3).

Every check takes a context and a tables folder and raises AssertionError on a mismatch. The plain tests run
the checks on the real build; the mutation tests perturb one CSV value in a temp copy and show that (1) the
rebuilt context changes and (2) the check, run with the unchanged context against the perturbed tables, fails.
No expected value is taken from the sample report.
"""
from __future__ import annotations

import math
import re
import shutil
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from generate_sls_drift_report import DEFAULT_COLUMN_LADDER, select_ladder_area  # noqa: E402
from src.context_builder import ContextBuilder  # noqa: E402

TABLES = ROOT / "tables"
E2K_NAME = "Chatra Bahadur Ramel_ULS.e2k"
FORMULAS = yaml.safe_load((ROOT / "config/seismic_formulas.yaml").read_text(encoding="utf-8"))
G = float(FORMULAS["rayleigh_period"]["gravity_m_s2"])
CASES = {"X": "EQX-ULS", "Y": "EQY-ULS"}


# ---------------------------------------------------------------------------------------------- helpers
def build(tables: Path) -> dict:
    b = ContextBuilder()
    with tempfile.TemporaryDirectory() as td:
        b.build(tables, ROOT / "sls_tables", tables / E2K_NAME, ROOT / "inputs" / "Project_Input.xlsx", Path(td))
    return b.ctx


def get(ctx: dict, key: str):
    value = ctx
    for part in key.split("."):
        value = value[part]
    return value


def num(text) -> float:
    return float(str(text).replace(",", ""))


def read(tables: Path, name: str) -> pd.DataFrame:
    return pd.read_csv(tables / name)


def stories_bottom_up(tables: Path) -> list[tuple[str, float]]:
    """(story, height) from the base up; 12_Story_Definitions lists the top story first."""
    s = read(tables, "12_Story_Definitions.csv")
    return [(str(r.Story), float(r.Height)) for r in s.iloc[::-1].itertuples()]


def story_shears(tables: Path, direction: str) -> dict[str, float]:
    f = read(tables, "05_Story_Forces.csv")
    f = f[(f.OutputCase == CASES[direction]) & (f.StepNumber == 1) & (f.Location == "Top")]
    return f.groupby("Story")[f"V{direction}"].first().abs().to_dict()


def story_forces(tables: Path, direction: str) -> dict[str, float]:
    shear = story_shears(tables, direction)
    names = [s for s, _ in stories_bottom_up(tables)]
    return {s: shear[s] - (shear[names[i + 1]] if i + 1 < len(names) else 0.0) for i, s in enumerate(names)}


def joint_story_drifts(tables: Path, case: str, component: str) -> list[float]:
    """Story drift per (step, story) from joint displacements: max |u_top - u_below| / h over joints that have a
    joint at the same label on the level below (base joints = restrained joints, displacement 0)."""
    j = read(tables, "32_Joint_Displacements.csv")
    base_labels = set(read(tables, "20_Joint_Restraints.csv").Label.astype(str))
    order = stories_bottom_up(tables)
    out = []
    for step in sorted(j[j.OutputCase == case].StepNumber.unique()):
        p = j[(j.OutputCase == case) & (j.StepNumber == step)].pivot_table(index="Label", columns="Story", values=component)
        p.index = p.index.astype(str)
        for i, (story, h) in enumerate(order):
            top = p[story].dropna()
            if i == 0:
                below = pd.Series(0.0, index=[l for l in top.index if l in base_labels])
            else:
                below = p[order[i - 1][0]].dropna()
            common = top.index.intersection(below.index)
            out.append(float(((top[common] - below[common]).abs() / h).max()))
    return out


# ---------------------------------------------------------------------------------------------- checks
def check_base_shear(ctx: dict, tables: Path) -> None:
    reactions = read(tables, "03_Base_Reactions.csv")
    mass = read(tables, "09_Centers_Mass_Rigid.csv")
    for direction, force in (("X", "FX"), ("Y", "FY")):
        etabs = abs(float(reactions.loc[reactions.OutputCase.eq(CASES[direction]), force].iloc[0]))
        assert math.isclose(float(get(ctx, f"modal.base_shear_etabs_{direction.lower()}")), etabs, rel_tol=1e-9)
        # ESM base shear = Cd x W, Cd = Ch x Z x I / (Rmu x Omega_u) from the context's inputs
        cd = (float(get(ctx, "seismic.spectral_shape_factor_cht")) * float(get(ctx, "seismic.zone_factor_z"))
              * float(get(ctx, "seismic.importance_factor_i"))
              / (float(get(ctx, "seismic.response_modification_factor_rmu")) * float(get(ctx, "design.overstrength_ultimate"))))
        assert math.isclose(float(get(ctx, "seismic.spectral_coefficient_cd")), round(cd, 4), abs_tol=5e-5)
        weight = mass[f"Mass{direction}"].sum() * G
        assert math.isclose(cd * weight, etabs, rel_tol=0.005), (cd * weight, etabs)


def check_story_forces(ctx: dict, tables: Path) -> None:
    rows = {r["level"]: r for r in get(ctx, "table.seismic.vertical_force_dist.rows")}
    fi = story_forces(tables, "X")
    shear = story_shears(tables, "X")
    mass = read(tables, "09_Centers_Mass_Rigid.csv").set_index("Story")
    assert set(rows) == set(fi)
    for story, force in fi.items():
        assert math.isclose(num(rows[story]["fi"]), force, abs_tol=0.005), story
        assert math.isclose(num(rows[story]["shear"]), shear[story], abs_tol=0.005), story
        assert math.isclose(num(rows[story]["wi"]), mass.loc[story, "MassX"] * G * 1000 / G, abs_tol=0.005), story
    base = abs(float(read(tables, "03_Base_Reactions.csv").loc[lambda d: d.OutputCase.eq("EQX-ULS"), "FX"].iloc[0]))
    assert math.isclose(sum(num(r["fi"]) for r in rows.values()), base, abs_tol=0.02)


def check_uls_displacements(ctx: dict, tables: Path) -> None:
    rmu = float(get(ctx, "seismic.response_modification_factor_rmu"))
    d = read(tables, "33_Story_Max_Avg_Displacements.csv")
    d = d[d.OutputCase.isin(CASES.values())]
    expected = sorted(round(v * 1000 * rmu, 6) for v in d.Maximum.abs())
    actual = sorted(round(float(r["maximum_mm"]), 6) for r in get(ctx, "table.drift.uls_displacement_figures_x_y"))
    assert actual == expected


def check_uls_drifts(ctx: dict, tables: Path) -> None:
    """Context drift = Rmu x story drift; story drift recomputed from joint displacements / story height."""
    rmu = float(get(ctx, "seismic.response_modification_factor_rmu"))
    expected = sorted(joint_story_drifts(tables, "EQX-ULS", "Ux") + joint_story_drifts(tables, "EQY-ULS", "Uy"))
    actual = sorted(float(r["drift_ratio"]) / rmu for r in get(ctx, "table.drift.uls_story_drift_figures_x_y"))
    assert len(actual) == len(expected)
    for a, e in zip(actual, expected):
        assert math.isclose(a, e, abs_tol=2e-6), (a, e)  # CSVs carry 6 decimals
    assert math.isclose(float(get(ctx, "drift.uls_raw_x")), max(joint_story_drifts(tables, "EQX-ULS", "Ux")), abs_tol=2e-6)
    assert math.isclose(float(get(ctx, "drift.uls_raw_y")), max(joint_story_drifts(tables, "EQY-ULS", "Uy")), abs_tol=2e-6)


def zero_ecc_step(tables: Path, direction: str) -> int:
    """Step of the load at the centre of mass: position of the plain token in the .e2k DIR "X X+ECC X-ECC"."""
    text = (tables / E2K_NAME).read_text(encoding="utf-8", errors="replace")
    m = re.search(rf'^\s*SEISMIC\s+"{re.escape(CASES[direction])}".*?DIR\s+"([^"]+)"', text, re.M)
    tokens = m.group(1).split()
    return tokens.index(direction) + 1


def check_torsion(ctx: dict, tables: Path) -> None:
    """NBC 105:2025 cl. 5.4.2.1: delta_max / delta_min of the joint displacements of each storey, load at the centre
    of mass (zero-eccentricity step), recomputed from 32_Joint_Displacements.csv; category from config/nbc105_drift.yaml."""
    j = read(tables, "32_Joint_Displacements.csv")
    lim = yaml.safe_load((ROOT / "config/nbc105_drift.yaml").read_text(encoding="utf-8"))["torsion"]
    ratios = {}
    for direction, case in CASES.items():
        comp = "Ux" if direction == "X" else "Uy"
        sub = j[(j.OutputCase == case) & (j.StepNumber == zero_ecc_step(tables, direction)) & (j.Story != "Base")]
        per_story = {}
        for story, g in sub.groupby("Story"):
            u = g[comp].abs()
            per_story[story] = u.max() / u.min()
        ratios[direction] = max(per_story.values())
        details = get(ctx, "irregularity.torsion_details")[direction]
        assert math.isclose(float(details["ratio"]), ratios[direction], rel_tol=1e-9)
    worst = max(ratios.values())
    assert math.isclose(float(get(ctx, "irregularity.torsion_ratio")), worst, rel_tol=1e-9)
    expected = "none" if worst <= lim["irregular_ratio"] else ("irregular" if worst <= lim["extreme_ratio"] else "extreme")
    assert get(ctx, "irregularity.torsion_category") == expected
    blocking = " ".join(get(ctx, "qa.blocking_issues"))
    assert ("Extreme torsional irregularity" in blocking) == (expected == "extreme")


def check_soft_storey(ctx: dict, tables: Path) -> None:
    """Cl. 5.4.1.2: storey stiffness vs the storey above (and the average of three above), zero-eccentricity step."""
    s = read(tables, "10_Story_Stiffness.csv")
    limits = yaml.safe_load((ROOT / "config/code_limits.yaml").read_text(encoding="utf-8"))["limits"]
    adj, avg = limits["codes.limits.soft_storey_adj_pct"]["value"], limits["codes.limits.soft_storey_avg_pct"]["value"]
    top_down = [st for st, _ in reversed(stories_bottom_up(tables))]
    soft = False
    expected_rows = []
    for direction, case in CASES.items():
        k = s[(s.OutputCase == case) & (s.StepNumber == zero_ecc_step(tables, direction))].set_index("Story")[f"Stiff{direction}"]
        for i, story in enumerate(top_down[1:], start=1):
            pct = 100 * k[story] / k[top_down[i - 1]]
            pct3 = 100 * k[story] / k[top_down[i - 3:i]].mean() if i >= 3 else None
            expected_rows.append((direction, story, round(pct, 9)))
            soft |= pct < adj or (pct3 is not None and pct3 < avg)
    actual = sorted((r["direction"], r["story"], round(r["pct_of_above"], 9)) for r in get(ctx, "analysis.soft_storey_rows"))
    assert actual == sorted(expected_rows)
    assert get(ctx, "analysis.soft_storey_result").startswith("No soft storey") == (not soft)


def check_mass_irregularity(ctx: dict, tables: Path) -> None:
    """Cl. 5.4.1.5: consecutive-storey mass difference against the smaller mass (config basis), excluding the storeys
    declared in the workbook (irregularity.mass_excluded_storeys)."""
    m = read(tables, "09_Centers_Mass_Rigid.csv").groupby("Story")[["MassX", "MassY"]].sum()
    cfg = yaml.safe_load((ROOT / "config/code_limits.yaml").read_text(encoding="utf-8"))
    assert cfg["mass_irregularity"]["basis"] == "smaller_mass"
    limit = cfg["limits"]["codes.limits.mass_irregularity_diff_pct"]["value"]
    excluded = [x.strip() for x in str(get(ctx, "irregularity.mass_excluded_storeys")).split(",")]
    seq = [st for st, _ in reversed(stories_bottom_up(tables)) if st not in excluded]
    worst = max(100 * (max(m.loc[a, c], m.loc[b, c]) - min(m.loc[a, c], m.loc[b, c])) / min(m.loc[a, c], m.loc[b, c])
                for c in ("MassX", "MassY") for a, b in zip(seq, seq[1:]))
    text = get(ctx, "analysis.mass_irregularity_result")
    assert f"{worst:.1f}%" in text, (worst, text)
    assert text.startswith("No mass irregularity") == (worst <= limit)


def check_rayleigh(ctx: dict, tables: Path) -> None:
    mass = read(tables, "09_Centers_Mass_Rigid.csv").set_index("Story")
    disp = read(tables, "33_Story_Max_Avg_Displacements.csv")
    for direction, case in CASES.items():
        fi = story_forces(tables, direction)
        di = disp[(disp.OutputCase == case) & (disp.Direction == direction) & (disp.StepNumber == 1)].groupby("Story").Average.first()
        numerator = sum(mass.loc[s, f"Mass{direction}"] * G * di[s] ** 2 for s in fi)
        denominator = G * sum(fi[s] * di[s] for s in fi)
        period = 2 * math.pi * math.sqrt(numerator / denominator)
        assert math.isclose(float(get(ctx, f"modal.rayleigh_period_{direction.lower()}_s")), round(period, 3), abs_tol=1e-9)


def check_empirical_period(ctx: dict, tables: Path) -> None:
    height = sum(h for _, h in stories_bottom_up(tables))
    cfg = FORMULAS["empirical_period"]
    raw = cfg["Ct"] * height ** 0.75
    assert math.isclose(float(get(ctx, "building.height_period_m")), height, abs_tol=1e-9)
    assert math.isclose(float(get(ctx, "modal.empirical_period_unamplified_s")), round(raw, 3), abs_tol=1e-9)
    assert math.isclose(float(get(ctx, "modal.empirical_period_s")), round(raw * cfg["amplification_factor"], 3), abs_tol=1e-9)


def check_column_steel(ctx: dict, tables: Path) -> None:
    columns = read(tables, "07_Column_Design.csv")
    lo, hi = float(get(ctx, "design.column.min_limit_pct")), float(get(ctx, "design.column.max_limit_pct"))
    provided = []
    for row in columns.itertuples():
        b, d = (float(x) for x in str(row.DesignSect).lower().replace("column", "").split("x"))
        assert str(row.RatioRebar).strip().endswith("%")
        required = max(float(str(row.RatioRebar).strip()[:-1]), lo)
        pick = select_ladder_area(required / 100 * b * d, DEFAULT_COLUMN_LADDER)
        assert pick is not None and pick[1] >= required / 100 * b * d
        provided.append(pick[1] / (b * d) * 100)
    assert math.isclose(float(get(ctx, "design.column.max_provided_pct")), max(provided), rel_tol=1e-9)
    assert math.isclose(float(get(ctx, "design.column.min_provided_pct")), min(provided), rel_tol=1e-9)
    assert get(ctx, "design.column.max_status") == ("Ok" if max(provided) <= hi else "Not Ok")
    assert get(ctx, "design.column.min_status") == ("Ok" if min(provided) >= lo else "Not Ok")


CHECKS = [check_base_shear, check_story_forces, check_uls_displacements, check_uls_drifts, check_torsion,
          check_soft_storey, check_mass_irregularity, check_rayleigh, check_empirical_period, check_column_steel]


def _min_joint(story: str, case: str, comp: str) -> int:
    """Joint with the smallest displacement of a storey (data lookup, used only to aim a mutation)."""
    j = read(TABLES, "32_Joint_Displacements.csv")
    sub = j[(j.Story == story) & (j.OutputCase == case) & (j.StepNumber == 1)]
    return int(sub.loc[sub[comp].abs().idxmin(), "UniqueName"])


# ---------------------------------------------------------------------------------------------- tests
@pytest.fixture(scope="module")
def ctx() -> dict:
    return build(TABLES)


@pytest.mark.parametrize("check", CHECKS, ids=lambda c: c.__name__)
def test_context_matches_independent_recomputation(ctx, check):
    check(ctx, TABLES)


def perturbed(tmp: Path, name: str, mutate) -> Path:
    """Copy of tables/ with one CSV changed by mutate(DataFrame) -> DataFrame."""
    dst = tmp / "tables"
    shutil.copytree(TABLES, dst)
    df = pd.read_csv(dst / name)
    mutate(df).to_csv(dst / name, index=False)
    return dst


def scale(column: str, factor: float, **where):
    def mutate(df: pd.DataFrame) -> pd.DataFrame:
        mask = pd.Series(True, index=df.index)
        for col, value in where.items():
            mask &= df[col] == value
        assert mask.sum() >= 1, where
        df.loc[mask, column] = df.loc[mask, column] * factor
        return df
    return mutate


MUTATIONS = [
    # (file, mutation, context key that must change or None, checks that must fail with the unchanged context,
    #  checks that must fail with the rebuilt context because the builder copies a value the other data contradict)
    ("33_Story_Max_Avg_Displacements.csv", scale("Maximum", 1.2, Story="Story2", OutputCase="EQX-ULS"),
     "table.drift.uls_displacement_figures_x_y", [check_uls_displacements], []),
    # every step of one joint scaled: the linear relation u1 = (u2+u3)/2 that identifies the centre-of-mass step holds
    ("32_Joint_Displacements.csv", scale("Ux", 0.8, Story="Story2", OutputCase="EQX-ULS",
                                         UniqueName=_min_joint("Story2", "EQX-ULS", "Ux")),
     "irregularity.torsion_ratio", [check_torsion], []),
    ("10_Story_Stiffness.csv", scale("StiffX", 0.3, Story="Story1", OutputCase="EQX-ULS", StepNumber=1),
     "analysis.soft_storey_result", [check_soft_storey], []),
    ("09_Centers_Mass_Rigid.csv", scale("MassY", 2.0, Story="Story1"), "analysis.mass_irregularity_result",
     [check_mass_irregularity], []),
    ("33_Story_Max_Avg_Displacements.csv", scale("Average", 1.1, Story="Story3", OutputCase="EQX-ULS", StepNumber=1),
     "modal.rayleigh_period_x_s", [check_rayleigh], []),
    ("09_Centers_Mass_Rigid.csv", scale("MassX", 1.1, Story="Story2"), "modal.rayleigh_period_x_s",
     [check_rayleigh, check_story_forces], []),
    ("05_Story_Forces.csv", scale("VX", 1.1, Story="Story3", OutputCase="EQX-ULS"), "table.seismic.vertical_force_dist.rows",
     [check_story_forces, check_rayleigh], []),
    ("04_Story_Drifts.csv", scale("Drift", 1.5, Story="Story2", OutputCase="EQX-ULS"), "table.drift.uls_story_drift_figures_x_y",
     [], [check_uls_drifts]),  # the check reads joint displacements, not 04: only the rebuilt context disagrees
    ("32_Joint_Displacements.csv", scale("Ux", 1.5, Story="Story2", OutputCase="EQX-ULS"), None, [check_uls_drifts], []),
    ("03_Base_Reactions.csv", scale("FX", 1.1, OutputCase="EQX-ULS"), "modal.base_shear_etabs_x", [check_base_shear],
     [check_base_shear]),
    ("07_Column_Design.csv", lambda df: df.assign(RatioRebar=df.RatioRebar.where(df.index != 0, "2.1 %")),
     "design.column.max_provided_pct", [check_column_steel], []),
]


@pytest.mark.parametrize("name,mutate,key,stale_checks,fresh_checks", MUTATIONS,
                         ids=[f"{m[0]}:{m[2]}" for m in MUTATIONS])
def test_mutation_changes_context_and_fails_checks(ctx, name, mutate, key, stale_checks, fresh_checks):
    assert stale_checks or fresh_checks
    with tempfile.TemporaryDirectory() as td:
        tables = perturbed(Path(td), name, mutate)
        mutated = build(tables)
        if key is not None:
            assert get(mutated, key) != get(ctx, key), f"{key} did not react to the change in {name}"
        for check in stale_checks:
            with pytest.raises(AssertionError):
                check(ctx, tables)
        for check in fresh_checks:
            with pytest.raises(AssertionError):
                check(mutated, tables)


def test_column_ratio_without_percent_sign_stops_the_build():
    with tempfile.TemporaryDirectory() as td:
        tables = perturbed(Path(td), "07_Column_Design.csv", lambda df: df.assign(RatioRebar="0.8"))
        with pytest.raises(RuntimeError, match="refusing to guess"):
            build(tables)


def test_column_beyond_the_ladder_is_unresolved_not_dropped():
    with tempfile.TemporaryDirectory() as td:
        tables = perturbed(Path(td), "07_Column_Design.csv",
                           lambda df: df.assign(RatioRebar=df.RatioRebar.where(df.index != 0, "6 %")))
        mutated = build(tables)
    assert get(mutated, "design.column.max_provided_pct") == "UNRESOLVED"
    assert get(mutated, "design.column.max_status") == "UNRESOLVED"
