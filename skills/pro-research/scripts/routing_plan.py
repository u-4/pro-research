#!/usr/bin/env python3
"""Capability estimation, cross-runtime model routing, quota guard, and usage auditor for pro-research."""

from __future__ import annotations

import argparse
import glob
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

RUNTIMES = ("agy", "claude", "codex")
MODES = ("auto", "tiered", "uniform", "manual")
TIERS = ("deep", "standard", "light", "none")

DEFAULT_SETTINGS: dict[str, Any] = {
    "version": 1,
    "defaultProvider": "gemini",
    "fallback": ["codex", "claude"],
    "plans": {"codex": "pro", "claude": "max", "gemini": "pro_ultra"},
    "conserveQuota": False,
    "research": {
        "defaultMode": "tiered",
        "reviewTier": "deep",
        "escalateDisconfirmingTrack": True,
        "geminiWeeklyFloor": 0.20,
    },
}

# Reference API rates (USD per 1M tokens) used ONLY when the CLI stream does not emit native costUSD.
# Reported strictly as "API料金で$X.XX相当の使用量" to represent subscription quota consumption on a common scale.
REFERENCE_RATES_PER_MTOK: dict[str, dict[str, float]] = {
    "claude-opus-5-5": {"input": 15.0, "cached": 1.50, "cache_write": 18.75, "output": 75.0},
    "opus": {"input": 15.0, "cached": 1.50, "cache_write": 18.75, "output": 75.0},
    "claude-sonnet-5-5": {"input": 3.0, "cached": 0.30, "cache_write": 3.75, "output": 15.0},
    "sonnet": {"input": 3.0, "cached": 0.30, "cache_write": 3.75, "output": 15.0},
    "haiku": {"input": 0.80, "cached": 0.08, "cache_write": 1.00, "output": 4.0},
    "gpt-6.3-astra": {"input": 5.0, "cached": 0.50, "cache_write": 5.0, "output": 20.0},
    "gpt-6.2-sol": {"input": 2.0, "cached": 0.20, "cache_write": 2.0, "output": 8.0},
    "gpt-6-luna": {"input": 0.40, "cached": 0.04, "cache_write": 0.40, "output": 1.60},
    "gemini-4-carbon": {"input": 5.0, "cached": 0.50, "cache_write": 5.0, "output": 20.0},
    "gemini-4-neon": {"input": 2.50, "cached": 0.25, "cache_write": 2.50, "output": 15.0},
    "gemini-helium": {"input": 0.50, "cached": 0.05, "cache_write": 0.50, "output": 3.0},
    "gemini-4-hydrogen": {"input": 0.30, "cached": 0.03, "cache_write": 0.30, "output": 1.50},
}

RUNTIME_MATRIX: dict[str, dict[str, dict[str, dict[str, Any]]]] = {
    "agy": {
        "pro_ultra": {
            "deep": {
                "cli_model": "gemini-4-neon-high",
                "subagent_type": "self",
                "subagent_model": "Gemini Neon (High)",
                "effort": "high",
                "label": "Gemini Neon High",
            },
            "standard": {
                "cli_model": "gemini-helium-medium",
                "subagent_type": "self",
                "subagent_model": "Gemini Helium (Medium)",
                "effort": "medium",
                "label": "Gemini Helium Medium",
            },
            "light": {
                "cli_model": "gemini-helium-low",
                "subagent_type": "self",
                "subagent_model": "Gemini Helium (Low)",
                "effort": "low",
                "label": "Gemini Helium Low",
            },
        },
        "plus_free": {
            "deep": {
                "cli_model": "gemini-4-hydrogen-high",
                "subagent_type": "self",
                "subagent_model": "Gemini Hydrogen (High)",
                "effort": "high",
                "label": "Gemini Hydrogen High",
            },
            "standard": {
                "cli_model": "gemini-4-hydrogen-medium",
                "subagent_type": "self",
                "subagent_model": "Gemini Hydrogen (Medium)",
                "effort": "medium",
                "label": "Gemini Hydrogen Medium",
            },
            "light": {
                "cli_model": "gemini-4-hydrogen-low",
                "subagent_type": "self",
                "subagent_model": "Gemini Hydrogen (Low)",
                "effort": "low",
                "label": "Gemini Hydrogen Low",
            },
        },
    },
    "claude": {
        "max": {
            "deep": {
                "cli_model": "claude-opus-5-5",
                "subagent_type": "general-purpose",
                "subagent_model": "opus",
                "effort": "high",
                "label": "Claude Opus 5.5 High",
            },
            "standard": {
                "cli_model": "claude-sonnet-5-5",
                "subagent_type": "general-purpose",
                "subagent_model": "sonnet",
                "effort": "medium",
                "label": "Claude Sonnet 5.5 Medium",
            },
            "light": {
                "cli_model": "claude-sonnet-5-5",
                "subagent_type": "general-purpose",
                "subagent_model": "sonnet",
                "effort": "low",
                "label": "Claude Sonnet 5.5 Low",
            },
        },
        "pro": {
            "deep": {
                "cli_model": "claude-opus-5-5",
                "subagent_type": "general-purpose",
                "subagent_model": "opus",
                "effort": "medium",
                "label": "Claude Opus 5.5 Medium",
            },
            "standard": {
                "cli_model": "claude-sonnet-5-5",
                "subagent_type": "general-purpose",
                "subagent_model": "sonnet",
                "effort": "medium",
                "label": "Claude Sonnet 5.5 Medium",
            },
            "light": {
                "cli_model": "haiku",
                "subagent_type": "general-purpose",
                "subagent_model": "haiku",
                "effort": None,
                "label": "Claude Haiku",
            },
        },
    },
    "codex": {
        "pro": {
            "deep": {
                "cli_model": "gpt-6.3-astra",
                "subagent_type": "default",
                "subagent_model": "gpt-6.3-astra",
                "effort": "high",
                "fork_turns": "none",
                "label": "GPT-6.3 Astra High",
            },
            "standard": {
                "cli_model": "gpt-6.3-astra",
                "subagent_type": "default",
                "subagent_model": "gpt-6.3-astra",
                "effort": "medium",
                "fork_turns": "none",
                "label": "GPT-6.3 Astra Medium",
            },
            "light": {
                "cli_model": "gpt-6.2-sol",
                "subagent_type": "default",
                "subagent_model": "gpt-6.2-sol",
                "effort": "low",
                "fork_turns": "none",
                "label": "GPT-6.2 Sol Low",
            },
        },
        "plus": {
            "deep": {
                "cli_model": "gpt-6.2-sol",
                "subagent_type": "default",
                "subagent_model": "gpt-6.2-sol",
                "effort": "high",
                "fork_turns": "none",
                "label": "GPT-6.2 Sol High",
            },
            "standard": {
                "cli_model": "gpt-6.2-sol",
                "subagent_type": "default",
                "subagent_model": "gpt-6.2-sol",
                "effort": "medium",
                "fork_turns": "none",
                "label": "GPT-6.2 Sol Medium",
            },
            "light": {
                "cli_model": "gpt-6-luna",
                "subagent_type": "default",
                "subagent_model": "gpt-6-luna",
                "effort": "low",
                "fork_turns": "none",
                "label": "GPT-6 Luna Low",
            },
        },
    },
}

