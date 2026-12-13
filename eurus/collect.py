"""Collecting: discover → fetch → extract → tag → translate → store."""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from . import net
from .config import START_DATE, Outlet, load_lexicon, load_outlets
from .discover import Candidate, discover, parse_sitemap
from .extract import clean_lead, clean_title, extract, first_paragraph, published_from_url
from .lexicon import Lexicon
from .store import (LISTINGS, append_run, drop_urls, fill_day, headline_only, known_urls, listing_baseline,
                    load_coverage, load_runs, revise_day,
                    load_seen, merge_day, read_day, save_coverage, save_seen)
from .translate import MT_VERSION, get_translator
from .util import (TRT, canonical_url, daterange, fingerprint, iso_trt, iso_utc, now_utc, parse_dt,
                   short_hash, today_trt, trt_day, truncate)

log = logging.getLogger("eurus.collect")

BODY_FAMILIES = ("framing",)


@dataclass
class OutletRun:
    outlet: Outlet
    start: date
    end: date
    records: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    stats: Counter = field(default_factory=Counter)
    found_by_day: Counter = field(default_factory=Counter)
    published_by_day: dict = field(default_factory=dict)
    rejected: dict = field(default_factory=dict)
    sightings: list = field(default_factory=list)
    aborted: str = ""
    rolled_over: list = field(default_factory=list)
    seconds: float = 0.0
    requests: int = 0


class Budget:
    """A deadline in minutes from now; with `within`, never later than that budget's own deadline."""

    def __init__(self, minutes: float | None, within: Budget | None = None):
        self.deadline = time.monotonic() + minutes * 60 if minutes else None
        if within is not None and within.deadline is not None:
            self.deadline = within.deadline if self.deadline is None else min(self.deadline, within.deadline)

    def exceeded(self) -> bool:
        return self.deadline is not None and time.monotonic() > self.deadline


_NO_CONNECTION = re.compile(r"\b(NoConnection|ConnectTimeout|ConnectionError|SSLError)\b")


def _dedupe_lead(title: str, lead: str) -> str:
    if not lead:
        return ""
    nt, nl = title.strip().rstrip(".!?…").lower(), lead.strip().lower()
    if nl.rstrip(".!?…") == nt or nt.startswith(nl.rstrip(".!?…")):
        return ""
    if nl.startswith(nt):
        rest = lead.strip()[len(title.strip().rstrip(".!?…")):].lstrip(" .!?…:—-")
        return rest if len(rest) > 25 else ""
    return lead


def build_record(o: Outlet, c: Candidate, info: dict | None) -> tuple[dict, str] | None:
    info = info or {}
    title = info.get("title") or clean_title(c.title)
    lead = info.get("lead") or clean_lead(c.lead)
    published = info.get("published") or c.hint or published_from_url(c.url)
    if not title or not published:
        return None
    if o.tz_fix:
        published = published.replace(tzinfo=TRT)
    body = info.get("body") or c.body or ""
    lead = _dedupe_lead(title, lead) or _dedupe_lead(title, clean_lead(first_paragraph(body, title)))
    lead = truncate(lead, 240) if lead else ""
    rec = {"id": f"{o.id}:{short_hash(c.url)}", "o": o.id, "u": c.url, "p": iso_trt(published),
           "t": truncate(title, 300)}
    if info.get("modified") and info["modified"] > published:
        rec["m"] = iso_trt(info["modified"])
    if lead:
        rec["d"] = lead
    section = info.get("section") or c.section
    if section:
        rec["s"] = section[:60]
    if info.get("tags"):
        rec["g"] = info["tags"]
    author = info.get("author") or c.author
    if author:
        rec["a"] = author[:120]
    rec["w"] = len(body.split())
    rec["h"] = fingerprint(body or f"{title} {lead}")
    rec["r"] = iso_utc()
    if info and info.get("capture"):
        rec["ar"] = info["capture"]
    rec["via"] = "page" if info else "feed"
    return rec, body


ARCHIVE_COPY = "https://web.archive.org/web/{ts}id_/{url}"
ARCHIVE_GAP = 4.0


class _Refusals:
    LIMIT = 3

    def __init__(self):
        self._lock = threading.Lock()
        self._streak: dict[str, int] = {}

    def refused(self, host: str) -> bool:
        with self._lock:
            return self._streak.get(host, 0) >= self.LIMIT

    def note(self, host: str, refused: bool):
        with self._lock:
            if refused:
                self._streak[host] = self._streak.get(host, 0) + 1
            elif self._streak.get(host, 0) < self.LIMIT:
                self._streak.pop(host, None)


