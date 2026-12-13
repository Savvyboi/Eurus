"""Tests for eurus/divergence.py: domestic vs foreign-facing weekly comparison."""
from __future__ import annotations

import math

from eurus import divergence


def test_js_distance_bounds_and_symmetry():
    p = {"a": 10, "b": 10}
    q = {"a": 10, "b": 10}
    assert divergence.js_distance(p, q) == 0.0
    assert divergence.js_distance({"a": 10}, {"b": 10}) == 1.0
    assert divergence.js_distance(p, {"a": 5, "b": 15}) == divergence.js_distance({"a": 5, "b": 15}, p)
    assert divergence.js_distance({}, p) is None


def test_week_divergence_picks_gaps_and_excludes_incomplete_outlets():
    sums = [{
        "totals": {"aa": 40, "aa-en": 40, "sabah": 10},
        "nar": {"blue-homeland": {"aa": 20, "aa-en": 0}, "greece": {"aa": 10, "aa-en": 12}},
        "countries": {"GR": {"aa": 18, "aa-en": 2}},
    }]
    audience = {"aa": "domestic", "sabah": "domestic", "aa-en": "foreign"}
    res = divergence.week(sums, audience, {"aa", "aa-en"}, {"blue-homeland"}, {"greece"})
    assert res["outlets"] == {"domestic": ["aa"], "foreign": ["aa-en"]}
    assert res["left_out"] == ["sabah"]
    assert any(g["id"] == "blue-homeland" for g in res["gaps"]["domestic"])
    assert any(g["id"] == "GR" for g in res["gaps"]["domestic"])
