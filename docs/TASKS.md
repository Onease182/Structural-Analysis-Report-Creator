# TASKS.md - ordered work list

Rules are in `CLAUDE.md` (read it first). Execute the tasks **in order**. After each task: run
`python -m pytest -q`, regenerate the generated docs, update `docs/PROGRESS.md`, commit, push
`autonomous-run`, then STOP at the checkpoint (CLAUDE.md section 2) and wait for the owner. A task is DONE only when all of its acceptance criteria are shown true by command output.
Anything not specified: take the safest option and log it in `docs/decisions_taken.md`; ask at the gates listed in
CLAUDE.md section 2. Deferred items (end of this file) are not worked on.

Current known state (verify, then fix): rendering `templates/master_template.docx` with the real context
(`tables/`, `sls_tables/`, ULS e2k, workbook) is hollow: `context["codes"]` has only `edition`
(no `codes.clauses.*`, `codes.limits.*`); the loop tables
`table.seismic.vertical_force_dist.rows`, `table.modal.rayleigh_x.rows`, `table.modal.rayleigh_y.rows`,
`table.modal.periods_mass_part.rows` are missing; about 24 UNRESOLVED markers appear; the workbook raises
unresolved keys from 62 to 124; the consistency tests never touch the builder; 45 of 55 figure slots are
"UNRESOLVED" in the figure plan (matched by inventory index instead of placeholder name).

---

## T0 - Setup and baseline
- [ ] **Fixture check (first).** Verify `tables/`, `sls_tables/` and the ULS/SLS `.e2k` files in `e2k_models/` exist in the working tree. If they are missing, restore them from git history (`git log --diff-filter=D --name-only` to find the deleting commit, then restore only the CSV/manifest/`.e2k` files, never solver files: the last 3-storey set is commit `d8c3cdd`; `a1a68eb` holds a different 2-storey model and must not be used), commit the restoration and log it in `docs/decisions_taken.md`. Do not regenerate them.
- [ ] **Resume state.** Earlier phases exist (tag `phase2-approved`, `docs/pytest_fresh_clone_part*.txt`). Create `docs/PROGRESS.md` by checking each task below against the repo with commands, marking tasks that already meet their acceptance criteria as DONE (with the verifying command output) and the rest TODO. Do not redo finished work.
- [ ] **Fix collection errors and stray files.** `tests/test_workbook_requirements.py` imports `registry_sheet_defs` from `src.input_workbook`, which no longer exists (restore the function or correct the test and record why). Root-level `test_consistency.py` duplicates `tests/test_consistency.py` with a wrong `ROOT`; root-level `test_make_sls_e2k.py` and `context_builder.py` (differs from `src/context_builder.py`) are misplaced. Move the tests into `tests/`, make the module imports unambiguous, and `git rm --cached scwb_critical_joint.cpython-312.pyc` (add `*.pyc` to `.gitignore`). Pytest must collect with 0 errors.
- [ ] `git fetch origin && git checkout main && git pull`; create/checkout `autonomous-run`.
- [ ] `pip install -r requirements.txt` (add `pywin32` and anything missing); run `python -m pytest -q` and record the baseline in `docs/PROGRESS.md`.
- [ ] Create `docs/PROGRESS.md`, `docs/decisions_taken.md`, `docs/BLOCKERS.md` (empty templates).
- [ ] `tools/detect_environment.py` writes `docs/environment.md` (generated): Python, Windows build, Word version (via COM), installed ETABS version(s) and COM ProgID that works (try `CSI.ETABS.API.ETABSObject`; ETABS 19 is the only supported version, warn if another is found), LibreOffice presence, `pywin32`/`comtypes` versions. If ETABS cannot be started, log why in `docs/BLOCKERS.md` as a non-blocking note and continue with the committed fixtures.
- [ ] Add `.gitattributes` (`* text=auto`), and `.gitignore` entries: `build/`, `__pycache__/`, `~$*`, `*.K_*`, `*.Y0*`, `*.msh`, `*.LOG`, `*.$et`, `*.bak`.
- [ ] Write `tools/record_fresh_clone_pytest.py`: clones the pushed branch to a temp folder, `pip install -r requirements.txt`, runs pytest, writes `docs/pytest_fresh_clone.txt` (commit hash, date, raw output). Use it as the only source of test evidence.
- [ ] **Checkpoint G1:** report the real completion percentage (tasks DONE / total, from `docs/PROGRESS.md`), the pytest baseline, the fixture status and the deferred list, then wait for the owner.
**Done when:** baseline recorded; the script runs and produces the evidence file; G1 reported.

