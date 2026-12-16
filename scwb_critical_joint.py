"""Biaxial column-beam moment capacity check (NBC 105:2025 Annex A cl. 4.4.4).

Every non-roof joint must satisfy  sum(Mc) >= required x sum(Mb)  in BOTH global X and Y.
The Word file holds the X/Y table of all joints and the hand calculation, in both directions,
of the most critical joint. The same hand calculation is also written as a JPG next to the
Word file (<out stem>_Hand_Calc.jpg). X and Y are checked separately (not a simultaneous
Mx-My interaction).

    python scwb_critical_joint.py --project NAME --out report/SCWB_Biaxial_Check.docx
Optional: --img report/my_name.jpg  to choose the image file name.
Any other option is passed on to generate_sls_drift_report.py.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import textwrap
from pathlib import Path

import generate_sls_drift_report as g

ES = g.ES_STEEL


def beam_detail(b, D, cover, ast, asc, fck, fy):
    d, dc = D - cover, cover
    fcd = 0.446 * fck
    st = lambda e: max(-0.87 * fy, min(0.87 * fy, ES * e))

    def bal(xu):
        ft = st(0.0035 * (d - xu) / xu)
        fsc = st(0.0035 * (xu - dc) / xu) if asc > 0 else 0.0
        return 0.36 * fck * b * xu + asc * (fsc - fcd) - ast * ft

    lo, hi = 1e-3 * d, D * 3.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        lo, hi = (lo, mid) if bal(mid) > 0 else (mid, hi)
    xu = 0.5 * (lo + hi)
    est, esc = 0.0035 * (d - xu) / xu, 0.0035 * (xu - dc) / xu
    ft = st(est)
    fsc = st(esc) if asc > 0 else 0.0
    cc, zc = 0.36 * fck * b * xu, d - 0.416 * xu
    cs, t = asc * (fsc - fcd), ast * ft
    return dict(b=b, D=D, d=d, dc=dc, xu=xu, est=est, esc=esc, ft=ft, fsc=fsc, fcd=fcd,
                cc=cc / 1e3, zc=zc, cs=cs / 1e3, t=t / 1e3, ast=ast, asc=asc, m=(cc * zc + cs * (d - dc)) / 1e6)


def column_detail(w, dd, bars, fck, fy, p_kn):
    p_n, n = p_kn * 1e3, 160
    dy = dd / n
    ys = [(i + 0.5) * dy for i in range(n)]
    fcd = 0.446 * fck

    def sig(e):
        if e <= 0:
            return 0.0
        return fcd * (2 * e / 0.002 - (e / 0.002) ** 2) if e < 0.002 else fcd

    def strain(y, c):
        return 0.0035 * (c - y) / c if c <= dd else 0.002 * (c - y) / (c - 3 * dd / 7)

    def total(c):
        n_ = 0.0
        for y in ys:
            n_ += sig(strain(y, c)) * w * dy
        for y, a in bars:
            e = strain(y, c)
            n_ += a * (max(-0.87 * fy, min(0.87 * fy, ES * e)) - sig(e))
        return n_

    lo, hi = 0.02 * dd, 40.0 * dd
    for _ in range(70):
        mid = 0.5 * (lo + hi)
        lo, hi = (lo, mid) if total(mid) > p_n else (mid, hi)
    c = 0.5 * (lo + hi)
    nc = mc_c = 0.0
    for y in ys:
        f = sig(strain(y, c)) * w * dy
        nc += f
        mc_c += f * (dd / 2 - y)
    groups: dict[float, dict] = {}
    for y, a in bars:
        k = round(y, 3)
        e = strain(y, c)
        fs = max(-0.87 * fy, min(0.87 * fy, ES * e))
        f1 = a * (fs - sig(e))
        gr = groups.setdefault(k, dict(y=y, n=0, a=a, eps=e, fs=fs, f1=f1))
        gr["n"] += 1
    rows = []
    for k in sorted(groups):
        gr = groups[k]
        F = gr["n"] * gr["f1"] / 1e3
        arm = dd / 2 - gr["y"]
        rows.append(dict(y=gr["y"], n=gr["n"], a=gr["a"], eps=gr["eps"], fs=gr["fs"], F=F, arm=arm, M=F * arm / 1e3))
    conc = dict(F=nc / 1e3, arm=(mc_c / nc if nc else 0.0), M=mc_c / 1e6)
    sum_f = conc["F"] + sum(r["F"] for r in rows)
    sum_m = conc["M"] + sum(r["M"] for r in rows)
    return dict(c=c, rows=rows, conc=conc, sum_f=sum_f, mc=abs(sum_m), p=p_kn, fcd=fcd)


def bars_txt(parts):
    return "+".join(f"{n}-{int(d)}\u03c6" for n, d in parts) if parts else "-"


def joint_members(cfg, uls_dir, colres, beamres, joint):
    """Beams (by direction) and columns at one joint, selected the same way as g.scwb_check."""
    mem, jc = g.read_csv(uls_dir, "29_Frame_Members"), g.read_csv(uls_dir, "14_Joint_Coordinates")
    conn_b, conn_c = g.read_csv(uls_dir, "15_Frame_Connectivity"), g.read_csv(uls_dir, "15b_Column_Connectivity")
    pmm = g.read_first(uls_dir, "07c_Column_PMM_Combinations", "07b_Column_PMM_Env")
    xy = {int(r.Joint): (float(r.GlobalX), float(r.GlobalY)) for r in jc.itertuples()}
    bay_b = {(g.sid(r.Story), str(r.UniqueName)): g.sid(r.BeamBay) for r in conn_b.itertuples()}
    bay_c = {(g.sid(r.Story), str(r.UniqueName)): g.sid(r.ColumnBay) for r in conn_c.itertuples()}
    beam_info = {(g.sid(e["story"]), g.sid(e["label"])): e for e in beamres["entries"]}
    col_info = {}
    for grp in colres["groups"]:
        for lab in grp["etabs"]:
            for st, c in grp["cells"].items():
                if c and c.get("sel") and c.get("sect") in grp["dims"]:
                    col_info[(g.sid(st), g.sid(lab))] = (c["sel"], grp["dims"][c["sect"]], grp["ties"].get("dia", 8))

    p_map = {}
    pc = next((c for c in ("P", "P_kN") if pmm is not None and c in pmm.columns), None)
    if pc and {"Story", "Label", "Location"}.issubset(pmm.columns):
        sign = -1.0 if pmm[pc].astype(float).mean() < 0 else 1.0        # compression positive
        for r in pmm.itertuples():
            key = (g.sid(r.Story), g.sid(r.Label), str(r.Location).strip().lower())
            v = sign * float(getattr(r, pc))
            if key not in p_map or v > p_map[key][0]:
                p_map[key] = (v, str(getattr(r, "PMMCombo", "")))

    beams, cols = {"X": [], "Y": []}, []
    for r in mem.itertuples():
        kind, ends = str(r.Type).lower(), (int(r.JointI), int(r.JointJ))
        if joint not in ends:
            continue
        st = g.sid(r.Story)
        if kind == "beam":
            other = ends[1] if ends[0] == joint else ends[0]
            e = beam_info.get((st, bay_b.get((st, str(r.Frame)), "")))
            if e is None or other not in xy:
                continue
            dx, dy = xy[other][0] - xy[joint][0], xy[other][1] - xy[joint][1]
            beams["X" if abs(dx) >= abs(dy) else "Y"].append(e)
        elif kind == "column":
            lab = bay_c.get((st, str(r.Frame)))
            if (st, lab) not in col_info:
                continue
            sel, dims, tie = col_info[(st, lab)]
            below = ends[1] == joint
            p, combo = p_map.get((st, lab, "top" if below else "bottom"), (0.0, ""))
            p = 0.0 if cfg.scwb_axial == "zero" else max(p, 0.0)
            cols.append(dict(tag="below" if below else "above", story=st, label=colres.get("rename", {}).get(lab, lab),
                             sel=sel, dims=dims, tie=tie, p=p, combo=combo))
    cols.sort(key=lambda c: c["tag"] != "below")
    return beams, cols


def biaxial_joints(cfg, uls_dir, colres, beamres):
    content, msg = g.scwb_check(cfg, uls_dir, colres, beamres)
    if content is None:
        raise RuntimeError(msg)
    joints = {}
    for r in content["rows"]:
        if not r["roof"]:
            joints.setdefault((r["joint"], r["story"]), {})[r["dir"]] = r
    if not joints:
        raise RuntimeError("no non-roof joint to check")
    ordered = sorted(joints.values(), key=lambda d: min(r["ratio"] for r in d.values()))
    return ordered, content["required"]


# ---------------------------------------------------------------------------------------------
# Content is collected once as simple blocks, then rendered to Word and to a JPG.
# ---------------------------------------------------------------------------------------------
class Blocks:
    def __init__(self):
        self.items = []

    def heading(self, text, level):
        self.items.append(dict(k="h", text=text, level=level))

    def para(self, text, bold=False, bullet=False):
        self.items.append(dict(k="p", text=text, bold=bold, bullet=bullet))

    def table(self, rows):
        self.items.append(dict(k="t", rows=[[str(v) for v in r] for r in rows]))


def render_docx(blocks, path):
    from docx import Document
    from docx.shared import Cm, Pt

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = Cm(2.0)
    doc.styles["Normal"].font.name, doc.styles["Normal"].font.size = "Calibri", Pt(11)
    for b in blocks:
        if b["k"] == "h":
            doc.add_heading(b["text"], level=b["level"])
        elif b["k"] == "p":
            p = doc.add_paragraph(b["text"], style="List Bullet" if b["bullet"] else None)
            if b["bold"]:
                p.runs[0].bold = True
        else:
            rows = b["rows"]
            t = doc.add_table(rows=len(rows), cols=len(rows[0]))
            t.style = "Table Grid"
            for i, row in enumerate(rows):
                for k, v in enumerate(row):
                    run = t.cell(i, k).paragraphs[0].add_run(v)
                    run.font.size, run.bold = Pt(9), i == 0
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))


def render_image(blocks, path, width_in=11.0, dpi=150):
    """Draw the blocks top to bottom on one tall white page and save it as JPG."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    margin, row_h, line_h, wrap_at = 0.5, 0.27, 0.21, 130
    head_pt = {1: 15, 2: 12.5, 3: 10.5}
    items = []
    for b in blocks:
        if b["k"] == "h":
            pt = head_pt.get(b["level"], 10.5)
            items.append((b, [], 0.16 + pt / 72 * 1.5))
        elif b["k"] == "p":
            lines = textwrap.wrap(("\u2022 " if b["bullet"] else "") + b["text"], wrap_at) or [""]
            items.append((b, lines, 0.10 + line_h * len(lines)))
        else:
            items.append((b, [], row_h * len(b["rows"]) + 0.14))
    total = sum(h for *_, h in items) + 2 * margin

    fig = plt.figure(figsize=(width_in, total), dpi=dpi, facecolor="white")
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, width_in)
    ax.set_ylim(0, total)
    ax.axis("off")

    y = total - margin
    for b, lines, h in items:
        if b["k"] == "h":
            ax.text(margin, y - 0.08, b["text"], fontsize=head_pt.get(b["level"], 10.5), fontweight="bold",
                    va="top", ha="left")
        elif b["k"] == "p":
            for i, ln in enumerate(lines):
                ax.text(margin + (0.15 if b["bullet"] else 0), y - 0.05 - i * line_h, ln, fontsize=9.5,
                        fontweight="bold" if b["bold"] else "normal", va="top", ha="left")
        else:
            rows = b["rows"]
            ncol = len(rows[0])
            avail = width_in - 2 * margin
            natural = [max(len(r[k]) for r in rows) * 0.075 + 0.2 for k in range(ncol)]
            scale = avail / sum(natural)
            widths = [w * scale for w in natural]
            fs = 8.5 if scale >= 1 else max(5.5, 8.5 * scale)
            top = y - 0.07
            for i, r in enumerate(rows):
                x = margin
                for k, v in enumerate(r):
                    ax.add_patch(Rectangle((x, top - (i + 1) * row_h), widths[k], row_h, fill=(i == 0),
                                           facecolor="#e6e6e6", edgecolor="#555555", linewidth=0.6))
                    ax.text(x + widths[k] / 2, top - (i + 0.5) * row_h, v, fontsize=fs, ha="center", va="center",
                            fontweight="bold" if i == 0 else "normal")
                    x += widths[k]
        y -= h

    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(path), dpi=dpi, format="jpg", facecolor="white", pil_kwargs={"quality": 92})
    plt.close(fig)


