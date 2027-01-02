"""公開しない設定(XNEWS_PRIVATE_DIR)と、競合ジャンル用の項目の読み込み。"""
from __future__ import annotations

from datetime import date

import pytest

from xnewsbot import genres


def _private(tmp_path, monkeypatch, toml: str | None = None, context: str | None = None):
    if toml is not None:
        (tmp_path / "genres.toml").write_text(toml, encoding="utf-8")
    if context is not None:
        (tmp_path / "aixone.md").write_text(context, encoding="utf-8")
    monkeypatch.setenv(genres.PRIVATE_DIR_ENV, str(tmp_path))


def test_public_genre_fields():
    g = genres.GENRES["競合"]
    assert g["private"] and g["dedupe_days"] == 60 and g["weekly_recap"] == "mon"
    assert genres.PRIVATE_KEYS == ["競合"] and genres.is_private("競合") and not genres.is_private("AI")
    assert genres.empty_note("競合") == "新しい動きなし" and genres.empty_note("AI") == ""
    assert genres.dedupe_days("AI") is None and genres.dedupe_days("無いジャンル") is None
    assert genres.is_recap_day("競合", date(2026, 11, 23))        # 月曜
    assert not genres.is_recap_day("競合", date(2026, 11, 24))
    assert not genres.is_recap_day("AI", date(2026, 11, 23))