def portable_spec(model: str, kind: str, effort: str, label: str) -> dict[str, str]:
    return dict(cli_model=model, subagent_type=kind, subagent_model=model, effort=effort, label=label)


PORTABLE_TIER_TABLE = {
    "codex": {
        tier: dict(portable_spec("inherit", "default", effort, f"Codex Session Model ({effort.title()})"),
                   fork_turns="none")
        for tier, effort in (("deep", "high"), ("standard", "medium"), ("light", "low"))
    },
    "agy": {
        "deep": portable_spec("inherit", "self", "high", "Antigravity Session Model"),
        "standard": portable_spec("flash", "self", "medium", "Antigravity Fast Model (flash)"),
        "light": portable_spec("flash_lite", "self", "low", "Antigravity Light Model (flash_lite)"),
    },
    "claude": {
        "deep": portable_spec("opus", "general-purpose", "high", "Claude Opus"),
        "standard": portable_spec("sonnet", "general-purpose", "medium", "Claude Sonnet"),
        "light": portable_spec("haiku", "general-purpose", "low", "Claude Haiku"),
    },
}


ESCALATION_PATTERNS = re.compile(
    r"(?:非劣性|non-?inferiority|信頼区間|confidence\s+interval|早期中止|early\s+stop|early\s+terminat"
    r"|心静止|asystole|致死|fatal|登録番号|NCT\d+|矛盾|不一致|discrepanc|撤回|retract|統計監査|原表監査)",
    re.I,
)


def is_claude_runtime() -> bool:
    return bool(os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_ENTRYPOINT")
                or Path("/mnt/skills").is_dir() or Path("/mnt/user-data").is_dir())


def detect_runtime() -> str:
    if os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SANDBOX"):
        return "codex"
    if is_claude_runtime():
        return "claude"
    return "agy"


def portable_config_dirs() -> list[Path]:
    dirs = [Path(os.environ.get("HOME") or Path.home()) / ".config/pro-research"]
    if local := os.environ.get("LOCALAPPDATA"):
        dirs.insert(0 if os.name == "nt" else 1, Path(local) / "pro-research")
    return dirs


def candidate_model_paths(explicit: str | None = None) -> list[Path]:
    paths: list[Path] = []
    for raw in (explicit, os.environ.get("PRO_RESEARCH_MODELS_FILE")):
        if raw:
            paths.append(Path(raw).expanduser())
    paths.extend(root / "models.json" for root in portable_config_dirs())
    seen: set[str] = set()
    unique: list[Path] = []
    for p in paths:
        key = str(p)
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def load_shared_settings(explicit: str | None = None) -> tuple[dict[str, Any], str]:
    merged = json.loads(json.dumps(DEFAULT_SETTINGS))
    merged["_configured_plans"] = []
    source = "builtin-default"
    for path in candidate_model_paths(explicit):
        try:
            if not path.is_file() or path.is_symlink():
                continue
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        if isinstance(raw.get("plans"), dict):
            for k in ("codex", "claude", "gemini"):
                if raw["plans"].get(k) in ("pro", "plus", "max", "pro_ultra", "plus_free"):
                    merged["plans"][k] = raw["plans"][k]
                    merged["_configured_plans"].append(k)
        if isinstance(raw.get("conserveQuota"), (bool, dict)):
            merged["conserveQuota"] = raw["conserveQuota"]
        if raw.get("defaultProvider") in ("codex", "claude", "gemini"):
            merged["defaultProvider"] = raw["defaultProvider"]
        if isinstance(raw.get("research"), dict):
            for k in ("defaultMode", "reviewTier", "escalateDisconfirmingTrack", "geminiWeeklyFloor"):
                if k in raw["research"]:
                    merged["research"][k] = raw["research"][k]
        home_str = str(Path.home())
        source = str(path).replace(home_str, "~", 1)
        break
    return merged, source


def runtime_to_provider(runtime: str) -> str:
    return {"agy": "gemini", "claude": "claude", "codex": "codex"}[runtime]


def is_conserving(settings: dict[str, Any], provider: str) -> bool:
    flag = settings.get("conserveQuota", False)
    if isinstance(flag, bool):
        return flag
    if isinstance(flag, dict):
        return bool(flag.get(provider, False))
    return False


def effective_plan(settings: dict[str, Any], runtime: str) -> str:
    provider = runtime_to_provider(runtime)
    plan_options = {"gemini": ("pro_ultra", "plus_free"), "claude": ("max", "pro"), "codex": ("pro", "plus")}[provider]
    configured = settings.get("plans", {}).get(provider, plan_options[0])
    if configured not in plan_options:
        configured = plan_options[0]
    return plan_options[1] if is_conserving(settings, provider) else configured


def custom_spec(runtime: str, model_slug: str, effort: str | None) -> dict[str, Any]:
    clean = model_slug.strip()
    eff = effort.strip() if effort else None
    if runtime == "claude":
        sub = "opus" if "opus" in clean else "sonnet" if "sonnet" in clean else "haiku" if "haiku" in clean else clean
        cli = "claude-opus-5-5" if clean == "opus" else "claude-sonnet-5-5" if clean == "sonnet" else clean
        return {
            "cli_model": cli,
            "subagent_type": "general-purpose",
            "subagent_model": sub,
            "effort": eff,
            "label": f"{cli} {eff or ''}".strip(),
        }
    if runtime == "codex":
        return {
            "cli_model": clean,
            "subagent_type": "default",
            "subagent_model": clean,
            "effort": eff or "high",
            "fork_turns": "none",
            "label": f"{clean} {eff or 'high'}",
        }
    agy_display_map = {
        "gemini-4-neon-high": ("Gemini Neon (High)", "high"),
        "gemini-4-neon-xhigh": ("Gemini Neon (XHigh)", "xhigh"),
        "gemini-4-neon-medium": ("Gemini Neon (Medium)", "medium"),
        "gemini-4-neon-low": ("Gemini Neon (Low)", "low"),
        "gemini-helium-high": ("Gemini Helium (High)", "high"),
        "gemini-helium-medium": ("Gemini Helium (Medium)", "medium"),
        "gemini-helium-low": ("Gemini Helium (Low)", "low"),
        "gemini-4-hydrogen-high": ("Gemini Hydrogen (High)", "high"),
        "gemini-4-hydrogen-medium": ("Gemini Hydrogen (Medium)", "medium"),
        "gemini-4-hydrogen-low": ("Gemini Hydrogen (Low)", "low"),
    }
    reverse_agy = {v[0]: (k, v[1]) for k, v in agy_display_map.items()}
    if clean in agy_display_map:
        disp, default_eff = agy_display_map[clean]
        return {"cli_model": clean, "subagent_type": "self", "subagent_model": disp, "effort": eff or default_eff, "label": disp}
    if clean in reverse_agy:
        cli_m, default_eff = reverse_agy[clean]
        return {"cli_model": cli_m, "subagent_type": "self", "subagent_model": clean, "effort": eff or default_eff, "label": clean}
    return {"cli_model": clean, "subagent_type": "self", "subagent_model": clean, "effort": eff, "label": f"{clean} {eff or ''}".strip()}


