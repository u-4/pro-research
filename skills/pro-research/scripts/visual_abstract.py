"""A one-page visual abstract from visual-abstract.json: one screen of HTML, or a PNG for slides and messages.

It is made from the ledger, not from the text of the report, so it can be made with or without one.
"""
from __future__ import annotations

from dataclasses import dataclass
from html import escape
import json
from pathlib import Path
import re
import struct
import tempfile

import figures
import headless
import report_html
import report_shape

FILE = "visual-abstract.json"
WIDE, HIGH, SCALE = 1600, 900, 2
FITS = (1, .9584, .9167)  # 基準の文字は24px、23px、22px。補足はどれでも20px以上になる。
DECISION = {"medical": "判断", "technical": "選び方", "general": "決め方"}
HARM, LIMIT = re.compile("安全|害|副作用"), re.compile("限界|未確認|未取得|注意|制約|条件")


@dataclass(frozen=True)
class Abstract:
    audience: str
    asof: str
    title: str
    subtitle: str
    panels: tuple[figures.Panel, ...]
    notes: tuple[tuple[str, str], ...]
    decision: str
    sources: str
    refs: tuple[str, ...]

    @property
    def texts(self):
        return [self.title, self.subtitle, *(part for note in self.notes for part in note), self.decision, self.sources]


def parse(text, *, audience=None, asof=None):
    """Read the description. audience and asof are what the research says when the description does not."""
    issues = []
    f = figures.Fields(figures.loads(text), "", issues)
    audience = f.choice("audience", tuple(report_shape.AUDIENCES), audience or "general")
    asof = f.text("as_of", 10, needed=not asof) or asof or ""
    if asof and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", asof):
        f.fail("as_of", "は2026-12-30のような形で、いつ時点の資料かを書きます")
    title, subtitle = f.text("title", 36), f.text("subtitle", 84)
    panels = [figures.read(item.data, issues, item.where) for item in f.items("panels", 1, 2, "図")]
    notes = []
    for item in f.items("notes", 0, 2, "注記") if "notes" in f.data else ():
        notes.append((item.text("label", 6), item.text("text", 76)))
        item.finish()
    labels = "、".join(label for label, _ in notes)
    if audience == "medical" and not (HARM.search(labels) and LIMIT.search(labels)):
        f.fail("notes", "には、医学向けでは「安全性」と「限界」の2件を書きます")
    decision, sources, refs = f.text("decision", 76), f.text("sources", 90), f.refs()
    f.finish()
    if issues:
        raise ValueError(f"{FILE}を直してください。" + "。".join(issues))
    return Abstract(audience, asof, title, subtitle, tuple(panels), tuple(notes), decision, sources, refs)


