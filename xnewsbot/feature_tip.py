"""「今日のClaude機能」: Claude のアプリの機能を毎朝1つ、詳しく紹介する(genres.toml の tip = true のジャンル)。

- 選び方: 公式の更新履歴(RSS)に新しい項目があり、その中に普通の利用者が使える新機能があればそれ。
  無ければ config/claude_features.toml から、まだ紹介していない物を上から順に、全部済んだら一番前に紹介した物。
  一覧は7件より多いので、同じ機能が1週間以内に再び出ることは無い。
- 書き方: ヘッドレス Claude が公式の説明を読んで書き、「知っておくべき重要度」を1〜10で付ける(ops/feature_tip_prompt.md)。
  重要度は NewsItem.score に10倍して入れる(表を増やさない。表示側は10で割って出す)。
- 記録: DB の横の feature_tips.json(クラウドでは d1sync が kv と行き来させる)。書くのは取り込みが済んだ時だけなので、
  途中で失敗した日の新機能は翌日また候補になる。
- 作れない日(claude の利用上限・時間切れなど)は、一覧の1件を短く紹介する。毎日必ず出すため。
  紹介した扱いにするので、同じ機能で何日も止まらない。
- 同じ日の2回目以降(今すぐ配信・復旧)は、その日の記事を使い回す(短い紹介だった日は作り直す)。
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from . import explain, newsfeeds
from .config import get_settings

ROOT = Path(__file__).resolve().parent.parent
CATALOG_PATH = ROOT / "config" / "claude_features.toml"
PROMPT_PATH = ROOT / "ops" / "feature_tip_prompt.md"
SOURCE_NAME = "Claude 公式"
# 公式の RSS。取れない時だけ、同じページから作られた写し(リンクは同じ。時刻は日付だけ)を使う
CHANGELOG_FEEDS = ("https://claude.com/changelog/rss.xml",
                   "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/feed_claude_changelog.xml")
# 新機能とみなす範囲。毎日見るので普段は前日分だけが残る(既に見た項目は seen で除く)。
# 配信に失敗した日や、日付をさかのぼって載る項目を拾えるよう3日にする
NEW_DAYS = 3
SEEN_MAX = 300
TIMEOUT = 420       # 秒。claude 1回分(全体の上限は ops/deliver.sh)
ATTEMPTS = 2        # 時間切れ・書式の崩れでやり直す回数を含む
DETAIL_MIN = 300    # これより短い説明は「詳しい紹介」になっていないとみなす
OFFICIAL_HOSTS = ("claude.com", "anthropic.com")


class TipError(Exception):
    pass


# ---------------------------------------------------------------- 一覧と記録

def catalog() -> list[dict]:
    with CATALOG_PATH.open("rb") as f:
        return tomllib.load(f)["feature"]


def state_path() -> Path:
    return Path(get_settings().db_path).resolve().parent / "feature_tips.json"


def load_state() -> dict:
    """{"date": 最後に紹介した日, "tip": その記事, "shown": {機能id: 日付}, "seen": [見た更新履歴の URL]}。
    無い・壊れているときは空(最初からやり直すだけで、配信は止めない)。"""
    try:
        s = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    s = s if isinstance(s, dict) else {}
    return {"date": s.get("date") or "", "tip": s.get("tip"),
            "shown": dict(s.get("shown") or {}), "seen": list(s.get("seen") or [])}


def save_state(tip: dict, day: date) -> None:
    """取り込んだ記事を記録する。同じ日に使い回した時は何も変わらない。"""
    s = load_state()
    for fid in [*tip.get("unavailable", []), *([tip["id"]] if tip["kind"] == "catalog" else [])]:
        s["shown"][fid] = day.isoformat()
    s["seen"] = list(dict.fromkeys(s["seen"] + tip.get("seen", [])))[-SEEN_MAX:]
    s.update(date=day.isoformat(), tip=tip)
    state_path().write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- 候補

def new_entries(seen: list[str], now: datetime | None = None) -> list[dict]:
    """公式の更新履歴のうち、まだ見ていない直近 NEW_DAYS 日の項目(新しい順)。"""
    now = now or datetime.now(UTC)
    items = []
    for url in CHANGELOG_FEEDS:
        items = newsfeeds.fetch_feed(url, SOURCE_NAME, within_hours=None)
        if items:
            break
        print(f"  Claude機能: 更新履歴を取れません ({url})", file=sys.stderr)
    known = set(seen)
    out = [{"title": it.title, "url": it.url, "published": it.published} for it in items
           if it.published and it.published >= now - timedelta(days=NEW_DAYS) and it.url not in known]
    out.sort(key=lambda e: e["published"], reverse=True)
    return [{**e, "published": e["published"].isoformat()} for e in out]


def next_feature(shown: dict[str, str], skip: set[str] = frozenset()) -> dict:
    """次に紹介する既存の機能。未紹介(一覧の順) → 紹介日の古い順。"""
    return min((f for f in catalog() if f["id"] not in skip), key=lambda f: shown.get(f["id"], ""))


# ---------------------------------------------------------------- 生成

def build_prompt(entries: list[dict], feature: dict, day: date) -> str:
    data = {"today": day.isoformat(), "new_entries": entries,
            "feature": {k: feature[k] for k in ("id", "name", "about", "url")}}
    return PROMPT_PATH.read_text(encoding="utf-8").replace("__DATA__", json.dumps(data, ensure_ascii=False, indent=1))


def _clean(v) -> str:
    return re.sub(r"^[ \t]{0,3}#{1,6}[ \t]*", "", str(v or ""), flags=re.M).replace("**", "").strip()


def parse(text: str, entries: list[dict], feature: dict) -> dict | None:
    """claude の出力を検査して記事にする。機能が今は使えないと分かった時は None。崩れていれば TipError。"""
    try:
        d = json.loads(text[text.index("{"):text.rindex("}") + 1], strict=False)  # 長い文の中の生の改行は許す
    except ValueError as e:
        raise TipError(f"JSON になっていない: {e}") from e
    kind = d.get("kind")
    if kind == "unavailable":
        return None
    if kind == "new":
        hit = next((e for e in entries if e["url"] == d.get("url")), None)
        if hit is None:
            raise TipError("新機能の url が更新履歴の項目に無い")
        fid, url, published = hit["url"], hit["url"], hit["published"]
    elif kind == "catalog":
        fid, url, published = feature["id"], feature["url"], ""
    else:
        raise TipError(f"kind が不正: {kind}")
    title, summary, detail, reason = (_clean(d.get(k)) for k in ("title", "summary", "detail", "importance_reason"))
    detail = re.sub(r"\n+(?=【[^】\n]+】)", "\n\n", detail)  # 見出しの前を1行空けて読みやすくする
    n = d.get("importance")
    if type(n) is not int or not 1 <= n <= 10:
        raise TipError(f"importance が1〜10の整数でない: {n}")
    if not (title and summary and reason):
        raise TipError("title・summary・importance_reason のどれかが空")
    if len(detail) < DETAIL_MIN:
        raise TipError(f"detail が短すぎる({len(detail)}字)")
    urls = [url]
    sources = d.get("sources")
    for u in sources if isinstance(sources, list) else []:
        if not isinstance(u, str) or not u.startswith("https://") or u in urls:
            continue
        host = urlsplit(u).hostname or ""
        if any(host == h or host.endswith("." + h) for h in OFFICIAL_HOSTS):
            urls.append(u)
    return {"kind": kind, "id": fid, "title": ("新機能: " if kind == "new" else "") + title, "summary": summary,
            "detail": f"知っておくべき重要度: {n}/10\n{reason}\n\n{detail}", "importance": n,
            "urls": urls[:3], "published": published}


def fallback(feature: dict) -> dict:
    """紹介文を作れなかった日の短い紹介(一覧の説明と公式ページへのリンクだけ)。"""
    n = feature["importance"]
    return {"kind": "catalog", "id": feature["id"], "title": feature["name"], "summary": feature["about"],
            "detail": f"知っておくべき重要度: {n}/10\n\n{feature['about']}\n\n"
                      "今日は詳しい説明を作れなかったため、短い紹介です。使い方は下の公式ページにあります。",
            "importance": n, "urls": [feature["url"]], "published": "", "short": True}


def generate(day: date, run=explain.run_claude) -> dict:
    """今日の記事。取り込み済みの日はその記事を返す(claude を呼ばない)。作れなければ短い紹介。"""
    st = load_state()
    if st["date"] == day.isoformat() and st["tip"]:
        if not st["tip"].get("short"):
            return st["tip"]
        st["shown"].pop(st["tip"]["id"], None)  # 短い紹介で済ませた日は、同じ機能で詳しい紹介を作り直す
    try:
        entries = new_entries(st["seen"])
    except Exception as e:  # 受信の途中切れなど。新着なしとして一覧から紹介する
        print(f"  Claude機能: 更新履歴を読めず ({e!r})", file=sys.stderr)
        entries = []
    unavailable: list[str] = []
    for _ in range(ATTEMPTS):
        feature = next_feature(st["shown"], set(unavailable))
        try:
            tip = parse(run(build_prompt(entries, feature, day), timeout=TIMEOUT), entries, feature)
        except Exception as e:  # どんな失敗でも最後は短い紹介に進む(毎日必ず出すため)
            print(f"  Claude機能: 作れず ({e})", file=sys.stderr)
            continue
        if tip is None:  # 提供が終わった機能。次の候補で書き直す
            unavailable.append(feature["id"])
            continue
        return {**tip, "unavailable": unavailable, "seen": [e["url"] for e in entries]}
    # 新機能は見た扱いにしない(翌日もう一度候補にする)
    return {**fallback(next_feature(st["shown"], set(unavailable))), "unavailable": unavailable, "seen": []}


# ---------------------------------------------------------------- 取り込み用の形

def as_curated(tip: dict, genre: str) -> tuple[list[dict], list[dict]]:
    """(curated の配列, 出典の配列)。digest.ingest_curated にそのまま渡せる形。"""
    item = {"title": tip["title"], "summary": tip["summary"], "detail": tip["detail"], "importance": "big",
            "score": tip["importance"] * 10, "genres": [genre], "source_idxs": list(range(len(tip["urls"])))}
    sources = [{"source": "news", "text": tip["title"], "url": u, "media": SOURCE_NAME,
                "createdAt": tip["published"]} for u in tip["urls"]]
    return [item], sources
