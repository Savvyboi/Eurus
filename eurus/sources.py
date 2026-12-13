"""Who is cited in a headline: named officials, other named figures, unnamed experts or sources,
or other outlets and channels (`config/speakers.yaml`)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

import yaml

from .analysis import OFFICE_TR, ROLE_EN, voice_key
from .config import CONFIG_DIR, load_outlets
from .util import normalize

BUCKETS = ("named_official", "named_other", "anonymous_expert", "cited_outlet")
ANON_STEMS = (
    "kaynak", "yetkili", "uzman", "analist", "gözlemci", "yorumcu", "kulis",
    "source", "insider", "expert", "analyst", "observer",
)
UNIQUE_OFFICES = (
    "cumhurbaşkanı", "başbakan", "bakan", "bakanı", "başkanı", "sözcü", "sözcüsü", "büyükelçi",
    "genelkurmay", "valisi", "belediye", "genel sekreter",
    "president", "prime", "premier", "chancellor", "speaker", "mayor", "governor", "minister", "ceo",
    "head", "chief", "secretary", "spokesman", "spokeswoman", "spokesperson",
)
UNNAMED_MEDIA = {
    "basın", "medya", "yerel basın", "dış basın", "batı basını", "yunan basını", "israil basını",
    "abd basını", "avrupa basını", "media", "western media", "greek media", "israeli media",
}
FORMER = re.compile(r"(^|[\s-])(eski|emekli|sabık|ex|former)([\s-]|$)", re.I)
CHANNEL = re.compile(r"^(telegram|sosyal medya)[- ]?(kanal[ıi]?|channel)\s+|^(kanal|channel)\s+", re.I)


@dataclass
class Speakers:
    officials: set[str]
    offices: set[str]
    telegram: set[str]
    fringe: set[str]
    wires: set[str]
    own: dict[str, str] = field(default_factory=dict)


@lru_cache(maxsize=1)
def speakers() -> Speakers:
    raw = yaml.safe_load((CONFIG_DIR / "speakers.yaml").read_text(encoding="utf-8"))
    low = lambda xs: {normalize(str(x), "tr") for x in xs or []}  # noqa: E731
    outlets = load_outlets(include_disabled=True)
    own = {}
    for o in outlets:
        if o.group == "official":
            continue
        for name in {o.name, o.name_tr, o.id}:
            own[normalize(name, "tr")] = o.id
    own |= {
        "aa": "aa", "anadolu ajansı": "aa", "trt": "trt-haber", "trt haber": "trt-haber",
        "trt world": "trtworld", "sabah": "sabah", "daily sabah": "dailysabah",
        "hürriyet": "hurriyet", "milliyet": "milliyet", "yeni şafak": "yenisafak",
        "yeni akit": "yeniakit", "akşam": "aksam", "star": "star",
    }
    fringe = low(raw.get("fringe")) | low(raw.get("telegram")) | {o.id for o in outlets if o.group == "hardline"}
    return Speakers(
        officials=low(raw.get("officials")),
        offices=low(raw.get("offices")),
        telegram=low(raw.get("telegram")),
        fringe=fringe,
        wires={o.id for o in outlets if o.group == "state"},
        own=own,
    )


def classify(title: str, name: str, kind: str, sp: Speakers | None = None) -> tuple[str, str | None]:
    """(bucket, source key) for a headline's speaker."""
    sp = sp or speakers()
    channel = CHANNEL.search(name)
    bare = CHANNEL.sub("", name).strip() if channel else name
    n = normalize(bare, "tr")
    if n in UNNAMED_MEDIA:
        return "anonymous_expert", None
    if kind == "media" or channel or n in sp.telegram or n in sp.fringe or (n in sp.own and kind != "inst"):
        return "cited_outlet", sp.own.get(n, n)
    words = [normalize(w, "tr") for w in name.split()]
    first = words[0] if words else ""
    if kind == "role" or first.startswith(ANON_STEMS):
        return "anonymous_expert", None
    if kind == "inst":
        return "named_official", None
    if len(words) > 1 and (first in sp.offices or words[-1] in ROLE_EN or words[-1] in OFFICE_TR or words[-1] in sp.offices):
        if not FORMER.search(name) and any(w in UNIQUE_OFFICES for w in words):
            return "named_official", None
        return "anonymous_expert", None
    if voice_key(name, kind) in sp.officials:
        return "named_official", None
    i = title.find(name)
    before = title[:i] if i > 0 else ""
    if before and not FORMER.search(before):
        if any(normalize(w, "tr") in sp.offices for w in re.findall(r"[\w-]+", before)[-4:]):
            return "named_official", None
    return "named_other", None


def is_fringe_to_state(source: str, citing: str, sp: Speakers | None = None) -> bool:
    sp = sp or speakers()
    return source in sp.fringe and citing in sp.wires
