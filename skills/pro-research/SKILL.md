---
name: pro-research
description: 医学、麻酔、医療機器の調達、技術、科学、製品比較、未知の分野で、複数段階の専門調査や原典の検証、反証を含む比較を求められたときに使います。単一の事実の確認、提供資料の翻訳や校正だけの依頼は対象外です。
metadata:
  version: "2.3.0"
---

# 専門調査の進め方

## 守ることは3つです

1. 公開検索の前に、答えを確認できる場所を`authority-map.yaml`に書き、利用を許可された資料を調べます。届かなかった原典や契約資料も結果に残します。
2. 数値、適応、仕様、効果の向きは原文で確かめ、原文を`sources/`に保存します。
3. 台帳や検索記録と読者用の`report.md`を分けます。冒頭に判断と例外を置き、内部番号は載せません。

## 段階0．問いと対象を決める

Python 3.10以上を使います。`<skill_dir>`はこのファイルの場所、`<work_dir>`は本人専用の新規フォルダです。claude.aiでは例として`/mnt/skills/user/pro-research`と`/tmp/research-<slug>-<YYYYMMDD>`を使います。

依頼の原文と訂正を保存し、`intake.yaml`に次を書きます。判断が変わる不明点だけ確かめます。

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

`routing_mode`は共通設定の`auto`、上位統一の`uniform`、中位が収集する`tiered`、個別指定の`manual`から選びます。臨床、薬理、麻酔、安全性は[医学](references/profile-medical.md)、機器、回収、価格、償還は[調達](references/profile-procurement.md)、未知の分野や多品目は[探索と比較](references/profile-exploratory.md)を参照し、必要なら併用します。

## 段階1．探す場所を決め、手元の資料を調べる

`authority-map.yaml`の`tracks`に`- id: trials`などの行を作り、問いごとに条件、原典と版、取得状況を記録します。論文、国内当局・学会、本人資料、契約資料を調べ、反対仮説、害や回収も別行にします。契約先、依頼理由、未取得の影響も残します。

端末（Codex、Claude Code、Antigravity）では次を実行します。

```sh
python3 -I -B "<skill_dir>/scripts/personal_search.py" "<work_dir>" --query "<正式名>" --query "<別名>" --docs-dir "<資料フォルダ>" --json
```

指定されたローカル資料フォルダ（`--docs-dir`は複数指定可）や接続済みのドライブ・ノート連携を先に確認します。フォルダは環境変数`PRO_RESEARCH_DOCS_DIR`でも指定できます。未指定なら端末検索を省き、`authority-map.yaml`に`--docs-dir 未設定`と記します。`personal-search.json`を読み、未接続、未取得、一致なしを`authority-map.yaml`に分けて記録し、公開一次資料に進みます。

手元の原文は既定で最大10件を作業用に写します。`--max-ingest 0`なら候補だけを示します。患者情報や持ち出せない資料は取り込まず、個人の内容を外部の検索語や依頼文に入れません。`--no-personal`は手元の資料を使わない比較試験に限ります。

地図が固まったら端末設定（未設定時は`portable`）から`routing-plan.json`と`routing-plan.md`を作ります。`quota-gate`は週間残枠の確認で、AntigravityでGeminiに分担させる前だけ実行します。

```sh
python3 -I -B "<skill_dir>/scripts/routing_plan.py" plan "<work_dir>" --runtime auto --mode auto
python3 -I -B "<skill_dir>/scripts/routing_plan.py" quota-gate
```

## 段階2A．分担して検索し、原典までたどる

開始時に一度だけ`ledger.py init "<work_dir>" --question "<問い>"`を実行します。探索先で3〜5本に分け、`routing-plan.json`の`dispatch_guide`に従います。各担当は原文を保存し、行番号つきの引用を`ledger.py add-batch`で一括登録します。1件なら`ledger.py add-fact`も使えます。中位は結論を要約せず、非劣性や早期中止、登録番号の不一致は上位が原表で点検します。`inherit`はモデル指定を省き、並列不可なら順に進めます。各担当の上限を8〜12回で先に固定し、検索・取得・失敗・再試行を各1回と数え、上限か本人の期限で止めます。

1. PubMed、OpenAlex、Crossref、Semantic Scholar、arXiv、J-STAGEや学術・規制DBで調べます。総説から論文、主要試験や原データへ2段階たどり、被引用文献、著者、付録、訂正、撤回も確認します。長い資料は該当頁やセル範囲を読みます。
2. 国内の公的資料として、PMDAの電子添文、インタビューフォーム、審査報告書、厚生労働省の通知、償還条件、学会指針、価格資料を取得します。複数の価格は合計前に内訳・期間・通貨・税込条件をそろえて検算します。
3. 必ず反証と害を探します。差のない試験、逆の結果、統合解析、早期中止、登録との不一致、国内適応外を確認します。日米仏加のPMDA、FDA、ANSM、Health Canadaで回収と安全性通知を調べ、該当しなければ理由を残します。現場の声は[投稿の7つの調べ方](references/profile-exploratory.md)で調べ、公的資料や査読論文と分けます。

