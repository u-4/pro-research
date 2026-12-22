"""Search log functions from imozuru v3.1 for chain and scholar."""
import json
from pathlib import Path

import _core

QUERIES = "queries.jsonl"


def append_records(topic: Path, records: list[dict]) -> int:
    """検索の記録を queries.jsonl の末尾に足す。足した件数を返す。"""
    topic.mkdir(parents=True, exist_ok=True)
    # 複数のプロセス（chain.py の --log と digest.py add）が同時に追加しても、行が混ざらないようロックの下で書く。
    # symlink の queries.jsonl には書かない（OSError）
    _core.locked_append_jsonl_batch(topic / QUERIES, records)
    return len(records)


def normalize_record(r: dict, round_: int | None, by: str | None) -> dict:
    """形を確かめてそろえる。query と hits が無い記録は受け付けない（空振りは hits を空の配列で書く）。"""
    if not isinstance(r, dict) or not isinstance(r.get("query"), str) or not r["query"].strip():
        raise ValueError(f"query の無い記録: {json.dumps(r, ensure_ascii=False)[:80]}")
    hits = r.get("hits")
    if not isinstance(hits, list):
        raise ValueError(f"hits が配列でない（空振りは []）: {r['query']}")
    out_hits = []
    for h in hits:
        if not isinstance(h, dict) or not isinstance(h.get("url"), str):
            raise ValueError(f"url の無いヒット: {r['query']}")
        hit = {"title": str(h.get("title") or ""), "url": h["url"]}
        if h.get("also"):
            hit["also"] = [str(u) for u in h["also"]]
        out_hits.append(hit)
    rnd = r.get("round", round_)
    if type(rnd) is not int:
        raise ValueError(f"周（round）が整数でない: {r['query']}")
    out = {"round": rnd, "by": str(r.get("by") or by or "不明"),
           "method": str(r.get("method") or "WebSearch"), "query": r["query"], "hits": out_hits}
    # route・deadends は任意。無い記録のキーは増やさず、従来の queries.jsonl と同じ形に保つ
    if r.get("route") is not None:
        if not isinstance(r["route"], str):
            raise ValueError(f"route が文字列でない: {r['query']}")
        if r["route"].strip():
            out["route"] = r["route"].strip()
    if r.get("deadends") is not None:
        out["deadends"] = normalize_deadends(r["deadends"], r["query"])
    return out


def normalize_deadends(raw, query: str) -> list[dict]:
    """行き止まり（探したが無かった場所）の形を検査する。where が空の要素や、文字列でない項目は受け付けない。

    黙って捨てると「探したのに記録が残らない」になり、後から同じ場所をまた探す無駄が出るため、型の誤りはエラーにする。
    """
    if not isinstance(raw, list):
        raise ValueError(f"deadends が配列でない: {query}")
    out = []
    for d in raw:
        if not isinstance(d, dict):
            raise ValueError(f"deadends の要素がオブジェクトでない: {query}")
        for key in ("where", "query", "note"):
            if d.get(key) is not None and not isinstance(d[key], str):
                raise ValueError(f"deadends の {key} が文字列でない: {query}")
        if not str(d.get("where") or "").strip():
            raise ValueError(f"deadends の where が空: {query}")
        out.append({"where": d["where"], "query": d.get("query") or "", "note": d.get("note") or ""})
    return out
