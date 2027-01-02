# XNewsBot — プロジェクト指針（毎セッション自動読込）

X(Twitter) 発ニュースを Claude Code でキュレーションし LINE Bot で配信する常駐システム。
**新しいセッションはまず `HANDOFF.md` を読む**（目的・決定事項・launchd 3点構成・ハマりどころが全部ある）。
仕様の一次資料は HANDOFF.md と `ops/curate_prompt.md`。このファイルには「毎回守る作業規律」だけを置く。

## キュレーションセッション（定期実行・ヘッドレス）の規律

過去の定期実行で**毎回同じエラー**が出ていた。以下を最初から守る:

1. **raw JSON は大きい（250KB 超が普通）**。いきなり全量 Read しない。
   最初の Read から `offset`/`limit` を使い、分割して全ジャンルを読み切る（読み残しジャンル禁止）。
2. **出力先ファイルが既に存在する場合、Write の前に必ずその場で Read する**（Read-before-Write）。
3. 書き終わったら「done」と言う前にセルフチェック:
   - 出力 JSON の `genres` キーが raw の全ジャンルを含むか
   - `importance` の値・各ジャンルの件数制限が `ops/curate_prompt.md` の現行仕様どおりか（仕様はプロンプト側が正。ここに複製しない）
   - `source_idxs` が「そのニュースを置いたジャンルの配列」の範囲内か
4. 仕様で迷ったら推測せず `ops/curate_prompt.md` を読み直す。

## 運用・検証

- **2026-11-20 15:00 にクラウドへ切り替え済み**（PC を閉じても動く。設計は `cloud/DESIGN.md`）。LINE の Webhook は
  Cloudflare Worker `xnewsbot`、データは D1 が正、朝の配信・復旧・AI 解説は非公開リポ `Tomato-1101/xnewsbot-cloud` の Actions
  (この公開リポの master を checkout して動く＝master への push がそのまま本番に効く)。下の launchd 5本は bootout＋disable 済み
  (plist は残す。Mac の xnewsbot.db はもう更新されない)。Mac に戻すときは Webhook を ngrok の URL に戻し、D1 から DB を書き戻してから bootstrap する。
  - 例外として Mac で動かし続けるのは launchd `com.tomato.xnewsbot-jp`(毎日 07:00、`scripts/push_jp_schedule.py`、ログ `~/Library/Logs/xnewsbot-jp.log`)だけ。
    株探(AWS WAF の CAPTCHA)と IRBANK(403)がクラウドの IP を弾くため、日本の注目決算と決算サプライズを家の回線で取って D1 の kv `jp_schedule` に置き、
    07:25 からのクラウドの収集が当日分ならそれを使う(無い・失敗した側はクラウドで取り直す＝空になるだけ)。すり抜けはしない。
  - クラウドは毎回 `pip install -r requirements.txt` するので依存は版を固定する(sqlmodel 0.0.50 で評価と AI 解説が落ちた。上げるときは手元で全テストを通してから)。

- 常駐: launchd `com.tomato.xnewsbot`(uvicorn:18010) / `-admin`(管理画面 8011) / `-ngrok` / `-deliver`(07:15 起動→08:00 送信。キュレーションが約17分かかるため 2026-10-01 に45分前起動へ) /
  `-recover`(12:30・17:00・21:00 に `deliver.sh --recover`。当日朝が未配信の日だけ集め直して送る自動復旧。
  配信済みの日は `pipeline.py pending` を見て即終了するので無害。21:00 の回も失敗したときだけ
  `pipeline.py alert` が LINE へ原因つき1通を送る(本人宛=1通)。2026-08-15 追加)。
  ※ `-breaking`(速報監視) は **2026-08-02 に停止**（bootout + disable + `breaking_enabled=False`）。
  状態確認: `launchctl list | grep xnewsbot`。plist 変更は bootout→bootstrap（kickstart では反映されない）。
