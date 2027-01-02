#!/bin/bash
# XNewsBot 配信ジョブ。配信時刻ちょうどに「最新収集 → Claudeキュレーション → Codexレビュー → LINE送信」を
# 一気通貫で実行する(=リアルタイム。古いDBを送らない)。
#
# 使い方:
#   deliver.sh               定刻配信(launchd)。slotは時刻から判定。対象スロットが有効で
#                            当日未配信の全購読者へ送信し、配信済みに記録する。
#   deliver.sh --user Uxxxx  今すぐ配信(常駐サーバが起動)。そのユーザーへ最新を送る。
#                            定刻枠は消費しない(配信済みにはしない)。
#   deliver.sh --now         今すぐ配信(管理UI)。定刻を待たず、当該スロット未配信の購読者
#                            全員へ即送信する(定刻配信と同じく配信済みに記録)。
#   deliver.sh --refresh     今すぐ更新(管理UI)。収集→キュレーション→DB取り込みだけ行い、
#                            LINE へは送信しない(Web表示の更新のみ・無料)。
#   deliver.sh --recover     取りこぼし救済(launchd の -recover から昼/夕/夜に自動実行)。
#                            当日の朝スロットが未配信のときだけ最新を集め直して送る。
#                            配信済みなら収集も Claude も呼ばずに即終了する。
#
# 役割分担(分業): 収集(twitterapi.io)と送信(LINE)はこのスクリプト=プログラムが行い、
#   記事の選別・日本語見出し・要約の生成だけをヘッドレス Claude Code が担う。
#   安全のため Claude に許すツールは Read / Write のみ(Bash や任意操作は不可)。
#   配信前に Codex が全ジャンルを通して見て、組をまたぐ重複の統合と不要記事の除外を決め、
#   scripts/review_digest.py が機械的に適用する(失敗時は未レビューのまま配信。XNEWS_REVIEW=0 で省略)。
set -uo pipefail

# 場所は環境変数で上書きできる(GitHub Actions 用。cloud/actions/deliver.sh が指定する)。Mac の既定は従来どおり。
PROJ="${XNEWS_PROJ:-/Users/tomato/Project/XNewsBot}"
PY="${XNEWS_PY:-$PROJ/.venv/bin/python}"
CLAUDE="${XNEWS_CLAUDE_BIN:-/Users/tomato/.local/bin/claude}"
LOG="${XNEWS_LOG:-$HOME/Library/Logs/xnewsbot-deliver.log}"
export PATH="/Users/tomato/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
cd "$PROJ" || exit 1

# 実行モード: due(定刻・既定) / user(今すぐ個人) / now(今すぐ全購読者) / refresh(今すぐ更新・配信なし)
#           / recover(取りこぼし救済)
MODE="due"
USER_ID=""
case "${1:-}" in
  --user)    MODE="user"; USER_ID="${2:-}" ;;
  --now)     MODE="now" ;;
  --refresh) MODE="refresh" ;;
  --recover) MODE="recover" ;;
  "")        MODE="due" ;;
  *) echo "不明な引数: $1 (使い方: deliver.sh [--user Uxxxx | --now | --refresh | --recover])" >&2; exit 2 ;;
esac

HOUR=$(date +%H)
if [ "$HOUR" -lt 15 ]; then SLOT=morning; else SLOT=evening; fi
# リカバリは「朝の定時配信を落とした日の取り戻し」なので、実行が何時でも朝スロット固定。
# (時刻から evening と判定させると、停止中の夜スロットとして配信済み記録が付き、
#  肝心の朝スロットは未配信のまま翌日以降もリカバリが空回りする)
[ "$MODE" = recover ] && SLOT=morning
# 中間ファイル: 定刻(due)の収集中(配信5分前〜定刻)に「今すぐ」系が走ると、同一パスでは
# raw/curated を互いに上書きして定刻配信の内容が壊れる。定刻以外はモード+プロセス(PID)ごとに
# 別ファイルにして衝突させない(連打の同士討ちも防ぐ)。
case "$MODE" in
  user)    RAW="/tmp/xnews_${SLOT}_${USER_ID}_$$_raw.json"; CUR="/tmp/xnews_${SLOT}_${USER_ID}_$$_curated.json" ;;
  now)     RAW="/tmp/xnews_${SLOT}_now_$$_raw.json";        CUR="/tmp/xnews_${SLOT}_now_$$_curated.json" ;;
  refresh) RAW="/tmp/xnews_${SLOT}_refresh_$$_raw.json";    CUR="/tmp/xnews_${SLOT}_refresh_$$_curated.json" ;;
  recover) RAW="/tmp/xnews_${SLOT}_recover_$$_raw.json";    CUR="/tmp/xnews_${SLOT}_recover_$$_curated.json" ;;
  *)       RAW="/tmp/xnews_${SLOT}_raw.json";               CUR="/tmp/xnews_${SLOT}_curated.json" ;;
