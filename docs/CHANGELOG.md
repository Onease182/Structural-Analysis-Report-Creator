# Changelog

Changes on branch `autonomous-run`, by task of `docs/TASKS.md`. Commit hashes refer to that branch; details and
decisions are in `docs/PROGRESS.md` and `docs/decisions_taken.md`.

## Template versions

The template version is written into the document properties of `templates/master_template.docx` (and of every
generated report) by `tools/make_template.py` (`TEMPLATE_VERSION`); it is shown in `build_log.md` and the QA report.

| Version | Task | Change |
|---|---|---|
| 1.4.0 | T6 | The slab design sheet (sample table 15, 88 rows) is kept instead of the image slot `figure.design.slab_sheet` and every value cell is filled from `table.design.slab_design_output` (governing panel); the sample-literal sweep skips that table. |
| 1.3.0 | T5 | Table 14 (beam deflection): the item texts with the sample's arithmetic (d = 430 − 35, continuous, 2-12φ, pt / fs / permissible / provided arithmetic) become keys filled with the governing beam's numbers. |
| 1.2.0 | T15 | The four "Design of Foundations" pictures and the footing-schedule picture become footing tables (pads, bearing, checks, property-line options, schedule); Table 3 foundation type, the elements-table foundation row and the bearing remark are filled from the design. |
| 1.1.0 | T7 | Results images of the sample become data tables (45 picture slots of `config/figure_slots.yaml`, located by caption/heading text): material, load, load-case, mass-source, reaction, displacement, drift, torsion and reinforcement tables; user-supplied and deferred image slots; sketches kept; Ld table guarded. |
| 1.0.0 | T13 | First stamped version: the template as of T10 (captions keep their number fields, no empty header/footer parts, sample wording "story/storys" kept, NBC 105:2025 clause wording from the T4 rules). |

## Tasks

- **Menu bat (2026-12-18, owner request):** `Report_Creator.bat` runs the `main.py` steps from a double-click menu. `run_sls_check.legacy.bat` removed (owner request): it extracted from whatever model was open in ETABS, and `main.py` covers every step the report needs; its standalone drift JPG and SCWB sheet scripts stay and run directly.
- **Owner-model fix (2026-12-18)**, found extracting the owner's Maina School model: the seismic load case is the
  Linear Static case that applies the seismic pattern (`src/e2k_cases.py`; its name may differ from the pattern's,
  e.g. pattern EQX-ULS, case EQX). A conditional `Order` field of Floor Object Connectivity was added and then removed
  on the owner's decision: a floor table without `Order` stops the extraction. T17 deferred by the owner (17a kept,
  17b/17c not built).
- **T17a Response spectrum scale factor** (owner 2026-12-17, amends D6): NBC 105:2025 cl. 7.5 check of every
  response spectrum case of the ULS Base Reactions against the ETABS equivalent static base shear of its direction
  (`src/mrsm.py`, `config/nbc105_mrsm.yaml`); context `analysis.mrsm.scale_factor`, QA line in (c). T17b (ETABS
  rescale) and T17c (MRSM report) wait for a model with RS cases.
- **T6 Slab design** (owner 2026-12-17): IS 456 design of every rectangular floor panel (`src/slab_design.py`,
  `config/is456_slab.yaml`): panels and edge conditions from the ETABS floor objects and beams, loads from the slab
  section and the `.e2k` area loads, cl. 22.2 effective spans, Table 26 (two-way), Table 12 (one-way), cantilever
  slabs, flexure / minimum steel / spacing, shear (cl. 40) and span/depth (cl. 23.2) with the spacing reduced until
  the L/d check passes; the sample's slab sheet prints the governing panel; QA line in section (c).
- **T5 Beam deflection check** (owner 2026-12-17): IS 456 cl. 23.2 span/depth check of every beam
  (`src/beam_deflection.py`, rules and clauses in `config/is456.yaml`); effective span per cl. 22.2 from the ETABS
  geometry (column widths at the supports, continuity from in-line beams); Ast required from `08_Beam_Design.csv`,
  provided from the bar ladder (D10); Table 14 shows the governing beam; QA line in section (c). Workbook sheet
  'Beam Supports' filled for the sample's cantilevers and secondary beams. The Fig. 4 formula of TASKS T5 had a sign
  error (corrected, owner).
