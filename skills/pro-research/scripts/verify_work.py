#!/usr/bin/env python3
"""Cross-check the research record and report before delivery."""
from __future__ import annotations

import argparse
import contextlib
import csv
from datetime import datetime, timezone
import functools
import hashlib
import html
import http.client
import io
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import ParseError

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _core
import biblio
import corpus
import figures
import ledger
import render_report
import report_lint
import report_shape
import research_bridge
import routing_plan
import scholar
import visual_abstract
import x_research

ID = re.compile(r"(?<![A-Za-z0-9_])([FDAR])(\d+)(?:\s*[-–—〜～~]\s*\1?(\d+))?(?![A-Za-z0-9_])")
URL = re.compile(r"""https?://(?:[^\s<>"'`|\[\]*＊・：、。，；「」『』（）【】]|\*(?!\*))+""", re.I)
PMID = re.compile(r"(?<![A-Za-z0-9_])PMID[:：\s]*([1-9][0-9]{3,8})(?![A-Za-z0-9_])", re.I)
ANCHORED_PMID = re.compile(
    r"(?i)(?:(?<![A-Za-z0-9_])PMID[:：#\s]+|pubmed\.ncbi\.nlm\.nih\.gov/|ncbi\.nlm\.nih\.gov/pubmed/|"
    r'pub-id-type=["\']pmid["\'][^>]*>|<PMID[^>]*>|"pmid"\s*:\s*"?)([1-9][0-9]{3,8})(?![0-9])'
)
# 日付、信頼水準、SpO2やGPT-6のような名前の数字は、根拠を求める数ではない。
ASIDE = re.compile(r"(?:19|20)\d\d(?:年(?:\d{1,2}月(?:\d{1,2}日)?)?|[-/]\d{1,2}[-/]\d{1,2})?(?![\d,.])|\d{1,2}月\d{1,2}日"
                   r"|\d+(?:\.\d+)?\s*%\s*(?:信頼|信用|CI)|[A-Za-z][A-Za-z-]*\d[\d.]*")
CANONICAL = {
    "pmc.ncbi.nlm.nih.gov": r"/articles/(PMC\d+)(?:/pdf(?:/[^/]+)?)?",
    "ncbi.nlm.nih.gov": r"/pmc/articles/(PMC\d+)(?:/pdf(?:/[^/]+)?)?",
    "doi.org": r"/(10\.\d{4,9}/.+)",
    "dx.doi.org": r"/(10\.\d{4,9}/.+)",
    "clinicaltrials.gov": r"/(?:study|ct2/show)/(NCT\d{8})",
    "jrct.mhlw.go.jp": r"/(?:.*/)?(jRCT\w+)",
    "jrct.niph.go.jp": r"/(?:.*/)?(jRCT\w+)",
}


def read(path):
    if path.is_symlink():
        raise ValueError(f"{path.name} はシンボリックリンクです")
    return path.read_text(encoding="utf-8-sig") if path.exists() else ""


def authority_map(work, errors):
    path = work / "authority-map.yaml"
    raw = read(path)
    if not raw.strip():
        raise ValueError("authority-map.yaml がないか空です")
    tracks = routing_plan.parse_tracks_from_authority_map(path, [], fallback=False)
    if not tracks:
        errors.append("探索先の行がありません")
    raw = re.sub(r"(?m)(?:^|[ \t]+)#.*$", "", raw)
    if not routing_plan.DISCONFIRMING.search(raw):
        errors.append("反証・害の確認がありません")
    settings = read(work / "intake.yaml") + "\n" + raw
    personal = json.loads(read(work / "personal-search.json") or "{}")
    status = re.search(r"(?:personal(?:_layers|_sources|_data|_status)?|個人資料|本人資料|手元資料)[ \t]*[:：]"
                       r"[ \t]*(?:\n[ \t]+)?(?!null\b|\{\}|\[\]|[\"']{2})[^\s#]", raw, re.I)
    exempt = re.search(r"--no-personal\b|(?:--)?docs[-_]dir[ \t]*(?:[:=は][ \t]*)?"
                       r"(?:未設定|未指定|なし|null|none|unconfigured|not set|\[\])", settings, re.I)
    layers = personal.get("layers")
    if not (status or exempt or (isinstance(layers, dict) and any(layers.values())) or personal.get("skipped") is True):
        errors.append("手元資料の検索状況を記録してください")
    return {"tracks": len(tracks)}