- **LINE 無料枠は 200通/月**。カウントは「push 1回 × 宛先人数」で、1回の push に入れるメッセージ数（最大5）は
  通数に影響しない（公式の料金ページと 2026-10-01 の実測で確認。旧記載「メッセージ数 × 宛先数」は誤り）。
  グループ宛 push はグループ内の友だち人数分（実測3人=3通）課金されるので、定時ダイジェストは
  **1回の配信で3通**。メッセージを分けて push を2回に分けると倍になる。速報を日次5件で回した結果 18通/日 → 11日で枯渇し、
  2026-07-22〜31 の10日間は全 push が 429 で不着だった。新しい送信経路を足すときは必ずこの計算をする。
  残枠は `GET /v2/bot/message/quota/consumption`、日別実績は `GET /v2/bot/insight/message/delivery?date=YYYYMMDD` で確認できる（無料）。
  要点バブルの末尾に「残り使用量」（X 残7日未満・X 残高 70,000 クレジット未満・X の残高取得失敗・LINE 残7回未満）は **警告が出る時だけ** 出す（12-08 改訂。普段の朝は出さない。
  X は収集前後の残高差 `pipeline.compute_x_usage`→`XUsageSnapshot`、LINE は push 直前に `LineMessenger.fetch_quota`）。
- **速報リアルタイム配信**（2026-07-02 追加・2026-08-02 停止, `scripts/monitor_breaking.py` / `-breaking` plist）: 無料(Google ニュースRSS+GDELT補助)で
  速報を検出し「今のグループ」(DB `subscriber.push_to` のグループ)へ即 push。乱造防止=重複排除(SQLite `breaking_sent`)+日次上限
  (`breaking_max_per_day`,既定5=LINE無料枠200通/月を守る)+鮮度窓 の3重。積極度=`breaking_level`(strict/medium/broad)。
  **実グループへ送るので初回稼働はユーザーの明示 GO を得てから bootstrap する**。動作確認は送信しない `--dry-run`。
  - **LLM判定層**（同日追加, トグル `breaking_judge_enabled` 既定ON）: ヒューリスティック通過分をヘッドレス Claude
    (`claude --model claude-opus-4-8`, `ops/breaking_judge_prompt.md`)が「今すぐ割り込む価値があるか」で最終判定。
    判定失敗(タイムアウト/セッション上限/パース不能)は **fail-closed=送らない**。見送りは `breaking_rejected` に記録し再判定しない。
