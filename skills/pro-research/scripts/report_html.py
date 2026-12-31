"""Lay out a parsed report: one HTML file, or a folder of pages that link to each other. No network, no fonts to load."""
from __future__ import annotations

from functools import partial
from html import escape, unescape
from html.parser import HTMLParser
import re
from urllib.parse import unquote, urlsplit

import figures
import report_shape

POLICY = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'")
# 色はデジタル庁デザインシステムの段。文字は背景との対比が4.5対1以上、図の印は互いの見分けを確かめた4色。
PALETTE = {
    "medical": "--deep:#003741;--main:#006173;--other:#ac3e00;--fade:#e9f7f9;--k0:#008da6;--k0-ink:#000;--k1:#c74700;--k2:#8843e1;--k3:#927200",
    "technical": "--deep:#000060;--main:#0017c1;--other:#ac3e00;--fade:#e8f1fe;--k0:#264af4;--k0-ink:#fff;--k1:#c74700;--k2:#8843e1;--k3:#927200",
    "general": "--deep:#541e00;--main:#ac3e00;--other:#0017c1;--fade:#fff3ea;--k0:#c74700;--k0-ink:#fff;--k1:#264af4;--k2:#927200;--k3:#8843e1",
}
BASE_CSS = """
:root{color-scheme:light only;--ink:#1a1a1a;--muted:#4d4d4d;--paper:#ffffff;--line:#b3b3b3;--thin:#e6e6e6;--link:#00118f;--visited:#8b008b;--floor:14px;--sans:"Noto Sans JP","Hiragino Sans","Hiragino Kaku Gothic ProN","Yu Gothic","Meiryo",sans-serif;--num:"Helvetica Neue",Arial,"Hiragino Sans",sans-serif}
*{box-sizing:border-box;min-width:0}
html,body,header,main,footer,nav,article,aside,figure,figcaption,section,div,h1,h2,h3,h4,h5,h6,p,table,thead,tbody,tr,td,th,caption,ul,ol,li,dl,dt,dd,pre,code,blockquote,details,summary,small,span,strong,b,em,del,s,sub,sup,a,button,output,textarea{color:var(--fg,var(--ink));background-color:var(--bg,var(--paper));margin:0}
html{font:16px/1.7 var(--sans);letter-spacing:.02em;overflow-wrap:anywhere;line-break:strict;-webkit-text-size-adjust:100%;text-size-adjust:100%}
body{print-color-adjust:exact;-webkit-print-color-adjust:exact}
h1,h2,h3,h4,h5,h6{font-weight:700;line-height:1.5;text-wrap:pretty;word-break:auto-phrase;break-after:avoid}
p,li,dd{text-wrap:pretty}
a{--fg:var(--link);text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:3px}
a:visited{--fg:var(--visited)}
a:hover{text-decoration-thickness:3px}
:focus-visible{outline:4px solid #000;outline-offset:2px;box-shadow:0 0 0 2px #ffd43d;border-radius:4px}
[id]{scroll-margin-top:18px}
.mast{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:.2em 1em;line-height:1.5}
.identity{display:flex;align-items:center;gap:.7em;font-weight:700;--fg:var(--deep)}
.identity i{display:block;width:.55em;height:1.35em;background:var(--main)}
.identity span{font-weight:400;--fg:var(--muted);padding-left:.8em;border-left:1px solid var(--line)}
.asof{display:flex;flex-wrap:wrap;align-items:center;gap:0 1.2em;--fg:var(--muted)}
.draft{font-weight:700;--fg:#ce0000;border:1px solid currentColor;border-radius:8px;padding:.1em .7em}
"""
PAGE_CSS = """
body{border-top:6px solid var(--deep)}
.shell{max-width:1160px;margin:auto;padding:0 44px 40px}
.mast{padding:22px 0 4px;font-size:16px}
.skip{position:absolute;top:-10rem;left:12px;padding:8px}
.skip:focus{top:10px;z-index:2}
h1{font-size:clamp(26px,3vw,36px);margin:14px 0 18px;letter-spacing:.01em}
.preface{--fg:var(--muted);font-size:16px;margin:-6px 0 20px}
.preface p{max-width:56em}
.tabs{display:grid;grid-template-columns:repeat(var(--tabs),minmax(0,1fr));border-block:1px solid var(--line)}
.tabs a{display:flex;align-items:center;justify-content:center;text-align:center;min-height:52px;padding:8px 3px 5px;border-bottom:4px solid transparent;font-weight:700;line-height:1.35;text-decoration:none;--fg:var(--muted)}
.tabs a:hover{text-decoration:underline;text-decoration-thickness:3px}
.tabs a[aria-current]{--fg:var(--main);--bg:var(--fade);border-color:currentColor}
.contents{display:flex;flex-wrap:wrap;gap:0 1.6em;padding:8px 0;border-block:1px solid var(--line)}
.contents a{display:inline-flex;align-items:center;min-height:44px}
.tabs+.contents{flex-wrap:wrap;border-top:0}
section{display:grid;grid-template-columns:23% minmax(0,1fr);gap:5%;padding:36px 0;border-bottom:1px solid var(--line)}
h2{font-size:22px}
section>h2{border-left:8px solid var(--main);padding-left:.5em;line-height:1.4;align-self:start}
h3{font-size:19px;margin:1.6em 0 .5em}
h4,h5,h6{font-size:17px;margin:1.3em 0 .4em}
.content{font-size:17px;line-height:1.85}
.content>:first-child{margin-top:0}
.content>*+:is(p,ul,ol,blockquote,pre,.table-wrap,.prompt,hr,details){margin-top:1em}
.content>*+.fig{margin-top:1.5em}
.content>.fig+*{margin-top:1.5em}
.content>.fig{padding:20px 24px;border:1px solid var(--line);border-radius:8px}
li+li{margin-top:.5em}
li>:is(ul,ol,p,pre,blockquote){margin-top:.5em}
ul,ol{padding-left:1.5em}
li::marker{color:var(--main);font-weight:700}
hr{border:0;border-top:1px solid var(--line)}
details{border-block:1px solid var(--line)}
.content>details+details{margin-top:-1px}
summary{padding:.55em 0;font-weight:700;cursor:pointer}
summary:hover{text-decoration:underline;text-underline-offset:3px}
details>:is(ul,p,dl){margin:.2em 0 1em}
dt{font-weight:700;margin-top:1em}
dd{margin-top:.35em}
details blockquote{font-size:16px;line-height:1.7;--bg:var(--paper);border-left:4px solid var(--line);padding:2px 0 2px 14px;border-radius:0}
code{font-family:inherit}
pre{white-space:pre-wrap;border:1px solid var(--line);border-radius:8px;padding:14px 18px;font:16px/1.75 var(--sans)}
blockquote{padding:12px 18px;--bg:#fbf5e0;border-left:8px solid #927200;border-radius:0 8px 8px 0}
blockquote>*+*{margin-top:.6em}
.lead h2+.content>p:first-child.verdict{font-size:clamp(21px,2vw,26px);line-height:1.55;font-weight:700;letter-spacing:.01em;word-break:auto-phrase;text-wrap:pretty}
.lead.beside{grid-template-columns:minmax(0,1.16fr) minmax(0,1fr);gap:18px 4%}
.lead.beside>h2{grid-column:1/-1}
.lead>aside{--bg:var(--fade);padding:22px 26px;border-top:4px solid var(--main);align-self:start}
.lead>aside .fig{font-size:16px}
.full{display:block}
.full>h2{margin-bottom:20px}
.full>.content>:is(p,ul,ol,blockquote,h3,h4){max-width:48em}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:16px;line-height:1.6}
th,td{text-align:left;padding:.7em .85em;border-bottom:1px solid var(--line);vertical-align:top}
thead th{--bg:var(--fade);--fg:var(--deep);border-top:2px solid var(--main);font-weight:700}
tbody th{font-weight:700;min-width:6em}
.wide-table-section table{font-size:15px}
.wide-table-section :is(th,td){min-width:7em}
.prompt{border:1px solid var(--line);border-left:8px solid var(--main);border-radius:0 8px 8px 0;padding:14px 18px}
.prompt pre{border:0;padding:0;margin-top:12px}
button{font:700 16px/1.3 var(--sans);min-height:44px;padding:8px 16px;border:1px solid var(--main);border-radius:8px;--fg:var(--main);cursor:pointer}
button:hover{--bg:var(--fade);text-decoration:underline}
output{margin-left:.8em;font-size:15px}
textarea{width:100%;margin-top:12px;font:16px/1.6 var(--sans)}
.pager{display:flex;justify-content:space-between;gap:1em;padding:14px 0 6px}
.pager a{display:inline-flex;align-items:center;min-height:44px;font-weight:700}
.pager .next{margin-left:auto}
.closing{display:flex;flex-wrap:wrap;gap:0 1.6em;border-top:1px solid var(--line);font-size:15px;padding-top:8px;--fg:var(--muted)}
.closing a{display:inline-flex;align-items:center;min-height:44px}
:target:is(h2,h3,h4){text-decoration:underline;text-decoration-thickness:3px;text-underline-offset:.23em;text-decoration-color:#c74700}
@media screen and (max-width:930px){
.shell{padding-inline:28px}
section{grid-template-columns:minmax(0,1fr);gap:16px}
.lead.beside{grid-template-columns:minmax(0,1fr)}
}
@media screen and (max-width:680px){
.shell{padding:0 16px 24px}
.mast{padding:14px 0 0;font-size:15px}
h1{font-size:24px;margin:10px 0 14px;text-wrap:balance}
.preface{font-size:15px}
.tabs a{font-size:15px;min-height:52px}
.contents{flex-wrap:nowrap;overflow-x:auto}
.contents a{flex:none}
section{padding:24px 0}
h2{font-size:20px}
h3{font-size:18px}
.content{font-size:16px;line-height:1.8}
.lead>aside{padding:16px 14px}
.content>.fig{padding:14px 12px}
.lead h2+.content>p:first-child.verdict{font-size:20px}
blockquote,pre,.prompt{padding-inline:14px}
.table-wrap :is(table,tbody,tr,th){display:block;width:100%}
.table-wrap thead{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
.table-wrap tbody th{--bg:var(--fade);--fg:var(--deep);border-top:2px solid var(--main);padding:9px 10px;font-size:16px}
.table-wrap tr+tr{margin-top:18px}
.table-wrap td{display:grid;grid-template-columns:minmax(5em,32%) minmax(0,1fr);gap:10px;padding:9px 10px;font-size:16px}
.table-wrap td:before{content:attr(data-col);font-size:14px;color:var(--muted)}
}
@media screen and (max-width:420px){.tabs a{font-size:14px;letter-spacing:0}}
@page{size:A4 portrait;margin:14mm}
@page upright{size:A4 portrait;margin:14mm}
@page wide{size:A4 landscape;margin:12mm}
@media print{
html{font-size:15px}
body{border:0}
/* A named portrait page: WeasyPrint stays on the landscape page when what follows a wide table has no name. */
.shell{margin:0;padding:0;max-width:none;page:upright}
.mast{font-size:15px;padding:0 0 6px;border-bottom:2px solid var(--deep)}
.skip,nav,button,output,textarea,.closing{display:none!important}
h1{font-size:24px;margin:14px 0 10px}
.preface{font-size:15px;margin:0 0 6px}
section,.lead.beside{display:block;padding:12px 0;border-bottom:0}
section>h2,.full>h2,.lead.beside>h2{margin:0 0 9px;font-size:19px}
h3{font-size:17px;margin:12px 0 5px}
h4,h5,h6{font-size:15px;margin:10px 0 4px}
.content{font-size:15px;line-height:1.6}
.content>*+:is(p,ul,ol,blockquote,pre,.table-wrap,.prompt){margin-top:.7em}
.lead h2+.content>p:first-child.verdict{font-size:19px}
.lead>aside{margin-top:14px;padding:12px 22px;break-inside:avoid}
.lead>aside .fig,.content>.fig{font-size:15px}
.content>.fig{padding:12px 16px;break-inside:avoid}
.table-wrap{overflow:visible}
.wide-table-section{page:wide}
/* The heading and the sentence above a wide table go with it. The last rule is the same for WeasyPrint only. */
:is(h2,h3,h4):has(+ .wide-table-section),:is(h2,h3,h4):has(+ p + .wide-table-section),:is(h2,h3,h4) + p:has(+ .wide-table-section){page:wide}
:is(h2,h3,h4):has(+ p:has(+ .wide-table-section)){page:wide}
section:has(> .content > .wide-table-section:first-child) > h2,section:has(> .content > p:first-child + .wide-table-section) > h2,section > .content > p:first-child:has(+ .wide-table-section){page:wide}
h3 + p,li{break-inside:avoid}
p:has(+ .prompt){break-after:avoid}
.quantity{display:inline-block;max-width:100%}
table{table-layout:fixed;font-size:14px}
.wide-table-section table{font-size:14px}
.wide-table-section :is(th,td),tbody th{min-width:0}
thead{display:table-header-group}
tr{break-inside:avoid}
th,td{padding:.5em .55em}
pre,.prompt pre{font-size:14px;line-height:1.55;white-space:pre-wrap;overflow:visible}
pre{break-inside:avoid}
.prompt{padding:9px 14px;break-inside:avoid}
.prompt pre{margin:0}
p{orphans:2;widows:2}
}
"""
SCRIPT = """
document.querySelectorAll('.prompt button').forEach(button => {
  button.addEventListener('click', async () => {
    const box = button.parentElement;
    const value = box.querySelector('code').textContent;
    const status = box.querySelector('output');
    box.querySelector('textarea')?.remove();
    try {
      await navigator.clipboard.writeText(value);
    } catch {
      const field = document.createElement('textarea');
      field.value = value;
      field.readOnly = true;
      field.rows = 8;
      field.setAttribute('aria-label','質問全文');
      box.append(field);
      field.focus();
      field.select();
      let copied = false;
      try { copied = document.execCommand('copy'); } catch {}
      if (!copied) {
        status.textContent = '選択した全文を手動でコピーしてください';
        return;
      }
      field.remove();
      button.focus();
    }
    status.textContent = 'コピーしました';
  });
});
"""
VERDICT_MAX = 90  # この字数までの冒頭の一文は、判断として大きく見せる。長い段落を太字にすると読みにくい。


