"""その日のニュースを読む Web ページ(購読者ごとに1枚)。LINE の「全部読む」と要点の行から開く。

ここが HTML を組み立てて kv(`page:<YYYYMMDD>:<slot>:<購読者id>`)に置き、Cloudflare Worker は署名を確かめて
そのまま返すだけにする(cloud/worker/src/page.ts)。見た目と市況・決算の並べ方を Worker に二重に持たせないため。

- URL は署名つき(推測できない)。購読者によっては非公開のジャンル(競合)が入るので、番号だけで開けるようにしない。
- 記事の本文・見出し・URL は外部由来。テンプレートは全部自動エスケープ、リンクは lc._safe_uri を通した http(s) だけ。
- kv の値は gzip+base64(D1 の TEXT 列に入れるため)。圧縮は同じ HTML なら同じ値になる(mtime=0)。
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import logging
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader
from sqlalchemy import text
from sqlmodel import Session

from . import digest
from . import line_client as lc
from .config import get_settings
from .genres import TIP_KEYS, display_genres, empty_note
from .models import NewsItem, Subscriber

log = logging.getLogger(__name__)

MAX_SOURCES = 3
US_EARNINGS_OPEN = 8     # 米国の決算予定で最初から見せる行数(残りは「ほか N 社」を押すと開く)
SURPRISE_OPEN = 5        # 決算サプライズも同じ
# 時刻が「21:30」「翌03:00」でない予定(昼ごろ・寄り前・引け後)の at は近似なので、過ぎても3時間は出す
SCHEDULE_APPROX_GRACE = timedelta(hours=3)
COUNTRY_LABELS = {"JP": "日本", "US": "米国"}
KV_DDL = ("CREATE TABLE IF NOT EXISTS kv (key VARCHAR NOT NULL PRIMARY KEY, value TEXT NOT NULL, "
          "updated_at VARCHAR NOT NULL)")

_env = Environment(loader=FileSystemLoader(Path(__file__).resolve().parent / "templates"), autoescape=True,
                   trim_blocks=True, lstrip_blocks=True)


# ---------------------------------------------------------------- URL と保存

def _sig(secret: str, sub_id: int, d: date, slot: str) -> str:
    """Worker(page.ts)と同じ計算。鍵は LINE のチャネルシークレット(Actions と Worker の両方に既にある)。"""
    return _mac(secret, f"xnewsbot-page:v1:{sub_id}:{d:%Y%m%d}:{slot}")


def _mac(secret: str, msg: str) -> str:
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()[:32]


def _secret() -> str:
    secret = get_settings().line_channel_secret
    if not secret:
        raise RuntimeError("LINE_CHANNEL_SECRET が未設定のため、ニュースのページの URL を作れません")
    return secret


def page_url(sub_id: int, d: date, slot: str) -> str:
    return f"{get_settings().page_base_url.rstrip('/')}/n/{d:%Y%m%d}-{slot}-{sub_id}-{_sig(_secret(), sub_id, d, slot)}"


def existing_url(session: Session, sub_id: int, d: date, slot: str) -> str | None:
    """もう作ってあるページの URL。無い・調べられない時は None。"""
    try:
        if session.execute(text("SELECT 1 FROM kv WHERE key = :k"), {"k": kv_key(sub_id, d, slot)}).first():
            return page_url(sub_id, d, slot)
    except Exception as e:
        session.rollback()
        log.warning("作ってあるページを調べられず: %s", type(e).__name__)
    return None


def home_path(sub_id: int) -> str:
    """いつも最新の回を開く場所(ホーム画面のアイコンと通知が開く)。"""
    return f"/n/home-{sub_id}-{_mac(_secret(), f'xnewsbot-home:v1:{sub_id}')}"


def kv_key(sub_id: int, d: date, slot: str) -> str:
    return f"page:{d:%Y%m%d}:{slot}:{sub_id}"


def pack(html: str) -> str:
    return base64.b64encode(gzip.compress(html.encode("utf-8"), 9, mtime=0)).decode("ascii")


def unpack(value: str) -> str:
    return gzip.decompress(base64.b64decode(value)).decode("utf-8")


def save(session: Session, key: str, html: str) -> int:
    """kv に置く。中身が同じなら書かない。戻り値は保存する値のバイト数。"""
    session.execute(text(KV_DDL))
    row = session.execute(text("SELECT value FROM kv WHERE key = :k"), {"k": key}).first()
    value = pack(html)
    if row is None or row[0] != value:
        session.execute(text("INSERT OR REPLACE INTO kv (key, value, updated_at) VALUES (:k, :v, :t)"),
                        {"k": key, "v": value, "t": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")})
    session.commit()
    return len(value)


# ---------------------------------------------------------------- 市況・予定・決算

def _trend(v: float) -> str:
    return "up" if v > 0 else "down" if v < 0 else "flat"


def _market_row(m: dict) -> dict | None:
    """市況1行(ラベル/終値/前日比)。終値やラベルが無い行は出さない。"""
    label = str(m.get("label") or m.get("key") or "")
    try:
        close = float(m.get("close"))
    except (TypeError, ValueError):
        return None
    if not label:
        return None
    kind = m.get("kind")
    value = {"fx": f"{close:,.2f}円", "yield": f"{close:.2f}%", "crypto": f"${close:,.0f}"}.get(kind, f"{close:,.0f}")
    raw, unit = (m.get("change"), "pt") if kind == "yield" else (m.get("change_pct"), "%")
    try:
        v = round(float(raw), 2) or 0.0  # -0.00 を出さない
    except (TypeError, ValueError):
        return {"label": label, "value": value, "change": "—", "trend": "flat"}
    return {"label": label, "value": value, "change": f"{v:+.2f}{unit}", "trend": _trend(v)}


def _upcoming(events: list[dict], now: datetime) -> list[dict]:
    """at 順(at 無しは最後)。作った時点で過ぎている予定と、名前の無い予定は出さない。"""
    rows = []
    for ev in events:
        if not ev.get("name"):
            continue
        at = lc._parse_time(ev.get("at")) if ev.get("at") else None
        approx = not re.fullmatch(r"翌?\d{1,2}:\d{2}", str(ev.get("time_label") or ""))
        if at is None or at + (SCHEDULE_APPROX_GRACE if approx else timedelta(0)) >= now:
            rows.append((at, ev))
    rows.sort(key=lambda p: (p[0] is None, p[0] or now))
    return [ev for _at, ev in rows]


def _event_row(ev: dict, name: str | None = None) -> dict:
    figs = "　".join(f"{lab} {v}" for lab, v in (("予想", ev.get("forecast")), ("前回", ev.get("previous"))) if v)
    return {"time": str(ev.get("time_label") or "未定"), "name": name or str(ev["name"]), "note": figs}


def _by_country(items: list[dict]) -> list[tuple[str, list[dict]]]:
    """(国名, 行) を日本 → 米国 → その他(出てきた順)で。国の中の並びは items のまま。"""
    order = ["JP", "US"] + [c for c in dict.fromkeys(str(ev.get("country") or "") for ev in items)
                            if c not in ("JP", "US")]
    groups = [(c, [ev for ev in items if str(ev.get("country") or "") == c]) for c in order]
    return [(c, evs) for c, evs in groups if evs]


def _company(ev: dict) -> str:
    """節の見出しが「決算予定」なので、末尾の「決算」「説明会」は省く。★は株探の注目。"""
    name = str(ev.get("name") or "")
    name = re.sub(r"\s*(決算|説明会)$", "", name) or name
    for long, short in (("ホールディングス", "HD"), ("フィナンシャルグループ", "FG")):
        name = name.replace(long, short)
    return ("★" if ev.get("star") else "") + name


def _earnings(events: list[dict]) -> list[dict]:
    """決算予定と説明会 → [{title, rows, rest}]。日本は場中・引け後に分けて時刻ごとに社名をまとめる。"""
    out: list[dict] = []
    for country, evs in _by_country(events):
        label = COUNTRY_LABELS.get(country, country or "その他")
        if country != "JP":
            rows = [_event_row(ev, _company(ev)) for ev in evs]
            out.append({"title": label, "rows": rows[:US_EARNINGS_OPEN], "rest": rows[US_EARNINGS_OPEN:]})
            continue
        earn = [ev for ev in evs if ev.get("kind") == "earnings"]
        for cap, part in (
            ("場中（15:30まで・時刻は目安）", [ev for ev in earn if ev.get("session") == "intraday"]),
            ("引け後・時刻未定", [ev for ev in earn if ev.get("session") != "intraday"]),
            ("説明会", [ev for ev in evs if ev.get("kind") == "ir"]),
        ):
            by_time: dict[str, list[str]] = {}
            for ev in part:
                by_time.setdefault(str(ev.get("time_label") or "未定"), []).append(_company(ev))
            if by_time:
                out.append({"title": f"{label} {cap}", "rest": [], "rows": [
                    {"time": t, "name": "、".join(names), "note": ""} for t, names in by_time.items()]})
    return out


def _surprise_row(ev: dict) -> dict | None:
    """決算サプライズ1行。騰落率か名前が無い行は出さない。"""
    try:
        pct = float(ev.get("move_pct"))
    except (TypeError, ValueError):
        return None
    if not ev.get("name"):
        return None
    # 色は本人の指定で上昇=緑・下落=赤(市況の前日比とは別)。色だけに頼らず ▲▼ も付ける
    mark = {"up": "▲", "down": "▼"}.get(_trend(pct), "")
    return {"move": f"{mark}{pct:+.1f}%", "trend": _trend(pct), "name": str(ev["name"]),
            "label": str(ev.get("move_label") or ""), "note": str(ev.get("headline") or "")}


def _surprises(events: list[dict]) -> list[dict]:
    out = []
    for country, evs in _by_country(events):
        rows = [r for r in (_surprise_row(ev) for ev in evs) if r]
        if rows:
            out.append({"title": COUNTRY_LABELS.get(country, country or "その他"),
                        "rows": rows[:SURPRISE_OPEN], "rest": rows[SURPRISE_OPEN:]})
    return out


def market_context(market: list[dict] | None, schedule: list[dict] | None, now: datetime) -> dict:
    """市況・今日の予定・決算予定・決算サプライズ。無い節は空(テンプレートが出さない)。"""
    schedule = schedule or []
    rows = [(m, r) for m in market or [] if (r := _market_row(m))]
    up = _upcoming([ev for ev in schedule if ev.get("kind") != "surprise"], now)
    earnings = [ev for ev in up if ev.get("kind") in ("earnings", "ir")]
    return {
        "market": [r for _m, r in rows],
        "has_crypto": any(m.get("kind") == "crypto" for m, _r in rows),
        "schedule": [_event_row(ev) for ev in up if ev.get("kind") not in ("earnings", "ir")],
        "earnings": _earnings(earnings),
        "earnings_count": len(earnings),
        "surprises": _surprises([ev for ev in schedule if ev.get("kind") == "surprise"]),
    }


# ---------------------------------------------------------------- 記事

def _tip_label(item: NewsItem) -> str:
    """「今日のClaude Tips」か「今日のCodex Tips」。出典の名前(feature_tip.as_curated の media)から読む。"""
    media = next((s.get("media") or "" for s in item.source_tweets or []), "")
    return f"今日の{media.removesuffix(' 公式')} Tips" if media.endswith(" 公式") else ""


def _sources(item: NewsItem) -> list[dict]:
    """出典(名前と URL)。同じ URL は1つにし、開けない形の URL は名前だけ出す。"""
    raw = [(lc._source_name(s), s.get("url")) for s in item.source_tweets or []] \
        or [("", u) for u in item.source_urls or []]
    out: list[dict] = []
    for name, url in raw:
        url = lc._safe_uri(url)
        name = name or (re.sub(r"^https?://(www\.)?|/.*$", "", url) if url else "")
        if name and not any((s["url"] == url if url else s["name"] == name) for s in out):
            out.append({"name": name, "url": url})
    return out


def _when(item: NewsItem, tz: ZoneInfo) -> str:
    """出典の最新時刻「1/1 05:30」。ページは後からも読むので「N時間前」とは書かない。"""
    times = [t for t in (lc._parse_time(s.get("created_at")) for s in item.source_tweets or []
                         if s.get("created_at")) if t]
    if not times:
        return ""
    t = max(times).astimezone(tz)
    return f"{t.month}/{t.day} {t:%H:%M}"


def _article(item: NewsItem, tz: ZoneInfo) -> dict:
    sources = _sources(item)
    names = list(dict.fromkeys(s["name"] for s in sources))
    tip = item.genre in TIP_KEYS
    return {
        "id": lc.title_hash(item.title), "title": item.title, "big": item.importance == "big",
        # detail は summary の言い直しを含む長い解説なので、ある時は detail だけを出す(従来の詳細と同じ)。
        # Tips は summary=何ができるか、detail=使い方で中身が違うので両方出す
        "lead": item.summary if tip and item.summary != item.detail else "",
        "body": item.detail or ("" if tip else item.summary),
        "score": (item.score or 0) // 10 if tip else None,
        "sources": sources[:MAX_SOURCES],
        "meta": "　".join(p for p in ("・".join(names[:2]) + (f" ほか{len(names) - 2}件" if len(names) > 2 else ""),
                                      _when(item, tz)) if p),
    }


def render(grouped: dict[str, list[NewsItem]], *, d: date, slot: str, now: datetime, tz: str = lc.DEFAULT_TZ,
           market: list[dict] | None = None, schedule: list[dict] | None = None,
           empty_genres: list[str] | None = None, notice: str = "", home: str = "") -> str:
    """ページの HTML。grouped の順(=genres.toml の順)にジャンルを並べ、中は重要 → 通常(rank 順)。"""
    zone = ZoneInfo(tz)
    sections = []
    for g, items in grouped.items():
        if not items:
            continue
        ordered = sorted(items, key=lambda it: (it.importance != "big", it.rank))
        sections.append({"label": (_tip_label(ordered[0]) if g in TIP_KEYS else "") or lc._genre_label(g),
                         "articles": [_article(it, zone) for it in ordered]})
    try:
        figures = market_context(market, schedule, now)
    except Exception:   # 取得元の形が変わっても、記事は読めるようにする
        log.exception("市況・予定を組み立てられず、その節なしで出す")
        figures = market_context(None, None, now)
    script = (Path(_env.loader.searchpath[0]) / "page.js").read_text(encoding="utf-8")
    return _env.get_template("page.html").render(
        heading=lc.edition_heading(d, slot), total=sum(len(s["articles"]) for s in sections), sections=sections,
        notes=[f"{lc._genre_label(g)}: {empty_note(g)}" for g in empty_genres or [] if empty_note(g)],
        disclaimer=lc.DISCLAIMER, notice=notice, home=home, script=script,
        script_hash=base64.b64encode(hashlib.sha256(script.encode()).digest()).decode(),
        **figures)


def build_for(session: Session, sub: Subscriber, d: date, slot: str, now: datetime) -> tuple[str, int]:
    """購読者1人分のページを作って kv に置く。(URL, 保存したバイト数) を返す。"""
    grouped = digest.assemble_for_genres(session, display_genres(sub.enabled_genres), d, slot)
    empty = [g for g, items in grouped.items() if not items and digest.get_genre_digest(session, g, d, slot)]
    html = render(grouped, d=d, slot=slot, now=now, tz=sub.tz, market=digest.get_market(session, d, slot),
                  schedule=digest.get_schedule(session, d, slot), empty_genres=empty, home=home_path(sub.id))
    return page_url(sub.id, d, slot), save(session, kv_key(sub.id, d, slot), html)
