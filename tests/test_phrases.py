"""Tests for eurus/phrases.py: synchronized phrasing across outlets."""
from __future__ import annotations

from collections import Counter

from eurus import phrases


def test_rare_shared_phrase_across_four_outlets_is_flagged():
    bg = Counter()
    recs = []
    for i, outlet in enumerate(("aa", "sabah", "ahaber", "yenisafak")):
        recs.append({
            "id": f"{outlet}:1", "o": outlet, "u": f"https://{outlet}.tr/1",
            "p": f"2026-12-13T1{i}:00:00+03:00",
            "t": "Bölgesel istikrar ve ortak güvenlik mimarisi güçleniyor",
        })
    found = phrases.clusters(recs, bg)
    assert len(found) >= 1
    assert found[0]["outlets"] >= 4


def test_common_background_phrases_and_wire_tags_do_not_create_false_clusters():
    recs_day = [{"o": o, "t": "Ankara'da kabine toplantısı bugün yapılacak"} for o in ("aa", "sabah", "ahaber")]
    bg = phrases.background([phrases.common(recs_day)] * 2)
    recs = [{"id": f"{o}:1", "o": o, "p": "2026-12-13T10:00:00+03:00",
             "t": "Ankara'da kabine toplantısı bugün yapılacak"} for o in ("aa", "sabah", "ahaber", "star")]
    assert phrases.clusters(recs, bg) == []
