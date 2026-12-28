from __future__ import annotations

import json
import re

import pytest
from datetime import date, datetime
from zoneinfo import ZoneInfo

from xnewsbot import line_client as lc
from xnewsbot.models import NewsItem

JST = ZoneInfo("Asia/Tokyo")
D = date(2026, 6, 8)  # 月曜
NOW = datetime(2026, 6, 8, 8, 0, tzinfo=JST)
DETAIL_RE = re.compile(r"^detail:(\d+|None|\d{8}:(morning|evening):[^:]+:\d+)$")
RATE_RE = re.compile(r"^rate:\d{8}:(morning|evening):[^:]+:[0-9a-f]{8}$")  # 評価は見出しハッシュで引く


def _big(genre: str = "AI", rank: int = 0, score: int = 80, title: str = "大きな出来事") -> NewsItem:
    return NewsItem(genre=genre, importance="big", rank=rank, title=title, score=score,
                    summary="重要な要約", source_urls=["https://x.com/u/status/1"],
                    source_tweets=[{"author": "u", "url": "https://x.com/u/status/1", "views": 9000}],
                    top_view_count=9000)


def _small(i: int, genre: str = "株", score: int = 40) -> NewsItem:
    return NewsItem(genre=genre, importance="small", rank=i, title=f"小さな話題{i}", score=score,
                    summary="小要約", source_urls=[f"https://x.com/u/status/{i}"],
                    source_tweets=[{"author": "v", "url": f"https://x.com/u/status/{i}", "views": 100}],
                    top_view_count=100)


def _texts(node) -> list[str]:
    return [n["text"] for n in lc._text_nodes(node)]


def _actions(node) -> list[dict]:
    found: list[dict] = []
    if isinstance(node, dict):
        if isinstance(node.get("action"), dict):
            found.append(node["action"])
        for v in node.values():
            found += _actions(v)
    elif isinstance(node, list):
        for v in node:
            found += _actions(v)
    return found


def _point_titles(bubble: dict) -> list[str]:
    """要点カードの要点行(数字+ジャンル+見出し)の見出しだけを順に取り出す。"""
    out = []
    for c in bubble["body"]["contents"]:
        if c.get("type") == "box" and c.get("action", {}).get("type") == "postback":
            out.append(c["contents"][1]["contents"][1]["text"])
    return out


def _bytes(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _unstack(bubble: dict) -> list[dict]:
    """縦に積んだ1枚のバブル(_stack)を、カード相当(body を持つ dict)の列に戻す。
    ジャンルのカードに色帯のヘッダーは無い(11-20 廃止)ので、各段は body 1つだけ。
    積んでいない単体のバブルはそのまま1枚として返す。"""
    if bubble["body"].get("paddingAll") != "0px":
        return [bubble]
    cards = []
    for sec in bubble["body"]["contents"]:
        if sec.get("type") != "box":  # separator
            continue
        (body,) = sec["contents"]
        cards.append({"body": body})
    return cards


def _carousels(specs: list[dict]) -> list[dict]:
    """2通目以降の各メッセージを、カードの列を持つ {"contents": [...]} に(1通目は含めない)。"""
    return [{"contents": _unstack(s["contents"])} for s in _genre_specs(specs) if s["type"] == "flex"]


def _genre_specs(specs: list[dict]) -> list[dict]:
    """ジャンルの通だけ(1通目と、2通目に独立したマーケットを除く)。"""
    return specs[2:] if len(specs) > 1 and specs[1].get("alt") == lc.MARKET_ALT else specs[1:]


def test_genre_select_marks_selected():
    spec = lc.genre_select_spec(["AI"])
    labels = [q["label"] for q in spec["quick_reply"]]
    assert any(l.startswith("✓") and "AI" in l for l in labels)
    assert any(l.startswith("＋") for l in labels)


# ---- 1通目(要点とマーケットの2枚) ----

def _summary(specs: list[dict]) -> dict:
    """1通目の要点カード(マーケットが無い日は1通目がこのバブルだけ)。"""
    return _unstack(specs[0]["contents"])[0]


def _market(specs: list[dict]) -> dict | None:
    """マーケットカード(1通目の要点の下、入らない日は独立した2通目。無ければ None)。"""
    if len(specs) > 1 and specs[1].get("alt") == lc.MARKET_ALT:
        return _unstack(specs[1]["contents"])[0]
    cards = _unstack(specs[0]["contents"])
    return cards[1] if len(cards) > 1 else None


def _cards(specs: list[dict]) -> list[tuple[int, dict]]:
    """2通目以降のカードを (メッセージ番号(1始まり), バブル) で順に。"""
    gs = _genre_specs(specs)
    return [(no, b) for no, s in enumerate(gs, len(specs) - len(gs) + 1) for b in _unstack(s["contents"])]


def _headings(node) -> list[tuple[str, str]]:
    """カード内のジャンル見出し(先頭の左寄せ色文字 xs/bold + 次要素が separator)を (文字, 色) で順に返す。
    B1: 色帯ヘッダーも 20px 四角バッジも使わず、ジャンルの最初のページ先頭に色文字テキスト1行＋細線1本だけ。"""
    out: list[tuple[str, str]] = []
    if isinstance(node, dict):
        if node.get("type") == "bubble" and isinstance(node.get("body"), dict):
            for c in _unstack(node):
                body = c["body"]["contents"]
                if (len(body) >= 2 and body[0].get("type") == "text"
                        and body[0].get("size") == "xs" and body[0].get("weight") == "bold"
                        and body[1].get("type") == "separator"):
                    out.append((body[0]["text"], body[0]["color"]))
        elif "body" in node and isinstance(node["body"], dict):
            body = node["body"]["contents"]
            if (len(body) >= 2 and body[0].get("type") == "text"
                    and body[0].get("size") == "xs" and body[0].get("weight") == "bold"
                    and body[1].get("type") == "separator"):
                out.append((body[0]["text"], body[0]["color"]))
    return out


def _genre(bubble: dict) -> str | None:
    """カードのジャンル(表示名)。ヘッダーも、続きのページには印も無いので、行の「詳細」postback
    (detail:日付:slot:ジャンル:番号)から読む。1枚のカードに2ジャンルは混ざらない。注記だけのカードは None。"""
    keys = {d.split(":")[3] for d in _bubble_datas(bubble) if d.count(":") == 4}
    assert len(keys) <= 1, keys
    return lc._genre_label(next(iter(keys))) if keys else None


def _count(bubble: dict) -> int:
    """カードに載った記事数(「詳細」postback の数)。件数の表示は無くなったので実物の数で数える。"""
    return len(_bubble_datas(bubble))


def _where(specs: list[dict]) -> dict[str, list[int]]:
    """ジャンル名 -> そのジャンルのカードが実際に載ったメッセージ番号(1始まり・昇順)。
    目次を廃止したので、ジャンルがどの通に載るかはメッセージの実物で確かめる。"""
    where: dict[str, list[int]] = {}
    for no, b in _cards(specs):
        g = _genre(b)
        if g is not None:
            nos = where.setdefault(g, [])
            if no not in nos:
                nos.append(no)
    return where


def test_digest_specs_summary_then_genre_cards():
    # B1: 灰色札・注目/その他小見出し・20pxバッジ・›・評価する・通常時の残り使用量なし。
    # big 0件の株も強制昇格しない。
    grouped = {"ロボティクス": [], "AI": [_big()], "株": [_small(0), _small(1)]}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW,
                            x_usage={"used": 9870, "remaining": 3_040_677})
    assert [s["type"] for s in specs] == ["flex", "flex", "flex"]  # 要点 + 1ジャンル1通
    summary = specs[0]["contents"]
    assert summary["type"] == "bubble" and summary["size"] == "giga"  # マーケットが無い日は1枚
    texts = _texts(summary)
    # 1通目は 見出し → 計N件 → 今日の要点。目次も通常の残り使用量も出さない
    assert texts[:3] == ["6月8日(月) 朝のニュース", "計3件", "今日の要点"]
    assert "目次" not in texts and not any(t.startswith("→") for t in texts)
    assert "残り使用量" not in texts
    assert lc.MARKET_HINT not in texts
    assert _where(specs) == {"実用AI": [2], "マーケット": [3]}  # 0件のジャンルは通を作らない

    ai, st = specs[1]["contents"], specs[2]["contents"]
    assert ai["type"] == st["type"] == "bubble"  # カルーセルでなく縦に長い1枚
    ai_cards, st_cards = _unstack(ai), _unstack(st)
    # 色帯ヘッダーも 20px バッジも無い。先頭に小さな色文字のジャンル見出し＋細線1本だけ
    assert "header" not in ai and "header" not in st
    assert not any(re.search(r"\d+件", t) for t in _texts(ai) + _texts(st))
    assert [(_genre(b), _count(b)) for b in ai_cards + st_cards] == [("実用AI", 1), ("マーケット", 2)]
    assert _headings(ai_cards[0]) == [("実用AI", "#4F46E5")]
    assert _headings(st_cards[0]) == [("マーケット", "#0F766E")]
    assert specs[1]["alt"] == "実用AI 1件｜大きな出来事"
    assert specs[2]["alt"] == "マーケット 2件｜小さな話題0"
    stock = _texts(st_cards[0]["body"])
    assert "注目" not in stock and "その他の見出し" not in stock
    assert stock.index("マーケット") < stock.index("小さな話題0") < stock.index("小さな話題1")


def test_heading_same_without_greeting_and_evening_word():
    grouped = {"AI": [_big()]}
    a = lc.digest_specs(grouped, greeting=True, slot="evening", digest_date=D, now=NOW)
    b = lc.digest_specs(grouped, greeting=False, slot="evening", digest_date=D, now=NOW)
    assert _texts(a[0]["contents"])[0] == _texts(b[0]["contents"])[0] == "6月8日(月) 夜のニュース"
    assert a[0]["alt"].startswith("夜のニュース｜大きな出来事")


def test_points_order_big_by_score_then_small():
    """要点に入る常時ジャンルは無いので、big を score 降順 → small を score 降順。"""
    assert lc.ALWAYS_KEYS == ["オープンモデル", "今日のTips"]  # Tips は要点に入れない(test_feature_tip.py)
    grouped = {
        "AI": [_big("AI", 0, score=70, title="AI大"), _small(1, "AI", score=90)],
        "株": [_big("株", 0, score=85, title="株大"), _small(1, "株", score=60)],
        "テクノロジー": [_big("テクノロジー", 0, score=70, title="テック大"),
                       _small(1, "テクノロジー", score=60)],
        "ロボティクス": [_big("ロボティクス", 0, score=10, title="話題大")],
    }
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    # big を score 降順(同点はジャンル順) → small を score 降順、最大5本
    assert _point_titles(_summary(specs)) == ["株大", "AI大", "テック大", "話題大", "小さな話題1"]
    rows = [c for c in _summary(specs)["body"]["contents"]
            if c.get("type") == "box" and c.get("action")]
    assert rows[0]["contents"][0] == {"type": "text", "text": "1", "size": "sm", "weight": "bold",
                                      "color": "#0F766E", "flex": 0}
    assert rows[4]["contents"][1]["contents"][0]["text"] == "実用AI"  # small は AI(90)が株・テック(60)より上