def write_outputs(path, img_path, cfg, uls_dir, colres, beamres) -> dict:
    joints, req = biaxial_joints(cfg, uls_dir, colres, beamres)
    passes = lambda d: all(r["ratio"] >= req - 1e-9 for r in d.values())
    n_fail = sum(not passes(d) for d in joints)
    gov = joints[0]
    first = next(iter(gov.values()))
    joint, fck, fy = first["joint"], float(cfg.fck), float(cfg.fy_long)
    beams, cols = joint_members(cfg, uls_dir, colres, beamres, joint)

    B = Blocks()
    B.heading("Biaxial column\u2013beam moment capacity check", 1)
    B.para(f"NBC 105:2025 Annex A cl. 4.4.4: \u03a3Mc \u2265 {req:g} \u03a3Mb in both global X and Y (roof joints waived).")
    B.para(f"Result: {len(joints)} joints checked, {n_fail} not OK.", bold=True)

    # the all-joints table is Word-only (the generator's Beam_Column_Capacity_Biaxial.jpg already shows it)
    word_only = Blocks()
    word_only.heading("1  All joints", 2)
    rows = [["Column", "Level", "Joint", "Ratio X", "Ratio Y", "Status"]]
    for d in sorted(joints, key=lambda d: (g.nat_key(str(next(iter(d.values()))["story"])), g.nat_key(str(next(iter(d.values()))["col"])))):
        r = next(iter(d.values()))
        rows.append([r["col"], r["story"], r["joint"], *[f"{d[a]['ratio']:.2f}" if a in d else "no beam" for a in "XY"],
                     "OK" if passes(d) else "NOT OK"])
    word_only.table(rows)
    B.items.extend(word_only.items)

    crit = Blocks()
    crit.heading(f"2  Most critical joint: {joint}, column {first['col']}, {first['story']}", 2)
    rows = [["Column", "Size X \u00d7 Y (mm)", "Bars", "P (kN)", "Combination"]]
    for c in cols:
        rows.append([f"{c['label']} \u00b7 {c['story']} ({c['tag']})", f"{c['dims'][0]:.0f} \u00d7 {c['dims'][1]:.0f}",
                     bars_txt(c["sel"]), f"{c['p']:.1f}", c["combo"] or "-"])
    crit.table(rows)

    for n, dn in enumerate((a for a in "XY" if a in gov), 3):
        res = gov[dn]
        crit.heading(f"{n}  {dn}-direction", 2)

        crit.heading("Beam moments of resistance Mb", 3)
        rows = [["Beam", "Sense", "Ast / Asc (mm\u00b2)", "xu (mm)", "fst / fsc (MPa)", "Cc / Cs (kN)", "Mb (kN\u00b7m)"]]
        for e in beams[dn]:
            sel = e["sel"]
            top = (sel["top_through_area"] or 0) + (sel["top_extra_area"] or 0)
            bot = (sel["bot_through_area"] or 0) + (sel["bot_extra_area"] or 0)
            for sense, ast, asc in (("hogging", top, bot), ("sagging", bot, top)):
                c = beam_detail(e["b"], e["D"], cfg.beam_cover, ast, asc, fck, fy)
                rows.append([f"{e['label']} {e['b']:.0f}\u00d7{e['D']:.0f}", sense, f"{ast:.0f} / {asc:.0f}", f"{c['xu']:.1f}",
                             f"{c['ft']:.0f} / {c['fsc']:.0f}", f"{c['cc']:.1f} / {c['cs']:.1f}", f"{c['m']:.2f}"])
        crit.table(rows)
        crit.para(f"Mb = Cc (d \u2212 0.416 xu) + Cs (d \u2212 d\u2032), d\u2032 = {cfg.beam_cover:g} mm.  "
                  f"\u03a3Mb = {res['mb_txt']} = {res['sum_mb']:.2f} kN\u00b7m")

        sum_mc = 0.0
        for c in cols:
            w, dd = c["dims"]
            depth, width = (w, dd) if dn == "X" else (dd, w)
            bars = g.column_bar_rows(width, depth, c["sel"], cfg.col_cover, c["tie"])
            det = column_detail(width, depth, bars, fck, fy, c["p"])
            sum_mc += det["mc"]
            crit.heading(f"Column {c['tag']}: width {width:.0f}, depth {depth:.0f} mm, P = {c['p']:.1f} kN, c = {det['c']:.1f} mm", 3)
            rows = [["Bar row", "y (mm)", "Strain", "fs (MPa)", "F (kN)", "Arm (mm)", "M (kN\u00b7m)"]]
            for r in det["rows"]:
                rows.append([f"{r['n']} bars", f"{r['y']:.1f}", f"{r['eps']:+.5f}", f"{r['fs']:+.1f}",
                             f"{r['F']:+.1f}", f"{r['arm']:+.1f}", f"{r['M']:+.2f}"])
            k = det["conc"]
            rows.append(["Concrete", "-", "-", "-", f"{k['F']:+.1f}", f"{k['arm']:+.1f}", f"{k['M']:+.2f}"])
            rows.append(["Total", "", "", "", f"{det['sum_f']:+.1f}", "", f"{det['mc']:.2f}"])
            crit.table(rows)

        assert abs(sum_mc - res["sum_mc"]) < 0.05, f"{dn}: sum(Mc) {sum_mc:.2f} differs from table {res['sum_mc']:.2f}"
        ok = res["ratio"] >= req - 1e-9
        crit.para(f"\u03a3Mc = {sum_mc:.2f} kN\u00b7m,  {req:g} \u03a3Mb = {req * res['sum_mb']:.2f} kN\u00b7m,  "
                  f"ratio = {res['ratio']:.3f}  \u2192  {'OK' if ok else 'NOT OK'}", bold=True)

    crit.heading("Basis and limitations", 2)
    for note in (
        "Provided bars; 0.446 fck, 0.87 fy, ultimate strain 0.0035 (IS 456 basis). P from the PMM table used by the report generator"
        + (" (set to zero)." if cfg.scwb_axial == "zero" else " (largest compression at each column end)."),
        "Slab flange and slab bars are neglected in Mb, so the ratio is on the unconservative side.",
        "X and Y are checked separately, each with the full uniaxial Mc. Simultaneous Mx\u2013My interaction is not checked.",
    ):
        crit.para(note, bullet=True)

    head = B.items[:3]          # title + result lines; the all-joints table stays Word-only
    all_blocks = B.items + crit.items
    image_blocks = head + crit.items

    path = Path(path).with_suffix(".docx")
    render_docx(all_blocks, path)
    img_path = Path(img_path)
    render_image(image_blocks, img_path)
    return dict(joints=len(joints), not_ok=n_fail, critical_joint=joint, path=str(path), image=str(img_path))


