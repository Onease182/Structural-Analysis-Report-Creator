#!/usr/bin/env python3
"""Generate the SLS ETABS .e2k text model from the ULS .e2k (NBC 105:2025).

What changes between the ULS and SLS models (verified against
Chatra_bdr_ULS.e2k / Chatra_bdr_SLS.e2k):

1. Cracked-section stiffness modifiers (I2MOD / I3MOD) on frame sections.
     ULS (Table 3-1): beams 0.35, columns 0.70
     SLS            : beams 0.70, columns 0.90
2. Seismic load patterns / load cases / combos:  EQX-ULS -> EQX-SLS, EQY-ULS -> EQY-SLS
3. SHEARCOEFF of the user-coefficient seismic patterns.
     ULS: Cd = C(T) / (Rmu * Omega_u)
     SLS: Cd = 0.20 * C(T) / Omega_s
   so   Cd_SLS = Cd_ULS * 0.20 * Rmu * Omega_u / Omega_s
   (RC moment frame: 0.1458 * 0.20 * 4 * 1.5 / 1.25 = 0.13997, ETABS file has 0.14)

Rounded ULS coefficient: the SHEARCOEFF stored in the ULS .e2k is often rounded DOWN to 3 decimals
(e.g. exact Z*I*Ch/(Rmu*Omega_u) = 1.0/6 = 0.16667 is stored as 0.166). Deriving the SLS value from that
rounded number gives a wrong SLS coefficient (0.1594 instead of 0.16). Give the exact value instead:
    --ct 1.0         elastic design coefficient C(T) = Z*I*Ch(T) used for the ULS model (preferred)
    --cd-uls 0.16667 exact ULS base-shear coefficient C(T)/(Rmu*Omega_u)
The SLS coefficient is then Cs*C(T)/Omega_s from the exact value, and the .e2k value is only checked for
consistency (it must equal the exact value rounded down to 3 decimals, +-0.001, else the run stops).
Without either option the e2k value is used and a WARNING gives the range the SLS value can lie in.

Nothing is guessed: a section that cannot be classified as beam or column or a
missing pattern stops the run (exit 2) unless --force is given. A modifier that is
not the standard ULS value (e.g. 0.0001 on a hidden beam) is kept unchanged and
reported; use --strict to stop on it instead. Line endings (CRLF) are preserved.

Usage:
    python make_sls_e2k.py                      # newest non-SLS *.e2k in e2k_models\\ -> e2k_models\\<name>_SLS.e2k
    python make_sls_e2k.py --uls model_ULS.e2k --out model_SLS.e2k
    python make_sls_e2k.py --compare Chatra_bdr_SLS.e2k   # diff against an existing SLS file
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import yaml  # noqa: E402

from src import project_config as pc  # noqa: E402

STIFFNESS = HERE / "config" / "effective_stiffness.yaml"
SPECTRUM = HERE / "config" / "nbc105_spectrum.yaml"


def name_rx(name: str) -> re.Pattern:
    """Quoted-name matcher tolerant of spaces around dashes and of letter case:
    "EQY-ULS" also matches "EQY - ULS", "eqy -uls", ..."""
    parts = [re.escape(p) for p in re.split(r"\s*-\s*", name.strip())]
    return re.compile(r'"' + r"\s*-\s*".join(parts) + r'"', re.I)


def find_latest_e2k(folder: Path) -> Path | None:
    files = sorted(folder.glob("*.e2k"), key=lambda p: p.stat().st_mtime, reverse=True)
    files = [f for f in files if "SLS" not in f.stem.upper()]
    return files[0] if files else None


def classify_sections(lines: list[str]) -> dict[str, str]:
    """Section name -> 'Beam' | 'Column' from the $ CONCRETE SECTIONS block."""
    out: dict[str, str] = {}
    in_block = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("$"):
            in_block = s.upper().startswith("$ CONCRETE SECTIONS")
            continue
        if in_block and s.startswith("CONCRETESECTION"):
            m = re.match(r'CONCRETESECTION\s+"([^"]+)"', s)
            t = re.search(r'\bTYPE\s+"([^"]+)"', s)
            if m and t:
                out[m.group(1)] = t.group(1).title()
    return out


def decimals_of(token: str) -> int:
    return len(token.split(".")[1]) if "." in token else 0


def exact_cd_uls(args: argparse.Namespace) -> tuple[float | None, str]:
    """Exact (unrounded) ULS coefficient from --cd-uls or --ct, else (None, '')."""
    if getattr(args, "cd_uls", None) is not None:
        return float(args.cd_uls), "--cd-uls"
    if getattr(args, "ct", None) is not None:
        return float(args.ct) / (args.rmu * args.omega_u), "--ct"
    return None, ""


def rounded_value_hint(cd_uls: float, args: argparse.Namespace) -> list[str]:
    """Where the SLS value lies if the e2k number was rounded down to 3 decimals, plus candidate inputs.
    Candidates are SUGGESTIONS only (constant spectrum branch Ch = 2.5); nothing is applied."""
    lo, hi = cd_uls, cd_uls + 0.001
    k = args.cs_factor * args.rmu * args.omega_u / args.omega_s
    out = [f"true ULS coefficient lies in [{lo:.4f}, {hi:.4f}) -> SLS coefficient lies in "
           f"[{lo * k:.5f}, {hi * k:.5f}); the rounded value gives {cd_uls * k:.5f}"]
    cands = []
    for zi in range(10, 61, 5):
        z = zi / 100
        for imp in (1.0, 1.25, 1.5):
            ct = z * imp * 2.5
            ex = ct / (args.rmu * args.omega_u)
            if abs(math.floor(ex * 1000 + 1e-9) / 1000 - cd_uls) < 1e-9:
                cands.append(f"Z={z:g}, I={imp:g}, Ch=2.5 -> C(T)={ct:g}, ULS {ex:.5f}, SLS {ex * k:.5f}")
    if cands:
        out.append("possible exact inputs (verify against your report, then pass --ct): " + "; ".join(cands))
    return out


def convert(text: str, args: argparse.Namespace) -> tuple[str, list[str], list[str]]:
    """Return (new_text, change_log, problems)."""
    lines = text.split("\n")  # keeps '\r' on each line, so CRLF survives
    log: list[str] = []
    problems: list[str] = []
    kinds = classify_sections(lines)
    ratio = args.cs_factor * args.rmu * args.omega_u / args.omega_s

    cases = [(args.uls_x, args.sls_x), (args.uls_y, args.sls_y)]
    section = ""
    seen_pat = {c[0]: False for c in cases}
    rx = [(name_rx(u), u, s) for u, s in cases]
    out: list[str] = []
    warned: set[str] = set()

    for ln in lines:
        s = ln.strip()
        if s.startswith("$"):
            section = s.upper()
            out.append(ln)
            continue
        new = ln

        # 1. stiffness modifiers
        if section.startswith("$ FRAME SECTIONS") and "I2MOD" in s:
            m = re.match(r'FRAMESECTION\s+"([^"]+)"', s)
            name = m.group(1) if m else ""
            kind = kinds.get(name)
            if kind not in ("Beam", "Column"):
                problems.append(f"cannot classify frame section '{name}' as Beam/Column "
                                f"(found: {kind!r}); no modifier written")
            else:
                exp = args.col_uls if kind == "Column" else args.beam_uls
                tgt = args.col_sls if kind == "Column" else args.beam_sls
                cur = re.search(r"I2MOD\s+([\d.]+)", s)
                if cur and abs(float(cur.group(1)) - exp) > 1e-9:
                    # Non-standard modifier (e.g. 0.0001 on a hidden / load-transfer beam).
                    # Keep it exactly as modelled and say so; --strict stops instead.
                    msg = (f"'{name}' ({kind}) has I2MOD {cur.group(1)} in the ULS model, "
                           f"not the standard {exp:g}")
                    if args.strict:
                        problems.append(msg)
                    else:
                        log.append(f"modifier  {name} ({kind}): {cur.group(1)} KEPT UNCHANGED - "
                                   f"not the standard ULS {exp:g}, assumed intentional")
                else:
                    new = re.sub(r"(I[23]MOD\s+)[\d.]+", lambda mm: f"{mm.group(1)}{tgt:g}", ln)
                    log.append(f"modifier  {name} ({kind}): {exp:g} -> {tgt:g}")

        # 2. seismic patterns, load cases, combos
        for pat, uls, sls in rx:
            if pat.search(new):
                if section.startswith("$ LOAD PATTERNS") and s.startswith("LOADPATTERN"):
                    seen_pat[uls] = True
                new = pat.sub(f'"{sls}"', new)

        # 3. base-shear coefficient
        if s.startswith("SEISMIC") and "SHEARCOEFF" in s:
            if any(f'"{sls}"' in new for _, sls in cases):
                m = re.search(r"SHEARCOEFF\s+([\d.]+)", new)
                if m:
                    cd_uls = float(m.group(1))
                    exact, src = exact_cd_uls(args)
                    if exact is not None:
                        # the e2k value must be the exact value rounded down to <= 3 decimals
                        if abs(cd_uls - exact) > 0.001 + 1e-9:
                            problems.append(f"ULS SHEARCOEFF {cd_uls:g} in the model does not match the exact value "
                                            f"{exact:.5f} from {src}; check Rmu, Omega_u and C(T)")
                        base = exact
                    else:
                        base = cd_uls
                        if decimals_of(m.group(1)) <= 3 and "rounded" not in warned:
                            warned.add("rounded")
                            log.append(f"WARNING ULS SHEARCOEFF {m.group(1)} has only {decimals_of(m.group(1))} decimals, "
                                       f"so it is probably rounded down; SLS coefficient derived from it is inexact. "
                                       f"Pass --ct (or --cd-uls) with the exact value.")
                            for h in rounded_value_hint(cd_uls, args):
                                log.append(f"WARNING   {h}")
                    cd_sls = round(base * ratio, args.decimals)
                    new = new.replace(m.group(0), f"SHEARCOEFF {cd_sls:g}")
                    log.append(f"SHEARCOEFF {cd_uls:g} -> {cd_sls:g}  (x{ratio:.4f}, ULS base "
                               f"{base:.5f} from {src or 'e2k value'})")
        out.append(new)

    for uls, ok in seen_pat.items():
        if not ok:
            problems.append(f"load pattern '{uls}' not found in the ULS model")
    # every seismic name must now be an SLS name (catches e.g. a load case spelled differently)
    body = "\n".join(out)
    leftover = sorted({m.group(0) for m in re.finditer(r'"[^"\n]*ULS[^"\n]*"', body, re.I)
                       if re.search(r"EQ|SEISMIC|SPEC", m.group(0), re.I)})
    if leftover:
        problems.append(f"ULS-named seismic items left in the SLS model: {leftover}")
    for _, uls, sls in rx:
        if not re.search(r'LOADCASE\s+"' + re.escape(sls) + '"', body):
            problems.append(f"load case '{sls}' is not defined in the SLS model")
    return body, log, problems


def resolve_settings(a: argparse.Namespace) -> argparse.Namespace:
    """Fill case names and factors from the project config and the config files (explicit flags must agree)."""
    proj = pc.load(a.project)
    stiff = yaml.safe_load(STIFFNESS.read_text(encoding="utf-8"))
    spectrum = yaml.safe_load(SPECTRUM.read_text(encoding="utf-8"))
    o = pc.check_cli_override
    a.uls_x, a.uls_y = o(proj, "--uls-x", a.uls_x, proj.uls_cases["X"]), o(proj, "--uls-y", a.uls_y, proj.uls_cases["Y"])
    a.sls_x, a.sls_y = o(proj, "--sls-x", a.sls_x, proj.sls_cases["X"]), o(proj, "--sls-y", a.sls_y, proj.sls_cases["Y"])
    a.rmu = float(o(proj, "--rmu", a.rmu, proj.rmu))
    a.omega_u = float(o(proj, "--omega-u", a.omega_u, proj.omega_u))
    a.omega_s = float(o(proj, "--omega-s", a.omega_s, proj.omega_s))
    a.beam_uls = float(o(proj, "--beam-uls", a.beam_uls, stiff["uls"]["beam"]))
    a.col_uls = float(o(proj, "--col-uls", a.col_uls, stiff["uls"]["column"]))
    a.beam_sls = float(o(proj, "--beam-sls", a.beam_sls, stiff["sls"]["beam"]))
    a.col_sls = float(o(proj, "--col-sls", a.col_sls, stiff["sls"]["column"]))
    a.cs_factor = float(o(proj, "--cs-factor", a.cs_factor, spectrum["sls_factor"]))
    a.uls_dir = a.uls_dir or str(proj.e2k_dir)
    a.sls_dir = a.sls_dir or str(proj.e2k_dir)
    if not a.uls and proj.model_e2k() is not None:
        a.uls = str(proj.model_e2k())
    if a.out:
        pc.guard_output(Path(a.out))
    return a


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project", required=True,
                   help="reads projects/NAME/config.yaml (case names, Rmu, Omega_u, Omega_s); default folders projects/NAME/e2k")
    p.add_argument("--uls", help="ULS .e2k (default: model.uls_e2k of the project config, else newest non-SLS .e2k in --uls-dir)")
    p.add_argument("--uls-dir", default=None, help="default: projects/NAME/e2k")
    p.add_argument("--out", help="output SLS .e2k (default: <sls-dir>/<stem>_SLS.e2k)")
    p.add_argument("--sls-dir", default=None, help="where the generated *_SLS.e2k is written (default: projects/NAME/e2k)")
    # the options below repeat the project config / config files; given explicitly they must agree with them
    p.add_argument("--uls-x", default=None); p.add_argument("--uls-y", default=None)
    p.add_argument("--sls-x", default=None); p.add_argument("--sls-y", default=None)
    p.add_argument("--beam-uls", type=float, default=None); p.add_argument("--col-uls", type=float, default=None)
    p.add_argument("--beam-sls", type=float, default=None); p.add_argument("--col-sls", type=float, default=None)
    p.add_argument("--rmu", type=float, default=None, help="ductility factor (Table 5-2)")
    p.add_argument("--omega-u", type=float, default=None, help="ULS overstrength")
    p.add_argument("--omega-s", type=float, default=None, help="SLS overstrength")
    p.add_argument("--cs-factor", type=float, default=None, help="SLS spectrum factor Cs = f*C (config/nbc105_spectrum.yaml)")
    p.add_argument("--ct", type=float, default=None,
                   help="exact elastic design coefficient C(T)=Z*I*Ch(T) of the ULS model (use when the e2k SHEARCOEFF is rounded)")
    p.add_argument("--cd-uls", type=float, default=None, dest="cd_uls",
                   help="exact unrounded ULS base-shear coefficient C(T)/(Rmu*Omega_u); alternative to --ct")
    p.add_argument("--decimals", type=int, default=4)
    p.add_argument("--compare", help="existing SLS .e2k to diff the result against")
    p.add_argument("--strict", action="store_true",
                   help="stop if any ULS modifier is not the standard value (default: keep it and report)")
    p.add_argument("--force", action="store_true", help="write the file even if problems were found")
    a = resolve_settings(p.parse_args(argv))

    uls = Path(a.uls) if a.uls else find_latest_e2k(Path(a.uls_dir))
    if not uls or not uls.exists():
        print(f"[ERROR] No ULS .e2k found (looked in {a.uls_dir}). Use --uls.")
        return 1
    out = Path(a.out) if a.out else Path(a.sls_dir) / (re.sub(r"(?i)_?uls", "", uls.stem) + "_SLS.e2k")

    raw = uls.read_bytes().decode("utf-8", errors="replace")
    new, log, problems = convert(raw, a)

    print(f"[SLS-E2K] source : {uls}")
    for l in log:
        print(f"[SLS-E2K]   {l}")
    for pr in problems:
        print(f"[SLS-E2K] PROBLEM: {pr}")
    if problems and not a.force:
        print("[SLS-E2K] Stopped. Resolve the problems above or re-run with --force.")
        return 2

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(new.encode("utf-8"))
    print(f"[SLS-E2K] written: {out}")

    if a.compare:
        import difflib
        ref = Path(a.compare).read_bytes().decode("utf-8", errors="replace").split("\n")
        mine = new.split("\n")
        skip = lambda l: l.startswith("$ File") or l.startswith("ETABS ") or l.strip() in ("", "$ SECTION DESIGNER SECTIONS")
        d = [l for l in difflib.unified_diff([x for x in ref if not skip(x)],
                                             [x for x in mine if not skip(x)], lineterm="", n=0)
             if not l.startswith(("---", "+++", "@@"))]
        print(f"[SLS-E2K] differences vs {a.compare} (headers/log lines ignored): {len(d)}")
        for l in d[:20]:
            print("   ", l.rstrip())
        return 0 if not d else 3
    print("[SLS-E2K] Open this file in ETABS (File > Open), run analysis, save the .EDB, "
          "then run etabs_extract_sls_drifts.py.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