## T1 - Template/context contract (do first)
- [ ] `tools/check_contract.py` + `tests/test_context_contract.py`: parse `templates/master_template.docx` for every `{{ dotted.key }}`, `{%tr for x in dotted.path %}` and `{%p if dotted.key %}`; build the real context; list each reference that is missing, empty or UNRESOLVED.
- [ ] The test fails if: any reference is missing; any loop table has zero data rows; any `codes.*` placeholder renders empty; an UNRESOLVED entry is not listed with a reason in `docs/needs_my_decision.md`.
- [ ] **Deferred keys (foundation halt, D18).** `config/deferred.yaml` lists the registry keys, template paragraphs and tables that depend on foundation work (find them by grep over the registry and template inventory for foundation, footing, bearing, raft, support condition; the seismic soil class is not one of them). The contract test counts them as DEFERRED, not UNRESOLVED; the rendered report shows `[[DEFERRED: foundation]]` there; `docs/deferred.md` is generated from the list. The test fails if `config/deferred.yaml` contains any key that is not foundation-related, or if a deferred key is also supplied a value. Ask the owner (gate c/e) if a placeholder is ambiguous.
- [ ] Context builder supplies: all `codes.clauses.*` (from `target_clause_2025` in `config/placeholder_registry.yaml`), `codes.limits.*` (config + clause citation), and the four loop `.rows` lists with real data (story weights/forces with totals row, Rayleigh X/Y with footer rows, modal periods and mass participation) plus every other table/loop in the template.
- [ ] Generate `docs/contract_report.md` (totals: references / satisfied / unresolved, by section).
**Done when:** contract test green; only owner-decision items remain UNRESOLVED.

## T2 - Workbook cleanup (`src/input_workbook.py`, `inputs/Project_Input.xlsx`)
- [ ] The workbook lists ONLY genuine user inputs. Exclude `table.*`, `codes.clauses.*`, `codes.limits.*` and anything derivable (importance factor from occupancy class + config, etc.). Generate `docs/workbook_exclusions.md` (each exclusion and its source).
- [ ] Fill every row with the sample's own values; refresh stale Example values (e.g. designer example still "Mr. Sachin KC"); mark the file "hypothetical sample".
- [ ] "Irregularity Declarations" sheet: in-plane discontinuity, re-entrant corner, out-of-plane offset (dropdown + note). Do NOT add foundation inputs (foundation work is halted, D18); add the beam/slab design inputs needed by T5/T6 (support type per beam: simple/continuous/cantilever; slab edge conditions override; bar diameters allowed; cover; exposure), and wall/floor-finish inputs for T6 (load assessment).
- [ ] Running the builder with the committed workbook does not add unresolved keys (report counts before/after).
- [ ] The load-assessment table (T6 in the template) reads the workbook (no hard-coded dict in tests); cross-check its values against the context.
**Done when:** builder + workbook gives fewer or equal unresolved keys than without it; tests pass.

## T3 - Tests that test the builder
- [ ] `tests/test_consistency.py`: compare `context.json` values with independent pandas recomputations from the CSVs: ESM base shear = Cd x W; story forces sum to base shear; ULS displacement = ETABS x Rmu; drift = displacement difference / story height; torsion = max / avg; Rayleigh periods; Ta (0.075 H^0.75, x1.25); provided steel >= required and inside limits (column 1-4 %, NBC 105:2025 Annex A 4.2.2).
- [ ] Remove always-true assertions (`Maximum.abs().max()*1000*4.0 > 0`, `Drift.abs() >= 0`) and constants taken from the sample (0.602 / 0.531).
- [ ] Mutation tests: copy the CSVs to a temp dir, perturb one value (a displacement, a mass, a shear), rebuild the context and assert both the context value and the consistency test change/fail.
**Done when:** perturbing any of those inputs makes a test fail.

