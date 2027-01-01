"""スマホの通知。ニュースのページを「ホーム画面に追加」して通知を許した端末へ、Cloudflare Worker から知らせる。

登録された端末と鍵は Worker だけが持つ(cloud/worker/src/push.ts)。ここは署名を付けて頼むだけ。
"""

from __future__ import annotations

import json
from datetime import date

import requests

from . import page


def notify(sub_id: int, d: date, slot: str, title: str, body: str, *, alert: bool = False) -> int:
    """知らせた端末の数。頼めなかった・1台にも届かず失敗した時は例外。登録した端末が無いのは失敗ではない(0)。

    ニュースの知らせは、その回のページが D1 に届いていなければ送らない(開いても読めないため)。
    alert=True は運用の知らせ。ページを待たず、端末でニュースの知らせを上書きしない。"""
    data = json.dumps({"title": title[:60], "body": body[:150], "kind": "alert" if alert else "news"}, ensure_ascii=False)
    sig = page._mac(page._secret(), f"xnewsbot-notify:v1:{page.kv_key(sub_id, d, slot)}:{data}")
    try:
        r = requests.post(f"{page.page_url(sub_id, d, slot)}/notify", data=data.encode("utf-8"),
                          headers={"X-Signature": sig, "Content-Type": "application/json"}, timeout=(5, 30))
    except requests.RequestException as e:   # 元の例外の文には URL(開ける鍵)が入っているので、ログに出さない
        raise RuntimeError(f"スマホ通知に失敗 {type(e).__name__}") from None
    if r.status_code != 200:
        raise RuntimeError(f"スマホ通知に失敗 status={r.status_code}")
    res = r.json()
    if res["failed"] and not res["sent"]:
        raise RuntimeError(f"スマホ通知が {res['failed']} 台すべてに届かず")
    return res["sent"]