esac

# 定刻(配信時刻)。launchd はこの5分前に起動して先に収集を始め、結果を定刻ちょうどに送る
# (=リアルタイムを保ちつつ届く時刻は8:00/21:00で揃える)。
# ※配信時刻を変えたら、ここと plist の StartCalendarInterval(5分前) の両方を更新する。
MORNING_HHMM="0800"
EVENING_HHMM="2100"

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }

# 収集や claude -p が稀にハングすると定刻配信が無限ブロックするので、時間で打ち切る。
# macOS には timeout/gtimeout が無いことが多い(この Mac も未導入で、以前は無制限実行になっていた)ので、
# 無ければ perl の alarm を使う(alarm は exec 後も残り、時間切れで子が SIGALRM で終了する。rc=142)。
run_with_timeout() {
  local sec="$1"; shift
  if command -v timeout >/dev/null 2>&1; then timeout "$sec" "$@"
  elif command -v gtimeout >/dev/null 2>&1; then gtimeout "$sec" "$@"
  else perl -e 'alarm shift @ARGV; exec @ARGV or die "exec: $!\n"' "$sec" "$@"; fi
}

# 多重起動の防止。「今すぐ配信」の連打や、定刻/リカバリと重なると deliver.sh が並行実行され、
# 同じ内容が複数回 push されて LINE 無料枠(200通/月)を無駄に消費する。
# mkdir は同名ディレクトリの同時作成に必ず1つしか成功しないのでロックとして使う
# (macOS の bash 3.2 に flock は無い)。異常終了で残ったロックは mtime で回収する。
LOCK_DIR="${XNEWS_LOCK_DIR:-/tmp/xnewsbot-deliver.lock}"
LOCK_STALE_SEC=9900   # 最長の正常実行(収集10分 + claude 30分 + 上限解除待ち45分 + 再試行30分 + Codexレビュー15分 + 送信)より長い値
OWN_LOCK=0
acquire_lock() {
  if mkdir "$LOCK_DIR" 2>/dev/null; then OWN_LOCK=1; echo $$ > "$LOCK_DIR/pid" 2>/dev/null; return 0; fi
  local mtime age
  # GNU(Linux)の書式を先に試す。BSD(macOS)の stat は -c を知らず失敗するので従来の -f に落ちる
  mtime=$(stat -c %Y "$LOCK_DIR" 2>/dev/null || stat -f %m "$LOCK_DIR" 2>/dev/null || echo 0)
  age=$(( $(date +%s) - mtime ))
  if [ "$age" -ge "$LOCK_STALE_SEC" ]; then
    log "古いロック(${age}s 経過)を回収して続行"
    rm -rf "$LOCK_DIR"
    if mkdir "$LOCK_DIR" 2>/dev/null; then OWN_LOCK=1; echo $$ > "$LOCK_DIR/pid" 2>/dev/null; return 0; fi
  fi
  return 1
}

# 配信失敗・代替経路への切替理由を本人へ通知。日次の重複排除は pipeline alert が担う。
notify_recover_failure() {
  local rc=$? reason="" text=""
  [ -s "${REASON_FILE:-}" ] && reason=$(cat "$REASON_FILE")
  if [ "$rc" -ne 0 ] && [ -n "${LOG_START_LINE:-}" ]; then
    # 生のHTTP応答には識別子等がありうるため、通知へは判別できた原因の分類だけを出す。
    local detail
    detail=$("$PY" - "$LOG" "$LOG_START_LINE" <<'PY'
import sys
from pathlib import Path
s = "\n".join(Path(sys.argv[1]).read_text(errors="replace").splitlines()[int(sys.argv[2]):]).lower()
for patterns, label in [
    (("nodename nor servname", "failed to resolve", "nameresolutionerror"), "DNS名前解決に失敗（ネット接続を確認）"),
    (("monthly limit", "monthly message limit", "quota exceeded"), "LINE等の月間利用上限"),
    (("weekly limit",), "Claudeの週間利用上限"),
    (("session limit",), "Claudeのセッション利用上限"),
    (("oauth session expired", "failed to authenticate", "unauthorized"), "認証切れ・認証エラー"),
    (("timed out", "timeoutexpired", "exit=142", "exit=124"), "外部サービス応答待ちのタイムアウト"),
]:
    if any(p in s for p in patterns):
        print(label)
        break
PY
)
    [ -n "$detail" ] && reason="${reason:+$reason
}$detail"
  fi
  if [ "$OWN_LOCK" = 1 ] && [ "$MODE" != refresh ]; then
    if [ "$rc" -ne 0 ]; then
      text="XNewsBot: 本日のニュースを配信できませんでした。
