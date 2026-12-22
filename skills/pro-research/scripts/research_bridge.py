#!/usr/bin/env python3
"""Private file handoff. No web requests or automatic submission."""
import argparse
import contextlib
import csv
import hashlib
import html
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit
import unicodedata
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _core
import ingest
import report_lint

DEFAULT = (Path(os.environ["LOCALAPPDATA"]) / "pro-research" if os.environ.get("LOCALAPPDATA")
           else Path.home() / ".config/pro-research") / "state/research-handoff"
UPTODATE = "https://www.uptodate.com/contents/search"
TARGETS = {
    "uptodate": ("UpToDate", UPTODATE),
    "expertai": ("UpToDate ExpertAI", UPTODATE),
    "openevidence": ("OpenEvidence", "https://www.openevidence.com/"),
    "paywall": ("有料文献", ""),
}
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{1,80}")
PMID = re.compile(r'pubmed\.ncbi\.nlm\.nih\.gov/(\d+)|(?:pubmed_?id|pmid)["\s:：=]*(\d{4,9})(?!\d)', re.I)
DOI = re.compile(r"""10\.\d{4,9}/[^\s"'<>\]?#、。）」]+""", re.I)


def clean_doi(raw):
    raw = raw.rstrip(".,;:")
    while raw.endswith(")") and raw.count(")") > raw.count("("):
        raw = raw[:-1].rstrip(".,;:")
    return raw.lower()


