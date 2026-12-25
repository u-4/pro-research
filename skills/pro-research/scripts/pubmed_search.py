#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pubmed_search.py  ―  決定論的 PubMed 取得ツール

検索結果を表示し、選定理由と抄録で照合した引用を PMID ごとに保存する。

使い方:
  # 1) 候補を覗く（書き込みなし。stdout に一覧）
  python pubmed_search.py --query "migraine global burden GBD prevalence disability" --peek

  # 2) 選んだ PMID を確定して CSV に追記
  python pubmed_search.py --keep 33069326,30353868 \
      --note "33069326=GBD2019 神経疾患の世界的負荷の基準文献; 30353868=片頭痛の社会経済損失" \
      --out _tmp_refs_01.csv

  # 3) ワンショット（query の relevance 上位 retmax 件をそのまま書き込み）
  python pubmed_search.py --query "..." --out _tmp_refs_01.csv --note "GBD headache burden"

  # 4) 接続・キーの自己診断
  python pubmed_search.py --selftest

  # 5) 根拠の一文を抄録と照合して確定（抄録に無い文は書き込まない）
  python pubmed_search.py --keep 33069326 --note "33069326=理由" \
      --quote "33069326=Headache disorders were the third leading cause of YLDs" --out _tmp_refs_01.csv

  # 6) 仕上げ: CSV 内の全引用を抄録と再照合
  python pubmed_search.py --verify-csv refs_20261020.csv

  芋づる（参考文献・被引用・類似・著者・本文の参考文献）は同じフォルダの citation_chain.py。

終了コード:  0=成功(1件以上) / 3=ヒット0件か照合できる引用なし / 4=接続/キー異常 /
             5=原文の不一致、書誌を取れない PMID、理由の無い撤回論文のどれかがある / 1=その他エラー

CSV 列:
  PubMed_ID, Author, Year, Title, Journal, Volume, Issue, Pages, doi, abstract,
  whats_interesting1〜5（旧形式）, Selection_Reasons, Verified_Quotes
