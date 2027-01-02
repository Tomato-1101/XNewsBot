"""配信ジャンルの定義とXの検索キーワード群。

定義は config/genres.toml に外出し(ユーザーが編集する一次ファイル)。
本モジュールは起動時に1度読み込み、辞書として公開する。
collect 時は 日本語(keywords, lang:ja)・英語(keywords_en, lang:en)・公式(accounts, from:)の
最大3クエリになり、exclude 語・exclude_accounts は除外する。feeds は直取り RSS(pipeline collect)。
x_queries はキーワードを使わない生クエリ(AI ジャンルの当事者アカウントの from: など)、
trend_sources は新モデルの登録一覧等の追加の取得元(xnewsbot.trends)、news_max はニュース候補の上限。
watch=true のジャンルは上の収集を使わず、管理画面で登録した監視アカウントの全投稿を集める(xnewsbot.watch)。
公開しない設定(競合ジャンルの語・アカウント等)は、環境変数 XNEWS_PRIVATE_DIR のフォルダの genres.toml から
同じ key のジャンルへ足す(_overlay)。未設定・ファイルなしなら何も足さない。
"""

from __future__ import annotations

import os
import sys
import tomllib
from pathlib import Path

GENRES_FILE = Path(__file__).resolve().parent.parent / "config" / "genres.toml"
# 公開しない設定の置き場所(非公開リポ xnewsbot-cloud の private/)を指す環境変数
PRIVATE_DIR_ENV = "XNEWS_PRIVATE_DIR"
# 上書き用 genres.toml で「後ろに足す」項目。これ以外(min_faves 等)は上書きする
_LIST_FIELDS = ("keywords", "keywords_en", "accounts", "exclude", "exclude_accounts", "feeds",
                "x_queries", "trend_sources", "gn_queries_ja", "gn_queries_en")
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
GN_QUERY_MAX_TERMS = 8  # Google ニュース検索(pipeline._gn_query)の1クエリ上限語数
# 公開3本柱の代表キー(マーケット=株 / 実用AI=AI / テック・ロボ=テクノロジー)。
PUBLIC_PILLAR_KEYS: tuple[str, ...] = ("株", "AI", "テクノロジー")


def private_dir() -> Path | None:
    v = os.environ.get(PRIVATE_DIR_ENV, "").strip()
    return Path(v) if v else None


def _overlay(public: list[dict]) -> None:
    """XNEWS_PRIVATE_DIR/genres.toml があれば、同じ key の公開ジャンルに足す(リストは後ろに追加・ほかは上書き)。"""
    d = private_dir()
    f = d / "genres.toml" if d else None
    if not f or not f.is_file():
        return
    with f.open("rb") as fh:
        data = tomllib.load(fh)
    by_key = {g.get("key"): g for g in public}
    for g in data.get("genre", []):
        base = by_key.get(g.get("key"))
        if base is None:
            raise ValueError(f"{f}: 公開側の genres.toml に無い key です: {g.get('key')}")
        for k, v in g.items():
            if k == "key":
                continue
            if k in _LIST_FIELDS:
                base[k] = list(base.get(k, [])) + list(v)
            else:
                base[k] = v


def _feed(genre: str, f: dict) -> dict:
    """feeds の1要素を {url, name, filter, hours} に正規化する(url 必須。name 省略時は url)。"""
    url = str(f.get("url") or "").strip() if isinstance(f, dict) else ""
    if not url:
        raise ValueError(f"genres.toml: {genre} の feeds に url の無い要素があります: {f}")
    raw_hours = f.get("hours")
    hours = float(raw_hours) if raw_hours is not None else None
    if hours is not None and hours <= 0:
        raise ValueError(f"genres.toml: {genre} の feeds.hours は正の数にしてください: {f}")
    return {"url": url, "name": str(f.get("name") or url), "filter": bool(f.get("filter", False)), "hours": hours}


