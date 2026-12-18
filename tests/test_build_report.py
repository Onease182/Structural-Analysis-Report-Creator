"""TASKS T8: report builder (docxtpl render -> Word fields -> PDF) and its PDF checks.

The integration fixture builds the sample project once with Word (D3: Word is installed on this machine).
Every check is also fed a deliberately broken input to show it can fail.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest
from docx import Document
from docx.shared import Inches

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import build_report as br  # noqa: E402
from src.context_builder import UNRESOLVED_VALUE  # noqa: E402


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("build")
    return br.build("sample", strict=False, out_root=out)


@pytest.fixture(scope="module")
def pdf_text(built):
    return br.pdf_text(built.pdf)


# ------------------------------------------------------------------------------------- the sample builds a PDF
def test_sample_builds_pdf_and_log(built, pdf_text):
    text, pages = pdf_text
    assert built.pdf.exists() and built.pdf.suffix == ".pdf"
    assert built.pdf.read_bytes()[:5] == b"%PDF-"
    assert pages == built.info["pages_pdf"] and pages > 0
    assert built.info["pages_word"] == pages
    assert built.problems == [], built.problems
    log = built.log.read_text(encoding="utf-8")
    for needle in ("PDF (deliverable)", "Word version", "ETABS 19", "## Template references",
                   "## Markers left in the report", "## Sources of the values used by the template"):
        assert needle in log, needle


def test_pdf_carries_computed_values(built, pdf_text):
    """Values in the PDF come from this build's context, not from the sample docx."""
    text, _ = pdf_text
    ctx = json.loads((built.docx.parent / "context" / "context.json").read_text(encoding="utf-8"))
    ratio = ctx["irregularity"]["torsion_ratio"]
    assert f"{float(ratio):.2f}" in text
    assert "extreme torsional irregularity shall not be permitted" in " ".join(text.split())
    assert ctx["codes"]["edition"] in text


def test_lenient_markers_are_visible_and_highlighted(built, pdf_text):
    text, _ = pdf_text
    assert "[[MISSING:" in text
    assert UNRESOLVED_VALUE not in text  # every UNRESOLVED became a named marker
    doc = Document(str(built.docx))
    marked = [r for p in doc.paragraphs for r in p.runs if "[[" in r.text]
    assert marked and all(r.font.highlight_color is not None for r in marked)


def test_every_template_heading_in_pdf_in_order(built, pdf_text):
    template_heads = br.headings(br.TEMPLATE)
    heads = br.headings(built.docx)
    assert len(heads) == len(template_heads) == built.info["headings"] > 10
    assert br.template_headings_kept(template_heads, heads) == []
    assert br.headings_in_order(heads, pdf_text[0]) == []


def test_template_heading_check_catches_changes(built):
    template_heads = br.headings(br.TEMPLATE)
    heads = br.headings(built.docx)
    assert br.template_headings_kept(template_heads, heads[:-1])          # one lost
    assert br.template_headings_kept(template_heads, heads[1:] + heads[:1])  # order changed
    changed = list(heads)
    changed[5] = (changed[5][0], changed[5][1] + " (edited)")
    assert br.template_headings_kept(template_heads, changed)


def test_word_instance_closed(built):
    """The builder's own Word instance is gone after the build (PIDs that appeared during the run)."""
    assert built.info["attempts"] in (1, 2)
    assert built.info["word_pids_left"] == []
    assert isinstance(br.word_pids(), set)


# ------------------------------------------------------------------------------------- the checks can fail
def test_heading_order_check_catches_swap_and_missing(built, pdf_text):
    heads = br.headings(built.docx)
    swapped = [heads[-1]] + heads[:-1]
    assert br.headings_in_order(swapped, pdf_text[0])
    assert br.headings_in_order(heads + [(2, "A heading that is not in the report")], pdf_text[0])


def test_toc_check_catches_missing_entry(built):
    heads = br.headings(built.docx)
    levels = [(1, 3)]
    toc = "\n".join(h for _, h in heads)
    assert br.toc_missing(heads, toc, levels) == []
    dropped = next(h for lvl, h in heads if 1 <= lvl <= 3 and h.strip())
    problems = br.toc_missing(heads, toc.replace(dropped, ""), levels)
    assert any(dropped in p for p in problems)
    assert br.toc_missing(heads, toc, []) == ["the document has no table of contents"]


