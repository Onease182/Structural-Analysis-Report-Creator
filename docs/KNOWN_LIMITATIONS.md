# Known limitations

What the tool does not do, and what the responsible engineer must check before a report is issued. The live
lists for a project are in its QA report (`build/<NAME>/qa_report.html`, sections (f) and (g)) and in
`build/<NAME>/context/unresolved.md`.

## Scope

- **Period below the spectral corner: T < Tc.** Only the constant (plateau) branch of the NBC 105:2025 spectrum is
  implemented (soil C: Tc = 1.0 s, Ch = 2.5). If the design period is T >= Tc of the soil class, the build stops
  with `OUT OF SCOPE: T >= Tc; spectrum decay branch not supported`. The equation of the decay branch
  (cl. 4.1(2)) needs the engineer's reading of the printed code first.
- **Equivalent static method only in the report; response spectrum deferred (TASKS T17).** When the ULS model has
  response spectrum cases, the NBC 105:2025 cl. 7.5 check (VR vs the ETABS ESM base shear V, factor V/VR) is computed
  and QA is red while VR < V (T17a). Response spectrum work beyond that check is deferred (owner 2026-12-18): RS
  cases are not rescaled by the tool (the engineer scales them in ETABS), the report has no MRSM content, and a model
  whose RS force and drift cases are separate is not told apart (every RS case is checked). Without RS cases (the
  sample) nothing changes.