def _gn_extra(genre: str, field: str, q: dict | list) -> dict:
    """gn_queries_ja / gn_queries_en の1要素を {terms, max} に正規化する(security = true があれば残す)。"""
    if isinstance(q, list):
        terms = [str(t).strip() for t in q if str(t).strip()]
        mx = None
    elif isinstance(q, dict):
        raw_terms = q.get("terms")
        if not isinstance(raw_terms, list):
            raise ValueError(f"genres.toml: {genre} の {field} に terms 配列がありません: {q}")
        terms = [str(t).strip() for t in raw_terms if str(t).strip()]
        mx = int(q["max"]) if q.get("max") is not None else None
        if mx is not None and mx <= 0:
            raise ValueError(f"genres.toml: {genre} の {field}.max は正の整数にしてください: {q}")
    else:
        raise ValueError(f"genres.toml: {genre} の {field} の要素が不正です: {q}")
    if not terms:
        raise ValueError(f"genres.toml: {genre} の {field} に語が1つもありません: {q}")
    if len(terms) > GN_QUERY_MAX_TERMS:
        raise ValueError(
            f"genres.toml: {genre} の {field} は {GN_QUERY_MAX_TERMS} 語以下にしてください({len(terms)} 語): {q}"
        )
    out = {"terms": terms, "max": mx}
    if isinstance(q, dict) and q.get("security"):
        out["security"] = True
    return out


def _xq(genre: str, q: dict) -> dict:
    """x_queries の1要素を {query, max, min_faves} に正規化する(query 必須)。"""
    query = str(q.get("query") or "").strip() if isinstance(q, dict) else ""
    if not query:
        raise ValueError(f"genres.toml: {genre} の x_queries に query の無い要素があります: {q}")
    mf = q.get("min_faves")
    return {"query": query, "max": int(q.get("max", 40)), "min_faves": int(mf) if mf is not None else None}


def _weekday(genre: str, v) -> str | None:
    if v is None:
        return None
    w = str(v).strip().lower()
    if w not in _WEEKDAYS:
        raise ValueError(f"genres.toml: {genre} の weekly_recap は {'/'.join(_WEEKDAYS)} のどれかにしてください: {v}")
    return w


def _load() -> dict[str, dict]:
    with GENRES_FILE.open("rb") as f:
        data = tomllib.load(f)
    out: dict[str, dict] = {}
    entries = data.get("genre", [])
    _overlay(entries)
    for g in entries:
        key = g.get("key")
        if not key:
            raise ValueError(f"genres.toml: key の無い [[genre]] があります: {g}")
        if key in out:
            raise ValueError(f"genres.toml: key が重複しています: {key}")
        out[key] = {
            "label": g.get("label", key),
            "keywords": list(g.get("keywords", [])),
            "exclude": list(g.get("exclude", [])),
            "min_faves": g.get("min_faves"),  # None なら設定の既定値を使う
            "min_faves_en": g.get("min_faves_en"),  # None なら max(min_faves, 英語の既定下限)
            "keywords_en": list(g.get("keywords_en", [])),
            "accounts": [str(a).lstrip("@") for a in g.get("accounts", [])],
            "exclude_accounts": [str(a).lstrip("@") for a in g.get("exclude_accounts", [])],
            "feeds": [_feed(key, f) for f in g.get("feeds", [])],
            "x_queries": [_xq(key, q) for q in g.get("x_queries", [])],
            "gn_queries_ja": [_gn_extra(key, "gn_queries_ja", q) for q in g.get("gn_queries_ja", [])],
            "gn_queries_en": [_gn_extra(key, "gn_queries_en", q) for q in g.get("gn_queries_en", [])],
            "trend_sources": [str(t) for t in g.get("trend_sources", [])],
            "news_max": g.get("news_max"),  # None なら pipeline の既定(NEWS_PER_GENRE)
            "selectable": bool(g.get("selectable", True)),  # false=常時ジャンル(全員に常時配信)
            "enabled": bool(g.get("enabled", True)),  # false=設定で停止(収集・選択・配信から外す)
            "merged_into": str(g["merged_into"]) if g.get("merged_into") else None,
            "watch": bool(g.get("watch", False)),  # true=監視アカウントの全投稿を集めるジャンル
            # true=公開フィードに載せず、配信前レビューで除外・統合せず、今日の要点にも入れない
            "private": bool(g.get("private", False)),
            "tip": bool(g.get("tip", False)),  # true=ニュースを集めず「今日のTips」を載せるジャンル
            "official": bool(g.get("official", False)),  # true=公式の新着を選ばずに全部載せるジャンル(official.py)
            "dedupe_days": int(g["dedupe_days"]) if g.get("dedupe_days") is not None else None,
            "weekly_recap": _weekday(key, g.get("weekly_recap")),
            "empty_note": str(g.get("empty_note") or ""),
            "context_file": str(g["context_file"]) if g.get("context_file") else None,
            # 廃止(2026-10-01): 英語は keywords_en の別クエリで集める。互換のため読み込みだけ残す。
            "lang": str(g.get("lang", "ja")).strip().lower(),
            "note": g.get("note", ""),
        }
    if not out:
        raise ValueError(f"genres.toml にジャンルが1つもありません: {GENRES_FILE}")
    for key, cfg in out.items():
        target = cfg.get("merged_into")
        if target is not None and (target == key or target not in out):
            raise ValueError(f"genres.toml: {key} の merged_into が不正です: {target}")
    return out


