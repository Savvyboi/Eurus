# Eurus — a chronicle of the Turkish state and pro-government press

> *«Ayar, saniyenin peşinde koşmaktır!»* — Setting the clocks is chasing after the second.

Eurus reads the Turkish state, official and pro-government press every day, from **1 December 2026** onwards, in both **Turkish** and **English**, and keeps a searchable, citable record of what it published: every headline, its lead, when it appeared, and which political framings its words match. It is built for researchers, journalists and analysts, and runs on GitHub: GitHub Actions collects, the repository stores, GitHub Pages publishes.

Live site: **https://savvyboi.github.io/Eurus/**

The website has six chapters, Query Lab, and Methodology (with an interface in **English**, **Turkish** and **Greek**):

| | Page | What it shows |
|---|---|---|
| I | **Today** — *Toward Dawn* | the latest completed Turkey-time day: volume, framings vs. 28-day baseline, outlets missing or headline-only, rising headline words grouped into events, who published what |
| II | **Narratives** — *Small Truths* | one framing or topic over time: daily share and 7-day rolling average, breakdown by outlet group, domestic Turkish vs. foreign-facing English comparison, outlet × day heatmap, exact lexicon rules, recent examples |
| III | **Archive** — *The Timekeeper's Lodge* | static sharded full-text search across headlines, leads and English machine translations (with Turkish/English inflections and spelling variants), timeline, per-outlet counts, CSV export |
| IV | **Outlets** — *Clocks and Their Owners* | the monitored outlets across five groups (`state`, `official`, `mass`, `foreign`, `hardline`): owner/conglomerate, language, collection method, coverage health strip and collection run log |
| V | **Analysis** — *Regulating the Clocks* | over 7, 30 or all completed days: who speaks and with which verbs; who is cited (`named_official`, unnamed experts/sources, `fringe → state` laundering flows); story clustering and who goes first; named countries map & countries × framings matrix (with **Greece, Cyprus & Levant/Balkans** preset); outlet tags & sections; rewritten headlines and vanished pages |
| VI | **Week** — *Great Expectations* | Monday–Sunday completed week synthesis: rising/falling framings, events, multi-outlet stories, top speakers, countries, domestic vs. abroad Jensen–Shannon divergence, Atom feeds & OPML bundles |
| ❦ | **Query Lab** | SQL directly in your browser over monthly Parquet snapshots via DuckDB-Wasm |
| ❦ | **Method** — *Perpetual Liquidation* | methodology in English, Turkish and Greek, limitations, DISARM mapping, citation formats and full lexicon table |

---

## Monitored outlets (`config/outlets.yaml`)

42 Turkish and English-language outlets across five groups:

- **State agency & broadcaster (`state`)**: Anadolu Agency (`aa`), TRT Haber (`trt-haber`)
- **Official line (`official`)**: Presidency of Türkiye (`tccb`, `tccb-en`), Directorate of Communications (`iletisim`, `iletisim-en`), Ministry of Foreign Affairs (`mfa`, `mfa-en`), Ministry of National Defense (`msb`), Ministry of Interior (`icisleri`)
- **Pro-government mass press (`mass`)**: Sabah (`sabah`), A Haber (`ahaber`), Takvim (`takvim`), Hürriyet (`hurriyet`), Milliyet (`milliyet`), CNN Türk (`cnnturk`), Yeni Şafak (`yenisafak`), Star (`star`), Akşam (`aksam`), 24 TV (`yirmidort`), Türkiye (`turkiye`), TGRT Haber (`tgrthaber`), Haber7 (`haber7`), Habertürk (`haberturk`), Ensonhaber (`ensonhaber`), Ülke TV (`ulketv`), TVNET (`tvnet`), Yeni Asır (`yeniasir`), İHA (`iha`), SETA (`seta`)
- **Foreign-facing English (`foreign`)**: AA English (`aa-en`), TRT World (`trtworld`), Daily Sabah (`dailysabah`), Hürriyet Daily News (`hdn`), Yeni Şafak English (`yenisafak-en`), Türkiye Today (`turkiyetoday`), SETA English (`seta-en`), Politics Today (`politicstoday`)
- **Hardline wing (`hardline`)**: Yeni Akit (`yeniakit`), Diriliş Postası (`dirilisp`), Milat (`milat`), GZT (`gzt`)

---

## Setup & automation

1. Enable **Settings → Pages → Source: GitHub Actions**.
2. Enable **Settings → Actions → General → Workflow permissions → Read and write permissions**.
3. Workflows run automatically:
   - `collect.yml` (01:17 UTC / 04:17 TRT nightly): collects the previous Turkey-time day, refreshes recent days, runs offline Argos Translate `tr→en`, re-checks last week's pages for 404/410 takedowns, commits `data/` via `.github/commit-data.sh`, validates records (`tests/test_data.py`), and triggers `deploy.yml`.
   - `poll.yml` (quarterly hourly cron): polls short-lived RSS feeds (`min-gap: 40` minutes).
   - `check.yml` (Mondays 06:05 UTC / 09:05 TRT, or manual dispatch): checks live reachability and extraction of all configured outlets and writes `data/state/check.json`.
   - `quarterly-release.yml`: builds quarter tarballs + Parquet snapshots + `SHA256SUMS` + Zenodo/GitHub Release notes.
   - `test.yml`: runs `pytest -q` (Python + Node.js JS parity/search/cite harnesses) on every push and PR.

---

## Local development

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt pytest
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m eurus check
.venv\Scripts\python -m eurus build --out _site
.venv\Scripts\python -m eurus budget _site
```

Once per clone, register the record-level JSONL merge driver:

```powershell
git config merge.eurus.driver "python -m eurus merge %O %A %B %P"
```

---

## Licence & ethics

- **Code**: MIT (`LICENSE`).
- **Eurus dataset & annotations** (structure, lexicon tags, DISARM mappings, translations): CC BY 4.0.
- **Headlines & excerpts**: remain the property of their respective publishers and are indexed/quoted (headlines and ≤ 240-character leads only) strictly for non-commercial research and reporting. Eurus identifies honestly as `EurusMonitor`, obeys `robots.txt` (`protego`), rate-limits per host, and never bypasses bot challenges or CAPTCHAs.