理由: ${LAST_FAIL:-処理中にエラーが発生しました}${reason:+
$reason}
自動リカバリで再試行します。"
    elif [ -n "$reason" ]; then
      text="XNewsBot: 要約処理に失敗したため、代替経路でニュースを配信しました。
理由: $reason"
    fi
    if [ -n "$text" ]; then
      if "$PY" scripts/pipeline.py alert --text "$text" >> "$LOG" 2>&1; then
        log "障害通知処理が正常終了(日次重複排除あり)"
      else
        log "LINE への障害通知も失敗(通信・LINE残枠等を確認)"
      fi
    fi
  fi
  [ "$OWN_LOCK" = 1 ] && rm -rf "$LOCK_DIR"
  # 裏の紹介文作り。timeout は子に止める合図を渡すので、包んでいるシェルより先に止める
  [ -n "${TIP_PID:-}" ] && { pkill -P "$TIP_PID"; kill "$TIP_PID"; } 2>/dev/null
  [ -n "${OFFICIAL_PID:-}" ] && { pkill -P "$OFFICIAL_PID"; kill "$OFFICIAL_PID"; } 2>/dev/null
  [ -n "${CLAUDE_CWD:-}" ] && rm -rf "$CLAUDE_CWD"
  [ -n "${CLAUDE_OUT:-}" ] && rm -f "$CLAUDE_OUT"
  [ -n "${REASON_FILE:-}" ] && rm -f "$REASON_FILE"
  [ -n "${TMP_PARTS:-}" ] && rm -f "${TMP_PARTS[@]}"
  return 0
}
trap notify_recover_failure EXIT

# 先行ジョブが走っていれば何もせず終わる(exit 0: リカバリの失敗通知を誤発火させない。
# 先行ジョブがそのまま配信を完了させるので、この起動でやるべきことは無い)。
if ! acquire_lock; then
  log "他の配信ジョブが実行中(pid=$(cat "$LOCK_DIR/pid" 2>/dev/null || echo '?'))。今回の起動(mode=$MODE)は何もせず終了"
  exit 0
fi

log "==== deliver start slot=$SLOT mode=$MODE target=${USER_ID:--} ===="
LOG_START_LINE=$(wc -l < "$LOG")
REASON_FILE=$(mktemp) || exit 1
LAST_FAIL="ニュース収集処理の失敗"

# 公開フィードの更新(GitHub Pages へ書き出して push するだけ。公開先からは何も読まない)。
# 配信の成否とは無関係の付随処理なので、失敗してもログに残すだけで終了コードは変えない。
# 朝のスロットだけ公開する(15時以降の今すぐ系は evening になり、朝の公開を上書きするため)。
# $1 = curated JSON(無ければ空文字。原文代替の日の判定に使う)、$2以降 = --date など
publish_feed() {
  local cur="$1"; shift
  [ "$MODE" = user ] && return 0
  [ "$SLOT" = morning ] || return 0
  if [ "${XNEWS_PUBLISH:-1}" = 0 ]; then
    log "公開フィードの更新を省略(XNEWS_PUBLISH=0)"; return 0
  fi
  local rc
  if [ -n "$cur" ]; then
    run_with_timeout 180 "$PY" scripts/publish_feed.py --slot "$SLOT" --curated "$cur" "$@" >> "$LOG" 2>&1
  else
    run_with_timeout 180 "$PY" scripts/publish_feed.py --slot "$SLOT" "$@" >> "$LOG" 2>&1
  fi
  rc=$?
  [ "$rc" -ne 0 ] && log "公開フィードの更新に失敗(終了コード $rc)"
  return 0
}

# リカバリ: 当日分が既に届いていれば何もしない(収集も Claude も呼ばずに終わる)。
# これがあるので launchd から1日に何度起動されても、失敗した日だけ再試行される。
if [ "$MODE" = recover ]; then
  "$PY" scripts/pipeline.py pending --slot "$SLOT" >> "$LOG" 2>&1
  PEND_RC=$?
  if [ "$PEND_RC" -eq 64 ]; then
    log "リカバリ不要(当日 $SLOT は配信済み)"
    publish_feed ""   # 朝の公開が失敗していた日の再試行(--curated なし・日付は既定=今日 JST)
    exit 0
  elif [ "$PEND_RC" -ne 0 ]; then
    # 判定自体が壊れたときは送信を試みる側に倒す(二重送信は push --due が当日済みを弾くので起きない)
    log "未配信チェックに失敗 (exit=$PEND_RC)。安全側に倒して配信を試みる"
  fi
  # 何が原因で落ちたのかをリカバリのログ行に残す(あとから原因分布を追えるようにする)
  LAST_FAIL=$(grep -E "claude 未ログイン|キュレーション\(claude\)に失敗|collect に失敗|collect 全滅|ingest に失敗|キュレーション結果が空" "$LOG" | tail -1)
  log "リカバリ実行: 当日 $SLOT が未配信。直近の失敗: ${LAST_FAIL:-記録なし(起動自体を逃した可能性)}"