## T4 - Engineering rules in the builder
- [ ] **4a Scope guard:** compute design T; if `T >= Tc` for the soil class (config), abort the build with `OUT OF SCOPE: T >= Tc; spectrum decay branch not supported`. Unit tests for both sides.
- [ ] **4b Scale factor not applicable:** make scale-factor/response-spectrum statements conditional (`analysis.scale_factor_applicable = false`), via `tools/make_template.py` rules; the paragraphs disappear cleanly (no empty headings, no stray page breaks). Record in `docs/decisions_taken.md`.
- [ ] **4c Irregularity:** soft storey (`10_Story_Stiffness.csv`), mass irregularity (`09_Centers_Mass_Rigid.csv`), torsion (`33_Story_Max_Avg_Displacements.csv`). Take the thresholds from the fixed text of the sample report (extract them by script, quote them in config with the clause) or mark UNRESOLVED; never invent. In-plane, re-entrant, out-of-plane results come from the workbook declarations. The conclusion sentences are variants chosen from the computed/declared result.
- [ ] **4d Foundation wording: HALTED (D18).** Do nothing here: no `config/foundation_rules.yaml`, no `foundation.*` inputs, no support-condition wording. The affected placeholders are handled as DEFERRED in T1.
- [ ] **4e Clause wording fixes:** grep all scripts and templates for clause numbers and compare with `config/placeholder_registry.yaml` (`target_clause_2025`). Fix `generate_sls_drift_report.py` torsion text: irregular if ratio > 1.5 (cl. 5.4.2.1), extreme if > 2.5 (cl. 5.4.2.2, not permitted: revise the configuration). Drift limits cite cl. 5.5.3, deflections cl. 5.5.1.1 (ULS x Rmu) and 5.5.1.2 (SLS).
- [ ] **4g Drift, torsion, separation and kd (integrate the owner-approved work, decision D16).** `config/nbc105_drift.yaml` is the single source for the drift limits (ULS 0.025 with deflections x Rmu, cl. 5.5.1.1; SLS 0.006 unmultiplied, cl. 5.5.1.2; cl. 5.5.3), the torsion ratios (1.5 irregular, 2.5 extreme) and accidental eccentricity 0.05b (cl. 5.6). (a) Remove every other copy of these numbers: `config/formats.yaml` still has `torsional_extreme: 1.8` while root `formats.yaml` has 2.5. Keep one file, have code read the limits from `nbc105_drift.py`/the yaml, and add a test that greps scripts, configs and the template for stale limits. (b) Wire `nbc105_drift.py` into the context builder so the drift, torsion and clause text in the report come from it, not from `generate_sls_drift_report.py` constants. (c) Extreme torsion (ratio > 2.5): report text states it is not permitted and the configuration must be revised; QA is red; log the handling in `docs/decisions_taken.md`. (d) The total-displacement/H figures are information only (`mandatory: false`) and never decide compliance. (e) `kd` (cl. 6.5, Table 6-1) is optional, off by default, applies to ESM deflections only (never to member forces, never to the ULS forces used for design); when switched on, the report states it and it is flagged for engineer review. (f) Building separation (cl. 5.5.2, SRSS, equation marked reconstructed in the code copy): computed only when the engineer supplies a neighbour-building input file; `inputs/building_separation.example.yaml` is an example and is never read as project data. Without the input the keys are UNRESOLVED with the reason, and the report keeps the `needs_engineer_review` note. (g) Mutation tests: perturb a displacement or story height in a temp copy and show the drift and torsion outputs change; set a limit in a temp copy of the yaml and show the verdict flips. Keep `tests/test_drift_checks.py` passing and make sure it tests the builder output.
- [ ] **4h Remaining computable keys:** resolve every registry key with source etabs_api / e2k / computed unless it is an owner decision (list those). Each value in `docs/context_sources.json` has file, column, filter (or e2k section and field).
**Done when:** non-figure UNRESOLVED keys are only owner decisions, each listed with a reason.

