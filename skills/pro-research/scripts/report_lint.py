#!/usr/bin/env python3
"""Check reader-facing Markdown without changing it. Columns count Unicode characters."""
import argparse
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _core

HINTS = {
    "正本": "管理元", "上流": "取り込み元", "下流": "利用先", "深掘り": "詳しく調べる",
    "結論から言うと": "前置きを省く", "重要なのは": "判断条件を書く", "本質的": "対象を特定する",
    "包括的": "範囲を示す", "シームレス": "省ける操作を書く", "圧倒的": "差を数値で示す",
    "劇的": "変化量を書く", "革新的": "変更点を書く", "最先端": "版と日付を書く",
    "解像度": "何が分かるかを書く", "粒度": "単位を示す", "打ち手": "対策",
    "示唆": "根拠から何を推測したかを書く", "レバレッジ": "利用方法を書く",
    "シナジー": "組み合わせた効果を書く", "アラインメント": "合意した条件を書く",
    "ネクストアクション": "次の手順", "刺さる": "誰にどう役立つかを書く",
}
NOTES = {
    "footnote": "脚注はHTML、PDF、Googleドキュメントに変換できません。本文か出典に書いてください",
    "internal-id": "台帳の番号は、資料名と原典のリンクに替えてください。病期や電極の記号なら「ステージF3」のように語を添え、病名コードなら同じ行にICDと書いてください",
}
J = r"[\u3040-\u30ff\u3400-\u9fff々]"
A = r"[A-Za-z0-9]"
RULES = {
    "circled-number": r"[①-⒇⓪-⓿❶-➓㉑-㉟㊱-㊿]",
    "banned-term": "|".join(HINTS),
    # 台帳の番号はF1から始まる。文中の1桁は、F1スコア、ステージF3、脳波の電極F3と区別できないので、
    # 角括弧の中のほかは、「（F1）」「（F1、F3）」と「根拠はF1」の形だけを見る。
    # 2桁以上でも、F344ラット、DMEM/F12、ΔF508、ICDのF32.1は内部の番号ではない。
    "internal-id": (r"(?<![A-Za-z0-9_Α-ω])(?<![A-Za-z]/)(?:[\[［]\^?[ADEFPRX]\d{1,3}(?:[\s,、，〜~–-]+[ADEFPRX]\d{1,3})*[\]］]|[EF]\d{2,}(?![ァ-ヺー])|state_revision"
                    r"|(?<=[（(])F\d(?=[）)、,〜])|(?:根拠|台帳|事実)[はの：:]?F\d)(?![A-Za-z0-9_]|\.\d)"),
    "footnote": r"\[\^[^\]\s]+\]",
    "spacing": rf"(?<={J})[ \t　]+(?={A})|(?<={A})[ \t　]+(?={J})",
    "url-period": r"(?:https?://[^\s<>]+>?|<URL>)。\s*$",
}
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
INLINE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")


def closes(line, fence):
    return re.fullmatch(r" {0,3}" + fence[0] + "{" + str(len(fence)) + r",}\s*", line)


def cells(line):
    # 両端の縦棒は1本だけ外す。行頭の「||」は先頭の空のセルを表す。
    line = re.sub(r"^\||(?<!\\)\|$", "", line.strip())
    return [part.strip().replace(r"\|", "|") for part in re.split(r"(?<!\\)\|", line)]


def table_head(line, below):
    return "|" in line and len(cells(line)) == len(cells(below)) and all(re.fullmatch(r":?-+:?", v) for v in cells(below))


def mask_destinations(line):
    # Retain the label and original offsets. Link destinations may contain nested parentheses.
    chars = list(line)
    for start in re.finditer(r"\]\(", line):
        depth = 1
        for i in range(start.end(), len(line)):
            if line[i - 1] == "\\":
                continue
            depth += (line[i] == "(") - (line[i] == ")")
            if depth == 0:
                chars[start.end() - 1:i + 1] = "\0" * (i - start.end() + 2)
                break
    return "".join(chars)


def prose(line):
    return mask_destinations(INLINE.sub(lambda m: "\0" * len(m[0]), line))


def is_sources_heading(raw_heading):
    text = normalized(raw_heading)[0]
    if REFERENCES.match(text):
        return True
    stated = re.search(r"<!--\s*role\s*:\s*([^>]*?)\s*-->", raw_heading)
    if stated:
        roles = tuple(name.strip() for name in stated[1].split(",") if name.strip())
        return roles == ("sources",)
    clean = re.sub(r"^(?:第?\d+(?:\.\d+)*[.．、節)）\s]*\s*)", "", text).strip(" #")
    return bool(re.fullmatch(r"(?:主な)?(?:出典|参考文献|参照資料|資料一覧)|References", clean, re.I))


