#!/usr/bin/env python3
"""Deliver one verified report. No research, prompt registration or automatic submission."""
import argparse
from datetime import datetime, timezone
import hashlib
from html import escape, unescape
from html.parser import HTMLParser
from itertools import pairwise
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _core
import figures
import headless
import report_html
from report_html import safe_url
import report_lint
import report_shape
import research_bridge
import research_log
import visual_abstract
from routing_plan import candidate_model_paths, detect_runtime, is_claude_runtime, portable_config_dirs

ALERTS = {"NOTE": "補足", "TIP": "ヒント", "IMPORTANT": "重要", "WARNING": "警告", "CAUTION": "注意"}
HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
LIST = re.compile(r"^( *)([-+*]|\d+[.)])\s+(.*)")
LINK = r'(!?)\[((?:[^\[\]\n]|\[[^\[\]\n]*\])*)\]\(([^\s()]*(?:\([^\s()]*\)[^\s()]*)*)(?:\s+"[^"\n]*")?\)'
ATTRIBUTES = r"""(?:\s+[a-z_:][\w:.-]*\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>`]+))*"""
# FORMATは外しても前後の文がつながるタグ。LAYOUTのタグをただ外すと、前後の数字がくっつく。
FORMAT = "a|b|code|col|colgroup|del|em|font|i|ins|kbd|m(?:ark)|s|small|span|strike|strong|su[bp]|tbody|tfoot|thead|u"
LAYOUT = "blockquote|br|caption|center|details|div|h[1-6r]|img|li|ol|p|pre|script|style|summary|table|td|th|tr|ul"
TAG = rf"<(?P<close>/?)(?P<tag>(?P<format>{FORMAT})|{LAYOUT}){ATTRIBUTES}\s*/?>"
INLINE = re.compile(rf"`([^`\n]+)`|{LINK}" r"|\*\*(.+?)\*\*(?!\*)|__(.+?)__|~~(.+?)~~|\*((?:[^*\n]|\*\*[^*\n]+\*\*)+)\*(?!\*)"
                    r"|<(https?://[^\s<>]+)>|\\([!-/:-@\[-`{-~])|&#?\w+;|<!--(?: |\s*role\s*:[^>]*)-->|" + TAG, re.I)
# URLに使える字。空白、括弧、縦棒、日本語で終わる。re.Iのままだと、範囲に入るケルビン記号のためにkまで外れる。
URL = r"""(?-i:[^\s\x7f-\U0010ffff<>()\[\]{}|\\^`"*])"""
# リンク先に見えるもの。「中央値12[8–15](n=48)」の(n=48)は違うので、角括弧を文字として残す。
TARGET = r"\s*<?(?:[#/~.]|(?!doi:|10\.\d)[^\s()=]*(?:[a-z_]{2}[^\s()=]*/|\.[a-z]))"
TOKEN = re.compile(rf"""
    (?<!`)(`+)(?!`).*?(?<!`)\1(?!`) | \\.                           # コードとエスケープした記号は触らない
    | (?P<comment><!--.*?-->) | {TAG}
    | (?P<url>https?://(?:{URL}|\({URL}*\)|\*(?=[a-z\d%&+/=]))+)
    | (?P<plain>(?-i:(?<![a-z*])\*(?=\d))                           # 遺伝子型の「CYP2C19*2」「*2/*3」
        | (?<=(?<![\da-z.])10)\*\*(?=\d)                           # 「10**9」。「HR**0.75**」は太字
        | (?<![^\s、，,;；（(])\*+(?=[：:])                            # 凡例の「*：P<0.05、**：P<0.01」
        | <(?=[/?]?[a-z]|!)(?!https?://)                            # 「体重<kg>」「SBP<baseline」と、閉じていないコメント
        | (?<!!)\[(?=[^\]]+\]:|[^\]]*\]\((?!{TARGET}))               # 「[1]: 文献名」と「12[8–15](n=48)」
        | (?<!\S)>(?=(?:(?<=[-+*.)]\s>)\s*)?[\d=]))                 # 「>65歳」と、項目の「- > 65歳」
    | (?<![*\\])\*\*(?![\s*])(?P<bold>(?:`[^`]*`|\\.|\*(?!\*)|[^`\\*|])+?)(?<!\s)\*\*(?!\*)
    """, re.I | re.X)


def inline(text):
    out, last = [], 0
    for m in INLINE.finditer(text):
        out.append(escape(text[last:m.start()]))
        if m[1] is not None:
            out.append("<code>" + escape(m[1]) + "</code>")
        elif m[3] is not None:
            label = inline(m[3])
            out.append(label if m[2] else f'<a href="{escape(m[4])}">{label}</a>')
        elif m[9]:
            out.append(f'<a href="{escape(m[9])}">{escape(m[9])}</a>')
        elif body := m[5] or m[6] or m[7] or m[8]:
            tag = "em" if m[8] else "del" if m[7] else "strong"
            out.append(f"<{tag}>{inline(body)}</{tag}>")
        else:
            out.append(escape(m[10]) if m[10] else m[0])
        last = m.end()
    return "".join(out) + escape(text[last:])


def fallback(lines):
    """Block parser for report GFM when Pandoc is unavailable. Output goes through the same allowlist."""
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip():
            continue
        if fence := report_lint.FENCE.match(line):
            j = i
            while i < len(lines) and not report_lint.closes(lines[i], fence[1]):
                i += 1
            code = escape("\n".join(lines[j:i]))
            out.append(f'<pre class="{escape(line[fence.end():].strip())}"><code>{code}</code></pre>')
            i += 1
        elif head := HEADING.match(line):
            level = len(head[1])
            out.append(f"<h{level}>{inline(head[2])}</h{level}>")
        elif line.lstrip().startswith(">"):
            group = [line]
            while i < len(lines) and lines[i].lstrip().startswith(">"):
                group.append(lines[i])
                i += 1
            quote = [re.sub(r"^ *> ?", "", x) for x in group]
            out.append("<blockquote>" + fallback(quote) + "</blockquote>")
        elif i < len(lines) and report_lint.table_head(line, lines[i]):
            names = report_lint.cells(line)
            out.append("<table><thead><tr>" + "".join(f"<th>{inline(v)}</th>" for v in names)
                       + "</tr></thead><tbody>")
            i += 1
            while i < len(lines) and "|" in lines[i]:
                row = (report_lint.cells(lines[i]) + [""] * len(names))[:len(names)]
                out.append("<tr>" + "".join(f"<td>{inline(v)}</td>" for v in row) + "</tr>")
                i += 1
            out.append("</tbody></table>")
        elif item := LIST.match(line):
            tag = "ol" if item[2][0].isdigit() else "ul"
            start = f' start="{int(item[2][:-1])}"' if tag == "ol" else ""
            out.append(f"<{tag}{start}>")
            while True:
                content = [item[3]]
                indent = len(item[1])
                while i < len(lines) and len(lines[i]) - len(lines[i].lstrip()) > indent:
                    content.append(lines[i][min(item.start(3), len(lines[i]) - len(lines[i].lstrip())):])
                    i += 1
                body = inline(content[0]) if len(content) == 1 else fallback(content)
                out.append(f"<li>{body}</li>")
                item = LIST.match(lines[i]) if i < len(lines) else None
                if not item or len(item[1]) != indent or item[2][0].isdigit() != (tag == "ol"):
                    break
                i += 1
            out.append(f"</{tag}>")
        elif re.fullmatch(r" *(?:-{3,}|\*{3,}|_{3,}) *", line):
            out.append("<hr>")
        else:
            parts = [line]
            while i < len(lines) and lines[i].strip() and not (
                    HEADING.match(lines[i]) or LIST.match(lines[i]) or report_lint.FENCE.match(lines[i])
                    or lines[i].lstrip().startswith(">") or "|" in lines[i]):
                parts.append(lines[i])
                i += 1
            out.append("<p>" + inline("\n".join(parts)).replace("  \n", "<br>") + "</p>")
    return "\n".join(out)