CSS = """
:root{--floor:max(14px,.8334rem)}
/* 15.5px times the smallest of FITS is still 14px. */
html{font-size:max(15.5px,min(1.5vw,2.6667vh))}
body{min-height:100vh;display:grid;align-content:center;justify-content:center}
.sheet{width:66.6667rem;min-height:37.5rem;padding:1.05rem 2.5rem .95rem;border-top:.3rem solid var(--deep);display:grid;grid-template-rows:auto auto minmax(0,1fr) auto auto auto;gap:.72em;font-size:max(14px,calc(var(--fit)*1rem));line-height:1.5}
.mast{font-size:max(var(--floor),.94em)}
.opening :is(h1,p),.decision p,.notes p{word-break:auto-phrase}
.opening h1{font-size:2em;line-height:1.35;letter-spacing:.01em}
.opening p{font-size:1.02em;line-height:1.55;margin-top:.2em}
.visual{display:grid;align-items:center;border-block:2px solid var(--line);padding:.9em 0}
.visual:not(.only)>.fig{align-self:stretch;display:grid;grid-template-rows:auto minmax(0,1fr) auto;align-content:start}
.visual:not(.only)>.fig>:is(.samples,.forest,.bars,.routes,.matrix,.headline){align-self:center}
.visual .track{min-height:3.1em}
.visual .bars{gap:1.1em}
.visual .routes{margin-top:.35em}
.visual.narrow-wide{grid-template-columns:36fr 64fr}
.visual.wide-narrow{grid-template-columns:64fr 36fr}
.visual.even{grid-template-columns:1fr 1fr}
.visual>.fig+.fig{padding-left:1.9em;border-left:1px solid var(--line)}
.visual>.fig:not(:last-child){padding-right:1.9em}
.visual.only .samples{max-width:44em;margin-inline:auto}
.visual.only .dots{width:9em}
.notes{display:grid;grid-template-columns:repeat(auto-fit,minmax(20em,1fr));gap:.4em 2.2em}
.notes>div{display:flex;gap:.9em;align-items:baseline}
.notes h2{flex:none;font-size:1em;--fg:var(--other)}
.notes p{line-height:1.55}
.decision{display:flex;gap:1em;align-items:center;padding:.7em 1em;--bg:var(--fade);border-left:.34em solid var(--main)}
.decision h2{flex:none;font-size:1em;--fg:var(--main);border-right:1px solid var(--line);padding-right:1em}
.decision p{font-size:1.13em;line-height:1.5;font-weight:700;text-wrap:pretty}
.byline{font-size:max(var(--floor),.92em);line-height:1.5;--fg:var(--muted);display:flex;justify-content:space-between;gap:1.5em}
.byline a{white-space:nowrap}
@media screen and (max-width:1079px){
html{font-size:18px}
body{display:block}
.sheet{width:auto;min-height:0;padding:1rem 1.6rem 1.4rem;grid-template-rows:none;gap:1.1em}
.visual.narrow-wide,.visual.wide-narrow,.visual.even{grid-template-columns:minmax(0,1fr)}
.visual>.fig:not(:last-child){padding:0 0 1.3em}
.visual>.fig+.fig{padding:1.3em 0 0;border-left:0;border-top:1px solid var(--line)}
}
@media screen and (max-width:680px){
html{font-size:16px}
.sheet{padding:.8rem 1rem 1.2rem}
.mast,.opening,.decision{order:-1}
.opening h1{font-size:1.5em;line-height:1.5;text-wrap:balance}
.opening p{line-height:1.7;margin-top:.5em}
.notes{grid-template-columns:minmax(0,1fr);gap:.9em}
.notes>div,.decision{display:block}
.decision h2{border:0;padding:0;margin-bottom:.2em}
.byline{display:block}
.byline a{display:flex;align-items:center;min-height:44px}
}
@page{size:A4 landscape;margin:10mm}
@media print{
html{font-size:15.6px}
body{display:block;padding-top:14mm;min-height:0}
.sheet{margin:auto}
.byline a{display:none}
}
"""
# 測るときと撮るときは、画面の大きさによらず1600×900の紙にする。
PAPER = f"html{{font-size:{WIDE / (200 / 3):g}px!important}}body{{display:block!important;min-height:0!important}}"
MEASURE = """
document.fonts.ready.then(() => {
  const sheet = document.querySelector('.sheet'), found = [];
  sheet.style.minHeight = '0';
  sheet.style.gridTemplateRows = 'none';
  for (const fit of FITS) {
    sheet.style.setProperty('--fit', fit);
    const box = sheet.getBoundingClientRect();
    const right = e => e.getBoundingClientRect().right, left = e => e.getBoundingClientRect().left;
    const wide = [...sheet.querySelectorAll('*')].filter(e => right(e) > box.right + 1
      || e.scrollWidth > e.clientWidth + 1 && e.clientWidth && getComputedStyle(e).display !== 'inline' && !e.matches('.heard, .axis, .track, .icon')
      || e.matches('.axis span + span') && left(e) < right(e.previousElementSibling));
    found.push({fit, height: Math.ceil(box.height), wide: wide.map(e => (e.closest('[data-part]') || e).dataset.part || e.className)});
  }
  const parts = Object.fromEntries([...sheet.querySelectorAll('[data-part]')].map(e => [e.dataset.part, Math.ceil(e.getBoundingClientRect().height)]));
  document.documentElement.dataset.measured = JSON.stringify({found, parts});
});
"""


