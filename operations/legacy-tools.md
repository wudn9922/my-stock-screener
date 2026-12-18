# Historical, operator-run tooling

These scripts are not called by a workflow or a runtime module. Start with
`python operations/<name>.py --help` before using an existing local snapshot or
cache. They are not part of the scheduled publisher.

- `ocr_sec_q4_eps_poc_assets`: reproduce the archived Q4 OCR experiment.
- `probe_tw_ifrs_history`: reproduce the historical Taiwan IFRS coverage probe.
- `rebuild_universe_dates`: recover dates in an old universe snapshot. Pass
  `--apply` and use a scratch copy of the report with `--report-dir`.

A tracked reference check left the tools already documented for manual
operations at their current paths: `scripts/audit_kline_integrity.py`,
`scripts/rebuild_tw_financial_sector.py`, `scripts/research_coverage.py`,
`scripts/research_storage_audit.py`, and
`atlas/scripts/fetch_sec_restatement_sources.py`.