def protect(text, docs):
    """Rewrite the inline forms that a Markdown parser would drop, double or fuse."""
    word = re.compile(r"[^\W_]").match

    def swap(m):
        before, after = text[:m.start()][-1:], text[m.end():][:1]
        if m["plain"]:
            return "".join("\\" + c if docs else f"&#{ord(c)};" for c in m[0])
        if m["url"]:
            # 囲まないと、Pandocは直後の「（2020年）を参照」まで宛先に入れ、内蔵の変換はリンクにしない。
            address = m[0].rstrip(".,:;!?'")
            linked = (text.endswith(("](", "<", "[", '"', "'", "="), 0, m.start())
                      or re.match(r"[^\[\]<]*(?:\]\(|</a>)", text[m.end():], re.I))
            return m[0] if docs or linked else f"<{address}>{m[0][len(address):]}"
        if m["bold"]:
            # CommonMarkは「**用量：**5」のように、約物と文字の間にある星印を強調の終わりとみなさない。
            inner = protect(m["bold"], docs)
            opens, closes = word(inner) or not word(before), word(inner[-1:]) or not word(after)
            if opens and closes:
                return f"**{inner}**"
            if not docs:  # 空のコメントを挟むと、強調の境になる。
                return ("" if opens else "<!-- -->") + f"**{inner}**" + ("" if closes else "<!-- -->")
            head, core, tail = re.fullmatch(r"([「『（【〈《]*)(.*?)([」』）】〉》、。：；！？％%:;,.!?]*)", inner).groups()
            return f"{head}**{core}**{tail}" if word(core) and word(core[-1]) else inner
        tag = (m["tag"] or "").lower()
        if not tag or not docs and tag in TAGS | {"br", "hr", "img"}:
            return "" if m["comment"] else m[0]
        if m["format"] and not (tag in ("sub", "sup") and m["close"] and after.isdigit()):
            return "^" if tag == "sup" and not m["close"] else ""
        return "　" if docs else "<br>"
    return TOKEN.sub(swap, text)


def long_comment(line, below):
    """Where a comment opens and how many rows below it ends, or None. Code, an escaped "<!--" and an unclosed comment stay text."""
    for m in TOKEN.finditer(line):
        if m["plain"] == "<" and line.startswith("<!--", m.start()) and line.count("`", 0, m.start()) % 2 == 0:
            fenced = False
            for rows, row in enumerate(below, 1):
                if report_lint.FENCE.match(row):
                    fenced = not fenced  # 図の矢印「-->」は、コメントの終わりではない
                elif "-->" in row and not fenced:
                    return m.start(), rows
                elif not row.strip() and line[:m.start()].strip():
                    break  # 文の途中で始まるコメントは、段落の終わりまでに閉じる
            break
    return None


def prepare_markdown(text, docs=False):
    """Keep code literal. Convert alerts, drop raw tags and prevent remote image imports."""
    rows = [*(figures.as_tables(text) if docs else text).splitlines(), ""]
    lines, fence, nested, listed, hidden = [], None, None, False, 0
    for number, (line, below) in enumerate(pairwise(rows), 1):
        if hidden:  # 前の行で始まったコメントの続き
            hidden -= 1
            if hidden:
                continue
            line = line.partition("-->")[2]
        if fence:
            if report_lint.closes(line, fence):
                fence = None
        elif opening := report_lint.FENCE.match(line):
            fence = opening[1]
            info = line[opening.end():].strip()
            # Pandoc keeps only the first word of an info string.
            if not docs and report_lint.prompt_info(info):
                tag = report_lint.PROMPT.search(info)
                line = fence + ("".join(tag[0].split()) if tag else "prompt")
        else:
            alert = re.match(r"^ {0,3}> *\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(.*)$", line)
            if alert:
                line = ("" if docs else "> ") + "**" + ALERTS[alert[1]] + "** " + alert[2]
            # 引用やリストの中のコード欄、リストの外で4字以上の字下げをした行、行をまたぐ`…`は、書いたとおりに渡す。
            listed = bool(LIST.match(line)) or listed and (not line.strip() or line[0] in " \t")
            code = re.match(r"(?:[ \t>]|[-+*] |\d+[.)] )*(`{3,}|~{3,})", line)
            if code and not (nested and not code[1].startswith(nested)):
                nested = None if nested else code[1]
            elif not nested and (listed or not re.match(r" {4}|\t", line)):
                if "<!--" in line and (comment := long_comment(line, rows[number:])):
                    line, hidden = line[:comment[0]], comment[1]
                if report_lint.table_head(line, below) and lines and lines[-1].strip() and "|" not in lines[-1]:
                    lines.append("")  # 文のすぐ下の表は、Pandocが前の文とつなげて1つの段落にする
                if line.count("`") % 2 == 0:
                    stated = None if docs else report_shape.STATED.search(line)
                    line = protect(line, docs)
                    if stated:  # 役割は見出しと一緒に変換へ渡す。文字の後ろに置くと、見出しのidが変わる。
                        line = re.sub(r"^ {0,3}##(?!#)\s+", lambda m: m[0] + stated[0], line)
            if docs:
                line = re.sub(r"^ {0,3}> ?", "", line)
                line = re.sub(r"!\[([^\]]*)\](?:\([^)]+\)|\[[^\]]*\])?", r"\1", line)
                line = re.sub(r"`[^`]+`|\\.|" + LINK, lambda m: m[2] if m[2] is not None and (
                    m[3].startswith("#") or not safe_url(m[3])) else m[0], line)
        lines.append(line)
    if fence:
        raise ValueError("unclosed-fence: コード欄を閉じてください")
    return "\n".join(lines) + "\n"


HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
TAGS = HEADINGS | set("p strong em del s sub sup ul ol li blockquote pre code a table thead tbody tr th td caption".split())


