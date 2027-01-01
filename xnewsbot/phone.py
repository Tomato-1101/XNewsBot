"""スマホの通知。ニュースのページを「ホーム画面に追加」して通知を許した端末へ、Cloudflare Worker から知らせる。

登録された端末と鍵は Worker だけが持つ(cloud/worker/src/push.ts)。ここは署名を付けて頼むだけ。
"""

from __future__ import annotations

import json
from datetime import date

import requests

from . import page


def notify(sub_id: int, d: date, slot: str, title: str, body: str, *, needs_page: bool = True) -> int:
    """知らせた端末の数。頼めなかった・1台にも届かず失敗した時は例外。登録した端末が無いのは失敗ではない(0)。

    needs_page: その回のページが D1 に届いていなければ知らせない(開いても読めないため)。"""
    data = json.dumps({"title": title[:60], "body": body[:150], "page": needs_page}, ensure_ascii=False)
    sig = page._mac(page._secret(), f"xnewsbot-notify:v1:{page.kv_key(sub_id, d, slot)}:{data}")
    r = requests.post(f"{page.page_url(sub_id, d, slot)}/notify", data=data.encode("utf-8"),
                      headers={"X-Signature": sig, "Content-Type": "application/json"}, timeout=(5, 30))
    if r.status_code != 200:   # 例外の文に URL(開ける鍵)を入れない
        raise RuntimeError(f"スマホ通知に失敗 status={r.status_code}")
    res = r.json()
    if res["failed"] and not res["sent"]:
        raise RuntimeError(f"スマホ通知が {res['failed']} 台すべてに届かず")
    return res["sent"]
