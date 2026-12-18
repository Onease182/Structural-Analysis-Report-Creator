"""Load cases of an ETABS 19 .e2k ($ LOAD CASES), by name. The generic parser keeps the keywords of each LOADCASE line
but not the case name; this reader keeps both. Used to find the Linear Static case that applies a seismic load pattern,
whose name may differ from the pattern's (owner model Maina School, 2026-12-17: pattern EQX-ULS, case EQX)."""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field

_SECTION = re.compile(r"^\$\s+(.+?)\s*$")


@dataclass
class LoadCase:
    name: str
    type: str = ""
    loadpats: list[tuple[str, float]] = field(default_factory=list)        # linear static: (pattern, SF)
    rs: list[dict] = field(default_factory=list)                           # response spectrum: accel, func, sf, line


def _tokens(line: str) -> list[str]:
    return shlex.split(line.strip(), posix=True)


def load_cases(text: str) -> dict[str, LoadCase]:
    cases: dict[str, LoadCase] = {}
    section = None
    for i, raw in enumerate(text.splitlines()):
        m = _SECTION.match(raw)
        if m:
            section = m.group(1).upper()
            continue
        if section != "LOAD CASES" or not raw.strip().startswith("LOADCASE"):
            continue
        t = _tokens(raw)
        name, kv = t[1], t[2:]
        case = cases.setdefault(name, LoadCase(name))
        pairs = dict(zip(kv[0::2], kv[1::2]))
        if "TYPE" in pairs:
            case.type = pairs["TYPE"]
        if "LOADPAT" in pairs:
            case.loadpats.append((pairs["LOADPAT"], float(pairs.get("SF", "nan"))))
        if "ACCEL" in pairs:
            case.rs.append({"accel": pairs["ACCEL"], "func": pairs.get("FUNC", ""), "sf": float(pairs["SF"]), "line": i})
    return cases


def static_case_for_pattern(cases: dict[str, LoadCase], pattern: str) -> str:
    """The one Linear Static case that applies the seismic load pattern alone with SF 1 (the case name need not equal
    the pattern name, e.g. pattern EQX-ULS applied by case EQX). Anything else is an error."""
    found = [c.name for c in cases.values()
             if c.type == "Linear Static" and len(c.loadpats) == 1 and c.loadpats[0] == (pattern, 1.0)]
    if len(found) != 1:
        raise ValueError(f"expected exactly one Linear Static load case applying seismic pattern {pattern!r} alone with "
                         f"SF 1 in the .e2k, found {found}")
    return found[0]