def parse_tracks_from_authority_map(path: Path | None, explicit_tracks: list[str]) -> list[dict[str, str]]:
    tracks: list[dict[str, str]] = []
    for item in explicit_tracks:
        parts = item.split(":", 2)
        if len(parts) == 3:
            tracks.append({"id": parts[0].strip(), "kind": parts[1].strip(), "summary": parts[2].strip()})
        elif len(parts) == 2:
            tracks.append({"id": parts[0].strip(), "kind": "literature", "summary": parts[1].strip()})
        else:
            tracks.append({"id": f"track_{len(tracks) + 1}", "kind": "literature", "summary": item.strip()})
    if tracks:
        return tracks
    if path and path.is_file():
        text = path.read_text(encoding="utf-8", errors="ignore")
        blocks = re.findall(r"-\s*(?:id|track|row|axis)\s*:\s*([^\n]+)(?:\n(?:[ \t]+[^\n]+))*", text)
        if blocks:
            for idx, line in enumerate(re.finditer(r"-\s*(?:id|track|row|axis)\s*:\s*([^\n]+)((?:\n[ \t]+[^\n]+)*)", text), 1):
                tid = line.group(1).strip().strip("'\"")
                body = line.group(2)
                kind = "disconfirming" if re.search(r"反証|反対|害|有害|回収|早期中止|非劣性|safety|harm|rival|counter", tid + body, re.I) else "literature"
                if re.search(r"PMDA|電子添文|厚労省|公的|償還|支払基金|regulatory|label", tid + body, re.I):
                    kind = "regulatory"
                summary_match = re.search(r"(?:question|condition|target|summary|title|論点|条件)\s*:\s*([^\n]+)", body)
                summary = summary_match.group(1).strip().strip("'\"") if summary_match else tid
                tracks.append({"id": f"stage2a_{idx}_{tid[:24]}", "kind": kind, "summary": summary})
    if not tracks:
        tracks = [
            {"id": "stage2a_track1_primary", "kind": "literature", "summary": "主要比較試験・系統的レビューと2段階引用遡及および原文保存"},
            {"id": "stage2a_track2_domestic", "kind": "regulatory", "summary": "国内電子添文・公的指針・適応外および償還条件の原文保存"},
            {"id": "stage2a_track3_disconfirming", "kind": "disconfirming", "summary": "反対結果・早期中止理由・非劣性信頼区間・登録番号不一致と重篤有害事象の原表監査"},
        ]
    return tracks


def estimate_track_tier(track: dict[str, str], escalate_disconfirming: bool) -> tuple[str, int, str]:
    kind = track.get("kind", "literature").lower()
    summary = track.get("summary", "")
    signals = len(ESCALATION_PATTERNS.findall(summary))
    is_disconfirming = kind in ("disconfirming", "counter", "safety_audit", "statistical_audit") or bool(
        re.search(r"反証|反対|害|安全|統計|不一致|監査", kind + " " + summary)
    )
    score = (2 if is_disconfirming else 1) + min(2, signals)
    if escalate_disconfirming and score >= 3:
        return (
            "deep",
            score,
            "非劣性区間・早期中止・原表の有害事象条件や登録値不一致の突き合わせを含む高難度監査のため上位階層へ自動昇格",
        )
    if kind == "regulatory":
        return ("standard", score, "公的電子添文・指針PDFの取得と禁忌・用法用量の逐語ledger行登録が中心のため中位階層が最適")
    if is_disconfirming:
        return ("standard", score, "否定試験と安全性通知の網羅収集および逐語行登録が中心のため中位階層とし、数値矛盾検出時のみ上位階層で再判定")
    return ("standard", score, "書誌検索・2段階引用追跡・原文保存と逐語ledger行登録に専念し要約を行わないため中位階層が最適")


def build_routing_plan(
    runtime: str,
    mode: str,
    settings: dict[str, Any],
    settings_source: str,
    tracks: list[dict[str, str]],
    lead_override: tuple[str | None, str | None] = (None, None),
    worker_override: tuple[str | None, str | None] = (None, None),
    review_override: tuple[str | None, str | None] = (None, None),
) -> dict[str, Any]:
    research_cfg = settings.get("research", DEFAULT_SETTINGS["research"])
    resolved_mode = research_cfg.get("defaultMode", "tiered") if mode == "auto" else mode
    provider = runtime_to_provider(runtime)
    configured = settings.get("_configured_plans", settings.get("plans", {}))
    if settings_source == "builtin-default" or (provider not in configured and not is_conserving(settings, provider)):
        plan_tier = "portable"
        tier_table = PORTABLE_TIER_TABLE[runtime]
    else:
        plan_tier = effective_plan(settings, runtime)
        tier_table = RUNTIME_MATRIX[runtime][plan_tier]

    lead_spec = (
        custom_spec(runtime, lead_override[0], lead_override[1])
        if lead_override[0]
        else dict(tier_table["deep"], **({"effort": lead_override[1], "label": f"{tier_table['deep']['cli_model']} {lead_override[1]}"} if lead_override[1] else {}))
    )
    worker_spec = (
        custom_spec(runtime, worker_override[0], worker_override[1])
        if worker_override[0]
        else dict(
            tier_table["standard"],
            **({"effort": worker_override[1], "label": f"{tier_table['standard']['cli_model']} {worker_override[1]}"} if worker_override[1] else {}),
        )
    )
    review_tier_name = research_cfg.get("reviewTier", "deep")
    base_review = tier_table["deep"] if review_tier_name == "deep" else worker_spec
    review_spec = (
        custom_spec(runtime, review_override[0], review_override[1])
        if review_override[0]
        else (lead_spec if review_tier_name == "deep" and not review_override[1] else dict(base_review, **({"effort": review_override[1]} if review_override[1] else {})))
    )

    def assign(estimated_tier: str, is_review: bool = False) -> dict[str, Any]:
        if estimated_tier == "none":
            return {"cli_model": "python-stdlib", "subagent_type": "none", "subagent_model": "none", "effort": None, "label": "Python機械検査のみ"}
        if resolved_mode == "uniform":
            return lead_spec
        if is_review:
            return review_spec
        return lead_spec if estimated_tier == "deep" else worker_spec

    escalate = bool(research_cfg.get("escalateDisconfirmingTrack", True))
    stages: list[dict[str, Any]] = [
        {
            "id": "stage0_1_design",
            "stage": "段階0〜1A",
            "title": "問いの分解とauthority-map作成",
            "estimated_tier": "deep",
            "complexity_score": 4,
            "reason": "検索前に分野の意思決定軸・期待一次資料・反証軸の地図を設計する工程が調査品質の上限を決めるため",
            "worker_contract": "lead_direct",
            "assigned": assign("deep"),
        },
        {
            "id": "stage1_personal_search",
            "stage": "段階1B",
            "title": "指定された資料の検索と候補抽出",
            "estimated_tier": "standard",
            "complexity_score": 1,
            "reason": "personal_search.pyとMCP検索からの原文抜き出しは定型手順で完結するため",
            "worker_contract": "verbatim_sources_and_ledger_only",
            "assigned": assign("standard"),
        },
    ]

    for tr in tracks:
        est_tier, score, reason = estimate_track_tier(tr, escalate)
        stages.append(
            {
                "id": tr["id"],
                "stage": "段階2A",
                "title": tr["summary"],
                "track_kind": tr.get("kind", "literature"),
                "estimated_tier": est_tier,
                "complexity_score": score,
                "reason": reason,
                "worker_contract": "verbatim_sources_and_ledger_only",
                "assigned": assign(est_tier),
            }
        )

    stages.extend(
        [
            {
                "id": "stage2b_3_synthesis",
                "stage": "段階2B〜3前半",
                "title": "契約資料質問設計・claims-table統合・report.md執筆",
                "estimated_tier": "deep",
                "complexity_score": 4,
                "reason": "保存原文と逐語ledgerを突き合わせて効果量・安全性・国内制度を統合判断する中核工程のため",
                "worker_contract": "lead_direct",
                "assigned": assign("deep"),
            },
            {
                "id": "stage3_independent_review",
                "stage": "段階3後半",
                "title": "親履歴を渡さない独立Blockerレビュー",
                "estimated_tier": review_tier_name,
                "complexity_score": 4,
                "reason": "否定の逆転・統計区間超過・国内適応上限の見落としを最終関門で止めるため",
                "worker_contract": "zero_history_adversarial_review",
                "assigned": assign(review_tier_name, is_review=True),
            },
            {
                "id": "stage3_deterministic_verify",
                "stage": "段階3末尾",
                "title": "ledger行照合・PubMed実在照合・report_lint文面検査",
                "estimated_tier": "none",
                "complexity_score": 0,
                "reason": "Python標準ライブラリのみで決定論的に全件検査できトークン消費が0のため",
                "worker_contract": "deterministic_python",
                "assigned": assign("none"),
            },
        ]
    )

    dispatch_guide = {
        "agy": ("invoke_subagentでは必ず組込のTypeName='self'または読取専用の'research'を使い、4倍消費のカスタム型は使わない。"
                "Model欄にsubagent_modelの文字列を渡す。subagent_modelが'inherit'のときはModel欄を省略または'inherit'にする。"),
        "claude": ("会話内のAgent道具ではmodel欄に短縮系統名である'opus'または'sonnet'を渡し、CLI直接起動では--modelにcli_modelと--effortを渡す。"
                   "claude.aiなどでAgentツールがない場合は、各担当の検索上限を守り、分担表の論点を順に調べる。"),
        "codex": ("spawn_agentではmodelにsubagent_model、reasoning_effortにeffort、fork_turnsに'none'を渡す。"
                  "subagent_modelが'inherit'のときはspawn_agentのmodel引数を省略して現在の会話モデルを継承し、"
                  "reasoning_effortとfork_turns='none'だけを渡す。"),
    }[runtime]

    return {
        "schema_version": 1,
        "runtime": runtime,
        "provider": provider,
        "plan_tier": plan_tier,
        "requested_mode": mode,
        "resolved_mode": resolved_mode,
        "settings_source": settings_source,
        "gemini_weekly_floor": float(research_cfg.get("geminiWeeklyFloor", 0.20)),
        "lead": lead_spec,
        "worker": worker_spec,
        "reviewer": review_spec,
        "dispatch_guide": dispatch_guide,
        "worker_golden_rule": "収集ワーカーは自分の言葉で結論を要約して返さず、必ずsources/への原文保存とledger.py add-factによる行番号つき逐語登録および数値不一致シグナルだけを返す。",
        "stages": stages,
    }


