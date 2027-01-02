#!/usr/bin/env python3
"""Claude と ChatGPT の公式の新着を集めて日本語にし、JSON に書く(ops/deliver.sh が収集の後に裏で呼ぶ)。

    python scripts/official.py --raw /tmp/xnews_raw.json --out /tmp/xnews_official.json

記録は進めない(取り込みが済んだ時に pipeline.py ingest --official が進める)。
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from xnewsbot import official  # noqa: E402


def _stop(signum, frame):
    raise SystemExit(128 + signum)


def main() -> int:
    # 外から止められた時は、動いている claude の終わりを待ってから終わる(別スレッドなので途中では止まらない。長くても書く時間の上限まで)
    signal.signal(signal.SIGTERM, _stop)
    p = argparse.ArgumentParser()
    p.add_argument("--raw", required=True, help="配信日を読む raw JSON")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    day = date.fromisoformat(json.loads(Path(a.raw).read_text(encoding="utf-8"))["date"])
    out = official.generate(day)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"公式の新着: {len(out['items'])} 件", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
