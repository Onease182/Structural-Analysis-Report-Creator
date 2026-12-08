# Blockers

- **Non-blocking environment limitation:** this sandbox is Linux; Microsoft Word COM, ETABS 2022, and the requested Windows ETABS extraction checks cannot be executed here. The committed fixtures remain available for unit work.
- **Missing setup input:** `CLAUDE.md` was not present in the cloned repository and was not included in the supplied attachment. No replacement instructions were invented.
- **Baseline test failure:** `python -m pytest -q` stops during collection because `tests/test_workbook_requirements.py` imports missing `src.input_workbook.registry_sheet_defs`. This must be fixed before T0 can be marked DONE.