def render_routing_markdown(plan: dict[str, Any]) -> str:
    mode_ja = {
        "tiered": "能力別分担モード",
        "uniform": "全工程同一モデルモード",
        "manual": "個別指定モード",
    }.get(plan["resolved_mode"], plan["resolved_mode"])
    lines = [
        "# 調査工程別の必要能力推定とモデル割り振り表",
        "",
        f"- 実行環境：{plan['runtime']}",
        f"- 参照設定：{plan['settings_source']}",
        f"- 選択方式：{mode_ja}",
        f"- 主担当モデル：{plan['lead']['label']}",
        f"- 収集分担モデル：{plan['lead']['label'] if plan['resolved_mode'] == 'uniform' else plan['worker']['label']}",
        f"- 独立レビュー担当：{plan['reviewer']['label']}",
        f"- 呼び出し規約：{plan['dispatch_guide']}",
        f"- 分担品質規則：{plan['worker_golden_rule']}",
        "",
        "| 工程 | 内容 | 推定必要能力 | 割当モデルと強度 | 選定理由 |",
        "|---|---|---|---|---|",
    ]
    tier_ja = {"deep": "上位判断・deep", "standard": "中位収集・standard", "light": "軽量定型・light", "none": "AI不使用"}
    for st in plan["stages"]:
        t_label = tier_ja.get(st["estimated_tier"], st["estimated_tier"])
        lines.append(f"| {st['stage']} | {st['title']} | {t_label} | {st['assigned']['label']} | {st['reason']} |")
    lines.append("")
    return "\n".join(lines)


def parse_agy_usage_json(raw_text: str) -> dict[str, Any]:
    data = json.loads(raw_text)
    out: dict[str, Any] = {}
    for g in data.get("command", {}).get("data", {}).get("groups", []) or []:
        for b in g.get("buckets", []) or []:
            bid = b.get("id")
            if bid in ("gemini-weekly", "gemini-5h", "3p-weekly", "3p-5h"):
                out[bid] = {
                    "remaining_fraction": float(b["remaining_fraction"]) if isinstance(b.get("remaining_fraction"), (int, float)) else None,
                    "reset_time": b.get("reset_time") or b.get("resetTime"),
                }
    return out


def normalize_rate_key(model_name: str) -> str:
    low = (model_name or "").lower()
    for key in REFERENCE_RATES_PER_MTOK:
        if low == key or low.startswith(key):
            return key
    if "opus" in low:
        return "claude-opus-5-5"
    if "sonnet" in low:
        return "claude-sonnet-5-5"
    if "haiku" in low:
        return "haiku"
    if "astra" in low:
        return "gpt-6.3-astra"
    if "sol" in low:
        return "gpt-6.2-sol"
    if "neon" in low:
        return "gemini-4-neon"
    if "helium" in low:
        return "gemini-helium"
    if "hydrogen" in low:
        return "gemini-4-hydrogen"
    if "carbon" in low:
        return "gemini-4-carbon"
    return "gpt-6.3-astra"


def estimate_usd(model_name: str, uncached_in: int, cached_in: int, cache_write: int, out_tok: int) -> float:
    rates = REFERENCE_RATES_PER_MTOK[normalize_rate_key(model_name)]
    return (
        uncached_in * rates["input"]
        + cached_in * rates["cached"]
        + cache_write * rates["cache_write"]
        + out_tok * rates["output"]
    ) / 1_000_000.0


def add_bucket(buckets: dict[str, dict[str, Any]], key: str) -> dict[str, Any]:
    if key not in buckets:
        buckets[key] = {
            "turns": 0,
            "uncached_input_tokens": 0,
            "cached_input_tokens": 0,
            "cache_write_tokens": 0,
            "output_tokens": 0,
            "reasoning_output_tokens": 0,
            "total_tokens": 0,
            "native_cost_usd": None,
        }
    return buckets[key]