- **定時ダイジェストの候補は X(twitterapi.io)＋無料ニュースをマージ**（`collect_use_newsfeeds`,質向上）。
  X が空でもニュースで配信継続。ニュース候補は `source:"news"`・エンゲージ0(キュレーションプロンプトが信頼扱い)。
  取得元の構成（2026-10-01 全面見直し。ジャンル別の語・アカウント・RSS は `config/genres.toml` が正）:
  - X: 1ジャンル3クエリ＝日本語＋英語(いいね下限高め)＋公式アカウント(`from:`、`official` 付き)。RT・除外アカウント・重複を除く。
  - ニュース: 直取り RSS(`feeds`)＋Google ニュース(日本語/英語で別枠)。株価の銘柄ページは除外。
    直リンク記事は本文を取得して先頭を `body` に入れる(`xnewsbot/articles.py`、有料媒体は対象外)。
  - 市況: Yahoo chart(鍵なし)で前日終値(`xnewsbot/market.py`)。TOPIX は取れないので出さない。
    ビットコイン・イーサリアムは CoinGecko(鍵なし)の直近値と24時間比。
  - 今日の予定(`xnewsbot/schedule.py`、10-02 追加): みんかぶ経済指標・Fed calendar.json・日銀・Nasdaq/IR BANK の決算予定を
    要点バブルに表示し、直近24hの指標結果は raw の `indicator_results` でキュレーションに渡す(予想比と評価の矢印を書く材料)。
    スクレイピングなので構造が変わると空になるだけ(配信は続く)。
    決算(11-11 改訂): 日本は IRBANK の当日の全社から、場中(予想時刻か前回の時刻が15:30より前)は株探★・Yahoo 売買代金上位300位・
    時価総額500億円以上のどれか、引け後は★・売買代金上位100位・3000億円以上のどれかに当たる社を全部出す(日経225 の代わりが3000億)。
    「前回HH:MM」=予想時刻は引け後だが前回は場中に出した社。説明会(kind="ir")は Google ニュースの当日開催の告知(決算説明会・中止等を除く)が
    売買代金上位の銘柄に出たときだけ。株探・Yahoo・Google が取れなくても残りで続ける。
    米国は時価総額 500億ドル以上(Nasdaq は Python の接続を 403 で弾くので curl で取る。11-11 判明)。決算サプライズ=前営業日の決算で株価が大きく動いた銘柄(日本: 株探 PTS ±5%以上かつ決算/修正の見出しあり、
    米国: Yahoo chart の時間外・当日)。raw の `earnings_surprises` でも渡す。株探は直列・0.3秒間隔・fetch 開始から90秒で打ち切り。
  - ジャンル構成（2026-12-08 A2 刷新）: 公開ニュースは3本柱 **マーケット（key=`株`）／実用AI（key=`AI`）／テック・ロボ（key=`テクノロジー`）** に統合（目安 合計18〜22件）。
    既存 DB・購読者設定を壊さないよう代表3キーを維持して `label` で表示名を変え、`暗号資産`（`merged_into="株"`）・`ロボティクス`（`merged_into="テクノロジー"`） は `config/genres.toml` で `enabled = false` に設定（`ビジネス` も 12-26 に停止）。
    セキュリティは独立させず、テック・ロボの中で重大なものだけ（原則1日0〜1件。本人の指定 12-26）。
    `display_genres` / `resolve_enabled_genres` が既存購読者の設定を自動で3本柱へ解決し、`_recent_titles` も移行期の吸収元見出しを合流させる。
    AI の `openrouter_models` / `hf_models` / マイナー `x_queries` は停止し、`news_max` を 40 に戻した。マーケットは日本株材料（業績修正・自社株買い・TOB・NHK/Yahoo経済・Google ニュース先頭8語）を厚くした。
  - 再掲防止: 直近3日の配信見出しを raw の `recent_titles` で渡し、新事実のある続報だけ採る（「〜続く」は禁止）。
  - 競合(11-20 追加・現状維持): 本人が関わる AIx ONE の競合の動き。探す語・競合名・事業の説明は公開しないので、非公開リポ xnewsbot-cloud の
    `private/`(genres.toml=公開側の同じ key に足す設定、aixone.md=説明と競合一覧)に置き、Actions が `XNEWS_PRIVATE_DIR` で読む。
    新着だけ出す(直近60日に配信した URL・見出しと同じ話は除く、`dedupe_days`)。0件の日は1通目に「競合 新しい動きなし」の1行(`empty_note`)、
    月曜は配列の先頭に組織ごとの「今週の競合まとめ」(`weekly_recap`、raw の `recaps`)。`private = true` のジャンルは公開フィード・
    配信前レビューの除外/統合・今日の要点から外れる。競合一覧の正本は ~/Project/aix-one/docs/competitor-research/。
  - スタートアップ(表示名「スタートアップ・造船」、2026-12-26 追加): 資金調達・上場・買収などの未上場企業の動きと、造船業(AI・ロボット導入を最優先)。
    1日4〜6件(うち造船1〜2件)で、3本柱の件数(18〜22件)には数えない。「調達額だけの記事は採らない」の例外にしてある。
    直近14日に配信した URL は除く(`dedupe_days`)。投資の勧め・評価は書かない。取得元はニュースだけで成り立つ構成。
  - ヘルスケア(key=`健康`、2026-12-26 配信開始): 医療 AI・ヘルステック・新薬・医療機器・制度変更。1日2〜4件で3本柱の外。健康法・商品紹介・医療の事件は採らない。
  - ミームは 2026-12-28 に廃止(本人「もう要らない、消して」)。調査のコードも消した。genres.toml には過去記事の表示用に停止中の定義だけ残す。提案しない。
    選定が全滅した日の原文配信には、テック・ロボのセキュリティを出さない。収集は市況・予定をジャンルと並行で取る(順番に取ると600秒の上限を超えうる)。
  - **X の取得元 twitterapi.io は 2026-12-19 で終了**(HTTP 410 service_discontinued)。12-20 の朝から X の投稿は全ジャンル0件、監視アカウントも0件。
    話題性の点数付けと X API の契約はしない(本人の決定 12-26)。`xclient.ENABLED = False` で問い合わせと LINE の X 残高表示を止めてある。
  - 監視アカウント(10-02 追加・現状維持, `xnewsbot/watch.py`、genres.toml の `watch = true`): 管理画面で登録した X アカウントの
    前回配信以降の投稿(RT・他人への返信を除く)を、候補があれば必ず独立の組でキュレーションする。
    取得期間は DB 横の `watch_state.json`。配信日の最初の取り込みだけ前進(同日の今すぐ更新では進めない)。
