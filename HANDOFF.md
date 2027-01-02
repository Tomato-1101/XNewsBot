# 引き継ぎ (XNewsBot)

新セッションの Claude はまずこれを読む。

## Claude・ChatGPT 公式（2027-01-02）
- 目的: 本人依頼「公式から出してる記事とか、ホームページに新しく増えた内容なら全て把握しておきたい」「アンソロピックから出た更新全て…全部入れるように。新しく出たものだけでいいから」。
- 現状: ブランチ `claude/official-news-179889259812928` に実装済み。本番には未反映（master に入れるのは本人の OK の後。Worker の再デプロイは不要）。
- 次: 反映後の最初の朝の Actions のログで「公式:」の行を見る。クラウドから取れるか未確認の取得元は、anthropic.com と claude.com の一覧・support.claude.com・code.claude.com・platform.claude.com・claude.dev・alignment.anthropic.com・transformer-circuits.pub・openai.com/products/release-notes/rss.xml
  （開発環境は claude.dev から後ろに出られない）。「取れなかった取得元」に毎日出る物は、予備の写しを足すか外す。初日は直近3日の日付つきの物だけが出て、残りは見た扱いになる。

## 今日のTips・オープンモデル（12-29 更新）
- 目的: 本人依頼。Claude と Codex の機能を毎日1つ、詳しい使い方と重要度つきで紹介する。オープンモデル(重みが公開された AI モデル)を大小・有名無名を問わず毎日載せる。
- 現状: 「今日のClaude機能」は PR #1 で 12-29 に master へ反映。Codex への拡張とオープンモデル欄は別の PR(本番に入れるのは本人の OK の後)。Worker の再デプロイは不要。
- 次: 初回の朝の Actions のログで、「Tips:」の行(種類・重要度)、「更新履歴を取れません」「更新履歴を読めず」「Hugging Face …取得に失敗」の有無、オープンモデルの件数、raw の大きさ(AI の組が 300KB を超えないか)、所要時間を見る。

## ジャンルの追加と停止（12-28 更新）
- 目的: グループの要望（投資対象の企業・造船）と本人の決定（ヘルスケアを入れる／ミームは 12-28 に廃止／ビジネスは外す／セキュリティは重大なものだけ／株の基礎は足さない）。
- 済: `スタートアップ`（スタートアップ・造船、1日4〜6件）、`健康`（表示名 ヘルスケア、1日2〜4件）、`ビジネス` の停止、`ミーム` の廃止、
  テック・ロボのセキュリティを原則0〜1件に。X の取得元 twitterapi.io は 12-19 に終了したので問い合わせを止めた（`xclient.ENABLED=False`。X API は契約しないと本人が決定）。
- 次: なし（ヘルスケアの件数・中身に注文が出たら直す）。

## 選び方(A2: 3本柱)と見た目(B1: 新聞風にすっきり)への刷新（12-08 更新）
- 目的: 持ち主の選択（選び方=A2「3本柱: マーケット／実用AI／テック・ロボ」、出力の形=B1「新聞風にすっきり」）。毎朝40〜50件超のノイズ・AIカタログ化・日本株不足・視覚ノイズを全面見直し（詳細は `.neon/reeval.md`）。
- 決定・済:
  - **ジャンルの持ち方**: D1 の既存データ・購読者設定・非公開の「競合」・評価履歴を壊さないよう、既存代表3キー（`株`/`AI`/`テクノロジー`）を3本柱の内部キーとし、`label` を `マーケット`／`実用AI`／`テック・ロボ` へ変更（並び順も `株 → AI → テクノロジー → 競合 → 監視アカウント`）。`暗号資産`（`merged_into="株"`）・`ロボティクス`（`merged_into="テクノロジー"`） は `config/genres.toml` で `enabled = false` に停止。`競合` と `監視アカウント` は現状維持。
  - **収集・絞り込み**: マーケットに日本株材料語（上方修正・自社株買い・TOB 等）・NHK経済・Yahoo経済・CoinPost/CoinDesk(`filter=true`)を統合し、`GN_QUERY_TERMS=8`・`GN_JA_MAX=12` に拡張。実用AIから `openrouter_models`/`hf_models`/マイナー `x_queries`・研究/リーク系フィードを外し `news_max=40`・`min_faves=200` に戻した。`CURATE_GROUPS=[["AI","競合"],["株","テクノロジー"]]`。
  - **キュレーション・レビュー**: `ops/curate_prompt.md`・`ops/review_prompt.md` を A2（3本柱合計18〜22件目安・同テーマ1本化・「〜続く」禁止・中身ベース分類・X単一ソース注記・古い score 50 要約記述の削除）へ全面改訂。
  - **LINE 出力(B1)**: `xnewsbot/line_client.py` と `cloud/worker/src/` の両方を更新。灰色札・20pxバッジ・「注目／その他の見出し」小見出し・一覧の「評価する」と「›」・毎朝の「残り使用量」（警告時のみ表示へ）を廃止し、ジャンル先頭の色文字見出し＋細線、重要(`big`)=太字／通常(`small`)=細字の2段（`maxLines=2`）。`big` 0件ジャンルの強制昇格も廃止。評価（興味あり／なし）は 2027-01-01 に廃止。
