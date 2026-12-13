"""Headlines rewritten after publication and pages found missing (Analysis → Rewrites)."""
from __future__ import annotations

import difflib
import json
import re
from collections import Counter
from datetime import date

from .store import day_path

DAYS = 30
SHOWN = 400
_TOKEN = re.compile(r"\s+|[^\s]+")


def word_diff(a: str, b: str) -> list[list[str]]:
    ta, tb = _TOKEN.findall(a), _TOKEN.findall(b)
    out: list[list[str]] = []

    def put(op, text):
        if not text:
            return
        if out and out[-1][0] == op:
            out[-1][1] += text
        else:
            out.append([op, text])
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if tag == "equal":
            put("=", "".join(ta[i1:i2]))
        else:
            put("-", "".join(ta[i1:i2]))
            put("+", "".join(tb[j1:j2]))
    return out


def before_rewrite(rec: dict, via: str) -> str:
    return (rec.get("ls") or {}).get(via) or rec["t"]


def gather(days: list[date], outlets: list[str], is_machine, fix=lambda tr, en: en, through: str | None = None,
           machine_outlets: frozenset = frozenset()) -> dict:
    items, rewritten, articles = [], Counter(), Counter()
    gone, vanished = [], Counter()
    for d in days:
        counted = through is None or d.isoformat() <= through
        for o in outlets:
            p = day_path(d, o)
            if not p.exists():
                continue
            for line in p.read_text(encoding="utf-8").splitlines():
                if '"rv":' not in line and '"va":' not in line and o not in machine_outlets:
                    articles[o] += counted
                    continue
                rec = json.loads(line)
                if rec.get("va"):
                    g = {"o": o, "u": rec["u"], "id": rec["id"], "p": rec["p"][:16], "at": rec["va"], "s": rec["vs"],
                         "t": (rec["rv"][-1]["t"] if rec.get("rv") else rec["t"])}
                    en = rec["rv"][-1].get("te", "") if rec.get("rv") else rec.get("te", "")
                    if en:
                        g["te"] = fix(g["t"], en)
                    if is_machine(rec):
                        g["m"] = 1
                    else:
                        vanished[o] += 1
                    gone.append(g)
                if not rec.get("rv"):
                    articles[o] += counted and not is_machine(rec)
                    continue
                machine = is_machine(rec)
                if counted and not machine:
                    articles[o] += 1
                    rewritten[o] += 1
                last = rec["rv"][-1]
                was = before_rewrite(rec, last["via"])
                te0 = fix(rec["t"], rec.get("te", "")) if was == rec["t"] else ""
                item = {"o": o, "u": rec["u"], "id": rec["id"], "p": rec["p"][:16], "at": last["at"], "via": last["via"],
                        "was": was, "now": last["t"], "n": len(rec["rv"]), "diff": word_diff(was, last["t"])}
                if te0:
                    item["te0"] = te0
                if last.get("te"):
                    item["te1"] = fix(last["t"], last["te"])
                if rec.get("ar"):
                    item["ar"] = rec["ar"]
                if machine:
                    item["m"] = 1
                items.append(item)
    items.sort(key=lambda x: (x["at"], x["u"]), reverse=True)
    gone.sort(key=lambda x: (x["at"], x["u"]), reverse=True)
    return {"days": [days[0].isoformat(), days[-1].isoformat()] if days else [], "through": through, "items": items[:SHOWN],
            "total": len(items), "gone": gone[:SHOWN], "gone_total": len(gone),
            "outlets": {o: {"rewritten": rewritten[o], "articles": articles[o], **({"gone": vanished[o]} if vanished[o] else {})}
                        for o in outlets if articles[o]}}
