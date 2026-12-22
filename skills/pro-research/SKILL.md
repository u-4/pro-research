---
name: pro-research
description: 医学、麻酔、医療機器の調達、技術、科学、製品比較、未知の分野で、複数段階の専門調査や原典の検証、反証を含む比較を求められたときに使います。単一の事実の確認、提供資料の翻訳や校正だけの依頼は対象外です。
metadata:
  version: "2.1.0"
---

# 専門調査の進め方

## 守ることは3つです

1. 公開検索に入る前に、答えを確認できる場所を`authority-map.yaml`に書き、利用を許可された資料を調べます。届かなかった原典や契約資料も結果に残します。
2. 数値、適応、仕様、効果の向きは原文で確かめます。検索結果の抜粋や要約だけで決めず、`sources/`に原文を保存します。引用、計算、表現を順に機械で点検します。
3. 検証に使う`ledger/`、`claims-table.md`、`prisma-s.md`と、読む人に渡す`report.md`を分けます。冒頭は場面別の判断と例外です。`E01`や`[^F1]`など内部の番号は載せません。

## 段階0．問いと対象を決める

Codex、Claude Code、Antigravity、claude.aiで同じ手順を使います。Python 3.10以上を使います。`<skill_dir>`はこのファイルのある場所、`<work_dir>`は本人専用の新規フォルダです。claude.ai（Desktopのチャットを含む）の実行環境では、マウント先の例が`/mnt/skills/user/pro-research`、作業先の例が`/tmp/research-<slug>-<YYYYMMDD>`です。

依頼の原文と訂正を保存し、`intake.yaml`に次の項目を書きます。判断が変わる不明点だけ確かめます。

```yaml
question: どの条件なら採用できるか
reader: 使用部門と購入担当
region: 日本
reference_date: YYYY-MM-DD
output_format: html
mode: 比較
routing_mode: auto
profiles: [medical, procurement]
scope: {include: [], exclude: [], reasons: []}
tools_available: []
```

形式変更は検証済みの`report.md`から段階3の変換だけを行い、再調査・再登録はしません。

`routing_mode`は共通設定に従う`auto`が既定です。上位モデル統一は`uniform`、収集を中位に任せる場合は`tiered`、個別指定は`manual`です。臨床、薬理、麻酔、指針、安全性は[医学](references/profile-medical.md)、機器、回収、国内価格、償還は[調達](references/profile-procurement.md)、未知の技術や科学、多品目は[探索と比較](references/profile-exploratory.md)を読みます。複合案件は該当する手引きを併用します。

## 段階1．探す場所を決め、手元の資料を調べる

対象と例ごとに`authority-map.yaml`に判断条件、原典と版、探索先、取得状況を書きます。公開論文、国内当局と学会、本人の資料、契約サービスの欄を設け、反対仮説、害や回収も別行にします。契約資料で判断が変わる場合は依頼先、理由、未取得時の疑問も残します。

端末（Codex、Claude Code、Antigravity）では次を実行します。

```sh
python3 -I -B "<skill_dir>/scripts/personal_search.py" "<work_dir>" --query "<正式名>" --query "<別名>" --docs-dir "<資料フォルダ>" --json
```

指定されたローカル資料フォルダ（`--docs-dir`は複数指定可）や接続済みのドライブ・ノート連携を先に確認します。フォルダは環境変数`PRO_RESEARCH_DOCS_DIR`でも指定できます。未指定なら端末検索を省きます。`personal-search.json`を読み、未接続、未取得、一致なしを`authority-map.yaml`に分けて記録し、公開一次資料に進みます。

手元の原文は既定で最大10件を作業用に写します。写す範囲を選ぶときは`--max-ingest 0`で候補だけ確認します。患者情報や持ち出せない資料は取り込まず、個人の内容を外部の検索語や依頼文に入れません。`--no-personal`は手元の資料を使わない隔離した比較試験に限ります。

地図が固まったら端末設定（未設定時は`portable`）から`routing-plan.json`と`routing-plan.md`を作ります。週間残枠の確認（`quota-gate`）はAntigravityでGeminiに分担させる前だけ実行します。

```sh
python3 -I -B "<skill_dir>/scripts/routing_plan.py" plan "<work_dir>" --runtime auto --mode auto
# Antigravityのみ
python3 -I -B "<skill_dir>/scripts/routing_plan.py" quota-gate
```

