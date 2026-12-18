# User guide

For the engineer who prepares the report. No Python knowledge is needed: you type a few commands in a terminal
window and edit two files (a text file and an Excel workbook).

## 0. One-time setup

1. Install Python 3.12 or later from python.org (tick "Add python.exe to PATH" in the installer).
2. Open the project folder in File Explorer, click the address bar, type `cmd` and press Enter. A terminal opens
   in the folder. All commands below are typed there.
3. Install the packages once:

   ```
   python -m pip install -r requirements.txt
   ```

You need ETABS 19 and Microsoft Word on the same computer. Only ETABS 19 is supported; with another version the
extraction stops and says so.

`run_report.bat` can be used instead of `python main.py` in every command below
(for example `run_report.bat all --project MyHouse`).
Without typing commands: double-click `Report_Creator.bat` and choose from its menu (sample test, new project,
extract, build report + QA, input page, open the build folder).

## The input front end (recommended)

Instead of the commands and files below you can do every step in a browser page:

```
python -m src.frontend
```

or double-click `build\exe\ReportCreator\ReportCreator.exe` (made once with `python tools/build_exe.py`, after
`python -m pip install -r requirements-build.txt`). A window opens and the page appears in your browser; close the
window to stop. The page has: Projects (create one), Project settings (`config.yaml`), one page per workbook sheet,
Property Line (click the columns on the plan), Images (upload the cover, plan, section and design-sheet pictures),
and Run & outputs (extract, build, QA, with the PDF and QA report links). It writes the same files as the steps
below, so you can switch between the two. The committed sample projects are shown read-only.

## 1. Create the project

```
python main.py init-project MyHouse
```

This creates `projects\MyHouse\` with the folders `tables`, `sls_tables`, `e2k`, a blank workbook
`Project_Input.xlsx` and a settings file `config.yaml`. Use a short name without spaces or slashes.

## 2. Fill the settings file

Open `projects\MyHouse\config.yaml` in Notepad and fill:

| Setting | What to enter |
|---|---|
| `cases: uls: {X: …, Y: …}` | the names of the ULS equivalent-static seismic load cases in your ETABS model, exactly as in ETABS (for example `EQX-ULS`) |
| `cases: sls: {X: …, Y: …}` | the names the SLS cases get in the generated SLS model (for example `EQX-SLS`) |
| `factors: rmu, omega_u, omega_s` | ductility and overstrength factors of NBC 105:2025 Table 5-2 for your structural system |
| `options: apply_kd` | `true` to apply the deflection scale factor kd (cl. 6.5) to ESM deflections; normally `false` |
| `options: building_separation` | a neighbour-building input file for the separation check (cl. 5.5.2), or `null` |

`units: kN-m-C` stays as it is. Code limits (drift, torsion, steel ratios) are not project settings; they are the
same for every project and live in the `config` folder with their clauses. If a setting is empty or wrong, every
step stops and names it.

You can also give the values when creating the project:
`python main.py init-project MyHouse --uls-x EQX-ULS --uls-y EQY-ULS --sls-x EQX-SLS --sls-y EQY-SLS --rmu 4 --omega-u 1.5 --omega-s 1.25`

## 3. Extract the ETABS data

1. Open your model in ETABS 19. Check units, load cases, combinations and the design preferences (IS 456:2000).
2. **Save the model** (File > Save).
3. Run:

   ```
   python main.py extract --project MyHouse
   ```

The extraction runs the analysis and the concrete design if needed and writes the ETABS tables to
`projects\MyHouse\tables`. It then generates the SLS model from your model (beam stiffness 0.35 -> 0.70, column
0.70 -> 0.90, SLS seismic coefficient), **opens it in the same ETABS**, analyses it and writes the drift tables to
`projects\MyHouse\sls_tables`. At the end your own model is opened again. Your model is saved once, with its
analysis results, before the SLS model is opened.

ETABS 19 cannot calculate the diaphragm centres of rigidity from a script: the extraction asks you to switch it on
in ETABS (Analyze > Analysis Options) or to continue without it. The report does not need it.

The extraction stops with a clear message if a load case named in `config.yaml` is missing, if ETABS offers a table
under a different name than ETABS 19 uses, or if the ETABS version is not 19.

## 4. Fill the workbook

Open `projects\MyHouse\Project_Input.xlsx` and fill every sheet: project and client, consultancy and designer,
site and soil, loads, staircase, design settings, irregularity declarations. Each row has a label, a unit and a
note. Check what is still empty with:

```
python main.py inputs --project MyHouse
```

It lists each empty cell by sheet and row.

Footings (TASKS T15) need the sheet "Foundation": safe bearing capacity, the allowable increase with earthquake
chosen from IS 1893 (Part 1):2016 Table 1, clear cover and bar diameters; the unit rates are optional (without them
a property-line column shows both the combined and the strap-beam design and the choice stays UNRESOLVED). On the
sheet "Property Line" list each base joint (ETABS joint label at Base) whose footing cannot cross a property line,
the side of the line (X-, X+, Y-, Y+) and how far the footing may extend past the column face toward it.

## 5. Build the report

```
python main.py all --project MyHouse
```

This runs, in order: the workbook check, the report data (`context`), the report (`build`: Word updates the
fields and the table of contents and exports the PDF) and the QA report (`qa`). A step whose inputs have not
changed since its last run is skipped; add `--force` to run it again. After you change the workbook or the ETABS
tables, the steps that depend on them run again automatically.

`--strict` refuses to produce a report while any value is UNRESOLVED.

## 6. Read the results before issuing the report

Everything is in `build\MyHouse\`:

1. **`context\unresolved.md`**: every value the data could not give, with the reason. Fix the input (workbook,
   ETABS model) and build again, or record why it stays open.
2. **`qa_report.html`** (open it in a browser). Each line is green, amber or red:
   - **red**: a code limit is exceeded, the builder found a blocking issue (for example extreme torsional
     irregularity, not permitted by NBC 105:2025 cl. 5.4.2.2), a value in the report disagrees with the ETABS data,
     or the report is broken. Do not issue the report.
   - **amber**: needs your attention: markers in the report, ULS/SLS model differences, the ETABS version, and the
     list of items that need engineer review.
   - **green**: checked and in order.
3. **`MyHouse_Structural_Report.pdf`**: the report. Search it for `[[`:
   - `[[MISSING: …]]`: an image slot or a value that is not available (see unresolved.md);
   - `[[DEFERRED: foundation]]`: foundation design is not part of this tool yet.
4. **`build_log.md`**: inputs, versions (ETABS, Word, template), page count and the checks of the build.

## Problems

| Message | What to do |
|---|---|
| `could not attach to a running ETABS` | open ETABS 19 with the model, then run extract again |
| `the model open in ETABS has not been saved` | save the model in ETABS (File > Save) |
| `'cases.uls.X' is empty` (or another key) | fill that setting in `config.yaml` |
| `N workbook cells need a value` | fill the listed cells in the workbook |
| `has no ETABS tables` | run the extract step first |
| `OUT OF SCOPE: T >= Tc` | the building's period is beyond the scope of the tool (see KNOWN_LIMITATIONS) |
| `project config disagrees with the model/builder` | the factors or case names in `config.yaml` differ from the model; correct one of them |