def test_points_exclude_paper_genre_even_when_filling_with_small():
    """private のジャンル(競合)は要点に入れない(big が足りず small で埋めるときも、score が高くても使わない)。"""
    grouped = {"AI": [_big("AI", 0, score=70, title="AI大"), _small(1, "AI", score=30)],
               "競合": [_small(i, "競合", score=55) for i in range(5)]}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    assert _point_titles(_summary(specs)) == ["AI大", "小さな話題1"]


def test_empty_note_line_in_first_message():
    """今日のダイジェストが0件だったジャンルは、empty_note があれば1通目の末尾に小さく1行出す。"""
    grouped = {"AI": [_big("AI", 0, title="AI大")], "競合": [], "株": []}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW, empty_genres=["競合", "株"])
    note = next(n for n in lc._text_nodes(_summary(specs)["body"]) if n["text"] == "競合 新しい動きなし")
    assert note["size"] == "xxs"
    assert not any(n["text"].startswith("株 ") for n in lc._text_nodes(_summary(specs)["body"]))  # empty_note 無し
    assert len(specs) == 2      # 0件のジャンルの通は増えない
    plain = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    assert "競合 新しい動きなし" not in _texts(_summary(plain))


def test_points_always_genre_first_when_configured(monkeypatch):
    """常時ジャンル(selectable=false)を将来また置いたときは、その big を score に関係なく先頭に。"""
    monkeypatch.setattr(lc, "ALWAYS_KEYS", ["ロボティクス"])
    grouped = {"AI": [_big("AI", 0, score=70, title="AI大")],
               "ロボティクス": [_big("ロボティクス", 0, score=10, title="話題大")]}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    assert _point_titles(_summary(specs)) == ["話題大", "AI大"]


def test_alt_text_first_point_and_count():
    grouped = {"AI": [_big(title="見出しA")], "株": [_small(0), _small(1)]}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    assert specs[0]["alt"] == "朝のニュース｜見出しA ほか2件"
    long = {"AI": [_big(title="長" * 1000)]}
    specs = lc.digest_specs(long, slot="morning", digest_date=D, now=NOW)
    assert all(len(s["alt"]) <= 400 for s in specs)


def test_market_block_format_sign_unit_color():
    market = [
        {"key": "nikkei", "label": "日経平均", "close": 45210.35, "change": 540.1,
         "change_pct": 1.214, "asof": "2026-06-05", "kind": "index"},
        {"key": "sp500", "label": "S&P500", "close": 6512.4, "change": -34.7,
         "change_pct": -0.53, "asof": "2026-06-05", "kind": "index"},
        {"key": "usdjpy", "label": "ドル円", "close": 149.5, "change": 0.0,
         "change_pct": -0.001, "asof": "2026-06-05", "kind": "fx"},
        {"key": "us10y", "label": "米10年債", "close": 4.25, "change": 0.03,
         "change_pct": 0.71, "asof": "2026-06-05", "kind": "yield"},
    ]
    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, market=market, now=NOW)
    assert len(_unstack(specs[0]["contents"])) == 2  # 要点の下にマーケットを積んだ1枚
    assert specs[0]["contents"]["type"] == "bubble"
    body = _market(specs)["body"]["contents"]
    assert _texts(body)[:2] == ["マーケット", "市況（前日終値）"]
    rows = [c for c in body if c.get("type") == "box" and not c.get("action")]
    got = [[(t["text"], t["color"]) for t in r["contents"]] for r in rows]
    assert got == [
        [("日経平均", "#555555"), ("45,210", "#222222"), ("+1.21%", "#C62828")],
        [("S&P500", "#555555"), ("6,512", "#222222"), ("-0.53%", "#1565C0")],
        [("ドル円", "#555555"), ("149.50円", "#222222"), ("+0.00%", "#888888")],  # -0.00 にしない
        [("米10年債", "#555555"), ("4.25%", "#222222"), ("+0.03pt", "#C62828")],
    ]
    blob = json.dumps(specs, ensure_ascii=False)
    assert "▲" not in blob and "▼" not in blob  # ▲▼ は決算サプライズだけ
    # 要点カードには市況を出さず、右のカードへの案内だけ
    assert "市況（前日終値）" not in _texts(_summary(specs))
    assert lc.MARKET_HINT in _texts(_summary(specs))


def test_no_market_card_when_empty():
    for market, schedule in (([], None), (None, []), ([], [_ev("2026-06-08T07:00:00+09:00", "07:00", "過去")])):
        specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, market=market,
                                schedule=schedule, now=NOW)
        assert specs[0]["contents"]["type"] == "bubble"
        texts = _texts(specs[0]["contents"])
        assert "マーケット" not in texts and lc.MARKET_HINT not in texts and ADVICE_NOTE not in texts


CRYPTO_NOTE = "仮想通貨は直近値・24時間比"
ADVICE_NOTE = "評価は一般的な傾向で、投資助言ではありません"
_NIKKEI = {"key": "nikkei", "label": "日経平均", "close": 45210.35, "change": 540.1,
           "change_pct": 1.21, "asof": "2026-06-05", "kind": "index"}


def _section(bubble: dict | None, heading: str) -> list[dict]:
    """カードで見出し heading の後ろ、次の区切り線までの要素(カードが無ければ空)。"""
    if bubble is None:
        return []
    body = bubble["body"]["contents"]
    start = next((i for i, c in enumerate(body) if c.get("text") == heading), None)
    if start is None:
        return []
    out = []
    for c in body[start + 1:]:
        if c["type"] == "separator" or c.get("text") == ADVICE_NOTE:
            break
        out.append(c)
    return out


def test_market_crypto_row_in_dollars_with_note():
    market = [_NIKKEI,
              {"key": "btc", "label": "ビットコイン", "close": 118234.7, "change": 2668.1,
               "change_pct": 2.31, "asof": "2026-06-08T07:50:00+09:00", "kind": "crypto"},
              {"key": "eth", "label": "イーサリアム", "close": 4321.8, "change": -52.4,
               "change_pct": -1.2, "asof": "2026-06-08T07:50:00+09:00", "kind": "crypto"}]
    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, market=market, now=NOW)
    sec = _section(_market(specs), "市況（前日終値）")
    rows = [_texts(c) for c in sec if c["type"] == "box"]
    assert rows == [["日経平均", "45,210", "+1.21%"],
                    ["ビットコイン", "$118,235", "+2.31%"],
                    ["イーサリアム", "$4,322", "-1.20%"]]
    # 注記は市況ブロックの末尾(最後の行の直後)に1つだけ
    last_row = max(i for i, c in enumerate(sec) if c["type"] == "box")
    assert sec[last_row + 1]["text"] == CRYPTO_NOTE and sec[last_row + 1]["size"] == "xxs"
    assert _texts(specs[0]["contents"]).count(CRYPTO_NOTE) == 1
    # 仮想通貨が無ければ注記は出さない
    plain = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, market=[_NIKKEI], now=NOW)
    assert CRYPTO_NOTE not in _texts(plain[0]["contents"])


def _ev(at, label: str, name: str, **kw) -> dict:
    ev = {"at": at, "time_label": label, "kind": "indicator", "country": "US", "name": name,
          "forecast": "", "previous": "", "result": "", "importance": 3}
    ev.update(kw)
    return ev


def _schedule_lines(specs: list[dict], heading: str = "今日の予定") -> list[tuple[str, list[str]]]:
    """マーケットカードの予定(または注目決算)の各行を (時刻, [名前, 予想・前回]) に。"""
    return [(c["contents"][0]["text"], _texts(c["contents"][1]))
            for c in _section(_market(specs), heading) if c["type"] == "box"]


def test_schedule_block_order_past_and_figures():
    schedule = [
        _ev(None, "未定", "時刻未定A"),
        _ev("2026-06-08T21:30:00+09:00", "21:30", "米 雇用統計", forecast="3.0%", previous="2.9%"),
        _ev("2026-06-08T07:59:00+09:00", "07:59", "過ぎた予定"),          # now より前は出さない
        _ev("2026-06-08T08:00:00+09:00", "08:00", "ちょうど今", previous="1.0%"),
        _ev(None, "寄り前", "時刻未定B", forecast="10円"),
        _ev("2026-06-09T03:00:00+09:00", "翌03:00", "FOMC"),
        _ev("2026-06-08T00:00:00+00:00", "09:00", "UTC表記"),            # = 09:00 JST
    ]
    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, schedule=schedule,
                            now=NOW)
    assert _schedule_lines(specs) == [
        ("08:00", ["ちょうど今", "前回 1.0%"]),
        ("09:00", ["UTC表記"]),
        ("21:30", ["米 雇用統計", "予想 3.0%｜前回 2.9%"]),
        ("翌03:00", ["FOMC"]),
        ("未定", ["時刻未定A"]),          # at が無い予定は最後、元の順のまま
        ("寄り前", ["時刻未定B", "予想 10円"]),
    ]
    # 見出しは市況と同じ体裁で、前に区切り線
    body = _market(specs)["body"]["contents"]
    i = next(k for k, c in enumerate(body) if c.get("text") == "今日の予定")
    assert body[i - 1]["type"] == "separator"
    assert (body[i]["size"], body[i]["weight"]) == ("sm", "bold")


def test_schedule_block_max_12_and_none_when_empty():
    timed = [_ev(f"2026-06-08T{9 + k:02d}:00:00+09:00", f"{9 + k:02d}:00", f"予定{k:02d}")
             for k in range(13)]
    untimed = [_ev(None, "未定", f"未定{k}") for k in range(3)]
    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D,
                            schedule=untimed + timed, now=NOW)
    lines = _schedule_lines(specs)
    assert [names[0] for _t, names in lines] == [f"予定{k:02d}" for k in range(12)]
    # 0件・全部過ぎた予定ならブロックごと出さない
    for sched in ([], None, [_ev("2026-06-08T07:00:00+09:00", "07:00", "過去")]):
        s = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, schedule=sched, now=NOW)
        assert "今日の予定" not in _texts(s[0]["contents"])


