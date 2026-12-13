"""Tests for tools/benchmark_mt.py."""
from __future__ import annotations

import importlib.util
from datetime import date, timedelta
from pathlib import Path

import pytest

from eurus import store

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def mod():
    spec = importlib.util.spec_from_file_location("benchmark_mt", ROOT / "tools" / "benchmark_mt.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_the_sample_is_even_across_outlet_groups_and_a_third_short(archive, mod):
    d = date(2026, 12, 13)
    outlets = {"state": "aa", "official": "tccb", "mass": "sabah", "hardline": "yeniakit"}
    for grp, oid in outlets.items():
        recs = []
        for i in range(6):
            title = "Kısa başlık deneme" if i < 2 else "Uzun cümlelerden oluşan çok daha ayrıntılı bir gündem haberi"
            recs.append({"id": f"{oid}:{i}", "u": f"https://{oid}.tr/{i}", "p": f"{d:%Y-%m-%d}T10:{i:02d}:00+03:00", "t": title})
        store.write_day(d, oid, recs)
    got = mod.sample(n=12, days=5, seed=1, until=d + timedelta(days=1))
    assert len(got) == 12
    for grp in outlets:
        g_rows = [r for r in got if r["group"] == grp]
        assert len(g_rows) == 3
        assert sum(len(r["t"].split()) <= mod.SHORT for r in g_rows) == 1
