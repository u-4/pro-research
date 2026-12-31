"""How the research was done, for its reader: searches, sources that could not be read, and the quoted passages.

Every line comes from the records of the research folder. What came from the reader's own notes, or from a service
under contract, appears only as a number.
"""
from __future__ import annotations

from html import escape
import re
from urllib.parse import urlsplit

import _core
import biblio
import corpus
import ledger
from report_html import safe_url, table

OWN = "personal-kb"
CONTRACTED = re.compile(r"(?:^|\.)(?:uptodate|openevidence)\.com$")
FAILURES = {"paywall_or_wall": "有料か、閲覧の制限", "not_found_404": "ページがない", "short_or_garbled": "本文が短いか、文字化け",
            "image_locked": "文字のない画像"}
SEARCHES = (("3_study_registries", "試験の登録簿"), ("4_online_resources_and_browsing", "ウェブ検索"),
            ("5_citation_searching", "引用文献と被引用文献"))


def host(url):
    try:
        return (urlsplit(url or "").hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def link(url, label):
    return f'<a href="{escape(url)}" rel="noreferrer">{escape(label)}</a>' if safe_url(url) else escape(label)


def labels(report):
    """What the report calls each source: the words around its address in the list of sources."""
    found = {}
    for line in report.splitlines():
        urls = re.findall(r"https?://[^\s<>()\[\]「」（）、。]+", line)
        words = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
        words = re.sub(r"https?://\S+", "", words).strip(" -*・|\t。、:：")
        words = re.sub(r"^(?:\d+[.)]|\[\d+\])\s*", "", words)
        if len(urls) == 1 and 0 < len(words) <= 160 and "|" not in words:
            found.setdefault(_core.normalize_url_key(urls[0]), words)
    return found


def checks(gates):
    """What was compared by machine before delivery, in the reader's words. What was not looked up is named as such."""
    counts, book = gates.get("ledger", {}).get("counts", {}), gates.get("bibliography", {})

    def active(kind):
        """The records in use. The ledger counts the withdrawn ones next to them."""
        count = counts.get(kind, 0)
        return int(count.get("active", 0) if isinstance(count, dict) else count)

    facts, derived = active("F"), active("D")
    pubmed = {"ok": "PubMedの書誌と撤回の有無を照合し、食い違いはありませんでした。",
              "mismatch": "PubMedの記録と合わない文献か、撤回された論文が残っています。",
              "failed": "PubMedに照会できず、書誌と撤回の有無を確かめられませんでした。",
              "skipped_offline": "PubMedとの照合は、この版では行っていません。"}.get(book.get("pubmed_live_verify"))
    notices = {"ok": "PubMedにない論文は、CrossrefとOpenAlexで撤回の有無を調べました。",
               "retracted": "引用した論文の中に、撤回されたものが残っています。",
               "failed": "一部の論文は、撤回の有無を照会できませんでした。",
               "skipped_offline": None if pubmed else "撤回の有無は、この版では調べていません。"}.get(book.get("doi_notices"))
    lines = [f"引用{facts}件を、保存した原文と一字一句照合しました。" if facts else None,
             f"計算{derived}件を、引用した数値から計算し直しました。" if derived else None, pubmed, notices]
    return [line for line in lines if line]


def searched(items, own):
    """Rows of the table of places searched, and the search terms used in each database."""
    rows = [[escape(db["label"].partition(" (")[0]), str(sum(s["database"] == db["id"] for s in items["8_full_search_strategies"])),
             str(db["raw_records"]), str(db["failed_searches"] or "なし")] for db in items["1_database_name"]["searched"]]
    for key, name in SEARCHES:
        records = items[key].get("records", []) if isinstance(items[key], dict) else items[key] if isinstance(items[key], list) else []
        if records:
            rows.append([name, str(len(records)), str(sum(int(record["hits"]) for record in records)), "なし"])
    if own:
        rows.append(["手元の資料", "―", str(own), "なし"])
    terms = [f"<li>{escape(s['platform'].partition(' (')[0])}：<code>{escape(s['query'])}</code>"
             f"（{escape(str(s['limits']))}、{s['raw_hits']}件）</li>" for s in items["8_full_search_strategies"]]
    terms += [f"<li>ウェブ検索：<code>{escape(r['query'])}</code>（{r['hits']}件）</li>" for r in items["4_online_resources_and_browsing"]["records"]]
    return rows, terms


def section(title, content):
    return f'<section><h2>{title}</h2><div class="content">{content}</div></section>'


def page(work, gates, report):
    """The sections of the page, or an empty string when the folder has no record of searches or sources."""
    rows = corpus.read_corpus_rows(work)
    items = biblio.build_prisma_report(work)["items"]
    names = labels(report)
    parts = []

    if lines := checks(gates):
        parts.append(section("納品前の照合", "<ul>" + "".join(f"<li>{line}</li>" for line in lines) + "</ul>"))

    places, terms = searched(items, sum(row["via"] == OWN and row["url_state"] == "saved_verified" for row in rows))
    if places:
        dates = [str(items["12_updates"][key] or "")[:10] for key in ("first_search_at", "last_search_at")]
        when = f"<p>検索した日は{dates[0] if dates[0] == dates[1] else '〜'.join(dates)}です。</p>" if all(dates) else ""
        used = f"<details><summary>使った検索語（{len(terms)}件）</summary><ul>{''.join(terms)}</ul></details>" if terms else ""
        parts.append(section("検索した場所", when + table(["場所", "検索した回数", "見つかった件数", "失敗した回数"], places) + used))

    lost = [row for row in rows if row["url_state"] != "saved_verified" and row["via"] != OWN and safe_url(row["url"])
            and not _core.is_proxy_host(row["url"])]
    if lost:
        entries = [[link(row["url"], names.get(row["url_key"]) or host(row["url"])), FAILURES[biblio._classify_failure_bucket(row)]] for row in lost]
        parts.append(section("開けなかったページ", "<p>別の場所から同じ資料を取得できた場合も、ここに残しています。</p>"
                             + table(["ページ", "理由"], entries)))

    facts = [f for f in ledger.read_records(work, "F") if f.get("status") == ledger.STATUS_ACTIVE]
    via = {row["name"]: row["via"] for row in rows} | {row["file"]: row["via"] for row in rows if row["file"]}
    sources, hidden = {}, 0
    for fact in facts:
        if via.get(fact["file"]) == OWN or CONTRACTED.search(host(fact.get("url"))) or not safe_url(fact.get("url") or ""):
            hidden += 1
        else:
            sources.setdefault(fact["url"], []).append(fact)
    if sources or hidden:
        blocks = []
        for url, quotes in sources.items():
            label = names.get(quotes[0].get("url_key")) or host(url)
            quoted = "".join(f"<dt>{escape(q.get('claim') or '引用')}</dt><dd><blockquote>{escape(q['text'])}</blockquote></dd>" for q in quotes)
            blocks.append(f"<details><summary>{escape(label)}（{len(quotes)}件）</summary><p>{link(url, '原文を開く')}</p><dl>{quoted}</dl></details>")
        rest = f"<p>手元の資料と契約サービスからの引用{hidden}件は、内容を載せていません。</p>" if hidden else ""
        parts.append(section("引用した原文", "<p>出典ごとに、本文の根拠にした箇所を原文のまま並べています。</p>" + "".join(blocks) + rest))
    return "".join(parts)