def test_advice_note_at_end_of_market_card_only_when_shown():
    future = [_ev("2026-06-08T21:30:00+09:00", "21:30", "米 雇用統計")]
    past = [_ev("2026-06-08T07:00:00+09:00", "07:00", "過去")]
    cases = [([_NIKKEI], None, True), ([], future, True), ([_NIKKEI], future, True),
             ([], None, False), (None, past, False)]
    for market, schedule, shown in cases:
        specs = lc.digest_specs({"AI": [_big()], "株": [_small(0)]}, slot="morning", digest_date=D,
                                market=market, schedule=schedule, now=NOW)
        assert (ADVICE_NOTE in _texts(specs[0]["contents"])) is shown, (market, schedule)
        if shown:  # マーケットカードの末尾に極小で
            last = _market(specs)["body"]["contents"][-1]
            assert (last["text"], last["size"]) == (ADVICE_NOTE, "xxs")
            assert ADVICE_NOTE not in _texts(_summary(specs))


# ---- 決算予定・決算サプライズ ----

def _earn(country: str, name: str, label: str, at=None, **kw) -> dict:
    ev = {"at": at, "time_label": label, "kind": "earnings", "country": country, "name": name,
          "forecast": "", "previous": "", "result": "", "importance": 3, "notable": True}
    ev.update(kw)
    return ev


def _surp(country: str, name: str, pct, label: str, headline: str = "") -> dict:
    return {"kind": "surprise", "country": country, "name": name, "move_pct": pct,
            "move_label": label, "headline": headline, "at": None, "time_label": "",
            "forecast": "", "previous": "", "result": "", "importance": 3}


def test_earnings_section_by_country_without_trailing_word():
    schedule = [
        _ev("2026-06-08T21:30:00+09:00", "21:30", "米 雇用統計"),
        _earn("US", "Apple（AAPL）決算", "引け後"),
        _earn("JP", "トヨタ自動車（7203）決算", "15:00", at="2026-06-08T15:00:00+09:00",
              session="intraday", star=True),
        _earn("JP", "過ぎた会社（1111）決算", "07:00", at="2026-06-08T07:00:00+09:00",
              session="intraday"),  # 過ぎたら出さない
        _earn("JP", "ソニーグループ（6758）決算", "未定", session="unknown"),
    ]
    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, schedule=schedule, now=NOW)
    # 決算は今日の予定には出さない
    assert [n[0] for _t, n in _schedule_lines(specs)] == ["米 雇用統計"]
    sec = _section(_market(specs), "決算予定")
    assert [c.get("text") if c["type"] == "text" else _texts(c) for c in sec] == [
        "日本", "場中（〜15:30・時刻は目安）", ["15:00", "★トヨタ自動車（7203）"],
        "引け後・時刻未定", ["未定", "ソニーグループ（6758）"],
        "米国", ["引け後", "Apple（AAPL）"],
    ]
    texts = _texts(_market(specs))
    assert texts.index("今日の予定") < texts.index("決算予定") < texts.index(ADVICE_NOTE)


def test_jp_earnings_grouped_by_time_with_ir_and_overflow():
    """日本は時刻ごとに1行(社名を「、」でつなぐ・HD/FG に縮める)、説明会は別の小見出し。
    社名が JP_EARNINGS_NAMES_MAX を超えた分だけ「ほか N 社」。"""
    at = "2026-06-08T13:00:00+09:00"
    schedule = [
        _earn("JP", "三菱UFJフィナンシャル・グループ（8306）決算", "13:00", at=at, session="intraday"),
        _earn("JP", "ソフトバンクグループ（9984）決算", "13:00", at=at, session="intraday"),
        _earn("JP", "前回の会社ホールディングス（2000）決算", "前回13:00", at=at, session="intraday"),
        _earn("JP", "引け後の会社（3000）決算", "16:00", at="2026-06-08T16:00:00+09:00", session="after"),
        {**_earn("JP", "データセクション（3905）説明会", "未定", session="unknown"), "kind": "ir"},
    ]
    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, schedule=schedule, now=NOW)
    sec = _section(_market(specs), "決算予定")
    assert [c.get("text") if c["type"] == "text" else _texts(c) for c in sec] == [
        "日本", "場中（〜15:30・時刻は目安）",
        ["13:00", "三菱UFJフィナンシャル・グループ（8306）、ソフトバンクグループ（9984）"],
        ["前回13:00", "前回の会社HD（2000）"],
        "引け後・時刻未定", ["16:00", "引け後の会社（3000）"],
        "説明会", ["未定", "データセクション（3905）"],
    ]
    # 説明会は今日の予定には出さない
    assert _schedule_lines(specs) == []
    many = [_earn("JP", f"社{k}（{1000 + k}）決算", "13:00", at=at, session="intraday")
            for k in range(lc.JP_EARNINGS_NAMES_MAX + 7)]
    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, schedule=many, now=NOW)
    sec = _section(_market(specs), "決算予定")
    assert sec[-1]["text"] == "ほか 7 社"   # 黙って消さない
    assert _texts(sec[2])[1].count("、") == lc.JP_EARNINGS_NAMES_MAX - 1


def test_surprise_section_up_green_down_red_jp_first():
    schedule = [
        _surp("US", "Nike（NKE）", -8.6, "時間外"),
        _surp("JP", "グラファイトデザイン（7847）", 14.8, "PTS", headline="今期経常を上方修正"),
        _surp("JP", "下げ会社（2222）", -5.04, "PTS"),
        _surp("US", "壊れた行", None, "当日"),             # 騰落率が無い行は出さない
    ]
    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, schedule=schedule, now=NOW)
    sec = _section(_market(specs), "決算サプライズ")
    assert [c.get("text") if c["type"] == "text" else _texts(c) for c in sec] == [
        "日本",
        ["▲ +14.8%", "グラファイトデザイン（7847）", "PTS", "今期経常を上方修正"],
        ["▼ -5.0%", "下げ会社（2222）", "PTS"],
        "米国",
        ["▼ -8.6%", "Nike（NKE）", "時間外"],
    ]
    rows = [c for c in sec if c["type"] == "box"]
    assert rows[0]["contents"][0]["contents"][0]["color"] == lc.SURPRISE_UP_COLOR
    assert rows[1]["contents"][0]["contents"][0]["color"] == lc.SURPRISE_DOWN_COLOR
    assert rows[0]["contents"][1]["size"] == "xxs"  # 見出しは小さく2行目
    # サプライズは今日の予定にも決算予定にも出さない
    assert _section(_market(specs), "今日の予定") == [] and _section(_market(specs), "決算予定") == []


def test_earnings_and_surprise_hidden_when_empty():
    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, market=[_NIKKEI],
                            schedule=[_ev("2026-06-08T21:30:00+09:00", "21:30", "米 雇用統計"),
                                      _surp("JP", "壊れた行", "x", "PTS")], now=NOW)
    texts = _texts(_market(specs))
    assert "今日の予定" in texts
    assert "決算予定" not in texts and "決算サプライズ" not in texts
    # 決算・サプライズだけでもマーケットカードは出る
    only = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D,
                           schedule=[_surp("US", "Nike（NKE）", 3.2, "当日")], now=NOW)
    assert _texts(_market(only))[:2] == ["マーケット", "決算サプライズ"]


def test_new_genre_colors_use_genre_label():
    grouped = {"暗号資産": [_big("暗号資産")], "ロボティクス": [_big("ロボティクス")]}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    cards = [b for _no, b in _cards(specs)]
    # 過去記事でもラベルと色が保たれる(暗号資産の表示名は仮想通貨)
    assert [_headings(b) for b in cards] == [[("仮想通貨", "#B45309")], [("ロボティクス", "#6D28D9")]]
    assert lc._genre_label("暗号資産") == "仮想通貨"


def test_removed_genre_past_items_render_with_other_color():
    """廃止したジャンル(特大)の過去記事でも落ちない: ラベルは DB の名前のまま・色は OTHER_COLOR・
    詳細タップのキーもそのジャンル名。"""
    assert "特大" not in lc.GENRES
    grouped = {"特大": [_big("特大", 0, title="過去の特大")], "AI": [_big("AI", 0)]}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    _check_limits_and_coverage(grouped, specs)
    card = _unstack(specs[1]["contents"])[0]
    assert _headings(card) == [("特大", lc.OTHER_COLOR)] and _count(card) == 1
    assert "detail:20260608:morning:特大:0" in _bubble_datas(card)
    assert lc.detail_spec(grouped["特大"][0])["text"].startswith("【特大】過去の特大")


def test_digest_specs_empty():
    specs = lc.digest_specs({"AI": []}, greeting=True)
    assert len(specs) == 1 and specs[0]["type"] == "text"


# ---- ジャンルごとのカード ----

def test_big_block_is_title_only_with_meta_and_detail_tap():
    # B1: 重要(big)も白背景フラット行(灰色札なし・›なし・評価するなし)。太字の見出し(2行まで)+出典・時刻だけ。
    item = _big()
    item.id = 42
    item.source_tweets = [
        {"author": "nikkei", "media": "日経", "kind": "news", "url": "https://a/1",
         "created_at": "2026-06-07T20:00:00+00:00"},          # NOW(=6/7 23:00 UTC)の3時間前
        {"author": "bb", "media": "Bloomberg", "kind": "news", "url": "https://a/2",
         "created_at": "2026-06-07T19:00:00+00:00"},
        {"author": "nikkei", "media": "日経", "kind": "news", "url": "https://a/3"},  # 重複は1つに
        {"author": "x1", "kind": "x", "url": "https://x.com/x1/status/1"},          # 旧データ: @author
        {"author": "x2", "kind": "x", "url": "https://x.com/x2/status/2"},
    ]
    specs = lc.digest_specs({"AI": [item]}, greeting=False, now=NOW)
    bubble = _unstack(specs[1]["contents"])[0]
    texts = _texts(bubble["body"])
    assert texts == ["実用AI", "大きな出来事", "日経・Bloomberg ほか2件・3時間前"]
    assert _headings(bubble) == [("実用AI", "#4F46E5")]
    assert "重要な要約" not in texts and "詳細を読む" not in texts and "元記事" not in texts
    assert "›" not in texts and "評価する" not in texts
    acts = _actions(bubble["body"])
    detail = {"type": "postback", "data": "detail:42", "displayText": "詳細: 大きな出来事"}
    assert acts == [detail]
    row = [c for c in bubble["body"]["contents"] if c.get("action")][0]
    assert row["action"] == detail and "backgroundColor" not in row  # 灰色札なし
    title = row["contents"][0]
    assert (title["size"], title["weight"], title["color"], title["maxLines"]) == ("sm", "bold", lc.TITLE_COLOR, 2)
    assert '"width": "20px"' not in json.dumps(bubble)
    assert '"width": "4px"' not in json.dumps(bubble)
    detail_text = lc.detail_spec(item)["text"]
    assert "重要な要約" in detail_text and "https://a/1" in detail_text  # 要約・出典 URL は詳細側にある


