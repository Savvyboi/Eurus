"""Tests for DISARM technique mappings, Navigator layer and STIX 2.1 bundle."""
from __future__ import annotations

import json
import uuid
from datetime import date

from eurus import config, disarm


def test_every_disarm_technique_exists_and_is_used():
    cfg = config.load_disarm()
    used = {d["id"] for n in config.load_lexicon() for d in n.disarm}
    assert used == set(cfg["techniques"]), (used ^ set(cfg["techniques"]))
    for tid, info in cfg["techniques"].items():
        assert info["tactic"] in cfg["tactics"], tid


def test_navigator_and_stix_export():
    cfg = config.load_disarm()
    narrs = config.load_lexicon()
    sums = [{
        "totals": {"aa": 10},
        "nar": {"blue-homeland": {"aa": 4}, "external-mastermind": {"aa": 2}},
        "dis": {"T0003": {"aa": 6}, "T0004": {"aa": 4}},
    }]
    t = disarm.tally(sums, narrs)
    first, last = date(2026, 12, 14), date(2026, 12, 20)
    layer = disarm.navigator_layer(t, cfg, first, last, page="https://example.org/brief.html?w=2026-W51")
    assert layer["domain"] == "DISARM"
    assert {r["techniqueID"] for r in layer["techniques"]} == {"T0003", "T0004"}
    bundle = disarm.stix_bundle(t, cfg, "2026-W51", first, last, repo="https://github.com/Savvyboi/Eurus")
    assert bundle["type"] == "bundle"
    for obj in bundle["objects"]:
        if "id" in obj:
            kind, u = obj["id"].split("--", 1)
            uuid.UUID(u)
            assert kind in ("marking-definition", "identity", "attack-pattern", "report")
    report = next(o for o in bundle["objects"] if o["type"] == "report")
    assert report["x_eurus_articles"] == 10 and len(report["x_eurus_counts"]) == 2
