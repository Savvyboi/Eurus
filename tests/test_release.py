"""Tests for tools/quarterly_release.py."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def mod():
    spec = importlib.util.spec_from_file_location("quarterly_release", ROOT / "tools" / "quarterly_release.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_quarter_boundaries_and_previous_quarter(mod):
    assert mod.quarter_end("2026-Q4") == date(2026, 12, 31)
    assert mod.previous_quarter(date(2027, 1, 2)) == "2026-Q4"
    assert mod.previous_quarter(date(2027, 4, 1)) == "2027-Q1"


def test_check_complete_blocks_open_quarter_and_incomplete_archive(mod, tmp_path):
    assert mod.check_complete("2026-Q4", None, date(2026, 12, 31)) is not None
    assert mod.check_complete("2026-Q4", None, date(2027, 1, 1)) is None
    site = tmp_path / "_site"
    (site / "data").mkdir(parents=True)
    (site / "data" / "meta.json").write_text(json.dumps({"complete_through": "2026-12-30"}), encoding="utf-8")
    assert mod.check_complete("2026-Q4", site, date(2027, 1, 2)) is not None
    (site / "data" / "meta.json").write_text(json.dumps({"complete_through": "2026-12-31"}), encoding="utf-8")
    assert mod.check_complete("2026-Q4", site, date(2027, 1, 2)) is None


def test_assemble_copies_parquet_and_writes_checksums_and_notes(mod, tmp_path):
    root = tmp_path / "repo"
    art = root / "data" / "articles" / "2026" / "12" / "13"
    art.mkdir(parents=True)
    (art / "aa.jsonl").write_text('{"id":"aa:1","p":"2026-12-13T10:00:00+03:00"}\n', encoding="utf-8")
    for f in ("config/lexicon.yaml", "config/glossary.yaml", "docs/lexicon-audit.md"):
        p = root / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text((ROOT / f).read_text(encoding="utf-8"), encoding="utf-8")
    site = tmp_path / "_site"
    (site / "data" / "parquet").mkdir(parents=True)
    pq = site / "data" / "parquet" / "eurus-2026-12.parquet"
    pq.write_bytes(b"PAR1")
    out = tmp_path / "dist"
    mod.assemble("2026-Q4", out, site, "https://github.com/Savvyboi/Eurus", root=root)
    assert (out / "eurus-2026-12.parquet").exists()
    assert (out / "RELEASE.md").exists()
    sums = (out / "SHA256SUMS").read_text(encoding="utf-8")
    assert hashlib.sha256(b"PAR1").hexdigest() in sums
    assert "https://github.com/Savvyboi/Eurus/releases/tag/data-2026-Q4" in (out / "RELEASE.md").read_text(encoding="utf-8")