class Report(HTMLParser):
    """Whitelist generated elements, then derive print, copy and read-back data from the same blocks."""

    def __init__(self, source):
        super().__init__()
        self.stack = [("", {}, [], [])]
        self.ids, self.links, self.keys = set(), [], []
        self.title = self.label = ""
        self.title_block = None
        self.aliases = {}
        self.blocks, self.sections, self.roles = [], [], []
        self.prompts, self.structure, self.figures = [], [], []
        self.header, self.cell, self.stated = [], 0, ""
        md = prepare_markdown(source)
        pandoc = shutil.which("pandoc")
        if pandoc:
            # $5$を数式、[x]をチェック欄、1:100:5を絵文字に変える拡張を外す。知らない拡張を渡すとPandocは止まる。
            known = subprocess.check_output([pandoc, "--list-extensions=gfm"], encoding="utf-8", timeout=60)
            off = re.findall(r"\+(emoji|task_lists|tex_math_dollars|tex_math_gfm)\s", known)
            result = subprocess.run([pandoc, "--from=" + "-".join(["gfm", *off]), "--to=html5", "--wrap=none",
                                     "--no-highlight"], input=md, encoding="utf-8", capture_output=True,
                                    check=True, timeout=60)
            fragment = result.stdout
        else:
            fragment = fallback(md.splitlines())
        self.feed(fragment)
        self.close()
        if len(self.stack) != 1:
            raise ValueError("HTMLの構造を確認してください")

        def resolve(link):
            if link.startswith("#"):
                target = unquote(link[1:])
                return "#" + self.aliases.get(target, target)
            return link

        self.links = [resolve(url) for url in self.links]
        self.blocks = [(tag, re.sub(r'<a href="(#[^"]+)"', lambda m: '<a href="' + escape(resolve(unescape(m[1]))) + '"', markup))
                       for tag, markup in self.blocks]
        self.text = "".join(self.stack[0][3])
        self.missing = [url for url in self.links if url.startswith("#") and unquote(url[1:]) not in self.ids]

    @property
    def wide(self):
        return any("wide-table-section" in markup for _, markup in self.blocks)

    def figure(self, number, *, plain=False):
        """A figure as drawn, or as a table for a print engine that cannot place it."""
        panel = self.figures[number]
        if not plain:
            return panel.draw()
        header, rows = panel.table()
        note = f"<p>{escape(panel.note)}</p>" if panel.note else ""
        return f"<p><strong>{escape(panel.title)}</strong></p>{report_html.table(header, [[escape(cell) for cell in row] for row in rows])}{note}"

    def add(self, markup, text, tag=""):
        self.stack[-1][2].append(markup)
        self.stack[-1][3].append(text)
        if len(self.stack) == 1 and markup.strip():
            self.blocks.append((tag, markup))

    def handle_data(self, data):
        markup = escape(data, quote=False)
        if self.stack[-1][0] == "td":
            markup = re.sub(r"\d+(?:\.\d+)?(?:[～–〜-]\d+(?:\.\d+)?)?(?:[μµm]?g|mL|%)"
                            r"(?:/(?:kg|\d*秒|分|時|h|mL))*", r'<span class="quantity">\g<0></span>', markup)
        self.add(markup, data)

    def handle_comment(self, data):
        self.stated += f"<!--{data}-->"

    def handle_starttag(self, tag, attrs):
        if tag in {"ul", "ol", "table", "blockquote", "hr", "li"}:
            self.label = ""
        if tag == "h2":
            self.stated = ""
        if tag in TAGS:
            self.stack.append((tag, dict(attrs), [], []))
            if tag == "table":
                self.header = []
            elif tag == "tr":
                self.cell = 0
        elif tag in ("hr", "br"):
            self.add(f"<{tag}>", "\n")
        elif tag == "img":
            self.handle_data(dict(attrs).get("alt") or "")

    def heading(self, tag, attrs, inner, text):
        title = " ".join(unicodedata.normalize("NFKC", text).split())
        self.label = title if report_lint.PROMPT.search(title) else ""
        if tag == "h1" and not self.title:
            self.title = text
        bare = re.sub(r"^(?:第?\d+(?:\.\d+)*[.、節)]?\s*)", "", title)
        slug = re.sub(r"[^\w\s-]", "", title).lower().replace(" ", "-")
        ident = re.sub(r"[^\w\s・-]", "", title).lower().replace(" ", "-") or "section"
        unique = ident
        i = 0
        while unique in self.ids:
            i += 1
            unique = f"{ident}-{i}"
        self.ids.add(unique)
        if tag == "h2" and len(self.stack) == 1:
            self.sections.append((unique, text))
            self.roles.append(report_shape.roles_of(text + self.stated))
        aliases = []
        for name in (attrs.get("id"), bare, slug, title, bare.replace(" ", "-"), re.sub(r"[^\w\s-]", "", bare).lower().replace(" ", "-")):
            if name and name not in self.ids:
                self.ids.add(name)
                self.aliases[name] = unique
                aliases.append(f'<span id="{escape(name)}"></span>')
        markup = f'<{tag} id="{escape(unique)}">{"".join(aliases)}{inner}</{tag}>'
        if tag == "h1" and len(self.stack) == 1 and self.title_block is None:
            self.title_block = len(self.blocks)
        return markup

    def table_cell(self, tag, inner, text):
        """A body cell carries its column name, so a narrow screen can show a row as a card. The first cell names the row."""
        number, self.cell = self.cell, self.cell + 1
        if tag == "th":
            self.header.append(text)
            return f'<th scope="col">{inner}</th>'
        if not number and text and len(self.header) > 1:
            return f'<th scope="row">{inner}</th>'
        name = self.header[number] if number < len(self.header) else ""
        return f'<td data-col="{escape(name)}"><div>{inner}</div></td>'

    def code_block(self, attrs, text):
        info = attrs.get("class", "")
        if figures.is_figure(info):
            if len(self.stack) > 1:
                raise ValueError("図（figureのコード欄）は字下げせず、段落と段落の間に置いてください")
            panel = figures.parse(text)
            self.figures.append(panel)
            self.keys.extend(panel.texts)
            return f"<!--figure:{len(self.figures) - 1}-->"
        if not (self.label or report_lint.prompt_info(info)):
            return "<pre><code>" + escape(text, quote=False) + "</code></pre>"
        label, text = research_bridge.prepare_prompt(self.label or info, text)
        code = "<pre><code>" + escape(text, quote=False) + "</code></pre>"
        self.prompts.append(text)
        self.label = ""
        match = re.search(r"OpenEvidence|UpToDate(?:\s*Expert\s*AI)?", label, re.I)
        service = match[0] if match else ""
        if service.lower().endswith("ai"):
            service = "UpToDate Expert AI"
        button = escape(service) + "用をコピー" if service else "プロンプトをコピー"
        return (f'<div class="prompt"><button type="button">{button}</button>'
                f'<output aria-live="polite"></output>{code}</div>')

    def handle_endtag(self, tag):
        if tag not in TAGS or self.stack[-1][0] != tag:
            return
        _, attrs, parts, strings = self.stack.pop()
        inner, text = "".join(parts), "".join(strings)
        value = text.strip()
        if tag in HEADINGS or tag in ("th", "td"):
            self.structure.append((tag, compact(re.sub(r"\\([^\w\s])", r"\1", value))))
        if tag == "li":
            # Nested items have their own checks. PDF extractors may insert bullets between them.
            value = "".join(s for part, s in zip(parts, strings) if not part.startswith(("<ul>", "<ol"))).strip()
        if value and (tag in HEADINGS or tag in ("th", "td", "p", "li")):
            self.keys.append(value)
        markup = f"<{tag}>{inner}</{tag}>"
        if tag in HEADINGS:
            markup = self.heading(tag, attrs, inner, value)
        elif tag in ("th", "td"):
            markup = self.table_cell(tag, inner, value)
        elif tag == "p":
            self.label = value if report_lint.PROMPT.search(value) else ""
        elif tag == "pre":
            info = attrs.get("class", "")
            if value and not (self.label or report_lint.prompt_info(info) or figures.is_figure(info)):
                self.keys.append(value)
            markup = self.code_block(attrs, text)
        elif tag == "a":
            url = attrs.get("href") or ""
            if safe_url(url):
                self.links.append(url)
                markup = f'<a href="{escape(url)}" rel="noreferrer">{inner}</a>'
            else:
                markup = inner
        elif tag == "ol" and (attrs.get("start") or "").isdigit():
            markup = f'<ol start="{int(attrs["start"])}">{inner}</ol>'
        elif tag == "table":
            wide = " wide-table-section" if len(self.header) >= 5 else ""
            markup = f'<div class="table-wrap{wide}" tabindex="0" role="region" aria-label="表（スクロール可能）">{markup}</div>'
        if tag in ("blockquote", "ul", "ol", "table"):
            self.label = ""
        self.add(markup, text, tag)


