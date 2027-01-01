"""ニュースのページ(xnewsbot/page.py)のテスト。"""
from __future__ import annotations

import base64
import hashlib
import re
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from xnewsbot import digest, mockdata, page
from xnewsbot import line_client as lc
from xnewsbot.curator import parse_curated
from xnewsbot.models import NewsItem, Subscriber

from .conftest import curated_items, make_tweets

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import pipeline  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
D = date(2026, 6, 8)
NOW = datetime(2026, 6, 8, 8, 0, tzinfo=JST)


def _item(title="見出し", genre="AI", rank=0, big=False, **kw) -> NewsItem:
    return NewsItem(**{"genre": genre, "importance": "big" if big else "small", "rank": rank, "title": title,
                       "summary": "要約", "detail": "", "score": 50, "source_urls": [], "source_tweets": [], **kw})


def _render(grouped, **kw) -> str:
    return page.render(grouped, **{"d": D, "slot": "morning", "now": NOW, **kw})


def _ctx(market=None, schedule=None) -> dict:
    return page.market_context(market, schedule, NOW)


def _ev(at, label, name, **kw) -> dict:
    return {"at": at, "time_label": label, "kind": "indicator", "country": "US", "name": name,
            "forecast": "", "previous": "", "importance": 3, **kw}


# ---------------------------------------------------------------- URL と保存

def test_url_is_signed_per_subscriber_day_and_slot():
    """Worker(cloud/worker/src/page.ts)と同じ計算。値は cloud/worker/golden でも突き合わせる。"""
    url = page.page_url(3, D, "morning")
    assert re.fullmatch(r"https://[^/]+/n/20260608-morning-3-[0-9a-f]{32}", url)
    others = {page.page_url(4, D, "morning"), page.page_url(3, D, "evening"), page.page_url(3, date(2026, 6, 9), "morning")}
    assert len({u[-32:] for u in others | {url}}) == 4


def test_url_needs_the_secret(monkeypatch):
    monkeypatch.setattr(page, "get_settings", lambda: SimpleNamespace(line_channel_secret="", page_base_url="https://x"))
    with pytest.raises(RuntimeError):
        page.page_url(1, D, "morning")


def test_save_is_stable_and_skips_same_content(session):
    assert page.unpack(page.pack("日本語<b>")) == "日本語<b>" and page.pack("a") == page.pack("a")
    page.save(session, "page:x", "1")
    session.execute(text("UPDATE kv SET updated_at='目印'"))
    page.save(session, "page:x", "1")
    assert session.execute(text("SELECT updated_at FROM kv")).scalar() == "目印"   # 同じ中身なら書かない
    page.save(session, "page:x", "2")
    value, at = session.execute(text("SELECT value, updated_at FROM kv")).one()
    assert page.unpack(value) == "2" and at != "目印"


# ---------------------------------------------------------------- 記事

def test_sections_follow_genre_order_big_first_and_every_item_once():
    grouped = {"株": [_item("株の小", "株", 0), _item("株の大", "株", 1, big=True)], "テクノロジー": [],
               "AI": [_item(f"AI{i}", "AI", i) for i in range(40)]}
    html = _render(grouped)
    assert re.findall(r"<h2>(.+?)</h2>", html) == ["マーケット", "実用AI"]
    titles = re.findall(r'<span class="title">(.+?)</span>', html)
    assert titles == ["株の大", "株の小"] + [f"AI{i}" for i in range(40)]     # 件数が多くても省略しない
    assert "全42件" in html and "<span>40件</span>" in html
    assert f'id="a-{lc.title_hash("株の大")}"' in html          # 要点の行(?a=)から開く目印


def test_body_prefers_detail_and_falls_back_to_summary():
    html = _render({"AI": [_item("A", detail="長い解説", summary="短い要約A"), _item("B", rank=1, summary="短い要約B")]})
    assert "長い解説" in html and "短い要約A" not in html and "短い要約B" in html