## T5 - Beam deflection check per IS 456:2000 (registry keys `table.design.beam_*`)
Columns follow the template table: effective span, overall depth, effective depth, basic L/d, Ast required,
pt, fs, modification factor, permissible L/d, provided L/d, result.
- [x] Basic L/d (Cl. 23.2.1): 7 cantilever, 20 simply supported, 26 continuous (support type from the workbook).
- [x] fs = 0.58 fy (Ast_required / Ast_provided); pt = 100 Ast_provided / (b d); tension modification factor
      `Kt = 1 / (0.225 + 0.00322 fs - 0.625 log10(1/pt))` (corrected by the owner 2026-12-17; the earlier text had `log10(pt)`), limited to 2.0 (the IS 456 Fig. 4 curves); compression-steel factor (Fig. 5) only if
      compression steel is provided; flanged factor 1.0 for rectangular sections.
- [x] Permissible L/d = basic x modification factors; check `provided L/d <= permissible L/d`; wording "Ok"/"Not Ok".
- [x] Ast required from `08_Beam_Design.csv` (`AsTop`/`AsBot`); Ast provided from the bar ladder (D10). Document every formula in `config/is456.yaml` with its clause and mark "needs engineer review".
- [x] Tests: hand-checked example beam (write the arithmetic in the test), mutation test, and a test that a failing beam produces "Not Ok".

## T6 - Slab design per IS 456:2000 (replaces the T15 image slot)
- [x] Panels from the `.e2k` (area objects between beams / grid spans): lx (short), ly (long) clear spans, edge conditions (edge shared with another slab = continuous; boundary edge = discontinuous; override from the workbook).
- [x] One-way if ly/lx > 2, else two-way: bending moment coefficients from IS 456:2000 Annex D, Table 26 (the nine edge-condition cases, ly/lx = 1.0 ... 2.0). Anchor test: interior panel, ly/lx = 1.0 -> alpha_x negative 0.032, positive 0.024 (verify the full table against the standard; mark "needs engineer review").
- [x] Factored load w_u = 1.5 (slab self-weight + finish + live) from the context; M = alpha w_u lx^2.
- [x] Ast from `Mu = 0.87 fy Ast d (1 - Ast fy / (b d fck))`, i.e. `Ast = 0.5 fck/fy [1 - sqrt(1 - 4.6 Mu/(fck b d^2))] b d`; minimum steel 0.12 % of gross area (fy >= 415, Cl. 26.5.2.1); max spacing min(3d, 300) mm main, min(5d, 450) mm distribution; select bar diameter and spacing from the allowed list; check span/depth (Cl. 23.2) and shear (Cl. 40, Table 19 tau_c).
- [x] Reproduce the layout of the sample's slab-design table (columns defined by `table.design.slab_design_output` in the registry) with computed values; numbers will differ from the sample and that is fine.
- [x] Tests: hand-checked panel, Ast formula inverse check (plug Ast back into the moment equation), mutation test.