def compact(text):
    return re.sub(r"[\s\u200b-\u200d\u2060\ufeff]", "", unicodedata.normalize("NFKC", text))


def compare_output(report, pdf, *, require_landscape=True):
    if not pdf.is_file() or not pdf.stat().st_size or not pdf.read_bytes().startswith(b"%PDF-"):
        raise ValueError("PDFが生成されませんでした")
    if require_landscape and report.wide:
        if not (info := shutil.which("pdfinfo")):
            raise ValueError("広い表の向きを確認するにはpdfinfoが必要です")
        result = subprocess.run([info, "-f", "1", "-l", "99999", str(pdf)], timeout=30,
                                capture_output=True, encoding="utf-8", check=True)
        pages = re.findall(r"Page\s+\d+ size:\s+([\d.]+) x ([\d.]+)", result.stdout)
        if not any(float(w) > float(h) for w, h in pages):
            raise ValueError("広い表が横向きになっていません。ブラウザーまたはWeasyPrintを確認してください")
    extractor = shutil.which("pdftotext")
    if not extractor:
        if not require_landscape:
            raise ValueError("LibreOfficeの出力を照合するにはpdftotextが必要です")
        return "size-only"
    result = subprocess.run([extractor, "-raw", str(pdf), "-"], capture_output=True,
                            encoding="utf-8", check=True, timeout=45)
    text = compact(result.stdout)
    missing = [key for key in report.keys + report.prompts if compact(key) not in text]
    if missing:
        # Container-query figures on the same page can appear between the two halves of a page-split block in -raw stream order.
        ordered = compact(subprocess.run([extractor, str(pdf), "-"], capture_output=True,
                                         encoding="utf-8", check=True, timeout=45).stdout)
        missing = [key for key in missing if compact(key) not in ordered]
    # 図の数は短く、別の数の一部にも現れる。12を探すときは、112や1,200の中の12を数えない。さらに本文や表の同じ数で代用させないよう図の範囲内で順に確かめる。
    norm_raw = re.sub(r"[\u200b-\u200d\u2060\ufeff]", "", unicodedata.normalize("NFKC", result.stdout))

    def _fig_token_pattern(tok):
        s = compact(tok)
        if not s:
            return ""
        body = r"\s*".join(map(re.escape, s))
        head = r"(?<!\d)(?<!\d[.,])" if s[0].isdigit() else ""
        tail = r"(?![.,]?\d)" if s[-1].isdigit() else ""
        return head + body + tail

    expected_figs = {}
    for panel in report.figures:
        missing += [number for number in panel.numbers
                    if not re.search(r"(?<!\d)(?<!\d[.,])" + r"\s*".join(map(re.escape, number)) + r"(?![.,]?\d)", norm_raw)]
        if pat := panel.pdf_pattern(_fig_token_pattern):
            expected_figs[pat] = expected_figs.get(pat, 0) + 1
    for pat, needed_count in expected_figs.items():
        found_count = len(re.findall(pat, norm_raw))
        if found_count < needed_count:
            missing.extend(["figure-span"] * (needed_count - found_count))
    if not text or missing:
        raise ValueError(f"PDFの本文・見出し・表・図・質問に欠落があります（{len(missing)}か所）")
    pos = 0
    for _, value in report.structure:
        if not value:
            continue
        pos = text.find(value, pos)
        if pos < 0:
            raise ValueError("PDFの見出し・表の順序またはセル値が原稿と一致しません")
        pos += len(value)
    return "pdftotext"


def run_print_command(command, pdf):
    """Print, and return what the engine wrote to stderr."""
    pdf.unlink(missing_ok=True)
    try:
        return subprocess.run(command, check=True, capture_output=True, timeout=90).stderr
    except subprocess.CalledProcessError as exc:
        error = exc.stderr or b""
        if command[1] == "--presentational-hints" and (exc.returncode == 2 or b"--presentational-hints" in error):
            pdf.unlink(missing_ok=True)
            return subprocess.run([command[0], *command[2:]], check=True, capture_output=True, timeout=90).stderr
        # Chrome can time out during shutdown after printing. Require full verification below.
        if (command[1] == "--headless=new" and exc.returncode == 2 and b"bytes written to file" in error
                and b"Teardown watchdog expired" in error and shutil.which("pdftotext")):
            return error
        raise


def print_pdf(report, page_of, tmp):
    """Print with the first engine whose PDF holds the whole report. Only a browser can place the marks of a figure."""
    pdf = tmp / "print.pdf"
    chrome = headless.browser()
    weasy = shutil.which("weasyprint")
    office = shutil.which("soffice") or shutil.which("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    has_landscape_engine = bool(chrome or weasy)
    commands = []

    def page(folder, *, plain):
        file = tmp / folder / "print.html"
        file.parent.mkdir(exist_ok=True)
        # LibreOffice's HTML importer ignores the print rules that hide the copy buttons and the contents list.
        file.write_text(re.sub(r'(?s)<button type="button">[^<]*</button>|<nav\b.*?</nav>', "", page_of(plain=plain)), encoding="utf-8")
        return file

    if chrome:
        drawn = page("drawn", plain=False)
        commands.extend([*command, "--no-pdf-header-footer", f"--print-to-pdf={pdf}", drawn.as_uri()]
                        for command in headless.launches(chrome, tmp))
    if weasy or office:
        written = page("plain", plain=True)
    if weasy:
        commands.append([weasy, "--presentational-hints", str(written), str(pdf)])
    if office:
        commands.append([office, "--headless", "-env:UserInstallation=" + (tmp / "office").as_uri(),
                         "--convert-to", "pdf", "--outdir", str(tmp), str(written)])
    problem, primary_problem, said = ValueError("PDFの作成にはChrome、Edge、Chromium、WeasyPrint、LibreOfficeのいずれかが必要です"), None, b""
    for command in commands:
        if "--no-sandbox" in command and not headless.may_drop_sandbox(said):
            continue
        try:
            if command[0] == office and sys.platform == "darwin":
                # Headless LibreOffice can preserve Japanese text but draw empty boxes in a fresh profile.
                fonts = tmp / "office/user/fonts"
                for weight in (3, 6):
                    source = Path("/System/Library/Fonts") / f"ヒラギノ角ゴシック W{weight}.ttc"
                    if source.is_file() and not (fonts / source.name).exists():
                        fonts.mkdir(parents=True, exist_ok=True)
                        (fonts / source.name).symlink_to(source)
            said = run_print_command(command, pdf)
            check = compare_output(report, pdf, require_landscape=has_landscape_engine)
            if not has_landscape_engine and report.wide:
                check += "-portrait-fallback"
            return pdf.read_bytes(), check
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            if command[0] != office and isinstance(exc, ValueError):
                primary_problem = exc
            problem = primary_problem if command[0] == office and primary_problem is not None else exc
            if getattr(exc, "cmd", None) == command:  # the engine itself failed, not pdfinfo or pdftotext
                said = exc.stderr
    raise problem


FOLDER = "application/vnd.google-apps.folder"
DOCUMENT = "application/vnd.google-apps.document"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def google_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", value):
        raise ValueError("Googleの対象IDを確認できません")
    return value


RATE_LIMIT = re.compile(r"rateLimitExceeded|userRateLimitExceeded|RATE_LIMIT_EXCEEDED|Quota exceeded|429", re.I)
AUTH_ERROR = re.compile(r"no credentials|not logged in|needs authentication|unauth|401", re.I)
BLOCKED = re.compile(r"violates the current security policy|no credentials found|needs authentication|not logged in", re.I)


def error_output(exc):
    return (exc.stderr or "") + "\n" + (exc.stdout or "")


def readonly_command(binary, *args, output=None):
    delays = iter(os.environ.get("PRO_RESEARCH_RETRY_DELAYS", "2,5,12").split(","))
    command = [binary, "readonly", *args, *(["--output", str(output)] if output else ["--json"])]
    while True:
        if output:
            output.unlink(missing_ok=True)
        try:
            result = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=120, check=True)
            return result.stdout if output else json.loads(result.stdout)
        except subprocess.CalledProcessError as exc:
            delay = next(delays, "")
            if not delay or not RATE_LIMIT.search(error_output(exc)):
                raise
            time.sleep(float(delay))


