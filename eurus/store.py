"""The archive on disk.

    data/articles/YYYY/MM/DD/<outlet>.jsonl   one article per line, sorted by publication time
    data/state/coverage.json                  what was collected for every outlet and day
    data/state/seen.json                      URLs recently rejected (out of range, 404 …)
    data/state/runs.json                      summaries of the latest runs
    data/state/urls/<outlet>.txt              every URL ever stored: "<url key> <day>" per line
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import date, timedelta
from pathlib import Path

from .config import DATA_DIR

ART_DIR = DATA_DIR / "articles"
STATE_DIR = DATA_DIR / "state"


def day_dir(day: date) -> Path:
    return ART_DIR / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"


def day_path(day: date, outlet: str) -> Path:
    return day_dir(day) / f"{outlet}.jsonl"


def read_day(day: date, outlet: str) -> list[dict]:
    p = day_path(day, outlet)
    if not p.exists():
        return []
    with open(p, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def write_day(day: date, outlet: str, records: list[dict]) -> None:
    p = day_path(day, outlet)
    uniq = {}
    for r in records:
        uniq[r["u"]] = {k: v for k, v in r.items() if not k.startswith("_")}
    rows = sorted(uniq.values(), key=lambda r: (r["p"], r["u"]))
    if not rows:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, p)


TRANSLATED = {"te": "t", "de": "d", "kbe": "kb"}


def lends(field: str, to: dict, frm: dict) -> bool:
    if field == "mt":
        return all(to.get(k) == frm.get(k) for k in TRANSLATED if to.get(k))
    src = TRANSLATED.get(field)
    return src is None or to.get(src) == frm.get(src)


LISTINGS = ("rss", "sitemap", "html")
_NONWORD = re.compile(r"[\W_]+")


def title_key(s: str) -> str:
    """A headline as compared for rewrites: case, punctuation, quotation marks and spacing set aside."""
    from .util import normalize
    return _NONWORD.sub(" ", normalize(s or "", "tr")).strip()


def listing_baseline(rec: dict, via: str, title: str) -> dict:
    if via not in LISTINGS or not title_key(title):
        return {}
    return {via: "" if title_key(title) == title_key(rec["t"]) else title}


def carried_revisions(old: dict, new: dict) -> dict:
    out = {}
    if old.get("rv"):
        out["rv"] = old["rv"]
    ls = dict(new.get("ls") or {})
    for via, t in (old.get("ls") or {}).items():
        if via not in ls:
            t = t or old["t"]
            ls[via] = "" if title_key(t) == title_key(new["t"]) else t
    if ls:
        out["ls"] = ls
    return out


def last_seen(rec: dict, via: str) -> str | None:
    for e in reversed(rec.get("rv") or []):
        if e.get("via") == via:
            return e["t"]
    ls = rec.get("ls") or {}
    if via in ls:
        return ls[via] or rec["t"]
    return None


def revise_day(day: date, outlet: str, sightings: list[dict], translate=None) -> list[dict]:
    records = read_day(day, outlet)
    by_url = {r["u"]: r for r in records}
    added, changed = [], False
    for s in sightings:
        rec = by_url.get(s["u"])
        if rec is None or s.get("via") not in LISTINGS or not title_key(s.get("t")):
            continue
        before = last_seen(rec, s["via"])
        if before is None:
            rec.setdefault("ls", {})[s["via"]] = "" if title_key(s["t"]) == title_key(rec["t"]) else s["t"]
            changed = True
        elif title_key(s["t"]) != title_key(before):
            entry = {"at": s["at"], "via": s["via"], "t": s["t"]}
            rec.setdefault("rv", []).append(entry)
            added.append(entry)
            changed = True
    if added and translate:
        for e, en in zip(added, translate([e["t"] for e in added]) or []):
            if en:
                e["te"] = en
    if changed:
        write_day(day, outlet, records)
    return added


def merge_day(day: date, outlet: str, new: list[dict]) -> int:
    existing = {r["u"]: r for r in read_day(day, outlet)}
    added = []
    for r in new:
        old = existing.get(r["u"])
        if old is None:
            existing[r["u"]] = r
            added.append(r["u"])
        elif old.get("via") == "feed" and r.get("via") == "page":
            kept = {k: old[k] for k in ("te", "de") if old.get(k) and not r.get(k) and lends(k, r, old)}
            if kept and old.get("mt") and lends("mt", {**r, **kept}, old):
                kept["mt"] = old["mt"]
            kept.update(carried_revisions(old, r))
            existing[r["u"]] = {**r, **kept} if kept else r
        else:
            for k, v in r.items():
                if v and not old.get(k) and lends(k, old, r):
                    old[k] = v
    write_day(day, outlet, list(existing.values()))
    if added:
        index_urls(outlet, day, added)
    return len(existing)


def fill_day(day: date, outlet: str, new: list[dict]) -> int:
    records = read_day(day, outlet)
    by_url = {r["u"]: r for r in records}
    changed = 0
    for r in new:
        old = by_url.get(r["u"])
        if old is None:
            continue
        before = dict(old)
        if r.get("w") and not old.get("w"):
            old["w"], old["h"] = r["w"], r["h"]
            if r.get("kb") and not old.get("kb"):
                old["kb"] = r["kb"]
        for k in ("d", "s", "g", "a", "de", "kbe", "mt"):
            if r.get(k) and not old.get(k) and lends(k, old, r):
                old[k] = r[k]
        changed += old != before
    if changed:
        write_day(day, outlet, records)
    return changed


def drop_urls(day: date, outlet: str, urls: set[str]) -> int:
    recs = read_day(day, outlet)
    keep = [r for r in recs if r["u"] not in urls]
    if len(keep) != len(recs):
        if keep:
            write_day(day, outlet, keep)
        else:
            day_path(day, outlet).unlink()
    return len(recs) - len(keep)


class Known(dict):
    def __init__(self, recent: dict, index: dict[str, str]):
        super().__init__(recent)
        self.index = index

    def __contains__(self, url) -> bool:
        return dict.__contains__(self, url) or url_key(url) in self.index

    def __getitem__(self, url):
        if dict.__contains__(self, url):
            return dict.__getitem__(self, url)
        return "page", self.index[url_key(url)]


def known_urls(outlet: str, start: date, end: date) -> Known:
    urls: dict[str, tuple[str, str]] = {}
    d = start
    while d <= end:
        urls.update((r["u"], (r.get("via", "page"), d.isoformat())) for r in read_day(d, outlet))
        d += timedelta(days=1)
    return Known(urls, load_url_index(outlet))


def headline_only(outlet: str, start: date, end: date) -> list[dict]:
    return [r for d in _days(start, end) for r in read_day(d, outlet) if r.get("via") == "feed"]


def _days(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def url_key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


def _index_path(outlet: str) -> Path:
    return STATE_DIR / "urls" / f"{outlet}.txt"


def load_url_index(outlet: str) -> dict[str, str]:
    p = _index_path(outlet)
    if not p.exists():
        return rebuild_url_index(outlet)
    index = {}
    with open(p, encoding="utf-8") as fh:
        for line in fh:
            key, _, day = line.strip().partition(" ")
            if key:
                index[key] = day
    return index


def rebuild_url_index(outlet: str) -> dict[str, str]:
    index = {url_key(r["u"]): d.isoformat() for d in available_days() for r in read_day(d, outlet)}
    rows = sorted((day, key) for key, day in index.items())
    p = _index_path(outlet)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.writelines(f"{key} {day}\n" for day, key in rows)
    os.replace(tmp, p)
    return index


def index_urls(outlet: str, day: date, urls) -> None:
    p = _index_path(outlet)
    if not p.exists():
        rebuild_url_index(outlet)
        return
    with open(p, "a", encoding="utf-8", newline="\n") as fh:
        fh.writelines(f"{url_key(u)} {day.isoformat()}\n" for u in urls)


def available_days() -> list[date]:
    days = []
    if not ART_DIR.exists():
        return days
    for y in sorted(ART_DIR.iterdir()):
        for m in sorted(y.iterdir()) if y.is_dir() else []:
            for d in sorted(m.iterdir()) if m.is_dir() else []:
                if d.is_dir() and any(d.glob("*.jsonl")):
                    days.append(date(int(y.name), int(m.name), int(d.name)))
    return days


def outlets_on(day: date) -> list[str]:
    return sorted(p.stem for p in day_dir(day).glob("*.jsonl"))


def _load(name: str, default):
    p = STATE_DIR / name
    if not p.exists():
        return default
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def _save(name: str, data) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    p = STATE_DIR / name
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    for attempt in range(5):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            time.sleep(0.2 * (attempt + 1))
    os.replace(tmp, p)


def _merged(name: str, data: dict, only) -> dict:
    if only is None:
        return data
    merged = _load(name, {})
    for oid in only:
        if oid not in data:
            continue
        if isinstance(only, dict):
            entry = merged.setdefault(oid, {})
            entry.update((k, data[oid][k]) for k in only[oid] if k in data[oid])
        else:
            merged[oid] = data[oid]
    return merged


def load_coverage() -> dict:
    return _load("coverage.json", {})


def save_coverage(cov: dict, only=None) -> None:
    _save("coverage.json", _merged("coverage.json", cov, only))


def load_gone() -> dict:
    return _load("gone.json", {})


def save_gone(pending: dict) -> None:
    _save("gone.json", {o: urls for o, urls in sorted(pending.items()) if urls})


def load_seen() -> dict:
    return _load("seen.json", {})


def save_seen(seen: dict, today: date, keep_days: int = 14, only=None) -> None:
    cutoff = (today - timedelta(days=keep_days)).isoformat()
    seen = _merged("seen.json", seen, only)
    pruned = {o: {u: d for u, d in urls.items() if d >= cutoff} for o, urls in seen.items()}
    _save("seen.json", {o: u for o, u in pruned.items() if u})


def trim_runs(runs: list, keep: int = 40, keep_polls: int = 48) -> list:
    polls = [r for r in runs if r.get("mode") == "poll"][-keep_polls:]
    other = [r for r in runs if r.get("mode") != "poll"][-keep:]
    kept = {id(r) for r in polls + other}
    return [r for r in runs if id(r) in kept]


def append_run(summary: dict) -> None:
    _save("runs.json", trim_runs(_load("runs.json", []) + [summary]))


def load_runs() -> list:
    return _load("runs.json", [])
