"""Loading config/outlets.yaml and config/lexicon.yaml."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from .net import Fetcher

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = Path(os.environ.get("EURUS_DATA", str(ROOT / "data")))
START_DATE = date(2026, 12, 13)
GROUPS = ("state", "official", "mass", "foreign", "hardline")


@dataclass
class Outlet:
    id: str
    name: str
    name_tr: str
    lang: str
    group: str
    audience: str
    home: str
    about: dict
    article: re.Pattern
    sources: list
    owner: str = ""
    fetch: bool = True
    rate: float = 0.7
    parallel: int = 2
    budget: float | None = None
    tz_fix: bool = False
    feed_fulltext: bool = False
    poll: bool = False
    headline: str = "meta"
    cookies: dict = field(default_factory=dict)
    coverage_sitemap: str | None = None
    note: dict | None = None
    gaps: dict | None = None
    video: re.Pattern | None = None
    former: list = field(default_factory=list)
    machine: re.Pattern | None = None
    archive_if_refused: bool = False
    disabled: bool = False

    @property
    def host(self) -> str:
        return urlsplit(self.home).netloc

    @property
    def enabled(self) -> bool:
        return not self.disabled

    @property
    def can_backfill(self) -> bool:
        """Whether this outlet has any source that reaches past a day or two ago."""
        return any(s["type"] != "rss" or "{n}" in str(s.get("url", "")) for s in self.sources)

    def fetcher(self) -> Fetcher:
        domain = self.host.removeprefix("www.") if self.cookies else None
        return Fetcher(gap=self.rate, cookies=self.cookies, cookie_domain=domain)

    def is_article(self, url: str) -> bool:
        return bool(self.article.match(url))

    def former_urls(self, url: str) -> list[str]:
        """Where this article would have lived under the outlet's former address(es)."""
        return [url.replace(self.home, old.rstrip("/"), 1) for old in self.former if url.startswith(self.home)]

    def is_machine(self, rec: dict) -> bool:
        return bool(self.machine and rec.get("a") and self.machine.search(rec["a"]))

    def public(self) -> dict:
        out = {
            "id": self.id, "name": self.name, "name_tr": self.name_tr, "lang": self.lang,
            "group": self.group, "audience": self.audience, "home": self.home,
            "owner": self.owner, "about": self.about, "fetch": self.fetch, "poll": self.poll,
        }
        if self.note:
            out["note"] = self.note
        if self.gaps:
            out["gaps"] = {"minutes": self.gaps.get("minutes", 45)}
        if self.video:
            out["video"] = self.video.pattern
        if self.machine:
            out["machine"] = self.machine.pattern
        if self.disabled:
            out["disabled"] = True
        return out


def load_outlets(path: Path | None = None, include_disabled: bool = False) -> list[Outlet]:
    raw = yaml.safe_load((path or CONFIG_DIR / "outlets.yaml").read_text(encoding="utf-8"))
    out = []
    for item in raw["outlets"]:
        o = Outlet(
            id=item["id"],
            name=item["name"],
            name_tr=item.get("name_tr", item["name"]),
            lang=item["lang"],
            group=item["group"],
            audience=item.get("audience", "foreign" if item["lang"] == "en" else "domestic"),
            home=item["home"].rstrip("/"),
            about=item["about"],
            article=re.compile(item["article"]),
            sources=item["sources"],
            owner=item.get("owner", ""),
            fetch=item.get("fetch", True),
            rate=float(item.get("rate", 0.7)),
            parallel=int(item.get("parallel", 2)),
            budget=float(item["budget"]) if item.get("budget") else None,
            tz_fix=item.get("tz_fix", False),
            feed_fulltext=item.get("feed_fulltext", False),
            poll=item.get("poll", False),
            headline=item.get("headline", "meta"),
            cookies=item.get("cookies") or {},
            coverage_sitemap=item.get("coverage_sitemap"),
            note=item.get("note"),
            gaps=item.get("gaps"),
            video=re.compile(item["video"]) if item.get("video") else None,
            former=item.get("former") or [],
            machine=re.compile(item["machine"]) if item.get("machine") else None,
            archive_if_refused=item.get("archive_if_refused", False),
            disabled=item.get("disabled", False),
        )
        if include_disabled or not o.disabled:
            out.append(o)
    return out


