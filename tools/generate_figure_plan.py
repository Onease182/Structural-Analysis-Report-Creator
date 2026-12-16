#!/usr/bin/env python3
"""Generate docs/figure_plan.md: what TASKS T7 does with every sample image (read-only: edits no DOCX or registry)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "docs" / "template_inventory.json"
REGISTRY = ROOT / "config" / "placeholder_registry.yaml"
OUTPUT = ROOT / "docs" / "figure_plan.md"


def _text(item: dict[str, Any]) -> str:
    return str(item.get("text") or item.get("text_preview") or "").strip()


def _section_heading(items: list[dict[str, Any]], position: int, section: Any) -> str:
    candidates: list[str] = []
    for item in items[:position]:
        if item.get("section") != section or item.get("type") != "paragraph":
            continue
        text = _text(item)
        style = str(item.get("style_name") or "").lower()
        if text and (style.startswith("heading") or style.startswith("title")):
            candidates.append(text)
    if candidates:
        return candidates[-1]
    return f"Template section {section}"


def _description(inv: dict[str, Any], reg: dict[str, Any] | None) -> str:
    if reg and reg.get("description"):
        return str(reg["description"]).replace("\n", " ").strip()
    image = inv.get("image") or {}
    target = image.get("target") or "no embedded target recorded"
    alt = image.get("alt_text") or image.get("title")
    if alt:
        return f"{alt}; embedded target: {target}"
    return f"Unmapped sample image slot; embedded target: {target}"


def _source_plan(key: str, origin: str, description: str) -> tuple[str, str, str, str, str]:
    """Return proposed type, source, columns/filter, layout, page effect."""
    if origin == "user_supplied":
        return (
            "user-supplied image",
            "UNRESOLVED — owner must supply or approve the image",
            "UNRESOLVED",
            "Retain the image slot with a caption; do not synthesize project/architectural/site evidence.",
            "No planned change; image footprint retained.",
        )
    if origin == "generated":
        k = key.lower()
        if "drift" in k:
            return (
                "generated chart",
                "sls_tables/S01_Story_Drifts.csv; tables/04_Story_Drifts.csv",
                "Story, Direction, Drift; filter by ULS/SLS and EQX/EQY where present",
                "One compact story-by-direction chart with a companion 4-column source table if required for auditability.",
                "Likely same page or +0.25 page depending on chart/table pairing.",
            )
        if "torsional" in k or "soft_story" in k or "irregular" in k:
            return (
                "data table",
                "sls_tables/S11_Centers_Mass_Rigid.csv; tables/09_Centers_Mass_Rigid.csv",
                "Story, CMX, CMY, CRX, CRY, eccentricity fields; filter by story and load case where present",
                "Story-level audit table: Story | governing case | computed check inputs | result; preserve UNRESOLVED when source columns are absent.",
                "Likely -0.25 to +0.25 page; owner approval required before replacing the figure.",
            )
        if "modal" in k:
            return (
                "generated chart",
                "sls_tables/S04_Modal_Periods.csv; sls_tables/S05_Modal_Mass_Ratios.csv",
                "Mode, Period, UX, UY, UZ or the exact available headers",
                "Modal-period/mass-participation chart with a small mode summary table.",
                "Likely same page; chart may reduce the current screenshot footprint.",
            )
        if "foundation" in k or "reaction" in k:
            return (
                "data table",
                "tables/03_Base_Reactions.csv; tables/11_Joint_Reactions.csv",
                "Load case/combo, FX, FY, FZ, MX, MY, MZ; filter to foundation/support reactions",
                "Governing reaction table: support or joint | combo | six reaction components | governing flag.",
                "Likely +0.25 to +0.5 page for a readable audit table.",
            )
        if "rebar" in k or "design" in k:
            return (
                "data table",
                "tables/07_Column_Design.csv; tables/08_Beam_Design.csv; tables/30_Slab_Panels.csv",
                "Use only columns present in the selected CSV; filter to the member/story represented by the slot",
                "Member design table: label/story | section | governing combination | demand | provided reinforcement | check/result.",
                "Likely +0.25 to +1 page depending on member count; pagination must be approved.",
            )
        return (
            "generated chart",
            "UNRESOLVED — generated source table/columns are not identifiable from the registry entry",
            "UNRESOLVED",
            "Owner must approve the source and layout before replacing the sample figure.",
            "UNRESOLVED; no page-count claim until source is identified.",
        )
    if origin == "etabs_screenshot":
        return (
            "data table",
            "UNRESOLVED — screenshot origin has no registry source CSV/columns",
            "UNRESOLVED",
            "Owner decision required: identify the ETABS table, columns, and filter before replacing the screenshot.",
            "UNRESOLVED; retain current screenshot footprint until approved.",
        )
    return (
        "UNRESOLVED / owner decision required",
        "UNRESOLVED",
        "UNRESOLVED",
        "No replacement is proposed until the slot origin and source evidence are identified.",
        "UNRESOLVED",
    )


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ").strip()


def _slot_of_images() -> dict[int, Any]:
    """docPr id of every sample picture -> the T7 slot (config/figure_slots.yaml) that holds it."""
    sys.path.insert(0, str(ROOT))
    from docx import Document
    from src import figure_slots as fs
    cfg = fs.load()
    out: dict[int, Any] = {}
    for loc in fs.locate_all(Document(str(ROOT / "Chatra Bahadur Ramtel.docx")).element.body, cfg):
        for el in loc.elements:
            for dp in el.iter(f"{fs.WP}docPr"):
                out[int(dp.get("id"))] = loc
    return out


def _t7_plan(loc: Any, cfg: dict[str, Any]) -> tuple[str, str, str, str, str]:
    """(replacement, source / rationale, columns, layout, page effect) of the slot that holds an image."""
    slot, act = loc.slot, loc.slot["action"]
    if act == "keep":
        return ("kept as fixed content (T7)", slot.get("reason", ""), "-", "sample picture unchanged", "none")
    if act in ("user", "deferred"):
        what = "user-supplied image slot ([[MISSING]] until supplied)" if act == "user" else \
            "DEFERRED: foundation (D18)"
        return (what + f": `{slot['key']}`", slot.get("reason", "rule D12" if act == "user" else "config/deferred.yaml"),
                "-", "image placeholder", "no image until supplied")
    if act == "guard":
        return (f"kept only if `{slot['condition']}`, else `{slot['else']}`", slot.get("reason", ""), "-",
                "sample picture or the reason text", "none")
    keys = slot.get("tables") or [slot["table"]]
    cols, srcs = [], []
    for k in keys:
        spec = cfg["tables"][k]
        srcs.append(spec["source"])
        groups = spec.get("groups") or {"rows": spec.get("columns", [])}
        for name, cs in groups.items():
            cols.append((f"{name}: " if len(groups) > 1 else "") + ", ".join(c["header"] for c in cs))
    layout = {"table": "one data table", "split_table": "one data table per direction, captions kept",
              "group": "one data table per group (storey / pattern / combination), caption per group"}[act]
    return (f"data table ({act}): " + ", ".join(f"`{k}`" for k in keys), "; ".join(srcs), " / ".join(cols), layout,
            "measured in docs/format_comparison.md")


def generate() -> str:
    inventory_doc = json.loads(INVENTORY.read_text(encoding="utf-8"))
    registry_doc = yaml.safe_load(REGISTRY.read_text(encoding="utf-8")) or {}
    sys.path.insert(0, str(ROOT))
    from src import figure_slots as fs
    cfg = fs.load()
    slot_of = _slot_of_images()
    items = inventory_doc.get("items", [])
    image_items = [(position, item) for position, item in enumerate(items) if item.get("type") == "image"]
    figures = [x for x in registry_doc.get("items", []) if str(x.get("key", "")).startswith("figure.")]
    by_index = {x.get("inventory_item_index"): x for x in figures if x.get("inventory_item_index") is not None}
    retired = cfg.get("retired_registry_keys", {})
    unmatched = [item for _, item in image_items if (item.get("image") or {}).get("doc_property_id") not in slot_of]

    lines = [
        "# Figure-to-Table Plan (TASKS T7, implemented)",
        "",
        "Generated by `tools/generate_figure_plan.py` from `docs/template_inventory.json`, "
        "`config/placeholder_registry.yaml` and `config/figure_slots.yaml`. Each sample image is matched to its slot "
        "through the picture's docPr id in the sample (never by image order). The slot rules are applied by "
        "`tools/make_template.py`; the T7 decisions carry the owner approval recorded in `docs/decisions_taken.md`.",
        "",
        f"- Image slots in template inventory: **{len(image_items)}**",
        f"- Figure registry entries: **{len(figures)}** ({sum(1 for f in figures if f['key'] in retired)} retired by T7)",
        f"- Slots in config/figure_slots.yaml: **{len(cfg['slots'])}**",
        f"- Inventory images matched to no slot: **{len(unmatched)}** (UNRESOLVED if not zero)",
        "",
        "| Slot | Inventory index | Heading / section | What the sample image shows | Current origin | Proposed replacement | Source CSV / rationale | Columns / filter | Proposed table layout | Page-count effect | Open questions |",
        "|---:|---:|---|---|---|---|---|---|---|---|---|",
    ]
    for n, (position, inv) in enumerate(image_items, start=1):
        idx = inv.get("index")
        reg = by_index.get(idx)
        origin = str(reg.get("figure_origin")) if reg and reg.get("figure_origin") else "sample picture"
        loc = slot_of.get((inv.get("image") or {}).get("doc_property_id"))
        if loc is None:
            plan = ("UNRESOLVED", "UNRESOLVED: picture in no slot of config/figure_slots.yaml", "UNRESOLVED",
                    "UNRESOLVED", "UNRESOLVED")
            question = "Which slot holds this picture? owner approval needed."
        else:
            plan = _t7_plan(loc, cfg)
            question = {"user": "Who supplies the project image?",
                        "deferred": "Resumes when the foundation halt (D18) is lifted."}.get(
                loc.slot["action"], "None beyond the engineer review of the T7 decisions.")
        lines.append("| " + " | ".join(_cell(x) for x in (
            f"{n} ({loc.id})" if loc else n, idx, _section_heading(items, position, inv.get("section")),
            _description(inv, reg), origin, *plan, question)) + " |")
    lines += ["", "## Registry entries retired by T7", ""]
    for key, why in retired.items():
        lines.append(f"- `{key}`: {why}")
    lines += ["", "## Unmatched images", ""]
    lines += [f"- inventory index {i.get('index')}: UNRESOLVED (picture in no slot)" for i in unmatched] or ["- None."]
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    OUTPUT.write_text(generate(), encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