def style_issues(text):
    fence = None
    references = False
    for number, raw in enumerate(text.splitlines(), 1):
        if fence:
            if closes(raw, fence):
                fence = None
            continue
        opening = FENCE.match(raw)
        if opening:
            fence = opening[1]
            start = number
            continue
        if heading := re.match(r"^ {0,3}#{1,2}\s+(.+)", raw):
            references = is_sources_heading(heading[1])
        line = prose(raw)
        # URLの隣の空白を消すとリンクが壊れ、URLの中の文字は直せない。
        text_only = re.sub(r"https?://[!-;=?-~]+", lambda m: "\0" * len(m[0]), line)
        for rule, pattern in RULES.items():
            if rule == "spacing" and (references or line.strip().startswith("|") or line.count("|") >= 2):
                continue
            if rule == "internal-id" and "ICD" in raw:  # せん妄のF05、2型糖尿病のE11
                continue
            for m in re.finditer(pattern, line if rule == "url-period" else text_only):
                if m[0] == "正本" and re.match(r'^\s*(?:>\s*)?#{1,6}\s+[「『"]', raw):
                    continue
                snippet = raw[max(0, m.start() - 15):m.end() + 25].strip()
                hint = HINTS[m[0]] if rule == "banned-term" else NOTES.get(rule)
                yield f"{number}:{m.start()+1}: {rule}: {snippet}" + (f" → {hint}" if hint else "")
    if fence:
        yield f"{start}:1: unclosed-fence: コード欄を閉じてください"


def table_issues(text):
    # 見出しより列の多い行は右端の値が、少ない行は縦棒の書き忘れでずれた値が、どの変換でも黙って通る。
    fence, above, width = None, "", 0
    for number, raw in enumerate(text.splitlines(), 1):
        if fence or (opening := FENCE.match(raw)):
            fence = None if fence and closes(raw, fence) else fence or opening[1]
            width = 0
        elif "|" not in raw:
            width = 0
        elif not width:
            width = len(cells(raw)) if table_head(above, raw) else 0
        elif (count := len(cells(raw))) != width:
            effect = "右端の値が消えます" if count > width else "値が別の列に入ります"
            yield (f"{number}:1: table: 見出しは{width}列、この行は{count}列で、{effect}。"
                   "列をそろえ、文字の縦棒は\\|と書いてください")
        above = raw


BRANDS = {
    "アルチバ": "レミフェンタニル", "プレセデックス": "デクスメデトミジン",
    "ケタラール": "ケタミン", "静注用キシロカイン": "リドカイン", "キシロカイン": "リドカイン",
    "ディプリバン": "プロポフォール", "エスラックス": "ロクロニウム",
    "ブリディオン": "スガマデクス", "マグネゾール": "硫酸マグネシウム",
    "ブレビブロック": "エスモロール", "オノアクト": "ランジオロール",
    "フェンタネスト": "フェンタニル", "ドルミカム": "ミダゾラム", "アネキセート": "フルマゼニル",
    "アセリオ": "アセトアミノフェン", "ロピオン": "フルルビプロフェンアキセチル",
    "アナペイン": "ロピバカイン", "ポプスカイン": "レボブピバカイン", "マーカイン": "ブピバカイン",
    "カタプレス": "クロニジン", "ネオシネジン": "フェニレフリン",
    "ノルアドリナリン": "ノルアドレナリン", "ペルジピン": "ニカルジピン",
    "プロスタンディン": "アルプロスタジル",
}
# プロピオン酸やエスケタミンのように、長い片仮名の語の途中にある名前は別の薬。後ろはキシロカインゼリーのように続いてよい。
DRUG = re.compile("(?<![ァ-ヺー])(?:" + "|".join(sorted(set(BRANDS) | set(BRANDS.values()), key=len, reverse=True)) + ")")
MEDICAL = re.compile(r"要約と推奨|国内電子添文|術式・条件別|【本文確認】|【総合調査】|OpenEvidence|UpToDate", re.I)
PROMPT = re.compile(r"OpenEvidence|UpToDate(?:\s*Expert\s*AI)?|【(?:本文確認|総合調査|検索)】", re.I)
OMISSION = r"(?:上記|上段|前項)と(?:同じ|同一)|段落目は上記"
# 【本文確認】と【総合調査】は、論文の本文やトピック本文まで読む論点を尋ねる。【検索】は短い検索語なので対象外。
LABEL = re.compile(r"【(本文確認|総合調査|検索)】")
TEXT_INFO = re.compile(r"(?:text|txt|plain(?:text)?|markdown|md|prompt)?", re.I)
QUESTION_MIN = 80
# A request sentence, with the numbered items it introduces.
REQUEST = re.compile(r"[^。？?\n]*(?:ください|下さい|ますか|ですか|でしょうか|お願いします)[。？?]?(?:\n[ \t]*(?:\d+[.)、]|[-*・])[^\n]*)*")
# An established premise names its source or its figures, or states what a study or a guideline says.
KNOWN = re.compile(r"抄録|要旨|公開(?:資料|論文|全文|情報|され)|報告(?:され|して|があ|では)|確認(?:済|した(?!い)|しました|でき)|"
                   r"確定|判明|分かって|わかって|既知|示され|PMID|10\.\d{4,}/|\d\s*(?:%|例|人)|abstract|reported|"
                   r"(?:試験|研究|論文|レビュー|解析|指針|ガイドライン)(?:では|は|も)[^。?\n]*(?:ます|です|ました|でした|ません|いる|した|ない)。", re.I)
