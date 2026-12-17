"""TASKS T10: structural round-trip and PDF format comparison.

Every check is exercised on the real sample -> template -> report chain, and each one has a mutation test: a
perturbed copy of the template or the report must produce an unexpected difference.
"""
from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

import pytest
from docx import Document
from lxml import etree

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import build_report as br  # noqa: E402
from src import format_check as fc  # noqa: E402
from tools import make_template as mt  # noqa: E402
from tools import roundtrip as rt  # noqa: E402

W = fc.W


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    out = tmp_path_factory.mktemp("t10")
    res = br.build("sample", out_root=out, use_word=False)
    return res.docx, out / "sample" / "context" / "context.json"


@pytest.fixture(scope="module")
def docs():
    return Document(str(fc.SAMPLE)), Document(str(fc.TEMPLATE))


def _unexpected(diffs):
    return [d for d in diffs if d.unexpected]


def _para(doc, startswith):
    hits = [p for p in doc.paragraphs if p.text.strip().startswith(startswith)]
    assert len(hits) == 1, (startswith, len(hits))
    return hits[0]


def _set_text(p, text):
    runs = p._p.findall(f"{W}r")
    for r in runs[1:]:
        p._p.remove(r)
    for t in runs[0].findall(f"{W}t"):
        runs[0].remove(t)
    t = etree.SubElement(runs[0], f"{W}t")
    t.text = text


# ------------------------------------------------------------------------------------------------- real chain
def test_real_chain_has_no_unexpected_difference(report):
    docx, ctx = report
    diffs = fc.compare_all(docx, ctx)
    assert _unexpected(diffs) == []
    declared = {(d.stage, d.kind) for d in diffs}
    # the declared template rules are really exercised (not an empty comparison)
    # TASKS T6: no sample table is replaced any more (the slab sheet T15 is kept and filled)
    assert mt.REPLACED_TABLES == {} and not any(d.kind == "table replaced" for d in diffs)
    assert ("sample->template", "row removed") in declared
    assert ("sample->template", "style") in declared
    added = {d.actual for d in diffs if d.kind == "paragraph added"}
    assert added == set(mt.INSERTED_PARAGRAPHS)
    rules = " ".join(d.rule or "" for d in diffs)
    assert "T4_TEXT_RULES" in rules and "LOOP_TABLE_" in rules


def test_structure_doc_is_current(report):
    """docs/roundtrip_structure.md is what the structural mode writes for the current code and data."""
    docx, ctx = report
    text = fc.render_structure_md(fc.compare_all(docx, ctx), "build/roundtrip_structure/sample/sample_Structural_Report.docx")
    assert rt.STRUCTURE_MD.read_text(encoding="utf-8") == text


def test_template_keeps_every_sample_field_and_header(docs):
    sample, tpl = docs
    # every field of the sample is kept, except the captions the declared T7 slot rules merge into group loops
    # (the expectation is the sample after the same slot code tools/make_template.py runs; owner gate d, T7)
    assert fc.field_codes(fc.slotted(sample)) == fc.field_codes(tpl)
    assert fc.field_codes(fc.slotted(sample))["SEQ"] < fc.field_codes(sample)["SEQ"]
    assert fc.sections(sample) == fc.sections(tpl)
    assert [h.split(": ")[0] + (": (linked)" if h.endswith("(linked)") else "") for h in fc.headers_footers(sample)] \
        == [h.split(": ")[0] + (": (linked)" if h.endswith("(linked)") else "") for h in fc.headers_footers(tpl)]
    # the two captions that used to lose their number field
    for caption in ("Table 9:", "Table 12:"):
        p = _para(tpl, caption)
        assert any("SEQ" in (x.text or "") for x in p._p.iter(f"{W}instrText")), caption


def _plain(doc):
    """The document's tables that come from the sample (TASKS T7 generated tables, tagged, left out)."""
    from src import figure_slots as fs
    return [t for t in doc.tables if not fs.t7_tag(t._tbl)]


# ------------------------------------------------------------------------------------- mutations: template
def test_mutation_fixed_text_word_changed(docs):
    sample, tpl = docs
    tpl = Document(str(fc.TEMPLATE))
    p = _para(tpl, "One of the basic virtues of earthquake resistant design")
    _set_text(p, p.text.replace("has given provisions", "has given rules"))
    bad = _unexpected(fc.compare_paragraphs(sample, tpl))
    assert len(bad) == 1 and bad[0].kind == "fixed text" and "has given rules" in bad[0].actual


def test_mutation_undeclared_spelling_change_is_caught(docs):
    """The 'storey'/'story' change the owner rejected (T10) would be reported."""
    sample, tpl = docs
    tpl = Document(str(fc.TEMPLATE))
    p = _para(tpl, "If there is a difference of more than")
    _set_text(p, p.text.replace("consecutive storys", "consecutive storeys"))
    assert [d.kind for d in _unexpected(fc.compare_paragraphs(sample, tpl))] == ["fixed text"]