## T7 - Images to tables
- [ ] Rebuild `docs/figure_plan.md` (generated by `tools/generate_figure_plan.py`) from the template: each `{{ figure.* }}` placeholder paragraph is a slot; caption = adjacent "Figure N: ..." paragraph; section = nearest heading above; match slots to registry keys by **placeholder name** (never by inventory index); list unmatched registry keys and slots.
- [ ] Decide each slot by rule D12: results images (drift, displacement, torsion, reinforcement, reactions, modal, etc.) -> data table from the named CSV, columns and filter (same visual style as the template's existing tables; keep captions and numbering fields); non-ETABS images (cover, site, architectural plans, other user figures) -> user-supplied image slot with `[[MISSING: key]]` marker; when unsure keep the image slot.
- [ ] Apply the changes only through `tools/make_template.py` rules; update the registry (new table keys with columns) and context builder; update `docs/template_replacement_log.md`.
- [ ] The four report images generated by `generate_sls_drift_report.py` stop being used in the report (keep the script working).
**Done when:** contract test green; `docs/figure_plan.md` has no "UNRESOLVED" slot without a reason; heading order in the template is unchanged.

## T8 - Report builder with Word (PDF only)
- [ ] `src/build_report.py --project NAME [--strict]`: build the context, render the template with `docxtpl` (loop rows, conditionals, code-built tables), write `build/<NAME>/<NAME>_Structural_Report.docx` (intermediate), then use Word COM (`pywin32`) on a temp copy to update all fields (TOC, page numbers, cross-references), and export **PDF** to `build/<NAME>/<NAME>_Structural_Report.pdf`. The PDF is the deliverable.
- [ ] `--strict`: fail on missing keys, UNRESOLVED values, empty `codes.*`, or leftover `{{ }}` / `{% %}`. Lenient mode leaves highlighted `[[MISSING: key]]` markers. Always write `build/<NAME>/build_log.md` (generated: keys filled, markers left, sources per value, template version, Word version).
- [ ] Verify the PDF: page count recorded; every heading of the template appears in the PDF text in order; TOC lists every heading; no `{{`, `{%`, registry key names or enum literals in the text; images within margins.
- [ ] Word handling: close Word instances you start; unique temp file names; retry once on COM errors; never touch the user's open documents.
**Done when:** the sample project builds to a PDF without errors; checks above pass.

## T9 - ETABS extraction integration
- [ ] Update `etabs_extract_tables.py`, `etabs_extract_sls_drifts.py`, `etabs_open_sls_model.py`, `make_sls_e2k.py`, `validate_extraction.py`, `generate_sls_drift_report.py`, `generate_etabs_figures.py`, `run_sls_check.bat`: take `--project NAME` and write to `projects/<NAME>/tables`, `projects/<NAME>/sls_tables`; case names, Rmu, Omega, limits and story counts come from the per-project `config.yaml`, not from constants.
- [ ] Rename `run_sls_check.bat` to `run_sls_check.legacy.bat`; mark `generate_structural_report.py` deprecated (docstring + warning, not deleted).
- [ ] **ETABS 19 only.** Make all extraction scripts: (a) connect through the ProgID that `tools/detect_environment.py` found, (b) read and store the ETABS version in the extraction manifests and warn when it is not 19.x, (c) look up database tables via the available-table list of the running ETABS and fail with a clear message (listing existing tables/columns) when a table or column from `docs/etabs_csv_columns.md` is missing or renamed. Add a header-compatibility test: re-extracted CSV headers must equal the documented headers.
- [ ] If ETABS and a model are available, re-extract the sample project into `projects/sample_reextract/` (do not touch `tables/`) and compare with the committed `tables/` and `sls_tables/`: report differences > 1e-6 in `docs/reextraction_check.md` (generated; per file, per column). Investigate and log any difference, changed header or changed row count in `docs/decisions_taken.md`. If ETABS/model is unavailable, mark the ETABS-dependent tests with `@pytest.mark.etabs`, log the reason and continue.
**Done when:** scripts run for a project name; no hard-coded case names / Rmu / storey counts remain (grep proof in `docs/hardcode_audit.md`, generated).

## T10 - Format round-trip (the report must look like the sample)
- [ ] Extend `tools/roundtrip.py` with a structural mode: fixed text identical to the sample; headings, table counts, row structure, fields and section counts equal; differences allowed only inside placeholder positions or in slots changed by T7 (derived from the template, not from an allow-list file). Do not widen `config/roundtrip_allowed.yaml`; fix defects.
- [ ] Export the original sample `.docx` to PDF through Word (temp copy) and compare with the generated PDF: page counts, heading order, headings per page, table of contents entries. Write `docs/format_comparison.md` (generated) with every difference and its reason.
**Done when:** 0 unexpected differences in structure; the format comparison is generated; remaining visual differences are listed.

## T11 - QA report
- [ ] `qa.py --project NAME` -> `build/<NAME>/qa_report.html` (green/amber/red): (a) integrity (leftover tags, key names, TOC, images); (b) contract and consistency results; (c) engineering warnings: modal mass >= 90 % (modes included), SLS drift <= 0.006, ULS drift <= 0.025, torsion 1.5 / 2.5 (2.5 = not permitted), column steel 1-4 %, beam steel limits, story heights equal the `.e2k`, T < Tc, base shear check; (d) model consistency (ULS vs SLS differences as warnings); (e) ETABS version: show the version that produced the data (manifest) and warn when it is not ETABS 19.x or when ULS and SLS data come from different versions; (f) list of items needing engineer review (from `docs/decisions_taken.md`); (g) list of DEFERRED items (foundation) from `docs/deferred.md`.

## T12 - Orchestration
- [ ] `main.py` + `run_report.bat` with resumable subcommands: `init-project`, `extract`, `inputs`, `context`, `build`, `qa`, `all` (skip finished steps unless `--force`). Per-project `projects/<NAME>/config.yaml` (case names, Rmu, Omega, limits, units, options). Clear messages in the order a user acts: open ETABS and save the model -> `extract` -> fill the Excel workbook -> `build` -> read `unresolved.md` and the QA report.
- [ ] `init-project` creates the folder structure, a blank workbook generated from the registry, and a config file.

## T13 - Documentation
- [ ] `README.md`, `docs/USER_GUIDE.md` (engineer workflow, no Python knowledge assumed), `docs/DEVELOPER_GUIDE.md` (add a placeholder / table / figure, rebuild the template, add a check), `docs/CHANGELOG.md`, `docs/KNOWN_LIMITATIONS.md` (T < Tc scope, ESM only, ETABS 19 only, foundation design and checks deferred, IS 456 simplifications, items needing engineer review), template version stamp in the docx document properties.

## T14 - Final acceptance (all shown with raw output from a fresh clone of the pushed branch)
- [ ] `tools/record_fresh_clone_pytest.py`: 0 failures, 0 unexpected skips (only `etabs`-marked tests may skip, with reason).
- [ ] `tools/check_contract.py`: only owner-decision items UNRESOLVED.
- [ ] Structural round-trip: 0 unexpected differences; `docs/format_comparison.md` generated.
- [ ] `python main.py all --project sample` (or the equivalent batch file) produces `build/sample/sample_Structural_Report.pdf` and `qa_report.html`.
- [ ] No sample-specific hard-coding (grep proof), no committed solver files / lock files / `build/`.
- [ ] `docs/decisions_taken.md` lists every default taken with "needs engineer review" flags; `docs/BLOCKERS.md` empty or explained.
- [ ] Ask the owner for approval (gate g). After approval: tag `v0.1.0-rc1`, push branch and tag, open the pull request into `main`.
- [ ] Final message: commit hash, test counts, contract totals, unresolved keys with reasons, QA summary, list of engineer-review items.

## T15 - Footing design (D18 lifted for footings, owner 2026-12-16)
Method: the owner's footing workbook (`Chatra (All Complete Excell ).xlsx`: "Isolated Footing (3)", "Com1",
"Eccentric footing"), corrected to IS 456:2000 where it differs (owner decision): punching perimeter and ks
(cl. 31.6), Table 19 tau_c by steel percentage, fy from the model, biaxial moments. Every value and formula in
`config/foundation_design.yaml` with its clause, flagged for engineer review.
- [x] Extraction: joint reactions per load case (`37_Joint_Reactions_Cases`, ETABS 19 table "Joint Reactions" with only
  the model's load cases selected); added to the contract like T7's tables; `projects/sample_reextract` re-extracted.
- [x] Loads: every service and ULS combination rebuilt from `26_Load_Combinations` (Linear Add) and the case reactions;
  cross-checked with `11_Joint_Reactions` where both exist. Service (bearing): DL + LL (all live cases) at the
  allowable pressure; seismic working-stress combinations of Indian practice (DL + LL +/- EL, DL +/- EL) at the allowable
  pressure increased by the engineer's IS 1893 (Part 1):2016 Table 1 percentage. Self-weight: service P x 1.1 (owner's
  workbook). No tension under a footing (else UNRESOLVED for the engineer).
