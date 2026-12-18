"""Compile the generated report images into one Word document.

    python compile_report_images.py --report-dir report --out report/Report_Images.docx

* Images are placed in a fixed order (the order of the former run_sls_check.bat list). Any other
  JPG/PNG found in the report folder is appended at the end, so nothing is left out.
* Each image gets its own page with a caption. Wide images use a landscape page,
  tall images a portrait page.
* A very tall image (e.g. the critical-joint hand calculation) is cut into page-sized strips.
  Cuts are placed on blank rows, so tables are not split through a row where possible.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import numpy as np
from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.shared import Cm
from PIL import Image

ORDER = [
    "SLS_Drift_Check.jpg",
    "Displacement_Drift_Criteria.jpg",
    "Torsional_Irregularity_Check.jpg",
    "CM_CR_Eccentricity.jpg",
    "Column_Reinforcement_Details.jpg",
    "Beam_Reinforcement_Details.jpg",
    "Beam_Layout_Plan.jpg",
    "Column_Layout_Plan.jpg",
    "Beam_Column_Capacity_Biaxial.jpg",
    "SCWB_Critical_Joint_Hand_Calc.jpg",
]
EXTS = {".jpg", ".jpeg", ".png"}
MARGIN, CAPTION_H = 1.5, 1.4          # cm


def collect(folder: Path):
    found = [folder / n for n in ORDER if (folder / n).is_file()]
    missing = [n for n in ORDER if not (folder / n).is_file()]
    known = {p.name.lower() for p in found}
    extra = sorted(p for p in folder.iterdir() if p.suffix.lower() in EXTS and p.name.lower() not in known)
    return found + extra, missing


def new_page(doc, first, landscape):
    sec = doc.sections[0] if first else doc.add_section(WD_SECTION.NEW_PAGE)
    w, h = (29.7, 21.0) if landscape else (21.0, 29.7)
    sec.orientation = WD_ORIENT.LANDSCAPE if landscape else WD_ORIENT.PORTRAIT
    sec.page_width, sec.page_height = Cm(w), Cm(h)
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = Cm(MARGIN)
    return w - 2 * MARGIN, h - 2 * MARGIN - CAPTION_H


def strips(img, box_w, box_h):
    """Cut a tall image into page-height strips, preferring blank rows as cut lines."""
    W, H = img.size
    strip_px = int(W * box_h / box_w)
    if H <= strip_px:
        return [img]
    gray = np.asarray(img.convert("L"))
    cuts, y = [0], 0
    while H - y > strip_px:
        target, floor = y + strip_px, y + int(strip_px * 0.7)
        cut = target
        for r in range(target, floor, -1):
            if gray[r].min() > 245:
                cut = r
                break
        cuts.append(cut)
        y = cut
    cuts.append(H)
    return [img.crop((0, a, W, b)) for a, b in zip(cuts, cuts[1:])]


def build(images, out: Path):
    doc = Document()
    tmp = Path(tempfile.mkdtemp())
    first, pages = True, 0
    for p in images:
        img = Image.open(p).convert("RGB")
        W, H = img.size
        title = p.stem.replace("_", " ")
        landscape = W / H >= 1.15
        # decide the page size first; the section itself is created per page below
        w_cm, h_cm = (29.7, 21.0) if landscape else (21.0, 29.7)
        box_w, box_h = w_cm - 2 * MARGIN, h_cm - 2 * MARGIN - CAPTION_H

        if landscape or box_w * H / W <= box_h * 1.15:
            parts = [img]                                   # one page, fitted inside the box
        else:
            parts = strips(img, box_w, box_h)               # tall image: several pages

        for i, part in enumerate(parts, 1):
            new_page(doc, first, landscape)
            first = False
            pw, ph = part.size
            scale = min(box_w / pw, box_h / ph)             # cm per pixel
            f = tmp / f"{p.stem}_{i}.jpg"
            part.save(f, quality=92)
            cap = title if len(parts) == 1 else f"{title} (part {i} of {len(parts)})"
            doc.add_heading(cap, level=2)
            doc.add_picture(str(f), width=Cm(pw * scale), height=Cm(ph * scale))
            pages += 1
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    return pages


def main():
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--report-dir", default="report")
    ap.add_argument("--out", default="report/Report_Images.docx")
    a = ap.parse_args()

    folder = Path(a.report_dir)
    if not folder.is_dir():
        sys.exit(f"[ERROR] Report folder not found: {folder}")
    images, missing = collect(folder)
    for n in missing:
        print(f"[WARN] Not found, skipped: {n}")
    if not images:
        sys.exit(f"[ERROR] No images found in {folder}")
    out = Path(a.out).with_suffix(".docx")
    pages = build(images, out)
    print(dict(images=len(images), pages=pages, path=str(out)))


if __name__ == "__main__":
    main()
