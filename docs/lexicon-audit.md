# Lexicon audit

Each framing in [`config/lexicon.yaml`](../config/lexicon.yaml) is tested against a random sample of 25 articles it matched once sufficient collection data accumulates (`python -m eurus sample <id>`). Articles that merely quote or rebut a framing are excluded from the false-positive critique only insofar as the framing's own definition treats them (Eurus tracks pattern presence, not editorial stance, while excluding homographs and unrelated news domains via `with:` contexts and `not:` exclusions).

## Protocol

1. Collect at least 14–30 days of articles across all active outlets.
2. Run `.venv/Scripts/python -m eurus sample <framing-id> --n 25 --seed 1`.
3. Read each headline/lead/snippet and mark whether the match fits the framing's definition (e.g., `economic-sabotage` matching inflation/hoarding rhetoric rather than a sports story; `provocation` matching geopolitical/domestic-political goading rather than ordinary street crime).
4. Tighten `with:` contexts or `not:` exclusions where precision falls below 80%, then record `checked: {date: YYYY-MM-DD, n: 25, fit: <k>}` in `config/lexicon.yaml`.

## Baseline status (pre-collection)

Initial lexicon patterns and context guards were verified on synthetic Turkish and English headline test cases (including apostrophe suffix inflections and `İ/I` case folding) during repository setup. Live corpus sample audits are scheduled once automated collection reaches 30 days (`TODO.md`).
