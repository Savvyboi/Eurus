"""Tests for eurus/budget.py and tools/export_quarter.py."""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import pytest

from eurus import budget

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def export_quarter():
    spec = importlib.util.spec_from_file_location("export_quarter", ROOT / "tools" / "export_quarter.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_small_site_passes_and_says_how_many_months_still_fit(tmp_path):
    (tmp_path / "data" / "search" / "2026-12").mkdir(parents=True)
    (tmp_path / "data" / "search" / "2026-12" / "p00.json").write_bytes(b"x" * 2_000_000)
    (tmp_path / "index.html").write_text("ok", encoding="utf-8")
    table, verdict = budget.report(tmp_path)
    assert verdict == "ok" and "more months fit" in table


def test_a_site_near_the_limit_warns_and_one_over_it_fails(tmp_path, capsys):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "big.bin").write_bytes(b"a" * 800_000)
    assert budget.main(str(tmp_path), warn_mb=0.7, fail_mb=0.92) == 0
    assert "::warning::" in capsys.readouterr().out
    (tmp_path / "data" / "bigger.bin").write_bytes(b"b" * 200_000)
    assert budget.main(str(tmp_path), warn_mb=0.7, fail_mb=0.92) == 1
    assert "::error::" in capsys.readouterr().out


def test_the_table_goes_to_the_run_summary_on_github(tmp_path, monkeypatch):
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "index.html").write_text("hi", encoding="utf-8")
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert budget.main(str(tmp_path / "site")) == 0
    assert "### Site size" in summary.read_text(encoding="utf-8")


def test_a_quarter_is_packed_with_checksums_and_the_same_files_give_the_same_archive(tmp_path, export_quarter):
    root = tmp_path / "repo"
    art = root / "data" / "articles" / "2026" / "12" / "13"
    art.mkdir(parents=True)
    (art / "aa.jsonl").write_text('{"id":"aa:1"}\n', encoding="utf-8")
    out1, out2 = tmp_path / "o1", tmp_path / "o2"
    export_quarter.export("2026-Q4", out1, root=root)
    export_quarter.export("2026-Q4", out2, root=root)
    a1 = out1 / "eurus-articles-2026-Q4.tar.gz"
    a2 = out2 / "eurus-articles-2026-Q4.tar.gz"
    assert a1.exists() and a1.read_bytes() == a2.read_bytes()
    sums = (out1 / "eurus-articles-2026-Q4.SHA256SUMS").read_text(encoding="utf-8")
    assert hashlib.sha256(a1.read_bytes()).hexdigest() in sums
