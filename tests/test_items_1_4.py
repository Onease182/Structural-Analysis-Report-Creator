from __future__ import annotations

import math
from argparse import Namespace
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]

from generate_sls_drift_report import (
    joint_confinement_factor,
    read_beam_shear,
    tidy_displacements,
    torsion_summary,
)
from make_sls_e2k import add_gravity_combo
from src.context_builder import ContextBuilder


def test_torsion_uses_max_min_on_center_of_mass_step():
    raw = pd.read_csv(ROOT / "tables/33_Story_Max_Avg_Displacements.csv")
    got = tidy_displacements(raw, None, {}, {"X": "EQX-ULS", "Y": "EQY-ULS"})
    summary = torsion_summary(got, {"X": "EQX-ULS", "Y": "EQY-ULS"}, 1.5, 2.5, "cm")
    story2_step1 = got[(got["Dir"] == "X") & (got["Story"] == "Story2") & (got["Step"].str.endswith("1"))].iloc[0]
    expected = 0.021437 / (2 * 0.015770 - 0.021437)
    assert math.isclose(story2_step1["Ratio"], expected, rel_tol=1e-9)
    assert summary["X"]["category"] == "irregular"
    assert summary["X"]["step"].endswith("1")


def test_beam_shear_reader_keeps_governing_combo():
    shear, message = read_beam_shear(ROOT / "tables")
    assert "analysis shear only" in message
    assert shear is not None
    assert "Combo" in shear.columns
    assert shear["Combo"].eq("1.2DL+0.3LL-EQX").any()


def test_sls_e2k_adds_gravity_combo_from_available_cases():
    source = (ROOT / "tables/Chatra Bahadur Ramel_ULS.e2k").read_text(encoding="utf-8")
    converted, added = add_gravity_combo(source)
    assert added
    assert 'COMBO "GRAV-NBC"  TYPE "Linear Add"' in converted
    assert 'COMBO "GRAV-NBC"  LOADCASE "Dead"  SF 1' in converted
    assert 'COMBO "GRAV-NBC"  LOADCASE "Live"  SF 0.5' in converted


def test_joint_shear_factor_counts_faces_across_both_directions():
    assert joint_confinement_factor(2) == 1.0
    assert joint_confinement_factor(3) == 1.2
    assert joint_confinement_factor(4) == 1.5


def test_context_uses_design_period_for_spectrum_and_falls_back_explicitly():
    builder = ContextBuilder()
    builder.spectrum = {"soil_classes": {"C": {"Tc": 1.0, "constant_shape_factor": 2.0}}}
    builder.ctx = {
        "modal": {"empirical_period_s": "0.508"},
        "seismic": {"zone_factor_z": 0.35, "importance_factor_i": 1.0,
                    "response_modification_factor_rmu": 4.0, "soil_class": "C"},
    }
    builder._compute()
    assert builder.ctx["seismic"]["design_period_used_s"] == "0.508"
    assert "Rayleigh period unavailable" in builder.conflicts[-1]
    assert "spectral_coefficient_cd" in builder.ctx["seismic"]