- [x] Workbook sheet "Foundation": safe bearing capacity, allowable increase with earthquake (%), clear cover, bar
  diameters, property-line columns (joint and side); optional unit rates (concrete per m3, steel per kg) for the
  economic choice.
- [x] `src/foundation_design.py`: isolated pads (size, depth, flexure, one-way shear, punching, development length);
  isolated pads that overlap are flagged; a property-line column gets both a combined footing and a strap-beam
  footing with its nearest interior column, with quantities; the cheaper one (by the unit rates) is proposed,
  otherwise the choice is UNRESOLVED with both shown.
- [x] Report: the deferred foundation picture slots become a footing schedule table and a design-check table; Table 3
  foundation type and the elements-table foundation row filled; deferred list shrinks to the halted items only.
- [x] QA: every footing check; tests recompute the design independently (pandas + hand formulas), reproduce the
  workbook's own example numbers where the formulas are the same, and mutation tests.

## T16 - Input front end (last task, owner 2026-12-16)
One interface for every detail the user must supply (project data, loads, irregularity declarations, foundation
inputs including property-line columns, images). Scope agreed with the owner 2026-12-17: a local web page (Flask) for
the owner's own machine, packaged as an exe; it writes the same workbook, so the pipeline and tests are unchanged.
- [x] `src/frontend/`: pages generated from `config/workbook_inputs.yaml` (every sheet, field and table), project
      settings (`config.yaml`), images, run steps (extract / inputs / context / build / QA / all) with live log and
      output links. Invalid entries refused (nothing written); empty stays empty (UNRESOLVED); no defaults.
