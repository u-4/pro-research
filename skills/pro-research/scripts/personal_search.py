#!/usr/bin/env python3
"""Search only explicitly selected local text folders."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _core
import fetch

NAME_ONLY = (".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt")  # found by name, contents are not read
def norm(text):
    return unicodedata.normalize("NFKC", text).casefold()


def stub(path):
    info = path.stat()
    return (path.suffix.lower() in {".gdoc", ".gsheet", ".gslides", ".icloud", ".gshortcut"}
            or not info.st_size or getattr(info, "st_flags", 0) & getattr(stat, "SF_DATALESS", 0x40000000)
            or getattr(info, "st_file_attributes", 0) & 0x1000
            or getattr(info, "st_blocks", 1) == 0)


def layer():
    return dict(available=False, hits=[], not_local_count=0, unreadable_count=0, name_only_count=0, searched=0)


def read_local(path):
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = fetch.decode_text(data)
        if "\ufffd" in text:
            raise UnicodeError(path.name) from None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def safe_path(path, root):
    info = path.lstat()
    return (not stat.S_ISLNK(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and path.resolve().is_relative_to(root))


def scan(root, queries, work, seen):
    result = layer()

    def failed(_):
        result["unreadable_count"] += 1

    if not root.is_dir() or not safe_path(root, root.resolve()) or root.resolve() == work:
        return result
    root = root.resolve()
    result["available"] = True
    for current, dirs, names in os.walk(root, onerror=failed):
        base = Path(current)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and norm(d) not in {"backups", "sensitive"}
                         and safe_path(base/d, root) and (base/d).resolve() != work)
        for name in sorted(names):
            path = base / name
            unreadable = path.suffix.lower() in (*NAME_ONLY, ".gdoc", ".gsheet", ".gslides")
            if name.startswith(".") or not unreadable and path.suffix.lower() not in {".md", ".txt", ".csv", ".tsv", ".html", ".htm", ".json", ".yaml", ".yml"}:
                continue
            try:
                if path in seen or not safe_path(path, root) or not path.is_file():
                    continue
                seen.add(path)
                if unreadable:
                    result["unreadable_count"] += 1
                    continue
                if stub(path):
                    result["not_local_count"] += 1
                    continue
                if path.stat().st_size > 10 * 1024 * 1024:
                    result["unreadable_count"] += 1
                    continue
                rel = path.relative_to(root).as_posix()
                body = norm(rel + "\n" + read_local(path))
            except (OSError, UnicodeError) as error:
                failed(error)
                continue
            result["searched"] += 1
            matches = [q for q in queries if norm(q) in body]
            if matches:
                result["hits"].append(dict(path=rel, score=len(matches), matches=matches))
    result["hits"].sort(key=lambda h: (-h["score"], h["path"]))
    return result


def search(args, work):
    queries = list(dict.fromkeys(q.strip() for q in args.query if q.strip()))
    if not queries:
        raise ValueError("検索語が空です")
    layers = {"docs": layer()}
    out = dict(queries=queries, skipped=args.no_personal, layers=layers, ingested_sources=[], not_local_count=0)
    if args.no_personal:
        return out
    paths = args.docs_dir or os.environ.get("PRO_RESEARCH_DOCS_DIR", "").split(os.pathsep)
    roots, seen = {}, set()
    for raw in dict.fromkeys(paths):
        if not raw.strip():
            continue
        key = "docs" if not roots else f"docs{len(roots)+1}"
        roots[key] = Path(raw).expanduser()
        layers[key] = scan(roots[key], queries, work, seen)
    if roots:
        out["not_local_count"] = sum(item["not_local_count"] for item in layers.values())
        out["ingested_sources"] = archive(work, layers, roots, min(10, args.max_ingest))
    return out


def archive(work, layers, roots, limit):
    candidates = []
    for key, root in roots.items():
        for hit in layers[key]["hits"]:
            candidates.append((-hit["score"], key, hit["path"]))
    saved = []
    dest = work / "sources"
    if dest.is_symlink():
        raise ValueError("保存先がリンクです")
    for _, key, rel in sorted(candidates):
        if len(saved) >= limit:
            break
        path = roots[key] / rel
        try:
            if path.is_symlink() or not path.resolve().is_relative_to(roots[key].resolve()) or stub(path):
                continue
            body = read_local(path)
        except (OSError, UnicodeError):
            layers[key]["unreadable_count"] += 1
            continue
        dest.mkdir(mode=0o700, exist_ok=True)
        content = f"collection: {key}\nsource: {rel}\nvia: personal-kb\n\n{body}"
        name = "personal-" + hashlib.sha256(content.encode()).hexdigest()[:20]
        output = dest / (name + ".md")
        _core.atomic_write_text(output, content)
        fetch.record_fetch(dest, name, "", f"OK\t{name}\t{output}", via="personal-kb", origin="不明")
        saved.append(str(output.relative_to(work)))
    return saved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work_dir", type=Path)
    parser.add_argument("--query", action="append", required=True)
    parser.add_argument("--docs-dir", action="append")
    parser.add_argument("--max-ingest", type=int, default=10)
    parser.add_argument("--no-personal", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.max_ingest < 0:
        parser.error("--max-ingest は0以上")
    work = args.work_dir.resolve()
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    result = search(args, work)
    path = work / "personal-search.json"
    _core.atomic_write_json(path, result)
    for key, item in result["layers"].items():
        if item["unreadable_count"]:
            print(f"警告：{key}に読めない資料が{item['unreadable_count']}件あります。一致なしとは扱わないでください", file=sys.stderr)
        if item["name_only_count"]:
            print(f"注意：{key}のPDFとOffice文書{item['name_only_count']}件は、本文を読まず名前だけを照合しました", file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else path)


if __name__ == "__main__":
    os.umask(0o077)
    _core.ensure_utf8_stdio()
    main()
