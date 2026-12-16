"""TASKS T7: results images of the sample become data tables (config/figure_slots.yaml).

Checks the slot locator on the sample, the template the slots produce, and the builder's T7 tables against an
independent pandas recomputation from the CSVs, with mutation tests.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pytest
from docx import Document

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import figure_slots as fs  # noqa: E402
from src.context_builder import ContextBuilder  # noqa: E402
from tools import check_contract as cc  # noqa: E402

SAMPLE = ROOT / "Chatra Bahadur Ramtel.docx"
TEMPLATE = ROOT / "templates" / "master_template.docx"
E2K = ROOT / "tables" / "Chatra Bahadur Ramel_ULS.e2k"
WORKBOOK = ROOT / "inputs" / "Project_Input.xlsx"
REEXTRACT = ROOT / "projects" / "sample_reextract" / "tables"


def _build(tables: Path = ROOT / "tables", e2k: Path = E2K, slots_cfg: dict | None = None) -> ContextBuilder:
    b = ContextBuilder()
    if slots_cfg is not None:
        b.figure_slots = slots_cfg
    with tempfile.TemporaryDirectory() as td:
        b.build(tables, ROOT / "sls_tables", e2k, WORKBOOK, Path(td))
    return b


def _get(ctx: dict, dotted: str):
    cur = ctx
    for part in dotted.split("."):
        cur = cur[part]
    return cur


def _copy_tables(td: str, extra: Path | None = None) -> Path:
    dst = Path(td) / "tables"
    shutil.copytree(ROOT / "tables", dst)
    if extra is not None:
        for name in ("35_Area_Load_Uniform.csv", "36_Frame_Load_Distributed.csv"):
            shutil.copy(extra / name, dst / name)
    return dst


@pytest.fixture(scope="module")
def sample() -> ContextBuilder:
    return _build()


# ------------------------------------------------------------------------------------------------ slot locator
def test_every_sample_picture_belongs_to_exactly_one_slot():
    body = Document(str(SAMPLE)).element.body
    locs = fs.locate_all(body)
    held, owner = [], {}            # held keeps the lxml proxies alive, so id() stays unique while counting
    for loc in locs:
        for el in loc.elements:
            for pic in fs.pictures(el):
                held.append(pic)
                assert id(pic) not in owner, f"picture in slots {owner[id(pic)]} and {loc.id}"
                owner[id(pic)] = loc.id
    all_pics = [p for el in body for p in fs.pictures(el)]
    missing = [i for i, p in enumerate(all_pics) if id(p) not in owner]
    assert all_pics and not missing, f"{len(missing)} sample pictures are in no slot"


def test_locator_fails_loudly_when_an_anchor_text_is_gone():
    doc = Document(str(SAMPLE))
    cfg = fs.load()
    for p in doc.paragraphs:
        if p.text.startswith("Figure 15: Load Cases"):
            for t in p._p.iter(f"{fs.W}t"):
                t.text = ""
    with pytest.raises(fs.SlotError):
        fs.locate_all(doc.element.body, cfg)


def test_template_keeps_only_the_kept_and_guarded_pictures():
    cfg = fs.load()
    sample_body = Document(str(SAMPLE)).element.body
    kept = sum(len(fs.pictures(el)) for loc in fs.locate_all(sample_body, cfg)
               if loc.slot["action"] in ("keep", "guard") for el in loc.elements)
    tpl_pics = [p for el in Document(str(TEMPLATE)).element.body for p in fs.pictures(el)]
    assert len(tpl_pics) == kept


def test_template_has_one_tagged_table_per_slot_table():
    cfg = fs.load()
    want = []
    for s in cfg["slots"]:
        if s["action"] == "table":
            want.append(s["table"])
        elif s["action"] == "split_table":
            want += s["tables"]
        elif s["action"] == "group":
            want += [s["table"] + ("." + n if cfg["tables"][s["table"]].get("groups") else "")
                     for n in s.get("tables_in_group", ["rows"])]
    got = [fs.t7_tag(t._tbl).split(" ")[-1] for t in Document(str(TEMPLATE)).tables if fs.t7_tag(t._tbl)]
    assert sorted(got) == sorted(want)


# ------------------------------------------------------------------------------- builder vs pandas (sample)
def test_load_cases_recomputed(sample):
    df = pd.read_csv(ROOT / "tables" / "25_Load_Cases.csv")
    df = df[df["LoadName"].notna()]
    design = df.dropna(subset=["DesignType"]).groupby("Name")["DesignType"].first()
    rows = _get(sample.ctx, "table.t7.load_cases.rows")
    assert [(r["case"], r["design_type"], r["pattern"], r["factor"]) for r in rows] == \
        [(n, design[n], p, f"{sf:.2f}") for n, p, sf in zip(df["Name"], df["LoadName"], df["LoadSF"])]


def test_support_reactions_one_group_per_combination(sample):
    df = pd.read_csv(ROOT / "tables" / "11_Joint_Reactions.csv")
    groups = _get(sample.ctx, "table.t7.support_reactions.groups")
    assert [g["title"] for g in groups] == [f"Support reactions ({c})" for c in df["OutputCase"].unique()]
    for g, (case, sub) in zip(groups, df.groupby("OutputCase", sort=False)):
        assert [r["fz"] for r in g["rows"]] == [f"{v:.2f}" for v in sub["FZ"]]


def test_member_steel_beams_are_the_largest_area_per_location(sample):
    df = pd.read_csv(ROOT / "tables" / "08b_Beam_Flexure_Env.csv")
    groups = _get(sample.ctx, "table.t7.member_steel.groups")
    zone = {"End-I": "i", "Middle": "m", "End-J": "j"}
    by_story = {g["beams_title"]: g["beams"] for g in groups}
    for story, sub in df.groupby("Story", sort=False):
        beams = next(v for k, v in by_story.items() if k.endswith(f"at {story}"))
        got = {b["beam"]: b for b in beams}
        for (beam, loc), s in sub.groupby(["Label", "Location"]):
            for side, col in (("top", "AsTop"), ("bot", "AsBot")):
                vals = s[col].dropna()
                want = f"{vals.max() * 1e6:.0f}" if len(vals) else "—"
                assert got[beam][f"{side}_{zone[loc]}"] == want, (story, beam, loc, side)


def test_torsion_rows_follow_the_config_limits(sample):
    rows = _get(sample.ctx, "table.t7.torsion.rows")
    irregular, extreme = sample._limit("torsional_disp_ratio"), sample._limit("torsional_extreme_ratio")
    assert rows
    for r in rows:
        ratio = float(r["ratio"])
        assert float(r["dmax"]) / float(r["dmin"]) == pytest.approx(ratio, abs=6e-4)
        want = "extreme" if ratio > extreme else ("irregular" if ratio > irregular else "regular")
        assert r["category"] == want


def test_sample_load_groups_are_unresolved_with_the_reason(sample):
    for key in ("frame_loads", "area_dead_loads", "area_live_loads"):
        t = _get(sample.ctx, f"table.t7.{key}")
        assert t["available"] is False
        assert t["groups"] == "UNRESOLVED"
        assert "predates TASKS T7" in sample.key_reasons[f"table.t7.{key}.groups"]


def test_ld_guard_applies_to_the_sample_materials(sample):
    assert _get(sample.ctx, "materials.ld_table.applies") is True


# ------------------------------------------------------------------------- load groups (re-extracted CSVs)
def test_load_groups_from_the_reextracted_tables():
    with tempfile.TemporaryDirectory() as td:
        b = _build(_copy_tables(td, REEXTRACT))
    frame = pd.read_csv(REEXTRACT / "36_Frame_Load_Distributed.csv")
    groups = _get(b.ctx, "table.t7.frame_loads.groups")
    want = [(f"{p} ({s} in kN/m)", len(sub)) for (s, p), sub in frame.groupby(["Story", "LoadPattern"], sort=False)]
    assert [(g["title"], len(g["rows"])) for g in groups] == want
    area = pd.read_csv(REEXTRACT / "35_Area_Load_Uniform.csv")
    types = pd.read_csv(ROOT / "tables" / "24_Load_Patterns.csv").set_index("Name")["Type"]
    dead = area[area["LoadPattern"].map(types).isin(["Dead", "Super Dead"])]
    got = _get(b.ctx, "table.t7.area_dead_loads.groups")
    assert sum(len(g["rows"]) for g in got) == len(dead)
    assert _get(b.ctx, "table.t7.area_live_loads.available") is True


# ------------------------------------------------------------------------------------------------ mutations
def test_mutation_beam_steel_changes_the_table():
    with tempfile.TemporaryDirectory() as td:
        tables = _copy_tables(td)
        df = pd.read_csv(tables / "08b_Beam_Flexure_Env.csv")
        df.loc[0, "AsTop"] = 0.000999
        df.to_csv(tables / "08b_Beam_Flexure_Env.csv", index=False)
        b = _build(tables)
    beam, story = df.loc[0, "Label"], df.loc[0, "Story"]
    g = next(g for g in _get(b.ctx, "table.t7.member_steel.groups") if g["beams_title"].endswith(f"at {story}"))
    assert next(r for r in g["beams"] if r["beam"] == beam)["top_i"] == "999"


def test_mutation_load_case_without_design_type_stops_the_build():
    with tempfile.TemporaryDirectory() as td:
        tables = _copy_tables(td)
        df = pd.read_csv(tables / "25_Load_Cases.csv")
        df.loc[df["Name"] == "Live", "DesignType"] = None
        df.to_csv(tables / "25_Load_Cases.csv", index=False)
        with pytest.raises(ValueError, match="DesignType"):
            _build(tables)


def test_mutation_missing_reactions_table_is_unresolved():
    with tempfile.TemporaryDirectory() as td:
        tables = _copy_tables(td)
        (tables / "11_Joint_Reactions.csv").unlink()
        b = _build(tables)
    t = _get(b.ctx, "table.t7.support_reactions")
    assert t["available"] is False and t["groups"] == "UNRESOLVED"


def test_mutation_area_pattern_of_unknown_type_stops_the_build():
    with tempfile.TemporaryDirectory() as td:
        tables = _copy_tables(td, REEXTRACT)
        lp = pd.read_csv(tables / "24_Load_Patterns.csv")
        lp.loc[lp["Name"] == "Floor Finish", "Type"] = "Other"
        lp.to_csv(tables / "24_Load_Patterns.csv", index=False)
        with pytest.raises(ValueError, match="Floor Finish"):
            _build(tables)


def test_mutation_ld_guard_false_for_other_materials():
    cfg = fs.load()
    cfg["ld_table"] = {**cfg["ld_table"], "concrete_fck_mpa": 25}
    b = _build(slots_cfg=cfg)
    assert _get(b.ctx, "materials.ld_table.applies") is False
    assert "fck 25" in b.key_reasons["materials.ld_table.reason"]


# ------------------------------------------------------------------------------------- nested contract loops
def test_contract_checks_rows_of_nested_group_loops(sample):
    refs = cc.template_references(TEMPLATE)
    loop = next(lp for lp in refs.loops if lp.path == "table.t7.member_steel.groups")
    assert {c.path for c in loop.children} == {"beams", "columns"}
    groups = _get(sample.ctx, "table.t7.member_steel.groups")
    assert cc.loop_row_problems(loop, groups) == []
    broken = [dict(g) for g in groups]
    broken[0] = {**broken[0], "beams": [{k: v for k, v in broken[0]["beams"][0].items() if k != "top_m"}]}
    problems = cc.loop_row_problems(loop, broken)
    assert problems and "top_m" in problems[0]
