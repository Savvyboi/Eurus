# Collected archive

This folder is written by the collector (`python -m eurus collect` / `poll`) and read by the site builder (`python -m eurus build`):

* `articles/YYYY/MM/DD/<outlet>.jsonl` — one JSON record per line, filed by the Turkey time (TRT, UTC+3) day on which it was published.
* `state/urls/` — every URL stored so far, one file per outlet (`<outlet>.txt`), so nothing is stored twice.
* `state/coverage.json`, `state/runs.json`, `state/check.json`, `state/seen.json`, `state/gone.json` — collection coverage, run logs, health checks, and retraction tracking.
