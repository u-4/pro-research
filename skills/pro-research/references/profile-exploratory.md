# 初めての分野で原典と比較軸を探す

## 検索語を作る前の6問

`authority-map.yaml`に判断条件ごとの経路を書きます。同じ場所で言葉を替えた検索は同じ経路として数えます。

| 経路 | 問い | 開く場所 |
|---|---|---|
| R1 | 答えが載る節はどこか | 原著の方法と付録、仕様書、公式の実装 |
| R2 | いつ変わったか | 新着論文、版の履歴、公開日順の発表 |
| R3 | 何を競い、どこで変更を決めるか | 評価表、測定条件、変更提案の議論 |
| R4 | 当事者は何と呼ぶか | 用語集、別名、旧名、日英の略語 |
| R5 | 誰が失敗し、再現を試したか | 不具合報告、追試、利用者の相談 |
| R6 | 他に誰や何を調べるべきか | 解説、一覧、総説から著者名と原典を拾う |

新しい名前を見つけたら別名に追加し、候補の本文から脚注、実装、元の実験までたどります。評価値は版、対象集団、測定機器、入力、指標の定義をそろえます。反例を再現した条件も残します。検索日、経路、何を探して見つからなかったかを記録します。

## 複数の候補を同じ項目で比較する

まず`outline.yaml`で対象を確定し、`fields.yaml`に列の名前と定義を書きます。例は処理時間を比べる場合です。

```yaml
topic: 処理時間の比較
items: [製品A, 製品B]
execution: {batch_size: 2, items_per_agent: 1, output_dir: results}
```

```yaml
性能:
  - name: elapsed
    description: 同じ入力で開始から完了までの時間
    unit: 秒
    detail_level: detailed
uncertain: []
```

説明の長さは`brief`、`moderate`、`detailed`から選びます。候補ごとに`results/<候補>.json`を作り、各欄に値、単位、出典、確認日、条件を持たせます。値がなければ不明と該当なしを区別し、`uncertain`に理由を入れます。

候補一覧と出力ファイルを照合し、各候補の項目名と定義を双方向に照らします。別言語の列名は対応表を作ります。欠落、余分な列、重複、単位の違いを解消してから表にまとめます。対象や項目を追加したら全候補を点検し直します。比較できない欄は理由を残します。

## 現場の発信を調べる7つの軸

現場の不満、最近の動向、発言の経緯を問われたときに限ります。公開語だけを渡し、患者情報、職場限定資料、認証情報、私用メールやノートの原文は検索語に入れません。定時巡回や自動処理からは呼び出しません。

`x_research.py`はPATH上の認証済み`grok`を`--sandbox strict`で使います。別途導入した`x-search`や`x-read`を使う場合も、公開語に限ります。必要な権限や接続がなければ未実施と記録します。

```sh
python3 -I -B "<skill_dir>/scripts/x_research.py" check --json
python3 -I -B "<skill_dir>/scripts/x_research.py" search --axis seed --query "<公開語>" --ingest-dir "<work_dir>" --json
python3 -I -B "<skill_dir>/scripts/x_research.py" search --axis critique --query "<公開語>" --handle "<発信者>" --ingest-dir "<work_dir>" --json
python3 -I -B "<skill_dir>/scripts/x_research.py" verify-report "<work_dir>" "<work_dir>/report.md" --json
```

| 軸 | 調べ方 |
|---|---|
| seed | 代表的な投稿、用語、最初の発信者の候補を拾う |
| origin | 特徴的な短句を検索し、`--until`を過去へ移して最初に確認できた発言を探す |
| quote | 元投稿の番号と`--handle`で本人を除いた引用を集め、返信と分ける |
| thread | 親投稿、連投、引用元、返信を読み、切り抜きによる誤読を防ぐ |
| critique | 不具合や反論を表す語から発信者を除き、第三者の反例を探す |
| author | `--handle`と`--since`で本人の続報、訂正、撤回を探す |
| source | 過去の本人の発言と他者の言及を読み、立場と利害を確認する |

`x_research.py`はX公式oEmbedで投稿番号の実在と投稿者の一致を確認し、`REPOST`と判定された場合は元投稿へ遡って再照合します。続いてFxTwitterから省略なしの全文、X記事、連投、引用元、コミュニティノートを補完し、`sources/`へ`provenance_tier: social_post`付きで保存します。転載を独立した報告と数えず、投稿内にGitHub、論文DOI、公式発表へのリンクがある場合は必ず一次資料までたどって裏取りします。投稿は査読論文や公的資料と明確に分けて扱います。