def visible_lines(text):
    fence = None
    for line in text.splitlines():
        if fence:
            if report_lint.closes(line, fence):
                fence = None
            yield ""
        elif start := report_lint.FENCE.match(line):
            fence = start[1]
            yield ""
        else:
            yield line


def tables(lines):
    for i, line in enumerate(lines[:-1]):
        if not report_lint.table_head(line, lines[i + 1]):
            continue
        rows = []
        for j in range(i + 2, len(lines)):
            if "|" not in lines[j] or (j + 1 < len(lines) and report_lint.table_head(lines[j], lines[j + 1])):
                break
            rows.append((j + 1, lines[j]))
        yield report_lint.cells(line), rows


def unsupported(text, numbers):
    """The numbers a sentence states that its evidence lacks. A count below ten without a unit is left to the reader."""
    text, _ = ledger.number_spans(text)
    text, spans = ledger.number_spans(ASIDE.sub(" ", text))
    return [text[start:end] for value, start, end in spans if value not in numbers and -value not in numbers
            and (value % 1 or abs(value) >= 10 or re.match(r"\s?[%A-Za-zμ°]", text[end:]))]


def claims_table(work, errors, warnings, backing, claimed=None):
    lines = list(visible_lines(read(work / "claims-table.md")))
    ids = {(kind, int(r["id"][1:])) for kind in "FDAR" for r in ledger.read_records(work, kind)
           if r.get("status") != ledger.STATUS_TOMBSTONE and ledger._is_id(r.get("id"), kind)}
    count = 0
    for header, rows in tables(lines):
        if not any("主張" in h for h in header) or not any("台帳" in h or "参照先" in h for h in header):
            continue
        if not rows:
            errors.append("claims-table.md の主張表にデータ行がありません")
        count += len(rows)
        for number, row in rows:
            cells, stated, numbers = report_lint.cells(row), "", set()
            if len(cells) == len(header):
                stated = " ".join(c for h, c in zip(header, cells) if re.search("主張|結果|数|値", h))
                row = " ".join(c for h, c in zip(header, cells) if "台帳" in h or "参照先" in h)
            refs = ID.findall(row)
            if not refs and not re.search("未取得|未確認|該当なし|不明|推論", row):
                errors.append(f"claims-table.md:{number}: 台帳番号も未確認等の理由もありません")
            for kind, start, end in refs:
                low, high = int(start), int(end or start)
                if high < low:
                    errors.append(f"claims-table.md:{number}: 番号の範囲が逆です {kind}{start}-{end}")
                for n in range(low, high + 1):
                    if claimed is not None:
                        claimed.add(f"{kind}{n}")
                    if (kind, n) not in ids:
                        errors.append(f"claims-table.md:{number}: 台帳に {kind}{n} がありません")
                        break
                    numbers |= backing().get(f"{kind}{n}", set())
            if numbers and (absent := unsupported(stated, numbers)):
                warnings.append(f"claims-table.md:{number}: 主張の数{'、'.join(absent)}が、参照先の抜き書きにも計算にもありません")
    if not count and not errors:
        errors.append("claims-table.md に主張と台帳の参照先を示す表がありません")
    return {"rows": count}


def candidate_notices(work):
    """Retraction or concern notices already recorded in local candidates.jsonl, keyed by DOI and PMID."""
    by_doi, by_pmid = {}, {}
    raw = read(work / scholar.CANDIDATES_FILE)
    for line in raw.splitlines():
        if not line.strip():
            continue
        with contextlib.suppress(ValueError, TypeError):
            rec = json.loads(line)
            if not isinstance(rec, dict):
                continue
            notices = [str(n) for n in (rec.get("notices") or ()) if n]
            if not notices:
                continue
            if doi := research_bridge.clean_doi(str(rec.get("doi") or "")):
                by_doi[doi] = sorted(set(by_doi.get(doi, ())) | set(notices))
            ext = rec.get("external_ids")
            pmid = str(ext.get("pmid") or "") if isinstance(ext, dict) else ""
            if re.fullmatch(r"[1-9][0-9]*", pmid):
                by_pmid[pmid] = sorted(set(by_pmid.get(pmid, ())) | set(notices))
    return by_doi, by_pmid


