# 取り込み元と利用条件

## クレジットと謝辞（Credits & Acknowledgements）

調査の方法やコードを公開し、検証して再利用できる形にしてくださった皆様に感謝します。

- [MaryCache/imozuru](https://github.com/MaryCache/imozuru)（MaryCache氏、MIT License）の文献・一次資料取得（`fetch.py`、`scholar.py`、`chain.py`）、原文取込（`ingest.py`）、行番号つき逐語台帳検証（`ledger.py`）、書誌・PRISMA記録（`biblio.py`）を基盤として収録・拡張しました。未知の分野を探る6経路の設計にも深く感謝します。
- [MaryCache/imozuru-x](https://github.com/MaryCache/imozuru-x)（MaryCache氏、MIT License）から、現場の発信を査読論文や公的資料と分けて扱う7軸のX探索と、X公式oEmbedによる投稿の実在照合を取り入れました。
- [Weizhena/Deep-Research-skills](https://github.com/Weizhena/Deep-Research-skills)（Lan Zheng氏、MIT License）の比較方法を参考にしました。`outline.yaml`と`fields.yaml`で項目を先に固定し、候補と結果の両方向から欠落と単位の不一致を点検します。
- [google-gemini/demolab](https://github.com/google-gemini/demolab)（Google DeepMind / Gemini DemoLab、Apache License 2.0）のDeep Researchを参考に、担当ごとに探索回数の上限を先に決め、過半が完了した後は停滞した探索を打ち切り、結論を左右する不足だけを追加調査する方法を日本語の手順に組み込みました。
- `medical-procurement-skills`（u-4による非公開の前身スキル、MIT License、利用条件全文は[`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md)に収録）から、医学・麻酔領域の海外試験用量と国内電子添文の6列対照、PubMed引用CSVの実在照合と引用追跡（`pubmed_search.py`、`citation_chain.py`）を統合しました。機器の構成同一性と日米欧の回収を確かめ、一式価格から架空の単価を算出しない調達手順も引き継いでいます。

## このスキルの6つの特徴

1. **検索前に調査の地図を作ります。** `authority-map.yaml`に判断軸、必要な一次資料、反対仮説と確認先を書きます。
2. **総説から原著、付録や原データまで2段階でたどります。** 訂正・撤回、PMDA電子添文・審査報告書、厚労省通知、日米欧の回収情報を調べ、反証と有害事象を独立に点検します。
3. **Python標準ライブラリで検証します。** `verify_work.py`が探索先、原文と台帳、主張表、書誌、報告書の出典と表現を照合します。PubMedの再照合には通信が必要です。検証に失敗すると変換を止めます。
4. **論文の中身まで確かめる質問を作ります。** 公開資料で確定した事項は前提に置き、本文・原表・付録やUpToDateトピック本文を読むと判断が変わり得る論点に絞ります。OpenEvidenceとUpToDate Expert AI向けの【本文確認】と【総合調査】を日本語で用意します。`research_bridge.py`は個人情報などの混入を、`report_lint.py`は確認箇所のない短い質問を検査します。本人が送信し、回答で引用された原著へ戻ります。
5. **結論を変える誤りを別の担当が点検します。** 親会話の履歴を渡さずに重大な誤り（Blocker）を探します。報告は最初の節に判断を置き、結論が逆転する例外もそこに残します。独立レビューができないときは明記します。
6. **一般向け、技術向け、医学向けの報告と1枚図を作ります。** 概要、比較、根拠、出典を行き来するページ別HTMLが既定です。1ページのHTML、5列以上の広幅表のページをA4横に切り替える縦横混在PDF、Markdown、Googleドキュメントにも、再調査せずに変換します。1枚図（Visual Abstract）はHTMLか画像を選べ、描いた数値が保存した原文にあるかを検査します。Googleドキュメントは、認証済みのAntigravityでは直接作成し、未認証時やClaudeでは取込用MarkdownとHTMLを保存します。

## 参照した版

- [MaryCache/imozuruの`65f9067be23a07a82dbcd70dbc9fc67b9100302b`](https://github.com/MaryCache/imozuru/commit/65f9067be23a07a82dbcd70dbc9fc67b9100302b)
- [MaryCache/imozuru-xの`47c964dcad4cc9fd972c9a8a4d2d0f7f50c81751`](https://github.com/MaryCache/imozuru-x/commit/47c964dcad4cc9fd972c9a8a4d2d0f7f50c81751)
- [Weizhena/Deep-Research-skillsの`6ce38f60e3f8b22502c29873f96503a4e0c5addb`](https://github.com/Weizhena/Deep-Research-skills/commit/6ce38f60e3f8b22502c29873f96503a4e0c5addb)
- [google-gemini/demolabの`19edd061dae1c4d792928177b7b8a16f0de8e7b6`](https://github.com/google-gemini/demolab/commit/19edd061dae1c4d792928177b7b8a16f0de8e7b6)
- `medical-procurement-skills`の`4822bc020d7aeb69f2335cfdf3073473678d96a8`（u-4の非公開前身スキル、MIT全文は下掲）

## MaryCache/imozuru v3.2.1

原文取得、検索、台帳と書誌の各スクリプトを収録しました。経路の検査と検索記録の処理を_core.pyにまとめました。_core.pyが書くファイルの権限を所有者に限定しました。分野の探し方を再構成しました。

```text
MIT License

Copyright (c) 2026 MaryCache

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## MaryCache/imozuru-x

投稿の7軸探索手順、JSONスキーマ、oEmbed照合器をx_research.pyへ組み込み、FxTwitter全文取得を追加しました。

```text
MIT License

Copyright (c) 2026 MaryCache

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Weizhena/Deep-Research-skills

比較項目の設計と点検方法を取り入れました。

```text
MIT License

Copyright (c) 2026 Lan Zheng

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## medical-procurement-skills v0.4.1

版は`4822bc020d7aeb69f2335cfdf3073473678d96a8`です。医学と調達の手順を要約し、pubmed_search.pyの引用照合とcitation_chain.pyの分割取得を変更しました。

```text
MIT License

Copyright (c) 2026 u-4

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## google-gemini/demolab

検索の分担と打ち切りの考え方を日本語の調査手順に組み込みました。

```text
                                 Apache License
                           Version 2.0, January 2004
                        http://www.apache.org/licenses/

   TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

   1. Definitions.

      "License" shall mean the terms and conditions for use, reproduction,
      and distribution as defined by Sections 1 through 9 of this document.

      "Licensor" shall mean the copyright owner or entity authorized by
      the copyright owner that is granting the License.

      "Legal Entity" shall mean the union of the acting entity and all
      other entities that control, are controlled by, or are under common
      control with that entity. For the purposes of this definition,
      "control" means (i) the power, direct or indirect, to cause the
      direction or management of such entity, whether by contract or
      otherwise, or (ii) ownership of fifty percent (50%) or more of the
      outstanding shares, or (iii) beneficial ownership of such entity.

      "You" (or "Your") shall mean an individual or Legal Entity
      exercising permissions granted by this License.

      "Source" form shall mean the preferred form for making modifications,
      including but not limited to software source code, documentation
      source, and configuration files.

      "Object" form shall mean any form resulting from mechanical
      transformation or translation of a Source form, including but
      not limited to compiled object code, generated documentation,
      and conversions to other media types.

      "Work" shall mean the work of authorship, whether in Source or
      Object form, made available under the License, as indicated by a
      copyright notice that is included in or attached to the work
      (an example is provided in the Appendix below).

      "Derivative Works" shall mean any work, whether in Source or Object
      form, that is based on (or derived from) the Work and for which the
      editorial revisions, annotations, elaborations, or other modifications
      represent, as a whole, an original work of authorship. For the purposes
      of this License, Derivative Works shall not include works that remain
      separable from, or merely link (or bind by name) to the interfaces of,
      the Work and Derivative Works thereof.

      "Contribution" shall mean any work of authorship, including
      the original version of the Work and any modifications or additions
      to that Work or Derivative Works thereof, that is intentionally
      submitted to Licensor for inclusion in the Work by the copyright owner
      or by an individual or Legal Entity authorized to submit on behalf of
      the copyright owner. For the purposes of this definition, "submitted"
      means any form of electronic, verbal, or written communication sent
      to the Licensor or its representatives, including but not limited to
      communication on electronic mailing lists, source code control systems,
      and issue tracking systems that are managed by, or on behalf of, the
      Licensor for the purpose of discussing and improving the Work, but
      excluding communication that is conspicuously marked or otherwise
      designated in writing by the copyright owner as "Not a Contribution."

      "Contributor" shall mean Licensor and any individual or Legal Entity
      on behalf of whom a Contribution has been received by Licensor and
      subsequently incorporated within the Work.

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      copyright license to reproduce, prepare Derivative Works of,
      publicly display, publicly perform, sublicense, and distribute the
      Work and such Derivative Works in Source or Object form.

   3. Grant of Patent License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      (except as stated in this section) patent license to make, have made,
      use, offer to sell, sell, import, and otherwise transfer the Work,
      where such license applies only to those patent claims licensable
      by such Contributor that are necessarily infringed by their
      Contribution(s) alone or by combination of their Contribution(s)
      with the Work to which such Contribution(s) was submitted. If You
      institute patent litigation against any entity (including a
      cross-claim or counterclaim in a lawsuit) alleging that the Work
      or a Contribution incorporated within the Work constitutes direct
      or contributory patent infringement, then any patent licenses
      granted to You under this License for that Work shall terminate
      as of the date such litigation is filed.

   4. Redistribution. You may reproduce and distribute copies of the
      Work or Derivative Works thereof in any medium, with or without
      modifications, and in Source or Object form, provided that You
      meet the following conditions:

      (a) You must give any other recipients of the Work or
          Derivative Works a copy of this License; and

      (b) You must cause any modified files to carry prominent notices
          stating that You changed the files; and

      (c) You must retain, in the Source form of any Derivative Works
          that You distribute, all copyright, patent, trademark, and
          attribution notices from the Source form of the Work,
          excluding those notices that do not pertain to any part of
          the Derivative Works; and

      (d) If the Work includes a "NOTICE" text file as part of its
          distribution, then any Derivative Works that You distribute must
          include a readable copy of the attribution notices contained
          within such NOTICE file, excluding those notices that do not
          pertain to any part of the Derivative Works, in at least one
          of the following places: within a NOTICE text file distributed
          as part of the Derivative Works; within the Source form or
          documentation, if provided along with the Derivative Works; or,
          within a display generated by the Derivative Works, if and
          wherever such third-party notices normally appear. The contents
          of the NOTICE file are for informational purposes only and
          do not modify the License. You may add Your own attribution
          notices within Derivative Works that You distribute, alongside
          or as an addendum to the NOTICE text from the Work, provided
          that such additional attribution notices cannot be construed
          as modifying the License.

      You may add Your own copyright statement to Your modifications and
      may provide additional or different license terms and conditions
      for use, reproduction, or distribution of Your modifications, or
      for any such Derivative Works as a whole, provided Your use,
      reproduction, and distribution of the Work otherwise complies with
      the conditions stated in this License.

   5. Submission of Contributions. Unless You explicitly state otherwise,
      any Contribution intentionally submitted for inclusion in the Work
      by You to the Licensor shall be under the terms and conditions of
      this License, without any additional terms or conditions.
      Notwithstanding the above, nothing herein shall supersede or modify
      the terms of any separate license agreement you may have executed
      with Licensor regarding such Contributions.

   6. Trademarks. This License does not grant permission to use the trade
      names, trademarks, service marks, or product names of the Licensor,
      except as required for reasonable and customary use in describing the
      origin of the Work and reproducing the content of the NOTICE file.

   7. Disclaimer of Warranty. Unless required by applicable law or
      agreed to in writing, Licensor provides the Work (and each
      Contributor provides its Contributions) on an "AS IS" BASIS,
      WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
      implied, including, without limitation, any warranties or conditions
      of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A
      PARTICULAR PURPOSE. You are solely responsible for determining the
      appropriateness of using or redistributing the Work and assume any
      risks associated with Your exercise of permissions under this License.

   8. Limitation of Liability. In no event and under no legal theory,
      whether in tort (including negligence), contract, or otherwise,
      unless required by applicable law (such as deliberate and grossly
      negligent acts) or agreed to in writing, shall any Contributor be
      liable to You for damages, including any direct, indirect, special,
      incidental, or consequential damages of any character arising as a
      result of this License or out of the use or inability to use the
      Work (including but not limited to damages for loss of goodwill,
      work stoppage, computer failure or malfunction, or any and all
      other commercial damages or losses), even if such Contributor
      has been advised of the possibility of such damages.

   9. Accepting Warranty or Additional Liability. While redistributing
      the Work or Derivative Works thereof, You may choose to offer,
      and charge a fee for, acceptance of support, warranty, indemnity,
      or other liability obligations and/or rights consistent with this
      License. However, in accepting such obligations, You may act only
      on Your own behalf and on Your sole responsibility, not on behalf
      of any other Contributor, and only if You agree to indemnify,
      defend, and hold each Contributor harmless for any liability
      incurred by, or claims asserted against, such Contributor by reason
      of your accepting any such warranty or additional liability.

   END OF TERMS AND CONDITIONS

   APPENDIX: How to apply the Apache License to your work.

      To apply the Apache License to your work, attach the following
      boilerplate notice, with the fields enclosed by brackets "[]"
      replaced with your own identifying information. (Don't include
      the brackets!)  The text should be enclosed in the appropriate
      comment syntax for the file format. We also recommend that a
      file or class name and description of purpose be included on the
      same "printed page" as the copyright notice for easier
      identification within third-party archives.

   Copyright [yyyy] [name of copyright owner]

   Licensed under the Apache License, Version 2.0 (the "License");
   you may not use this file except in compliance with the License.
   You may obtain a copy of the License at

       http://www.apache.org/licenses/LICENSE-2.0

   Unless required by applicable law or agreed to in writing, software
   distributed under the License is distributed on an "AS IS" BASIS,
   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
   See the License for the specific language governing permissions and
   limitations under the License.
```