def test_small_rows_listed_with_label_and_meta():
    big = _big("株", 0)
    s0, s1 = _small(1), _small(2)
    s0.source_tweets = [{"author": "v", "kind": "x", "url": "u",
                         "created_at": "2026-06-05T23:00:00+00:00"}]  # NOW の2日前
    specs = lc.digest_specs({"株": [big, s0, s1]}, slot="morning", digest_date=D, now=NOW)
    assert len(specs) == 2
    bubble = _unstack(specs[1]["contents"])[0]
    assert _genre(bubble) == "マーケット" and _count(bubble) == 3
    assert _headings(bubble) == [("マーケット", "#0F766E")]
    body = bubble["body"]["contents"]
    assert "@v・2日前" in _texts(body)
    rows = [c for c in body if c.get("type") == "box" and c.get("action")]
    big_row, smalls = rows[0], rows[1:]
    assert big_row["action"]["data"] == "detail:20260608:morning:株:0"
    assert [c["action"]["data"] for c in smalls] == ["detail:20260608:morning:株:1",
                                                    "detail:20260608:morning:株:2"]
    assert "›" not in _texts(body) and "評価する" not in _texts(body) and "小要約" not in _texts(body)
    assert "注目" not in _texts(body) and "その他の見出し" not in _texts(body)
    # 重要(big)=太字、通常(small)=細字。境目だけ濃い細線(TIER_RULE_COLOR)が入る
    assert big_row["contents"][0].get("weight") == "bold"
    assert all("weight" not in r["contents"][0] for r in smalls)
    assert body[body.index(smalls[0]) - 1] == {"type": "separator", "margin": "md", "color": lc.TIER_RULE_COLOR}
    # small 1件だけのジャンルは強制的に big に上げず細字のまま
    only_small = lc.digest_specs({"株": [_small(0)]}, slot="morning", digest_date=D, now=NOW)
    assert len(only_small) == 2
    only_row = [c for c in _unstack(only_small[1]["contents"])[0]["body"]["contents"] if c.get("action")][0]
    assert "weight" not in only_row["contents"][0]


def test_notable_row_shows_title_only_and_keeps_tap():
    """B1: score 50 以上の small も通常(細字)の1段として並び、要約・注目見出し・評価する・› は出さない。"""
    s_short, s_long, s_exact, s_empty = (_small(i, score=60) for i in (1, 2, 3, 4))
    s_short.summary = "短い要約"
    s_long.summary = "あ" * 100 + "いう"
    s_exact.summary = "え" * 100
    s_empty.summary = ""
    specs = lc.digest_specs({"株": [_big("株", 0), s_short, s_long, s_exact, s_empty]},
                            slot="morning", digest_date=D, now=NOW)
    body = _unstack(specs[1]["contents"])[0]["body"]["contents"]
    big_row, *rows = [c for c in body if c.get("type") == "box" and c.get("action")]
    assert [_texts(r) for r in rows] == [[f"小さな話題{i}", "@v"] for i in (1, 2, 3, 4)]
    assert not any(s in json.dumps(body, ensure_ascii=False) for s in ("短い要約", "あああ", "えええ"))
    assert big_row["contents"][0]["weight"] == "bold"
    title, meta = rows[0]["contents"]
    assert (title["size"], "weight" in title, title["color"], title["maxLines"]) == ("sm", False, lc.TEXT_COLOR, 2)
    assert meta["size"] == "xxs" and not meta.get("wrap")
    assert [r["action"]["data"] for r in rows] == [f"detail:20260608:morning:株:{i}" for i in (1, 2, 3, 4)]
    assert "注目" not in _texts(body) and "その他の見出し" not in _texts(body)


def test_big_block_has_detail_tap():
    # 一覧は見出し+要約までで、タップ(postback detail:)で長文詳細を開ける
    item = _big()
    item.id = 42
    blob = json.dumps(lc.digest_specs({"AI": [item]}, greeting=False), ensure_ascii=False)
    assert "detail:42" in blob


def test_digest_specs_uses_stable_detail_key_with_date():
    """digest_date を渡すと postback は安定キー(日付:slot:genre:rank)になる(id 直指定でない)。"""
    item = _big()
    item.id = 7
    item.rank = 0
    specs = lc.digest_specs({"AI": [item]}, greeting=False, slot="morning", digest_date=D)
    blob = json.dumps(specs, ensure_ascii=False)
    assert "detail:20260608:morning:AI:0" in blob
    assert '"detail:7"' not in blob  # id 直指定にフォールバックしていない


def _bulk(genres: list[str], n: int, summary_len: int = 60) -> dict[str, list[NewsItem]]:
    """各ジャンル n 件(先頭3件 big)。見出し40字・要約 summary_len 字・出典2件の実寸に近いデータ。"""
    out: dict[str, list[NewsItem]] = {}
    for g in genres:
        items = []
        for r in range(n):
            items.append(NewsItem(
                genre=g, importance="big" if r < 3 else "small", rank=r, score=90 - r,
                title=f"{g}の見出し{r:02d}" + "あ" * 30, summary="要約" * (summary_len // 2),
                source_urls=[f"https://example.com/{g}/{r}"],
                source_tweets=[
                    {"author": "媒体A", "media": "媒体A", "kind": "news",
                     "url": f"https://example.com/{g}/{r}", "created_at": "2026-06-07T21:00:00+00:00"},
                    {"author": "acc", "media": "@acc", "kind": "x",
                     "url": f"https://x.com/acc/status/{r}", "created_at": "2026-06-07T22:00:00+00:00"},
                ]))
        out[g] = items
    return out


def _check_limits_and_coverage(grouped, specs) -> None:
    assert len(specs) <= lc.MAX_MESSAGES
    first = specs[0]["contents"]
    assert first["type"] == "bubble" and _bytes(first) <= lc.BUBBLE_MAX_BYTES
    assert len(_unstack(first)) <= 2  # 要点(+マーケット)
    for s in specs:
        assert len(s["alt"]) <= 400
        lc._spec_to_message(s)  # SDK が受け付ける形であること
    for s in specs[1:]:
        # カルーセルは使わず、どの通も縦に長い1枚のバブルで上限内
        assert s["contents"]["type"] == "bubble" and s["contents"]["size"] == "giga"
        assert _bytes(s["contents"]) <= lc.BUBBLE_MAX_BYTES
    datas = [a["data"] for a in _actions(specs) if a["type"] == "postback"]
    # B1: 一覧の postback はすべて詳細(detail:)。一覧に rate: は出さない
    assert datas and all(DETAIL_RE.match(d) for d in datas)
    _check_genres_contiguous(grouped, specs)
    _check_no_toc(specs)


def _check_genres_contiguous(grouped, specs) -> None:
    """ジャンルのカードは連続し(別ジャンルが割り込まない)、grouped の順に並ぶ。
    1枚に2ジャンルが混ざらず、ジャンル見出し(色文字テキスト+細線)は各ジャンルの先頭カードにだけ付く。"""
    runs: list[tuple[str, list[dict]]] = []
    for _no, b in _cards(specs):
        label = _genre(b)
        if label is None:   # 省略注記
            continue
        if not runs or runs[-1][0] != label:
            runs.append((label, []))
        runs[-1][1].append(b)
        genre = next(g for g in grouped if lc._genre_label(g) == label)
        assert all(d.split(":")[3] == genre for d in _bubble_datas(b) if d.count(":") == 4)
    order = [lc._genre_label(g) for g, items in grouped.items() if items]
    assert [lb for lb, _ in runs] == order[:len(runs)]
    dropped_cards = "件は省略" in json.dumps(specs, ensure_ascii=False)
    for label, cards in runs:
        genre = next(g for g in grouped if lc._genre_label(g) == label)
        assert _headings(cards[0]) == [(lc._genre_label(genre), lc._genre_color(genre))]
        assert all(not _headings(b) for b in cards[1:])
        shown = sum(_count(b) for b in cards)
        total = len(grouped[genre])
        assert shown == total or (dropped_cards and shown < total)


def _check_no_toc(specs) -> None:
    """目次は出さない: 1通目に「目次」も「→ k通目」も無く、どの通にも「→ …通目」「N件省略」の行き先表示が無い。"""
    blob = json.dumps(specs, ensure_ascii=False)
    assert "目次" not in blob and "通目" not in blob
    assert "件省略）" not in blob


def test_bulk_4_genres_x20_fits_and_keeps_every_item():
    grouped = _bulk(["AI", "株", "テクノロジー", "ロボティクス"], 20)
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    _check_limits_and_coverage(grouped, specs)
    # 取りこぼしなし: 全記事がカルーセルのどこかに(タップで詳細を引ける形で)出る
    car_datas = {a["data"] for car in _carousels(specs) for a in _actions(car)
                 if a["type"] == "postback"}
    for g, items in grouped.items():
        for it in items:
            assert f"detail:20260608:morning:{g}:{it.rank}" in car_datas
    assert "件は省略" not in json.dumps(specs, ensure_ascii=False)


def _heavy() -> dict[str, list[NewsItem]]:
    """重い日の実例: AI35(big5+small30)・株25・暗号資産20・テクノロジー25・ロボティクス28(big 3件を含む)。
    見出し40字前後・big の要約150字・small の要約100字・出典つき(big 3件・small 2件)。
    small の先頭6件は注目(score >= 50)、残りはその他の見出し。"""
    plan = [("AI", 5, 30), ("株", 3, 22), ("暗号資産", 3, 17), ("テクノロジー", 3, 22), ("ロボティクス", 6, 22)]
    out: dict[str, list[NewsItem]] = {}
    for g, n_big, n_small in plan:
        items = []
        for r in range(n_big + n_small):
            big = r < n_big
            srcs = [{"author": "媒体A", "media": "サンプル経済新聞", "kind": "news",
                     "url": f"https://example.com/news/{r}/article-{r:04d}",
                     "created_at": "2026-06-07T21:00:00+00:00"},
                    {"author": "acc", "media": "@sample_acc", "kind": "x",
                     "url": f"https://x.com/sample_acc/status/19{r:017d}",
                     "created_at": "2026-06-07T22:00:00+00:00"}]
            if big:
                srcs.append({"author": "w", "media": "Sample Wire", "kind": "news",
                             "url": f"https://example.org/{r}", "created_at": "2026-06-07T20:00:00+00:00"})
            items.append(NewsItem(
                genre=g, importance="big" if big else "small", rank=r,
                score=90 - r if r < n_big + 6 else 30,
                title=f"{g}見出し{r:02d}" + "あ" * (35 - len(g)),
                summary=("大要約" * 50) if big else ("要" * 100),
                source_urls=[s["url"] for s in srcs], source_tweets=srcs))
        out[g] = items
    return out


_HEAVY_MARKET = [
    {"key": k, "label": label, "close": close, "change": 1.0, "change_pct": 0.5,
     "asof": "2026-06-05", "kind": kind}
    for k, label, close, kind in [
        ("nikkei", "日経平均", 45210.35, "index"), ("sp500", "S&P500", 6512.4, "index"),
        ("nasdaq", "ナスダック総合", 21512.4, "index"), ("dow", "NYダウ", 45210.3, "index"),
        ("usdjpy", "ドル円", 149.5, "fx"), ("us10y", "米10年債", 4.25, "yield"),
        ("btc", "ビットコイン", 118234.5, "crypto"), ("eth", "イーサリアム", 4321.8, "crypto")]]
_HEAVY_SCHEDULE = [
    _ev(f"2026-06-08T{9 + k:02d}:30:00+09:00", f"{9 + k:02d}:30",
        f"米 経済指標その{k:02d}（前月比・季節調整済み）", forecast="0.3%", previous="0.2%")
    for k in range(12)] + [
    # 日本は場中に多い日の実数(11/12 は場中 109 社)を時刻9つに散らす
    _earn("JP", f"場中企業{k:03d}ホールディングス（{7000 + k}）決算", f"{11 + k % 9 // 2}:{k % 2 * 30:02d}",
          at=f"2026-06-08T{11 + k % 9 // 2}:{k % 2 * 30:02d}:00+09:00", session="intraday")
    for k in range(120)] + [
    _earn("JP", f"引け後企業{k}（{6000 + k}）決算", "16:00", at="2026-06-08T16:00:00+09:00",
          session="after") for k in range(8)] + [
    _earn("US", f"注目企業{k:02d} Holdings（U{k}）決算", "引け後") for k in range(8)] + [
    _surp("JP" if k < 5 else "US", f"サプライズ企業{k}（{8000 + k}）", 10.0 - 3 * k, "PTS",
          headline="通期の営業利益を上方修正、市場予想を上回る" if k < 5 else "")
    for k in range(10)]


def test_heavy_day_within_limits_and_market_card_fits():
    """重い日(約140件・市況8行・予定12行・決算16社・サプライズ10社)でも各上限内に収まり、
    出た記事 + 省略件数 = 全件。マーケットカードは切り詰めずに全部の節が載る。"""
    grouped = _heavy()
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, market=_HEAVY_MARKET,
                            schedule=_HEAVY_SCHEDULE, now=NOW)
    _check_limits_and_coverage(grouped, specs)
    _check_accounting(grouped, specs)
    # 大きいニュースと注目は省略しない(削るのはその他の見出しの末尾から)
    shown = set(d for car in _carousels(specs) for d in _bubble_datas(car))
    assert all(f"detail:20260608:morning:{g}:{it.rank}" in shown
               for g, items in grouped.items() for it in items if (it.score or 0) >= 50)
    assert lc.TOO_LARGE_NOTE not in _texts(specs[0]["contents"])


