# Progress

Resume point for every session (CLAUDE.md section 2). One line per task: status, commit, date.
Completion: 11 / 15 tasks DONE (T0-T14); T5, T6 and T7 skipped by the owner.

| Task | Status | Commit | Date | Evidence |
|---|---|---|---|---|
| T0 Setup and baseline | DONE | see git log (`T0:` commit) | 2026-12-15 | fixtures present; pytest collects with 0 errors; `docs/environment.md`, `docs/pytest_fresh_clone.txt` generated |
| T1 Template/context contract | DONE | see git log (`T1:` commit) | 2026-12-15 | `python tools/check_contract.py`: 152 references, OK 119, UNRESOLVED 17 (listed with reasons), IMAGE_MISSING 10, DEFERRED 6, MISSING 0, EMPTY 0, PASS; pytest 176 passed |
| T2 Workbook cleanup | DONE | a86fd93, owner review 63b1895 | 2026-12-15 | `python tools/workbook_report.py --baseline-rev cb42611`: unresolved without workbook 52, with workbook 30 (before T2: 33); contract 181 refs, UNRESOLVED 14 (T4/T5); round-trip 0 unexpected; pytest 186 passed |
| T3 Tests that test the builder | DONE | f62ebab | 2026-12-15 | 8 consistency checks vs independent pandas recomputation, 9 mutation tests + 2 failure tests; pytest 198 passed |
| T4 Engineering rules in builder | DONE | 516b16e | 2026-12-16 | contract 190 refs: OK 162, UNRESOLVED 12 (all T5, skipped), IMAGE_MISSING 10, DEFERRED 6, MISSING 0; round-trip 0 unexpected; pytest 225 passed; sample torsion X 2.58 = extreme (QA blocking) |
| T5 Beam deflection IS 456 | DONE | 9be76c6 | 2026-12-17 | owner resumed T5; src/beam_deflection.py + config/is456.yaml (cl. 23.2, cl. 22.2 spans, Fig. 4 fit sign corrected by owner); 38 sample beams Ok (12 hidden excluded), governing Story1 B17 19.45 <= 40.0; Table 14 item texts computed (template 1.3.0); QA line (c); contract 285 refs (OK 253, UNRESOLVED 17, IMAGE_MISSING 14, DEFERRED 1); round-trips PASS; PDF 47 pages, 0 check failures; pytest 422 passed. Fix log: registry table key beam_deflection_check left pending -> filled; generated workbook now has sample Beam Supports rows -> workbook test clears them first; Table 14 labels carried sample arithmetic -> keys |
| T6 Slab design IS 456 | DONE | b87a0ba | 2026-12-17 | owner resumed T6; src/slab_design.py + config/is456_slab.yaml (Table 26 two-way, Table 12 one-way, cantilever slabs, cl. 22.2 spans, flexure/min steel/spacing, shear cl. 40, L/d cl. 23.2); sample 15 panels Ok, 2 UNRESOLVED (not rectangular), governing Story3 F8 cantilever 0.989; slab sheet T15 kept and filled (template 1.4.0); QA line (c); contract 356 refs (OK 325, UNRESOLVED 17, IMAGE_MISSING 13, DEFERRED 1); round-trips PASS; PDF 49 pages, 0 check failures; pytest 443 (442 + 1 fixed). Fix log: literal sweep replaced the slab self-weight 3.175 by the storey height -> sweep skips the slab table; Table 26 ratio < 1 -> lx from effective spans; 3 tests asserted the replaced slab table -> follow REPLACED_TABLES (gate d, logged); T5 fresh clone 1 failure (Word in use by parallel tests here); fresh clone of ae0b615: 442 passed, 1 failed (Word export returned without the PDF, intermittent) -> PDF existence checked and retried (8225124); fresh clone of 8225124: 444 passed |
| T7 Images to tables | DONE | b47d7d9 | 2026-12-16 | owner resumed T7 after T13; 45 picture slots (config/figure_slots.yaml) applied by make_template; template 1.1.0; contract 266 refs (OK 225, UNRESOLVED 18, IMAGE_MISSING 14, DEFERRED 9); structural round-trip 0 unexpected; PDF 58->47 pages, 0 unexplained. Fix log: empty AsTop/AsBot (print "—"); DesignType per case; Word "file corrupted" = guard moved only the Fallback of an mc:AlternateContent (pictures() now counts it once); format_check slotted() mutated the shared sample (now a copy) |
| T8 Report builder (Word, PDF only) | DONE | 6f970a1 | 2026-12-16 | sample -> 51-page PDF (Word 16.0), 0 check failures; --strict exit 1 on 12 T5 keys; pytest 240 passed |
| T9 ETABS extraction integration | DONE | 902b8ea | 2026-12-16 | scripts take --project; ETABS 19 contract (53 tables, exact names); hard-code audit 0 findings; re-extraction with ETABS 19.0.0: all numbers within 1e-6 except a B16 combo tie (same steel); pytest 272 passed |
| T10 Format round-trip | DONE | 9b0d615 | 2026-12-16 | structural mode 0 unexpected (rules derived from make_template); format comparison 58 -> 51 pages, 0 unexplained; pytest 296 passed |
| T11 QA report | DONE | 143757d | 2026-12-16 | qa.py: sample red 2 (extreme torsion), amber 63, green 38; all consistency lines green; pytest 315 passed |
| T12 Orchestration | DONE | 6587f9d | 2026-12-16 | main.py + run_report.bat, resumable steps, init-project; end-to-end run on a throw-away project with own ETABS; pytest 331 passed |
| T13 Documentation | DONE | 496b49d | 2026-12-16 | README, USER_GUIDE, DEVELOPER_GUIDE, KNOWN_LIMITATIONS, CHANGELOG; template version 1.0.0 in docx properties; pytest 333 passed |
| T14 Final acceptance | DONE | f403728 / 291fa3a / 801849d | 2026-12-16 | acceptance on a fresh clone of 801849d (after T7): 8/8 PASS (docs/acceptance_report.md); first run 7/8 (criterion 2 parser, fixed 291fa3a); rerun after T7 7/8 (criterion 8: 13 T7 decision lines in a labelled format, fixed 801849d). QA of the sample is RED by design (extreme torsion 2.58 > 2.5) |
| T15 Footing design | DONE | a9768b1 | 2026-12-16 | D18 lifted for footings (owner); src/foundation_design.py (isolated / combined / strap, IS 456 + owner workbook method); 37_Joint_Reactions_Cases export (ETABS 19 probe, sample_reextract re-extracted, superposition = 11_Joint_Reactions within 0.0002); workbook Foundation / Property Line; template 1.2.0; QA (h); contract 276 refs (OK 232, UNRESOLVED 29, IMAGE_MISSING 14, DEFERRED 1); round-trips PASS; PDF 58->47, 0 unexplained; pytest 381 passed (fresh clone). Fix log: Ld failing at every depth -> plan enlarged step by step; legacy round-trip leaked key names of guarded tables -> missing-data form |
| T16 Input front end | DONE | 5bd9a26 | 2026-12-17 | owner: local Flask page, own machine, exe. src/frontend (pages from config/workbook_inputs.yaml, settings, property-line plan, images, run steps + log + outputs); image input images/<key>.png|jpg fitted to the sample box (templates/image_slots.json); tools/build_exe.py (PyInstaller one-folder, smoke PASS, full pipeline context/build/QA run through the exe, PDF built); contract 276 refs unchanged (OK 232, UNRESOLVED 29, IMAGE_MISSING 14, DEFERRED 1); pytest 404 passed. Fix log: 2 test assertions too loose/wrong (footing row naming, image file name in docx) -> tightened; fresh clone of 5e66269: 403 passed, 1 failed (runner marked a job finished before writing its log; a race the local run missed) -> log written first (6dad5df); fresh clone of 6dad5df: 404 passed |
| T17 Response spectrum / cl. 7.5 scale factor | DEFERRED | 17a ef0b2df; fixes f4d70d8 | 2026-12-18 | owner: RS out of scope for now. 17a (cl. 7.5 check, inactive without RS cases) kept; 17b (ETABS rescale) built and tried on the owner model Maina School, then discarded on the owner's decision; 17c (MRSM report) deferred. Kept from that work: seismic case = Linear Static case applying the pattern (src/e2k_cases.py); conditional Order field of 16b_Floor_Connectivity added, then removed (owner 2026-12-18, da5949e); pytest 459 passed; pytest 460 + 1 Word-contention failure (passes alone; owner Word open during the run); fresh clone of 73d6914: 461 passed |

