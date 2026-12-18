# CLAUDE.md - Structural Analysis Report Creator

Repo: https://github.com/Onease182/Structural-Analysis-Report-Creator.git (default branch `main`).
Machine: Windows, Python 3.12, **ETABS 19 (v19.0.0, the only supported version) and Microsoft Word installed**. The committed
sample fixtures (`tables/`, `sls_tables/`, the `.e2k` files) come from the same ETABS 19.0.0. No ETABS 2022/v20 work. Quote paths (the owner's folder `E:\Apps\structural report` contains a space).

## 1. Purpose

Automate the structural analysis and design report (NBC 105:2025, Nepal) so that **the report format
is identical to the master file `Chatra Bahadur Ramtel.docx`** (repo root), and the content comes from
real data:

```
ETABS model -> extraction scripts -> CSV (tables/, sls_tables/) + .e2k
            -> Excel workbook for facts ETABS cannot know (inputs/Project_Input.xlsx)
            -> context.json -> templates/master_template.docx (docxtpl placeholders)
            -> Word (COM) updates fields -> FINAL DELIVERABLE: PDF
```

The sample `.docx` is a **format reference only**. Its numbers are informational; computed values from
the real data are authoritative. The sample is never edited.

## 2. Working mode (read carefully)

You run **semi-autonomously**: work on your own inside a task, but stop at the checkpoint after every task and at the
gates below, and ask the owner. Execute `docs/TASKS.md` in order.

1. Work on branch `autonomous-run` (create it from `main` if missing). Commit after every task and
   `git push origin autonomous-run`. When all tasks are done, ask the owner (gate g), then open a pull request into `main`
   (`gh pr create` if `gh` exists, otherwise leave the pushed branch and say so).
2. Keep `docs/PROGRESS.md` current: one line per task with status (TODO / IN PROGRESS / DONE), the
   commit hash and the date. **At the start of every session, read `docs/PROGRESS.md` and resume at the
   first task that is not DONE.** Never restart finished work.
3. Every decision you make that the task list does not specify goes in `docs/decisions_taken.md`
   (date, task, decision, alternatives, "needs engineer review: yes/no"). Use the safest option:
   prefer `UNRESOLVED` with a reason over a guess.
4. **Checkpoint after every task (stop here).** When a task's acceptance criteria are met: commit, push, update
   `docs/PROGRESS.md`, then STOP and send a summary of at most 10 lines: task, commit hash, test counts from the
   last pytest run, decisions logged that need engineer review, and the next task. Wait for the owner to say
   `continue` (or give changes). Do not start the next task before that. The owner may open a new session
   between tasks; `docs/PROGRESS.md` is the resume point.
5. **Gates: ask before you act.** One short message, at most 4 questions, each with options and your recommended
   option first; then wait. Ask when:
   - (a) a value, limit, clause number or formula with engineering consequence is needed and is not in `config/`,
     the ETABS data, the workbook or the sample's fixed text (never write a guess; offer UNRESOLVED as an option);
   - (b) two sources disagree and the choice changes a number printed in the report;
   - (c) you would delete, move or rename a tracked file, rewrite history, force-push, or touch the sample docx or
     the fixtures;
   - (d) a test must change in a way that alters what it asserts, or a tolerance would change;
   - (e) the work needs something outside the task list: a new engineering check, a new dependency, an ETABS
     version other than 19, or anything under "Deferred" in `docs/TASKS.md`;
   - (f) a failure is still unfixed after 5 attempts (section 3): ask instead of looping;
   - (g) before tagging, opening the pull request, or pushing to any branch other than `autonomous-run`
     (never push to `main`).
   Everything else (naming, refactors inside a task, wording, added tests, generated docs) you decide yourself and
   log in `docs/decisions_taken.md`.
6. If a gate is unanswered, do only work that does not depend on the answer; if nothing is left, stop. A hard
   blocker (no way forward even after asking) goes to `docs/BLOCKERS.md`; commit, push and finish with a clear
   message.

## 3. Self-healing rules (apply on every failure)

When any command, test, contract check, round-trip, build or script fails:

1. Read the real error. Reproduce it with the smallest command.
2. Find the **root cause** in the code or data and fix it there. Then re-run the failing command and the
   full test suite (`python -m pytest -q`).
3. Repeat until green. You may try up to 5 different fixes per failure. Keep a short log of what you
   tried in `docs/PROGRESS.md` under the task.
4. **Never** fix a failure by: loosening a tolerance, deleting or skipping a test (except the `etabs`
   marker when ETABS/COM is genuinely unavailable), widening an allow-list, relabelling a failure as a pass
   ("PASS*" is forbidden), special-casing the sample project, hard-coding an expected value into
   code, or catching an exception and returning a default.
5. If a test itself is wrong (for example it compares a value with itself or asserts something always
   true), fix the test and record it in `docs/decisions_taken.md`.
6. If the cause is outside the repo (missing Python package, Word/ETABS COM problems, file locks), fix
   the environment: `pip install` what is needed, add it to `requirements.txt`, close stray Word/ETABS
   processes, use temp copies of files before COM operations, retry.
7. If an input really is missing or ambiguous, do not invent it: set the key to `UNRESOLVED`, list it in
   `unresolved.md` with the reason, and continue.

## 4. Non-negotiable engineering rules

- **Never invent engineering values.** A value comes from (a) ETABS CSV/API, (b) the `.e2k`, (c) the Excel
  workbook, (d) a documented formula with its code clause in `config/`, or it is `UNRESOLVED`. No silent
  defaults (`or 0`, `or 1`, a fallback Rmu). Missing column/file = clear error.
- Source priority when sources disagree: **ETABS CSV > .e2k > Excel > computed**. Log every conflict in
  `docs/conflicts.md` (generated). Never choose silently.
- Formulas, limits and clause numbers live in `config/*.yaml` with citations; never hard-code them in code.
- **Scope guard:** the tool supports only buildings whose design period **T < Tc** of the soil class
  (Soil C: Tc = 1.0 s, spectral plateau Ch = 2.5). If T >= Tc, stop the build with the message
  `OUT OF SCOPE: T >= Tc; spectrum decay branch not supported` (non-zero exit, no report).
- **Equivalent static method** for the report. Response spectrum (owner 2026-12-17, TASKS T17): when the ULS model has
  response spectrum cases, the NBC 105:2025 cl. 7.5 scale factor V/VR applies (`config/nbc105_mrsm.yaml`); without
  them (the sample) the scale factor is "not applicable" and its text is omitted.
- **Foundation design: halt lifted for TASKS T15 (decision D18, 2026-12-16).** In scope: isolated pad footings,
  combined footings and eccentric (strap-beam) footings designed per IS 456:2000 with the method of the owner's
  footing workbook (`Chatra (All Complete Excell ).xlsx`, sheets "Isolated Footing (3)", "Com1", "Eccentric footing")
  corrected to IS 456 where they differ; bearing check on service reactions with the Indian working-stress practice
  (seismic combinations against the increased allowable pressure of IS 1893 (Part 1):2016, increase entered by the
  engineer); `foundation.*` workbook inputs; values and formulas in `config/foundation_design.yaml` with clauses.
  Still halted: raft and pile design, SAFE export, the foundation support-condition wording rule (D8). Keys that
  stay halted remain `DEFERRED` (`config/deferred.yaml`, `[[DEFERRED: foundation]]` in the report). The **seismic
  site soil class** of NBC 105 (Table 4-2, needed for Tc and Ch) is not foundation work and stays in scope.
- Do not rely on memory for NBC 105:2025 or IS 456 numbers that are not in `config/` or the sample's fixed
  text. If you must use one, put it in `config/` with the clause and mark "needs engineer review".
- ULS and SLS models: the **ULS model is the reference** for geometry, sections, materials, loads, mass
  source and design content. The SLS model is generated from the ULS model by `make_sls_e2k.py`
  (beam modifiers 0.35 -> 0.70, column 0.70 -> 0.90, SLS Cd = 0.20 * C(T) / Omega_s) and is used **only** for
  serviceability drift/displacement. Differences between the two models are logged as warnings
  (`docs/model_consistency.md`), never read as design data.

## 5. Quality rules (lessons from earlier mistakes)

- Tests must test the **builder's output**, not themselves. Never compare a value with itself. Never use an
  always-true assertion. Consistency tests recompute from the CSVs independently with pandas and compare
  to `context.json`. Every important check has a **mutation test** (perturb an input in a temp copy ->
  output and test change/fail).
- Every document in `docs/` that reports results (`unresolved.md`, `conflicts.md`,
  `e2k_csv_reconciliation.md`, `model_consistency.md`, `contract_report.md`, `figure_plan.md`,
  `sample_comparison.md`, `roundtrip_report.md`, evidence logs) is **generated by a script from real
  computed data**, with repo-relative paths. No canned prose posing as evidence.
- Test evidence (`docs/pytest_fresh_clone.txt`) is produced by a script that clones the pushed branch into
  a temp folder, installs `requirements.txt`, runs pytest and records the commit hash, date and raw output.
- Context-vs-template **contract test** (`tests/test_context_contract.py`): every `{{ key }}`,
  `{%tr for ... %}` and `{%p if ... %}` in `templates/master_template.docx` must be satisfied by the real
  context, or be an `UNRESOLVED` listed with a reason in `docs/needs_my_decision.md`.
- The sample report's **format** must be preserved: styles, numbering, headers/footers, section breaks,
  captions with auto-numbering fields, TOC, table formatting, image sizes. Template edits are made only through
  `tools/make_template.py` (reproducible), never by hand-editing the docx.
- Do not commit: raw solver files (`*.K_*`, `*.Y0*`, `*.msh`, `*.LOG`, `*.$et`), Word lock files (`~$*`),
  `build/`, `__pycache__`.
- **Never overwrite `tables/`, `sls_tables/`, the committed `.e2k` files or the sample docx.** They are the
  sample project's fixtures. New extractions go to `projects/<name>/tables`, `projects/<name>/sls_tables`.
- **ETABS 19 only.** Record the running ETABS version in every extraction manifest and in
  `docs/context_sources.json`; if it is not 19.x, warn loudly and ask the owner (gate e) before continuing. Look up
  database tables by name against the tables the running ETABS reports as available; if a table or column differs
  from `docs/etabs_csv_columns.md`, fail with a clear message listing what exists (never guess a column). Do not add
  ETABS 2022/v20 handling. The `.e2k` parser handles the v19 format; unknown sections or fields are listed as
  unparsed with a reason, never a crash.
- Windows: CRLF in `.e2k` files; open text with `encoding="utf-8", errors="replace"`. Paths in docs are
  repo-relative. Close Word/ETABS instances you start; work on temp copies for COM.

## 5b. Token discipline

- Read only what the task needs: sections 2-4 of this file plus the task you are on; do not re-read all of
  `docs/TASKS.md` every turn.
- Keep command output short: `python -m pytest -q 2>&1 | tail -30`; `head`, `tail`, `wc -l` for CSVs; never `cat` a
  CSV, xlsx, json inventory or the sample docx. Large generated files (`docs/registry_review_full.md`,
  `docs/template_inventory.json`, `docs/roundtrip_diff.csv`) are opened only by a task that needs them, with
  `grep`/`head`.
- While iterating run only the failing test; run the full suite once at the end of each task and the fresh-clone
  evidence script once per task.
- Do not start subagents unless the owner asks. Prefer small edits over rewriting whole files.

## 6. Owner decisions (binding)

| # | Decision |
|---|---|
| D1 | Semi-autonomous: autonomous inside a task; stop at the checkpoint after every task and at the gates in section 2; decisions logged. |
| D2 | Work on branch `autonomous-run` and push it. Tag and pull request only after the owner approves (gate g). |
| D3 | Machine has Windows + ETABS 19 + Word: use real ETABS extraction and Word COM for fields and PDF. ETABS 19 is the only supported version (D19). |
| D4 | No second-project test is required. Do not restore other projects. |
| D5 | Scope is limited to T < Tc (see scope guard). |
| D6 | Equivalent static only; scale factor not applicable. **Amended 2026-12-17 (TASKS T17):** when the ULS model has response spectrum cases, the NBC 105:2025 cl. 7.5 scale factor V/VR is checked (T17a). Rescaling in ETABS (17b) and MRSM report content (17c) deferred: response spectrum is out of scope for now (owner 2026-12-18). |
| D7 | Irregularities: compute soft storey / mass / torsion from ETABS data; thresholds must be the ones stated in the sample report's fixed text or in `config/` with a clause. In-plane discontinuity, re-entrant corner and out-of-plane offset are engineer declarations in the workbook. Never emit a default "none observed". |
| D8 | HALTED: foundation support-condition wording and rules are out of scope for now (D18 lifted only for T15 footing design). |
| D9 | Beam deflection check implemented per IS 456:2000 Cl. 23.2 (see TASKS T5); flagged for engineer review. |
| D10 | Provided steel: keep the bar-selection ladder in `generate_sls_drift_report.py` and report what it gives. |
| D11 | Torsion wording: irregular when ratio > 1.5 (NBC 105:2025 cl. 5.4.2.1), extreme when > 2.5 (cl. 5.4.2.2): extreme torsional irregularity is not permitted, the configuration must be revised. Single source of the limits: `config/nbc105_drift.yaml` (the earlier value 1.8 was wrong). Fix any script, config or template text that says otherwise. |
| D12 | Results images (drift, displacement, torsion, reinforcement, reactions, modal, etc.) become data tables from the CSVs. Site map, architectural plans, cover and other non-ETABS images remain user-supplied image slots with a visible `[[MISSING: key]]` marker. When unsure, keep the image slot. |
| D13 | T15 slab design sheet is computed per IS 456 (see TASKS T6). |
| D14 | **The final deliverable is a PDF only**, produced through Word. DOCX files are intermediates in `build/` (not committed, not the product). |
| D15 | Done criteria are in `docs/TASKS.md` (T14). |
| D16 | `nbc105_drift.py`, `config/nbc105_drift.yaml`, `inputs/building_separation.example.yaml` and `docs/drift_separation_verification.md` are owner-approved work (clauses 5.5.1-5.5.3, 5.4.2, 5.6, 6.5). Keep and integrate them (TASKS T4g); do not rewrite them from memory. Their `needs_engineer_review` flags (building separation, clause 5.5.2) carry through to the report and the QA. |
| D17 | The sample fixtures (`tables/`, `sls_tables/`, the ULS/SLS `.e2k` files) are required test data. If they are missing from the working tree, restore them from git history, commit `d8c3cdd` (TASKS T0) before anything else; never regenerate them and never delete them. |
| D18 | **Foundation halt lifted for footing design (TASKS T15, owner 2026-12-16):** isolated, combined and strap-beam footings per IS 456 with the owner's workbook method, Indian working-stress bearing practice (IS 1893). Raft, pile, SAFE export and the support-condition wording (D8) stay halted (see section 4). |
| D19 | **ETABS 19 only.** No ETABS 2022/v20 compatibility work, no v20 `.e2k` handling. |
| D20 | **Input front end (TASKS T16) is the last task:** one input interface for every user detail (including property-line columns); until then inputs come from the workbook. |

Accepted differences: SLS values may differ from the sample by up to 0.2 % relative (the SLS model is
regenerated). ULS values are computed from ETABS exports with no tolerance games.

## 7. Key facts about the sample project (for tests and config; not for hard-coding)

Hypothetical project "Chatra Bahadur Ramtel", Damak. 3 storeys x 3175 mm (H = 9.525 m), columns 355 x 355,
beams 250 x 430, slab 125, M20 concrete, HYSD500 steel, Z = 0.35, I = 1, Soil C, Rmu = 4, Omega_u = 1.5,
Omega_s = 1.25, empirical Ta = 0.075 H^0.75 = 0.407 s, x1.25 = 0.508 s, Cd = 0.1458, ESM base shear
240.02 kN, Rayleigh T about 0.602 s (X) / 0.531 s (Y). Case names: EQX-ULS, EQY-ULS, EQX-SLS, EQY-SLS.
Fixtures: `tables/` (ULS CSV and `Chatra Bahadur Ramel_ULS.e2k`, the file the tests use), `sls_tables/` (SLS CSV and
`Chatra Bahadur Ramel_SLS.e2k`), `e2k_models/Chatra_bdr_ULS.e2k` (owner-supplied copy of the same model, ETABS 19.0.0; it differs
from the `tables/` copy only in the header line, one empty section heading and the saved-as lines). Restore point in git history:
commit `d8c3cdd` (CSV and `.e2k` files only, no solver files). Do not use `a1a68eb`: its tables belong to a different 2-storey model.
CSV headers are listed in `docs/etabs_csv_columns.md`.

## 8. Commands

```
python -m pytest -q                          # full suite
python -m src.context_builder --tables tables --sls-tables sls_tables --e2k "tables/Chatra Bahadur Ramel_ULS.e2k" --input inputs/Project_Input.xlsx --output <dir>
python tools/make_template.py                # rebuild templates/master_template.docx from the sample
python tools/roundtrip.py                    # format round-trip
python tools/roundtrip.py --structural       # T10 structural round-trip (docs/roundtrip_structure.md)
python tools/roundtrip.py --format-pdf       # T10 sample vs generated PDF through Word (docs/format_comparison.md)
python tools/check_contract.py               # template/context contract
python -m src.build_report --project sample [--strict]   # context -> DOCX -> Word fields -> PDF in build/sample/
python qa.py --project sample [--no-word] [--strict]      # QA report build/sample/qa_report.html (T11)
python main.py init-project NAME              # T12: new project (folders, blank workbook, config.yaml)
python main.py all --project NAME            # extract (skipped when done), inputs, context, build, qa; --force reruns
python main.py extract --project NAME [--own-etabs]   # ETABS 19 open with the saved model (or own ETABS from model.uls_e2k)
python -m src.frontend                       # T16 input front end in the browser (127.0.0.1)
python tools/build_exe.py --smoke            # T16 build/exe/ReportCreator/ReportCreator.exe (requirements-build.txt)
```

(`run_report.bat` passes its arguments to `main.py`.)
