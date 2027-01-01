"""LINE メッセージの構築(純粋)と送信(SDK)。

- 構築側(spec)は SDK 非依存の素の dict を返す → テスト・ロジックが SDK を要求しない。
  spec の型:
    text : {"type":"text","text":str,"quick_reply":[{"label","data"}]|None}
    flex : {"type":"flex","alt":str,"contents":dict}  # contents は LINE Flex の生JSON
- 送信側(LineMessenger)だけが line-bot-sdk(v3) を import し、spec を SDK オブジェクトに変換する。
- テストは FakeMessenger(specを記録)を注入する。

新規実装(XAgent に LINE 連携は無い)。
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import urllib.parse
from datetime import UTC, date, datetime

from . import xclient
from .genres import (ALWAYS_KEYS, GENRES, PRIVATE_KEYS, SELECTABLE_KEYS, TIP_KEYS, canonical_genre,
                     resolve_enabled_genres)
from .models import SLOT_LABEL, NewsItem, Subscriber

log = logging.getLogger(__name__)

# LINE の上限
QUICK_REPLY_MAX = 13
# Flex の上限(バブル 30KB)に余裕を持たせた値。
# 日本語はUTF-8で1文字3バイトのため、文字数でなくバイト数で測る。
BUBBLE_MAX_BYTES = 28000
URI_MAX_CHARS = 1000   # URI action の uri の上限


# ---------------------------------------------------------------- spec builders

def text_spec(text: str, quick_reply: list[dict] | None = None) -> dict:
    return {"type": "text", "text": text, "quick_reply": quick_reply}


def _qr(label: str, data: str) -> dict:
    # quick reply のラベルは20字以内
    return {"label": label[:20], "data": data}


def genre_select_spec(selected: list[str]) -> dict:
    # 選択順を保ちつつ有効な選択可能ジャンルへ解決(統合済みの旧キーも統合先として扱う)
    sel: list[str] = []
    for g in selected:
        t = canonical_genre(g)
        if t in SELECTABLE_KEYS and t not in sel:
            sel.append(t)
    if sel:
        head = "受け取るジャンルを選んでください(複数可)。\n現在の選択: " + " / ".join(_genre_label(g) for g in sel)
    else:
        head = "受け取るジャンルを選んでください(複数可)。タップで追加できます。"
    toggles = [
        _qr(f"{'✓' if key in sel else '＋'}{GENRES[key]['label']}", f"genre:{key}")
        for key in SELECTABLE_KEYS
    ]
    # 操作ボタン(すべて/決定/キャンセル)は必ず残す。ジャンルが増えても末尾で切れないよう先に枠を確保。
    actions = [_qr("すべて", "genre_all"), _qr("これで決定", "genre_done"), _qr("キャンセル", "cancel")]
    items = toggles[:QUICK_REPLY_MAX - len(actions)] + actions
    return text_spec(head, items)


_TIME_CHOICES = {
    "morning": [("6:00", "0600"), ("7:00", "0700"), ("8:00", "0800"), ("9:00", "0900")],
    "evening": [("19:00", "1900"), ("20:00", "2000"), ("21:00", "2100"), ("22:00", "2200")],
}


def time_select_spec(slot: str = "morning") -> dict:
    label = SLOT_LABEL.get(slot, "")
    head = (f"{label}の配信時刻を選んでください。\n他の時刻は「7:30」のように送ってください。")
    items = [_qr(disp, f"time:{hhmm}") for disp, hhmm in _TIME_CHOICES.get(slot, _TIME_CHOICES["morning"])]
    items.append(_qr("キャンセル", "cancel"))
    return text_spec(head, items)


def menu_quick_reply() -> list[dict]:
    return [
        _qr("ジャンル変更", "genre_edit"),
        _qr("朝の時刻", "morning_edit"),
        _qr("夜の時刻", "evening_edit"),
        _qr("今すぐ配信", "deliver_now"),
        _qr("設定確認", "show_settings"),
        _qr("ヘルプ", "help"),
    ]


def menu_spec(text: str = "メニュー") -> dict:
    return text_spec(text, menu_quick_reply())


def settings_summary_text(sub: Subscriber) -> str:
    resolved = resolve_enabled_genres(sub.enabled_genres)
    g = " / ".join(_genre_label(k) for k in resolved) if resolved else "(未設定)"
    m = f"{sub.morning_hour:02d}:{sub.morning_minute:02d}" if sub.morning_enabled else "オフ"
    e = f"{sub.evening_hour:02d}:{sub.evening_minute:02d}" if sub.evening_enabled else "オフ"
    return f"現在の設定\n・ジャンル: {g}\n・朝の配信: {m}\n・夜の配信: {e}"


# ---- ニュース配信(1通。本文は Web ページ=xnewsbot/page.py で読む) ----

# ジャンルの色は管理画面だけが使う(白とのコントラスト 4.5 以上の濃さにする)。
# 廃止したジャンル(特大など)の過去記事は OTHER_COLOR で出す。
GENRE_COLORS = {"AI": "#4F46E5", "株": "#0F766E", "テクノロジー": "#0369A1",
                "暗号資産": "#B45309", "ロボティクス": "#6D28D9", "競合": "#BE123C",
                "ミーム": "#A21CAF", "スタートアップ": "#B45309", "健康": "#15803D", "オープンモデル": "#0E7490",
                "今日のTips": "#B4532A"}
OTHER_COLOR = "#475569"   # 上記以外のジャンル
TITLE_COLOR = "#111111"
SUB_COLOR = "#888888"
RULE_COLOR = "#EEEEEE"
UP_COLOR = "#C62828"
BUTTON_COLOR = "#1F5566"   # ページ(templates/page.html)のアクセントと同じ色
POINTS_MAX = 5
# 今日の要点に入れないジャンル(genres.toml の private=true=競合など、tip=true=今日のTips)
POINTS_EXCLUDE = set(PRIVATE_KEYS) | set(TIP_KEYS)
ALT_MAX_CHARS = 400
POINT_TITLE_MAX = 200    # 要点の見出し。普段は36字以内で、異常に長い出力の時だけ切る
DEFAULT_TZ = "Asia/Tokyo"
_WEEKDAYS = "月火水木金土日"


def _tag_labels(item: NewsItem) -> list[str]:
    """表示するジャンルタグの label 列。item.genres(複数)が無ければ主ジャンルのみ。"""
    keys = item.genres or [item.genre]
    return [GENRES.get(k, {}).get("label", k) for k in keys]


def _tag_text(item: NewsItem) -> str:
    """ジャンルタグを「経済/株/政治」の形に。横断話題がどのジャンルに関わるかを示す。"""
    return "/".join(_tag_labels(item))


def _genre_label(genre: str) -> str:
    return GENRES.get(genre, {}).get("label", genre)


def _genre_color(genre: str) -> str:
    return GENRE_COLORS.get(genre, OTHER_COLOR)


def _source_name(s: dict) -> str:
    """出典の表示名。media が無い旧データは X なら @author、ニュースなら媒体名(author)。"""
    if s.get("media"):
        return str(s["media"])
    author = s.get("author") or ""
    if not author or author == "?":
        return ""
    return author if s.get("kind") == "news" else f"@{author}"


def _parse_time(raw) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _ago(item: NewsItem, now: datetime) -> str:
    """出典の最新時刻から now までを「N分前/N時間前/N日前」に。時刻が無ければ ""。"""
    times = [t for t in (_parse_time(s.get("created_at")) for s in item.source_tweets or []
                         if s.get("created_at")) if t]
    if not times:
        return ""
    minutes = int(max(0.0, (now - max(times)).total_seconds()) // 60)
    if minutes < 60:
        return f"{max(minutes, 1)}分前"
    if minutes < 60 * 24:
        return f"{minutes // 60}時間前"
    return f"{minutes // (60 * 24)}日前"


# RFC 3986 でパス・クエリにそのまま置ける記号。[] はホスト(IPv6)専用で、クエリにあると LINE が拒否する
_URI_SAFE = ":/?@!$&'()*+,;=%-._~"
_BAD_PCT = re.compile(r"%(?![0-9A-Fa-f]{2})")
_HOST_RE = re.compile(r"[A-Za-z0-9.-]+")


def _safe_uri(url) -> str | None:
    """URI action に渡してよい形にして返す。直せなければ None(http/https・1000字以下・空白や制御文字なし)。

    元記事 URL は外部 RSS や X 由来で形が保証されない。LINE は uri が1つでも不正だと
    同じ push の全メッセージを 400 で拒否する(=その回のダイジェストが全滅する)ので、渡す前に直すか弾く。
    日本語や | [] を含む URL も拒否されることを validate API で確認済み(2026-10-01)なので、
    パス・クエリ・フラグメントだけをパーセントエンコードする(ホスト部はエンコードすると壊れる)。
    ホストは英数字・ドット・ハイフンの名前だけを通す(IPv6 リテラルは LINE が拒否するので省く。validate API で確認)。
    """
    if not isinstance(url, str) or not url:
        return None
    if not url.startswith(("http://", "https://")):
        return None
    if any(ch.isspace() or not ch.isprintable() for ch in url):
        return None
    try:
        parts = urllib.parse.urlsplit(url)
        host, _port = parts.hostname, parts.port  # port は不正な値(:bad・範囲外)で ValueError
    except ValueError:  # 壊れた IPv6 表記・不正ポートなど
        return None
    if not host or "@" in parts.netloc:
        return None
    # hostname は小文字化された値なので、K(U+212A)のように小文字化で ASCII になる文字が検査を素通りする。
    # 返すのは元の netloc なので、そちらも ASCII であることを確かめる。
    if not parts.netloc.isascii() or not _HOST_RE.fullmatch(host):
        return None
    path, query, frag = (urllib.parse.quote(p, safe=_URI_SAFE)
                         for p in (parts.path, parts.query, parts.fragment))
    url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, frag))
    if _BAD_PCT.search(url) or len(url) > URI_MAX_CHARS:
        return None
    return url


def _byte_size(obj) -> int:
    """LINE が数えるのと同じ「JSON のバイト数」。日本語は1文字3バイトなので文字数では測れない。"""
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _text_nodes(node) -> list[dict]:
    """コンポーネント木の中の text を持つ dict を集める(切り詰め対象)。"""
    found: list[dict] = []
    if isinstance(node, dict):
        if isinstance(node.get("text"), str):
            found.append(node)
        for v in node.values():
            found += _text_nodes(v)
    elif isinstance(node, list):
        for v in node:
            found += _text_nodes(v)
    return found


def _fit_component(comp, limit: int):
    """単体で limit を超えるコンポーネント(dict か list)を、収まるまで長い本文から切り詰める。

    バブル分割は記事単位なので、1件が単体で上限を超えると分割しても収まらず、
    LINE が 400 を返してその回の push が丸ごと失敗する(=その日のダイジェストが全滅する)。
    要約の質を変える処理ではなく、異常に長い出力が来たときだけ働く最後の安全網。
    """
    if _byte_size(comp) <= limit:
        return comp
    comp = copy.deepcopy(comp)
    nodes = _text_nodes(comp)
    # 一番長い本文を半分にする、を収まるまで繰り返す(見出しなど短い要素は残る)
    for _ in range(20):
        target = max(nodes, key=lambda n: len(n["text"]), default=None)
        if target is None or len(target["text"]) <= 20:
            break
        target["text"] = target["text"][: max(20, len(target["text"]) // 2)].rstrip() + "…"
        if _byte_size(comp) <= limit:
            break
    return comp


# -- 今日の要点 --

def _pick_points(grouped: dict[str, list[NewsItem]]) -> list[NewsItem]:
    """今日の要点(最大5本): 常時ジャンル(genres.toml の selectable=false)の big をすべて先頭
    → 他ジャンルの big を score 降順 → 足りなければ small を score 降順。同点はジャンル順・rank 順。
    2026-10-02 に特大を廃止して常時ジャンルは無くなったので、今は big の score 順 → small の score 順。
    非公開ジャンル(POINTS_EXCLUDE)は使わない(本人向けに広く拾った記事で、要点の枠を埋めないため)。"""
    pairs = [(gi, g, it) for gi, (g, items) in enumerate(grouped.items()) if g not in POINTS_EXCLUDE
             for it in items]

    def by_score(rows):
        return [it for _gi, _g, it in sorted(rows, key=lambda r: (-(r[2].score or 0), r[0], r[2].rank))]

    always = [it for _gi, g, it in pairs if g in ALWAYS_KEYS and it.importance == "big"]
    bigs = by_score([r for r in pairs if r[1] not in ALWAYS_KEYS and r[2].importance == "big"])
    smalls = by_score([r for r in pairs if r[2].importance != "big"])
    return (always + bigs + smalls)[:POINTS_MAX]


CREDITS_PER_USD = 100_000  # twitterapi.io: 1 USD = 100,000 クレジット
X_USAGE_WARN_DAYS = 7      # 残りがこの日数分(今回の使用量換算)を切ったら「要チャージ」
# 今回使用量 0(402 で尽きた日など)で日数換算できないときの最低残高しきい値(約$0.70・通常約7日分)
X_USAGE_WARN_CREDITS = 70_000
USAGE_FAILED = "取得できませんでした"


def _usage_row(label: str, text: str, low: bool) -> dict:
    """「残り使用量」の1行。警告時は赤系。"""
    return {"type": "text", "text": f"{label}  {text}", "size": "xs",
            "color": UP_COLOR if low else SUB_COLOR, "margin": "sm", "wrap": True}


def _x_usage_row(x_usage: dict | None) -> dict | None:
    """X の残りクレジットの行。通常時(十分残っている)は出さない(None)。
    取得失敗(None・形式不正)は「取得できませんでした」、残りが少ないときは赤系で「要チャージ」を返す。
    クレジットが尽きて used<=0 になった日も見逃さないよう、残高が X_USAGE_WARN_CREDITS 未満なら警告する。"""
    if not xclient.ENABLED:  # 取得元が終了している間は、読者が対処できない警告を毎朝出さない
        return None
    label = "X（ニュース取得）"
    try:
        used, remaining = int(x_usage["used"]), int(x_usage["remaining"])
    except (TypeError, KeyError, ValueError):
        return _usage_row(label, USAGE_FAILED, False)
    if used <= 0:
        if remaining >= X_USAGE_WARN_CREDITS:
            return None
        text = f"要チャージ: 残り {remaining:,}クレジット（約${remaining / CREDITS_PER_USD:.2f}）／今回 {used:,}"
        return _usage_row(label, text, True)
    days = remaining // used
    if days >= X_USAGE_WARN_DAYS:
        return None
    text = f"要チャージ: 残り {remaining:,}クレジット（約${remaining / CREDITS_PER_USD:.2f}）・あと約{days}日／今回 {used:,}"
    return _usage_row(label, text, True)


LINE_QUOTA_WARN_RUNS = 7   # 今月の残りがこの回数分(今回の配信コスト換算)を切ったら「要注意」


def _line_quota_row(line_quota: dict | None) -> dict | None:
    """LINE の今月の残り回数が LINE_QUOTA_WARN_RUNS 回未満のときだけ警告行(赤系)を返す。
    普段の朝(十分残っている・データ未取得)は出さない(None)。"""
    label = "LINE（配信）"
    try:
        limit, used, cost = (int(line_quota[k]) for k in ("limit", "used", "cost"))
    except (TypeError, KeyError, ValueError):
        return None
    if cost <= 0:
        return None
    remaining = max(limit - used - cost, 0)
    runs = remaining // cost
    if runs >= LINE_QUOTA_WARN_RUNS:
        return None
    text = f"要注意: 今月 残り {remaining}/{limit}通・あと約{runs}回／今回 {cost}通"
    return _usage_row(label, text, True)


DISCLAIMER = "評価は一般的な傾向で、投資助言ではありません"


def _split_main_others(grouped: dict[str, list[NewsItem]]
                       ) -> tuple[dict[str, list[NewsItem]], dict[str, list[NewsItem]]]:
    """grouped を「主なニュース」(big)と「ほかのニュース」(small)に分ける。ジャンル順は grouped のまま、
    ジャンル内は rank 順。big が0件のジャンルでも強制的に big へ上げない。"""
    main: dict[str, list[NewsItem]] = {}
    others: dict[str, list[NewsItem]] = {}
    for genre, items in grouped.items():
        if not items:
            continue
        ordered = sorted(items, key=lambda it: it.rank)
        tops = [it for it in ordered if it.importance == "big"]
        rest = [it for it in ordered if it.importance != "big"]
        if tops:
            main[genre] = tops
        if rest:
            others[genre] = rest
    return main, others


def title_hash(title: str) -> str:
    """記事の目印(見出しの sha1 先頭8桁)。ページの中の位置(#a-…)と、要点の行から開く URL(?a=…)に使う。

    rank や id は同じ日の取り込み直しで別の記事を指すが、見出しで引けば別の記事が開くことは無い。"""
    return hashlib.sha1((title or "").encode("utf-8")).hexdigest()[:8]


def edition_heading(d: date, slot: str | None) -> str:
    return f"{d.month}月{d.day}日({_WEEKDAYS[d.weekday()]}) {'夜' if slot == 'evening' else '朝'}のニュース"


def _uri(url: str, label: str = "開く") -> dict:
    return {"type": "uri", "label": label, "uri": url}


def _point_row(item: NewsItem, page_url: str) -> dict:
    return {"type": "box", "layout": "vertical", "paddingTop": "12px", "paddingBottom": "12px",
            "action": _uri(f"{page_url}?a={title_hash(item.title)}"),
            "contents": [
                {"type": "text", "text": _genre_label(item.genre), "size": "xxs", "color": SUB_COLOR},
                {"type": "text", "text": item.title[:POINT_TITLE_MAX], "size": "sm", "color": TITLE_COLOR, "wrap": True},
            ]}


def digest_specs(grouped: dict[str, list[NewsItem]], *, slot: str | None, digest_date: date, page_url: str | None,
                 x_usage: dict | None = None, line_quota: dict | None = None) -> list[dict]:
    """配信メッセージ(1通)。今日の要点と、ニュースのページ(xnewsbot/page.py)を開くボタンだけを出す。

    記事の本文・市況・予定・決算はページで読む。トークで詳細を返すと、返事は必ず一番下に出るので、
    1本読むたびに見出しまで戻ることになる(2027-01 本人の指摘)。URL を開くだけなら何も送信されず、
    閉じれば元の位置に戻る。残り使用量は警告・取得失敗の時だけ出す。全ジャンル0件ならテキスト1通。
    page_url=None(ページを作れなかった日)は、要点の見出しだけを文字で送る。"""
    items = [it for its in grouped.values() for it in its]
    if not items:
        return [text_spec("本日は対象ジャンルのニュースが見つかりませんでした。")]
    total = len(items)
    heading = edition_heading(digest_date, slot)
    points = _pick_points(grouped)
    if page_url is None:
        lines = [f"・{it.title[:POINT_TITLE_MAX]}" for it in points or items[:POINTS_MAX]]
        return [text_spec("\n".join([heading, "", *lines, "", f"全{total}件。今日はニュースのページを作れなかったため、要点だけを送ります。"]))]
    contents: list[dict] = [
        {"type": "text", "text": heading, "size": "lg", "weight": "bold", "color": TITLE_COLOR, "wrap": True}]
    if points:
        contents.append({"type": "text", "text": "今日の要点（押すとその記事が開きます）", "size": "xs",
                         "color": SUB_COLOR, "margin": "sm", "wrap": True})
        contents.append({"type": "separator", "margin": "md", "color": RULE_COLOR})
        for it in points:
            contents += [_point_row(it, page_url), {"type": "separator", "color": RULE_COLOR}]
    contents.append({"type": "button", "style": "primary", "color": BUTTON_COLOR, "height": "sm", "margin": "lg",
                     "action": _uri(page_url, f"全部読む（{total}件）")})
    contents += [r for r in (_x_usage_row(x_usage), _line_quota_row(line_quota)) if r is not None]
    alt = f"{heading}｜{(points or items)[0].title}" + (f" ほか{total - 1}件" if total > 1 else "")
    bubble = {"type": "bubble", "size": "giga",
              "body": {"type": "box", "layout": "vertical", "paddingAll": "20px", "contents": contents}}
    return [{"type": "flex", "alt": alt[:ALT_MAX_CHARS], "contents": _fit_component(bubble, BUBBLE_MAX_BYTES)}]


# LINE のテキストメッセージ上限は5000字。余裕を持たせて切る。
DETAIL_MAX_CHARS = 4800


def detail_spec(item: NewsItem, payload: str | None = None) -> dict:
    """過去に届いた見出しを押した時に返す本文。見出しの再掲で終わらせず長め解説(detail。
    無ければ summary)を載せる。出典は本文を載せず、媒体名/@ハンドルと URL だけ残す。

    過去に届いた見出しのボタン用(今の配信はページで読むので、詳細の postback は出さない)。
    下に「AI解説」のクイックリプライを付ける。payload は詳細タップと同じ記事キー(無ければ id)で、
    押すと postback `explain:<payload>` が来る(onboarding._handle_explain)。"""
    lines = [f"【{_tag_text(item)}】{item.title}"]

    body = item.detail or item.summary
    if body:
        lines.append("")
        lines.append(body)

    if item.source_tweets:
        src = [" ".join(p for p in (_source_name(s), s.get("url", "")) if p)
               for s in item.source_tweets[:3]]
    else:
        src = list(item.source_urls[:3])
    src = [s for s in src if s]
    if src:
        lines.append("")
        lines.append("出典")
        lines += [f"・{s}" for s in src]

    text = "\n".join(lines)
    if len(text) > DETAIL_MAX_CHARS:
        text = text[:DETAIL_MAX_CHARS] + "…"
    key = payload if payload is not None else str(item.id)
    return text_spec(text, [_qr("AI解説", f"explain:{key}")])


# ---------------------------------------------------------------- SDK 送信

def _spec_to_message(spec: dict):
    """spec を line-bot-sdk(v3) の Message に変換。"""
    from linebot.v3.messaging import (
        FlexContainer,
        FlexMessage,
        PostbackAction,
        QuickReply,
        QuickReplyItem,
        TextMessage,
    )

    qr = None
    if spec.get("quick_reply"):
        qr = QuickReply(items=[
            QuickReplyItem(action=PostbackAction(
                label=q["label"], data=q["data"], displayText=q["label"]
            ))
            for q in spec["quick_reply"]
        ])

    if spec["type"] == "text":
        return TextMessage(text=spec["text"], quickReply=qr)

    if spec["type"] == "flex":
        return FlexMessage(altText=spec["alt"],
                           contents=FlexContainer.from_dict(spec["contents"]),
                           quickReply=qr)

    raise ValueError(f"未知の spec type: {spec['type']}")


_QUOTA_TIMEOUT = (5, 10)  # (接続, 読み取り) 秒。linebot.v3 の _request_timeout にそのまま渡す


class LineMessenger:
    """実 LINE 送信。spec のリストを受けて reply/push する。"""

    def __init__(self, access_token: str) -> None:
        self._access_token = access_token

    def _api(self):
        from linebot.v3.messaging import ApiClient, Configuration, MessagingApi
        return MessagingApi(ApiClient(Configuration(access_token=self._access_token)))

    def fetch_quota(self, to: str) -> dict | None:
        """今月の LINE 無料枠(上限・使用数)と、この配信の消費通数を返す。取得系は無料 API。

        消費通数は push 1回 × 宛先人数: グループ(C…)/ルーム(R…)は人数、ユーザーは1。
        上限なし(type=none)や取得失敗は None(行を出さないだけで、配信は止めない)。"""
        # 応答が止まると後続の push(配信本体)まで止まるので、接続5秒・読み取り10秒で打ち切る
        # (時間切れは下の except で None=残量の行を出さないだけ)。
        t = _QUOTA_TIMEOUT
        try:
            api = self._api()
            quota = api.get_message_quota(_request_timeout=t)
            if str(getattr(quota.type, "value", quota.type)) != "limited":
                return None
            used = api.get_message_quota_consumption(_request_timeout=t).total_usage
            if to.startswith("C"):
                cost = api.get_group_member_count(to, _request_timeout=t).count
            elif to.startswith("R"):
                cost = api.get_room_member_count(to, _request_timeout=t).count
            else:
                cost = 1
            return {"limit": int(quota.value), "used": int(used), "cost": int(cost)}
        except Exception:  # noqa: BLE001 — 残量表示のために配信を止めない
            log.warning("LINE の残り通数を取得できませんでした", exc_info=True)
            return None

    # 以下2つは AI解説の通数ガード用。fetch_quota を宛先ごとに呼ぶと上限・使用数を宛先の数だけ
    # 取り直すので、上限・使用数(1回)と人数(宛先ごと)を分けて取れるようにする。
    def fetch_limit_used(self) -> dict | None:
        """今月の上限と使用数 {"limit", "used"}。上限なし・取得失敗は None。"""
        t = _QUOTA_TIMEOUT
        try:
            api = self._api()
            quota = api.get_message_quota(_request_timeout=t)
            if str(getattr(quota.type, "value", quota.type)) != "limited":
                return None
            used = api.get_message_quota_consumption(_request_timeout=t).total_usage
            return {"limit": int(quota.value), "used": int(used)}
        except Exception:  # noqa: BLE001 — 取れなければ呼び出し側が安全側(送らない)に倒す
            log.warning("LINE の上限・使用数を取得できませんでした", exc_info=True)
            return None

    def fetch_member_count(self, to: str) -> int | None:
        """to へ push 1回で消費する通数(グループ/ルームは人数、ユーザーは1)。取得失敗は None。"""
        if not (to.startswith("C") or to.startswith("R")):
            return 1
        t = _QUOTA_TIMEOUT
        try:
            api = self._api()
            if to.startswith("C"):
                return int(api.get_group_member_count(to, _request_timeout=t).count)
            return int(api.get_room_member_count(to, _request_timeout=t).count)
        except Exception:  # noqa: BLE001
            log.warning("LINE の人数を取得できませんでした to=%s", to, exc_info=True)
            return None

    def reply(self, reply_token: str, specs: list[dict]) -> None:
        from linebot.v3.messaging import ReplyMessageRequest
        if not specs:
            return
        messages = [_spec_to_message(s) for s in specs[:5]]
        self._api().reply_message(
            ReplyMessageRequest(replyToken=reply_token, messages=messages)
        )

    def push(self, to: str, specs: list[dict], *, retry_key: str | None = None) -> None:
        from linebot.v3.messaging import PushMessageRequest
        if not specs:
            return
        messages = [_spec_to_message(s) for s in specs[:5]]
        kwargs = {"x_line_retry_key": retry_key} if retry_key else {}
        self._api().push_message(PushMessageRequest(to=to, messages=messages), **kwargs)
