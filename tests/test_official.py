"""「Claude・ChatGPT 公式」(xnewsbot/official.py)の集め方・記録・取り込み・表示のテスト。claude と通信は使わない。"""

from __future__ import annotations

import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import pipeline  # noqa: E402

from xnewsbot import digest, genres, newsfeeds, official, scheduler  # noqa: E402
from xnewsbot import line_client as lc  # noqa: E402
from xnewsbot.official import Entry, Source  # noqa: E402

G = "公式"
D = date(2027, 1, 3)
NOW = datetime(2027, 1, 2, 22, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(official, "state_path", lambda: tmp_path / "official_state.json")
    monkeypatch.setattr(newsfeeds, "_get", lambda url: None)


def ago(days: float) -> datetime:
    return NOW - timedelta(days=days)


def src(entries, key="s", **kw) -> Source:
    return Source(key, f"{key} 公式", lambda: [Entry(e.url, e.title, e.published, e.text) for e in entries], **kw)


def use(monkeypatch, *sources):
    monkeypatch.setattr(official, "SOURCES", list(sources))


def writer(prompt, timeout):
    data = json.loads(prompt[prompt.index("[\n"):prompt.index("\n```\n- 配列")])
    return json.dumps({"items": [{"id": d["id"], "title": f"訳 {d['title']}", "summary": "要約", "detail": "説明", "big": False} for d in data]},
                      ensure_ascii=False)


def titles(out):
    return [i["title"] for i in out["items"]]


def test_first_run_takes_only_recent_then_only_unseen(monkeypatch):
    feed = [Entry("u/new", "New", ago(1)), Entry("u/old", "Old", ago(30)), Entry("u/nodate", "NoDate")]
    use(monkeypatch, src(feed))
    out = official.generate(D, run=writer, now=NOW)
    assert titles(out) == ["訳 New"]
    official.save_state(out, D)
    # 翌日: 増えた物だけ。日付の無い物は新着、昔の記事の引っ越しは出さない
    feed += [Entry("u/next", "Next", ago(0)), Entry("u/page", "Page"), Entry("u/moved", "Moved", ago(200))]
    out = official.generate(D + timedelta(days=1), run=writer, now=NOW)
    assert sorted(titles(out)) == ["訳 Next", "訳 Page"]
    official.save_state(out, D + timedelta(days=1))
    assert official.generate(D + timedelta(days=2), run=writer, now=NOW)["items"] == []


def test_same_day_rerun_reuses_items_and_keeps_later_news_for_tomorrow(monkeypatch):
    feed = [Entry("u/a", "A", ago(1))]
    use(monkeypatch, src(feed))
    out = official.generate(D, run=writer, now=NOW)
    official.save_state(out, D)
    feed.append(Entry("u/b", "B", ago(0)))
    again = official.generate(D, run=writer, now=NOW)
    assert titles(again) == ["訳 A"]
    official.save_state(again, D)
    assert titles(official.generate(D + timedelta(days=1), run=writer, now=NOW)) == ["訳 B"]


def test_failed_source_is_shown_and_not_marked(monkeypatch):
    def boom():
        raise ValueError("x")
    use(monkeypatch, src([Entry("u/a", "A", ago(1))]), Source("bad", "落ちた所", boom), src([], "empty"))
    out = official.generate(D, run=writer, now=NOW)
    assert titles(out) == ["訳 A", "今日確かめられなかった公式ページ: 落ちた所、empty 公式"]
    assert set(out["known"]) == {"s"}


def test_writer_failure_keeps_every_item_with_official_title(monkeypatch):
    def broken(prompt, timeout):
        raise RuntimeError("上限")
    use(monkeypatch, src([Entry(f"u/{i}", f"T{i}", ago(1)) for i in range(9)]))
    out = official.generate(D, run=broken, now=NOW)
    assert sorted(titles(out)) == [f"T{i}" for i in range(9)]


def test_writer_retries_only_missing_items(monkeypatch):
    use(monkeypatch, src([Entry(f"u/{i}", f"T{i}", ago(1)) for i in range(3)]))
    calls = []

    def flaky(prompt, timeout):
        out = json.loads(writer(prompt, timeout))
        calls.append([i["id"] for i in out["items"]])
        if len(calls) == 1:
            out["items"][1]["title"] = "English only"   # 日本語でない
            out["items"].pop()
        return json.dumps(out)
    out = official.generate(D, run=flaky, now=NOW)
    assert calls == [[0, 1, 2], [1, 2]] and all(t.startswith("訳") for t in titles(out))


def test_writer_stops_at_time_limit(monkeypatch):
    monkeypatch.setattr(official, "WRITE_LIMIT", 10)
    assert official.write([Entry("u", "T")], run=lambda *a, **k: pytest.fail("呼ばない")) == {}


def test_over_limit_items_wait_for_tomorrow(monkeypatch):
    monkeypatch.setattr(official, "MAX_ITEMS", 2)
    use(monkeypatch, src([Entry(f"u/{i}", f"T{i}", ago(i / 10)) for i in range(3)]))
    out = official.generate(D, run=writer, now=NOW)
    assert titles(out) == ["訳 T0", "訳 T1"]
    official.save_state(out, D)
    assert titles(official.generate(D + timedelta(days=1), run=writer, now=NOW)) == ["訳 T2"]


def test_versions_are_merged(monkeypatch):
    use(monkeypatch, src([Entry("u/1", "Codex CLI 1.0", ago(2), "a"), Entry("u/2", "Codex CLI 1.1", ago(1), "b"),
                          Entry("u/app", "Codex app 5", ago(1))], group="Codex CLI"))
    new, marks, _ = official.collect({}, NOW)
    assert {e.title for e in new} == {"Codex CLI 1.1（ほか1回分: 1.0）", "Codex app 5"}
    assert len(marks["s"]) == 3


def test_site_pages(monkeypatch):
    pages = {"https://x.com/a": '<title>Alpha \\ Anthropic</title>"publishedOn":"2027-01-01T00:00:00Z"',
             "https://x.com/edited": '<title>E</title>"publishedOn":"2025-06-13T00:00:00Z"',
             "https://x.com/c": "<title>Gamma | Claude Help Center</title>"}
    monkeypatch.setattr(newsfeeds, "_get", lambda url: pages.get(url, "").encode())
    listing = [Entry(u, published=ago(0)) for u in pages]
    # 初回: 直しただけの古いページと、公開日の分からないページは出さない
    new, old = official.fresh(src(listing, pages=True), listing, {}, NOW)
    assert [(e.title, e.published.date()) for e in new] == [("Alpha", date(2027, 1, 1))] and len(old) == 2
    # 2回目から: 公開日の分からない新しいページも出す
    listing = [Entry(u, published=ago(0)) for u in pages]
    new, _ = official.fresh(src(listing, pages=True), listing, {"s": []}, NOW)
    assert {e.title for e in new} == {"Alpha", "Gamma"}
    # 公開日が無いサイトの初回は、全部見た扱い
    assert official.fresh(src(listing, pages=True, dated=False), listing, {}, NOW)[0] == []
    # 一度に大量に増えたら1件にまとめる
    many = [Entry(f"https://x.com/p{i}") for i in range(official.BULK + 1)]
    new, old = official.fresh(src(many, pages=True), many, {"s": []}, NOW)
    assert len(new) == 1 and len(new[0].keys) == official.BULK + 1 and old == []


def test_seen_in_another_source_is_not_new():
    e = [Entry("u/a", "A", ago(1))]
    assert official.fresh(src(e), e, {"s": [], "other": [official._h("u/a")]}, NOW) == ([], [])


def test_parsers():
    md = "# Changelog\n\n## 2.1.9\n\n- Added x\n- Fixed y\n\n## 2.1.8\n\n- z\n"
    rss = (b'<rss><channel><item><title>2.1.9</title><link>https://a/b</link>'
           b'<pubDate>Thu, 24 Dec 2026 06:08:36 GMT</pubDate></item></channel></rss>')
    a, b = official.parse_claude_code(md, rss)
    assert (a.title, a.url, a.text) == ("Claude Code 2.1.9", "https://code.claude.com/docs/en/changelog#2-1-9", "- Added x\n- Fixed y")
    assert a.published.date() == date(2026, 12, 24) and b.published is None
    sm = ("<url><loc>https://claude.com/ja/pricing</loc></url><url><loc>https://claude.com/marketplace/x</loc></url>"
          "<url>\n<loc>https://claude.com/customers/abc</loc>\n<lastmod>2026-12-01</lastmod></url>"
          "<url><loc>https://claude.com/changelog/x</loc></url><url><loc>https://claude.com</loc></url>")
    got = official.parse_sitemap(sm, lambda u: not official._CLAUDE_SKIP.match(u))
    assert [e.url for e in got] == ["https://claude.com/customers/abc", "https://claude.com"]
    links = ('<a href="/2026/psm/">x</a><a href="2026/birth/index.html">y</a><a href="https://other.com/2026/a">z</a>'
             '<a href="/2026/psm/#s">x</a><a href="style.css">')
    assert [e.url for e in official.parse_links(links, "https://t.pub/")] == ["https://t.pub/2026/psm", "https://t.pub/2026/birth"]


def test_source_keys_unique():
    assert len({s.key for s in official.SOURCES}) == len(official.SOURCES)


def _ingest(monkeypatch, session, tmp_path, out):
    monkeypatch.setattr(pipeline, "init_db", lambda: None)
    monkeypatch.setattr(pipeline, "get_session", lambda: session)
    raw, cur, off = tmp_path / "r.json", tmp_path / "c.json", tmp_path / "o.json"
    raw.write_text(json.dumps({"date": D.isoformat(), "slot": "morning", "genres": {"AI": []}}))
    cur.write_text('{"genres": {"AI": []}}')
    if out is not None:
        off.write_text(json.dumps(out))
    pipeline.cmd_ingest(SimpleNamespace(raw=str(raw), curated=str(cur), date=None, slot=None, tip=None,
                                        official=str(off) if out is not None else None))
    return digest.assemble_for_genres(session, [G], D, "morning")[G]


def test_ingest_keeps_all_and_records(monkeypatch, session, tmp_path):
    use(monkeypatch, src([Entry(f"https://u/{i}", f"T{i}", ago(i / 20)) for i in range(20)]))
    out = official.generate(D, run=writer, now=NOW)
    items = _ingest(monkeypatch, session, tmp_path, out)
    assert [i.title for i in items] == [f"訳 T{i}" for i in range(20)]
    assert items[0].source_urls == ["https://u/0"] and official.load_state()["date"] == D.isoformat()
    # 同じ日に作れなかった回があっても、作れた分を消さない
    assert len(_ingest(monkeypatch, session, tmp_path, None)) == 20
    assert not scheduler.has_any_news(session, D, "morning")    # 公式の新着だけでは「ニュースが集まった」とみなさない


def test_ingest_without_result_says_so_and_records_nothing(monkeypatch, session, tmp_path):
    items = _ingest(monkeypatch, session, tmp_path, None)
    assert [i.title for i in items] == ["今日は公式ページを確かめられませんでした"]
    assert official.load_state()["date"] == ""


def test_line_never_trims_official():
    from xnewsbot.models import NewsItem
    def rows(g, n):
        return [NewsItem(id=i, genre_digest_id=1, genre=g, genres=[g], importance="small", rank=i, score=50, title=f"{g}の見出し{i}" + "長" * 30,
                         summary="s", detail="d", source_urls=["https://e.com"], source_tweets=[]) for i in range(n)]
    specs = lc.digest_specs({"AI": rows("AI", 300), G: rows(G, 45), "今日のTips": []}, slot="morning", digest_date=D, now=NOW)
    text = json.dumps(specs, ensure_ascii=False)
    assert len(specs) <= 5 and "件は省略" in text
    assert all(f"{G}の見出し{i}長" in text for i in range(45))


def test_genre_is_always_on_and_outside_curation():
    assert G in genres.ALWAYS_KEYS and G in genres.SIDE_KEYS and G in lc.POINTS_EXCLUDE
    assert G not in pipeline._with_always(["AI"])


def test_listing_page_with_many_dates_counts_as_undated(monkeypatch):
    page = '<title>Hub</title>"publishedOn":"2025-10-18" "publishedOn":"2026-12-22"'
    monkeypatch.setattr(newsfeeds, "_get", lambda url: page.encode())
    new, _ = official.fresh(src([], pages=True), [Entry("https://x.com/hub")], {"s": []}, NOW)
    assert [(e.title, e.published) for e in new] == [("Hub", None)]


def test_renamed_help_article_is_not_new():
    base = "https://support.claude.com/en/articles/123-"
    old, new = Entry(base + "old-name"), Entry(base + "new-name")
    assert official.fresh(src([], pages=True), [new], {"s": [official._h(old.key)]}, NOW) == ([], [])


def test_api_notes_added_later_to_same_day():
    md = "# x\n\n### January 2, 2027\n\n* We added [A](https://a/b).\n{}\n### December 1, 2026\n* old\n"
    s = src([], group="Claude API")
    new, old = official.fresh(s, official.parse_platform(md.format("")), {"s": []}, NOW)
    assert [(e.title, e.text) for e in new] == [("Claude API 1/2", "- We added A.")] and len(old) == 1
    known = {"s": old + [official._h(k) for e in new for k in e.keys]}
    new, _ = official.fresh(s, official.parse_platform(md.format("* B\n")), known, NOW)
    assert [e.text for e in new] == ["- B"]
    both, _ = official.fresh(s, official.parse_platform(md.format("* B\n")), {"s": []}, NOW)
    assert [(e.title, e.text) for e in both] == [("Claude API 1/2", "# Claude API 1/2\n- We added A.\n- B")]


def test_daytime_run_after_failed_morning_does_not_hide_news_from_group(monkeypatch, session, tmp_path):
    from xnewsbot.models import Subscriber
    session.add(Subscriber(line_user_id="group", enabled_genres=["AI"], is_onboarded=True, last_morning_on=D))
    session.commit()
    use(monkeypatch, src([Entry("https://u/a", "A", ago(1))]))
    assert [i.title for i in _ingest(monkeypatch, session, tmp_path, official.generate(D, run=writer, now=NOW))] == ["訳 A"]
    assert titles(official.generate(D + timedelta(days=1), run=writer, now=NOW)) == ["訳 A"]