WHERE = re.compile(r"本文|全文|原表|付録|補足(?:資料|表)|トピック|試験登録|計画書|プロトコル|方法[の・]?節|該当節|節名|"
                   r"表[や・、]節|節[や・、]表|appendi|supplement|full[- ]?text|protocol|methods", re.I)
WHAT = re.compile(r"内訳|定義|基準|重症度|分母|人数|件数|発生数|発生率|効果量|信頼区間|サブグループ|解析|除外|救済|併用|"
                  r"用量|投与量|許容幅|脱落|群の移動|不一致|食い違|違い|分岐|条件|場合|代替|代わり|推奨|慣行|禁忌|比較|"
                  r"definition|denominator|subgroup|severity|margin", re.I)
REFERENCES = re.compile(r"^(?:第?6[.．、節)）\s]*\s*)?(?:主な出典|参考文献|References)\s*#*\s*$", re.I)
URL = re.compile(r"https?://[^\s<>\]）「」、。]+", re.I)


def prompt_info(info):
    return bool(PROMPT.search(info) or re.search(r"\bprompt\b", info, re.I))


def normalized(raw):
    # Each normalized character points back to its original source column.
    text, offsets = [], []
    for part in re.finditer(r".[ﾞﾟ\u3099\u309a]*", raw):
        if part[0] in ("*", "_"):
            continue
        value = unicodedata.normalize("NFKC", part[0])
        text.append(value)
        offsets.extend([part.start()+1] * len(value))
    return "".join(text), offsets


def product_context(clause, references, sourced=False):
    if re.search(r"群|維持量|を投与|を使|を用い|と比較|推奨", clause):
        return False
    if references and re.search(r"電子添文|添付文書|インタビューフォーム|医療安全情報|package insert", clause, re.I):
        return True
    if not references and not sourced and not re.search(
            r"PMDA|医療安全情報|厚労省|厚生労働省|通知|自主回収|製品回収|回収(?:情報|対象|通知)|ロット.{0,12}回収", clause, re.I):
        return False
    strengths = re.findall(r"\d+(?:\.\d+)?\s*(?:%|mg|mL|μg)", clause, re.I)
    distinction = len(set(strengths)) >= 2 or re.search(r"製剤|剤形|規格|添加物|濃度", clause)
    return (distinction and re.search(r"取り違え|医療安全情報|誤投与|回収", clause)
            or re.search(r"自主回収|製品回収|回収(?:情報|対象|通知)|ロット.{0,12}回収", clause))


def drug_line(raw, number, seen, *, prompt=False, references=False):
    visible = URL.sub(lambda m: " " * len(m[0]), mask_destinations(raw))
    sourced = bool(re.search(r"\]\(https?://|PMDA|医療安全情報|厚労省|厚生労働省|通知", raw, re.I))
    line, cols = normalized(visible)
    for part in re.finditer(r"[^。！？|；]+", line):
        clause = part[0]
        allowed = None
        if not prompt and product_context(clause, references, sourced):
            continue
        for match in DRUG.finditer(clause):
            name = match[0]
            if name not in BRANDS:
                if name not in seen and not prompt:
                    label = re.match(r"\((?:主要|代表|先発)?商品名:\s*([^)]*)\)", clause[match.end():])
                    if label:
                        start = match.end() + label.start(1)
                        allowed = (name, start, start + len(label[1]))
                seen.add(name)
                continue
            generic = BRANDS[name]
            if allowed and allowed[0] == generic and allowed[1] <= match.start() < allowed[2]:
                allowed = None
                continue
            col = cols[part.start() + match.start()]
            hint = "（質問文は一般名のみ）" if prompt else f"（初出のみ「{generic}（主要商品名：{name}）」可）"
            yield f"{number}:{col}: drug-brand: {name} → 一般名「{generic}」を使います{hint}"