def test_mutation_style_changed(docs):
    sample, tpl = docs
    tpl = Document(str(fc.TEMPLATE))
    _para(tpl, "Soft Story").style = tpl.styles["Body Text"]
    bad = _unexpected(fc.compare_paragraphs(sample, tpl))
    assert [(d.kind, d.expected, d.actual) for d in bad] == [("style", "Heading 4", "Body Text")]


def test_mutation_paragraph_inserted(docs):
    sample, tpl = docs
    tpl = Document(str(fc.TEMPLATE))
    p = _para(tpl, "One of the basic virtues of earthquake resistant design")
    new = copy.deepcopy(p._p)
    p._p.addnext(new)
    for t in new.findall(f".//{W}t")[1:]:
        t.text = ""
    new.findall(f".//{W}t")[0].text = "{{ analysis.something_new }}"
    bad = _unexpected(fc.compare_paragraphs(sample, tpl))
    assert [d.kind for d in bad] == ["paragraph added"]


def test_mutation_table_row_removed(docs):
    sample, tpl = docs
    tpl = Document(str(fc.TEMPLATE))
    tr = _plain(tpl)[7].rows[3]._tr
    tr.getparent().remove(tr)
    bad = _unexpected(fc.compare_tables(sample, tpl))
    assert [d.kind for d in bad] == ["row count"]


def test_mutation_table_cell_fixed_text(docs):
    sample, tpl = docs
    tpl = Document(str(fc.TEMPLATE))
    cell = _plain(tpl)[3].rows[0].cells[0]
    _set_text(cell.paragraphs[0], "Member")
    bad = _unexpected(fc.compare_tables(sample, tpl))
    assert bad and bad[0].kind == "cell text" and bad[0].actual == "Member"


def test_mutation_loop_table_header(docs):
    sample, tpl = docs
    tpl = Document(str(fc.TEMPLATE))
    _set_text(_plain(tpl)[9].rows[0].cells[0].paragraphs[0], "Storey")
    assert any(d.kind == "cell text" and "row 0" in d.location for d in _unexpected(fc.compare_tables(sample, tpl)))


def test_mutation_caption_field_lost(docs):
    sample, tpl = docs
    tpl = Document(str(fc.TEMPLATE))
    p = _para(tpl, "Table 9:")
    for x in list(p._p.iter(f"{W}instrText")):
        x.getparent().remove(x)
    bad = _unexpected(fc.compare_document_parts("sample->template", sample, tpl))
    # the caption's field is now an empty field and one SEQ number is missing (count after the T7 slot rules)
    n = fc.field_codes(fc.slotted(sample))["SEQ"]
    assert sorted((d.kind, d.location, d.expected, d.actual) for d in bad) == [
        ("field count", "(empty) fields", "0", "1"), ("field count", "SEQ fields", str(n), str(n - 1))]


# --------------------------------------------------------------------------------------- mutations: report
def test_mutation_report_paragraph_dropped(report, docs):
    docx, ctx = report
    rep = Document(str(docx))
    p = _para(rep, "One of the basic virtues of earthquake resistant design")
    p._p.getparent().remove(p._p)
    bad = _unexpected(fc.compare_rendered_paragraphs(docs[1], rep))
    assert bad and bad[0].stage == "template->report"


def test_mutation_report_loop_row_dropped(report, docs):
    docx, ctx = report
    rep = Document(str(docx))
    tr = _plain(rep)[9].rows[2]._tr
    tr.getparent().remove(tr)
    bad = _unexpected(fc.compare_rendered_tables(docs[1], rep, json.loads(ctx.read_text(encoding="utf-8"))))
    assert [(d.kind, d.location) for d in bad] == [("row count", "sample table 9")]


def test_mutation_report_fixed_cell_text(report, docs):
    docx, ctx = report
    rep = Document(str(docx))
    _set_text(_plain(rep)[12].rows[0].cells[0].paragraphs[0], "Period")
    bad = _unexpected(fc.compare_rendered_tables(docs[1], rep, json.loads(ctx.read_text(encoding="utf-8"))))
    assert bad and bad[0].kind == "cell text"


def test_mutation_report_section_layout(report, docs):
    docx, _ = report
    rep = Document(str(docx))
    rep.sections[0].left_margin = rep.sections[0].left_margin + 100000
    ctx = json.loads(report[1].read_text(encoding="utf-8"))
    assert [d.kind for d in _unexpected(fc.compare_document_parts("template->report", docs[1], rep, ctx=ctx))] \
        == ["sections"]


