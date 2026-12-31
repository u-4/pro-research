# pro-research

複数の候補を比べるときや、ある条件で結論が変わるかを調べるときに使う専門調査スキルです。検索順位や二次要約に左右されないよう、判断の条件を先に定め、一次資料に戻って反証を探し、引用と数値を検証します。

> 例えば「この2製品を5年間使う費用を、保守・消耗品込みで比べてください。価格の出典と、順位が入れ替わる条件を示してください」と頼めます。

## 対応環境とかんたん導入

| 使う場所 | 最初の操作 | 更新 |
|---|---|---|
| Antigravity、Codex（Plus・Pro）、Claude Code | [端末に導入](#端末に導入) | 自動または手動 |
| Geminiアプリ | [Task用スキルを登録](web/gemini-task-skill.md) | 手順の大きな改定時に貼り替え |
| ChatGPT（Web・アプリ、Plus・Pro） | [プロジェクトに設定](web/chatgpt-project.md) | 指示文を貼り替え |
| claude.ai、Claude Desktopのチャット | [ZIPを登録](#claudeのチャット) | 新しい版のZIPに差し替え |

Geminiでは「カスタマイズ → スキル」に`pro-research`という名前で指示文を保存し、調査のたびに**Task**を選びます。ChatGPTではプロジェクト（Projects）の指示欄か、限定公開のマイGPTの指示欄に貼ります。どちらも手順を再現する版です。端末のスクリプトによる照合や自動更新は含みません。

### 端末に導入

Mac、Windows、LinuxでGitとPython 3.10以上を用意します。PDFと1枚図の画像はChromeやEdgeなどで作ります。Popplerを導入すると、`pdftotext`で本文を自動照合できます。広い表を含むPDFでは、ページの向きを確認するためにPopplerの`pdfinfo`も必要です。自動更新を選ぶと、配布元の変更が次回以降の調査に反映されます。

端末を操作できるAIチャットには次の一文を貼ってください。

> `https://github.com/u-4/pro-research`をクローンして、配布元と内容を確認後、`install.sh --auto-update`（Windowsは`install.ps1 -AutoUpdate`）でスキル導入と自動更新を設定してください。既存のフォルダは保護し、導入した版と各リンク先を確認してください。

自分で実行する場合は、初回に次の1行を使います。

**Mac・Linuxのターミナル**

```sh
git clone https://github.com/u-4/pro-research.git "$HOME/.local/share/pro-research" && bash "$HOME/.local/share/pro-research/install.sh" --auto-update
```

**WindowsのPowerShell**

```powershell
git clone https://github.com/u-4/pro-research.git "$env:LOCALAPPDATA\pro-research-repo" ; if ($LASTEXITCODE -eq 0) { & "$env:LOCALAPPDATA\pro-research-repo\install.ps1" -AutoUpdate }
```

版番号が表示されたら新しい会話で「pro-researchで調べてください」と頼みます。既存フォルダや別のリンクは残ります。スキップの警告が出た環境では、どの版を参照しているか確認してください。Claude Codeの設定場所がまだない場合は`--with-claude`（`-WithClaude`）を追加します。

### プラン指定、更新、解除

導入先のフォルダで次のコマンドを使えます。未設定時はCodexとAntigravityの主担当が会話モデルを継承します。プランを指定した環境だけ、そのプランのモデル表に切り替わります。

| 操作 | Mac・Linux | Windows |
|---|---|---|
| Codex Plusを指定 | `bash install.sh --codex-plan plus` | `.\install.ps1 -CodexPlan plus` |
| その場で更新 | `bash install.sh --update` | `.\install.ps1 -Update` |
| リンクと自動更新を解除 | `bash install.sh --uninstall` | `.\install.ps1 -Uninstall` |

Codexは`plus`か`pro`、`--gemini-plan`（`-GeminiPlan`）は`pro_ultra`か`plus_free`、`--claude-plan`（`-ClaudePlan`）は`pro`か`max`を選べます。プランは`~/.config/pro-research/models.json`（Windowsは`%LOCALAPPDATA%\pro-research\models.json`）に保存します。同じファイルに`"research": {"leadEffort": "max"}`のように書くと、思考の強さを`low`、`medium`、`high`、`xhigh`、`max`から選べます。`workerEffort`と`reviewEffort`も同じ書き方です。解除しても配布ファイルとプラン設定は残ります。Windowsで再登録するときは、導入先の`pro-research-repo`で`.\install.ps1`を実行します。

MacとWindowsではログイン時と毎日、更新を試みます。通信できなければ次回に回ります。Linuxでは表示された行を自分の`crontab`（定期実行の一覧）に登録します。解除時はその行だけを取り除きます。手動で管理する場合は初回の自動更新オプションを省きます。

### Claudeのチャット

1. [Releases](https://github.com/u-4/pro-research/releases)から`pro-research-skill-3.0.0.zip`をダウンロードします。
2. 「設定 → 機能」で「コード実行とファイル作成」をオンにします。
3. 「カスタマイズ → スキル」でZIPを展開せずにアップロードし、有効にします。

## このスキルの6つの特徴

1. **検索前に調査の地図を作ります。** `authority-map.yaml`に判断軸、必要な一次資料、反対仮説と確認先を書きます。
2. **総説から原著、付録や原データまで2段階でたどります。** 訂正・撤回、PMDA電子添文・審査報告書、厚労省通知、日米欧の回収情報を調べ、反証と有害事象を独立に点検します。
3. **Python標準ライブラリで検証します。** `verify_work.py`が探索先、原文と台帳、主張表、書誌、報告書の出典と表現を照合します。PubMedの再照合には通信が必要です。検証に失敗すると変換を止めます。
4. **論文の中身まで確かめる質問を作ります。** 公開資料で確定した事項は前提に置き、本文・原表・付録やUpToDateトピック本文を読むと判断が変わり得る論点に絞ります。OpenEvidenceとUpToDate Expert AI向けの【本文確認】と【総合調査】を日本語で用意します。`research_bridge.py`は個人情報などの混入を、`report_lint.py`は確認箇所のない短い質問を検査します。本人が送信し、回答で引用された原著へ戻ります。
5. **結論を変える誤りを別の担当が点検します。** 親会話の履歴を渡さずに重大な誤り（Blocker）を探します。報告は最初の節に判断を置き、結論が逆転する例外もそこに残します。独立レビューができないときは明記します。
6. **一般向け、技術向け、医学向けの報告と1枚図を作ります。** 概要、比較、根拠、出典を行き来するページ別HTMLが既定です。1ページのHTML、5列以上の広幅表のページをA4横に切り替える縦横混在PDF、Markdown、Googleドキュメントにも、再調査せずに変換します。1枚図（Visual Abstract）はHTMLか画像を選べ、描いた数値が保存した原文にあるかを検査します。Googleドキュメントは、認証済みのAntigravityでは直接作成し、未認証時やClaudeでは取込用MarkdownとHTMLを保存します。

ローカル資料は`--docs-dir`で指定したフォルダだけを調べます。個人情報や外部に出せない資料は指定しないでください。検索可能な範囲や独立レビューの可否は環境により異なります。[調査手順](skills/pro-research/SKILL.md)で各工程を確認できます。

## クレジットと謝辞（Credits & Acknowledgements）

調査の方法やコードを公開し、検証して再利用できる形にしてくださった皆様に感謝します。

- [MaryCache/imozuru](https://github.com/MaryCache/imozuru)（MaryCache氏、MIT License）の文献・一次資料取得（`fetch.py`、`scholar.py`、`chain.py`）、原文取込（`ingest.py`）、行番号つき逐語台帳検証（`ledger.py`）、書誌・PRISMA記録（`biblio.py`）を基盤として収録・拡張しました。未知の分野を探る6経路の設計にも深く感謝します。
- [MaryCache/imozuru-x](https://github.com/MaryCache/imozuru-x)（MaryCache氏、MIT License）から、現場の発信を査読論文や公的資料と分けて扱う7軸のX探索と、X公式oEmbedによる投稿の実在照合を取り入れました。
- [Weizhena/Deep-Research-skills](https://github.com/Weizhena/Deep-Research-skills)（Lan Zheng氏、MIT License）の比較方法を参考にしました。`outline.yaml`と`fields.yaml`で項目を先に固定し、候補と結果の両方向から欠落と単位の不一致を点検します。
- [google-gemini/demolab](https://github.com/google-gemini/demolab)（Google DeepMind / Gemini DemoLab、Apache License 2.0）のDeep Researchを参考に、担当ごとに探索回数の上限を先に決め、過半が完了した後は停滞した探索を打ち切り、結論を左右する不足だけを追加調査する方法を日本語の手順に組み込みました。
- `medical-procurement-skills`（u-4による非公開の前身スキル、MIT License、利用条件全文は[`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md)に収録）から、医学・麻酔領域の海外試験用量と国内電子添文の6列対照、PubMed引用CSVの実在照合と引用追跡（`pubmed_search.py`、`citation_chain.py`）を統合しました。機器の構成同一性と日米欧の回収を確かめ、一式価格から架空の単価を算出しない調達手順も引き継いでいます。

## ライセンス

本体の利用条件は[MIT License](LICENSE)、収録した各部分の権利表示、参照版と利用条件は[第三者ライセンス](THIRD_PARTY_LICENSES.md)をご覧ください。
