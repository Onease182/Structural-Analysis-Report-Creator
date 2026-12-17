"""TASKS T7: the picture slots of the sample report (config/figure_slots.yaml), located by text, never by index.

Shared by tools/make_template.py (applies the actions), src/format_check.py (derives the expected differences
between sample and template from the same slots) and tools/generate_figure_plan.py (docs/figure_plan.md).
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "figure_slots.yaml"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
V_IMAGEDATA = "{urn:schemas-microsoft-com:vml}imagedata"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
T7_TAG = "T7 "            # prefix of w:tblDescription on every generated table: "T7 <slot id> <table key>"


def load() -> dict[str, Any]:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def text_of(el) -> str:
    return norm("".join(t.text or "" for t in el.iter(f"{W}t")))


def style_of(p) -> str:
    s = p.find(f"{W}pPr/{W}pStyle")
    return s.get(f"{W}val") if s is not None else ""


def pictures(el) -> list:
    """Picture elements of a paragraph or table, in document order (DrawingML inline/anchor and VML)."""
    out = []
    for node in el.iter(f"{W}drawing", f"{W}pict", f"{W}object"):
        if node.find(f".//{WP}inline") is not None or node.find(f".//{WP}anchor") is not None \
                or node.find(f".//{V_IMAGEDATA}") is not None:
            # an mc:AlternateContent holds one picture twice (Choice and Fallback): it is one picture, and the
            # whole AlternateContent is what is removed or moved
            alt = next((a for a in node.iterancestors(f"{MC}AlternateContent")), None)
            node = alt if alt is not None else node
            if not out or out[-1] is not node:
                out.append(node)
    return out


def is_heading(p) -> bool:
    return style_of(p).lower().startswith("heading") and bool(text_of(p))


CAPTION_RE = re.compile(r"^(Figure|Table) \d+\s*:")


def caption_like(p) -> bool:
    """A figure/table caption: 'Figure N:' text (the sample does not always use the Caption style)."""
    return bool(CAPTION_RE.match(text_of(p)))


def is_caption(p, prefix: str) -> bool:
    return caption_like(p) and text_of(p).startswith(norm(prefix))


@dataclass
class Located:
    slot: dict[str, Any]
    kind: str                      # paragraph | table | span
    elements: list = field(default_factory=list)   # body children: the picture paragraph / the table / the span
    caption: Any = None            # caption paragraph (caption / span-last locators)

    @property
    def id(self) -> str:
        return self.slot["id"]


class SlotError(RuntimeError):
    pass


def _one(hits: list, slot: dict, what: str):
    if len(hits) != 1:
        raise SlotError(f"figure slot {slot['id']}: {what} matches {len(hits)} element(s) in the sample, expected 1")
    return hits[0]


def _picture_before(body: list, i: int, slot: dict) -> int:
    for k in range(i - 1, max(i - 5, -1), -1):
        if body[k].tag == f"{W}p" and pictures(body[k]):
            return k
        if body[k].tag == f"{W}p" and text_of(body[k]) and not caption_like(body[k]):
            break
    raise SlotError(f"figure slot {slot['id']}: no picture paragraph just above its caption")


def locate_all(body_el, cfg: dict[str, Any] | None = None) -> list[Located]:
    """Every slot of the config, located in a document body (lxml element of w:body). Raises on any ambiguity."""
    cfg = cfg or load()
    body = list(body_el)
    paras = [(i, el) for i, el in enumerate(body) if el.tag == f"{W}p"]
    out = []
    for slot in cfg["slots"]:
        f = slot["find"]
        if "caption" in f:
            ci = _one([i for i, p in paras if is_caption(p, f["caption"])], slot, f"caption {f['caption']!r}")
            pi = _picture_before(body, ci, slot)
            out.append(Located(slot, "paragraph", [body[pi]], body[ci]))
        elif "text" in f:
            pi = _one([i for i, p in paras if text_of(p).startswith(norm(f["text"])) and pictures(p)], slot,
                      f"text {f['text']!r}")
            out.append(Located(slot, "paragraph", [body[pi]]))
        elif "after" in f:
            start = _one([i for i, p in paras if text_of(p).startswith(norm(f["after"]))
                          and (is_heading(p) or pictures(p) or i < 5)], slot, f"anchor {f['after']!r}")
            found = []
            for i, p in paras:
                if i <= start:
                    continue
                if is_heading(p) and i > start:
                    break
                if pictures(p):
                    found.append(i)
            if len(found) < f["nth"]:
                raise SlotError(f"figure slot {slot['id']}: only {len(found)} picture paragraph(s) after {f['after']!r}")
            out.append(Located(slot, "paragraph", [body[found[f["nth"] - 1]]]))
        elif "table_caption" in f:
            tables = [el for el in body if el.tag == f"{W}tbl"
                      and any(is_caption(p, f["table_caption"]) for p in el.iter(f"{W}p"))]
            out.append(Located(slot, "table", [_one(tables, slot, f"table caption {f['table_caption']!r}")]))
        elif "span" in f:
            first = _one([i for i, p in paras if is_caption(p, f["span"]["first"])], slot, "span first caption")
            last = _one([i for i, p in paras if is_caption(p, f["span"]["last"])], slot, "span last caption")
            start = _picture_before(body, first, slot)
            span = body[start:last + 1]
            for el in span:
                ok = el.tag == f"{W}p" and (pictures(el) or caption_like(el) or not text_of(el))
                if not ok:
                    raise SlotError(f"figure slot {slot['id']}: the span holds {text_of(el)[:60]!r}, which is not a "
                                    "picture, caption or empty paragraph")
            out.append(Located(slot, "span", span, body[last]))
        else:
            raise SlotError(f"figure slot {slot['id']}: unknown locator {f}")
    seen: dict[int, str] = {}
    for loc in out:
        for el in loc.elements:
            if id(el) in seen and loc.kind != "span":
                raise SlotError(f"figure slots {seen[id(el)]} and {loc.id} locate the same element")
            seen[id(el)] = loc.id
    return out


# ------------------------------------------------------------------------------------------------ table specs
def table_columns(cfg: dict[str, Any], key: str, group: str | None = None) -> list[dict[str, Any]]:
    spec = cfg["tables"][key]
    return spec["groups"][group] if group else spec["columns"]


def all_table_keys(cfg: dict[str, Any] | None = None) -> list[str]:
    cfg = cfg or load()
    keys = []
    for s in cfg["slots"]:
        if s["action"] in ("table", "group"):
            keys.append(s["table"])
        elif s["action"] == "split_table":
            keys += s["tables"]
    return keys


# --------------------------------------------------------------------------------------------- XML builders
def make_paragraph(text: str, like=None):
    """A paragraph with one run of text, paragraph properties copied from `like` (without numbering)."""
    from lxml import etree
    p = etree.Element(f"{W}p")
    if like is not None and like.find(f"{W}pPr") is not None:
        ppr = copy.deepcopy(like.find(f"{W}pPr"))
        for drop in (f"{W}numPr", f"{W}sectPr"):
            for el in ppr.findall(drop):
                ppr.remove(el)
        p.append(ppr)
    r = etree.SubElement(p, f"{W}r")
    t = etree.SubElement(r, f"{W}t")
    t.text = text
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    return p


def set_caption_text(caption, new_text: str):
    """Copy of a caption paragraph keeping 'Figure ' + its SEQ field, with the text after the field replaced by
    ': ' + new_text (the numbering field stays)."""
    cap = copy.deepcopy(caption)
    runs = list(cap.iter(f"{W}r"))
    end = None
    for k, r in enumerate(runs):
        fc = r.find(f"{W}fldChar")
        if fc is not None and fc.get(f"{W}fldCharType") == "end":
            end = k
    simple = cap.find(f"{W}fldSimple")
    if end is None and simple is None:
        raise SlotError(f"caption {text_of(caption)[:50]!r} has no numbering field")
    if end is not None:
        tail = runs[end + 1:]
    else:
        tail = [el for el in simple.itersiblings() if el.tag == f"{W}r"]
    rpr = None
    for r in tail:
        if rpr is None and r.find(f"{W}rPr") is not None:
            rpr = copy.deepcopy(r.find(f"{W}rPr"))
        r.getparent().remove(r)
    from lxml import etree
    r = etree.Element(f"{W}r")
    if rpr is not None:
        r.append(rpr)
    t = etree.SubElement(r, f"{W}t")
    t.text = f": {new_text}"
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    anchor = runs[end] if end is not None else simple
    anchor.addnext(r)
    return cap


def make_table(like_tbl, headers: list[str], fields: list[str], loop_path: str, var: str, tag: str):
    """A data table in the visual style of `like_tbl` (table properties, header and body cell formatting): one header
    row, then {%tr for var in loop_path %} / the data row / {%tr endfor %}. Tagged with w:tblDescription."""
    from lxml import etree
    tbl = etree.Element(f"{W}tbl")
    tblpr = copy.deepcopy(like_tbl.find(f"{W}tblPr"))
    for el in tblpr.findall(f"{W}tblDescription") + tblpr.findall(f"{W}tblCaption"):
        tblpr.remove(el)
    desc = etree.SubElement(tblpr, f"{W}tblDescription")
    desc.set(f"{W}val", tag)
    tbl.append(tblpr)
    old_grid = [int(g.get(f"{W}w")) for g in like_tbl.findall(f"{W}tblGrid/{W}gridCol")]
    total = sum(old_grid)
    widths = [total // len(headers)] * len(headers)
    widths[-1] += total - sum(widths)
    grid = etree.SubElement(tbl, f"{W}tblGrid")
    for w in widths:
        etree.SubElement(grid, f"{W}gridCol").set(f"{W}w", str(w))
    rows = like_tbl.findall(f"{W}tr")
    head_tr, body_tr = rows[0], rows[1] if len(rows) > 1 else rows[0]

    def row_from(model_tr, texts: list[str]):
        tr = etree.Element(f"{W}tr")
        if model_tr.find(f"{W}trPr") is not None:
            tr.append(copy.deepcopy(model_tr.find(f"{W}trPr")))
        model_tc = model_tr.find(f"{W}tc")
        for w, text in zip(widths, texts):
            tc = etree.SubElement(tr, f"{W}tc")
            tcpr = copy.deepcopy(model_tc.find(f"{W}tcPr")) if model_tc.find(f"{W}tcPr") is not None \
                else etree.Element(f"{W}tcPr")
            for el in tcpr.findall(f"{W}gridSpan") + tcpr.findall(f"{W}vMerge") + tcpr.findall(f"{W}hMerge"):
                tcpr.remove(el)
            tcw = tcpr.find(f"{W}tcW")
            if tcw is None:
                tcw = etree.SubElement(tcpr, f"{W}tcW")
                tcpr.remove(tcw)
                tcpr.insert(0, tcw)
            tcw.set(f"{W}w", str(w))
            tcw.set(f"{W}type", "dxa")
            tc.append(tcpr)
            model_p = model_tc.find(f"{W}p")
            p = etree.SubElement(tc, f"{W}p")
            if model_p is not None and model_p.find(f"{W}pPr") is not None:
                p.append(copy.deepcopy(model_p.find(f"{W}pPr")))
            r = etree.SubElement(p, f"{W}r")
            model_r = model_p.find(f"{W}r") if model_p is not None else None
            if model_r is not None and model_r.find(f"{W}rPr") is not None:
                r.append(copy.deepcopy(model_r.find(f"{W}rPr")))
            t = etree.SubElement(r, f"{W}t")
            t.text = text
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        return tr

    tbl.append(row_from(head_tr, headers))
    n = len(headers)
    tbl.append(row_from(body_tr, [f"{{%tr for {var} in {loop_path} %}}"] + [""] * (n - 1)))
    tbl.append(row_from(body_tr, [f"{{{{ {var}.{f} }}}}" for f in fields]))
    tbl.append(row_from(body_tr, ["{%tr endfor %}"] + [""] * (n - 1)))
    return tbl


def t7_tag(el) -> str | None:
    d = el.find(f"{W}tblPr/{W}tblDescription")
    v = d.get(f"{W}val") if d is not None else None
    return v if v and v.startswith(T7_TAG) else None


# ------------------------------------------------------------------------------------- T16: user image files
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")


class ImageFileError(ValueError):
    pass


def find_user_image(folder: Path, key: str) -> Path | None:
    """The image file of a user slot: <folder>/<key><suffix>; two files for one key are refused, and a file that
    is not a readable PNG/JPEG raises ImageFileError (never a silent skip)."""
    if folder is None or not Path(folder).is_dir():
        return None
    found = [Path(folder) / f"{key}{s}" for s in IMAGE_SUFFIXES if (Path(folder) / f"{key}{s}").is_file()]
    if not found:
        return None
    if len(found) > 1:
        raise ImageFileError(f"two image files for {key} in {folder}: {[p.name for p in found]}")
    check_image(found[0])
    return found[0]


def check_image(path: Path) -> tuple[int, int]:
    """(width, height) in pixels of a PNG/JPEG file; ImageFileError otherwise."""
    from PIL import Image, UnidentifiedImageError
    try:
        with Image.open(path) as im:
            if im.format not in ("PNG", "JPEG"):
                raise ImageFileError(f"{path.name}: {im.format} image; only PNG and JPEG are accepted")
            im.verify()
            return im.size
    except (UnidentifiedImageError, OSError) as exc:
        raise ImageFileError(f"{path.name}: not a readable image ({exc})") from exc
