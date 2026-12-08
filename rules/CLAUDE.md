# CLAUDE.md - Structural Analysis Report Creator

Repo: https://github.com/Onease182/Structural-Analysis-Report-Creator.git (default branch `main`).
Machine: Windows, Python 3.12, **ETABS 2022 (v20.x) and Microsoft Word installed**. The committed sample
fixtures (`tables/`, `sls_tables/`, the `.e2k` files) were extracted with **ETABS 19.0.0**, so the code
must work with both exports. Quote paths (the owner's folder `E:\Apps\structural report` contains a space).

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

You run **autonomously**. Do not ask questions. Execute `docs/TASKS.md` in order.

1. Work on branch `autonomous-run` (create it from `main` if missing). Commit after every task and
   `git push origin autonomous-run`. When all tasks are done, open a pull request into `main`
   (`gh pr create` if `gh` exists, otherwise leave the pushed branch and say so).
2. Keep `docs/PROGRESS.md` current: one line per task with status (TODO / IN PROGRESS / DONE), the
   commit hash and the date. **At the start of every session, read `docs/PROGRESS.md` and resume at the
   first task that is not DONE.** Never restart finished work.
3. Every decision you make that the task list does not specify goes in `docs/decisions_taken.md`
   (date, task, decision, alternatives, "needs engineer review: yes/no"). Use the safest option:
   prefer `UNRESOLVED` with a reason over a guess.
4. Stop only for a **hard blocker** (no way forward after the self-healing steps below). Then write the
   blocker, what you tried and what is needed to `docs/BLOCKERS.md`, commit, push and finish with a clear
   message. Everything that is not a hard blocker you solve yourself.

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
- **Equivalent static method only.** The models have no response-spectrum case. The ESM-vs-modal scale
  factor is "not applicable"; any scale-factor text becomes conditional and is omitted.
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
- **ETABS version compatibility (19 fixtures, 2022 target machine).** Detect the running ETABS version and
  record it in every extraction manifest and in `docs/context_sources.json`. Look up database tables by
  name against the tables the running ETABS reports as available; if a table or column differs from
  `docs/etabs_csv_columns.md`, fail with a clear message listing what exists (never guess a column).
  The `.e2k` parser must accept both v19 and v20 exports: unknown sections or fields are listed as
  unparsed with a reason, never a crash. The committed v19 fixtures remain the reference for tests. Results
  re-extracted with ETABS 2022 may differ slightly from the v19 results (solver/version differences):
  report such differences as informational, and warn in QA when the fixture version differs from the machine
  version. Do not "fix" fixtures to match a new version.
- Windows: CRLF in `.e2k` files; open text with `encoding="utf-8", errors="replace"`. Paths in docs are
  repo-relative. Close Word/ETABS instances you start; work on temp copies for COM.

## 6. Owner decisions (binding)

| # | Decision |
|---|---|
| D1 | Autonomous run; decisions logged; stop only on hard blockers. |
| D2 | Work on branch `autonomous-run`, push, open a PR. |
| D3 | Machine has Windows + ETABS 2022 (v20) + Word: use real ETABS extraction and Word COM for fields and PDF. Fixtures are ETABS 19; support both (see section 5). |
| D4 | No second-project test is required. Do not restore other projects. |
| D5 | Scope is limited to T < Tc (see scope guard). |
| D6 | Equivalent static only; scale factor not applicable. |
| D7 | Irregularities: compute soft storey / mass / torsion from ETABS data; thresholds must be the ones stated in the sample report's fixed text or in `config/` with a clause. In-plane discontinuity, re-entrant corner and out-of-plane offset are engineer declarations in the workbook. Never emit a default "none observed". |
| D8 | Foundation support wording: computed from `foundation.type` and `foundation.soil_class` through `config/foundation_rules.yaml` (see TASKS T4); flagged for engineer review. |
| D9 | Beam deflection check implemented per IS 456:2000 Cl. 23.2 (see TASKS T5); flagged for engineer review. |
| D10 | Provided steel: keep the bar-selection ladder in `generate_sls_drift_report.py` and report what it gives. |
| D11 | Torsion wording: irregular when ratio > 1.5 (NBC 105:2025 cl. 5.4.2.1), extreme when > 1.8 (cl. 5.4.2.2). Fix any script text that says otherwise. |
| D12 | Results images (drift, displacement, torsion, reinforcement, reactions, modal, etc.) become data tables from the CSVs. Site map, architectural plans, cover and other non-ETABS images remain user-supplied image slots with a visible `[[MISSING: key]]` marker. When unsure, keep the image slot. |
| D13 | T15 slab design sheet is computed per IS 456 (see TASKS T6). |
| D14 | **The final deliverable is a PDF only**, produced through Word. DOCX files are intermediates in `build/` (not committed, not the product). |
| D15 | Done criteria are in `docs/TASKS.md` (T14). |

Accepted differences: SLS values may differ from the sample by up to 0.2 % relative (the SLS model is
regenerated). ULS values are computed from ETABS exports with no tolerance games.

## 7. Key facts about the sample project (for tests and config; not for hard-coding)

Hypothetical project "Chatra Bahadur Ramtel", Damak. 3 storeys x 3175 mm (H = 9.525 m), columns 355 x 355,
beams 250 x 430, slab 125, M20 concrete, HYSD500 steel, Z = 0.35, I = 1, Soil C, Rmu = 4, Omega_u = 1.5,
Omega_s = 1.25, empirical Ta = 0.075 H^0.75 = 0.407 s, x1.25 = 0.508 s, Cd = 0.1458, ESM base shear
240.02 kN, Rayleigh T about 0.602 s (X) / 0.531 s (Y). Case names: EQX-ULS, EQY-ULS, EQX-SLS, EQY-SLS.
Fixtures: `tables/` (ULS CSV + `Chatra Bahadur Ramel_ULS.e2k`), `sls_tables/` (SLS CSV + generated SLS e2k).
CSV headers are listed in `docs/etabs_csv_columns.md`.

## 8. Commands

```
python -m pytest -q                          # full suite
python -m src.context_builder --tables tables --sls-tables sls_tables --e2k "tables/Chatra Bahadur Ramel_ULS.e2k" --input inputs/Project_Input.xlsx --output <dir>
python tools/make_template.py                # rebuild templates/master_template.docx from the sample
python tools/roundtrip.py                    # format round-trip
python tools/check_contract.py               # template/context contract
```

(The orchestration command `main.py` is created in TASKS T12.)
