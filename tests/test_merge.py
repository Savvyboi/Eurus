"""Tests for eurus/merge.py: three-way merge driver for JSONL, JSON state, and URL indexes."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from eurus.merge import merge_coverage, merge_index, merge_records, merge_runs, merge_seen

ROOT = Path(__file__).resolve().parent.parent


def rec(suffix: str, p: str = "2026-12-13T10:00:00+03:00", **extra) -> dict:
    return {"id": f"aa:{suffix}", "u": f"https://www.aa.com.tr/tr/{suffix}", "p": p, "t": f"Title {suffix}", "via": "page", **extra}


def jsonl(*records: dict) -> str:
    return "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in records)


def test_merge_records_prefers_page_and_fills_translations():
    base = jsonl(rec("1", via="feed"))
    ours = jsonl(rec("1", via="feed", te="Title 1"))
    theirs = jsonl(rec("1", via="page", d="Lead"), rec("2"))
    out = [json.loads(x) for x in merge_records(base, ours, theirs).splitlines()]
    assert [r["id"] for r in out] == ["aa:1", "aa:2"]
    assert out[0]["via"] == "page" and out[0]["te"] == "Title 1" and out[0]["d"] == "Lead"


def test_merge_coverage_seen_runs_and_urls():
    cov = merge_coverage(
        {"aa": {"2026-12-13": {"status": "partial", "n": 1, "at": "1"}}},
        {"aa": {"2026-12-13": {"status": "feed", "n": 2, "at": "2"}}},
        {"aa": {"2026-12-13": {"status": "complete", "n": 2, "at": "3"}}, "sabah": {"2026-12-13": {"status": "complete", "n": 5, "at": "3"}}},
    )
    assert cov["aa"]["2026-12-13"]["status"] == "complete" and "sabah" in cov
    seen = merge_seen({"aa": {"u1": "2026-12-13"}}, {"aa": {"u1": "2026-12-14"}}, {"aa": {"u2": "2026-12-15"}})
    assert seen["aa"] == {"u1": "2026-12-14", "u2": "2026-12-15"}
    runs = merge_runs([], [{"at": "1", "mode": "poll"}], [{"at": "2", "mode": "nightly"}])
    assert len(runs) == 2
    urls = merge_index("k1 2026-12-13\n", "k1 2026-12-13\nk2 2026-12-13\n", "k1 2026-12-13\nk3 2026-12-13\n")
    assert sorted(urls.splitlines()) == ["k1 2026-12-13", "k2 2026-12-13", "k3 2026-12-13"]


def test_git_rebase_runs_the_eurus_merge_driver(tmp_path):
    if not shutil.which("git"):
        pytest.skip("git is not installed")
    day = tmp_path / "data" / "articles" / "2026" / "12" / "13" / "aa.jsonl"
    cov = tmp_path / "data" / "state" / "coverage.json"
    index = tmp_path / "data" / "state" / "urls" / "aa.txt"

    def git(*args):
        env = {**os.environ, "PYTHONPATH": str(ROOT),
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org"}
        return subprocess.run(["git", *args], cwd=tmp_path, env=env, capture_output=True, text=True, check=True).stdout

    def write(recs, cov_data, urls):
        day.parent.mkdir(parents=True, exist_ok=True)
        cov.parent.mkdir(parents=True, exist_ok=True)
        index.parent.mkdir(parents=True, exist_ok=True)
        day.write_text(jsonl(*recs), encoding="utf-8", newline="\n")
        cov.write_text(json.dumps(cov_data), encoding="utf-8", newline="\n")
        index.write_text("".join(f"{k} 2026-12-13\n" for k in urls), encoding="utf-8", newline="\n")

    git("init", "-q", "-b", "main")
    git("config", "core.autocrlf", "false")
    git("config", "merge.eurus.driver", f'"{Path(sys.executable).as_posix()}" -m eurus merge %O %A %B %P')
    (tmp_path / ".gitattributes").write_text((ROOT / ".gitattributes").read_text(encoding="utf-8"), encoding="utf-8")
    write([rec("a")], {"aa": {"2026-12-13": {"n": 1, "status": "feed", "at": "1"}}}, ["ka"])
    git("add", "-A")
    git("commit", "-qm", "base")
    git("checkout", "-qb", "poll")
    write([rec("a"), rec("b", "2026-12-13T11:00:00+03:00")], {"aa": {"2026-12-13": {"n": 2, "status": "feed", "at": "2"}}},
          ["ka", "kb"])
    git("commit", "-qam", "poll")
    git("checkout", "-q", "main")
    write([rec("a", te="translated"), rec("c", "2026-12-13T12:00:00+03:00")],
          {"aa": {"2026-12-13": {"n": 2, "status": "feed", "at": "3"}}}, ["ka", "kc"])
    git("commit", "-qam", "nightly")
    git("rebase", "-q", "poll")

    merged = [json.loads(line) for line in day.read_text(encoding="utf-8").splitlines()]
    assert [r["u"] for r in merged] == [rec("a")["u"], rec("b")["u"], rec("c")["u"]] and merged[0]["te"] == "translated"
    assert json.loads(cov.read_text(encoding="utf-8"))["aa"]["2026-12-13"]["n"] == 2
    assert sorted(index.read_text(encoding="utf-8").split()) == sorted(["ka", "kb", "kc"] + ["2026-12-13"] * 3)
    assert not git("status", "--porcelain")


def test_headline_rewrites_seen_by_either_side_are_kept():
    base = {"id": "aa:1", "u": "https://www.aa.com.tr/tr/1", "p": "2026-12-13T10:00:00+03:00", "t": "A", "via": "page", "r": "2026-12-13T08:00:00Z"}
    a = {**base, "ls": {"rss": ""}, "rv": [{"at": "2026-12-13T12:00:00Z", "via": "rss", "t": "B"}]}
    b = {**base, "ls": {"sitemap": "A!"}, "rv": [{"at": "2026-12-13T11:00:00Z", "via": "sitemap", "t": "C"}]}
    line = lambda r: json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n"
    (out,) = [json.loads(x) for x in merge_records(line(base), line(a), line(b)).splitlines()]
    assert [e["t"] for e in out["rv"]] == ["C", "B"] and out["ls"] == {"rss": "", "sitemap": "A!"}
