"""What the Analysis page shows beyond framing counts, worked out at build time from headlines and leads:

- **voices**: who a headline quotes, and with which verb. "Erdoğan: …", "Bakan Fidan açıkladı…",
  "Erdoğan'dan Yunanistan'a tepki", "Erdogan says…", "… – Fidan".
- **countries**: which countries a headline and lead name (config/countries.yaml).
- **stories**: the same story in several outlets on one Turkey-time day, found by comparing headlines and
  leads in their English form (the machine translations of Turkish ones), so English and Turkish versions meet.
- **tags**: the outlets' own tags and sections, as stored (`g`, `s`).
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from functools import lru_cache

import yaml

from .config import CONFIG_DIR
from .textproc import is_stop, search_norm, stem, tokens
from .util import normalize

# ── voices ────────────────────────────────────────────────────────────────────
VERBS_TR = {
    "says": "dedi söyledi açıkladı belirtti bildirdi duyurdu vurguladı kaydetti ekledi anlattı paylaştı "
            "aktardı hatırlattı yineledi doğruladı onayladı diyor söylüyor açıklıyor belirtiyor vurguluyor",
    "judges": "eleştirdi kınadı suçladı yalanladı reddetti övdü kutladı savundu",
    "warns": "uyardı çağırdı istedi öngördü önerdi",
    "reveals": "ifşa etti deşifre etti sızdırdı",
    "advises": "önerdi tavsiye etti",
}
COMPOUND_TR = {
    "ifade etti": ("ifade etti", "says"),
    "dile getirdi": ("dile getirdi", "says"),
    "altını çizdi": ("altını çizdi", "says"),
    "dikkat çekti": ("dikkat çekti", "says"),
    "işaret etti": ("işaret etti", "says"),
    "cevap verdi": ("cevap verdi", "says"),
    "yanıt verdi": ("yanıt verdi", "says"),
    "mesaj verdi": ("mesaj verdi", "says"),
    "açıklama yaptı": ("açıklama yaptı", "says"),
    "tepki gösterdi": ("tepki gösterdi", "judges"),
    "hedef aldı": ("hedef aldı", "judges"),
    "topa tuttu": ("topa tuttu", "judges"),
    "sert çıktı": ("sert çıktı", "judges"),
    "karşı çıktı": ("karşı çıktı", "judges"),
    "çağrı yaptı": ("çağrı yaptı", "warns"),
    "çağrıda bulundu": ("çağrıda bulundu", "warns"),
    "tehdit etti": ("tehdit etti", "warns"),
    "rest çekti": ("rest çekti", "warns"),
    "gözdağı verdi": ("gözdağı verdi", "warns"),
    "söz verdi": ("söz verdi", "warns"),
    "talep etti": ("talep etti", "warns"),
    "uyarıda bulundu": ("uyarıda bulundu", "warns"),
    "uyarısında bulundu": ("uyarısında bulundu", "warns"),
    "itiraf etti": ("itiraf etti", "reveals"),
    "ifşa etti": ("ifşa etti", "reveals"),
    "deşifre etti": ("deşifre etti", "reveals"),
    "ortaya çıkardı": ("ortaya çıkardı", "reveals"),
    "tavsiye etti": ("tavsiye etti", "advises"),
    "tavsiyede bulundu": ("tavsiyede bulundu", "advises"),
    "öneride bulundu": ("öneride bulundu", "advises"),
}
ABLATIVE_NOUNS_TR = {
    "açıklama": ("açıklaması", "says"), "açıklaması": ("açıklaması", "says"),
    "mesaj": ("mesajı", "says"), "mesajı": ("mesajı", "says"),
    "yanıt": ("yanıtı", "says"), "yanıtı": ("yanıtı", "says"),
    "cevap": ("cevabı", "says"), "cevabı": ("cevabı", "says"),
    "değerlendirme": ("değerlendirmesi", "says"), "değerlendirmesi": ("değerlendirmesi", "says"),
    "duyuru": ("duyurusu", "says"), "duyurusu": ("duyurusu", "says"),
    "tepki": ("tepkisi", "judges"), "tepkisi": ("tepkisi", "judges"),
    "eleştiri": ("eleştirisi", "judges"), "eleştirisi": ("eleştirisi", "judges"),
    "yalanlama": ("yalanlaması", "judges"), "yalanlaması": ("yalanlaması", "judges"),
    "uyarı": ("uyarısı", "warns"), "uyarısı": ("uyarısı", "warns"),
    "çağrı": ("çağrısı", "warns"), "çağrısı": ("çağrısı", "warns"),
    "tehdit": ("tehdidi", "warns"), "tehdidi": ("tehdidi", "warns"),
    "talimat": ("talimatı", "warns"), "talimatı": ("talimatı", "warns"),
    "itiraf": ("itirafı", "reveals"), "itirafı": ("itirafı", "reveals"),
}
VERBS_EN = {
    "says": "says said tells told claims claimed insists explains notes admits confirms",
    "judges": "slams blasts mocks accuses calls condemns denies praises dismisses ridicules rejects criticizes "
              "criticises lambasts",
    "warns": "warns threatens urges demands vows predicts proposes suggests",
    "reveals": "reveals",
    "advises": "advises recommends",
}

VERB_KIND: dict[str, str] = {}
VERB_BASE: dict[str, str] = {}
for _kind, _words in VERBS_TR.items():
    for _w in _words.split():
        _nw = normalize(_w, "tr")
        VERB_KIND[_nw], VERB_BASE[_nw] = _kind, _w
for _phrase, (_base, _kind) in COMPOUND_TR.items():
    VERB_KIND[normalize(_phrase, "tr")], VERB_BASE[normalize(_phrase, "tr")] = _kind, _base
for _noun, (_base, _kind) in ABLATIVE_NOUNS_TR.items():
    VERB_KIND[normalize(_noun, "tr")], VERB_BASE[normalize(_noun, "tr")] = _kind, _base
for _kind, _words in VERBS_EN.items():
    for _w in _words.split():
        VERB_KIND[_w], VERB_BASE[_w] = _kind, _w

KINDS = ("quotes", "says", "judges", "warns", "reveals", "advises")
SPEAKERS = ("person", "inst", "role", "media")

MEDIA = {normalize(m, "tr") for m in """
AA TRT Reuters Bloomberg FT Politico Axios CNN NYT WSJ AP AFP BBC Guardian Telegraph Times Spiegel Bild Welt
Economist Newsweek Forbes NBC CBS ABC Haaretz Kathimerini TaNea Ekathimerini Anadolu Sabah Hürriyet Milliyet
Takvim Akşam Star Habertürk Haber7 TGRT AlJazeera Xinhua
""".split()} | {
    "the telegraph", "the times", "the guardian", "financial times", "new york times", "the new york times",
    "wall street journal", "washington post", "the washington post", "daily mail", "fox news", "al jazeera",
    "global times", "le monde", "le figaro", "the economist", "daily sabah", "yeni şafak", "yeni akit",
    "trt haber", "trt world", "anadolu ajansı", "yunan basını", "israil basını", "batı basını", "dış basın",
    "abd basını", "avrupa basını", "rus basını", "greek media", "israeli media", "western media",
}

COLON_STOP = {normalize(w, "tr") for w in """
video foto galeri canlı analiz yorum anket özet dikkat flaş özel güncel takvim hava durumu piyasa borsa
ekonomi spor magazin kültür sanat yaşam tarih portre röportaj dosya araştırma rapor no acil
live update updates watch video photos poll exclusive breaking analysis opinion op-ed explainer quiz factbox briefing
""".split()} | {"son dakika", "son dakika haberi", "son dakika haberleri", "flaş haber", "sıcak gelişme",
                  "özel haber", "son gelişme", "in brief", "in-brief", "morning briefing", "daily briefing",
                  "latest news", "breaking news", "world news", "local news", "middle east news", "america news",
                  "turkish news"}

INST_TR = {normalize(x, "tr") for x in """
külliye beştepe saray tbmm meclis msb mit tsk yök rtük tcmb dmm akp chp mhp bbp iyip dem
ankara istanbul washington brüksel atina lefkoşa moskova tahran şam bağdat kahire kiev londra paris berlin
nato ab bm abd kktc gkry israil yunanistan rusya ukrayna suriye irak iran azerbaycan ermenistan
pentagon kremlin dışişleri içişleri hükümet bakanlık cumhurbaşkanlığı
türkiye meteoroloji afad tüik tuik sgk yargıtay danıştay aym ysk bddk spk epdk emniyet jandarma
hizbullah hamas husiler
""".split()} | {
    "dışişleri bakanlığı", "içişleri bakanlığı", "milli savunma bakanlığı", "iletisim baskanligi",
    "iletişim başkanlığı", "merkez bankası", "ak parti", "beyaz saray", "avrupa birliği",
    "birleşmiş milletler", "genelkurmay başkanlığı", "devrim muhafızları", "iran devrim muhafızları",
}
INST_ALIAS_TR = {
    "msb": "Milli Savunma Bakanlığı", "milli savunma bakanlığı": "Milli Savunma Bakanlığı",
    "dışişleri": "Dışişleri Bakanlığı", "dışişleri bakanlığı": "Dışişleri Bakanlığı",
    "içişleri": "İçişleri Bakanlığı", "içişleri bakanlığı": "İçişleri Bakanlığı",
    "iletişim başkanlığı": "İletişim Başkanlığı", "dmm": "Dezenformasyonla Mücadele Merkezi",
    "mit": "MİT", "tsk": "TSK", "tbmm": "TBMM", "tcmb": "Merkez Bankası", "merkez bankası": "Merkez Bankası",
    "beştepe": "Cumhurbaşkanlığı", "külliye": "Cumhurbaşkanlığı", "cumhurbaşkanlığı": "Cumhurbaşkanlığı",
    "abd": "ABD", "ab": "AB", "bm": "BM", "nato": "NATO", "kktc": "KKTC", "gkry": "GKRY",
    "ak parti": "AK Parti", "akp": "AK Parti",
}
ROLE_TR = {normalize(w, "tr") for w in """
uzman uzmanlar analist analistler yetkili yetkililer kaynak kaynaklar ekonomist ekonomistler
doktor doktorlar diplomat diplomatlar milletvekili vekil senatör gazeteci yazar yorumcu stratejist
profesör gözlemci gözlemciler araştırmacı araştırmacılar hukukçu hukukçular
""".split()}
OFFICE_TR = {normalize(w, "tr") for w in """
cumhurbaşkanı başbakan bakan bakanı başkanı başkan yardımcısı sözcü sözcüsü büyükelçi
komutan komutanı general amiral vali valisi kaymakam belediye başkanı genel başkanı genel müdür
""".split()}
ROLE_EN = set("""analyst analysts expert experts official officials source sources envoy diplomat diplomats
lawmaker lawmakers senator spokesman spokeswoman spokesperson minister general commander scientist
scientists economist economists doctor doctors journalist journalists veteran politician politicians insider
insiders ambassador mayor governor deputy mp mps mep meps ceo director head chief""".split())
NOT_SPEAKER_EN = set("""reports report study survey poll data statement source sources media analysis video photos
watch""".split())
INST_EN_LAST = set("""bank ministry office department service committee council parliament government embassy army
forces fund agency commission presidency directorate""".split())
INST_EN = set("""kremlin moscow kiev kyiv washington pentagon nato eu brussels un beijing london paris berlin
tehran tokyo warsaw helsinki stockholm ankara istanbul athens nicosia damascus baghdad cairo baku yerevan
tbilisi budapest belgrade rome madrid mod russia ukraine china us usa uk iran israel greece cyprus
syria iraq germany france poland finland sweden japan india turkey türkiye trnc hamas hezbollah iaea who
australia canada spain italy egypt jordan lebanon yemen qatar uae pakistan brazil mexico norway denmark
netherlands belgium austria switzerland romania bulgaria serbia croatia armenia azerbaijan georgia libya
morocco algeria tunisia somalia sudan ethiopia cuba colombia""".split()) | {"saudi arabia"}

_NAME_EN = r"[A-ZÇĞİÖŞÜ][\w.'’-]*"
_SUFFIX_EN = re.compile(rf"\s[–—-]\s*({_NAME_EN}(?:\s+{_NAME_EN}){{0,3}})\s*$")
_COLON = re.compile(r"^([^:«»\"“”!?()]{2,60}?):\s+\S")
_ABLATIVE_TR = re.compile(r"^([^:«»\"“”!?()]{2,55}?)['’](?:dan|den|tan|ten|ndan|nden)\s+(.+)$")
_WORDS = re.compile(r"[^\s«»\"“”,;:!?()]+")
_TROUBLE = re.compile(r"[—–«»\"“”:()]")


def _abbr(word: str) -> bool:
    return len(word) >= 2 and word.upper() == word and any(c.isalpha() for c in word)


def _strip_apos(word: str) -> str:
    return word.split("'")[0].split("’")[0]


def _speaker_tr(words: list[str]) -> tuple[str, str] | None:
    """(name, kind) of the speaker named by Turkish headline words, or None."""
    words = [_strip_apos(w) for w in words if _strip_apos(w)]
    if not words or len(words) > 5 or not words[0][:1].isupper():
        return None
    phrase = " ".join(words)
    nphrase = normalize(phrase, "tr")
    if nphrase in COLON_STOP or normalize(words[0], "tr") in COLON_STOP:
        return None
    if normalize(words[0], "tr") in MEDIA and nphrase not in MEDIA:
        return words[0], "media"
    if nphrase in MEDIA:
        return phrase, "media"
    if nphrase in INST_TR or nphrase in INST_ALIAS_TR:
        return INST_ALIAS_TR.get(nphrase, phrase), "inst"
    last = normalize(words[-1], "tr")
    if last in ROLE_TR:
        return words[-1].capitalize(), "role"
    if len(words) >= 2 and last in ("bakanlığı", "başkanlığı", "müdürlüğü", "kurumu", "bankası", "meclisi", "komisyonu", "partisi"):
        return INST_ALIAS_TR.get(nphrase, phrase), "inst"
    run: list[str] = []
    for w in reversed(words):
        nw = normalize(w, "tr")
        if not w[:1].isupper() or _abbr(w) or nw in INST_TR or nw in ROLE_TR or nw in OFFICE_TR:
            break
        run.insert(0, w)
        if len(run) == 3:
            break
    if run:
        name = " ".join(run)
        nname = normalize(name, "tr")
        if nname in INST_TR or nname in INST_ALIAS_TR:
            return INST_ALIAS_TR.get(nname, name), "inst"
        if nname in MEDIA:
            return name, "media"
        return name, "person"
    if _abbr(words[-1]) or last in INST_TR:
        return INST_ALIAS_TR.get(nphrase, phrase if len(words) <= 3 else words[-1]), "inst"
    if last in OFFICE_TR and len(words) >= 2:
        return phrase, "person"
    return None


def voice_tr(title: str) -> tuple[str, str, str, str] | None:
    """(speaker, kind of speaker, verb, kind of verb) for a Turkish headline, or None."""
    m = _COLON.match(title)
    if m and not re.search(r"\d", m.group(1)) and len(m.group(1).split()) <= 4:
        sp = _speaker_tr(_WORDS.findall(m.group(1)))
        if sp:
            return sp[0], sp[1], ":", "quotes"

    m = _ABLATIVE_TR.match(title[:120])
    if m and not re.search(r"\d", m.group(1)):
        head_words = _WORDS.findall(m.group(1))
        sp = _speaker_tr(head_words)
        if sp:
            rest_words = [normalize(_strip_apos(w), "tr") for w in _WORDS.findall(m.group(2))[:6]]
            for rw in rest_words:
                if rw in ABLATIVE_NOUNS_TR:
                    base, kind = ABLATIVE_NOUNS_TR[rw]
                    return sp[0], sp[1], base, kind

    toks = list(re.finditer(r"[^\W\d_]+(?:['’][^\W\d_]+)?", title[:140]))
    for idx, tok in enumerate(toks):
        f1 = normalize(tok.group(), "tr")
        f2 = f"{f1} {normalize(toks[idx + 1].group(), 'tr')}" if idx + 1 < len(toks) else ""
        matched_verb = None
        end_pos = tok.end()
        if f2 and f2 in COMPOUND_TR:
            matched_verb = f2
            end_pos = toks[idx + 1].end()
        elif f1 in VERB_KIND and re.search(r"[a-zçğıöşü]", f1) and f1 not in ABLATIVE_NOUNS_TR:
            matched_verb = f1
        if not matched_verb:
            continue
        prefix = title[:tok.start()].rstrip()
        if prefix.endswith((",", "—", "–", "-")):
            after = _WORDS.findall(title[end_pos:])[:3]
            sp = _speaker_tr(after) if after and after[0][:1].isupper() else None
            return (sp[0], sp[1], VERB_BASE[matched_verb], VERB_KIND[matched_verb]) if sp else None
        if _TROUBLE.search(prefix) or "," in prefix:
            return None
        before = _WORDS.findall(prefix)
        sp = _speaker_tr(before)
        return (sp[0], sp[1], VERB_BASE[matched_verb], VERB_KIND[matched_verb]) if sp else None
    return None


def _speaker_en(words: list[str]) -> tuple[str, str] | None:
    words = [w for w in words if not re.search(r"['’]s$", w)] or words
    if not words or len(words) > 7 or normalize(words[-1]) in NOT_SPEAKER_EN:
        return None
    phrase = " ".join(words)
    if normalize(phrase) in COLON_STOP:
        return None
    if normalize(phrase) in MEDIA or normalize(words[-1]) in MEDIA:
        return phrase, "media"
    run: list[str] = []
    for w in reversed(words):
        if not w[:1].isupper():
            break
        run.insert(0, w)
        if len(run) == 3:
            break
    if run:
        name = " ".join(run)
        last = normalize(run[-1])
        if last in ROLE_EN:
            return (name, "person") if len(run) > 1 else (run[-1].capitalize() if not _abbr(run[-1]) else run[-1], "role")
        if normalize(name) in INST_EN or last in INST_EN or last in INST_EN_LAST or _abbr(run[-1]):
            return name, "inst"
        return name, "person"
    if normalize(words[-1]) in INST_EN_LAST:
        return " ".join(words[-3:]).capitalize(), "inst"
    if normalize(words[-1]) in ROLE_EN:
        return words[-1].capitalize(), "role"
    return None


def voice_en(title: str) -> tuple[str, str, str, str] | None:
    m = _SUFFIX_EN.search(title)
    if m:
        sp = _speaker_en(m.group(1).split())
        if sp:
            return sp[0], sp[1], ":", "quotes"
    m = _COLON.match(title)
    if m and not re.search(r"\d", m.group(1)) and len(m.group(1).split()) <= 4:
        sp = _speaker_en(m.group(1).split())
        if sp:
            return sp[0], sp[1], ":", "quotes"
    words = title.split()
    for i, w in enumerate(words[:9]):
        f = normalize(w.strip(",.;"))
        if f in VERB_KIND and re.search(r"[a-z]", f) and i:
            if _TROUBLE.search(" ".join(words[:i])):
                return None
            sp = _speaker_en(words[:i])
            return (sp[0], sp[1], VERB_BASE[f], VERB_KIND[f]) if sp else None
    return None


def voice(title: str, lang: str) -> tuple[str, str, str, str] | None:
    return voice_en(title) if lang == "en" else voice_tr(title)


def voice_key(name: str, kind: str) -> str:
    """One speaker under one key: a person by the last word of the name; institutions/roles/media in full."""
    words = name.split()
    if kind == "role":
        return normalize(name, "tr")
    if kind == "person" and len(words) > 1 and normalize(words[-1], "tr") not in (ROLE_EN | OFFICE_TR | ROLE_TR):
        return normalize(words[-1], "tr")
    return normalize(name, "tr")


# ── countries ─────────────────────────────────────────────────────────────────
_TR_CTRY_SUF = (
    "liler", "lılar", "lular", "lüler",
    "ların", "lerin", "larda", "lerde", "lardan", "lerden",
    "lara", "lere", "ları", "leri",
    "lar", "ler", "lı", "li", "lu", "lü",
    "nın", "nin", "nun", "nün",
    "dan", "den", "tan", "ten",
    "da", "de", "ta", "te",
    "ın", "in", "un", "ün",
)
_TR_SHORT_ROOT_SUF = frozenset({"ların", "lerin", "larda", "lerde", "lardan", "lerden", "lara", "lere", "ları", "leri", "lar", "ler"})


class Gazetteer:
    """config/countries.yaml, ready for matching."""

    def __init__(self, path=None):
        data = yaml.safe_load(open(path or CONFIG_DIR / "countries.yaml", encoding="utf-8")) or {}
        self.codes = sorted(data)
        self.names = {code: (names.get("en") or [code])[0] for code, names in data.items()}
        self.tr: dict[tuple, list] = {}
        self.en: dict[tuple, list] = {}
        self.longest = 1
        self.tr_prefixes: set[tuple] = set()
        self.en_prefixes: set[tuple] = set()
        for code, names in data.items():
            for name in names.get("tr") or []:
                words = re.findall(r"[^\W_]+", name)
                rules = [self._rule(w) for w in words]
                exact_key = tuple(normalize(w, "tr") for w in words)
                self.tr.setdefault(exact_key, []).append((code, rules))
                self.longest = max(self.longest, len(exact_key))
                self.tr_prefixes.update(exact_key[:i] for i in range(1, len(exact_key) + 1))
            for name in names.get("en") or []:
                words = re.findall(r"[^\W_]+", name)
                key = tuple(normalize(w) for w in words)
                self.en.setdefault(key, []).append((code, [self._rule(w) for w in words]))
                self.longest = max(self.longest, len(key))
                self.en_prefixes.update(key[:i] for i in range(1, len(key) + 1))

    @staticmethod
    def _rule(w: str) -> str:
        return "upper" if len(w) > 1 and w.isupper() else "cap" if w[:1].isupper() else "any"

    @staticmethod
    def _fits(word: str, rule: str) -> bool:
        return rule == "any" or (rule == "cap" and word[:1].isupper()) or (rule == "upper" and word.isupper())

    def find(self, text: str, lang: str) -> set[str]:
        raw_words = re.findall(r"[^\W_]+(?:['’][^\W_]+)?", text)
        base_words = [_strip_apos(w) for w in raw_words]
        if lang == "tr":
            keys = []
            for raw, w in zip(raw_words, base_words):
                nw = normalize(w, "tr")
                k = {nw}
                if "'" not in raw and "’" not in raw and not w.isupper() and len(w) >= 5:
                    for suf in _TR_CTRY_SUF:
                        if nw.endswith(suf):
                            root = nw[:-len(suf)]
                            min_len = 3 if suf in _TR_SHORT_ROOT_SUF else 4
                            if len(root) >= min_len:
                                k.add(root)
                keys.append(k)
            table, prefixes = self.tr, self.tr_prefixes
        else:
            keys = [{normalize(w)} for w in base_words]
            table, prefixes = self.en, self.en_prefixes
        found = set()
        for i in range(len(base_words)):
            paths = [(k,) for k in keys[i] if (k,) in prefixes]
            while paths:
                longer = []
                for path in paths:
                    n = len(path)
                    for code, rules in table.get(path, ()):
                        if all(self._fits(w, r) for w, r in zip(base_words[i:i + n], rules)):
                            found.add(code)
                    if i + n < len(base_words):
                        longer += [path + (k,) for k in keys[i + n] if path + (k,) in prefixes]
                paths = longer
        return found


# ── stories ───────────────────────────────────────────────────────────────────
STORY_SIM = 0.3
STORY_COMMON = 0.05


def story_terms(rec: dict, lang: str) -> Counter:
    """The words a story is recognised by: the English headline (counted twice) and the start of the lead."""
    if lang == "en":
        head, lead = rec.get("t", ""), rec.get("d", "")
    else:
        head, lead = rec.get("te") or rec.get("t", ""), rec.get("de") or rec.get("d", "")
    words = lambda s: [stem(x, "en") for x in tokens(s, "en") if not is_stop(x) and not x.isdigit()]  # noqa: E731
    c = Counter(words(lead[:200]))
    for w in words(head):
        c[w] += 2
    return c


def stories(recs: list[dict], langs: list[str]) -> list[list[int]]:
    n = len(recs)
    bags = [story_terms(r, lang) for r, lang in zip(recs, langs)]
    df = Counter()
    for b in bags:
        df.update(b.keys())
    vecs = []
    for b in bags:
        v = {w: (1 + math.log(c)) * math.log(n / df[w]) for w, c in b.items() if 2 <= df[w] < max(n * STORY_COMMON, 5)}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({w: x / norm for w, x in v.items()})
    postings = defaultdict(list)
    for i, v in enumerate(vecs):
        for w, x in v.items():
            postings[w].append((i, x))
    order = sorted(range(n), key=lambda i: (recs[i]["p"], i))
    groups: list[list[int]] = []
    group_of: dict[int, int] = {}
    for i in order:
        sims = Counter()
        for w, x in vecs[i].items():
            for j, y in postings[w]:
                if j in group_of:
                    sims[j] += x * y
        score = Counter()
        for j, s in sims.items():
            score[group_of[j]] += s
        best, best_s = None, 0.0
        for g, s in score.items():
            s /= len(groups[g])
            if s > best_s:
                best, best_s = g, s
        if best is not None and best_s >= STORY_SIM:
            groups[best].append(i)
            group_of[i] = best
        else:
            group_of[i] = len(groups)
            groups.append([i])
    return groups


@lru_cache(maxsize=1)
def gazetteer() -> Gazetteer:
    return Gazetteer()


# ── Countries × framings ──────────────────────────────────────────────────────
REGIONAL_PRESET = ("GR", "CY", "BG", "IL", "SY", "IQ", "EG", "AM")
CF_MIN = 5


def country_framing(sums: list[dict], psums: list[dict], framings: set[str], min_support: int = CF_MIN) -> dict:
    def tally(ss):
        n, nc, nf, ncf = 0, Counter(), Counter(), defaultdict(Counter)
        for s in ss:
            n += sum((s.get("totals") or {}).values())
            for code, by in (s.get("countries") or {}).items():
                nc[code] += sum(by.values())
            for nid, by in (s.get("nar") or {}).items():
                if nid in framings:
                    nf[nid] += sum(by.values())
            for code, by in (s.get("cf") or {}).items():
                ncf[code].update(by)
        return n, nc, nf, ncf
    n, nc, nf, ncf = tally(sums)
    prev = tally(psums)[3] if psums else None
    cells = {}
    for code, by in ncf.items():
        row = {}
        for nid, k in by.items():
            lift = round(k * n / (nc[code] * nf[nid]), 2) if k >= min_support and nc[code] and nf[nid] else None
            row[nid] = [k, lift, prev[code].get(nid, 0) if prev is not None else None]
        cells[code] = row
    return {"n": n, "countries": dict(nc), "framings": dict(nf), "cells": cells, "min": min_support}
