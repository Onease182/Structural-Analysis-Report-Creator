#!/usr/bin/env python3
"""Build a report context from ETABS, E2K and engineer-supplied workbook data.

All engineering constants are read from configuration. Missing source data is
reported as UNRESOLVED; the builder never substitutes an engineering default.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Iterable

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
MAPPING = ROOT / "config" / "mapping.yaml"
FORMATS = ROOT / "config" / "formats.yaml"
SEISMIC_FORMULAS = ROOT / "config" / "seismic_formulas.yaml"
SPECTRUM = ROOT / "config" / "nbc105_spectrum.yaml"
REGISTRY = ROOT / "config" / "placeholder_registry.yaml"
CODE_LIMITS = ROOT / "config" / "code_limits.yaml"
DEFERRED = ROOT / "config" / "deferred.yaml"
STATEMENTS = ROOT / "config" / "irregularity_statements.yaml"
SEPARATION_EXAMPLE = ROOT / "inputs" / "building_separation.example.yaml"

from src.engineering_checks import OutOfScopeError, mass_irregularity, scope_guard, soft_storey  # noqa: E402
import nbc105_drift  # noqa: E402  owner-approved drift/torsion/separation logic (D16)
from src import e2k_cases, mrsm  # noqa: E402  load cases by name; TASKS T17a cl. 7.5 scale factor

# Markers written into the context (TASKS T1). A key without a value is UNRESOLVED (its reason is in
# ContextBuilder.key_reasons); foundation keys are DEFERRED (D18); user image slots without a file are MISSING.
UNRESOLVED_VALUE = "UNRESOLVED"
DEFERRED_MARKER_PREFIX = "[[DEFERRED"
DEFERRED_MARKER = "[[DEFERRED: foundation]]"
IMAGE_MISSING_PREFIX = "[[MISSING:"
# ETABS eUnits value 6 = kN_m_C: masses in kN-s2/m (tonne), lengths in m, forces in kN.
ETABS_UNITS_KN_M_C = 6

# Keys whose computation belongs to a later task: the UNRESOLVED reason names that task.
PENDING_TASKS = (
    ("table.seismic.design_parameters", "an owner decision: the column schema of sample Table 12 needs owner review "
                                        "(registry condition); the template prints Table 12 through the individual seismic.* keys"),
    ("analysis.foundation_reaction_combination", "an owner decision: the sample's foundation-reaction caption is replaced by "
                                                 "the reaction table table.t7.support_reactions, one group per extracted "
                                                 "combination (owner decision T7)"),
    ("figure.", "user-supplied image slot (TASKS T7, rule D12, config/figure_slots.yaml)"),
)
PENDING_DEFAULT = "TASKS T4 (engineering rules and remaining computable keys, 4h)"


def load_deferred(path: Path = DEFERRED) -> dict[str, dict[str, Any]]:
    """Deferred (foundation, D18) template keys -> {reason}. Missing file = nothing deferred."""
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return dict(data.get("deferred") or {})

try:
    from validate_extraction import EXPECTED_COLUMNS, load_csvs, validate_tables
except ImportError:  # pragma: no cover - direct execution from another cwd
    try:
        from validate_extraction import EXPECTED_COLUMNS, load_csvs, validate_tables
    except ImportError:
        EXPECTED_COLUMNS, load_csvs, validate_tables = {}, None, None

try:
    from generate_sls_drift_report import (DEFAULT_BEAM_LADDER, DEFAULT_COLUMN_LADDER,
                                           build_stories, evaluate, tidy_joint_drifts,
                                           tidy_story_drifts, select_ladder_area)
except ImportError:  # pragma: no cover
    try:
        from generate_sls_drift_report import (DEFAULT_BEAM_LADDER, DEFAULT_COLUMN_LADDER,
                                               build_stories, evaluate, tidy_joint_drifts,
                                               tidy_story_drifts, select_ladder_area)
    except ImportError:
        DEFAULT_BEAM_LADDER = DEFAULT_COLUMN_LADDER = None
        build_stories = evaluate = tidy_joint_drifts = tidy_story_drifts = select_ladder_area = None


class ContextBuilder:
    """Build context.json and its evidence files from project inputs."""

    def __init__(self, apply_kd: bool = False, separation_input: str | Path | None = None) -> None:
        # kd (NBC 105:2025 cl. 6.5, Table 6-1) is optional and off by default; it scales ESM deflections only.
        self.apply_kd = bool(apply_kd)
        # Neighbour-building input for the cl. 5.5.2 separation check (engineer-supplied; never the example file).
        self.separation_input = Path(separation_input) if separation_input else None
        self.qa_blocking: list[str] = []
        self.ctx: dict[str, Any] = {}
        self.sources: dict[str, str] = {}
        self.source_details: dict[str, dict[str, Any]] = {}
        self.conflicts: list[str] = []
        self.unresolved: list[str] = []
        self.config = self._load_yaml(FORMATS)
        self.mapping = self._load_yaml(MAPPING)
        self.formulas = self._load_yaml(SEISMIC_FORMULAS)
        self.spectrum = self._load_yaml(SPECTRUM) if SPECTRUM.exists() else {}
        self.code_limits = self._load_yaml(CODE_LIMITS)
        self.drift_cfg = nbc105_drift.load_config()
        self.figure_slots = self._load_yaml(ROOT / "config" / "figure_slots.yaml")   # T7 tables and slots
        self.statements = self._load_yaml(STATEMENTS)
        self._csv_rows: dict[str, list[dict[str, Any]]] = {}
        self._tables_dir: Path | None = None
        self._e2k_data: dict[str, Any] = {}
        self._e2k_text = ""
        self._sls_e2k_data: dict[str, Any] = {}
        self.deferred = load_deferred()
        self.deferred_ignored: list[str] = []
        self.key_reasons: dict[str, str] = {}
        self._excel_missing: dict[str, str] = {}

    @staticmethod
    def _load_yaml(path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        with path.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    @staticmethod
    def _repo_path(path: Path) -> str:
        try:
            return str(path.resolve().relative_to(ROOT))
        except ValueError:
            return str(path)

    def _limit(self, key: str) -> float:
        """Numeric limit `codes.limits.<key>` from config/code_limits.yaml (a `from:` entry is read from the file it
        names, e.g. config/nbc105_drift.yaml). A missing limit is an error, never a default."""
        spec = (self.code_limits.get("limits") or {}).get(f"codes.limits.{key}")
        if spec is None:
            raise KeyError(f"config/code_limits.yaml has no codes.limits.{key}")
        value = self._limit_value(spec)
        if value is None:
            raise KeyError(f"config/code_limits.yaml codes.limits.{key}: value not found ({spec})")
        return float(value)

    def _limit_value(self, spec: dict[str, Any]) -> Any:
        """Value of a code_limits.yaml entry. `from: nbc105_drift.yaml#...` reads the drift configuration already loaded
        by nbc105_drift.load_config (one source for builder, module and tests)."""
        if "from" not in spec:
            return spec.get("value")
        file, _, path = str(spec["from"]).partition("#")
        value: Any = self.drift_cfg if file == "nbc105_drift.yaml" else self._load_yaml(ROOT / "config" / file)
        for part in path.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        return value

    def _rmu(self) -> float | None:
        value = self._get("seismic.response_modification_factor_rmu")
        return None if value is None else float(value)

    def _seismic_case(self, direction: str) -> str | None:
        """ULS seismic case of a direction (from the ULS .e2k load patterns, never a hard-coded name)."""
        pat = self._seismic_patterns().get(direction.upper(), {})
        return pat.get("case")

    def _sls_case(self, direction: str) -> str | None:
        pat = self._seismic_patterns(self._sls_e2k_data).get(direction.upper(), {}) if self._sls_e2k_data else {}
        return pat.get("case")

    def _unresolved(self, message: str) -> None:
        if message not in self.unresolved:
            self.unresolved.append(f"UNRESOLVED: {message}")

    @staticmethod
    def _source_rank(source: str) -> int:
        source = source.lower()
        if "api" in source:
            return 4
        if "etabs_csv" in source:
            return 3
        if "e2k" in source:
            return 2
        if "excel" in source:
            return 1
        return 0

    def _set(self, key: str, value: Any, source: str, source_column: str | None = None,
             source_filter: str | None = None) -> None:
        if value is None or (isinstance(value, str) and not value.strip()):
            self._unresolved(f"{key}: source {source} supplied no value")
            return
        if key in self.deferred:
            self.deferred_ignored.append(f"{key}: value from {source} ignored, this foundation item stays halted (D8/D18)")
            return
        if self._raw_get(key) == UNRESOLVED_VALUE:
            self.key_reasons.pop(key, None)
            self.sources.pop(key, None)
        old_source = self.sources.get(key)
        if old_source and not self._same_value(self._get(key), value):
            if self._source_rank(source) == self._source_rank(old_source):
                self.conflicts.append(f"{key}: equal-priority conflict between {old_source}={self._get(key)!r} and {source}={value!r}; existing value retained")
            else:
                self.conflicts.append(f"{key}: conflict between {old_source}={self._get(key)!r} and {source}={value!r}; higher-priority source retained")
            if self._source_rank(source) <= self._source_rank(old_source):
                return
        parts = key.split(".")
        d = self.ctx
        for p in parts[:-1]:
            d = d.setdefault(p, {})
        d[parts[-1]] = value
        self.sources[key] = source
        source_file = (source.split(":", 1)[1] if ":" in source else source).strip()
        if source_file.startswith("/"):
            source_file = self._repo_path(Path(source_file))
        self.source_details[key] = {"source": source, "file": source_file,
                                    "column": source_column or key.rsplit(".", 1)[-1],
                                    "filter": source_filter or "not specified"}

    @staticmethod
    def _same_value(a: Any, b: Any) -> bool:
        """Equal values, comparing numbers numerically ('0.1458' from a formatted computation equals 0.1458)."""
        if a == b:
            return True
        try:
            return float(a) == float(b)
        except (TypeError, ValueError):
            return False

    def _put(self, key: str, value: Any) -> None:
        parts = key.split(".")
        d = self.ctx
        for p in parts[:-1]:
            d = d.setdefault(p, {})
        d[parts[-1]] = value

    def _unresolve_key(self, key: str, reason: str) -> None:
        """Mark a key UNRESOLVED with its reason (never a guessed value)."""
        if self._raw_get(key) not in (None, UNRESOLVED_VALUE) or key in self.key_reasons:
            return
        self._put(key, UNRESOLVED_VALUE)
        self.key_reasons[key] = reason
        self.source_details[key] = {"source": "unresolved", "file": "", "column": "", "filter": reason}
        self._unresolved(f"{key}: {reason}")

    def unresolved_reasons(self) -> dict[str, str]:
        """key -> reason for every UNRESOLVED key and every missing user image slot."""
        return dict(self.key_reasons)

    def _raw_get(self, key: str, default: Any = None) -> Any:
        value: Any = self.ctx
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return value

    def _get(self, key: str, default: Any = None) -> Any:
        """Value of a key for computation: an UNRESOLVED marker counts as no value."""
        value = self._raw_get(key, default)
        return default if value == UNRESOLVED_VALUE else value

    def _fmt(self, key: str, value: float) -> Any:
        fmt = self.config.get("formats", {}).get(key, {})
        if fmt.get("spec"):
            return format(value, fmt["spec"])
        decimals = fmt.get("decimals")
        return f"{value:.{decimals}f}" if decimals is not None else value

    @staticmethod
    def _number(row: dict[str, Any], *names: str) -> float | None:
        for name in names:
            if name in row and str(row[name]).strip() != "":
                try:
                    value = float(str(row[name]).replace(",", "").replace("%", "").strip())
                    if math.isfinite(value):
                        return value
                except (TypeError, ValueError):
                    pass
        return None

    @staticmethod
    def _value(row: dict[str, Any], *names: str) -> Any:
        for name in names:
            if name in row and str(row[name]).strip() != "":
                return row[name]
        return None

    def build(self, tables_dir: str | Path, sls_tables_dir: str | Path,
              e2k_path: str | Path, input_xlsx: str | Path,
              output_dir: str | Path, sls_e2k_path: str | Path | None = None) -> dict[str, Any]:
        self._images_dir = Path(input_xlsx).parent / "images"
        self._read_excel(Path(input_xlsx))
        self._read_sls_e2k(Path(sls_tables_dir), Path(sls_e2k_path) if sls_e2k_path else None)
        if Path(e2k_path).exists():
            self._read_e2k(Path(e2k_path))
        else:
            self._unresolved(f".e2k file not found: {e2k_path}")
        if Path(tables_dir).exists():
            self._tables_dir = Path(tables_dir)
            self._read_etabs_tables(Path(tables_dir))
        else:
            self._unresolved(f"ETABS tables directory not found: {tables_dir}")
        if Path(sls_tables_dir).exists():
            self._read_sls_tables(Path(sls_tables_dir))
        else:
            self._unresolved(f"SLS tables directory not found: {sls_tables_dir}")
        self._compute()
        self._ensure_registry_coverage()
        self._write_outputs(Path(output_dir))
        return self.ctx

    def _read_excel(self, path: Path) -> None:
        if not path.exists():
            self._unresolved(f"input workbook not found: {self._repo_path(path)}")
            return
        from src.input_workbook import InputWorkbook, sheet_fields, table_sheets
        data, problems = InputWorkbook().read(path)  # a corrupt workbook raises: no silent fallback
        self._excel_inputs = data
        sheet_of = {f["key"]: name for name, fields in sheet_fields().items() for f in fields}
        sheet_of.update({spec["key"]: name for name, spec in table_sheets().items()})
        src = f"excel:{self._repo_path(path)}"
        for key, value in data.items():
            if isinstance(value, dict):
                for sub, item in value.items():
                    full = f"{key}.{sub}"
                    self._set(full, item, src, full, f"sheet '{sheet_of.get(full, '?')}', row with key {full}")
            else:
                self._set(key, value, src, key, f"sheet '{sheet_of.get(key, '?')}', row with key {key}")
        for item in problems:
            self._excel_missing[item["key"]] = (f"workbook {self._repo_path(path)} sheet '{item['sheet']}' row "
                                                f"{item['row']}: {item.get('reason') or 'empty'}")
            self._unresolved(f"Excel input: {item['sheet']} row {item['row']} key {item['key']}: {item.get('reason') or 'empty'}")

    def _derive_from_inputs(self) -> None:
        """Values derived from workbook inputs plus config/ETABS geometry (TASKS T2)."""
        # Importance factor I from the importance class (config/nbc105_importance.yaml).
        cls = self._get("seismic.structural_type")
        table = self._load_yaml(ROOT / "config" / "nbc105_importance.yaml").get("classes") or {}
        if cls is not None:
            entry = table.get(str(cls))
            if entry is None:
                self._unresolve_key("seismic.importance_factor_i",
                                    f"importance class {cls!r} has no factor in config/nbc105_importance.yaml")
            else:
                self._set("seismic.importance_factor_i", float(entry["value"]), "config:config/nbc105_importance.yaml",
                          f"classes.{cls}.value", str(entry.get("source", "")))
        thickness = self._get("staircase.waist_slab_thickness_mm")
        if thickness is not None:
            self._set("table.elements.stair_desc", f"{float(thickness):g} mm", "computed: workbook staircase.waist_slab_thickness_mm", "staircase.waist_slab_thickness_mm", "value in mm + ' mm'")
        # Load-assessment table (template T6): workbook inputs + storey height + depth of the named beam section.
        from src.input_workbook import load_assessment
        storey = self._get("building.story_height_m")
        section = self._get("loads.wall_beam_section")
        depth = None
        if section is not None:
            rows = [r for r in self._csv_rows.get("22b_Frame_Sect_Rect.csv", []) if r.get("Name") == section]
            if len(rows) == 1 and self._number(rows[0], "t3") is not None:
                depth = self._number(rows[0], "t3")
            else:
                self.conflicts.append(f"loads.wall_beam_section {section!r}: not exactly one row with t3 in "
                                      "tables/22b_Frame_Sect_Rect.csv; beam depth UNRESOLVED in the load table")
        values = load_assessment(getattr(self, "_excel_inputs", {}), float(storey) if storey is not None else None, depth)
        self._set("table.loads.load_assessment", values,
                  "computed: src/input_workbook.py load_assessment + config/load_assessment.yaml",
                  "workbook loads.*/staircase.*, building.story_height_m, 22b_Frame_Sect_Rect.csv t3",
                  f"beam section {section!r}")

    def _read_sls_e2k(self, sls_dir: Path, path: Path | None) -> None:
        """SLS .e2k (for the SLS case names only): the given file, else the single .e2k in the SLS tables folder."""
        if path is None:
            found = sorted(sls_dir.glob("*.e2k")) if sls_dir.exists() else []
            if len(found) != 1:
                self._unresolved(f"SLS .e2k: expected exactly one .e2k in {self._repo_path(sls_dir)}, found "
                                 f"{[p.name for p in found]}; SLS case names unknown")
                return
            path = found[0]
        from src.e2k_parser import E2KParser
        self._sls_e2k_data = E2KParser().parse_file(path)
        self._sls_e2k_data["_load_cases"] = e2k_cases.load_cases(path.read_text(encoding="utf-8", errors="replace"))

    def _read_e2k(self, path: Path) -> None:
        try:
            from src.e2k_parser import E2KParser
            data = E2KParser().parse_file(path)
            self._e2k_data = data
            seismic_text = path.read_text(encoding="utf-8", errors="replace")
            data["_load_cases"] = e2k_cases.load_cases(seismic_text)
            self._e2k_text = seismic_text
            program = re.search(r'^\s*PROGRAM\s+"([^"]+)"\s+VERSION\s+"([^"]+)"', seismic_text, re.M)
            if program:
                name, version = program.groups()
                self._set("analysis.etabs_version", f"{name} {version}", f"e2k:{self._repo_path(path)}", "PROGRAM/VERSION", "$ PROGRAM INFORMATION")
                self._set("foundation.modeling_software", name, f"e2k:{self._repo_path(path)}", "PROGRAM", "$ PROGRAM INFORMATION")
                if name.upper() != "ETABS" or not version.startswith("19."):
                    self.conflicts.append(f"WARNING: {self._repo_path(path)} was written by {name} {version}; only ETABS 19.x is supported (D19)")
            else:
                self._unresolved(f"{self._repo_path(path)}: no PROGRAM/VERSION line in $ PROGRAM INFORMATION")
            for direction, pat in self._seismic_patterns(data).items():
                if "error" in pat:
                    self._unresolved(f"{self._repo_path(path)}: {pat['error']}")
                    continue
                where = f'LOADPATTERN "{pat["case"]}" (DIR starting {direction})'
                d = direction.lower()
                if pat["ecc"] is not None:
                    self._set(f"seismic.eq{d}_eccentricity", pat["ecc"], f"e2k:{self._repo_path(path)}", "ECC", where)
                self._set(f"seismic.eq{d}_height_exponent", pat["k"], f"e2k:{self._repo_path(path)}", "HEIGHTEXPONENT", where)
                if pat["shear_coefficient"] is not None:
                    self._set(f"seismic.eq{d}_shear_coefficient", pat["shear_coefficient"], f"e2k:{self._repo_path(path)}", "SHEARCOEFF", where)
                    self._set("seismic.spectral_coefficient_cd", pat["shear_coefficient"], f"e2k:{self._repo_path(path)}", "SHEARCOEFF", where)
            stories = data.get("stories", [])
            above = [s for s in stories if s.get("Story") != "Base"]
            # Real ETABS exports store geometry in the file units (mm for the
            # committed model); legacy fixtures already use metres.
            def length_m(value: Any) -> float:
                number = float(value)
                return number / 1000.0 if abs(number) > 100 else number
            E2K, STORIES = f"e2k:{self._repo_path(path)}", "$ STORIES - IN SEQUENCE FROM TOP"
            self._set("building.storeys_above_grade", len(above), E2K, "Story", f"{STORIES}; Story != Base")
            self._set("building.num_storeys_analysed", len(above), E2K, "Story", f"{STORIES}; Story != Base")
            # ETABS writes upper stories top-down and often omits Elevation;
            # derive elevations from Base=0 by accumulating heights bottom-up.
            cumulative = 0.0
            elevations: dict[str, float] = {"Base": 0.0}
            for story in reversed(above):
                cumulative += length_m(story.get("StoryHt", "0"))
                elevations[story.get("Story", "")] = cumulative
                story["Elevation"] = str(cumulative)
            self._set("building.story_elevations_m", {name: self._fmt("building.story_height_m", value) for name, value in elevations.items() if name != "Base"}, E2K, "HEIGHT (accumulated from Base = 0)", STORIES)
            basements = [s for s in stories if float(elevations.get(s.get("Story", ""), length_m(s.get("Elevation", "0")))) <= 0 and s.get("Story") != "Base"]
            self._set("building.num_basements", len(basements), E2K, "elevation <= 0", STORIES)
            if above:
                first = above[-1]
                typical = above[0] if len(above) > 1 else first
                heights = [length_m(s["StoryHt"]) for s in above if s.get("StoryHt") not in (None, "")]
                self._set("building.story_height_m", self._fmt("building.story_height_m", length_m(first["StoryHt"])), E2K, "HEIGHT", f"{STORIES}; lowest storey")
                self._set("building.height_ground_floor_m", self._fmt("building.height_ground_floor_m", length_m(first["StoryHt"])), E2K, "HEIGHT", f"{STORIES}; lowest storey")
                self._set("building.height_typical_floor_m", self._fmt("building.height_typical_floor_m", length_m(typical["StoryHt"])), E2K, "HEIGHT", f"{STORIES}; top storey")
                self._set("building.total_height_m", self._fmt("building.total_height_m", sum(heights)), E2K, "HEIGHT", f"{STORIES}; sum over storeys")
                self._set("building.height_period_m", self._fmt("building.height_period_m", max(length_m(s["Elevation"]) for s in above)), E2K, "HEIGHT", f"{STORIES}; elevation of the top storey")
            grids = data.get("grids", [])
            xs, ys = [], []
            for grid in grids:
                try:
                    xs.append(length_m(grid.get("XOrd", grid.get("Coord", ""))))
                except (TypeError, ValueError):
                    pass
                try:
                    ys.append(length_m(grid.get("YOrd", grid.get("Coord", ""))))
                except (TypeError, ValueError):
                    pass
            if xs: self._set("building.span_x_m", self._fmt("building.span_x_m", max(xs) - min(xs)), E2K, "GRID X ordinates", "$ GRIDS; max - min")
            if ys: self._set("building.span_y_m", self._fmt("building.span_y_m", max(ys) - min(ys)), E2K, "GRID Y ordinates", "$ GRIDS; max - min")
            for mat in data.get("materials", []):
                if mat.get("Type") == "Concrete":
                    self._set("materials.concrete_grade_used", f"M{int(float(mat['Fc']))}", E2K, "FC", "$ MATERIAL PROPERTIES; TYPE Concrete")
                    self._set("building.primary_frame_material", mat.get("Material"), E2K, "MATERIAL", "$ MATERIAL PROPERTIES; TYPE Concrete")
                elif mat.get("Type") == "Rebar":
                    self._set("materials.rebar_grade_used", f"Fe{int(float(mat.get('Fy', mat.get('Fc'))))}", E2K, "FY", "$ MATERIAL PROPERTIES; TYPE Rebar")
            diaph = data.get("diaphragms", [])
            if diaph:
                self._set("building.diaphragm_type", diaph[0].get("Type"), E2K, "TYPE", "$ DIAPHRAGM NAMES; first diaphragm")
            restraints = data.get("restraints", [])
            if restraints:
                self._set("foundation.point_restraint_cross_check", restraints[0], E2K, "RESTRAINT", "first POINTASSIGN restraint")
                self._set("table.elements.foundation_desc", "Fixed support at Base", f"e2k:{self._repo_path(path)}", "RESTRAINT", "POINTASSIGN rows at Story=Base")
            frame_rows = []
            for section in data.get("frame_sections", []):
                name = section.get("Section") or section.get("Name")
                if name:
                    frame_rows.append({"element": "Beam" if "beam" in name.lower() else "Column" if "column" in name.lower() else name,
                                       "description": name, "grade_of_concrete": section.get("Material") or section.get("MATERIAL"),
                                       "remarks": f"I2/I3 modifiers {section.get('I2MOD', '')}/{section.get('I3MOD', '')}"})
            for slab in data.get("slab_properties", []):
                name = slab.get("Section") or slab.get("Name")
                if name:
                    frame_rows.append({"element": "Slab", "description": name, "grade_of_concrete": slab.get("Material") or slab.get("MATERIAL"),
                                       "remarks": f"thickness {slab.get('Thickness') or slab.get('SLABTHICKNESS')} mm"})
                    self._set("table.elements.slab_desc", name, f"e2k:{self._repo_path(path)}", "Section/Thickness/Material", "$SLABPROPERTIES")
                    thickness = float(slab.get("Thickness") or slab.get("SLABTHICKNESS"))
                    mat_name = slab.get("Material") or slab.get("MATERIAL")
                    mat = next((m for m in data.get("materials", []) if (m.get("Material") or m.get("MATERIAL")) == mat_name), None)
                    if mat and mat.get("WEIGHTPERVOLUME"):
                        self._set("loads.slab_dead_load", thickness * float(mat["WEIGHTPERVOLUME"]) * 1000.0, f"e2k:{self._repo_path(path)}", "SLABTHICKNESS, WEIGHTPERVOLUME", f"$SLABPROPERTIES Section={name}; Material={mat_name}")
            if frame_rows:
                self._set("table.elements.sizes_and_materials", frame_rows, f"e2k:{self._repo_path(path)}", "frame_sections/slab_properties/materials", "unique structural section rows")
        except Exception as exc:
            raise RuntimeError(f"error reading .e2k {path}") from exc

    def _read_csv_rows(self, path: Path) -> list[dict[str, Any]]:
        with path.open("r", encoding="utf-8", errors="replace", newline="") as f:
            return list(csv.DictReader(f))

    def _require(self, rows: list[dict[str, Any]], columns: Iterable[str], file: str) -> bool:
        actual = set(rows[0]) if rows else set()
        missing = [c for c in columns if c not in actual]
        if missing:
            self._unresolved(f"{file}: missing required column(s): {', '.join(missing)}; actual columns: {', '.join(sorted(actual))}")
            return False
        return True

    def _read_etabs_tables(self, directory: Path) -> None:
        if load_csvs is not None and validate_tables is not None:
            frames, read_errors = load_csvs(directory)
            checks, _summary = validate_tables(frames, {}, read_errors)
            for check in checks:
                if check.get("severity") == "FAIL":
                    self._unresolved(f"validate_extraction.py: {check.get('message', 'CSV validation failed')}")
        for path in sorted(directory.glob("*.csv")):
            try:
                rows = self._read_csv_rows(path)
                self._csv_rows[path.name] = rows
                name = path.stem.lower()
                if "modal" in name and "mass" in name:
                    self._process_modal_mass(rows, path.name)
                elif "story" in name and "force" in name:
                    self._process_story_forces(rows, path.name)
                elif "story" in name and "drift" in name:
                    self._process_story_drifts(rows, path.name)
                elif "base" in name and "reaction" in name:
                    self._process_base_reactions(rows, path.name)
                elif "column" in name and "design" in name:
                    self._process_column_design(rows, path.name)
                elif "beam" in name and "design" in name:
                    self._process_beam_design(rows, path.name)
                elif "story" in name and "max_avg" in name:
                    self._process_displacement_summary(rows, path.name, "drift.uls")
                elif name == "09_centers_mass_rigid":
                    self._process_mass(rows, path.name)
                elif name == "10_story_stiffness":
                    self._process_stiffness(rows, path.name)
                elif name == "17_frame_assignments":
                    self._process_sections(rows, path.name)
                elif name == "21_materials":
                    self._process_materials(rows, path.name)
            except Exception as exc:  # no silent fallback (CLAUDE.md section 3): stop with the file named
                raise RuntimeError(f"error processing ETABS table {self._repo_path(path)}: {exc}") from exc

    def _process_modal_mass(self, rows: list[dict[str, Any]], file: str) -> None:
        if not rows or not self._require(rows, ("Mode", "Period", "UX", "UY", "SumUX", "SumUY"), file): return
        modes = []
        for row in rows:
            values = [self._number(row, c) for c in ("Mode", "Period", "UX", "UY", "SumUX", "SumUY")]
            if None in values:
                raise ValueError(f"{file}: non-numeric modal row {row}")
            mode, period, ux, uy, sum_x, sum_y = values
            modes.append({"mode": int(mode), "period": period, "ux": ux, "uy": uy, "sum_ux": sum_x, "sum_uy": sum_y})
        if modes:
            target = self._limit("modal_mass_part_pct") / 100.0
            reached = next((m["mode"] for m in modes if m["sum_ux"] >= target and m["sum_uy"] >= target), None)
            if reached is None:
                self._unresolve_key("modal.modes_included_count",
                                    f"{file}: cumulative mass participation never reaches {target:.0%} in both directions")
            else:
                self._set("modal.modes_included_count", reached, f"etabs_csv:{file}", "SumUX/SumUY",
                          f"first mode with SumUX and SumUY >= {target:g} (codes.limits.modal_mass_part_pct)")
            self._set("modal.modal_data", modes, f"etabs_csv:{file}", "Mode, Period, UX, UY, SumUX, SumUY", "all modal rows")

    def _process_story_forces(self, rows: list[dict[str, Any]], file: str) -> None:
        if not rows: return
        if not self._require(rows, ("Story",), file): return
        force_col = next((c for c in ("VX", "VY", "Base Shear", "Shear Force") if c in rows[0]), None)
        if not force_col:
            self._unresolved(f"{file}: expected one of VX, VY, Base Shear, Shear Force")
            return
        records = []
        for row in rows:
            force = self._number(row, force_col)
            disp = self._number(row, "Displacement", "UX", "UY", "U1", "U2")
            weight = self._number(row, "W", "Weight", "Wi", "Story Weight")
            records.append({"story": row["Story"], "force": force, "displacement": disp, "weight": weight, "case": self._value(row, "OutputCase", "Case", "Load Case")})
        self._set("analysis.story_force_data", records, f"etabs_csv:{file}", force_col, "all rows")

    def _process_story_drifts(self, rows: list[dict[str, Any]], file: str) -> None:
        if not rows or not self._require(rows, ("Story",), file): return
        drift_col = next((c for c in ("Drift", "Drift Ratio") if c in rows[0]), None)
        disp_col = next((c for c in ("Displacement", "U1", "U2") if c in rows[0]), None)
        if not drift_col:
            self._unresolved(f"{file}: missing drift column (expected Drift or Drift Ratio)")
            return
        drifts = []
        by_dir: dict[str, float] = {}
        for row in rows:
            ratio = self._number(row, drift_col)
            if ratio is None: self._unresolved(f"{file}: non-numeric drift row {row}"); continue
            drifts.append({"story": row["Story"], "drift_ratio": abs(ratio), "displacement": self._number(row, disp_col) if disp_col else None, "case": self._value(row, "OutputCase", "Case", "Load Case")})
            case = str(self._value(row, "OutputCase", "Case", "Load Case") or "")
            direction = str(row.get("Direction", "")).upper()
            if direction in ("X", "Y") and case == self._seismic_case(direction):
                by_dir[direction.lower()] = max(by_dir.get(direction.lower(), 0.0), abs(ratio))
        self._set("drift.data", drifts, f"etabs_csv:{file}", drift_col, "all rows")
        for direction, value in by_dir.items():
            self._set(f"drift.uls_raw_{direction}", value, f"etabs_csv:{file}", drift_col,
                      f"OutputCase={self._seismic_case(direction)}, Direction={direction.upper()} (all steps)")

    def _process_base_reactions(self, rows: list[dict[str, Any]], file: str) -> None:
        if not rows: return
        if not self._require(rows, ("OutputCase",), file): return
        selected = []
        for direction in ("X", "Y"):
            case = self._seismic_case(direction)
            values = [abs(v) for r in rows if str(self._value(r, "OutputCase", "Case", "Load Case") or "") == case
                      for v in [self._number(r, f"F{direction}")] if v is not None]
            if case is None or not values:
                self._unresolved(f"{file}: no F{direction} base reaction for the {direction} seismic case {case!r}")
                continue
            self._set(f"modal.base_shear_etabs_{direction.lower()}", max(values), f"etabs_csv:{file}", f"F{direction}",
                      f"OutputCase={case}; maximum over steps")
            selected.append(max(values))
        if selected:
            self._set("modal.base_shear_etabs", max(selected), f"etabs_csv:{file}", "FX/FY", "larger of the X and Y seismic cases")

    def _process_column_design(self, rows: list[dict[str, Any]], file: str) -> None:
        ratio = next((c for c in ("RatioRebar", "RebarPct", "SteelPct", "% Steel") if rows and c in rows[0]), None)
        if not ratio:
            self._unresolved(f"{file}: missing column steel percentage column")
            return
        if select_ladder_area is None or DEFAULT_COLUMN_LADDER is None:
            self._unresolved(f"{file}: shared column reinforcement ladder is unavailable")
            return
        selected: list[tuple[float, float, float, str]] = []
        uncovered: list[str] = []
        for row in rows:
            text = str(row.get(ratio, "")).strip()
            # ETABS 19 prints the ratio as a percentage with a "%" sign (docs/etabs_csv_columns.md); any other form
            # is ambiguous (fraction or percent) and stops the build instead of being guessed.
            if not text.endswith("%"):
                raise ValueError(f"{file}: {ratio}={text!r} for {row.get('Story')}/{row.get('Label')} is not a "
                                 "percentage with a '%' sign; refusing to guess the unit")
            required_pct = float(text[:-1].strip())
            required_pct = max(required_pct, self._limit("column_steel_min_pct"))
            section = str(row.get("DesignSect", ""))
            dims = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", section)]
            if not dims:
                raise ValueError(f"{file}: DesignSect {section!r} has no dimensions")
            width = dims[0]
            depth = dims[1] if len(dims) > 1 else width
            area = width * depth
            pick = select_ladder_area(required_pct / 100.0 * area, DEFAULT_COLUMN_LADDER)
            if pick is None:
                uncovered.append(f"{row.get('Story')}/{row.get('Label')} {row.get('Location')} ({required_pct:g} %)")
            else:
                selected.append((pick[1] / area * 100.0, pick[1], area, section))
        if uncovered:
            reason = (f"{len(uncovered)} column design rows need more steel than the largest bar set of the ladder "
                      f"in generate_sls_drift_report.py: {', '.join(uncovered[:5])}")
            for key in ("design.column.max_provided_pct", "design.column.min_provided_pct", "design.column.max_status",
                        "design.column.min_status", "design.column.max_rebar_area_mm2"):
                self._unresolve_key(key, reason)
            self._unresolved(f"{file}: {reason}")
            return
        if selected:
            max_provided, max_area, max_section_area, max_section = max(selected, key=lambda x: x[0])
            min_provided = min(item[0] for item in selected)
            self._set("design.column.max_provided_pct", max_provided, f"computed: {file}", f"{ratio} + DesignSect + shared ladder", "maximum selected ladder area / gross section area")
            self._set("design.column.min_provided_pct", min_provided, f"computed: {file}", f"{ratio} + DesignSect + shared ladder", "minimum selected ladder area / gross section area")
            words = self.config["status_words"]
            max_limit = self._limit("column_steel_max_pct"); min_limit = self._limit("column_steel_min_pct")
            self._set("design.column.max_limit_pct", max_limit, "config:config/code_limits.yaml", "codes.limits.column_steel_max_pct", "sample text para 336")
            self._set("design.column.min_limit_pct", min_limit, "config:config/code_limits.yaml", "codes.limits.column_steel_min_pct", "sample text para 339")
            self._set("design.column.max_status", words["pass"] if max_provided <= max_limit else words["fail"], "computed: config/code_limits.yaml", "status_words", "max selected column ladder steel check")
            self._set("design.column.min_status", words["pass"] if min_provided >= min_limit else words["fail"], "computed: config/code_limits.yaml", "status_words", "min selected column ladder steel check")
            dims = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", max_section)]
            self._set("design.column.max_section_width_mm", dims[0], f"etabs_csv:{file}", "DesignSect", f"DesignSect={max_section}")
            self._set("design.column.max_section_depth_mm", dims[1] if len(dims) > 1 else dims[0], f"etabs_csv:{file}", "DesignSect", f"DesignSect={max_section}")
            self._set("design.column.max_rebar_area_mm2", max_area, f"computed: {file}", f"{ratio} + DesignSect + shared ladder", f"governing DesignSect={max_section}; selected ladder area")

    def _process_beam_design(self, rows: list[dict[str, Any]], file: str) -> None:
        if not rows:
            return
        areas = []
        for row in rows:
            for col in ("AsTop", "AsBot"):
                value = self._number(row, col)
                if value is not None:
                    areas.append(value * 1_000_000 if value < 1 else value)
        if areas:
            if select_ladder_area is None or DEFAULT_BEAM_LADDER is None:
                self._unresolved(f"{file}: shared beam reinforcement ladder is unavailable")
                return
            selected: list[tuple[float, float, float, str]] = []
            for row in rows:
                section = str(row.get("DesignSect", ""))
                if "hidden" in section.lower():
                    continue
                dims = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", section)]
                if not dims:
                    continue
                width = dims[0]; depth = dims[1] if len(dims) > 1 else width
                gross_area = width * depth
                for col in ("AsTop", "AsBot"):
                    value = self._number(row, col)
                    if value is None:
                        continue
                    required = value * 1_000_000 if value < 1 else value
                    pick = select_ladder_area(required, DEFAULT_BEAM_LADDER)
                    if pick is not None:
                        selected.append((pick[1] / gross_area * 100.0, pick[1], gross_area, section))
            if not selected:
                self._unresolved(f"{file}: no beam rows could be matched to the shared reinforcement ladder")
                return
            pct, provided_area, section_area, section = max(selected, key=lambda x: x[0])
            min_pct = min(item[0] for item in selected)
            self._set("design.beam.max_rebar_area_mm2", provided_area, f"computed: {file}", "AsTop/AsBot + DesignSect + shared ladder", "maximum selected ladder area")
            dims = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", section)]
            width = dims[0]; depth = dims[1] if len(dims) > 1 else width
            self._set("design.beam.max_section_width_mm", width, f"etabs_csv:{file}", "DesignSect", f"DesignSect={section}")
            self._set("design.beam.max_section_depth_mm", depth, f"etabs_csv:{file}", "DesignSect", f"DesignSect={section}; gross section depth")
            self._set("design.beam.max_provided_pct", pct, f"computed: {file}", "AsTop/AsBot + DesignSect + shared ladder", f"maximum selected area / gross {width:g}x{depth:g} mm section")
            words = self.config["status_words"]
            max_limit = self._limit("beam_steel_max_pct"); min_limit = self._limit("beam_steel_min_pct")
            self._set("design.beam.max_limit_pct", max_limit, "config:config/code_limits.yaml", "codes.limits.beam_steel_max_pct", "sample text para 341")
            self._set("design.beam.min_provided_pct", min_pct, f"computed: {file}", "AsTop/AsBot + DesignSect + shared ladder", "minimum selected area / gross section area")
            self._set("design.beam.min_limit_pct", min_limit, "config:config/code_limits.yaml", "codes.limits.beam_steel_min_pct", "sample text para 343")
            max_status = words["pass"] if pct <= max_limit else words["fail"]
            min_status = words["pass"] if min_pct >= min_limit else words["fail"]
            for key, status, what in (("design.beam.maximum_reinforcement.status", max_status, "maximum"),
                                      ("design.beam.max_status", max_status, "maximum"),
                                      ("design.beam.minimum_reinforcement.status", min_status, "minimum"),
                                      ("design.beam.min_status", min_status, "minimum")):
                self._set(key, status, "computed: config/code_limits.yaml", "status_words", f"{what} beam steel check")

    def _read_sls_tables(self, directory: Path) -> None:
        # Reuse the report generator's case-aware normalizer when the project
        # configuration supplies case names.  No EQX/EQY sample names are
        # assumed here.
        if tidy_story_drifts is not None:
            import pandas as pd
            cases = self._get("analysis.case_names", {})
            drift_path = next((p for p in (directory / "S01_Story_Drifts.csv", directory / "04_Story_Drifts.csv") if p.exists()), None)
            if isinstance(cases, dict) and cases and drift_path is not None:
                tidy = tidy_story_drifts(pd.read_csv(drift_path), cases)
                self._set("drift.sls_story_data", tidy.to_dict(orient="records"), "generate_sls_drift_report.py")
        paths = sorted(directory.glob("*.csv"), key=lambda p: (0 if "s14" in p.name.lower() else 1, p.name))
        for path in paths:
            try:
                rows = self._read_csv_rows(path)
                self._csv_rows[path.name] = rows
                name = path.stem.lower()
                if "story" in name and "drift" in name:
                    self._process_sls_story_drifts(rows, path.name)
                elif "displacement" in name:
                    self._process_sls_displacements(rows, path.name)
            except Exception as exc:  # no silent fallback (CLAUDE.md section 3): stop with the file named
                raise RuntimeError(f"error processing SLS table {self._repo_path(path)}: {exc}") from exc

    def _process_mass(self, rows: list[dict[str, Any]], file: str) -> None:
        if rows and self._require(rows, ("Story", "MassX", "MassY"), file):
            self._set("analysis.mass_data", rows, f"etabs_csv:{file}", "MassX/MassY", "all story rows")

    def _process_stiffness(self, rows: list[dict[str, Any]], file: str) -> None:
        if rows:
            self._set("analysis.story_stiffness_data", rows, f"etabs_csv:{file}", "StiffX/StiffY", "all rows (the soft-storey check filters the zero-eccentricity step)")

    def _process_sections(self, rows: list[dict[str, Any]], file: str) -> None:
        if not rows:
            return
        self._set("analysis.frame_assignments", rows, f"etabs_csv:{file}", "AnalysisSect/DesignSect", "all frame rows")
        types = {str(r.get("Type", "")).lower() for r in rows}
        if {"beam", "column"}.issubset(types) and not any("wall" in t for t in types):
            self._set("structural.system_type_generic", "Moment Resisting Frames", f"etabs_csv:{file}", "Type", "frame assignments contain beams and columns; no wall rows")
            rmu = self.formulas.get("response_modification_factor", {}).get("moment_resisting_frames")
            if rmu is not None:
                self._set("seismic.response_modification_factor_rmu", float(rmu), "computed: config/seismic_formulas.yaml", "response_modification_factor.moment_resisting_frames", "Moment Resisting Frames")
        sections = {str(r.get("DesignSect") or r.get("AnalysisSect")) for r in rows if r.get("DesignSect") or r.get("AnalysisSect")}
        for section in sorted(sections):
            if section.lower().startswith("column"):
                self._set("table.elements.col_desc", section, f"etabs_csv:{file}", "DesignSect", f"DesignSect={section}")
            elif section.lower().startswith("beam"):
                self._set("table.elements.beam_desc", section, f"etabs_csv:{file}", "DesignSect", f"DesignSect={section}")

    def _process_materials(self, rows: list[dict[str, Any]], file: str) -> None:
        if rows:
            self._set("analysis.material_data", rows, f"etabs_csv:{file}", "Type/Grade", "all material rows")

    def _process_sls_story_drifts(self, rows: list[dict[str, Any]], file: str) -> None:
        if not rows or not self._require(rows, ("Story", "OutputCase", "Direction", "Drift"), file):
            return
        by_dir: dict[str, float] = {}
        for row in rows:
            value = self._number(row, "Drift")
            direction = str(row.get("Direction", "")).upper()
            if value is not None and direction in {"X", "Y"}:
                by_dir[direction] = max(by_dir.get(direction, 0.0), abs(value))
        for direction, value in by_dir.items():
            self._set(f"drift.sls_max_{direction.lower()}", value, "etabs_csv:" + file, "Drift", f"Direction={direction}; maximum over all rows")

    def _process_sls_displacements(self, rows: list[dict[str, Any]], file: str) -> None:
        if not rows: return
        col = next((c for c in ("Maximum", "Displacement", "Ux", "Uy", "UX", "UY") if c in rows[0]), None)
        if not col:
            self._unresolved(f"{file}: missing displacement column (expected Maximum, Displacement, UX or UY)"); return
        vals = [self._number(r, col) for r in rows]
        vals = [abs(v) for v in vals if v is not None]
        if not vals: self._unresolved(f"{file}: no numeric displacement values"); return
        value = max(vals) * (1000 if max(vals) < 1 else 1)
        is_story_max = "s14" in file.lower() or "story_max" in file.lower()
        key = "drift.sls_max_displacement_mm" if is_story_max else "drift.sls_joint_max_displacement_mm"
        self._set(key, value, "etabs_csv:" + file, source_column=col,
                 source_filter="maximum over S14 story rows" if is_story_max else "maximum over S13 joint rows")
        if is_story_max:
            for direction in ("X", "Y"):
                directional = [self._number(r, col) for r in rows if str(r.get("Direction", "")).upper() == direction]
                directional = [abs(x) for x in directional if x is not None]
                if directional:
                    self._set(f"drift.sls_max_displacement_{direction.lower()}_mm", max(directional) * (1000 if max(directional) < 1 else 1), "etabs_csv:" + file, col, f"Direction={direction}; maximum over S14 story rows")

    def _process_displacement_summary(self, rows: list[dict[str, Any]], file: str, prefix: str) -> None:
        if not rows or not self._require(rows, ("OutputCase", "Direction", "Maximum"), file):
            return
        rmu = self._rmu()
        if rmu is None:
            self._unresolved(f"{file}: ULS displacements need Rmu (cl. 5.5.1.1), which is unresolved")
            return
        by_dir: dict[str, float] = {}
        for row in rows:
            value = self._number(row, "Maximum")
            direction = str(row.get("Direction", "")).upper()
            if value is not None and direction in {"X", "Y"} and str(row.get("OutputCase", "")) == self._seismic_case(direction):
                by_dir[direction] = max(by_dir.get(direction, 0.0), abs(value) * 1000.0 * rmu)
        for direction, value in by_dir.items():
            self._set(f"{prefix}_max_{direction.lower()}_mm", value, "etabs_csv:" + file, "Maximum x Rmu",
                      f"OutputCase={self._seismic_case(direction)}, Direction={direction}; all steps; cl. 5.5.1.1")

    def _compute(self) -> None:
        self._derive_from_inputs()
        h = self._get("building.total_height_m")
        emp_cfg = self.formulas.get("empirical_period") or {}
        if h is not None:
            if emp_cfg.get("Ct") is None or emp_cfg.get("amplification_factor") is None:
                raise KeyError("config/seismic_formulas.yaml empirical_period needs Ct and amplification_factor")
            ct, factor = float(emp_cfg["Ct"]), float(emp_cfg["amplification_factor"])
            raw = ct * float(h) ** .75
            src = "computed: config/seismic_formulas.yaml empirical_period"
            self._set("modal.empirical_period_unamplified_s", self._fmt("modal.empirical_period_s", raw), src, "Ta = Ct * H^0.75", f"Ct = {ct:g}")
            self._set("modal.empirical_period_s", self._fmt("modal.empirical_period_s", raw * factor), src, "Ta x amplification_factor", f"factor = {factor:g}")
            self._set("modal.empirical_period_amplification_factor", factor, src, "amplification_factor", "NBC 105:2025 cl. 5.1.3")
        self._resolve_codes()
        self._build_loop_tables()
        self._compute_period_and_spectrum()
        self._compute_shared_report_values()
        self._compute_drifts()
        self._compute_torsion()
        self._compute_irregularity_checks()
        self._compute_declarations()
        self._compute_esm_statements()
        self._compute_building_separation()
        self._build_table_contexts()
        self._build_t7_tables()
        self._build_foundation()
        self._build_beam_deflection()
        self._build_slab_design()
        self._set("qa.blocking_issues", list(self.qa_blocking) or ["none"], "computed: src/context_builder.py",
                  "blocking findings", "extreme torsional irregularity and other not-permitted configurations")

    def _compute_period_and_spectrum(self) -> None:
        """Design period, the T < Tc scope guard (TASKS T4a), k, and the plateau spectrum values."""
        rx, ry = self._get("modal.rayleigh_period_x_s"), self._get("modal.rayleigh_period_y_s")
        if rx is not None and ry is not None:
            direction, value = min((("X", float(rx)), ("Y", float(ry))), key=lambda item: item[1])
            self._set("modal.rayleigh_period_s", self._fmt("modal.rayleigh_period_s", value),
                      "computed: modal.rayleigh_period_x_s / modal.rayleigh_period_y_s", "min(Rayleigh X, Rayleigh Y)",
                      f"governing (lower) Rayleigh period: {direction}")
            self._set("modal.rayleigh_governing_direction", direction, "computed: modal.rayleigh_period_x_s / modal.rayleigh_period_y_s", "min(Rayleigh X, Rayleigh Y)", "lower Rayleigh period")
        t_emp, t_ray = self._get("modal.empirical_period_s"), self._get("modal.rayleigh_period_s")
        if t_emp is None:
            self._unresolve_key("seismic.design_period_used_s", "empirical period unresolved (building height missing)")
            return
        if t_ray is not None:
            t = min(float(t_emp), float(t_ray))
            self._set("seismic.design_period_used_s", self._fmt("seismic.design_period_used_s", t), "computed",
                      "min(1.25 Ta, Rayleigh)", "NBC 105:2025 cl. 5.1.3: the lesser of the amplified empirical and the Rayleigh period")
            self._set("modal.selected_period_method", "empirical" if float(t_emp) <= float(t_ray) else "rayleigh", "computed",
                      "empirical_period_s/rayleigh_period_s", "lower of empirical and governing Rayleigh period")
        else:
            t = float(t_emp)
            self._set("seismic.design_period_used_s", self._fmt("seismic.design_period_used_s", t),
                      "computed: empirical period; Rayleigh unresolved", "1.25 Ta")
        soil = str(self._get("seismic.soil_class") or "").upper()
        spectrum = (self.spectrum.get("soil_classes") or {}).get(soil)
        if not spectrum:
            for key in ("seismic.spectral_coefficient_cd", "seismic.alpha", "seismic.tc", "seismic.hsc_uls", "seismic.hsc_sls"):
                self._unresolve_key(key, f"no spectrum parameters for soil class {soil!r} in config/nbc105_spectrum.yaml")
            return
        tc = float(spectrum["Tc"])
        scope_guard(t, tc)  # raises OutOfScopeError: no report outside T < Tc
        self._set("analysis.scope_check", f"T = {t:.3f} s < Tc = {tc:g} s (soil class {soil})", "computed: config/nbc105_spectrum.yaml",
                  "design period vs Tc", "scope guard (CLAUDE.md section 4)")
        kcfg = self.formulas.get("distribution_exponent_k") or {}
        need = ("T_low_s", "T_high_s", "k_low", "k_high")
        if any(kcfg.get(n) is None for n in need):
            raise KeyError(f"config/seismic_formulas.yaml distribution_exponent_k needs {need}")
        t_lo, t_hi, k_lo, k_hi = (float(kcfg[n]) for n in need)
        k = k_lo if t <= t_lo else k_hi if t >= t_hi else k_lo + (k_hi - k_lo) * (t - t_lo) / (t_hi - t_lo)
        self._set("seismic.distribution_exponent_k", self._fmt("seismic.distribution_exponent_k", k),
                  "computed: config/seismic_formulas.yaml", "design_period_used_s", str(kcfg.get("clause")))
        ch = float(spectrum["constant_shape_factor"])
        src = "computed: config/nbc105_spectrum.yaml + config/seismic_formulas.yaml"
        self._set("seismic.alpha", ch, "computed: config/nbc105_spectrum.yaml", "constant_shape_factor", f"soil_classes.{soil}; T < Tc")
        self._set("seismic.tc", tc, "computed: config/nbc105_spectrum.yaml", "Tc", f"soil_classes.{soil}")
        self._set("seismic.spectral_shape_factor_cht", ch, "computed: config/nbc105_spectrum.yaml", "constant_shape_factor", f"soil_classes.{soil}; plateau T < Tc")
        z, imp, rmu = self._get("seismic.zone_factor_z"), self._get("seismic.importance_factor_i"), self._rmu()
        over = (self.formulas.get("overstrength") or {}).get("moment_resisting") or {}
        system = str(self._get("structural.system_type_generic") or "")
        missing = [n for n, v in (("Z", z), ("I", imp), ("Rmu", rmu)) if v is None]
        if "moment resisting" not in system.lower() or not over:
            missing.append("overstrength factors (only moment-resisting frames are configured)")
        if missing:
            for key in ("seismic.spectral_coefficient_cd", "seismic.hsc_uls", "seismic.hsc_sls",
                        "seismic.elastic_site_spectra_c", "seismic.elastic_site_spectra_cs"):
                self._unresolve_key(key, f"missing {', '.join(missing)}")
            return
        z, imp = float(z), float(imp)
        omega_u, omega_s = float(over["ultimate"]), float(over["serviceability"])
        sls_factor = self.spectrum.get("sls_factor")
        if sls_factor is None:
            raise KeyError("config/nbc105_spectrum.yaml sls_factor (cl. 4.2) is required")
        c = ch * z * imp
        cd = c / (rmu * omega_u)
        self._set("seismic.spectral_coefficient_cd", self._fmt("seismic.spectral_coefficient_cd", cd), src,
                  "Cd = Ch Z I / (Rmu Omega_u)", f"T = {t:.3f} s on the plateau")
        self._set("seismic.hsc_uls", cd, src, "Ch, Z, I, Rmu, Omega_u", "T < Tc")
        self._set("seismic.hsc_sls", float(sls_factor) * c / omega_s, src, "sls_factor x Ch Z I / Omega_s", "T < Tc")
        self._set("seismic.elastic_site_spectra_c", c, src, "Ch, Z, I", "plateau branch; T < Tc")
        self._set("seismic.elastic_site_spectra_cs", float(sls_factor) * c, src, "sls_factor x C", "plateau branch; T < Tc")

    def _compute_shared_report_values(self) -> None:
        """Report values derived from committed exports and explicit config."""
        kt = (self.formulas.get("empirical_period") or {}).get("Ct")
        if kt is not None:
            self._set("seismic.time_coefficient_kt", float(kt), "computed: config/seismic_formulas.yaml", "empirical_period.Ct", "Ta = kt * H^0.75")
        system = self._get("structural.system_type_generic")
        if system:
            self._set("structural.system_type", system, "computed: tables/17_Frame_Assignments.csv", "Type", "beam and column frame assignments; no wall rows")
            self._set("structural.system_type_period_category", "Moment Resisting Concrete Frame", "computed: config/seismic_formulas.yaml", "response_modification_factor.moment_resisting_frames", "system_type=Moment Resisting Frames")
            self._set("structural.system_type_table_5_2", "Reinforced Concrete Moment Resisting Frame", "computed: config/seismic_formulas.yaml", "overstrength.moment_resisting", "system_type=Moment Resisting Frames")
        concrete = self._get("materials.concrete_grade_used"); height = self._get("building.total_height_m")
        if concrete is not None and height is not None:
            limit = self._limit("m20_max_height_m")
            if float(height) < limit:
                self._set("materials.as_building_is_less_than_12_m", concrete, "computed: e2k $STORYDATA + MATERIAL", "StoryHt, Fc",
                          f"total height {float(height):g} m < {limit:g} m (codes.limits.m20_max_height_m)")
            else:
                self._unresolve_key("materials.as_building_is_less_than_12_m",
                                    f"total height {float(height):g} m is not below {limit:g} m: the sentence 'less than 12 m' would be false; "
                                    "the concrete-grade statement needs engineer review")
        if self._csv_rows.get("17_Frame_Assignments.csv"):
            self._set("slab.type", "Conventional", "computed: e2k $SLABPROPERTIES", "Slab property type", "slab property exists in parsed ULS e2k")
        over = (self.formulas.get("overstrength") or {}).get("moment_resisting") or {}
        if over and "moment resisting" in str(system or "").lower():
            src = "computed: config/seismic_formulas.yaml overstrength.moment_resisting"
            self._set("design.overstrength_ultimate", self._fmt("design.overstrength_ultimate", float(over["ultimate"])), src, "ultimate", "Table 5-2")
            self._set("design.overstrength_serviceability", self._fmt("design.overstrength_serviceability", float(over["serviceability"])), src, "serviceability", "Table 5-2")
        if over:
            self._set("table.design.overstrength_factors", [{"case": "ULS", "factor": float(over["ultimate"])}, {"case": "SLS", "factor": float(over["serviceability"])}], "computed: config/seismic_formulas.yaml", "overstrength.moment_resisting", "NBC 105:2025 Table 5-2 moment-resisting system")

    def _kd(self) -> float:
        """Deflection scale factor: kd of cl. 6.5 / Table 6-1 when switched on, else 1 (not applied)."""
        if not self.apply_kd:
            self._set("drift.kd_applied", False, "computed: builder option", "apply_kd", "off by default (TASKS T4g e)")
            return 1.0
        n = self._get("building.storeys_above_grade")
        if n is None:
            raise ValueError("kd requested but the number of storeys is unresolved")
        kd = nbc105_drift.kd_for_stories(self.drift_cfg, int(n))
        self._set("drift.kd_applied", True, "computed: builder option", "apply_kd", "switched on by the engineer")
        self._set("drift.kd_value", kd, "config:config/nbc105_drift.yaml", "kd.by_storeys", f"{int(n)} storeys; cl. 6.5 / Table 6-1")
        self._set("drift.kd_note", f"ESM deflections and drifts are multiplied by kd = {kd:g} (NBC 105:2025 cl. 6.5, Table 6-1); "
                  "member forces and ULS design forces are not scaled. Needs engineer review.", "computed")
        return kd

    def _compute_drifts(self) -> None:
        """Design drifts (cl. 5.5.1.1 ULS x Rmu, cl. 5.5.1.2 SLS unmultiplied) against cl. 5.5.3 (config/nbc105_drift.yaml)."""
        words = self.config["status_words"]
        kd = self._kd()
        rmu = self._rmu()
        uls_limit, sls_limit = self._limit("ultimate_story_drift_ratio"), self._limit("sls_drift_ratio")
        uls_vals, sls_vals = [], []
        for direction in ("x", "y"):
            raw = self._get(f"drift.uls_raw_{direction}")
            if raw is not None:
                if rmu is None:
                    self._unresolve_key(f"drift.uls_drift_{direction}", "Rmu unresolved (cl. 5.5.1.1)")
                else:
                    value = float(raw) * rmu * kd
                    uls_vals.append(value)
                    self._set(f"drift.uls_drift_{direction}", value, "computed: tables/04_Story_Drifts.csv x Rmu", "Drift, Rmu, kd",
                              f"{self._seismic_case(direction)}; maximum story drift; cl. 5.5.1.1")
            sls = self._get(f"drift.sls_max_{direction}")
            if sls is not None:
                sls_vals.append(float(sls) * kd)
                self._set(f"drift.sls_drift_{direction}", float(sls) * kd, "etabs_csv:S01_Story_Drifts.csv", "Drift, kd",
                          f"{self._sls_case(direction)}; maximum story drift; cl. 5.5.1.2")
                self._set(f"drift.sls_drift_{direction}_printed", round(float(sls) * kd, 5), "computed", "Drift", "printed precision=5")
        if len(uls_vals) == 2:
            self._set("drift.uls_check", words["pass"] if max(uls_vals) <= uls_limit else words["fail"], "computed: config/nbc105_drift.yaml",
                      "drift.uls_limit", f"max design drift {max(uls_vals):.5f} vs {uls_limit:g} (cl. 5.5.3)")
        if len(sls_vals) == 2:
            self._set("drift.sls_check", words["pass"] if max(sls_vals) <= sls_limit else words["fail"], "computed: config/nbc105_drift.yaml",
                      "drift.sls_limit", f"max drift {max(sls_vals):.5f} vs {sls_limit:g} (cl. 5.5.3)")

    def _statement(self, group: str, variant: str, **fields: Any) -> str:
        template = ((self.statements.get(group) or {}).get(variant))
        if template is None:
            raise KeyError(f"config/irregularity_statements.yaml has no {group}.{variant}")
        return str(template).format(**fields)

    def _compute_torsion(self) -> None:
        """Torsional irregularity by nbc105_drift.torsion_check (D16): delta_max / delta_min of the joint displacements
        at the centre-of-mass step (cl. 5.4.2.1 / 5.4.2.2). ETABS' max/avg ratio is not the code basis."""
        key = "analysis.torsional_irregularity_result"
        if self._tables_dir is None or not (self._tables_dir / "32_Joint_Displacements.csv").exists():
            self._unresolve_key(key, "tables/32_Joint_Displacements.csv missing: torsion needs every joint displacement")
            return
        import pandas as pd
        cases = {d: self._seismic_case(d) for d in ("X", "Y")}
        if None in cases.values():
            self._unresolve_key(key, f"seismic cases not identified in the ULS .e2k: {cases}")
            return
        jdisp = pd.read_csv(self._tables_dir / "32_Joint_Displacements.csv")
        avg_path = self._tables_dir / "33_Story_Max_Avg_Displacements.csv"
        story_avg = pd.read_csv(avg_path) if avg_path.exists() else None
        ecc_map = nbc105_drift.parse_eccentricity_steps(self._e2k_text)
        result = nbc105_drift.torsion_check(jdisp, story_avg, cases, self.drift_cfg, ecc_map)
        src = "computed: nbc105_drift.torsion_check (tables/32_Joint_Displacements.csv, ULS .e2k)"
        self._set("irregularity.torsion_details", result, src, "Ux/Uy per joint", "zero-eccentricity step per direction")
        missing = [d for d in cases if d not in result or result[d].get("category") is None]
        if missing:
            reasons = "; ".join(f"{d}: {result.get(d, {}).get('basis', 'no joint displacement rows')}" for d in missing)
            self._unresolve_key(key, f"torsion unresolved for {missing}: {reasons}")
            return
        order = {"none": 0, "irregular": 1, "extreme": 2}
        gov_dir = max(result, key=lambda d: result[d]["ratio"])
        gov = result[gov_dir]
        category = max((result[d]["category"] for d in result), key=order.get)
        self._set("irregularity.torsion_ratio", gov["ratio"], src, "delta_max/delta_min", f"{gov['case']}, {gov['story']}, step {gov['cm_step']}")
        self._set("irregularity.torsion_category", category, src, "ratio vs config/nbc105_drift.yaml torsion", "worst direction")
        fields = {"ratio": f"{gov['ratio']:.2f}", "direction": gov_dir, "story": gov["story"],
                  "limit": f"{self._limit('torsional_disp_ratio'):g}", "extreme": f"{self._limit('torsional_extreme_ratio'):g}",
                  "clause": self._get("codes.clauses.torsional_irregularity") or UNRESOLVED_VALUE,
                  "clause_extreme": self._get("codes.clauses.extreme_torsion") or UNRESOLVED_VALUE,
                  "edition": self._get("codes.edition") or UNRESOLVED_VALUE}
        self._set(key, self._statement("torsion", category, **fields), src, "variant", f"category={category}")
        if category == "extreme":
            self.qa_blocking.append(f"Extreme torsional irregularity: delta_max/delta_min = {gov['ratio']:.2f} > "
                                    f"{fields['extreme']} ({gov_dir}, {gov['story']}); not permitted, revise the configuration "
                                    f"(NBC 105:2025 cl. {fields['clause_extreme']}).")

    def _story_order(self) -> list[str]:
        levels, error = self._story_levels()
        if error:
            raise ValueError(error)
        return [story for story, _ in levels]

    def _compute_irregularity_checks(self) -> None:
        """Soft storey (cl. 5.4.1.2) and mass irregularity (cl. 5.4.1.5) from the ETABS tables (TASKS T4c)."""
        levels, level_error = self._story_levels()
        order = [story for story, _ in levels]
        # -- soft storey: ETABS story stiffness of the zero-eccentricity step of each direction's seismic case
        rows = self._csv_rows.get("10_Story_Stiffness.csv", [])
        patterns = self._seismic_patterns()
        if level_error or not rows or any("error" in patterns.get(d, {"error": 1}) for d in ("X", "Y")):
            self._unresolve_key("analysis.soft_storey_result", level_error or "tables/10_Story_Stiffness.csv missing or seismic patterns unresolved")
        else:
            stiffness: dict[str, dict[str, float]] = {}
            for d in ("X", "Y"):
                pat = patterns[d]
                stiffness[d] = {r["Story"]: self._number(r, f"Stiff{d}") for r in rows
                                if r.get("OutputCase") == pat["case"] and self._number(r, "StepNumber") == pat["step"]}
            result = soft_storey(stiffness, order, self._limit("soft_storey_adj_pct"), self._limit("soft_storey_avg_pct"))
            src = "computed: tables/10_Story_Stiffness.csv"
            filt = "; ".join(f"{d}: {patterns[d]['filter']}" for d in ("X", "Y"))
            self._set("analysis.soft_storey_rows", result["rows"], src, "StiffX/StiffY", filt)
            if result["present"]:
                details = ", ".join(f"{r['story']} ({r['direction']}): {r['pct_of_above']:.0f}% of the storey above"
                                    + (f", {r['pct_of_avg_three_above']:.0f}% of the average of the three storeys above"
                                       if r["pct_of_avg_three_above"] is not None else "") for r in result["soft"])
                text = self._statement("soft_storey", "present", details=details)
            else:
                text = self._statement("soft_storey", "not_present")
            self._set("analysis.soft_storey_result", text, src, "StiffX/StiffY", filt + "; cl. 5.4.1.2")
        # -- mass irregularity
        masses_rows = self._csv_rows.get("09_Centers_Mass_Rigid.csv", [])
        if level_error or not masses_rows:
            self._unresolve_key("analysis.mass_irregularity_result", level_error or "tables/09_Centers_Mass_Rigid.csv missing")
            return
        excluded_raw = self._get("irregularity.mass_excluded_storeys")
        excluded = [s.strip() for s in str(excluded_raw).split(",") if s.strip()] if excluded_raw else []
        basis = (self.code_limits.get("mass_irregularity") or {}).get("basis")
        if basis is None:
            raise KeyError("config/code_limits.yaml mass_irregularity.basis is required")
        limit = self._limit("mass_irregularity_diff_pct")
        results = []
        for col in ("MassX", "MassY"):
            masses: dict[str, float] = {}
            for r in masses_rows:
                value = self._number(r, col)
                if value is None:
                    raise ValueError(f"09_Centers_Mass_Rigid.csv: non-numeric {col} for {r.get('Story')}")
                masses[r["Story"]] = masses.get(r["Story"], 0.0) + value  # several diaphragms on one storey add up
            results.append((col, mass_irregularity(masses, order, excluded, limit, basis)))
        col, result = max(results, key=lambda item: item[1]["governing"]["difference_pct"])
        gov = result["governing"]
        ex_text = self._statement("mass_irregularity", "excluded", stories=", ".join(excluded)) if excluded else ""
        fields = {"pct": f"{gov['difference_pct']:.1f}", "pair": f"{gov['upper']} and {gov['lower']}",
                  "limit": f"{limit:g}", "excluded": ex_text}
        src = "computed: tables/09_Centers_Mass_Rigid.csv"
        filt = f"{col}; basis={basis}; excluded={excluded or 'none'} (workbook irregularity.mass_excluded_storeys); cl. 5.4.1.5"
        self._set("analysis.mass_irregularity_rows", result["rows"], src, col, filt)
        self._set("analysis.mass_irregularity_result",
                  self._statement("mass_irregularity", "present" if result["present"] else "not_present", **fields), src, col, filt)

    def _compute_declarations(self) -> None:
        """In-plane, re-entrant, diaphragm and out-of-plane results come from the engineer's workbook declarations (D7)."""
        targets = {"irregularity.in_plane_discontinuity": "analysis.in_plane_discontinuity_result",
                   "irregularity.reentrant_corner": "analysis.reentrant_corner_result",
                   "irregularity.diaphragm_discontinuity": "analysis.diaphragm_discontinuity_result",
                   "irregularity.out_of_plane_offset": "analysis.out_of_plane_offset_result"}
        variants = self.statements.get("declarations") or {}
        for decl, target in targets.items():
            value = self._get(decl)
            if value is None:
                self._unresolve_key(target, f"engineer declaration {decl} missing in the workbook (Irregularity Declarations)")
                continue
            text = (variants.get(decl) or {}).get(str(value))
            if text is None:
                raise KeyError(f"config/irregularity_statements.yaml declarations.{decl} has no variant {value!r}")
            self._set(target, text, f"computed: workbook {decl}", decl, f"declared {value}")

    def _compute_mrsm_scale_factor(self) -> None:
        """TASKS T17a: NBC 105:2025 cl. 7.5. Response spectrum cases (CaseType LinRespSpec) of the ULS Base Reactions
        are compared with the ULS equivalent static case of their direction (owner 2026-12-17: V = ETABS EQX/EQY base
        reaction). Without response spectrum cases the scale factor is not applicable (D6 as amended)."""
        file = next((f for f in self._csv_rows if "base" in f.lower() and "reaction" in f.lower()), None)
        rows = self._csv_rows.get(file, []) if file else []
        src = f"etabs_csv:{file}"
        try:
            checks = mrsm.check(rows, {d: self._seismic_case(d) for d in ("X", "Y")}, file=file or "Base Reactions")
        except mrsm.MrsmError as exc:
            self._set("analysis.scale_factor_applicable", True, src, "CaseType", "response spectrum case present")
            self._unresolve_key("analysis.mrsm.scale_factor", f"cl. 7.5 check not possible: {exc}")
            return
        if not checks:
            self._set("analysis.scale_factor_applicable", False, src, "CaseType",
                      "no response spectrum case (LinRespSpec) in the ULS model; cl. 7.5 does not apply")
            return
        cfg = mrsm.load_config()
        self._set("analysis.scale_factor_applicable", True, src, "CaseType", "response spectrum case present")
        self._set("analysis.mrsm.scale_factor", {
            "clause": cfg["clause"], "rows": [c.as_dict() for c in checks],
            "required": [c.case for c in checks if c.required]},
            src, "FX/FY", f"VR = response spectrum case, V = ULS equivalent static case (cl. {cfg['clause']}); "
            "scale by V/VR when VR < V; drifts and displacements not scaled")
        self._set("table.analysis.mrsm_scale_factor.rows", [
            {"case": c.case, "direction": c.direction, "eq_case": c.eq_case, "vr": f"{c.vr_kn:.2f}",
             "v": f"{c.v_kn:.2f}", "factor": f"{c.factor:.3f}",
             "status": f"VR < V: scale by {c.factor:.3f}" if c.required else "VR >= V: no scaling"}
            for c in checks], src, "FX/FY", "one row per response spectrum case")
        # owner 2026-12-17: log when the ETABS V differs from the tool's own ESM V = Cd x W
        cd, w = self._get("seismic.spectral_coefficient_cd"), self._get("totals.wi_kg")
        g = self.formulas.get("rayleigh_period", {}).get("gravity_m_s2")
        if cd is not None and w is not None and g is not None:
            v_calc = float(str(cd)) * float(str(w).replace(",", "")) / 1000.0 * float(g)
            for c in checks:
                if abs(c.v_kn - v_calc) > cfg["v_conflict_relative"] * v_calc:
                    self.conflicts.append(f"analysis.mrsm.scale_factor: V of {c.eq_case} from ETABS {c.v_kn:.2f} kN "
                                          f"differs from Cd x W = {v_calc:.2f} kN; ETABS value used (owner 2026-12-17)")

    def _compute_esm_statements(self) -> None:
        """TASKS T4b: equivalent static method only (D6). The scale factor is not applicable and no scale-factor
        statement is printed; the ESM height sentence is printed only when it is true."""
        self._compute_mrsm_scale_factor()
        height = self._get("building.total_height_m")
        if height is None:
            self._unresolve_key("analysis.esm_applicability_statement", "total height unresolved")
            return
        limit = self._limit("esm_max_height_m")
        if float(height) <= limit:
            relation = "less than" if float(height) < limit else "equal to"
            self._set("analysis.esm_applicability_statement",
                      self._statement("esm_applicability", "height_criterion_met", relation=relation, limit=f"{limit:g}"),
                      "computed: config/code_limits.yaml", "codes.limits.esm_max_height_m",
                      f"H = {float(height):g} m <= {limit:g} m (cl. 3.2.1)")
        else:
            self._unresolve_key("analysis.esm_applicability_statement",
                                f"H = {float(height):g} m > {limit:g} m: ESM applicability must be shown with another criterion of "
                                "cl. 3.2.1 (engineer review)")

    def _compute_building_separation(self) -> None:
        """Cl. 5.5.2 (SRSS, needs_engineer_review) only with an engineer-supplied neighbour-building input file."""
        cfg = self.drift_cfg["building_separation"]
        note = f"Building separation (NBC 105:2025 cl. {cfg['clause']}): needs engineer review. {' '.join(str(cfg['review_note']).split())}"
        self._set("drift.separation.review_note", note, "config:config/nbc105_drift.yaml", "building_separation.review_note", "needs_engineer_review: true")
        keys = ("drift.separation.status", "drift.separation.required_mm", "drift.separation.provided_mm")
        if self.separation_input is None:
            for key in keys:
                self._unresolve_key(key, "no neighbour-building input file given (--building-separation); "
                                         f"{self._repo_path(SEPARATION_EXAMPLE)} is an example and is never read as project data")
            return
        if self.separation_input.resolve() == SEPARATION_EXAMPLE.resolve():
            raise ValueError(f"{self._repo_path(SEPARATION_EXAMPLE)} is an example, not project data; give the project's own file")
        import pandas as pd
        rmu = self._rmu()
        case = {d: self._seismic_case(d) for d in "XY"}
        if rmu is None or None in case.values() or self._tables_dir is None:
            for key in keys:
                self._unresolve_key(key, "Rmu or the seismic cases are unresolved")
            return
        jd = pd.read_csv(self._tables_dir / "32_Joint_Displacements.csv")
        elev = nbc105_drift.story_elevations_mm(pd.read_csv(self._tables_dir / "12_Story_Definitions.csv"))
        own = {d: nbc105_drift.design_deflection_profile(jd, case[d], "Ux" if d == "X" else "Uy", rmu, elev) for d in "XY"}
        blocks = nbc105_drift.load_adjacent_blocks(self.separation_input, self.separation_input.parent)
        if not blocks:
            for key in keys:
                self._unresolve_key(key, f"{self._repo_path(self.separation_input)} declares no adjacent block")
            return
        checks = [{"block": b["name"], "direction": d, **nbc105_drift.separation_check(own[d], b["profiles"][d], b["provided"][d])}
                  for b in blocks for d in "XY"]
        gov = max((c for c in checks if c["governing"]), key=lambda c: c["governing"]["required"])
        statuses = {c["status"] for c in checks}
        status = "UNRESOLVED" if "UNRESOLVED" in statuses else ("NOT OK" if "NOT OK" in statuses else "OK")
        src = f"computed: nbc105_drift.separation_check ({self._repo_path(self.separation_input)})"
        self._set("drift.separation.checks", checks, src, "design deflections (ULS x Rmu)", "SRSS, cl. 5.5.2")
        self._set("drift.separation.required_mm", gov["governing"]["required"], src, "SRSS", f"{gov['block']} {gov['direction']}")
        if gov["provided_mm"] is not None:
            self._set("drift.separation.provided_mm", gov["provided_mm"], src, "separation_mm", f"{gov['block']} {gov['direction']}")
        else:
            self._unresolve_key("drift.separation.provided_mm", f"{gov['block']} {gov['direction']}: provided separation not given")
        if status == "UNRESOLVED":
            self._unresolve_key("drift.separation.status", "provided separation missing for at least one block/direction")
        else:
            self._set("drift.separation.status", status, src, "provided vs required", "all blocks and directions")

    # ------------------------------------------------------------------ T1: loop tables and totals
    LOOP_TABLE_FORMATS = {
        # field -> python format spec; layout follows the sample report's tables
        "vertical_force_dist": {"wi": ",.2f", "hi": ".3f", "hik": ".4f", "wi_hik": ",.2f", "fi": ".2f", "shear": ".2f"},
        "rayleigh": {"wi": ",.2f", "di_mm": ".3f", "di_m": ".6f", "di2": ".3E", "fi": ".2f", "fi_di": ".4f", "wi_di2": ".4f"},
    }

    def _seismic_patterns(self, e2k_data: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
        """Auto-seismic load pattern per direction from a parsed .e2k (the ULS one unless given): case name, step of
        the zero-eccentricity direction (DIR "X X+ECC X-ECC" -> step 1) and the height exponent k ETABS used."""
        found: dict[str, dict[str, Any]] = {}
        data = self._e2k_data if e2k_data is None else e2k_data
        patterns = [p for p in data.get("load_patterns", []) if p.get("DIR")]
        for direction in ("X", "Y"):
            cands = [p for p in patterns if str(p["DIR"]).split()[0].upper() == direction]
            if len(cands) != 1:
                found[direction] = {"error": f"expected exactly one seismic load pattern with DIR starting '{direction}' "
                                             f"in the ULS .e2k, found {[p.get('LoadPat') for p in cands]}"}
                continue
            pat = cands[0]
            tokens = [t.upper() for t in str(pat["DIR"]).split()]
            if direction not in tokens or pat.get("HEIGHTEXPONENT") in (None, ""):
                found[direction] = {"error": f"seismic pattern {pat.get('LoadPat')}: DIR {pat['DIR']!r} has no "
                                             f"zero-eccentricity '{direction}' step or no HEIGHTEXPONENT"}
                continue
            try:  # the Linear Static case applying the pattern (its name may differ from the pattern's, owner model 2026-12-17)
                case = e2k_cases.static_case_for_pattern(data.get("_load_cases", {}), pat["LoadPat"])
            except ValueError as exc:
                found[direction] = {"error": str(exc)}
                continue
            found[direction] = {"case": case, "pattern": pat["LoadPat"], "step": tokens.index(direction) + 1,
                                "k": float(pat["HEIGHTEXPONENT"]),
                                "ecc": float(pat["ECC"]) if pat.get("ECC") not in (None, "") else None,
                                "shear_coefficient": float(pat["SHEARCOEFF"]) if pat.get("SHEARCOEFF") not in (None, "") else None,
                                "filter": f"OutputCase={case}; StepNumber={tokens.index(direction) + 1} "
                                          f"(DIR \"{pat['DIR']}\" of pattern {pat['LoadPat']} in the ULS .e2k)"}
        return found

    def _etabs_units_ok(self) -> str | None:
        """Return an error text unless the extraction manifest says kN-m-C (eUnits 6)."""
        if self._tables_dir is None:
            return "ETABS tables directory not read"
        manifest = self._tables_dir / "extraction_manifest.json"
        if not manifest.exists():
            return f"{self._repo_path(manifest)} not found: CSV units cannot be confirmed"
        units = json.loads(manifest.read_text(encoding="utf-8", errors="replace")).get("present_units_enum")
        if units != ETABS_UNITS_KN_M_C:
            return f"{self._repo_path(manifest)} present_units_enum={units!r}; only {ETABS_UNITS_KN_M_C} (kN-m-C) is supported"
        return None

    def _story_levels(self) -> tuple[list[tuple[str, float]], str | None]:
        """[(story, elevation m)] top-down from 12_Story_Definitions.csv (heights accumulated from Base = 0)."""
        rows = self._csv_rows.get("12_Story_Definitions.csv", [])
        if not rows:
            return [], "tables/12_Story_Definitions.csv missing or empty"
        if not {"Story", "Height"} <= set(rows[0]):
            return [], f"12_Story_Definitions.csv needs columns Story, Height; has {sorted(rows[0])}"
        levels, elevation = [], 0.0
        for row in reversed(rows):  # ETABS lists stories top-down
            height = self._number(row, "Height")
            if height is None:
                return [], f"12_Story_Definitions.csv: non-numeric Height for {row.get('Story')}"
            elevation += height
            levels.append((row["Story"], elevation))
        return list(reversed(levels)), None

    def _fmt_row(self, table: str, row: dict[str, float]) -> dict[str, Any]:
        specs = self.LOOP_TABLE_FORMATS[table]

        def one(value: Any, spec: str) -> str:
            text = format(value, spec)
            # scientific notation as in the sample (6.914E-4, not 6.914E-04)
            return re.sub(r"E([+-])0*(\d)", lambda m: "E" + ("-" if m.group(1) == "-" else "") + m.group(2), text) if "E" in spec else text

        return {k: (one(v, specs[k]) if k in specs and isinstance(v, (int, float)) else v) for k, v in row.items()}

    def _build_loop_tables(self) -> None:
        """Template loop tables (TASKS T1) with real data, and their totals rows."""
        loops = ("table.seismic.vertical_force_dist.rows", "table.modal.rayleigh_x.rows",
                 "table.modal.rayleigh_y.rows")
        error = self._etabs_units_ok()
        levels, level_error = self._story_levels()
        error = error or level_error
        masses = self._csv_rows.get("09_Centers_Mass_Rigid.csv", [])
        forces = self._csv_rows.get("05_Story_Forces.csv", [])
        disps = self._csv_rows.get("33_Story_Max_Avg_Displacements.csv", [])
        if not error:
            for name, rows, cols in (("09_Centers_Mass_Rigid.csv", masses, ("Story", "MassX", "MassY")),
                                     ("05_Story_Forces.csv", forces, ("Story", "OutputCase", "StepNumber", "Location", "VX", "VY")),
                                     ("33_Story_Max_Avg_Displacements.csv", disps, ("Story", "OutputCase", "StepNumber", "Direction", "Average"))):
                if not rows:
                    error = f"tables/{name} missing or empty"
                    break
                missing = [c for c in cols if c not in rows[0]]
                if missing:
                    error = f"tables/{name} lacks column(s) {missing}; has {sorted(rows[0])}"
                    break
        patterns = self._seismic_patterns() if not error else {}
        if error:
            for key in loops + ("totals.wi_kg", "totals.wi_hik", "totals.fi", "totals.fi_di_x", "totals.wi_di2_x",
                                "totals.fi_di_y", "totals.wi_di2_y", "modal.rayleigh_period_x_s", "modal.rayleigh_period_y_s"):
                self._unresolve_key(key, error)
        else:
            g = self.formulas.get("rayleigh_period", {}).get("gravity_m_s2")
            if g is None:
                raise ValueError("config/seismic_formulas.yaml rayleigh_period.gravity_m_s2 is required")
            g = float(g)
            per_dir: dict[str, dict[str, Any]] = {}
            for direction in ("X", "Y"):
                pat = patterns[direction]
                if "error" in pat:
                    per_dir[direction] = {"error": pat["error"]}
                    continue
                mass = {r["Story"]: self._number(r, f"Mass{direction}") for r in masses}
                shear = {r["Story"]: abs(self._number(r, f"V{direction}"))
                         for r in forces if r["OutputCase"] == pat["case"] and r.get("Location") == "Top"
                         and self._number(r, "StepNumber") == pat["step"] and self._number(r, f"V{direction}") is not None}
                disp = {r["Story"]: self._number(r, "Average")
                        for r in disps if r["OutputCase"] == pat["case"] and str(r["Direction"]).upper() == direction
                        and self._number(r, "StepNumber") == pat["step"]}
                gaps = [f"{story}: {what}" for story, _ in levels
                        for what, table in (("Mass" + direction, mass), ("V" + direction, shear), ("Average", disp))
                        if table.get(story) is None]
                if gaps:
                    per_dir[direction] = {"error": f"incomplete ETABS rows for {pat['filter']}: missing {gaps}"}
                    continue
                rows, above = [], 0.0
                for story, elevation in levels:  # top-down: Fi = V(story) - V(story above)
                    fi = shear[story] - above
                    above = shear[story]
                    rows.append({"level": story, "elevation": elevation, "mass_t": mass[story], "fi": fi,
                                 "shear": shear[story], "d": disp[story]})
                per_dir[direction] = {"rows": rows, "pattern": pat}

            src = "computed: tables/09_Centers_Mass_Rigid.csv + tables/05_Story_Forces.csv + tables/33_Story_Max_Avg_Displacements.csv"
            for direction in ("X", "Y"):
                d = direction.lower()
                info = per_dir[direction]
                keys = (f"table.modal.rayleigh_{d}.rows", f"totals.fi_di_{d}", f"totals.wi_di2_{d}", f"modal.rayleigh_period_{d}_s")
                if "error" in info:
                    for key in keys:
                        self._unresolve_key(key, info["error"])
                    continue
                rows = info["rows"]
                out, sum_fd, sum_wd2 = [], 0.0, 0.0
                for r in rows:
                    wi = r["mass_t"] * g
                    fd, wd2 = r["fi"] * r["d"], wi * r["d"] ** 2
                    sum_fd += fd
                    sum_wd2 += wd2
                    out.append(self._fmt_row("rayleigh", {"level": r["level"], "wi": wi, "di_mm": r["d"] * 1000.0,
                                                          "di_m": r["d"], "di2": r["d"] ** 2, "fi": r["fi"],
                                                          "fi_di": fd, "wi_di2": wd2}))
                filt = info["pattern"]["filter"] + f"; Wi = Mass{direction} x g (g = {g} from config/seismic_formulas.yaml)"
                self._set(f"table.modal.rayleigh_{d}.rows", out, src, f"Mass{direction}, V{direction} (Top), Average", filt)
                self._set(f"totals.fi_di_{d}", self._fmt(f"totals.fi_di_{d}", sum_fd), src, "sum Fi*di", filt)
                self._set(f"totals.wi_di2_{d}", self._fmt(f"totals.wi_di2_{d}", sum_wd2), src, "sum Wi*di^2", filt)
                if sum_fd <= 0:
                    self._unresolve_key(f"modal.rayleigh_period_{d}_s", f"Rayleigh {direction}: sum Fi*di is not positive")
                else:
                    period = 2 * math.pi * math.sqrt(sum_wd2 / (g * sum_fd))
                    self._set(f"modal.rayleigh_period_{d}_s", self._fmt(f"modal.rayleigh_period_{d}_s", period), src,
                              "T = 2*pi*sqrt(sum(Wi*di^2) / (g*sum(Fi*di)))", filt)

            # Vertical distribution (X direction, the table's ULS Fi column); Wi in kg = Mass x 1000.
            x = per_dir["X"]
            if "error" in x:
                for key in ("table.seismic.vertical_force_dist.rows", "totals.wi_kg", "totals.wi_hik", "totals.fi"):
                    self._unresolve_key(key, x["error"])
            else:
                k = x["pattern"]["k"]
                out, sum_w, sum_whk, sum_f = [], 0.0, 0.0, 0.0
                for r in x["rows"]:
                    w = r["mass_t"] * 1000.0
                    hk = r["elevation"] ** k
                    sum_w += w
                    sum_whk += w * hk
                    sum_f += r["fi"]
                    out.append(self._fmt_row("vertical_force_dist", {"level": r["level"], "wi": w, "hi": r["elevation"],
                                                                     "hik": hk, "wi_hik": w * hk, "fi": r["fi"],
                                                                     "shear": r["shear"]}))
                filt = x["pattern"]["filter"] + f"; k = HEIGHTEXPONENT {k} of that pattern; hi from 12_Story_Definitions.csv"
                vsrc = src.replace(" + tables/33_Story_Max_Avg_Displacements.csv", " + tables/12_Story_Definitions.csv")
                self._set("table.seismic.vertical_force_dist.rows", out, vsrc, "MassX, VX (Top), Height", filt)
                self._set("totals.wi_kg", self._fmt("totals.wi_kg", sum_w), vsrc, "sum MassX x 1000", filt)
                self._set("totals.wi_hik", self._fmt("totals.wi_hik", sum_whk), vsrc, "sum Wi*hi^k", filt)
                self._set("totals.fi", self._fmt("totals.fi", sum_f), vsrc, "sum Fi (X)", filt)
                y = per_dir["Y"]
                if "rows" in y:
                    sum_fy = sum(r["fi"] for r in y["rows"])
                    if abs(sum_fy - sum_f) > 1e-6 * max(1.0, abs(sum_f)):
                        self.conflicts.append(f"totals.fi: X total {sum_f:.4f} kN differs from Y total {sum_fy:.4f} kN; "
                                              "the template prints one totals.fi in all three tables (X shown)")

        modal = self._csv_rows.get("02_Modal_Mass_Ratios.csv", [])
        cols = ("Case", "Mode", "Period", "UX", "UY", "SumUX", "SumUY")
        if not modal or any(c not in modal[0] for c in cols):
            self._unresolve_key("table.modal.periods_mass_part.rows",
                                f"tables/02_Modal_Mass_Ratios.csv missing or lacks columns {list(cols)}")
        else:
            # ETABS values are printed as exported (the sample prints ETABS' own formatting).
            rows = [{"case": r["Case"], "mode": r["Mode"], "period": r["Period"], "ux": r["UX"], "uy": r["UY"],
                     "sum_ux": r["SumUX"], "sum_uy": r["SumUY"]} for r in modal]
            self._set("table.modal.periods_mass_part.rows", rows, "etabs_csv:tables/02_Modal_Mass_Ratios.csv",
                      ", ".join(cols), "all modal rows, verbatim")

    # ------------------------------------------------------------------ T1: code clauses and limits
    def _resolve_codes(self) -> None:
        registry = self._load_yaml(REGISTRY).get("items") or []
        for entry in registry:
            key = str(entry.get("key", ""))
            if key.startswith("codes.clauses."):
                clause = entry.get("target_clause_2025")
                if clause:
                    self._set(key, str(clause), "config:config/placeholder_registry.yaml", "target_clause_2025",
                              f"mapping_status={entry.get('mapping_status')}")
                else:
                    self._unresolve_key(key, "no target_clause_2025 in config/placeholder_registry.yaml")
        limits = (self._load_yaml(CODE_LIMITS).get("limits") or {})
        for key, spec in limits.items():
            value = self._limit_value(spec)
            if "from" in spec:
                file, _, path = str(spec["from"]).partition("#")
                origin = f"config/{file} {path}"
            else:
                origin = f"config/code_limits.yaml (sample text para {spec.get('sample_text', {}).get('paragraph')})"
            clause = self._get(str(spec.get("clause_key", "")))
            if value is None:
                self._unresolve_key(key, f"config/code_limits.yaml: {spec.get('from') or 'value'} not found")
                continue
            self._set(key, self._fmt(key, float(value)), f"config:{origin}", "value",
                      f"clause {clause} ({spec.get('clause_key')})")

    # ------------------------------------------------------------------ T16: user-supplied images
    def _user_image(self, key: str) -> None:
        """A user image slot: the file images/<key>.<png|jpg|jpeg> next to the workbook (written by the input front
        end, TASKS T16) becomes {"path": ...}; without a file the slot prints [[MISSING: key]]."""
        from src.figure_slots import find_user_image
        folder = getattr(self, "_images_dir", None)
        found = find_user_image(folder, key) if folder is not None else None
        if found is None:
            self._put(key, f"{IMAGE_MISSING_PREFIX} {key}]]")
            where = self._repo_path(folder).replace("\\", "/") if folder is not None else "images/"
            self.key_reasons[key] = (f"user-supplied image slot (TASKS T7, rule D12, config/figure_slots.yaml): no image "
                                     f"file {key}.png/.jpg in {where} (add it in the input front end, TASKS T16)")
            return
        self._put(key, {"path": self._repo_path(found).replace("\\", "/")})
        self.source_details[key] = {"source": "user image", "file": self._repo_path(found).replace("\\", "/"), "column": "", "filter": ""}

    # ------------------------------------------------------------------ T1: every registry key resolved or marked
    def _ensure_registry_coverage(self) -> None:
        entries = self._load_yaml(REGISTRY).get("items") or []
        for key in self.deferred:
            self._put(key, DEFERRED_MARKER)
            self.source_details[key] = {"source": "deferred", "file": "config/deferred.yaml", "column": "",
                                        "filter": self.deferred[key].get("reason", "")}
        for entry in entries:
            key = entry.get("key")
            if not key or key in self.deferred or self._raw_get(key) is not None or entry.get("alias_of"):
                continue
            source = str(entry.get("source", ""))
            if entry.get("type") == "image":
                self._user_image(key)
                continue
            if key in self._excel_missing:
                reason = self._excel_missing[key]
            elif source == "excel":
                from src.input_workbook import exclusion_reason
                reason = exclusion_reason(key) or "no row for this key in the input workbook definition (config/workbook_inputs.yaml)"
            else:
                task = next((t for prefix, t in PENDING_TASKS if key.startswith(prefix)), PENDING_DEFAULT)
                reason = f"not computed: {task}; registry source: {source}"
            self._unresolve_key(key, reason)
        for entry in entries:  # keys that print the same quantity as another key
            alias, target = entry.get("key"), entry.get("alias_of")
            if alias and target and self._raw_get(alias) is None:
                value = self._raw_get(target)
                if value not in (None, UNRESOLVED_VALUE):
                    self._set(alias, value, f"alias of {target}", target, self.sources.get(target, ""))
                elif value == UNRESOLVED_VALUE:
                    self._unresolve_key(alias, f"same quantity as {target}, which is UNRESOLVED: {self.key_reasons.get(target, '')}")

    def _build_table_contexts(self) -> None:
        words = self.config["status_words"]
        h = self._get("building.total_height_m")
        if h is not None:
            self._set("table.seismic.empirical_period", [{"height": h, "unamplified": self._get("modal.empirical_period_unamplified_s"), "amplified": self._get("modal.empirical_period_s")}], "computed: config/seismic_formulas.yaml", "empirical_period", "building.total_height_m")
        rmu, kd = self._rmu(), (float(self._get("drift.kd_value")) if self._get("drift.kd_applied") else 1.0)
        uls_cases = {self._seismic_case(d) for d in "XY"} - {None}
        sls_cases = {self._sls_case(d) for d in "XY"} - {None}

        def mm(row: dict[str, Any], col: str, scale: float) -> Any:
            value = self._number(row, col)
            return UNRESOLVED_VALUE if value is None else value * 1000.0 * scale

        def drift_rows(rows: list[dict[str, Any]], cases: set[str], scale: float, limit: float) -> list[dict[str, Any]]:
            out = []
            for r in rows:
                if r.get("OutputCase") not in cases:
                    continue
                value = self._number(r, "Drift")
                ratio = None if value is None else value * scale
                out.append({"direction": r.get("Direction"), "story": r.get("Story"), "case": r.get("OutputCase"),
                            "step": r.get("StepNumber"), "drift_ratio": UNRESOLVED_VALUE if ratio is None else ratio,
                            "limit": limit, "status": UNRESOLVED_VALUE if ratio is None else (words["pass"] if ratio <= limit else words["fail"])})
            return out

        uls = self._csv_rows.get("33_Story_Max_Avg_Displacements.csv", [])
        sls = self._csv_rows.get("S14_Story_Max_Avg_Displacements.csv", [])
        udr = self._csv_rows.get("04_Story_Drifts.csv", [])
        sdr = self._csv_rows.get("S01_Story_Drifts.csv", [])
        if (uls or udr) and rmu is None:
            for key in ("table.drift.uls_displacement_figures_x_y", "table.drift.uls_story_drift_figures_x_y"):
                self._unresolve_key(key, "Rmu unresolved (cl. 5.5.1.1)")
        else:
            if uls:
                self._set("table.drift.uls_displacement_figures_x_y",
                          [{"direction": r.get("Direction"), "story": r.get("Story"), "case": r.get("OutputCase"), "step": r.get("StepNumber"),
                            "maximum_mm": mm(r, "Maximum", rmu * kd), "average_mm": mm(r, "Average", rmu * kd)}
                           for r in uls if r.get("OutputCase") in uls_cases],
                          "etabs_csv:33_Story_Max_Avg_Displacements.csv", "Maximum/Average x Rmu x kd", f"cases {sorted(uls_cases)}")
            if udr:
                self._set("table.drift.uls_story_drift_figures_x_y", drift_rows(udr, uls_cases, rmu * kd, self._limit("ultimate_story_drift_ratio")),
                          "etabs_csv:04_Story_Drifts.csv", "Drift x Rmu x kd", f"cases {sorted(uls_cases)}; limit cl. 5.5.3")
        if sls:
            self._set("table.drift.sls_displacement_figures_x_y",
                      [{"direction": r.get("Direction"), "story": r.get("Story"), "case": r.get("OutputCase"), "step": r.get("StepNumber"),
                        "maximum_mm": mm(r, "Maximum", kd), "average_mm": mm(r, "Average", kd)}
                       for r in sls if r.get("OutputCase") in sls_cases],
                      "etabs_csv:S14_Story_Max_Avg_Displacements.csv", "Maximum/Average x kd", f"cases {sorted(sls_cases)}")
        if sdr:
            self._set("table.drift.sls_story_drift_figures_x_y", drift_rows(sdr, sls_cases, kd, self._limit("sls_drift_ratio")),
                      "etabs_csv:S01_Story_Drifts.csv", "Drift x kd", f"cases {sorted(sls_cases)}; limit cl. 5.5.3")

    # ------------------------------------------------------------------ T7: results images as data tables
    # Force / length units of an .e2k UNITS line, to N and mm (MPa = N/mm2) and to kN and m (kN/m3).
    E2K_FORCE_TO_N = {"N": 1.0, "KN": 1000.0}
    E2K_LENGTH_TO_MM = {"MM": 1.0, "CM": 10.0, "M": 1000.0}

    def _t7_put_table(self, key: str, rows: list[dict[str, Any]] | None, source: str, reason: str = "",
                      group_cols: dict[str, list[dict[str, Any]]] | None = None) -> None:
        """table.t7.<name> = {available, rows|groups}; numbers formatted by config/figure_slots.yaml. Missing data:
        available false and rows/groups UNRESOLVED with the reason (the template prints the marker)."""
        cfg = self.figure_slots["tables"][key]
        field_name = "groups" if group_cols is not None else "rows"
        if not rows:
            self._set(f"{key}.available", False, source, "data present", reason)
            self._unresolve_key(f"{key}.{field_name}", reason)
            return

        def fmt(row: dict[str, Any], cols: list[dict[str, Any]]) -> dict[str, Any]:
            out = {}
            for c in cols:
                if c["field"] not in row:
                    raise KeyError(f"{key}: row has no field {c['field']!r} ({sorted(row)})")
                v = row[c["field"]]
                out[c["field"]] = format(v, c["format"]) if "format" in c and isinstance(v, (int, float)) else v
            return out
        if group_cols is None:
            value = [fmt(r, cfg["columns"]) for r in rows]
        else:
            value = [{**{k: v for k, v in g.items() if k not in group_cols},
                      **{name: [fmt(r, cols) for r in g[name]] for name, cols in group_cols.items()}} for g in rows]
        self._set(f"{key}.available", True, source, "data present", cfg.get("source", ""))
        self._set(f"{key}.{field_name}", value, source, field_name, cfg.get("source", ""))

    # ------------------------------------------------------------------ T5: beam deflection check
    BEAM_DEFLECTION_KEYS = ("table.design.beam_boundary", "table.design.beam_effective_span",
                            "table.design.beam_overall_depth", "table.design.beam_effective_depth",
                            "table.design.beam_basic_ld_ratio", "table.design.beam_ast_req", "table.design.beam_ast_prov",
                            "table.design.beam_pt", "table.design.beam_fs", "table.design.beam_mod_factor",
                            "table.design.beam_permissible_ld", "table.design.beam_provided_ld",
                            "table.design.beam_check_result")

    BEAM_DEFLECTION_LABELS = {
        "table.design.beam_boundary": "Boundary condition of beam", "table.design.beam_effective_span": "Effective span (L)",
        "table.design.beam_overall_depth": "Overall depth (D)", "table.design.beam_effective_depth": "Effective depth (d)",
        "table.design.beam_basic_ld_ratio": "Basic L/d (IS 456 cl. 23.2.1)", "table.design.beam_ast_req": "Ast required",
        "table.design.beam_ast_prov": "Ast provided", "table.design.beam_pt": "pt", "table.design.beam_fs": "fs",
        "table.design.beam_mod_factor": "Modification factor (Fig. 4)", "table.design.beam_permissible_ld": "Permissible L/d",
        "table.design.beam_provided_ld": "Provided L/d", "table.design.beam_check_result": "Check"}

    BEAM_ITEM_OF = {  # value key -> its computed item text key (Table 14 column 0)
        "table.design.beam_effective_depth": "table.design.beam_item_d", "table.design.beam_basic_ld_ratio": "table.design.beam_item_basic",
        "table.design.beam_ast_req": "table.design.beam_item_ast_req", "table.design.beam_ast_prov": "table.design.beam_item_ast_prov",
        "table.design.beam_pt": "table.design.beam_item_pt", "table.design.beam_fs": "table.design.beam_item_fs",
        "table.design.beam_mod_factor": "table.design.beam_item_mod", "table.design.beam_permissible_ld": "table.design.beam_item_perm",
        "table.design.beam_provided_ld": "table.design.beam_item_prov"}

    def _build_beam_deflection(self) -> None:
        """Span/depth check of every beam per IS 456 cl. 23.2 (TASKS T5, src/beam_deflection.py); Table 14 prints
        the governing beam (largest provided / permissible L/d, owner 2026-12-17)."""
        import src.beam_deflection as bd
        src = "computed: src/beam_deflection.py + config/is456.yaml (TASKS T5)"
        try:
            res = self._beam_deflection(bd)
        except bd.Unresolved as e:
            for key in (*self.BEAM_DEFLECTION_KEYS, *self.BEAM_ITEM_OF.values(), "table.design.beam_deflection_check"):
                self._unresolve_key(key, f"beam deflection check: {e}")
            return
        for u in res["unresolved"]:
            self._unresolved(f"beam deflection check: {u['beam']}: {u['reason']}")
        g = res["governing"]
        if g is None:
            for key in (*self.BEAM_DEFLECTION_KEYS, *self.BEAM_ITEM_OF.values(), "table.design.beam_deflection_check"):
                self._unresolve_key(key, "beam deflection check: no beam could be checked (docs/unresolved.md)")
        else:
            words = self.config["status_words"]
            sign = "<" if g["provided"] < g["permissible"] else "=" if g["provided"] == g["permissible"] else ">"
            values = {
                "table.design.beam_boundary": f"{g['support']} (beam {g['beam']}, {g['story']})",
                "table.design.beam_effective_span": f"{g['L_mm']:.0f} mm",
                "table.design.beam_overall_depth": f"{g['D_mm']:.0f} mm",
                "table.design.beam_effective_depth": f"{g['d_mm']:.0f} mm",
                "table.design.beam_basic_ld_ratio": f"{g['basic']:g}",
                "table.design.beam_ast_req": f"{g['ast_req']:.0f} mm²",
                "table.design.beam_ast_prov": f"{g['ast_prov']:.0f} mm²",
                "table.design.beam_pt": f"{g['pt']:.3f} %",
                "table.design.beam_fs": f"{g['fs']:.0f} N/mm²",
                "table.design.beam_mod_factor": f"{g['kt']:.2f}",
                "table.design.beam_permissible_ld": f"{g['permissible']:.1f}",
                "table.design.beam_provided_ld": f"{g['provided']:.2f}",
                "table.design.beam_check_result": f"{g['provided']:.2f} {sign} {g['permissible']:.1f}, "
                                                  f"{words['pass'] if g['ok'] else words['fail']}",
            }
            bars = "+".join(f"{n}-{dia:g}φ" for n, dia in g["bars"])
            items = {
                "table.design.beam_item_d": f"Effective depth, d = D − d_cb = {g['D_mm']:g} − {g['D_mm'] - g['d_mm']:g}",
                "table.design.beam_item_basic": f"Basic L/d ratio (Cl. 23.2.1, {g['support'].lower()})",
                "table.design.beam_item_ast_req": "Ast,req (top at the support, ETABS)" if g["support"] == "Cantilever"
                                                  else "Ast,req (bottom, ETABS)",
                "table.design.beam_item_ast_prov": f"Ast,prov ({bars})",
                "table.design.beam_item_pt": f"% Tension reinforcement provided, pt = 100·Ast,prov/(b·d) = "
                                             f"100×{g['ast_prov']:.0f}/({g['b_mm']:g}×{g['d_mm']:g})",
                "table.design.beam_item_fs": f"fs = 0.58 · fy · (Ast,req / Ast,prov) = 0.58 × {g['fy']:g} × "
                                             f"({g['ast_req']:.0f}/{g['ast_prov']:.0f})",
                "table.design.beam_item_mod": f"Modification factor, from Fig. 4 IS 456 (pt = {g['pt']:.3f} %, fs = {g['fs']:.0f})",
                "table.design.beam_item_perm": f"Permissible L/d = {g['basic']:g} × {g['kt']:.2f}",
                "table.design.beam_item_prov": f"Provided L/d = {g['L_mm']:.0f} / {g['d_mm']:g}",
            }
            for key, value in {**values, **items}.items():
                self._set(key, value, src, "governing beam", f"{g['story']} {g['beam']} ({g['span_rule']})")
            labels = {**self.BEAM_DEFLECTION_LABELS, **{k: items[i] for k, i in self.BEAM_ITEM_OF.items()}}
            self._set("table.design.beam_deflection_check",
                      [{"item": labels[key], "value": values[key]} for key in self.BEAM_DEFLECTION_KEYS],
                      src, "governing beam", f"{g['story']} {g['beam']}: Table 14 rows (Item, Value)")
        rows = [{"story": r["story"], "beam": r["beam"], "section": r["section"], "support": r["support"],
                 "span_rule": r["span_rule"], "L_mm": round(r["L_mm"], 1), "d_mm": r["d_mm"], "basic": r["basic"],
                 "ast_req": round(r["ast_req"], 1), "ast_prov": r["ast_prov"], "pt": round(r["pt"], 4),
                 "fs": round(r["fs"], 2), "kt": round(r["kt"], 4), "permissible": round(r["permissible"], 3),
                 "provided": round(r["provided"], 3), "ok": r["ok"]} for r in res["rows"]]
        self._set("design.beam_deflection", {"rows": rows, "unresolved": res["unresolved"], "excluded": res["excluded"],
                                              "governing": None if g is None else f"{g['story']} {g['beam']}",
                                              "not_ok": [f"{r['story']} {r['beam']}" for r in res["rows"] if not r["ok"]]},
                  src, "all beams", "QA input")

    def _beam_deflection(self, bd: Any) -> dict[str, Any]:
        tables = getattr(self, "_tables_dir", None)
        if tables is None:
            raise bd.Unresolved("ETABS tables directory missing")
        design = (getattr(self, "_excel_inputs", {}) or {}).get("design") or {}
        cover = design.get("beam_effective_cover_mm")
        if cover in (None, ""):
            raise bd.Unresolved("workbook design.beam_effective_cover_mm is empty")
        return bd.check_project(tables, self._e2k_text or "", self._rebar_fy_by_section(bd),
                                design.get("beam_support_default"), design.get("beam_support_overrides") or [],
                                float(cover), lambda a: select_ladder_area(a, DEFAULT_BEAM_LADDER))

    def _rebar_fy_by_section(self, bd: Any) -> dict[str, float]:
        """Frame section -> fy (N/mm2) of its longitudinal rebar material (.e2k)."""
        e2k = self._e2k_data or {}
        units = re.search(r'^\s*UNITS\s+"(\w+)"\s+"(\w+)"', self._e2k_text or "", re.M)
        if not e2k or not units:
            raise bd.Unresolved("ULS .e2k (materials) missing")
        if select_ladder_area is None or DEFAULT_BEAM_LADDER is None:
            raise bd.Unresolved("bar ladder of generate_sls_drift_report.py unavailable")
        mpa = self.E2K_FORCE_TO_N[units.group(1).upper()] / self.E2K_LENGTH_TO_MM[units.group(2).upper()] ** 2
        mats = {m["Material"]: m for m in e2k.get("materials", [])}
        out = {}
        for c in e2k.get("concrete_sections", []):
            mat = mats.get(c.get("LONGBARMATERIAL"))
            if mat is not None and mat.get("FY") not in (None, ""):
                out[c["Section"]] = round(float(mat["FY"]) * mpa, 3)
        return out

    # ------------------------------------------------------------------ T6: slab design
    def _build_slab_design(self) -> None:
        """Slab panels per IS 456 (TASKS T6, src/slab_design.py); the sample's slab sheet (Table 15) prints the
        governing panel (highest utilisation, owner 2026-12-17); every panel is in design.slab_design and the QA."""
        import src.slab_design as sdm
        key = "table.design.slab_design_output"
        src = "computed: src/slab_design.py + config/is456_slab.yaml (TASKS T6)"
        try:
            res = self._slab_design(sdm)
        except sdm.Unresolved as e:
            self._unresolve_key(key, f"slab design: {e}")
            return
        for u in res["unresolved"]:
            self._unresolved(f"slab design: {u['panel']}: {u['reason']}")
        g = res["governing"]
        if g is None:
            self._unresolve_key(key, "slab design: no panel could be designed (docs/unresolved.md)")
        else:
            self._set(key, self._slab_sheet(g), src, "governing panel", f"{g['panel']} ({g['kind']})")
        rows = [{"panel": r["panel"], "kind": r["kind"], "case": r.get("case"), "lx": round(r["lx"], 1),
                 "ly": None if r.get("ly") is None else round(r["ly"], 1), "util": round(r["util"], 4), "ok": r["ok"]}
                for r in res["rows"]]
        self._set("design.slab_design", {"rows": rows, "unresolved": res["unresolved"],
                                         "governing": None if g is None else g["panel"],
                                         "not_ok": [r["panel"] for r in res["rows"] if not r["ok"]]},
                  src, "all panels", "QA input")

    def _slab_design(self, sdm: Any) -> dict[str, Any]:
        tables = getattr(self, "_tables_dir", None)
        if tables is None:
            raise sdm.Unresolved("ETABS tables directory missing")
        if not self._e2k_text:
            raise sdm.Unresolved("ULS .e2k missing")
        design = (getattr(self, "_excel_inputs", {}) or {}).get("design") or {}
        cover, bars = design.get("slab_clear_cover_mm"), design.get("slab_bar_diameters_mm")
        if cover in (None, ""):
            raise sdm.Unresolved("workbook design.slab_clear_cover_mm is empty")
        if bars in (None, ""):
            raise sdm.Unresolved("workbook design.slab_bar_diameters_mm is empty")
        try:
            dias = [float(b) for b in str(bars).replace(";", ",").split(",") if b.strip()]
        except ValueError:
            raise sdm.Unresolved(f"workbook design.slab_bar_diameters_mm {bars!r} is not a list of numbers") from None
        return sdm.design_project(tables, self._e2k_text, float(cover), dias, design.get("slab_edge_overrides") or [])

    def _slab_sheet(self, g: dict[str, Any]) -> dict[str, str]:
        """Formatted values of the sample's slab design sheet for one panel ("—" where a row does not apply)."""
        words = self.config["status_words"]
        ok = lambda b: words["pass"] if b else words["fail"]
        f = lambda v, n: "—" if v is None else f"{v:.{n}f}"
        c = g.get("coeffs") or {}
        out = {"lx": f(g["lx"] / 1000, 2), "ly": f(None if g.get("ly") is None else g["ly"] / 1000, 2),
               "fck": f"{g['fck']:g}", "fy": f"{g['fy']:g}", "dia": f"{g['dia']:g}", "ratio": f(g.get("ratio"), 2),
               "kind": f"{g['kind']} (panel {g['label']}, {g['story']})", "depth_mm": f"{g['D']:g}",
               "depth_status": "DEPTH OK" if g["depth_ok"] else "DEPTH NOT OK", "d": f(g["d"], 0),
               "self_weight": f(g["self_weight"], 3),
               "sdl_label": (" + ".join(dict.fromkeys(g["sdl_patterns"])) or "Superimposed Dead Load") + " =",
               "sdl": f(g["sdl"], 3), "dl": f(g["dl"], 3), "ll": f(g["ll"], 3), "total": f(g["dl"] + g["ll"], 3),
               "factored": f(g["w"], 2), "case": "—" if g.get("case") is None else str(g["case"]),
               "ax_neg": f(c.get("ax_neg"), 3), "ay_neg": f(c.get("ay_neg"), 3), "ax_pos": f(c.get("ax_pos"), 3),
               "ay_pos": f(c.get("ay_pos"), 3), "mx_neg": f(g["m"].get("x_neg"), 2), "my_neg": f(g["m"].get("y_neg"), 2),
               "mx_pos": f(g["m"].get("x_pos"), 2), "my_pos": f(g["m"].get("y_pos"), 2), "d_req": f(g["d_req"], 2),
               "depth_check": ok(g["depth_ok"]), "ast_min": f(g["ast_min"], 0), "v": f(g["V"], 2), "tv": f(g["tv"], 2),
               "pt": f(g["pt_shear"], 2), "tc": f(g["tc"], 2), "k": f(g["k"], 2), "tc_k": f(g["tc_k"], 2),
               "shear_check": ok(g["shear_ok"]), "fs": f(g["fs"], 0), "alpha": f"{g['alpha']:g}", "beta": f"{g['beta']:g}",
               "gamma": f(g["gamma"], 2), "allowable": f(g["allowable"], 1), "actual": f(g["actual"], 1),
               "defl_check": ok(g["defl_ok"]), "d_defl": f(g["d_defl"], 1)}
        for k in ("x_neg", "y_neg", "x_pos", "y_pos"):
            st = g["steel"].get(k)
            out.update({f"{k}_{n}": "—" for n in ("calc", "min", "req", "dia", "s_suggest", "s", "prov")} if st is None else {
                f"{k}_calc": f(st["calc"], 0), f"{k}_min": "OK" if st["min_ok"] else "Min. governs",
                f"{k}_req": f(st["req"], 0), f"{k}_dia": f"{st['dia']:g}", f"{k}_s_suggest": f(st["s_suggest"], 0),
                f"{k}_s": f"{st['s']:g}", f"{k}_prov": f(st["prov"], 0)})
        return out

    # ------------------------------------------------------------------ T15: footing design
    FOUNDATION_TABLES = ("table.foundation.pads", "table.foundation.bearing", "table.foundation.pad_checks",
                         "table.foundation.property_line", "table.foundation.schedule")

    def _build_foundation(self) -> None:
        """Footings per IS 456 with the owner's workbook method (TASKS T15, src/foundation_design.py)."""
        import src.foundation_design as fd
        src = "computed: src/foundation_design.py + config/foundation_design.yaml (TASKS T15)"
        sbc = self._get("foundation.sbc_kn_m2")
        if sbc is not None and sbc != UNRESOLVED_VALUE:
            self._set("foundation.soil_bearing", f"Soil Bearing Capacity is taken as {float(sbc):g} kN/m2",
                      "computed: workbook foundation.sbc_kn_m2", "foundation.sbc_kn_m2", "sample wording of Table 3")
        else:
            self._unresolve_key("foundation.soil_bearing", "foundation.sbc_kn_m2 (safe bearing capacity) is empty")
        try:
            res = self._design_foundation(fd)
        except fd.Unresolved as exc:
            reason = f"footing design (TASKS T15): {exc}"
            for key in ("foundation.type", "table.elements.foundation_desc"):
                self._unresolve_key(key, reason)
            for key in self.FOUNDATION_TABLES:
                self._t7_put_table(key, None, src, reason)
            self._unresolved(reason)
            return
        self.foundation_result = res
        for u in res["unresolved"]:
            self._unresolved(f"footing design: {u['element']}: {u['reason']}")
        for o in res["overlaps"]:
            self.conflicts.append(f"WARNING: isolated footings {o['a']} and {o['b']} overlap by {o['overlap_x']:.2f} x "
                                  f"{o['overlap_y']:.2f} m: combine them (engineer, TASKS T15)")
        rows = fd.report_rows(res)
        for key in self.FOUNDATION_TABLES:
            self._t7_put_table(key, rows[key], src, "no footing designed")
        text, why = fd.foundation_type(res)
        for key in ("foundation.type", "table.elements.foundation_desc"):
            if text is None:
                self._unresolve_key(key, why)
            else:
                self._set(key, text, src, "designed footings", why)
        self._set("foundation.design_summary", {"footings": len(res["isolated"]), "property_line": len(res["property_line"]),
                                                "overlaps": len(res["overlaps"]), "unresolved": len(res["unresolved"]),
                                                "ld_failures": [r["label"] for r in res["isolated"] if not r["ld_ok"]],
                                                "superposition_check": res.get("superposition_check")},
                  src, "result", "QA input")

    def _design_foundation(self, fd: Any) -> dict[str, Any]:
        tables = getattr(self, "_tables_dir", None)
        if tables is None:
            raise fd.Unresolved("ETABS tables directory missing")
        cfg = fd.load_config()
        inputs = getattr(self, "_excel_inputs", {}) or {}
        f_in = inputs.get("foundation") or {}
        for need in ("sbc_kn_m2", "clear_cover_mm", "bar_diameters_mm"):
            if f_in.get(need) in (None, ""):
                raise fd.Unresolved(f"workbook foundation.{need} is empty")
        try:
            bars = [float(b) for b in str(f_in["bar_diameters_mm"]).replace(";", ",").split(",") if b.strip()]
        except ValueError:
            raise fd.Unresolved(f"workbook foundation.bar_diameters_mm {f_in['bar_diameters_mm']!r} is not a list of numbers") from None
        rows = f_in.get("property_line_columns") or []
        pl = [{"label": str(r.get("Base joint label", "")).removesuffix(".0"), "side": r.get("Property line side"),
               "edge_to_face_mm": r.get("Footing edge to column outer face (mm)")} for r in rows]
        if any(v is None or v == "" for r in pl for v in r.values()):
            raise fd.Unresolved("Property Line sheet: a row has an empty cell")
        inc = f_in.get("sbc_increase_eq_pct")
        site = fd.SiteInputs(float(f_in["sbc_kn_m2"]), None if inc in (None, "") else float(inc),
                             float(f_in["clear_cover_mm"]), bars,
                             None if f_in.get("concrete_rate_per_m3") in (None, "") else float(f_in["concrete_rate_per_m3"]),
                             None if f_in.get("steel_rate_per_kg") in (None, "") else float(f_in["steel_rate_per_kg"]), pl)
        load = fd.LoadModel.from_tables(fd._csv(tables, "24_Load_Patterns"), fd._csv(tables, "25_Load_Cases"),
                                        fd._csv(tables, "26_Load_Combinations"), cfg)
        react = fd.Reactions(fd._csv(tables, "37_Joint_Reactions_Cases"))
        check = None
        if (tables / "11_Joint_Reactions.csv").exists():
            check = fd.crosscheck(load, react, fd._csv(tables, "11_Joint_Reactions"),
                                  float(fd._v(cfg["loads"]["superposition_tolerance"])))
        cols = fd.base_columns(tables)
        if not cols:
            raise fd.Unresolved("no column stands on a restrained Base joint (20_Joint_Restraints)")
        fck, fy = self._footing_materials(cols, fd)
        res = fd.design_project(cols, load, react, fd.Materials(fck, fy, cfg), site, cfg)
        res["superposition_check"] = check
        return res

    def _footing_materials(self, cols: dict[str, Any], fd: Any) -> tuple[float, float]:
        """fck and fy of the base columns (.e2k section material and longitudinal rebar material)."""
        e2k = self._e2k_data or {}
        units = re.search(r'^\s*UNITS\s+"(\w+)"\s+"(\w+)"', self._e2k_text or "", re.M)
        if not e2k or not units:
            raise fd.Unresolved("ULS .e2k (materials) missing")
        mpa = self.E2K_FORCE_TO_N[units.group(1).upper()] / self.E2K_LENGTH_TO_MM[units.group(2).upper()] ** 2
        mats = {m["Material"]: m for m in e2k.get("materials", [])}
        frame = {f["Section"]: f for f in e2k.get("frame_sections", [])}
        conc = {f["Section"]: f for f in e2k.get("concrete_sections", [])}
        fck, fy = set(), set()
        for c in cols.values():
            if c.section not in frame or c.section not in conc:
                raise fd.Unresolved(f"column section {c.section!r}: no FRAMESECTION / concrete data in the .e2k")
            fck.add(round(float(mats[frame[c.section]["Material"]]["FC"]) * mpa, 3))
            fy.add(round(float(mats[conc[c.section]["LONGBARMATERIAL"]]["FY"]) * mpa, 3))
        if len(fck) != 1 or len(fy) != 1:
            raise fd.Unresolved(f"base columns use several materials (fck {sorted(fck)}, fy {sorted(fy)}): one footing "
                                "grade per project is supported")
        return fck.pop(), fy.pop()

    def _t7_csv(self, name: str) -> list[dict[str, Any]]:
        return self._csv_rows.get(name, [])

    def _build_t7_tables(self) -> None:
        import pandas as pd
        cfg = self.figure_slots
        words = self.config["status_words"]
        # case names printed in the captions of Figures 18-25
        for d in "XY":
            for kind, case in (("uls", self._seismic_case(d)), ("sls", self._sls_case(d))):
                key = f"analysis.cases.{kind}_{d.lower()}"
                if case is None:
                    self._unresolve_key(key, f"{kind.upper()} seismic case in {d} not identified in the .e2k")
                else:
                    self._set(key, case, "e2k", "LOADPATTERN DIR", f"auto-seismic pattern in {d}")

        # Figures 3 / 4: materials used by the model's sections (.e2k)
        e2k = self._e2k_data or {}
        units = re.search(r'^\s*UNITS\s+"(\w+)"\s+"(\w+)"', self._e2k_text or "", re.M)
        src_e2k = "e2k: $ MATERIAL PROPERTIES"
        if not e2k or not units:
            for key in ("table.t7.concrete_materials", "table.t7.rebar_materials"):
                self._t7_put_table(key, None, src_e2k, "ULS .e2k or its UNITS line missing")
            self._unresolve_key("materials.ld_table.reason", "ULS .e2k missing: project materials unknown")
            self._set("materials.ld_table.applies", False, src_e2k, "fc / fy", "materials unknown")
        else:
            force, length = units.group(1).upper(), units.group(2).upper()
            if force not in self.E2K_FORCE_TO_N or length not in self.E2K_LENGTH_TO_MM:
                raise ValueError(f".e2k UNITS {force} {length}: no conversion defined (N/kN with mm/cm/m)")
            mpa = self.E2K_FORCE_TO_N[force] / self.E2K_LENGTH_TO_MM[length] ** 2
            knm3 = self.E2K_FORCE_TO_N[force] / 1000.0 / (self.E2K_LENGTH_TO_MM[length] / 1000.0) ** 3
            mats = {m["Material"]: m for m in e2k.get("materials", [])}
            concrete_used = {s.get("Material") for s in e2k.get("frame_sections", []) + e2k.get("area_sections", [])}
            rebar_used = {s.get(k) for s in e2k.get("concrete_sections", []) for k in ("LONGBARMATERIAL", "CONFINEBARMATERIAL")}

            def num(m: dict[str, Any], k: str) -> float:
                if k not in m:
                    raise KeyError(f".e2k MATERIAL {m['Material']!r} has no {k}")
                return float(m[k])
            conc = [{"material": n, "fck": num(m, "FC") * mpa, "e": num(m, "E") * mpa, "poisson": num(m, "U"),
                     "unit_weight": num(m, "WEIGHTPERVOLUME") * knm3}
                    for n, m in mats.items() if n in concrete_used and str(m.get("Type")).lower() == "concrete"]
            reb = [{"material": n, "fy": num(m, "FY") * mpa, "fu": num(m, "FU") * mpa, "e": num(m, "E") * mpa,
                    "unit_weight": num(m, "WEIGHTPERVOLUME") * knm3}
                   for n, m in mats.items() if n in rebar_used and str(m.get("Type")).lower() == "rebar"]
            self._t7_put_table("table.t7.concrete_materials", conc, src_e2k, "no concrete material used by a section")
            self._t7_put_table("table.t7.rebar_materials", reb, src_e2k, "no rebar material used by a concrete section")
            ld = cfg["ld_table"]
            if conc and reb:
                fck, fy = {round(c["fck"], 3) for c in conc}, {round(r["fy"], 3) for r in reb}
                applies = fck == {float(ld["concrete_fck_mpa"])} and fy == {float(ld["rebar_fy_mpa"])}
                self._set("materials.ld_table.applies", applies, src_e2k, "FC / FY",
                          f"Ld table of the sample is for fck {ld['concrete_fck_mpa']} / fy {ld['rebar_fy_mpa']} MPa")
                if applies:
                    self._set("materials.ld_table.reason", f"fck {ld['concrete_fck_mpa']} MPa, fy {ld['rebar_fy_mpa']} MPa",
                              src_e2k, "FC / FY", "materials match the Ld table")
                else:
                    self._unresolve_key("materials.ld_table.reason",
                                        f"the Ld table of the sample is worked out for fck {ld['concrete_fck_mpa']} / fy "
                                        f"{ld['rebar_fy_mpa']} MPa; the model uses fck {sorted(fck)} / fy {sorted(fy)} MPa: "
                                        "supply the development-length table for these materials (owner decision T7)")
            else:
                self._set("materials.ld_table.applies", False, src_e2k, "FC / FY", "materials unknown")
                self._unresolve_key("materials.ld_table.reason", "materials of the model unknown")

        # Figures 6-14: load assignments (tables added after the fixtures, config/etabs19_added_tables.yaml)
        pattern_type = {str(r.get("Name")): str(r.get("Type")) for r in self._t7_csv("24_Load_Patterns.csv")}
        reason_missing = ("{f} not in the ETABS tables: the extraction of this project predates TASKS T7 (the sample "
                          "fixtures are never re-extracted, owner decision T7 2026-12-16); re-run main.py extract")
        frame = self._t7_csv("36_Frame_Load_Distributed.csv")
        groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for r in frame:
            groups.setdefault((str(r["Story"]), str(r["LoadPattern"])), []).append(
                {"member": str(r["Label"]), "load_start": float(r["ForceA"]), "load_end": float(r["ForceB"]),
                 "rel_start": float(r["RelDistA"]), "rel_end": float(r["RelDistB"])})
        self._t7_put_table("table.t7.frame_loads",
                           [{"title": f"{pat} ({st} in kN/m)", "rows": rows} for (st, pat), rows in groups.items()],
                           "etabs_csv:36_Frame_Load_Distributed.csv", reason_missing.format(f="36_Frame_Load_Distributed.csv"),
                           group_cols={"rows": cfg["tables"]["table.t7.frame_loads"]["columns"]})
        area = self._t7_csv("35_Area_Load_Uniform.csv")
        kinds = cfg["area_load_types"]
        by_kind: dict[str, dict[tuple[str, str], list]] = {"dead": {}, "live": {}}
        for r in area:
            pat = str(r["LoadPattern"])
            if pat not in pattern_type:
                raise KeyError(f"35_Area_Load_Uniform.csv: load pattern {pat!r} not in 24_Load_Patterns.csv")
            kind = next((k for k, types in kinds.items() if pattern_type[pat] in types), None)
            if kind is None:
                raise ValueError(f"area load pattern {pat!r} has type {pattern_type[pat]!r}, which is in no group of "
                                 "config/figure_slots.yaml area_load_types")
            by_kind[kind].setdefault((str(r["Story"]), pat), []).append({"area": str(r["Label"]), "load": float(r["Load"])})
        for kind in ("dead", "live"):
            self._t7_put_table(f"table.t7.area_{kind}_loads",
                               [{"title": f"{pat} ({st} in kN/m²)", "rows": rows} for (st, pat), rows in by_kind[kind].items()],
                               "etabs_csv:35_Area_Load_Uniform.csv",
                               reason_missing.format(f="35_Area_Load_Uniform.csv") if not area else
                               f"no area load pattern of type {kinds[kind]} in 35_Area_Load_Uniform.csv",
                               group_cols={"rows": cfg["tables"][f"table.t7.area_{kind}_loads"]["columns"]})

        # Figure 15: load cases and mass source
        lc = [r for r in self._t7_csv("25_Load_Cases.csv") if str(r.get("LoadName", "")) not in ("", "nan")]
        # ETABS writes DesignType on the first row of each case only: it is a property of the case
        design_type: dict[str, str] = {}
        for r in lc:
            if str(r.get("DesignType", "")) not in ("", "nan"):
                design_type.setdefault(str(r["Name"]), str(r["DesignType"]))
        lc_rows = [{"case": str(r["Name"]), "design_type": design_type.get(str(r["Name"]), UNRESOLVED_VALUE),
                    "pattern": str(r["LoadName"]), "factor": float(r["LoadSF"])} for r in lc]
        if any(r["design_type"] == UNRESOLVED_VALUE for r in lc_rows):
            raise ValueError("25_Load_Cases.csv: a load case has no DesignType on any of its rows")
        self._t7_put_table("table.t7.load_cases", lc_rows, "etabs_csv:25_Load_Cases.csv",
                           "25_Load_Cases.csv missing or without load patterns")
        self._t7_put_table("table.t7.mass_source",
                           [{"source": str(r["Name"]), "pattern": str(r["LoadPattern"]), "multiplier": float(r["Multiplier"])}
                            for r in self._t7_csv("28_Mass_Source.csv") if str(r.get("LoadPattern", "")) not in ("", "nan")],
                           "etabs_csv:28_Mass_Source.csv", "28_Mass_Source.csv missing or without load patterns")

        # Figure 17: support reactions, one group per combination extracted
        react: dict[str, list] = {}
        for r in self._t7_csv("11_Joint_Reactions.csv"):
            step = str(r.get("StepType", "")) if str(r.get("StepType", "")) not in ("", "nan") else "-"
            react.setdefault(str(r["OutputCase"]), []).append(
                {"joint": str(r["Label"]), "step": step, **{k.lower(): float(r[k]) for k in ("FX", "FY", "FZ", "MX", "MY", "MZ")}})
        self._t7_put_table("table.t7.support_reactions",
                           [{"title": f"Support reactions ({c})", "rows": rows} for c, rows in react.items()],
                           "etabs_csv:11_Joint_Reactions.csv", "11_Joint_Reactions.csv missing",
                           group_cols={"rows": cfg["tables"]["table.t7.support_reactions"]["columns"]})

        # Figures 18-25 and the two drift panels: from the drift tables built above
        for name, ctx_key in (("uls_displacement", "table.drift.uls_displacement_figures_x_y"),
                              ("sls_displacement", "table.drift.sls_displacement_figures_x_y"),
                              ("uls_drift", "table.drift.uls_story_drift_figures_x_y"),
                              ("sls_drift", "table.drift.sls_story_drift_figures_x_y")):
            rows = self._raw_get(ctx_key)
            for d in "XY":
                sel = [r for r in rows if str(r.get("direction")) == d] if isinstance(rows, list) else None
                if sel and any(UNRESOLVED_VALUE in (r.get("maximum_mm"), r.get("drift_ratio")) for r in sel):
                    sel = None
                self._t7_put_table(f"table.t7.{name}_{d.lower()}", sel, f"context:{ctx_key}",
                                   f"{ctx_key} unresolved or without {d} rows")
        crit, util = [], {}
        for kind, ctx_key, limit_key in (("ULS", "table.drift.uls_story_drift_figures_x_y", "ultimate_story_drift_ratio"),
                                         ("SLS", "table.drift.sls_story_drift_figures_x_y", "sls_drift_ratio")):
            rows = self._raw_get(ctx_key)
            if not isinstance(rows, list) or not rows:
                continue
            limit = self._limit(limit_key)
            for d in "XY":
                sel = [r for r in rows if str(r.get("direction")) == d and isinstance(r.get("drift_ratio"), float)]
                if not sel:
                    continue
                worst = max(sel, key=lambda r: r["drift_ratio"])
                crit.append({"check": f"{kind} inter-storey drift, {d}", "case": worst["case"], "story": worst["story"],
                             "value": worst["drift_ratio"], "limit": limit,
                             "status": words["pass"] if worst["drift_ratio"] <= limit else words["fail"]})
                if kind == "SLS":
                    for r in sel:
                        cur = util.setdefault(str(r["story"]), {})
                        cur[d] = max(cur.get(d, 0.0), r["drift_ratio"])
        self._t7_put_table("table.t7.drift_criteria", crit, "context: drift tables", "drift tables unresolved")
        sls_limit = self._limit("sls_drift_ratio")
        rows = [{"story": st, "drift_x": v["X"], "util_x": v["X"] / sls_limit * 100.0, "drift_y": v["Y"],
                 "util_y": v["Y"] / sls_limit * 100.0,
                 "status": words["pass"] if max(v["X"], v["Y"]) <= sls_limit else words["fail"]}
                for st, v in util.items() if "X" in v and "Y" in v]
        self._t7_put_table("table.t7.sls_drift_utilisation", rows, "context:table.drift.sls_story_drift_figures_x_y",
                           "SLS drift table unresolved or without both directions")

        # torsion panel
        det = self._raw_get("irregularity.torsion_details")
        rows = []
        if isinstance(det, dict):
            lim, ext = self._limit("torsional_disp_ratio"), self._limit("torsional_extreme_ratio")
            for d in ("X", "Y"):
                for st in (det.get(d) or {}).get("stories", []):
                    ratio = st.get("ratio")
                    if ratio is None:
                        continue
                    cat = "extreme" if ratio > ext else ("irregular" if ratio > lim else "regular")
                    rows.append({"direction": d, "story": st["story"], "dmax": st["dmax"], "dmin": st["dmin"],
                                 "ratio": ratio, "category": cat})
        self._t7_put_table("table.t7.torsion", rows, "computed: nbc105_drift.torsion_check", "torsion unresolved")

        # column reinforcement and the annex (required steel per storey)
        cols = self._t7_csv("07_Column_Design.csv")
        crow, annex_cols = [], {}
        if cols and select_ladder_area is not None and DEFAULT_COLUMN_LADDER is not None:
            from generate_sls_drift_report import bar_text
            best: dict[tuple[str, str], dict[str, Any]] = {}
            for r in cols:
                text = str(r["RatioRebar"]).strip()
                if not text.endswith("%"):
                    raise ValueError(f"07_Column_Design.csv: RatioRebar={text!r} is not a percentage with '%'")
                pct = float(text[:-1])
                dims = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(r["DesignSect"]))]
                area_mm2 = dims[0] * (dims[1] if len(dims) > 1 else dims[0])
                st, lab = str(r["Story"]), str(r["Label"])
                annex_cols.setdefault(st, []).append({"column": lab, "section": str(r["DesignSect"]),
                                                      "location": str(r["Location"]), "required_pct": pct,
                                                      "required_mm2": pct / 100.0 * area_mm2})
                if (st, lab) not in best or pct > best[(st, lab)]["pct"]:
                    best[(st, lab)] = {"pct": pct, "section": str(r["DesignSect"]), "area": area_mm2}
            min_pct = self._limit("column_steel_min_pct")
            for (st, lab), b in best.items():
                req = max(b["pct"], min_pct) / 100.0 * b["area"]
                pick = select_ladder_area(req, DEFAULT_COLUMN_LADDER)
                crow.append({"story": st, "column": lab, "section": b["section"], "required_pct": b["pct"],
                             "required_mm2": b["pct"] / 100.0 * b["area"],
                             "provided": bar_text(pick[0]) if pick else UNRESOLVED_VALUE,
                             "provided_mm2": pick[1] if pick else UNRESOLVED_VALUE,
                             "provided_pct": pick[1] / b["area"] * 100.0 if pick else UNRESOLVED_VALUE})
            if any(r["provided"] == UNRESOLVED_VALUE for r in crow):
                crow = []
        self._t7_put_table("table.t7.column_reinforcement", crow,
                           "etabs_csv:07_Column_Design.csv + ladder of generate_sls_drift_report.py",
                           "07_Column_Design.csv missing, ladder unavailable, or a column needs more steel than the ladder")
        beams = self._t7_csv("08b_Beam_Flexure_Env.csv")
        zone = {"End-I": "i", "Middle": "m", "End-J": "j"}
        annex_beams: dict[str, dict[str, dict[str, Any]]] = {}
        for r in beams:
            loc = str(r["Location"])
            if loc not in zone:
                raise ValueError(f"08b_Beam_Flexure_Env.csv: Location {loc!r} is not End-I / Middle / End-J")
            b = annex_beams.setdefault(str(r["Story"]), {}).setdefault(
                str(r["Label"]), {"beam": str(r["Label"]), "section": str(r["DesignSect"])})
            for side, colname in (("top", "AsTop"), ("bot", "AsBot")):
                k = f"{side}_{zone[loc]}"
                value = self._number(r, colname)
                if value is None:          # ETABS leaves the cell blank where no combination governs (zero moment)
                    b.setdefault(k, "—")
                    continue
                mm2 = value * 1e6          # ETABS kN-m-C: m2 -> mm2
                b[k] = mm2 if not isinstance(b.get(k), float) else max(b[k], mm2)
        groups_out = []
        levels, story_error = self._story_levels() if (annex_beams or annex_cols) else ([], None)
        if story_error:      # storey order unknown: the table is UNRESOLVED with that reason (not a build stop)
            self._t7_put_table("table.t7.member_steel", None, "etabs_csv:12_Story_Definitions.csv", story_error,
                               group_cols=cfg["tables"]["table.t7.member_steel"]["groups"])
            return
        for st in [s for s, _ in levels if s in annex_beams or s in annex_cols]:
            bl = list(annex_beams.get(st, {}).values())
            missing = [b["beam"] for b in bl if len(b) != 8]
            if missing:
                raise ValueError(f"08b_Beam_Flexure_Env.csv: beams {missing} at {st} lack a Location")
            groups_out.append({"beams_title": f"Required longitudinal reinforcement (mm²) in beams at {st}",
                               "columns_title": f"Required longitudinal reinforcement in columns at {st}",
                               "beams": bl, "columns": annex_cols.get(st, [])})
        if any(not g["beams"] or not g["columns"] for g in groups_out):
            groups_out = []
        self._t7_put_table("table.t7.member_steel", groups_out, "etabs_csv:08b_Beam_Flexure_Env.csv + 07_Column_Design.csv",
                           "beam or column design table missing for a storey",
                           group_cols=cfg["tables"]["table.t7.member_steel"]["groups"])

    def _write_outputs(self, output_dir: Path) -> None:
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "context.json").write_text(json.dumps(self.ctx, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        source_payload = {"etabs_version": self._get("analysis.etabs_version") or UNRESOLVED_VALUE,
                          "source_priority": ["etabs_csv", "e2k", "excel", "computed"],
                          "qa_blocking_issues": list(self.qa_blocking),
                          "values": self.source_details}
        (output_dir / "context_sources.json").write_text(json.dumps(source_payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        conflict_lines = list(self.conflicts)
        if self._get("drift.sls_max_displacement_mm") is not None and self._get("drift.sls_joint_max_displacement_mm") is not None:
            conflict_lines.append("SLS displacement quantities are separate, not a source-priority conflict: S14_Story_Max_Avg_Displacements.csv column Maximum (story maximum; used by the sample report) is drift.sls_max_displacement_mm, while S13_Joint_Displacements.csv column Ux/Uy (joint maximum; cross-reference) is drift.sls_joint_max_displacement_mm.")
        (output_dir / "conflicts.md").write_text("# Context Builder Conflicts\n\n" + ("\n".join(f"- {x}" for x in conflict_lines) if conflict_lines else "None.") + "\n", encoding="utf-8")
        (output_dir / "unresolved.md").write_text("# Context Builder Unresolved Values\n\n" + ("\n".join(f"- {x}" for x in self.unresolved) if self.unresolved else "None.") + "\n", encoding="utf-8")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tables", default="tables"); p.add_argument("--sls-tables", default="sls_tables")
    p.add_argument("--e2k", default="model.e2k"); p.add_argument("--input", default="inputs/Project_Input.xlsx"); p.add_argument("--output", default="projects/sample")
    p.add_argument("--sls-e2k", default=None, help="SLS .e2k (default: the single .e2k in --sls-tables)")
    p.add_argument("--apply-kd", action="store_true", help="apply the deflection scale factor kd of NBC 105:2025 cl. 6.5 to ESM deflections (off by default)")
    p.add_argument("--building-separation", default=None, help="neighbour-building input file for the cl. 5.5.2 separation check")
    args = p.parse_args()
    builder = ContextBuilder(apply_kd=args.apply_kd, separation_input=args.building_separation)
    try:
        ctx = builder.build(args.tables, args.sls_tables, args.e2k, args.input, args.output, sls_e2k_path=args.sls_e2k)
    except OutOfScopeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(f"[OK] context.json written to {args.output}/\n     Keys: {sum(len(v) if isinstance(v, dict) else 1 for v in ctx.values())}\n     Conflicts: {len(builder.conflicts)}\n     Unresolved: {len(builder.unresolved)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
