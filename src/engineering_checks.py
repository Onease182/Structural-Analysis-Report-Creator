"""Irregularity checks of NBC 105:2025 clause 5.4 (TASKS T4c), pure functions without I/O.

Thresholds are passed in by the caller from config/code_limits.yaml / config/nbc105_drift.yaml; nothing here
holds a code number. Torsion (cl. 5.4.2.1 / 5.4.2.2) is computed by the owner-approved nbc105_drift.py (D16).
"""
from __future__ import annotations

from typing import Any


class OutOfScopeError(RuntimeError):
    """The building is outside the supported scope (CLAUDE.md section 4 scope guard)."""


OUT_OF_SCOPE_MESSAGE = "OUT OF SCOPE: T >= Tc; spectrum decay branch not supported"


def scope_guard(design_period_s: float, tc_s: float) -> None:
    """Abort when the design period is on the spectrum decay branch (T >= Tc)."""
    if design_period_s >= tc_s:
        raise OutOfScopeError(f"{OUT_OF_SCOPE_MESSAGE} (T = {design_period_s:g} s, Tc = {tc_s:g} s)")


def soft_storey(stiffness: dict[str, dict[str, float]], order_top_down: list[str],
                adj_limit_pct: float, avg_limit_pct: float) -> dict[str, Any]:
    """Cl. 5.4.1.2: storey stiffness < adj% of the storey above, or < avg% of the average of the three storeys above.

    stiffness: {direction: {story: K}} for the zero-eccentricity step of each direction's seismic case.
    order_top_down: stories from the top down. The top storey has no storey above and is not checked; the
    three-storey average is applied only where three storeys exist above.
    Returns {"present": bool, "rows": [...], "soft": [...]} and raises ValueError on a missing stiffness.
    """
    rows, soft = [], []
    for direction, k in stiffness.items():
        missing = [s for s in order_top_down if k.get(s) is None]
        if missing:
            raise ValueError(f"direction {direction}: no stiffness for {missing}")
        for i, story in enumerate(order_top_down):
            if i == 0:
                continue
            k_i, k_above = k[story], k[order_top_down[i - 1]]
            if k_above <= 0:
                raise ValueError(f"direction {direction}: stiffness of {order_top_down[i - 1]} is not positive")
            adj_pct = 100.0 * k_i / k_above
            avg_pct = None
            if i >= 3:
                avg = sum(k[s] for s in order_top_down[i - 3:i]) / 3.0
                avg_pct = 100.0 * k_i / avg
            is_soft = adj_pct < adj_limit_pct or (avg_pct is not None and avg_pct < avg_limit_pct)
            row = {"direction": direction, "story": story, "stiffness": k_i, "stiffness_above": k_above,
                   "pct_of_above": adj_pct, "pct_of_avg_three_above": avg_pct, "soft": is_soft}
            rows.append(row)
            if is_soft:
                soft.append(row)
    return {"present": bool(soft), "rows": rows, "soft": soft}


def mass_irregularity(masses: dict[str, float], order_top_down: list[str], excluded: list[str],
                      limit_pct: float, basis: str) -> dict[str, Any]:
    """Cl. 5.4.1.5: a difference of more than limit% between the effective masses of two consecutive storeys.

    excluded: storeys the engineer declared light roof / penthouse / mezzanine (they are removed from the
    sequence). basis: 'smaller_mass' or 'larger_mass' (the mass the difference is measured against).
    """
    unknown = [s for s in excluded if s not in order_top_down]
    if unknown:
        raise ValueError(f"excluded storeys {unknown} are not storeys of the model {order_top_down}")
    if basis not in ("smaller_mass", "larger_mass"):
        raise ValueError(f"mass irregularity basis {basis!r}: expected smaller_mass or larger_mass")
    seq = [s for s in order_top_down if s not in excluded]
    missing = [s for s in seq if masses.get(s) is None]
    if missing:
        raise ValueError(f"no mass for {missing}")
    rows = []
    for upper, lower in zip(seq, seq[1:]):
        m_u, m_l = masses[upper], masses[lower]
        small, large = min(m_u, m_l), max(m_u, m_l)
        if small <= 0:
            raise ValueError(f"mass of {upper}/{lower} is not positive")
        diff_pct = 100.0 * (large - small) / (small if basis == "smaller_mass" else large)
        rows.append({"upper": upper, "lower": lower, "mass_upper": m_u, "mass_lower": m_l,
                     "difference_pct": diff_pct, "irregular": diff_pct > limit_pct})
    if not rows:
        raise ValueError("fewer than two storeys remain for the mass irregularity check")
    governing = max(rows, key=lambda r: r["difference_pct"])
    return {"present": any(r["irregular"] for r in rows), "rows": rows, "governing": governing,
            "excluded": list(excluded)}
