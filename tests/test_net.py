"""Tests for eurus/net.py: challenge detection, User-Agent, throttling, robots."""
from __future__ import annotations

from eurus import net


def test_response_detects_challenges_and_decodes_charset():
    r = net.Response(403, "https://x.tr/", b"<title>Just a moment...</title> cf-mitigated")
    assert r.challenged()
    big = net.Response(200, "https://x.tr/", b"a" * 30000 + b"captcha")
    assert not big.challenged()
    r429 = net.Response(429, "https://x.tr/", b"slow down")
    assert r429.slow_down()


def test_user_agent_and_host_health(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "Savvyboi/Eurus")
    assert "EurusMonitor/1.0" in net.user_agent() and "Savvyboi/Eurus" in net.user_agent()
    h = net._HostHealth(limit=2, pause=60.0)
    assert not h.down("ex.tr")
    h.failed("ex.tr")
    assert not h.down("ex.tr")
    h.failed("ex.tr")
    assert h.down("ex.tr")
    h.answered("ex.tr")
    assert not h.down("ex.tr")