def main():
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--tables", default=None, help="default: projects/NAME/sls_tables (with --project)")
    ap.add_argument("--uls-tables", default=None, help="default: projects/NAME/tables (with --project)")
    ap.add_argument("--out", default="report/SCWB_Biaxial_Check.docx")
    ap.add_argument("--img", default=None, help="JPG of the critical-joint hand calculation "
                                                "(default: <out stem>_Hand_Calc.jpg next to --out)")
    a, rest = ap.parse_known_args()
    img = a.img or str(Path(a.out).with_name(Path(a.out).stem + "_Hand_Calc.jpg"))

    store, orig = {}, g.scwb_panel

    def wrap(cfg, uls_dir, colres, beamres, out, checks):
        store.update(cfg=cfg, uls_dir=uls_dir, colres=colres, beamres=beamres)
        return orig(cfg, uls_dir, colres, beamres, out, checks)

    g.scwb_panel = wrap
    # the generator is only run to build its objects: its images go to a throw-away folder
    with tempfile.TemporaryDirectory() as tmp:
        folders = [x for flag, v in (("--tables", a.tables), ("--uls-tables", a.uls_tables)) if v for x in (flag, v)]
        sys.argv = ["x", *rest, *folders, "--output", str(Path(tmp) / "SLS_Drift_Check.jpg")]
        g.main()
    if not store or store["colres"] is None or store["beamres"] is None:
        sys.exit("[ERROR] Column and beam reinforcement are both needed for the biaxial check.")
    print(write_outputs(a.out, img, **store))


if __name__ == "__main__":
    main()
