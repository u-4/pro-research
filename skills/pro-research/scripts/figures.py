"""Figures described by a few checked fields. One description is drawn as HTML or written as a table.

A manuscript holds a figure in a ```figure block, and a one-page visual abstract holds up to two:

    {"kind": "forest", "title": "割合の差", "unit": "ポイント", "favours": ["薬Aで少ない", "薬Bで少ない"],
     "rows": [{"label": "試験A", "value": -10, "lower": -17, "upper": -3}], "refs": ["F1", "D1"]}

The numbers a figure draws must be in the ledger entries named in refs. Percentages and totals are calculated here.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from html import escape
import json
import math
import re
import unicodedata

import report_lint

ICONS = ("file", "device", "store", "search")
PLACE = re.compile(r"<!--figure:(\d+)-->")
ID = re.compile(r"[FD][1-9]\d*")


def width(text):
    """Length in full-width characters. A half-width character counts as half."""
    return sum(1 if unicodedata.east_asian_width(c) in "WFA" else 0.5 for c in text)


def room(text):
    """The width a line of text takes, in em. Digits and Latin letters in a Japanese font are wider than half."""
    return sum(1.03 if unicodedata.east_asian_width(c) in "WFA" or c in "%@mMW" else 0.68 for c in text)


def shown(value, *, signed=False):
    sign = "−" if value < 0 else "+" if signed and value > 0 else ""
    return f"{sign}{abs(value):,f}"


def behind(unit):
    """The unit as it stands behind a number. One that starts with a digit gets brackets, or 12.3 would read 12.310万人あたり."""
    return f"（{unit}）" if re.match(r"\d", unit) else unit


def rate(count, total):
    """A percentage with one decimal, or enough digits not to show a rare event as zero or a rare exception as 100."""
    exact, places = Decimal(count) * 100 / Decimal(total), Decimal("0.1")
    if 0 < exact < Decimal("0.05"):
        places = Decimal(1).scaleb(exact.adjusted() - 1)
    elif 0 < (rest := 100 - exact) <= Decimal("0.05"):  # 99.95は、四捨五入で100になる
        places = Decimal(1).scaleb(rest.adjusted())
    value = exact.quantize(places, ROUND_HALF_UP)
    return value.to_integral_value() if value == value.to_integral_value() else value


class Fields:
    """Take fields out of one JSON object. Every problem is collected, so one run shows all of them."""

    def __init__(self, data, where, issues):
        self.where, self.issues = where, issues
        self.data = dict(data) if isinstance(data, dict) else {}
        if not isinstance(data, dict):
            self.fail("", "は{ }で囲んだ項目の組にします")

    def fail(self, key, message):
        self.issues.append(f"{self.where}{'の' if self.where and key else ''}{key}{message}")

    def text(self, key, limit, *, needed=True):
        value = self.data.pop(key, None)
        if value in (None, "") and not needed:
            return ""
        if not isinstance(value, str) or not value.strip():
            self.fail(key, "に文字がありません")
            return ""
        value = value.strip()
        if re.search(r"[\r\n\t]|https?://", value):
            self.fail(key, "には改行、タブ、URLを入れません")
        elif width(value) > limit:
            self.fail(key, f"は全角で{limit}字以内です（現在{width(value):g}字）")
        return value

    def number(self, key, *, needed=True, low=None, high=None, whole=False):
        value = self.data.pop(key, None)
        if value is None and not needed:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
            self.fail(key, "は単位や桁区切りのない数にします")
            return Decimal(0)
        value = Decimal(value)
        if low is not None and value < low or high is not None and value > high or whole and value % 1:
            limits = f"{'整数で' if whole else ''}{low if low is not None else ''}〜{high if high is not None else ''}"
            self.fail(key, f"は{limits}の範囲です（現在{shown(value)}）")
        return value

    def items(self, key, low, high, name):
        value = self.data.pop(key, None)
        if not isinstance(value, list) or not low <= len(value) <= high:
            self.fail(key, f"は{low}〜{high}件の一覧にします")
            return []
        return [Fields(item, f"{self.where}{'の' if self.where else ''}{name}{number}", self.issues)
                for number, item in enumerate(value, 1)]

    def texts(self, key, low, high, limit, *, needed=True):
        value = self.data.pop(key, None)
        if value is None and not needed:
            return []
        if not isinstance(value, list) or not low <= len(value) <= high:
            self.fail(key, f"は{low}〜{high}件の一覧にします")
            return []
        entry = Fields({str(number): item for number, item in enumerate(value, 1)},
                       f"{self.where}{'の' if self.where else ''}{key}", self.issues)
        return [entry.text(name, limit) for name in list(entry.data)]

    def choice(self, key, options, default):
        value = self.data.pop(key, default)
        if value not in options:
            self.fail(key, f"は{'、'.join(map(str, options))}のどれかです")
            return default
        return value

    def refs(self, key="refs"):
        value = self.data.pop(key, [])
        if not isinstance(value, list) or not all(isinstance(ref, str) and ID.fullmatch(ref) for ref in value):
            self.fail(key, "は[\"F1\", \"D1\"]のような台帳番号の一覧にします")
            return ()
        return tuple(value)

    def finish(self):
        if self.data:
            self.fail("", f"に使わない項目があります：{'、'.join(self.data)}")


@dataclass(frozen=True)
class Panel:
    kind: str
    title: str
    note: str
    refs: tuple[str, ...]
    data: dict

    def draw(self):
        """The figure as HTML. Marks are hidden from screen readers. Every number is also there as text."""
        body, aside = KINDS[self.kind].draw(self.data)
        aside = f"<small>{escape(aside)}</small>" if aside else ""
        note = f'<p class="fig-note">{escape(self.note)}</p>' if self.note else ""
        return (f'<figure class="fig fig-{self.kind}"><figcaption>{escape(self.title)}{aside}</figcaption>'
                f"{body}{note}</figure>")

    def table(self):
        """The same content as a header and rows."""
        return KINDS[self.kind].table(self.data)

    def markdown(self):
        def row(cells):
            return "|" + "|".join(cell.replace("|", "\\|") for cell in cells) + "|"

        header, rows = self.table()
        lines = [f"**{self.title}**", "", row(header), "|" + "---|" * len(header), *map(row, rows)]
        return "\n".join(lines + (["", self.note] if self.note else []))

    @property
    def drawn(self):
        """The numbers that decide the size or place of a shape, or that stand alone as the message."""
        return KINDS[self.kind].drawn(self.data)

    @property
    def numbers(self):
        """Every number that the drawing and the table both show, as it is written there. Calculated ones too."""
        return KINDS[self.kind].numbers(self.data)

    def pdf_pattern(self, tok):
        """Contiguous regex for this figure's own title, labels and numbers in PDF text, never crossing into following tables."""
        body = KINDS[self.kind].pdf(self.data, tok)
        if not body:
            return ""
        tail = ((r"[\s\S]{0,160}?" if self.kind == "forest" else r"\s*") + tok(self.note)) if self.note else ""
        return tok(self.title) + r"\s*" + body + tail

    @property
    def texts(self):
        """Every piece of prose in the figure."""
        found = [self.title, self.note]

        def collect(value):
            if isinstance(value, str):
                found.append(value)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    collect(item)
            elif isinstance(value, dict):
                collect([item for key, item in value.items() if key not in ("icon", "scale")])

        collect(self.data)
        return [text for text in found if text]

    @property
    def narrow(self):
        """Whether the figure reads well beside a paragraph."""
        rows = self.data.get("rows", ())
        return self.kind in ("proportions", "number") or self.kind == "bars" and len(rows) <= 4