# --------------------------------------------------------------------------------------------- rule matching
def test_t4_rule_with_placeholder_matches_only_the_clause_word():
    sample = ("As per the clause 5.5.1.2, a soft story is the one whose stiffness of the lateral force resisting "
              "system is less than 70% of the lateral force resisting system stiffness in an adjacent story above or "
              "below, or less than 80% of the average lateral force resisting system stiffness of the three storys "
              "above or below.")
    new, applied = fc.apply_t4_rules(sample, mt.T4_TEXT_RULES)
    assert new.startswith("As per the clause {{ codes.clauses.soft_storey }} of {{ codes.edition }}, a soft story")
    assert "in the story above," in new and "three storeys above." in new and len(applied) == 3
    # a sentence without the clause word is not rewritten by the placeholder rule
    assert fc.apply_t4_rules("As per the clause , a soft story", mt.T4_TEXT_RULES)[1] == []


def test_placeholder_matches_values_not_fixed_text():
    assert fc.matches("Clause {{ a }} of {{ b }} has given", "Clause 5.4 of NBC 105:2025 has given")
    assert not fc.matches("Clause {{ a }} of {{ b }} has given", "Clause 5.4 of NBC 105:2025 has stated")


# ----------------------------------------------------------------------------------------- make_template fixes
def _caption():
    doc = Document(str(fc.SAMPLE))
    return copy.deepcopy(_para(doc, "Table 9:")._p)


def test_rewrite_keeps_caption_field():
    p = _caption()
    head = mt._field_head(p)[1]
    mt.replace_paragraph_text_with_placeholder(p, head + " Vertical distribution ({{ codes.edition }})")
    assert any("SEQ" in (x.text or "") for x in p.iter(f"{W}instrText"))
    assert mt.get_paragraph_text(p) == head + " Vertical distribution ({{ codes.edition }})"


def test_rewrite_refuses_to_destroy_a_field():
    with pytest.raises(RuntimeError, match="destroy a field"):
        mt.replace_paragraph_text_with_placeholder(_caption(), "{{ table.caption }}")


# ------------------------------------------------------------------------------------------ legacy round-trip
def test_legacy_clause_rule_needs_the_exact_rewrite():
    """The clause_change_exact loophole (approve when the new fragment occurs anywhere) is closed."""
    allowed = rt.load_allowed()
    exp = "As per the clause 5.5.1.4 of NBC 105:2020, something else entirely."
    act = "Totally different text with clause 5.4.1.4 of NBC 105:2025 in it."
    assert rt.classify_diff("para 9999", exp, act, allowed) == "unexpected"


def test_legacy_placeholder_class_uses_the_aligned_counterpart():
    # a whole-placeholder template cell must not explain a row-count difference
    assert rt.counterpart_class("T6", "39 rows", "38 rows") is None
    sample_text = next(t for t in rt.counterparts()["paragraphs"] if t.startswith("One of the basic virtues"))
    rendered = sample_text.replace("Clause 5.5 of NBC 105:2020", "Clause 5.4 of NBC 105:2025")
    assert rt.counterpart_class("para 1", sample_text, rendered) == "placeholder_value"
    assert rt.counterpart_class("para 1", sample_text, rendered.replace("provisions", "rules")) is None


# ------------------------------------------------------------------------------------------------ PDF / TOC
def test_toc_shift_without_content_difference_is_unexplained():
    heads = br.headings(fc.SAMPLE)
    entries = [(t, 1 + k // 5) for k, (_, t) in enumerate(heads)]
    rows = fc.compare_toc(entries, entries, fc.SAMPLE, fc.SAMPLE, [])
    assert all(r.reason == "" for r in rows)
    moved = list(entries)
    moved[20] = (moved[20][0], moved[20][1] + 3)
    rows = fc.compare_toc(entries, moved, fc.SAMPLE, fc.SAMPLE, [])
    # the jump and the return to the old page are both without a content cause
    assert [(r.kind, r.shift) for r in rows if r.reason is None] == [("page shift", 3), ("page shift", 0)]


def test_toc_entries_parse_and_reject_lines_without_page():
    assert fc.toc_entries("A.\tGeneral Information\t1\rB.\tFeatures\t2\r") == [
        ("A. General Information", 1), ("B. Features", 2)]
    with pytest.raises(ValueError):
        fc.toc_entries("A heading without page\r")


def test_pdf_format_comparison_with_word(tmp_path):
    """The Word export of the sample and of the generated report: every difference has a reason."""
    md, bad, data = rt.format_comparison(tmp_path)
    assert bad == []
    m = data["meta"]
    assert m["sample_pages"] > 0 and m["report_pages"] > 0
    # TASKS T6: the slab sheet (88 rows) is kept, so no page shift is explained by a removed table
    assert not any("table rows 88 -> 0" in (r.reason or "") for r in data["toc"])
    assert "Unexplained differences: 0." in md
