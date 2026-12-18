"""Clone the pushed branch into a temp folder, install requirements, run pytest, record the raw result.

Writes docs/pytest_fresh_clone.txt with the cloned commit hash, the date, and the raw output.
This is the only source of test evidence (CLAUDE.md section 5). Run it after pushing.

Usage: python tools/record_fresh_clone_pytest.py [--branch autonomous-run]
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(command: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, text=True, encoding="utf-8", errors="replace",
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def _force_remove(func, path, _exc):  # git objects are read-only on Windows
    os.chmod(path, stat.S_IWRITE)
    func(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--branch", default="autonomous-run")
    args = parser.parse_args()

    remote = run(["git", "config", "--get", "remote.origin.url"], ROOT).stdout.strip()
    if not remote:
        raise SystemExit("error: no remote.origin.url configured")
    tmp = Path(tempfile.mkdtemp(prefix="structural-report-fresh-"))
    try:
        clone = tmp / "repo"
        clone_result = run(["git", "clone", "--quiet", "--depth", "1", "--single-branch", "--branch", args.branch, remote, str(clone)])
        if clone_result.returncode != 0:
            raise SystemExit(f"error: clone failed:\n{clone_result.stdout}")
        commit = run(["git", "rev-parse", "HEAD"], clone).stdout.strip()
        install = run([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"], clone)
        tests = run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], clone)
    finally:
        shutil.rmtree(tmp, onexc=_force_remove)

    output = [
        f"commit: {commit}",
        f"branch: {args.branch}",
        f"date_utc: {dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}",
        f"remote: {remote}",
        f"python: {sys.version.splitlines()[0]}",
        f"pip install exit code: {install.returncode}",
        f"pytest exit code: {tests.returncode}",
        "",
        "## pip install output",
        install.stdout.rstrip(),
        "",
        "## pytest output (raw)",
        tests.stdout.rstrip(),
        "",
    ]
    (ROOT / "docs" / "pytest_fresh_clone.txt").write_text("\n".join(output), encoding="utf-8")
    print(f"commit {commit}: pytest exit {tests.returncode}; {tests.stdout.strip().splitlines()[-1]}")
    return 0  # the evidence is recorded either way; the pytest result is in the file


if __name__ == "__main__":
    raise SystemExit(main())
