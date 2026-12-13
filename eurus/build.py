"""Building the static website into _site/.

    _site/                       copy of site/ (HTML, CSS, JS)
    _site/data/meta.json         outlets, narratives, date range, the last completed day, run health
    _site/data/series.json       daily counts per outlet and per narrative per outlet; collection status
    _site/data/coverage.json     collection details for every outlet and day
    _site/data/days/<date>.json  the daily digest: narratives, rising words; <date>.ex.json: its examples
    _site/data/examples/<id>.json  each narrative's examples of the last days (the Narratives page)
    _site/data/search/…          a static full-text index, one folder per month (gzip files)
    _site/data/analysis/…        the Analysis page: voices, stories, countries and tags over the last 7 and 30
                                 completed days and all of them (<kind>/<window>.json); each day's stories
                                 (stories/day/<date>.json.gz)
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import math
import multiprocessing
import os
import pickle
import re
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from datetime import time as dtime
from email.utils import format_datetime
from pathlib import Path

from . import analysis, divergence, feeds, parquet, sources
from . import disarm as disarm_export
from .config import CONFIG_DIR, GROUPS, ROOT, START_DATE, load_contexts, load_disarm, load_lexicon, load_outlets
from .glossary import Glossary
from . import prerender
from .lexicon import Lexicon
from .store import available_days, day_dir, load_coverage, load_runs, read_day
from .textproc import STOP_EN, STOP_TR, headline_words, index_terms, search_norm
from .util import TRT, iso_utc, normalize, parse_dt, today_trt, truncate

log = logging.getLogger("eurus.build")

BUILD_VERSION = "1"
NB = 256
BLOCK = 25
BASELINE_DAYS = 28
RISING_BASELINE = 14
RISING_MIN = {"tr": 6, "en": 5}
RISING_P = 1e-3
RISING_SHOWN = 12
EXAMPLES = 6
FEED_DAYS = 7
FEED_ENTRIES = 40
BRIEF_BASE_WEEKS = 4
BRIEF_MIN = 20
BRIEF_SHOWN = 8
REGIONAL_PRESET = analysis.REGIONAL_PRESET
WINDOWS = {"7": 7, "30": 30, "all": None}
SOURCES_SHOWN = 60
VOICES_SHOWN = 60
STORY_OUTLETS = 4
STORIES_SHOWN = 60
TAGS_SHOWN = 40
SECTIONS_SHOWN = 15
SEARCH_LEAD = 180
SEARCH_MONTHS = int(os.environ.get("EURUS_SEARCH_MONTHS", "18"))
CODES = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
CACHE = ROOT / ".cache" / "build"
DAY_CACHE_MONTHS = 2
JOBS = int(os.environ.get("EURUS_BUILD_JOBS", "0")) or min(4, os.cpu_count() or 1)


def bucket(s: str) -> int:
    """Shard of a word: hash of its first four characters (mirrored in site/assets/js/textkit.js)."""
    h = 0
    for ch in s[:4]:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return h % NB


def dump_gz(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    path.write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))


def dump(path: Path, obj, pretty: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, separators=None if pretty else (",", ":"),
                  indent=1 if pretty else None)


def poisson_tail(k: int, lam: float) -> float:
    if k <= 0:
        return 1.0
    term = math.exp(k * math.log(lam) - lam - math.lgamma(k + 1))
    total, i = 0.0, k
    while term > 0 and i < k + 10000:
        total += term
        i += 1
        term *= lam / i
        if term < total * 1e-12:
            break
    return min(1.0, total)


def recent_runs(runs: list[dict], polls: int = 9, other: int = 3) -> list[dict]:
    runs = sorted((r for r in runs if r.get("at")), key=lambda r: r["at"])
    keep = [r for r in runs if r.get("mode") == "poll"][-polls:] + [r for r in runs if r.get("mode") != "poll"][-other:]
    return sorted(keep, key=lambda r: r["at"])


_NO_ANSWER = re.compile(r"^no connection|\b(NoConnection|ConnectTimeout|ConnectionError|SSLError|ReadTimeout)\b")
_STATUS = re.compile(r": (\d{3})$|too many (\d{3}) error responses|\((\d{3})\)$")


def run_problems(v: dict) -> dict | None:
    messages = [m for m in [v.get("aborted"), *v.get("errors", []), v.get("error")] if m]
    if not messages:
        return None
    codes = []
    for m in messages:
        status = _STATUS.search(m)
        if m.startswith("time budget"):
            code = "budget"
        elif _NO_ANSWER.search(m):
            code = "noanswer"
        elif m.startswith(("unreachable", "refused")) or m.endswith("bot check"):
            code = "refused"
        elif m.endswith("no items"):
            code = "empty"
        elif status:
            code = f"http {next(g for g in status.groups() if g)}"
        else:
            code = "failed"
        if code not in codes:
            codes.append(code)
    return {"c": codes, "t": "; ".join(messages)[:300]}


def silences(times: list[datetime], minutes: float) -> list[tuple[datetime, datetime]]:
    return [(a, b) for a, b in zip(times, times[1:]) if (b - a).total_seconds() > minutes * 60]


def by_trt_day(stretches) -> dict[str, list[list[str]]]:
    """Stretches of time as {day: [["HH:MM", "HH:MM"], …]} in Turkey time, one crossing midnight split in two."""
    out = defaultdict(list)
    for a, b in stretches:
        a, b = a.astimezone(TRT), b.astimezone(TRT)
        while a.date() < b.date():
            out[a.date().isoformat()].append([a.strftime("%H:%M"), "24:00"])
            a = datetime.combine(a.date() + timedelta(days=1), dtime(0), TRT)
        if a < b:
            out[a.date().isoformat()].append([a.strftime("%H:%M"), b.strftime("%H:%M")])
    return dict(out)


def delta_encode(nums: list[int]) -> list[int]:
    out, prev = [], 0
    for n in nums:
        out.append(n - prev)
        prev = n
    return out


def utf16_spans(spans: list[list] | None, text: str) -> list[list]:
    if not spans or not text:
        return []
    def u(i: int) -> int:
        return i + sum(1 for c in text[:i] if ord(c) > 0xFFFF)
    return [[u(a), u(b), raw] for a, b, raw in spans if b <= len(text)]


def glossed(r: dict, te: str, se: str, nid: str | None) -> dict:
    g = r.get("_g") or {}
    out = {"te": utf16_spans(g.get("te"), te), "se": utf16_spans((g.get("kbe") or {}).get(nid) if nid else None, se)}
    return {k: v for k, v in out.items() if v}


class DayDocs:
    def __init__(self):
        self.items: list[tuple[list, int, list, list]] = []

    def add(self, doc: list, outlet_index: int, terms: list[tuple[str, str]], countries=()) -> None:
        self.items.append((doc, outlet_index, terms, list(countries)))


_WORKER: "Builder | None" = None


def _work_day(d: date) -> tuple[date, dict]:
    return d, _WORKER.compute_day(d)


class MonthIndex:
    def __init__(self):
        self.docs: list[list] = []
        self.codes: list[str] = []
        self.day_starts: list[list] = []
        self.postings: dict[str, list[int]] = defaultdict(list)
        self.forms: dict[str, set[str]] = defaultdict(set)
        self.narr: dict[int, list[int]] = defaultdict(list)
        self.ctry: dict[str, list[int]] = defaultdict(list)

    def add(self, doc: list, outlet_index: int, terms: list[tuple[str, str]], countries=()) -> None:
        i = len(self.docs)
        self.docs.append(doc)
        self.codes.append(CODES[outlet_index])
        for form, st in terms:
            if form != st:
                self.forms[form].add(st)
            p = self.postings[st]
            if not p or p[-1] != i:
                p.append(i)
        for k in doc[6]:
            self.narr[k].append(i)
        for c in countries:
            self.ctry[c].append(i)

    def write(self, sdir: Path) -> None:
        for b in range(0, len(self.docs), BLOCK):
            dump_gz(sdir / "d" / f"{b // BLOCK}.json.gz", self.docs[b:b + BLOCK])
        shards = [{"f": {}, "p": {}} for _ in range(NB)]
        for form, sts in self.forms.items():
            ordered = sorted(sts)
            shards[bucket(form)]["f"][form] = ordered[0] if len(ordered) == 1 else ordered
        for st, p in self.postings.items():
            shards[bucket(st)]["p"][st] = delta_encode(p)
        for b, shard in enumerate(shards):
            dump_gz(sdir / "i" / f"{b}.json.gz", shard)
        dump_gz(sdir / "k.json.gz", {str(k): delta_encode(v) for k, v in self.narr.items()})
        dump_gz(sdir / "c.json.gz", {c: delta_encode(v) for c, v in self.ctry.items()})
        dump_gz(sdir / "m.json.gz", {"n": len(self.docs), "days": self.day_starts, "o": "".join(self.codes)})


def display_form(forms: Counter, key: str, lang: str = "tr") -> str:
    same = Counter({f: c for f, c in forms.items() if normalize(f, lang) == key})
    best = (same or forms).most_common(1)[0][0]
    capitalised = sum(c for f, c in forms.items() if f[:1].isupper())
    return best if capitalised >= 0.8 * sum(forms.values()) else normalize(best, lang)


class Builder:
    def __init__(self, out_dir: Path, base_url: str = ""):
        self.out = out_dir
        self.base_url = base_url.rstrip("/")
        self.outlets = load_outlets(include_disabled=True)
        self.oidx = {o.id: i for i, o in enumerate(self.outlets)}
        self.olang = {o.id: o.lang for o in self.outlets}
        self.ofetch = {o.id: o.fetch for o in self.outlets}
        self.omachine = {o.id: o for o in self.outlets if o.machine}
        self.omap = {o.id: o for o in self.outlets}
        self.narratives = load_lexicon()
        self.nidx = {n.id: i for i, n in enumerate(self.narratives)}
        self.lex = Lexicon(self.narratives)
        self.lex_fp = self.lex.fingerprint()
        self.techs = disarm_export.techniques_of(self.narratives)
        self.glossary = Glossary()
        self.searches = feeds.load_searches()
        self.recent: set[date] = set()
        self._day_keys: dict[date, str] = {}

    def is_machine(self, rec: dict) -> bool:
        o = self.omachine.get(rec["o"])
        return bool(o and o.is_machine(rec))

    def narratives_of(self, rec: dict) -> tuple[list[int], dict[int, str]]:
        lang = self.olang.get(rec["o"], "tr")
        t, d = rec.get("t", ""), rec.get("d", "")
        ids = set(self.lex.find(t, lang, extra=d)) | set(self.lex.find(d, lang, extra=t))
        snippets = {}
        for nid, snip in (rec.get("kb") or {}).items():
            if nid in self.nidx and nid not in ids and nid in self.lex.find(snip, lang, extra=f"{t} {d}"):
                snippets[self.nidx[nid]] = snip
        ks = sorted({self.nidx[i] for i in ids} | set(snippets))
        return ks, snippets

    def corrected(self, rec: dict) -> dict:
        fixed, where = {}, {}
        for field, src in (("te", "t"), ("de", "d")):
            if rec.get(field):
                en, spans = self.glossary.fix_spans(rec.get(src, ""), rec[field])
                if en != rec[field]:
                    fixed[field] = en
                if spans:
                    where[field] = spans
        if rec.get("kbe"):
            kbe, kspans = {}, {}
            for nid, en in rec["kbe"].items():
                kbe[nid], spans = self.glossary.fix_spans((rec.get("kb") or {}).get(nid, ""), en)
                if spans:
                    kspans[nid] = spans
            if kbe != rec["kbe"]:
                fixed["kbe"] = kbe
            if kspans:
                where["kbe"] = kspans
        if where:
            fixed["_g"] = where
        return {**rec, **fixed} if fixed else rec

    def code_key(self) -> str:
        if not hasattr(self, "_code_key"):
            h = hashlib.sha1(f"{BUILD_VERSION}|{self.lex_fp}|{self.glossary.fingerprint()}|"
                             f"{[(o.id, o.machine) for o in self.outlets]}|{sorted(self.techs.items())}".encode())
            for src in ("build.py", "lexicon.py", "textproc.py", "glossary.py", "analysis.py", "feeds.py",
                        "sources.py", "parquet.py"):
                h.update((Path(__file__).parent / src).read_bytes())
            for cfg in ("countries.yaml", "feeds.yaml", "speakers.yaml", "outlets.yaml"):
                if (CONFIG_DIR / cfg).exists():
                    h.update((CONFIG_DIR / cfg).read_bytes())
            self._code_key = h.hexdigest()
        return self._code_key

    def day_key(self, d: date) -> str:
        if d not in self._day_keys:
            h = hashlib.sha1(self.code_key().encode())
            for p in sorted(day_dir(d).glob("*.jsonl")):
                h.update(p.name.encode())
                h.update(p.read_bytes())
            self._day_keys[d] = h.hexdigest()[:16]
        return self._day_keys[d]

    def month_key(self, month: str, days: list[date], prev_key: str) -> str:
        h = hashlib.sha1(f"{self.code_key()}|{prev_key}".encode())
        for d in days:
            h.update(self.day_key(d).encode())
        return h.hexdigest()[:16]

    def compute_day(self, d: date) -> dict:
        recs = []
        for oid in sorted(p.stem for p in day_dir(d).glob("*.jsonl")):
            if oid in self.oidx:
                recs.extend(self.corrected(r) for r in read_day(d, oid))
        recs.sort(key=lambda r: (r["p"], r["o"], r["u"]))
        docs, items, rows = DayDocs(), [], []
        summary = self.day_aggregates(recs, docs, items, rows)
        shown, stats = self.day_stories([r for r in recs if not self.is_machine(r)])
        summary["stories"] = stats
        return {"summary": summary, "shown": shown, "docs": docs.items, "feed": items, "rows": rows}

    def day_results(self, days: list[date]) -> dict[date, dict]:
        ddir = CACHE / "days"
        out, todo = {}, []
        for d in days:
            path = ddir / f"{d.isoformat()}.pkl.gz"
            if path.exists():
                try:
                    with gzip.open(path, "rb") as fh:
                        cached = pickle.load(fh)
                    if cached.get("key") == self.day_key(d):
                        out[d] = cached["result"]
                        continue
                except (OSError, EOFError, pickle.UnpicklingError, AttributeError):
                    pass
            todo.append(d)
        if todo:
            t0 = time.monotonic()
            forkable = "fork" in multiprocessing.get_all_start_methods() and "pyarrow" not in sys.modules
            jobs = min(JOBS, len(todo)) if forkable else 1
            if jobs > 1:
                global _WORKER
                _WORKER = self
                with ProcessPoolExecutor(max_workers=jobs, mp_context=multiprocessing.get_context("fork")) as pool:
                    fresh = dict(pool.map(_work_day, todo))
            else:
                fresh = {d: self.compute_day(d) for d in todo}
            log.info("%d of %d days worked out in %.1fs (%d processes)", len(todo), len(days),
                     time.monotonic() - t0, jobs)
            ddir.mkdir(parents=True, exist_ok=True)
            for d, result in fresh.items():
                with gzip.open(ddir / f"{d.isoformat()}.pkl.gz", "wb", compresslevel=1) as fh:
                    pickle.dump({"key": self.day_key(d), "result": result}, fh, protocol=pickle.HIGHEST_PROTOCOL)
            out.update(fresh)
        return out

    def write_parquet(self, months: list[str], days: list[date]) -> None:
        if not parquet.available():
            log.warning("pyarrow is not installed: no Parquet snapshots")
            return
        out = self.out / "data" / "parquet"
        snapshots = []
        for month in months:
            cdir = CACHE / month
            info = cdir / "parquet.json"
            if not info.exists() and (cdir / "rows.pkl.gz").exists():
                with gzip.open(cdir / "rows.pkl.gz", "rb") as fh:
                    rows = pickle.load(fh)
                dump(info, parquet.write_month(rows, cdir / "parquet" / f"eurus-{month}.parquet"))
                (cdir / "rows.pkl.gz").unlink()
                del rows
            if info.exists():
                shutil.copytree(cdir / "parquet", out, dirs_exist_ok=True)
                with open(info, encoding="utf-8") as fh:
                    snapshots.append({"month": month, **json.load(fh)})
        through = self.complete_through(days)
        dump(out / "manifest.json", {
            "complete_through": through,
            "columns": [{"name": n, "type": t, "about": a} for n, t, a in parquet.COLUMNS],
            "files": [{**s, "open": s["month"] >= (through or "")[:7]} for s in snapshots]}, pretty=True)

    def prune_day_cache(self, months: list[str]) -> None:
        keep = set(months[-DAY_CACHE_MONTHS:])
        for path in (CACHE / "days").glob("*.pkl.gz"):
            if path.name[:7] not in keep:
                path.unlink()

    def build_month(self, month: str, days: list[date], history: dict, cdir: Path) -> dict:
        t0 = time.monotonic()
        if cdir.exists():
            shutil.rmtree(cdir)
        sdir = cdir / "search" / month
        idx = MonthIndex()
        summary = {}
        results = self.day_results(days)
        rows = []
        for d in days:
            res = results.pop(d)
            rows.extend(res.get("rows") or [])
            idx.day_starts.append([d.isoformat(), len(idx.docs)])
            for doc, oi, terms, countries in res["docs"]:
                idx.add(doc, oi, terms, countries)
            summary[d.isoformat()] = res["summary"]
            if d in self.recent:
                dump_gz(cdir / "feed" / f"{d.isoformat()}.json.gz", res["feed"])
            dump_gz(cdir / "stories" / f"{d.isoformat()}.json.gz", res["shown"])
        idx.write(sdir)
        with gzip.open(cdir / "rows.pkl.gz", "wb", compresslevel=1) as fh:
            pickle.dump(rows, fh, protocol=pickle.HIGHEST_PROTOCOL)
        del rows
        for d in days:
            key = d.isoformat()
            history[key] = summary[key]
            dg = self.digest(d, history)
            examples = {row["id"]: row.pop("ex") for row in dg["narratives"]}
            dump(cdir / "days" / f"{key}.ex.json", {nid: ex for nid, ex in examples.items() if ex})
            dump(cdir / "days" / f"{key}.json", dg)
        slim = {k: {kk: vv for kk, vv in v.items() if kk not in ("stem_ex", "posts")} for k, v in summary.items()}
        dump(cdir / "summary.json", slim)
        log.info("month %s: %d documents, %d stems, %.1fs", month, len(idx.docs), len(idx.postings),
                 time.monotonic() - t0)
        return slim

    def day_aggregates(self, recs: list[dict], idx: "MonthIndex", feed: list | None = None,
                       rows: list | None = None) -> dict:
        totals = Counter()
        listed = Counter()
        machine = Counter()
        framed = 0
        nar = defaultdict(Counter)
        dis = defaultdict(Counter)
        df = {"tr": Counter(), "en": Counter()}
        posts = {"tr": defaultdict(list), "en": defaultdict(list)}
        heads = {"tr": 0, "en": 0}
        form_counts = {"tr": defaultdict(Counter), "en": defaultdict(Counter)}
        stem_ex = {"tr": {}, "en": {}}
        examples = defaultdict(list)
        voices = {"tr": {}, "en": {}}
        countries = defaultdict(Counter)
        cf = defaultdict(Counter)
        tags, sections = defaultdict(Counter), defaultdict(Counter)
        src, cite, cname = defaultdict(Counter), defaultdict(Counter), {}
        gaz = analysis.gazetteer()
        for r in recs:
            o = r["o"]
            lang = self.olang.get(o, "tr")
            codes = gaz.find(f'{r["t"]} {r.get("d", "")}', lang)
            if self.is_machine(r):
                machine[o] += 1
                ks, snips = self.narratives_of(r)
                self.index_doc(idx, r, ks, snips, machine=True, countries=codes)
                if rows is not None:
                    rows.append(self.parquet_row(r, ks, codes, analysis.voice(r["t"], lang), machine=True))
                continue
            totals[o] += 1
            v = analysis.voice(r["t"], lang)
            if v:
                name, kind, verb, _ = v
                e = voices[lang].setdefault(analysis.voice_key(name, kind),
                                            {"y": {}, "f": {}, "o": {}, "v": {}, "ex": self.example(r, None)})
                for field, val in (("y", kind), ("f", name), ("o", o), ("v", verb)):
                    e[field][val] = e[field].get(val, 0) + 1
                bucket_s, key = sources.classify(r["t"], name, kind)
                if key != o:
                    src[o][bucket_s] += 1
                if key and key != o:
                    cite[key][o] += 1
                    cname[key] = name
            for code in codes:
                countries[code][o] += 1
            for tag in r.get("g") or []:
                tags[o][tag] += 1
            if r.get("s"):
                sections[o][r["s"]] += 1
            listed[o] += self.headline_only(r)
            ks, snips = self.narratives_of(r)
            for k in ks:
                nar[self.narratives[k].id][o] += 1
            for tid in {tid for k in ks for tid in self.techs.get(k, ())}:
                dis[tid][o] += 1
            if any(self.narratives[k].family == "framing" for k in ks):
                framed += 1
            for code in codes:
                for k in ks:
                    if self.narratives[k].family == "framing":
                        cf[code][self.narratives[k].id] += 1
            if rows is not None:
                rows.append(self.parquet_row(r, ks, codes, v))
            kbe = r.get("kbe") or {}
            stems = self.index_doc(idx, r, ks, snips, countries=codes)
            if feed is not None:
                feed.append(self.feed_item(r, ks, codes, stems))
            n = heads[lang]
            heads[lang] += 1
            seen = set()
            for _, surface, key in headline_words(r["t"], lang):
                form_counts[lang][key][surface] += 1
                if key in seen:
                    continue
                seen.add(key)
                df[lang][key] += 1
                posts[lang][key].append(n)
                if key not in stem_ex[lang] or (not stem_ex[lang][key].get("te") and r.get("te")):
                    stem_ex[lang][key] = self.example(r, None)
            for k in ks:
                ex = examples[self.narratives[k].id]
                if len(ex) < 40:
                    ex.append(self.example(r, snips.get(k), kbe.get(self.narratives[k].id), self.narratives[k].id))
        chosen = {}
        for nid, exs in examples.items():
            by_outlet, picked = set(), []
            for ex in sorted(exs, key=lambda e: e.get("s") is not None):
                if ex["o"] not in by_outlet:
                    picked.append(ex)
                    by_outlet.add(ex["o"])
                if len(picked) >= EXAMPLES:
                    break
            chosen[nid] = picked
        forms = {lang: {k: display_form(c, k, lang) for k, c in fc.items() if df[lang][k] >= RISING_MIN[lang]}
                 for lang, fc in form_counts.items()}
        return {"totals": dict(totals), "listed": {o: v for o, v in listed.items() if v}, "framed": framed,
                "machine": dict(machine),
                "nar": {k: dict(v) for k, v in nar.items()}, "dis": {k: dict(v) for k, v in dis.items()},
                "df": {lang: dict(c) for lang, c in df.items()}, "forms": forms,
                "examples": chosen, "stem_ex": stem_ex, "voices": voices,
                "countries": {k: dict(v) for k, v in countries.items()},
                "cf": {k: dict(v) for k, v in cf.items()},
                "tags": {o: dict(c) for o, c in tags.items()}, "sections": {o: dict(c) for o, c in sections.items()},
                "src": {o: dict(c) for o, c in src.items()}, "cite": {k: dict(c) for k, c in cite.items()}, "cname": cname,
                "posts": {lang: {k: v for k, v in p.items() if len(v) >= RISING_MIN[lang]} for lang, p in posts.items()}}

    def index_doc(self, idx: "MonthIndex", r: dict, ks: list[int], snips: dict[int, str], machine: bool = False,
                  countries=()):
        o = r["o"]
        lang = self.olang.get(o, "tr")
        ts = int(parse_dt(r["p"]).timestamp())
        lead = r.get("d", "")
        kbe = r.get("kbe") or {}
        doc = [self.oidx[o], ts, r["t"], r.get("te", ""), truncate(lead, SEARCH_LEAD), r["u"], ks,
               {str(k): v for k, v in snips.items()}, r.get("h", ""), (r.get("r") or "")[:10], r.get("a", ""),
               self.headline_only(r), r.get("w", 0),
               r.get("ar", ""), doc_de := truncate(r.get("de", ""), SEARCH_LEAD),
               {str(k): kbe[self.narratives[k].id] for k in snips if self.narratives[k].id in kbe},
               int(machine), self.glossed_doc(r, doc_de, snips)]
        while len(doc) > 13 and not doc[-1]:
            doc.pop()
        terms = index_terms(" ".join(x for x in (r["t"], lead) if x), lang)
        if lang != "en":
            en_text = " ".join(x for x in (r.get("te", ""), r.get("de", "")) if x)
            if en_text:
                terms += index_terms(en_text, "en")
        idx.add(doc, self.oidx[o], terms, countries)
        return {st for _, st in terms}

    def glossed_doc(self, r: dict, de: str, snips: dict[int, str]) -> dict:
        if not r.get("_g"):
            return {}
        out = {f: sp for f, text in (("te", r.get("te", "")), ("de", de)) if (sp := utf16_spans(r["_g"].get(f), text))}
        s = {str(k): sp for k in snips
             if (sp := utf16_spans((r["_g"].get("kbe") or {}).get(self.narratives[k].id), (r.get("kbe") or {}).get(self.narratives[k].id, "")))}
        if s:
            out["s"] = s
        return out

    def feed_item(self, r: dict, ks: list[int], codes, stems: set[str]) -> dict:
        item = {k: r[k] for k in ("id", "o", "p", "t", "u", "te", "d", "de", "ar") if r.get(k)}
        item["k"] = [self.narratives[k].id for k in ks]
        item["c"] = sorted(codes)
        item["q"] = [s.id for s in self.searches if s.matches(stems)]
        return item

    def parquet_row(self, r: dict, ks: list[int], codes, v, machine: bool = False) -> dict:
        fam = lambda f: [self.narratives[k].id for k in ks if self.narratives[k].family == f]  # noqa: E731
        return parquet.row(r, self.omap[r["o"]], fam("framing"), fam("topic"), list(codes),
                           (v[0], v[1]) if v else None, machine, self.headline_only(r))

    def headline_only(self, r: dict) -> int:
        return int(r.get("via") == "feed" and self.ofetch.get(r["o"], False))

    def example(self, r: dict, snippet: str | None, snippet_en: str | None = None, nid: str | None = None) -> dict:
        ex = {"o": r["o"], "t": r["t"], "u": r["u"], "p": r["p"][11:16], "id": r["id"],
              "h": r.get("h", ""), "r": (r.get("r") or "")[:10], "w": r.get("w", 0)}
        if r.get("te"):
            ex["te"] = r["te"]
        if r.get("ar"):
            ex["ar"] = r["ar"]
        if self.headline_only(r):
            ex["f"] = 1
        if snippet:
            ex["s"] = snippet
            if snippet_en:
                ex["se"] = snippet_en
        g = glossed(r, ex.get("te", ""), ex.get("se", ""), nid)
        if g:
            ex["g"] = g
        return ex

    def day_stories(self, recs: list[dict]) -> tuple[list[dict], dict]:
        groups = analysis.stories(recs, [self.olang.get(r["o"], "tr") for r in recs])
        shown, led, joined, lags, pairs = [], Counter(), Counter(), defaultdict(list), defaultdict(Counter)
        sizes = Counter()
        for g in groups:
            first: dict[str, dict] = {}
            for i in g:
                first.setdefault(recs[i]["o"], recs[i])
            if len(first) < STORY_OUTLETS:
                continue
            sizes[len(first)] += 1
            members = list(first.values())
            t0 = parse_dt(members[0]["p"])
            leader = members[0]["o"]
            led[leader] += 1
            for r in members:
                joined[r["o"]] += 1
                if r["o"] != leader:
                    lags[r["o"]].append(round((parse_dt(r["p"]) - t0).total_seconds() / 60))
                    pairs[leader][r["o"]] += 1
            shown.append({"n": len(first), "a": len(g), "m": [
                {k: v for k, v in (("o", r["o"]), ("p", r["p"][11:16]), ("t", r["t"]), ("te", r.get("te")),
                                   ("u", r["u"])) if v} for r in members]})
        shown.sort(key=lambda st: (-st["n"], st["m"][0]["p"]))
        stats = {"sizes": dict(sizes), "led": dict(led), "joined": dict(joined), "lags": dict(lags),
                 "pairs": {k: dict(v) for k, v in pairs.items()}}
        return shown[:STORIES_SHOWN], stats

    # ── the Analysis page ─────────────────────────────────────────────────────
    def write_analysis(self, days: list[date]):
        through = self.complete_through(days)
        done = [d for d in days if through and d.isoformat() <= through]
        out = self.out / "data" / "analysis"
        for w, n in WINDOWS.items():
            wdays = done[-n:] if n else done
            prev = done[-2 * n:-n] if n and len(done) >= 2 * n else []
            sums = [self._summary_for(d) for d in wdays]
            psums = [self._summary_for(d) for d in prev]
            head = {"window": w, "days": [d.isoformat() for d in wdays],
                    "totals": {o: sum(s.get("totals", {}).get(o, 0) for s in sums) for o in self.oidx}}
            dump(out / "voices" / f"{w}.json", {**head, **self.voices_of(sums)})
            dump(out / "stories" / f"{w}.json", {**head, **self.stories_of(sums)})
            dump(out / "countries" / f"{w}.json", {**head, **self.countries_of(sums, psums)})
            dump(out / "tags" / f"{w}.json", {**head, **self.tags_of(sums, psums)})
            dump(out / "sources" / f"{w}.json", {**head, **self.sources_of(sums)})
        months = defaultdict(list)
        for d in done:
            months[d.isoformat()[:7]].append(self._summary_for(d))
        dump(self.out / "data" / "source_laundering.json",
             {"months": {m: self.sources_of(ss) for m, ss in sorted(months.items())}, "through": through})
        dump(out / "verbs.json", {"kinds": analysis.KINDS, "verbs": dict(sorted(
            {analysis.VERB_BASE[f]: k for f, k in analysis.VERB_KIND.items()}.items()))})

    def sources_of(self, sums: list[dict]) -> dict:
        by = defaultdict(Counter)
        flows: Counter = Counter()
        names: dict[str, str] = {}
        for s in sums:
            for o, c in (s.get("src") or {}).items():
                by[o].update(c)
            for key, c in (s.get("cite") or {}).items():
                for o, n in c.items():
                    flows[(key, o)] += n
            names.update(s.get("cname") or {})
        outlets = {}
        for o, c in by.items():
            n = sum(c.values())
            outlets[o] = {"n": n, "b": {b: c.get(b, 0) for b in sources.BUCKETS},
                          "anon": round(c.get("anonymous_expert", 0) / n, 4) if n else None}
        sp = sources.speakers()
        own = set(self.oidx)
        edge = lambda k, o, n: {"s": k, "name": names.get(k, k), "own": k if k in own else None, "o": o, "n": n,  # noqa: E731
                                "fringe": sources.is_fringe_to_state(k, o, sp)}
        ranked = sorted(flows.items(), key=lambda x: (-x[1], x[0]))
        return {"buckets": sources.BUCKETS, "outlets": outlets, "state": sorted(sp.wires),
                "edges": [edge(k, o, n) for (k, o), n in ranked[:SOURCES_SHOWN]],
                "fringe": [edge(k, o, n) for (k, o), n in ranked if sources.is_fringe_to_state(k, o, sp)],
                "sources": len({k for k, _ in flows})}

    def voices_of(self, sums: list[dict]) -> dict:
        out, kinds = {}, {}
        for lang in ("tr", "en"):
            agg: dict[str, dict] = {}
            for i, s in enumerate(sums):
                for key, e in (s.get("voices") or {}).get(lang, {}).items():
                    a = agg.setdefault(key, {"y": Counter(), "f": Counter(), "o": Counter(), "v": Counter(),
                                             "d": [0] * len(sums), "ex": e["ex"], "exd": i})
                    for field in ("y", "f", "o", "v"):
                        a[field].update(e[field])
                    a["d"][i] += sum(e["o"].values())
                    a["ex"], a["exd"] = e["ex"], i
            rows = []
            by_kind = defaultdict(list)
            for key, a in agg.items():
                n = sum(a["d"])
                by_kind[a["y"].most_common(1)[0][0]].append((n, key, a))
            kinds[lang] = {}
            for kind, items in by_kind.items():
                kinds[lang][kind] = sum(n for n, _, _ in items)
                for n, key, a in sorted(items, key=lambda x: (-x[0], x[1]))[:VOICES_SHOWN]:
                    rows.append({"k": key, "name": a["f"].most_common(1)[0][0], "y": kind, "n": n,
                                 "o": dict(a["o"].most_common(8)), "v": dict(a["v"].most_common(6)), "d": a["d"],
                                 "ex": {**{k: v for k, v in a["ex"].items() if k in ("o", "t", "te", "u", "p", "id", "h", "r", "w", "ar", "f", "g")},
                                        "d": self._day_of(sums, a["exd"])}})
            rows.sort(key=lambda r: -r["n"])
            out[lang] = rows
        by_outlet = defaultdict(Counter)
        for s in sums:
            for lang, entries in (s.get("voices") or {}).items():
                for e in entries.values():
                    kind = max(e["y"], key=e["y"].get)
                    for o, c in e["o"].items():
                        by_outlet[o][kind] += c
        return {"voices": out, "kinds": kinds, "outlets": {o: dict(c) for o, c in by_outlet.items()}}

    @staticmethod
    def _day_of(sums: list[dict], i: int) -> str | None:
        return sums[i].get("_day") if i < len(sums) else None

    def stories_of(self, sums: list[dict]) -> dict:
        led, joined, pairs, lags = Counter(), Counter(), defaultdict(Counter), defaultdict(list)
        per_day = []
        for s in sums:
            st = s.get("stories") or {}
            per_day.append({int(k): v for k, v in (st.get("sizes") or {}).items()})
            led.update(st.get("led") or {})
            joined.update(st.get("joined") or {})
            for o, v in (st.get("lags") or {}).items():
                lags[o].extend(v)
            for a, by in (st.get("pairs") or {}).items():
                pairs[a].update(by)

        def quartiles(v: list[int]) -> list[int] | None:
            if not v:
                return None
            v = sorted(v)
            return [v[len(v) // 4], v[len(v) // 2], v[(3 * len(v)) // 4]]
        return {"per_day": [sum(d.values()) for d in per_day],
                "big": [sum(c for k, c in d.items() if k >= 8) for d in per_day],
                "outlets": {o: {"j": joined[o], "l": led[o], "lag": quartiles(lags[o])} for o in joined},
                "pairs": {a: dict(b) for a, b in pairs.items()}, "min": STORY_OUTLETS}

    def countries_of(self, sums: list[dict], psums: list[dict]) -> dict:
        agg: dict[str, dict] = {}
        for i, s in enumerate(sums):
            for code, by in (s.get("countries") or {}).items():
                a = agg.setdefault(code, {"o": Counter(), "d": [0] * len(sums), "prev": 0})
                a["o"].update(by)
                a["d"][i] += sum(by.values())
        for s in psums:
            for code, by in (s.get("countries") or {}).items():
                if code in agg:
                    agg[code]["prev"] += sum(by.values())
        names = analysis.gazetteer().names
        framings = {n.id for n in self.narratives if n.family == "framing"}
        return {"countries": {code: {"n": sum(a["d"]), "o": dict(a["o"]), "d": a["d"],
                                     "prev": a["prev"] if psums else None} for code, a in agg.items()},
                "names": {code: names[code] for code in agg if code in names},
                "day_totals": [sum((s.get("totals") or {}).values()) for s in sums],
                "framing": analysis.country_framing(sums, psums, framings),
                "regions": {"east-med-balkans": list(REGIONAL_PRESET)}}

    def tags_of(self, sums: list[dict], psums: list[dict]) -> dict:
        def gather(ss, field):
            out = defaultdict(lambda: defaultdict(Counter))
            for s in ss:
                for o, by in (s.get(field) or {}).items():
                    for tag, c in by.items():
                        out[o][normalize(tag, "tr").strip()][tag] += c
            return out
        res = {}
        for field, shown in (("tags", TAGS_SHOWN), ("sections", SECTIONS_SHOWN)):
            now, before = gather(sums, field), gather(psums, field)
            for o, keys in now.items():
                ranked = sorted(keys.items(), key=lambda kv: -sum(kv[1].values()))[:shown]
                res.setdefault(o, {})[field] = [
                    [spell.most_common(1)[0][0], sum(spell.values()),
                     sum(before[o][k].values()) if psums else None] for k, spell in ranked]
                tagged = sum(sum(s.get(field, {}).get(o, {}).values()) for s in sums)
                res[o][f"{field}_n"] = tagged
        return {"outlets": res}

    # ── digests ───────────────────────────────────────────────────────────────
    def digest(self, d: date, history: dict) -> dict:
        key = d.isoformat()
        today = history[key]
        total = sum(today["totals"].values())
        past = [history[k] for k in sorted(history) if k < key][-BASELINE_DAYS:]
        past_total = [sum(p["totals"].values()) for p in past]
        spark_keys = [k for k in sorted(history) if k <= key][-30:]

        def count(day, nid):
            return sum(day["nar"].get(nid, {}).values())

        def share(day, nid):
            t = sum(day["totals"].values())
            return (count(day, nid) / t) if t else 0.0

        narratives = []
        for n in self.narratives:
            cnt = count(today, n.id)
            s = cnt / total if total else 0.0
            base = base_n = None
            if past and sum(past_total):
                hits = sum(count(p, n.id) for p in past)
                base = hits / sum(past_total)
                base_n = hits / len(past)
            narratives.append({
                "id": n.id, "n": cnt, "share": round(s, 5),
                "base": None if base is None else round(base, 5),
                "base_n": None if base_n is None else round(base_n, 1),
                "by": today["nar"].get(n.id, {}),
                "spark": [round(share(history[k], n.id), 5) for k in spark_keys],
                "spark_n": [count(history[k], n.id) for k in spark_keys],
                "ex": today["examples"].get(n.id, []),
            })
        return {"date": key, "total": total, "totals": today["totals"], "listed": today.get("listed", {}),
                "framed": today.get("framed", 0), "narratives": narratives, "spark_from": spark_keys[0],
                "rising": self.rising(d, history), "days": len(past) + 1}

    def rising(self, d: date, history: dict) -> dict:
        key = d.isoformat()
        today = history[key]
        past = [history[k] for k in sorted(history) if k < key][-RISING_BASELINE:]
        out = {}
        for lang in ("tr", "en"):
            n_today = sum(v for o, v in today["totals"].items() if self.olang.get(o) == lang)
            if len(past) < 3 or not n_today:
                out[lang] = []
                continue
            n_past = sum(sum(v for o, v in p["totals"].items() if self.olang.get(o) == lang) for p in past) / len(past)
            if not n_past:
                out[lang] = []
                continue
            scored = []
            for w, c in today["df"][lang].items():
                if c < RISING_MIN[lang]:
                    continue
                base = sum(p["df"][lang].get(w, 0) for p in past) / len(past)
                score = ((c + 0.5) / n_today) / ((base + 0.5) / n_past)
                if score >= 2.0 and poisson_tail(c, (base + 0.5) * n_today / n_past) < RISING_P:
                    scored.append((score, c, base, w))
            scored.sort(reverse=True)
            posts = today["posts"][lang]
            example = lambda w: (today["stem_ex"][lang].get(w) or {}).get("u")  # noqa: E731
            groups: list[list] = []
            for cand in scored[:40]:
                heads = set(posts.get(cand[3], ()))
                for g in groups:
                    lead = g[0][1]
                    if len(heads & lead) >= 0.6 * min(len(heads), len(lead)) or \
                            (example(cand[3]) and example(cand[3]) == example(g[0][0][3])):
                        g.append((cand, heads))
                        break
                else:
                    groups.append([(cand, heads)])
            out[lang] = [self.rising_item(g, today, lang) for g in groups[:RISING_SHOWN]]
        return out

    def rising_item(self, group: list, today: dict, lang: str) -> dict:
        (score, c, base, lead), lead_heads = group[0]
        ex = today["stem_ex"][lang].get(lead)
        union = set().union(*(h for _, h in group))
        pos = {}
        for i, _, k in headline_words(ex["t"], lang) if ex else ():
            pos.setdefault(k, i)
        members = sorted(group, key=lambda m: pos.get(m[0][3], 999))
        words = [today["forms"][lang].get(m[0][3], m[0][3]) for m in members]
        label = words[0]
        for (m, prev) in zip(members[1:], members):
            a, b = pos.get(prev[0][3]), pos.get(m[0][3])
            label += (" " if a is not None and b is not None and b == a + 1 else " · ") + today["forms"][lang].get(m[0][3], m[0][3])
        common = [today["forms"][lang].get(m[0][3], m[0][3]) for m in members if len(m[1]) >= 0.8 * len(union)]
        return {"w": label, "k": lead, "words": words, "q": " ".join(common) or words[0],
                "n": c, "base": round(base, 2), "x": round(score, 1), "ex": ex}

    # ── assembly ──────────────────────────────────────────────────────────────
    def run(self):
        t0 = time.monotonic()
        days = [d for d in available_days() if d >= START_DATE]
        self.recent = set(days[-FEED_DAYS:])
        data = self.out / "data"
        self.copy_site()
        months: dict[str, list[date]] = defaultdict(list)
        for d in days:
            months[f"{d:%Y-%m}"].append(d)
        history: dict = {}
        prev_key = ""
        month_list = sorted(months)
        for month in month_list:
            mdays = months[month]
            key = self.month_key(month, mdays, prev_key)
            cdir = CACHE / month
            kfile = cdir / "key.txt"
            if kfile.exists() and kfile.read_text() == key and (cdir / "summary.json").exists():
                with open(cdir / "summary.json", encoding="utf-8") as fh:
                    history.update(json.load(fh))
                log.info("month %s: cached", month)
            else:
                self.build_month(month, mdays, history, cdir)
                kfile.write_text(key)
            if month in month_list[-SEARCH_MONTHS:]:
                shutil.copytree(cdir / "search", data / "search", dirs_exist_ok=True)
            shutil.copytree(cdir / "days", data / "days", dirs_exist_ok=True)
            shutil.copytree(cdir / "stories", data / "analysis" / "stories" / "day", dirs_exist_ok=True)
            prev_key = key
            keep = sorted(history)[-max(BASELINE_DAYS, RISING_BASELINE, 30) - 1:]
            history = {k: history[k] for k in keep} if month != month_list[-1] else history
        self.write_parquet(month_list, days)
        cov = load_coverage()
        self.write_series(days, cov)
        self.write_examples(days)
        self.write_analysis(days)
        self.write_brief(days)
        self.write_rewrites(days)
        self.write_feeds(days)
        self.write_exports(days)
        self.write_meta(days, month_list[-SEARCH_MONTHS:], cov)
        self.prerender(days)
        self.prune_day_cache(month_list)
        log.info("site built in %.1fs → %s", time.monotonic() - t0, self.out)

    def write_rewrites(self, days: list[date]):
        from . import rewrites
        dump(self.out / "data" / "analysis" / "rewrites.json",
             rewrites.gather(days[-rewrites.DAYS:], [o.id for o in self.outlets], self.is_machine, self.glossary.fix,
                             self.complete_through(days), frozenset(self.omachine)))

    # ── the weekly brief ──────────────────────────────────────────────────────
    def weeks(self, days: list[date]) -> list[list[date]]:
        through = self.complete_through(days)
        by: dict[tuple, list[date]] = defaultdict(list)
        for d in days:
            by[tuple(d.isocalendar())[:2]].append(d)
        out = []
        for (y, w), ds in sorted(by.items()):
            sunday = date.fromisocalendar(y, w, 7)
            if through and sunday.isoformat() <= through:
                out.append(ds)
        return out

    def write_brief(self, days: list[date]):
        weeks = self.weeks(days)
        out = self.out / "data" / "brief"
        index, entries, trend = [], [], []
        for i, wdays in enumerate(weeks):
            base_days = [d for w in weeks[max(0, i - BRIEF_BASE_WEEKS):i] for d in w]
            prev_days = weeks[i - 1] if i else []
            b = self.brief(wdays, prev_days, base_days, days)
            dump(out / f"{b['week']}.json", b)
            index.append({"week": b["week"], "from": b["from"], "to": b["to"]})
            ab = b["abroad"]
            trend.append({"week": b["week"], "from": b["from"], "to": b["to"], "jsd": ab["jsd"], "n": ab["n"],
                          "framed": ab["framed"], "outlets": {k: len(v) for k, v in ab["outlets"].items()}})
            entries.append(b)
        index.reverse()
        dump(out / "index.json", index)
        dump(self.out / "data" / "divergence.json", {"weeks": trend, "gap_min": divergence.GAP_MIN,
                                                     "gap_ratio": divergence.GAP_RATIO})
        updated = iso_utc()
        feed_entries = [feeds.text_entry(f"urn:eurus:brief:{b['week']}",
                                         f"The week in the Turkish state & pro-gov press, {b['from']} – {b['to']}",
                                         f"{b['to']}T23:59:59+03:00", self.href(f"brief.html?w={b['week']}"),
                                         self.brief_text(b)) for b in reversed(entries[-12:])]
        feeds.write_feed(self.out / "feeds" / "brief.xml", "urn:eurus:feed:brief",
                         "Eurus — the week in the Turkish state & pro-government press",
                         "Every Monday: the framings that rose, the week's events and biggest stories, who spoke, which "
                         "countries were named, and what was not collected.", self.href("feeds/brief.xml"),
                         self.href("brief.html"), updated, feed_entries)

    def brief(self, wdays: list[date], prev_days: list[date], base_days: list[date], days: list[date]) -> dict:
        y, w, _ = wdays[0].isocalendar()
        sums = [self._summary_for(d) for d in wdays]
        psums = [self._summary_for(d) for d in prev_days]
        bsums = [self._summary_for(d) for d in base_days]
        total = lambda ss: sum(sum(s.get("totals", {}).values()) for s in ss)  # noqa: E731
        count = lambda ss, nid: sum(sum(s.get("nar", {}).get(nid, {}).values()) for s in ss)  # noqa: E731
        n_week, n_base = total(sums), total(bsums)
        rows = []
        for n in self.narratives:
            c = count(sums, n.id)
            share = c / n_week if n_week else 0
            base = count(bsums, n.id) / n_base if n_base else None
            rows.append({"id": n.id, "family": n.family, "n": c, "share": round(share, 5),
                         "base": None if base is None else round(base, 5),
                         "x": round(share / base, 2) if base else None})
        movers = [r for r in rows if r["x"] is not None and r["n"] >= BRIEF_MIN]
        rising = sorted((r for r in movers if r["x"] >= 1.2), key=lambda r: -r["x"])[:BRIEF_SHOWN]
        falling = sorted((r for r in movers if r["x"] <= 1 / 1.2), key=lambda r: r["x"])[:BRIEF_SHOWN // 2]
        top = sorted((r for r in rows if r["family"] == "framing"), key=lambda r: -r["n"])[:BRIEF_SHOWN]
        events = []
        for d in wdays:
            p = self.out / "data" / "days" / f"{d.isoformat()}.json"
            if p.exists():
                dg = json.loads(p.read_text(encoding="utf-8"))
                for lang, items in (dg.get("rising") or {}).items():
                    for it in items:
                        ex = it.get("ex") or {}
                        events.append({"w": it["w"], "q": it["q"], "n": it["n"], "x": it["x"], "lang": lang,
                                       "d": d.isoformat(), "ex": {k: ex[k] for k in ("o", "t", "te", "u") if ex.get(k)}})
        events.sort(key=lambda e: (-e["n"], e["d"]))
        stories = []
        for d in wdays:
            p = self.out / "data" / "analysis" / "stories" / "day" / f"{d.isoformat()}.json.gz"
            if p.exists():
                with gzip.open(p, "rt", encoding="utf-8") as fh:
                    for st in json.load(fh)[:10]:
                        first = st["m"][0]
                        stories.append({"n": st["n"], "d": d.isoformat(), "o": [m["o"] for m in st["m"]],
                                        "first": {k: first[k] for k in ("o", "p", "t", "te", "u") if first.get(k)}})
        stories.sort(key=lambda st: (-st["n"], st["d"], st["first"].get("p", "")))
        voices = self.voices_of(sums)
        pvoices = self.voices_of(psums) if psums else {"voices": {}}
        prev_n = {(lang, v["k"]): v["n"] for lang, vs in pvoices["voices"].items() for v in vs}
        speakers = {lang: [{"name": v["name"], "y": v["y"], "n": v["n"], "prev": prev_n.get((lang, v["k"])) if psums else None,
                            "v": next(iter(v["v"]), None), "k": v["k"]}
                           for v in vs[:BRIEF_SHOWN]] for lang, vs in voices["voices"].items()}
        ctry = self.countries_of(sums, psums)
        names = ctry["names"]
        countries = sorted(({"c": c, "name": names.get(c, c), "n": v["n"], "prev": v["prev"]}
                            for c, v in ctry["countries"].items() if c != "TR"), key=lambda r: -r["n"])
        rose = sorted((r for r in countries if r["prev"] and r["n"] >= BRIEF_MIN and r["n"] >= 1.5 * r["prev"]),
                      key=lambda r: -r["n"] / r["prev"])
        idx = {d: i for i, d in enumerate(days)}
        gaps = {}
        for o, codes in getattr(self, "_cov_codes", {}).items():
            missing = [d.isoformat() for d in wdays if d in idx and idx[d] < len(codes) and codes[idx[d]] == "m"]
            if missing and next(o2.enabled for o2 in self.outlets if o2.id == o):
                gaps[o] = missing
        return {
            "week": f"{y}-W{w:02d}", "from": wdays[0].isoformat(), "to": wdays[-1].isoformat(), "days": len(wdays),
            "total": n_week, "prev_total": total(psums) if psums else None, "prev_days": len(prev_days),
            "base_weeks": len({tuple(d.isocalendar())[:2] for d in base_days}),
            "machine": sum(sum(s.get("machine", {}).values()) for s in sums),
            "outlets": {o: sum(s.get("totals", {}).get(o, 0) for s in sums) for o in self.oidx
                        if any(s.get("totals", {}).get(o) for s in sums)},
            "framed": sum(s.get("framed", 0) for s in sums),
            "rising": rising, "falling": falling, "top": top,
            "events": events[:BRIEF_SHOWN + 4], "stories": stories[:BRIEF_SHOWN], "speakers": speakers,
            "countries": countries[:BRIEF_SHOWN], "countries_rose": rose[:BRIEF_SHOWN // 2], "gaps": gaps,
            "abroad": self.abroad(sums, wdays, days),
        }

    def abroad(self, sums: list[dict], wdays: list[date], days: list[date]) -> dict:
        idx = {d: i for i, d in enumerate(days)}
        complete = divergence.complete_outlets(getattr(self, "_cov_codes", {}), idx, wdays)
        audience = {o.id: o.audience for o in self.outlets}
        framings = {n.id for n in self.narratives if n.family == "framing"}
        topics = {n.id for n in self.narratives if n.family == "topic"}
        return divergence.week(sums, audience, complete, framings, topics)

    def brief_text(self, b: dict) -> str:
        label = {n.id: n.label.get("en", n.id) for n in self.narratives}
        oname = {o.id: o.name for o in self.outlets}
        lines = [f"{b['total']:,} articles from {len(b['outlets'])} outlets"
                 + (f" ({b['total'] / b['prev_total'] * 100 - 100:+.0f}% on the week before)." if b.get("prev_total") else ".")]
        if b["rising"]:
            lines.append("Rose against the previous weeks: " + "; ".join(
                f"{label[r['id']]} ×{r['x']:.1f} ({r['n']:,} articles)" for r in b["rising"]) + ".")
        if b["events"]:
            lines.append("Events: " + "; ".join(
                f"{e['w']} ({e['d'][5:]}, {e['n']} headlines){' — ' + e['ex']['te'] if e['ex'].get('te') else ''}"
                for e in b["events"][:6]) + ".")
        if b["stories"]:
            lines.append("Stories the most outlets ran: " + "; ".join(
                f"{s['first'].get('te') or s['first'].get('t')} ({s['n']} outlets, {oname.get(s['first']['o'], s['first']['o'])} first)"
                for s in b["stories"][:5]) + ".")
        sp = (b["speakers"].get("tr") or [])[:5]
        if sp:
            lines.append("Quoted most: " + ", ".join(f"{v['name']} ({v['n']})" for v in sp) + ".")
        if b["countries"]:
            lines.append("Countries named most: " + ", ".join(f"{c['name']} ({c['n']:,})" for c in b["countries"][:6]) + ".")
        if b["gaps"]:
            lines.append("Not collected: " + "; ".join(f"{oname.get(o, o)} ({len(ds)} days)" for o, ds in b["gaps"].items()) + ".")
        if b.get("machine"):
            lines.append(f"Left out: {b['machine']:,} machine-written items.")
        lines.append("Pattern matches, not a reading of every article: see the Method page.")
        return "\n\n".join(lines)

    # ── feeds ─────────────────────────────────────────────────────────────────
    def feed_items(self, d: date) -> list[dict]:
        p = CACHE / f"{d:%Y-%m}" / "feed" / f"{d.isoformat()}.json.gz"
        if p.exists():
            with gzip.open(p, "rt", encoding="utf-8") as fh:
                return json.load(fh)
        return self.day_results([d])[d]["feed"]

    def href(self, path: str) -> str:
        return f"{self.base_url}/{path}" if self.base_url else path

    def write_feeds(self, days: list[date]):
        recent = days[-FEED_DAYS:]
        items = [it for d in recent for it in self.feed_items(d)]
        items.sort(key=lambda it: it["p"], reverse=True)
        buckets: dict[tuple[str, str], list[dict]] = defaultdict(list)
        counts: dict[tuple[str, str], int] = Counter()
        for it in items:
            keys = [("outlet", it["o"])] + [("framing", k) for k in it.get("k", [])] + \
                   [("country", c) for c in it.get("c", [])] + [("search", q) for q in it.get("q", [])] + \
                   ([("region", "east-med-balkans")] if set(it.get("c", [])) & set(REGIONAL_PRESET) else [])
            for key in keys:
                counts[key] += 1
                if len(buckets[key]) < FEED_ENTRIES:
                    buckets[key].append(it)
        names = {o.id: o.name for o in self.outlets}
        nlabel = {n.id: n.label.get("en", n.id) for n in self.narratives}
        cname = analysis.gazetteer().names
        slabel = {s.id: s.label.get("en", s.id) for s in self.searches}
        sfirst = {s.id: s.any[0][0] for s in self.searches}
        updated = iso_utc()
        span = f"{recent[0].isoformat()} – {recent[-1].isoformat()}" if recent else ""
        listing: dict[str, dict] = {"outlet": {}, "framing": {}, "country": {}, "search": {}, "region": {}}
        written: dict[tuple[str, str], tuple[str, str, str]] = {}
        targets = (
            [("outlet", o.id, f"outlet: {o.name}", f"outlets.html#{o.id}") for o in self.outlets if o.enabled] +
            [("framing", n.id, f"{n.family}: {nlabel[n.id]}", f"narratives.html#{n.id}") for n in self.narratives] +
            [("country", c, f"country: {cname.get(c, c)}", f"archive.html?c={c}")
             for (kind, c) in sorted(counts) if kind == "country"] +
            [("region", "east-med-balkans", "Greece, Cyprus & Levant/Balkans", "analysis.html?cr=east-med-balkans#countries")] +
            [("search", s.id, f"saved search: {slabel[s.id]}", f"archive.html?q={sfirst[s.id]}") for s in self.searches])
        for kind, key, title, page in targets:
            path = f"feeds/{kind}/{key}.xml"
            entries = [feeds.article_entry(it, names.get(it["o"], it["o"]), [nlabel[k] for k in it.get("k", []) if k in nlabel])
                       for it in buckets.get((kind, key), [])]
            feeds.write_feed(self.out / path, f"urn:eurus:feed:{kind}:{key}", f"Eurus — {title}",
                             f"The newest of the Turkish state and pro-government press's headlines, with English machine translations, "
                             f"{span} (Turkey time); at most {FEED_ENTRIES}.", self.href(path), self.href(page),
                             updated, entries)
            listing[kind][key] = counts.get((kind, key), 0)
            written[(kind, key)] = (title, path, page)
        bundles = self.write_opml(written, format_datetime(datetime.now(timezone.utc), usegmt=True))
        dump(self.out / "data" / "feeds.json", {
            "days": [d.isoformat() for d in recent], "entries": FEED_ENTRIES, "feeds": listing,
            "searches": [{"id": s.id, "label": s.label} for s in self.searches],
            "countries": {c: cname.get(c, c) for c in listing["country"]}, "bundles": bundles})

    def write_opml(self, written: dict, created: str) -> list[dict]:
        fam = {n.id: n.family for n in self.narratives}
        ogroup = {o.id: o.group for o in self.outlets}
        sets = [("all", None, None, lambda k, key: True),
                ("framings", "framing", None, lambda k, key: k == "framing" and fam.get(key) == "framing"),
                ("topics", "framing", None, lambda k, key: k == "framing" and fam.get(key) == "topic"),
                ("outlets", "outlet", None, lambda k, key: k == "outlet")]
        sets += [(f"outlets-{g}", "outlet", g, lambda k, key, g=g: k == "outlet" and ogroup.get(key) == g)
                 for g in GROUPS]
        sets += [("countries", "country", None, lambda k, key: k == "country"),
                 ("east-med-balkans", "country", None, lambda k, key: k == "country" and key in REGIONAL_PRESET),
                 ("searches", "search", None, lambda k, key: k == "search")]
        out = []
        for bid, kind, group, pick in sets:
            items = [(title, self.href(path), self.href(page)) for (k, key), (title, path, page) in written.items()
                     if pick(k, key)]
            if not items:
                continue
            path = f"feeds/opml/{bid}.opml"
            name = {"all": "every feed", "framings": "all framings", "topics": "all topics", "outlets": "all outlets",
                    "countries": "all countries named", "east-med-balkans": "Greece, Cyprus & Levant/Balkans",
                    "searches": "all saved searches"}.get(bid) or f"outlets, {group}"
            feeds.write_opml(self.out / path, f"Eurus — {name}", created, items)
            out.append({"id": bid, "kind": kind, **({"group": group} if group else {}), "n": len(items), "path": path})
        return out

    def prerender(self, days: list[date]) -> None:
        if not days:
            return
        through = self.complete_through(days)
        day = through if through and through >= days[0].isoformat() else days[-1].isoformat()
        path = self.out / "data" / "days" / f"{day}.json"
        if not path.exists():
            return
        with open(path, encoding="utf-8") as fh:
            dg = json.load(fh)
        ex_path = path.with_suffix(".ex.json")
        examples = json.loads(ex_path.read_text(encoding="utf-8")) if ex_path.exists() else {}
        codes = getattr(self, "_cov_codes", {}) or {}
        i = [d.isoformat() for d in days].index(day)
        missing = [o.name for o in self.outlets if o.enabled and not dg["totals"].get(o.id)
                   and (codes.get(o.id) or "m" * len(days))[i:i + 1] in ("m", "")]
        story_path = self.out / "data" / "analysis" / "stories" / "day" / f"{day}.json.gz"
        stories = json.loads(gzip.decompress(story_path.read_bytes())) if story_path.exists() else []
        x = prerender.summary(dg, day, open_day=bool(through) and day > through,
                              labels={n.id: n.label["en"] for n in self.narratives},
                              families={n.id: n.family for n in self.narratives},
                              outlets={o.id: o.name for o in self.outlets},
                              s=prerender.en_strings(ROOT / "site" / "assets" / "js" / "i18n.js"), examples=examples,
                              enabled=sum(o.enabled for o in self.outlets), missing=missing,
                              story=stories[0] if stories else None)
        prerender.apply_today(self.out / "index.html", x, self.base_url)

    def copy_site(self):
        src = ROOT / "site"
        if self.out.exists():
            shutil.rmtree(self.out)
        shutil.copytree(src, self.out, ignore=shutil.ignore_patterns("partials"))
        partials = {p.stem: p.read_text(encoding="utf-8") for p in (src / "partials").glob("*.html")}
        for page in self.out.glob("*.html"):
            html = page.read_text(encoding="utf-8")
            for name, body in partials.items():
                html = html.replace(f"<!-- include:{name} -->", body.strip())
            html = html.replace("</head>", preload_links(page.name, html, src) + "</head>", 1)
            html = prerender.page_tags(html, page.name, self.base_url)
            page.write_text(html, encoding="utf-8", newline="\n")
        (self.out / ".nojekyll").write_text("")

    def write_examples(self, days: list[date], last: int = 8):
        by_nid = defaultdict(list)
        for d in reversed(days[-last:]):
            key = d.isoformat()
            with open(self.out / "data" / "days" / f"{key}.ex.json", encoding="utf-8") as fh:
                for nid, exs in json.load(fh).items():
                    by_nid[nid] += [{**ex, "d": key} for ex in exs]
        for n in self.narratives:
            dump(self.out / "data" / "examples" / f"{n.id}.json", by_nid.get(n.id, []))

    def write_series(self, days: list[date], cov: dict):
        ids = [o.id for o in self.outlets]
        totals = {o: [0] * len(days) for o in ids}
        machine = {o: [0] * len(days) for o in ids}
        nar = {n.id: {o: [0] * len(days) for o in ids} for n in self.narratives}
        for i, d in enumerate(days):
            summary = self._summary_for(d)
            for o, v in summary.get("totals", {}).items():
                if o in totals:
                    totals[o][i] = v
            for o, v in summary.get("machine", {}).items():
                if o in machine:
                    machine[o][i] = v
            for nid, by in summary.get("nar", {}).items():
                if nid in nar:
                    for o, v in by.items():
                        if o in nar[nid]:
                            nar[nid][o][i] = v
        self._cov_codes = self.coverage_codes(days, {o: [a + b for a, b in zip(totals[o], machine[o])] for o in ids}, cov)
        dump(self.out / "data" / "series.json", {
            "days": [d.isoformat() for d in days],
            "totals": {o: v for o, v in totals.items() if any(v)},
            "machine": {o: v for o, v in machine.items() if any(v)},
            "nar": {nid: {o: v for o, v in by.items() if any(v)} for nid, by in nar.items()},
            "cov": self._cov_codes,
            "gaps": self.feed_gaps(days),
        })

    def feed_gaps(self, days: list[date]) -> dict[str, dict[str, list[list[str]]]]:
        out = {}
        for o in self.outlets:
            if not o.gaps:
                continue
            skip = re.compile(o.gaps["skip"]) if o.gaps.get("skip") else None
            times = sorted(parse_dt(r["p"]) for d in days for r in read_day(d, o.id)
                           if not (skip and skip.search(r["u"])))
            gaps = by_trt_day(silences(times, float(o.gaps.get("minutes", 45))))
            if gaps:
                out[o.id] = gaps
        return out

    def coverage_codes(self, days: list[date], totals: dict, cov: dict) -> dict[str, str]:
        out = {}
        for o in self.outlets:
            by = cov.get(o.id, {})
            busy = sorted(v for v in totals[o.id] if v)
            typical = busy[len(busy) // 2] if busy else 0
            row = []
            for i, d in enumerate(days):
                e = by.get(d.isoformat())
                n = totals[o.id][i]
                if e is None:
                    row.append("p" if n else "m")
                elif not n and (e.get("status") == "feed" or typical >= 20):
                    row.append("m")
                else:
                    row.append({"complete": "c", "partial": "p", "feed": "f"}.get(e.get("status"), "p"))
            if o.enabled or any(totals[o.id]) or any(ch != "m" for ch in row):
                out[o.id] = "".join(row)
        return out

    def write_exports(self, days: list[date]):
        out = self.out / "exports"
        cfg = load_disarm()
        through = self.complete_through(days)
        done = [d for d in days if through and d.isoformat() <= through]
        for n in (7, 30):
            wdays = done[-n:]
            if wdays:
                t = disarm_export.tally([self._summary_for(d) for d in wdays], self.narratives)
                dump(out / f"disarm-layer-{n}d.json", disarm_export.navigator_layer(
                    t, cfg, wdays[0], wdays[-1], self.href("narratives.html")), pretty=True)
        weeks = self.weeks(days)
        if weeks:
            wdays = weeks[-1]
            y, w, _ = wdays[0].isocalendar()
            week = f"{y}-W{w:02d}"
            t = disarm_export.tally([self._summary_for(d) for d in wdays], self.narratives)
            repo = os.environ.get("GITHUB_REPOSITORY")
            dump(out / "weekly-stix.json", disarm_export.stix_bundle(
                t, cfg, week, wdays[0], wdays[-1], self.href(f"brief.html?w={week}"),
                f"https://github.com/{repo}" if repo else ""), pretty=True)

    def complete_through(self, days: list[date]) -> str | None:
        if not days:
            return None
        ends = []
        for r in load_runs():
            if r.get("mode") not in ("daily", "backfill") or not r.get("at"):
                continue
            started = parse_dt(r["at"]).astimezone(TRT).date()
            reach = [date.fromisoformat(v["range"][1]) for v in r.get("outlets", {}).values() if v.get("range")]
            if reach:
                ends.append(min(started - timedelta(days=1), max(reach)))
        done = max(ends) if ends else today_trt() - timedelta(days=1)
        return min(done, days[-1]).isoformat()

    def _summary_for(self, d: date) -> dict:
        month = f"{d:%Y-%m}"
        if not hasattr(self, "_summary_cache"):
            self._summary_cache = {}
        if month not in self._summary_cache:
            with open(CACHE / month / "summary.json", encoding="utf-8") as fh:
                self._summary_cache[month] = json.load(fh)
        return {**self._summary_cache[month].get(d.isoformat(), {}), "_day": d.isoformat()}

    def write_meta(self, days: list[date], months: list[str], cov: dict):
        per_outlet = defaultdict(lambda: {"n": 0, "days": 0, "first": None, "last": None, "listed": 0, "machine": 0})
        for d in days:
            summary = self._summary_for(d)
            for o, v in summary.get("totals", {}).items():
                s = per_outlet[o]
                s["n"] += v
                s["days"] += 1
                s["first"] = s["first"] or d.isoformat()
                s["last"] = d.isoformat()
            for o, v in summary.get("listed", {}).items():
                per_outlet[o]["listed"] += v
            for o, v in summary.get("machine", {}).items():
                per_outlet[o]["machine"] += v
        outlets = []
        for o in self.outlets:
            info = o.public()
            info.update(per_outlet.get(o.id, {"n": 0, "days": 0, "first": None, "last": None, "listed": 0, "machine": 0}))
            outlets.append(info)
        compact_cov = {}
        for oid, by_day in cov.items():
            compact_cov[oid] = {d: [v.get("n", 0), v.get("found", 0), v.get("published"),
                                    {"complete": "c", "partial": "p", "feed": "f"}.get(v.get("status"), "p")]
                                for d, v in sorted(by_day.items())}
        dump(self.out / "data" / "coverage.json", compact_cov)
        runs = recent_runs(load_runs())
        repo = os.environ.get("GITHUB_REPOSITORY")
        contexts = load_contexts()
        dump(self.out / "data" / "meta.json", {
            "generated": iso_utc(), "version": BUILD_VERSION, "base_url": self.base_url,
            "repo": f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}" if repo else None,
            "start": START_DATE.isoformat(),
            "first": days[0].isoformat() if days else None,
            "last": days[-1].isoformat() if days else None,
            "complete_through": self.complete_through(days),
            "articles": sum(s["n"] for s in per_outlet.values()),
            "outlets": outlets,
            "narratives": [dict(n.public(), idx=i) for i, n in enumerate(self.narratives)],
            "contexts": contexts,
            "regional_preset": {"id": "east-med-balkans", "codes": list(REGIONAL_PRESET)},
            "search": {"months": months, "nb": NB, "block": BLOCK, "codes": CODES,
                       "stop": sorted(STOP_TR | STOP_EN)},
            "lexicon": self.lex_fp,
            "glossary": len(self.glossary.entries),
            "runs": [{"at": r.get("at"), "mode": r.get("mode"), "seconds": r.get("seconds"),
                      "outlets": sorted(r.get("outlets", {})),
                      "new": sum(v.get("new", 0) for v in r.get("outlets", {}).values()),
                      "problems": {k: p for k, v in r.get("outlets", {}).items() if (p := run_problems(v))}}
                     for r in runs],
        })


IMPORT_RE = re.compile(r'^\s*(?:import|export)\b[^;]*?\bfrom\s*"(\./[^"]+)"', re.M | re.S)
PAGE_DATA = {"index.html": ["series.json"], "narratives.html": ["series.json"],
             "outlets.html": ["series.json", "coverage.json"]}


def module_graph(entry: str, js_dir: Path) -> list[str]:
    seen, todo = [], [entry]
    while todo:
        name = todo.pop(0)
        path = js_dir / name
        if name in seen or not path.exists():
            continue
        seen.append(name)
        todo += [m[2:] for m in IMPORT_RE.findall(path.read_text(encoding="utf-8"))]
    return seen


def preload_links(page: str, html: str, src: Path) -> str:
    m = re.search(r'<script type="module" src="assets/js/([^"]+)"', html)
    if not m:
        return ""
    links = [f'<link rel="modulepreload" href="assets/js/{name}">'
             for name in module_graph(m.group(1), src / "assets" / "js")[1:]]
    for f in ["meta.json"] + PAGE_DATA.get(page, []):
        links.append(f'<link rel="preload" href="data/{f}" as="fetch" crossorigin>')
    return "".join(f"{link}\n" for link in links)


def build(out_dir: str = "_site", base_url: str = "") -> None:
    Builder(Path(out_dir), base_url).run()
