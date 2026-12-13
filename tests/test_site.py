"""Tests of the built Eurus website: browser JS modules (run in Node) and build outputs."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from eurus import build as buildmod
from eurus import config, feeds, store
from eurus.util import TRT

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
SEARCH_JS = Path(__file__).resolve().parent / "js" / "search_harness.mjs"
CITE_JS = Path(__file__).resolve().parent / "js" / "cite_harness.mjs"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="node is not installed")


def _run_node(script: Path, *args) -> list[dict]:
    res = subprocess.run([NODE, str(script), *(str(a) for a in args)], capture_output=True, text=True,
                         encoding="utf-8", check=True)
    return json.loads(res.stdout)


def _rec(outlet: str, idx: int, day: date, title: str, *, lead: str = "", title_en: str = "",
         lead_en: str = "", framings: list[str] | None = None, kb: dict | None = None,
         kbe: dict | None = None, author: str = "", headline_only: bool = False, archive_capture: str = "") -> dict:
    ts = f"{day.isoformat()}T{9 + (idx % 10):02d}:{idx % 60:02d}:00+03:00"
    r = {
        "id": f"{outlet}:{day.strftime('%Y%m%d')}-{idx}",
        "u": f"https://{outlet}.example.tr/{day.strftime('%Y/%m/%d')}/a-{idx}.html",
        "o": outlet, "p": ts, "t": title, "via": "feed" if headline_only else "page",
        "k": framings or [],
    }
    if lead:
        r["d"] = lead
    if title_en:
        r["te"] = title_en
    if lead_en:
        r["de"] = lead_en
    if kb:
        r["kb"] = kb
    if kbe:
        r["kbe"] = kbe
    if author:
        r["a"] = author
    if archive_capture:
        r["ar"] = archive_capture
    return r


@pytest.fixture(scope="module")
def built_site(tmp_path_factory):
    """Build an archive covering 2026-12-13..2026-12-22 (complete_through 2026-12-20, full Mon-Sun W51)."""
    tmp = tmp_path_factory.mktemp("site")
    orig_art, orig_state, orig_cache = store.ART_DIR, store.STATE_DIR, buildmod.CACHE
    store.ART_DIR = tmp / "data" / "articles"
    store.STATE_DIR = tmp / "data" / "state"
    buildmod.CACHE = tmp / "cache"
    try:
        cov = {"aa": {}, "aa-en": {}, "sabah": {}, "trtworld": {}}
        start = date(2026, 12, 13)
        for offset in range(10):  # 2026-12-13 .. 2026-12-22
            d = start + timedelta(days=offset)
            dkey = d.isoformat()
            status = "partial" if offset >= 8 else "complete"  # 2026-12-20 is complete_through
            aa_recs = [
                _rec("aa", 1, d, "Dışişleri'nden Yunanistan'ın Ege provokasyonuna sert tepki",
                     title_en="Strong reaction from MFA to Greece's Aegean provocation",
                     lead="Mavi Vatan sınırları korundu", lead_en="Blue Homeland borders were protected",
                     framings=["provocation", "blue-homeland", "greece"], archive_capture=f"{d:%Y%m%d}093000" if offset == 0 else ""),
                _rec("aa", 2, d, "AK Parti ve Erdoğan'dan İran ile Irak ticaretine vurgu",
                     title_en="Emphasis on Iran and Iraq trade from White Party and Erdogan",
                     framings=["erdogan", "iran", "iraq"]),
                _rec("aa", 3, d, "KIBRIS konusunda yeni diplomatik görüşme yapıldı",
                     title_en="New diplomatic meeting held regarding Cyprus",
                     kb={"cyprus-framing": "GKRY ve Rum yönetiminin iki devletli çözüm karşıtı adımları barışı zedeliyor"},
                     kbe={"cyprus-framing": "Unilateral steps by Greek Cypriot administration harm Cyprus peace"},
                     author="Bülent İbrişim" if offset == 0 else ""),
                _rec("aa", 4, d, "Hava durumu tahmini açıklandı",
                     title_en="Weather forecast announced", headline_only=True),
            ]
            if offset == 0:
                aa_recs.append(_rec("aa", 99, d, "Otomatik piyasa bülteni verisi", title_en="Automated market bulletin data",
                                    author="Otomatik Sistem Botu", archive_capture=f"{d:%Y%m%d}093000"))
            aa_en_recs = [
                _rec("aa-en", 1, d, "Türkiye defends Blue Homeland and Iran transit talks",
                     framings=["blue-homeland", "iran"]),
                _rec("aa-en", 2, d, "Greek Cypriot administration stalls Cyprus maritime talks",
                     framings=["cyprus-framing", "cyprus", "greece"]),
            ]
            store.write_day(d, "aa", aa_recs)
            store.write_day(d, "aa-en", aa_en_recs)
            cov["aa"][dkey] = {"status": status, "n": len(aa_recs)}
            cov["aa-en"][dkey] = {"status": status, "n": len(aa_en_recs)}
        store.save_coverage(cov)
        store.append_run({
            "at": "2026-12-21T03:00:00Z", "mode": "daily",
            "outlets": {"aa": {"range": ["2026-12-13", "2026-12-20"]}, "aa-en": {"range": ["2026-12-13", "2026-12-20"]}},
        })
        out = tmp / "_site"
        builder = buildmod.Builder(out)
        builder.omap["aa"].machine = re.compile(r"Otomatik Sistem Botu")
        builder.omachine["aa"] = builder.omap["aa"]
        builder.run()
        yield out
    finally:
        store.ART_DIR, store.STATE_DIR, buildmod.CACHE = orig_art, orig_state, orig_cache


@needs_node
def test_search_handles_turkish_and_english_stems_and_prefix_length(built_site):
    res = _run_node(SEARCH_JS, built_site, json.dumps([
        {"q": "provokasyon"},
        {"q": "iran"},
        {"q": "Irak"},
        {"q": "KIBRIS"},
        {"q": "pr*"},
    ]))
    assert res[0]["total"] == 10
    # Shared word across TR and EN ("İran" and "Iran") must match both languages!
    outlets_iran = {h["o"] for h in res[1]["hits"]}
    assert {"aa", "aa-en"} <= outlets_iran, res[1]
    assert res[2]["total"] == 10
    assert res[3]["total"] == 20  # KIBRIS matches Turkish KIBRIS + English Cyprus via SPELLINGS
    assert "error" in res[4]  # prefix needs >= 4 chars


@needs_node
def test_english_searches_find_either_spelling_and_corrected_translations(built_site):
    res = _run_node(SEARCH_JS, built_site, json.dumps([
        {"q": '"AK Party"'},
        {"q": "Erdogan"},
        {"q": "Cyprus"},
    ]))
    assert res[0]["total"] >= 10
    assert res[1]["total"] >= 10
    assert res[2]["total"] >= 10


@needs_node
def test_english_searches_cover_translated_leads_and_snippets_keep_their_translation(built_site):
    res = _run_node(SEARCH_JS, built_site, json.dumps([
        {"q": '"Blue Homeland"'},
        {"q": "KIBRIS", "narr": "cyprus-framing"},
    ]))
    assert res[0]["total"] >= 10
    assert res[1]["total"] >= 10
    assert any("Greek Cypriot administration" in " ".join((h.get("sne") or {}).values()) for h in res[1]["hits"])


@needs_node
def test_citations_have_unique_keys_and_the_records_fields(built_site):
    hits = _run_node(SEARCH_JS, built_site, json.dumps([{"q": "provokasyon"}]))[0]
    month_docs = [{"month": "2026-12", "i": i} for i in range(4)]
    cites = _run_node(CITE_JS, built_site, json.dumps(month_docs))
    keys = [c["key"] for c in cites]
    assert len(keys) == len(set(keys))
    assert all("eurus" in c["bib"].lower() or c["record"] for c in cites)


def test_every_page_is_assembled_from_the_partials(built_site):
    for page in built_site.glob("*.html"):
        text = page.read_text(encoding="utf-8")
        assert 'class="masthead"' in text and 'class="colophon"' in text, page.name
        assert "fonts.googleapis.com" in text or "eurus.css" in text, page.name


def test_analysis_counts_completed_days_only(built_site):
    c7 = json.loads((built_site / "data" / "analysis" / "countries" / "7.json").read_text(encoding="utf-8"))
    assert max(c7["days"]) == "2026-12-20"
    assert "east-med-balkans" in c7["regions"]
    assert "GR" in c7["countries"] and "CY" in c7["countries"]


def test_machine_written_items_are_searchable_but_never_counted(built_site):
    meta = json.loads((built_site / "data" / "meta.json").read_text(encoding="utf-8"))
    assert meta["complete_through"] == "2026-12-20"
    dg = json.loads((built_site / "data" / "days" / "2026-12-13.json").read_text(encoding="utf-8"))
    assert dg["totals"]["aa"] == 4  # 5 records on 12-13, 1 machine -> 4 counted
    if NODE:
        res = _run_node(SEARCH_JS, built_site, json.dumps([{"q": "Otomatik"}]))[0]
        assert res["total"] == 1 and res["hits"][0]["m"] == 1


def test_feeds_for_framings_outlets_countries_and_saved_searches(built_site):
    assert (built_site / "feeds" / "framing" / "blue-homeland.xml").exists()
    assert (built_site / "feeds" / "outlet" / "aa.xml").exists()
    assert (built_site / "feeds" / "country" / "GR.xml").exists()
    assert (built_site / "feeds" / "search" / "aegean-east-med.xml").exists()


def test_weekly_brief_covers_completed_weeks(built_site):
    idx = json.loads((built_site / "data" / "brief" / "index.json").read_text(encoding="utf-8"))
    assert len(idx) == 2 and idx[0]["from"] == "2026-12-14" and idx[0]["to"] == "2026-12-20"
    w = json.loads((built_site / "data" / "brief" / f"{idx[0]['week']}.json").read_text(encoding="utf-8"))
    assert "abroad" in w and "domestic" in w["abroad"]["n"]


def test_disarm_exports(built_site):
    nav = json.loads((built_site / "exports" / "disarm-layer-7d.json").read_text(encoding="utf-8"))
    stix = json.loads((built_site / "exports" / "weekly-stix.json").read_text(encoding="utf-8"))
    assert nav["domain"] == "DISARM" and nav["techniques"]
    assert stix["type"] == "bundle" and any(o["type"] == "report" for o in stix["objects"])


def test_feed_builder_lists_only_feeds_that_exist(built_site):
    man = json.loads((built_site / "data" / "feeds.json").read_text(encoding="utf-8"))
    paths = [f"feeds/{kind}/{key}.xml" for kind, items in man["feeds"].items() for key in items]
    assert all((built_site / p).exists() for p in paths)
    bundles = {b["id"]: b for b in man["bundles"]}
    assert bundles["all"]["n"] == len(paths)
    assert "east-med-balkans" in bundles
    for b in bundles.values():
        root = ET.parse(built_site / b["path"]).getroot()
        assert root.tag == "opml" and root.get("version") == "2.0" and root.find("head/dateCreated").text
        urls = [o.get("xmlUrl") for o in root.iter("outline") if o.get("xmlUrl")]
        assert len(urls) == b["n"] and set(urls) <= set(paths), b["id"]


def test_parquet_snapshots_hold_every_record(built_site):
    pq = pytest.importorskip("pyarrow.parquet")
    man = json.loads((built_site / "data" / "parquet" / "manifest.json").read_text(encoding="utf-8"))
    assert man["complete_through"] == "2026-12-20"
    (f,) = man["files"]
    assert f["file"] == "eurus-2026-12.parquet" and f["open"] is True
    path = built_site / "data" / "parquet" / f["file"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == f["sha256"]
    table = pq.read_table(path)
    assert table.num_rows == f["rows"] == 10 * 6 + 1
    assert table.column_names == [c["name"] for c in man["columns"]]
    rows = table.to_pylist()
    assert sum(r["machine"] for r in rows) == 1
    first_aa = next(r for r in rows if r["outlet"] == "aa" and r["day"].isoformat() == "2026-12-13" and not r["machine"])
    assert first_aa["published_at"].tzinfo is not None and str(first_aa["day"]) == first_aa["published_at"].astimezone(TRT).date().isoformat()
    assert first_aa["archive_capture"] == "20261213093000"


def test_the_query_labs_presets_run(built_site):
    duckdb = pytest.importorskip("duckdb")
    lab = (SITE / "assets" / "js" / "lab.js").read_text(encoding="utf-8")
    presets = re.findall(r'\["(\w+)", `(.*?)`\]', lab, re.S)
    assert len(presets) == 5
    man = json.loads((built_site / "data" / "parquet" / "manifest.json").read_text(encoding="utf-8"))
    files = ", ".join(f"'{(built_site / 'data' / 'parquet' / f['file']).as_posix()}'" for f in man["files"])
    con = duckdb.connect()
    con.sql(f"CREATE VIEW articles AS SELECT * FROM read_parquet([{files}])")
    con.sql(f"CREATE VIEW complete AS SELECT * FROM articles WHERE day <= DATE '{man['complete_through']}' AND NOT machine")
    assert con.sql("SELECT count(*) FROM complete").fetchone()[0] == 8 * 6
    for _, sql in presets:
        con.sql(sql).fetchall()


def test_the_query_lab_loads_duckdb_only_when_asked():
    for page in SITE.glob("*.html"):
        assert "@duckdb/duckdb-wasm" not in page.read_text(encoding="utf-8").lower(), page.name
    for js in (SITE / "assets" / "js").glob("*.js"):
        if js.name != "lab.js":
            assert "duckdb-wasm" not in js.read_text(encoding="utf-8").lower(), js.name
    lab = (SITE / "assets" / "js" / "lab.js").read_text(encoding="utf-8")
    assert not re.search(r"^import .*duckdb", lab, re.M | re.I) and "await import(DUCKDB)" in lab


@pytest.fixture(scope="module")
def strings():
    if not NODE:
        pytest.skip("node is not installed")
    url = (SITE / "assets" / "js" / "i18n.js").as_uri()
    script = ("globalThis.location = {search: ''};"
              f"const m = await import('{url}'); console.log(JSON.stringify(m.STRINGS));")
    res = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                         encoding="utf-8", check=True)
    return json.loads(res.stdout)


def test_turkish_and_greek_have_every_english_string(strings):
    en = set(strings["en"])
    for lang in ("tr", "el"):
        assert set(strings[lang]) == en, (lang, sorted(en ^ set(strings[lang]))[:20])
        for key, value in strings[lang].items():
            assert set(re.findall(r"\{\w+\}", value)) == set(re.findall(r"\{\w+\}", strings["en"][key])), (lang, key)


def test_every_string_the_pages_ask_for_exists(strings):
    used = set()
    for p in list(SITE.rglob("*.html")):
        text = p.read_text(encoding="utf-8")
        used |= set(re.findall(r'data-i18n="([^"]+)"', text))
        for pairs in re.findall(r'data-i18n-attr="([^"]+)"', text):
            used |= {pair.split(":", 1)[1].strip() for pair in pairs.split(";") if ":" in pair}
    for p in (SITE / "assets" / "js").glob("*.js"):
        used |= set(re.findall(r'\bt\("([a-z0-9_.]+)"', p.read_text(encoding="utf-8")))
    missing = sorted(k for k in used if k not in strings["en"])
    assert not missing, missing


def test_method_page_has_same_section_anchors_in_all_languages():
    html = (SITE / "method.html").read_text(encoding="utf-8")
    by_lang = {}
    for lang in ("en", "tr", "el"):
        m = re.search(rf'<article class="prose" data-lang="{lang}"[^>]*>(.*?)</article>', html, re.S)
        assert m, lang
        by_lang[lang] = re.findall(r'data-anchor="([^"]+)"', m.group(1))
    assert by_lang["tr"] == by_lang["en"] and by_lang["el"] == by_lang["en"]


@needs_node
@pytest.mark.parametrize("module", sorted(p.name for p in (SITE / "assets" / "js").glob("*.js")))
def test_javascript_modules_parse(module, tmp_path):
    copy = tmp_path / module.replace(".js", ".mjs")
    copy.write_text((SITE / "assets" / "js" / module).read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.run([NODE, "--check", str(copy)], check=True, capture_output=True)


@needs_node
def test_a_link_to_a_view_opens_it_with_only_the_filters_that_make_sense():
    url = (SITE / "assets" / "js" / "urlstate.js").as_uri()
    meta = {"start": "2026-12-13", "last": "2027-01-15", "outlets": [{"id": "aa"}, {"id": "sabah"}],
            "narratives": [{"id": "blue-homeland"}]}
    cases = ["?q=%C4%B0ran&from=2026-12-14&to=2026-12-20&o=aa&l=tr&k=blue-homeland&c=gr&order=old",
             "?from=2026-12-20&to=2026-12-14",
             "?from=2026-02-30&to=yesterday&o=bbc&l=de&k=nope&c=GRC&order=random",
             "?from=2025-12-31&to=2028-01-01", ""]
    script = (f"const m = await import('{url}');\nconst meta = {json.dumps(meta)};\n"
              f"console.log(JSON.stringify({json.dumps(cases)}.map((c) => m.archiveState(c, meta))));")
    out = json.loads(subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                                    encoding="utf-8", check=True).stdout)
    empty = {"q": "", "from": "", "to": "", "o": "", "l": "", "k": "", "c": "", "order": "new"}
    assert out[0] == {"q": "İran", "from": "2026-12-14", "to": "2026-12-20", "o": "aa", "l": "tr", "k": "blue-homeland",
                      "c": "GR", "order": "old"}
    assert out[1] == {**empty, "from": "2026-12-14", "to": "2026-12-20"}
    assert out[2] == empty and out[3] == empty and out[4] == empty


def test_the_today_page_says_what_the_day_held_without_javascript(built_site):
    html = (built_site / "index.html").read_text(encoding="utf-8")
    today = html[html.index('<div id="today">'):html.index("</main>")]
    assert "Consulting the archive" not in today
    assert "On Sunday 20 December 2026, Eurus collected 6 articles from 2 outlets." in today
    assert "<noscript>" in today and "narratives.html#" in today
    glance = today[today.index('<section class="glance"'):today.index("</section>")]
    assert "2026" in glance and "Not collected:" in glance
    head = html[:html.index("</head>")]
    assert "<title>Eurus — 20 Dec 2026: today in the Turkish state &amp; pro-gov press</title>" in head or "<title>Eurus — 20 Dec 2026" in head
    for tag in ('property="og:title"', 'property="og:description"', 'property="og:image"', 'name="twitter:card"',
                'name="description"'):
        assert head.count(tag) == 1, tag
    for page in built_site.glob("*.html"):
        text = page.read_text(encoding="utf-8")
        assert text.count('property="og:title"') == 1 and 'content="assets/img/og-card.png"' in text, page.name
    assert (built_site / "assets" / "img" / "og-card.png").stat().st_size > 10_000