def parse_claude_stream(paths: list[Path]) -> dict[str, Any]:
    buckets: dict[str, dict[str, Any]] = {}
    subagent_models: list[str] = []
    total_native_usd = 0.0
    has_native_usd = False
    duration_ms = 0
    for p in paths:
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "assistant":
                msg = ev.get("message") or {}
                for block in msg.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in ("Agent", "Task"):
                        inp = block.get("input") or {}
                        subagent_models.append(str(inp.get("model") or "inherit"))
            if ev.get("type") == "result":
                if isinstance(ev.get("duration_ms"), (int, float)):
                    duration_ms += int(ev["duration_ms"])
                if isinstance(ev.get("total_cost_usd"), (int, float)):
                    total_native_usd += float(ev["total_cost_usd"])
                    has_native_usd = True
                model_usage = ev.get("modelUsage")
                if isinstance(model_usage, dict) and model_usage:
                    for m_name, usage in model_usage.items():
                        if not isinstance(usage, dict):
                            continue
                        b = add_bucket(buckets, m_name)
                        b["turns"] += 1
                        uncached = int(usage.get("inputTokens") or 0)
                        cached = int(usage.get("cacheReadInputTokens") or 0)
                        cwrite = int(usage.get("cacheCreationInputTokens") or 0)
                        out_t = int(usage.get("outputTokens") or 0)
                        think_t = int(usage.get("thinkingTokens") or 0)
                        b["uncached_input_tokens"] += uncached
                        b["cached_input_tokens"] += cached
                        b["cache_write_tokens"] += cwrite
                        b["output_tokens"] += out_t
                        b["reasoning_output_tokens"] += think_t
                        b["total_tokens"] += uncached + cached + cwrite + out_t
                        if isinstance(usage.get("costUSD"), (int, float)):
                            b["native_cost_usd"] = (b["native_cost_usd"] or 0.0) + float(usage["costUSD"])
                elif isinstance(ev.get("usage"), dict):
                    u = ev["usage"]
                    b = add_bucket(buckets, str(ev.get("model") or "claude"))
                    b["turns"] += 1
                    uncached = int(u.get("input_tokens") or 0)
                    cached = int(u.get("cache_read_input_tokens") or 0)
                    cwrite = int(u.get("cache_creation_input_tokens") or 0)
                    out_t = int(u.get("output_tokens") or 0)
                    b["uncached_input_tokens"] += uncached
                    b["cached_input_tokens"] += cached
                    b["cache_write_tokens"] += cwrite
                    b["output_tokens"] += out_t
                    b["total_tokens"] += uncached + cached + cwrite + out_t
    return {
        "buckets": buckets,
        "subagent_dispatches": subagent_models,
        "native_total_cost_usd": round(total_native_usd, 4) if has_native_usd else None,
        "duration_seconds": round(duration_ms / 1000.0, 1) if duration_ms else None,
    }


def parse_codex_rollouts(paths: list[Path], sessions_dir: Path | None = None) -> dict[str, Any]:
    rollout_files: list[Path] = []
    thread_ids: set[str] = set()
    buckets: dict[str, dict[str, Any]] = {}
    subagent_dispatches: list[str] = []

    for p in paths:
        if p.is_file():
            rollout_files.append(p)
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines()[:40]:
                if not line.strip().startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("type") == "thread.started" and ev.get("thread_id"):
                    thread_ids.add(str(ev["thread_id"]))
                if ev.get("type") == "session_meta":
                    pl = ev.get("payload") or {}
                    for k in ("id", "session_id"):
                        if pl.get(k):
                            thread_ids.add(str(pl[k]))

    if sessions_dir and sessions_dir.is_dir() and thread_ids:
        all_candidates = sorted(sessions_dir.rglob("*.jsonl"))
        added = True
        while added:
            added = False
            for candidate in all_candidates:
                if candidate in rollout_files:
                    continue
                try:
                    first_line = candidate.open(encoding="utf-8", errors="ignore").readline()
                    meta = json.loads(first_line) if first_line.strip().startswith("{") else {}
                except (OSError, ValueError):
                    continue
                pl = meta.get("payload") or {}
                cid = str(pl.get("id") or "")
                sid = str(pl.get("session_id") or "")
                src = pl.get("source")
                parent_tid = ""
                if isinstance(src, dict):
                    sub = src.get("subagent") or {}
                    if isinstance(sub, dict):
                        ts = sub.get("thread_spawn") or {}
                        if isinstance(ts, dict):
                            parent_tid = str(ts.get("parent_thread_id") or "")
                if cid in thread_ids or sid in thread_ids or (parent_tid and parent_tid in thread_ids):
                    rollout_files.append(candidate)
                    if cid and cid not in thread_ids:
                        thread_ids.add(cid)
                    added = True

    seen_files: set[str] = set()
    for rf in rollout_files:
        rkey = str(rf.resolve())
        if rkey in seen_files:
            continue
        seen_files.add(rkey)
        lines = rf.read_text(encoding="utf-8", errors="ignore").splitlines()
        is_rollout = any('"session_meta"' in ln or '"turn_context"' in ln for ln in lines[:30])
        if is_rollout:
            current_model = "gpt-6.3-astra"
            current_effort = "unknown"
            last_total: dict[str, int] | None = None
            turns = 0
            for ln in lines:
                if not ln.strip().startswith("{"):
                    continue
                try:
                    ev = json.loads(ln)
                except ValueError:
                    continue
                t = ev.get("type")
                pl = ev.get("payload") or {}
                if t == "turn_context":
                    turns += 1
                    current_model = str(pl.get("model") or current_model)
                    current_effort = str(pl.get("effort") or pl.get("reasoning_effort") or current_effort)
                elif t == "response_item" and pl.get("type") == "function_call":
                    fname = str(pl.get("name") or "")
                    if "spawn_agent" in fname:
                        try:
                            fargs = json.loads(pl.get("arguments") or "{}")
                        except ValueError:
                            fargs = {}
                        subagent_dispatches.append(
                            f"{fargs.get('model') or current_model}@{fargs.get('reasoning_effort') or 'inherit'}"
                        )
                elif t == "event_msg" and pl.get("type") == "token_count":
                    tot = (pl.get("info") or {}).get("total_token_usage")
                    if isinstance(tot, dict):
                        last_total = tot
            if last_total:
                key = f"{current_model}@{current_effort}"
                b = add_bucket(buckets, key)
                b["turns"] += max(1, turns)
                total_in = int(last_total.get("input_tokens") or 0)
                cached = int(last_total.get("cached_input_tokens") or 0)
                uncached = max(0, total_in - cached)
                cwrite = int(last_total.get("cache_write_input_tokens") or 0)
                out_t = int(last_total.get("output_tokens") or 0)
                reas_t = int(last_total.get("reasoning_output_tokens") or 0)
                b["uncached_input_tokens"] += uncached
                b["cached_input_tokens"] += cached
                b["cache_write_tokens"] += cwrite
                b["output_tokens"] += out_t
                b["reasoning_output_tokens"] += reas_t
                b["total_tokens"] += total_in + out_t
        elif not thread_ids or not sessions_dir:
            # Fallback: parse `codex exec --json` stdout events directly when rollouts are not available.
            for ln in lines:
                if not ln.strip().startswith("{"):
                    continue
                try:
                    ev = json.loads(ln)
                except ValueError:
                    continue
                if ev.get("type") == "item.completed":
                    item = ev.get("item") or {}
                    if "spawn_agent" in str(item.get("name") or item.get("tool") or ""):
                        subagent_dispatches.append("spawn_agent")
                if ev.get("type") == "turn.completed" and isinstance(ev.get("usage"), dict):
                    u = ev["usage"]
                    b = add_bucket(buckets, "codex-stdout")
                    b["turns"] += 1
                    total_in = int(u.get("input_tokens") or 0)
                    cached = int(u.get("cached_input_tokens") or 0)
                    uncached = max(0, total_in - cached)
                    out_t = int(u.get("output_tokens") or 0)
                    b["uncached_input_tokens"] += uncached
                    b["cached_input_tokens"] += cached
                    b["output_tokens"] += out_t
                    b["total_tokens"] += total_in + out_t

    return {
        "buckets": buckets,
        "subagent_dispatches": subagent_dispatches,
        "rollout_files_counted": len(seen_files),
        "native_total_cost_usd": None,
        "duration_seconds": None,
    }


