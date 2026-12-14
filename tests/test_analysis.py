"""Tests for eurus/analysis.py: voices, countries, stories, country-framing."""
from __future__ import annotations

import pytest

from eurus import analysis


@pytest.mark.parametrize("title,lang,expected", [
    ("Erdoğan: Türkiye Yüzyılı kararlılıkla sürecek", "tr", ("Erdoğan", "person", "quotes", "Cumhurbaşkanı Erdoğan")),
    ("Bakan Fidan açıkladı: Ege'de haklarımızı koruyacağız", "tr", ("Fidan", "person", "says")),
    ("Erdoğan'dan Yunanistan'a tepki", "tr", ("Erdoğan", "person", "judges")),
    ("MSB uyardı: Sınır güvenliği kırmızı çizgimiz", "tr", ("Milli Savunma Bakanlığı", "inst", "warns")),
    ("Türkiye'den Yunanistan'a tepki", "tr", ("Türkiye", "inst", "judges")),
    ("Meteoroloji'den kuvvetli yağış uyarısı", "tr", ("Meteoroloji", "inst", "warns")),
    ("Fidan says Türkiye ready to defend Aegean rights", "en", ("Fidan", "person", "says")),
    ("Maritime security talks continue — İbrahim Kalın", "en", ("Kalın", "person", "quotes")),
    ("Fox News: New sanctions package weighed in Washington", "en", ("Fox News", "media", "quotes")),
])
def test_voices_found_in_headlines(title, lang, expected):
    v = analysis.voice(title, lang)
    assert v is not None, (title, lang)
    name, kind, _verb, verb_kind = v
    assert analysis.voice_key(name, kind).lower() == expected[0].lower() or expected[0].lower() in name.lower()
    assert kind == expected[1] and verb_kind == expected[2]


@pytest.mark.parametrize("title,lang", [
    ("Son dakika: İstanbul'da trafik yoğunluğu artıyor", "tr"),
    ("SON DAKİKA HABERİ: Bölgede hareketlilik sürüyor", "tr"),
    ("No: 244, 14 Aralık 2026, Basın Açıklaması", "tr"),
    ("Video: Anadolu'da bahar görüntüleri", "tr"),
    ("Araştırma: Gazze'de gazeteciler zor durumda", "tr"),
    ("Breaking: Heavy rain hits western coast", "en"),
    ("Morning Briefing: Global markets open mixed", "en"),
    ("Economy opens strong - Latest News", "en"),
    ("No: 244, 14 December 2026, Press Release", "en"),
])
def test_headlines_without_a_speaker(title, lang):
    assert analysis.voice(title, lang) is None


def test_country_voice_is_institution():
    v = analysis.voice("Australia warns citizens against travel", "en")
    assert v is not None and v[1] == "inst" and v[3] == "warns"


def test_one_speaker_however_named():
    assert analysis.voice_key("Hakan Fidan", "person") == analysis.voice_key("Bakan Hakan Fidan", "person") == "fidan"
    assert analysis.voice_key("Recep Tayyip Erdoğan", "person") == "erdoğan"


def test_countries_in_every_form_and_case_rules():
    gaz = analysis.gazetteer()
    assert {"GR", "CY", "IQ", "IR"} <= gaz.find("Yunanistan ve Kıbrıs gündemiyle Irak ile İran sınırında görüşme", "tr")
    assert "US" in gaz.find("ABD ve Washington yönetiminden yeni karar", "tr")
    assert "US" not in gaz.find("abd küçük harfle geçerse sayılmaz", "tr")
    assert {"GR", "SY", "IL"} <= gaz.find("Greece, Syria and Israel discussed in Ankara", "en")
    assert "CU" not in gaz.find("Türk Hava Kuvvetleri, Türk Hava Yolları ve Hava Durumu", "tr")
    assert "SD" in gaz.find("Sudan'da barış görüşmeleri sürdü", "tr")
    assert "SD" not in gaz.find("Su kesintisi devam ediyor", "tr")
    assert "CM" not in gaz.find("Kamerada patlama anı kaydedildi", "tr")
    assert "IL" in gaz.find("İsrailin yeni başbakanı açıklandı", "tr")


def test_stories_group_the_same_event_across_languages_and_keep_others_apart():
    recs = [
        {"id": "aa:1", "o": "aa", "p": "2026-12-13T10:00:00+03:00",
         "t": "Türkiye ve Irak su anlaşması imzaladı", "te": "Türkiye and Iraq sign historic water cooperation agreement in Baghdad"},
        {"id": "aa-en:1", "o": "aa-en", "p": "2026-12-13T10:15:00+03:00",
         "t": "Türkiye and Iraq sign historic water cooperation agreement in Baghdad"},
        {"id": "sabah:1", "o": "sabah", "p": "2026-12-13T11:00:00+03:00",
         "t": "İstanbul'da kültür sanat festivali kapılarını açtı", "te": "Culture and arts festival opens its doors in Istanbul"},
    ]
    groups = analysis.stories(recs, ["tr", "en", "tr"])
    assert any({0, 1} <= set(g) and 2 not in g for g in groups), groups


def test_country_framing_lift_needs_enough_articles():
    sums = [{"totals": {"aa": 20}, "nar": {"blue-homeland": {"aa": 5}}, "countries": {"GR": {"aa": 2}},
             "cf": {"GR": {"blue-homeland": 2}}}]
    res = analysis.country_framing(sums, [], {"blue-homeland"})
    assert res["cells"]["GR"]["blue-homeland"][1] is None