- LINE の段組み(2026-12-08 B1 刷新、横スクロールは本人が「醜い」と却下): 1通=縦に長い1枚のバブル(28KB まで)。1通目=要点(目次は廃止・残り使用量は警告時のみ)＋
  マーケット(市況・予定・決算予定・決算サプライズ)。マーケットが要点の下に入らない日は独立した2通目になる。
  以降=原則1ジャンル1通（新聞風にすっきり: 先頭に左寄せの色文字ジャンル名＋極細の横線1本。灰色札・「注目／その他の見出し」小見出し・20px四角バッジ・一覧の「評価する」と「›」は廃止）。
  重要(`big`)=太字／通常(`small`)=細字の2段のみで、**`big` が0件のジャンルを強制的に `big` に上げない**。
  通数が足りない日だけ隣のジャンルを1通にまとめ、それでも入らない分は通常記事を末尾から削って「ほか N 件は省略」。
  ジャンルのニュースは要約を出さず見出し(幅36以内・maxLines 2)＋出典行だけで、タップでニュースのページのその記事を開く。1回の push は最大5通のまま。
- **見出しを押すと Web ページが開く**(2027-01-01。それまでは詳細がグループの一番下に届き、読むたびに上へ戻る必要があった。届く LINE の中身は今までどおり=本人の指定):
  `xnewsbot/page.py`＋`templates/page.html`・`page.js` が購読者ごとの HTML を作り kv(`page:<日付>:<枠>:<購読者id>`)に置く。Worker(`cloud/worker/src/page.ts`)は署名を確かめて返すだけで、見た目を持たない。
  押した記事が開いた状態で出て、ほかの記事・市況・予定・決算もそのまま読める。トークには何も送らない。決算サプライズは上昇=緑・下落=赤、市況は上=赤・下=青。
  ページを作れない日だけ、従来どおりトークで詳細を返す(配信は止めない)。URL は LINE_CHANNEL_SECRET の署名つき(競合が入る人がいるので番号だけで開けない)。**ページの URL をログに出さない**。
- **Worker を変えた時は Worker を先にデプロイしてから master に入れる**(逆だと、届いた LINE からページが開けない)。
- **今日のTips**(12-28 追加・12-29 に Codex へ拡張, `xnewsbot/feature_tip.py`・`ops/feature_tip_prompt.md`・`config/claude_features.toml`・`config/codex_features.toml`、genres.toml の `tip = true`):
  Claude か Codex の機能を毎日1つ、使い方と「知っておくべき重要度」(1〜10)つきで配信の最後に載せる。見出しは「今日のClaude Tips」「今日のCodex Tips」。全員に出る(選択肢には出さない)。
  公式の更新履歴(Claude は RSS、Codex は learn.chatgpt.com のページ→取れなければ GitHub の公開履歴)に使える新機能があればそれ、無ければ一覧75件から未紹介→紹介日の古い順(1週間以内の再掲なし)。
  Claude の新機能はほぼ毎日出るので、Claude が2日続いたら次は必ず Codex にする(`codex_turn`)。1日1個のまま増やさない(本人の選択)。
  `ops/deliver.sh` が収集の後に裏で作り(Claude sonnet、最大960秒)、`ingest --tip` で入れる。作れない日は一覧の説明だけの短い紹介になり、ニュースは止めない。
  記録は DB 横の `feature_tips.json`(クラウドは kv)。同じ push に入るので通数は増えない。
- **Claude・ChatGPT 公式**(2027-01-02 追加, key=`公式`・常時ジャンル・`official = true`, `xnewsbot/official.py`・`ops/official_prompt.md`): Anthropic と OpenAI が公式に新しく出した物を、**選ばずに全部**載せる
  (本人「全て把握しておきたい」「新しく出たものだけでいい」)。更新履歴(Claude・Claude Code・Claude API・ChatGPT・Codex)、記事・研究、サイトに増えたページ。キュレーションとレビューを通さず、今日の要点にも入れず、LINE の通数が足りない日も削らない。
  サイトは全ページ一覧(sitemap)と「前に見た URL」の差で新着を出す(記録は DB 横の `official_state.json`、クラウドは kv `official_state`)。取れなかった取得元は欄の最後に名前を出し、次に取れた日に載せる。
  `ops/deliver.sh` が収集の後に裏で作り(Claude sonnet、最大960秒)、`ingest --official` で入れる。日本語にできなかった物は公式の題のまま載せる。Claude Code の変更点は CHANGELOG.md から読む(公式 RSS は長い版で省かれる)。
