"""Entry point of ReportCreator.exe (TASKS T16), built by tools/build_exe.py with PyInstaller.

The exe carries Python and the packages of requirements.txt; the tool's own code, config and templates are read
from the repository folder at run time (so a code or config change needs no rebuild). The folder is the first
parent of the exe that holds main.py and config/workbook_inputs.yaml, or the path in repo_root.txt next to the exe.

    ReportCreator.exe                      start the input front end in the browser
    ReportCreator.exe script.py ARGS       run a repository script, like `python script.py ARGS`
    ReportCreator.exe -m module ARGS       run a module, like `python -m module ARGS` (the Word step of the build)
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path


def repo_root() -> Path:
    exe = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
    for folder in exe.parents:
        if (folder / "main.py").is_file() and (folder / "config" / "workbook_inputs.yaml").is_file():
            return folder
    hint = exe.parent / "repo_root.txt"
    if hint.is_file():
        folder = Path(hint.read_text(encoding="utf-8").strip())
        if (folder / "main.py").is_file():
            return folder
    raise SystemExit(f"repository folder not found above {exe.parent} (and no valid repo_root.txt next to the exe)")


def main() -> int:
    root = repo_root()
    sys.path.insert(0, str(root))
    os.chdir(root)
    args = sys.argv[1:]
    if args[:1] == ["-m"] and len(args) > 1:
        sys.argv = [args[1], *args[2:]]
        runpy.run_module(args[1], run_name="__main__", alter_sys=True)
        return 0
    if args and args[0].endswith(".py"):
        script = Path(args[0]) if Path(args[0]).is_absolute() else root / args[0]
        sys.argv = [str(script), *args[1:]]
        sys.path.insert(0, str(script.parent))
        runpy.run_path(str(script), run_name="__main__")
        return 0
    from src.frontend.__main__ import main as frontend
    return frontend(args)


if __name__ == "__main__":
    try:
        code = main()
    except SystemExit as exc:          # scripts end with raise SystemExit(code)
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        if exc.code not in (None, 0) and not isinstance(exc.code, int):
            print(exc.code, file=sys.stderr)
    sys.exit(code)