def test_heavy_day_market_card_keeps_all_sections():
    """重い日でもマーケットカードは落ちず全部の節が載る(要点の下に入らなければ独立した2通目に)。"""
    specs = lc.digest_specs(_heavy(), slot="morning", digest_date=D, market=_HEAVY_MARKET,
                            schedule=_HEAVY_SCHEDULE, now=NOW)
    assert len(_schedule_lines(specs)) == 12
    assert len([c for c in _section(_market(specs), "市況（前日終値）") if c["type"] == "box"]) == 8
    earn = _section(_market(specs), "決算予定")
    assert sum(_texts(c)[1].count("、") + 1 for c in earn if c["type"] == "box") == 128 + 8   # 全社(省略なし)
    assert not any(str(c.get("text", "")).startswith("ほか") for c in earn)
    assert len([c for c in _section(_market(specs), "決算サプライズ") if c["type"] == "box"]) == 10


def test_each_genre_gets_own_message_when_slots_allow():
    """原則1ジャンル=1通。4ジャンルなら2〜5通目に1つずつ。"""
    grouped = {"AI": [_big("AI", 0)],
               "株": [_big("株", r, title=f"株{r}") for r in range(12)],
               "テクノロジー": [_big("テクノロジー", 0)], "ロボティクス": [_small(0, "ロボティクス")]}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    _check_limits_and_coverage(grouped, specs)
    assert len(specs) == 5
    assert [{_genre(b) for b in _unstack(s["contents"])} for s in specs[1:]] == [
        {"実用AI"}, {"マーケット"}, {"テック・ロボ"}, {"ロボティクス"}]
    assert _where(specs) == {"実用AI": [2], "マーケット": [3], "テック・ロボ": [4], "ロボティクス": [5]}
    assert [_headings(s["contents"]) for s in specs[1:]] == [
        [("実用AI", "#4F46E5")], [("マーケット", "#0F766E")], [("テック・ロボ", lc._genre_color("テクノロジー"))],
        [("ロボティクス", lc._genre_color("ロボティクス"))]]
    assert sum(_count(b) for b in _unstack(specs[2]["contents"])) == 12
    assert specs[2]["alt"] == "マーケット 12件｜株0"


def test_adjacent_small_genres_share_a_message_only_when_over_slots():
    """6ジャンルで通数(4)が足りない日だけ、隣り合うジャンルを1通にまとめる。まとめるのはカードの合計が
    一番少ない組(同数なら後ろの組から)。"""
    genres = ["AI", "株", "暗号資産", "テクノロジー", "ロボティクス", "ビジネス"]
    grouped = _bulk(genres, 8)
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    _check_limits_and_coverage(grouped, specs)
    assert len(specs) == 5
    assert [[_genre(b) for b in _unstack(s["contents"])] for s in specs[1:]] == [
        ["実用AI"], ["マーケット"], ["仮想通貨", "テック・ロボ"], ["ロボティクス", "ビジネス"]]
    assert [[lb for lb, _c in _headings(s["contents"])] for s in specs[1:]] == [
        ["実用AI"], ["マーケット"], ["仮想通貨", "テック・ロボ"], ["ロボティクス", "ビジネス"]]
    assert _where(specs) == {"実用AI": [2], "マーケット": [3], "仮想通貨": [4], "テック・ロボ": [4],
                             "ロボティクス": [5], "ビジネス": [5]}
    assert specs[4]["alt"] == "ロボティクス 8件・ビジネス 8件｜ロボティクスの見出し00" + "あ" * 30


def test_large_genre_spans_messages_with_continuous_numbering():
    # 1ジャンル80件の big は 1通(28000B)に入らないので通をまたぐ(B1 は軽量なので 40件は1通に収まる)
    grouped = _bulk(["AI"], 80, summary_len=400)
    for it in grouped["AI"]:
        it.importance = "big"
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    _check_limits_and_coverage(grouped, specs)
    cards = _cards(specs)
    assert {_genre(b) for _no, b in cards} == {"実用AI"} and sum(_count(b) for _no, b in cards) == 80
    nos = sorted({no for no, _b in cards})
    assert len(nos) >= 2 and nos == list(range(2, nos[-1] + 1))
    assert _where(specs) == {"実用AI": nos}
    # ジャンル見出しは最初のカード先頭だけ。続きのページには付かない
    assert _headings(cards[0][1]) == [("実用AI", "#4F46E5")]
    assert all(not _headings(b) for _no, b in cards[1:])
    # 分割後のバブル先頭は区切り線で始めない
    assert all(b["body"]["contents"][0]["type"] != "separator" for _no, b in cards)
    datas = [d for _no, b in cards for d in _bubble_datas(b)]
    assert datas == [f"detail:20260608:morning:AI:{r}" for r in range(80)]


def test_overflow_beyond_5_messages_shows_omitted_count():
    # 基本的に起きない量(全部 big で削れる通常記事が無い)。入りきらない分は後ろのカードごと落とし、
    # 黙って消さず「ほか N 件は省略」を最後に出す
    grouped = _bulk(["AI", "株", "テクノロジー", "ロボティクス"], 150, summary_len=400)
    for items in grouped.values():
        for it in items:
            it.importance = "big"
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    _check_limits_and_coverage(grouped, specs)
    assert len(specs) == lc.MAX_MESSAGES
    last_bubble = _carousels(specs)[-1]["contents"][-1]
    m = re.fullmatch(r"ほか (\d+) 件は省略", _texts(last_bubble)[0])
    assert m
    _check_accounting(grouped, specs)
    where = _where(specs)
    assert where["実用AI"][0] == 2    # 先頭のジャンルは2通目から。後ろのカードは丸ごと落ちうる
    assert list(where) == [lc._genre_label(g) for g in grouped][:len(where)]


def test_overflow_trims_brief_from_the_end_and_counts_it():
    """5通に入りきらない日は通常記事(small)の末尾から削る(重要=big は残す)。
    削るのは残りの多いジャンルから1件ずつ。削った件数は最後の通の末尾に出す。"""
    genres = ["AI", "株", "暗号資産", "テクノロジー", "ロボティクス"]
    grouped = {}
    for g in genres:
        grouped[g] = [_big(g, 0)]
        grouped[g] += [_small(r, g, score=30) for r in range(1, 1 + (110 if g == "AI" else 90))]
        for it in grouped[g][1:]:
            it.summary = "要" * 100
            it.title = f"{g}の話題{it.rank:02d}" + "あ" * 30
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    _check_limits_and_coverage(grouped, specs)
    assert len(specs) == lc.MAX_MESSAGES
    datas = _check_accounting(grouped, specs)
    omitted = _omitted(specs)
    assert omitted > 0
    assert re.fullmatch(r"ほか \d+ 件は省略", _texts(_carousels(specs)[-1]["contents"][-1])[0])
    shown = set(datas)
    for g in genres:
        ranks = [it.rank for it in grouped[g] if f"detail:20260608:morning:{g}:{it.rank}" in shown]
        assert ranks[0] == 0                                      # big は全部残る
        assert ranks == list(range(len(ranks)))                   # 削ったのは末尾だけ
    # 通常記事が一番多い AI から削る
    left = {g: sum(1 for d in shown if d.split(":")[3] == g) for g in genres}
    assert max(left.values()) - min(left.values()) <= 1


def test_oversized_single_item_is_truncated_not_dropped():
    """単体で上限を超える記事は切り詰めて必ず送れる形にする
    (分割しても収まらず LINE が 400 を返すと、その回の push が丸ごと落ちるため)。"""
    item = _big(title="見出し")
    item.summary = "長すぎる要約。" * 3000
    specs = lc.digest_specs({"AI": [item]}, slot="morning", digest_date=D, now=NOW)
    _check_limits_and_coverage({"AI": [item]}, specs)
    bubble = _carousels(specs)[0]["contents"][0]
    assert "見出し" in _texts(bubble)  # 見出しは残る(本文だけ削る)
    assert len(item.summary) == len("長すぎる要約。") * 3000  # 元データは壊さない


