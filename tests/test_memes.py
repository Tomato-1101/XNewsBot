"""ミームの調査(xnewsbot/memes.py)。claude・X は呼ばない(差し替え)。"""

from xnewsbot import memes, trends, xclient

OUT = '''調べた結果です。
```json
[{"name": "ドパガキ", "region": "日本", "origin": "ドーパミン中毒の子どもを指す語", "how": "自虐に使う",
  "scale": "流行語として記事化", "x_terms": ["ドパガキ", "x"], "sources": ["https://a/1", "not-url"]},
 {"name": "Huss Huss Huss", "name_original": "Huss Huss Huss", "region": "海外", "x_terms": ["Huss Huss Huss"], "since": "2026年11月"},
 {"region": "日本"}]
```'''


def test_parse_reads_array_inside_text_and_cleans_fields():
    got = memes._parse(OUT)
    assert [m["name"] for m in got] == ["ドパガキ", "Huss Huss Huss"]       # name の無いものは捨てる
    assert got[0]["name_original"] == "ドパガキ"                            # 無ければ name
    assert got[0]["x_terms"] == ["ドパガキ"]                                # 1文字の語は捨てる
    assert got[0]["sources"] == ["https://a/1"]                             # URL でないものは捨てる


def test_parse_no_array_is_empty():
    assert memes._parse("見つかりませんでした") == []


def test_x_evidence_query_and_top_post(monkeypatch):
    seen = {}

    def fake(q, qtype, n, keys, retries=3):
        seen["q"], seen["qtype"] = q, qtype
        return [{"text": "RT @a: x", "likeCount": 999, "url": "https://x/rt"},
                {"text": "小さい", "likeCount": 10, "url": "https://x/1"},
                {"text": "大きい  投稿", "likeCount": 500, "url": "https://x/2"}]
    monkeypatch.setattr(xclient, "fetch_with_retry", fake)
    ev = memes.x_evidence({"name": "H", "x_terms": ["Huss Huss Huss", "#huss"]}, ["k"])
    assert seen["q"] == '("Huss Huss Huss" OR #huss) within_time:72h -filter:replies'
    assert seen["qtype"] == "Top"
    assert ev["x_posts"] == 2                                            # RT は数えない
    assert ev["x_max_likes"] == 500 and ev["x_top_url"] == "https://x/2"
    assert ev["x_samples"][0] == {"text": "大きい 投稿", "likes": 500, "url": "https://x/2"}


def test_x_evidence_failure_is_empty(monkeypatch):
    def boom(*a, **k):
        raise xclient.XClientError("timeout")
    monkeypatch.setattr(xclient, "fetch_with_retry", boom)
    assert memes.x_evidence({"name": "H", "x_terms": ["abc"]}, ["k"]) == {}


def test_candidates_use_top_post_url_or_source(monkeypatch):
    monkeypatch.setattr(memes, "search_list", lambda: memes._parse(OUT))
    monkeypatch.setattr(xclient, "load_keys", lambda: ["k"])
    monkeypatch.setattr(memes, "x_evidence", lambda m, keys: (
        {"x_posts": 3, "x_max_likes": 800, "x_top_url": "https://x/top", "x_samples": []}
        if m["name"] == "Huss Huss Huss" else {}))
    c = memes.candidates(24)
    assert [x["url"] for x in c] == ["https://a/1#:~:text=%E3%83%89%E3%83%91%E3%82%AC%E3%82%AD", "https://x/top"]
    assert c[0]["text"].startswith("ドパガキ（日本）") and c[0]["media"] == "ウェブ"
    assert c[1]["likeCount"] == 800 and c[1]["media"] == "X"
    assert c[1]["trend"]["source"] == "meme_search" and c[1]["trend"]["x_posts"] == 3
    assert "x_top_url" not in c[1]["trend"]
    assert "x_posts" not in c[0]["trend"]                                # 調べられなかった=0件と書かない