# --- 割合：人数の割合を、100個のマスで比べる ---------------------------------------------------------------------

def read_proportions(f):
    counter = f.text("counter", 2, needed=False) or "人"
    groups = []
    for g in f.items("groups", 1, 3, "群"):
        label = g.text("label", 12)
        percent = g.number("percent", needed=False, low=0, high=100)
        group = {"label": label, "count": None, "total": None, "percent": percent}
        if percent is None:
            total = g.number("total", low=1, whole=True) or Decimal(1)
            count = g.number("count", low=0, whole=True)
            if count > total:
                g.fail("count", f"が総数より多くなっています（{count}と{total}）")
                count = total
            group.update(count=count, total=total, percent=rate(count, total))
        g.finish()
        groups.append(group)
    return {"counter": counter if any(g["total"] for g in groups) else "", "groups": groups}


def dots(percent):
    """A hundred squares. The last one is filled in part, so 12.3% is not drawn as 13."""
    cells = []
    for i in range(100):
        x, y = 10 * (i % 10) + 1, 10 * (i // 10) + 1
        fill = min(1, max(0, float(percent) - i))
        if fill < 1:
            cells.append(f'<rect class="dim" x="{x}" y="{y}" width="8" height="8" rx="1.6"/>')
        if fill:
            cells.append(f'<rect class="lit" x="{x}" y="{y}" width="{8 * fill:g}" height="8" rx="{1.6 * fill:g}"/>')
    return f'<svg class="dots" viewBox="0 0 100 100" aria-hidden="true" focusable="false">{"".join(cells)}</svg>'


def of_total(group, counter):
    return f"{shown(group['total'])}{counter}中{shown(group['count'])}{counter}" if group["total"] else ""


def draw_proportions(d):
    out = []
    for g in d["groups"]:
        count = f'<dd class="count">{escape(of_total(g, d["counter"]))}</dd>' if g["total"] else ""
        out.append(f'<dl class="sample"><dt>{escape(g["label"])}</dt><dd class="rate">{shown(g["percent"])}<span>%</span></dd>'
                   f'{count}<dd aria-hidden="true">{dots(g["percent"])}</dd></dl>')
    return f'<div class="samples n{len(out)}">{"".join(out)}</div>', ""


def table_proportions(d):
    return ["群", "割合", "内訳"], [[g["label"], shown(g["percent"]) + "%", of_total(g, d["counter"]) or "人数の記載なし"]
                                for g in d["groups"]]


def drawn_proportions(d):
    return [g[key] for g in d["groups"] for key in (("count", "total") if g["total"] else ("percent",))]


def numbers_proportions(d):
    return [shown(g[key]) for g in d["groups"] for key in ("percent", "total", "count") if g[key] is not None]


def pdf_proportions(d, tok):
    head = r"(?:群\s*割合\s*内訳\s*)?"
    groups = [
        tok(g["label"]) + r"\s*" + tok(f"{shown(g['percent'])}%")
        + (r"\s*" + tok(of_total(g, d["counter"])) if g["total"] else r"(?:\s*人数の記載なし)?")
        for g in d["groups"]
    ]
    return head + (r"\s*" + head).join(groups)


# --- 効果量と区間：差は0、比は1を境に、どちらに有利かを示す ------------------------------------------------------

def read_forest(f):
    scale = f.choice("scale", ("difference", "ratio"), "difference")
    data = {"scale": scale, "measure": f.text("measure", 14), "unit": f.text("unit", 6, needed=False),
            "interval": f.text("interval", 12, needed=False) or "95%信頼区間",
            "favours": f.texts("favours", 2, 2, 16), "rows": []}
    for r in f.items("rows", 1, 10, "行"):
        label, detail = r.text("label", 14), r.text("detail", 12, needed=False)
        value, lower, upper = r.number("value"), r.number("lower", needed=False), r.number("upper", needed=False)
        pooled = r.choice("pooled", (False, True), False)
        if (lower is None) != (upper is None):
            r.fail("lowerとupper", "は両方書くか、報告がなければ両方省きます")
            lower = upper = None
        elif lower is not None and not lower <= value <= upper:
            r.fail("", f"の区間が値を挟んでいません（{shown(lower)}、{shown(value)}、{shown(upper)}）")
            lower = upper = None
        if scale == "ratio" and min(v for v in (value, lower) if v is not None) <= 0:
            r.fail("", "の比は0より大きい数にします")
            value, lower, upper = Decimal(1), None, None
        r.finish()
        data["rows"].append({"label": label, "detail": detail, "value": value, "lower": lower, "upper": upper,
                             "pooled": pooled})
    return data


def linear_ticks(low, high):
    step = next(s for s in (10.0 ** e * m for e in range(-6, 12) for m in (1, 2, 5)) if (high - low) / s <= 5)
    first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
    # 基準の線が端に来ると、反対側に有利な範囲が見えない。
    first, last = min(first, -1), max(last, 1)
    return [round(i * step, 10) for i in range(first, last + 1)]


RATIO_TICKS = ((0.01, 0.1, 1, 10, 100), (0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20), (0.25, 0.5, 1, 2, 4),
               (0.5, 0.7, 1, 1.4, 2), (0.7, 0.8, 0.9, 1, 1.1, 1.25, 1.4), (0.9, 0.95, 1, 1.05, 1.1))


def ratio_ticks(low, high):
    """The finest set of ratios that covers the data with some room on both sides of 1."""
    for ticks in reversed(RATIO_TICKS):
        inside = [i for i, t in enumerate(ticks) if low < t < high]
        first = max((i for i, t in enumerate(ticks) if t <= low), default=None)
        last = min((i for i, t in enumerate(ticks) if t >= high), default=None)
        if first is not None and last is not None and len(inside) <= 5:
            one = ticks.index(1)
            return list(ticks[min(first, one - 1):max(last, one + 1) + 1])
    ends = math.floor(math.log10(low)), math.ceil(math.log10(high))
    return [10.0 ** e for e in range(min(ends[0], -1), max(ends[1], 1) + 1)]


def interval_text(row, signed):
    if row["lower"] is None:
        return "区間の報告なし"
    return f"{shown(row['lower'], signed=signed)}〜{shown(row['upper'], signed=signed)}"


def forest_heading(d):
    return d["measure"] + (f"（{d['unit']}）" if d["unit"] else "") + "と" + d["interval"]


def draw_forest(d):
    ratio = d["scale"] == "ratio"
    rows = d["rows"]
    points = [float(v) for r in rows for v in (r["value"], r["lower"], r["upper"]) if v is not None]
    neutral = 1 if ratio else 0
    ticks = (ratio_ticks if ratio else linear_ticks)(min(points + [neutral]), max(points + [neutral]))
    place = math.log if ratio else float
    start, end = place(ticks[0]), place(ticks[-1])

    def at(value):
        return f"{100 * (place(float(value)) - start) / (end - start):.3f}".rstrip("0").rstrip(".")

    guides = "".join(f'<i class="{"neutral" if t == neutral else "guide"}" style="left:{at(t)}%"></i>' for t in ticks)
    lines = []
    for r in rows:
        drawn = ""
        if r["lower"] is not None:
            left, size = float(at(r["lower"])), float(at(r["upper"])) - float(at(r["lower"]))
            middle = 100 * (float(at(r["value"])) - left) / size if size else 50
            shape = f"--middle:{middle:.1f}%;" if r["pooled"] else ""
            drawn = f'<i class="{"pooled" if r["pooled"] else "interval"}" style="{shape}left:{left:g}%;width:{size:.3f}%"></i>'
        if not (r["pooled"] and drawn):
            drawn += f'<i class="estimate" style="left:{at(r["value"])}%"></i>'
        detail = f'<small>{escape(r["detail"])}</small>' if r["detail"] else ""
        lines.append(f'<div class="trial{" sum" if r["pooled"] else ""}"><b>{escape(r["label"])}{detail}</b>'
                     f'<div class="track" aria-hidden="true">{guides}{drawn}</div><div class="numbers">'
                     f'<strong>{shown(r["value"], signed=not ratio)}</strong><span>{interval_text(r, not ratio)}</span></div></div>')
    scale = "".join(f'<span style="left:{at(t)}%">{shown(Decimal(repr(t)).normalize(), signed=not ratio)}</span>' for t in ticks)
    label, detail = (max(room(r[key]) for r in rows) + .2 for key in ("label", "detail"))
    values = max(width(shown(r["value"], signed=not ratio)) for r in rows) * 1.35
    intervals = max(width(interval_text(r, not ratio)) for r in rows) * 1.1
    left, right = map(escape, d["favours"])
    return (f'<div class="forest" style="--label:{label:.1f};--detail:{detail:.1f};--values:{values + .2:.1f}em;--intervals:{intervals + .3:.1f}em">{"".join(lines)}'
            f'<div class="trial ticks" aria-hidden="true"><div class="axis">{scale}</div></div>'
            f'<div class="trial ends"><div class="favours"><span>{left}</span><span>{right}</span></div></div></div>'), forest_heading(d)


def table_forest(d):
    signed = d["scale"] == "difference"
    left, right = d["favours"]
    neutral = "1" if d["scale"] == "ratio" else "0"
    rows = [[r["label"] + (f"（{r['detail']}）" if r["detail"] else ""), shown(r["value"], signed=signed), interval_text(r, signed)]
            for r in d["rows"]]
    measure = d["measure"] + (f"（{d['unit']}）" if d["unit"] else "")
    return ["対象", measure, d["interval"]], [*rows, [f"{neutral}より小さい値", left, ""], [f"{neutral}より大きい値", right, ""]]


def drawn_forest(d):
    return [r[key] for r in d["rows"] for key in ("value", "lower", "upper") if r[key] is not None]


def numbers_forest(d):
    return [shown(value, signed=d["scale"] == "difference") for value in drawn_forest(d)]


def pdf_forest(d, tok):
    signed = d["scale"] == "difference"
    measure = d["measure"] + (f"（{d['unit']}）" if d["unit"] else "")
    head = rf"(?:{tok(forest_heading(d))}|対象\s*{tok(measure)}\s*{tok(d['interval'])})?\s*"
    rows = [
        tok(r["label"])
        + (rf"[()（）\s]*{tok(r['detail'])}[()（）\s]*" if r["detail"] else r"\s*")
        + tok(shown(r["value"], signed=signed)) + r"\s*" + tok(interval_text(r, signed))
        for r in d["rows"]
    ]
    return head + (r"\s*" + head).join(rows)


# --- 量の比較：0から始まる横棒。内訳があれば積み上げる ------------------------------------------------------------

def read_bars(f):
    series = f.texts("series", 2, 4, 8, needed=False)
    unit, reading = f.text("unit", 8), f.text("reading", 20, needed=False)
    data = {"unit": unit, "reading": reading, "series": series, "rows": []}
    for r in f.items("rows", 2, 8, "行"):
        label = r.text("label", 24)
        if series:
            raw = r.data.pop("values", None)
            if not isinstance(raw, list) or len(raw) != len(series):
                r.fail("values", f"はseriesと同じ{len(series)}件の一覧にします")
                raw = [0] * len(series)
            entry = Fields({name: item for name, item in zip(series, raw)}, r.where, r.issues)
            values = [entry.number(name, low=0) for name in series]
        else:
            values = [r.number("value", low=0)]
        r.finish()
        data["rows"].append({"label": label, "values": values})
    highlight = f.number("highlight", needed=False, low=1, high=max(1, len(data["rows"])), whole=True)
    if series and highlight is not None:
        f.fail("highlight", "は内訳のない棒だけで使います")
    data["highlight"] = int(highlight) if highlight else 0
    if data["rows"] and not any(sum(r["values"]) for r in data["rows"]):
        f.fail("rows", "の値がすべて0です")
    return data


def draw_bars(d):
    series, rows, unit = d["series"], d["rows"], escape(behind(d["unit"]))
    colon = "：" if any(re.search(r"[\dA-Za-z]$", name) for name in series) else ""  # 案1の100円が、案1100円と読めないようにする
    top = max(sum(r["values"]) for r in rows) or Decimal(1)
    # 棒の中に書けない細い区画が1つでもあれば、数はすべての行で棒の上に書く。
    inside = all(v * 100 / top >= 12 for r in rows for v in r["values"] if v)
    out = []
    for number, r in enumerate(rows, 1):
        parts = "".join(f'<i class="k{i}" style="width:{float(100 * v / top):.3f}%">'
                        + (f"<b>{shown(v)}</b>" if series and inside else "") + "</i>" for i, v in enumerate(r["values"]) if v)
        spoken = "、".join(f"<span>{escape(name)}{colon}{shown(v)}{unit}</span>" for name, v in zip(series, r["values"]))
        detail = f'<small{" class=heard" if inside else ""}>{spoken}</small>' if series else ""
        quiet = " quiet" if d["highlight"] and number != d["highlight"] else ""
        out.append(f'<div class="barline{quiet}"><span>{escape(r["label"])}{detail}</span><div class="bar" aria-hidden="true">{parts}</div>'
                   f'<strong>{shown(sum(r["values"]))}<small>{unit}</small></strong></div>')
    legend = "".join(f'<span><i class="k{i}"></i>{escape(name)}</span>' for i, name in enumerate(series))
    totals = max(width(shown(sum(r["values"]))) * 1.4 for r in rows) + room(behind(d["unit"])) + .2
    return ((f'<div class="legend" aria-hidden="true">{legend}</div>' if legend else "")
            + f'<div class="bars" style="--totals:{totals:.1f}em">{"".join(out)}</div>'), d["reading"]


def table_bars(d):
    unit = d["unit"] + (f"、{d['reading']}" if d["reading"] else "")
    if not d["series"]:
        return ["項目", f"値（{unit}）"], [[r["label"], shown(r["values"][0])] for r in d["rows"]]
    return (["項目", *(f"{name}（{d['unit']}）" for name in d["series"]), f"合計（{unit}）"],
            [[r["label"], *map(shown, r["values"]), shown(sum(r["values"]))] for r in d["rows"]])


def drawn_bars(d):
    return [v for r in d["rows"] for v in r["values"] if v]


def numbers_bars(d):
    return [*map(shown, drawn_bars(d)), *(shown(sum(r["values"])) for r in d["rows"])]


def pdf_bars(d, tok):
    header, _ = table_bars(d)
    thead = r"\s*".join(tok(h) for h in header)
    reading = rf"(?:{tok(d['reading'])}\s*)?" if d["reading"] else ""
    legend = (r"(?:" + r"\s*".join(tok(s) for s in d["series"]) + r"\s*)?") if d["series"] else ""
    head = rf"(?:{reading}{legend}|{thead}\s*)"
    u = behind(d["unit"]).strip()
    unit_opt = rf"(?:\s*{tok(u)})?" if u else ""
    if not d["series"]:
        rows = [tok(r["label"]) + r"\s*" + tok(shown(r["values"][0])) + unit_opt for r in d["rows"]]
    else:
        allowed = "".join(dict.fromkeys(unicodedata.normalize("NFKC", "".join(d["series"]) + u) + "0123456789.,:、()"))
        gap = rf"[\s{re.escape(allowed)}]{{0,120}}?"
        rows = [gap.join([tok(r["label"]), *(tok(shown(v)) for v in r["values"] if v), tok(shown(sum(r["values"])))]) + unit_opt
                for r in d["rows"]]
    return head + (rf"\s*(?:{thead}\s*)?").join(rows)


# --- 流れ：案ごとの手順と、利点、制約 -----------------------------------------------------------------------------

def read_flow(f):
    routes = []
    for r in f.items("routes", 1, 3, "案"):
        route = {"label": r.text("label", 18), "steps": [], "plus": r.text("plus", 60, needed=False),
                 "minus": r.text("minus", 60, needed=False)}
        for s in r.items("steps", 2, 5, "手順"):
            route["steps"].append({"where": s.text("where", 12, needed=False), "what": s.text("what", 18),
                                   "icon": s.choice("icon", (*ICONS, ""), "")})
            s.finish()
        r.finish()
        routes.append(route)
    if len({(bool(r["plus"]), bool(r["minus"])) for r in routes}) > 1:
        f.fail("routes", "の利点（plus）と制約（minus）は、すべての案にそろえて書きます")
    return {"routes": routes}


def draw_flow(d):
    out = []
    for r in d["routes"]:
        steps = "".join(
            "<li>" + (f'<i class="icon {s["icon"]}" aria-hidden="true"></i>' if s["icon"] else f'<i class="step" aria-hidden="true">{n}</i>')
            + (f"<span>{escape(s['where'])}</span>" if s["where"] else "") + f"<b>{escape(s['what'])}</b></li>"
            for n, s in enumerate(r["steps"], 1))
        sides = "".join(f'<div class="{kind}"><b>{name}</b><p>{escape(r[kind])}</p></div>'
                        for kind, name in (("plus", "利点"), ("minus", "制約")) if r[kind])
        out.append(f'<div class="route"><p class="route-name">{escape(r["label"])}</p><ol style="--steps:{len(r["steps"])}">{steps}</ol>{sides}</div>')
    dense = " dense" if len(out) * max(len(r["steps"]) for r in d["routes"]) > 6 else ""
    return f'<div class="routes n{len(out)}{dense}">{"".join(out)}</div>', ""


def table_flow(d):
    sides = [(key, name) for key, name in (("plus", "利点"), ("minus", "制約")) if d["routes"][0][key]]
    rows = []
    for r in d["routes"]:
        steps = "、".join(f"{n}. {s['where']}{'で' if s['where'] else ''}{s['what']}" for n, s in enumerate(r["steps"], 1))
        rows.append([r["label"], steps, *(r[key] for key, _ in sides)])
    return ["案", "手順", *(name for _, name in sides)], rows


# --- 対照：短い語でそろえた比較表 -----------------------------------------------------------------------------------

def read_matrix(f):
    columns = f.texts("columns", 2, 4, 14)
    data = {"columns": columns, "rows": []}
    for r in f.items("rows", 2, 7, "行") if columns else ():
        label, cells = r.text("label", 14), r.texts("cells", len(columns), len(columns), 34)
        r.finish()
        data["rows"].append({"label": label, "cells": cells})
    data["highlight"] = int(f.number("highlight", needed=False, low=1, high=max(1, len(columns)), whole=True) or 0)
    return data


def draw_matrix(d):
    chosen = d["highlight"]
    head = "".join(f'<th scope="col"{" class=chosen" if n == chosen else ""}>{escape(name)}</th>' for n, name in enumerate(d["columns"], 1))
    rows = "".join(f'<tr><th scope="row">{escape(r["label"])}</th>' + "".join(
        f'<td data-col="{escape(name)}"{" class=chosen" if n == chosen else ""}><div>{escape(cell)}</div></td>'
        for n, (name, cell) in enumerate(zip(d["columns"], r["cells"]), 1)) + "</tr>" for r in d["rows"])
    return f'<table class="matrix"><thead><tr><td></td>{head}</tr></thead><tbody>{rows}</tbody></table>', ""


def table_matrix(d):
    return ["項目", *d["columns"]], [[r["label"], *r["cells"]] for r in d["rows"]]


# --- 1つの数：判断の分かれ目になる値 --------------------------------------------------------------------------------

def read_number(f):
    return {"prefix": f.text("prefix", 3, needed=False), "value": f.number("value"), "unit": f.text("unit", 8),
            "points": f.texts("points", 1, 3, 48)}


def draw_number(d):
    prefix = f"<small>{escape(d['prefix'])}</small>" if d["prefix"] else ""
    points = "".join(f"<p>{escape(p)}</p>" for p in d["points"])
    # 数だけの幅と、前置きと単位も入れた1行の幅。枠が狭いとき、CSSはこの幅が収まる大きさまで文字を縮める。
    digits = sum(.27 if c in ",." else .55 for c in shown(d["value"]))
    line = digits + .36 * room(d["prefix"] + behind(d["unit"])) + .15
    return (f'<div class="headline"><p class="hero" style="--digits:{digits:.2f};--line:{line:.2f}">{prefix}{shown(d["value"])}'
            f'<span>{escape(behind(d["unit"]))}</span></p><div class="points">{points}</div></div>'), ""


def table_number(d):
    return ["値", "読み方"], [[d["prefix"] + shown(d["value"]) + behind(d["unit"]), "".join(d["points"])]]


def pdf_number(d, tok):
    return r"(?:値\s*読み方\s*)?" + tok(d["prefix"] + shown(d["value"]) + behind(d["unit"])) + "".join(r"\s*" + tok(p) for p in d["points"])


@dataclass(frozen=True)
class Kind:
    read: object
    draw: object
    table: object
    drawn: object = lambda d: []
    numbers: object = lambda d: []
    pdf: object = lambda d, tok: ""


KINDS = {
    "proportions": Kind(read_proportions, draw_proportions, table_proportions, drawn_proportions, numbers_proportions, pdf_proportions),
    "forest": Kind(read_forest, draw_forest, table_forest, drawn_forest, numbers_forest, pdf_forest),
    "bars": Kind(read_bars, draw_bars, table_bars, drawn_bars, numbers_bars, pdf_bars),
    "flow": Kind(read_flow, draw_flow, table_flow),
    "matrix": Kind(read_matrix, draw_matrix, table_matrix),
    "number": Kind(read_number, draw_number, table_number, lambda d: [d["value"]], lambda d: [shown(d["value"])], pdf_number),
}


def loads(text):
    """JSON with exact decimals. A key written twice is an error, because only one of the values would be drawn."""
    def pairs(items):
        keys = [key for key, _ in items]
        if len(set(keys)) != len(keys):
            raise ValueError(f"同じ項目が2回あります：{'、'.join(sorted({k for k in keys if keys.count(k) > 1}))}")
        return dict(items)

    def constant(name):
        raise ValueError(f"{name}は使えません")

    try:
        return json.loads(text, parse_float=Decimal, object_pairs_hook=pairs, parse_constant=constant)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSONとして読めません（{exc.lineno}行目{exc.colno}文字目）") from None


def read(data, issues, where=""):
    """One panel from its JSON object. Problems are added to issues, and None is returned when it cannot be drawn."""
    before = len(issues)
    f = Fields(data, where, issues)
    kind = f.choice("kind", tuple(KINDS), None)
    if kind is None:
        return None
    title, note, refs = f.text("title", 30), f.text("note", 90, needed=False), f.refs()
    content = KINDS[kind].read(f)
    f.finish()
    return None if len(issues) > before else Panel(kind, title, note, refs, content)


def parse(text):
    issues = []
    panel = read(loads(text), issues)
    if panel is None:
        raise ValueError("図を直してください。" + "。".join(issues))
    return panel


def blocks(text):
    """The figure blocks of a manuscript as (line of the opening fence, JSON text)."""
    fence, found = None, []
    for number, line in enumerate(text.splitlines(), 1):
        if fence:
            if report_lint.closes(line, fence):
                if body is not None:
                    found.append((start, "\n".join(body)))
                fence = None
            elif body is not None:
                body.append(line)
        elif opening := report_lint.FENCE.match(line):
            fence, start = opening[1], number
            body = [] if is_figure(line[opening.end():]) else None
    return found


def is_figure(info):
    return info.strip().partition(" ")[0].lower() == "figure"


def as_tables(text):
    """The manuscript with every figure written as a table, for readers that cannot draw one."""
    lines = text.splitlines()
    for start, source in reversed(blocks(text)):
        lines[start - 1:start + 1 + source.count("\n") + bool(source)] = parse(source).markdown().splitlines()
    return "\n".join(lines) + "\n"


# 文字のある要素の色は、ページ側が --fg と --bg の対で決める。ここでは値だけを渡す。印（i と svg）は色を直に持つ。
CSS = """
.fig{container-type:inline-size;margin:0}
.fig :is(figcaption,li b,.route-name,.barline>span,.favours span){word-break:auto-phrase}
.fig figcaption{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:.1em 1.2em;font-size:1.12em;line-height:1.45;font-weight:700;--fg:var(--deep)}
.fig figcaption small{font-size:max(var(--floor),.8em);font-weight:400;--fg:var(--muted)}
.fig .fig-note{--fg:var(--muted);font-size:max(var(--floor),.94em);line-height:1.6;margin:.75em 0 0;max-width:none}
.fig :is(i,b,dt,dd,dl,ol,li){font-style:normal;margin:0}
.samples{display:grid;gap:7%;text-align:center;margin-top:.7em}
.samples.n2{grid-template-columns:repeat(2,minmax(0,1fr))}
.samples.n3{grid-template-columns:repeat(3,minmax(0,1fr));gap:4%}
.sample{display:grid;justify-items:center;align-content:start;--fg:var(--main);--lit:var(--k0)}
.sample:nth-child(2){--fg:var(--other);--lit:var(--k1)}
.sample:nth-child(3){--fg:var(--deep);--lit:var(--k2)}
.sample dt{font-weight:700;line-height:1.4}
.fig .rate{font:600 2.8em/1.12 var(--num);letter-spacing:-.03em}
.rate span{font-size:.5em;padding-left:.06em;letter-spacing:0}
.fig .count{--fg:var(--muted);font-size:max(var(--floor),.94em);line-height:1.5}
.dots{width:6.6em;max-width:100%;height:auto;display:block;margin:.5em auto 0}
.dots .lit{fill:var(--lit)}
.dots .dim{fill:#dfe4e6}
.forest{margin-top:.9em}
.trial{display:grid;grid-template-columns:max(var(--label)*1em,var(--detail)*max(var(--floor),.85em)) minmax(0,1fr) auto;align-items:center;column-gap:1.3em;line-height:1.3}
.trial>b{padding:.3em 0}
.trial b{font-weight:700}
.trial b small{display:block;font-weight:400;font-size:max(var(--floor),.85em);--fg:var(--muted)}
.track,.axis{position:relative;min-height:2.5em}
.track{align-self:stretch}
.track i,.axis span{position:absolute;display:block}
.track .guide,.track .neutral{top:0;bottom:0;border-left:1px solid var(--line)}
.track .neutral{border-left:2px solid var(--muted);margin-left:-1px}
.interval{height:.7em;top:50%;transform:translateY(-50%);border-inline:2px solid var(--k0);background:linear-gradient(var(--k0),var(--k0)) center/100% 2px no-repeat}
.estimate{width:.7em;height:.7em;top:50%;transform:translate(-50%,-50%);background:var(--k0);outline:2px solid var(--paper)}
.pooled{height:1em;top:50%;transform:translateY(-50%);background:var(--k0);clip-path:polygon(0 50%,var(--middle) 0,100% 50%,var(--middle) 100%);min-width:6px}
.trial.sum{border-top:1px solid var(--line)}
.numbers,.trial:is(.ticks,.ends):after{display:grid;grid-template-columns:var(--values) var(--intervals);align-items:baseline;gap:.8em;text-align:right;white-space:nowrap;font-family:var(--num);font-variant-numeric:tabular-nums}
.trial:is(.ticks,.ends):after{content:"";width:calc(var(--values) + var(--intervals) + .8em)}
.numbers strong{font-size:1.2em;--fg:var(--main)}
.axis{grid-column:2;border-top:1px solid var(--muted);min-height:1.7em}
.axis span{transform:translateX(-50%);--fg:var(--muted);font:400 max(var(--floor),.92em)/1.4 var(--num);white-space:nowrap;top:.25em}
.favours{grid-column:2;display:flex;justify-content:space-between;gap:.6em;font-size:max(var(--floor),.92em);line-height:1.45;--fg:var(--deep);font-weight:600}
.favours span{flex:1}
.favours span:last-child{text-align:right}
.favours span:first-child:before{content:"← "}
.favours span:last-child:after{content:" →"}
.legend{display:flex;flex-wrap:wrap;gap:.2em 1.3em;margin:.7em 0 0;font-size:max(var(--floor),.96em)}
.legend span{display:flex;align-items:center;gap:.4em}
.legend i{width:.8em;height:.8em;border-radius:2px}
.bars{display:grid;gap:.7em;margin-top:.8em}
.barline{display:grid;grid-template-columns:minmax(0,1fr) var(--totals);column-gap:.7em;row-gap:.25em;align-items:center;line-height:1.4}
.barline>span{grid-column:1/-1;font-weight:700}
.barline>span small{font-weight:400;--fg:var(--muted);font-size:max(var(--floor),.88em);margin-left:.8em}
.barline>span small span{white-space:nowrap}
.barline>strong{font:600 1.24em/1.2 var(--num);text-align:right;white-space:nowrap}
.barline>strong small{font:700 max(var(--floor),.8em)/1 var(--sans);padding-left:.12em}
.bar{display:flex;height:1.5em;gap:2px;border-left:1px solid var(--muted)}
.bar i{display:grid;place-items:center;min-width:2px}
.bar i:last-child{border-radius:0 4px 4px 0}
.bar i b{font:600 max(var(--floor),.93em)/1 var(--num)}
.fig .heard{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
.k0{--bg:var(--k0);--fg:var(--k0-ink);background:var(--k0)}
.k1{--bg:var(--k1);--fg:#fff;background:var(--k1)}
.k2{--bg:var(--k2);--fg:#fff;background:var(--k2)}
.k3{--bg:var(--k3);--fg:#fff;background:var(--k3)}
.quiet .k0{--bg:#a3aeb3;background:#a3aeb3}
.quiet>strong{--fg:var(--muted)}
.routes{display:grid;gap:0;margin-top:.7em}
.routes.n2{grid-template-columns:repeat(2,minmax(0,1fr))}
.routes.n3{grid-template-columns:repeat(3,minmax(0,1fr))}
.route{display:grid;grid-template-rows:subgrid;grid-row:span 4;align-items:start;padding-right:1.6em;row-gap:0}
.routes.n1 .route{padding-right:0}
.route+.route{border-left:1px solid var(--line);padding:0 0 0 1.6em}
.routes.n3 .route{padding-right:1.1em}
.routes.n3 .route+.route{padding-left:1.1em}
.fig .route p{margin:0;max-width:none}
.fig .route .route-name{font-weight:700;font-size:1.2em;line-height:1.4;--fg:var(--deep)}
.fig .route ol{display:grid;grid-template-columns:repeat(var(--steps),minmax(0,1fr));gap:2em;list-style:none;padding:0;margin:.65em 0 .8em;align-self:stretch}
.fig .route li{position:relative;display:grid;justify-items:center;align-content:center;text-align:center;--bg:var(--fade);padding:.85em .3em;border-radius:8px;line-height:1.4}
.fig .route li span{--fg:var(--muted);font-size:max(var(--floor),.93em)}
.fig .route li b{--fg:var(--deep);font-weight:700}
.fig .route li+li:before,.fig .route li+li:after{content:"";position:absolute;top:50%;left:-1.7em;width:1.3em;border-top:2px solid var(--main)}
.fig .route li+li:after{width:.5em;height:.5em;left:-.95em;border-right:2px solid var(--main);transform:translateY(-45%) rotate(45deg)}
.fig .route li .step{color:var(--main);font:600 1.5em/1.2 var(--num);margin-bottom:.1em}
.icon{display:block;position:relative;height:1.85em;width:1.55em;border:2.5px solid var(--main);color:var(--main);border-radius:3px}
.fig .icon{margin:.1em 0 .6em}
.icon:before,.icon:after{content:"";display:block;position:absolute}
.file:before{inset:22% 18%;border-block:2px solid currentColor}
.file:after{top:46%;inset-inline:18%;border-top:2px solid currentColor}
.icon.device{width:2.25em;height:1.5em}
.fig .icon.device{margin-bottom:.95em}
.device:before{width:2px;height:.4em;left:calc(50% - 1px);bottom:-.45em;background:currentColor}
.device:after{width:60%;left:20%;bottom:-.52em;border-top:2.5px solid currentColor}
.icon.store{width:2.1em}
.store:before{top:46%;inset-inline:0;border-top:2.5px solid currentColor}
.store:after{inset:16% 67% 16% 10%;border-block:3px solid currentColor}
.icon.search{width:1.55em;height:1.55em;border-radius:50%}
.fig .icon.search{margin:.1em .4em .9em 0}
.search:after{height:3px;width:.8em;right:-.68em;bottom:-.32em;background:currentColor;transform:rotate(45deg);border-radius:2px}
.plus,.minus{display:grid;grid-template-columns:2.4em minmax(0,1fr);gap:.7em;border-top:1px solid var(--line);padding:.55em 0;line-height:1.55}
.plus b{--fg:var(--main)}
.minus b{--fg:var(--other)}
.fig .matrix{width:100%;border-collapse:collapse;margin-top:.8em;font-size:1em;line-height:1.5}
.fig .matrix :is(th,td){position:static;min-width:0;padding:.6em .8em;border:0;border-bottom:1px solid var(--line);text-align:left;vertical-align:top;font-size:1em;font-weight:400}
.fig .matrix thead :is(th,td){border-bottom:2px solid var(--main);--bg:var(--paper)}
.fig .matrix th{font-weight:700;--fg:var(--deep)}
.fig .matrix tbody th{white-space:nowrap}
.fig .matrix .chosen{--bg:var(--fade)}
.fig .matrix thead .chosen{--bg:var(--main);--fg:#fff}
.fig .headline{display:grid;grid-template-columns:auto minmax(0,1fr);align-items:center;gap:.8em 2.4em;margin-top:.6em;--space:100cqi - 12.4em}
/* As large as fits beside the text (10em of it), or across a narrow figure. Below 2.6em the unit goes to the next line instead. */
.fig .hero{display:flex;flex-wrap:wrap;align-items:baseline;gap:.1em .072em;font:600 min(5em,(var(--space))/var(--digits),max(2.6em,(var(--space))/var(--line)))/1 var(--num);letter-spacing:-.04em;--fg:var(--main);margin:0;white-space:nowrap}
.fig .hero :is(span,small){font:700 max(var(--floor),.36em)/1 var(--sans);letter-spacing:0}
.fig .points p{margin:0;line-height:1.65}
.fig .points p+p{margin-top:.5em}
@container (max-width:36em){
.fig .headline{grid-template-columns:minmax(0,1fr);--space:100cqi}
.trial{grid-template-columns:minmax(0,1fr) auto;gap:.1em 1em;padding:.4em 0}
.trial .numbers{grid-column:2;grid-row:1}
.trial:is(.ticks,.ends):after{display:none}
.track{grid-column:1/-1;grid-row:2;margin:0 1.1em;min-height:1.9em}
.trial.ticks,.trial.ends{padding:0}
.axis,.favours{grid-column:1/-1}
.axis{margin:0 1.1em}
@STACK(.routes)
.fig .matrix,.fig .matrix :is(tbody,tr,tbody th,td){display:block;width:100%}
.fig .matrix thead{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
.fig .matrix tbody th{--bg:var(--fade);border-bottom:0;padding:.5em .7em;white-space:normal}
.fig .matrix tbody td{display:grid;grid-template-columns:minmax(5em,32%) minmax(0,1fr);gap:.7em;padding:.5em .7em;border-bottom:1px solid var(--thin)}
.fig .matrix tbody td.chosen{--bg:var(--paper);--fg:var(--main);font-weight:700}
.fig .matrix td:before{content:attr(data-col);color:var(--muted);font-size:max(var(--floor),.88em);font-weight:400}
}
@container (max-width:58em){
@STACK(.dense)
}
@container (max-width:24em){
.fig .route ol{grid-template-columns:minmax(0,1fr);gap:1.5em}
.fig .route li{grid-template-columns:2.6em minmax(0,1fr) minmax(0,1.4fr);align-items:center;justify-items:start;text-align:left;padding:.6em .8em;gap:.5em}
.fig .route li i{margin:0}
.fig .route li:not(:has(span)){grid-template-columns:2.6em minmax(0,1fr)}
.fig .route li+li:before{top:-1.3em;left:2em;width:0;height:1em;border-top:0;border-left:2px solid var(--main)}
.fig .route li+li:after{top:-.75em;left:calc(2em - .2em);transform:rotate(135deg)}
.samples.n3 .rate{font-size:2.1em}
}
@media (forced-colors:active){.track i,.bar i,.legend i{forced-color-adjust:none}.dots .lit{fill:CanvasText}.dots .dim{fill:Canvas;stroke:CanvasText;stroke-width:.6}}
"""
# 案を縦に積む規則。狭いときと、手順が多くて横に並べると窮屈なときの2か所で使う。
CSS = re.sub(r"@STACK\((.*?)\)", r"""\1:is(.n2,.n3){grid-template-columns:minmax(0,1fr);gap:1.6em}
\1:is(.n1,.n2,.n3) .route{grid-row:auto;grid-template-rows:none;border-left:0;padding:0}""", CSS)
