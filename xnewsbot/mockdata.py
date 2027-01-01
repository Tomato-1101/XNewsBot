"""レイアウト確認用のモック(サンプル)ニュース。

実際の収集/キュレーション(twitterapi.io / Claude)を走らせずに配信レイアウトを確認する
ためのダミーデータ。LINEで「テスト」等を送ると、現在の配信レイアウトでこのサンプルが
返る(冒頭に「架空」警告つき)。API も時間も使わずレイアウト調整を回せる。

- 内容はすべて架空(事実ではない)。配信時は WARNING を必ず先頭に付ける。
- DB にはセンチネル日付 MOCK_DATE で格納し、実配信(当日分)と絶対に衝突させない。
- 出典名も架空(実在の媒体名・アカウントは使わない)。市況 MOCK_MARKET の値も架空。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from sqlmodel import Session

from . import digest
from .genres import display_genres
from .models import GenreDigest, NewsItem

# 実配信の当日分と衝突しないセンチネル(過去の固定日)
MOCK_DATE = date(2000, 1, 1)
MOCK_SLOT = "morning"

WARNING = (
    "⚠️ これはレイアウト確認用のサンプルです。\n"
    "実際のニュースではありません(内容はすべて架空)。"
)

# 架空の市況(ページの「市況と予定」の市況確認用)。値はすべて架空。
MOCK_MARKET: list[dict] = [
    {"key": "nikkei", "label": "日経平均", "close": 45210.35, "change": 540.12, "change_pct": 1.21,
     "asof": MOCK_DATE.isoformat(), "kind": "index"},
    {"key": "sp500", "label": "S&P500", "close": 6512.4, "change": -34.71, "change_pct": -0.53,
     "asof": MOCK_DATE.isoformat(), "kind": "index"},
    {"key": "usdjpy", "label": "ドル円", "close": 149.5, "change": 0.0, "change_pct": 0.0,
     "asof": MOCK_DATE.isoformat(), "kind": "fx"},
    {"key": "us10y", "label": "米10年債", "close": 4.25, "change": 0.03, "change_pct": 0.71,
     "asof": MOCK_DATE.isoformat(), "kind": "yield"},
    {"key": "btc", "label": "ビットコイン", "close": 118234.7, "change": 2668.1, "change_pct": 2.31,
     "asof": MOCK_DATE.isoformat(), "kind": "crypto"},
    {"key": "eth", "label": "イーサリアム", "close": 4321.8, "change": -52.4, "change_pct": -1.2,
     "asof": MOCK_DATE.isoformat(), "kind": "crypto"},
]

# 架空の twitterapi.io クレジット消費(LINE の1通の「X取得」行の確認用)。値は架空。
MOCK_X_USAGE: dict = {"used": 9870, "remaining": 3_040_677}

# 架空の LINE 無料枠の使用状況(LINE の1通の「LINE 今月」行の確認用)。値は架空。
MOCK_LINE_QUOTA: dict = {"limit": 200, "used": 45, "cost": 3}

# 架空の「今日の予定」(ページの「市況と予定」の確認用)。数値・企業名・銘柄コードはすべて架空。
# 予定(指標・政策・発言)・注目決算(日本/米国。代用の例を1つ)・決算サプライズ(日本/米国の上昇と下落)を
# 1つずつ入れて、全部の節が出るようにしてある。
# at は入れない: モックの日付は過去の固定日(MOCK_DATE)なので、時刻を入れると「過ぎた予定」として
# 全部消えてしまう。at が無い予定はこの並びのまま出る。
MOCK_SCHEDULE: list[dict] = [
    {"at": None, "time_label": "08:50", "kind": "indicator", "country": "JP",
     "name": "日 機械受注（前月比）", "forecast": "1.2%", "previous": "-0.5%", "result": "",
     "importance": 3},
    {"at": None, "time_label": "21:30", "kind": "indicator", "country": "US",
     "name": "米 雇用統計（非農業部門雇用者数）", "forecast": "12.0万人", "previous": "14.2万人",
     "result": "", "importance": 5},
    {"at": None, "time_label": "23:00", "kind": "speech", "country": "US",
     "name": "米 FRB議長 講演", "forecast": "", "previous": "", "result": "", "importance": 4},
    {"at": None, "time_label": "翌03:00", "kind": "policy", "country": "US",
     "name": "米 FOMC 政策金利発表", "forecast": "4.25%", "previous": "4.50%", "result": "",
     "importance": 5},
    {"at": None, "time_label": "15:00", "kind": "earnings", "country": "JP",
     "name": "サンプル商事（9999）決算", "forecast": "", "previous": "", "result": "",
     "importance": 3, "notable": True, "session": "intraday", "star": True},
    {"at": None, "time_label": "16:00", "kind": "earnings", "country": "JP",
     "name": "テスト自動車ホールディングス（9998）決算", "forecast": "", "previous": "", "result": "",
     "importance": 3, "notable": True, "session": "after"},
    {"at": None, "time_label": "未定", "kind": "ir", "country": "JP",
     "name": "サンプルデータ（9995）説明会", "forecast": "", "previous": "", "result": "",
     "importance": 3, "notable": True, "session": "unknown"},
    {"at": None, "time_label": "引け後", "kind": "earnings", "country": "US",
     "name": "Sample Cloud（SMPL）決算", "forecast": "", "previous": "", "result": "",
     "importance": 3, "notable": True},
    {"at": None, "time_label": "", "kind": "surprise", "country": "JP",
     "name": "サンプル電機（9997）", "move_pct": 14.8, "move_label": "PTS",
     "headline": "サンプル電機、今期経常を一転増益に上方修正", "forecast": "", "previous": "",
     "result": "", "importance": 3},
    {"at": None, "time_label": "", "kind": "surprise", "country": "JP",
     "name": "テスト食品（9996）", "move_pct": -7.2, "move_label": "PTS", "headline": "",
     "forecast": "", "previous": "", "result": "", "importance": 3},
    {"at": None, "time_label": "", "kind": "surprise", "country": "US",
     "name": "Sample Robotics（SRBT）", "move_pct": 9.3, "move_label": "時間外", "headline": "",
     "forecast": "", "previous": "", "result": "", "importance": 3},
    {"at": None, "time_label": "", "kind": "surprise", "country": "US",
     "name": "Demo Apparel（DAPL）", "move_pct": -8.6, "move_label": "当日", "headline": "",
     "forecast": "", "previous": "", "result": "", "importance": 3},
]

# 架空の出典 (表示名, 種別)。大ニュースは3件・小ニュースは1件を順に割り当てる。
_MOCK_SOURCES: list[tuple[str, str]] = [
    ("サンプル経済新聞", "news"), ("@sample_news", "x"), ("Sample Wire", "news"),
    ("@demo_tech", "x"), ("テスト通信", "news"),
]

# (genre, importance, score, title, summary, detail) —
#   3本柱(株=マーケット / AI=実用AI / テクノロジー=テック・ロボ)。すべて架空。
#   テクノロジーはあえて big 0件にして「強制 big 昇格なし」の表示も確認できるようにしてある。
_MOCK: list[tuple[str, str, int, str, str, str]] = [
    ("株", "big", 90, "日経平均、史上最高値を更新し4万円台後半に",
     "半導体関連と輸出株が指数を牽引した。海外勢の買いが続いているとの見方が強い。",
     "東京株式市場で日経平均株価が史上最高値を更新し、終値で4万円台後半をつけた。半導体関連と輸出株が指数を牽引し、円安基調も追い風となった。海外投資家の買いが続いているとの見方が強く、出来高も膨らんだ。一方で過熱感を指摘する声もあり、高値圏での値動きは荒くなりやすいとの慎重論も出ている。今後は決算と為替の動向が焦点。"),
    ("株", "big", 82, "ビットコイン、現物ETF流入で最高値圏に反発",
     "現物ETFへの資金流入を背景に、ビットコインは最高値圏まで反発した。",
     "ビットコインが現物ETFへの資金流入を背景に最高値圏まで反発した。機関投資家の買いが支えとなる一方、米金利の動向次第では急反落リスクも残る。主要取引所での売買代金も前週比で大きく膨らんでいる。"),
    ("株", "small", 58, "半導体株が軒並み上昇、関連ETFにも資金流入",
     "AI向け需要への期待から半導体関連が買われ、関連ETFにも資金が入った。",
     ""),
    ("株", "small", 45, "新NISA、口座開設数が前年比1.5倍に",
     "制度拡充を受け、若年層を中心に新NISAの口座開設が大きく伸びている。",
     ""),
    ("AI", "big", 88, "OpenAIが新モデル「GPT-X」を発表 推論速度が従来比2倍に",
     "長文処理とコスト効率を大幅に改善したとされる。開発者向けAPIを今週から段階的に提供する。",
     "OpenAIは新しい大規模言語モデル「GPT-X」を発表した。発表によると推論速度は従来比でおよそ2倍、長文コンテキストの取り回しとコスト効率も大きく改善したという。開発者向けAPIは今週から段階的に提供を開始し、価格は既存モデルより引き下げられる見込み。エージェント用途やコード生成での性能向上を強調しており、競合各社の動向にも影響しそうだ。安全性評価の結果も同時に公開された。"),
    ("AI", "small", 62, "AIコーディング支援、大手SIerが全社標準に採用",
     "大手SIerが開発現場全体にAIコーディング支援ツールを標準導入し、生産性の計測結果も公開した。",
     ""),
    ("AI", "small", 60, "EUのAI規制法、最終調整の段階に",
     "汎用AIの透明性義務やリスク分類をめぐり、EUが規則の細部を詰めている。",
     ""),
    ("AI", "small", 55, "国産LLM、医療分野での実証実験を開始",
     "国内の研究機関と病院が連携し、診療記録の要約支援で国産LLMの実証を始めた。",
     ""),
    ("テクノロジー", "small", 75, "大手クラウドで大規模障害、国内の決済や予約サービスに影響",
     "設定変更の不具合が原因とみられ、複数の決済・予約サービスが数時間つながりにくくなった。運営会社は復旧を発表した。",
     ""),
    ("テクノロジー", "small", 72, "国産ヒューマノイドロボット、工場向けに量産開始へ",
     "人手不足が続く製造現場向けに、国内メーカーがヒューマノイドロボットの量産を発表した。来年から順次出荷される。",
     ""),
    ("テクノロジー", "small", 52, "次世代EV電池、航続距離1.5倍の新型を発表",
     "国内電池メーカーがエネルギー密度を高めた新型EV電池を発表し、量産ラインの建設を始めた。",
     ""),
    ("テクノロジー", "small", 48, "物流倉庫向け搬送ロボット、国内大手が1000台規模で導入へ",
     "通販の物流倉庫で、棚を運ぶ搬送ロボットを1000台規模で導入する計画が発表された。来春から順次稼働する。",
     ""),
]


def _mock_genres() -> list[str]:
    """モックに含まれるジャンルを表示順(display_genres)で返す。"""
    seen = list(dict.fromkeys(g for g, *_ in _MOCK))  # 出現順で重複排除
    return display_genres(seen)


def seed(session: Session) -> int:
    """モックを DB に投入する(再実行で冪等: 同センチネルの既存を置き換える)。投入件数を返す。"""
    by_genre: dict[str, list[tuple[str, str, int, str, str, str]]] = {}
    for row in _MOCK:
        by_genre.setdefault(row[0], []).append(row)

    now = datetime.now(UTC)  # 「N時間前」が自然に見えるよう、投入時刻から少しずつ遡らせる
    n = 0
    for genre, rows in by_genre.items():
        existing = digest.get_genre_digest(session, genre, MOCK_DATE, MOCK_SLOT)
        if existing:
            for it in digest.items_of_digest(session, existing.id):
                session.delete(it)
            session.delete(existing)
            session.commit()
        gd = GenreDigest(digest_date=MOCK_DATE, slot=MOCK_SLOT, genre=genre)
        session.add(gd)
        session.commit()
        session.refresh(gd)
        for rank, (_g, importance, score, title, summary, detail) in enumerate(rows):
            views = 90000 - n * 500
            tweets = []
            for k in range(3 if importance == "big" else 1):
                media, kind = _MOCK_SOURCES[(n + k) % len(_MOCK_SOURCES)]
                url = (f"https://x.com/i/web/status/90000000{n:02d}{k}" if kind == "x"
                       else f"https://example.com/news/{n:02d}{k}")
                created = now - timedelta(minutes=20 + n * 37 + k * 15)
                # 出典本文は見出しの再掲ではなく、詳細解説相当の本文を入れる(詳細表示の確認用)
                tweets.append({"text": detail or summary or title, "author": media.lstrip("@"),
                               "url": url, "views": views if kind == "x" else 0,
                               "media": media, "created_at": created.isoformat(), "kind": kind})
            session.add(NewsItem(
                genre_digest_id=gd.id, genre=genre, importance=importance, rank=rank,
                title=title, summary=summary, detail=detail,
                source_urls=[t["url"] for t in tweets], source_tweets=tweets,
                top_view_count=views, score=score,
            ))
            n += 1
        session.commit()
    return n


def assemble(session: Session) -> dict[str, list[NewsItem]]:
    """モックを表示順で組み立てて返す(無ければ空)。"""
    return digest.assemble_for_genres(session, _mock_genres(), MOCK_DATE, MOCK_SLOT)


def get_or_seed(session: Session) -> dict[str, list[NewsItem]]:
    """モックを投入し直してから組み立てて返す(初回でも必ず出る)。

    毎回入れ直すのは、出典の「N時間前」を投入時刻基準で自然に見せるためと、
    古い形式で投入済みのモック(出典名・score なし)を残さず現行レイアウトで見せるため。"""
    seed(session)
    return assemble(session)
