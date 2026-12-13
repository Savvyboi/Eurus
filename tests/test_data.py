"""Integrity checks on data/ when articles exist in the archive."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from eurus import config, store

if not (store.ART_DIR.exists() and any(store.ART_DIR.rglob("*.jsonl"))):
    pytest.skip("no archive in data/articles yet", allow_module_level=True)


def test_stored_records_have_required_fields_and_valid_dates():
    outlets = {o.id for o in config.load_outlets(include_disabled=True)}
    for p in store.ART_DIR.rglob("*.jsonl"):
        assert p.stem in outlets, p
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            assert {"id", "u", "p", "t"} <= set(r), p
            datetime.fromisoformat(r["p"])
