# Eurus — notes for AI coding sessions

A daily, searchable chronicle of the Turkish state, official and pro-government press (Turkish and English) since 13 December 2026, for researchers, journalists and analysts. GitHub Actions collects, the repository stores (`data/`), GitHub Pages publishes. Read `README.md` for how it works and `TODO.md` for open audit work.

## Layout

- `eurus/` — collector and site builder (`python -m eurus collect | poll | backfill | translate | recheck | build | budget | probe | check | mtcheck | reindex | sample | merge`)
- `config/` — `outlets.yaml`, `lexicon.yaml`, `disarm.yaml`, `countries.yaml`, `speakers.yaml`, `glossary.yaml`, `feeds.yaml`
- `docs/lexicon-audit.md` — precision audit protocol and sample checks per framing
- `site/` — static website (plain HTML/CSS/JS ES modules, no build step); UI strings in `site/assets/js/i18n.js` (`en`, `tr`, `el`)
- `data/articles/YYYY/MM/DD/<outlet>.jsonl` — archive filed by **Turkey time (TRT, UTC+3)**; `data/state/` — coverage, runs, rejected URLs, URL index
- `.github/workflows/` — nightly collection, hourly feeds, Pages build & deploy, tests, outlet check, quarterly release

## Commands

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m eurus check
.venv\Scripts\python.exe -m eurus build --out _site
.venv\Scripts\python.exe -m eurus budget _site
```

Once per clone, register the record-level merge driver (`gitattributes` maps `data/articles/**` to `merge=eurus`):

```powershell
git config merge.eurus.driver "python -m eurus merge %O %A %B %P"
```

## Ground rules

- **Never get around bot checks or CAPTCHAs.** Eurus identifies honestly (`EurusMonitor/1.0`), obeys `robots.txt` via `protego`, keeps a per-site throttle and backs off on HTTP 429 / anti-bot challenges. Sites refusing automated page fetches stay `fetch: false` (feed-only) or `enabled: false`.
- **Keep English, Turkish and Greek in step**: every UI string exists in `en`, `tr` and `el` (`tests/test_site.py` enforces 100% key equality and identical `data-anchor` sections in `site/method.html`). In `site/assets/js/i18n.js`, keep the `en: {` block immediately followed by `tr: {` because `eurus/prerender.py` slices `\n  en: {` to `\n  tr: {`.
- **Turkish case folding (`İ/i` vs `I/ı`) & Python ↔ JS parity**:
  - `eurus/lexicon.py` and `site/assets/js/lexicon.js` MUST match character-for-character on every case in `tests/fixtures/lexicon_parity.json` (`tests/test_lexicon_parity.py`), including apostrophe-separated Turkish suffixes (`'nın`, `’nde`).
  - `eurus/textproc.py` + `eurus/build.py` MUST agree with `site/assets/js/textkit.js` + `site/assets/js/search.js` (including multi-stem `f[form]` array handling for Latin-script words shared between Turkish and English).
- **Days still being collected** (after `complete_through` in `meta.json`) stay out of comparisons and averages unless the reader opts in, and are marked dashed/open.
- **Data**: one record per URL, filed under the TRT day it was published; only headlines, leads (≤ 240 chars) and body snippets (≤ ~170 chars), plus English machine translations (`te`, `de`, `kbe`), are stored — never full texts.
- **Savvyboi is the only contributor**: commit messages carry NO `Co-Authored-By` line, and workflows commit via `.github/commit-data.sh` as `eurus-bot` under `123981133+Savvyboi@users.noreply.github.com`.