@dataclass
class Narrative:
    id: str
    family: str  # "framing" | "topic"
    label: dict
    about: dict
    patterns: dict  # {"tr": [str | {match, with?, ctx?, not?}, ...], "en": ...}
    checked: dict = field(default_factory=dict)
    disarm: list = field(default_factory=list)

    def public(self) -> dict:
        pats = {lang: [p if isinstance(p, str) else {k: v for k, v in p.items() if k != "ctx"} for p in ps]
                for lang, ps in self.patterns.items()}
        out = {"id": self.id, "family": self.family, "label": self.label, "about": self.about,
               "patterns": pats, "checked": self.checked or None}
        if self.disarm:
            out["disarm"] = self.disarm
        return out


def _as_list(v) -> list:
    return [] if v is None else [v] if isinstance(v, str) else list(v)


def load_contexts(path: Path | None = None) -> dict:
    """Named word lists that a pattern group can require nearby (`with:` in lexicon.yaml): the lexicon's own
    `contexts`, and every topic under its id."""
    raw = yaml.safe_load((path or CONFIG_DIR / "lexicon.yaml").read_text(encoding="utf-8"))
    out = {}
    for t in raw.get("topics", []):
        out[t["id"]] = {"label": t["label"], "tr": list(t.get("tr", [])), "en": list(t.get("en", []))}
    for cid, c in (raw.get("contexts") or {}).items():
        if cid in out:
            raise ValueError(f"lexicon.yaml: context {cid!r} has the same id as a topic")
        out[cid] = {"label": c.get("label", {}), "tr": list(c.get("tr", [])), "en": list(c.get("en", []))}
    return out


DISARM_CONFIDENCE = ("direct", "partial")


def load_disarm(path: Path | None = None) -> dict:
    """config/disarm.yaml: the DISARM techniques framings are mapped to, with their names and tactics."""
    raw = yaml.safe_load((path or CONFIG_DIR / "disarm.yaml").read_text(encoding="utf-8"))
    tactics = raw.get("tactics") or {}
    for tid, t in (raw.get("techniques") or {}).items():
        if not re.fullmatch(r"T\d{4}(\.\d{3})?", str(tid)) or not t.get("name") or t.get("tactic") not in tactics:
            raise ValueError(f"disarm.yaml: bad technique {tid!r}: {t!r}")
    return raw


def disarm_refs(entries, disarm: dict, where: str) -> list[dict]:
    """A framing's `disarm` list, checked against disarm.yaml and given each technique's name, tactic and link."""
    out = []
    for e in entries or []:
        tid, conf = (e or {}).get("id"), (e or {}).get("confidence")
        t = disarm["techniques"].get(tid)
        if t is None or conf not in DISARM_CONFIDENCE:
            raise ValueError(f"lexicon.yaml, {where}: bad disarm entry {e!r} (ids are listed in config/disarm.yaml; "
                             f"confidence is one of {', '.join(DISARM_CONFIDENCE)})")
        out.append({"id": tid, "confidence": conf, "name": t["name"], "tactic": t["tactic"],
                    "tactic_name": disarm["tactics"][t["tactic"]],
                    "url": disarm["technique_url"].format(id=tid)})
    if len({e["id"] for e in out}) != len(out):
        raise ValueError(f"lexicon.yaml, {where}: a DISARM technique is listed twice")
    return out


def load_lexicon(path: Path | None = None, disarm_path: Path | None = None) -> list[Narrative]:
    raw = yaml.safe_load((path or CONFIG_DIR / "lexicon.yaml").read_text(encoding="utf-8"))
    contexts = load_contexts(path)
    disarm = load_disarm(disarm_path) if any(n.get("disarm") for k in ("framings", "topics")
                                             for n in raw.get(k, []) or []) else None
    out = []
    for family, key in (("framing", "framings"), ("topic", "topics")):
        for n in raw.get(key, []):
            patterns = {}
            for lang in ("tr", "en"):
                items = []
                for p in n.get(lang, []) or []:
                    if isinstance(p, str):
                        items.append(p)
                        continue
                    names = _as_list(p.get("with"))
                    unknown = [c for c in names if c not in contexts]
                    if unknown or not _as_list(p.get("match")):
                        raise ValueError(f"lexicon.yaml, {n['id']}: bad pattern group {p!r} (unknown: {unknown})")
                    group = {"match": _as_list(p["match"])}
                    if names:
                        group["with"] = names
                        group["ctx"] = [w for c in names for w in contexts[c][lang]]
                    if p.get("not"):
                        group["not"] = _as_list(p["not"])
                    items.append(group)
                patterns[lang] = items
            out.append(Narrative(id=n["id"], family=family, label=n["label"], about=n.get("about", {}),
                                 patterns=patterns, checked=n.get("checked") or {},
                                 disarm=disarm_refs(n.get("disarm"), disarm, n["id"]) if n.get("disarm") else []))
    ids = [n.id for n in out]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate narrative ids in lexicon.yaml")
    return out