def email(record):
    if isinstance(record, str):
        return record.strip().casefold()
    if isinstance(record, dict):
        return email(record.get("emailAddress") or record.get("email") or record.get("account"))
    return ""


def state_paths(filename):
    for root in portable_config_dirs():
        yield root / filename
        yield root / "state" / filename


def google_binary(name):
    return os.environ.get(name.upper() + "_BIN") or shutil.which(name) or name


def expected_account(args):
    for value in (args.account, os.environ.get("PRO_RESEARCH_GOOGLE_ACCOUNT"), os.environ.get("AGY_ACCOUNT")):
        if account := email(value):
            return account
    for filename, key in (("config.json", "googleAccount"), ("google-auth.json", "account")):
        for path in state_paths(filename):
            if path.is_file() and (account := email(research_bridge.read_json(path).get(key))):
                return account
    return ""


def folder_config():
    explicit = os.environ.get("PRO_RESEARCH_MODELS_FILE")
    paths = candidate_model_paths(explicit) + list(state_paths("models.json"))
    config = {}
    for path in dict.fromkeys(paths):
        if not path.is_file() or path.is_symlink():
            continue
        research = research_bridge.read_json(path).get("research", {})
        for key in ("reportDriveFolderId", "reportDriveFolderName"):
            if value := (research.get(key) or "").strip():
                config.setdefault(key, value)
        if config:
            break
    return config


def comparable_doc_text(text):
    text = re.sub(r"[\ufeff\u200b-\u200d\u2060]", "", unicodedata.normalize("NFKC", text))
    lines = []
    for line in text.splitlines():
        if re.match(r"^\s*(?:`{3,}|~{3,})", line):
            continue
        if re.fullmatch(r"\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*", line):
            continue
        line = re.sub(r"\[([^\]\n]+)\]\((?:[^()\n]|\([^()\n]*\))*\)", r"\1", line)
        line = re.sub(r"^\s*(?:#{1,6}|[+*-]|\d+\\?[.)])\s+", "", line)
        lines.append(line)
    return re.sub(r"[\s*_\\`|~>#•●○◦▪■-]", "", "".join(lines))


def verify_export(prepared, expected, exported):
    actual = Report(re.sub(r"[\ufeff\u200b-\u200d\u2060]", "", exported))
    text = comparable_doc_text(exported)

    def links(urls):
        return {unquote(url.replace("\\", "")).rstrip("/") for url in urls if not url.startswith("#")}

    found = links(actual.links) | links(re.findall(r"https?://[^\s)>]+", exported))
    has_tables = any(tag in ("td", "th") for tag, _ in actual.structure)
    if (not text or comparable_doc_text(prepared) != text or not links(expected.links) <= found
            or any(comparable_doc_text(value) not in text for _, value in expected.structure if value)
            or (has_tables and actual.structure != expected.structure)):
        raise ValueError("Googleドキュメントの本文・出典が一致しません。再作成せず既存文書を確認してください")