def test_leftover_check_catches_tags_keys_and_enums():
    assert br.leftover_problems("clean text [[MISSING: figure.project.site_map]]") == []
    assert any("template syntax" in p for p in br.leftover_problems("value {{ codes.edition }} here"))
    assert any("template syntax" in p for p in br.leftover_problems("{%p if x %}"))
    assert any("registry key" in p for p in br.leftover_problems("see analysis.torsional_irregularity_result"))
    enum = sorted(br.enum_literals())[0]
    assert any("enum literal" in p for p in br.leftover_problems(f"the result is {enum}."))


def test_render_leftover_is_detected(tmp_path, built):
    ctx = json.loads((built.docx.parent / "context" / "context.json").read_text(encoding="utf-8"))
    bad = copy.deepcopy(ctx)
    bad["codes"]["edition"] = "{{ codes.edition }}"
    out = tmp_path / "bad.docx"
    br.render(br.lenient_context(bad), out)
    assert any("template syntax" in p for p in br.leftover_problems(br.docx_text(out)))


def test_image_margin_check(tmp_path):
    from PIL import Image
    img = tmp_path / "big.png"
    Image.new("RGB", (40, 20)).save(img)
    doc = Document()
    doc.add_picture(str(img), width=Inches(12))
    path = tmp_path / "wide.docx"
    doc.save(str(path))
    assert br.images_outside_margins(path)
    doc = Document()
    doc.add_picture(str(img), width=Inches(2))
    doc.save(str(path))
    assert br.images_outside_margins(path) == []


def test_lenient_context_names_each_unresolved_key():
    ctx = {"a": {"b": UNRESOLVED_VALUE, "c": 1}, "rows": [{"x": UNRESOLVED_VALUE}]}
    out = br.lenient_context(ctx)
    assert out["a"]["b"] == "[[MISSING: a.b]]" and out["a"]["c"] == 1
    assert out["rows"][0]["x"] == "[[MISSING: rows.x]]"
    assert ctx["a"]["b"] == UNRESOLVED_VALUE  # input not modified


# ------------------------------------------------------------------------------------- strict mode
def test_strict_problems_list_unresolved_and_empty_codes(built):
    ctx = json.loads((built.docx.parent / "context" / "context.json").read_text(encoding="utf-8"))
    status = br.contract_status(ctx)
    problems = br.strict_problems(ctx, status)
    assert len([p for p in problems if p.startswith("UNRESOLVED:")]) == len(status.get("UNRESOLVED", [])) > 0
    bad = copy.deepcopy(ctx)
    bad["codes"]["edition"] = ""
    assert "empty codes value: codes.edition" in br.strict_problems(bad, br.contract_status(bad))


def test_strict_cli_refuses_sample_with_unresolved_keys(tmp_path):
    """The sample still has UNRESOLVED keys (T5 skipped): --strict must stop with exit 1 and write no PDF."""
    with pytest.raises(br.StrictModeError, match="UNRESOLVED"):
        br.build("sample", strict=True, out_root=tmp_path, use_word=False)
    assert not list(tmp_path.rglob("*.pdf")) and not list(tmp_path.rglob("*_Structural_Report.docx"))


def test_unknown_project_is_a_clear_error():
    with pytest.raises(FileNotFoundError, match="no_such_project"):
        br.project_paths("no_such_project")


def test_word_exit_wait_sees_a_slow_quit_as_closed(monkeypatch):
    """Quit() returns before WINWORD.EXE has exited: a process that ends within the wait is not a leftover."""
    seen = iter([{1, 77}, {1, 77}, {1}])
    monkeypatch.setattr(br, "word_pids", lambda: next(seen, {1}))
    monkeypatch.setattr(br.time, "sleep", lambda s: None)
    assert br._wait_for_exit({1}) == set()


def test_word_exit_wait_reports_a_process_that_stays(monkeypatch):
    monkeypatch.setattr(br, "word_pids", lambda: {1, 77})
    monkeypatch.setattr(br, "WORD_EXIT_WAIT_S", 0.01)
    assert br._wait_for_exit({1}) == {77}


def test_pdf_not_written_by_word_is_an_error(tmp_path, monkeypatch):
    """Word returning from the export without a file is an export failure (retried), never a silent success."""
    from src import build_report as brm

    class Doc:
        class _Empty(list):
            Count = 0

        StoryRanges, TablesOfContents, TablesOfFigures = [], _Empty(), []

        def Repaginate(self):
            pass

        def ComputeStatistics(self, _):
            return 1

        def ExportAsFixedFormat(self, *a, **k):
            pass                                    # writes nothing

    monkeypatch.setattr(brm, "PDF_WAIT_S", 0.2)
    with pytest.raises(brm.PdfNotWritten):
        brm._update_and_export(Doc(), tmp_path / "x.pdf")
