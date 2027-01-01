"""スマホ通知(xnewsbot/phone.py)と、LINE を使わない設定のテスト。"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlmodel import select

from xnewsbot import digest, page, phone, scheduler
from xnewsbot.config import Settings
from xnewsbot.curator import parse_curated
from xnewsbot.models import DeliveryAlert, Subscriber

from .conftest import curated_items, make_tweets

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import pipeline  # noqa: E402

D = date(2026, 6, 8)
NOW = datetime(2026, 6, 8, 8, 0, tzinfo=ZoneInfo("Asia/Tokyo"))


def _answer(monkeypatch, status=200, **body):
    monkeypatch.setattr(phone.requests, "post", lambda *a, **k: SimpleNamespace(status_code=status, json=lambda: body))


def _sub(session, **kw) -> Subscriber:
    sub = Subscriber(line_user_id="U1", enabled_genres=["AI"], is_onboarded=True, **kw)
    session.add(sub)
    session.commit()
    return sub


@pytest.fixture
def no_line(monkeypatch):
    s = Settings(line_delivery=False, line_channel_access_token=None, line_channel_secret="test-secret")
    for m in (scheduler, pipeline):
        monkeypatch.setattr(m, "get_settings", lambda: s)
    monkeypatch.setattr(pipeline, "init_db", lambda: None)


def test_notify_signs_the_exact_body(phone_calls):
    assert phone.notify(1, D, "morning", "見出し" * 50, "本文") == 1
    [(url, data, headers)] = phone_calls
    assert url == page.page_url(1, D, "morning") + "/notify"
    assert headers["X-Signature"] == page._mac("test-secret", f"xnewsbot-notify:v1:page:20260608:morning:1:{data.decode()}")
    assert len(json.loads(data)["title"]) == 60


def test_notify_failure_raises_without_leaking_the_url(monkeypatch):
    _answer(monkeypatch, 409)
    with pytest.raises(RuntimeError) as e:
        phone.notify(1, D, "morning", "t", "b")
    assert "/n/" not in str(e.value)

    def down(url, **k):
        raise phone.requests.ConnectionError(f"Max retries exceeded with url: {url}")
    monkeypatch.setattr(phone.requests, "post", down)
    with pytest.raises(RuntimeError) as e:
        phone.notify(1, D, "morning", "t", "b")
    assert "/n/" not in str(e.value) and e.value.__suppress_context__
    _answer(monkeypatch, sent=0, failed=2)
    with pytest.raises(RuntimeError):
        phone.notify(1, D, "morning", "t", "b")
    _answer(monkeypatch, sent=0, failed=0)      # 登録した端末が無いだけ
    assert phone.notify(1, D, "morning", "t", "b") == 0


def test_line_delivery_survives_notification_failure(session, messenger, monkeypatch):
    digest.ingest_curated(session, "AI", D, "morning", parse_curated(curated_items(1, 1)), make_tweets(3))
    sub = _sub(session)
    _answer(monkeypatch, 503)
    scheduler.deliver_to_subscriber(session, sub, "morning", messenger=messenger, now_local=NOW)
    assert len(messenger.pushes) == 1 and sub.last_morning_on == D


def test_without_line_only_the_phone_is_notified(session, monkeypatch, no_line, phone_calls):
    digest.ingest_curated(session, "AI", D, "morning", parse_curated(curated_items(1, 1)), make_tweets(3))
    sub = _sub(session)
    scheduler.deliver_to_subscriber(session, sub, "morning", messenger=None, now_local=NOW)
    assert json.loads(phone_calls[0][1]) == {"title": "6月8日(月) 朝のニュース", "body": "大ニュース0", "kind": "news"}
    assert sub.last_morning_on == D
    # 知らせる手段がこれだけなので、失敗したら配信済みにせず復旧の回に任せる
    sub.last_morning_on = None
    _answer(monkeypatch, 409)
    with pytest.raises(RuntimeError):
        scheduler.deliver_to_subscriber(session, sub, "morning", messenger=None, now_local=NOW)
    assert sub.last_morning_on is None


def test_alert_without_line_goes_to_the_phone_once_a_day(session, monkeypatch, no_line, phone_calls):
    _sub(session)
    monkeypatch.setattr(pipeline, "get_session", lambda: session)
    for _ in range(2):
        pipeline.cmd_alert(SimpleNamespace(text="失敗しました"))
    assert [json.loads(c[1]) for c in phone_calls] == [{"title": "ニュースbotからのお知らせ", "body": "失敗しました", "kind": "alert"}]
    assert session.exec(select(DeliveryAlert)).one().sent


@pytest.mark.parametrize("prepared", [True, False])
def test_line_is_sent_even_when_the_page_cannot_be_built(session, messenger, monkeypatch, prepared):
    digest.ingest_curated(session, "AI", D, "morning", parse_curated(curated_items(1, 1)), make_tweets(3))
    sub = _sub(session)
    if prepared:
        page.build_for(session, sub, D, "morning", NOW)
    monkeypatch.setattr(page, "render", lambda *a, **k: 1 / 0)
    [spec] = scheduler.deliver_to_subscriber(session, sub, "morning", messenger=messenger, now_local=NOW)
    assert len(messenger.pushes) == 1 and sub.last_morning_on == D
    if prepared:
        assert page.page_url(sub.id, D, "morning") in json.dumps(spec)
    else:
        assert spec["type"] == "text" and "・大ニュース0" in spec["text"] and "http" not in spec["text"]


def test_page_links_to_home_only_for_real_subscribers(session):
    sub = _sub(session)
    digest.ingest_curated(session, "AI", D, "morning", parse_curated(curated_items(1, 1)), make_tweets(3))
    page.build_for(session, sub, D, "morning", NOW)
    from sqlalchemy import text
    html = page.unpack(session.execute(text("SELECT value FROM kv")).scalar())
    assert f'href="{page.home_path(sub.id)}/manifest"' in html and f'data-home="{page.home_path(sub.id)}"' in html
    assert "manifest" not in page.render({}, d=D, slot="morning", now=NOW).split("<title>")[1].split("<style>")[0]   # 見本