class Docs:
    def __init__(self, args, account):
        self.docs, self.drive, self.account = args.gdocs_bin, args.gdrive_bin, account
        selected = args.folder_id or os.environ.get("PRO_RESEARCH_GDOC_FOLDER_ID")
        config = {} if selected else folder_config()
        selected = selected or config.get("reportDriveFolderId")
        name = None
        if not selected:
            name = args.folder_name or config.get("reportDriveFolderName") or "調査レポート"
            matches = readonly_command(self.drive, "search", "--name-exact", name, "--parent-id", "root")
            if isinstance(matches, dict):
                if matches.get("nextPageToken"):
                    raise ValueError("同名フォルダの候補が複数あります。--folder-idを指定してください")
                matches = matches.get("files", matches.get("items", matches.get("results", [])))
            folders = [item for item in matches if item.get("name") == name and item.get("mimeType") == FOLDER]
            if not folders:
                raise ValueError(f"保存先が一つに定まりません。マイドライブ直下に本人専用の「{name}」フォルダを作成するか、--folder-idを指定してください")
            if len(folders) != 1:
                raise ValueError("保存先が一つに定まりません。本人専用の--folder-idを指定してください")
            selected = folders[0].get("id")
        self.folder = google_id(selected)
        folder = self.info(self.folder, FOLDER)
        if name and folder.get("name") != name:
            raise ValueError("検索後に保存先の名前が変わりました")

    def info(self, item_id, mime):
        data = readonly_command(self.drive, "info", google_id(item_id))
        item = data.get("file", data)
        owners = item.get("owners") or []
        if (item.get("id") != item_id or item.get("mimeType") != mime or item.get("trashed")
                or item.get("shared") or item.get("driveId") or item.get("ownedByMe") is False
                or not isinstance(owners, list) or len(owners) != 1 or owners[0].get("me") is False):
            raise ValueError("対象の形式・所有者・非共有・ゴミ箱外を確認できません")
        owner = email(owners[0])
        if "@" not in owner or (self.account and owner != self.account):
            raise ValueError("保存先の所有者と本人のアカウントが一致しません")
        self.account = owner
        if mime == DOCUMENT and item.get("parents") != [self.folder]:
            raise ValueError("文書の保存先が一致しません")
        data = readonly_command(self.drive, "permissions", item_id)
        permissions = data.get("permissions") if isinstance(data, dict) else data
        if (not isinstance(permissions, list) or len(permissions) != 1 or permissions[0].get("role") != "owner"
                or permissions[0].get("type") != "user" or permissions[0].get("deleted")
                or email(permissions[0]) != self.account or (isinstance(data, dict) and data.get("nextPageToken"))):
            raise ValueError("閲覧権限が本人だけと確認できません")
        return item

    def export(self, doc_id, tmp):
        target = tmp / "readback.md"
        raw = readonly_command(self.docs, "export", doc_id, "--format", "md", output=target)
        if target.is_file():
            return target.read_text(encoding="utf-8-sig")
        if raw.strip().startswith("{"):
            data = json.loads(raw)
            return data.get("markdown") or data.get("text") or ""
        return raw

    def import_markdown(self, args):
        result = subprocess.run([self.docs, "mutate", "import-md", *args, "--json"],
                                capture_output=True, encoding="utf-8", timeout=120, check=True)
        try:
            data = json.loads(result.stdout)
        except ValueError:
            data = None
        if isinstance(data, dict):
            doc_id = (data.get("documentId") or data.get("document_id") or data.get("id")
                      or (data.get("document") or {}).get("documentId"))
            if doc_id:
                return google_id(doc_id)
        link = re.search(r"docs\.google\.com/document/d/([A-Za-z0-9_-]{10,120})(?![\w-])", result.stdout)
        if not link:
            raise ValueError("作成結果から文書IDを取得できません。--verify-doc-idで照合してください")
        return link[1]

    def deliver(self, delivery, tmp, prepared, verify_id):
        expected = Report(prepared)
        manifest = delivery.manifest
        receipts = manifest.setdefault("documents", [])
        key = dict(source_sha256=delivery.sha, folder_id=self.folder, account=self.account)
        previous = next((r for r in receipts if all(r.get(k) == v for k, v in key.items())), None)
        pending = manifest.get("pending_gdoc")
        if pending and (pending["folder_id"] != self.folder or pending["source_sha256"] != delivery.sha
                        or pending.get("account", self.account) != self.account):
            raise ValueError("前回の作成結果が未確認です。元の原稿・保存先・アカウントで照合してください")
        if verify_id is not None:
            doc_id = google_id(verify_id)
            if pending and pending.get("document_id", doc_id) != doc_id:
                raise ValueError("保留中の文書IDと一致しません")
        elif pending:
            if not pending.get("document_id"):
                raise ValueError("前回の作成結果が未確認です。--verify-doc-idで照合してください")
            doc_id = pending["document_id"]
        elif previous:
            doc_id = previous["document_id"]
        else:
            document = tmp / "report.gdoc.md"
            _core.atomic_write_text(document, prepared)
            args = [str(document), "--title", delivery.title, "--auto-fit-tables",
                    "--render-diagrams=false", "--render-math=false", "--folder", self.folder]
            # Only a definite pre-network rejection permits another import.
            pending = manifest["pending_gdoc"] = dict(key)
            delivery.save()
            try:
                doc_id = self.import_markdown(args)
            except subprocess.CalledProcessError as exc:
                message = error_output(exc)
                if not BLOCKED.search(message):
                    raise
                manifest.pop("pending_gdoc", None)
                delivery.save()
                if "violates the current security policy" in message.lower():
                    grant = re.search(r"gdocs\.[A-Za-z_]+\([^)\n]*\)", message)
                    hint = f"（{grant[0]}）" if grant else ""
                    raise ValueError(f"セキュリティポリシーで取込前に停止しました{hint}。Antigravityでgdocsの書き込みを許可してから再実行してください") from exc
                raise ValueError("取込前に停止しました。" + delivery.google_fallback(prepared, verify_id)) from exc
            pending["document_id"] = doc_id
            delivery.save()
        meta = self.info(doc_id, DOCUMENT)
        exported = self.export(doc_id, tmp)
        verify_export(prepared, expected, exported)
        receipt = dict(key, document_id=doc_id, url=f"https://docs.google.com/document/d/{doc_id}/edit",
                       version=meta.get("version"), export_sha256=digest(exported.encode()))
        if previous:
            receipts.remove(previous)
        receipts.append(receipt)
        manifest.pop("pending_gdoc", None)
        manifest["gdoc"] = receipt
        delivery.record("gdoc", receipt)


def names(target):
    """The name asked for, then the same name with 2, 3 and so on. Nothing is ever replaced."""
    for serial in range(1, 10000):
        dest = target if serial == 1 else target.with_name(f"{target.stem}-{serial}{target.suffix}")
        if dest.is_symlink():
            raise ValueError("リンク先には保存しません")
        yield dest
    raise ValueError("利用可能な別名がありません")


def publish(staged, dest):
    """Create dest from staged. An existing file is never replaced (FileExistsError)."""
    try:
        os.link(staged, dest)
    except OSError:
        # exFAT、SMB、FUSEはハードリンクを作れない。新規作成に限る複写で代え、途中で失敗したら残さない。
        output = dest.open("xb")
        try:
            with output:
                output.write(staged.read_bytes())
        except OSError:
            dest.unlink()
            raise


def publish_file(target, data):
    for dest in names(target):
        if dest.exists():
            if dest.is_file() and dest.read_bytes() == data:
                return dest
            continue
        with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
            staged = Path(folder) / "output"
            _core.atomic_write_bytes(staged, data)
            try:
                publish(staged, dest)
            except FileExistsError:
                continue
        return dest


def publish_folder(target, files):
    """Put all files there at once, in a folder that is complete from the moment it has its name."""
    for dest in names(target):
        if dest.exists():
            # Finderなどが足す隠しファイルは、本人の変更ではないので数えない。
            found = {p.name: p for p in dest.iterdir() if not p.name.startswith(".")} if dest.is_dir() else {}
            if found.keys() == files.keys() and all(p.is_file() and p.read_bytes() == files[name] for name, p in found.items()):
                return dest
            continue
        with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
            staged = Path(folder) / "pages"
            staged.mkdir(mode=0o700)
            for name, data in files.items():
                _core.atomic_write_bytes(staged / name, data)
            try:
                staged.rename(dest)
            except OSError:
                if not dest.exists():
                    raise
                continue
        return dest


def is_work_dir(report_path_or_dir):
    path = Path(report_path_or_dir)
    return path.is_dir() or any(
        (path.parent / name).exists() for name in ("ledger", "authority-map.yaml", "intake.yaml"))


def require_verified(work, sha):
    import verify_work

    try:
        result = research_bridge.read_json(work / "verification.json")
    except (OSError, ValueError):
        result = {}
    if (result.get("ok") is not True or result.get("report_sha256") != sha
            or result.get("input_hashes") != verify_work.input_hashes(work)):
        result = verify_work.verify_work(work, offline=True, refresh_biblio=False)
    if not result["ok"]:
        raise ValueError("\n".join(result["errors"]))
    if result["report_sha256"] != sha:
        raise ValueError("検証中に report.md が変わりました。再検証してください")
    return result


FILES = {"html-pages": "report", "md": "report.plain.md", "visual-html": "visual-abstract.html", "visual-image": "visual-abstract.png"}


