"""Tests for eurus/discover.py: sitemaps, feeds, listings, Wayback Machine, and filtering."""
from __future__ import annotations

import re
from datetime import date

from eurus import config, discover


def test_sitemap_index_orders_children_and_filters_window(fake):
    idx = """<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
    <sitemap><loc>https://ex.tr/sitemaps/news-2026-12.xml</loc><lastmod>2026-12-20T00:00:00+03:00</lastmod></sitemap>
    <sitemap><loc>https://ex.tr/sitemaps/news-2026-11.xml</loc><lastmod>2026-11-30T00:00:00+03:00</lastmod></sitemap>
    </sitemapindex>"""
    child = """<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
    <url><loc>https://ex.tr/1</loc><lastmod>2026-12-15T12:00:00+03:00</lastmod></url>
    <url><loc>https://ex.tr/2</loc><lastmod>2026-11-10T12:00:00+03:00</lastmod></url>
    </urlset>"""
    f = fake({"https://ex.tr/idx.xml": idx, "https://ex.tr/sitemaps/news-2026-12.xml": child})
    src = {"type": "sitemap_index", "url": "https://ex.tr/idx.xml", "child": r"news-{y}-\d{2}\.xml$", "order": "desc"}
    cands = discover.source_sitemap_index(f, src, date(2026, 12, 13), date(2026, 12, 16))
    assert [c.url for c in cands] == ["https://ex.tr/1"]


def test_html_list_and_rss_merge_feeds(fake):
    o = next(x for x in config.load_outlets() if x.id == "tccb")
    html = '<dt class="date">13.12.2026</dt><dd><a href="/haberler/1/2/ornek">Zirve açıklaması</a></dd>'
    f = fake({"https://www.tccb.gov.tr/haberler/": html})
    cands, errs = discover.discover(f, o, date(2026, 12, 13), date(2026, 12, 14), feeds_only=True)
    assert not errs and len(cands) == 1
    assert cands[0].url == "https://www.tccb.gov.tr/haberler/1/2/ornek"
    assert cands[0].title == "Zirve açıklaması"


def test_wayback_cdx_parses_first_captures(fake):
    cdx_rows = [
        ["original", "timestamp"],
        ["http://www.aa.com.tr:80/tr/1?utm=x", "20261214120000"],
        ["https://www.aa.com.tr/tr/1", "20261215120000"],
    ]
    f = fake({re.compile(r"web\.archive\.org/cdx"): cdx_rows})
    src = {"type": "wayback", "prefix": "https://www.aa.com.tr/tr/"}
    cands = discover.source_wayback(f, src, date(2026, 12, 13), date(2026, 12, 16))
    assert len(cands) == 1 and cands[0].url == "https://www.aa.com.tr/tr/1" and cands[0].capture == "20261214120000"
