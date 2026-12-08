# Workbook exclusions (T2)

The input workbook contains engineer-supplied project facts and decisions. Report tables under `table.*` are excluded because they are rebuilt from ETABS CSVs, the `.e2k`, or computed context rows. Their source is the template registry and `src/context_builder.py`.

NBC clause citations under `codes.clauses.*` are excluded because they come from `target_clause_2025` in `config/placeholder_registry.yaml`, which is the owner-approved citation source. Code limits under `codes.limits.*` are excluded because they come from `config/formats.yaml` and registry metadata.

Derived values are excluded from manual entry. This includes importance-factor and code-status values when they are computed from project inputs and configuration, seismic periods, Rayleigh periods, base-shear checks, modal participation summaries, irregularity conclusions, and load-assessment rows. Their authoritative sources are the ETABS exports, `.e2k` parser, `config/seismic_formulas.yaml`, `config/formats.yaml`, and the context builder.

The generated workbook marks its sample values as hypothetical and supplies them through `SAMPLE_VALUES` in `src/input_workbook.py`. Any value copied from the sample must be confirmed by the engineer before report use; it is not treated as measured project data.
