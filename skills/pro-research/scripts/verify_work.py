#!/usr/bin/env python3
"""Cross-check the research record and report before delivery."""
from __future__ import annotations

import argparse
import contextlib
import csv
from datetime import datetime, timezone
import hashlib
import html
import http.client
import io
import json
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import ParseError

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _core
import biblio
import corpus
import ledger
import report_lint
import research_bridge
import routing_plan
import x_research

ID = re.compile(r"(?<![A-Za-z0-9_])([FDAR])(\d+)(?:\s*[-–—〜～~]\s*\1?(\d+))?(?![A-Za-z0-9_])")
URL = re.compile(r"""https?://(?:[^\s<>"'`|\[\]*＊・：、。，；「」『』（）【】]|\*(?!\*))+""", re.I)
PMID = re.compile(r"(?<![A-Za-z0-9_])PMID[:：\s]*([0-9]{6,9})(?![A-Za-z0-9_])", re.I)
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


def claims_table(work, errors):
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
            cells = report_lint.cells(row)
            if len(cells) == len(header):
                row = " ".join(c for h, c in zip(header, cells) if "台帳" in h or "参照先" in h)
            refs = ID.findall(row)
            if not refs and not re.search("未取得|未確認|該当なし|不明|推論", row):
                errors.append(f"claims-table.md:{number}: 台帳番号も未確認等の理由もありません")
            for kind, start, end in refs:
                low, high = int(start), int(end or start)
                if high < low:
                    errors.append(f"claims-table.md:{number}: 番号の範囲が逆です {kind}{start}-{end}")
                for n in range(low, high + 1):
                    if (kind, n) not in ids:
                        errors.append(f"claims-table.md:{number}: 台帳に {kind}{n} がありません")
                        break
    if not count and not errors:
        errors.append("claims-table.md に主張と台帳の参照先を示す表がありません")
    return {"rows": count}


def bibliography(work, errors, pmids, offline, refresh, warnings):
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
            with contextlib.redirect_stdout(output):
                code = pubmed_search.verify_csv(path)
            live = "mismatch" if code == 5 else "failed" if code else "ok"
            if code:
                errors.append(output.getvalue().strip() or "PubMed 照合失敗")
        elif offline:
            try:
                last = json.loads(read(work / "verification.json") or "{}")
            except ValueError:
                last = {}
            if ((last.get("gates") or {}).get("bibliography") or {}).get("pubmed_live_verify") == "mismatch":
                live = "mismatch"
                errors.append("PubMed照合の不一致が未解決です。直してから--offlineなしで再検証してください")
    return {"pmids": len(pmids), "pubmed_live_verify": live}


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
        for source in sources:
            pmids.update(re.findall(r"(?<![0-9])[0-9]{4,9}(?![0-9])", source))
    all_text = "\n".join([*sources, *ok, read(work / "refs.csv"), read(work / "personal-search.json"), receipts])
    return pmids, all_text


def backed(identifier, body):
    return re.search(r"(?<![a-z0-9])" + re.escape(identifier) + r"(?![a-z0-9]|[.\-/][a-z0-9])", body, re.I | re.ASCII)


def provenance(work, lines, pmids, errors):
    saved_pmids, body = evidence(work)
    keys = {_core.normalize_url_key(url) for url in urls(body)}
    section = 0
    table_pmids = {}
    for header, rows in tables(lines):
        cols = [idx for idx, h in enumerate(header) if h.strip().upper() == "PMID"]
        for row_num, row in rows:
            cells = report_lint.cells(row)
            for idx in cols:
                if idx < len(cells):
                    table_pmids.setdefault(row_num, set()).update(re.findall(r"(?<![0-9])[1-9][0-9]{5,8}(?![0-9])", cells[idx]))
    for number, line in enumerate(lines, 1):
        if line.startswith("## "):
            section += 1
        cited, dois = research_bridge.identifiers(line)
        cited.update(PMID.findall(line))
        cited.update(table_pmids.get(number, ()))
        for match in re.finditer(r"(?i)(?<![a-z])doi[:：\s]+(10\.\d{4,9}/[-+._;()/:a-z0-9]+)", line):
            dois.add(research_bridge.clean_doi(match[1]))
        for doi in sorted(dois):
            if not backed(doi, body):
                errors.append(f"report.md:{number}: DOI {doi} を確認できません")
        for url in urls(line):
            parsed = urlsplit(url)
            host = (parsed.hostname or "").removeprefix("www.")
            path = unquote(parsed.path).rstrip("/")
            if section == 5 and re.fullmatch(r"(?:[\w-]+\.)*(?:uptodate|openevidence)\.com", host):
                continue
            if host == "pubmed.ncbi.nlm.nih.gov" and (match := re.fullmatch(r"/([0-9]+)", path)):
                cited.add(match[1])
                continue
            if _core.normalize_url_key(url) in keys:
                continue
            pattern = CANONICAL.get(host)
            if pattern and (match := re.fullmatch(pattern, path, re.I | re.ASCII)) and backed(match[1], body):
                continue
            errors.append(f"report.md:{number}: 裏付けのない URL {_core.redact_logged_url(url)}")
        for pid in sorted(cited - pmids - saved_pmids):
            errors.append(f"report.md:{number}: PMID {pid} を確認できません")


