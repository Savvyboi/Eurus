"""Live checks against configured outlets (skipped unless EURUS_LIVE=1)."""
from __future__ import annotations

import os

import pytest

from eurus import check

pytestmark = pytest.mark.live
if os.environ.get("EURUS_LIVE") != "1":
    pytest.skip("set EURUS_LIVE=1 to run live outlet checks", allow_module_level=True)


def test_all_enabled_outlets_discover_articles():
    res = check.check()
    bad = [oid for oid, info in res.items() if not info.get("ok")]
    assert not bad, bad