## T0 log

Fixture check: `tables/` (45 files incl. `Chatra Bahadur Ramel_ULS.e2k`), `sls_tables/` (17 files incl.
`Chatra Bahadur Ramel_SLS.e2k`), `e2k_models/Chatra_bdr_ULS.e2k` present on `main`; no restore needed.

Baseline before T0 fixes (`python -m pytest -q`): collection interrupted, 2 errors:
- `test_consistency.py` (root): FileNotFoundError (wrong `ROOT`).
- `tests/test_workbook_requirements.py`: `ImportError: cannot import name 'registry_sheet_defs' from 'src.input_workbook'`.

Baseline after T0 fixes (`python -m pytest -q`, Python 3.14.5): **14 failed, 140 passed, 0 collection errors.**
Failing (left for later tasks, not loosened):
- `tests/test_evidence_generator.py` (2), `tests/test_golden_sample.py` (1), `tests/test_real_e2k.py` (3),
  `tests/test_roundtrip.py` (2), `tests/test_t6_load_assessment.py` (3), `tests/test_workbook_requirements.py` (3).

Fresh-clone evidence: `docs/pytest_fresh_clone.txt` (generated by `tools/record_fresh_clone_pytest.py`).

## T1 log

- Owner decision: restored the 16 src/tests/tools files from `6d9d9f8^` (commit `da1bd15`): pytest 14 failed/140 passed -> 2 failed/156 passed.
- Owner-run extraction overwrote `tables/`, `sls_tables/` mid-task; output saved to `projects/extraction_2026-12-15/` (untracked), fixtures restored from git.
- Failure 1: `TypeError: list indices must be integers` building `table.modal.periods_mass_part.rows`: old setter stored the table as a list (`_process_modal_mass`); removed it (fix 1).
- Failure 2: 4 tests in `tests/test_context_builder.py`: `ValueError: could not convert string to float: 'UNRESOLVED'`: downstream code read the UNRESOLVED marker as a value; `_get` now treats the marker as no value (fix 1).
- Final: `python tools/check_contract.py` PASS (0 violations); `python -m pytest -q`: 176 passed.