fi

# 当日 HHMM(定刻)まで待ってから送る。
# - 定刻まで時間がある(収集・キュレーションが定刻前に終わった)場合だけ、定刻ちょうどまで待つ。
# - 既に定刻を過ぎている(処理が定刻に間に合わなかった/スリープ復帰)場合は待たず即送信する。
#   = 「8時に終わってなくても、終わったらすぐ送る」。8時を過ぎたら諦める、はしない。
# 上限(3600s=60分)は、異常に大きな待ち(手動で変な時刻に起動した等)を保険で弾くだけ。
# 45分前起動(plist)でも定刻待ちが効くよう、45分より大きく取る。
# 今日の HHMM の epoch 秒。BSD(macOS)の date を先に試し、使えなければ GNU(Linux)の -d で求める。
hhmm_epoch() {
  local hhmm="$1" today
  today=$(date +%Y-%m-%d)
  date -j -f "%Y-%m-%d %H%M%S" "${today} ${hhmm}00" +%s 2>/dev/null \
    || date -d "${today} ${hhmm:0:2}:${hhmm:2:2}:00" +%s 2>/dev/null
}
wait_until() {
  local hhmm="$1" target_epoch now_epoch wait
  target_epoch=$(hhmm_epoch "$hhmm") || return 0
  now_epoch=$(date +%s)
  wait=$((target_epoch - now_epoch))
  if [ "$wait" -gt 0 ] && [ "$wait" -le 3600 ]; then
    log "定刻 ${hhmm} まで ${wait}s 待機してから送信"
    sleep "$wait"
  elif [ "$wait" -le 0 ]; then
    log "定刻 ${hhmm} を過ぎているため待たずに即送信(超過 $((-wait))s)"
  fi
}

# Claudeが未ログインでもCodex・記事原文で配信を継続する。
CLAUDE_AVAILABLE=1
# CI はログインではなくトークン(CLAUDE_CODE_OAUTH_TOKEN)で動くので、設定されていればこの確認を飛ばす。
if [ -z "${CLAUDE_CODE_OAUTH_TOKEN:-}" ] && ! (cd /tmp && "$CLAUDE" auth status 2>/dev/null) | grep -q '"loggedIn": true'; then
  CLAUDE_AVAILABLE=0
  log "claude 未ログイン。収集後にCodexへ切り替える"
fi

# 1) 収集(購読者の有効ジャンル + 常時ジャンル[特大]。対象が無ければ正常スキップ)
if [ -n "$USER_ID" ]; then
  COLLECT=("$PY" scripts/pipeline.py collect --user "$USER_ID" --slot "$SLOT" --out "$RAW")
else
  COLLECT=("$PY" scripts/pipeline.py collect --due --slot "$SLOT" --out "$RAW")
fi
# exit 64 = 対象ジャンルなし(正常スキップ)。65 = 全ジャンル収集0件(API全滅)。
# それ以外の非0は本物の失敗。空ダイジェストを「成功」配信しないよう区別する
# (以前は全失敗を「対象ジャンルなし」扱いで exit 0 にしており、障害が黙殺されていた)。
# 収集は通常1分前後(X・RSS・本文取得・市況)。外部サーバの応答待ちで止まっても配信が進むよう10分で打ち切る。
run_with_timeout 600 "${COLLECT[@]}" >> "$LOG" 2>&1
COLLECT_RC=$?
if [ "$COLLECT_RC" -eq 64 ]; then
  log "collect をスキップ(対象ジャンルなし)"; exit 0
elif [ "$COLLECT_RC" -eq 65 ]; then
  log "collect 全滅(全ジャンル0件・API一時障害の可能性)"
  if [ -n "$USER_ID" ]; then
    # 今すぐ配信: 収集できなかったので、空振りさせず DB にある当日分を送る(あれば最新の既存分)。
    log "今すぐ: 収集失敗 → DBの当日分にフォールバックして送信"
    "$PY" scripts/pipeline.py push --user "$USER_ID" --slot "$SLOT" >> "$LOG" 2>&1
  fi
  exit 1
