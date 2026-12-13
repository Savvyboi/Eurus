"""Small shared helpers: Turkey-time dates, timestamp parsing, text normalisation."""
from __future__ import annotations

import hashlib
import html
import re
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

# Turkey lives on permanent UTC+3 (TRT, no daylight saving). Eurus's "day" is an Istanbul/TRT day.
TRT = timezone(timedelta(hours=3), "TRT")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def today_trt() -> date:
    return now_utc().astimezone(TRT).date()


def trt_day(dt: datetime) -> date:
    return dt.astimezone(TRT).date()


def daterange(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def parse_date(s: str) -> date:
    return date.fromisoformat(s)


_RE_COMPACT = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})?$")
_RE_TZ_NOCOLON = re.compile(r"([+-]\d{2})(\d{2})$")
_RE_DMY = re.compile(r"^(\d{1,2})[.\s/](\d{1,2})[.\s/](\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?$")
_RE_MONTH_NAME = re.compile(
    r"^(\d{1,2})\s+([A-Za-zÇĞİÖŞÜçğıöşü]+)\s+(\d{4})(?:[,\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?$"
)
_MONTHS = {
    "ocak": 1, "subat": 2, "şubat": 2, "mart": 3, "nisan": 4, "mayis": 5, "mayıs": 5,
    "haziran": 6, "temmuz": 7, "agustos": 8, "ağustos": 8, "eylul": 9, "eylül": 9,
    "ekim": 10, "kasim": 11, "kasım": 11, "aralik": 12, "aralık": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def parse_dt(value, default_tz=TRT) -> datetime | None:
    """Parse the many timestamp dialects found in Turkish and English news markup. Returns an aware datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=default_tz)
    s = html.unescape(str(value)).strip()
    if not s:
        return None
    if s.isdigit() and len(s) in (10, 13):  # unix epoch (seconds or ms)
        ts = int(s) / (1000 if len(s) == 13 else 1)
        return datetime.fromtimestamp(ts, timezone.utc)
    m = _RE_COMPACT.match(s)
    if m:
        y, mo, d, h, mi, sec = m.groups()
        return datetime(int(y), int(mo), int(d), int(h), int(mi), int(sec or 0), tzinfo=default_tz)
    iso = s.replace("Z", "+00:00").replace(" ", "T", 1) if re.match(r"^\d{4}-\d{2}-\d{2}", s) else None
    if iso:
        iso = _RE_TZ_NOCOLON.sub(r"\1:\2", iso)
        iso = re.sub(r"(\.\d{1,6})\d*", r"\1", iso)  # trim sub-microsecond digits
        try:
            dt = datetime.fromisoformat(iso)
            return dt if dt.tzinfo else dt.replace(tzinfo=default_tz)
        except ValueError:
            try:
                return datetime.fromisoformat(iso[:10]).replace(tzinfo=default_tz)
            except ValueError:
                pass
    try:  # RFC 2822, as used by RSS <pubDate> (normalize non-standard trailing 'Z' to 'GMT')
        rfc = re.sub(r"\s+Z$", " GMT", s)
        dt = parsedate_to_datetime(rfc)
        return dt if dt.tzinfo else dt.replace(tzinfo=default_tz)
    except (TypeError, ValueError, IndexError):
        pass
    m = _RE_DMY.match(s)  # 12.12.2026, 12 12 2026, 12/12/2026 14:05
    if m:
        d, mo, y, h, mi, sec = m.groups()
        try:
            return datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(sec or 0), tzinfo=default_tz)
        except ValueError:
            return None
    m = _RE_MONTH_NAME.match(s)  # 12 Aralık 2026 / 12 December 2026
    if m:
        d, mname, y, h, mi, sec = m.groups()
        mo = _MONTHS.get(normalize(mname, "tr"))
        if mo:
            try:
                return datetime(int(y), mo, int(d), int(h or 0), int(mi or 0), int(sec or 0), tzinfo=default_tz)
            except ValueError:
                return None
    return None


def iso_trt(dt: datetime) -> str:
    return dt.astimezone(TRT).isoformat(timespec="seconds")


def iso_utc(dt: datetime | None = None) -> str:
    return (dt or now_utc()).astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


_WS = re.compile(r"\s+")


def clean(s: str | None) -> str:
    """Unescape entities, drop tags and collapse whitespace."""
    if not s:
        return ""
    s = html.unescape(html.unescape(str(s)))
    s = re.sub(r"</?(sup|sub)\b[^>]*>", "", s, flags=re.I)  # 8<sup>th</sup>, m<sup>2</sup>: part of the word
    s = re.sub(r"<[^>]+>", " ", s)
    return _WS.sub(" ", s.replace("\u00a0", " ")).strip()


_TR_TRANS = str.maketrans({
    "İ": "i", "I": "ı", "Â": "a", "â": "a", "Î": "i", "î": "i", "Û": "u", "û": "u",
    "\u00a0": " ", "\u2011": "-", "\u2010": "-",
})
_EN_TRANS = str.maketrans({
    "İ": "i", "Â": "a", "â": "a", "Î": "i", "î": "i", "Û": "u", "û": "u",
    "\u00a0": " ", "\u2011": "-", "\u2010": "-",
})


def normalize(s: str, lang: str = "en") -> str:
    """Matching form of a text: Turkish-aware or English lower case, circumflexes folded, unified dashes and spaces.

    In Turkish (`lang == "tr"`), dotted capital 'İ' → 'i' and dotless capital 'I' → 'ı' before `.lower()`.
    Combining dot above (\\u0307) is stripped so 'İ' never expands to two code points.
    """
    trans = _TR_TRANS if lang == "tr" else _EN_TRANS
    return s.translate(trans).lower().replace("\u0307", "")


def truncate(s: str, limit: int) -> str:
    if len(s) <= limit:
        return s
    cut = s[:limit]
    sp = cut.rfind(" ")
    if sp > limit * 0.6:
        cut = cut[:sp]
    return cut.rstrip(" ,;:—-") + "…"


def short_hash(s: str, n: int = 10) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:n]


def fingerprint(text: str) -> str:
    """Content fingerprint used in citations: sha256 over the normalised text, first 16 hex digits."""
    return hashlib.sha256(_WS.sub(" ", normalize(text)).strip().encode("utf-8")).hexdigest()[:16]


def canonical_url(url: str) -> str:
    """Strip tracking noise (fragments, utm_* parameters) so one article has one URL."""
    url = url.strip().split("#", 1)[0]
    if "?" in url:
        base, _, query = url.partition("?")
        keep = [p for p in query.split("&") if p and not p.lower().startswith(("utm_", "from=", "yclid", "rcmclid", "fbclid"))]
        url = base + ("?" + "&".join(keep) if keep else "")
    return url
