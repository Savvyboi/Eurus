"""Tests for GitHub Issue Forms (.github/ISSUE_TEMPLATE/*.yml)."""
from __future__ import annotations

from pathlib import Path

import yaml

FORMS = Path(__file__).resolve().parent.parent / ".github" / "ISSUE_TEMPLATE"


def _field_ids(name: str) -> list[str]:
    data = yaml.safe_load((FORMS / name).read_text(encoding="utf-8"))
    return [b["id"] for b in data["body"] if "id" in b]


def test_false_positive_form_keeps_the_field_ids_the_site_writes_to():
    ids = _field_ids("lexicon-false-positive.yml")
    assert set(["kind", "url", "outlet", "framing", "excerpt", "reason", "suggestion"]) <= set(ids)


def test_glossary_form_keeps_its_field_ids():
    ids = _field_ids("glossary-override.yml")
    assert set(["turkish", "machine", "suggested", "url", "context"]) <= set(ids)