def drug_issues(text, *, check_drugs=True):
    seen = set()
    fence = None
    mermaid = references = prompt = tagged = False
    for number, raw in enumerate(text.splitlines(), 1):
        if fence:
            if closes(raw, fence):
                fence = None
                tagged = False
            elif mermaid and not prompt and check_drugs:
                yield from drug_line(raw, number, seen)
            elif prompt:
                if match := re.search(OMISSION, raw):
                    yield f"{number}:{match.start()+1}: incomplete-prompt: 質問は省略せず全文を書いてください"
                for match in re.finditer(RULES["banned-term"], raw):
                    yield f"{number}:{match.start()+1}: banned-term: {match[0]} → {HINTS[match[0]]}"
                if check_drugs:
                    yield from drug_line(raw, number, seen, prompt=True)
            continue
        opening = FENCE.match(raw)
        if opening:
            fence = opening[1]
            info = raw[opening.end():]
            prompt = prompt_info(info) or tagged and bool(TEXT_INFO.fullmatch(info.strip().partition(" ")[0]))
            mermaid = bool(re.search(r"\bmermaid\b", info, re.I))
            continue
        heading = re.match(r"^ {0,3}(#{1,6})\s+(.+)", raw)
        if heading:
            if len(heading[1]) <= 2:
                references = is_sources_heading(heading[2])
        if raw.strip():
            tagged = bool(PROMPT.search(raw))
        if check_drugs:
            yield from drug_line(raw, number, seen, references=references and not heading)


def question_gap(kind, prompt):
    """Name what a 【本文確認】 or 【総合調査】 question still lacks. Empty means nothing obvious is missing."""
    if kind not in ("本文確認", "総合調査"):
        return ""
    prompt = unicodedata.normalize("NFKC", prompt).strip()
    size = len(re.sub(r"\s", "", prompt))
    gaps = [f"{size}字しかなく、具体的な条件がありません（検索語の欄なら、見出しに【検索】と書きます）"] if size < QUESTION_MIN else []
    # A request such as "抄録だけの値と区別して、PMIDを示してください" states no premise.
    premise = REQUEST.sub(lambda m: m[0] if re.search(r"確認済|判明|確定|[分わ]かって", m[0]) else "", re.split(r"\n\s*\n", prompt)[0])
    if not KNOWN.search(premise):
        gaps.append("冒頭に、抄録や公開資料で確定した前提を述べた、依頼とは別の文がありません")
    if not WHERE.search(prompt):
        gaps.append("読む場所（本文、原表、付録、トピック本文など）がありません")
    if not WHAT.search(prompt):
        gaps.append("確かめる項目（内訳、定義、分母、条件の違い、代替策など）がありません")
    return f"【{kind}】の質問を見直してください。" + "。".join(gaps) if gaps else ""


def question_issues(text):
    # A question belongs to the closest label above it: its own line, its heading, or a parent heading.
    fence = label = None
    headings = {}
    for number, raw in enumerate(text.splitlines(), 1):
        if fence:
            if not closes(raw, fence):
                body.append(raw)
                continue
            if gap := question_gap(kind, "\n".join(body)):
                yield f"{start}:1: thin-prompt: {gap}"
            fence = None
            continue
        opening = FENCE.match(raw)
        if opening:
            fence, start, body = opening[1], number, []
            info = raw[opening.end():].strip()
            named = LABEL.findall(info)
            kind = named[-1] if named else label if TEXT_INFO.fullmatch(info.partition(" ")[0]) else None
            continue
        named = LABEL.findall(raw)
        if heading := re.match(r"^ {0,3}(#{1,6})\s", raw):
            level = len(heading[1])
            headings = {k: v for k, v in headings.items() if k < level}
            label = headings[level] = named[-1] if named else headings.get(max(headings, default=0))
        elif named:
            label = named[-1]


def lint(text, check_drugs=None):
    yield from style_issues(text)
    yield from table_issues(text)
    yield from drug_issues(text, check_drugs=bool(MEDICAL.search(text)) if check_drugs is None else check_drugs)
    yield from question_issues(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--profile", choices=("medical", "procurement", "exploratory"))
    parser.add_argument("--audience", choices=("general", "technical", "medical"))
    switches = parser.add_mutually_exclusive_group()
    switches.add_argument("--check-drugs", action="store_true")
    switches.add_argument("--no-drug-check", action="store_true")
    args = parser.parse_args()
    text = args.report.read_text(encoding="utf-8-sig")
    medical = (args.check_drugs or args.profile == "medical" or args.audience == "medical"
               or (args.profile is None and args.audience is None and bool(MEDICAL.search(text))))
    issues = list(lint(text, medical and not args.no_drug_check))
    for issue in issues:
        print(issue)
    return int(bool(issues))


if __name__ == "__main__":
    _core.ensure_utf8_stdio()
    sys.exit(main())
