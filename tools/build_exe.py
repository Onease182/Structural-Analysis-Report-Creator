"""Build ReportCreator.exe (TASKS T16) with PyInstaller: build/exe/ReportCreator/ReportCreator.exe.

    python -m pip install -r requirements-build.txt
    python tools/build_exe.py [--smoke]

One-folder build (starts in a few seconds; a one-file exe would unpack ~300 MB on every start and on every step it
runs). The exe carries Python and the packages; the repository's own modules are bundled only so that PyInstaller
finds every import they need: at run time tools/exe_launcher.py puts the repository folder first on sys.path, so
the source files there are what runs (verified by --smoke). build/ is never committed.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "exe"
NAME = "ReportCreator"
SKIP_ROOT_SCRIPTS = {"compile_report_images", "generate_structural_report"}   # legacy, not run by main.py


def repo_modules() -> list[str]:
    mods = [p.stem for p in ROOT.glob("*.py") if p.stem not in SKIP_ROOT_SCRIPTS]
    for pkg in ("src", "tools"):
        for p in sorted((ROOT / pkg).rglob("*.py")):
            rel = p.relative_to(ROOT).with_suffix("")
            parts = list(rel.parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            if parts[-1] in ("__main__", "build_exe"):
                continue
            mods.append(".".join(parts))
    return sorted(set(mods))


def build() -> Path:
    import PyInstaller.__main__
    args = [str(ROOT / "tools" / "exe_launcher.py"), "--name", NAME, "--onedir", "--console", "--noconfirm",
            "--distpath", str(OUT), "--workpath", str(OUT / "work"), "--specpath", str(OUT), "--paths", str(ROOT),
            "--collect-submodules", "comtypes", "--collect-submodules", "win32com"]
    for mod in repo_modules():
        args += ["--hidden-import", mod]
    PyInstaller.__main__.run(args)
    folder = OUT / NAME
    (folder / "repo_root.txt").write_text(str(ROOT) + "\n", encoding="utf-8")
    return folder / f"{NAME}.exe"


def smoke(exe: Path) -> None:
    """The exe runs repository source (not a frozen copy), runs a script and a module, and loads the app."""
    code = ("import src.frontend.app as a, main; from src.frontend.app import create_app; "
            "c = create_app().test_client(); print(a.__file__); print(main.__file__); "
            "print(c.get('/').status_code, c.get('/p/sample/inputs/12').status_code)")
    probe = OUT / "smoke_probe.py"
    probe.write_text(code + "\n", encoding="utf-8")
    out = subprocess.run([str(exe), str(probe)], capture_output=True, text=True, timeout=300, cwd=str(ROOT))
    lines = out.stdout.strip().splitlines()
    print(out.stdout, out.stderr[-2000:])
    if out.returncode != 0 or len(lines) < 3 or lines[-1] != "200 200":
        raise SystemExit("smoke test failed")
    for line in lines[:2]:
        if not Path(line).resolve().is_relative_to(ROOT) or "_internal" in line:
            raise SystemExit(f"smoke test failed: {line} is not the repository source")
    out = subprocess.run([str(exe), "main.py", "--help"], capture_output=True, text=True, timeout=300, cwd=str(ROOT))
    if out.returncode != 0 or "--project" not in out.stdout:
        raise SystemExit(f"smoke test failed: main.py --help\n{out.stdout}\n{out.stderr[-2000:]}")
    out = subprocess.run([str(exe), "-m", "src.input_workbook", "read", "--input", "inputs/Project_Input.xlsx"],
                         capture_output=True, text=True, timeout=300, cwd=str(ROOT))
    if "[OK] Read" not in out.stdout:
        raise SystemExit(f"smoke test failed: -m src.input_workbook\n{out.stdout}\n{out.stderr[-2000:]}")
    print("[OK] smoke: repository source, script and -m module runs, app pages 200")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--smoke", action="store_true", help="after the build, run the smoke test")
    p.add_argument("--smoke-only", action="store_true", help="only run the smoke test on an existing build")
    args = p.parse_args()
    exe = OUT / NAME / f"{NAME}.exe"
    if not args.smoke_only:
        shutil.rmtree(OUT / NAME, ignore_errors=True)
        exe = build()
        print(f"[OK] {exe.relative_to(ROOT)}")
    if args.smoke or args.smoke_only:
        smoke(exe)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
