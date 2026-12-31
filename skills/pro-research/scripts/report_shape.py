"""Who a report is for, what its sections have to cover, and which page each section belongs to.

The wording and the number of headings are free. A section is recognised by the words in its heading, or by a
comment at the end of the heading line when the heading is worded another way:

    ## 3. OSは入れ替えられるか <!-- role: evidence -->
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import unicodedata

import report_lint

# role: (what the reader finds there, words that name it in a heading)
ROLES = {
    "decision": ("判断", "要約|推奨|結論|選定案|判断|要点|まとめ"),
    "comparison": ("比較", "比較|候補|費用|方式の違い|選び分け|選び方|比べ|くらべ|対照"),
    "practice": ("実施と注意", "実施|手順|使い方|試し方|始め方|導入|保守|運用|移行|国内|電子添文"),
    "evidence": ("根拠と反証", "根拠|裏付け|検証結果|測定結果|試験結果|相反|反証|反例|有害事象"),
    "limits": ("限界と未取得", "限界|未取得|未確認|未検証|未解決|制約|調査範囲|調べた範囲|分からな"),
    "next_actions": ("次に確かめること", "追加調査|プロンプト|確認先|次の検証|試用項目|次に確かめ"),
    "sources": ("出典", "出典|参考文献|References"),
}
PAGE_OF = {"decision": "index", "comparison": "comparison", "practice": "comparison", "evidence": "evidence",
           "limits": "sources", "next_actions": "sources", "sources": "sources"}


@dataclass(frozen=True)
class Audience:
    label: str
    required: tuple[str, ...]
    pages: dict[str, str]


def _pages(comparison, evidence):
    return {"index": "概要", "comparison": comparison, "evidence": evidence, "sources": "限界と出典", "records": "記録"}


_COMMON = ("decision", "comparison", "evidence", "limits", "sources")
AUDIENCES = {
    "general": Audience("一般向け", _COMMON, _pages("比較", "根拠")),
    "technical": Audience("技術向け", (*_COMMON, "practice"), _pages("比較と導入", "検証")),
    "medical": Audience("医学向け", (*_COMMON, "practice", "next_actions"), _pages("比較と実施", "根拠")),
}


@dataclass(frozen=True)
class Section:
    line: int
    title: str
    roles: tuple[str, ...]


HEADING = re.compile(r"^ {0,3}## +(\S.*?)\s*#*\s*$")
STATED = re.compile(r"<!--\s*role\s*:\s*([^>]*?)\s*-->")


def roles_of(heading):
    """The roles a heading states in its comment, or the ones its words name."""
    if stated := STATED.search(heading):
        roles = tuple(name.strip() for name in stated[1].split(",") if name.strip())
        if unknown := [name for name in roles if name not in ROLES]:
            raise ValueError(f"見出しの役割 {'、'.join(unknown)} は使えません。{'、'.join(ROLES)}から選びます")
        return roles
    text = unicodedata.normalize("NFKC", heading)
    return tuple(role for role, (_, words) in ROLES.items() if re.search(words, text, re.I))


def sections(text):
    """The second-level headings of a manuscript, outside code blocks and HTML comments."""
    found, fence, in_comment = [], None, False
    for number, line in enumerate(text.splitlines(), 1):
        if fence:
            if report_lint.closes(line, fence):
                fence = None
        elif opening := report_lint.FENCE.match(line):
            fence = opening[1]
        elif in_comment:
            if "-->" in line:
                in_comment = False
        elif line.lstrip().startswith("<!--") and "-->" not in line:
            in_comment = True
        elif heading := HEADING.match(line):
            found.append(Section(number, STATED.sub("", heading[1]).strip(), roles_of(heading[1])))
    return found


def intake_of(work: Path) -> str:
    path = Path(work) / "intake.yaml"
    return path.read_text(encoding="utf-8-sig") if path.is_file() and not path.is_symlink() else ""


DATE = re.compile(r"""(?:調査基準日|基準日|reference_?date)(?:[\s*：:'"=|（(]+|(?:は|が|を|として)[\s*、,'"「『]*)(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})""")


def _plain_inline(text: str) -> str:
    return re.sub(r"[*`~]+|(?<!\w)_+|_+(?!\w)", "", text)


def all_stated_dates(text: str) -> list[str]:
    return ["-".join(part.zfill(2) for part in found.groups()) for found in DATE.finditer(_plain_inline(text))]


def stated_date(text: str) -> str | None:
    dates = all_stated_dates(text)
    return dates[0] if dates else None


def asof_of(work: Path, manuscript: str) -> str | None:
    """The date the research speaks for, as written in the manuscript or in intake.yaml."""
    for text in (manuscript, intake_of(work)):
        if found := stated_date(text):
            return found
    return None


def audience_of(work: Path) -> str:
    """The audience in intake.yaml. Without one, medical and procurement questions are medical, the rest general."""
    intake = intake_of(work)
    stated = re.search(r"(?m)^[ \t]*audience[ \t]*:[ \t]*[\"']?([^\s\"'#]+)", intake)
    if stated:
        if stated[1] not in AUDIENCES:
            raise ValueError(f"intake.yaml の audience は {'、'.join(AUDIENCES)} のどれかです（現在は {stated[1]}）")
        return stated[1]
    return "medical" if has_profile(intake, "medical|procurement") else "general"


def has_profile(intake, names):
    return bool(re.search(rf"(?im)^\s*profiles\s*:[^\n]*(?:\n[ \t]*-[^\n]*)*\b(?:{names})\b", intake))


def problems(found, audience):
    """What the sections still lack for this audience."""
    if not found:
        return ["report.md に第2階層の見出し（##）がありません"]
    issues = []
    covered = {role for section in found for role in section.roles}
    for role in AUDIENCES[audience].required:
        if role not in covered:
            name, words = ROLES[role]
            examples = "」「".join(words.split("|")[:3])
            issues.append(f"report.md に「{name}」の節がありません。見出しに「{examples}」などの語を入れるか、"
                          f"見出しの行の終わりに<!-- role: {role} -->を書きます")
    if "decision" in covered and "decision" not in found[0].roles:
        issues.append(f"report.md:{found[0].line}: 最初の節に判断を置いてください（現在は「{found[0].title}」）")
    return issues


def page_names(roles):
    """The page of each section, from the roles of all sections in order.

    The first section and the decision open the report, whatever else they cover, so the entry page is never empty.
    A heading without a role stays with the section before it. After the decision has been given, a heading that
    only refers to it ("判断の根拠") goes to the page of its other role.
    """
    pages, current, decided = [], "index", False
    for number, section in enumerate(roles):
        rest = [role for role in section if role != "decision"]
        if not number or "decision" in section and not decided:
            current = "index"
        elif section:
            current = PAGE_OF[(rest or section)[0]]
        decided = decided or "decision" in section
        pages.append(current)
    return pages