class Delivery:
    """One research folder, or one manuscript on its own: what was checked, how it is laid out, what was written."""

    def __init__(self, path, *, title=None, audience=None, verify=False, draft=False, body=True, spec=None):
        self.path, self.work, self.draft = path, path.parent, draft
        self.raw = path.read_bytes() if path.is_file() and not path.is_symlink() else b""
        self.sha = digest(self.raw) if self.raw else None
        self.verification = require_verified(self.work, digest(self.raw)) if verify else None
        self.source = self.raw.decode("utf-8-sig")
        self.audience = report_shape.audience_of(self.work)
        if audience and audience != self.audience:
            if (self.work / "intake.yaml").exists():
                raise ValueError(f"intake.yamlの読み手は{self.audience}です。変えるときはintake.yamlのaudienceを直して検証し直してください")
            self.audience = audience
        self.asof = report_shape.asof_of(self.work, self.source)
        self.view = self.visual = None
        if body:
            if not self.source.strip():
                raise ValueError("原稿が空です" if path.exists() else "report.mdがありません")
            self.view = Report(self.source)
            if self.view.missing:
                raise ValueError("節リンクの移動先を確認できません")
            self.title = title or self.view.title or path.stem
        if spec:
            self.visual = visual_abstract.parse(spec.read_text(encoding="utf-8-sig"), audience=self.audience, asof=self.asof)
            self.visual_sha = digest(spec.read_bytes())
        self.file = self.work / "delivery-manifest.json"
        self.manifest = research_bridge.read_json(self.file) if self.file.exists() else {}
        if self.manifest.get("source_sha256") != self.sha:
            self.manifest.pop("gdoc", None)
            self.manifest["outputs"] = {}
        self.manifest.setdefault("outputs", {})
        self.manifest.update(source_sha256=self.sha, reference_date=self.asof,
                             rendered_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        self.results = {}

    def save(self):
        _core.atomic_write_json(self.file, self.manifest)

    def record(self, kind, entry):
        self.results[kind] = entry
        self.manifest["outputs"][kind] = entry
        self.save()

    def target(self, kind, out):
        """Where an output goes. The manuscript and the record are never a destination."""
        target = out or (self.path if kind == "md" and not self.view.figures else self.work / FILES.get(kind, "report." + kind))
        target = target.expanduser().absolute()
        target = target.parent.resolve() / target.name
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        inputs = {self.file, self.work / visual_abstract.FILE} | ({self.path} if kind != "md" or self.view.figures else set())
        if target.resolve() in inputs:
            raise ValueError("出力先に原稿や変換記録を指定できません")
        return target

    def local(self, kind, data, out=None, **extra):
        dest = publish_file(self.target(kind, out), data)
        self.record(kind, dict(path=str(dest), sha256=digest(data), source_sha256=self.sha, **extra))

    def kept(self, kind, page):
        """An earlier output made from the same page, if nobody has changed it since. PDF and PNG take a browser to make."""
        entry = self.manifest["outputs"].get(kind, {})
        path = Path(entry.get("path", ""))
        same = entry.get("page_sha256") == digest(page.encode()) and path.is_file() and not path.is_symlink()
        return entry if same and digest(path.read_bytes()) == entry.get("sha256") else None

    def layout(self, *, plain=False):
        return report_html.Layout(self.view, title=self.title, audience=self.audience, asof=self.asof, draft=self.draft, plain=plain)

    def single(self, *, plain=False):
        return self.layout(plain=plain).single()

    def markdown(self, out):
        """The manuscript itself. One with figures is written again with tables in their place, for a reader without this renderer."""
        self.local("md", figures.as_tables(self.source).encode() if self.view.figures else self.raw, out)

    def pdf(self, out, tmp):
        page, target = self.single(), self.target("pdf", out)
        kept = self.kept("pdf", page)
        better = kept and kept.get("verification", "").endswith("-portrait-fallback") and (headless.browser() or shutil.which("weasyprint"))
        if kept and not better and Path(kept["path"]) == target:
            self.record("pdf", kept)
            return
        data, check = print_pdf(self.view, self.single, tmp)
        self.local("pdf", data, out, page_sha256=digest(page.encode()), verification=check)

    def sheet(self, kinds):
        """The one-page abstract as {kind: bytes}, with the page they were made from."""
        size = visual_abstract.fit(self.visual) if headless.browser() else None
        if size is None and "visual-image" in kinds:
            raise ValueError(headless.MISSING)
        page = visual_abstract.compose(self.visual, fit=size or 1, draft=self.draft)
        made = {"visual-html": page.encode()}
        if "visual-image" in kinds:
            kept = self.kept("visual-image", page)
            made["visual-image"] = Path(kept["path"]).read_bytes() if kept else visual_abstract.photograph(page)
        details = dict(source_sha256=self.visual_sha, page_sha256=digest(page.encode()), fit=size or "未確認（ブラウザーなし）")
        return {kind: made[kind] for kind in kinds}, details

    def visuals(self, kinds, out):
        made, details = self.sheet(kinds)
        for kind, data in made.items():
            dest = publish_file(self.target(kind, out and out / FILES[kind] if out and (out.is_dir() or len(kinds) > 1) else out), data)
            self.record(kind, dict(path=str(dest), sha256=digest(data), **details))

    def pages(self, out, kinds):
        """The report as a folder of pages. The one-page abstract goes in the same folder when it is made together."""
        made, details = self.sheet(kinds) if kinds else ({}, {})
        labels = {"visual-html": "1枚で見る", "visual-image": "1枚図の画像"}
        extras = [(FILES[kind], labels[kind]) for kind in made]
        gates = (self.verification or {}).get("gates", {})
        records = research_log.page(self.work, gates, self.source) if (self.work / "ledger").is_dir() else ""
        pages = self.layout().pages(records, extras=extras)
        if "visual-html" in made:
            back = '<a href="index.html">本文を読む</a>'
            made["visual-html"] = visual_abstract.compose(self.visual, fit=details["fit"] if isinstance(details["fit"], (int, float)) else 1,
                                                          draft=self.draft, back=back).encode()
        files = {name: page.encode() for name, page in pages.items()} | {FILES[kind]: data for kind, data in made.items()}
        report_html.check_links(files)
        dest = publish_folder(self.target("html-pages", out), files)
        hashes = {name: digest(data) for name, data in files.items()}
        self.record("html-pages", dict(path=str(dest / "index.html"), folder=str(dest), files=hashes, source_sha256=self.sha))
        for kind in made:
            self.record(kind, dict(path=str(dest / FILES[kind]), sha256=hashes[FILES[kind]], **details))

    def google_fallback(self, prepared, verify_id, *, claude_runtime=False):
        self.local("gdoc.md", prepared.encode())
        if "html" not in self.results:
            self.local("html", self.single().encode())
        markdown = Path(self.results["gdoc.md"]["path"]).name
        html = Path(self.results["html"]["path"]).name
        reason = ("Claude環境ではGoogleドキュメントを直接作成せず、" if claude_runtime else
                  "Googleの認証と保存先を確認できません。")
        message = f"{reason}取込用の{markdown}と{html}を保存しました。"
        if (self.manifest.get("pending_gdoc") or verify_id is not None or
                any(item["source_sha256"] == self.sha for item in self.manifest.get("documents", []))):
            return message + "再作成せず、元の文書を照合してください。"
        return message + ('Googleドキュメントは未作成です。原稿をAntigravityに渡し、'
                          'render_report.py "<work_dir>/report.md" --format gdoc を1回実行すると、'
                          '再調査せず本人専用の「調査レポート」に作成できます。')

    def google(self, args, tmp):
        prepared = prepare_markdown(self.source, docs=True)
        if is_claude_runtime():
            raise ValueError(self.google_fallback(prepared, args.verify_doc_id, claude_runtime=True))
        self.manifest.pop("gdoc", None)
        self.manifest["outputs"].pop("gdoc", None)
        self.save()
        account = expected_account(args)
        try:
            result = subprocess.run([args.gdocs_bin, "auth", "status", "--json"], capture_output=True,
                                    encoding="utf-8", timeout=120, check=True)
            auth = json.loads(result.stdout)
        except OSError as exc:
            raise ValueError(self.google_fallback(prepared, args.verify_doc_id)) from exc
        except (ValueError, subprocess.SubprocessError):
            auth = {}
        authenticated = isinstance(auth, dict) and auth.get("authenticated") is True
        # Antigravity's exebox proxy can authorize Drive even when the CLI reports no login.
        if not authenticated and detect_runtime() != "agy":
            raise ValueError(self.google_fallback(prepared, args.verify_doc_id))
        if authenticated and "@" in (hint := email(auth)):
            if account and hint != account:
                raise ValueError("認証中のアカウントと本人のアカウントが一致しません")
            account = hint
        docs = None
        try:
            docs = Docs(args, account)
            docs.deliver(self, tmp, prepared, args.verify_doc_id)
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError) as exc:
            message = error_output(exc) if isinstance(exc, subprocess.CalledProcessError) else ""
            if docs is not None and not (isinstance(exc, subprocess.CalledProcessError)
                                         and exc.cmd[1] == "readonly" and AUTH_ERROR.search(message)):
                raise
            if RATE_LIMIT.search(message):
                raise ValueError("Googleドライブの読み取り回数が上限に達しました。時間をおいて再実行してください") from exc
            if authenticated and not AUTH_ERROR.search(message):
                raise
            reason = str(exc) if type(exc) is ValueError else ""
            raise ValueError(reason + self.google_fallback(prepared, args.verify_doc_id)) from exc


