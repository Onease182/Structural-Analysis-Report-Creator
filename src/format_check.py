"""Structural format comparison (TASKS T10): sample docx -> template -> rendered report.

The template may differ from the sample only where `tools/make_template.py` says so:
  * inside placeholder positions ({{ ... }} matches any text in the sample),
  * by a T4 text rule (`T4_TEXT_RULES`, applied to the sample text before comparing),
  * by a style override declared in `config/template_rules.yaml`,
  * by a whole-paragraph insertion listed in `INSERTED_PARAGRAPHS`,
  * by a table replacement (`REPLACED_TABLES`), a loop table (`LOOP_TABLE_*`) or a removed row
    (`config/load_assessment.yaml removed_rows`),
  * by a picture slot of `config/figure_slots.yaml` (TASKS T7): the sample is compared after the same
    `apply_figure_slots` code has been applied to it, and each slot is listed as a declared difference.
Nothing is read from `config/roundtrip_allowed.yaml`. Every difference is returned with the rule that declares it,
or with rule None (unexpected).
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from docx import Document

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "Chatra Bahadur Ramtel.docx"
TEMPLATE = ROOT / "templates" / "master_template.docx"
TEMPLATE_RULES = ROOT / "config" / "template_rules.yaml"
LOAD_ASSESSMENT = ROOT / "config" / "load_assessment.yaml"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"
TAG_RE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.S)
CONTROL_RE = re.compile(r"^\{%-?\s*[pr]?\s*(if|elif|else|endif|for|endfor)\b.*%\}$")
COND_OPEN_RE = re.compile(r"^\{%-?\s*p\s+(if|for)\b")
COND_CLOSE_RE = re.compile(r"^\{%-?\s*p\s+(endif|endfor)\b")


@dataclass
class Difference:
    stage: str          # "sample->template" or "template->report"
    kind: str
    location: str
    expected: str
    actual: str
    rule: str | None    # the template rule that declares it; None = unexpected
    text: str = ""      # the sample paragraph, where there is one

    @property
    def unexpected(self) -> bool:
        return self.rule is None


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def pattern(template_text: str) -> re.Pattern[str]:
    """Template text as a regex: fixed text literal, every placeholder any text (also empty)."""
    parts = TAG_RE.split(template_text)
    return re.compile(".*?".join(re.escape(p) for p in parts), re.S)


def matches(template_text: str, text: str) -> bool:
    return pattern(template_text).fullmatch(text) is not None


def skeleton(text: str) -> str:
    return TAG_RE.sub("…", text)


def make_template_rules():
    from tools import make_template as mt
    return mt


class _NoLog:
    def log(self, *args, **kwargs) -> None:
        pass


def slotted(sample_doc):
    """A copy of the sample document with the T7 picture slots applied exactly as tools/make_template.py applies
    them (made once per document; the document itself is not changed). The copy records the declared slot
    differences and the original index of every sample table."""
    cached = getattr(sample_doc, "_t7_slotted", None)
    if cached is not None:
        return cached
    if getattr(sample_doc, "_t7_applied", False):
        return sample_doc
    import copy
    import io
    from src import figure_slots as fs
    mt = make_template_rules()
    buf = io.BytesIO()
    sample_doc.save(buf)
    original_doc, sample_doc = sample_doc, Document(io.BytesIO(buf.getvalue()))
    original_doc._t7_slotted = sample_doc
    originals = [t._tbl for t in sample_doc.tables]
    cfg = fs.load()
    locs = fs.locate_all(sample_doc.element.body, cfg)
    model = copy.deepcopy(originals[mt.T7_MODEL_TABLE])
    mt.apply_figure_slots(locs, cfg, model, _NoLog())
    sample_doc._t7_tables = originals          # keeps the lxml proxies (and their ids) alive
    sample_doc._t7_origin = {id(t): k for k, t in enumerate(originals)}
    sample_doc._t7_removed = sorted(sample_doc._t7_origin[id(l.elements[0])] for l in locs if l.slot["action"] == "split_table")
    sample_doc._t7_diffs = [
        Difference("sample->template", "figure slot", f"slot {l.id}", f"{l.kind}: {len(l.elements)} element(s)",
                   l.slot.get("key") or l.slot.get("table") or ", ".join(l.slot.get("tables", [])) or "kept",
                   f"config/figure_slots.yaml slot {l.id} ({l.slot['action']})")
        for l in locs if l.slot["action"] != "keep"]
    sample_doc._t7_applied = True
    return sample_doc


def style_overrides() -> dict[str, str]:
    """placeholder text -> style name, from config/template_rules.yaml (action.style_override)."""
    out = {}
    for rule in yaml.safe_load(TEMPLATE_RULES.read_text(encoding="utf-8"))["rules"]:
        action = rule.get("action") or {}
        if action.get("style_override") and action.get("variant_key"):
            out["{{ " + action["variant_key"] + " }}"] = action["style_override"]
    return out


def apply_t4_rules(text: str, rules) -> tuple[str, list[str]]:
    """The sample paragraph as the T4 text rules rewrite it; returns the text and the rules applied."""
    applied = []
    for anchor, old, new in rules:
        if anchor not in text:
            continue
        if old is None:
            if text.strip() == anchor or not anchor.endswith("."):
                text, _ = new, applied.append(f"T4_TEXT_RULES: {anchor!r} -> {new!r}")
        elif old in text:
            text = text.replace(old, new)
            applied.append(f"T4_TEXT_RULES: {old!r} -> {new!r}")
        elif TAG_RE.search(old):
            # the rule's old text was written against an earlier placeholder: that placeholder stands for one
            # word of the sample (a clause number), never for spaces
            rx = re.compile(r"\S+?".join(re.escape(x) for x in TAG_RE.split(old)))
            m = rx.search(text)
            if m:
                text = text[:m.start()] + new + text[m.end():]
                applied.append(f"T4_TEXT_RULES: {old!r} -> {new!r}")
    return text, applied


def _style(p) -> str:
    return p.style.name if p.style is not None else ""


def body_paragraphs(doc) -> list[tuple[str, str]]:
    return [(_style(p), norm(p.text)) for p in doc.paragraphs]


# ---------------------------------------------------------------------------------------------------------------
# sample -> template
# ---------------------------------------------------------------------------------------------------------------

def _align(sample, tpl):
    sm = difflib.SequenceMatcher(None, [skeleton(x[2]) for x in sample], [skeleton(x[1]) for x in tpl],
                                 autojunk=False)
    return sm.get_opcodes()


def _sample_and_template(sample_doc, template_doc):
    mt = make_template_rules()
    sample_doc = slotted(sample_doc)
    sample = []
    for style, text in body_paragraphs(sample_doc):
        if CONTROL_RE.match(text):
            continue
        new, applied = apply_t4_rules(text, mt.T4_TEXT_RULES)
        sample.append((style, text, new, applied))
    tpl = [(s, t) for s, t in body_paragraphs(template_doc) if not CONTROL_RE.match(t)]
    return sample, tpl


def paragraph_counterparts(sample_doc, template_doc) -> dict[str, tuple[str, str]]:
    """Sample paragraph text -> (template paragraph text, sample text after the T4 rules), for every sample
    paragraph the alignment pairs with a template paragraph."""
    sample, tpl = _sample_and_template(sample_doc, template_doc)
    out = {}
    for tag, i1, i2, j1, j2 in _align(sample, tpl):
        for k in range(min(i2 - i1, j2 - j1)):
            out.setdefault(sample[i1 + k][1], (tpl[j1 + k][1], sample[i1 + k][2]))
    return out


def compare_paragraphs(sample_doc, template_doc) -> list[Difference]:
    mt = make_template_rules()
    overrides = style_overrides()
    stage = "sample->template"
    sample, tpl = _sample_and_template(sample_doc, template_doc)
    diffs: list[Difference] = []

    def pair(i: int, j: int) -> None:
        s_style, s_text, s_expected, applied = sample[i]
        t_style, t_text = tpl[j]
        loc = f"paragraph {i} ({s_text[:50]!r})"
        if not matches(t_text, s_expected):
            diffs.append(Difference(stage, "fixed text", loc, s_text, t_text, None))
        elif applied:
            diffs.append(Difference(stage, "fixed text", loc, s_text, t_text, "; ".join(applied)))
        if s_style != t_style:
            ok = overrides.get(t_text) == t_style
            diffs.append(Difference(stage, "style", loc, s_style, t_style,
                                    f"config/template_rules.yaml style_override for {t_text}" if ok else None,
                                    text=s_text))

    for tag, i1, i2, j1, j2 in _align(sample, tpl):
        n = min(i2 - i1, j2 - j1)
        for k in range(n):
            pair(i1 + k, j1 + k)
        for i in range(i1 + n, i2):
            diffs.append(Difference(stage, "paragraph removed", f"paragraph {i}", sample[i][1], "", None))
        for j in range(j1 + n, j2):
            text = tpl[j][1]
            reason = mt.INSERTED_PARAGRAPHS.get(text)
            diffs.append(Difference(stage, "paragraph added", f"template paragraph {j}", "", text,
                                    f"INSERTED_PARAGRAPHS: {reason}" if reason else None))
    return diffs


def _cells(row) -> list[str]:
    return [norm(c.text) for c in row.cells]


def _grid(tbl) -> list[str]:
    grid = tbl._tbl.find(f"{W}tblGrid")
    return [g.get(f"{W}w") for g in grid.findall(f"{W}gridCol")] if grid is not None else []


def _tbl_style(tbl) -> str:
    el = tbl._tbl.find(f"{W}tblPr/{W}tblStyle")
    return el.get(f"{W}val") if el is not None else ""


def _compare_rows(stage, loc, s_row, t_row, rule=None) -> list[Difference]:
    out = []
    s_cells, t_cells = _cells(s_row), _cells(t_row)
    if len(s_cells) != len(t_cells):
        return [Difference(stage, "cell count", loc, str(len(s_cells)), str(len(t_cells)), None)]
    for ci, (s, t) in enumerate(zip(s_cells, t_cells)):
        if not matches(t, s):
            out.append(Difference(stage, "cell text", f"{loc} col {ci}", s, t, rule))
    return out


def compare_tables(sample_doc, template_doc) -> list[Difference]:
    mt = make_template_rules()
    la = yaml.safe_load(LOAD_ASSESSMENT.read_text(encoding="utf-8"))
    removed_rows = {la["template_table_index"]: sorted(la.get("removed_rows", []))}
    stage = "sample->template"
    from src import figure_slots as fs
    sample_doc = slotted(sample_doc)
    diffs = list(sample_doc._t7_diffs)
    origin = sample_doc._t7_origin
    s_plain = [t for t in sample_doc.tables if not fs.t7_tag(t._tbl)]
    t_plain = [t for t in template_doc.tables if not fs.t7_tag(t._tbl)]
    diffs += compare_t7_tables([t for t in sample_doc.tables if fs.t7_tag(t._tbl)],
                               [t for t in template_doc.tables if fs.t7_tag(t._tbl)], stage)
    by_index = {origin[id(t._tbl)]: t for t in s_plain}
    kept = [i for i in sorted(by_index) if i not in mt.REPLACED_TABLES]
    for i, placeholder in mt.REPLACED_TABLES.items():
        diffs.append(Difference(stage, "table replaced", f"sample table {i}",
                                f"{len(by_index[i].rows)}x{len(by_index[i].columns)} table",
                                placeholder, f"REPLACED_TABLES[{i}]"))
    if len(kept) != len(t_plain):
        diffs.append(Difference(stage, "table count", "document", str(len(kept)), str(len(t_plain)), None))
        return diffs
    for ti, si in enumerate(kept):
        s, t = by_index[si], t_plain[ti]
        loc = f"sample table {si}"
        if len(s.columns) != len(t.columns):
            diffs.append(Difference(stage, "column count", loc, str(len(s.columns)), str(len(t.columns)), None))
            continue
        if _grid(s) != _grid(t):
            diffs.append(Difference(stage, "column widths", loc, str(_grid(s)), str(_grid(t)), None))
        if _tbl_style(s) != _tbl_style(t):
            diffs.append(Difference(stage, "table style", loc, _tbl_style(s), _tbl_style(t), None))
        if si in mt.LOOP_TABLE_HEADER_ROWS:
            n_head = mt.LOOP_TABLE_HEADER_ROWS[si]
            footers = mt.LOOP_TABLE_FOOTERS.get(si, [])
            want = n_head + 3 + len(footers)
            rule = f"LOOP_TABLE_* table {si}: {n_head} header row(s) + for/row/endfor + {len(footers)} footer(s)"
            if len(t.rows) != want:
                diffs.append(Difference(stage, "row count", loc, str(want), str(len(t.rows)), None))
                continue
            diffs.append(Difference(stage, "row count", loc, f"{len(s.rows)} rows", f"{len(t.rows)} rows", rule))
            for r in range(n_head):
                diffs += _compare_rows(stage, f"{loc} row {r}", s.rows[r], t.rows[r])
            ctl = [_cells(t.rows[n_head])[0], _cells(t.rows[n_head + 2])[0]]
            if not (ctl[0].startswith("{%tr for") and ctl[1].startswith("{%tr endfor")):
                diffs.append(Difference(stage, "loop rows", loc, "{%tr for %} / {%tr endfor %}", str(ctl), None))
            if any(TAG_RE.sub("", c).strip() for c in _cells(t.rows[n_head + 1])):
                diffs.append(Difference(stage, "loop rows", loc, "placeholders only",
                                        str(_cells(t.rows[n_head + 1])), None))
            for k, f in enumerate(footers):
                diffs += _compare_rows(stage, f"{loc} footer row {f['row_idx']}", s.rows[f["row_idx"]],
                                       t.rows[n_head + 3 + k])
            continue
        gone = removed_rows.get(si, [])
        s_rows = [r for k, r in enumerate(s.rows) if k not in gone]
        for k in gone:
            diffs.append(Difference(stage, "row removed", f"{loc} row {k}", " | ".join(_cells(s.rows[k]))[:80], "",
                                    "config/load_assessment.yaml removed_rows"))
        if len(s_rows) != len(t.rows):
            diffs.append(Difference(stage, "row count", loc, str(len(s_rows)), str(len(t.rows)), None))
            continue
        for r, (sr, tr) in enumerate(zip(s_rows, t.rows)):
            diffs += _compare_rows(stage, f"{loc} row {r}", sr, tr)
    return diffs


def compare_t7_tables(sample_tables, template_tables, stage: str) -> list[Difference]:
    """Generated T7 tables: the template must hold exactly the tables the slot rules generate, cell for cell."""
    from src import figure_slots as fs
    a = [(fs.t7_tag(t._tbl), t) for t in sample_tables]
    b = [(fs.t7_tag(t._tbl), t) for t in template_tables]
    if [x for x, _ in a] != [x for x, _ in b]:
        return [Difference(stage, "T7 tables", "document", str([x for x, _ in a]), str([x for x, _ in b]), None)]
    diffs = []
    for (tag, s), (_, t) in zip(a, b):
        if _grid(s) != _grid(t) or _tbl_style(s) != _tbl_style(t) or len(s.rows) != len(t.rows):
            diffs.append(Difference(stage, "T7 table layout", tag, f"{_grid(s)} {_tbl_style(s)} {len(s.rows)} rows",
                                    f"{_grid(t)} {_tbl_style(t)} {len(t.rows)} rows", None))
            continue
        for r, (sr, tr) in enumerate(zip(s.rows, t.rows)):
            if _cells(sr) != _cells(tr):
                diffs.append(Difference(stage, "T7 table cells", f"{tag} row {r}", str(_cells(sr)), str(_cells(tr)), None))
    return diffs


# ---------------------------------------------------------------------------------------------------------------
# document parts shared by every stage
# ---------------------------------------------------------------------------------------------------------------

def field_codes(doc) -> dict[str, int]:
    """Field instruction keyword -> count (complex fields and simple fields, body only)."""
    counts: dict[str, int] = {}
    body = doc.element.body
    instr = [norm(el.get(f"{W}instr")) for el in body.iter(f"{W}fldSimple")]
    # complex fields: join instrText between begin and separate/end
    cur: list[str] | None = None
    for el in body.iter(f"{W}fldChar", f"{W}instrText"):
        if el.tag == f"{W}fldChar":
            kind = el.get(f"{W}fldCharType")
            if kind == "begin":
                cur = []
            elif kind in ("separate", "end") and cur is not None:
                instr.append(norm("".join(cur)))
                cur = None
        elif cur is not None:
            cur.append(el.text or "")
    for text in instr:
        key = text.split(" ")[0].upper() if text else "(empty)"
        counts[key] = counts.get(key, 0) + 1
    return counts


def sections(doc) -> list[str]:
    out = []
    for s in doc.sections:
        out.append(f"{s.orientation}, page {s.page_width}x{s.page_height}, margins "
                   f"{s.left_margin}/{s.right_margin}/{s.top_margin}/{s.bottom_margin}")
    return out


def headers_footers(doc) -> list[str]:
    out = []
    for k, s in enumerate(doc.sections):
        for name in ("header", "first_page_header", "even_page_header",
                     "footer", "first_page_footer", "even_page_footer"):
            part = getattr(s, name)
            out.append(f"section {k} {name}: " + ("(linked)" if part.is_linked_to_previous else
                                                    norm(" ".join(p.text for p in part.paragraphs))))
    return out


def styles_used(doc) -> set[str]:
    return {_style(p) for p in doc.paragraphs}


def compare_document_parts(stage: str, a, b, field_rule: dict[str, str] | None = None,
                           ctx: dict[str, Any] | None = None) -> list[Difference]:
    """Sections, headers/footers and field counts. sample->template compares the template with the sample after
    the T7 slot rules; template->report with ctx declares the SEQ captions repeated by T7 group loops."""
    if stage == "sample->template":
        a = slotted(a)
    if stage == "template->report" and ctx is not None and field_codes(b).get("SEQ", 0) == expected_seq_fields(a, ctx):
        field_rule = {**(field_rule or {}),
                      "SEQ": "config/figure_slots.yaml group slots: each caption in a group loop is printed once per group"}
    diffs = []
    sa, sb = sections(a), sections(b)
    if sa != sb:
        diffs.append(Difference(stage, "sections", "document", "; ".join(sa), "; ".join(sb), None))
    for x, y in zip(headers_footers(a), headers_footers(b)):
        if not matches(y.split(": ", 1)[1], x.split(": ", 1)[1]) or x.split(": ")[0] != y.split(": ")[0]:
            diffs.append(Difference(stage, "header/footer", x.split(": ")[0], x, y, None))
    fa, fb = field_codes(a), field_codes(b)
    for key in sorted(set(fa) | set(fb)):
        if fa.get(key, 0) != fb.get(key, 0):
            rule = (field_rule or {}).get(key)
            diffs.append(Difference(stage, "field count", f"{key} fields", str(fa.get(key, 0)), str(fb.get(key, 0)),
                                    rule))
    return diffs


# ---------------------------------------------------------------------------------------------------------------
# template -> rendered report
# ---------------------------------------------------------------------------------------------------------------

def _conditional_flags(doc) -> list[tuple[str, str, bool, int | None]]:
    """Template paragraphs without control lines; flag = inside a {%p if/for %} block (may be absent); the last
    field is the id of the innermost {%p for %} block (its paragraphs repeat once per row), else None."""
    out, stack, n_loops = [], [], 0
    for style, text in body_paragraphs(doc):
        if COND_OPEN_RE.match(text):
            if re.match(r"^\{%-?\s*p\s+for\b", text):
                n_loops += 1
                stack.append(n_loops)
            else:
                stack.append(None)
            continue
        if COND_CLOSE_RE.match(text):
            stack.pop()
            continue
        if CONTROL_RE.match(text):
            continue
        loop = next((x for x in reversed(stack) if x is not None), None)
        out.append((style, text, bool(stack), loop))
    return out


def compare_rendered_paragraphs(template_doc, report_doc) -> list[Difference]:
    stage = "template->report"
    tpl = _conditional_flags(template_doc)
    rep = body_paragraphs(report_doc)
    loops: dict[int, list[tuple[str, str]]] = {}
    for style, text, _, loop in tpl:
        if loop is not None:
            loops.setdefault(loop, []).append((style, text))
    diffs, j, last_loop = [], 0, None
    for i, (style, text, optional, loop) in enumerate(tpl):
        # a {%p for %} block repeats once per row: further copies of the block just passed are expected
        while last_loop is not None and loop != last_loop and j < len(rep) \
                and not (rep[j][0] == style and matches(text, rep[j][1])) \
                and any(rep[j][0] == ls and matches(lt, rep[j][1]) for ls, lt in loops[last_loop]):
            j += 1
        # copies are skipped only right after the block, before the first paragraph that follows it
        last_loop = loop
        if j < len(rep) and rep[j][0] == style and matches(text, rep[j][1]):
            # an optional paragraph (if/else branch, loop) that is only a placeholder matches any text: it must not
            # take a report paragraph that the next required template paragraph matches
            nxt = next((t for t in tpl[i + 1:] if not t[2]), None)
            if not (optional and nxt is not None and rep[j][0] == nxt[0] and matches(nxt[1], rep[j][1])
                    and TAG_RE.search(text) and not TAG_RE.sub("", text).strip()):
                j += 1
                continue
        if optional:
            continue
        diffs.append(Difference(stage, "paragraph", f"template paragraph {i}", f"[{style}] {text[:80]}",
                                f"[{rep[j][0]}] {rep[j][1][:80]}" if j < len(rep) else "(end of report)", None))
        # resynchronise on the next template paragraph that matches
        for k in range(j, min(j + 40, len(rep))):
            if rep[k][0] == style and matches(text, rep[k][1]):
                j = k + 1
                break
    for k in range(j, len(rep)):
        diffs.append(Difference(stage, "paragraph", f"report paragraph {k}", "", rep[k][1][:80], None))
    return diffs


def _ctx_get(ctx: dict[str, Any], dotted: str) -> Any:
    cur: Any = ctx
    for part in dotted.split("."):
        cur = cur[part]
    return cur


def compare_rendered_tables(template_doc, report_doc, ctx: dict[str, Any]) -> list[Difference]:
    mt = make_template_rules()
    from src import figure_slots as fs
    stage = "template->report"
    diffs = compare_rendered_t7_tables(template_doc, report_doc, ctx)
    t_plain = [t for t in template_doc.tables if not fs.t7_tag(t._tbl)]
    r_plain = [t for t in report_doc.tables if not fs.t7_tag(t._tbl)]
    if len(t_plain) != len(r_plain):
        return diffs + [Difference(stage, "table count", "document", str(len(t_plain)), str(len(r_plain)), None)]
    origin = sample_table_indices(template_doc)
    kept = [origin[k] for k in range(len(t_plain))]
    for ti, (t, r) in enumerate(zip(t_plain, r_plain)):
        si = kept[ti]
        loc = f"sample table {si}"
        if len(t.columns) != len(r.columns) or _grid(t) != _grid(r) or _tbl_style(t) != _tbl_style(r):
            diffs.append(Difference(stage, "table layout", loc, f"{len(t.columns)} cols {_grid(t)} {_tbl_style(t)}",
                                    f"{len(r.columns)} cols {_grid(r)} {_tbl_style(r)}", None))
        if si in mt.LOOP_TABLE_HEADER_ROWS:
            n_head = mt.LOOP_TABLE_HEADER_ROWS[si]
            data = _ctx_get(ctx, mt.LOOP_TABLE_CTX_KEYS[si])
            n_rows = len(data["rows"]) if isinstance(data, dict) and "rows" in data else None
            n_foot = len(mt.LOOP_TABLE_FOOTERS.get(si, []))
            if n_rows is None:
                diffs.append(Difference(stage, "loop rows", loc, f"{mt.LOOP_TABLE_CTX_KEYS[si]}.rows",
                                        f"{str(data)[:60]}", None))
                continue
            want = n_head + n_rows + n_foot
            if len(r.rows) != want:
                diffs.append(Difference(stage, "row count", loc, f"{n_head}+{n_rows}+{n_foot} = {want}",
                                        str(len(r.rows)), None))
                continue
            pairs = list(zip(t.rows[:n_head], r.rows[:n_head]))
            pairs += [(t.rows[n_head + 1], rr) for rr in r.rows[n_head:n_head + n_rows]]
            pairs += list(zip(t.rows[n_head + 3:], r.rows[n_head + n_rows:]))
        else:
            if len(t.rows) != len(r.rows):
                diffs.append(Difference(stage, "row count", loc, str(len(t.rows)), str(len(r.rows)), None))
                continue
            pairs = list(zip(t.rows, r.rows))
        for k, (tr, rr) in enumerate(pairs):
            for ci, (tc, rc) in enumerate(zip(_cells(tr), _cells(rr))):
                if not matches(tc, rc):
                    diffs.append(Difference(stage, "cell text", f"{loc} row {k} col {ci}", tc, rc, None))
    return diffs


def sample_table_indices(template_doc) -> list[int]:
    """Sample table index of every untagged template table: the sample's tables without REPLACED_TABLES and
    without the picture tables a T7 split_table slot replaced."""
    mt = make_template_rules()
    s = slotted(Document(str(SAMPLE)))
    gone = set(mt.REPLACED_TABLES) | set(s._t7_removed)
    return [i for i in range(len(s._t7_tables)) if i not in gone]


def _t7_expected(ctx: dict[str, Any], tag: str) -> list[int]:
    """Data-row count of every copy of a tagged template table ("T7 <slot> <key>[.<group table>]") in the report;
    [] when the block is not printed."""
    parts = tag.split(" ")[-1].split(".")
    base, sub = ".".join(parts[:3]), (parts[3] if len(parts) > 3 else None)
    data = _ctx_get(ctx, base)
    if not data.get("available"):
        return []
    if "groups" in data:
        return [len(g[sub or "rows"]) for g in data["groups"]]
    return [len(data["rows"])]


def compare_rendered_t7_tables(template_doc, report_doc, ctx: dict[str, Any]) -> list[Difference]:
    """Each tagged template table (TASKS T7) prints once per group (group loop) or once, and not at all when the
    context marks it unavailable; each copy has a header row plus one row per context row."""
    from src import figure_slots as fs
    stage = "template->report"
    want_tags, want_rows, tpl_by_tag = [], [], {}
    tags = [fs.t7_tag(t._tbl) for t in template_doc.tables if fs.t7_tag(t._tbl)]
    tpl_by_tag = {fs.t7_tag(t._tbl): t for t in template_doc.tables if fs.t7_tag(t._tbl)}
    k = 0
    while k < len(tags):
        # tables of one group loop (same table key, consecutive) print together, group after group
        base = ".".join(tags[k].split(" ")[-1].split(".")[:3])
        block = [tags[k]]
        while k + len(block) < len(tags) and ".".join(tags[k + len(block)].split(" ")[-1].split(".")[:3]) == base:
            block.append(tags[k + len(block)])
        per_tag = [_t7_expected(ctx, tag) for tag in block]
        for g in range(len(per_tag[0])):
            for tag, rows in zip(block, per_tag):
                want_tags.append(tag)
                want_rows.append(rows[g])
        k += len(block)
    got = [(fs.t7_tag(t._tbl), t) for t in report_doc.tables if fs.t7_tag(t._tbl)]
    if [g for g, _ in got] != want_tags:
        return [Difference(stage, "T7 table count", "document", f"{len(want_tags)} tables {want_tags}",
                           f"{len(got)} tables {[g for g, _ in got]}", None)]
    diffs = []
    for k, ((tag, r), n) in enumerate(zip(got, want_rows)):
        t = tpl_by_tag[tag]
        loc = f"{tag} copy {k}"
        if _grid(t) != _grid(r) or _tbl_style(t) != _tbl_style(r):
            diffs.append(Difference(stage, "table layout", loc, f"{_grid(t)} {_tbl_style(t)}",
                                    f"{_grid(r)} {_tbl_style(r)}", None))
        if len(r.rows) != 1 + n:
            diffs.append(Difference(stage, "row count", loc, f"1+{n}", str(len(r.rows)), None))
            continue
        pairs = [(t.rows[0], r.rows[0])] + [(t.rows[2], rr) for rr in r.rows[1:]]
        for ri, (tr, rr) in enumerate(pairs):
            for ci, (tc, rc) in enumerate(zip(_cells(tr), _cells(rr))):
                if not matches(tc, rc):
                    diffs.append(Difference(stage, "cell text", f"{loc} row {ri} col {ci}", tc, rc, None))
    return diffs


def expected_seq_fields(template_doc, ctx: dict[str, Any]) -> int:
    """SEQ fields the report must hold: the template's, with every caption inside a T7 group loop printed once per
    group (and not at all when the group table is unavailable)."""
    from src import figure_slots as fs
    n = field_codes(template_doc).get("SEQ", 0)
    for slot in fs.load()["slots"]:
        if slot["action"] != "group":
            continue
        data = _ctx_get(ctx, slot["table"])
        groups = len(data["groups"]) if data.get("available") else 0
        n += len(slot["captions"]) * (groups - 1)
    return n


def compare_all(report_docx: Path, context_json: Path, sample: Path = SAMPLE,
                template: Path = TEMPLATE) -> list[Difference]:
    s, t, r = Document(str(sample)), Document(str(template)), Document(str(report_docx))
    ctx = json.loads(context_json.read_text(encoding="utf-8"))
    diffs = compare_paragraphs(s, t) + compare_tables(s, t)
    diffs += compare_document_parts("sample->template", s, t)
    diffs += compare_rendered_paragraphs(t, r) + compare_rendered_tables(t, r, ctx)
    diffs += compare_document_parts("template->report", t, r, ctx=ctx)
    return diffs


# ---------------------------------------------------------------------------------------------------------------
# PDF / page layout: sample exported by Word vs the generated report (TASKS T10 part 2)
# ---------------------------------------------------------------------------------------------------------------
MARKER_RE = re.compile(r"\[\[[A-Z_]+:[^\]]*\]\]")


def toc_entries(toc_text: str) -> list[tuple[str, int]]:
    """(title, page) of every line of a Word TOC range text (entries end with a tab and the page number)."""
    out = []
    for line in toc_text.split("\r"):
        if not line.strip():
            continue
        title, _, page = line.rpartition("\t")
        if not page.strip().isdigit():
            raise ValueError(f"TOC line without a page number: {line!r}")
        out.append((norm(title.replace("\t", " ")), int(page)))
    return out


def section_metrics(docx: Path, titles: list[str]) -> list[dict[str, Any]]:
    """Content between consecutive TOC entries, in document order; entry 0 is the front matter before the first
    entry. Each: text paragraphs, characters, table rows, images, page breaks, markers."""
    doc = Document(str(docx))
    body = doc.element.body
    wanted = [norm(t).lower() for t in titles]
    sections = [{"title": "(front matter)", "paragraphs": 0, "chars": 0, "table_rows": 0, "images": 0,
                 "page_breaks": 0, "markers": []}]
    k = 0
    in_toc = False
    for child in body:
        tag = child.tag.split("}")[-1]
        text = norm("".join(t.text or "" for t in child.iter(f"{W}t")))
        if tag == "p":
            instr = "".join(x.text or "" for x in child.iter(f"{W}instrText"))
            if "TOC" in instr:
                in_toc = True
            if in_toc:
                if any(f.get(f"{W}fldCharType") == "end" for f in child.iter(f"{W}fldChar")):
                    in_toc = False
                continue
            if k < len(wanted) and text and _toc_title_is(wanted[k], text.lower()):
                sections.append({"title": titles[k], "paragraphs": 0, "chars": 0, "table_rows": 0, "images": 0,
                                 "page_breaks": 0, "markers": []})
                k += 1
                continue
        cur = sections[-1]
        if tag == "p" and text:
            cur["paragraphs"] += 1
        cur["chars"] += len(text)
        cur["table_rows"] += sum(1 for _ in child.iter(f"{W}tr"))
        cur["images"] += sum(1 for el in child.iter() if el.tag.endswith("}inline") or el.tag.endswith("}anchor"))
        cur["page_breaks"] += sum(1 for b in child.iter(f"{W}br") if b.get(f"{W}type") == "page")
        cur["page_breaks"] += sum(1 for _ in child.iter(f"{W}sectPr")) + sum(1 for _ in child.iter(f"{W}pageBreakBefore"))
        cur["markers"] += MARKER_RE.findall(text)
    if k != len(wanted):
        raise ValueError(f"{docx.name}: TOC entry {titles[k]!r} not found in the body")
    return sections


def _toc_title_is(title: str, text: str) -> bool:
    """A TOC title is the paragraph text, possibly preceded by its list-numbering label (A., B.2, G.1.3)."""
    if title == text:
        return True
    head = title[:-len(text)].strip() if title.endswith(text) else ""
    return bool(re.fullmatch(r"[a-z0-9]+(\.[a-z0-9]+)*\.?", head))


def _metric_diff(a: dict[str, Any], b: dict[str, Any]) -> str:
    parts = []
    for key in ("paragraphs", "chars", "table_rows", "images", "page_breaks"):
        if a[key] != b[key]:
            parts.append(f"{key.replace('_', ' ')} {a[key]} -> {b[key]}")
    if sorted(set(a["markers"])) != sorted(set(b["markers"])):
        parts.append("markers " + ", ".join(sorted(set(b["markers"]))))
    return "; ".join(parts)


def _counterpart_reason(sample_text: str, report_text: str, cps: dict[str, tuple[str, str]]) -> str | None:
    """Placeholder-value reason when the template paragraph aligned with this sample paragraph matches the
    report text; TOC titles may carry a numbering label in front of the paragraph text."""
    st, rt = norm(sample_text), norm(report_text)
    for text, (tpl, _) in cps.items():
        if text and _toc_title_is(st.lower(), text.lower()):
            label = st[:len(st) - len(text)]
            body = rt[len(label):] if rt.startswith(label) else None
            if body is not None and matches(tpl, body):
                return f"placeholder value: template {tpl[:70]!r}"
            return None
    return None


@dataclass
class TocRow:
    sample: str
    report: str
    sample_page: int | None
    report_page: int | None
    shift: int | None
    reason: str | None   # None = unexplained (unexpected)
    kind: str            # "same" | "text" | "only in sample" | "only in report" | "page shift"


def compare_toc(sample_entries, report_entries, sample_docx: Path, report_docx: Path,
                structural: list[Difference], template: Path = TEMPLATE) -> list[TocRow]:
    cps = paragraph_counterparts(Document(str(sample_docx)), Document(str(template)))
    restyled = {norm(d.text).lower(): d for d in structural if d.kind == "style" and d.rule}
    sm = difflib.SequenceMatcher(None, [t.lower() for t, _ in sample_entries],
                                 [t.lower() for t, _ in report_entries], autojunk=False)
    pairs: list[tuple[int | None, int | None]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        n = min(i2 - i1, j2 - j1) if tag == "replace" else (i2 - i1 if tag == "equal" else 0)
        pairs += [(i1 + k, j1 + k) for k in range(n)]
        pairs += [(i, None) for i in range(i1 + n, i2)]
        pairs += [(None, j) for j in range(j1 + n, j2)]
    s_titles = [t for t, _ in sample_entries]
    r_titles = [t for t, _ in report_entries]
    s_sec = section_metrics(sample_docx, s_titles)
    r_sec = section_metrics(report_docx, r_titles)
    rows: list[TocRow] = []
    prev_shift, prev_i, prev_j = 0, -1, -1
    chg_i, chg_j, chg_title = -1, -1, "(start)"   # last entry before a shift change: accumulation starts there
    for i, j in pairs:
        if j is None:
            st, sp = sample_entries[i]
            d = restyled.get(st.lower())
            rows.append(TocRow(st, "", sp, None, None,
                               f"not a heading in the template: {d.expected} -> {d.actual} by {d.rule}" if d else None,
                               "only in sample"))
            continue
        if i is None:
            rt, rp = report_entries[j]
            rows.append(TocRow("", rt, None, rp, None, None, "only in report"))
            continue
        (st, sp), (rt, rp) = sample_entries[i], report_entries[j]
        reasons = []
        kind = "same"
        if st != rt:
            reasons.append(_counterpart_reason(st, rt, cps))
            kind = "text"
        shift = rp - sp
        if shift != prev_shift:
            # content between the previous common entry and this one (sections prev_i+1..i / prev_j+1..j)
            a = _sum_sections(s_sec[prev_i + 1:i + 1])
            b = _sum_sections(r_sec[prev_j + 1:j + 1])
            local = _metric_diff(a, b)
            since = _metric_diff(_sum_sections(s_sec[chg_i + 1:i + 1]), _sum_sections(r_sec[chg_j + 1:j + 1]))
            if local:
                reasons.append(f"content before this entry differs: {local}")
            elif abs(shift) < abs(prev_shift) and a["page_breaks"] and b["page_breaks"]:
                reasons.append(f"same content; a page/section break before this entry re-aligns the pages "
                               f"(shift was {prev_shift})")
            elif since:
                reasons.append(f"same content here; accumulated page fill since {chg_title!r}: {since}")
            else:
                reasons.append(None)
            kind = "page shift" if kind == "same" else kind
            chg_i, chg_j, chg_title = prev_i, prev_j, rows[-1].sample[:60] if rows else "(start)"
        reason = None if None in reasons else "; ".join(reasons) if reasons else ""
        rows.append(TocRow(st, rt, sp, rp, shift, reason, kind))
        prev_shift, prev_i, prev_j = shift, i, j
    return rows


def _sum_sections(secs: list[dict[str, Any]]) -> dict[str, Any]:
    out = {"paragraphs": 0, "chars": 0, "table_rows": 0, "images": 0, "page_breaks": 0, "markers": []}
    for s in secs:
        for k in out:
            out[k] = out[k] + s[k]
    return out


def compare_headings(sample_heads, report_heads, structural: list[Difference],
                     template: Path = TEMPLATE, sample: Path = SAMPLE) -> list[TocRow]:
    """Heading-styled paragraphs (level, text) of the sample and of the report, in order."""
    cps = paragraph_counterparts(Document(str(sample)), Document(str(template)))
    restyled = {norm(d.text).lower(): d for d in structural if d.kind == "style" and d.rule}
    a = [f"{lvl}|{norm(t)}" for lvl, t in sample_heads]
    b = [f"{lvl}|{norm(t)}" for lvl, t in report_heads]
    rows = []
    sm = difflib.SequenceMatcher(None, [x.lower() for x in a], [x.lower() for x in b], autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            rows += [TocRow(a[i], b[j], None, None, None, "", "same") for i, j in zip(range(i1, i2), range(j1, j2))]
            continue
        n = min(i2 - i1, j2 - j1) if tag == "replace" else 0
        for k in range(n):
            sa, rb = a[i1 + k], b[j1 + k]
            (sl, st), (rl, rt) = sa.split("|", 1), rb.split("|", 1)
            why = _counterpart_reason(st, rt, cps) if sl == rl else None
            rows.append(TocRow(sa, rb, None, None, None, why, "text"))
        for i in range(i1 + n, i2):
            d = restyled.get(a[i].split("|", 1)[1].lower())
            rows.append(TocRow(a[i], "", None, None, None,
                               f"not a heading in the template: {d.expected} -> {d.actual} by {d.rule}" if d else None,
                               "only in sample"))
        for j in range(j1 + n, j2):
            rows.append(TocRow("", b[j], None, None, None, None, "only in report"))
    return rows


def _md(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def render_structure_md(diffs: list[Difference], report_docx: str) -> str:
    unexpected = [d for d in diffs if d.unexpected]
    lines = ["# Structural round-trip (sample -> template -> report)", "",
             "Generated by `python tools/roundtrip.py --structural` (src/format_check.py). Allowed differences are "
             "derived from the template rules in `tools/make_template.py`, `config/template_rules.yaml` and "
             "`config/load_assessment.yaml`; `config/roundtrip_allowed.yaml` is not read.", "",
             f"Report compared: `{report_docx}` (rendered from the sample project, no Word step).", "",
             "## Summary", "", "| Stage | Kind | Declared by a rule | Unexpected |", "|---|---|---|---|"]
    keys = sorted({(d.stage, d.kind) for d in diffs})
    for st, kind in keys:
        sel = [d for d in diffs if (d.stage, d.kind) == (st, kind)]
        lines.append(f"| {st} | {kind} | {sum(not d.unexpected for d in sel)} | {sum(d.unexpected for d in sel)} |")
    lines += ["", f"**Unexpected differences: {len(unexpected)}.**", ""]
    if unexpected:
        lines += ["| Stage | Kind | Location | Expected | Actual |", "|---|---|---|---|---|"]
        lines += [f"| {d.stage} | {d.kind} | {_md(d.location)} | {_md(d.expected[:90])} | {_md(d.actual[:90])} |"
                  for d in unexpected]
        lines.append("")
    lines += ["## Declared differences", "", "| Stage | Kind | Location | Sample | Template/report | Rule |",
              "|---|---|---|---|---|---|"]
    lines += [f"| {d.stage} | {d.kind} | {_md(d.location[:60])} | {_md(d.expected[:70])} | {_md(d.actual[:70])} | "
              f"{_md(d.rule[:120])} |" for d in diffs if not d.unexpected]
    return "\n".join(lines) + "\n"


def render_format_md(meta: dict[str, Any], toc: list[TocRow], heads: list[TocRow], pdf_order: dict[str, list[str]],
                     structural: list[Difference], markers: list[str]) -> str:
    bad_toc = [r for r in toc if r.reason is None]
    bad_heads = [r for r in heads if r.reason is None]
    lines = ["# Format comparison: sample PDF vs generated PDF", "",
             "Generated by `python tools/roundtrip.py --format-pdf`. Both PDFs are made by the same Word step "
             "(`src/build_report.py`: own Word instance on a temp copy, fields and tables of contents updated twice, "
             "export). The sample docx itself is not changed.", "",
             "| | Sample | Generated |", "|---|---|---|",
             f"| File | `{meta['sample_pdf']}` | `{meta['report_pdf']}` |",
             f"| Pages (PDF) | {meta['sample_pages']} | {meta['report_pages']} |",
             f"| Headings (Heading styles) | {meta['sample_headings']} | {meta['report_headings']} |",
             f"| Table of contents entries | {meta['sample_toc']} | {meta['report_toc']} |",
             f"| Word version | {meta['sample_word']} | {meta['report_word']} |", "",
             f"Generated from commit `{meta['commit']}`.", "",
             f"**Unexplained differences: {len(bad_toc) + len(bad_heads) + sum(len(v) for v in pdf_order.values())}.**",
             "", "## Heading order", ""]
    for name, probs in pdf_order.items():
        lines.append(f"- {name} PDF: headings found in document order: "
                     + ("yes" if not probs else "NO: " + "; ".join(probs[:5])))
    lines += ["", "| Kind | Sample (level\\|text) | Generated (level\\|text) | Reason |", "|---|---|---|---|"]
    lines += [f"| {r.kind} | {_md(r.sample[:70])} | {_md(r.report[:70])} | "
              f"{'UNEXPLAINED' if r.reason is None else _md(r.reason)} |" for r in heads if r.kind != "same"]
    lines += ["", f"{sum(r.kind == 'same' for r in heads)} headings are identical in text, level and order.", "",
              "## Table of contents and headings per page", "",
              "Page numbers are the ones Word printed in each document's table of contents. A shift is explained by "
              "the content between this entry and the previous one (or accumulated since the last change).", "",
              "| Entry | Sample page | Generated page | Shift | Difference | Reason |", "|---|---|---|---|---|---|"]
    for r in toc:
        lines.append(f"| {_md((r.sample or r.report)[:70])} | {r.sample_page if r.sample_page is not None else ''} | "
                     f"{r.report_page if r.report_page is not None else ''} | "
                     f"{'' if r.shift is None else r.shift} | {r.kind} | "
                     f"{'UNEXPLAINED' if r.reason is None else _md(r.reason)} |")
    lines += ["", "## Remaining visual differences", "",
              "Differences the reader sees that come from declared template rules or from inputs that are not "
              "available yet:", ""]
    for d in structural:
        if not d.unexpected and d.stage == "sample->template" and d.kind in (
                "table replaced", "row removed", "paragraph added", "style", "fixed text"):
            lines.append(f"- {d.kind}: {_md(d.location[:70])}: {_md(d.rule[:140])}")
    counts: dict[str, int] = {}
    for m in markers:
        kind = m[2:].split(":", 1)[0]
        counts[kind] = counts.get(kind, 0) + 1
    lines.append(f"- markers printed in the generated report: "
                 + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) + " (see the build log)")
    lines += [f"  - `{m}`" for m in markers]
    return "\n".join(lines) + "\n"
