# Decisions taken

Format: date | task | decision | alternatives | needs engineer review

- 2026-12-15 | T0 | `origin/autonomous-run` had diverged from `main` (15 vs 12 commits, different fixtures). **Owner chose:** archive it as `archive/autonomous-run-old`, create `autonomous-run` from `main` and force-push. | merge old into new; reset without archive; new branch name | no
- 2026-12-15 | T0 | Python 3.12 is not installed on this machine (only 3.14.5 and Spyder's 3.11). Tests and tools run on Python 3.14.5. | install 3.12 | no
- 2026-12-15 | T0 | `tests/test_workbook_requirements.py` imports `registry_sheet_defs`, removed from `src/input_workbook.py` by upload commit `6d9d9f8` (which replaced 16 src/tests/tools files with older copies). Restored the function and `SHEET_TOPICS` verbatim from `6d9d9f8^`; the test is unchanged. `generate()` is not yet switched to it (workbook rework is T2), so 3 workbook tests still fail honestly. | edit the test to the current API | no
- 2026-12-15 | T0 | Root `test_consistency.py` removed: stale duplicate of `tests/test_consistency.py` with a wrong `ROOT` that asserts `torsional_extreme == 1.8`, contrary to D11 (2.5). | move it | no
- 2026-12-15 | T0 | Root `context_builder.py` removed (duplicate of `src/context_builder.py`, made `import context_builder` ambiguous; nothing imported it). It differed in one place: it converted the ETABS torsion ratio (max/avg) to max/min with `r / (2 - r)` before comparing with the cl. 5.4.2.1 limit, while `src/context_builder.py` uses the ETABS max/avg ratio directly. Which ratio NBC 105:2025 cl. 5.4.2.1 compares with 1.5/2.5 is an engineering question; carried to T4 (gate a/b). The removed code stays in git history (`main`). | keep both files | **yes**
- 2026-12-15 | T0 | Root `test_make_sls_e2k.py` moved to `tests/` (its `parents[1]` now resolves to the repo root). | | no
- 2026-12-15 | T0 | Added `pytest.ini` (`testpaths = tests`, registers the `etabs` marker), `*.pyc` and `*.bak` in `.gitignore`, `pywin32` in `requirements.txt`; untracked `scwb_critical_joint.cpython-312.pyc`. | | no
- 2026-12-15 | T0 | `tools/detect_environment.py`: ETABS 19.0.0 starts through `CSI.ETABS.API.ETABSObject`; ETABS 2016 (16.2.1) is also installed. Recorded as a NOTE, not used. Word 16.0 works via COM; the owner's open Word window shows "Product Activation Failed", which may affect PDF export in T8. | | no
- 2026-12-15 | T0 | `tools/record_fresh_clone_pytest.py` records the commit of the clone (not the local HEAD) and always writes the evidence file; the pytest exit code is recorded in it. | | no
- 2026-12-15 | T0 | Untracked root file `KICKOFF_PROMPT.md` (not created by me) left untouched. | | no
- 2026-12-15 | T0 | Running pytest rewrites tracked files (`config/sample_context.yaml`, `docs/roundtrip_diff.csv`, `docs/roundtrip_report.md`). Not committed from the test run; to be fixed in T3/T10 (tests must write to temp dirs). | | no