def safe_url(url):
    if re.search(r"[\s\\\x00-\x1f]", url):
        return False
    try:
        parts = urlsplit(url)
        return (url.startswith("#") and len(url) > 1 or
                parts.scheme in ("http", "https") and bool(parts.hostname) and parts.username is None)
    except ValueError:
        return False


class Anchors(HTMLParser):
    """Where a page links to, and the places in it that a link can lead to. Code shown as text has neither."""

    def __init__(self, page):
        super().__init__()
        self.ids, self.links = set(), []
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name == "id":
                self.ids.add(value)
            elif name == "href" and tag == "a":
                self.links.append(value)


def check_links(files):
    """Refuse a folder, given as {file name: bytes}, without its entry page or with a link between its files that leads nowhere."""
    pages = {name: Anchors(data.decode()) for name, data in files.items() if name.endswith(".html")}
    lost = [] if "index.html" in pages else ["入口のindex.html"]
    for name, page in pages.items():
        for link in page.links:
            parts = urlsplit(link)
            target, place = unquote(parts.path) or name, unquote(parts.fragment)
            if not parts.scheme and (target not in files or place and (target not in pages or place not in pages[target].ids)):
                lost.append(f"{name}の{link}")
    if lost:
        raise ValueError(f"ページの移動先がありません：{'、'.join(dict.fromkeys(lost))}")