## T2 log

- Failure 1: collection error, `tests/test_workbook_requirements.py` imported the removed `registry_sheet_defs`: test rewritten for the T2 requirements.
- Failure 2: 3 tests in `tests/test_t6_load_assessment.py` used the old 39x6 list and a hard-coded dict: rewritten to read the committed workbook (T2 bullet 5).
- Failure 3: `tests/test_input_workbook.py` blank-workbook check ran on a sample-filled workbook: generates a blank workbook now.
- Failure 4: my T1 test expected the workbook to supply a foundation value: replaced by a direct check that `_set` ignores deferred keys.
- Finding: round-trip report showed 32 unexpected T6 differences while the test passed (T6 exemption): exemption removed, round-trip context fills T6 from the sample's cells -> 0 unexpected.
- Final: pytest 185 passed; contract PASS; round-trip 0 unexpected.

## T3 log

- Owner 2026-12-15: autonomous to the end, T5 and T6 skipped (docs/decisions_taken.md).
- Failure 1: column-steel check: builder read "0.8 %" as 80 % and dropped those columns -> builder fixed (percent sign required, uncovered rows UNRESOLVED).
- Failure 2: torsion mutation did not move the context: builder uses ETABS's Ratio column (CSV priority) -> mutation of Ratio added; mutation of Maximum is caught by the max/avg check.
- Failure 3: ValueError for a bad ratio was swallowed by a catch-all in the CSV loop -> loops now raise with the file named.
- Failure 4: 04 drift mutation expected the stale check to fail; the check reads joint displacements -> only the rebuilt context is expected to fail (test expectation fixed).
- Final: pytest 198 passed.

## T4 log

- Owner 2026-12-16 (gates): mass irregularity ignores the stair-cover roof (Story3) via a workbook declaration; reference mass left open (conservative "smaller mass" configured); root `formats.yaml` deleted; round-trip rules approved for the torsion conclusion paragraph and the 2025 soft-storey wording.
- Finding: with the code basis (max/min joint displacement, centre-of-mass step) the sample is extremely torsionally irregular in X (2.58 at Story2); ETABS max/avg was 1.44.
- Failure 1: torsion mutation did not move the context: two Story2 joints share the minimum -> mutation lowers one joint (x0.8, all steps).
- Failure 2: template rebuild blocked by Word holding `templates/master_template.docx` (not started by me) -> built into `build/` until the owner closed it.
- Failure 3: T4 template anchors matched TOC entries (2 hits) and a caption with a SEQ field -> exact whole-paragraph match; caption by regex.
- Failure 4: in-plane conclusion kept the sample's Heading 4 style (override ran before the T4 pass) -> style overrides re-applied after the T4 pass.
- Failure 5: round-trip 4 unexpected -> owner-approved capital "The" kept; harness sample sentences for diaphragm/out-of-plane/ESM; 2 rules approved by the owner.
- Failure 6: `tools/generate_evidence.py` read YAML without utf-8 -> encoding added.
- Final: pytest 225 passed.

