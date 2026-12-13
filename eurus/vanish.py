"""Articles the outlets took down after publishing: a nightly re-check of a capped sample of the last week's pages.

    python -m eurus recheck [--outlets aa,sabah] [--sample 100] [--budget 40]
"""
from __future__ import annotations

import logging
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta

from .config import Outlet
from .store import load_gone, read_day, save_gone, write_day
from .util import iso_utc, today_trt

log = logging.getLogger("eurus.vanish")

SAMPLE = 100
DAYS = 7
GONE = (404, 410)
PENDING_DAYS = 3
REFUSED_LIMIT = 3


def eligible(rec: dict) -> bool:
    """A record whose page Eurus once read from the site itself, and not yet found gone."""
    return rec.get("via") == "page" and not rec.get("ar") and "va" not in rec


def candidates(outlet: str, today: date, days: int = DAYS) -> dict[str, str]:
    out = {}
    for i in range(1, days + 1):
        d = today - timedelta(days=i)
        for rec in read_day(d, outlet):
            if eligible(rec):
                out[rec["u"]] = d.isoformat()
    return out


def pick(cands: dict[str, str], pending: dict[str, dict], n: int, seed: str) -> list[tuple[str, str]]:
    first = [(u, e["d"]) for u, e in sorted(pending.items(), key=lambda kv: kv[1]["at"])]
    taken = {u for u, _ in first}
    rest = sorted(u for u in cands if u not in taken)
    rng = random.Random(seed)
    draw = rng.sample(rest, min(len(rest), max(0, n - len(first))))
    return (first + [(u, cands[u]) for u in draw])[:max(n, len(first))]


def check_outlet(o: Outlet, today: date, pending: dict[str, dict], *, sample: int = SAMPLE, budget=None,
                 fetcher=None, now=iso_utc) -> dict:
    from . import net
    fetcher = fetcher or o.fetcher()
    cutoff = (today - timedelta(days=PENDING_DAYS)).isoformat()
    for u in [u for u, e in pending.items() if e["at"][:10] < cutoff]:
        del pending[u]
    todo = pick(candidates(o.id, today), pending, sample, f"{o.id}:{today.isoformat()}")
    out = {"asked": 0, "ok": 0, "missing": 0, "gone": [], "stopped": ""}
    refused = 0
    for url, day in todo:
        if budget is not None and budget.exceeded():
            out["stopped"] = "time budget exhausted"
            break
        if net.HEALTH.down(o.host):
            out["stopped"] = "the site stopped answering"
            break
        r = fetcher.get(url)
        if r.status is None:
            continue
        out["asked"] += 1
        if r.slow_down():
            out["stopped"] = "the site asked to slow down"
            break
        if r.status in (401, 403):
            refused += 1
            if refused >= REFUSED_LIMIT:
                out["stopped"] = "the site refused its pages"
                break
            continue
        refused = 0
        if r.status in GONE:
            first = pending.pop(url, None)
            if first:
                out["gone"].append({"u": url, "d": first["d"], "at": first["at"], "s": r.status})
            else:
                pending[url] = {"at": now(), "s": r.status, "d": day}
                out["missing"] += 1
        elif r.status < 500:
            pending.pop(url, None)
            out["ok"] += 1
    return out


def mark_gone(outlet: str, gone: list[dict]) -> int:
    by_day: dict[str, dict[str, dict]] = {}
    for g in gone:
        by_day.setdefault(g["d"], {})[g["u"]] = g
    n = 0
    for key, found in by_day.items():
        d = date.fromisoformat(key)
        records = read_day(d, outlet)
        changed = False
        for rec in records:
            g = found.get(rec["u"])
            if g and "va" not in rec:
                rec["va"], rec["vs"] = g["at"], g["s"]
                changed = True
                n += 1
        if changed:
            write_day(d, outlet, records)
    return n


def recheck(outlets: list[Outlet], *, sample: int = SAMPLE, budget_minutes: float | None = None,
            workers: int = 24, dry_run: bool = False) -> dict:
    from .collect import Budget
    budget = Budget(budget_minutes)
    today = today_trt()
    state = load_gone()
    active = [o for o in outlets if o.fetch]
    summary: dict[str, dict] = {}
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futures = {ex.submit(check_outlet, o, today, state.setdefault(o.id, {}), sample=sample,
                             budget=Budget(None, within=budget)): o for o in active}
        for fut in as_completed(futures):
            o = futures[fut]
            try:
                res = fut.result()
            except Exception as exc:
                log.exception("%s failed", o.id)
                summary[o.id] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
                continue
            marked = 0 if dry_run else mark_gone(o.id, res["gone"])
            summary[o.id] = {"asked": res["asked"], "ok": res["ok"], "missing": res["missing"],
                             "gone": marked if not dry_run else len(res["gone"]),
                             "pending": len(state.get(o.id, {})), "stopped": res["stopped"]}
            log.info("%-10s %d asked, %d missing once, %d gone%s", o.id, res["asked"], res["missing"],
                     len(res["gone"]), f" ({res['stopped']})" if res["stopped"] else "")
    if not dry_run:
        save_gone(state)
    return {"seconds": round(time.monotonic() - t0), "outlets": summary}