def table(header, rows):
    """A table of finished cells, with the same marks for a narrow screen as one in the manuscript."""
    head = "".join(f'<th scope="col">{escape(name)}</th>' for name in header)
    body = "".join(f'<tr><th scope="row">{row[0]}</th>' + "".join(
        f'<td data-col="{escape(name)}"><div>{cell}</div></td>' for name, cell in zip(header[1:], row[1:])) + "</tr>" for row in rows)
    return (f'<div class="table-wrap" tabindex="0" role="region" aria-label="表（スクロール可能）"><table><thead><tr>{head}</tr></thead>'
            f"<tbody>{body}</tbody></table></div>")


def document(title, body, css, audience, *, script=""):
    script = f"<script>{script}</script>" if script else ""
    return f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light only">
<meta http-equiv="Content-Security-Policy" content="{POLICY}">
<title>{escape(title)}</title><style>{BASE_CSS}:root{{{PALETTE[audience]}}}{css}</style></head>
<body>{body}{script}</body></html>
"""


def masthead(audience, asof, draft, link=""):
    """What the reader is holding: for whom it was written, as of when, and whether it passed the checks."""
    year, month, day = (asof or "0-0-0").split("-")
    date = f"<span>{int(year)}年{int(month)}月{int(day)}日時点</span>" if asof else ""
    warning = '<span class="draft">未検証の原稿</span>' if draft else ""
    label = report_shape.AUDIENCES[audience].label
    return (f'<header class="mast"><div class="identity"><i aria-hidden="true"></i>調査報告<span>{label}</span></div>'
            f'<div class="asof">{warning}{date}{link}</div></header>')


class Layout:
    """The pieces of one report, ready to be put on one page or on several."""

    def __init__(self, view, *, title, audience, asof=None, draft=False, plain=False):
        self.view, self.title, self.audience, self.plain = view, title, audience, plain
        self.head = partial(masthead, audience, asof, draft)
        self.heading, self.preface, self.parts = f"<h1>{escape(title)}</h1>", [], []
        for number, (tag, markup) in enumerate(view.blocks):
            if number == view.title_block:
                self.heading = markup
            elif tag == "h2":
                self.parts.append([markup])
            else:
                (self.parts[-1] if self.parts else self.preface).append(markup)

    def paint(self, markup):
        """Draw the figures. For a print engine without grid layout, write each one as a table."""
        return figures.PLACE.sub(lambda m: self.view.figure(int(m[1]), plain=self.plain), markup)

    def opening(self, link=""):
        preface = f'<div class="preface">{self.paint("".join(self.preface))}</div>' if self.preface else ""
        return self.head(link) + self.heading + preface

    def section(self, number):
        heading, *blocks = self.parts[number]
        wide = any("wide-table-section" in markup for markup in blocks)
        if number:
            return f'<section{" class=full" if wide else ""}>{heading}<div class="content">{self.paint("".join(blocks))}</div></section>'
        if blocks and (first := re.match(r"<p>(.*)</p>$", blocks[0], re.S)) and len(re.sub("<[^>]+>", "", unescape(first[1]))) <= VERDICT_MAX:
            blocks[0] = f'<p class="verdict">{first[1]}</p>'
        shown = next((i for i, markup in enumerate(blocks) if (place := figures.PLACE.fullmatch(markup))
                      and self.view.figures[int(place[1])].narrow), None)
        aside = f"<aside>{self.paint(blocks.pop(shown))}</aside>" if shown is not None and len(blocks) > 1 else ""
        kind = "lead beside" if aside else "lead full" if wide else "lead"
        return f'<section class="{kind}">{heading}<div class="content">{self.paint("".join(blocks))}</div>{aside}</section>'

    def contents(self, numbers, label):
        """Links to these sections. One section needs none."""
        links = "".join(f'<a href="#{escape(key)}">{escape(text)}</a>' for key, text in (self.view.sections[n] for n in numbers))
        return f'<nav class="contents" aria-label="{label}">{links}</nav>' if len(numbers) > 1 else ""

    def single(self, *, after="", closing=""):
        """The whole report in document order."""
        numbers = range(len(self.parts))
        return self.sheet(self.title, self.opening() + self.contents(numbers, "目次")
                          + f'<main id="content">{"".join(map(self.section, numbers))}{after}</main>{closing}')

    def pages(self, records="", *, extras=()):
        """The pages of the report as {file name: HTML}. A page nobody would find anything on is left out, except the entry."""
        names = report_shape.AUDIENCES[self.audience].pages
        held = {page: [] for page in names}
        for number, page in enumerate(report_shape.page_names(self.view.roles)):
            held[page].append(number)
        bodies = {page: "".join(map(self.section, numbers)) for page, numbers in held.items()} | {"records": records}
        present = [page for page in names if bodies[page] or page == "index"]
        links = [f'<a href="{escape(name)}">{escape(label)}</a>' for name, label in extras]
        first = "".join(links[:1])
        # The title carries its anchors on the entry page only, with the text above the first section.
        heading = re.sub(r' id="[^"]*"|<span id="[^"]*"></span>', "", self.heading)
        openings = {page: self.opening(first) if page == "index" else self.head(first) + heading for page in present}
        owner = {key: page for page in present for key in Anchors(openings[page] + bodies[page]).ids}
        result = {}
        for number, page in enumerate(present):
            def relocate(m):
                target = owner.get(unquote(unescape(m[1])), page)
                return m[0] if target == page else f'<a href="{target}.html#{m[1]}"'

            tabs = "".join(f'<a href="{other}.html"{" aria-current=page" if other == page else ""}>{escape(names[other])}</a>'
                           for other in present)
            steps = []
            if number:
                steps.append(f'<a href="{present[number - 1]}.html">前へ　{escape(names[present[number - 1]])}</a>')
            if number + 1 < len(present):
                steps.append(f'<a class="next" href="{present[number + 1]}.html">次へ　{escape(names[present[number + 1]])}</a>')
            pager = f'<nav class="pager" aria-label="前後のページ">{"".join(steps)}</nav>' if steps else ""
            opening, body = (re.sub(r'<a href="#([^"]+)"', relocate, markup) for markup in (openings[page], bodies[page]))
            result[page + ".html"] = self.sheet(
                self.title if page == "index" else f"{names[page]}｜{self.title}",
                f'{opening}<nav class="tabs" style="--tabs:{len(present)}" aria-label="ページ">{tabs}</nav>{self.contents(held[page], "このページの目次")}'
                f'<main id="content">{body}</main>{pager}<footer class="closing"><a href="all.html">印刷と検索に使う全文</a>{"".join(links[1:])}</footer>')
        result["all.html"] = self.single(closing='<footer class="closing"><a href="index.html">ページ別の表示に戻る</a></footer>')
        return result

    def sheet(self, title, body):
        script = SCRIPT if "<button" in body else ""
        return document(title, f'<div class="shell"><a class="skip" href="#content">本文へ</a>{body}</div>',
                        figures.CSS + PAGE_CSS, self.audience, script=script)