def bibliography(work, errors, pmids, offline, refresh, warnings, texts, prev_bib=None):
    inputs = [work / name for name in (_core.QUERIES_FILE, "fetch-log.jsonl", "sources") if (work / name).exists()]
    if refresh and inputs:
        stamp = datetime.fromtimestamp(max(p.stat().st_mtime for p in inputs), timezone.utc).isoformat(timespec="seconds")
        record = work / biblio.PRISMA_MD_FILE
        kept = read(record)
        try:
            made = biblio._render_prisma_markdown(json.loads(read(work / biblio.PRISMA_JSON_FILE)))
        except (KeyError, TypeError, ValueError):
            made = None
        if kept and kept != made:
            warnings.append(f"{record.name} が自動生成の形と一致しないため上書きしません。更新は biblio.py prisma で行います")
        else:
            biblio.write_prisma_files(work, now=stamp)
        biblio.build_paywall_queue(work, now=stamp)
    prev_bib = prev_bib or {}
    path = work / "refs.csv"
    live = "skipped_offline" if offline else "no_refs"
    if path.exists():
        reader = csv.DictReader(io.StringIO(read(path), newline=""), strict=True)
        header = reader.fieldnames or []
        if len(header) != len(set(header)):
            raise ValueError("refs.csv の列名が重複しています")
        for row in reader:
            pid = row.get("PubMed_ID", row.get("PMID"))
            if not re.fullmatch(r"[1-9][0-9]*", pid or "") or None in row:
                errors.append(f"refs.csv:{reader.line_num}: PMID が不正です")
            else:
                pmids.add(pid)
        if not pmids and not errors:
            errors.append("refs.csv に文献がありません")
        if not offline and not errors:
            import pubmed_search
            output = io.StringIO()
            try:
                with contextlib.redirect_stdout(output):
                    code = pubmed_search.verify_csv(path)
            except Exception as exc:
                if prev_bib.get("pubmed_live_verify") == "mismatch":
                    live = "mismatch"
                else:
                    live = "failed"
                errors.append(biblio.redact_text_secrets(exc))
            else:
                if code == 0:
                    live = "ok"
                elif code == 5 or prev_bib.get("pubmed_live_verify") == "mismatch":
                    live = "mismatch"
                else:
                    live = "failed"
                if code:
                    errors.append(output.getvalue().strip() or "PubMed 照合失敗")
        elif prev_bib.get("pubmed_live_verify") == "mismatch":
            live = "mismatch"
            if offline:
                errors.append("PubMed照合の不一致が未解決です。直してから--offlineなしで再検証してください")
    notices, known_doi_notices = doi_notices(work, errors, warnings, texts, offline=offline, prev_bib=prev_bib)
    out = {"pmids": len(pmids), "pubmed_live_verify": live, "doi_notices": notices}
    if known_doi_notices:
        out["known_doi_notices"] = known_doi_notices
    return out


def cited_dois(line):
    """The DOIs a line cites, as links or as plain text."""
    _, dois = research_bridge.identifiers(line)
    for match in re.finditer(r"(?i)(?<![a-z])doi[:：\s]+(10\.\d{4,9}/[-+._;()/:a-z0-9]+)", line):
        dois.add(research_bridge.clean_doi(match[1]))
    return dois


def cited_pmids(line):
    cited, _ = research_bridge.identifiers(line)
    cited.update(PMID.findall(line))
    for url in urls(line):
        parsed = urlsplit(url)
        host = (parsed.hostname or "").removeprefix("www.")
        path = unquote(parsed.path).rstrip("/")
        if host == "pubmed.ncbi.nlm.nih.gov" and (match := re.fullmatch(r"/([0-9]+)", path)):
            cited.add(match[1])
    return cited


def line_pmids_of(lines):
    """All PMIDs cited on each 1-based line, including formatted or composite PMID/PubMed_ID table columns and 5-digit PMIDs."""
    found = {}
    for header, rows in tables(lines):
        cols = [
            idx for idx, h in enumerate(header)
            if re.search(r"(?<![A-Za-z])(?:pubmed[\s_-]*ids?|pm\s?ids?)(?![A-Za-z])", re.sub(r"[*_`~]+", "", h), re.I)
        ]
        for row_num, row in rows:
            cells = report_lint.cells(row)
            for idx in cols:
                if idx < len(cells):
                    cleaned = URL.sub(" ", research_bridge.DOI.sub(" ", cells[idx]))
                    found.setdefault(row_num, set()).update(
                        re.findall(r"(?<![A-Za-z0-9=./-])[1-9][0-9]{3,8}(?![0-9.]|[例人名件年歳])", cleaned)
                    )
    for number, line in enumerate(lines, 1):
        if direct := cited_pmids(line):
            found.setdefault(number, set()).update(direct)
    return found