elif [ "$COLLECT_RC" -ne 0 ]; then
  log "collect に失敗 (exit=$COLLECT_RC)"; exit 1
fi

# 1.5) 「今日のTips」の紹介文を、記事選びと並行して裏で作る(取り込みの前に待ち合わせる)。
# 付随の1件なので、失敗してもニュースの配信は止めない(紹介文を作れない日は短い紹介になる)。
TIP="${RAW%_raw.json}_tip.json"
rm -f "$TIP"
run_with_timeout 960 "$PY" scripts/feature_tip.py --raw "$RAW" --out "$TIP" >> "$LOG" 2>&1 &
TIP_PID=$!
# 1.6) Claude と ChatGPT の公式の新着も、同じ理由で並行して作る(選ばずに全部載せる欄なので記事選びを通さない)。
OFFICIAL="${RAW%_raw.json}_official.json"
rm -f "$OFFICIAL"
run_with_timeout 960 "$PY" scripts/official.py --raw "$RAW" --out "$OFFICIAL" >> "$LOG" 2>&1 &
OFFICIAL_PID=$!

# 2) キュレーション(ヘッドレス Claude Code, Read/Write のみ)
# raw が大きいと1セッションでは読み終えた時点で文脈があふれ自動圧縮が走り、品質が落ちる(489KB で実測)。
# split でジャンルを組に分け、組ごとに別の claude を並列に走らせて最後に merge する。
# 小さい raw は split が元のパス1行だけを返す(=従来どおり1セッション)。
if ! SPLIT_OUT="$("$PY" scripts/pipeline.py split --raw "$RAW" 2>>"$LOG")" || [ -z "$SPLIT_OUT" ]; then
  log "split に失敗"; exit 1
fi
PART_RAWS=(); PART_CURS=(); PART_OUTS=(); TMP_PARTS=()
while IFS= read -r p; do [ -n "$p" ] && PART_RAWS+=("$p"); done <<< "$SPLIT_OUT"
if [ "${#PART_RAWS[@]}" -eq 1 ]; then
  PART_CURS=("$CUR")   # 分割なし: パートの出力が $CUR そのもの(merge 不要)
else
  for p in "${PART_RAWS[@]}"; do
    PART_CURS+=("${p%.json}_curated.json")
    TMP_PARTS+=("$p" "${p%.json}_curated.json")
  done
  log "キュレーションを ${#PART_RAWS[@]} 組に分けて並列実行"
fi
# 実測: 旧形式は約8分(498s/300KB raw)。新しい候補構成(約320件・本文つき)の試走は 975s(2026-10-01)。
# 900s では打ち切られるので 1800s にする(plist の起動も 45分前に前倒し済み)。
CURATE_TIMEOUT=1800
# モデルを明示する。未指定だと settings.json 既定(Fable 5・1M)を継承して 1 実行 ~12 分かかる。
# 版番号で固定すると旧版の提供終了で止まるので、エイリアス opus(その時点の最新 Opus)を使う。
# raw のツイートは信用できない外部テキスト。仕込まれた指示で任意ファイルを触られないよう権限を絞る:
#   --tools Read,Write … Bash/WebFetch 等を無効化 / --setting-sources "" … ユーザー設定の広い allow と hooks を読まない
#   allow は RAW の Read と CUR の Edit(Write はこれで判定)だけ / dontAsk … 許可外は確認待ちにせず即拒否
#   cwd は空の専用ディレクトリ(作業ディレクトリ内の読み取りは無条件で通るため .env のある $PROJ で動かさない)。
#   固定パスだと先置き・シンボリックリンク差し替えを許すので実行ごとに mktemp -d で作り、EXIT trap で消す。
#   --safe-mode … CLAUDE.md/skills/plugins/hooks 等を読まない。--restricted はファイル系ツールを cwd 内に
#   閉じ込め、cwd 外の RAW(/tmp)が allow ルールがあっても拒否されるため使わない(2026-09-30 実測)。
if ! CLAUDE_CWD="$(mktemp -d)" || ! CLAUDE_OUT="$(mktemp)"; then
  log "キュレーション用の一時ファイル(mktemp)を作れず中止"; exit 1
fi
for p in "${PART_RAWS[@]}"; do
  if ! o="$(mktemp)"; then log "キュレーション用の一時ファイル(mktemp)を作れず中止"; exit 1; fi
  PART_OUTS+=("$o"); TMP_PARTS+=("$o")
