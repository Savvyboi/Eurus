"""Tokenising and stemming for the search index and for "rising words".

Stemming (Snowball) happens only here, at build time. The browser never stems: each index shard
ships a map from every word form seen in the corpus to its stem.
"""
from __future__ import annotations

import re
from functools import lru_cache

import snowballstemmer

from .util import normalize

_TOKEN = re.compile(r"[^\W_]+")
_TR_CHAR = re.compile(r"[çğıöşü]")

_tr = snowballstemmer.stemmer("turkish")
_en = snowballstemmer.stemmer("english")

STOP_TR = set("""
acaba ama ancak arada artık asla aslında az bana bazı bazen belki ben beni benim beri beş bile bir biraz
birçok biri birkaç birkaçı birşey birşeyi biz bize bizi bizim böyle böylece bu buna bunda bundan bunlar
bunları bunların bunu bunun burada bütün çoğunlukla çok çünkü da daha dahi de defa değil diğer diğeri
diye dokuz dolayı dolayısıyla dört e elbette en fakat falan felan filan gene gibi göre güç halen hangi
hani hatta hem henüz hep hepsi her herhangi herkes herkesi herkesin hiç hiçbir hiçbirisi için içinde
iki ile ilgili illa ise işte itibaren iyi kaç kadar karşın karşı kendi kendisine kendisi
kendisini kendini kez ki kim kime kimi kimin kimisi kimse lakin madem meğer mı mi mu mü nasıl ne neden
nedenle neyse nerede nereye nereden nesi niçin niye o olan olarak oldu olduğu olduğunu olduklarını
olup olur olursa olsun oluyorsa onun ondan onlara onları onların onu orada oraya oradan oysa
oysaki öbür öbürü ön önce ötürü öyle pek rağmen sadece sanki sekiz sen sende senden seni senin şey
şeyden şeyi şeyler şayet şimdi şöyle şu şuna şunda şundan şunlar şunları şunu şunun tabii tamam tam
tarafından tek tekrar tüm üç üzere var vardı varsayalım ve veya veyahut ya ya da yani yapılmış
yaptı yaptığı yapılan yedinci yedi yerine yetmiş yine yok yoksa yüz zaman zaten zira

açıkladı açıklanan belirtti bildirdi dedi diyecek doğruladı duyurdu ekledi ifade etti geldi gösterdi
göre hedef aldı iddia etti kaydetti konuştu oldu paylaştı söyledi tepki gösterdi uyardı vurguladı
yaptı yanıt verdi yöneltti yılında yıl yıllar gün günü bugün dün yarın saat dakika son dakika

nin nın nun nün in ın un ün da de ta te dan den tan ten ya ye yi yı yu yü na ne nı ni nu nü
la le ca ce lı li lu lü sın sin sun sün
""".split())

STOP_EN = set("""
a an the and or but if of to in on at by for with from as is are was were be been being it its this that these
those he she they we you i his her their our your not no has have had will would can could should may might says
said say over after before into about up out than more most new also who what which when where how why all any
some just now amid via per over under against between during without within while since until again very can't
won't don't doesn't didn't isn't aren't wasn't weren't it's he's she's there here them him us me my mine yours
one two three first last year years day days week time people man woman told tells according report reports
reported claims claimed
""".split())


def search_norm(s: str) -> str:
    """Normalisation shared identically with site/assets/js/textkit.js (norm)."""
    return normalize(s, "en")


def tokens(text: str, lang: str = "en") -> list[str]:
    """Normalised word tokens, numbers limited to 2–4 digits."""
    out = []
    for t in _TOKEN.findall(normalize(text, lang)):
        if t.isdigit():
            if 2 <= len(t) <= 4:
                out.append(t)
        elif len(t) >= 2:
            out.append(t)
    return out


@lru_cache(maxsize=400_000)
def stem(token: str, lang: str = "") -> str:
    if lang == "tr":
        return _tr.stemWord(token)
    if lang == "en":
        return _en.stemWord(token)
    if _TR_CHAR.search(token):
        return _tr.stemWord(token)
    return _en.stemWord(token)


def is_stop(token: str) -> bool:
    return token in STOP_TR or token in STOP_EN


def index_terms(text: str, lang: str = "en") -> list[tuple[str, str]]:
    """(surface form, stem) pairs for indexing, stop words removed."""
    return [(t, stem(t, lang)) for t in tokens(text, lang) if not is_stop(t)]


# ── "Rising words" ────────────────────────────────────────────────────────────
# Words that fill headlines every day without saying what the day was about, and the outlets' own names.
# Only "rising words" leaves them out; the search index keeps them.
RISING_STOP = set("""
part parts start starts started begin begins began set sets take takes took taking make makes made making
see sees seen show shows showed shown discuss discusses discussed hold holds held get gets got give gives
gave keep keeps come comes came go goes going went put puts bring brings need needs want wants plan plans
planned ready possible likely due key major main top high low big old next latest former level issue issues
side sides case cases way ways number numbers point points place places move moves step steps work works
working use uses used using help helps helped continue continues continued remain remains remained become
becomes became return returns returned receive receives received offer offers offered consider considers
considered expect expects expected note notes noted stress stresses stressed confirm confirms confirmed
reveal reveals revealed warn warns warned urge urges urged name names named ask asks asked tell meet meets
met calls call called let lets run runs time times today yesterday tomorrow country countries world
region regions city cities head chief official officials leader leaders president minister ministry
haber haberler son dakika flaş özel canlı video foto galeri analiz yorum özet açıklama açıkladı
bildirdi duyurdu değerlendirdi konuştu sordu çağırdı seslendi tepki mesaj uyarı çağrı yanıt
başkan bakan bakanlık bakanı genel müdür ülke dünya bölge şehir kent ilçe merkez halk millet
yeni eski ilk son büyük küçük önemli kritik tarihi flaş yüksek düşük güncel
aa anadolu ajansı trt sabah hürriyet hurriyet milliyet takvim akşam aksam star türkiye turkiye
şafak yenişafak akit yeniakit haber7 ensonhaber habertürk tgrt diriliş milat gzt
""".split())

_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?")


def headline_words(title: str, lang: str = "tr") -> list[tuple[int, str, str]]:
    """(position, surface form, key) for the words of a headline that "rising words" counts:
    the Snowball stem (with Turkish apostrophe suffix stripped first), numbers, short and stop words,
    outlets' names left out. Positions count every word of the headline, so neighbours can be recognised."""
    out = []
    for i, m in enumerate(_WORD.finditer(title)):
        raw = m.group()
        surface = raw.split("'")[0].split("’")[0] if lang == "tr" else raw
        form = normalize(surface, lang)
        if not form or form.isdigit() or len(form) < 3 or is_stop(form) or form in RISING_STOP:
            continue
        key = stem(form, lang)
        if key not in RISING_STOP:
            out.append((i, surface, key))
    return out