def doi_notices(work, errors, warnings, texts, *, offline=False, prev_bib=None):
    """Ask whether a paper cited by its DOI alone was retracted, and preserve confirmed retractions across timeouts/offline."""
    local_dois, local_pmids = candidate_notices(work)
    prev_known = (prev_bib or {}).get("known_doi_notices")
    kept_known = {str(k): [str(x) for x in v if x] for k, v in prev_known.items()
                  if isinstance(v, list) and v} if isinstance(prev_known, dict) else {}
    lines = [line for text in texts for line in visible_lines(text)]
    pmids_by_line = line_pmids_of(lines)
    all_line_pmids = sorted({pid for pids in pmids_by_line.values() for pid in pids if pid in local_pmids})
    retracted_hit = False
    for pid in all_line_pmids:
        p_notices = local_pmids[pid]
        noted = any("撤回" in lines[num - 1] for num, pids in pmids_by_line.items() if pid in pids)
        if "撤回" in p_notices and not noted:
            errors.append(f"PMID {pid}: 撤回論文です。使わないか、引用した行に「撤回」と書いて残す理由を添えてください")
            retracted_hit = True
        elif concern := [n for n in p_notices if n in ("懸念表明", "一部撤回")]:
            warnings.append(f"PMID {pid}: {'・'.join(concern)}の告知があります。引用した内容への影響を確かめてください")
    listed = set()
    if (work / "refs.csv").exists():
        for row in csv.DictReader(io.StringIO(read(work / "refs.csv"), newline="")):
            listed.update(cited_dois("doi " + (row.get("doi") or "")))
    all_cited = {doi: line for line in lines for doi in cited_dois(line)}
    cited = {doi: line for doi, line in all_cited.items() if doi not in listed}
    merged_offline = {**kept_known}
    for doi, n_list in local_dois.items():
        merged_offline[doi] = sorted(set(merged_offline.get(doi, ())) | set(n_list))
    if offline:
        for doi in sorted(all_cited):
            n_list = merged_offline.get(doi, ())
            if not n_list:
                continue
            noted = any("撤回" in line for line in lines if doi in cited_dois(line))
            if "撤回" in n_list and not noted:
                errors.append(f"DOI {doi}: 撤回論文です。使わないか、引用した行に「撤回」と書いて残す理由を添えてください")
                retracted_hit = True
            elif concern := [n for n in n_list if n in ("懸念表明", "一部撤回")]:
                warnings.append(f"DOI {doi}: {'・'.join(concern)}の告知があります。引用した内容への影響を確かめてください")
        return ("retracted" if retracted_hit else "skipped_offline"), merged_offline
    for doi in sorted(set(all_cited) & set(listed) & set(merged_offline)):
        n_list = merged_offline[doi]
        noted = any("撤回" in line for line in lines if doi in cited_dois(line))
        if "撤回" in n_list and not noted:
            errors.append(f"DOI {doi}: 撤回論文です。使わないか、引用した行に「撤回」と書いて残す理由を添えてください")
            retracted_hit = True
        elif concern := [n for n in n_list if n in ("懸念表明", "一部撤回")]:
            warnings.append(f"DOI {doi}: {'・'.join(concern)}の告知があります。引用した内容への影響を確かめてください")
    if not cited:
        return ("retracted" if retracted_hit else "none"), {d: merged_offline[d] for d in sorted(set(all_cited) & set(merged_offline))}
    try:
        answer = scholar.publication_notices(cited)
    except Exception as exc:
        answer = scholar.NoticeCheck({}, [biblio.redact_text_secrets(exc)])
    unknown = sorted(cited.keys() - answer.notices.keys())
    known_out = {d: merged_offline[d] for d in sorted(set(all_cited) & set(listed) & set(merged_offline))}
    for doi in sorted(cited):
        # Only a fresh answer for this DOI replaces its remembered retraction state; a timeout keeps prior knowledge.
        base_notices = answer.notices[doi] if doi in answer.notices else kept_known.get(doi, ())
        notices = sorted(set(base_notices) | set(local_dois.get(doi, ())))
        if notices:
            known_out[doi] = notices
        noted = any("撤回" in line for line in lines if doi in cited_dois(line))
        if "撤回" in notices and not noted:
            errors.append(f"DOI {doi}: 撤回論文です。使わないか、引用した行に「撤回」と書いて残す理由を添えてください")
            retracted_hit = True
        elif concern := [notice for notice in notices if notice in ("懸念表明", "一部撤回")]:
            warnings.append(f"DOI {doi}: {'・'.join(concern)}の告知があります。引用した内容への影響を確かめてください")
    if unknown and answer.failed:
        errors.append(f"DOI {'、'.join(unknown)} の撤回の有無を調べられませんでした：{'、'.join(answer.failed)}")
        return ("retracted" if retracted_hit else "failed"), known_out
    if unknown:
        warnings.append(f"DOI {'、'.join(unknown)} はCrossrefとOpenAlexに登録がなく、撤回の有無を確かめていません")
    return ("retracted" if retracted_hit else "ok"), known_out