- 現状: c330ccd で master に push 済み（明朝 07:25 の配信から新しい選び方・見た目）。レビュー9点の修正込み。Worker（LINE の受け口）も 12-08 に本人がデプロイ済み（版 281b1a89）。
- 12-08 16:04 に本人の指示でグループへ試し送信（Actions run 48006710420・evening 枠・5通）。3本柱 16件＋競合3件（レビューで 22→19件）。
- 12-08 夕方、Neon に試し送信の19件を見せ、選び方とフィルターを読むだけで見直させた（`.neon/review_1208.md`。`.neon/` は git 対象外）。主な指摘: テック・ロボ5件中4件がセキュリティでロボ0件／実用AI 4件でツール変更は2件／日本株の個別材料0件。原因（コードで確認済み）: Google ニュース検索は先頭8語だけ（`GN_QUERY_TERMS=8`。株の TOB・下方修正、AI の Codex・Copilot が漏れる）、X 公式は1ジャンル20件の取り合い（`OFFICIAL_MAX_TWEETS=20`）、curate/review の指示に「安全は残す」はあるがセキュリティ件数の上限が無い。本人が「推奨で直させて」で7案を全部採用（セキュリティはテック・ロボ内で1日最大2件、日本株は大型・主要テーマ株の個別材料を1日2〜3件、上場テックの大型 M&A は株へ、実用AIは仕様・料金・規制の変更を伴わない事件報道を採らない。X のクレジットが少し増えるのは了承済み）。
- 12-09 e7696ea で master に push（Neon が実装、Fable のレビュー9点も Neon が修正）。中身: 株に個別材料の Google ニュース追加検索（`gn_queries_ja`）、テックのセキュリティ語は別検索 max=4 に分離、ロボ系 RSS 3本は `hours=48`＋直近2日の配信済み URL で除外、X 公式は3本柱だけ8垢ごとに分割・40件・1アカウント3件（競合・監視アカウントは旧挙動のまま）、配信前レビューに `public_counts` と下限ブレーキ、収集ログに取得元別件数、配信ログに外した記事の見出しと理由。X は3本柱で最大 18→25 ページ（1.39倍）。Worker は genres.toml の key/label/enabled しか読まないので再デプロイ不要。
- 次にやること: 明朝の配信で、件数（18〜22件）・テック・ロボのセキュリティ件数（2件以下）とロボ記事・株の個別材料の有無・X の使用ページ数を、Actions のログ（「取得元:」の行と除外理由）と D1 で確かめ、Neon に微調整させる。

## ジャンル入れ替え: 話題・論文を廃止、ロボティクス・競合を追加（11-20 19:15 更新）
- 目的: 本人依頼。競合は AIx ONE（本人が関わる事業）に少しでも関わる動きを全部、ただし同じ話は二度出さない。
- 済: 公開リポ master a6fef2a・非公開リポ xnewsbot-cloud 818b9c8（private/aixone.md・private/genres.toml・deliver.yml に XNEWS_PRIVATE_DIR）。
  D1 のグループの enabled_genres を AI/株/暗号資産/テクノロジー/ロボティクス/競合/監視アカウント に更新。Worker 再デプロイ済み。pytest 647・vitest 199。
- 19:15 に新2ジャンルだけをグループへ試し送信（購読を一時的に2つにして mode=user、済んだら7つに戻した）。非公開設定の読み込み・収集(ロボ47/競合40→8/6件)・push 3通まで動いた。
- 見出しは本人「1行は短すぎ」で幅36・2行まで(maxLines 2)に戻した(ce041a8)。11-21 朝から効く。
- 未確認: 月曜(11-23)に「今週の競合まとめ」が出るか。
- 11-20 修正: クラウドの IP は株探(WAF の CAPTCHA)・IRBANK(403)に弾かれ、日本の注目決算とサプライズが空だった → 本人の判断で、その2つだけ Mac の launchd `com.tomato.xnewsbot-jp`(07:00)で取って D1 kv `jp_schedule` に置き、クラウドが当日分を使う(645187a)。11-20 22:29 に初回実行 exit 0・D1 書き込み確認済み(金曜夜なので0件)。次の営業日(11-23 は勤労感謝の日なので 11-24 火曜)の朝ログで「Mac で取得した分を使用」と件数を見る。
- 11-20 修正: クラウドは毎回最新の部品を入れるため sqlmodel 0.0.50 が入り、tz 無しの日時を拒んで評価の読み込みと AI 解説の保存が落ちていた → requirements.txt で sqlmodel==0.0.38・SQLAlchemy==2.0.50 に固定(d5e4104)。最新版の venv では 49 件のテストが落ち、固定後は 647 件が通る。評価は Mac 時代から 0 件(まだ誰も押していない)。
- 次にやること: 11-21 朝のログで「競合: 配信済み(直近60日)の候補を N 件除外」「競合: context_file を読めず」が出ていないかを見る。競合の語が少なく拾えないなら private/genres.toml に足す。

