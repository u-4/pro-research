#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
citation_chain.py  ―  引用と著者でたどる決定論的ツール

キーワード検索（モード A/B）では届かない文献に、引用と著者でたどって届く。
発想は imozuru（MaryCache/imozuru）と SR の citation searching / snowballing。
ただし出口は必ず PMID に揃え、書誌は pubmed_search.py の efetch で実取得する
（PMID を記憶・推測で書かない、という核心ルールを崩さない）。

サブコマンド:
  refs    <PMID>   後ろへ: その論文の参考文献
  cites   <PMID>   前へ  : その論文を引いている論文（被引用の多い順）
  similar <PMID>   近くを: PubMed の Similar articles（出て間もなく引用が 0 件のとき用）
  author  "<著者>" 著者で: PubMed の著者検索（--seed PMID で同名別人を減らす）
  fulltext <PMID> --dir <保存先>
                   本文の参考文献で後ろへ: PMC の XML → 無ければ OA の PDF を pdftotext。
                   本文テキストを行番号つきで保存し、参考文献を PMID に戻す。
                   PMID に戻せなかった参考文献は「未解決」として表示（推測で埋めない）。

引用データの出どころ（新しい論文ほど抜けやすいので複数を合わせる）:
  I = NIH iCite / P = PubMed elink / E = Europe PMC / O = OpenAlex / F = 本文(PMC XML・PDF)

共通オプション:
  --known a.csv,b.csv   既に持っている CSV（PubMed_ID / pmid / PMID / pmids 列）。各行に 既知/新規 を付け、
                        末尾に「新規 n / 既知 m（既知率 x%）」を出す → 止めどきの判定材料
  --types rct,sr,ma     論文種別で絞る（rct, sr, ma, review, trial, guideline）
  --since 2020          この年以降だけ
  --max-results 200     refs と cites で書誌を取り直す候補数の上限
  --top 40              表示件数（既定 40。全件は --tsv に保存）
  --tsv out.tsv         全件を TSV 保存（search_log の添付用）

例:
  python citation_chain.py refs 36425870 --types rct --known refs_20261020.csv
  python citation_chain.py cites 36425870 --since 2022 --types rct,sr,ma --tsv c_36425870.tsv
  python citation_chain.py fulltext 39111059 --dir sources

