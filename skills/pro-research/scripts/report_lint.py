#!/usr/bin/env python3
"""Check reader-facing Markdown without changing it. Columns count Unicode characters."""
import argparse
from pathlib import Path
import re
import sys
import unicodedata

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
J = r"[\u3040-\u30ff\u3400-\u9fff々]"
A = r"[A-Za-z0-9]"
RULES = {
    "circled-number": r"[①-⑳]",
    "banned-term": "|".join(HINTS),
    "internal-id": r"(?<![A-Za-z0-9_])(?:\[\^?[EF]\d+\]|[EF]\d+|state_revision)(?![A-Za-z0-9_])",
    "spacing": rf"(?<={J})[ \t　]+(?={A})|(?<={A})[ \t　]+(?={J})",
    "url-period": r"(?:https?://[^\s<>]+>?|<URL>)。\s*$",
}
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
INLINE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")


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


def style_issues(text):
    fence = None
    references = False
    for number, raw in enumerate(text.splitlines(), 1):
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{" + str(len(fence)) + r",}\s*", raw):
                fence = None
            continue
        opening = FENCE.match(raw)
        if opening:
            fence = opening[1]
            start = number
            continue
        if heading := re.match(r"^ {0,3}#{1,2}\s+(.+)", raw):
            references = bool(REFERENCES.match(normalized(heading[1])[0]))
        line = prose(raw)
        for rule, pattern in RULES.items():
            if rule == "spacing" and (references or line.strip().startswith("|") or line.count("|") >= 2):
                continue
            for m in re.finditer(pattern, line):
                if m[0] == "正本" and re.match(r'^\s*(?:>\s*)?#{1,6}\s+[「『"]', raw):
                    continue
                snippet = raw[max(0, m.start() - 15):m.end() + 25].strip()
                hint = f" → {HINTS[m[0]]}" if rule == "banned-term" else ""
                yield f"{number}:{m.start()+1}: {rule}: {snippet}{hint}"
    if fence:
        yield f"{start}:1: unclosed-fence: コード欄を閉じてください"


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
DRUG = re.compile("|".join(sorted(set(BRANDS) | set(BRANDS.values()), key=len, reverse=True)))
MEDICAL = re.compile(r"要約と推奨|国内電子添文|術式・条件別|【本文確認】|【総合調査】|OpenEvidence|UpToDate", re.I)
PROMPT = re.compile(r"OpenEvidence|UpToDate(?:\s*Expert\s*AI)?|【(?:本文確認|総合調査|検索)】", re.I)
OMISSION = r"(?:上記|上段|前項)と(?:同じ|同一)|段落目は上記"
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
            if re.fullmatch(r" {0,3}" + fence[0] + "{" + str(len(fence)) + r",}\s*", raw):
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
            prompt = tagged or prompt_info(info)
            mermaid = bool(re.search(r"\bmermaid\b", info, re.I))
            continue
        heading = re.match(r"^ {0,3}(#{1,6})\s+(.+)", raw)
        if heading:
            title = normalized(heading[2])[0]
            if len(heading[1]) <= 2:
                references = bool(REFERENCES.match(title))
        if raw.strip():
            tagged = bool(PROMPT.search(raw))
        if check_drugs:
            yield from drug_line(raw, number, seen, references=references and not heading)


def lint(text):
    yield from style_issues(text)
    yield from drug_issues(text, check_drugs=bool(MEDICAL.search(text)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--profile", choices=("medical", "procurement", "exploratory"))
    switches = parser.add_mutually_exclusive_group()
    switches.add_argument("--check-drugs", action="store_true")
    switches.add_argument("--no-drug-check", action="store_true")
    args = parser.parse_args()
    text = args.report.read_text(encoding="utf-8-sig")
    issues = list(style_issues(text))
    medical = args.check_drugs or args.profile == "medical" or (args.profile is None and bool(MEDICAL.search(text)))
    issues.extend(drug_issues(text, check_drugs=bool(medical and not args.no_drug_check)))
    for issue in issues:
        print(issue)
    return int(bool(issues))


if __name__ == "__main__":
    sys.exit(main())