- **Models whose floors all have four corners or fewer cannot be extracted yet.** ETABS 19 then leaves the `Order`
  field out of Floor Object Connectivity (seen on the owner's Maina School model, 2026-12-18) and the extraction stops
  on the field check, by the owner's decision (no conditional fields). A model with at least one floor of more than
  four points (as the sample) is extracted normally.
- **RC moment-frame buildings** as in the sample report (format of `Chatra Bahadur Ramtel.docx`). Braces, walls
  and circular sections have no pinned ETABS 19 table yet: the extraction stops if the model has them.
- **ETABS 19 only** (19.0.0 tested). Other versions are refused (extraction) or flagged red (QA). No ETABS 2022 /
  v20 support. ETABS units are fixed to kN-m-C.
- **Windows with Microsoft Word.** Fields, table of contents and the PDF are produced by Word; the PDF is the
  deliverable, the DOCX is an intermediate.
- **ULS model is the reference.** The SLS model is generated from it (stiffness modifiers NBC 105:2025 Table 3-1,
  SLS coefficient 0.20 C(T)/Omega_s) and used only for serviceability drift and displacement. ULS/SLS model
  differences are listed as warnings, never used as design data.

## Deferred or skipped work

- **Footing design (TASKS T15) covers isolated, combined and strap-beam footings only.** Raft and pile design, SAFE
  export and the foundation support-condition wording stay halted (D8, D18): the report prints
  `[[DEFERRED: foundation]]` for those (`docs/deferred.md`). Limits of the footing engine: uniform-depth footings;
  one concrete grade (that of the base columns) and Table 19 / bond values only for the grades in
  `config/foundation_design.yaml` (M20); a column with property lines on two sides (corner) is UNRESOLVED; the
  combined footing is rectangular; quantities omit laps and hooks; the economic choice needs unit rates in the
  workbook. Footing design needs `37_Joint_Reactions_Cases.csv`, which the sample fixtures predate (they are never
  re-extracted, D17): on the sample the footing tables are UNRESOLVED; `projects/sample_reextract` has the table.
- **Beam deflection check (IS 456 cl. 23.2)** (TASKS T5, `src/beam_deflection.py`, `config/is456.yaml`): span/depth
  method only (no calculated deflection); compression-steel and flange factors taken as 1.0; spans over 10 m are
  UNRESOLVED (cl. 23.2.1 (b) reduction not implemented); hidden beams are not checked; a beam without a column at both
  ends needs its support type on the workbook sheet 'Beam Supports'; a rectangular column not aligned with the beam
  axis is UNRESOLVED. The effective-span rules of cl. 22.2 and the Fig. 4 fit are flagged for engineer review.
  Table 14 prints the governing beam only; all beams are in `context.json` (`design.beam_deflection`) and the QA.
- **Slab design (IS 456)** (TASKS T6, `src/slab_design.py`, `config/is456_slab.yaml`): only axis-aligned
  rectangular floor panels (others UNRESOLVED); two-way panels by Annex D Table 26 (restrained corners assumed,
  corner torsion steel not designed), one-way panels by Table 12 (its three-span / 15 % conditions are not checked),
  a panel with one free edge as a cantilever (w l²/2); one bar diameter layer per direction, spacing in 25 mm steps;
  shear with V = w lx / 2 and Table 19 for M20 only; Table 26, Table 12, xu,max/d and k values were entered from
  memory and are flagged for engineer review. The slab sheet prints the governing panel only; every panel is in
  `context.json` (`design.slab_design`) and the QA.
- **Results images are data tables** (TASKS T7, `config/figure_slots.yaml`): the generic sketches of the sample
  (eccentricity, Rayleigh formula, irregularity definitions, ldh formula) stay as fixed pictures; the Ld table is
  printed only for M20 / Fe500 models, otherwise its reason is UNRESOLVED. The load-assignment tables (Figures
  6-14) need `35_Area_Load_Uniform` / `36_Frame_Load_Distributed`, which the sample fixtures predate: the sample
  report shows them UNRESOLVED; a new extraction (`main.py extract`) has them. Support reactions are printed for
  every combination extracted. The model does define "1.5DL+1.5LL" (the sample caption's combination), but the
  extraction's reaction list (`cases.reaction_combo_keywords`) does not include it, so its reactions are not printed.
- **Images are user files** (TASKS T16): an image slot (cover figure, plan and section, design sheets) takes
  `images/<key>.png|.jpg` next to the project's workbook (uploaded in the input front end) and is scaled to fit the
  box of the sample's picture (`templates/image_slots.json`); without a file it prints `[[MISSING: figure.…]]`.
  The committed samples have no images.
- **Input front end** (TASKS T16): local only (127.0.0.1, one user), Flask's own server; the committed sample
  projects are read-only in it. `ReportCreator.exe` runs the repository's source and config at run time, so it must
  stay inside (or point to, `repo_root.txt`) the repository folder.
- **Centres of rigidity** cannot be switched on from a script in ETABS 19; automated extractions leave XCR/YCR
  blank (the report does not use them).

## IS 456 / detailing simplifications

- Provided reinforcement comes from the bar-selection ladder of `generate_sls_drift_report.py` (decision D10),
  not from a full detailing design; beams use through bars plus extra bars at supports.
- The beam steel percentage is computed on the gross section (b x D) of the governing beam.
- Column and beam steel limits (1-4 %, 0.26-2.5 %) are the values stated in the sample's text; the beam minimum
  has no confirmed clause.

## Items that need engineer review

These carry `needs engineer review: yes` in `docs/decisions_taken.md` or `needs_engineer_review: true` in
`config/`; each appears in section (f) of the QA report:

- soft storey per NBC 105:2025 cl. 5.4.1.2 (storey above only, 70 % / average of three above, 80 %);
- mass irregularity: difference measured against the smaller of the two storey masses (cl. 5.4.1.5 is silent);
- re-entrant corner (15 %), diaphragm opening and stiffness (50 %) limits taken from the sample's text;
- beam minimum steel 0.26 % (no clause in the sample);
- building separation (cl. 5.5.2): the SRSS form is taken from the structure of the clause because the equation
  is illegible in the source text;
- kd (cl. 6.5) is off by default; switching it on scales ESM deflections only;
- irregularities that need drawings (in-plane discontinuity, re-entrant corner, out-of-plane offset, diaphragm
  discontinuity) are the engineer's declarations in the workbook.

## The sample project

`Chatra Bahadur Ramtel` is a hypothetical project used as format reference and test data. Its model has an
**extreme torsional irregularity** (delta_max/delta_min = 2.58 > 2.5 in X at Story2), which NBC 105:2025
cl. 5.4.2.2 does not permit; the QA report is red for it. The sample's printed numbers are informational; the
values computed from its ETABS data are authoritative.