def _bubble_datas(bubble) -> list[str]:
    """記事の「詳細」postback だけ(行末の「評価する」= rate: は除く)。"""
    return [a["data"] for a in _actions(bubble) if a["type"] == "postback"
            and not a["data"].startswith("rate:")]


def test_genre_cards_ordered_big_then_notable_then_brief():
    """B1: ジャンルの中は 重要(big=太字) → 通常(small=細字) の2段で、小見出し「注目」「その他の見出し」は出さない。"""
    grouped = {g: [_big(g, 0), _big(g, 1)] + [_small(i, g, score=70 if i % 2 else 30) for i in range(2, 16)]
               for g in ["AI", "株", "暗号資産", "ロボティクス"]}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    _check_limits_and_coverage(grouped, specs)
    for g, items in grouped.items():
        cards = [b for _no, b in _cards(specs) if _genre(b) == lc._genre_label(g)]
        assert [lb for b in cards for lb, _c in _headings(b)] == [lc._genre_label(g)]
        seq = [int(d.rsplit(":", 1)[1]) for b in cards for d in _bubble_datas(b)]
        assert seq == list(range(16))  # big 2件 → small 14件(rank順)
        heads = [t for b in cards for t in _texts(b["body"]) if t in ("注目", "その他の見出し")]
        assert heads == []
    assert _omitted(specs) == 0


def test_genre_without_big_promotes_top_item():
    """B1: big が0件のジャンルでも強制的に big(太字)に上げない。全件が通常(細字)で rank 順に並ぶ。"""
    small_genre = [_small(2, "株"), _small(0, "株"), _small(1, "株")]  # 並びは rank 順でなくてよい
    grouped = {"AI": [_big()], "株": small_genre}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    stock = _unstack(specs[2]["contents"])[0]
    assert _genre(stock) == "マーケット" and _count(stock) == 3
    assert _headings(stock) == [("マーケット", "#0F766E")]
    assert _bubble_datas(stock) == ["detail:20260608:morning:株:0", "detail:20260608:morning:株:1",
                                    "detail:20260608:morning:株:2"]
    rows = [c for c in stock["body"]["contents"] if c.get("action")]
    # 1件目も強制昇格されず細字・白背景のまま
    for r in rows:
        title = r["contents"][0]
        assert (title["size"], "weight" in title, title["color"]) == ("sm", False, lc.TEXT_COLOR)
        assert "backgroundColor" not in r
    assert "›" not in _texts(stock["body"]) and "詳細を読む" not in _texts(stock["body"])
    # _split_main_others でも big 0件は main に上げない
    main, others = lc._split_main_others(grouped)
    assert "株" not in main and len(others["株"]) == 3


def test_every_item_appears_exactly_once():
    """全記事がジャンルのカードのどこか1か所だけに出る(省略注記が無い量のとき)。"""
    grouped = {"AI": [_big("AI", 0), _big("AI", 1), _small(2, "AI")],
               "株": [_small(0), _small(1)], "ロボティクス": [_big("ロボティクス", 0), _small(1, "ロボティクス")]}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    datas = [d for s in specs[1:] for d in _bubble_datas(s["contents"])]
    assert sorted(datas) == sorted(f"detail:20260608:morning:{g}:{it.rank}"
                                   for g, items in grouped.items() for it in items)
    assert "件は省略" not in json.dumps(specs, ensure_ascii=False)


def _omitted(specs) -> int:
    blob = json.dumps(_carousels(specs), ensure_ascii=False)
    return sum(int(n) for n in re.findall(r"ほか (\d+) 件は省略", blob))


def _check_accounting(grouped, specs) -> list[str]:
    """カルーセルに出た記事(重複なし) + 省略件数 = 全件。出た記事の postback data を返す。"""
    datas = [d for car in _carousels(specs) for d in _bubble_datas(car)]
    assert len(datas) == len(set(datas))
    assert set(datas) <= {f"detail:20260608:morning:{g}:{it.rank}"
                          for g, items in grouped.items() for it in items}
    assert len(datas) + _omitted(specs) == sum(len(v) for v in grouped.values())
    return datas


def test_tier_split_by_score_boundary_49_50():
    """B1: 重要(big)=太字 / 通常(small)=細字の2段のみ。score 50 と 49 の間に小見出しを入れない。"""
    grouped = {"AI": [_big(), _small(1, "AI", score=50), _small(2, "AI", score=49)]}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    assert len(specs) == 2
    body = _unstack(specs[1]["contents"])[0]["body"]["contents"]
    texts = _texts(body)
    assert "注目" not in texts and "その他の見出し" not in texts
    rows = [c for c in body if c.get("action")]
    assert rows[0]["contents"][0].get("weight") == "bold"
    assert "weight" not in rows[1]["contents"][0]
    assert "weight" not in rows[2]["contents"][0]


def test_page_split_by_bytes_and_position_header():
    """1ジャンルは原則1枚(縦に長くてよい)。28000B を超えるときだけ記事単位でページに分ける。
    ジャンル見出しは最初のページ先頭だけ。続きのページは区切り線で始めない。"""
    def cards(items):
        specs = lc.digest_specs({"AI": items}, slot="morning", digest_date=D, now=NOW)
        _check_limits_and_coverage({"AI": items}, specs)
        return [b for _no, b in _cards(specs)]

    one_notable = cards([_big("AI")] + [_small(i, "AI", score=80) for i in range(1, 13)])
    assert [(_genre(b), _count(b)) for b in one_notable] == [("実用AI", 13)]
    assert _headings(one_notable[0]) == [("実用AI", "#4F46E5")]

    brief = cards([_big("AI")] + [_small(i, "AI", score=30) for i in range(1, 26)])
    assert [(_genre(b), _count(b)) for b in brief] == [("実用AI", 26)]
    big_row, *rows = [c for c in brief[0]["body"]["contents"] if c.get("action")]
    assert len(rows) == 25
    assert all(_texts(r) == [f"小さな話題{i}", "@v"] for i, r in enumerate(rows, 1))
    assert "小要約" not in _texts(brief[0]["body"])
    title, meta = rows[0]["contents"]
    assert (title["size"], title["color"], "weight" in title) == ("sm", lc.TEXT_COLOR, False)
    assert meta["size"] == "xxs" and not meta.get("wrap")  # 出典・時刻は1行

    # バイト数を超える日だけ分ける。続きのページにはジャンル見出しも先頭区切り線も付かない
    big = _bulk(["AI"], 80, summary_len=400)["AI"]
    for it in big[1:]:
        it.importance = "small"
        it.score = 80
        it.summary = "要" * 100
    pages = cards(big)
    n = len(pages)
    assert n >= 2
    assert {_genre(b) for b in pages} == {"実用AI"}
    assert _headings(pages[0]) == [("実用AI", "#4F46E5")] and all(not _headings(b) for b in pages[1:])
    assert pages[1]["body"]["contents"][0]["type"] == "box"
    assert sum(len(_bubble_datas(b)) for b in pages) == 80


def _heavy7(kind: str) -> dict[str, list[NewsItem]]:
    """7ジャンル×30件(先頭3件 big)・要約100字。kind で主以外の score を決める。
    「特大」(廃止)・「ビジネス」(未登録)も混ぜて、genres.toml に無いジャンルでも落ちないことを見る。"""
    genres = ["AI", "株", "暗号資産", "テクノロジー", "ロボティクス", "特大", "ビジネス"]
    grouped = _bulk(genres, 30, summary_len=100)
    for items in grouped.values():
        for k, it in enumerate(items[3:]):
            it.score = {"notable": 70, "brief": 30, "mixed": 70 if k % 2 else 30}[kind]
    return grouped


def test_heavy_7_genres_x30_within_limits_for_any_tier_mix():
    """注目が多い日・その他が多い日・半々の日のどれでも、5通・28000B を超えず、
    全記事がどこかに出るか省略件数に数えられる。ジャンルのカードは連続し、目次は出ない。"""
    for kind in ("notable", "brief", "mixed"):
        grouped = _heavy7(kind)
        specs = lc.digest_specs(grouped, slot="morning", digest_date=D, market=_HEAVY_MARKET,
                                schedule=_HEAVY_SCHEDULE, now=NOW,
                                x_usage={"used": 9870, "remaining": 3_040_677},
                                line_quota={"limit": 200, "used": 45, "cost": 3})
        _check_limits_and_coverage(grouped, specs)
        _check_accounting(grouped, specs)
        if kind == "brief":
            # 1通=28000B になったので 189件の見出しは入りきらない。省略は件数つきで出し(上の
            # _check_accounting で出た記事 + 省略件数 = 全件)、big と注目は残す
            assert 0 < _omitted(specs) < sum(len(v) for v in grouped.values())


# ---- 詳細 ----

def test_detail_spec_shows_sources_without_post_body():
    item = _big()
    item.detail = "これは長い詳細解説の本文です。"
    item.source_tweets = [{"text": "ツイート本文は載せない", "author": "u",
                           "url": "https://x.com/u/status/1", "views": 9000}]
    text = lc.detail_spec(item)["text"]
    assert text.startswith("【実用AI】大きな出来事")
    assert "これは長い詳細解説の本文です。" in text   # detail は出す
    assert "ツイート本文は載せない" not in text       # 出典の本文は出さない
    assert "\n出典\n・@u https://x.com/u/status/1" in text
    assert "元ポスト" not in text


def test_detail_spec_media_names_max3_and_tags():
    item = _big()
    item.genres = ["AI", "テクノロジー"]
    item.source_tweets = [
        {"author": "日経", "media": "日経", "kind": "news", "url": f"https://n/{i}"} for i in range(5)
    ]
    text = lc.detail_spec(item)["text"]
    assert text.startswith("【実用AI/テック・ロボ】大きな出来事")
    assert text.count("・日経 https://n/") == 3


def test_detail_spec_contains_title_and_source():
    spec = lc.detail_spec(_big())
    assert "大きな出来事" in spec["text"]
    assert "https://x.com/u/status/1" in spec["text"]