## T8 log

- Owner 2026-12-16: T7 skipped; pypdf approved (gate e).
- Failure 1: heading test compared template headings that contain placeholders with the PDF text -> rendered headings checked against the PDF; template-vs-rendered heading check added to the builder.
- Failure 2: always-true assertion in the Word-closed test -> builder records Word PIDs that survive the build; test asserts none.
- Failure 3: "Windows fatal exception 0x800706be" at CoUninitialize (COM proxies alive after Quit) -> proxies released in a helper and before Quit; the remaining fault (Application proxy release after Quit) removed by running the Word step in a child process with a timeout.
- Final: pytest 240 passed.

## T9 log

- Owner 2026-12-16: rename the .bat (gate c); re-extract by starting own ETABS on a .e2k copy; project config is the source, builder must match; commit only T9 hunks (another session committed beam work c272614 meanwhile); test_rmu rewritten (gate d).
- Failure 1: first re-extraction stopped: contract name "Centers of Mass and Rigidity" vs ETABS "Centers Of Mass And Rigidity" (manifests stored the script's candidate string) -> generator resolves exact names from the saved ETABS table list.
- Failure 2: hard-code audit missed `default="EQX-SLS", help=...` (skipped every line with help=) -> only the help string itself is exempt; audit run on pre-T9 scripts finds 38 constants.
- Failure 3: validator FAIL on the fixtures for tables the model has none of (pre-existing) -> WARN with reason.
- Failure 4: generate_sls_drift_report.py crashed printing Greek letters on cp1252 (pre-existing) -> UTF-8 console streams.
- Failure 5: zero-context patch misplaced hunks when staging around the other session's work -> reset index, staged with 3-line context, compiled the staged blob.
- Failure 6: parse_args created projects/sample/report as a side effect -> mkdir moved to main().

- Final: pytest 272 passed.

## T10 log

- Prototype sample vs template: 7 differences. Owner kept the sample spelling story/storys (2 undeclared registry edits reverted); soft-storey edition wording moved to a declared T4 rule.
- Failure 1: 2 caption SEQ fields lost (Table 9, Table 12) -> field-aware paragraph rewrite in make_template.
- Failure 2: empty header/footer parts created for section 0 -> scrub only existing parts.
- Failure 3: closing the clause_change_exact loophole exposed 2 differences it hid; first placeholder classification was too lenient (a whole-placeholder paragraph matched any text, even "39 rows") -> aligned counterpart only.
- Failure 4: TOC titles carry list-numbering labels ("A.") -> title = optional label + paragraph text.
- Failure 5: mutation test silent: copy.deepcopy of a python-docx Document splits doc.paragraphs and doc.element into two trees -> tests reopen the file.
- Final: pytest 296 passed.

## T11 log

- qa.py written; sample: only red lines are the extreme torsion (2.58, X, Story2) and the builder's blocking issue; every recomputed value equals the context.
- Failure 1: review items from config showed an empty text (node without review_note) -> all scalar fields of the node.
- Failure 2: full suite: test_build_report saw Word PID 9840 alive just after the Word step (passes on rerun) -> Quit() is asynchronous; build waits up to 30 s for its own Word processes before reporting a leftover (2 new tests).

- Final: pytest 315 passed.

## T12 log

- Owner: project config = cases, factors, options; units fixed and checked; no per-project limits.
- main.py all --project sample: inputs ok, context, build, qa (red 2: extreme torsion); second run skips every step (1.2 s).
- Throw-away project t12_demo: init-project -> inputs lists 46 empty cells -> build refuses (no tables) -> extract --own-etabs (own ETABS, owner's PID 6772 untouched) -> all -> QA red 2 / amber 62 / green 39; folder removed.
- Failure 1: inputs step needed a loaded config (fresh project could not check its workbook) -> project folders no longer depend on the config; inputs runs before the config is filled.

- Final: pytest 331 passed.

## T13 log

- Docs written and checked against the code (extraction prompts, strict mode, commands). Test: links, repo paths and main.py commands in the guides exist; template version stamp reaches the report, build log and changelog.
- Finding: no image input exists; the builder's image-slot reason named a non-existent workbook sheet -> wording corrected, limitation documented (owner to decide on an image input).
- Final: pytest 333 passed.
