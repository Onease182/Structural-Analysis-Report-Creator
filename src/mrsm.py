"""NBC 105:2025 cl. 7.5 scale factor for the response spectrum (MRS) results (TASKS T17a).

VR = base shear of each response spectrum case (ETABS CaseType LinRespSpec) in its own direction; V = base shear of
the ULS equivalent static case of that direction from the same model (owner 2026-12-17). When VR < V, member forces,
storey shears and base reactions of the MRS case are to be scaled by V/VR; drifts and displacements are not scaled.
Every value comes from the Base Reactions table; a missing case or column is an error, never a default.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Iterable

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "nbc105_mrsm.yaml"


class MrsmError(ValueError):
    """The base reactions do not allow the cl. 7.5 check (missing case, column or direction)."""


def load_config(path: Path = CONFIG) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["scale_factor"]


@dataclass
class ScaleRow:
    case: str            # response spectrum case
    direction: str       # X or Y
    eq_case: str         # equivalent static case compared with
    vr_kn: float
    v_kn: float
    factor: float        # V/VR when VR < V, else 1.0
    required: bool       # VR < V

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _num(row: dict[str, Any], col: str, file: str) -> float:
    if col not in row:
        raise MrsmError(f"{file}: column {col!r} missing (columns: {sorted(row)})")
    try:
        return float(row[col])
    except (TypeError, ValueError) as exc:
        raise MrsmError(f"{file}: non-numeric {col} in row {row}") from exc


def rs_cases(rows: Iterable[dict[str, Any]], cfg: dict[str, Any], file: str = "Base Reactions") -> dict[str, str]:
    """Response spectrum cases -> direction (X or Y), by the larger of |FX| and |FY| of the case."""
    peak: dict[str, list[float]] = {}
    for r in rows:
        if str(r.get("CaseType", "")).strip() != cfg["response_spectrum_case_type"]:
            continue
        case = str(r.get("OutputCase", "")).strip()
        fx, fy = abs(_num(r, "FX", file)), abs(_num(r, "FY", file))
        p = peak.setdefault(case, [0.0, 0.0])
        p[0], p[1] = max(p[0], fx), max(p[1], fy)
    out = {}
    for case, (fx, fy) in peak.items():
        if fx == fy:
            raise MrsmError(f"{file}: response spectrum case {case!r} has |FX| = |FY| = {fx}; its direction is unclear")
        out[case] = "X" if fx > fy else "Y"
    return out


def check(rows: list[dict[str, Any]], eq_case_by_dir: dict[str, str | None], cfg: dict[str, Any] | None = None,
          file: str = "Base Reactions") -> list[ScaleRow]:
    """One ScaleRow per response spectrum case; [] when the model has none (the check does not apply)."""
    cfg = cfg or load_config()
    if rows and "CaseType" not in rows[0]:
        raise MrsmError(f"{file}: column 'CaseType' missing; response spectrum cases cannot be identified")
    out = []
    for case, d in sorted(rs_cases(rows, cfg, file).items()):
        col = f"F{d}"
        vr = max(abs(_num(r, col, file)) for r in rows if str(r.get("OutputCase", "")).strip() == case)
        eq = eq_case_by_dir.get(d)
        if not eq:
            raise MrsmError(f"no ULS equivalent static case in direction {d} to compare {case!r} with")
        vals = [abs(_num(r, col, file)) for r in rows if str(r.get("OutputCase", "")).strip() == eq]
        if not vals:
            raise MrsmError(f"{file}: no rows for the equivalent static case {eq!r} (direction {d})")
        v = max(vals)
        if vr <= 0:
            raise MrsmError(f"{file}: response spectrum case {case!r} has zero base shear in {d}")
        required = vr < v
        out.append(ScaleRow(case, d, eq, vr, v, v / vr if required else 1.0, required))
    return out


def rescaled_factor(old: float, row: ScaleRow, cfg: dict[str, Any] | None = None) -> float:
    """ETABS load-case scale factor after cl. 7.5 scaling (17b): old x V/VR rounded up, so VR >= V after the rerun."""
    cfg = cfg or load_config()
    if not row.required:
        return old
    k = 10 ** int(cfg["rescale_round_up_decimals"])
    return math.ceil(old * row.factor * k) / k