def test_detail_specs_appends_pc_feedback_bubble_for_stable_key():
    """詳細返信(reply=無料)は安定キーなら2通目(控えめな評価バブル)を足し、PC 版 LINE でも評価できる。
    1通の容量上限・5通上限を守り、最後のメッセージに quick_reply(AI解説等)を引き継ぐ。"""
    item = _big(title="長" * 100)
    specs = lc.detail_specs(item, "20260608:morning:AI:0")
    assert len(specs) == 2 and len(specs) <= lc.MAX_MESSAGES
    assert specs[0]["type"] == "text" and specs[0]["quick_reply"] is None
    fb = specs[1]
    assert fb["type"] == "flex" and fb["contents"]["type"] == "bubble"
    assert _bytes(fb["contents"]) <= lc.BUBBLE_MAX_BYTES
    buttons = [n for n in _actions(fb["contents"]) if n.get("type") == "postback"]
    assert [(b["label"], b["data"].rsplit(":", 1)[-1]) for b in buttons] == [("興味あり", "good"), ("興味なし", "bad")]
    assert all("displayText" not in b for b in buttons)
    # 控えめな B1 調: 緑の primary 塗りつぶしを使わず secondary
    raw_buttons = [c for c in fb["contents"]["body"]["contents"][-1]["contents"] if c.get("type") == "button"]
    assert [b["style"] for b in raw_buttons] == ["secondary", "secondary"]
    # quick_reply は最後のメッセージ(2通目)に引き継がれ、SDK 変換も通る
    assert [q["label"] for q in fb["quick_reply"]] == ["AI解説", "興味あり", "興味なし"]
    msg = lc._spec_to_message(fb)
    assert msg.quick_reply is not None
    # 空タイトルでも空 text ノードを出さない
    empty_fb = lc.detail_feedback_spec("", "20260608:morning:AI:abcd1234")
    assert all(t for t in _texts(empty_fb["contents"]))
    # id 直指定(モック・旧ボタン)は1通のみ(評価バブルは付けない)
    item.id = 42
    old = lc.detail_specs(item, "42")
    assert len(old) == 1 and old[0]["type"] == "text" and old[0]["quick_reply"] == [{"label": "AI解説", "data": "explain:42"}]


def test_spec_to_sdk_message_text_and_flex():
    """line-bot-sdk v3 への変換が壊れていないか(API名の検証)。"""
    text = lc.text_spec("こんにちは", [{"label": "実用AI", "data": "genre:AI"}])
    msg = lc._spec_to_message(text)
    assert msg.text == "こんにちは"
    assert msg.quick_reply is not None

    specs = lc.digest_specs({"AI": [_big()]}, greeting=False, slot="morning", digest_date=D, now=NOW)
    fmsg = lc._spec_to_message(specs[0])
    assert fmsg.alt_text == "朝のニュース｜大きな出来事"
    cmsg = lc._spec_to_message(specs[1])
    assert cmsg.alt_text == "実用AI 1件｜大きな出来事"


# ---- 不正な元記事 URL・上限超過で push 全体が落ちないこと ----

_BASE = "https://example.com/"  # 20字


def test_safe_uri_accepts_only_plain_http_urls():
    ok_1000 = _BASE + "a" * (lc.URI_MAX_CHARS - len(_BASE))
    assert lc._safe_uri("https://example.com/a?b=1#c") == "https://example.com/a?b=1#c"
    assert lc._safe_uri("http://example.com/") == "http://example.com/"
    assert lc._safe_uri(ok_1000) == ok_1000                      # ちょうど1000字は可
    for bad in [None, "", ok_1000 + "a", "javascript:alert(1)", "line://nv/chat", "tel:0123",
                "ftp://example.com/a", "//example.com/a", "http://", "https:///path",
                "https://example.com/a b", "https://example.com/a\tb", "https://example.com/\n",
                "https://example.com/　", "https://example.com/\x00", "https://example.com/​",
                "http://[::1/"]:
        assert lc._safe_uri(bad) is None, bad


def test_safe_uri_encodes_chars_line_rejects():
    """日本語・| [] を含む URL は LINE が push ごと拒否するのでエンコードして通す(validate API で確認済み)。"""
    assert (lc._safe_uri("https://example.jp/ニュース?q=株")
            == "https://example.jp/%E3%83%8B%E3%83%A5%E3%83%BC%E3%82%B9?q=%E6%A0%AA")
    assert lc._safe_uri("https://example.com/a?x=1|2&y=[3]") == "https://example.com/a?x=1%7C2&y=%5B3%5D"
    assert lc._safe_uri("https://example.com/%E3%83%8B") == "https://example.com/%E3%83%8B"  # 二重にしない
    assert lc._safe_uri("https://example.com/100%off") is None   # 壊れた % は直せない
    assert lc._safe_uri("https://日本語.jp/a") is None             # ASCII でないホスト名
    long_ja = _BASE + "あ" * 200                                   # エンコード後に1000字を超える
    assert len(long_ja) <= lc.URI_MAX_CHARS and lc._safe_uri(long_ja) is None


def test_safe_uri_keeps_host_and_checks_authority():
    """ホスト部はエンコードしない。IPv6 リテラル(LINE が拒否)・ホスト欠落・不正ポート・userinfo は弾く。"""
    assert lc._safe_uri("https://example.com:8443/ニ") == "https://example.com:8443/%E3%83%8B"
    assert lc._safe_uri("https://example.com/a#節") == "https://example.com/a#%E7%AF%80"
    for bad in ["https://:443/a", "https://example.com:bad/a", "https://example.com:99999/",
                "https://user:pw@example.com/", "https://exa_mple.com/", "http://[zz]/a",
                "http://[2606:4700::1111]/a",
                "https://K.com/article",     # K(ケルビン記号): hostname の小文字化で k.com に化ける
                "https://example.Kom:8443/"]:
        assert lc._safe_uri(bad) is None, bad


def test_bad_source_urls_never_break_the_list():
    """1023字・35000字・javascript:・空白入りの URL・URL なしの記事があっても、一覧は記事本体(見出し)が
    全部出て、各行は詳細 postback だけを持つ。元記事の uri リンクは一覧に出さない(11-19 廃止)ので、
    どの URL も一覧のメッセージに混ざらない。詳細(タップ後のテキスト)は上限内で作れる。"""
    url_sets = [
        [_BASE + "a" * (1023 - len(_BASE))],
        [_BASE + "b" * (35000 - len(_BASE))],
        ["javascript:alert(document.cookie)"],
        ["https://example.com/a b"],
        [" https://example.com/lead-space"],
        [_BASE + "c" * 2000, "https://example.com/fallback"],
        [],
    ]
    items = []
    for r, urls in enumerate(url_sets):
        it = _big(rank=r, score=90 - r, title=f"記事{r}")
        it.source_urls = urls
        it.source_tweets = [{"media": "媒体", "kind": "news", "url": u} for u in urls]
        items.append(it)
    grouped = {"AI": items}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    _check_limits_and_coverage(grouped, specs)

    assert [a for a in _actions(specs) if a["type"] == "uri"] == []
    blob = json.dumps(specs, ensure_ascii=False)
    assert "javascript:" not in blob and "example.com" not in blob   # URL は一覧のどこにも入らない
    texts = _texts(_carousels(specs))
    assert all(f"記事{r}" in texts for r in range(len(url_sets)))  # 記事本体は全部出る
    assert "元記事" not in texts and "詳細を読む" not in texts
    for it in items:   # 巨大な URL でも詳細は LINE のテキスト上限(5000字)内で作れる
        assert len(lc.detail_spec(it)["text"]) <= lc.DETAIL_MAX_CHARS + 1


def test_guard_replaces_only_oversized_bubble():
    small = lc._note_bubble("ふつうのバブル")
    huge = lc._note_bubble("あ" * 20000)                         # 60000B 超
    out = lc._guard_flex([small, huge])
    assert out["type"] == "bubble" and _bytes(out) <= lc.BUBBLE_MAX_BYTES
    assert [_texts(c) for c in _unstack(out)] == [_texts(small), [lc.TOO_LARGE_NOTE]]
    assert _unstack(out)[0]["body"] == small["body"]
    assert _texts(lc._guard_flex([small])) == _texts(small)
    assert _texts(lc._guard_flex([huge])) == [lc.TOO_LARGE_NOTE]


def test_untrimmable_summary_does_not_break_push():
    """切り詰めきれない異常出力(要点5本の見出しが各5万字)でも、その1通だけ注記にして全メッセージを
    上限内に収める(1通でも超えると LINE は push 全体を 400 で拒否するため)。"""
    items = [_big(rank=r, score=90 - r, title=chr(0x3042 + r) * 50000) for r in range(5)]
    grouped = {"AI": items}
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    _check_limits_and_coverage(grouped, specs)
    assert _texts(specs[0]["contents"]) == [lc.TOO_LARGE_NOTE]
    datas = [d for car in _carousels(specs) for d in _bubble_datas(car)]
    # 記事カードは届く。1通=1枚で通数(4)が足りない5枚目だけは「ほか N 件は省略」に数えられる(黙って消えない)
    assert len(datas) + _omitted(specs) == 5 and set(datas) <= {f"detail:20260608:morning:AI:{r}" for r in range(5)}
    assert len(datas) == 4


def test_schedule_block_keeps_important_events_over_many_early_ones():
    """早い時刻の重要度3が12件あっても、翌03:00 の重要度5(FOMC)は表示に残る。"""
    early = [_ev(f"2026-06-08T{9 + k:02d}:00:00+09:00", f"{9 + k:02d}:00", f"決算{k:02d}")
             for k in range(12)]
    fomc = _ev("2026-06-09T03:00:00+09:00", "翌03:00", "FOMC 政策金利発表", importance=5)
    names = [n[0] for _t, n in _schedule_lines(lc.digest_specs(
        {"AI": [_big()]}, slot="morning", digest_date=D, schedule=early + [fomc], now=NOW))]
    assert len(names) == 12 and names[-1] == "FOMC 政策金利発表" and "決算11" not in names


def test_schedule_block_keeps_approx_time_for_grace_period():
    """「昼ごろ」の予定は近似時刻(at)を過ぎても3時間は出す。確定時刻の予定は過ぎたら出さない。"""
    sched = [_ev("2026-06-08T06:00:00+09:00", "昼ごろ", "日銀 結果発表"),
             _ev("2026-06-08T06:00:00+09:00", "06:00", "過去の指標")]
    names = [n[0] for _t, n in _schedule_lines(lc.digest_specs(
        {"AI": [_big()]}, slot="morning", digest_date=D, schedule=sched, now=NOW))]
    assert names == ["日銀 結果発表"]


# --- 残り使用量の節(要点バブル末尾。X と LINE の2行) ---

X_LABEL = "X（ニュース取得）  "
LINE_LABEL = "LINE（配信）  "


def _usage_node(x_usage):
    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, now=NOW, x_usage=x_usage)
    nodes = [n for n in lc._text_nodes(specs[0]["contents"]) if n["text"].startswith(X_LABEL)]
    return specs, nodes


def test_x_usage_line_normal():
    """B1: 十分に残りがある通常時は「残り使用量」を出さない。"""
    specs, nodes = _usage_node({"used": 9870, "remaining": 3_040_677})
    assert nodes == []
    assert "残り使用量" not in _texts(specs[0]["contents"])
    assert all(s["type"] == "flex" for s in specs)