def parse_agy_transcripts(paths: list[Path], brain_root: Path | None = None) -> dict[str, Any]:
    queue = [p for p in paths if p.is_file()]
    visited: set[str] = set()
    buckets: dict[str, dict[str, Any]] = {}
    subagent_dispatches: list[str] = []
    timestamps: list[str] = []

    while queue:
        cur = queue.pop(0)
        ckey = str(cur.resolve())
        if ckey in visited:
            continue
        visited.add(ckey)
        for ln in cur.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not ln.strip().startswith("{"):
                continue
            try:
                ev = json.loads(ln)
            except ValueError:
                continue
            created = str(ev.get("created_at") or "")
            if created:
                timestamps.append(created)
            if "model" in ev and any(k in ev for k in ("input_tokens", "output_tokens", "cache_read_tokens")):
                m_name = str(ev.get("model") or "gemini")
                b = add_bucket(buckets, m_name)
                b["turns"] += 1
                uncached = int(ev.get("input_tokens") or 0)
                cached = int(ev.get("cache_read_tokens") or 0)
                out_t = int(ev.get("output_tokens") or 0)
                b["uncached_input_tokens"] += uncached
                b["cached_input_tokens"] += cached
                b["output_tokens"] += out_t
                b["total_tokens"] += uncached + cached + out_t
            for tc in ev.get("tool_calls") or []:
                if isinstance(tc, dict) and tc.get("name") == "invoke_subagent":
                    args = tc.get("args") or tc.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except ValueError:
                            args = {}
                    subagent_dispatches.append(str(args.get("Model") or "inherit").strip('"'))
            content_str = str(ev.get("content") or "")
            for uri_path in re.findall(r"file://(/[^\s\"'\\]+/transcript\.jsonl)", content_str + "\n" + ln):
                child_from_uri = Path(uri_path)
                if child_from_uri.is_file() and str(child_from_uri.resolve()) not in visited:
                    queue.append(child_from_uri)
            for cid in re.findall(
                r"conversationId[\\'\"\s:=]+([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
                content_str + "\n" + ln,
            ):
                roots = [brain_root] if brain_root else [cur.parent.parent.parent]
                for rt in roots:
                    if rt:
                        child_tx = rt / cid / ".system_generated/logs/transcript.jsonl"
                        if child_tx.is_file() and str(child_tx.resolve()) not in visited:
                            queue.append(child_tx)

    return {
        "buckets": buckets,
        "subagent_dispatches": subagent_dispatches,
        "transcripts_counted": len(visited),
        "visited_paths": visited,
        "min_created_at": min(timestamps) if timestamps else None,
        "max_created_at": max(timestamps) if timestamps else None,
        "native_total_cost_usd": None,
        "duration_seconds": None,
    }


def estimate_concurrent_agy_usd(
    visited_paths: set[str],
    min_ts: str | None,
    max_ts: str | None,
    agy_brain_root: Path | None,
) -> tuple[float, int]:
    if not min_ts or not max_ts:
        return 0.0, 0
    roots: list[Path] = []
    if agy_brain_root and agy_brain_root.is_dir():
        roots.append(agy_brain_root)
        sibling_app = agy_brain_root.parent.parent / "antigravity/brain"
        sibling_cli = agy_brain_root.parent.parent / "antigravity-cli/brain"
        for sib in (sibling_app, sibling_cli):
            if sib.is_dir() and sib.resolve() != agy_brain_root.resolve():
                roots.append(sib)
    else:
        for default_sub in (".gemini/antigravity/brain", ".gemini/antigravity-cli/brain"):
            cand = Path.home() / default_sub
            if cand.is_dir():
                roots.append(cand)

    other_usd = 0.0
    other_turns = 0
    date_prefix = min_ts[:13]
    end_prefix = max_ts[:13]
    for rt in roots:
        for tx in rt.glob("*/.system_generated/logs/transcript.jsonl"):
            try:
                if str(tx.resolve()) in visited_paths:
                    continue
                for ln in tx.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if date_prefix not in ln and end_prefix not in ln and min_ts[:10] not in ln:
                        continue
                    if not ln.strip().startswith("{"):
                        continue
                    ev = json.loads(ln)
                    ts = str(ev.get("created_at") or "")
                    if min_ts <= ts <= max_ts and "model" in ev and any(
                        k in ev for k in ("input_tokens", "output_tokens", "cache_read_tokens")
                    ):
                        other_turns += 1
                        other_usd += estimate_usd(
                            str(ev.get("model") or "gemini"),
                            int(ev.get("input_tokens") or 0),
                            int(ev.get("cache_read_tokens") or 0),
                            0,
                            int(ev.get("output_tokens") or 0),
                        )
            except (OSError, ValueError):
                continue
    return round(other_usd, 4), other_turns


def classify_bucket_role(
    runtime: str,
    bucket_key: str,
    plan: dict[str, Any] | None,
    subagent_dispatches: list[str],
) -> str:
    low = bucket_key.lower()
    if runtime == "claude":
        dispatched_low = {d.lower() for d in subagent_dispatches}
        w_sub = str((plan or {}).get("worker", {}).get("subagent_model") or "").lower()
        if "fable" in low:
            return "auxiliary"
        if "haiku" in low and "haiku" not in dispatched_low and w_sub != "haiku":
            return "auxiliary"
    if plan:
        w_cli = str(plan.get("worker", {}).get("cli_model") or "").lower()
        w_eff = str(plan.get("worker", {}).get("effort") or "").lower()
        l_cli = str(plan.get("lead", {}).get("cli_model") or "").lower()
        l_eff = str(plan.get("lead", {}).get("effort") or "").lower()
        if w_cli and w_cli != l_cli and w_cli in low:
            return "worker"
        if w_cli == l_cli and w_eff and w_eff != l_eff and f"@{w_eff}" in low:
            return "worker"
    if runtime == "agy":
        return "worker" if ("helium" in low or "hydrogen" in low or "flash" in low) else "lead"
    if runtime == "claude":
        return "worker" if ("sonnet" in low or "haiku" in low) else "lead"
    return "worker" if ("@medium" in low or "@low" in low or "sol" in low or "luna" in low) else "lead"