終了コード: 0=成功 / 3=0 件 / 1=エラー
次の一手: 候補から選んだ PMID を pubmed_search.py --keep ... --quote ... で確定する。
"""

import argparse
import csv
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pubmed_search as ps

BATCH = 40

ELINK = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi"
ICITE = "https://icite.od.nih.gov/api/pubs"
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
OPENALEX = "https://api.openalex.org"

TYPE_MAP = {
    "rct": {"Randomized Controlled Trial"},
    "sr": {"Systematic Review"},
    "ma": {"Meta-Analysis"},
    "review": {"Review", "Systematic Review"},
    "trial": {"Clinical Trial", "Randomized Controlled Trial", "Controlled Clinical Trial",
              "Clinical Trial, Phase II", "Clinical Trial, Phase III", "Clinical Trial, Phase IV"},
    "guideline": {"Guideline", "Practice Guideline"},
}
TYPE_SHORT = [("Randomized Controlled Trial", "RCT"), ("Meta-Analysis", "MA"),
              ("Systematic Review", "SR"), ("Practice Guideline", "GL"), ("Review", "Rev"),
              ("Clinical Trial", "CT"), ("Observational Study", "Obs")]


# ============================================================
# NCBI 以外への GET（NCBI の API キーを他所へ送らないよう ps._http_get とは分ける）
# ============================================================
def get_json(url, params=None, timeout=60, max_retry=3):
    full = url + ("?" + urllib.parse.urlencode(params) if params else "")
    backoff = 1.0
    for attempt in range(max_retry + 1):
        try:
            req = urllib.request.Request(full, headers={"User-Agent": ps.USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            e.close()
            if e.code == 404:
                return None
            if e.code in (429, 500, 502, 503, 504) and attempt < max_retry:
                time.sleep(backoff)
                backoff *= 2
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt < max_retry:
                time.sleep(backoff)
                backoff *= 2
                continue
            raise


def _warn(src, e):
    if isinstance(e, urllib.error.HTTPError):
        e.close()
    sys.stderr.write(f"  [{src}] 取得できず（他の出どころで続行）: {e}\n")


# ============================================================
# 出どころ別: PMID → 関連 PMID の集合
# ============================================================
def elink(pmid, linkname):
    """PubMed elink。refs/citedin は PMC 収載分に偏るので単独では使わない。"""
    data = json.loads(ps._http_get(ELINK, {"dbfrom": "pubmed", "db": "pubmed", "id": pmid,
                                           "linkname": linkname, "retmode": "json"}))
    out = []
    for ls in data.get("linksets", []):
        for db in ls.get("linksetdbs", []) or []:
            if db.get("linkname") == linkname:
                out += [str(x) for x in db.get("links", [])]
    return out


def icite(pmids, fields="pmid,references,cited_by,citation_count,year"):
    """NIH iCite。PMID で参考文献・被引用・被引用数を返す（キー不要）。"""
    out = {}
    pmids = list(dict.fromkeys(pmids))
    for i in range(0, len(pmids), BATCH):
        data = get_json(ICITE, {"pmids": ",".join(pmids[i:i + BATCH]), "fl": fields}) or {}
        for d in data.get("data", []):
            out[str(d.get("pmid"))] = d
    return out


def epmc_list(pmid, kind, limit=200):
    """Europe PMC の references / citations。PMID の無い参考文献は書誌のまま返す。"""
    key = {"references": ("referenceList", "reference"),
           "citations": ("citationList", "citation")}[kind]
    pmids, unresolved, page = [], [], 1
    size = min(limit, 200)
    while (page - 1) * size < limit:
        data = get_json(f"{EPMC}/MED/{pmid}/{kind}",
                        {"format": "json", "page": page, "pageSize": size}) or {}
        items = (data.get(key[0]) or {}).get(key[1]) or []
        for it in items:
            if it.get("source") == "MED" and str(it.get("id", "")).isdigit():
                pmids.append(str(it["id"]))
            elif kind == "references":
                unresolved.append(" ".join(str(it.get(k, "")) for k in
                                           ("authorString", "pubYear", "title", "journalAbbreviation")
                                           if it.get(k)))
        hit = int(data.get("hitCount") or 0)
        if page * size >= hit or not items:
            break
        page += 1
    return pmids[:limit], unresolved


def _oa_pmids(works):
    return [w["ids"]["pmid"].rstrip("/").split("/")[-1]
            for w in works if (w.get("ids") or {}).get("pmid")]


def openalex_work(pmid):
    return get_json(f"{OPENALEX}/works/pmid:{pmid}",
                    {"select": "id,ids,referenced_works,cited_by_count,best_oa_location,open_access"})


def _oa_page(params):
    return get_json(f"{OPENALEX}/works", params) or {}


def openalex_refs(work, limit=200):
    ids = [w.rsplit("/", 1)[-1] for w in ((work or {}).get("referenced_works") or [])[:limit]]
    out = []
    for i in range(0, len(ids), BATCH):
        data = _oa_page({"filter": "openalex_id:" + "|".join(ids[i:i + BATCH]),
                         "select": "ids", "per-page": BATCH})
        if not data:
            break
        out += _oa_pmids(data.get("results", []))
    return out[:limit]


def openalex_cites(work, limit=200):
    wid = (work or {}).get("id", "").rsplit("/", 1)[-1]
    if not wid:
        return []
    out, cursor = [], "*"
    seen = set()
    remaining = limit
    while cursor and cursor not in seen and remaining > 0:
        seen.add(cursor)
        data = _oa_page({"filter": f"cites:{wid}", "select": "ids",
                         "per-page": min(BATCH, remaining), "cursor": cursor})
        page = data.get("results") or []
        out += _oa_pmids(page[:remaining])
        remaining -= len(page)
        cursor = (data.get("meta") or {}).get("next_cursor")
        if not page:
            break
    return out


# ============================================================
# 本文から参考文献（PMC XML → OA PDF）
# ============================================================
def pmc_id(pmid):
    links = elink_pmc(pmid)
    return links[0] if links else None


def elink_pmc(pmid):
    data = json.loads(ps._http_get(ELINK, {"dbfrom": "pubmed", "db": "pmc", "id": pmid,
                                           "linkname": "pubmed_pmc", "retmode": "json"}))
    out = []
    for ls in data.get("linksets", []):
        for db in ls.get("linksetdbs", []) or []:
            out += [str(x) for x in db.get("links", [])]
    return out


def fulltext_pmc(pmcid, outdir, pmid):
    xml = ps._http_get(ps.EFETCH, {"db": "pmc", "id": pmcid, "retmode": "xml"}, timeout=120)
    root = ET.fromstring(xml)
    body = root.find(".//body")
    if body is None:
        return None  # 出版社の制限で本文 XML が出ないことがある
    # 表の数値は p に入らないので、行ごとに「 | 」でつないで残す
    paras = [" | ".join(" ".join(ps._text(c).split()) for c in p if c.tag in ("th", "td"))
             if p.tag == "tr" else " ".join(ps._text(p).split())
             for part in (body, *root.iter("floats-group")) for p in part.iter() if p.tag in ("title", "p", "tr")]
    path = os.path.join(outdir, f"PMID{pmid}_PMC{pmcid}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(x for x in paras if x) + "\n")
    pmids, dois, unresolved = [], [], []
    for ref in root.iter("ref"):
        # 1 つの ref に複数の論文が入ることがある
        pm = [x for x in ((y.text or "").strip() for y in ref.iterfind(".//pub-id[@pub-id-type='pmid']")) if x.isdigit()]
        do = [x.text.strip() for x in ref.iterfind(".//pub-id[@pub-id-type='doi']") if x.text]
        pmids += pm
        if len(do) > len(pm):
            dois += do
        if not pm and not do:
            unresolved.append(" ".join(t.strip() for t in ref.itertext() if t.strip())[:200])
    return path, pmids, dois, unresolved


DOI_RE = re.compile(r"\b10\.[0-9]{4,9}/[^\s\"<>]+", re.I)


def trim_doi(raw):
    """文の句読点と閉じ括弧だけを外す。DOI の中で開いた括弧の閉じ側は残す。"""
    while raw.endswith((".", ",", ";")) or any(raw.endswith(b) and raw.count(b) > raw.count(a) for a, b in ("()", "[]")):
        raw = raw[:-1]
    return raw


def fulltext_pdf(url, outdir, pmid):
    """OA の PDF を落として pdftotext。参考文献の節から DOI を拾い、残りは未解決として返す。"""
    req = urllib.request.Request(url, headers={"User-Agent": ps.USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    if not data.startswith(b"%PDF"):
        raise RuntimeError("PDF ではない応答（ログイン画面やボット対策の可能性）")
    pdf = os.path.join(outdir, f"PMID{pmid}.pdf")
    Path(pdf).write_bytes(data)
    txt = pdf[:-4] + ".txt"
    subprocess.run(["pdftotext", "-enc", "UTF-8", pdf, txt], check=True, timeout=120)
    with open(txt, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    start = 0
    for i, ln in enumerate(lines):
        if re.fullmatch(r"\s*(references|reference list|bibliography|literature cited|文献|引用文献)\s*",
                        ln, re.I):
            start = i  # 最後の見出しを採る（本文中の "References" 語に引っかからないよう）
    sect = "\n".join(lines[start:]) if start else ""
    dois = list(dict.fromkeys(trim_doi(d) for d in DOI_RE.findall(sect)))
    chunks = [c.strip() for c in re.split(r"\n\s*(?:\[?\d{1,3}[\].]|\d{1,3}\s)", sect) if len(c.strip()) > 30]
    unresolved = [" ".join(c.split())[:200] for c in chunks if not DOI_RE.search(c)]
    if not start:
        unresolved = ["（参考文献の見出しが見つからない。本文 .txt を grep して手で確認）"]
    return txt, [], dois, unresolved


def dois_to_pmids(dois):
    """(PMID の一覧, PubMed で引けなかった DOI)。"""
    out, found = [], set()
    for i in range(0, len(dois), 50):
        term = " OR ".join(f'"{d}"[doi]' for d in dois[i:i + 50])
        _, ids = ps.esearch(term, retmax=200)
        out += ids
        found |= {r.get("doi", "").lower() for r in ps.efetch_many(ids).values()}
    return out, [d for d in dois if d.lower() not in found]


# ============================================================
# 集約・表示
# ============================================================
def load_known(spec):
    known = set()
    for path in [p for p in (spec or "").split(",") if p.strip()]:
        with open(path.strip(), encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f, delimiter="\t" if path.strip().lower().endswith(".tsv") else ","):
                for col in ("PubMed_ID", "pmid", "PMID", "pmids"):
                    known.update(re.findall(r"\d{5,9}", r.get(col) or ""))
    return known


def short_types(ptypes):
    s = [lab for full, lab in TYPE_SHORT if full in ptypes]
    return "/".join(s[:2]) or "—"


def report(seed_desc, found, args, unresolved=(), total=None, seed=None):
    """found: {pmid: set(出どころ記号)}"""
    known = load_known(args.known)
    recs, cnt = {}, {}
    ids = list(found)
    if seed:
        try:
            flags = ps.efetch_many([seed]).get(seed, {}).get("_flags", [])
            if flags:
                print(f"【{'・'.join(flags)}】起点の論文 PMID {seed}")
        except (OSError, ValueError, ET.ParseError, RuntimeError, http.client.HTTPException) as error:
            _warn("PubMed", error)
    for i in range(0, len(ids), BATCH):
        try:
            recs.update(ps.efetch_many(ids[i:i + BATCH]))
        except (OSError, ValueError, ET.ParseError, RuntimeError, http.client.HTTPException) as error:
            _warn("PubMed", error)
    if recs:
        try:
            cnt = {p: d.get("citation_count") for p, d in icite(list(recs), "pmid,citation_count").items()}
        except (OSError, ValueError, http.client.HTTPException) as error:
            _warn("iCite", error)
    want = set().union(*(TYPE_MAP[t] for t in args.types.split(","))) if args.types else None
    rows = []
    for pmid, rec in recs.items():
        if want and not (want & set(rec["_pubtypes"])):
            continue
        y = rec.get("Year", "")
        if args.since and not (y[:4].isdigit() and int(y[:4]) >= args.since):
            continue
        rows.append({"pmid": pmid, "year": y,
                     "type": "/".join([*rec.get("_flags", []), short_types(rec["_pubtypes"])]),
                     "cited": cnt[pmid] if cnt.get(pmid) is not None else "—", "src": "".join(sorted(found[pmid])),
                     "status": "既知" if pmid in known else "新規",
                     "first": (rec.get("Author", "").split(";")[0] or "—").strip(),
                     "title": rec.get("Title", "")})
    rows.sort(key=lambda r: (r["status"] != "新規", -int(r["cited"]) if r["cited"] != "—" else 1))
    ps.log_search(args, "citation_chain.py", args.cmd, args.target, ((r["pmid"], r["title"]) for r in rows))
    capped = f"{total} 件中 {len(found)} 件だけ取得" if total and total > len(found) else f"{len(found)} 件"
    print(f"\n=== {seed_desc}: 関連 {capped} → 条件後 {len(rows)} 件（新規を先、被引用の多い順）===")
    print("  PMID      | 年   | 種別   | 被引用 | 出どころ | 状態 | 筆頭 | 題名")
    for r in rows[:args.top]:
        print(f"  {r['pmid']:>9} | {r['year'][:4]:4} | {r['type']:6} | {r['cited']:>6} | "
              f"{r['src']:8} | {r['status']} | {r['first']} | {r['title'][:110]}")
    if len(rows) > args.top:
        print(f"  …ほか {len(rows) - args.top} 件（--top で増やす / --tsv で全件保存）")
    if known:
        k = sum(r["status"] == "既知" for r in rows)
        print(f"\n[既知率] 条件後 {len(rows)} 件中 既知 {k}・新規 {len(rows) - k}"
              f"（既知率 {100 * k / len(rows):.0f}%）" if rows else "\n[既知率] 条件後 0 件")
    lost = [p for p in found if p not in recs]
    if lost:
        print(f"[note] 書誌を取れず除外した {len(lost)} 件（書籍の章か通信の失敗）: {', '.join(lost)}")
    if unresolved:
        print(f"\n[未解決] PMID に戻せなかった参考文献 {len(unresolved)} 件"
              f"（必要なものだけ pubmed_search.py --peek で題名検索して確かめる。推測で PMID を書かない）:")
        for u in list(unresolved)[:args.top]:
            print("   - " + u)
    if args.tsv:
        with open(args.tsv, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["pmid"], delimiter="\t")
            w.writeheader()
            w.writerows(rows)
        print(f"[tsv] {args.tsv} に {len(rows)} 件保存")
    print("\n[次] 選んだ PMID は pubmed_search.py --keep <PMID> --note \"PMID=理由\" "
          "--quote \"PMID=抄録の一文\" --out <csv> で確定。")
    return 1 if found and not recs else 0 if rows else 3


def collect(pmid, direction, limit=200):
    found, srcs_ok, failed = {}, [], []

    def add(src, ids):
        for p in ids:
            if p != pmid:
                found.setdefault(p, set()).add(src)
        srcs_ok.append(f"{src}={len(set(ids))}")

    unresolved = []
    try:
        d = icite([pmid]).get(pmid, {})
        add("I", [str(x) for x in (d.get("references") if direction == "refs" else d.get("cited_by")) or []])
    except Exception as e:
        _warn("iCite", e)
        failed.append("I")
    try:
        add("P", elink(pmid, "pubmed_pubmed_refs" if direction == "refs" else "pubmed_pubmed_citedin"))
    except Exception as e:
        _warn("elink", e)
        failed.append("P")
    try:
        ids, unresolved = epmc_list(pmid, "references" if direction == "refs" else "citations", limit)
        add("E", ids)
    except Exception as e:
        _warn("EuropePMC", e)
        failed.append("E")
    try:
        w = openalex_work(pmid)
        add("O", openalex_refs(w, limit) if direction == "refs" else openalex_cites(w, limit))
    except Exception as e:
        _warn("OpenAlex", e)
        failed.append("O")
    if not srcs_ok:
        raise RuntimeError("引用の出どころ 4 つすべてに接続できません（引用が 0 件という意味ではない）")
    print(f"[{direction}] PMID {pmid}: " + ", ".join(srcs_ok) + (f"／取得失敗 {','.join(failed)}" if failed else ""))
    total = len(found)
    if not found:
        sys.stderr.write("  0 件。出て1年ほどの論文は引用の登録が追いついていない（0 件 ≠ 無い）。"
                         "refs なら fulltext、cites なら similar か題名でのキーワード検索へ。\n")
    if len(found) > limit:
        sys.stderr.write(f"候補 {len(found)} 件から複数の出典で一致したものを優先して {limit} 件に制限\n")
        try:
            cites = {p: d.get("citation_count") or 0 for p, d in icite(list(found)[:2000], "pmid,citation_count").items()}
        except (OSError, ValueError, http.client.HTTPException) as e:
            _warn("iCite", e)
            cites = {}
        found = dict(sorted(found.items(), key=lambda item: (-len(item[1]), -cites.get(item[0], 0)))[:limit])
    return found, unresolved, total


def main():
    ap = argparse.ArgumentParser(description="芋づる式の文献たどり")
    ap.add_argument("cmd", choices=["refs", "cites", "similar", "author", "fulltext"])
    ap.add_argument("target", help="PMID（author のときは著者名 例 \"Morin CM\"）")
    ap.add_argument("--seed", help="author: この PMID の共著者・所属で同名別人を減らす")
    ap.add_argument("--dir", default="sources", help="fulltext: 本文の保存先")
    ap.add_argument("--known")
    ap.add_argument("--types")
    ap.add_argument("--since", type=int)
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--max-results", type=int, default=200)
    ap.add_argument("--tsv")
    ap.add_argument("--log", type=Path, help="検索記録を追記する作業フォルダ")
    ap.add_argument("--round", type=int, default=1)
    args = ap.parse_args()
    if args.max_results < 1:
        ap.error("--max-results は1以上")
    if args.types and not set(args.types.split(",")) <= set(TYPE_MAP):
        ap.error(f"--types は {', '.join(TYPE_MAP)} から")

    try:
        if args.cmd in ("refs", "cites"):
            found, unresolved, total = collect(args.target, args.cmd, args.max_results)
            label = "参考文献（後ろへ）" if args.cmd == "refs" else "被引用（前へ）"
            sys.exit(report(f"PMID {args.target} の{label}", found, args, unresolved, total, args.target))

        if args.cmd == "similar":
            found = {p: {"P"} for p in elink(args.target, "pubmed_pubmed")[:200] if p != args.target}
            sys.exit(report(f"PMID {args.target} の類似論文（PubMed Similar articles 上位 200）", found, args, seed=args.target))

        if args.cmd == "author":
            term = f"{args.target}[au]"
            if args.seed:
                rec = ps.efetch([args.seed]).get(args.seed, {})
                authors = [a for a in rec.get("Author", "").split("; ") if a]
                if args.target not in authors:
                    sys.stderr.write(f"[author] 警告: {args.target} は PMID {args.seed} の著者に無い"
                                     f"（著者表記: {', '.join(authors[:6])} …）。--seed を外すか表記を合わせる。\n")
                co = [a for a in authors if a != args.target][:3]
                if co:
                    term += " AND (" + " OR ".join(f'"{a}"[au]' for a in co) + f" OR {args.seed}[pmid])"
                    sys.stderr.write(f"[author] 共著者で絞り込み: {term}\n")
            cnt, ids = ps.esearch(term, retmax=200, sort="pub_date")
            sys.stderr.write(f"[author] ヒット {cnt} 件（新しい順に最大 200）\n")
            sys.exit(report(f"著者 {args.target}", {p: {"P"} for p in ids}, args))

        if args.cmd == "fulltext":
            os.makedirs(args.dir, exist_ok=True)
            res, how = None, ""
            pmc = pmc_id(args.target)
            if pmc:
                res, how = fulltext_pmc(pmc, args.dir, args.target), f"PMC{pmc} の XML"
            if not res:
                w = openalex_work(args.target) or {}
                url = ((w.get("best_oa_location") or {}).get("pdf_url")
                       or (w.get("open_access") or {}).get("oa_url"))
                if not url:
                    print("[fulltext] 無料で読める本文が見つからない（有料の可能性）。"
                          "必要ならユーザーにブラウザで PDF を取ってもらう。")
                    ps.log_search(args, "citation_chain.py", args.cmd, args.target, [],
                                  deadends=[{"where": "pmc/openalex", "query": args.target, "note": "no_open_fulltext"}])
                    sys.exit(3)
                try:
                    res, how = fulltext_pdf(url, args.dir, args.target), f"OA PDF {url}"
                except Exception as e:
                    if isinstance(e, urllib.error.HTTPError):
                        e.close()
                    print(f"[fulltext] PDF 取得失敗: {e}\n  URL: {url}\n  → ユーザーにブラウザで開いてもらう")
                    ps.log_search(args, "citation_chain.py", args.cmd, args.target, [],
                                  deadends=[{"where": "oa_pdf", "query": args.target, "note": str(e)[:120]}])
                    sys.exit(3)
            path, pmids, dois, unresolved = res
            more, missing = dois_to_pmids(dois) if dois else ([], [])
            pmids += more
            unresolved = [*unresolved, *("doi:" + d for d in missing)]
            print(f"[fulltext] {how} → 本文 {path}（grep -n で行番号を確かめて引用に使える）")
            sys.exit(report(f"PMID {args.target} の本文の参考文献", {p: {"F"} for p in pmids}, args, unresolved,
                            seed=args.target))
    except Exception as e:
        if isinstance(e, urllib.error.HTTPError):
            e.close()
        print(f"[error] {e}")
        sys.exit(1)


if __name__ == "__main__":
    ps._core.ensure_utf8_stdio()
    main()