# 表示順は genres.toml の記載順(dict は挿入順を保持)
GENRES: dict[str, dict] = _load()
GENRE_KEYS: list[str] = list(GENRES.keys())
# 現在有効なジャンル(enabled=true)
ENABLED_KEYS: list[str] = [k for k in GENRE_KEYS if GENRES[k]["enabled"]]
# オンボーディングで選べるジャンル(enabled=true かつ selectable=true)
SELECTABLE_KEYS: list[str] = [k for k in ENABLED_KEYS if GENRES[k]["selectable"]]
# 全員に常時配信する常時ジャンル(enabled=true かつ selectable=false。現在は「オープンモデル」「公式」「今日のTips」)
ALWAYS_KEYS: list[str] = [k for k in ENABLED_KEYS if not GENRES[k]["selectable"]]
# 監視アカウントの全投稿を集めるジャンル(enabled=true かつ watch=true)
WATCH_KEYS: list[str] = [k for k in ENABLED_KEYS if GENRES[k]["watch"]]
# 「今日のTips」を載せるジャンル(enabled=true かつ tip=true)。収集・キュレーションの対象にしない
TIP_KEYS: list[str] = [k for k in ENABLED_KEYS if GENRES[k]["tip"]]
# Claude と ChatGPT の公式の新着を全部載せるジャンル(enabled=true かつ official=true)
OFFICIAL_KEYS: list[str] = [k for k in ENABLED_KEYS if GENRES[k]["official"]]
# ニュースの収集・キュレーションとは別に作るジャンル。今日の要点に入れず、「ニュースが集まったか」の判定にも数えない
SIDE_KEYS: list[str] = TIP_KEYS + OFFICIAL_KEYS
# 公開しないジャンル(private=true。停止中も含めて非公開扱い)
PRIVATE_KEYS: list[str] = [k for k in GENRE_KEYS if GENRES[k]["private"]]
# 統合済みジャンル -> 統合先キー(例: 暗号資産 -> 株, ロボティクス -> テクノロジー)
ALIASES: dict[str, str] = {k: v["merged_into"] for k, v in GENRES.items() if v.get("merged_into")}


def is_valid_genre(name: str) -> bool:
    return name in GENRES


def is_enabled(genre: str) -> bool:
    return bool(GENRES.get(genre, {}).get("enabled", False))


def canonical_genre(genre: str) -> str:
    """統合済みジャンルなら統合先キー、それ以外はそのまま返す。"""
    return ALIASES.get(genre, genre)


def merged_sources(genre: str) -> list[str]:
    """genre 本人と、genre へ統合された旧ジャンルキーの列(recent_titles の引き継ぎ用)。"""
    return [genre] + [k for k, target in ALIASES.items() if target == genre]


def is_always(genre: str) -> bool:
    return genre in ALWAYS_KEYS


def is_watch(genre: str) -> bool:
    return genre in WATCH_KEYS


def is_private(genre: str) -> bool:
    return genre in PRIVATE_KEYS


def is_public_pillar(genre: str) -> bool:
    """公開3本柱(株・AI・テクノロジー)かどうか。"""
    return genre in PUBLIC_PILLAR_KEYS


def resolve_enabled_genres(enabled: list[str]) -> list[str]:
    """購読者の enabled_genres を現在有効なキーへ解決して表示順(ENABLED_KEYS 順)で返す。
    統合済みキー(merged_into あり)は統合先へ引き継ぎ、停止中(enabled=false)は除く。"""
    chosen = {canonical_genre(g) for g in enabled}
    return [g for g in ENABLED_KEYS if g in chosen]