claude.aiで外部通信や分担が使えなければ、組込の`web_search`、`web_fetch`や学術連携で同じ3軸を調べます。UTF-8の原文を`ingest.py "<work_dir>/sources" --file "<原文>" --url "<URL>"`で取り込みます。

```sh
python3 -I -B "<skill_dir>/scripts/pubmed_search.py" --query "<検索式>" --peek --log "<work_dir>"
python3 -I -B "<skill_dir>/scripts/citation_chain.py" refs <PMID> --log "<work_dir>" --round 1
python3 -I -B "<skill_dir>/scripts/scholar.py" search "<検索式>" --preset all --topic "<work_dir>" --log --round 1
python3 -I -B "<skill_dir>/scripts/chain.py" cites "<DOI>" --log "<work_dir>" --round 1
python3 -I -B "<skill_dir>/scripts/fetch.py" "<work_dir>/sources" "<資料名>" "<URL>" --origin "<一次資料のURL>"
python3 -I -B "<skill_dir>/scripts/ledger.py" add-batch "<work_dir>" --file "<担当分のJSONL>" --json
python3 -I -B "<skill_dir>/scripts/x_research.py" search --axis seed --query "<公開語>" --ingest-dir "<work_dir>" --json
```

X検索は認証済みの`grok`を使える場合に限ります。使えなければ未実施と記録します。

一次資料も保存し、出所不明は`--origin 不明`とします。`--log`で検索を`queries.jsonl`に記録します。`pubmed_search.py --out "<work_dir>/refs.csv"`は並列でも同じPMIDの採用理由と引用を統合します。

過半が終わり残り1本が止まったら結果を回収して打ち切ります。判断に必要な穴だけ予算内で1回追い、未取得と影響を地図に戻します。

## 段階2B．契約資料を依頼し、回答の引用先を確認する

医学の質問は、論文の本文・原表・付録やUpToDateトピック本文まで読む価値が大きい論点を中心にします。書く前に、公開全文・抄録・指針・電子添文で確定した事項と、本文を読むと判断が変わり得る事項を仕分けます。前者は国内制度を除き1〜2文の前提とし、総論を聞き直しません。

- 【総合調査】は辞退がない限り日本語で2本です。OpenEvidence用は複数論文の本文・付録の照合、UpToDate Expert AI用は第一選択を使えない場合などトピック本文の分岐を問います。
- 【本文確認】は0〜2本です。判断を変え得る特定の原著本文・付録が未取得のときだけ作り、作らない理由は第5節に書きます。

論点と例は[医学の手引き](references/profile-medical.md)に従い、件名・本文・URLから私的情報と国内制度の問いを除きます。宛先は`openevidence`、`expertai`、通常検索は`uptodate`、原著は`paywall`を指定します。

```sh
python3 -I -B "<skill_dir>/scripts/biblio.py" queue "<work_dir>"
python3 -I -B "<skill_dir>/scripts/research_bridge.py" ingest "<work_dir>" --paste-file "<回答>" --target "<宛先>" --title "<件名>" --url "<URL>"
```

第5節の質問はHTMLのコピーボタンまたはテキストから本人が送信します。上の`ingest`は回答を貼り付けて保存した後に実行します。自動送信はしません。

第5節の質問は日本語で1本ずつ別の`prompt`コード欄に置きます。`render_report.py`が全件を`prepare_prompt`で検査し、HTMLにコピーボタンを付けます。回答の引用は`sources/`の原典と直接照合します。

他の検証は続け、未取得や見送りの影響がある判断だけ保留し、取得制限に書きます。受領後は`new_pmids`と`new_dois`を段階2Aに戻します。`handoff-receipts.json`で引用を比較し、対立点は医学の手引きに沿って原著と国内資料に戻ります。

## 段階3．引用を照合し、報告をまとめる

[報告と点検](references/output-and-review.md)に沿って`claims-table.md`に主張と台帳番号を対応付け、`report.md`を6節で書きます。医学は「要約と推奨」で始め、薬剤は一般名、第5節は段階2Bの質問に絞ります。

```sh
python3 -I -B "<skill_dir>/scripts/verify_work.py" "<work_dir>" --json
```

原文で誤りと省略警告を確かめます。通信不可なら`--offline`を付け、PubMed再照合は未実施と記します。実行ログがあれば`routing_plan.py audit-usage`でモデルと使用量を確認できます。

独立した担当（`reviewer`）に依頼原文、主張表、台帳、原稿だけを渡し、重大な誤りを1回点検します。指摘は原典で判断し、修正後に再検証します。未実施の範囲を明記します。

検証後、`--format`で`html`（既定）、`pdf`、`md`、`gdoc`から選びます。

```sh
python3 -I -B "<skill_dir>/scripts/render_report.py" "<work_dir>" --format html --json
```

GoogleドキュメントはGoogle Docs/Drive CLI認証済みのAntigravityで直接作成します。未認証時やClaudeでは取込用の`report.gdoc.md`と`report.html`を保存します。既存・保留時は照合だけ行います。

claude.aiで`/mnt/user-data/outputs/`があれば、今回の`outputs`の`path`を標準名（`report.html`など）でそこへコピーして渡します。`gdoc`未作成時は`report.gdoc.md`、`report.html`、`report.md`を渡し、HTMLはArtifact表示も使えます。
