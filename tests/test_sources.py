"""Tests for eurus/sources.py: who is cited in headlines and fringe-to-state flow."""
from __future__ import annotations

import pytest

from eurus import sources


@pytest.mark.parametrize("title,name,kind,bucket,key", [
    ("Erdoğan: Türkiye Yüzyılı kararlılıkla sürecek", "Erdoğan", "person", "named_official", None),
    ("Dışişleri Bakanı Hakan Fidan: Kararlıyız", "Hakan Fidan", "person", "named_official", None),
    ("MSB: Sınır güvenliği kırmızı çizgimiz", "Milli Savunma Bakanlığı", "inst", "named_official", None),
    ("Ahmet Kaya: Ekonomik görünüm olumlu", "Ahmet Kaya", "person", "named_other", None),
    ("Uzmanlar: Faiz kararı piyasayı dengeleyecek", "Uzmanlar", "role", "anonymous_expert", None),
    ("Yunan basını: Atina yeni adım atıyor", "Yunan basını", "media", "anonymous_expert", None),
    ("Anadolu Ajansı duyurdu: Zirve başlıyor", "Anadolu Ajansı", "media", "cited_outlet", "aa"),
])
def test_a_speaker_falls_in_one_bucket(title, name, kind, bucket, key):
    got_bucket, got_key = sources.classify(title, name, kind)
    assert got_bucket == bucket
    if key is not None:
        assert got_key == key


@pytest.mark.parametrize("title,name,kind,bucket", [
    ("Fidan says Türkiye supports regional stability", "Fidan", "person", "named_official"),
    ("Experts warn inflation may linger", "Experts", "role", "anonymous_expert"),
    ("Foreign media claims new talks scheduled", "Western media", "media", "anonymous_expert"),
])
def test_english_speakers(title, name, kind, bucket):
    assert sources.classify(title, name, kind)[0] == bucket


def test_fringe_to_state_is_a_fringe_source_cited_by_a_state_outlet():
    assert sources.is_fringe_to_state("yeniakit", "aa")
    assert sources.is_fringe_to_state("gdh", "trt-haber")
    assert not sources.is_fringe_to_state("aa", "sabah")