done
# CLAUDE_CODE_MAX_OUTPUT_TOKENS は上げない。分割で1セッションの出力は半分ほどになり既定で足りる。
# 上げると入力(raw の読み込み)に使える文脈がその分減り、自動圧縮を招くおそれがある。
# 成功したパート(exit 0 かつ curated あり)。上限解除後の再試行では失敗したパートだけ走らせ直す
# (片方が上限で早く落ちても、もう片方の約17分の結果を捨てて定刻を越えないように)。
PART_OK=()
run_curation() {
  local k r i rc=0 pids=() ks=()
  # 権限拒否等で claude が CUR を書けなかったとき、前回の curated を当日分として ingest しないよう先に消す
  # (成功済みパートの curated は残す。分割時の $CUR は merge の出力なので毎回消す)
  [ "${#PART_RAWS[@]}" -gt 1 ] && rm -f "$CUR"
  for ((k = 0; k < ${#PART_RAWS[@]}; k++)); do
    [ "${PART_OK[$k]:-}" = 1 ] && continue
    rm -f "${PART_CURS[$k]}"
    local praw="${PART_RAWS[$k]}" pcur="${PART_CURS[$k]}" prompt
    prompt="$(sed -e "s#__RAW__#$praw#g" -e "s#__CUR__#$pcur#g" ops/curate_prompt.md)"
    ( cd "$CLAUDE_CWD" \
      && run_with_timeout "$CURATE_TIMEOUT" "$CLAUDE" --model opus -p "$prompt" \
      --tools Read,Write --permission-mode dontAsk --setting-sources "" --strict-mcp-config \
      --no-session-persistence --safe-mode --allowedTools "Read(/$praw)" "Edit(/$pcur)" ) > "${PART_OUTS[$k]}" 2>&1 &
    pids+=($!); ks+=("$k")
  done
  for ((k = 0; k < ${#pids[@]}; k++)); do
    wait "${pids[$k]}"; r=$?; i="${ks[$k]}"
    if [ "$r" -ne 0 ]; then log "キュレーションのパート $i (${PART_RAWS[$i]}) が exit=$r"; rc=$r
    elif [ -s "${PART_CURS[$i]}" ]; then PART_OK[$i]=1; fi
  done
  # limit_reset_wait が上限の文言を読めるよう、全パートの出力を1つにまとめる
  cat "${PART_OUTS[@]}" > "$CLAUDE_OUT"
  cat "$CLAUDE_OUT" >> "$LOG"
  [ "$rc" -eq 0 ] || return $rc
  if [ "${#PART_RAWS[@]}" -gt 1 ] \
      && ! "$PY" scripts/pipeline.py merge --out "$CUR" "${PART_CURS[@]}" >> "$LOG" 2>&1; then
    log "キュレーション結果の merge に失敗"; return 1
  fi
  return 0
}
# Claude のセッション上限(「You've hit your session limit · resets 7:50am (Asia/Tokyo)」)なら、
# 解除までの秒数(+60s)を出す。解除が45分より先・文言が読めないときは何も出さない。
# 08/12・08/13・08/15・10/01 の朝はこれで落ち、12:30 のリカバリまで届かなかった(10/01 は解除が07:50で定刻前だった)。
limit_reset_wait() {
  "$PY" -c '
import re, sys, datetime as dt
from zoneinfo import ZoneInfo
m = re.search(r"session limit.*?resets (\d{1,2})(?::(\d{2}))?\s*([ap]m)\s*(?:\(([^)]+)\))?",
              open(sys.argv[1], errors="replace").read(), re.I)
if not m:
    sys.exit(0)
now = dt.datetime.now(ZoneInfo(m.group(4)) if m.group(4) else None)
hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "pm" else 0)
reset = now.replace(hour=hour, minute=int(m.group(2) or 0), second=0, microsecond=0)
wait = (reset - now).total_seconds()
# 時刻だけの表記なので、大きく過ぎていれば翌日の同時刻(例: 23:50 に「resets 12:10am」)。
# 90分以内の過去は「並列の他パートを待つ間に解除時刻を過ぎた」なので、すぐ(60s 後に)再試行する。
if wait < -5400:
    wait += 86400
if wait <= 2700:
    print(int(max(wait, 0)) + 60)
' "$1" 2>/dev/null
}
# 通常経路が失敗したら待たずCodexへ、さらに失敗したら記事原文へ切り替える。
FALLBACK_ARGS=()
if [ "$CLAUDE_AVAILABLE" != 1 ]; then
  FALLBACK_ARGS=(--claude-failed --claude-reason "Claude未ログインのためCodexへ切替")
elif ! run_curation; then
  CLAUDE_FAIL_REASON="Claudeのキュレーション失敗またはタイムアウト"
  if grep -qi "weekly limit" "$CLAUDE_OUT"; then CLAUDE_FAIL_REASON="Claudeの週間利用上限";
  elif grep -qi "session limit" "$CLAUDE_OUT"; then CLAUDE_FAIL_REASON="Claudeのセッション利用上限"; fi
  FALLBACK_ARGS=(--claude-failed --claude-reason "$CLAUDE_FAIL_REASON")
fi
LAST_FAIL="Claude・Codex・記事原文のキュレーションに失敗"
# bash 3.2/set -uでは空配列の展開が失敗するため、追加引数の有無で分ける。
if [ "${#FALLBACK_ARGS[@]}" -gt 0 ]; then
  "$PY" scripts/curate_fallback.py --raw "$RAW" --out "$CUR" --reason-out "$REASON_FILE" "${FALLBACK_ARGS[@]}" >> "$LOG" 2>&1
else
  "$PY" scripts/curate_fallback.py --raw "$RAW" --out "$CUR" --reason-out "$REASON_FILE" >> "$LOG" 2>&1
fi
if [ "$?" -ne 0 ]; then log "$LAST_FAIL"; exit 1; fi

# 2.5) 配信前の Codex レビュー(全モード)。組ごとの並列キュレーションでは組をまたぐ同じ出来事を
# まとめられないので、確定した curated を全ジャンル通して見せ、重複の統合と不要記事の除外だけを適用する。
# review_digest.py は失敗しても curated を元のまま残して exit 0 する。それでも異常終了・ハングしたときに
# 配信が止まらないよう、ここでも結果を問わず先へ進む(内部のタイムアウト + 余裕1分で打ち切る)。
# 定刻配信はレビューで定刻を過ぎないよう、内部のタイムアウトを「定刻までの残り − 60秒」と 900秒 の小さい方にし、
# 残りが 120秒未満なら省略する(recover・今すぐ系は定刻が無いので 900秒のまま)。
# 定刻までの残り秒 → レビューの内部タイムアウト秒。120秒未満は何も出さない(=省略)
review_timeout() {
  local left="$1"
  [ "$left" -lt 120 ] && return 0
  if [ $((left - 60)) -lt 900 ]; then echo $((left - 60)); else echo 900; fi
}
REVIEW_TIMEOUT=900
REVIEW_SKIP=""
if [ "$MODE" = due ]; then
  if [ "$SLOT" = morning ]; then DUE_HHMM="$MORNING_HHMM"; else DUE_HHMM="$EVENING_HHMM"; fi
  DUE_EPOCH=$(hhmm_epoch "$DUE_HHMM")
  if [ -n "$DUE_EPOCH" ]; then
    LEFT=$((DUE_EPOCH - $(date +%s)))
    REVIEW_TIMEOUT=$(review_timeout "$LEFT")
    [ -z "$REVIEW_TIMEOUT" ] && REVIEW_SKIP="定刻 ${DUE_HHMM} まで残り${LEFT}秒(120秒未満)のため"
  fi
fi
if [ "${XNEWS_REVIEW:-1}" = 0 ]; then
  log "Codex レビューを省略(XNEWS_REVIEW=0)"
elif [ -n "$REVIEW_SKIP" ]; then
  log "Codex レビューを省略(${REVIEW_SKIP})。未レビューのまま先へ進む"
else
  REVIEW_DIR="$HOME/Library/Logs/xnewsbot-review"
  RDATE=$("$PY" -c "import json,sys; print(json.load(open(sys.argv[1]))['date'])" "$RAW" 2>/dev/null)
  mkdir -p "$REVIEW_DIR"
  # 同じ日の再実行(今すぐ配信・recover)で前の report を上書きしないよう、ファイル名に時刻を足す
  REVIEW_LINE=$(run_with_timeout $((REVIEW_TIMEOUT + 60)) "$PY" scripts/review_digest.py --raw "$RAW" --curated "$CUR" \
    --timeout "$REVIEW_TIMEOUT" --report "$REVIEW_DIR/${RDATE:-unknown}_${SLOT}_$(date +%H%M).json" 2>>"$LOG")
  REVIEW_RC=$?
  [ -n "$REVIEW_LINE" ] && log "$REVIEW_LINE"
  [ "$REVIEW_RC" -ne 0 ] && log "Codex レビューが異常終了(終了コード $REVIEW_RC)。未レビューのまま先へ進む"
fi

# 3) 取り込み(slot は raw から自動)
LAST_FAIL="ニュースのDB取り込み失敗"
wait "$TIP_PID" || log "今日のTipsを作れず、紹介なしで配信(終了コード $?)"
TIP_PID=""
wait "$OFFICIAL_PID" || log "公式の新着を作れず、なしで配信(終了コード $?。翌日に出る)"
OFFICIAL_PID=""
OFFICIAL_OPT=""; [ -s "$OFFICIAL" ] && OFFICIAL_OPT="--official $OFFICIAL"
TIP_OPT=""; [ -s "$TIP" ] && TIP_OPT="--tip $TIP"   # パスに空白は入らない(DATE_OPT と同じ理由で文字列展開)
if ! "$PY" scripts/pipeline.py ingest --raw "$RAW" --curated "$CUR" $TIP_OPT $OFFICIAL_OPT >> "$LOG" 2>&1; then
  log "ingest に失敗"; exit 1
fi

# 4) 送信
# 収集〜送信が深夜0時を跨ぐと現在日にはダイジェストが無く空配信になるため、
# raw に記録された収集日を --date で渡す(ingest と同じ日付で読み出す)。
# (DATE_OPT は文字列展開。macOS の bash 3.2 は set -u 下で空配列の展開がエラーになる。
#  日付は YYYY-MM-DD で空白を含まないためクォートなし展開で安全)
DDATE=$("$PY" -c "import json,sys; print(json.load(open(sys.argv[1]))['date'])" "$RAW" 2>/dev/null)
DATE_OPT=""; [ -n "$DDATE" ] && DATE_OPT="--date $DDATE"
# 見出しを押すと開く Web ページを作り、LINE より先に D1 へ届ける(届いた瞬間に押しても開けるように)。
# D1 へ書く鍵はここでは持たない。クラウドでは外側(cloud/actions/lib.sh の sync_loop)が依頼ファイルを見て同期する。
# 失敗・時間切れでも LINE は送る(ページは push が作り直し、最後の同期で少し遅れて開けるようになる)。
prepare_pages() {
  local who="" n
  [ "$MODE" = user ] && who="--user $USER_ID"
  if ! "$PY" scripts/pipeline.py pages --slot "$SLOT" $who $DATE_OPT >> "$LOG" 2>&1; then
    log "ニュースのページを先に作れず。送信時に作り直す"; return 0
  fi
  [ -n "${XNEWS_SYNC_DIR:-}" ] || return 0
  rm -f "$XNEWS_SYNC_DIR/done"
  : > "$XNEWS_SYNC_DIR/request"
  for ((n = 0; n < ${XNEWS_SYNC_WAIT:-120}; n++)); do
    if [ -s "$XNEWS_SYNC_DIR/done" ]; then
      log "ページの先行同期: $(cat "$XNEWS_SYNC_DIR/done") (${n}s)"; return 0
    fi
    sleep 1
  done
  log "ページの先行同期が終わらないまま送信へ進む"
}
[ "$MODE" = refresh ] || prepare_pages
LAST_FAIL="LINE送信失敗(通信障害・月間上限・宛先設定等をログで確認)"
case "$MODE" in
  user)
    # 今すぐ配信(個人): 待たずに即送信(その瞬間の最新を届ける)
    "$PY" scripts/pipeline.py push --user "$USER_ID" --slot "$SLOT" $DATE_OPT >> "$LOG" 2>&1
    ;;
  now)
    # 今すぐ配信(全購読者): 定刻を待たず、当該スロット未配信の購読者全員へ即送信(配信済みに記録)
    "$PY" scripts/pipeline.py push --due --slot "$SLOT" $DATE_OPT >> "$LOG" 2>&1
    ;;
  refresh)
    # 今すぐ更新: LINE へは送らない(ingest 済み=DB/Web表示は最新になっている)
    log "今すぐ更新: 取り込みのみ完了(LINE送信なし)"
    ;;
  recover)
    # リカバリ: 定刻はとうに過ぎているので待たずに即送信(定刻配信と同じく配信済みに記録)
    "$PY" scripts/pipeline.py push --due --slot "$SLOT" $DATE_OPT >> "$LOG" 2>&1
    ;;
  *)
    # 定刻配信: 5分前に収集を始めているので、定刻ちょうどまで待ってから送信
    if [ "$SLOT" = morning ]; then wait_until "$MORNING_HHMM"; else wait_until "$EVENING_HHMM"; fi
    "$PY" scripts/pipeline.py push --due --slot "$SLOT" $DATE_OPT >> "$LOG" 2>&1
    ;;
esac
PUSH_RC=$?
if [ "$PUSH_RC" -ne 0 ]; then log "$LAST_FAIL (exit=$PUSH_RC)"; exit "$PUSH_RC"; fi

# 5) 公開フィードの更新(定義は上の publish_feed())。失敗しても終了コードは変えない。
publish_feed "$CUR" $DATE_OPT
log "==== deliver done slot=$SLOT mode=$MODE ===="
