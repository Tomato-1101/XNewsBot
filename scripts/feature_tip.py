#!/usr/bin/env python3
"""「今日のClaude機能」の記事を1件作って JSON に書く(ops/deliver.sh が収集の後に裏で呼ぶ)。

    python scripts/feature_tip.py --raw /tmp/xnews_raw.json --out /tmp/xnews_tip.json

記録は進めない(取り込みが済んだ時に pipeline.py ingest --tip が進める)。紹介文を作れない日は短い紹介を書く。
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from xnewsbot import feature_tip  # noqa: E402


def _stop(signum, frame):
    raise SystemExit(128 + signum)


def main() -> int:
    # 外から止められた時(deliver.sh の後片付け・全体の時間切れ)も、run_claude の後始末を通して claude ごと止める
    signal.signal(signal.SIGTERM, _stop)
    p = argparse.ArgumentParser()
    p.add_argument("--raw", required=True, help="配信日を読む raw JSON")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    day = date.fromisoformat(json.loads(Path(a.raw).read_text(encoding="utf-8"))["date"])
    tip = feature_tip.generate(day)
    Path(a.out).write_text(json.dumps(tip, ensure_ascii=False), encoding="utf-8")
    print(f"Claude機能: {tip['title']} (種類={tip['kind']} 重要度={tip['importance']})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