- **T16 Input front end** (owner 2026-12-17): local Flask page (`python -m src.frontend`, or
  `ReportCreator.exe` from `tools/build_exe.py`) for every user input: settings, every workbook sheet, property-line
  columns on a plan, images, and the run steps with outputs. New image input: `images/<key>.png|.jpg` beside the
  workbook, fitted to the sample picture's box (`templates/image_slots.json`). New dependency `flask`
  (`pyinstaller` only in `requirements-build.txt`).
- **T15 Footing design** (D18 lifted for footings, owner 2026-12-16): `src/foundation_design.py` designs isolated
  pads, and for property-line columns both a combined and a strap-beam footing, per IS 456:2000 with the method of
  the owner's footing workbook corrected to IS 456 (`config/foundation_design.yaml`, every value with its clause,
  engineer review). Loads: joint reactions per load case (new ETABS 19 export `37_Joint_Reactions_Cases`, probed on a
  real ETABS 19 run) superposed with the model's combinations and cross-checked against `11_Joint_Reactions`;
  bearing by Indian working-stress practice (seismic case / 1.5, allowable increase of IS 1893 Table 1 from the
  workbook, no tension). Workbook sheets "Foundation" and "Property Line"; QA section (h) recomputes the soil
  pressures with pandas. The sample fixtures predate the export, so the sample's footing design is UNRESOLVED.
- **T7 Images to data tables** (resumed by the owner after T13): picture slots located by text
  (`src/figure_slots.py`), applied by `tools/make_template.py`; T7 tables built from the ETABS CSV / `.e2k`
  (`src/context_builder.py`); two ETABS 19 load-assignment tables added to the extraction contract from a real
  ETABS 19 probe (`tools/probe_etabs_tables.py`, `config/etabs19_added_tables.yaml`); format round-trips compare
  with the sample after the same slot rules; contract check follows nested loops; `docs/figure_plan.md` lists
  what T7 did with every sample image. Template 1.1.0.
- **T13 Documentation**: README, user guide, developer guide, known limitations, this changelog; template version
  stamp 1.0.0; the image-slot reason no longer refers to a workbook sheet that does not exist.
- **T12 Orchestration** (`6587f9d`): `main.py` / `run_report.bat` with `init-project`, `extract`, `inputs`,
  `context`, `build`, `qa`, `all`; steps skipped when their inputs are unchanged; project config with units (fixed
  kN-m-C) and options (kd, building separation); code limits stay in `config/`.
- **T11 QA report** (`143757d`): `qa.py` writes `build/<NAME>/qa_report.html`; engineering checks recomputed from
  the ETABS data and compared with the report; the build waits for Word to exit before reporting a leftover.
- **T10 Format round-trip** (`9b0d615`): structural round-trip with allowed differences derived from the template
  rules; Word export of the sample compared with the generated PDF; Table 9/12 captions keep their numbering;
  legacy round-trip loophole closed.
- **T9 ETABS extraction** (`902b8ea`): scripts take `--project`; ETABS 19 table contract with exact names, fields
  and headers; version recorded; re-extraction with ETABS 19.0.0 matches the fixtures; hard-coded constants removed.
- **T8 Report builder** (`6f970a1`): docxtpl -> Word fields and TOC -> PDF, with PDF checks; `--strict` mode.
- **T7 Images to tables**: skipped by the owner (`19c0c09`).
- **T6 Slab design, T5 beam deflection**: skipped by the owner.
- **T4 Engineering rules** (`516b16e`): NBC 105:2025 torsion (1.5 / 2.5, extreme not permitted), soft storey, mass
  irregularity, drift limits from one config; scope guard T < Tc; ESM applicability.
- **T3 Tests that test the builder** (`f62ebab`): consistency tests recompute from the CSVs; mutation tests.
- **T2 Workbook** (`a86fd93`, owner review `63b1895`): workbook of genuine user inputs; load assessment from it;
  no rat-trap bond walls.
- **T1 Template/context contract** (`3069cff`): every template reference satisfied by the context, UNRESOLVED
  with a reason, or DEFERRED (foundation).
- **T0 Setup and baseline** (`b4be3e5`).