def urls(line):
    for match in URL.finditer(line):
        url = html.unescape(match[0]).rstrip(".,;:!?*・：")
        depth = 0
        for i, char in enumerate(url):
            if char == ")" and not depth:
                url = url[:i]
                break
            depth += (char == "(") - (char == ")")
        yield url


def evidence(work):
    folder = work / "sources"
    if folder.is_symlink():
        raise ValueError("sources/ はシンボリックリンクです")
    sources = []
    for _, _, path in _core._walk_sources(folder):
        if path.is_file():
            sources.extend([path.name, path.read_text(encoding="utf-8", errors="replace")])
    receipts = read(work / "handoff-receipts.json")
    records, _ = corpus.load_fetch_log(work)
    ok = [json.dumps(row, ensure_ascii=False) for row in records if row.get("status") == "OK"]
    pmids = set(research_bridge.PMID_URL.findall(receipts))
    for group in re.findall(r'"(?:linked_|new_|cited_)?pmids?"\s*:\s*(\[[^\]]*\]|"?\d+"?)', receipts, re.I):
        pmids.update(re.findall(r"\d+", group))
    if not (work / "refs.csv").exists():
        for source in [*sources, *ok]:
            pmids.update(ANCHORED_PMID.findall(source))
    all_text = "\n".join([*sources, *ok, read(work / "refs.csv"), read(work / "personal-search.json"), receipts])
    return pmids, all_text


def backed(identifier, body):
    return re.search(r"(?<![a-z0-9])" + re.escape(identifier) + r"(?![a-z0-9]|[.\-/][a-z0-9])", body, re.I | re.ASCII)


def _check_line_citations(line, extra_pmids, where, saved_pmids, body, keys, pmids, roles, errors):
    cited = set(extra_pmids)
    cited.update(cited_pmids(line))
    for doi in sorted(cited_dois(line)):
        if not backed(doi, body):
            errors.append(f"{where}: DOI {doi} を確認できません")
    for url in urls(line):
        parsed = urlsplit(url)
        host = (parsed.hostname or "").removeprefix("www.")
        path = unquote(parsed.path).rstrip("/")
        if roles & {"limits", "next_actions"} and re.fullmatch(r"(?:[\w-]+\.)*(?:uptodate|openevidence)\.com", host):
            continue
        if host == "pubmed.ncbi.nlm.nih.gov" and (match := re.fullmatch(r"/([0-9]+)", path)):
            cited.add(match[1])
            continue
        if _core.normalize_url_key(url) in keys:
            continue
        pattern = CANONICAL.get(host)
        if pattern and (match := re.fullmatch(pattern, path, re.I | re.ASCII)) and backed(match[1], body):
            continue
        errors.append(f"{where}: 裏付けのない URL {_core.redact_logged_url(url)}")
    for pid in sorted(cited - pmids - saved_pmids):
        errors.append(f"{where}: PMID {pid} を確認できません")


def provenance(work, lines, pmids, errors, found, ev=None):
    saved_pmids, body = ev() if ev else evidence(work)
    keys = {_core.normalize_url_key(url) for url in urls(body)}
    roles_at = {section.line: set(section.roles) for section in found}
    roles = set()
    pmids_by_line = line_pmids_of(lines)
    for number, line in enumerate(lines, 1):
        roles = roles_at.get(number, roles)
        _check_line_citations(line, pmids_by_line.get(number, ()), f"report.md:{number}",
                              saved_pmids, body, keys, pmids, roles, errors)


def is_medical(work, text):
    try:
        med_audience = report_shape.audience_of(work) == "medical"
    except ValueError:
        med_audience = False
    return bool(med_audience or report_shape.has_profile(read(work / "intake.yaml"), "medical")
                or report_lint.MEDICAL.search(text) or "電子添文" in text)