- [x] Property line: plan of the base columns from the ETABS tables, click to add, side and edge distance; labels
      (base joints, beams, slabs) checked against the model.
- [x] Image input: `images/<key>.png|.jpg` next to the workbook -> context `{"path"}` -> picture fitted to the
      sample's box (`templates/image_slots.json`, written by `tools/make_template.py`).
- [x] Guards: 127.0.0.1 only; a session token on every POST; committed samples read-only; output files whitelisted.
- [x] `tools/build_exe.py` (PyInstaller, one-folder) -> `build/exe/ReportCreator/ReportCreator.exe`, smoke-tested;
      the exe runs the repository's source (`tools/exe_launcher.py`).
- [x] Tests `tests/test_t16_frontend.py` (driven through the app; checked with openpyxl / yaml / the builder / docx).

---

## T17 - Response spectrum (MRSM) and the cl. 7.5 scale factor (owner 2026-12-17, amends D6) - DEFERRED

**Deferred by the owner 2026-12-18:** response spectrum work is out of scope for now. 17a stays in the code (inactive
for a model without RS cases); 17b and 17c are not built (see Deferred below).

Owner answers (2026-12-17): the tool rescales the RS load cases in ETABS; V = the ETABS EQX/EQY base reaction of the
same model (conflict with the computed ESM V logged); full MRSM report; tests use the owner's Base Reactions rows as a
fixture. Rule: NBC 105:2025 cl. 7.5: when VR (combined modal base shear) < V (ESM), member forces, storey shears and
base reactions of the MRS method are scaled by V/VR; drifts and displacements are not scaled (the ratio form V/VR is
not legible in the available code text: needs engineer review). No model in the repo has an RS case: stages b-c need
a model from the owner before they can be verified.

- [x] **17a Check (no ETABS):** `config/nbc105_mrsm.yaml` (cl. 7.5 with citation); read LinRespSpec cases from
      `03_Base_Reactions.csv` (direction by the larger of FX/FY, pairing RS cases with EQX/EQY by direction); per
      direction V, VR, V/VR, required / satisfied; context keys `analysis.mrsm.*`; `analysis.scale_factor_applicable`
      true when RS cases exist; QA red when VR < V; fixture `tests/fixtures/rs_base_reactions.csv` (owner rows);
      mutation tests (VR >= V gives factor 1 and green; VR < V red; missing EQ pair = error, never a default).
- [ ] **17b ETABS rescale: DEFERRED (owner 2026-12-18).** extract step reads each RS case's scale factor through the ETABS 19
      API, multiplies it by V/VR when VR < V, reruns analysis and concrete design, re-extracts, and records old/new
      factors and both base shears in the extraction manifest; works on a copy of the model, never on the user's file
      unless asked; never scales drifts or displacements (cl. 7.5).
- [ ] **17c MRSM report content: DEFERRED (owner 2026-12-17).** method statement (ESM vs MRSM per
      cl. 3.2), modal mass >= 90 % per direction (cl. 7.x), combination method, the scale-factor table, RS drifts
      (unscaled) beside ESM drifts; template changes only through `tools/make_template.py`; sections stay conditional,
      so the sample (no RS case) renders as today.

## Deferred (do not work on these; ask the owner before starting any of them)
- Raft and pile design, SAFE export, the foundation support-condition wording rule (D8). (Footing design: T15.)
- ETABS 2022 / v20 compatibility (v20 `.e2k` handling, v20 re-extraction comparison).
- A second-project test (decision D4).
- T17b/T17c response spectrum work (owner 2026-12-17/18): rescaling RS cases in ETABS per NBC 105:2025 cl. 7.5 and
  the MRSM report content (method statement, 90 % modal mass, mode combination, scale-factor table, RS drifts,
  make_sls_e2k.py support for RS cases). The 17a check stays in the code.
