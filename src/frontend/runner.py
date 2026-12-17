"""Runs one main.py step at a time in a child process and keeps its output (TASKS T16)."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from src import project_config as pc

STEPS = {
    "extract": ["extract", "--no-prompt"],
    "extract_own": ["extract", "--own-etabs"],
    "inputs": ["inputs"],
    "context": ["context"],
    "build": ["build"],
    "qa": ["qa"],
    "all": ["all"],
}


def command(step: str, project: str, force: bool = False) -> list[str]:
    """The child command. In ReportCreator.exe sys.executable is the exe, which runs `script.py` and `-m module`
    arguments like python does (tools/exe_launcher.py)."""
    if step not in STEPS:
        raise ValueError(f"unknown step {step!r}")
    args = STEPS[step] + ["--project", project] + (["--force"] if force else [])
    return [sys.executable, str(pc.ROOT / "main.py"), *args]


@dataclass
class Job:
    project: str
    step: str
    cmd: list[str]
    started: float = field(default_factory=time.time)
    lines: list[str] = field(default_factory=list)
    returncode: int | None = None
    proc: subprocess.Popen | None = None

    @property
    def running(self) -> bool:
        return self.returncode is None

    def as_dict(self) -> dict:
        return {"project": self.project, "step": self.step, "running": self.running, "returncode": self.returncode,
                "seconds": round(time.time() - self.started), "log": "".join(self.lines[-400:])}


class Runner:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.job: Job | None = None

    def start(self, step: str, project: str, force: bool = False) -> Job:
        with self._lock:
            if self.job is not None and self.job.running:
                raise RuntimeError(f"'{self.job.step}' of {self.job.project} is still running")
            job = Job(project, step, command(step, project, force))
            env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
            job.proc = subprocess.Popen(job.cmd, cwd=str(pc.ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, env=env, text=True, encoding="utf-8",
                                        errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.job = job
        threading.Thread(target=self._pump, args=(job,), daemon=True).start()
        return job

    @staticmethod
    def _pump(job: Job) -> None:
        assert job.proc is not None and job.proc.stdout is not None
        for line in job.proc.stdout:
            job.lines.append(line)
        code = job.proc.wait()
        # the log is written before the job is marked finished: whoever sees it finished finds the log
        log = pc.ROOT / "build" / job.project / "frontend_last_run.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(f"$ {' '.join(Path(job.cmd[0]).name if i == 0 else a for i, a in enumerate(job.cmd))}\n"
                       + "".join(job.lines) + f"\n[exit {code}]\n", encoding="utf-8")
        job.returncode = code

    def wait(self, timeout: float = 600) -> Job | None:
        end = time.time() + timeout
        while self.job is not None and self.job.running and time.time() < end:
            time.sleep(0.1)
        return self.job
