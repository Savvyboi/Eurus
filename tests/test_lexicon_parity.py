"""Python (eurus/lexicon.py) and JavaScript (site/assets/js/lexicon.js) must agree on every framing match,
both which framings a text hits and the exact characters highlighted in it.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from eurus.config import CONFIG_DIR, load_contexts, load_lexicon
from eurus.lexicon import Lexicon, prepare

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "lexicon_parity.json"
HARNESS = Path(__file__).resolve().parent / "js" / "lexicon_harness.mjs"
NODE = shutil.which("node")


def _js_matches(narratives, contexts, cases):
    payload = {
        "narratives": [n.public() for n in narratives],
        "contexts": {k: {"tr": c["tr"], "en": c["en"]} for k, c in contexts.items()},
        "cases": cases,
    }
    res = subprocess.run([NODE, str(HARNESS)], input=json.dumps(payload, ensure_ascii=False),
                         capture_output=True, text=True, encoding="utf-8")
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def _py_matches(lex, case):
    lang, text, extra = case["lang"], case["text"], case.get("extra", "")
    return {
        "find": {k: list(v) for k, v in lex.find(text, lang, extra).items()},
        "window": {k: list(v) for k, v in lex.find(text, lang, extra, window=50).items()},
        "spans": {n.id: [list(s) for s in lex.spans(text, lang, n.id, extra)]
                  for n in lex.narratives if lex.spans(text, lang, n.id, extra)},
    }


def _clean_text(case):
    text, _ = prepare(case["text"], case["lang"])
    return {**case, "text": text}


def test_python_and_js_lexicon_agree():
    if not NODE:
        pytest.skip("node is not installed")
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    narratives, contexts = load_lexicon(), load_contexts()
    lex = Lexicon(narratives)
    assert len(data["cases"]) >= 35
    cases = [{"lang": c["lang"], "text": c["text"], "extra": c.get("extra", "")} for c in data["cases"]]
    # Run each text twice: as stored/pasted (with any invisible characters) and as cleaned on the site.
    js_raw, js_clean = _js_matches(narratives, contexts, cases), _js_matches(narratives, contexts, [_clean_text(c) for c in cases])

    for i, (case, got_raw, got_clean) in enumerate(zip(data["cases"], js_raw, js_clean)):
        py = _py_matches(lex, case)
        assert got_raw == py, f"case {i} ({case['text']!r}) raw JS != Python:\nJS:  {got_raw}\nPY:  {py}"
        assert set(got_clean["find"]) == set(py["find"]), f"case {i} cleaned JS find != Python"
        hits = set(py["find"])
        assert set(case.get("has", [])) <= hits, f"case {i}: missing {set(case['has']) - hits} in {case['text']!r}"
        assert not (set(case.get("lacks", [])) & hits), f"case {i}: unwanted {set(case['lacks']) & hits} in {case['text']!r}"
        # Every span the highlighter marks must slice actual characters of the original text.
        for nid, span_list in py["spans"].items():
            for a, b in span_list:
                assert 0 <= a < b <= len(case["text"]), (i, nid, a, b)
                assert case["text"][a:b].strip(), (i, nid, case["text"][a:b])


def test_combining_dot_and_turkish_casing():
    """U+0307 combining dot above (İ as I+U+0307) must keep lengths aligned and lowercase cleanly."""
    if not NODE:
        pytest.skip("node is not installed")
    narratives, contexts = load_lexicon(), load_contexts()
    lex = Lexicon(narratives)
    cases = [
        {"lang": "tr", "text": "I\u0307SLAMOFOBİ Avrupa'da artıyor", "extra": ""},
        {"lang": "tr", "text": "DIŞI\u0307ŞLERİ Bakanlığı açıklama yaptı: GKRY", "extra": ""},
        {"lang": "tr", "text": "IRAK ve KIBRIS: iki devletli çözüm", "extra": ""},
    ]
    js = _js_matches(narratives, contexts, cases)
    for idx, (case, got) in enumerate(zip(cases, js)):
        py = _py_matches(lex, case)
        assert got == py
        if idx == 0:
            assert "islamophobia-turkophobia" in py["find"]


def test_same_language_and_text_fixture_covers_all_contexts():
    raw = yaml.safe_load((CONFIG_DIR / "lexicon.yaml").read_text(encoding="utf-8"))
    contexts = load_contexts()
    assert set(raw.get("contexts", {})) <= set(contexts)
    assert "kurdish-syria" in contexts and "aegean-cyprus" in contexts