## 縦の長さを詰める・ジャンル帯廃止（11-20 15:00 更新）
- 目的: 本人「スクロールが大変、縦に長すぎる」。横並びにせず件数も減らさずに短くする。
- 決定: 見出しを幅20以内(1行)に短く要約(出典行は残す)／行間を詰める／ジャンルの色帯ヘッダーをやめ、
  各ジャンルの一番上の1件の左にだけ小さな印。本人「それで確定」。ブランチ claude/news-layout-redesign-6057fc。
- 済: 3cf3c0e で master 反映。11-20 15:00 にクラウドへ切り替え(Mac の launchd 5本停止→D1 を本番 DB で入れ直し→
  xnewsbot-cloud にワークフロー→render-mock 成功→LINE Webhook を Worker へ。旧 URL は ngrok の silicon-shack-copilot)。
- 次: 11-21 07:25 の Cron→Actions の初回本番配信を確認(ログは xnewsbot-cloud の Actions)。管理画面のクラウド化は後回し。
- 別件(未調査): 11-19 朝は collect 全滅(07:57)で未配信、21:09 の recover で配信された。

## 縦スクロール化・採用基準・決算予定の拡充（11-11 更新）
- 目的: 本人依頼「横スクロールは醜いので縦に」「数字だけの記事・訴訟の途中経過は要らない」「決算予定をもっと多く（場中は全部、引け後は注目だけ、説明会も）」。
- 済: 1通=縦1枚のバブル(8590aae)／curate_prompt と review_prompt の「採らない」に数字だけ・訴訟途中を追加(25fc842)／
  決算予定=IRBANK 全社を場中・引け後で条件分け＋Yahoo 売買代金＋説明会(Google ニュース)／Nasdaq を curl 取得に(今朝 403 で米国が空だった)。
- 実データ: 11/12 は場中109・引け後3・米国4。重い日はマーケット(〜26KB)が独立した2通目になりジャンルの通が1つ減る。LINE 検証 API は 5通 OK。
- 次: 11-12 朝の deliver ログで「決算予定」件数・Nasdaq 成功・所要時間を確認。Yahoo 売買代金は朝の値が前営業日の確定値かも見る。

## 他の AI 向けの公開フィード（11-05 23:40 更新）
- 目的: 他の人のパソコンの AI が、毎朝のニュース（全ジャンル）を決まった URL から自動で読めるようにする。
- 現状: 公開リポ `Tomato-1101/xnews-feed`（GitHub Pages）。`https://tomato-1101.github.io/xnews-feed/` の latest.md / latest.json / feed.xml / llms.txt。11-05 分を公開済み。
  `ops/deliver.sh` の配信成功後（朝スロットだけ）と recover の配信済み時に `scripts/publish_feed.py` が書き出して push する。
  ローカルの公開用リポジトリは `~/Library/Application Support/XNewsBot/public-feed`、状態は同じフォルダの親の `publish_state.json`、鍵は `~/.ssh/xnews_feed_deploy`（このリポにだけ書けるデプロイキー）。
- 本人の絶対条件: Mac は公開先から何も読まない（pull/fetch 禁止、git 設定・hook を隔離、push.negotiate=false）。投稿本文は載せない。原文代替の日は公開しない。
- 止めるには `XNEWS_PUBLISH=0`。失敗はログの「公開フィードの更新に失敗」だけ（LINE には通知しない）。
- 次: 本人が他の AI で読めるか試す。

## ニュースの絞り込み・Codex レビュー・論文ジャンル（11-02 更新）
- 目的: 「多すぎる・要らないニュースが混じる」の解消（評価ボタンは 2027-01-01 に廃止）。11-01 に alphaXiv 論文ジャンルを追加。
- 現状: 採用基準の厳格化＋配信前の Codex レビューは稼働中。論文ジャンル・alphaXiv MCP 登録済み（MCP は OAuth 未ログイン）。
  11-02 朝はバッテリー駆動のスリープ中(DarkWake)で DNS 全滅→株だけ6件で 10:35 配信、論文は取得失敗。配信済み扱いで recover も動かず。
  10-24〜11-01 の Codex 切替: 分割時に候補0件の監視アカウントがどの組にも入らず検証で落ちていた(5日)。40b57ba で空補完＋切替理由をログ出力。
  10-28/29 は Claude 週間上限、10-24/10-30(監視ありの3組の日)は理由不明(当時ログに残らず。次回からログに出る)。
