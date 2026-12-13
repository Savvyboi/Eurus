"""Tests for eurus/prerender.py."""
from __future__ import annotations

from pathlib import Path

from eurus import config, prerender

SITE = Path(__file__).resolve().parent.parent / "site"


def test_en_strings_and_formatters():
    s = prerender.en_strings(SITE / "assets" / "js" / "i18n.js")
    assert "today.lede" in s and len(s) > 500
    assert prerender.fmt_day("2026-12-13", long=True) == "Sunday 13 December 2026"
    assert prerender.fmt_day("2026-12-13", long=False) == "13 Dec 2026"
    assert prerender.fmt_small(0.4) == "<1"
    assert prerender.fmt_pct(0.1234) == "12%"
    assert prerender.notable({"n": 30, "base": 0.05}, 200) is True
    assert prerender.notable({"n": 5, "base": 0.05}, 200) is False


def test_apply_today_and_social_tags(tmp_path):
    s = prerender.en_strings(SITE / "assets" / "js" / "i18n.js")
    labels = {n.id: n.label.get("en", n.id) for n in config.load_lexicon()}
    families = {n.id: n.family for n in config.load_lexicon()}
    outlets = {o.id: o.name for o in config.load_outlets()}
    dg = {
        "total": 10, "totals": {"aa": 10}, "days": 2,
        "narratives": [{"id": "blue-homeland", "n": 4, "share": 0.4, "base": None}],
        "rising": {"tr": [], "en": []},
    }
    examples = {"blue-homeland": [{"t": "Mavi Vatan hamlesi", "te": "Blue Homeland move", "u": "https://www.aa.com.tr/tr/1", "o": "aa"}]}
    info = prerender.summary(dg, "2026-12-13", False, labels, families, outlets, s, examples=examples, enabled=len(outlets), missing=["Sabah"])
    p = tmp_path / "index.html"
    p.write_text(prerender.page_tags((SITE / "index.html").read_text(encoding="utf-8"), "index.html", ""), encoding="utf-8")
    prerender.apply_today(p, info, "")
    out = p.read_text(encoding="utf-8")
    assert "On Sunday 13 December 2026, Eurus collected 10 articles from 1 outlets." in out
    assert "Mavi Vatan hamlesi" in out
    assert 'property="og:title"' in out
