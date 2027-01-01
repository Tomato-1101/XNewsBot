"""「今日のTips」(xnewsbot/feature_tip.py)の選び方・検査・取り込み・表示のテスト。claude と通信は使わない。"""

from __future__ import annotations

import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import pipeline  # noqa: E402

from xnewsbot import digest, feature_tip, genres, newsfeeds, page  # noqa: E402
from xnewsbot import line_client as lc  # noqa: E402
from xnewsbot.curator import parse_curated  # noqa: E402

G = "今日のTips"
D = date(2026, 12, 29)
NOW = datetime(2026, 12, 28, 22, 30, tzinfo=UTC)
URL = "https://claude.com/changelog/x"


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(feature_tip, "state_path", lambda: tmp_path / "feature_tips.json")
    monkeypatch.setattr(feature_tip, "new_entries", lambda seen, now=None: [])


def _entry(url=URL):
    return {"product": "Claude", "title": "New", "url": url, "published": "2026-12-28T20:00:00+00:00"}


def _out(kind="catalog", **kw) -> str:
    return json.dumps({"kind": kind, "url": URL if kind == "new" else "", "title": "題", "summary": "要約",
                       "detail": "あ" * 400, "importance": 8, "importance_reason": "理由", "sources": [], **kw},
                      ensure_ascii=False)


def _gen(out, day=D):
    calls = []

    def run(prompt, timeout):
        calls.append(prompt)
        return out[len(calls) - 1] if isinstance(out, list) else out
    return feature_tip.generate(day, run=run), calls


def test_catalog_ids_unique_and_official():
    fs = feature_tip.catalog()
    assert len({f["id"] for f in fs}) == len({(f["product"], f["name"]) for f in fs}) == len(fs) > 7
    assert all(1 <= f["importance"] <= 10 for f in fs)
    assert all(f["about"] and f["url"].startswith("https://") for f in fs)
    assert fs[0]["id"] == "projects"
    # Claude 2つごとに Codex を1つ挟む
    assert [f["product"] for f in fs[:6]] == ["Claude", "Claude", "Codex"] * 2
    assert {f["product"] for f in fs} == {"Claude", "Codex"}


def test_rotation_covers_all_then_oldest_with_week_gap():
    n = len(feature_tip.catalog())
    last: dict[str, date] = {}
    for i in range(n * 2 + 3):
        day = D + timedelta(days=i)
        tip, _ = _gen(_out(), day)
        if tip["id"] in last:
            assert (day - last[tip["id"]]).days >= 7
        last[tip["id"]] = day
        feature_tip.save_state(tip, day)
        if i == n - 1:
            assert len(last) == n


def test_new_feature_first_and_catalog_not_consumed(monkeypatch):
    monkeypatch.setattr(feature_tip, "new_entries", lambda seen, now=None: [] if URL in seen else [_entry()])
    tip, _ = _gen(_out("new"))
    assert tip["title"] == "新機能: 題" and tip["urls"] == [URL]
    feature_tip.save_state(tip, D)
    st = feature_tip.load_state()
    assert st["shown"] == {} and st["seen"] == [URL]
    tip2, _ = _gen(_out(), D + timedelta(days=1))
    assert tip2["id"] == "projects"


def test_same_day_reuses_without_claude():
    tip, _ = _gen(_out())
    feature_tip.save_state(tip, D)
    again, calls = _gen("壊れた出力")
    assert again == tip and calls == []


def test_unavailable_moves_to_next_and_is_recorded():
    tip, _ = _gen(['{"kind":"unavailable"}', _out()])
    assert tip["id"] == feature_tip.catalog()[1]["id"] and tip["unavailable"] == ["projects"]
    feature_tip.save_state(tip, D)
    assert set(feature_tip.load_state()["shown"]) == {"projects", tip["id"]}


@pytest.mark.parametrize("bad", ["done", _out(importance=11), _out(importance="8"), _out(importance=True), _out(detail="短い"),
                                 _out(summary=""), _out("new"), _out("other")])