def test_memes_sharing_one_article_all_survive_dedupe(monkeypatch):
    """X が使えない日は根拠の記事が URL になる。1本のまとめ記事が複数のミームの根拠でも、別のミームを消さない。"""
    from scripts import pipeline as pl
    monkeypatch.setattr(memes, "search_list", lambda: memes._parse(
        '[{"name": "A構文", "region": "日本", "sources": ["https://a/matome#top"]},'
        ' {"name": "Bダンス", "region": "日本", "sources": ["https://a/matome"]}]'))
    monkeypatch.setattr(xclient, "load_keys", lambda: (_ for _ in ()).throw(RuntimeError("no key")))
    got = pl.merge_news([memes.candidates(24)], pinned=1)
    assert [c["trend"]["name"] for c in got] == ["A構文", "Bダンス"]
    assert all(c["url"].startswith("https://a/matome#:~:text=") for c in got)


def test_registered_as_pinned_source_and_failure_is_empty(monkeypatch):
    assert "meme_search" in trends.SOURCES and "meme_search" in trends.PINNED

    def boom():
        raise RuntimeError("claude down")
    monkeypatch.setattr(memes, "search_list", boom)
    assert trends.SOURCES["meme_search"](24) == []


def test_search_list_runs_each_region_and_survives_one_failure(monkeypatch):
    prompts = []

    def fake(prompt, timeout):
        prompts.append(prompt)
        if "「海外」" in prompt:
            raise RuntimeError("timeout")
        return '[{"name": "ドパガキ", "region": "日本"}, {"name": "ドパガキ", "region": "日本"}]'
    monkeypatch.setattr(memes.explain, "run_claude", fake)
    got = memes.search_list()
    assert [m["name"] for m in got] == ["ドパガキ"]                  # 重複は1件・失敗した地域は空
    assert len(prompts) == 2 and all("__REGION__" not in p and "__TODAY__" not in p for p in prompts)


def test_meme_search_candidates_do_not_fetch_article_body():
    from xnewsbot import articles
    c = {"source": "news", "url": "https://a.test/matome", "trend": {"source": "meme_search"}}
    assert not articles.is_target(c)
    assert articles.is_target({**c, "trend": {"source": "hatena"}})


def test_candidates_while_x_is_stopped(monkeypatch):
    """X の取得元が終了している間は、鍵があっても X に問い合わせない。出典 URL を示せないミームは候補にしない。"""
    from unittest.mock import Mock
    x = Mock(return_value=[])
    monkeypatch.setattr(xclient, "ENABLED", False)
    monkeypatch.setattr(xclient, "load_keys", lambda: ["k"])
    monkeypatch.setattr(xclient, "fetch_with_retry", x)
    monkeypatch.setattr(memes, "search_list", lambda: memes._parse(
        '[{"name": "出典なし", "region": "日本"}, {"name": "不正", "region": "日本", "sources": ["not-url"]},'
        ' {"name": "2件目が有効", "region": "日本", "sources": ["not-url", "https://", "https://bad host/a", "https://a:x/", "https://a/2"], "since": "2026年12月20日に再燃"}]'))
    got = memes.candidates(24)
    x.assert_not_called()
    assert [c["trend"]["name"] for c in got] == ["2件目が有効"]
    assert got[0]["url"].startswith("https://a/2#:~:text=")
    assert got[0]["trend"]["since"] == "2026年12月20日に再燃"


def test_same_meme_from_both_regions_keeps_the_one_with_source(monkeypatch):
    monkeypatch.setattr(memes.explain, "run_claude", lambda prompt, timeout: (
        '[{"name": "A", "region": "海外", "sources": ["https://a/1"]}]' if "「海外」" in prompt
        else '[{"name": "A", "region": "日本"}]'))
    assert [(m["name"], m["region"]) for m in memes.search_list()] == [("A", "海外")]
