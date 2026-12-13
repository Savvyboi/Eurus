"""DISARM exports: what Eurus's framings, read as DISARM techniques (`disarm` in config/lexicon.yaml), add up to."""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime, time, timedelta, timezone

from .util import TRT

NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/Savvyboi/Eurus")
TLP_WHITE = {"type": "marking-definition", "spec_version": "2.1",
             "id": "marking-definition--613f2e26-407d-48c7-9eca-b8e91df99dc9",
             "created": "2017-01-20T00:00:00.000Z", "definition_type": "tlp", "name": "TLP:WHITE",
             "definition": {"tlp": "white"}}
EPOCH = "2026-12-13T00:00:00.000Z"
NAVIGATOR = {"layer": "4.5", "navigator": "4.8.2", "attack": "1"}
CAVEAT = ("Eurus's own reading of what its framings do, mapped to DISARM techniques; DISARM does not make this "
          "mapping. Counts are articles that matched a framing's word patterns in the Turkish state and "
          "pro-government press: a pattern match, not evidence of a coordinated operation or of intent.")


def stix_id(kind: str, name: str) -> str:
    return f"{kind}--{uuid.uuid5(NAMESPACE, f'{kind}:{name}')}"


def stix_time(d: date, end: bool = False) -> str:
    """The start (or the end) of a Turkey-time day, in UTC, as STIX writes times."""
    t = datetime.combine(d + timedelta(days=1) if end else d, time(0), TRT)
    if end:
        t -= timedelta(milliseconds=1)
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def techniques_of(narratives) -> dict[int, list[str]]:
    return {i: [d["id"] for d in n.disarm] for i, n in enumerate(narratives) if n.disarm}


def tally(sums: list[dict], narratives) -> dict:
    total = sum(sum(s.get("totals", {}).values()) for s in sums)
    tech: dict[str, dict] = {}
    for s in sums:
        for tid, by in (s.get("dis") or {}).items():
            e = tech.setdefault(tid, {"n": 0, "outlets": {}})
            for o, v in by.items():
                e["n"] += v
                e["outlets"][o] = e["outlets"].get(o, 0) + v
    for n in narratives:
        hits = sum(sum(s.get("nar", {}).get(n.id, {}).values()) for s in sums)
        for d in n.disarm:
            if d["id"] in tech and hits:
                tech[d["id"]].setdefault("framings", []).append(
                    {"id": n.id, "label": n.label.get("en", n.id), "confidence": d["confidence"], "n": hits})
    for e in tech.values():
        e["framings"] = sorted(e.get("framings", []), key=lambda f: (f["confidence"] != "direct", -f["n"]))
    return {"total": total, "techniques": tech}