"""

import argparse
import csv
import difflib
import http.client
import io
import os
from pathlib import Path
import re
import sys
import time
import urllib.parse
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET

# Windows の cp932 端末でも UTF-8 で出力
def utf8_console():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

ESEARCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
USER_AGENT = "pro-research-pubmed-search/1.0 (research use)"

FIELDNAMES = [
    "PubMed_ID", "Author", "Year", "Title", "Journal", "Volume", "Issue",
    "Pages", "doi", "abstract",
    "whats_interesting1", "whats_interesting2", "whats_interesting3",
    "whats_interesting4", "whats_interesting5", "Selection_Reasons", "Verified_Quotes",
]

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)
import _core  # noqa: E402  引用の照合は台帳と同じ規則を使う


# ============================================================
# API キーの読み込み（直書き禁止。env か未追跡ファイルから）
# ============================================================
def load_api_key():
    """NCBI API キーを (1) 環境変数 (2) .secrets/ファイル の順で探す。無ければ None。"""
    key = os.environ.get("NCBI_API_KEY", "").strip()
    if key:
        return key, "env:NCBI_API_KEY"
    for cand in (
        os.path.join(SKILL_DIR, ".secrets", "ncbi_api_key.txt"),
        os.path.join(SCRIPT_DIR, ".secrets", "ncbi_api_key.txt"),
    ):
        if os.path.exists(cand):
            with open(cand, "r", encoding="utf-8") as f:
                k = f.read().strip()
            if k:
                return k, cand
    return None, None


API_KEY, API_KEY_SRC = load_api_key()
# キーあり: 公称 10 req/s → 余裕をみて ~9/s。なし: 3 req/s → ~2.8/s。
MIN_INTERVAL = 0.11 if API_KEY else 0.36
_last_call = [0.0]


def _throttle():
    """連続呼び出しの間隔を空けて 429 を未然に防ぐ。"""
    dt = time.monotonic() - _last_call[0]
    if dt < MIN_INTERVAL:
        time.sleep(MIN_INTERVAL - dt)
    _last_call[0] = time.monotonic()


def _http_get(url, params, timeout=60, max_retry=4):
    """E-utilities への GET。429/5xx/タイムアウトは指数バックオフで再試行。"""
    if API_KEY:
        params = dict(params, api_key=API_KEY)
    full = url + "?" + urllib.parse.urlencode(params)
    backoff = 1.0
    last_err = None
    for attempt in range(max_retry + 1):
        _throttle()
        try:
            req = urllib.request.Request(full, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            e.close()
            last_err = e
            if e.code in (429, 500, 502, 503, 504) and attempt < max_retry:
                sys.stderr.write(f"  [retry] HTTP {e.code} → {backoff:.0f}s 待機して再試行\n")
                time.sleep(backoff)
                backoff *= 2
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError,
                http.client.HTTPException) as e:
            # URLError / タイムアウト / 接続リセット(RemoteDisconnected 等) / 不完全応答
            last_err = e
            if attempt < max_retry:
                sys.stderr.write(f"  [retry] {e} → {backoff:.0f}s 待機して再試行\n")
                time.sleep(backoff)
                backoff *= 2
                continue
            raise
    if last_err:
        raise last_err


# ============================================================
# esearch: クエリ → ヒット件数 + PMID 一覧
# ============================================================
def esearch(query, retmax=8, sort="relevance", mindate=None, maxdate=None):
    import json
    params = {
        "db": "pubmed", "term": query, "retmax": retmax,
        "retmode": "json", "sort": sort,
    }
    if mindate or maxdate:
        params.update(datetype="pdat", mindate=mindate or "1000", maxdate=maxdate or "3000")
    # NCBI は障害も HTTP 200 で返し、本文に生の改行が入ることがある
    res = json.loads(_http_get(ESEARCH, params), strict=False).get("esearchresult") or {}
    if res.get("ERROR") or "idlist" not in res:
        raise RuntimeError("PubMed が検索を処理できませんでした（0 件ではない）: "
                           + " ".join(str(res.get("ERROR") or "idlist が無い").split())[:200])
    for group in ("errorlist", "warninglist"):
        for kind, words in (res.get(group) or {}).items():
            if words := [str(w) for w in words if w != "No items found."]:
                print(f"[esearch] 検索式の一部が無視か変更されました（{kind}）: {'; '.join(words)}")
    return int(res["count"]), res["idlist"]


# ============================================================
# efetch: PMID 一覧 → 書誌 dict
# ============================================================
def _text(el):
    """itertext と同じ。数字の直後の上付きの数だけ ^ を付ける（10<sup>9</sup>/L を 109/L にしない）。"""
    out = el.text or ""
    for child in el:
        inner = _text(child)
        if child.tag == "sup" and out[-1:].isdigit() and re.match(r"[-+−–]?\d", inner):
            inner = "^" + inner
        out += inner + (child.tail or "")
    return out


def _flags(ptypes, notices):
    """撤回・懸念表明・訂正。採否と読み方が変わるので、候補の一覧と照合の両方で見せる。"""
    return [label for label, hit in (
        ("撤回", "Retracted Publication" in ptypes or notices & {"RetractionIn", "RetractedandRepublishedIn"}),
        ("懸念表明", "ExpressionOfConcernIn" in notices),
        ("訂正あり", notices & {"ErratumIn", "CorrectedandRepublishedIn"})) if hit]


def efetch(pmids):
    uniq = list(dict.fromkeys(p for p in pmids if p))
    if not uniq:
        return {}
    xml = _http_get(EFETCH, {"db": "pubmed", "id": ",".join(uniq), "retmode": "xml"})
    root = ET.fromstring(xml)
    out = {}
    for art in root.findall(".//PubmedArticle"):
        mc = art.find(".//MedlineCitation")
        pmid = mc.findtext("PMID")
        article = mc.find("Article")
        if article is None:
            continue
        at = article.find("ArticleTitle")
        title = _text(at) if at is not None else ""
        journal = article.find("Journal")
        iso = ""
        ji = None
        if journal is not None:
            iso = journal.findtext("ISOAbbreviation") or journal.findtext("Title") or ""
            ji = journal.find("JournalIssue")
        vol = (ji.findtext("Volume") or "") if ji is not None else ""
        issue = (ji.findtext("Issue") or "") if ji is not None else ""
        year = ""
        pd = ji.find("PubDate") if ji is not None else None
        if pd is not None:
            year = pd.findtext("Year") or (pd.findtext("MedlineDate") or "")[:4]
        pages = article.findtext(".//Pagination/MedlinePgn") or ""
        authors = []
        al = article.find("AuthorList")
        if al is not None:
            for au in al.findall("Author"):
                ln = au.findtext("LastName")
                ini = au.findtext("Initials") or ""
                if ln:
                    authors.append((ln + " " + ini).strip())
                elif au.findtext("CollectiveName"):
                    authors.append(au.findtext("CollectiveName"))
        doi = ""
        for el in article.findall("ELocationID"):
            if el.get("EIdType") == "doi":
                doi = el.text or ""
        if not doi:
            for aid in art.findall("./PubmedData/ArticleIdList/ArticleId"):
                if aid.get("IdType") == "doi":
                    doi = aid.text or ""
        abst = " ".join(_text(a) for a in article.findall(".//Abstract/AbstractText"))
        # 論文種別（RCT/SR/MA の機械的な 1 次ふるい用。CSV には書かない）
        ptypes = [pt.text or "" for pt in article.findall(".//PublicationTypeList/PublicationType")]
        out[pmid] = {
            "PubMed_ID": pmid, "Author": "; ".join(authors), "Year": year,
            "Title": title, "Journal": iso, "Volume": vol, "Issue": issue,
            "Pages": pages, "doi": doi, "abstract": abst,
            "_pubtypes": ptypes,
            "_flags": _flags(ptypes, {n.get("RefType") for n in
                                      mc.findall("CommentsCorrectionsList/CommentsCorrections")}),
        }
    return out


def efetch_many(pmids, chunk=40):
    """efetch を chunk 件ずつに分けて呼ぶ（芋づるで数百件になるとき用）。"""
    uniq = list(dict.fromkeys(p for p in pmids if p))
    out = {}
    for i in range(0, len(uniq), chunk):
        out.update(efetch(uniq[i:i + chunk]))
    return out


# ============================================================
# 原文照合: 「この論文が主張を支える」根拠の一文を、取得した
# title+abstract にそのまま在るか機械で確かめる（言い換え・捏造の防壁）
# ============================================================
QUOTE_TAG = '｜原文:"'


def _norm(s):
    """照合用の正規化。NFKC・引用符/ダッシュの統一・空白の圧縮のみ（語は変えない）。"""
    import unicodedata
    s = unicodedata.normalize("NFKC", s or "")
    for a, b in (("‘", "'"), ("’", "'"), ("“", '"'), ("”", '"'),
                 ("–", "-"), ("—", "-"), ("−", "-"), ("‐", "-")):
        s = s.replace(a, b)
    return " ".join(s.replace("^", "").split())


def verify_quote(rec, quote):
    """quote が title+abstract にそのまま在れば (True, "")、無ければ (False, 理由)。

    「…」で区切った断片は、順番どおりに在ればよい（省略を許すが言い換えは許さない）。規則は台帳と同じ。
    台帳が警告にとどめる否定の語や比較の記号の切り落としは、前後の文を残せない表では不一致とする。"""
    src = _norm(rec.get("Title", "") + " " + rec.get("abstract", ""))
    parts = [_norm(p) for p in re.split(r"…|\.\.\.", quote) if _norm(p)]
    if not parts:
        return False, "引用が空"
    check = _core.verify_quote_lines([src], "", {"text": "…".join(parts), "line": 1}, strict_omission=True)
    if check.warnings:
        return False, "。".join([*check.warnings, "この表には、前後の語まで含めて写し直す"])
    if check.ok:
        return True, ""
    near = max(re.split(r"(?<=[.!?])\s+", src), key=lambda s: difflib.SequenceMatcher(None, parts[0], s).ratio())
    why = "抄録にそのまま無い" if "見つからない" in check.reason else check.reason
    return False, f"{why}。近い文は「{near}」"


def parse_quotes(spec):
    """--quote の書式: 'PMID=原文の一文 || PMID=原文の一文'（文中の ; を壊さないよう || で区切る）。
    同じ PMID に複数の文を渡してよい（すべて照合する）。戻り値は {pmid: [文, ...]}。"""
    quotes = {}
    for chunk in (spec or "").split("||"):
        pid, sep, txt = chunk.strip().partition("=")
        if sep and pid.strip().isdigit() and txt.strip():
            quotes.setdefault(pid.strip(), []).append(txt.strip())
    return quotes


def tagged_quotes(note):
    # Split only at the reserved marker. A closing quote followed by a space
    # can be part of a sentence. Older files did not escape inner quotes.
    for part in note.split(QUOTE_TAG)[1:]:
        value = '"' + part.rstrip()
        if len(value) < 2 or not value.endswith('"'):
            yield ""  # verify_quote rejects incomplete tags
            continue
        try:
            rows = list(csv.reader(io.StringIO(value, newline=""), strict=True))
        except csv.Error:
            rows = []
        yield rows[0][0] if len(rows) == 1 and len(rows[0]) == 1 else value[1:-1]


def annotations(row):
    reasons = (row.get("Selection_Reasons") or "").split(" || ")
    quotes = (row.get("Verified_Quotes") or "").split(" || ") if row.get("Verified_Quotes") else []
    for col in FIELDNAMES[10:15]:
        note = row.get(col) or ""
        reasons.append(note.partition(QUOTE_TAG)[0].strip())
        quotes.extend(tagged_quotes(note))
    return [r for r in reasons if r], list(dict.fromkeys(quotes))


def verify_csv(path):
    """PubMed から抄録を取り直し、旧形式を含む全引用を照合する。"""
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, strict=True))
    if rows and "PubMed_ID" not in rows[0] and "PMID" in rows[0]:
        for row in rows:
            row["PubMed_ID"] = row["PMID"]
    if not rows or "PubMed_ID" not in rows[0]:
        print("[verify] 未検査: 行か PubMed_ID 列がありません")
        return 3
    recs = efetch_many([r.get("PubMed_ID", "") for r in rows])
    n_q, bad, noquote, problems = 0, [], [], []
    for r in rows:
        pmid, note = r.get("PubMed_ID", ""), " ".join(r.get(c) or "" for c in FIELDNAMES[10:])
        if not (pmid or "").strip():
            problems.append(f"PubMed_ID が空の行（{(r.get('Title') or '題名なし')[:40]}）: 番号を入れるか、行を消す")
        elif pmid not in recs:
            problems.append(f"PMID {pmid}: PubMed から書誌を取得できない（番号の誤りか書籍の章）")
        elif "撤回" in recs[pmid].get("_flags", []) and "撤回" not in note:
            problems.append(f"PMID {pmid}: 撤回論文。使わないか、--note に「撤回」と書いて採用理由を残す")
    for r in rows:
        pmid = r.get("PubMed_ID", "")
        _, qs = annotations(r)
        if not qs:
            noquote.append(pmid)
            continue
        for q in qs:
            n_q += 1
            ok, reason = verify_quote(recs.get(pmid, {}), q)
            if not ok and pmid in recs:
                bad.append((pmid, q, reason))
    print(f"[verify] {len(rows)} 件中 原文つき {len(rows) - len(noquote)} 件・引用 {n_q} 本を照合")
    for pmid, q, reason in bad:
        print(f"  ✗ PMID {pmid}: 「{q}」\n      {reason}")
    for problem in problems:
        print(f"  ✗ {problem}")
    if noquote:
        print(f"  （原文なし）PMID: {', '.join(noquote)}")
    if bad or problems:
        print(f"[verify] NG: 引用の不一致 {len(bad)} 本・書誌の問題 {len(problems)} 件")
        return 5
    print("[verify] OK: 全引用が抄録に在る" if n_q else "[verify] 未検査: 照合できる引用がありません")
    return 0 if n_q else 3


# ============================================================
# --note のパース: "PMID=理由; PMID=理由" → {pmid: 理由}
# ============================================================
def parse_notes(note, pmids):
    """--note の書式は柔軟に。'='で PMID 別、無ければ全件に同じ文を付ける。"""
    notes = {}
    if not note:
        return notes
    if "=" not in note:
        return {p: note.strip() for p in pmids}
    for chunk in note.replace("||", ";").split(";"):
        chunk = chunk.strip()
        if not chunk or "=" not in chunk:
            continue
        pid, _, txt = chunk.partition("=")
        notes.setdefault(pid.strip(), []).append(txt.strip())
    return {p: " || ".join(values) for p, values in notes.items()}


def append_csv(out_path, records, notes, quotes=None):
    path = Path(out_path)
    rows, added, skipped = {}, [], []
    with _core.topic_lock(path.parent / f".{path.name}.lock"):
        if path.is_symlink():
            raise ValueError("CSV が symlink")
        columns = FIELDNAMES.copy()
        if path.exists() and path.stat().st_size:
            with path.open(encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f, strict=True)
                header = reader.fieldnames or []
                if not {"PubMed_ID", "PMID"}.intersection(header) or len(set(header)) != len(header):
                    raise ValueError("PubMed_ID 列がないか、列名が重複しています")
                columns.extend(k for k in reader.fieldnames if k not in columns)
                for row in reader:
                    pid = row.get("PubMed_ID", row.get("PMID"))
                    if not re.fullmatch(r"[1-9][0-9]*", pid or "") or None in row:
                        raise ValueError(f"CSV の {reader.line_num} 行目を確認してください")
                    row["PubMed_ID"] = pid
                    if pid in rows:
                        merge_annotations(rows[pid], row)
                    else:
                        rows[pid] = row
        for pid, rec in records.items():
            if not re.fullmatch(r"[1-9][0-9]*", pid):
                raise ValueError("PMID が不正です")
            (skipped if pid in rows else added).append(pid)
            row = rows.setdefault(pid, {"PubMed_ID": pid})
            if "PMID" in columns:
                row["PMID"] = pid
            for key in FIELDNAMES[:10]:
                if not row.get(key):
                    row[key] = rec.get(key, "")
            merge_annotations(row, {"Selection_Reasons": notes.get(pid, ""),
                                    "Verified_Quotes": " || ".join((quotes or {}).get(pid, []))})
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows.values())
        _core.atomic_write_text(path, output.getvalue())
    return added, skipped


def merge_annotations(row, other):
    reasons, quotes = annotations(row)
    more, extra = annotations(other)
    row["Selection_Reasons"] = " || ".join(dict.fromkeys([*reasons, *more]))
    row["Verified_Quotes"] = " || ".join(dict.fromkeys([*quotes, *extra]))


def log_search(args, by, method, query, titles, **seen):
    if args.log:
        target = args.log.expanduser()
        if target.suffix == ".jsonl" or target.is_file():
            raise ValueError("--log にはファイルではなく作業フォルダを指定してください")
        hits = [{"title": title, "url": f"https://pubmed.ncbi.nlm.nih.gov/{pid}/"} for pid, title in titles]
        record = _core.normalize_query_record({"method": method, "query": query, "hits": hits, **seen,
                                               "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, args.round, by)
        _core.append_query_records(target, [record])


def _fmt_candidate(rec, abstract_chars=320):
    """agentic な relevance 判断ができるよう、書誌1行 + abstract スニペットを返す。"""
    au = rec.get("Author", "").split(";")[0].strip() or "—"
    nauth = len([a for a in rec.get("Author", "").split(";") if a.strip()])
    who = au + (" et al." if nauth > 1 else "")
    badge = "".join(f"【{f}】" for f in rec.get("_flags", []))
    head = (f"  {badge}PMID {rec['PubMed_ID']:>9} | {rec.get('Year','????'):>4} | {who} | "
            f"{rec.get('Journal','')} | {rec.get('Title','')}")
    doi = rec.get("doi", "")
    meta = f"      doi: {doi}" if doi else "      doi: —"
    abst = (rec.get("abstract", "") or "").strip().replace("\n", " ")
    if len(abst) > abstract_chars:
        abst = abst[:abstract_chars].rstrip() + " …"
    snip = f"      abstract: {abst}" if abst else "      abstract: （なし）"
    return head + "\n" + meta + "\n" + snip


def main():
    ap = argparse.ArgumentParser(description="決定論的 PubMed 取得ツール")
    ap.add_argument("--query", help="PubMed 検索式")
    ap.add_argument("--keep", help="確定する PMID（カンマ区切り）。--query 不要")
    ap.add_argument("--note", action="append",
                    help="選定理由。'PMID=理由; PMID=理由' or 全件共通の 1 文（繰り返し可）")
    ap.add_argument("--out", help="追記先 CSV パス")
    ap.add_argument("--retmax", type=int, default=8, help="候補取得件数（既定 8）")
    ap.add_argument("--sort", default="relevance", help="esearch ソート（relevance/pub_date）")
    ap.add_argument("--mindate", help="発行年の下限（例 2010）")
    ap.add_argument("--maxdate", help="発行年の上限")
    ap.add_argument("--peek", action="store_true", help="候補一覧を表示するだけ（CSV 書込なし）")
    ap.add_argument("--quote", action="append",
                    help="--keep 時の根拠の一文（抄録からそのまま）。'PMID=文 || PMID=文'（繰り返し可）。"
                         "抄録に無い PMID と、--quote を使ったのに文の無い PMID は書き込まない")
    ap.add_argument("--verify-csv", help="CSV 内の ｜原文:\"...\" を抄録と全件照合して終了")
    ap.add_argument("--selftest", action="store_true", help="接続/キーの自己診断")
    ap.add_argument("--log", type=Path, help="検索記録を追記する作業フォルダ")
    ap.add_argument("--round", type=int, default=1)
    args = ap.parse_args()

    # キーの状態を最初に明示
    if API_KEY:
        sys.stderr.write(f"[key] NCBI API key 検出 ({API_KEY_SRC}) → ~9 req/s\n")
    else:
        sys.stderr.write("[key] NCBI API key 無し → 3 req/s（無くても動作可。.secrets/ncbi_api_key.txt で高速化）\n")

    if args.selftest:
        try:
            cnt, ids = esearch("headache", retmax=1)
            recs = efetch_many(ids)
            ok = bool(recs)
            print(f"[selftest] esearch ok (count={cnt}), efetch ok={ok}")
            sys.exit(0 if ok else 4)
        except Exception as e:
            print(f"[selftest] 失敗: {e}")
            sys.exit(4)

    if args.verify_csv:
        try:
            sys.exit(verify_csv(args.verify_csv))
        except Exception as e:
            print(f"[error] 照合失敗: {e}")
            sys.exit(1)

    try:
        if args.keep:
            pmids = [p.strip() for p in args.keep.split(",") if p.strip()]
            recs = efetch_many(pmids)
        elif args.query:
            limits = {"year_from": args.mindate, "year_to": args.maxdate, "limit": args.retmax}
            cnt, ids = esearch(args.query, retmax=args.retmax, sort=args.sort,
                               mindate=args.mindate, maxdate=args.maxdate)
            sys.stderr.write(f"[esearch] ヒット {cnt} 件 / 取得 {len(ids)} 件: {args.query}\n")
            if cnt == 0:
                log_search(args, "pubmed_search.py", "query", args.query, [], total=0, limits=limits)
                print("[結果] ヒット 0 件。別の検索語で再試行を（同義語/MeSH/AND→OR/年指定の解除など）。")
                sys.exit(3)
            if cnt > 2000:
                sys.stderr.write(f"[hint] ヒットが多すぎ({cnt}件)。relevance上位{len(ids)}件のみ表示。絞り込み推奨。\n")
            pmids = ids
            recs = efetch_many(ids)
        else:
            ap.error("--query か --keep のどちらかが必要です")
        log_search(args, "pubmed_search.py", "keep" if args.keep else "query", args.keep or args.query,
                   ((pid, rec.get("Title", "")) for pid, rec in recs.items()),
                   **({} if args.keep else {"total": cnt, "limits": limits}))
    except Exception as e:
        print(f"[error] 取得失敗: {e}")
        sys.exit(1)

    missing = [p for p in pmids if p not in recs]
    if missing:
        print(f"[未取得] 書誌を取れなかった PMID: {', '.join(missing)}（書籍の章か誤った番号。PubMed の頁で確かめる）")
    if not recs:
        print("[結果] 書誌を取得できませんでした。")
        sys.exit(3)

    items = list(recs.values())
    print(f"\n=== 候補 {len(items)} 件 ===")
    for rec in items:
        # PMID 指定で覗くときは抄録を切らない（--quote に写す文を探すため）
        print(_fmt_candidate(rec, abstract_chars=10 ** 6 if args.keep else 320))

    if args.peek or not args.out:
        print("\n[peek] CSV 未書込。abstract を読んで relevance を判断し、"
              "必要なら別クエリで再 --peek（広げる/絞る/同義語/MeSH）。"
              "良ければ --keep <PMID,...> --note \"PMID=理由\" --out <csv> で確定。")
        sys.exit(5 if args.keep and missing else 0)

    # --note / --quote は繰り返し渡せる（以前は最後の 1 つだけが使われ、残りが黙って捨てられた）
    notes, quotes = {}, {}
    for note in args.note or []:
        for pid, reason in parse_notes(note, recs).items():
            notes[pid] = " || ".join(filter(None, (notes.get(pid), reason)))
    rejected, unquoted = [], []
    if args.quote:
        quotes = parse_quotes(" || ".join(args.quote))
        for pmid in list(recs.keys()):
            qs = quotes.get(pmid)
            if not qs:
                unquoted.append(pmid)
                continue
            bad = False
            for q in qs:
                ok, reason = verify_quote(recs[pmid], q)
                if not ok:
                    bad = True
                    print(f"\n[quote ✗] PMID {pmid}: 引用が抄録と一致しない → 書き込まない\n"
                          f"    渡した文:「{q}」\n    {reason}")
            if bad:
                rejected.append(pmid)
        for pmid in rejected + unquoted:
            recs.pop(pmid, None)
        if unquoted:
            print(f"\n[quote ✗] 引用の文が無い PMID: {', '.join(unquoted)} → 書き込まない"
                  "（--quote を使うときは --keep の全 PMID に文を付ける）")
    else:
        sys.stderr.write("[warn] --quote なしで書き込みます。結論に使う文献は --quote で原文を照合してください。\n")
    try:
        added, skipped = append_csv(args.out, recs, notes, quotes) if recs else ([], [])
    except (OSError, ValueError, csv.Error) as exc:
        sys.exit(f"[error] CSV を保存できません: {exc}")
    if recs:
        print(f"\n[CSV] {args.out} へ 追加 {len(added)} 件 / 既存追記 {len(skipped)} 件")
    else:
        print(f"\n[CSV] {args.out} へは書き込んでいません")
    if added:
        print("  追加 PMID: " + ", ".join(added))
    if skipped:
        print("  既存(理由を追記) PMID: " + ", ".join(skipped))
    if rejected:
        print("  原文不一致で未書込 PMID: " + ", ".join(rejected) + "（抄録の文をそのまま写して再実行）")
    if unquoted:
        print("  引用なしで未書込 PMID: " + ", ".join(unquoted))
    if rejected or unquoted or (args.keep and missing):
        sys.exit(5)
    sys.exit(0)


if __name__ == "__main__":
    utf8_console()
    main()