def display_genres(enabled: list[str]) -> list[str]:
    """配信に出すジャンルを表示順で返す: 常時ジャンル + 解決済み購読ジャンル(重複排除)。"""
    chosen = set(resolve_enabled_genres(enabled)) | set(ALWAYS_KEYS)
    return [g for g in ENABLED_KEYS if g in chosen]


def keywords(genre: str) -> list[str]:
    return GENRES[genre]["keywords"]


def excludes(genre: str) -> list[str]:
    return GENRES[genre].get("exclude", [])


def min_faves(genre: str) -> int | None:
    """ジャンル別の最低いいね数(未指定なら None → 設定の既定値を使う)。"""
    v = GENRES[genre].get("min_faves")
    return int(v) if v is not None else None


def lang(genre: str) -> str:
    """収集の言語フィルタ。"ja"=日本語のみ。"any"/"" なら言語指定なし(英語等も拾う)。"""
    return GENRES[genre].get("lang", "ja")


def keywords_en(genre: str) -> list[str]:
    """英語の X 検索キーワード(空なら英語クエリは投げない)。"""
    return GENRES[genre].get("keywords_en", [])


def accounts(genre: str) -> list[str]:
    """公式・一次情報の X ハンドル(@ なし)。"""
    return GENRES[genre].get("accounts", [])


def exclude_accounts(genre: str) -> list[str]:
    """候補から外す使い回し・煽り系アカウント(@ なし)。"""
    return GENRES[genre].get("exclude_accounts", [])


def feeds(genre: str) -> list[dict]:
    """直取り RSS の [{url, name, filter}]。"""
    return GENRES[genre].get("feeds", [])


def min_faves_en(genre: str) -> int | None:
    """英語クエリの最低いいね数(未指定なら None → 呼び出し側の既定)。"""
    v = GENRES[genre].get("min_faves_en")
    return int(v) if v is not None else None


def x_queries(genre: str) -> list[dict]:
    """キーワードを使わない X の生クエリ [{query, max, min_faves}](無ければ空)。"""
    return GENRES[genre].get("x_queries", [])


def gn_queries_ja(genre: str) -> list[dict]:
    """Google ニュース(日本語)の追加クエリ [{terms, max}](無ければ空)。"""
    return GENRES.get(genre, {}).get("gn_queries_ja", [])


def gn_queries_en(genre: str) -> list[dict]:
    """Google ニュース(英語)の追加クエリ [{terms, max}](無ければ空)。"""
    return GENRES.get(genre, {}).get("gn_queries_en", [])


def trend_sources(genre: str) -> list[str]:
    """話題の取得元の名前(xnewsbot.trends.SOURCES のキー)。"""
    return GENRES[genre].get("trend_sources", [])


def news_max(genre: str) -> int | None:
    """ニュース候補の上限(未指定なら None → pipeline の既定)。"""
    v = GENRES[genre].get("news_max")
    return int(v) if v is not None else None


def dedupe_days(genre: str) -> int | None:
    """この日数内に配信した記事を候補から除くジャンルの日数(未指定なら None)。"""
    return GENRES.get(genre, {}).get("dedupe_days")


def weekly_recap(genre: str) -> str | None:
    """週のまとめを作る曜日("mon".."sun"。未指定なら None)。"""
    return GENRES.get(genre, {}).get("weekly_recap")


def is_recap_day(genre: str, day) -> bool:
    w = weekly_recap(genre)
    return w is not None and _WEEKDAYS[day.weekday()] == w


def empty_note(genre: str) -> str:
    """その日のニュースが0件のとき1通目に出す文(無ければ空)。"""
    return GENRES.get(genre, {}).get("empty_note", "")


def context_text(genre: str) -> str:
    """context_file(XNEWS_PRIVATE_DIR の中のファイル)の中身。指定が無ければ空。
    読めなければ stderr に1行出して空(参考情報なしでキュレーションするだけ)。"""
    name = GENRES[genre].get("context_file")
    if not name:
        return ""
    d = private_dir()
    try:
        if d is None:
            raise FileNotFoundError(f"{PRIVATE_DIR_ENV} が未設定")
        return (d / name).read_text(encoding="utf-8")
    except (OSError, ValueError) as e:
        print(f"  {genre}: context_file を読めず参考情報なしで続行 ({type(e).__name__}: {e})", file=sys.stderr)
        return ""