def wording(texts, where, medical, errors):
    """The rules for the manuscript, for text that is not in it."""
    for text in texts:
        errors.extend(f"{where}: {issue.partition(': ')[2]}" for issue in report_lint.lint(text, medical))


def evidence_numbers(refs, where, backing, errors):
    """The numbers in the ledger entries that a figure or an abstract names, or None when an entry does not exist."""
    if unknown := [ref for ref in refs if ref not in backing()]:
        errors.append(f"{where}: 台帳に{'、'.join(unknown)}がありません")
        return None
    return set().union(*(backing()[ref] for ref in refs))


def check_text_provenance(parts, where, ev, pmids, errors):
    saved_pmids, body = ev()
    keys = {_core.normalize_url_key(url) for url in urls(body)}
    lines = [line for part in parts for line in str(part).splitlines() if line]
    pmids_by_line = line_pmids_of(lines)
    found = []
    for num, line in enumerate(lines, 1):
        _check_line_citations(line, pmids_by_line.get(num, ()), where,
                              saved_pmids, body, keys, pmids, set(), found)
    errors.extend(dict.fromkeys(found))


def figure_gate(panel, where, medical, backing, errors, warnings, *, ev=None, pmids=(), claimed=None, has_claims=False):
    """A figure may draw only numbers from the ledger entries it names, and its text must not cite unbacked papers."""
    wording(panel.texts, where, medical, errors)
    if ev is not None:
        check_text_provenance([panel.markdown(), *panel.texts], where, ev, pmids, errors)
    if not panel.refs:
        errors.append(f"{where}: 根拠にした台帳番号をrefsに書いてください")
        return
    numbers = evidence_numbers(panel.refs, where, backing, errors)
    if numbers is None:
        return
    if has_claims and claimed is not None and (unclaimed := sorted(set(panel.refs) - claimed, key=lambda r: (r[0], int(r[1:])))):
        errors.append(f"{where}: 参照している台帳番号{'、'.join(unclaimed)}がclaims-table.mdの主張表に対応付けられていません")
    absent = [figures.shown(value) for value in panel.drawn if value not in numbers and -value not in numbers]
    if absent:
        errors.append(f"{where}: 図の数{'、'.join(absent)}が、{'、'.join(panel.refs)}の抜き書きにも計算にもありません")
    # 「10ポイント低い」を-10と描くのは正しい。向きが合っているかは原文を読まないと決まらない。
    if turned := [figures.shown(value) for value in panel.drawn if value not in numbers and -value in numbers]:
        warnings.append(f"{where}: {'、'.join(turned)}は台帳と符号が逆です。どちらの群に有利かを原文で確かめてください")
    if stated := unsupported("　".join(panel.texts), numbers):
        warnings.append(f"{where}: 図の文にある数{'、'.join(stated)}が、refsの台帳にありません")


def abstract_gate(work, errors, warnings, backing, text, pmids, claimed, ev):
    """The one-page abstract travels without the report, so it is held to the same evidence."""
    name = visual_abstract.FILE
    raw_text = read(work / name)
    expected_audience = report_shape.audience_of(work)
    expected_asof = report_shape.asof_of(work, text)
    raw_data = figures.loads(raw_text)
    if isinstance(raw_data, dict):
        if ((work / "intake.yaml").exists() or (work / "report.md").exists()) and "audience" in raw_data and raw_data["audience"] != expected_audience:
            errors.append(f"{name}: audience（{raw_data['audience']}）が調査の読み手（{expected_audience}）と一致しません")
        if expected_asof and raw_data.get("as_of") and raw_data["as_of"] != expected_asof:
            errors.append(f"{name}: as_of（{raw_data['as_of']}）が調査基準日（{expected_asof}）と一致しません")
    abstract = visual_abstract.parse(raw_text, audience=expected_audience, asof=expected_asof)
    medical = is_medical(work, text) or abstract.audience == "medical"
    wording(abstract.texts, name, medical, errors)
    has_claims = (work / "claims-table.md").exists()
    for number, panel in enumerate(abstract.panels, 1):
        figure_gate(panel, f"{name}の図{number}", medical, backing, errors, warnings,
                    ev=ev, pmids=pmids, claimed=claimed, has_claims=has_claims)
    numbers = evidence_numbers(abstract.refs, name, backing, errors)
    known_refs = (set(abstract.refs) & set(backing())) - set().union(*(set(panel.refs) for panel in abstract.panels))
    if has_claims and (unclaimed := sorted(known_refs - claimed, key=lambda r: (r[0], int(r[1:])))):
        errors.append(f"{name}: 参照している台帳番号{'、'.join(unclaimed)}がclaims-table.mdの主張表に対応付けられていません")
    check_text_provenance(abstract.texts, name, ev, pmids, errors)
    if numbers is not None:
        numbers = numbers.union(*(backing().get(ref, ()) for panel in abstract.panels for ref in panel.refs))
        if stated := unsupported("　".join(abstract.texts), numbers):
            warnings.append(f"{name}: 文にある数{'、'.join(stated)}が、refsの台帳にありません")
    return {"audience": abstract.audience, "figures": len(abstract.panels)}