def report_gate(work, errors, pmids, raw):
    text = raw.decode("utf-8-sig")
    if not text.strip():
        raise ValueError("report.md がないか空です")
    intake = read(work / "intake.yaml")
    medical = bool(re.search(r"(?im)^\s*profiles\s*:[^\n]*(?:\n[ \t]*-[^\n]*)*\bmedical\b", intake)
                   or report_lint.MEDICAL.search(text) or "電子添文" in text)
    errors.extend(f"report.md:{issue}" for issue in report_lint.lint(text, medical))
    lines = list(visible_lines(text))
    visible = "\n".join(lines)
    if x_research.CITATION.search(visible):
        result = x_research.verify_report(work, work / "report.md")
        for violation in result["violations"]:
            errors.append(f"report.md:{violation['line']}: X投稿を確認できません {violation['url']}")
    count = sum(bool(re.match(r"^## +\S", line)) for line in lines)
    if count < 6:
        errors.append(f"report.md は6節以上必要です（現在{count}節）")
    if medical and re.search(r"[mμµ]g\s*/\s*kg|ml\s*/\s*(?:時|h)", visible, re.I):
        if not any(len(header) >= 6 and any(len(report_lint.cells(r)) >= 6 for _, r in rows)
                   for header, rows in tables(lines)):
            errors.append("report.md に臨床用量の6列以上の表がありません")
    provenance(work, lines, pmids, errors)
    return {"sections": count, "medical": medical}


def input_hashes(work):
    hashes = ledger.ledger_hashes(work)
    for name in ("intake.yaml", "authority-map.yaml", "claims-table.md", "refs.csv", "personal-search.json",
                 "handoff-receipts.json", "fetch-log.jsonl", _core.QUERIES_FILE):
        path = work / name
        if path.is_symlink():
            raise ValueError(f"{name} はシンボリックリンクです")
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    return hashes


def verify_work(work_dir: Path, *, offline: bool = False, refresh_biblio: bool = True) -> dict[str, Any]:
    work = Path(work_dir)
    gates, pmids, warnings = {}, set(), []
    path = work / "report.md"
    try:
        before = input_hashes(work)
    except (OSError, ValueError):
        before = None
    raw = path.read_bytes() if path.is_file() and not path.is_symlink() else b""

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
        "claims_table": lambda errors: claims_table(work, errors),
        "bibliography": lambda errors: bibliography(work, errors, pmids, offline, refresh_biblio, warnings),
        "report": lambda errors: report_gate(work, errors, pmids, raw),
    }
    for name, check in checks.items():
        errors = []
        try:
            details = check(errors)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, csv.Error, RuntimeError,
                http.client.HTTPException, ParseError) as exc:
            errors.append(biblio.redact_text_secrets(exc))
            details = {}
        gates[name] = {"ok": not errors, "errors": errors, **details}
    errors = [f"{name}: {msg}" for name, gate in gates.items() for msg in gate["errors"]]
    if not errors:
        try:
            if before != input_hashes(work) or raw != path.read_bytes():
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
    return int(not result["ok"])


if __name__ == "__main__":
    report_lint.utf8_console()
    sys.exit(main())
