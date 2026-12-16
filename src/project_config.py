"""Per-project configuration (TASKS T9): projects/<NAME>/config.yaml.

Holds the facts the extraction scripts need before any report exists: the ETABS case names, the ductility and
overstrength factors used to generate the SLS model and to scale ULS deflections, and the reaction cases/combos.
There are no defaults: a missing key is an error naming the file and the key.

Output folders: projects/<NAME>/tables and projects/<NAME>/sls_tables. The committed sample fixtures (tables/,
sls_tables/) are never an extraction target (CLAUDE.md section 5); `guard_output` refuses them.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = ROOT / "projects"
FIXTURE_DIRS = (ROOT / "tables", ROOT / "sls_tables")
REQUIRED = ("cases.uls.X", "cases.uls.Y", "cases.sls.X", "cases.sls.Y", "cases.base_reaction_extra",
            "cases.reaction_combo_keywords", "factors.rmu", "factors.omega_u", "factors.omega_s", "units")
# The extraction scripts set ETABS to kN-m-C and the builder accepts nothing else (TASKS T12, owner 2026-12-16:
# the project config states the units, it cannot change them; code limits stay in config/ for every project).
UNITS = "kN-m-C"


class ProjectConfigError(ValueError):
    pass


@dataclass(frozen=True)
class ProjectConfig:
    name: str
    path: Path
    data: dict[str, Any]

    def get(self, dotted: str) -> Any:
        value: Any = self.data
        for part in dotted.split("."):
            if not isinstance(value, dict) or part not in value:
                raise ProjectConfigError(f"{rel(self.path)}: required key '{dotted}' is missing")
            value = value[part]
        return value

    @property
    def uls_cases(self) -> dict[str, str]:
        return {"X": str(self.get("cases.uls.X")), "Y": str(self.get("cases.uls.Y"))}

    @property
    def sls_cases(self) -> dict[str, str]:
        return {"X": str(self.get("cases.sls.X")), "Y": str(self.get("cases.sls.Y"))}

    @property
    def rmu(self) -> float:
        return float(self.get("factors.rmu"))

    @property
    def omega_u(self) -> float:
        return float(self.get("factors.omega_u"))

    @property
    def omega_s(self) -> float:
        return float(self.get("factors.omega_s"))

    @property
    def project_dir(self) -> Path:
        return PROJECTS / self.name

    @property
    def tables_dir(self) -> Path:
        return guard_output(self.project_dir / "tables")

    @property
    def sls_tables_dir(self) -> Path:
        return guard_output(self.project_dir / "sls_tables")

    @property
    def e2k_dir(self) -> Path:
        return guard_output(self.project_dir / "e2k")

    @property
    def apply_kd(self) -> bool:
        """options.apply_kd: deflection scale factor kd of NBC 105:2025 cl. 6.5 on ESM deflections."""
        return bool(self.get("options.apply_kd"))

    @property
    def building_separation(self) -> Path | None:
        """options.building_separation: neighbour-building input file for the cl. 5.5.2 check (null = none)."""
        value = (self.data.get("options") or {}).get("building_separation")
        return (ROOT / value) if value else None

    def model_e2k(self) -> Path | None:
        """Source ULS .e2k for (re-)extraction, repo-relative in the config (optional key)."""
        value = (self.data.get("model") or {}).get("uls_e2k")
        return (ROOT / value) if value else None


def rel(path: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def guard_output(path: Path) -> Path:
    """Refuse the committed fixture folders as an output target."""
    resolved = Path(path).resolve()
    for fixture in FIXTURE_DIRS:
        if resolved == fixture.resolve() or fixture.resolve() in resolved.parents:
            raise ProjectConfigError(f"refusing to write into the committed fixtures: {rel(resolved)} "
                                     "(extractions go to projects/<NAME>/...)")
    return path


def load(name: str) -> ProjectConfig:
    if not name or any(c in name for c in "\\/:") or name.startswith("."):
        raise ProjectConfigError(f"invalid project name {name!r}")
    path = PROJECTS / name / "config.yaml"
    if not path.exists():
        raise ProjectConfigError(f"project {name!r}: {rel(path)} not found (copy projects/sample/config.yaml and edit it)")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ProjectConfigError(f"{rel(path)}: not a mapping")
    cfg = ProjectConfig(name, path, data)
    for key in REQUIRED:
        value = cfg.get(key)
        if value is None or value == "":
            raise ProjectConfigError(f"{rel(path)}: '{key}' is empty")
    for key in ("factors.rmu", "factors.omega_u", "factors.omega_s"):
        try:
            if float(cfg.get(key)) <= 0:
                raise ValueError
        except (TypeError, ValueError):
            raise ProjectConfigError(f"{rel(path)}: '{key}' must be a positive number, got {cfg.get(key)!r}") from None
    for key in ("cases.base_reaction_extra", "cases.reaction_combo_keywords"):
        if not isinstance(cfg.get(key), list):
            raise ProjectConfigError(f"{rel(path)}: '{key}' must be a list")
    if cfg.get("units") != UNITS:
        raise ProjectConfigError(f"{rel(path)}: 'units' must be {UNITS!r} (the only units the extraction and the "
                                 f"builder support), got {cfg.get('units')!r}")
    if not isinstance(cfg.get("options.apply_kd"), bool):
        raise ProjectConfigError(f"{rel(path)}: 'options.apply_kd' must be true or false")
    sep = cfg.building_separation
    if sep is not None and not sep.exists():
        raise ProjectConfigError(f"{rel(path)}: options.building_separation {rel(sep)} not found")
    if "limits" in data:
        raise ProjectConfigError(f"{rel(path)}: 'limits' is not a project setting; code limits are in config/ "
                                 "(code_limits.yaml, nbc105_drift.yaml) with their clauses")
    return cfg


def check_cli_override(cfg: ProjectConfig | None, flag: str, given: Any, from_config: Any) -> Any:
    """Value of an option that --project also supplies: explicit flags must agree with the project config."""
    if cfg is None:
        if given is None:
            raise ProjectConfigError(f"{flag} is required when --project is not given")
        return given
    if given is not None and str(given) != str(from_config) and not _same_number(given, from_config):
        raise ProjectConfigError(f"{flag}={given!r} disagrees with {rel(cfg.path)} ({from_config!r}); "
                                 "edit the project config instead of overriding it")
    return from_config


def _same_number(a: Any, b: Any) -> bool:
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False