def test_x_usage_line_warns_under_7_days():
    _specs, nodes = _usage_node({"used": 10_000, "remaining": 69_999})  # 6.99 日分 → あと約6日
    assert [n["text"] for n in nodes] == [
        X_LABEL + "要チャージ: 残り 69,999クレジット（約$0.70）・あと約6日／今回 10,000"]
    assert nodes[0]["color"] == lc.UP_COLOR
    assert "残り使用量" in _texts(_specs[0]["contents"])
    _specs, nodes = _usage_node({"used": 10_000, "remaining": 70_000})  # ちょうど7日分は警告しない(出さない)
    assert nodes == [] and "残り使用量" not in _texts(_specs[0]["contents"])


def test_x_usage_line_shown_as_failed_when_none():
    """取得失敗(None)や不正値は警告として「取得できませんでした」を出す。"""
    for bad in (None, {}, {"used": "x", "remaining": 1}):
        specs, nodes = _usage_node(bad)
        assert [n["text"] for n in nodes] == [X_LABEL + lc.USAGE_FAILED]
        assert nodes[0]["color"] == lc.SUB_COLOR
        assert "残り使用量" in _texts(specs[0]["contents"])


def test_x_usage_line_used_zero_omits_days():
    """使用量 0 の日は、残高が十分なら出さず、クレジット切れ・残高不足(しきい値未満)は日数抜きで赤警告する。"""
    specs, nodes = _usage_node({"used": 0, "remaining": 3_040_677})
    assert nodes == [] and "残り使用量" not in _texts(specs[0]["contents"])
    specs, nodes = _usage_node({"used": 0, "remaining": lc.X_USAGE_WARN_CREDITS})
    assert nodes == [] and "残り使用量" not in _texts(specs[0]["contents"])
    for rem, usd in ((0, "$0.00"), (lc.X_USAGE_WARN_CREDITS - 1, "$0.70")):
        specs, nodes = _usage_node({"used": 0, "remaining": rem})
        assert [n["text"] for n in nodes] == [
            X_LABEL + f"要チャージ: 残り {rem:,}クレジット（約{usd}）／今回 0"]
        assert nodes[0]["color"] == lc.UP_COLOR
        assert "残り使用量" in _texts(specs[0]["contents"])


def test_x_usage_line_no_empty_text_nodes():
    specs, _ = _usage_node({"used": 10_000, "remaining": 50_000})
    assert all(t for t in _texts(specs[0]["contents"]))


_NORMAL_X = {"used": 9870, "remaining": 3_040_677}


def _quota_specs(line_quota, x_usage=_NORMAL_X):
    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, now=NOW,
                            x_usage=x_usage, line_quota=line_quota)
    nodes = [n for n in lc._text_nodes(specs[0]["contents"]) if n["text"].startswith(LINE_LABEL)]
    return specs, nodes


def test_line_quota_line_normal():
    """B1: 残り回数が十分な通常時は出さない。"""
    specs, nodes = _quota_specs({"limit": 200, "used": 45, "cost": 3})
    assert nodes == [] and "残り使用量" not in _texts(specs[0]["contents"])


def test_line_quota_line_shown_as_failed_when_none():
    """B1: データ無し・不正値は行を出さない。"""
    for bad in (None, {"limit": 200, "used": 1}, {"limit": 200, "used": 1, "cost": 0}):
        specs, nodes = _quota_specs(bad)
        assert nodes == [] and "残り使用量" not in _texts(specs[0]["contents"])


def test_line_quota_line_warns_under_7_runs():
    # 残り 20 / cost 3 → あと約6回(7回未満)
    specs, nodes = _quota_specs({"limit": 200, "used": 177, "cost": 3})
    assert [n["text"] for n in nodes] == [LINE_LABEL + "要注意: 今月 残り 20/200通・あと約6回／今回 3通"]
    assert nodes[0]["color"] == lc.UP_COLOR
    assert "残り使用量" in _texts(specs[0]["contents"])
    # 残り 21 / cost 3 → ちょうど7回は警告しない(出さない)
    specs, nodes = _quota_specs({"limit": 200, "used": 176, "cost": 3})
    assert nodes == [] and "残り使用量" not in _texts(specs[0]["contents"])


def test_line_quota_line_remaining_never_negative():
    _specs, nodes = _quota_specs({"limit": 200, "used": 199, "cost": 3})
    assert [n["text"] for n in nodes] == [LINE_LABEL + "要注意: 今月 残り 0/200通・あと約0回／今回 3通"]


def test_usage_section_heading_then_x_then_line_even_without_data():
    """通常時(両方十分残高)は「残り使用量」節を出さない。X 取得失敗(None)時は X 行だけ出す。
    両方警告時だけ 区切り線→見出し→X→LINE を要点末尾に出す。"""
    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, now=NOW,
                            market=[_NIKKEI],
                            x_usage={"used": 9870, "remaining": 3_040_677},
                            line_quota={"limit": 200, "used": 45, "cost": 3})
    assert "残り使用量" not in _texts(_summary(specs))

    failed = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, now=NOW,
                             market=[_NIKKEI], x_usage=None, line_quota=None)
    failed_texts = _texts(_summary(failed))
    assert "残り使用量" in failed_texts
    assert X_LABEL + lc.USAGE_FAILED in failed_texts
    assert not any(t.startswith(LINE_LABEL) for t in failed_texts)

    specs = lc.digest_specs({"AI": [_big()]}, slot="morning", digest_date=D, now=NOW,
                            market=[_NIKKEI],
                            x_usage={"used": 10_000, "remaining": 50_000},
                            line_quota={"limit": 200, "used": 180, "cost": 3})
    body = _summary(specs)["body"]["contents"]
    i = next(k for k, c in enumerate(body) if c.get("text") == "残り使用量")
    assert body[i - 1]["type"] == "separator"
    head = body[i]
    points_head = next(c for c in body if c.get("text") == "今日の要点")
    assert {k: v for k, v in head.items() if k != "text"} == \
        {k: v for k, v in points_head.items() if k != "text"}
    assert body[i + 1]["text"].startswith(X_LABEL)
    assert body[i + 2]["text"].startswith(LINE_LABEL)
    assert len(body) == i + 3  # 要点カードの末尾


# --- LineMessenger.fetch_quota (SDK を差し替え。実 API は叩かない) ---

class _Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _FakeApi:
    def __init__(self, qtype="limited", value=200, usage=45, members=3, fail=None):
        self.qtype, self.value, self.usage, self.members, self.fail = qtype, value, usage, members, fail
        self.calls: list[tuple] = []
        self.timeouts: list = []

    def _go(self, name, *a):
        self.calls.append((name, *a))
        if self.fail == name:
            raise RuntimeError("boom")

    def get_message_quota(self, **kw):
        self.timeouts.append(kw.get("_request_timeout"))
        self._go("quota")
        return _Obj(type=_Obj(value=self.qtype), value=self.value)

    def get_message_quota_consumption(self, **kw):
        self.timeouts.append(kw.get("_request_timeout"))
        self._go("consumption")
        return _Obj(total_usage=self.usage)

    def get_group_member_count(self, gid, **kw):
        self.timeouts.append(kw.get("_request_timeout"))
        self._go("group", gid)
        return _Obj(count=self.members)

    def get_room_member_count(self, rid, **kw):
        self.timeouts.append(kw.get("_request_timeout"))
        self._go("room", rid)
        return _Obj(count=self.members)


def _messenger_with(monkeypatch, api):
    m = lc.LineMessenger("dummy-token")
    monkeypatch.setattr(m, "_api", lambda: api)
    return m


def test_fetch_quota_group_cost_is_member_count(monkeypatch):
    api = _FakeApi(members=3)
    assert _messenger_with(monkeypatch, api).fetch_quota("Cabc") == {"limit": 200, "used": 45, "cost": 3}
    assert ("group", "Cabc") in api.calls


def test_fetch_quota_room_cost_is_member_count(monkeypatch):
    api = _FakeApi(members=5)
    assert _messenger_with(monkeypatch, api).fetch_quota("Rabc")["cost"] == 5
    assert ("room", "Rabc") in api.calls


def test_fetch_quota_user_cost_is_one(monkeypatch):
    api = _FakeApi(members=9)
    assert _messenger_with(monkeypatch, api).fetch_quota("U123") == {"limit": 200, "used": 45, "cost": 1}
    assert not any(c[0] in ("group", "room") for c in api.calls)


def test_fetch_quota_unlimited_returns_none(monkeypatch):
    assert _messenger_with(monkeypatch, _FakeApi(qtype="none")).fetch_quota("U123") is None


def test_fetch_quota_returns_none_on_any_failure(monkeypatch):
    for name in ("quota", "consumption", "group"):
        assert _messenger_with(monkeypatch, _FakeApi(fail=name)).fetch_quota("Cabc") is None

    def broken():
        raise RuntimeError("no network")
    m = lc.LineMessenger("dummy-token")
    monkeypatch.setattr(m, "_api", broken)
    assert m.fetch_quota("U123") is None


def test_fetch_quota_passes_timeout_to_every_call(monkeypatch):
    # 応答停止で配信(push)まで止めないよう、取得系の全呼び出しに timeout を渡す
    for to, n in (("Cabc", 3), ("Rabc", 3), ("U123", 2)):
        api = _FakeApi()
        _messenger_with(monkeypatch, api).fetch_quota(to)
        assert api.timeouts == [lc._QUOTA_TIMEOUT] * n
    assert lc._QUOTA_TIMEOUT == (5, 10)


def test_overflow_with_only_small_items_does_not_crash():
    """原文配信の日は全件 small になる。5通に入りきらなくても落ちず、省略件数まで合う。"""
    genres = ["株", "AI", "テクノロジー", "スタートアップ", "健康", "競合", "監視アカウント"]
    grouped = {g: [_small(r, g, score=30) for r in range(1, 61)] for g in genres}
    for g, items in grouped.items():
        for it in items:
            it.summary, it.title = "要" * 100, f"{g}の話題{it.rank:02d}" + "あ" * 30
    specs = lc.digest_specs(grouped, slot="morning", digest_date=D, now=NOW)
    _check_limits_and_coverage(grouped, specs)
    assert len(specs) == lc.MAX_MESSAGES
    _check_accounting(grouped, specs)
    assert _omitted(specs)


def test_x_usage_line_hidden_while_x_is_stopped(monkeypatch):
    monkeypatch.setattr(lc.xclient, "ENABLED", False)
    specs, nodes = _usage_node(None)
    assert nodes == [] and "残り使用量" not in _texts(specs[0]["contents"])