def plain(value):
    value = re.sub(r"(?m)^[ \t]*(?:```|~~~).*$", "", value)
    value = re.sub(r"(?m)^([ \t]*)>[ \t]+(?![\s\d=<>+-])", r"\1", value.replace("![", "["))
    value = re.sub(r"\[([^\]\n]+)\]\(([^\s()]+(?:\([^\s()]*\)[^\s()]*)*)\)", r"\1 \2", value)
    value = re.sub(r"(?m)^[ \t]*(?:[-_*]{3,}|[| :\-]{3,})[ \t]*$", "", value)
    value = re.sub(r"(?m)^([ \t]*)(?:>[ \t]*(?![\s\d=<>+-]))?(?:#{1,6}[ \t]+|[-+*][ \t]+(?![\d.]))", r"\1", value)
    value = re.sub(r"`+|\*\*|__|~~", "", value)
    value = re.sub(r"(?<!\w)([_*])([^_*\n]+)\1(?!\w)", r"\2", value)
    value = re.sub(r"[ \t]*\|[ \t]*", " ", value)
    value = re.sub(r"[ \t]+$", "", value, flags=re.M).strip()
    if not value or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]|\]\(|\*|__|^#{1,6}\s", value, re.M):
        raise ValueError("空の依頼文、制御文字、残った書式を確認してください")
    return value


PRIVATE = {
    "ローカルパス": r"file:/{1,3}|(?:~|/(?:users|tmp|home|private|var|volumes|etc|opt|mnt))[/\\]|(?<![a-z])[a-z]:[/\\]|\\\\[^\s\\]+\\",
    "メールアドレス": r"[\w.+%-]+@[\w.-]+\.[a-z]{2,}",
    "内部・限定公開の宛先": (r"localhost|127\.\d+\.\d+\.\d+|\[::1\]|\.ts\.net|"
                    r"[a-z]{2}hp\.jp|(?:drive|docs)\.google\.com|\.local(?:[/:\s]|$)"),
    "国内制度・施設・私的資料": (r"PMDA|電子添文|添付文書|支払基金|国保中央会|審査情報提供事例|薬価|保険算定|"
                        r"保険適用|レセプト|混合診療|医薬品副作用被害救済|Obsidian|"
                        r"DPC|診療報酬|国内(?:の|での)?(?:承認|適応|薬事|保険|上限|用法)|"
                        r"日本(?:の|国内の|での)?(?:承認|適応|薬事|保険|医療保険)|厚労省|厚生労働省|中医協|"
                        r"薬事承認|当院|当科|自施設|貴院|[^\s、。]{2,}(?:病院|医療センター|クリニック|医院)の"
                        r"(?:記録|症例|データ|手順|プロトコル|カルテ)"),
    "患者識別情報": (r"患者\s*(?:ID|番号|氏名|名)|カルテ|診療録|病歴番号|受診番号|"
                 r"(?:電話|TEL|携帯)(?:番号)?[\s:：]*\d[\d-]{7,}|生年月日"),
    "共有・署名付きURL": (r"https?://[^\s<>]*[?&](?:usp=sharing|resourcekey=|token=|sig=|signature=|"
                      r"x-goog-signature=|x-amz-signature=)"),
    "質問の省略": report_lint.OMISSION,
    "商品名": "|".join(map(re.escape, report_lint.BRANDS)),
}


def check_public(field, raw):
    value = unicodedata.normalize("NFKC", raw)
    value = unicodedata.normalize("NFKC", unquote(html.unescape(unquote(value))))
    visible = re.sub(r"[*_`~]", "", value)
    for category, pattern in PRIVATE.items():
        match = re.search(pattern, value, re.I) or re.search(pattern, visible, re.I)
        if match:
            raise ValueError(f"{field}の{match.start()+1}文字目に{category}があります。公開できる条件に直してください")
    for match in re.finditer(r"https?://(\[[^]]+\]|[a-z0-9.-]+)", value, re.I):
        try:
            address = ipaddress.ip_address(match[1].strip("[]"))
        except ValueError:
            continue
        if not address.is_global:
            raise ValueError(f"{field}の{match.start(1)+1}文字目に内部アドレスがあります")


def prepare_prompt(title, prompt, target_url=""):
    """Check the original fields and the exact plain text used by the extension."""
    check_public("宛先", target_url)
    check_public("件名", title)
    check_public("質問", prompt)
    title, prompt = " ".join(plain(title).splitlines()), plain(prompt)
    check_public("件名", title)
    check_public("質問", prompt)
    return title, prompt


def private_dir(path):
    if path.is_symlink():
        raise ValueError("リンク先のフォルダには入れません")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def read_json(path):
    if path.is_symlink():
        raise ValueError("リンク先は読みません")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("JSONの形式が違います")
    return data


def requests_for(state, work):
    folder = state / "requests"
    if folder.is_symlink():
        raise ValueError("依頼フォルダを確認してください")
    for path in sorted(folder.glob("*.json")):
        if not ID.fullmatch(path.stem):
            continue
        try:
            r = read_json(path)
        except (OSError, ValueError):
            print("破損した依頼を除外しました", file=sys.stderr)
            continue
        if (r.get("v") == 1 and r.get("id") == path.stem and r.get("topic_slug") == work.name
                and r.get("inbox_dir") == str(work / "inbox") and r.get("target") in TARGETS):
            yield r


def enqueue(args, state, work):
    pid = args.id or "rp-" + uuid.uuid4().hex
    if not ID.fullmatch(pid):
        raise ValueError("依頼IDの形式が違います")
    label, url = TARGETS[args.target]
    url = args.target_url or url
    raw = args.prompt_file.read_text(encoding="utf-8-sig") if args.prompt_file else args.prompt
    title, prompt = prepare_prompt(args.title, raw, url)
    if url:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username or re.search(r"\s", url):
            raise ValueError("閲覧先にはHTTPSのURLを指定してください")
    request = dict(v=1, id=pid, topic_slug=work.name, target=args.target, target_label=label,
                   target_url=url, title=title, prompt=prompt, inbox_dir=str(private_dir(work / "inbox")),
                   status="pending", created_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                   .replace("+00:00", "Z"), received_at=None, library_item_id=None, citekey=None)
    folder = private_dir(private_dir(state) / "requests")
    # Exclusive publication also protects IDs issued concurrently by the extension.
    with _core.topic_lock(work / ".handoff.lock"):
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            staged = Path(tmp) / "request"
            _core.atomic_write_json(staged, request)
            os.link(staged, folder / (pid + ".json"))
        ordered = sorted(requests_for(state, work), key=lambda r: (r["created_at"], r["id"]))
        entries = []
        for r in ordered:
            if r["status"] != "pending":
                continue
            try:
                heading, question = prepare_prompt(r["title"], r["prompt"], r.get("target_url", ""))
            except ValueError:
                print("公開条件を満たさない旧依頼を配布用の一覧から除外しました", file=sys.stderr)
                continue
            entries.append(f"【{TARGETS[r['target']][0]}】{heading}\n{question}")
        text = "\n\n".join(entries)
        _core.atomic_write_text(work / "handoff-prompts.txt", text + "\n")
    return request


def identifiers(text):
    text = html.unescape(text)
    return ({a or b for a, b in PMID.findall(text)},
            {d for raw in DOI.findall(text) if (d := clean_doi(raw)) and "/" in d and not d.endswith("/")})


def known(work, paste_file=None):
    pmids, dois = set(), set()
    # Only count already-evaluated sources/ledger/refs, never raw search-log candidates in queries.jsonl.
    root_evaluated = {"refs.csv", "refs.tsv", "claims-table.md", "handoff-receipts.json"}
    for folder in (work, work / "sources", work / "ledger"):
        if not folder.is_dir() or folder.is_symlink():
            continue
        for path in folder.iterdir():
            if (path.is_symlink() or not path.is_file()
                    or (folder == work and path.name not in root_evaluated)
                    or (paste_file and path == paste_file.resolve())
                    or path.suffix.lower() not in {".csv", ".tsv", ".json", ".jsonl", ".txt", ".md", ".html", ".yaml"}):
                continue
            raw = path.read_text(encoding="utf-8-sig", errors="replace")
            p, d = identifiers(raw)
            pmids.update(p)
            dois.update(d)
            if path.suffix in (".csv", ".tsv"):
                rows = csv.DictReader(io.StringIO(raw), delimiter="\t" if path.suffix == ".tsv" else ",")
                for row in rows:
                    for key, value in row.items():
                        if key and key.lower() in ("pubmed_id", "pmid", "pmids"):
                            pmids.update(re.findall(r"\d{4,9}", value or ""))
            for group in re.findall(r'"(?:linked_|new_)?pmids"\s*:\s*\[([^\]]*)\]', raw, re.I):
                pmids.update(re.findall(r"\d{4,9}", group))
    return pmids, dois


def response(state, request):
    folder = state / "responses" / request["id"]
    if folder.is_symlink() or folder.parent.is_symlink():
        raise ValueError("回答フォルダを確認してください")
    data = read_json(folder / "response.json")
    for key in ("v", "id", "topic_slug", "target"):
        if data.get(key, request[key]) != request[key]:
            raise ValueError("依頼と回答が一致しません")
    if data.get("status", "received") != "received":
        raise ValueError("未受領の回答です")
    key = data.get("citekey") or request.get("citekey")
    body = data.get("extracted_text") or data.get("text") or data.get("markdown") or data.get("content")
    if not body and key and isinstance(key, str) and re.fullmatch(r"[\w.-]+", key):
        md = folder / (key + ".md")
        if md.is_file() and not md.is_symlink():
            body = md.read_text(encoding="utf-8-sig")
    ext = ".md"
    if not body and data.get("html"):
        ext, body = ".html", data["html"]
    note = data.get("note") if isinstance(data.get("note"), str) else ""
    if body and note.strip() and note.strip() not in body:
        if ext == ".md":
            body = body.rstrip() + "\n\n## 補足メモ\n\n" + note.strip() + "\n"
        elif ext == ".html":
            body = body + "\n<!-- note -->\n<section>" + html.escape(note.strip()) + "</section>"
    body = body or note
    if not isinstance(body, str) or not body.strip():
        raise ValueError("回答の本文がありません")
    return data, body.encode("utf-8"), ext


def source_name(pid, url, body):
    digest = hashlib.sha256(url.encode() + b"\0" + body).hexdigest()[:16]
    return f"handoff-{pid}-{digest}"


def save(work, pid, data, body, ext):
    url = data.get("url") or ""
    name = source_name(pid, url, body)
    sources = private_dir(work / "sources")
    source = sources / (name + (".txt" if ext == ".pdf" else ".md"))
    if source.is_symlink():
        raise ValueError("保存先がリンクです")
    if not source.exists():
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            path = Path(tmp) / ("answer" + ext)
            path.write_bytes(body)
            with contextlib.redirect_stdout(io.StringIO()) as output:
                rc = ingest.main([str(sources), "--file", str(path), "--short-ok", "--name", name,
                                  "--url", url, "--origin", "不明"])
            if rc or not source.is_file():
                raise ValueError(f"原文を保存できませんでした。{output.getvalue()[:160]}")
    text = source.read_text(encoding="utf-8")
    if ext != ".pdf":
        text += "\n" + body.decode("utf-8", errors="replace")
    fields = [value for value in data.values() if isinstance(value, str)]
    pmids, dois = identifiers("\n".join([text, *fields]))
    for key in ("linked_dois", "cited_dois", "dois"):
        for raw_doi in data.get(key) or []:
            cleaned = clean_doi(str(raw_doi).strip())
            if re.fullmatch(r"10\.\d{4,9}/\S+", cleaned):
                dois.add(cleaned)
    for field in ("linked_pmids", "cited_pmids", "pmids"):
        pmids.update(str(x) for x in data.get(field) or [] if re.fullmatch(r"\d{1,9}", str(x)))
    return dict(source=str(source.relative_to(work)), target=data["target"], title=data.get("title"),
                citekey=data.get("citekey"), url=url, accessed_at=data.get("accessed_at"),
                source_updated=data.get("source_updated"), note=data.get("note"),
                pmids=sorted(pmids), dois=sorted(dois))


def receive(args, state, work, requests):
    jobs = []
    errors = []
    by_id = {r["id"]: r for r in requests}
    matched = by_id.get(args.prompt_id)
    if args.paste_file:
        if args.prompt_id and (not matched or matched["target"] != args.target or matched["status"] == "skipped"):
            raise ValueError("依頼ID・宛先・見送り状態を確認してください")
        if not args.target or not args.title:
            raise ValueError("手動の回答には--targetと--titleが必要です")
        ext = args.paste_file.suffix.lower()
        body = args.paste_file.read_bytes()
        data = dict(target=args.target, title=args.title, url=args.url)
        jobs.append((args.prompt_id or "paste-" + args.target, data, body, ext or ".txt"))
    else:
        for request in requests:
            pid = request["id"]
            if request.get("status") != "received" or (args.prompt_id and pid != args.prompt_id):
                continue
            if request.get("received_at") and not (state / "responses" / pid / "response.json").exists():
                receipts_path = work / "handoff-receipts.json"
                if receipts_path.exists() and any(
                        item.get("request_id") == pid and item.get("pasted")
                        for item in read_json(receipts_path).values()):
                    continue
            try:
                data, body, ext = response(state, request)
                data.setdefault("target", request["target"])
                data.setdefault("title", request["title"])
                jobs.append((pid, data, body, ext))
            except (OSError, ValueError) as error:
                errors.append(f"{pid} {error}")
    with _core.topic_lock(work / ".handoff.lock"):
        before_p, before_d = known(work, args.paste_file)
        path = work / "handoff-receipts.json"
        receipts = read_json(path) if path.exists() else {}
        saved, pmids, dois = [], set(), set()
        for pid, data, body, ext in jobs:
            request = matched if args.paste_file else by_id[pid]
            if args.paste_file and request:
                original = state / "requests" / (pid + ".json")
                if read_json(original) != request:
                    raise ValueError("依頼が変更されました。受領状態を確認してください")
                if request["status"] != "pending":
                    name = source_name(pid, data["url"], body)
                    if any(row.get("request_id") == pid and row.get("pasted")
                           and Path(key).stem == name for key, row in receipts.items()):
                        continue
                    raise ValueError("受領済み依頼への別の回答は保存しません")
            try:
                item = save(work, pid, data, body, ext)
            except (OSError, ValueError) as error:
                errors.append(f"{pid} {error}")
                continue
            if request:
                item.update(request_id=pid, request_title=request["title"])
                if args.paste_file:
                    item["pasted"] = True
            if item["source"] not in receipts:
                saved.append(item["source"])
            receipts[item["source"]] = item
            pmids.update(item["pmids"])
            dois.update(item["dois"])
        if jobs:
            _core.atomic_write_json(path, receipts)
            if args.paste_file and matched and not errors and matched["status"] == "pending":
                if read_json(original) != matched:
                    raise ValueError("保存中に依頼が変更されました。受領状態を確認してください")
                now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
                _core.atomic_write_json(original, dict(matched, status="received", received_at=now))
    return dict(ingested_sources=saved, new_pmids=sorted(pmids-before_p),
                new_dois=sorted(dois-before_d), errors=errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=os.environ.get("PRO_RESEARCH_HANDOFF_DIR") or DEFAULT)
    subs = parser.add_subparsers(dest="command", required=True)
    put = subs.add_parser("enqueue")
    get = subs.add_parser("ingest")
    for sub in (put, get, subs.add_parser("status")):
        sub.add_argument("work_dir", type=Path)
        sub.add_argument("--state-dir", type=Path, default=argparse.SUPPRESS)
    for sub in (put, get):
        sub.add_argument("--target", choices=TARGETS, required=sub is put)
        sub.add_argument("--title", required=sub is put)
    put.add_argument("--target-url")
    put.add_argument("--id")
    prompt = put.add_mutually_exclusive_group(required=True)
    prompt.add_argument("--prompt")
    prompt.add_argument("--prompt-file", type=Path)
    get.add_argument("--paste-file", type=Path)
    get.add_argument("--prompt-id")
    get.add_argument("--url", default="")
    args = parser.parse_args()
    state = args.state_dir.expanduser()
    if state.is_symlink() or (getattr(args, "prompt_id", None) and not ID.fullmatch(args.prompt_id)):
        parser.error("保存先または依頼IDが不正です")
    work = private_dir(args.work_dir.expanduser().resolve())
    if args.command == "enqueue":
        result = enqueue(args, state, work)
    else:
        requests = list(requests_for(state, work))
        if args.command == "status":
            result = {s: [r["id"] for r in requests if r["status"] == s]
                      for s in ("pending", "received", "skipped")}
            result["topic_slug"] = work.name
        else:
            result = receive(args, state, work, requests)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(result.get("errors")))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        sys.exit(str(error))