- 次にやること: 11-03 朝のログで「キュレーション経路=claude」と論文5本を確認。Codex に切り替わったら「切替理由:」行を読む。
  未対応の案: 収集がネット障害でほぼ全滅したら配信せず recover に回す／pmset で 07:10 に起こす(sudo は本人)。

## 配信停止の復旧・3段階の代替経路（2026-10-22）
- 10/20〜22朝はClaudeの週間利用上限で収集後に停止。10/21 21時はDNS障害で収集・最終通知とも失敗。
- `ops/deliver.sh` はClaude失敗/未ログイン→`scripts/curate_fallback.py` のCodex→日本語ニュース記事原文の順に切替。Codexはユーザー設定なし・専用一時cwd・read-only・shell/code/apps/agent/Web無効、rawはstdin。JSONを検証してから取り込む。
- 原文経路は日本語記事の見出し・概要・出典リンクのみ（X・英語記事の要約はしない）。監視投稿の取得済み範囲を進めず翌回に残す。
- 配信失敗または代替経路利用時は本人へ理由を1メッセージ通知。`DeliveryAlert`とLINE retry keyで1日1通に制限。DNS/LINE自体が不通なら通知も失敗しうるが、次のリカバリで再試行。`push --due`/`alert`は失敗を非0で返し、失敗時にdeliver doneを出さない。
- 今日分は今朝のrawからCodexで162件を作成し、LINE形式検証後5メッセージ送信、`pending --slot morning`がexit64（全員配信済み）。理由通知も本人へ1通送信済み。バックアップ `backups/xnewsbot_20261022_before_recovery_094610.db`。
- launchd登録は有効（07:15起動→08:00、リカバリ12:30/17:00/21:00）。スクリプト変更は次回起動から反映。今後の定刻実行は当日のログで確認する。

## 注目決算・決算サプライズ・段組みのジャンル単位化（10-02 11:40 更新・コミット済み 91de1e6）
- 目的: 本人依頼「決算は注目だけ」「サプライズを出す」「ジャンル分けが見にくい（LINE PC を見て設計）」「特大は話題に統合」。
- 済: 株探★の注目決算／PTS・時間外のサプライズ／1通目=要点＋マーケット、2通目以降=原則1ジャンル1通／特大を廃止し話題へ統合／CURATE_GROUPS=[AI,株,暗号資産][テクノロジー,話題]。
- レビュー（Codex は skill 起動不可のため Opus 代行）の中リスク2件と低4件は修正済み。採らなかったもの: 同日再取得で代用銘柄が残る件／移行初日の特大→話題の再掲（どちらも稀）。
- 確認: pytest 488。本人 1:1 へ新レイアウトの見本を1通 push 済み（今朝の実データ5通）。LINE PC での見た目確認は全画面操作の承認待ちで未完。
- 次: 見本を LINE PC で確認／10-03 07:15 の本番で 5通以内・所要時間・サプライズ表示を deliver ログで確認。