def _neutralize_figures(text):
    out, fence = [], None
    for line in text.splitlines():
        if fence:
            if report_lint.closes(line, fence):
                fence = None
            out.append(line)
        elif (opening := report_lint.FENCE.match(line)) and line[opening.end():].strip() == "figure":
            fence = opening[1]
            out.append(fence + "text")
        else:
            out.append(line)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def drawable(text, medical, backing, errors, warnings, *, ev=None, pmids=(), claimed=None, has_claims=False):
    """Draw the manuscript once, so what would stop the delivery is known now."""
    panels, before = 0, len(errors)
    for line, source in figures.blocks(text):
        try:
            panel = figures.parse(source)
        except ValueError as exc:
            errors.append(f"report.md:{line}: {exc}")
            continue
        panels += 1
        figure_gate(panel, f"report.md:{line}", medical, backing, errors, warnings,
                    ev=ev, pmids=pmids, claimed=claimed, has_claims=has_claims)
    try:
        view = render_report.Report(text if len(errors) == before else _neutralize_figures(text))
    except ValueError as exc:
        errors.append(f"report.md: {exc}")
    else:
        errors.extend(f"report.md: 節リンク{url}の移動先がありません" for url in view.missing)
    return panels


def report_gate(work, errors, warnings, pmids, backing, text, claimed, ev):
    if not text.strip():
        raise ValueError("report.md がないか空です")
    audience, medical = report_shape.audience_of(work), is_medical(work, text)
    errors.extend(f"report.md:{issue}" for issue in report_lint.lint(text, medical))
    lines = list(visible_lines(text))
    visible = "\n".join(lines)
    doc_dates = list(dict.fromkeys(report_shape.all_stated_dates(visible)))
    intake_date = report_shape.stated_date(report_shape.intake_of(work))
    if len(doc_dates) > 1:
        errors.append(f"report.md: 本文中に異なる調査基準日（{'、'.join(doc_dates)}）が書かれています")
    elif doc_dates and intake_date and doc_dates[0] != intake_date:
        errors.append(f"report.md: 本文の調査基準日（{doc_dates[0]}）がintake.yamlのreference_date（{intake_date}）と一致しません")
    if x_research.CITATION.search(visible):
        result = x_research.verify_report(work, work / "report.md")
        for violation in result["violations"]:
            errors.append(f"report.md:{violation['line']}: X投稿を確認できません {violation['url']}")
    found = report_shape.sections(text)
    errors.extend(report_shape.problems(found, audience))
    if medical and re.search(r"[mμµ]g\s*/\s*kg|ml\s*/\s*(?:時|h)", visible, re.I):
        if not any(len(header) >= 6 and any(len(report_lint.cells(r)) >= 6 for _, r in rows)
                   for header, rows in tables(lines)):
            errors.append("report.md に臨床用量の6列以上の表がありません")
    provenance(work, lines, pmids, errors, found, ev=ev)
    panels = drawable(text, medical, backing, errors, warnings,
                      ev=ev, pmids=pmids, claimed=claimed, has_claims=(work / "claims-table.md").exists())
    return {"audience": audience, "sections": len(found), "medical": medical, "figures": panels}


def input_hashes(work):
    hashes = ledger.ledger_hashes(work)
    for name in ("intake.yaml", "authority-map.yaml", "claims-table.md", "refs.csv", "personal-search.json",
                 "handoff-receipts.json", "fetch-log.jsonl", _core.QUERIES_FILE, scholar.CANDIDATES_FILE, visual_abstract.FILE):
        path = work / name
        if path.is_symlink():
            raise ValueError(f"{name} はシンボリックリンクです")
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    return hashes


