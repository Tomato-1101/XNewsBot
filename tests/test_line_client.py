from __future__ import annotations

import json

import pytest
from datetime import date, datetime
from zoneinfo import ZoneInfo

from xnewsbot import line_client as lc
from xnewsbot.models import NewsItem

D = date(2026, 6, 8)  # 月曜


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


def _bytes(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def test_genre_select_marks_selected():
    spec = lc.genre_select_spec(["AI"])
    labels = [q["label"] for q in spec["quick_reply"]]
    assert any(l.startswith("✓") and "AI" in l for l in labels)
    assert any(l.startswith("＋") for l in labels)


_BASE = "https://example.com/"
PAGE = "https://x.example/n/20260608-morning-1-sig"


def _specs(grouped, **kw):
    return lc.digest_specs(grouped, **{"slot": "morning", "digest_date": D, "page_url": PAGE, **kw})


def _points(specs) -> list[str]:
    """要点の行の見出しを順に。"""
    return [c["contents"][1]["text"] for c in specs[0]["contents"]["body"]["contents"] if c["type"] == "box"]


def test_digest_is_one_short_message_that_only_opens_the_page():
    grouped = {"ロボティクス": [], "AI": [_big()], "株": [_small(0), _small(1)]}
    specs = _specs(grouped)
    assert [s["type"] for s in specs] == ["flex"]                    # 配信は必ず1通
    texts = _texts(specs[0]["contents"])
    assert texts[0] == "6月8日(月) 朝のニュース"
    assert _points(specs) == ["大きな出来事", "小さな話題0", "小さな話題1"]
    assert "重要な要約" not in texts and "残り使用量" not in texts
    # 押してもトークに何も送られない(postback・message が1つも無い)
    acts = _actions(specs)
    assert {a["type"] for a in acts} == {"uri"} and "quick_reply" not in specs[0]
    assert acts[0]["uri"] == f"{PAGE}?a={lc.title_hash('大きな出来事')}"
    assert acts[-1] == {"type": "uri", "label": "全部読む（3件）", "uri": PAGE}
    assert specs[0]["alt"] == "6月8日(月) 朝のニュース｜大きな出来事 ほか2件"


def test_evening_heading_and_empty():
    assert _texts(_specs({"AI": [_big()]}, slot="evening")[0]["contents"])[0] == "6月8日(月) 夜のニュース"
    assert [s["type"] for s in _specs({"AI": []})] == ["text"]


def test_points_order_big_by_score_then_small():
    """big を score 降順(同点はジャンル順) → small を score 降順、最大5本。"""
    assert lc.ALWAYS_KEYS == ["オープンモデル", "今日のTips"]  # Tips は要点に入れない(test_feature_tip.py)
    grouped = {
        "AI": [_big("AI", 0, score=70, title="AI大"), _small(1, "AI", score=90)],
        "株": [_big("株", 0, score=85, title="株大"), _small(2, "株", score=60)],
        "テクノロジー": [_big("テクノロジー", 0, score=70, title="テック大"), _small(3, "テクノロジー", score=60)],
        "ロボティクス": [_big("ロボティクス", 0, score=10, title="話題大")],
    }
    assert _points(_specs(grouped)) == ["株大", "AI大", "テック大", "話題大", "小さな話題1"]


def test_points_exclude_private_genre_even_when_filling_with_small():
    """private のジャンル(競合)は要点に入れない(small で埋めるときも、score が高くても)。"""
    grouped = {"AI": [_big("AI", 0, score=70, title="AI大"), _small(1, "AI", score=30)],
               "競合": [_small(i, "競合", score=55) for i in range(5)]}
    assert _points(_specs(grouped)) == ["AI大", "小さな話題1"]
    # 競合しか無い日でも、ページへのボタンは出る
    only = _specs({"競合": grouped["競合"]})
    assert _points(only) == [] and [a["uri"] for a in _actions(only)] == [PAGE]


def test_points_always_genre_first_when_configured(monkeypatch):
    monkeypatch.setattr(lc, "ALWAYS_KEYS", ["ロボティクス"])
    grouped = {"AI": [_big("AI", 0, score=70, title="AI大")],
               "ロボティクス": [_big("ロボティクス", 0, score=10, title="話題大")]}
    assert _points(_specs(grouped)) == ["話題大", "AI大"]


@pytest.mark.parametrize("title", ["長" * 1000, "長" * 50000])
def test_abnormally_long_titles_stay_within_line_limits(title):
    """上限を1つでも超えると LINE は push 全体を拒否し、その日の配信が無くなる。"""
    specs = _specs({"AI": [_big(rank=r, title=f"{r}{title}") for r in range(5)]})
    assert len(specs[0]["alt"]) <= 400 and _bytes(specs[0]["contents"]) <= lc.BUBBLE_MAX_BYTES
    assert len(_actions(specs)) == 6


def test_source_urls_never_reach_the_message():
    it = _big()
    it.source_urls = ["javascript:alert(1)", _BASE + "a" * 5000]
    blob = json.dumps(_specs({"AI": [it]}), ensure_ascii=False)
    assert "javascript:" not in blob and "example.com" not in blob


def test_spec_to_sdk_message_text_and_flex():
    """line-bot-sdk v3 への変換が壊れていないか(API名の検証)。"""
    msg = lc._spec_to_message(lc.text_spec("こんにちは", [{"label": "実用AI", "data": "genre:AI"}]))
    assert msg.text == "こんにちは" and msg.quick_reply is not None
    flex = lc._spec_to_message(_specs({"AI": [_big()]})[0]).to_dict()
    assert flex["altText"] == "6月8日(月) 朝のニュース｜大きな出来事"
    assert flex["contents"]["type"] == "bubble" and PAGE in json.dumps(flex)


# ---- 残りの警告(少ない時・取得失敗の時だけ) ----

OK_X = {"used": 9870, "remaining": 3_040_677}
X_LABEL, LINE_LABEL = "X（ニュース取得）  ", "LINE（配信）  "


def _warnings(x_usage=OK_X, line_quota=None) -> list[str]:
    return [t for t in _texts(_specs({"AI": [_big()]}, x_usage=x_usage, line_quota=line_quota)[0]["contents"])
            if t.startswith((X_LABEL, LINE_LABEL))]


@pytest.mark.parametrize("usage,expected", [
    (OK_X, []),
    ({"used": 10_000, "remaining": 70_000}, []),      # ちょうど7日分は出さない
    ({"used": 10_000, "remaining": 69_999}, ["要チャージ: 残り 69,999クレジット（約$0.70）・あと約6日／今回 10,000"]),
    ({"used": 0, "remaining": 70_000}, []),
    ({"used": 0, "remaining": 0}, ["要チャージ: 残り 0クレジット（約$0.00）／今回 0"]),   # 尽きた日は日数を出さない
    (None, [lc.USAGE_FAILED]), ({}, [lc.USAGE_FAILED]), ({"used": "x", "remaining": 1}, [lc.USAGE_FAILED]),
])
def test_x_usage_warning(monkeypatch, usage, expected):
    monkeypatch.setattr(lc.xclient, "ENABLED", True)
    assert _warnings(usage) == [X_LABEL + t for t in expected]
    monkeypatch.setattr(lc.xclient, "ENABLED", False)   # 取得元が終了している間は出さない
    assert _warnings(usage) == []


@pytest.mark.parametrize("quota,expected", [
    ({"limit": 200, "used": 45, "cost": 3}, []),
    (None, []), ({"limit": 200, "used": 1}, []), ({"limit": 200, "used": 1, "cost": 0}, []),
    ({"limit": 200, "used": 176, "cost": 3}, []),     # ちょうど7回は出さない
    ({"limit": 200, "used": 177, "cost": 3}, ["要注意: 今月 残り 20/200通・あと約6回／今回 3通"]),
    ({"limit": 200, "used": 199, "cost": 3}, ["要注意: 今月 残り 0/200通・あと約0回／今回 3通"]),
])
def test_line_quota_warning(quota, expected):
    assert _warnings(line_quota=quota) == [LINE_LABEL + t for t in expected]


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