def test_external_text_is_escaped_and_bad_links_are_not_links():
    bad = _item("<script>alert(1)</script>", detail='<img src=x onerror="a()">', source_tweets=[
        {"media": "悪い媒体", "url": "javascript:alert(1)"}, {"media": '"><b>', "url": 'https://e.com/"onclick="x'},
        {"media": "良い媒体", "url": "https://ok.example/1"}])
    html = _render({"AI": [bad]})
    assert "<script>alert" not in html and "<img" not in html and "<b>" not in html
    assert "javascript:" not in html and 'onclick="' not in html
    assert "悪い媒体" in html and '<a href="https://ok.example/1"' in html


def test_script_hash_in_csp_matches_the_script():
    """合わないとブラウザがスクリプトを止め、要点から記事が開かなくなる。"""
    html = _render({"AI": [_item()]})
    script = re.search(r"<script>(.*)</script>", html, re.S).group(1)
    assert f"'sha256-{base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()}'" in html


def test_sources_dedupe_and_time_in_local_timezone():
    it = _item(source_tweets=[{"media": "日経", "url": "https://a.example/1", "created_at": "2026-06-07T20:30:00+00:00"},
                              {"media": "日経", "url": "https://a.example/1"}, {"media": "ロイター", "url": "https://b.example"},
                              {"media": "AP", "url": "https://c.example"}])
    a = page._article(it, JST)
    assert [s["name"] for s in a["sources"]] == ["日経", "ロイター", "AP"]
    assert a["meta"] == "日経・ロイター ほか1件　6/8 05:30"
    same = _item(source_tweets=[{"media": "Claude 公式", "url": "https://a.example/1"}, {"media": "Claude 公式", "url": "https://a.example/2"}])
    assert page._article(same, JST)["meta"] == "Claude 公式"


def test_mock_page_shows_every_part():
    html = _render({"AI": [_item()]}, market=mockdata.MOCK_MARKET, schedule=mockdata.MOCK_SCHEDULE, notice="架空です")
    for s in ("架空です", "市況（前日終値）", "仮想通貨は直近値", "今日の予定", "米 FOMC 政策金利発表", "決算予定", "説明会",
              "決算サプライズ", "▲+14.8%", "▼-8.6%", "投資助言ではありません"):
        assert s in html, s
    assert "興味あり" not in html and "興味なし" not in html
    assert 'id="market"' not in _render({"AI": [_item()]})    # 何も取れなかった日は節ごと出さない


# ---------------------------------------------------------------- 市況・予定・決算

def test_market_rows():
    def m(label, close, kind, **kw):
        return {"label": label, "close": close, "kind": kind, **kw}
    rows = _ctx([m("日経平均", 45210.35, "index", change_pct=1.214), m("S&P500", 6512.4, "index", change_pct=-0.53),
                 m("ドル円", 149.5, "fx", change_pct=-0.001), m("米10年債", 4.25, "yield", change=0.03, change_pct=0.7),
                 m("ビットコイン", 118234.7, "crypto", change_pct=None), m("壊れた行", None, "index")])
    assert [(r["label"], r["value"], r["change"], r["trend"]) for r in rows["market"]] == [
        ("日経平均", "45,210", "+1.21%", "up"), ("S&P500", "6,512", "-0.53%", "down"),
        ("ドル円", "149.50円", "+0.00%", "flat"),         # -0.00 にしない
        ("米10年債", "4.25%", "+0.03pt", "up"), ("ビットコイン", "$118,235", "—", "flat")]
    assert rows["has_crypto"] is True


def test_broken_market_data_does_not_hide_the_news():
    html = _render({"AI": [_item("読みたい記事")]}, market=["壊れた形"])
    assert "読みたい記事" in html and 'id="market"' not in html


def test_schedule_sorted_and_past_removed():
    ctx = _ctx(schedule=[
        _ev(None, "未定", "時刻なし"), _ev("2026-06-09T03:00:00+09:00", "翌03:00", "FOMC"),
        _ev("2026-06-08T21:30:00+09:00", "21:30", "雇用統計", forecast="1%", previous="2%"),
        _ev("2026-06-08T07:00:00+09:00", "07:00", "過去"),
        _ev("2026-06-08T06:00:00+09:00", "昼ごろ", "日銀"),     # 近似の時刻は過ぎても3時間は出す
        _ev("2026-06-08T12:00:00+09:00", "12:00", "")])
    assert [(r["time"], r["name"], r["note"]) for r in ctx["schedule"]] == [
        ("昼ごろ", "日銀", ""), ("21:30", "雇用統計", "予想 1%　前回 2%"), ("翌03:00", "FOMC", ""), ("未定", "時刻なし", "")]


