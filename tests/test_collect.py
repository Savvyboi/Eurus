"""Tests for eurus/collect.py: discovery, page extraction, fallback, retries, translation, and coverage."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from eurus import collect, config, store, translate
from eurus.util import TRT

ARTICLE_HTML = """<!doctype html><html lang="tr"><head>
<meta property="og:title" content="Dış güçler Mavi Vatan hamlesini durduramaz">
<meta property="og:description" content="Kısa özet">
<script type="application/ld+json">{{"@type":"NewsArticle","headline":"Dış güçler Mavi Vatan hamlesini durduramaz","datePublished":"{pub}"}}</script>
</head><body><p>Kuzey Suriye bölgesinde terör koridoru kurulmasına izin verilmeyecek, güvenlik güçleri operasyonları sürdürecek.</p></body></html>"""


def _outlet(**kw):
    base = next(o for o in config.load_outlets() if o.id == "aa")
    return config.Outlet(**{**base.__dict__, **kw})


@pytest.fixture
def fake_site(archive, monkeypatch, fake):
    monkeypatch.setattr(collect, "today_trt", lambda: date(2026, 12, 15))
    monkeypatch.setattr(collect, "now_utc", lambda: datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(translate, "get_translator", lambda: None)

    def make(routes: dict, **outlet_kw):
        o = _outlet(**outlet_kw)
        f = fake(routes)
        monkeypatch.setattr(config.Outlet, "fetcher", lambda self: f)
        return o, f
    return make


def test_articles_from_other_days_are_kept_and_unwanted_ones_rejected(fake_site):
    rss = b"""<rss version="2.0"><channel>
    <item><title>Bugun</title><link>https://www.aa.com.tr/tr/gundem/haber/1</link><pubDate>Tue, 15 Dec 2026 07:00:00 GMT</pubDate></item>
    <item><title>Dun</title><link>https://www.aa.com.tr/tr/gundem/haber/2</link><pubDate>Mon, 14 Dec 2026 19:30:00 GMT</pubDate></item>
    <item><title>Eski</title><link>https://www.aa.com.tr/tr/gundem/haber/3</link></item>
    </channel></rss>"""
    o, _ = fake_site({
        "https://www.aa.com.tr/tr/rss/default?cat=guncel": rss,
        "https://www.aa.com.tr/tr/gundem/haber/1": ARTICLE_HTML.format(pub="2026-12-15T10:00:00+03:00"),
        "https://www.aa.com.tr/tr/gundem/haber/2": ARTICLE_HTML.format(pub="2026-12-14T10:00:00+03:00"),
        "https://www.aa.com.tr/tr/gundem/haber/3": ARTICLE_HTML.format(pub="2026-12-11T10:00:00+03:00"),
    }, sources=[{"type": "rss", "url": "https://www.aa.com.tr/tr/rss/default?cat=guncel"}])
    res = collect.run_collection({"aa": (date(2026, 12, 15), date(2026, 12, 15))}, [o], translate=False)
    assert res["outlets"]["aa"]["stats"]["stored"] == 2
    assert res["outlets"]["aa"]["stats"]["other_day"] == 1
    assert res["outlets"]["aa"]["stats"]["out_of_range"] == 1
    assert len(store.read_day(date(2026, 12, 15), "aa")) == 1
    assert len(store.read_day(date(2026, 12, 14), "aa")) == 1


def test_known_and_previously_rejected_urls_are_not_fetched_again(fake_site):
    d = date(2026, 12, 15)
    store.write_day(d, "aa", [{"id": "aa:1", "u": "https://www.aa.com.tr/tr/gundem/haber/1", "p": "2026-12-15T10:00:00+03:00", "t": "T", "via": "page"}])
    store.index_urls("aa", d, ["https://www.aa.com.tr/tr/gundem/haber/1"])
    store.save_seen({"aa": {"https://www.aa.com.tr/tr/gundem/haber/2": "2026-12-14"}}, d)
    rss = b"""<rss version="2.0"><channel>
    <item><title>T</title><link>https://www.aa.com.tr/tr/gundem/haber/1</link><pubDate>Tue, 15 Dec 2026 07:00:00 GMT</pubDate></item>
    <item><title>S</title><link>https://www.aa.com.tr/tr/gundem/haber/2</link><pubDate>Tue, 15 Dec 2026 07:00:00 GMT</pubDate></item>
    </channel></rss>"""
    o, f = fake_site({"https://www.aa.com.tr/tr/rss/default?cat=guncel": rss},
                     sources=[{"type": "rss", "url": "https://www.aa.com.tr/tr/rss/default?cat=guncel"}])
    res = collect.run_collection({"aa": (d, d)}, [o], translate=False)
    assert f.calls == ["https://www.aa.com.tr/tr/rss/default?cat=guncel"]
    assert res["outlets"]["aa"]["stats"]["known"] == 1
    assert res["outlets"]["aa"]["stats"]["skipped"] == 1


def test_pages_refused_by_the_site_are_kept_as_what_the_listing_says(fake_site):
    d = date(2026, 12, 15)
    rss = b"""<rss version="2.0"><channel>
    <item><title>Engellenen haber</title><link>https://www.aa.com.tr/tr/gundem/haber/1</link><pubDate>Tue, 15 Dec 2026 07:00:00 GMT</pubDate></item>
    </channel></rss>"""
    o, _ = fake_site({
        "https://www.aa.com.tr/tr/rss/default?cat=guncel": rss,
        "https://www.aa.com.tr/tr/gundem/haber/1": 403,
    }, sources=[{"type": "rss", "url": "https://www.aa.com.tr/tr/rss/default?cat=guncel"}])
    res = collect.run_collection({"aa": (d, d)}, [o], translate=False)
    assert res["outlets"]["aa"]["stats"]["listed"] == 1
    recs = store.read_day(d, "aa")
    assert len(recs) == 1 and recs[0]["via"] == "feed" and recs[0]["t"] == "Engellenen haber"


def test_headline_only_records_are_completed_and_their_days_stay_open_until_then(fake_site):
    d = date(2026, 12, 13)
    url = "https://www.aa.com.tr/tr/gundem/haber/1"
    rss = b"""<rss version="2.0"><channel>
    <item><title>Liste basligi</title><link>https://www.aa.com.tr/tr/gundem/haber/1</link><pubDate>Sun, 13 Dec 2026 07:00:00 GMT</pubDate></item>
    </channel></rss>"""
    o, _ = fake_site({
        "https://www.aa.com.tr/tr/rss/default?cat=guncel": rss,
        "https://www.aa.com.tr/tr/SiteMap/News": "<urlset></urlset>",
        url: 403,
    }, sources=[{"type": "rss", "url": "https://www.aa.com.tr/tr/rss/default?cat=guncel"},
                {"type": "sitemap", "url": "https://www.aa.com.tr/tr/SiteMap/News"}])
    collect.run_collection({"aa": (d, d)}, [o], translate=False)
    cov = store.load_coverage()
    assert cov["aa"]["2026-12-13"]["h"] == 1 and cov["aa"]["2026-12-13"]["status"] != "complete"

    # Second run: page now returns 200 -> upgraded & completed!
    o2, _ = fake_site({
        "https://www.aa.com.tr/tr/SiteMap/News": "<urlset></urlset>",
        url: ARTICLE_HTML.format(pub="2026-12-13T10:00:00+03:00"),
    }, sources=[{"type": "sitemap", "url": "https://www.aa.com.tr/tr/SiteMap/News"}])
    collect.run_collection({"aa": (d, d)}, [o2], translate=False)
    cov2 = store.load_coverage()
    assert "h" not in cov2["aa"]["2026-12-13"]
    assert cov2["aa"]["2026-12-13"]["status"] == "complete"
    assert store.read_day(d, "aa")[0]["via"] == "page"


def test_feed_only_outlets_store_what_the_feed_says(fake_site):
    d = date(2026, 12, 15)
    rss = b"""<rss version="2.0"><channel>
    <item><title>Sadece RSS haberi</title><link>https://www.aa.com.tr/tr/gundem/haber/9</link><pubDate>Tue, 15 Dec 2026 07:00:00 GMT</pubDate><description>Mavi Vatan aciklamasi</description></item>
    </channel></rss>"""
    o, f = fake_site({"https://www.aa.com.tr/tr/rss/default?cat=guncel": rss},
                     fetch=False, sources=[{"type": "rss", "url": "https://www.aa.com.tr/tr/rss/default?cat=guncel"}])
    res = collect.run_collection({"aa": (d, d)}, [o], translate=False)
    assert res["outlets"]["aa"]["stats"]["stored"] == 1
    assert f.requests == 1
    assert store.read_day(d, "aa")[0]["t"] == "Sadece RSS haberi"


def test_merge_day_lends_a_translation_only_with_the_text_it_translates(archive):
    d = date(2026, 12, 13)
    store.write_day(d, "aa", [{"id": "aa:1", "u": "u1", "p": "2026-12-13T10:00:00+03:00", "t": "Eski", "te": "Old", "via": "feed"}])
    store.merge_day(d, "aa", [{"id": "aa:1", "u": "u1", "p": "2026-12-13T10:00:00+03:00", "t": "Yeni", "via": "page"}])
    rec = store.read_day(d, "aa")[0]
    assert rec["t"] == "Yeni" and "te" not in rec


def test_texts_are_translated_sentence_by_sentence():
    sents = translate.sentences("R. T. Erdoğan Ankara'da konuştu. Prof. Dr. Yılmaz katıldı! Yeni dönem başladı.")
    assert len(sents) == 3
    assert sents[0] == "R. T. Erdoğan Ankara'da konuştu."
    assert sents[1].startswith("Prof. Dr. Yılmaz")


def test_a_text_cut_off_is_translated_only_as_far_as_it_goes():
    assert translate._cut_off("Bakanlıktan yapılan açıklamaya göre bölgede yeni ve…") == "Bakanlıktan yapılan açıklamaya göre bölgede yeni"


def test_a_day_is_complete_once_it_is_over_in_turkey():
    assert collect._day_complete(date(2026, 12, 14), datetime(2026, 12, 15, 2, 59, tzinfo=TRT)) is False
    assert collect._day_complete(date(2026, 12, 14), datetime(2026, 12, 15, 3, 0, tzinfo=TRT)) is True


def test_plan_revisits_the_last_week_and_reaches_back_to_the_oldest_gap(monkeypatch):
    monkeypatch.setattr(collect, "today_trt", lambda: date(2026, 12, 25))
    o = _outlet(sources=[{"type": "sitemap", "url": "https://www.aa.com.tr/tr/SiteMap/News"}])
    cov = {"aa": {f"2026-12-{d:02d}": {"status": "complete", "n": 40} for d in range(13, 25) if d != 15}}
    ranges = collect.plan([o], cov, catch_up_days=30)
    assert ranges["aa"][0] == date(2026, 12, 15)


def test_polling_skips_turns_it_does_not_need(archive, monkeypatch):
    store.append_run({"at": collect.iso_utc(collect.now_utc() - timedelta(minutes=10)), "mode": "poll"})
    assert collect.poll(min_gap=30) is None