def _shortname(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def navigator_layer(t: dict, disarm: dict, first: date, last: date, page: str = "") -> dict:
    total = t["total"]
    rows, top = [], 0.0
    for tid, e in sorted(t["techniques"].items()):
        if not e["n"]:
            continue
        info = disarm["techniques"][tid]
        score = round(100 * e["n"] / total, 3) if total else 0
        top = max(top, score)
        frames = ", ".join(f"{f['id']} ({f['confidence']}, {f['n']})" for f in e["framings"])
        rows.append({
            "techniqueID": tid, "tactic": _shortname(disarm["tactics"][info["tactic"]]), "score": score,
            "comment": f"evidence_type=textual_framing | {e['n']} of {total} articles ({score}%) in "
                       f"{len(e['outlets'])} outlets | framings: {frames}",
            "enabled": True,
            "metadata": [{"name": "evidence_type", "value": "textual_framing"},
                         {"name": "articles", "value": str(e["n"])},
                         {"name": "outlets", "value": str(len(e["outlets"]))},
                         {"name": "framings", "value": ", ".join(f["id"] for f in e["framings"])}],
        })
    days = (last - first).days + 1
    return {
        "name": f"Eurus: DISARM techniques in the Turkish state & pro-gov press, {first.isoformat()} – {last.isoformat()}",
        "versions": NAVIGATOR, "domain": "DISARM",
        "description": f"{days} completed days, {total} articles. Score: the percentage of the period's articles "
                      f"that matched a framing mapped to the technique. {CAVEAT}",
        "sorting": 3, "hideDisabled": False,
        "gradient": {"colors": ["#f5f0e6", "#d9822b", "#8b1e1e"], "minValue": 0, "maxValue": max(1, round(top + 0.5))},
        "legendItems": [], "showTacticRowBackground": False, "selectTechniquesAcrossTactics": True,
        "selectSubtechniquesWithParent": False,
        "metadata": [{"name": "source", "value": "Eurus"}, {"name": "from", "value": first.isoformat()},
                     {"name": "to", "value": last.isoformat()}, {"name": "articles", "value": str(total)}]
                    + ([{"name": "page", "value": page}] if page else []),
        "techniques": rows,
    }


def stix_bundle(t: dict, disarm: dict, week: str, first: date, last: date, page: str = "", repo: str = "") -> dict:
    marking = [TLP_WHITE["id"]]
    ident = {"type": "identity", "spec_version": "2.1", "id": stix_id("identity", "eurus"),
             "created": EPOCH, "modified": EPOCH, "name": "Eurus", "identity_class": "system",
             "description": "A daily, searchable chronicle of the Turkish state and pro-government press since "
                            "13 December 2026.",
             "object_marking_refs": marking}
    if repo:
        ident["contact_information"] = repo
    captured = f"{disarm['captured']['date']}T00:00:00.000Z"
    patterns, counts = [], []
    for tid, e in sorted(t["techniques"].items()):
        if not e["n"]:
            continue
        info = disarm["techniques"][tid]
        ap = {"type": "attack-pattern", "spec_version": "2.1", "id": stix_id("attack-pattern", tid),
              "created_by_ref": ident["id"], "created": captured, "modified": captured,
              "name": info["name"],
              "kill_chain_phases": [{"kill_chain_name": "disarm",
                                     "phase_name": _shortname(disarm["tactics"][info["tactic"]])}],
              "external_references": [{"source_name": "DISARM", "external_id": tid,
                                       "url": disarm["technique_url"].format(id=tid)}],
              "object_marking_refs": marking,
              "x_eurus_evidence_type": "textual_framing"}
        patterns.append(ap)
        counts.append({"technique": tid, "attack_pattern_ref": ap["id"], "articles": e["n"],
                       "share": round(e["n"] / t["total"], 5) if t["total"] else None,
                       "outlets": dict(sorted(e["outlets"].items(), key=lambda kv: -kv[1])),
                       "framings": [{"id": f["id"], "confidence": f["confidence"], "articles": f["n"]}
                                    for f in e["framings"]]})
    start, end = stix_time(first), stix_time(last, end=True)
    refs = [ident["id"]] + [p["id"] for p in patterns]
    seen = ", ".join(f"{c['technique']} ({c['articles']})" for c in sorted(counts, key=lambda c: -c["articles"]))
    report = {"type": "report", "spec_version": "2.1", "id": stix_id("report", f"week:{week}"),
              "created_by_ref": ident["id"], "created": end, "modified": end, "published": end,
              "name": f"Eurus: DISARM techniques in the Turkish state & pro-gov press, week {week}",
              "description": f"{first.isoformat()} – {last.isoformat()}: {t['total']} articles. Articles per "
                             f"technique: {seen or 'none'}. {CAVEAT}",
              "report_types": ["attack-pattern"], "object_refs": refs, "object_marking_refs": marking,
              "x_eurus_period": {"from": first.isoformat(), "to": last.isoformat(), "start": start, "stop": end},
              "x_eurus_articles": t["total"], "x_eurus_counts": counts}
    if page:
        report["external_references"] = [{"source_name": "Eurus", "url": page,
                                           "description": "The week's brief"}]
    objects = [TLP_WHITE, ident, *patterns, report]
    return {"type": "bundle", "id": stix_id("bundle", f"week:{week}:{len(patterns)}:{t['total']}"),
            "objects": objects}