## 配信の全面見直し（10-01 19:10 更新）
- 目的: 本人依頼「ジャンル・取得方法・まとめ方・形式を全部見直し、見やすく・質を高く」。中身は好評なので量は削らない。計画は `~/.claude/plans/lucky-riding-umbrella.md`。
- 現状: 実装・試走・Codex レビュー済み。取得(X 3クエリ+直取りRSS+Google ニュース日英+記事本文+市況)/ まとめ方(curate_prompt 書き直し・直近3日の見出しで再掲除外)/ 表示(要点バブル+ジャンル別カルーセル)/ RPA 廃止。
- 試走(10/01 データ): キュレーション 478s・48件(旧34件。テクノロジー 4→20)・再掲0。plist は 07:15 起動に変更済み(登録済み)。本人 1:1 へプレビュー1回 push 済み。
- 未解決: TOPIX は Yahoo で取れず未掲載。`collect_newsfeeds_per_genre` は未使用。(キー#0 は 10-02 に削除、README は 10-02 に更新済み)
- 次にやること: 10/02 07:15 の初回本番を `~/Library/Logs/xnewsbot-deliver.log` で確認(キュレーション時間・件数・push 成功・通数3)。

## 追加改善: 要約常時表示・今日の予定・仮想通貨・話題・残量表示（10-02 03:00 更新・コミット済み）
- 目的: 本人追加依頼。小ニュースも要約を常時表示／AI はマイナーも／今日の経済予定／指標は「予想比＋資産別の矢印(一般に)」／新ジャンル 仮想通貨(key 暗号資産)・話題／毎回の配信に X クレジットと LINE 残り通数。計画 `~/.claude/plans/lucky-riding-umbrella.md`。
- 済: 上記すべて実装・コミット。raw 300KB 以上は2組(特大/AI/株・暗号資産/テクノロジー/話題)に分けて claude 並列→merge(試走5: 940s・153件・圧縮なし・全件が4メッセージに収まる)。Codex レビュー2回分の指摘は全て修正(LINE 残量 API タイムアウト／merge 型検証＋ingest 1トランザクション／上限解除後は成功パートを残し失敗パートだけ再実行／予定はマージ保存)。pytest 308。
- 本番 DB: 購読者1 の enabled_genres に 暗号資産・話題 を追加済み(バックアップ `backups/xnewsbot_20261002_before_genres.db`)。本人 1:1 へプレビュー1通 push 済み。
- 鍵: 旧 Keychain `twitterapi_io_key`(残高切れ …d015)削除、中央 `TWITTERAPI_IO_KEY`/shared を …3e15 に差し替え(XAgent も同じ鍵を読む)。残 約305万クレジット≒1日1万で約300日。
- 仮想通貨の公式アカウント: TheBlock__→TheBlockCo に修正、CoinDeskJapan・neweconomy_jp は実在せず削除。
- xclient.py の tau_log 差分と AGENTS.md は他セッションの作業なので未コミットのまま残している。
- 表示(10-02 e2f55d5): 1通目=要点＋「残り使用量」(X/LINE、取得失敗でも行を出す)、2通目=主なニュース(1ジャンル1枚・big、big0件は最上位1件を昇格)、3〜5通目=ほかのニュース(同じジャンル順)。試走で5通・153件・省略0。ほかが数十件増えると「省略」が出うる。
- 次: 10/02 07:15 の本番を `~/Library/Logs/xnewsbot-deliver.log` で確認(分割並列・所要時間・push 成功・残量行・通数3)。

## Web 刷新・AI解説・段組み・監視アカウント（10-02 04:20 更新・コミット/push 済み）
- 済: 管理画面をニュースサイト風に／記事ごとの「AI解説」(LINE 詳細のクイックリプライ＋Web。sonnet・WebSearch・800字程度)／AI の話題の新モデル取得元。
- 段組み(9e85acb): 要点→主なニュース→注目(score≥50・要約付き・1枚5件)→その他の見出し(1枚8件)→溢れたら続き1通。試走データで5通・153件・LINE validate OK。
- 監視アカウント(c438d33): 管理画面で X アカウント登録→前回配信以降の投稿(RT・他人への返信を除く、1アカウント100件まで)を独立の組でキュレーション。状態は `watch_state.json`(配信日の最初の取り込みだけ前進)。
- 本番 DB: 購読者1 に「監視アカウント」追加、@ClaudeDevs 登録済み(バックアップ `backups/xnewsbot-20261002-0410-before-watch.db`)。webhook(18010)/admin(8011) 再起動済み。
- 残課題(レビュー低): 状態がアカウント単位でない(1件失敗で全体が再取得)／監視と AI ジャンルで同じ発表が二重に出うる／テスト返信は合計5通ちょうど。
- 次: 10/02 07:15 の本番で「監視アカウント」の件数と 5通以内を deliver ログで確認。

## 目的
X(Twitter)発のニュースを **Claude Code(サブスク)** でキュレーションし **LINE Bot** で配信する。
大ニュースは要約付きで即配信、そのほかは見出しのみ→タップで詳細。**1日1回(朝08:00)**配信
(2026-06-24 にコスト節約で夜21:00 を停止。夜のコード/UIは残置し再開可)。
ジャンルと朝/夜の時刻は Bot 対話で設定/変更。詳細は README.md。

## 決定事項
- 稼働: **ローカル Mac 常駐(launchd 3点) + トンネル(ngrok 固定ドメイン)**。
  - `com.tomato.xnewsbot`(uvicorn:8010 webhook専任) / `com.tomato.xnewsbot-ngrok`(固定ドメイン→:8010, `--log=stdout`必須) /
    `com.tomato.xnewsbot-deliver`(配信時刻の45分前=07:15 起動 → 定刻08:00 着。2026-10-01 に15分前から変更)。全て RunAtLoad+KeepAlive=ログイン時自動起動・自動再起動。
- 加工: **Claude Code が定期実行でキュレーション(Anthropic API キーは使わない=従量課金なし)**。
- 配信: **1日1回・朝(既定 08:00)の1スロット**。直近24hの最新を収集してキュレーション。
  収集+キュレーション(ヘッドレスClaude)に約17分(2026-10-01 の新構成の試走)かかるため**45分前(07:15)に起動して先に収集・キュレーションし、deliver.sh が定刻まで待ってから送信**(=最新かつ届く時刻を揃える)。定刻に間に合わなくても終わり次第すぐ送る(諦めて打ち切らない)。
  - 2026-06-24: 唯一の従量課金API(twitterapi.io)・Claude実行・LINE push を約半減させるため夜21:00 スロットを停止し1日1回化。夜は `-deliver` plist の StartCalendarInterval に 20:45 dict を戻し bootout→bootstrap で再開できる(evening_enabled/onboardingの夜時刻設定はコードに残置)。
  - 2026-07-02: 質優先(コスト度外視)へ方針転換。**定時ダイジェストの候補を X + 無料ニュース(Google ニュースRSS)のマージに拡張**(`xnewsbot/newsfeeds.py`, `collect_use_newsfeeds`, 1ジャンル+`collect_newsfeeds_per_genre`件)。lang="any"ジャンルは英語ロケールも収集。ニュース候補は `source:"news"`/エンゲージ0でキュレーションが信頼扱い(`ops/curate_prompt.md`)。X が空でもニュースで配信継続。※候補増でキュレーション時間が延びうる→初回の実配信で720s以内に収まるか要観察(超えるなら `collect_newsfeeds_per_genre` を下げる)。
- 速報リアルタイム配信(2026-07-02 新設): **`scripts/monitor_breaking.py` を `com.tomato.xnewsbot-breaking`(15分毎)が実行**。定時ダイジェストとは独立した「速報だけ」の常時チャンネル。
  - 無料のみ(Google ニュースRSS 主力 + GDELT best-effort。GDELTは5秒/回制限で不安定なので失敗は空で握る)。twitterapi.io は使わない。
  - 検出(積極度=`breaking_level`, 既定 medium): 監視は選択ジャンル(特大の汎用語は除外)、直近`breaking_lookback_min`分に公開・見出しに速報/注目マーカー・トピック整合、を満たすものだけ。
  - 配信先=「今のグループ」= DB `subscriber.push_to` のグループ(C…。既にbot参加済み)。`breaking_group_id` で上書き可。
  - 乱造防止3重: 重複排除(SQLite `breaking_sent`)＋日次上限(`breaking_max_per_day`, 既定5=LINE無料枠200通/月を守る)＋鮮度窓。
  - **実グループへ送るため初回稼働はユーザーの明示 GO を得てから bootstrap する**。送信しない確認は `--dry-run`。
  - 2026-07-02: 稼働初日に5件送信して「頻度が高すぎる」と指摘(マーカー語だけでは個別銘柄レーティング・委員会日程等を弾けなかった)→ **LLM判定層を追加**。
    ヒューリスティック通過分をヘッドレス Claude(`claude --model claude-opus-4-8` + `ops/breaking_judge_prompt.md`、実誤送信例で較正)が最終判定し、
    重大(major)のみ送信。失敗は fail-closed(送らない・次サイクルで再挑戦)。見送りは `breaking_rejected` テーブルに記録し再判定・再送しない。
    トグル `breaking_judge_enabled`(既定ON)。テストは `tests/test_breaking_judge.py`(claudeはモック)。
- ジャンル: **特大(常時) / AI / 株 / テクノロジー**(`config/genres.toml` で編集)。2026-10-01 に RPA を廃止(過去記事は履歴として残す)。
  各ジャンルは海外・国際キーワードも併記し日本だけでなく世界の話題も拾う(lang:jaは維持)。
  - 2026-08-10: 読者の関心変更で **政治 / 経済 / 世界情勢 を廃止**(政治・戦争・国際情勢は不要、AI・テック・株・RPA 中心へ)。
    金融政策・為替は「株」が吸収。AI は最重要ジャンルとして small も厚めに出す(`ops/curate_prompt.md` の読者関心を参照)。
- 表示(2026-10-01 刷新): **1通目=要点バブル**(件数・今日の要点 最大5本・前日の市況)、**2通目=ジャンル別カルーセル**(特大→AI→株→テクノロジー。big は要約+出典名・時刻+［詳細］［元記事］、small は見出し行でタップで詳細)。
  並びは big 先・score 降順(取り込み時に確定)。bubble 28000B・carousel 48000B を超えると分割/差し替え、不正 URI はエンコードか除外(1件で push 全体が 400 になるため)。以下は旧表示の記録。
- 旧表示: **大ニュースはジャンル順(特大→各ジャンル)に全件表示**(1ジャンルが多くても他を押し出さない/各ジャンル最低1件/無いジャンルは出さない)、**小ニュースは見出し行を全件表示**(タップで詳細。旧「ほかN件」隠れバグ解消)。1バブル~7KB超で次メッセージへ自動分割(`digest_specs`/`_pack_bubbles`、件数は削らない)。選択肢に**「キャンセル」**追加。
  通数: LINE無料枠200通/月は **push のみ計上**(reply対話=オンボ/メニュー/テストは無料無制限)。配信は内容が多い時のみ複数通。テスト用途は通数を食う「今すぐ」でなく無料の「テスト」(モック)を使う。
  「今すぐ配信」はボタンに加え**「今すぐ」「最新」等のテキスト送信でも起動**(その瞬間の最新を収集→送信)。
  **明示コマンド(今すぐ/テスト/メニュー/ヘルプ)は1:1でもグループでも応答**する(グループの雑談には無反応=荒らさない。`onboarding._try_command`)。
- レイアウト確認: **「テスト」「サンプル」「モック」等を送ると、収集せず DB の架空サンプル(`xnewsbot/mockdata.py`、センチネル日付2000-01-01)を現行レイアウトで即返す**(冒頭に架空警告)。API も時間も使わずレイアウト調整を回せる。手動投入は `scripts/seed_mock.py`(未投入なら自動投入)。
- 対応は **LINE のみ**、ニュース源は **X のみ**。XAgent / x-research のコードは触らない。

## 2部構成（READMEの「アーキテクチャ」も参照）
1. **常駐サーバ**(`com.tomato.xnewsbot`, FastAPI:8010): **LINE Webhook 受信専任**(オンボーディング/設定変更/
   詳細タップ/今すぐ配信)。定刻配信の tick は既定で無効(`scheduler_enabled=False`)。
2. **リアルタイム配信ジョブ**(`ops/deliver.sh` を launchd `com.tomato.xnewsbot-deliver` が 配信時刻の45分前=07:15 に起動):
   先に `pipeline.py collect`(--due) → **Claude Code がキュレーション** → `pipeline.py ingest` を済ませ、
   `deliver.sh` の `wait_until` で**定刻(08:00)まで待ってから** `pipeline.py push --due`(=その時刻までの最新を、届く時刻を揃えて配信/古いDBを送らない)。
   配信時刻を変えたら **plist の StartCalendarInterval(15分前) と deliver.sh の MORNING_HHMM(定刻) の両方**を更新する。
   「今すぐ配信」は常駐サーバが `deliver.sh --user` を別プロセス起動して同様にリアルタイム配信する。
   **役割分担(分業)**: 収集と送信はプログラム、記事選別・見出し・要約の生成だけヘッドレス Claude(Read/Writeのみ)。
3. **取りこぼし救済**(`ops/deliver.sh --recover` を launchd `com.tomato.xnewsbot-recover` が 12:30/17:00/21:00 に起動,
   2026-08-15 追加): 当日の朝スロットが未配信のときだけ最新を集め直して即送信する(定刻待ちなし・朝スロット固定)。
   最初に `pipeline.py pending --slot morning`(exit 0=未配信 / 64=配信済み)を見るので、成功した日は
   収集も Claude も呼ばずに0.2秒で終わる。失敗時は macOS 通知が出て、当日最終回(21:00)でも失敗した場合だけ
   **LINE に原因つきで1通アラート**が届く(`pipeline.py alert`)。途中回で送らないのは、その後の再試行で
   復旧する見込みがあるため。宛先は本人(`line_user_id`)なので1通。グループ(`push_to`)宛は人数分課金される。
   **追加の経緯**: 2026-08-12/13/15 はヘッドレス Claude が `You've hit your session limit` で落ち、
   8/14 は Mac が停止して起動自体しなかった。結果 8/11 を最後に4日間ダイジェストが届かず、誰も気づかなかった。
   セッション上限は昼過ぎ(実測12:10)にリセットされるため、時間を置いた再試行だけで大半は自動復旧する。

## 実装状況（2026-06-09）
- コア実装・ユニットテスト完了。**29 tests passing**（`.venv/bin/python -m pytest -q`）。
- **X 収集はライブ確認済み**(6ジャンル取得・within_time・viewCount降順)。
- **パイプライン(collect→キュレーション→ingest→assemble→spec生成)をライブ実走で確認済み**
  (朝スロットに AI/RPA/世界 を取り込み、朝/夜スロットが独立、詳細spec生成までOK)。
- twitterapi 鍵は macOS Keychain(`twitterapi_io_key`) にあり、x-research と共有(コードは自己完結)。
- **未実施(本人作業待ち)**:
  - LINE E2E … ngrok 起動 + Webhook URL 設定 + 友だち追加 → オンボーディング/タップ詳細の実機確認。
  - キュレーションの定期実行(cron)の本番スケジュール確定。
  - launchd 常駐化。

## ハマりどころ（先に知る）
- **twitterapi.io は非決定的**: 同じクエリでも空ページを返す。`since_time/until_time`(epoch秒)は
  0件になる。→ `xclient` は `within_time:<N>h` を使い、いいね下限/返信除外/直近性は **クライアント側**で確定的に
  フィルタ、空なら `fetch_with_retry` で再試行する。サーバ演算子(min_faves等)は信用しない。
- **ニッチジャンルは min_faves を下げる**: RPA は高いいねが付きにくく既定200だと0件 → `genres.toml` で `min_faves=10`。
- **AIジャンルは株スパムが混入**しやすい → `genres.toml` の `exclude`(必ず買い/銘柄 等)でサーバ+クライアント両方で除外。
- **SQLModel のフィールド名と型の衝突**: `date: date` は不可 → `GenreDigest.digest_date`。
- **LINE follow イベント**には `follow` オブジェクト(`{"isUnblocked":false}`)が必要。無いと SDK が UnknownEvent にする。
- **配信は別スレッド**: webhook の「今すぐ配信」と tick は別スレッド/別セッション。in-memory SQLite を跨ぐテストは
  StaticPool が必要(tests/test_webhook.py 参照)。
- **メッセージ構築は spec(素のdict)** に集約し、SDK 依存は `line_client.LineMessenger` だけ。テストは spec を検証する。

## データモデル
- `Subscriber`: line_user_id / enabled_genres / pending_genres / **morning_hour,minute / evening_hour,minute /
  morning_enabled / evening_enabled** / tz / onboarding_step("genres"→"morning"→"evening"→"done") /
  is_onboarded / **last_morning_on / last_evening_on** / **push_to**。スロット用アクセサ(slot_time/slot_enabled/last_on/set_*)あり。
  - **push_to**: 配信先の上書き(LINEグループ/ルームID)。`push_target = push_to or line_user_id`。配信は push_target へ。
    設定=対象グループにbotを入れ、グループ内で「このグループに配信」と送る(解除=「個別に配信」)。
    ※ LINE公式アカウント設定で「グループ・複数人トークへの参加を許可」をONにしておくこと。
  - 既存DBへの列追加は `db._migrate` が冪等ALTERで対応(SQLiteはcreate_allで列を足さない)。
- `GenreDigest`: digest_date × **slot("morning"|"evening")** × genre。
- `NewsItem`: genre / importance("big"|"small") / title / summary / source_urls / source_tweets / top_view_count。

## パイプライン(scripts/pipeline.py)
- `collect --due|--user U××××|--genres A,B --slot morning|evening --out raw.json` … Xから収集して raw を書く。
  `--due`/`--user` は **常時ジャンル(特大)を必ず含める**。`--genres` は指定のみ。
- `ingest --raw raw.json --curated curated.json [--slot ...]` … curated を DB に取り込む(slotは raw から自動)。
- `push --due [--slot ...]` … 当該スロットが有効で当日未配信の **全購読者** へ送信し、配信済みに記録(定刻配信)。
- `push --user U×××× [--slot ...]` … 指定ユーザーへ送信(今すぐ配信。配信済みにしない)。
- curated JSON の形: `{"genres": {genre: [{"title","summary","importance","score","source_idxs":[..]}]}}`。
  `source_idxs` は raw の当該ジャンル配列のインデックス。大ニュースはジャンルあたり最大3件。
  **特大ジャンルは必ず1件**(importance=big)を出すよう curate_prompt.md で指示。

## 次にやること（本人/PC操作エージェント。詳細手順は `ops/AGENT_TASKS.md`）
1. **LINE Webhook URL に `/line/callback` を付ける**(現状これが抜けていて 404＝無反応)。`<ngrok公開URL>/line/callback`。
2. 友だち追加 → オンボーディング(ジャンル→朝→夜)。※「特大」は選択肢に出ない常時枠。
3. `com.tomato.xnewsbot-deliver` を launchd インストール(07:45/20:45 起動→定刻着)。`launchctl kickstart -k` で手動配信テスト(定刻を過ぎた時間に実行すれば待ちは入らず即送信)。
4. 小ニュースのタップ→詳細、Botの「今すぐ配信」(その時の最新を収集して送る)を実機確認。
5. ジャンル/キーワード/exclude/min_faves/selectable は `config/genres.toml`(再インストール不要)、
   収集パラメータ(collect_hours 等)は `.env` で運用しながら調整。配信時刻を変えたら deliver plist の Hour/Minute も更新。

## 既知の注意（launchd 実行時）
- ヘッドレス Claude のログインが必要(`claude -p "ok" --allowedTools Read` で確認)。
- 2026-09-30: ヘッドレス Claude はツイート/見出し(外部テキスト)を読むので権限を絞っている(deliver.sh / monitor_breaking.py)。
  `--tools Read,Write --permission-mode dontAsk --setting-sources "" --strict-mcp-config` + 入力の `Read(//abs)`・出力の `Edit(//abs)` だけ許可、`--safe-mode` 付き。緩めない。
  - cwd は実行ごとの空の `mktemp -d`/`tempfile.mkdtemp()`(速報の cands/verdict もその中)。固定パスは先置き・リンク差し替えを許すので使わない。
    `--restricted` は速報判定だけに付与(ファイル系ツールを cwd 内に閉じ込めるため、cwd 外の `/tmp` RAW を読む deliver.sh では allow ルールがあっても拒否される＝実測)。
  - 環境変数・managed 設定は隔離していない(launchd 環境を書き換えられる前提は対象外)。
- collect が twitterapi の認証で落ちる場合は Keychain が launchd 文脈で読めていない →
  `.env` に `TWITTERAPI_IO_KEY=...` を追記し、常駐サーバを `launchctl kickstart -k` で再起動。
- Mac がスリープで配信時刻を逃しても、launchd は起床時に1回だけ遅れて実行(=起床時点の最新を届ける)。
</content>
