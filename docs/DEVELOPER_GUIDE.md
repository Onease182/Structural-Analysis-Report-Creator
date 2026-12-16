# Developer guide

How the pieces fit, and how to add a placeholder, a table, a figure or a check without breaking the rules in
`CLAUDE.md` (never invent a value; limits and formulas in `config/` with their clause; tests that test the
builder's output; every check with a mutation test).

## Data flow

```
ETABS 19 ──etabs_extract_tables.py──> projects/<NAME>/tables/*.csv + <model>.e2k
         ──make_sls_e2k.py──> <model>_SLS.e2k ──etabs_extract_sls_drifts.py──> projects/<NAME>/sls_tables/*.csv
Project_Input.xlsx (src/input_workbook.py, defined by config/workbook_inputs.yaml)
          │
          ▼
src/context_builder.py  ──> build/<NAME>/context/context.json, context_sources.json, unresolved.md, conflicts.md
          │                  (every key: value + source; or UNRESOLVED + reason; or DEFERRED)
          ▼
src/build_report.py: docxtpl render of templates/master_template.docx ─> DOCX ─> Word (fields, TOC) ─> PDF
          │
          ▼
qa.py: recomputes the engineering checks from the CSVs / .e2k / config and compares them with the context
```

`main.py` runs these steps per project (`projects/<NAME>/config.yaml`: case names, Rmu/Omega, options).
The sample project uses the committed fixtures `tables/`, `sls_tables/`, `inputs/Project_Input.xlsx`; they are
never written to.

Source priority when sources disagree: ETABS CSV > .e2k > workbook > computed; every conflict goes to
`conflicts.md`.

## Rebuild the template

`templates/master_template.docx` is generated from the sample report; never edit it in Word.

```
python tools/make_template.py            # template + docs/template_replacement_log.md
python tools/check_contract.py           # every template reference satisfied by the real context
python tools/roundtrip.py --structural   # sample -> template -> report: 0 unexpected differences
python tools/roundtrip.py --format-pdf   # sample PDF vs generated PDF (Word), docs/format_comparison.md
python tools/roundtrip.py                # legacy text round-trip
```

The template may differ from the sample only by the rules `make_template.py` applies; the structural round-trip
derives the allowed differences from them:

| Change | Where it is declared |
|---|---|
| a value inside a sentence | the registry entry's `sentence_template` (placeholder positions) |
| a wording change (NBC 105:2025 clause text) | `T4_TEXT_RULES` (anchor, old text, new text) |
| a new whole-paragraph placeholder | `INSERTED_PARAGRAPHS` |
| a sample table replaced by a paragraph | `REPLACED_TABLES` |
| a data-driven table (one row per storey, mode, ...) | `LOOP_TABLE_COLUMNS`, `LOOP_TABLE_HEADER_ROWS`, `LOOP_TABLE_CTX_KEYS`, `LOOP_TABLE_FOOTERS` |
| a table cell value | `TABLE_CELL_MAP` |
| a paragraph style change | `style_override` in `config/template_rules.yaml` |
| a removed table row | `removed_rows` in `config/load_assessment.yaml` |

A rewrite that would destroy a field (caption numbers, page references) raises an error. After every template
change raise `TEMPLATE_VERSION` in `tools/make_template.py` (it is written into the docx properties and shown in
`build_log.md` and the QA report) and add a line to `docs/CHANGELOG.md`.

## Add a placeholder

1. **Registry**: add an entry to `config/placeholder_registry.yaml`: `key` (dotted, e.g. `seismic.new_value`),
   `type`, `source` (`etabs_csv`, `e2k`, `excel`, `computed`, `config`), `format`, and either
   `inventory_item_index` + `sentence_template` (a value in a sample paragraph) or a table cell.
2. **Value**:
   - from the workbook: add a field to `config/workbook_inputs.yaml` (label, type, unit, sample value, note);
     `python -m src.input_workbook generate` regenerates `inputs/Project_Input.xlsx`;
   - from ETABS or a formula: set it in `src/context_builder.py` with
     `self._set(key, value, source, column, filter)`. A formula's constants and limits come from `config/` with
     the clause (`self._limit("...")` reads `config/code_limits.yaml`). If the data cannot give the value, call
     `self._unresolve_key(key, reason)`; never use a default (`or 0`, a fallback factor).
3. **Template**: `python tools/make_template.py`, then `python tools/check_contract.py`.
4. **Tests**: a test that recomputes the value independently from the CSVs (pandas) and compares it with
   `context.json`, and a mutation test (perturb the input in a temp copy: the value or the test must change).

## Add a table

- A fixed table of the sample: map its cells in `TABLE_CELL_MAP` (template table index, row, column -> key).
- A data-driven table: add its index to the `LOOP_TABLE_*` constants (columns, header rows, context key, footer
  rows) and build `{"rows": [...]}` under that context key in the builder. The structural round-trip then checks
  header and footer text against the sample and the rendered row count against the context.

## Add a figure

An image slot is a registry entry with `type: image`. Results images (drift, displacement, reinforcement, ...)
are meant to become data tables (TASKS T7, skipped for now). Other images are user-supplied slots; the tool has no
image input yet, so every slot prints `[[MISSING: key]]` (see KNOWN_LIMITATIONS). Do not insert placeholder
pictures.

## Add an engineering check

1. Put the limit and its clause in `config/code_limits.yaml` (or `config/nbc105_drift.yaml` for drift and
   torsion); mark `needs_engineer_review: true` when the clause is not confirmed. Never write the number in code.
2. Compute the check in `src/context_builder.py` / `src/engineering_checks.py` and print it through a placeholder.
3. Add the independent recomputation to `qa.py` (section c) with a consistency line against the context
   (section b), and a mutation test in `tests/test_qa.py` (a temp copy of the CSV that breaks the limit must turn
   the line red).

## ETABS tables

`config/etabs19_tables.yaml` pins the exact ETABS 19 table names, fields and CSV headers. It is generated from the
committed ETABS 19.0.0 fixtures by `python tools/generate_etabs_contract.py` (`--check` in the tests). The
extraction refuses a table or field that differs and lists what ETABS offers. A table the sample does not have
(braces, walls, ...) stops the extraction until its exact name is added from a real ETABS 19 export.
`python tools/hardcode_audit.py --check` keeps case names, storey names and factors out of the scripts.

## Tests and evidence

```
python -m pytest -q                        # full suite (needs Word; the etabs-marked test needs ETABS 19)
python tools/record_fresh_clone_pytest.py  # clones the pushed branch, installs requirements, runs pytest
```

Rules: never loosen a tolerance, skip a test or widen an allow-list to make a test pass; generated documents in
`docs/` are written by scripts from computed data; record every decision in `docs/decisions_taken.md`.