def test_bad_output_retries_then_short_intro(bad, monkeypatch):
    """2回とも崩れた日は短い紹介を出し、翌日は次の機能へ進む。その日の新機能は見た扱いにしない。"""
    tip, calls = _gen([bad, _out()])
    assert tip["kind"] == "catalog" and len(calls) == 2
    monkeypatch.setattr(feature_tip, "new_entries", lambda seen, now=None: [] if URL in seen else [_entry("https://claude.com/other")])
    ids = []
    for i in range(3):
        tip, calls = _gen(bad, D + timedelta(days=i))
        assert len(calls) == 2 and tip["title"] and "知っておくべき重要度" in tip["detail"]
        assert tip["seen"] == [] and tip["urls"][0].startswith("https://")
        feature_tip.save_state(tip, D + timedelta(days=i))
        ids.append(tip["id"])
    assert ids == [f["id"] for f in feature_tip.catalog()[:3]]


def test_unexpected_errors_still_give_intro(monkeypatch):
    def boom(*a, **k):
        raise EOFError("途中切れ")
    monkeypatch.setattr(feature_tip, "new_entries", boom)
    assert _gen(_out())[0]["title"] == "題"
    assert feature_tip.generate(D, run=boom)["short"]


def test_short_intro_is_rewritten_on_same_day():
    short, _ = _gen("崩れ")
    feature_tip.save_state(short, D)
    tip, calls = _gen(_out())
    assert len(calls) == 1 and tip["id"] == short["id"] and not tip.get("short")


def test_unavailable_twice_falls_back_to_third():
    tip, _ = _gen('{"kind":"unavailable"}')
    ids = [f["id"] for f in feature_tip.catalog()]
    assert tip["id"] == ids[2] and tip["unavailable"] == ids[:2]


def test_raw_newline_and_odd_sources_accepted():
    tip, calls = _gen(_out(detail="あ" * 300 + "\n使い方", sources=5).replace("\\n", "\n"))
    assert len(calls) == 1 and "\n使い方" in tip["detail"]


def test_blank_line_before_headings():
    tip, _ = _gen(_out(detail="【何ができるか】\n" + "あ" * 300 + "\n【使い方】\n1. 開く"))
    assert "理由\n\n【何ができるか】\nあ" in tip["detail"] and "あ\n\n【使い方】\n1. 開く" in tip["detail"]


def test_sources_only_official():
    tip, _ = _gen(_out(sources=["https://evil.example/claude.com", "https://notclaude.com/a", 3,
                                "https://support.claude.com/en/a", "http://claude.com/b"]))
    assert tip["urls"] == [feature_tip.catalog()[0]["url"], "https://support.claude.com/en/a"]


def test_new_entries_window_seen_and_mirror(monkeypatch):
    monkeypatch.undo()

    def item(url, h):
        return newsfeeds.FeedItem(title=url, url=url, source="s", published=NOW - timedelta(hours=h),
                                  origin="feed")
    asked = []

    def fetch(url, name, within_hours=24):
        asked.append(url)
        return [] if len(asked) == 1 else [item("old", 80), item("a", 30), item("seen", 2), item("b", 1)]
    monkeypatch.setattr(newsfeeds, "fetch_feed", fetch)
    monkeypatch.setattr(feature_tip, "_codex_changelog", lambda: [])
    assert [e["url"] for e in feature_tip.new_entries(["seen"], NOW)] == ["b", "a"]
    assert asked == list(feature_tip.CHANGELOG_FEEDS)


CODEX_HTML = """
<ul><li id="codex-2026-12-28-app">目次</li></ul>
<li id="codex-2026-12-28-app" class="x" data-product="codex" data-products="codex"> <time class="t">2026-12-28</time>
 <h3><span>Codex app <span>26.1228</span></span></h3><p>New sidebar &amp; more</p><h4>Fix</h4></li>
<li id="github-release-1" data-products="chatgpt codex" data-release-url="https://github.com/openai/codex/releases/tag/rust-v0.181.0">
 <time>2026-12-27</time><h3>Codex CLI <span>0.181.0</span></h3></li>
<li id="chat" data-products="chatgpt"><time>2026-12-28</time><h3>Chat only</h3></li>
<li id="old" data-products="codex"><time>2026-12-01</time><h3>Old</h3></li>
<li id="bad" data-products="codex"><time>2026-13-99</time><h3>Bad</h3></li>
"""


