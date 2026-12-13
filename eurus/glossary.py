"""Corrections to the machine translation of names and recurring terms (config/glossary.yaml).

Applied when the site is built, so that a new entry corrects the whole archive; data/ keeps the model's
own output. `python -m eurus mtcheck` reports what every entry does to the archive.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .config import CONFIG_DIR


@dataclass
class Entry:
    tr: re.Pattern
    wrong: re.Pattern
    en: str
    not_tr: re.Pattern | None = None
    right: re.Pattern | None = None

    def applies(self, tr: str) -> bool:
        return bool(self.tr.search(tr)) and not (self.not_tr and self.not_tr.search(tr))

    def render(self, m: re.Match) -> str:
        out = self.en
        if m.group(0)[:1].isupper() and out[:1].islower():
            out = out[0].upper() + out[1:]
        return out

    def fix(self, en: str) -> str:
        return self.wrong.sub(self.render, en)

    def fix_spans(self, en: str, spans: list[list]) -> tuple[str, list[list]]:
        """fix(), also returning where it put its words: [start, end, the model's words] in the result, with
        the earlier `spans` (of the text before) moved to where their words are now."""
        out, new, last, shift = [], [], 0, []
        for m in self.wrong.finditer(en):
            rep = self.render(m)
            if rep == m.group(0):
                continue
            out.append(en[last:m.start()])
            start = sum(map(len, out))
            out.append(rep)
            new.append([start, start + len(rep), m.group(0)])
            shift.append((m.start(), m.end(), len(rep) - len(m.group(0))))
            last = m.end()
        if not new:
            return en, spans
        out.append(en[last:])

        def moved(x: int) -> int:
            return x + sum(d for a, b, d in shift if b <= x)
        kept = [[moved(a), moved(b), raw] for a, b, raw in spans
                if not any(a < e and s < b for s, e, _ in shift)]
        return "".join(out), sorted(kept + new)


def load_glossary(path: Path | None = None) -> list[Entry]:
    p = path or CONFIG_DIR / "glossary.yaml"
    if not p.exists():
        return []
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    out = []
    for e in raw.get("entries") or []:
        wrong = "|".join(f"(?:{w})" for w in e["wrong"])
        out.append(Entry(tr=re.compile(e["tr"]), wrong=re.compile(rf"(?<!\w)(?:{wrong})(?!\w)"), en=e["en"],
                         not_tr=re.compile(e["not"]) if e.get("not") else None,
                         right=re.compile(rf"(?<!\w){re.escape(e['en'])}(?!\w)", re.I)))
    return out


_FURNITURE = re.compile(r"(?:^|(?<=[.!?…] ))Previous article\s*")


class Glossary:
    def __init__(self, entries: list[Entry] | None = None):
        self.entries = load_glossary() if entries is None else entries

    def fix(self, tr: str, en: str) -> str:
        """The translation `en` of the Turkish text `tr`, corrected."""
        return self.fix_spans(tr, en)[0]

    def fix_spans(self, tr: str, en: str) -> tuple[str, list[list]]:
        """fix(), with the corrected words: [start, end, the model's words], in code points of the result."""
        if not en:
            return en, []
        en, spans = _FURNITURE.sub("", en), []
        for e in self.entries:
            if e.applies(tr):
                en, spans = e.fix_spans(en, spans)
        return en, spans

    def fingerprint(self) -> str:
        from .util import short_hash
        return short_hash(repr([(e.tr.pattern, e.wrong.pattern, e.en, e.not_tr and e.not_tr.pattern)
                                for e in self.entries]), 8)


def report(records) -> str:
    """For every entry: Turkish headlines and leads it concerns, translations it corrects, and translations
    that still lack the right rendering afterwards (with a few examples, to find new mistakes)."""
    entries = load_glossary()
    stats = [[0, 0, []] for _ in entries]
    for r in records:
        for tr, en in ((r.get("t", ""), r.get("te", "")), (r.get("d", ""), r.get("de", ""))):
            if not en:
                continue
            for i, e in enumerate(entries):
                if not e.applies(tr):
                    continue
                s = stats[i]
                s[0] += 1
                fixed = e.fix(en)
                s[1] += fixed != en
                if not e.right.search(fixed) and len(s[2]) < 3:
                    s[2].append(f"{tr[:70]} | {fixed[:70]}")
    lines = [f"{'Turkish':34} {'texts':>9} {'corrected':>9}  → English"]
    for e, (n, fixed, missing) in zip(entries, stats):
        lines.append(f"{e.tr.pattern[:34]:34} {n:9} {fixed:9}  → {e.en}")
        lines += [f"{'':36}still without it: {m}" for m in missing]
    return "\n".join(lines)