def _extra_figure_texts(report_text, va_text):
    parts = []
    for _, source in figures.blocks(report_text):
        with contextlib.suppress(ValueError):
            panel = figures.parse(source)
            parts.extend([panel.markdown(), *panel.texts])
    if va_text.strip():
        with contextlib.suppress(ValueError):
            abstract = visual_abstract.parse(va_text, audience="general", asof="2026-01-01")
            parts.extend(abstract.texts)
            for panel in abstract.panels:
                parts.extend([panel.markdown(), *panel.texts])
    return "\n".join(parts)


def verify_work(work_dir: Path, *, offline: bool = False, refresh_biblio: bool = True) -> dict[str, Any]:
    work = Path(work_dir)
    gates, pmids, claimed, warnings = {}, set(), set(), []
    path = work / "report.md"

    def manuscript():
        return path.read_bytes() if path.is_file() and not path.is_symlink() else b""

    try:
        last = json.loads(read(work / "verification.json") or "{}")
    except (OSError, ValueError):
        last = {}
    prev_bib = ((last.get("gates") or {}).get("bibliography") or {}) if isinstance(last, dict) else {}

    try:
        before = input_hashes(work)
    except (OSError, ValueError):
        before = None
    raw = manuscript()
    text = raw.decode("utf-8-sig", "replace")
    va_raw = read(work / visual_abstract.FILE)
    fig_texts = _extra_figure_texts(text, va_raw)
    backing = functools.cache(lambda: ledger.citable_numbers(work))
    ev = functools.cache(lambda: evidence(work))

    def check_ledger(errors):
        if not (work / "ledger").is_dir():
            raise ValueError("ledger/ がありません")
        result = ledger.verify_ledger(work)
        errors.extend(result["errors"])
        if not result["ok"] and not errors:
            errors.append("台帳の検証失敗")
        warnings.extend(result["warnings"] + result["omission_warnings"])
        return {"counts": result["counts"]}

    checks = {
        "authority_map": lambda errors: authority_map(work, errors),
        "ledger": check_ledger,
        "claims_table": lambda errors: claims_table(work, errors, warnings, backing, claimed),
        "bibliography": lambda errors: bibliography(work, errors, pmids, offline, refresh_biblio, warnings,
                                                    [text, read(work / "claims-table.md"), va_raw, fig_texts], prev_bib),
        "report": lambda errors: report_gate(work, errors, warnings, pmids, backing, text, claimed, ev),
        "visual_abstract": lambda errors: abstract_gate(work, errors, warnings, backing, text, pmids, claimed, ev),
    }
    # 1枚図だけを納める調査には、report.mdがない。
    if not (work / visual_abstract.FILE).exists():
        del checks["visual_abstract"]
    elif not path.exists():
        del checks["report"]
    for name, check in checks.items():
        errors = []
        try:
            details = check(errors)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, csv.Error, RuntimeError,
                http.client.HTTPException, ParseError, subprocess.SubprocessError) as exc:
            errors.append(biblio.redact_text_secrets(exc))
            details = {}
            if name == "bibliography":
                if prev_bib.get("pubmed_live_verify") == "mismatch":
                    details["pubmed_live_verify"] = "mismatch"
                if prev_bib.get("known_doi_notices"):
                    details["known_doi_notices"] = prev_bib["known_doi_notices"]
        gates[name] = {"ok": not errors, "errors": errors, **details}
    errors = [f"{name}: {msg}" for name, gate in gates.items() for msg in gate["errors"]]
    if not errors:
        try:
            if before != input_hashes(work) or raw != manuscript():
                errors.append("検証中に資料が変わりました。再検証してください")
        except (OSError, ValueError) as exc:
            errors.append(biblio.redact_text_secrets(exc))
    result = {"schema_version": 1, "ok": not errors, "offline": offline, "report_sha256": hashlib.sha256(raw).hexdigest(),
              "gates": gates, "errors": errors, "warnings": warnings}
    if not errors:
        result["input_hashes"] = before
    _core.atomic_write_json(work / "verification.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("work_dir", type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        result = verify_work(args.work_dir.expanduser(), offline=args.offline)
    except (OSError, ValueError) as exc:
        result = {"ok": False, "errors": [str(exc)]}
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print("OK" if result["ok"] else "\n".join(result["errors"]))
        for warning in result.get("warnings", ()):
            print(f"確認が必要：{warning}", file=sys.stderr)
    return int(not result["ok"])


if __name__ == "__main__":
    _core.ensure_utf8_stdio()
    sys.exit(main())