def test_codex_changelog_page_then_release_fallback(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(feature_tip, "_claude_changelog", lambda: (_ for _ in ()).throw(EOFError("途中切れ")))
    monkeypatch.setattr(newsfeeds, "_get", lambda url: CODEX_HTML.encode())
    got = feature_tip.new_entries([], NOW)     # Claude 側が読めなくても Codex は出る
    base = feature_tip.CODEX_CHANGELOG
    assert [(e["product"], e["title"], e["url"]) for e in got] == [
        ("Codex", "Codex app 26.1228", f"{base}#codex-2026-12-28-app"),
        ("Codex", "Codex CLI 0.181.0", "https://github.com/openai/codex/releases/tag/rust-v0.181.0")]
    assert "New sidebar & more" in got[0]["text"]

    def item(title):
        return newsfeeds.FeedItem(title=title, url=f"u/{title}", source="s", published=NOW, origin="feed")
    monkeypatch.setattr(newsfeeds, "_get", lambda url: None)
    monkeypatch.setattr(newsfeeds, "fetch_feed", lambda *a, **k: [item("0.181.0"), item("0.182.0-alpha.1")])
    assert [e["title"] for e in feature_tip.new_entries([], NOW)] == ["Codex CLI 0.181.0"]


def test_codex_tip_heading_and_sources(session):
    codex = next(f for f in feature_tip.catalog() if f["product"] == "Codex")
    tip = feature_tip.parse(_out(sources=["https://openai.com/a", "https://claude.com/a", "https://github.com/openai/codex/releases",
                                          "https://github.com/openai/codex-evil"]), [], codex)
    assert tip["urls"] == [codex["url"], "https://openai.com/a", "https://github.com/openai/codex/releases"]
    html = page.render({"AI": [], G: _items(session, tip)}, d=D, slot="morning", now=NOW)
    assert "今日のCodex Tips" in html and "今日のClaude Tips" not in html


def test_not_collected_but_always_displayed():
    assert genres.TIP_KEYS == [G] and G not in genres.SELECTABLE_KEYS
    assert G not in pipeline._with_always(["AI"]) and pipeline._with_always([]) == ["オープンモデル"]
    assert genres.display_genres(["AI"]) == ["AI", "オープンモデル", G]


def _items(session, tip):
    items, src = feature_tip.as_curated(tip, G)
    d = digest.ingest_curated(session, G, D, "morning", parse_curated(items), src)
    return digest.items_of_digest(session, d.id)


def test_line_row_detail_and_points(session):
    tip, _ = _gen(_out(title="プロジェクト"))
    its = _items(session, tip)
    news = digest.ingest_curated(session, "AI", D, "morning", parse_curated(
        [{"title": "ニュース", "summary": "s", "importance": "small", "score": 1}]), [])
    grouped = {"AI": digest.items_of_digest(session, news.id), G: its}
    [spec] = lc.digest_specs(grouped, digest_date=D, slot="morning", page_url="https://x.example/n/a")
    points = [c["contents"][1]["text"] for c in spec["contents"]["body"]["contents"] if c["type"] == "box"]
    assert points == ["ニュース"]          # Tips は要点の枠を使わず、ページの最後に載る
    html = page.render(grouped, d=D, slot="morning", now=NOW)
    last = html[html.index("今日のClaude Tips</h2>"):]
    assert "知っておくべき重要度 8/10" in last and "要約" in last and "ニュース</span>" not in last
    text = lc.detail_spec(its[0], f"20261229:morning:{G}:0")["text"]
    assert "知っておくべき重要度: 8/10\n理由" in text and tip["urls"][0] in text
    # 紹介だけの日でも組み立てが落ちない
    assert "プロジェクト" in lc.digest_specs({"AI": [], G: its}, digest_date=D, slot="morning", page_url="https://x.example/n/a")[0]["alt"]


@pytest.mark.parametrize("with_tip", [True, False, "broken"])
def test_ingest_cli(tmp_path, monkeypatch, session, with_tip):
    monkeypatch.setattr(pipeline, "init_db", lambda: None)
    monkeypatch.setattr(pipeline, "get_session", lambda: session)
    raw = {"date": D.isoformat(), "slot": "morning", "genres": {"AI": []}}
    (tmp_path / "raw").write_text(json.dumps(raw))
    (tmp_path / "cur").write_text(json.dumps({"genres": {"AI": []}}))
    tip, _ = _gen(_out())
    (tmp_path / "tip").write_text('{"title":"x"}' if with_tip == "broken" else json.dumps(tip))
    pipeline.cmd_ingest(SimpleNamespace(raw=tmp_path / "raw", curated=tmp_path / "cur", date=None, slot=None,
                                        tip=tmp_path / "tip" if with_tip else None))
    d = digest.get_genre_digest(session, G, D, "morning")
    assert d is not None and len(digest.items_of_digest(session, d.id)) == int(with_tip is True)
    assert feature_tip.load_state()["date"] == (D.isoformat() if with_tip is True else "")


def test_tip_alone_is_not_delivered_on_failed_day(session, messenger):
    """ニュースが全ジャンル0件(収集の失敗)の日は、紹介があっても送らない。ニュースのある日は、新着の無い購読者にも紹介を届ける。"""
    from xnewsbot.models import Subscriber
    from xnewsbot.scheduler import deliver_to_subscriber
    sub = Subscriber(line_user_id="U1", enabled_genres=["健康"], is_onboarded=True)
    session.add(sub)
    session.commit()
    tip, _ = _gen(_out())
    _items(session, tip)

    def push():
        return deliver_to_subscriber(session, sub, "morning", messenger=messenger, digest_date=D,
                                     now_local=NOW, skip_if_empty=True)
    assert push() == [] and sub.last_morning_on is None
    digest.ingest_curated(session, "AI", D, "morning", parse_curated([{"title": "n", "summary": "s"}]), [])
    assert push() and sub.last_morning_on == D


def test_codex_comes_after_two_claude_even_with_new_claude_features(monkeypatch):
    base = {"published": "2026-12-28T00:00:00+00:00"}
    claude = [{"product": "Claude", "title": f"c{i}", "url": f"{URL}{i}", **base} for i in range(4)]
    codex = {"product": "Codex", "title": "x", "url": "https://learn.chatgpt.com/docs/changelog#x", **base}
    feed = list(claude)
    monkeypatch.setattr(feature_tip, "new_entries", lambda seen, now=None: [e for e in feed if e["url"] not in seen])
    got, prompts = [], []
    for i in range(3):
        day = D + timedelta(days=i)
        feed[:] = claude[:i + 1] + ([codex] if i >= 1 else [])

        def run(prompt, timeout, i=i):
            prompts.append(prompt)
            return _out("new", url=claude[i]["url"]) if i < 2 else _out()
        tip = feature_tip.generate(day, run=run)
        feature_tip.save_state(tip, day)
        feature_tip.save_state(tip, day)   # 同じ日の取り込み直しは回数に数えない
        got.append(tip["product"])
    assert got == ["Claude", "Claude", "Codex"]
    assert codex["url"] in prompts[2] and claude[2]["url"] not in prompts[2]   # 2日目に選ばれなかった Codex の新着も残る
    st = feature_tip.load_state()
    assert st["recent"] == ["Claude", "Codex"] and claude[2]["url"] not in st["seen"]


@pytest.mark.parametrize("recent, product", [(["Claude"], "Claude"), (["Claude", "Claude"], "Codex")])
def test_short_intro_redo_keeps_product_and_order(recent, product):
    feature_tip.state_path().write_text(json.dumps({"date": "2026-12-28", "tip": {"id": "a"}, "recent": recent}))
    first, _ = _gen("壊れた出力")
    feature_tip.save_state(first, D)
    again, _ = _gen(_out())
    feature_tip.save_state(again, D)
    assert first["short"] and "short" not in again
    assert (again["product"], again["id"]) == (product, first["id"])
    assert feature_tip.load_state()["recent"] == [*recent, product][-2:]


def test_old_state_counts_as_claude():
    feature_tip.state_path().write_text(json.dumps({"date": "2026-12-29", "tip": {"id": "projects"}, "shown": {}}))
    assert feature_tip.load_state()["recent"] == ["Claude"]