def audit_usage(
    work_dir: Path,
    runtime: str,
    log_paths: list[Path],
    codex_sessions_dir: Path | None = None,
    agy_brain_root: Path | None = None,
    agy_before: Path | None = None,
    agy_after: Path | None = None,
    wall_seconds: float | None = None,
) -> dict[str, Any]:
    plan_file = work_dir / "routing-plan.json"
    plan = json.loads(plan_file.read_text(encoding="utf-8")) if plan_file.is_file() else None

    if runtime == "claude":
        parsed = parse_claude_stream(log_paths)
    elif runtime == "codex":
        parsed = parse_codex_rollouts(log_paths, codex_sessions_dir)
    else:
        parsed = parse_agy_transcripts(log_paths, agy_brain_root)

    buckets = parsed["buckets"]
    total_tokens = 0
    worker_tokens = 0
    lead_tokens = 0
    auxiliary_tokens = 0
    total_est_usd = 0.0
    model_rows: dict[str, Any] = {}

    for m_key, b in buckets.items():
        usd = (
            float(b["native_cost_usd"])
            if isinstance(b.get("native_cost_usd"), (int, float))
            else estimate_usd(
                m_key.split("@")[0],
                b["uncached_input_tokens"],
                b["cached_input_tokens"],
                b["cache_write_tokens"],
                b["output_tokens"],
            )
        )
        role_tier = classify_bucket_role(runtime, m_key, plan, parsed["subagent_dispatches"])
        total_tokens += b["total_tokens"]
        if role_tier == "worker":
            worker_tokens += b["total_tokens"]
        elif role_tier == "auxiliary":
            auxiliary_tokens += b["total_tokens"]
        else:
            lead_tokens += b["total_tokens"]
        total_est_usd += usd
        model_rows[m_key] = {
            **b,
            "role_tier": role_tier,
            "api_equivalent_usd": round(usd, 4),
        }

    api_usd = parsed["native_total_cost_usd"] if parsed["native_total_cost_usd"] is not None else round(total_est_usd, 4)

    agy_quota_delta: dict[str, Any] | None = None
    if agy_before and agy_after and agy_before.is_file() and agy_after.is_file():
        b_map = parse_agy_usage_json(agy_before.read_text(encoding="utf-8"))
        a_map = parse_agy_usage_json(agy_after.read_text(encoding="utf-8"))
        bw = (b_map.get("gemini-weekly") or {}).get("remaining_fraction")
        aw = (a_map.get("gemini-weekly") or {}).get("remaining_fraction")
        b5 = (b_map.get("gemini-5h") or {}).get("remaining_fraction")
        a5 = (a_map.get("gemini-5h") or {}).get("remaining_fraction")
        raw_weekly = round((bw - aw) * 100, 3) if (bw is not None and aw is not None) else None
        other_usd, other_turns = (
            estimate_concurrent_agy_usd(
                parsed.get("visited_paths", set()),
                parsed.get("min_created_at"),
                parsed.get("max_created_at"),
                agy_brain_root,
            )
            if runtime == "agy"
            else (0.0, 0)
        )
        denom_usd = api_usd + other_usd
        target_share = (api_usd / denom_usd) if denom_usd > 0 else 1.0
        isolated_weekly = round(raw_weekly * target_share, 3) if (raw_weekly is not None and raw_weekly >= 0) else raw_weekly
        agy_quota_delta = {
            "weekly_remaining_before_pct": round(bw * 100, 3) if bw is not None else None,
            "weekly_remaining_after_pct": round(aw * 100, 3) if aw is not None else None,
            "weekly_points_used": raw_weekly,
            "five_hour_points_used": round((b5 - a5) * 100, 3) if (b5 is not None and a5 is not None) else None,
            "concurrent_other_turns": other_turns,
            "concurrent_other_api_equivalent_usd": other_usd,
            "target_share_of_window_pct": round(target_share * 100.0, 1),
            "isolated_target_weekly_points_est": isolated_weekly,
        }

    resolved_mode = plan["resolved_mode"] if plan else "unknown"
    compliant = True
    compliance_note = "計画ファイルなしのため使用量集計のみ実施"
    if plan:
        if any(plan.get(role, {}).get("subagent_model") == "inherit" for role in ("lead", "worker", "reviewer")):
            compliant = total_tokens > 0
            compliance_note = ("モデル継承を許可した計画で実使用量を確認" if compliant
                               else "モデル継承を許可した計画ですが実使用量の記録がありません")
        elif resolved_mode == "uniform":
            compliant = worker_tokens == 0
            compliance_note = "全トークンが上位モデルで実行されたことを確認" if compliant else "同一モデル指定にもかかわらず中位モデルが混在"
        elif resolved_mode == "tiered":
            compliant = worker_tokens > 0 or len(parsed["subagent_dispatches"]) > 0
            compliance_note = "収集分担モデルへの実委任をログで確認" if compliant else "分担モードにもかかわらず中位モデルの稼働記録が0件"
        else:
            compliance_note = "個別指定モードのログを集計"

    actual = {
        "schema_version": 1,
        "runtime": runtime,
        "resolved_mode": resolved_mode,
        "compliant": compliant,
        "compliance_note": compliance_note,
        "wall_seconds": round(wall_seconds, 1) if wall_seconds is not None else parsed.get("duration_seconds"),
        "subagent_dispatches": parsed["subagent_dispatches"],
        "models": model_rows,
        "totals": {
            "total_tokens": total_tokens,
            "lead_tokens": lead_tokens,
            "worker_tokens": worker_tokens,
            "auxiliary_tokens": auxiliary_tokens,
            "worker_token_share_pct": round(worker_tokens * 100.0 / total_tokens, 1) if total_tokens else 0.0,
            "api_equivalent_usd": api_usd,
            "api_equivalent_label_ja": f"API料金で${api_usd:.2f}相当の使用量",
        },
        "antigravity_quota": agy_quota_delta,
    }
    return actual


def render_usage_markdown(actual: dict[str, Any]) -> str:
    tot = actual["totals"]
    lines = [
        "# モデル実行証跡と使用量集計",
        "",
        f"- 実行環境：{actual['runtime']}",
        f"- 実行モード：{actual['resolved_mode']}",
        f"- 計画との一致：{'合格' if actual['compliant'] else '不一致'}・{actual['compliance_note']}",
        f"- 所要時間：{actual['wall_seconds']}秒" if actual.get("wall_seconds") is not None else "- 所要時間：未計測",
        f"- 総トークン数：{tot['total_tokens']:,}トークン",
        f"- 中位分担モデルのトークン比率：{tot['worker_token_share_pct']}%",
        f"- 換算使用量：{tot['api_equivalent_label_ja']}",
    ]
    if actual.get("antigravity_quota"):
        aq = actual["antigravity_quota"]
        if (aq.get("concurrent_other_turns") or 0) > 0:
            lines.append(
                f"- Antigravity利用枠消費：アカウント全体で週{aq['weekly_points_used']}ポイント・5時間枠{aq['five_hour_points_used']}ポイント"
                f"・並行他会話{aq['concurrent_other_turns']}ターンを除いた対象単体推定は週{aq['isolated_target_weekly_points_est']}ポイント"
                f"・終了後週間残{aq['weekly_remaining_after_pct']}%"
            )
        else:
            lines.append(
                f"- Antigravity利用枠消費：週{aq['weekly_points_used']}ポイント・5時間枠{aq['five_hour_points_used']}ポイント・終了後週間残{aq['weekly_remaining_after_pct']}%"
            )
    lines.extend(
        [
            "",
            "| モデルと強度 | 役割階層 | ターン数 | 非キャッシュ入力 | キャッシュ読取 | 出力トークン | 思考トークン | 合計トークン | 換算使用量 |",
            "|---|---|---:|---:|---:|---:|---:|---:|---|",
        ]
    )
    for m_key, row in actual["models"].items():
        role_ja = {"worker": "中位収集", "auxiliary": "SDK内蔵補助"}.get(row["role_tier"], "上位判断")
        lines.append(
            f"| {m_key} | {role_ja} | {row['turns']} | {row['uncached_input_tokens']:,} | {row['cached_input_tokens']:,} "
            f"| {row['output_tokens']:,} | {row['reasoning_output_tokens']:,} | {row['total_tokens']:,} "
            f"| API料金で${row['api_equivalent_usd']:.2f}相当の使用量 |"
        )
    lines.append("")
    return "\n".join(lines)