## 段階2A．分担して検索し、原典までたどる

問い・期間・探索先で3〜5本に分け、`routing-plan.json`の`dispatch_guide`に従います。`tiered`では中位モデルが検索、原文保存、`ledger.py add-fact`で行番号つき逐語登録まで行い、結論は要約しません。非劣性区間、早期中止、登録番号不一致などの原表監査は上位モデルに任せます。Antigravityの`invoke_subagent`は組込の`self`か`research`、Claude Codeの`Agent`は`opus`か`sonnet`、Codexの`spawn_agent`は`fork_turns`に`none`を指定します。並列実行できなければ反証も含め順に調べます。各担当の上限は開始前に8〜12回で固定し、検索・取得・失敗・再試行を各1回と数えます。上限か本人の期限で止めます。

1. 論文を探します。PubMedのほか、OpenAlex、Crossref、Semantic Scholar、arXiv、J-STAGEを論点に応じて使います。総説から引用先へ、さらに主要試験や原データへと2段階たどります。原典に着いたら付録、訂正、撤回を確かめます。被引用文献と著者からも抜けを探します。
2. 国内の公的資料を確認します。医薬品医療機器総合機構の電子添文、インタビューフォーム、審査報告書、厚生労働省の通知、償還条件、学会指針、価格資料を取得します。複数の価格は合計前に内訳・期間・通貨・税込条件をそろえて検算します。
3. 必ず反証と害を探します。差が出なかった試験、逆の結果、系統的レビューや統合解析、早期中止、試験登録との不一致、国内の適応外使用を確認します。日米仏加のPMDA、FDA、ANSM、Health Canadaなどで回収と安全性通知を引きます。該当しない論点には理由を書きます。現場の声が要る場合だけ[投稿の7つの調べ方](references/profile-exploratory.md)を使い、査読論文や公的資料と分けます。

claude.aiでPythonの外部通信、CLIの分担や`x_research.py`が使えない場合は、次のコマンドを省き、組込の`web_search`、`web_fetch`と利用可能な学術連携で同じ3軸を調べます。原文をUTF-8で保存し、`ingest.py "<work_dir>/sources" --file "<原文>" --url "<URL>"`で取り込みます。コンテナ内で`ledger.py`、`biblio.py`、`report_lint.py`、`render_report.py`をオフラインで使います。

```sh
python3 -I -B "<skill_dir>/scripts/pubmed_search.py" --query "<検索式>" --peek
python3 -I -B "<skill_dir>/scripts/citation_chain.py" refs <PMID> --max-results 200 --tsv "<work_dir>/refs.tsv"
python3 -I -B "<skill_dir>/scripts/scholar.py" search "<検索式>" --preset all --topic "<work_dir>" --log --round 1
python3 -I -B "<skill_dir>/scripts/chain.py" cites "<DOI>" --log "<work_dir>" --round 1
python3 -I -B "<skill_dir>/scripts/fetch.py" "<work_dir>/sources" "<資料名>" "<URL>" --origin "<一次資料のURL>"
python3 -I -B "<skill_dir>/scripts/x_research.py" search --axis seed --query "<公開語>" --ingest-dir "<work_dir>" --json
```

X検索は認証済みの`grok`を使える場合に限ります。使えなければ未実施と記録します。

原典自体も別名で保存し、未確認の出所には`--origin 不明`を使います。検索ごとに`queries.jsonl`へ検索式、対象、日付、件数、行き止まりを残します。自動記録のない分は`round`、`by`、`method`、`query`、`hits`の項目で補い、各候補に`title`と`url`を付けます。重複記録を避けます。

過半が終わり残り1本の応答が止まったら、そこまでの結果を回収してその担当を打ち切ります。結論を左右する穴だけ残りの予算で1回追います。取得できなかった項目、試した経路、判断への影響を地図に戻します。

## 段階2B．契約資料を依頼し、回答の引用先を確認する

医学では辞退がない限り、【総合調査】をOpenEvidenceとUpToDate Expert AI用に日本語で各1本作ります。重要な本文・付録が未取得のときだけ【本文確認】を1〜2本追加します。[医学の手引き](references/profile-medical.md)に従い、件名・本文・URLから私的情報と国内制度の問いを除きます。宛先は`openevidence`、`expertai`、通常検索は`uptodate`、原著は`paywall`を指定します。