def compose(abstract, *, fit=1, draft=False, back=""):
    """The page as HTML. fit scales the text when a full sheet needs it."""
    kinds = ["narrow" if panel.narrow else "wide" for panel in abstract.panels]
    split = "only" if len(kinds) == 1 else "even" if kinds[0] == kinds[1] else "-".join(kinds)
    panels = "".join(panel.draw() for panel in abstract.panels)
    notes = "".join(f"<div><h2>{escape(label)}</h2><p>{escape(text)}</p></div>" for label, text in abstract.notes)
    body = (f'<main class="sheet" style="--fit:{fit}">{report_html.masthead(abstract.audience, abstract.asof, draft)}'
            f'<div class="opening" data-part="題名と前提"><h1>{escape(abstract.title)}</h1><p>{escape(abstract.subtitle)}</p></div>'
            f'<div class="visual {split}" data-part="図">{panels}</div>'
            + (f'<div class="notes" data-part="注記">{notes}</div>' if notes else "<div></div>")
            + f'<div class="decision" data-part="判断"><h2>{DECISION[abstract.audience]}</h2><p>{escape(abstract.decision)}</p></div>'
            f'<footer class="byline" data-part="出典"><span>出典　{escape(abstract.sources)}</span>{back}</footer></main>')
    return report_html.document(abstract.title, body, figures.CSS + CSS, abstract.audience)


def staged(html, folder, script=""):
    """A copy for the browser with a fixed paper size and, to measure it, a script. The page itself has none."""
    page = folder / "sheet.html"
    addition = f"<style>{PAPER}</style>" + (f"<script>{script}</script>" if script else "")
    page.write_text(html.replace("</body>", addition + "</body>"), encoding="utf-8")
    return page


def fit(abstract):
    """The largest text size at which everything fits on the sheet, measured in a browser."""
    def measured(run):
        found = re.search(r'data-measured="([^"]*)"', run.stdout.decode("utf-8", "replace"))
        return json.loads(found[1].replace("&quot;", '"')) if found else None

    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        page = staged(compose(abstract), folder, MEASURE.replace("FITS", json.dumps(FITS)))
        result = headless.open_page(page, folder, f"--window-size={WIDE},{HIGH}", "--virtual-time-budget=4000", "--dump-dom", usable=measured)
    for size in result["found"]:
        if size["height"] <= HIGH and not size["wide"]:
            return size["fit"]
    last = result["found"][-1]
    if last["wide"]:
        raise ValueError(f"1枚図の{'、'.join(sorted(set(last['wide'])))}が横に収まりません。図の題や行の名前を短くしてください")
    heights = "、".join(f"{name}{height}" for name, height in result["parts"].items())
    raise ValueError(f"1枚図の高さが{last['height'] - HIGH}px超えました（紙は{HIGH}px、内訳は{heights}）。図の行、注記、題名のどれかを短くしてください")


def photograph(html):
    """The sheet as a PNG of 3200 x 1800 dots."""
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        page, image = staged(html, folder), folder / "sheet.png"

        def taken(_):
            data = image.read_bytes() if image.is_file() else b""
            return data if data[:8] == b"\x89PNG\r\n\x1a\n" and data[-8:-4] == b"IEND" else None

        data = headless.open_page(page, folder, f"--window-size={WIDE},{HIGH}", f"--force-device-scale-factor={SCALE}",
                                  "--virtual-time-budget=4000", f"--screenshot={image}", usable=taken)
    size = struct.unpack(">II", data[16:24])
    if size != (WIDE * SCALE, HIGH * SCALE):
        raise ValueError(f"画像の大きさが{WIDE * SCALE}×{HIGH * SCALE}になりませんでした（{size[0]}×{size[1]}）")
    return data