ALIASES = {"pages": "html-pages", "ページ別": "html-pages", "markdown": "md", "マークダウン": "md", "google-doc": "gdoc", "googledoc": "gdoc",
           "googleドキュメント": "gdoc", "グーグルドキュメント": "gdoc"}
VISUALS = {"html": ["visual-html"], "image": ["visual-image"], "both": ["visual-html", "visual-image"], None: []}


def arguments():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("source", type=Path, help="調査フォルダ、report.md、visual-abstract.jsonのどれか")
    parser.add_argument("--format", action="append", default=[], help="本文の形式：html-pages（既定）、html、pdf、md、gdoc。読点でつなげて複数も可")
    parser.add_argument("--visual", choices=("html", "image", "both"), help="1枚図の形式。--formatを付けなければ1枚図だけを作る")
    parser.add_argument("--audience", choices=tuple(report_shape.AUDIENCES), help="intake.yamlのない原稿の読み手")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--title")
    parser.add_argument("--folder-id")
    parser.add_argument("--folder-name")
    parser.add_argument("--account")
    parser.add_argument("--verify-doc-id")
    parser.add_argument("--gdocs-bin", default=google_binary("gdocs"))
    parser.add_argument("--gdrive-bin", default=google_binary("gdrive"))
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--allow-unverified", action="store_true", help="未検証の作業原稿を試しに変換する")
    args = parser.parse_args()
    alone = args.source.suffix.lower() == ".json"
    # claude.aiの会話では、フォルダを開けず、渡したファイルを1つずつ見る。
    usual = [] if args.visual or alone else ["html" if Path("/mnt/skills").is_dir() else "html-pages"]
    names = ("".join(part.lower().split()) for raw in args.format or usual
             for part in re.split("[,、]", unicodedata.normalize("NFKC", raw)))
    args.format = list(dict.fromkeys(ALIASES.get(name, name) for name in names))
    if set(args.format) - {"html-pages", "html", "pdf", "md", "gdoc"}:
        parser.error("--format html-pages|html|md|pdf|gdoc を指定してください")
    if args.verify_doc_id is not None and "gdoc" not in args.format:
        parser.error("--verify-doc-idには--format gdocが必要です")
    if alone and args.format:
        parser.error("1枚図の原稿から作れるのは--visual html|image|bothだけです")
    args.visual = VISUALS["both" if alone and not args.visual else args.visual]
    return args


def main():
    args = arguments()
    source = args.source.expanduser()
    path = source.resolve()
    work = is_work_dir(source) or is_work_dir(path)
    verify = work and not args.allow_unverified
    if path.is_dir():
        path = path / "report.md"
    spec = path if path.suffix.lower() == ".json" else path.with_name(visual_abstract.FILE)
    path = path.with_name("report.md") if path == spec else path
    delivery, error = None, ""
    try:
        if source.is_symlink() or path.is_symlink() or path.suffix.lower() != ".md" or args.format and not path.is_file():
            raise ValueError("report.mdまたは原稿のあるフォルダを指定してください")
        if args.visual and (spec.is_symlink() or not spec.is_file()):
            raise ValueError(f"1枚図の原稿{visual_abstract.FILE}がありません")
        if args.visual and work and spec.name != visual_abstract.FILE:
            raise ValueError(f"調査フォルダの1枚図は、原稿の名前を{visual_abstract.FILE}にします")
        with _core.topic_lock(path.parent / ".delivery.lock", timeout=120):
            delivery = Delivery(path, title=args.title, audience=args.audience, verify=verify, draft=work and not verify,
                                body=bool(args.format), spec=spec if args.visual else None)
            with tempfile.TemporaryDirectory(dir=path.parent) as directory:
                tmp, several = Path(directory), len(args.format) + bool(args.visual) > 1

                def out(kind):
                    return args.out / FILES.get(kind, "report." + kind) if args.out and (args.out.is_dir() or several) else args.out

                for kind in args.format:
                    if kind == "html-pages":
                        delivery.pages(out(kind), args.visual)
                    elif kind == "html":
                        delivery.local(kind, delivery.single().encode(), out(kind))
                    elif kind == "pdf":
                        delivery.pdf(out(kind), tmp)
                    elif kind == "md":
                        delivery.markdown(out(kind))
                if args.visual and "html-pages" not in args.format:
                    delivery.visuals(args.visual, args.out)
                if "gdoc" in args.format:
                    delivery.google(args, tmp)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError, AttributeError) as exc:
        error = str(exc) if isinstance(exc, ValueError) else "変換に失敗しました。出力先と使用するコマンドの状態を確認してください"
        if delivery and delivery.manifest.get("pending_gdoc"):
            error += " Googleでの作成結果は未確認です。再作成せずDriveで照合してください"
    outputs = delivery.results if delivery else {}
    if error and args.json and verify:
        print(error, file=sys.stderr)
    if args.json:
        payload = dict(ok=not error, outputs=outputs, error=error,
                       missing_anchors=delivery.view.missing if delivery and delivery.view else [])
        if delivery and delivery.verification:
            payload["pubmed_live_verify"] = ((delivery.verification.get("gates") or {}).get("bibliography") or {}).get("pubmed_live_verify")
        print(json.dumps(payload, ensure_ascii=False))
    else:
        for item in outputs.values():
            print(item.get("url") or item["path"])
        if error:
            print(error, file=sys.stderr)
    return int(bool(error))


if __name__ == "__main__":
    os.umask(0o077)
    _core.ensure_utf8_stdio()
    sys.exit(main())