```sh
python3 -I -B "<skill_dir>/scripts/biblio.py" queue "<work_dir>"
python3 -I -B "<skill_dir>/scripts/research_bridge.py" ingest "<work_dir>" --paste-file "<回答>" --target "<宛先>" --title "<件名>" --url "<URL>"
```

第5節の質問はHTMLのコピーボタンまたはテキストから本人が送信します。上の`ingest`は回答を貼り付けて保存した後に実行します。自動送信はしません。

第5節の各質問は日本語で1本ずつ別の`prompt`コード欄に置き、全件を`prepare_prompt`に通します。`render_report.py`も自動検査し、HTMLにコピーボタンを付けます。回答の引用は`sources/`の原典と直接照合します。

他の検証は続け、未取得や見送りの影響がある判断だけ保留し、取得制限に書きます。受領後は`new_pmids`と`new_dois`を段階2Aに戻します。`handoff-receipts.json`で引用を比較し、対立点は[医学の確認手順](references/profile-medical.md)で原著と国内資料に戻ります。

## 段階3．引用を照合し、報告をまとめる

`ledger.py init`は初回だけ実行します。`--file`は`sources/`内のファイル名です。事実は`add-fact`、再計算は`add-derived`、仮定は`add-assumption`、対立説明は`add-rival`で記録します。引数は各操作の`--help`で確認します。

```sh
python3 -I -B "<skill_dir>/scripts/ledger.py" init "<work_dir>" --question "<問い>"
python3 -I -B "<skill_dir>/scripts/ledger.py" add-fact "<work_dir>" --file "<資料名>.md" --line 1 --text "<原文と一致する文>" --claim "<支える主張>"
python3 -I -B "<skill_dir>/scripts/ledger.py" verify "<work_dir>"
python3 -I -B "<skill_dir>/scripts/pubmed_search.py" --verify-csv "<work_dir>/refs.csv"
python3 -I -B "<skill_dir>/scripts/biblio.py" prisma "<work_dir>"
python3 -I -B "<skill_dir>/scripts/biblio.py" queue "<work_dir>"
python3 -I -B "<skill_dir>/scripts/x_research.py" verify-report "<work_dir>" "<work_dir>/report.md"
python3 -I -B "<skill_dir>/scripts/report_lint.py" "<work_dir>/report.md"
python3 -I -B "<skill_dir>/scripts/routing_plan.py" audit-usage "<work_dir>" --runtime <agy|claude|codex> --log "<実行ログ>"
```

PubMed利用時は[医学の手引き](references/profile-medical.md)の引用CSVを全件照合し、失敗や省略警告を原文で点検します。通信できない検査は未実施と記します。`claims-table.md`に条件、該当行、反証、未達を記し、[報告と点検](references/output-and-review.md)に従い`report.md`を6節で書きます。医学は「要約と推奨」で始め、薬剤は一般名を使います。文面検査は終了コード0まで直し、ログがあれば`audit-usage`で稼働モデルと使用量を確認します。

独立した担当（`routing-plan.json`の`reviewer`、既定は上位モデル）に重大な誤りの点検を1回依頼します。渡すのは依頼原文、`claims-table.md`、`ledger/`、`report.md`だけです。指摘を原文で確かめ、影響箇所を直して台帳と文面を再点検します。実施できない点と確認範囲を明記します。

検証後、`--format`で`html`（既定）、`pdf`、`md`、`gdoc`から希望形式を選びます。

```sh
python3 -I -B "<skill_dir>/scripts/render_report.py" "<work_dir>" --format html --json
```

GoogleドキュメントはGoogle Docs/Drive CLI認証済みのAntigravityで直接作成します。未認証時やClaudeでは取込用の`report.gdoc.md`と`report.html`を保存します。既存・保留時は照合だけ行います。

claude.aiで`/mnt/user-data/outputs/`があれば、今回の`--json`の`outputs`にある`path`（例：`report-2.html`）からそこへ希望形式の標準名（`report.html`、`report.pdf`、`report.md`）でコピーして渡します。`gdoc`未作成時は`report.gdoc.md`、`report.html`と原稿`report.md`を渡します。HTMLはArtifactでも表示できます。