def test_earnings_grouped_for_japan_and_folded_for_us():
    def e(label, name, country="JP", **kw):
        return _ev(None, label, name, kind="earnings", country=country, **kw)
    ctx = _ctx(schedule=[e("引け後", f"US{i} 決算", "US") for i in range(10)] + [
        e("15:00", "A社（1）決算", session="intraday", star=True), e("15:00", "B社（2）決算", session="intraday"),
        e("16:00", "C ホールディングス（3）決算", session="after"),
        _ev(None, "未定", "D社（4）説明会", kind="ir", country="JP")])
    assert ctx["earnings_count"] == 14 and ctx["schedule"] == []
    assert [(g["title"], [(r["time"], r["name"]) for r in g["rows"]]) for g in ctx["earnings"][:3]] == [
        ("日本 場中（15:30まで・時刻は目安）", [("15:00", "★A社（1）、B社（2）")]),
        ("日本 引け後・時刻未定", [("16:00", "C HD（3）")]), ("日本 説明会", [("未定", "D社（4）")])]
    us = ctx["earnings"][3]
    assert us["title"] == "米国" and (len(us["rows"]), len(us["rest"])) == (8, 2)


def test_surprises_up_green_down_red_with_marks():
    def s(name, pct, country="JP"):
        return {"kind": "surprise", "country": country, "name": name, "move_pct": pct, "move_label": "PTS", "headline": "上方修正"}
    ctx = _ctx(schedule=[s("米社", 12, "US"), s("上げ", 14.84), s("下げ", -8.6), s("壊れ", None)] + [s(f"n{i}", 6) for i in range(5)])
    jp, us = ctx["surprises"]
    assert [(r["move"], r["trend"]) for r in jp["rows"][:2]] == [("▲+14.8%", "up"), ("▼-8.6%", "down")]
    assert (len(jp["rows"]), len(jp["rest"]), us["title"]) == (5, 2, "米国")
    css = (Path(page.__file__).parent / "templates/page.html").read_text()
    assert ".moves .up { color: var(--gain); }" in css and ".moves .down { color: var(--up); }" in css


# ---------------------------------------------------------------- pipeline.py pages

def test_pages_command_builds_only_for_undelivered(session, monkeypatch, capsys):
    today = datetime.now(JST).date()
    digest.ingest_curated(session, "AI", today, "morning", parse_curated(curated_items(1, 1)), make_tweets(3))
    digest.ingest_curated(session, "競合", today, "morning", parse_curated([
        {"title": "非公開の動き", "summary": "s", "importance": "small", "score": 1}]), [])
    for uid, genres, last in (("U1", ["AI"], None), ("U2", ["AI", "競合"], None), ("U3", ["AI"], today)):
        session.add(Subscriber(line_user_id=uid, enabled_genres=genres, is_onboarded=True, last_morning_on=last))
    session.commit()
    monkeypatch.setattr(pipeline, "init_db", lambda: None)
    monkeypatch.setattr(pipeline, "get_session", lambda: session)
    pipeline.cmd_pages(SimpleNamespace(slot="morning", user=None, date=None))
    pages = {k: page.unpack(v) for k, v in session.execute(text("SELECT key, value FROM kv"))}
    assert sorted(pages) == [f"page:{today:%Y%m%d}:morning:{i}" for i in (1, 2)]
    assert ["非公開の動き" in pages[k] for k in sorted(pages)] == [False, True]   # 選んだ人のページにだけ入る
    assert "/n/" not in capsys.readouterr().err       # 開くための URL をログに残さない
    pipeline.cmd_pages(SimpleNamespace(slot="morning", user="U3", date=None))   # 今すぐ配信(個人)は配信済みでも作る
    assert session.execute(text("SELECT count(*) FROM kv")).scalar() == 3
    pipeline.cmd_pages(SimpleNamespace(slot="evening", user="U3", date=None))    # 記事の無い回は作らない
    assert session.execute(text("SELECT count(*) FROM kv")).scalar() == 3
    with pytest.raises(SystemExit):
        pipeline.cmd_pages(SimpleNamespace(slot="morning", user="いない", date=None))