def cmd_plan(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    runtime = detect_runtime() if args.runtime == "auto" else args.runtime
    settings, source = load_shared_settings(args.models_file)
    auth_map = Path(args.authority_map) if args.authority_map else (work_dir / "authority-map.yaml")
    tracks = parse_tracks_from_authority_map(auth_map if auth_map.is_file() else None, args.track or [])
    plan = build_routing_plan(
        runtime=runtime,
        mode=args.mode,
        settings=settings,
        settings_source=source,
        tracks=tracks,
        lead_override=(args.lead_model, args.lead_effort),
        worker_override=(args.worker_model, args.worker_effort),
        review_override=(args.review_model, args.review_effort),
    )
    (work_dir / "routing-plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md = render_routing_markdown(plan)
    (work_dir / "routing-plan.md").write_text(md, encoding="utf-8")
    if args.json:
        sys.stdout.write(json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(md)
    return 0


def cmd_quota_gate(args: argparse.Namespace) -> int:
    settings, _ = load_shared_settings(args.models_file)
    floor = args.floor if args.floor is not None else float(settings.get("research", {}).get("geminiWeeklyFloor", 0.20))
    if args.usage_file:
        raw = Path(args.usage_file).read_text(encoding="utf-8")
    else:
        try:
            proc = subprocess.run(["agy", "-p", "/usage", "--output-format", "json"],
                                  capture_output=True, encoding="utf-8", timeout=30)
        except OSError:
            sys.stderr.write("agyを起動できません。Antigravityの導入とPATHを確認するか、--usage-fileを指定してください。\n")
            return 2
        if proc.returncode != 0 or not proc.stdout.strip():
            sys.stderr.write("Antigravityの利用枠を取得できませんでした。\n")
            return 2
        raw = proc.stdout
    if args.save_to:
        Path(args.save_to).write_text(raw, encoding="utf-8")
    parsed = parse_agy_usage_json(raw)
    weekly = (parsed.get("gemini-weekly") or {}).get("remaining_fraction")
    five_h = (parsed.get("gemini-5h") or {}).get("remaining_fraction")
    ok = weekly is None or weekly >= floor
    payload = {
        "ok": ok,
        "floor_fraction": floor,
        "weekly_remaining_fraction": weekly,
        "weekly_remaining_pct": round(weekly * 100, 3) if weekly is not None else None,
        "five_hour_remaining_pct": round(five_h * 100, 3) if five_h is not None else None,
        "reset_time": (parsed.get("gemini-weekly") or {}).get("reset_time"),
    }
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    if not ok:
        sys.stderr.write(f"Antigravity週間残枠が下限{floor * 100:.0f}%未満のため停止しました。\n")
        return 4
    return 0


def cmd_audit_usage(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    log_paths: list[Path] = []
    for pattern in args.log or []:
        expanded = glob.glob(pattern)
        if expanded:
            log_paths.extend(Path(p) for p in sorted(expanded))
        else:
            log_paths.append(Path(pattern))
    codex_dir = Path(args.codex_sessions_dir).expanduser() if args.codex_sessions_dir else (Path.home() / ".codex/sessions")
    agy_root = Path(args.agy_brain_root).expanduser() if args.agy_brain_root else None
    actual = audit_usage(
        work_dir=work_dir,
        runtime=args.runtime,
        log_paths=log_paths,
        codex_sessions_dir=codex_dir if args.runtime == "codex" else None,
        agy_brain_root=agy_root,
        agy_before=Path(args.agy_usage_before) if args.agy_usage_before else None,
        agy_after=Path(args.agy_usage_after) if args.agy_usage_after else None,
        wall_seconds=args.wall_seconds,
    )
    (work_dir / "routing-actual.json").write_text(json.dumps(actual, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md = render_usage_markdown(actual)
    (work_dir / "usage-summary.md").write_text(md, encoding="utf-8")
    if args.json:
        sys.stdout.write(json.dumps(actual, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(md)
    return 0 if actual["compliant"] or not args.strict else 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Model routing planner and usage auditor for pro-research")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_plan = sub.add_parser("plan", help="Estimate stage capabilities and generate runtime-valid model routing plan")
    p_plan.add_argument("work_dir")
    p_plan.add_argument("--runtime", choices=("auto", *RUNTIMES), default="auto")
    p_plan.add_argument("--mode", choices=MODES, default="auto")
    p_plan.add_argument("--authority-map", default=None)
    p_plan.add_argument("--track", action="append", default=[])
    p_plan.add_argument("--models-file", default=None)
    p_plan.add_argument("--lead-model", default=None)
    p_plan.add_argument("--lead-effort", default=None)
    p_plan.add_argument("--worker-model", default=None)
    p_plan.add_argument("--worker-effort", default=None)
    p_plan.add_argument("--review-model", default=None)
    p_plan.add_argument("--review-effort", default=None)
    p_plan.add_argument("--json", action="store_true")
    p_plan.set_defaults(func=cmd_plan)

    p_quota = sub.add_parser("quota-gate", help="Check Antigravity Gemini weekly quota against safety floor")
    p_quota.add_argument("--floor", type=float, default=None)
    p_quota.add_argument("--models-file", default=None)
    p_quota.add_argument("--usage-file", default=None)
    p_quota.add_argument("--save-to", default=None)
    p_quota.set_defaults(func=cmd_quota_gate)

    p_audit = sub.add_parser("audit-usage", help="Verify actual subagent models and aggregate tokens/cost/quota")
    p_audit.add_argument("work_dir")
    p_audit.add_argument("--runtime", choices=RUNTIMES, required=True)
    p_audit.add_argument("--log", action="append", default=[])
    p_audit.add_argument("--codex-sessions-dir", default=None)
    p_audit.add_argument("--agy-brain-root", default=None)
    p_audit.add_argument("--agy-usage-before", default=None)
    p_audit.add_argument("--agy-usage-after", default=None)
    p_audit.add_argument("--wall-seconds", type=float, default=None)
    p_audit.add_argument("--strict", action="store_true")
    p_audit.add_argument("--json", action="store_true")
    p_audit.set_defaults(func=cmd_audit_usage)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
