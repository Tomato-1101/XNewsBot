"""テスト共通フィクスチャ。インメモリDB・FakeMessenger・フェイクツイート/Claude。"""

from __future__ import annotations

import os
import tempfile

# アプリ起動(TestClient)の init_db が本番 xnewsbot.db に CREATE/ALTER しないよう、
# 最初の get_engine() より前に DB の場所をテスト用の一時ファイルへ向ける。
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="xnewsbot-test-"), "test.db")
# ニュースのページの URL の署名に使う(本物の鍵は使わない)
os.environ["LINE_CHANNEL_SECRET"] = "test-secret"

import pytest
from sqlmodel import Session, SQLModel, create_engine

from xnewsbot import models  # noqa: F401  (テーブル登録)


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


@pytest.fixture(autouse=True)
def phone_calls(monkeypatch):
    """スマホ通知の依頼を記録するだけ(本物の Worker へ送らない)。"""
    from types import SimpleNamespace

    from xnewsbot import phone
    calls: list[tuple] = []

    def post(url, data=None, headers=None, timeout=None):
        calls.append((url, data, headers))
        return SimpleNamespace(status_code=200, json=lambda: {"ok": True, "sent": 1, "failed": 0})

    monkeypatch.setattr(phone.requests, "post", post)
    return calls


class FakeMessenger:
    """spec を記録するだけ(LINE へは送らない)。"""

    def __init__(self) -> None:
        self.replies: list[tuple[str, list[dict]]] = []
        self.pushes: list[tuple[str, list[dict]]] = []

    def reply(self, token: str, specs: list[dict]) -> None:
        self.replies.append((token, specs))

    def push(self, to: str, specs: list[dict]) -> None:
        self.pushes.append((to, specs))

    # 直近 reply の spec 列
    @property
    def last_reply(self) -> list[dict]:
        return self.replies[-1][1] if self.replies else []


@pytest.fixture
def messenger() -> FakeMessenger:
    return FakeMessenger()


def make_tweets(n: int = 5) -> list[dict]:
    return [
        {
            "text": f"テストニュース {i} の本文です。",
            "viewCount": 10000 - i * 100,
            "likeCount": 500 - i,
            "url": f"https://x.com/u/status/{i}",
            "author": {"userName": f"user{i}", "followers": 1000},
        }
        for i in range(n)
    ]


@pytest.fixture
def tweets() -> list[dict]:
    return make_tweets(5)


def curated_items(big: int = 1, small: int = 2) -> list[dict]:
    """キュレーション済み(Claude Code 出力相当)のアイテム dict 列。source_idxs 付き。"""
    items = []
    for i in range(big):
        items.append({"title": f"大ニュース{i}", "summary": "要約big", "detail": "詳細big",
                      "importance": "big", "score": 90 - i, "source_idxs": [i]})
    for j in range(small):
        items.append({"title": f"小ニュース{j}", "summary": "要約small", "detail": "詳細small",
                      "importance": "small", "score": 50 - j, "source_idxs": [big + j]})
    return items


@pytest.fixture(autouse=True)
def _nasdaq_via_fake_get(monkeypatch):
    """Nasdaq は本番では curl で取る。テストでは各テストが差し替えた _get を通す(本物の curl を叩かない)。"""
    from xnewsbot import schedule
    monkeypatch.setattr(schedule, "_curl", lambda url: schedule._get(url))


@pytest.fixture(autouse=True)
def _x_enabled(monkeypatch):
    """X の取得元は終了して既定で止めてある(xclient.ENABLED=False)。取得のコードは残してあるので、テストでは動かして確かめる。"""
    from xnewsbot import xclient
    monkeypatch.setattr(xclient, "ENABLED", True)
