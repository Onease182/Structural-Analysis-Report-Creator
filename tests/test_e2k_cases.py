"""Two fixes found on the owner's Maina School model (2026-12-17), for any equivalent static model:
(1) the seismic load case is the Linear Static case that applies the seismic pattern (its name may differ from the
pattern's: pattern EQX-ULS, case EQX); (2) ETABS 19 omits the Order field of Floor Object Connectivity when no floor
has more than four points: accepted only when no floor has continuation rows, and written back empty.
"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import src.context_builder as cb  # noqa: E402
from src import e2k_cases  # noqa: E402
from src import etabs_common as ec  # noqa: E402

TABLES = ROOT / "tables"
E2K_NAME = "Chatra Bahadur Ramel_ULS.e2k"
WORKBOOK = ROOT / "inputs" / "Project_Input.xlsx"

E2K = '''$ LOAD CASES
  LOADCASE "Modal"  TYPE  "Modal - Eigen"  INITCOND  "PRESET"
  LOADCASE "EQX-ULS"  TYPE  "Response Spectrum"  MODALCASE  "Modal"
  LOADCASE "EQX-ULS"  ACCEL  "U1"  FUNC  "NBC105_2025_C"  SF  0.81722
  LOADCASE "Dead"  TYPE  "Linear Static"  INITCOND  "PRESET"
  LOADCASE "Dead"  LOADPAT  "Dead"  SF  1
  LOADCASE "EQX"  TYPE  "Linear Static"  INITCOND  "PRESET"
  LOADCASE "EQX"  LOADPAT  "EQX-ULS"  SF  1

$ LOAD COMBINATIONS
  COMBO "C1"  TYPE "Linear Add"
'''


def test_load_cases_by_name():
    c = e2k_cases.load_cases(E2K)
    assert c["EQX"].type == "Linear Static" and c["EQX"].loadpats == [("EQX-ULS", 1.0)]
    assert c["EQX-ULS"].type == "Response Spectrum" and c["EQX-ULS"].loadpats == []
    assert "C1" not in c                                    # combination lines are not load cases


def test_static_case_of_a_pattern():
    assert e2k_cases.static_case_for_pattern(e2k_cases.load_cases(E2K), "EQX-ULS") == "EQX"
    sample = e2k_cases.load_cases((TABLES / E2K_NAME).read_text(encoding="utf-8", errors="replace"))
    assert e2k_cases.static_case_for_pattern(sample, "EQX-ULS") == "EQX-ULS"


def test_none_or_two_static_cases_is_an_error():
    with pytest.raises(ValueError, match=r"found \[\]"):
        e2k_cases.static_case_for_pattern(e2k_cases.load_cases(E2K.replace('LOADPAT  "EQX-ULS"', 'LOADPAT  "Dead"')),
                                          "EQX-ULS")
    two = E2K.replace("\n$ LOAD COMBINATIONS", '  LOADCASE "EQX2"  TYPE  "Linear Static"\n'
                      '  LOADCASE "EQX2"  LOADPAT  "EQX-ULS"  SF  1\n\n$ LOAD COMBINATIONS')
    with pytest.raises(ValueError, match="EQX2"):
        e2k_cases.static_case_for_pattern(e2k_cases.load_cases(two), "EQX-ULS")


def _build(tables: Path) -> cb.ContextBuilder:
    b = cb.ContextBuilder()
    with tempfile.TemporaryDirectory() as td:
        b.build(tables, ROOT / "sls_tables", tables / E2K_NAME, WORKBOOK, Path(td))
    return b


def test_builder_follows_a_renamed_static_case(tmp_path):
    """Mutation: rename the sample's static case EQX-ULS to EQX (pattern unchanged) in a temp copy of the .e2k and
    the CSVs; the builder must read the same base shear and drift from the renamed case."""
    base = _build(TABLES)
    tables = tmp_path / "tables"
    shutil.copytree(TABLES, tables)
    e2k = tables / E2K_NAME
    text = e2k.read_text(encoding="utf-8", errors="replace")
    head, sep, tail = text.partition("$ LOAD CASES")
    cases, sep2, rest = tail.partition("$ LOAD COMBINATIONS")
    cases = cases.replace('LOADCASE "EQX-ULS"', 'LOADCASE "EQX"')
    rest = re.sub(r'LOADCASE "EQX-ULS"', 'LOADCASE "EQX"', rest)
    e2k.write_text(head + sep + cases + sep2 + rest, encoding="utf-8")
    for csv in tables.glob("*.csv"):
        df = pd.read_csv(csv, dtype=str, keep_default_na=False)
        if "OutputCase" in df.columns:
            df["OutputCase"] = df["OutputCase"].replace({"EQX-ULS": "EQX"})
            df.to_csv(csv, index=False)
    b = _build(tables)
    assert b._seismic_case("X") == "EQX" and base._seismic_case("X") == "EQX-ULS"
    assert b.ctx["modal"]["base_shear_etabs_x"] == base.ctx["modal"]["base_shear_etabs_x"]
    assert b.ctx["drift"]["uls_raw_x"] == base.ctx["drift"]["uls_raw_x"]


FLOOR = "16b_Floor_Connectivity"
NO_ORDER = ["UniqueName", "Story", "FloorBay", "UniquePt1", "UniquePt2", "UniquePt3", "UniquePt4", "Perimeter",
            "Area", "GUID"]


def _floors(names):
    return pd.DataFrame([[n, "S1", f"F{n}", 1, 2, 3, 4, 10.0, 6.0, f"g{n}"] for n in names], columns=NO_ORDER)


def test_order_absent_is_accepted_and_restored():
    ec.check_fields("uls", FLOOR, NO_ORDER)
    df, restored = ec.restore_fields("uls", FLOOR, _floors([1, 2]))
    assert restored == ["Order"]
    assert list(df.columns) == ec.table_spec("uls", FLOOR)["etabs_fields"] and df["Order"].isna().all()


def test_order_absent_with_continuation_rows_fails():
    with pytest.raises(ec.EtabsContractError, match="continuation rows"):
        ec.restore_fields("uls", FLOOR, _floors([1, 1]))


def test_other_missing_fields_still_fail():
    with pytest.raises(ec.EtabsContractError, match="Area"):
        ec.check_fields("uls", FLOOR, [f for f in NO_ORDER if f != "Area"])
    with pytest.raises(ec.EtabsContractError):
        ec.check_fields("uls", "17_Frame_Assignments", NO_ORDER)        # no conditional field there
