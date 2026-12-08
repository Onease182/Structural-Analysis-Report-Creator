"""Clone the current pushed branch and record an unmodified pytest run."""
from __future__ import annotations

import argparse
import datetime as dt
import subprocess
import tempfile
from pathlib import Path


def run(command: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--branch", default="autonomous-run")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    remote = run(["git", "config", "--get", "remote.origin.url"], root).stdout.strip()
    commit = run(["git", "rev-parse", "HEAD"], root).stdout.strip()
    with tempfile.TemporaryDirectory(prefix="structural-report-fresh-") as tmp:
        clone = Path(tmp) / "repo"
        clone_result = run(["git", "clone", "--branch", args.branch, remote, str(clone)])
        install = run([sys_executable(), "-m", "pip", "install", "-r", "requirements.txt"], clone)
        tests = run([sys_executable(), "-m", "pytest", "-q"], clone)
        output = [
            f"commit: {commit}",
            f"branch: {args.branch}",
            f"date_utc: {dt.datetime.now(dt.timezone.utc).isoformat()}",
            f"remote: {remote}",
            "",
            "## clone\n" + clone_result.stdout,
            "## install\n" + install.stdout,
            "## pytest\n" + tests.stdout,
        ]
    (root / "docs" / "pytest_fresh_clone.txt").write_text("\n".join(output), encoding="utf-8")
    return tests.returncode if tests.returncode else (install.returncode or clone_result.returncode)


def sys_executable() -> str:
    import sys
    return sys.executable


if __name__ == "__main__":
    raise SystemExit(main())