def test_no_private_dir_adds_nothing(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv(genres.PRIVATE_DIR_ENV, raising=False)
    assert genres._load() == genres.GENRES
    assert genres._load()["競合"]["keywords"] == []
    # フォルダはあるが genres.toml が無い場合も何も足さない
    _private(tmp_path, monkeypatch)
    assert genres._load() == genres.GENRES
    # context_file が読めなければ1行出して空
    assert genres.context_text("競合") == ""
    assert capsys.readouterr().err.strip().startswith("競合: context_file を読めず参考情報なしで続行")
    assert genres.context_text("AI") == ""      # 指定の無いジャンルは何も出さない
    assert capsys.readouterr().err == ""


def test_overlay_appends_lists_and_overwrites_scalars(monkeypatch, tmp_path):
    base = genres._load()["AI"]
    _private(tmp_path, monkeypatch, """
[[genre]]
key = "競合"
keywords = ["会社A", "会社B"]
accounts = ["rival_a"]
min_faves = 5

[[genre]]
key = "AI"
keywords = ["足した語"]
""", context="事業の説明\n")
    loaded = genres._load()
    assert loaded["競合"]["keywords"] == ["会社A", "会社B"] and loaded["競合"]["accounts"] == ["rival_a"]
    assert loaded["競合"]["min_faves"] == 5
    assert loaded["競合"]["private"] and loaded["競合"]["dedupe_days"] == 60      # 公開側の値は残る
    assert loaded["AI"]["keywords"] == base["keywords"] + ["足した語"]           # リストは後ろに足す
    assert loaded["AI"]["min_faves"] == base["min_faves"]
    assert genres.context_text("競合") == "事業の説明\n"


def test_overlay_unknown_key_is_error(monkeypatch, tmp_path):
    _private(tmp_path, monkeypatch, '[[genre]]\nkey = "公開側に無い"\nkeywords = ["x"]\n')
    with pytest.raises(ValueError, match="公開側に無い"):
        genres._load()


def test_disabled_and_merged_genres_resolution():
    """ビジネスは enabled=false で停止、暗号資産→株・ロボティクス→テクノロジーへ自動解決され、
    既存購読者の enabled_genres を壊さず3本柱＋競合＋監視アカウントにまとまる。"""
    assert not genres.is_enabled("ビジネス")
    assert not genres.is_enabled("暗号資産") and not genres.is_enabled("ロボティクス")
    for disabled in ("ビジネス", "暗号資産", "ロボティクス"):
        assert disabled not in genres.ENABLED_KEYS
        assert disabled not in genres.SELECTABLE_KEYS
    assert genres.GENRES["株"]["label"] == "マーケット"
    assert genres.GENRES["AI"]["label"] == "実用AI"
    assert genres.GENRES["テクノロジー"]["label"] == "テック・ロボ"
    # 既存 D1 の購読者設定をそのまま渡しても3本柱順＋競合＋監視に解決される
    legacy = ["AI", "株", "暗号資産", "テクノロジー", "ロボティクス", "競合", "ビジネス", "監視アカウント"]
    assert genres.display_genres(legacy) == ["株", "AI", "テクノロジー", "オープンモデル", "競合", "監視アカウント"] + ["公式"] + genres.TIP_KEYS
    # 旧キーだけ購読していた人でも統合先を受け取れる
    assert genres.display_genres(["暗号資産", "ロボティクス"]) == ["株", "テクノロジー", "オープンモデル"] + ["公式"] + genres.TIP_KEYS
    assert genres.display_genres(["ビジネス"]) == genres.ALWAYS_KEYS
    assert genres.merged_sources("株") == ["株", "暗号資産"]
    assert genres.merged_sources("テクノロジー") == ["テクノロジー", "ロボティクス"]
    assert genres.merged_sources("AI") == ["AI"]


def test_curation_tuning_config_fields():
    """案1・2・5 の genres.toml 設定(追加 GN クエリ・語漏れ・検索語順・ロボ RSS の 48h 窓)を検証する。"""
    stock_kw = genres.keywords("株")
    stock_en = genres.keywords_en("株")
    for w in ("業績修正", "増配", "減配", "営業利益", "暗号資産", "イーサリアム", "ソラナ", "XRP"):
        assert w in stock_kw
    assert "ストップ高" not in stock_kw
    assert "ETH" not in stock_kw  # whether/method 等の一般英単語に部分一致して filter=true を壊すため外す
    for w in ("Ethereum", "Solana", "USDC"):
        assert w in stock_en
    assert "XRP" in stock_kw + stock_en  # filter=true 用には keywords 側の XRP が効く
    assert genres.gn_queries_ja("株") and "上方修正" in genres.gn_queries_ja("株")[0]["terms"]

    # 実用AI: Codex・GitHub Copilot が Google ニュースの先頭8語に日英とも入る
    assert "Codex" in genres.keywords("AI")[:8] and "GitHub Copilot" in genres.keywords("AI")[:8]
    assert "Codex" in genres.keywords_en("AI")[:8] and "GitHub Copilot" in genres.keywords_en("AI")[:8]

    # テック・ロボ: 先頭8語はロボ・半導体優先、セキュリティは別枠、ロボ3英語 RSS は 48h、MONOist 絞り込み語あり
    tech_ja_head = genres.keywords("テクノロジー")[:8]
    tech_en_head = genres.keywords_en("テクノロジー")[:8]
    assert "ロボット" in tech_ja_head and "半導体" in tech_ja_head
    assert "サイバー攻撃" not in tech_ja_head and "情報漏えい" not in tech_ja_head
    assert "robotics" in tech_en_head and "semiconductor" in tech_en_head
    assert "cybersecurity" not in tech_en_head and "data breach" not in tech_en_head
    assert genres.gn_queries_ja("テクノロジー") and genres.gn_queries_ja("テクノロジー")[0]["max"] <= 4
    for w in ("協働ロボット", "自律走行", "ファナック", "安川電機", "ドローン配送"):
        assert w in genres.keywords("テクノロジー")
    by_name = {f["name"]: f for f in genres.feeds("テクノロジー")}
    for name in ("The Robot Report", "IEEE Spectrum", "New Atlas"):
        assert by_name[name]["hours"] == 48.0
    assert by_name["Techmeme"]["hours"] is None

    # 3本柱の X キーワード検索クエリが Twitter 検索の512字上限に対して20字以上の余裕を持つこと
    from xnewsbot import xclient
    for g in genres.PUBLIC_PILLAR_KEYS:
        assert len(xclient.build_keyword_query(genres.keywords(g), "ja", 24, genres.excludes(g))) <= 512 - 20
        assert len(xclient.build_keyword_query(genres.keywords_en(g), "en", 24, genres.excludes(g))) <= 512 - 20


def test_startup_shipbuilding_genre():
    """スタートアップ・造船(2026-12-26 追加): テック・ロボの次に出し、3本柱の件数・非公開には入れない。
    X が使えない日でも成り立つよう、造船は Google ニュースの別枠で必ず検索する。"""
    g = "スタートアップ"
    assert genres.GENRES[g]["label"] == "スタートアップ・造船"
    assert genres.display_genres(["競合", g, "テクノロジー"]) == ["テクノロジー", g, "オープンモデル", "競合"] + ["公式"] + genres.TIP_KEYS
    assert g in genres.SELECTABLE_KEYS
    assert not genres.is_public_pillar(g) and not genres.is_private(g)
    assert genres.dedupe_days(g) == 14
    assert "造船" not in genres.keywords(g)[:8]  # 主クエリは資金調達、造船は別枠
    assert "造船" in genres.gn_queries_ja(g)[0]["terms"]
    assert "shipbuilding" in genres.gn_queries_en(g)[0]["terms"]


def test_healthcare_genre():
    """ヘルスケア(key=健康)(2026-12-26 配信開始)。ミームは 12-28 に廃止: 選べて、3本柱の件数・非公開には入れない。"""
    assert genres.GENRES["健康"]["label"] == "ヘルスケア"
    assert "健康" in genres.SELECTABLE_KEYS and "ミーム" not in genres.SELECTABLE_KEYS
    assert not genres.is_public_pillar("健康") and not genres.is_private("健康")
    assert genres.dedupe_days("健康") == 14
    assert genres.display_genres(["ミーム", "競合", "健康", "スタートアップ", "監視アカウント"]) == [
        "スタートアップ", "健康", "オープンモデル", "競合", "監視アカウント"] + ["公式"] + genres.TIP_KEYS
    # 一般語は健康法・商品紹介ばかり拾うので入れない
    assert not {"健康", "睡眠", "ダイエット", "栄養"} & set(genres.keywords("健康"))
    assert genres.gn_queries_ja("健康") and genres.keywords_en("健康") and genres.feeds("健康")


def test_open_models_genre():
    """オープンモデル(2026-12-29 追加): 購読設定を変えずに全員へ出す。Hugging Face の新着を使い、3本柱の件数・非公開には入れない。"""
    g = "オープンモデル"
    assert g in genres.ALWAYS_KEYS and g not in genres.TIP_KEYS
    assert genres.trend_sources(g) == ["hf_models"] and genres.trend_sources("AI") == []
    assert not genres.is_public_pillar(g) and not genres.is_private(g)
    assert genres.dedupe_days(g) == 14


def test_gn_queries_and_feed_hours_validation():
    assert genres._feed("T", {"url": "https://e.com/rss", "name": "E", "hours": 48})["hours"] == 48.0
    with pytest.raises(ValueError, match="hours"):
        genres._feed("T", {"url": "https://e.com/rss", "hours": 0})
    assert genres._gn_extra("T", "gn_queries_ja", ["A", "B"]) == {"terms": ["A", "B"], "max": None}
    assert genres._gn_extra("T", "gn_queries_ja", {"terms": ["A"], "max": 5}) == {"terms": ["A"], "max": 5}
    eight = [f"w{i}" for i in range(genres.GN_QUERY_MAX_TERMS)]
    assert genres._gn_extra("T", "gn_queries_ja", {"terms": eight, "max": 4}) == {"terms": eight, "max": 4}
    nine = [f"w{i}" for i in range(genres.GN_QUERY_MAX_TERMS + 1)]
    with pytest.raises(ValueError, match="語以下"):
        genres._gn_extra("T", "gn_queries_ja", {"terms": nine, "max": 4})
    with pytest.raises(ValueError, match="語以下"):
        genres._gn_extra("T", "gn_queries_en", nine)
    with pytest.raises(ValueError, match="max"):
        genres._gn_extra("T", "gn_queries_ja", {"terms": ["A"], "max": 0})
    with pytest.raises(ValueError, match="語が1つもありません"):
        genres._gn_extra("T", "gn_queries_ja", {"terms": []})
