# Decisions taken

- The repository's committed fixtures are used for sandbox work because this environment is Linux and does not provide ETABS 2022 or Microsoft Word COM. Needs engineer review before relying on any generated engineering report.
- The supplied attachment was added as `docs/TASKS.md`; no `CLAUDE.md` was fabricated because its contents were not supplied.
- Existing `.gitattributes` was retained because it already contains the required `* text=auto` rule.
- Later committed implementations of the workbook, context builder, and E2K parser were restored because the current `main` snapshot had reverted APIs required by its own tests. The restoration is source-history based and does not invent engineering values.
- The T1 contract checker treats `UNRESOLVED` values and empty loop data as failures; it does not downgrade missing figures or owner decisions to satisfied values.
- T2 uses the registry-driven workbook generator's committed hypothetical sample values as initial values, and adds explicit engineer-review fields for foundation soil/support wording, irregularity declarations, beam support, slab edges, bar diameters, cover, and exposure. These defaults need engineer review before use.