REFUSALS = _Refusals()

_CAPTURED = re.compile(r"/web/(\d{14})id_/")


def _from_archive(o: Outlet, c: Candidate, local: threading.local):
    ts = c.capture or (c.hint or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y%m%d%H%M%S")
    r = local.fetcher.get(ARCHIVE_COPY.format(ts=ts, url=c.url), gap=max(o.rate, ARCHIVE_GAP))
    if r.status == 404 and not c.capture:
        return None, "down", 404, "no copy in the Internet Archive"
    if not r.ok:
        return None, "archive", None, r.error or f"archive: {r.status}"
    info = extract(r.text, c.url, o.headline)
    if info:
        m = _CAPTURED.search(r.url or "")
        info["capture"] = m.group(1) if m else ts
    return (info, None, r.status, None) if info else (None, "unparsable", r.status, None)


def _fetch_page(o: Outlet, c: Candidate, fetchers: list, local: threading.local):
    if not hasattr(local, "fetcher"):
        local.fetcher = o.fetcher()
        fetchers.append(local.fetcher)
    if net.HEALTH.down(o.host) or (o.archive_if_refused and REFUSALS.refused(o.host)):
        if not c.capture and not o.archive_if_refused:
            return None, "down", None, f"{o.host} does not answer"
        return _from_archive(o, c, local)
    r = local.fetcher.get(c.url)
    if not r.ok or r.challenged():
        refused = r.status in (401, 403) or (r.ok and r.challenged())
        if o.archive_if_refused:
            REFUSALS.note(o.host, refused)
            if refused:
                return _from_archive(o, c, local)
        return None, ("bot-check" if r.ok else (str(r.status) if r.status else "network")), r.status, r.error
    if o.archive_if_refused:
        REFUSALS.note(o.host, False)
    info = extract(r.text, c.url, o.headline)
    return (info, None, r.status, None) if info else (None, "unparsable", r.status, None)


ROLLOVER_MIN = 5


def rolled_over(cands: list, known, start: date, end: date) -> list[str]:
    if not known:
        return []
    tally: dict[str, list[int]] = {}
    for c in cands:
        if not (c.hint and start <= trt_day(c.hint) <= end):
            continue
        for feed in c.feeds:
            n = tally.setdefault(feed, [0, 0])
            n[0] += 1
            n[1] += c.url in known
    return sorted(f for f, (n, old) in tally.items() if n >= ROLLOVER_MIN and not old)


def collect_outlet(o: Outlet, start: date, end: date, lex: Lexicon, known: dict, rejected_before: dict, *,
                   feeds_only: bool = False, backfill: bool = False, limit: int | None = None,
                   budget: Budget | None = None, sink=None, flush_every: int = 300,
                   retry: list[dict] = ()) -> OutletRun:
    run = OutletRun(o, start, end)
    t0 = time.monotonic()
    budget = budget or Budget(None)
    fetcher = o.fetcher()
    fetchers = [fetcher]
    local = threading.local()
    today_d = today_trt()
    today = today_d.isoformat()
    pending: list[dict] = []

    def keep(rec):
        (pending if sink else run.records).append(rec)
        if sink and len(pending) >= flush_every:
            sink(pending[:])
            pending.clear()

    cands, run.errors = discover(fetcher, o, start, end, feeds_only=feeds_only, backfill=backfill)
    todo, upgrades, urls = [], [], set()
    unread = []
    refresh = []
    recent = (today_d - timedelta(days=REVISE_DAYS)).isoformat()
    seen_at = iso_utc()
    for c in cands:
        c.url = canonical_url(c.url)
        if c.url.startswith("http://") and o.home.startswith("https://"):
            c.url = "https://" + c.url[7:]
        if not o.is_article(c.url) or c.url in urls:
            run.stats["not_article" if c.url not in urls else "duplicate"] += 1
            continue
        urls.add(c.url)
        if c.url not in known and any(u in known for u in o.former_urls(c.url)):
            run.stats["known"] += 1
            continue
        if c.hint and start <= trt_day(c.hint) <= end:
            run.found_by_day[trt_day(c.hint).isoformat()] += 1
        if c.url in known:
            if o.fetch and not feeds_only and known[c.url][0] == "feed" and c.url not in rejected_before:
                upgrades.append(c)
            else:
                run.stats["known"] += 1
                filed = dict.get(known, c.url) if isinstance(known, dict) else None
                if filed and filed[1] >= recent and c.title and c.via in LISTINGS:
                    run.sightings.append({"u": c.url, "_rev": filed[1], "via": c.via, "t": clean_title(c.title),
                                          "at": seen_at})
                if not o.fetch and isinstance(known, dict) and dict.get(known, c.url) and (c.body or c.lead):
                    refresh.append(c)
        elif c.url in rejected_before:
            run.stats["skipped"] += 1
        else:
            todo.append(c)
    if o.poll:
        run.rolled_over = rolled_over(cands, known, start, end)
    if o.fetch and not feeds_only:
        for r in retry:
            if r["u"] not in urls and r["u"] in known and r["u"] not in rejected_before:
                urls.add(r["u"])
                upgrades.append(Candidate(url=r["u"], hint=parse_dt(r["p"]), title=r["t"], lead=r.get("d", ""),
                                          via="stored"))
    if len(cands) >= 20 and not urls:
        run.errors.append(f"none of the {len(cands)} URLs listed looks like an article (e.g. {cands[0].url}):"
                          " has the site changed its addresses?")
    if not cands and run.errors and all(_NO_CONNECTION.search(e) for e in run.errors):
        run.aborted = f"no connection to {o.host}"

    def priority(c):
        inside = c.hint is not None and start <= trt_day(c.hint) <= end
        return (not inside, -(c.hint.timestamp() if c.hint else 0))
    todo.sort(key=priority)
    if limit:
        todo = todo[:limit]
    new = set(id(c) for c in todo)
    todo += sorted(upgrades, key=priority)
    run.stats["to_fetch"] = len(todo)
    if upgrades:
        run.stats["to_upgrade"] = len(upgrades)
    log.info("%-10s %s..%s: %d candidates, %d new%s", o.id, start, end, len(urls), len(new),
             f", {len(upgrades)} to complete" if upgrades else "")

    ok = streak = 0
    step = o.parallel * 8
    reached = 0
    for i in range(0, len(todo), step):
        if run.aborted:
            break
        if budget.exceeded():
            run.aborted = "time budget exhausted"
            break
        chunk = todo[i:i + step]
        reached = i + len(chunk)
        if o.fetch:
            with ThreadPoolExecutor(max_workers=o.parallel) as pool:
                pages = list(pool.map(lambda c: _fetch_page(o, c, fetchers, local), chunk))
        else:
            pages = [(None, None, None, None)] * len(chunk)
        for c, (info, fail, status, error) in zip(chunk, pages):
            if fail:
                run.stats[f"fail_{fail}"] += 1
                if status in (404, 410) or error == "disallowed by robots.txt":
                    run.rejected[c.url] = today
                    if id(c) not in new:
                        run.stats["upgrade_gone"] += 1
                elif fail != "unparsable":
                    streak += fail != "down"
                    if id(c) in new:
                        unread.append(c)
                continue
            ok += 1
            streak = 0
            built = build_record(o, c, info)
            if built is None:
                run.stats["incomplete"] += 1
                continue
            rec, body = built
            if c.title:
                ls = listing_baseline(rec, c.via, clean_title(c.title))
                if ls:
                    rec["ls"] = ls
            day = date.fromisoformat(rec["p"][:10])
            if not START_DATE <= day <= today_d:
                run.rejected[c.url] = today
                run.stats["out_of_range"] += 1
                continue
            if not start <= day <= end:
                run.stats["other_day"] += 1
            head, body_hits = lex.tag(rec["t"], rec.get("d", ""), body, o.lang)
            kb = {nid: snip for nid, snip in body_hits.items()
                  if nid not in head and lex.by_id[nid].family in BODY_FAMILIES}
            if kb:
                rec["kb"] = kb
            if id(c) not in new:
                rec["_was"] = known[c.url][1]
                run.stats["upgraded"] += 1
            keep(rec)
            run.stats["stored"] += 1
        if streak >= (5 if feeds_only else 15):
            reasons = ", ".join(k[5:] for k in run.stats if k.startswith("fail_"))
            run.aborted = f"unreachable ({reasons})" if not ok else f"refused after {ok} pages ({reasons})"
            break
        if (i // step) % 20 == 19:
            log.info("%-10s %d/%d fetched", o.id, min(i + step, len(todo)), len(todo))
    unread += [c for c in todo[reached:] if id(c) in new]
    if refresh and not limit and not budget.exceeded():
        for c in refresh:
            built = build_record(o, c, None)
            if built is None:
                continue
            rec, body = built
            head, body_hits = lex.tag(rec["t"], rec.get("d", ""), body, o.lang)
            kb = {nid: snip for nid, snip in body_hits.items()
                  if nid not in head and lex.by_id[nid].family in BODY_FAMILIES}
            if kb:
                rec["kb"] = kb
            rec["_fill"] = known[c.url][1]
            keep(rec)
    if o.fetch and not limit:
        for c in unread:
            if not (c.title and c.hint and start <= trt_day(c.hint) <= end):
                continue
            built = build_record(o, c, None)
            if built is None:
                continue
            keep(built[0])
            run.stats["listed"] += 1
    if sink and pending:
        sink(pending[:])
    if sink and run.sightings:
        sink(run.sightings)

    if o.coverage_sitemap and not feeds_only:
        r = fetcher.get(o.coverage_sitemap)
        if r.ok:
            _, entries = parse_sitemap(r.text)
            counts = Counter()
            for e in entries:
                dt = parse_dt(e["lastmod"])
                if dt and start <= trt_day(dt) <= end:
                    counts[trt_day(dt).isoformat()] += 1
            run.published_by_day = dict(counts)
    run.requests = sum(f.requests for f in fetchers)
    run.seconds = round(time.monotonic() - t0, 1)
    return run


def translate_records(records: list[dict]) -> int:
    """Add English machine translations Turkish records lack."""
    jobs = []
    for r in records:
        if r.get("t") and not r.get("te"):
            jobs.append((r, "te", None, r["t"]))
        if r.get("d") and not r.get("de"):
            jobs.append((r, "de", None, r["d"]))
        for nid, snip in (r.get("kb") or {}).items():
            if snip and nid not in r.get("kbe", {}):
                jobs.append((r, "kbe", nid, snip))
    if not jobs:
        return 0
    tr = get_translator()
    if tr is None:
        return 0
    changed = set()
    for (r, field, nid, _), en in zip(jobs, tr.translate([j[3] for j in jobs])):
        if not en:
            continue
        if nid is None:
            r[field] = en
        else:
            r.setdefault("kbe", {})[nid] = en
        r["mt"] = MT_VERSION
        changed.add(id(r))
    return len(changed)


def _day_complete(day: date, run_started_trt: datetime) -> bool:
    today = run_started_trt.date()
    return day <= today - timedelta(days=2) or (day == today - timedelta(days=1) and run_started_trt.hour >= 3)


KNOWN_DAYS = 45
REVISE_DAYS = 7
WINDOW = 6


def typical_day(cov: dict, before: date, days: int = 28, through: date | None = None) -> float:
    upper = min(through + timedelta(days=1) if through else before, today_trt()).isoformat()
    counts = sorted(v.get("n", 0) for k, v in cov.items()
                    if (before - timedelta(days=days)).isoformat() <= k < upper)
    return counts[len(counts) // 2] if len(counts) >= 5 else 0


def beyond_window(start: date, today: date | None = None) -> bool:
    return start < (today or today_trt()) - timedelta(days=WINDOW)


def plan(outlets: list[Outlet], coverage: dict, catch_up_days: int, window: int = WINDOW) -> dict[str, tuple[date, date]]:
    today = today_trt()
    oldest = max(START_DATE, today - timedelta(days=catch_up_days))
    ranges = {}
    for o in outlets:
        start = today - timedelta(days=window)
        if o.can_backfill:
            cov = coverage.get(o.id, {})
            typical = typical_day(cov, today)
            d = oldest
            while d < start:
                e = cov.get(d.isoformat(), {})
                if e.get("status") != "complete" or (o.fetch and e.get("h")) \
                        or (typical >= 20 and e.get("n", 0) < 0.25 * typical):
                    start = d
                    break
                d += timedelta(days=1)
        ranges[o.id] = (max(start, START_DATE), today)
    return ranges


def run_collection(ranges: dict[str, tuple[date, date]], outlets: list[Outlet], *, mode: str = "daily",
                   feeds_only: bool = False, backfill: bool | None = None, limit: int | None = None,
                   translate: bool = True, workers: int = 8, budget_minutes: float | None = None,
                   dry_run: bool = False) -> dict:
    lex = Lexicon(load_lexicon())
    coverage = load_coverage()
    seen = load_seen()
    started = now_utc()
    started_trt = started.astimezone(TRT)
    budget = Budget(budget_minutes)
    summary = {"at": iso_utc(started), "mode": mode, "lexicon": lex.fingerprint(), "outlets": {}}
    translated: Counter = Counter()
    filled: Counter = Counter()
    tr_lock = threading.Lock()
    rewritten: Counter = Counter()

    def english(texts: list[str]) -> list[str] | None:
        if not translate or budget.exceeded():
            return None
        with tr_lock:
            tr = get_translator()
            return tr.translate(texts) if tr else None
    touched: dict[str, set[str]] = {}

    def sink_for(o: Outlet):
        def sink(records: list[dict]):
            if translate and o.lang == "tr" and not budget.exceeded():
                with tr_lock:
                    translated[o.id] += translate_records([r for r in records if "_fill" not in r and "_rev" not in r])
            if dry_run:
                return
            by_day: dict[str, list] = {}
            moved: dict[str, set] = {}
            fills: dict[str, list] = {}
            revs: dict[str, list] = {}
            for r in records:
                if "_rev" in r:
                    revs.setdefault(r.pop("_rev"), []).append(r)
                    continue
                if "_fill" in r:
                    fills.setdefault(r.pop("_fill"), []).append(r)
                    continue
                was = r.pop("_was", None)
                if was and was != r["p"][:10]:
                    moved.setdefault(was, set()).add(r["u"])
                by_day.setdefault(r["p"][:10], []).append(r)
            for key, recs in by_day.items():
                merge_day(date.fromisoformat(key), o.id, recs)
            for key, gone in moved.items():
                drop_urls(date.fromisoformat(key), o.id, gone)
            filled_days = set()
            for key, recs in fills.items():
                n = fill_day(date.fromisoformat(key), o.id, recs)
                if n:
                    filled[o.id] += n
                    filled_days.add(key)
            revised_days = set()
            for key, recs in revs.items():
                added = revise_day(date.fromisoformat(key), o.id, recs, translate=english if o.lang == "tr" else None)
                if added:
                    rewritten[o.id] += len(added)
                    revised_days.add(key)
            touched.setdefault(o.id, set()).update(by_day, moved, filled_days, revised_days)
        return sink

    def job(o):
        start, end = ranges[o.id]
        known = known_urls(o.id, max(START_DATE, start - timedelta(days=KNOWN_DAYS)), end + timedelta(days=1))
        retry = headline_only(o.id, start, end) if o.fetch and not feeds_only else []
        deep = backfill if backfill is not None else beyond_window(start)
        return collect_outlet(o, start, end, lex, known, seen.get(o.id, {}), feeds_only=feeds_only,
                              backfill=deep, limit=limit, budget=Budget(o.budget, within=budget),
                              sink=sink_for(o), retry=retry)

    active = [o for o in outlets if o.id in ranges]
    owned_days: dict[str, set[str]] = {}
    owned_urls: dict[str, set[str]] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futures = {ex.submit(job, o): o for o in active}
        for fut in as_completed(futures):
            o = futures[fut]
            try:
                run = fut.result()
            except Exception as exc:
                log.exception("%s failed", o.id)
                summary["outlets"][o.id] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
                continue
            seen.setdefault(o.id, {}).update(run.rejected)
            days = update_coverage(coverage.setdefault(o.id, {}), o, run, touched.get(o.id, set()), started_trt,
                                   gone=set(seen[o.id]), limit=limit, feeds_only=feeds_only, dry_run=dry_run)
            new = run.stats.get("stored", 0) - run.stats.get("upgraded", 0) + run.stats.get("listed", 0)
            summary["outlets"][o.id] = {
                "range": [run.start.isoformat(), run.end.isoformat()], "new": new,
                "translated": translated[o.id], "requests": run.requests, "seconds": run.seconds,
                "stats": dict(run.stats), "errors": run.errors[:5], "aborted": run.aborted,
            }
            if filled[o.id]:
                summary["outlets"][o.id]["filled"] = filled[o.id]
            if rewritten[o.id]:
                summary["outlets"][o.id]["rewritten"] = rewritten[o.id]
            if run.rolled_over:
                summary["outlets"][o.id]["rolled_over"] = run.rolled_over
                print(f"::warning::{o.id}: nothing in {', '.join(run.rolled_over)} was stored before: "
                      "the feed may have rolled over since it was last read, losing articles", flush=True)
            log.info("%-10s done: %d new, %d requests, %.0fs%s%s", o.id, new, run.requests,
                     run.seconds, f", errors: {run.errors}" if run.errors else "",
                     f", aborted: {run.aborted}" if run.aborted else "")
            owned_days[o.id] = days
            owned_urls[o.id] = set(run.rejected)
            if not dry_run:
                save_coverage(coverage, only=owned_days)
                save_seen(seen, today_trt(), only=owned_urls)
    summary["seconds"] = round((now_utc() - started).total_seconds())
    if not dry_run:
        save_coverage(coverage, only=owned_days)
        save_seen(seen, today_trt(), only=owned_urls)
        append_run(summary)
    return summary


def update_coverage(cov: dict, o: Outlet, run: OutletRun, touched: set[str], started_trt: datetime, *,
                    gone: set[str] = frozenset(), limit=None, feeds_only=False, dry_run=False) -> set[str]:
    in_range = [d.isoformat() for d in daterange(run.start, run.end)]
    days = set(in_range) | touched
    at = iso_utc()
    for key in sorted(days):
        entry = cov.setdefault(key, {})
        if dry_run:
            entry.setdefault("n", 0)
        else:
            recs = read_day(date.fromisoformat(key), o.id)
            entry["n"] = len(recs)
            heads = sum(r.get("via") == "feed" and r["u"] not in gone for r in recs) if o.fetch else 0
            if heads:
                entry["h"] = heads
            else:
                entry.pop("h", None)
        if key not in in_range:
            entry.setdefault("status", "partial" if o.can_backfill else "feed")
        entry["at"] = at
    passing = sum(v for k, v in run.stats.items()
                  if k.startswith("fail_") and k not in ("fail_404", "fail_410", "fail_unparsable"))
    clean_run = (not run.errors and not run.aborted and not limit and not feeds_only
                 and passing <= max(5, 0.01 * run.stats.get("to_fetch", 0))
                 and not run.stats.get("listed")
                 and run.stats.get("upgraded", 0) + run.stats.get("upgrade_gone", 0) >= run.stats.get("to_upgrade", 0))
    typical = typical_day(cov, run.start, through=run.end)
    for key in in_range:
        entry = cov[key]
        entry["found"] = max(entry.get("found", 0), run.found_by_day.get(key, 0))
        if key in run.published_by_day:
            entry["published"] = run.published_by_day[key]
        if not o.can_backfill:
            entry["status"] = "feed"
        elif entry.get("status") != "complete":
            thin = typical >= 20 and entry["n"] < 0.25 * typical
            complete = clean_run and not thin and _day_complete(date.fromisoformat(key), started_trt)
            entry["status"] = "complete" if complete else "partial"
    return days


def daily(outlets: list[Outlet] | None = None, catch_up_days: int = 45, **kw) -> dict:
    outlets = outlets or load_outlets()
    return run_collection(plan(outlets, load_coverage(), catch_up_days), outlets, mode="daily", **kw)


def last_feed_read() -> datetime | None:
    starts = [parse_dt(r["at"]) for r in load_runs() if r.get("mode") in ("poll", "daily") and r.get("at")]
    return max(starts) if starts else None


def poll(outlets: list[Outlet] | None = None, min_gap: float | None = None, **kw) -> dict | None:
    if min_gap:
        last = last_feed_read()
        if last and now_utc() - last < timedelta(minutes=min_gap):
            return None
    outlets = [o for o in (outlets or load_outlets()) if o.poll]
    today = today_trt()
    ranges = {o.id: (today - timedelta(days=1), today) for o in outlets}
    return run_collection(ranges, outlets, mode="poll", feeds_only=True, backfill=False, **kw)


def backfill(start: date, end: date, outlets: list[Outlet] | None = None, **kw) -> dict:
    outlets = outlets or load_outlets()
    ranges = {o.id: (start, end) for o in outlets}
    return run_collection(ranges, outlets, mode="backfill", **kw)
