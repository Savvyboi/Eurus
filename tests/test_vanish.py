"""Tests for eurus/vanish.py: nightly gone-article detection."""
from __future__ import annotations

from datetime import date

from eurus import config, store, vanish


def _make_outlet(fetch: bool = True):
    o = next(x for x in config.load_outlets() if x.id == "aa")
    return config.Outlet(**{**o.__dict__, "fetch": fetch})


def test_one_missing_answer_is_not_enough_two_in_a_row_are(archive, fake):
    d = date(2026, 12, 13)
    url = "https://www.aa.com.tr/tr/gundem/x/1"
    store.write_day(d, "aa", [{"id": "aa:1", "u": url, "p": "2026-12-13T10:00:00+03:00", "t": "T", "via": "page"}])
    o = _make_outlet()
    pending = {}
    fetcher = fake({url: 404})
    res1 = vanish.check_outlet(o, date(2026, 12, 14), pending, fetcher=fetcher, now=lambda: "2026-12-14T01:00:00Z")
    assert res1["missing"] == 1 and res1["gone"] == [] and url in pending
    res2 = vanish.check_outlet(o, date(2026, 12, 15), pending, fetcher=fetcher, now=lambda: "2026-12-15T01:00:00Z")
    assert len(res2["gone"]) == 1 and res2["gone"][0]["s"] == 404
    assert vanish.mark_gone("aa", res2["gone"]) == 1
    assert store.read_day(d, "aa")[0]["va"] == "2026-12-14T01:00:00Z"


def test_the_sample_is_capped_pending_pages_first_and_only_pages_eurus_read_itself(archive, fake):
    d = date(2026, 12, 13)
    recs = [
        {"id": "aa:feed", "u": "https://www.aa.com.tr/tr/g/1", "p": "2026-12-13T10:00:00+03:00", "t": "F", "via": "feed"},
        {"id": "aa:arch", "u": "https://www.aa.com.tr/tr/g/2", "p": "2026-12-13T10:05:00+03:00", "t": "A", "via": "page", "ar": "2026121301"},
        {"id": "aa:p1", "u": "https://www.aa.com.tr/tr/g/3", "p": "2026-12-13T10:10:00+03:00", "t": "P1", "via": "page"},
        {"id": "aa:p2", "u": "https://www.aa.com.tr/tr/g/4", "p": "2026-12-13T10:15:00+03:00", "t": "P2", "via": "page"},
    ]
    store.write_day(d, "aa", recs)
    cands = vanish.candidates("aa", date(2026, 12, 14))
    assert set(cands) == {"https://www.aa.com.tr/tr/g/3", "https://www.aa.com.tr/tr/g/4"}
    pending = {"https://www.aa.com.tr/tr/g/4": {"at": "2026-12-13T20:00:00Z", "s": 404, "d": "2026-12-13"}}
    picked = vanish.pick(cands, pending, n=1, seed="seed")
    assert picked[0][0] == "https://www.aa.com.tr/tr/g/4"


def test_an_outlet_that_slows_us_down_or_refuses_is_left_alone_and_a_server_error_changes_nothing(archive, fake):
    d = date(2026, 12, 13)
    urls = [f"https://www.aa.com.tr/tr/g/{i}" for i in range(5)]
    store.write_day(d, "aa", [{"id": f"aa:{i}", "u": u, "p": "2026-12-13T10:00:00+03:00", "t": "T", "via": "page"}
                                for i, u in enumerate(urls)])
    pending = {urls[0]: {"at": "2026-12-13T20:00:00Z", "s": 404, "d": "2026-12-13"}}
    fetcher_500 = fake({u: 500 for u in urls})
    res_500 = vanish.check_outlet(_make_outlet(), date(2026, 12, 14), pending, fetcher=fetcher_500)
    assert urls[0] in pending and res_500["gone"] == []
    fetcher_403 = fake({u: 403 for u in urls})
    res_403 = vanish.check_outlet(_make_outlet(), date(2026, 12, 14), pending, fetcher=fetcher_403)
    assert res_403["stopped"] == "the site refused its pages"


def test_stale_pending_pages_are_dropped_and_feed_only_outlets_are_not_asked(archive, monkeypatch):
    o_feed = _make_outlet(fetch=False)
    monkeypatch.setattr(vanish, "today_trt", lambda: date(2026, 12, 20))
    res = vanish.recheck([o_feed], dry_run=True)
    assert res["outlets"] == {}
    pending = {"https://www.aa.com.tr/tr/g/old": {"at": "2026-12-10T00:00:00Z", "s": 404, "d": "2026-12-10"}}
    vanish.check_outlet(_make_outlet(), date(2026, 12, 20), pending, fetcher=None)
    assert pending == {}


def test_the_merge_driver_keeps_a_gone_mark_and_merges_pending_pages():
    from eurus.merge import merge_json, merge_records
    base = '{"id":"aa:1","u":"u1","p":"2026-12-13T10:00:00+03:00","t":"T"}\n'
    a = '{"id":"aa:1","u":"u1","p":"2026-12-13T10:00:00+03:00","t":"T","va":"2026-12-14T00:00:00Z","vs":404}\n'
    b = '{"id":"aa:1","u":"u1","p":"2026-12-13T10:00:00+03:00","t":"T","te":"T en"}\n'
    merged = merge_records(base, a, b)
    assert '"va":"2026-12-14T00:00:00Z"' in merged and '"te":"T en"' in merged
    g = merge_json("gone.json", "{}", '{"aa":{"u1":{"s":404}}}', '{"aa":{"u2":{"s":410}}}')
    assert "u1" in g and "u2" in g


def test_gone_articles_are_listed_for_the_site(archive):
    from eurus import rewrites
    d = date(2026, 12, 13)
    store.write_day(d, "aa", [{
        "id": "aa:1", "u": "https://www.aa.com.tr/tr/g/1", "p": "2026-12-13T10:00:00+03:00",
        "t": "Silinen haber", "te": "Deleted news", "va": "2026-12-14T01:00:00Z", "vs": 404,
    }])
    res = rewrites.gather([d], ["aa"], lambda r: False)
    assert len(res["gone"]) == 1 and res["gone"][0]["s"] == 404