- **オープンモデル**(12-29 追加, key=`オープンモデル`・常時ジャンル): 重みが公開された AI モデルを大小・有名無名を問わず1日5〜10件(3本柱の外)。本人「どんなものでもいいから、いろんなモデルの情報を知りたい」。
  12-08 に止めた `hf_models`(`xnewsbot/trends.py`)をこの欄だけで再開(実用AI には入れない)。66組織の新着＋急上昇。大きさ・ライセンス・日本語対応・元のモデルも渡す。
  他の組織のモデルの改造版は候補の6件まで(`HF_REMIX_MAX`)。初出の記録が3日以上古い時は記録なしと同じに扱う(`HF_SEEN_STALE_D`。止めていた間の分が一斉に新着になるのを防ぐ)。
- AI解説(10-02): ニュースのページのボタンから、ヘッドレス `claude --model sonnet`(WebSearch)で記事ごとに作る
  (`xnewsbot/explain.py`、`ops/explain_prompt.md`)。できあがりはページに出す(通数0)。過去に届いた LINE のボタンから作った時だけ、押したトークへ push(1通×人数)。
- **公開フィード**（11-05 追加, `scripts/publish_feed.py`）: 朝の配信後に全ジャンルを静的ファイルに書き出し、公開リポ
  `Tomato-1101/xnews-feed`（GitHub Pages）へ push するだけ。**公開先からは絶対に何も読まない**（本人の条件。pull/fetch を足さない）。
  投稿本文は載せない・原文代替の日は公開しない。止めるには `XNEWS_PUBLISH=0`。
- raw が 300KB 以上なら `pipeline.py split` でジャンルを2組（`CURATE_GROUPS`）に分け、claude を並列実行して `merge` する
  （489KB を1セッションで読むと文脈があふれた）。組をまたぐ同じ出来事は1件にまとめられないので、重なりやすいジャンルは同じ組に入れる。
- **配信前の Codex レビュー**（10-30 追加, `scripts/review_digest.py`・`ops/review_prompt.md`）: キュレーション(または代替経路)の後、
  ingest の前に Codex(`gpt-6.1-sol`・high・read-only・ツール無し)が全ジャンル横断で「除外・統合」を出し、curated を書き換える。
  組をまたぐ重複もここで消える。失敗・タイムアウト(900秒)・60%超の削除提案は未レビューのまま配信(fail-open)。
  結果はログに「Codex レビュー: N→M件」、明細は `~/Library/Logs/xnewsbot-review/<日付>_<slot>.json`。止めるには `XNEWS_REVIEW=0`。
- ニュースの評価(興味あり/なし)は 2027-01-01 に廃止(本人「いらない」)。表 `newsfeedback` だけ残す。過去に届いたボタンは押しても何も起きない。提案しない。
- **配信は 1日1回・朝08:00 のみ**（2026-06-24 にコスト節約で夜21:00 スロットを停止）。夜スロットのコード/UIトグル
  (evening_enabled) は残してあり、`-deliver` plist の StartCalendarInterval に 20:45 dict を戻せば再開できる。
- 配信時刻を変えるときは **plist の StartCalendarInterval（45分前）と `ops/deliver.sh` の MORNING_HHMM（定刻）の両方**を更新。
- テスト: `.venv/bin/python -m pytest -q`。レイアウト確認は LINE で「テスト」（モック・無料・即時）。
  **「今すぐ配信」は push 課金（無料枠 200通/月）を消費するので乱発しない。**
- LINE 表示の不具合報告（「日本語が出ない」「詳細が出ない」等）を受けたら、推測で直さず
  まず実際の spec 生成結果 / webhook ログ / スクリーンショットで現象を確認してから修正（`root-cause-debug` スキル）。
- twitterapi.io は非決定的（空ページ・タイムアウトあり）。0件=即異常ではないが、
  **タイムアウトでジャンルが空になった場合に既存の有効なダイジェストを空で上書きしない**こと（過去に二次被害あり）。

## 触らないもの

- XAgent / x-research のコード（コードは独立）。twitterapi.io の鍵は `.key` と中央 Keychain `TWITTERAPI_IO_KEY`/`shared`（…3e15）。
  旧 Keychain 項目 `twitterapi_io_key`（残高切れの…d015）は 2026-10-02 に削除済み（xclient の参照は残っているが無害）。
- `.env` / 秘密情報（読まない・出さない・コミットしない）
