"""Unit and integration tests for Eurus."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from eurus import build as buildmod
from eurus import config, discover, extract, glossary, lexicon, net, store, textproc, util
from eurus.util import TRT

SITE = Path(__file__).resolve().parent.parent / "site"
NODE = shutil.which("node")


@pytest.mark.parametrize("raw,expected", [
    ("2026-12-13T10:15:00+03:00", "2026-12-13T10:15:00+03:00"),
    ("2026-12-13T07:15:00Z", "2026-12-13T10:15:00+03:00"),
    ("Sun, 13 Dec 2026 07:15:00 GMT", "2026-12-13T10:15:00+03:00"),
    ("13.12.2026 14:30", "2026-12-13T14:30:00+03:00"),
    ("2026-12-13", "2026-12-13T00:00:00+03:00"),
])
def test_parse_dt(raw, expected):
    assert util.iso_trt(util.parse_dt(raw)) == expected


def test_canonical_url():
    a = util.canonical_url("https://www.aa.com.tr/tr/gundem/haber/123?utm_source=x&fbclid=y#top")
    b = util.canonical_url("https://www.aa.com.tr/tr/gundem/haber/123")
    assert a == "https://www.aa.com.tr/tr/gundem/haber/123"
    assert a == b
    assert util.short_hash(a) == util.short_hash(b)


def test_prefix_exact_and_phrase_patterns():
    pat_prefix = re.compile(lexicon.pattern_regex("terör*", "tr"))
    assert pat_prefix.search(lexicon.lex_normalize("Teröristlerin sığınağı imha edildi", "tr"))
    pat_exact = re.compile(lexicon.pattern_regex("ırak", "tr"))
    assert pat_exact.search(lexicon.lex_normalize("IRAK sınırında hareketlilik", "tr"))
    assert not pat_exact.search(lexicon.lex_normalize("Iraklı yetkililer", "tr"))
    pat_dot_i = re.compile(lexicon.pattern_regex("dışişleri", "tr"))
    assert pat_dot_i.search(lexicon.lex_normalize("DIŞİŞLERİ Bakanlığı duyurdu", "tr"))


def test_lexicon_file_compiles_and_tags():
    lex = lexicon.Lexicon(config.load_lexicon())
    hits = lex.find("Dış güçler Mavi Vatan'daki hamlelerimizi bozamaz", "tr")
    assert "external-powers" in hits and "blue-homeland" in hits
    hits_en = lex.find("Greek Cypriot administration rejects two-state solution", "en")
    assert "cyprus-framing" in hits_en
    # Regression checks for false positives fixed after live archive sweep
    assert "turkic-neo-ottoman" not in lex.find("Eczacıbaşı'nın rakibi Turan Tovuz oldu", "tr")
    assert "turkic-neo-ottoman" in lex.find("Turan Birliği hedefiyle yeni dönem", "tr")
    assert "feto-parallel" not in lex.find("Sanayi bölgesine yeni iltisak hattı kuruluyor", "tr")
    assert "external-powers" not in lex.find("Plant lost external power overnight due to shelling", "en")
    assert "perception-operation" not in lex.find("Dezenformasyonla Mücadele Merkezi açıklama yaptı", "tr")
    assert "perception-operation" in lex.find("Sosyal medyada dezenformasyon kampanyası yürütüldü", "tr")


def test_a_group_needs_its_context_and_skips_excluded_phrases():
    ctx = config.load_contexts()["aegean-cyprus"]["tr"]
    narrs = [config.Narrative(
        id="demo", family="framing", label={"en": "Demo"}, about={},
        patterns={"tr": [{"match": ["saldırı*"], "with": ["aegean-cyprus"], "ctx": ctx, "not": ["siber saldırı*"]}]},
    )]
    lex = lexicon.Lexicon(narrs)
    assert "demo" in lex.find("Ege ve Yunanistan üzerinden gelen saldırılar", "tr")
    assert "demo" not in lex.find("Ankara'da düzenlenen siber saldırı uyarısı", "tr")
    assert "demo" not in lex.find("Yunanistan üzerine siber saldırı iddiası", "tr")


def test_a_gap_stands_for_up_to_three_words_and_a_quotation_mark():
    narrs = [config.Narrative(
        id="gap", family="framing", label={"en": "Gap"}, about={},
        patterns={"tr": ["batı* ~ ikiyüzlü*"]},
    )]
    lex = lexicon.Lexicon(narrs)
    assert "gap" in lex.find("Batı'nın bu konudaki açık ikiyüzlülüğü", "tr")
    assert "gap" in lex.find("Batı ülkelerinin «ikiyüzlü» tavrı", "tr")
    assert "gap" not in lex.find("Batı başkentlerinde dün akşam toplantı yapan delegeler ikiyüzlü dedi", "tr")


def test_the_lexicon_file_resolves_contexts_and_topics():
    contexts = config.load_contexts()
    narrs = config.load_lexicon()
    assert len([n for n in narrs if n.family == "framing"]) >= 15
    assert len([n for n in narrs if n.family == "topic"]) >= 15
    for n in narrs:
        for pat_lang in n.patterns.values():
            for entry in pat_lang:
                if isinstance(entry, dict) and entry.get("with"):
                    ws = entry["with"] if isinstance(entry["with"], list) else [entry["with"]]
                    assert all(w in contexts for w in ws), (n.id, ws)


def test_a_framings_matches_can_be_sampled_for_reading(archive):
    day = date(2026, 12, 13)
    rec = {
        "id": "aa:1", "u": "https://www.aa.com.tr/tr/1", "o": "aa",
        "p": "2026-12-13T10:00:00+03:00",
        "t": "Dışişleri'nden GKRY'ye tepki", "te": "Reaction to Greek Cypriot Administration",
        "d": "Mavi Vatan vurgusu", "k": ["blue-homeland", "cyprus-framing"],
    }
    store.write_day(day, "aa", [rec])
    recs = store.read_day(day, "aa")
    assert [r["id"] for r in recs if "blue-homeland" in r.get("k", [])] == ["aa:1"]


def test_the_glossary_corrects_names_only_where_the_turkish_has_them():
    gl = glossary.Glossary()
    # Turkish has AK Parti -> White Party gets fixed to AK Party
    assert gl.fix("AK Parti kongresi toplandı", "White Party congress gathered") == "AK Party congress gathered"
    # Turkish does NOT have AK Parti -> untouched
    assert gl.fix("Beyaz Parti toplandı", "White Party gathered") == "White Party gathered"
    # Mavi Vatan -> Blue Country
    assert gl.fix("Mavi Vatan tatbikatı", "Blue Country exercise") == "Blue Country exercise".replace("Blue Country", "Blue Homeland")
    # Erdoğan / Miçotakis
    assert gl.fix("Erdoğan ve Miçotakis görüştü", "Erdogan and Micotakis met") == "Erdoğan and Mitsotakis met"
    # Live MT overrides
    assert gl.fix("Hakan Fidan ve Özgür Özel", "Hakan Sapling met Free Private") == "Hakan Fidan met Özgür Özel"
    assert gl.fix("AK Parti ve Husiler Gazze'de", "The EC Party spoke on Husiler in Gazze") == "The AK Party spoke on Houthis in Gaza"
    assert gl.fix("AK Parti Sözcüsü Ömer Çelik konuştu", "AK Party Dictionary Steel spoke") == "AK Party Spokesperson Çelik spoke"
    assert gl.fix("Bakan Fidan açıklama yaptı", "Minister Sapling made a statement") == "Minister Fidan made a statement"
    assert gl.fix("Fidan dikimi kampanyası", "Sapling planting campaign") == "Sapling planting campaign"
    assert gl.fix("Çelik Kubbe projesi tanıtıldı", "Steel Dome project unveiled") == "Steel Dome project unveiled"
    assert gl.fix("Devlet Bahçeli konuştu", "State Garden spoke") == "Devlet Bahçeli spoke"
    assert gl.fix("Işıkhan asgari ücret için toplandı", "Lighthan met on minimum fee") == "Işıkhan met on minimum wage"
    assert gl.fix("İletişim Başkanı açıklama yaptı", "Contact President made a statement") == "Head of Communications made a statement"
    assert gl.fix("Özel'den kurultay açıklaması", "Statement from Private on congress") == "Statement from Özel on congress"
    assert gl.fix("Özel Çevre Koruma Bölgesi", "Private environmental protection zone") == "Private environmental protection zone"
    assert gl.fix("Yargıtay ve Danıştay kararları", "Judgment and Daniztay decisions") == "Court of Cassation (Yargıtay) and Council of State (Danıştay) decisions"
    assert gl.fix("Belediyeye kayyum ve terörsüz Türkiye", "Trustee or boiling for unbiased Turkey") == "Trustee or trustee for terror-free Türkiye"
    assert gl.fix("Gazze'de soykırım ve 500 bin lira ceza", "Robbered in Gazze and 500 thousand pounds fine") == "Genocide in Gaza and 500 thousand lira fine"


def test_the_glossary_says_which_words_it_corrected():
    gl = glossary.Glossary()
    fixed, spans = gl.fix_spans("AK Parti ve Mavi Vatan", "The White Party backed the Blue Country doctrine")
    assert fixed == "The AK Party backed the Blue Homeland doctrine"
    assert [fixed[a:b] for a, b, _ in spans] == ["AK Party", "Blue Homeland"]
    assert [raw for _, _, raw in spans] == ["White Party", "Blue Country"]


def test_rising_words_group_word_forms_by_lemma():
    w1 = textproc.headline_words("Yunanistan'dan Ege'de yeni provokasyonlar", "tr")
    w2 = textproc.headline_words("YUNANİSTAN PROVOKASYONUNU SÜRDÜRÜYOR", "tr")
    stems1 = {k for _, _, k in w1}
    stems2 = {k for _, _, k in w2}
    assert stems1 & stems2


def test_a_rising_word_must_be_more_than_chance(tmp_path):
    assert buildmod.poisson_tail(1, 0.5) > 0.01
    assert buildmod.poisson_tail(15, 0.5) < 1e-6


def test_words_first_used_in_the_same_headline_are_one_event(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ART_DIR", tmp_path / "data" / "articles")
    monkeypatch.setattr(store, "STATE_DIR", tmp_path / "data" / "state")
    monkeypatch.setattr(buildmod, "CACHE", tmp_path / "cache")
    for i in range(4):
        d = date(2026, 12, 13) + timedelta(days=i)
        store.write_day(d, "aa", [{
            "id": f"aa:base{i}-{j}", "o": "aa", "u": f"https://www.aa.com.tr/tr/{i}/{j}",
            "p": f"{d.isoformat()}T10:{j:02d}:00+03:00", "t": "Olağan gündem haberi", "via": "page", "k": [],
        } for j in range(10)])
    d_now = date(2026, 12, 17)
    recs = [{
        "id": f"aa:ev{j}", "o": "aa", "u": f"https://www.aa.com.tr/tr/ev/{j}",
        "p": f"{d_now.isoformat()}T1{j}:00:00+03:00",
        "t": "Merkezefendi belediyesinde olağanüstü gelişme yaşandı", "via": "page", "k": [],
    } for j in range(8)]
    store.write_day(d_now, "aa", recs)
    out = tmp_path / "site"
    buildmod.build(out_dir=out)
    dg = json.loads((out / "data" / "days" / "2026-12-17.json").read_text(encoding="utf-8"))
    tr_rising = dg["rising"]["tr"]
    assert len(tr_rising) >= 1
    assert any("merkezefendi" in item["q"].lower() or "olağanüstü" in item["w"].lower() for item in tr_rising)


def test_the_run_log_keeps_the_nightly_runs_among_frequent_polls():
    runs = [{"mode": "poll", "at": f"2026-12-13T{h % 24:02d}:{h:02d}:00Z"} for h in range(40)]
    runs.insert(5, {"mode": "daily", "at": "2026-12-13T04:00:00Z"})
    kept = buildmod.recent_runs(runs, polls=9, other=3)
    assert any(r["mode"] == "daily" for r in kept)
    assert len(kept) <= 12


def test_the_run_log_says_in_words_what_went_wrong():
    probs = buildmod.run_problems({"errors": ["https://x.tr/rss: HTTP 403", "timeout"], "aborted": "refused"})
    assert probs


def test_snippet_is_short_and_centred():
    body = "Uzun bir haber metni burada devam ediyor. " * 10 + "Burada açık bir algı operasyonu yürütülüyor. " + "Ek detaylar daha sonra paylaşılacak. " * 10
    s = lexicon.snippet(body, body.index("algı operasyonu"), body.index("algı operasyonu") + len("algı operasyonu"), width=120)
    assert "algı operasyonu" in s
    assert len(s) <= 140


def test_extract_page():
    html = """<!doctype html><html lang="tr"><head>
    <title>Ankara'dan kritik hamle | Anadolu Ajansı</title>
    <meta property="og:title" content="Ankara'dan kritik hamle — AA">
    <meta property="og:description" content="Anadolu Ajansı: Dışişleri Bakanı konuştu. Haberin devamı...">
    <script type="application/ld+json">{"@type":"NewsArticle","headline":"Ankara'dan kritik hamle","datePublished":"2026-12-13T11:30:00+03:00","author":{"@type":"Person","name":"Ahmet Yılmaz"},"articleSection":"Gündem"}</script>
    </head><body><p>Dışişleri Bakanlığı bugün önemli bir diplomatik toplantıya ev sahipliği yaptı ve görüşmeler akşam saatlerine kadar sürdü.</p></body></html>"""
    info = extract.extract(html, "https://www.aa.com.tr/tr/gundem/ankara/123")
    assert info["title"] == "Ankara'dan kritik hamle"
    assert info["author"] == "Ahmet Yılmaz"
    assert info["section"] == "Gündem"
    assert util.iso_trt(info["published"]) == "2026-12-13T11:30:00+03:00"


def test_sabah_video_items_are_recognised():
    sabah = next(o for o in config.load_outlets() if o.id == "sabah")
    assert sabah.video is not None
    assert sabah.video.search("https://www.sabah.com.tr/video/haber/ornek")
    assert not sabah.video.search("https://www.sabah.com.tr/gundem/2026/12/13/ornek")


def test_cleaners():
    assert extract.clean_title("Büyük buluşma | TRT Haber - Son Dakika") == "Büyük buluşma"
    assert extract.clean_title("TRT World - Headline") == "Headline"
    assert extract.clean_title("Başlık | Video") == "Başlık"
    assert extract.clean_title("Başlık - Son Dakika Dünya Haberleri CNN Türk") == "Başlık"
    assert extract.clean_title("No: 247, 12 Aralık 2026, Açıklama / T.C. Dışişleri Bakanlığı") == "No: 247, 12 Aralık 2026, Açıklama"
    assert extract.clean_title("T.C. İçişleri Bakanlığı - GÖÇBİL Duyurusu") == "GÖÇBİL Duyurusu"
    assert extract.clean_title("Belgrad'da patlama İhlas Haber Ajansı") == "Belgrad'da patlama"
    assert extract.clean_title("Haber başlığı - ensonhaber.com") == "Haber başlığı"
    assert extract.clean_title("Economy update - Latest News") == "Economy update"
    assert extract.clean_title("Maç sonucu | Futbol Haberleri") == "Maç sonucu"
    assert extract.clean_title("Bölgeden gelişme | Yerel Haberler") == "Bölgeden gelişme"
    assert extract.clean_title("Önemli anlar | VİDEO İZLE") == "Önemli anlar"
    assert extract.clean_title("Regional summit | Middle East News") == "Regional summit"
    assert extract.clean_lead("Devamı için tıklayınız.") == ""
    assert extract.clean_lead("Son dakika haberleri: Önemli açıklama.. Devamı için tıklayınız.") == "Önemli açıklama."
    assert extract.clean_lead("Son Dakika Türkiye Gündem Haberleri - Özet | Anadolu Ajansı") == "Özet"
    assert extract.clean_lead("| WATCH VIDEO - Summit begins in Ankara - Yeni Safak English") == "Summit begins in Ankara"


def test_turkuvaz_article_url_patterns():
    om = {o.id: o for o in config.load_outlets()}
    assert om["sabah"].article.match("https://www.sabah.com.tr/video/yasam/ornek-video-haberi")
    assert om["sabah"].article.match("https://www.sabah.com.tr/trend/galeri/2026/12/14/ornek-galeri")
    assert om["ahaber"].article.match("https://www.ahaber.com.tr/spor/besiktas/2026/12/14/mac-sonucu")
    assert om["takvim"].article.match("https://www.takvim.com.tr/spor/fenerbahce/2026/12/14/mac-ozeti")
    assert om["takvim"].article.match("https://www.takvim.com.tr/video/guncel/ornek-video")


def test_fill_keeps_regex_braces():
    tpl = r"https://example.tr/{y}/{mm}/news-\d{2}-{trt_start}"
    got = discover.fill(tpl, date(2026, 12, 13))
    expected_ts = int(datetime(2026, 12, 13, 0, 0, tzinfo=TRT).timestamp())
    assert got == rf"https://example.tr/2026/12/news-\d{{2}}-{expected_ts}"


def test_parse_sitemap_and_feed():
    sm = """<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
    <url><loc>https://www.aa.com.tr/tr/1</loc><lastmod>2026-12-13T12:00:00+03:00</lastmod>
    <news:news><news:publication_date>2026-12-13T12:00:00+03:00</news:publication_date><news:title>Başlık</news:title></news:news></url></urlset>"""
    is_idx, entries = discover.parse_sitemap(sm)
    assert not is_idx and entries[0]["title"] == "Başlık"
    rss = b"""<rss version="2.0"><channel><item><title>Haber</title><link>https://www.aa.com.tr/tr/1</link>
    <pubDate>Sun, 13 Dec 2026 09:00:00 GMT</pubDate><description>Ozet</description></item></channel></rss>"""
    items = discover.parse_feed(rss)
    assert len(items) == 1 and items[0]["link"] == "https://www.aa.com.tr/tr/1"


def test_outlets_config_is_valid():
    all_outlets = config.load_outlets(include_disabled=True)
    ids = [o.id for o in all_outlets]
    assert len(ids) == len(set(ids))
    assert len(config.load_outlets()) >= 20
    for o in all_outlets:
        assert o.group in config.GROUPS, o.id
        assert o.audience in ("domestic", "foreign"), o.id
        assert o.lang in ("tr", "en"), o.id
        assert o.name_tr, o.id
    disarm = config.load_disarm()
    assert disarm["tactics"] and disarm["techniques"]


def test_tokenizer_parity_with_browser():
    if not NODE:
        pytest.skip("node is not installed")
    url = (SITE / "assets" / "js" / "textkit.js").as_uri()
    samples = [
        ("tr", "DIŞİŞLERİ Bakanı Fidan: IRAK ve İRAN ile 2026 görüşmesi (a)"),
        ("tr", "15 Temmuz'dan sonra FETÖ'nün «paralel» yapısı İstanbul'da çökertildi"),
        ("en", "Türkiye's defence exports hit record high in 2026 despite EU barriers"),
    ]
    script = (f"const m = await import('{url}');\n"
              f"const cases = {json.dumps(samples)};\n"
              "console.log(JSON.stringify(cases.map(([lang, s]) => m.tokenize(s, lang))));")
    js = json.loads(subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, check=True).stdout)
    for (lang, text), got in zip(samples, js):
        assert got == textproc.tokens(text, lang), (lang, text)


def test_bucket_parity_with_browser():
    if not NODE:
        pytest.skip("node is not installed")
    url = (SITE / "assets" / "js" / "textkit.js").as_uri()
    words = ["irak", "turkiye", "yunanistan", "greece", "kibris", "ab", "disisleri"]
    script = f"const m = await import('{url}'); console.log(JSON.stringify({json.dumps(words)}.map((w) => m.bucket(w, {buildmod.NB}))));"
    js = json.loads(subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, check=True).stdout)
    assert js == [buildmod.bucket(w) for w in words]


def test_index_terms_drop_stopwords_and_keep_acronyms():
    tr_forms = {f for f, _ in textproc.index_terms("AB ve KKTC için yeni dönem başlıyor", "tr")}
    assert "ab" in tr_forms and "kktc" in tr_forms
    assert "ve" not in tr_forms and "için" not in tr_forms
    en_forms = {f for f, _ in textproc.index_terms("The UK and EU debated the sanctions", "en")}
    assert "uk" in en_forms and "eu" in en_forms
    assert "the" not in en_forms and "and" not in en_forms


def test_build_smoke(archive):
    day = date(2026, 12, 13)
    store.write_day(day, "aa", [{
        "id": "aa:1", "o": "aa", "u": "https://www.aa.com.tr/tr/1", "p": "2026-12-13T12:00:00+03:00",
        "t": "Dış güçler Mavi Vatan hedefini engelleyemez",
        "te": "External powers cannot block the Blue Homeland goal",
        "via": "page", "k": ["external-powers", "blue-homeland"],
    }])
    store.save_coverage({"aa": {"2026-12-13": {"status": "ok", "n": 1}}})
    out = archive / "built"
    buildmod.build(out_dir=out)
    assert (out / "index.html").exists()
    assert (out / "data" / "meta.json").exists()
    assert (out / "data" / "series.json").exists()


def test_a_read_more_stub_is_not_a_lead():
    assert extract.clean_lead("Read more...") == ""
    assert extract.clean_lead("Haberin devamı") == ""


def test_a_template_that_repeats_the_headline_is_not_a_lead():
    html = """<html><head><meta property="og:title" content="Büyük zirve Ankara'da başladı">
    <meta property="og:description" content="Büyük zirve Ankara'da başladı"></head><body></body></html>"""
    info = extract.extract(html, "https://www.aa.com.tr/tr/1")
    assert info["title"] == "Büyük zirve Ankara'da başladı"
    assert info["lead"] == ""


def test_the_opening_paragraph_is_not_the_headline_repeated():
    title = "Bakan Fidan Brüksel'de önemli temaslarda bulundu ve açıklamalarda yer aldı"
    body = title + "\n" + "Görüşmede bölgesel güvenlik ve ticaret başlıkları kapsamlı biçimde ele alındı ve ortak bildiri yayımlandı."
    assert extract.first_paragraph(body, title).startswith("Görüşmede bölgesel güvenlik")
