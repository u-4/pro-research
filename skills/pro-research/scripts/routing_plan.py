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
from typing import Any, Iterator

RUNTIMES = ("agy", "claude", "codex")
MODES = ("auto", "tiered", "uniform", "manual")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Plans the settings file may name, highest first. conserveQuota selects the last one.
PLANS = {"gemini": ("pro_ultra", "plus_free"), "claude": ("max", "pro"), "codex": ("pro", "plus")}
PROVIDER_NAMES = {"gemini": "Antigravity", "claude": "Claude Code", "codex": "Codex"}

# Used for every value the settings file does not give. Without a known plan the portable table applies.
DEFAULT_SETTINGS: dict[str, Any] = {
    "plans": {},
    "conserveQuota": False,
    "disabledProviders": [],
    "providerOrder": [],
    "research": {
        "defaultMode": "tiered",
        "reviewTier": "deep",
        "escalateDisconfirmingTrack": True,
        "geminiWeeklyFloor": 0.20,
    },
}

# Standard short-context API rates in USD per 1M tokens, copied from the official price pages on 2026-12-24:
#   platform.claude.com/docs/en/about-claude/pricing
#   developers.openai.com/api/docs/pricing
#   aistudio.google.com/docs/pricing
# Used ONLY when a log carries no native cost, and reported strictly as "API料金で$X.XX相当の使用量".
# Gemini bills an implicit cache write as ordinary input.
REFERENCE_RATES_PER_MTOK: dict[str, dict[str, float]] = {
    model: dict(zip(("input", "cached", "cache_write", "output"), rates))
    for model, rates in {
        "claude-fable-5-2": (8.0, 0.20, 10.0, 40.0),
        "claude-opus-5-6": (4.0, 0.20, 5.0, 20.0),
        "claude-opus-5-5": (4.0, 0.20, 5.0, 20.0),
        "claude-sonnet-5-6": (2.0, 0.10, 2.50, 10.0),
        "claude-sonnet-5-5": (2.0, 0.10, 2.50, 10.0),
        "claude-haiku-5-5": (0.10, 0.01, 0.125, 0.50),
        "gpt-6.3-astra": (8.0, 0.40, 10.0, 40.0),
        "gpt-6.2-astra": (8.0, 0.40, 10.0, 40.0),
        "gpt-6.2-sol": (2.0, 0.10, 2.50, 10.0),
        "gpt-6.1-sol": (2.0, 0.10, 2.50, 10.0),
        "gpt-6-luna": (0.10, 0.01, 0.125, 0.50),
        "gemini-4-carbon": (4.0, 0.20, 4.0, 20.0),
        "gemini-4-neon": (3.0, 0.15, 3.0, 15.0),
        "gemini-helium": (1.50, 0.075, 1.50, 7.50),
        "gemini-4-hydrogen": (1.50, 0.075, 1.50, 7.50),
    }.items()
}
# Family names that logs and command lines use instead of a full model ID.
CURRENT_MODELS = {
    "fable": "claude-fable-5-2", "opus": "claude-opus-5-6", "sonnet": "claude-sonnet-5-6", "haiku": "claude-haiku-5-5",
    "astra": "gpt-6.3-astra", "sol": "gpt-6.2-sol", "luna": "gpt-6-luna",
    "carbon": "gemini-4-carbon", "neon": "gemini-4-neon", "helium": "gemini-helium", "hydrogen": "gemini-4-hydrogen",
}
CLAUDE_ALIASES = ("fable", "opus", "sonnet", "haiku")
MODEL_NAMES = {
    "claude-fable-5-2": "Claude Fable 5.2", "claude-opus-5-6": "Claude Opus 5.6", "claude-opus-5-5": "Claude Opus 5.5",
    "claude-sonnet-5-6": "Claude Sonnet 5.6", "claude-sonnet-5-5": "Claude Sonnet 5.5", "claude-haiku-5-5": "Claude Haiku 5.5",
    "gpt-6.3-astra": "GPT-6.3 Astra", "gpt-6.2-sol": "GPT-6.2 Sol", "gpt-6-luna": "GPT-6 Luna",
    "gemini-4-carbon": "Gemini Carbon", "gemini-4-neon": "Gemini Neon", "gemini-helium": "Gemini Helium",
    "gemini-4-hydrogen": "Gemini Hydrogen",
    # Aliases the running app resolves by itself.
    "opus": "Claude Opus", "sonnet": "Claude Sonnet", "haiku": "Claude Haiku",
    "inherit": "Session Model", "flash": "Gemini Flash", "flash_lite": "Gemini Flash Lite",
}
AGY_TOP_EFFORT = {"gemini-4-carbon": "high", "gemini-4-neon": "xhigh", "gemini-helium": "xhigh", "gemini-4-hydrogen": "xhigh"}


def effort_title(effort: str | None) -> str:
    return {"xhigh": "XHigh"}.get(effort or "", (effort or "").title())


def claude_alias(model: str) -> str:
    """The family name the Agent tool accepts. It has no field for a full model ID."""
    return next((alias for alias in CLAUDE_ALIASES if alias in model.lower()), model)


def split_agy(model: str) -> tuple[str, str | None]:
    """Split 'gemini-4-neon-high' or 'Gemini Neon (High)' into the model family and its effort."""
    match = re.fullmatch(r"(.+?)(?:[- ]+\(?(low|medium|high|xhigh)\)?)?", model.strip(), re.I)
    base, effort = (match[1], match[2]) if match else (model, None)
    known = {name.lower(): slug for slug, name in MODEL_NAMES.items() if slug in AGY_TOP_EFFORT}
    base = known.get(base.lower(), base.lower() if base.lower() in AGY_TOP_EFFORT else base)
    return (base, effort.lower() if effort else None) if base in AGY_TOP_EFFORT else (model.strip(), None)


def custom_spec(runtime: str, model: str, effort: str | None = None) -> dict[str, Any]:
    """How to start one model from the CLI and from the runtime's subagent tool, under one consistent label."""
    model, subagent, kind = model.strip(), "", {"agy": "self", "claude": "general-purpose", "codex": "default"}[runtime]
    if runtime == "agy":
        family, named_effort = split_agy(model)
        effort = effort or named_effort
        if family in AGY_TOP_EFFORT:
            # The model picker only lists fixed combinations, so an effort above them uses the highest one.
            effort = min(effort or "high", AGY_TOP_EFFORT[family], key=EFFORTS.index)
            model, subagent = f"{family}-{effort}", f"{MODEL_NAMES[family]} ({effort_title(effort)})"
        name = MODEL_NAMES.get(family, model)
    else:
        if runtime == "claude":
            model = CURRENT_MODELS[model] if model in CLAUDE_ALIASES else model
            subagent = claude_alias(model)
        elif not effort:
            effort = "high"
        name = MODEL_NAMES.get(model, model)
    spec = {"cli_model": model, "subagent_type": kind, "subagent_model": subagent or model, "effort": effort,
            "label": f"{name} {effort_title(effort)}".strip()}
    return dict(spec, fork_turns="none") if runtime == "codex" else spec


RUNTIME_MATRIX: dict[str, dict[str, dict[str, dict[str, Any]]]] = {
    runtime: {plan: {tier: custom_spec(runtime, *choice) for tier, choice in zip(("deep", "standard", "light"), choices)}
              for plan, choices in plans.items()}
    for runtime, plans in {
        "agy": {
            "pro_ultra": (("gemini-4-neon", "high"), ("gemini-helium", "medium"), ("gemini-helium", "low")),
            "plus_free": (("gemini-4-hydrogen", "high"), ("gemini-4-hydrogen", "medium"), ("gemini-4-hydrogen", "low")),
        },
        "claude": {
            "max": (("claude-opus-5-6", "high"), ("claude-sonnet-5-6", "medium"), ("claude-sonnet-5-6", "low")),
            "pro": (("claude-opus-5-6", "medium"), ("claude-sonnet-5-6", "medium"), ("claude-haiku-5-5",)),
        },
        "codex": {
            "pro": (("gpt-6.3-astra", "high"), ("gpt-6.3-astra", "medium"), ("gpt-6.2-sol", "low")),
            "plus": (("gpt-6.2-sol", "high"), ("gpt-6.2-sol", "medium"), ("gpt-6-luna", "low")),
        },
    }.items()
}
for _plan in RUNTIME_MATRIX["claude"].values():
    # The alias "opus" moves with the Claude Code version and can mean an older model than the session's own.
    # Leaving the model out keeps a deep subagent on the session model, so an Opus 5.6 session stays on Opus 5.6.
    _plan["deep"]["subagent_model"] = "inherit"


def portable_spec(runtime: str, model: str, effort: str) -> dict[str, Any]:
    """The same for an alias that the running app resolves, used while the plan is unknown."""
    return dict(custom_spec(runtime, model, effort), cli_model=model, label=f"{MODEL_NAMES[model]} {effort_title(effort)}")


PORTABLE_TIER_TABLE = {
    runtime: {tier: portable_spec(runtime, model, effort)
              for model, (tier, effort) in zip(models, (("deep", "high"), ("standard", "medium"), ("light", "low")))}
    for runtime, models in {"codex": ("inherit",) * 3, "agy": ("inherit", "flash", "flash_lite"),
                            "claude": ("opus", "sonnet", "haiku")}.items()
}


def with_effort(runtime: str, spec: dict[str, Any], effort: str | None) -> dict[str, Any]:
    if not effort:
        return dict(spec)
    aliases = {tier["cli_model"] for tier in PORTABLE_TIER_TABLE[runtime].values()}
    return (portable_spec if spec["cli_model"] in aliases else custom_spec)(runtime, spec["cli_model"], effort)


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


def one_of(*allowed: Any) -> Any:
    return lambda value: isinstance(value, str) and value in allowed


def effort_setting(value: Any) -> bool:
    """One effort for every runtime, or {"claude": "max", "codex": "high"}."""
    given = value if isinstance(value, dict) else {"claude": value}
    return set(given) <= set(PLANS) and all(isinstance(item, str) and item in EFFORTS for item in given.values())


def providers_setting(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(name, str) and name in PLANS for name in value)


RESEARCH_SETTINGS = {
    "defaultMode": one_of("tiered", "uniform", "manual"),
    "reviewTier": one_of("deep", "standard"),
    "escalateDisconfirmingTrack": lambda value: isinstance(value, bool),
    "geminiWeeklyFloor": lambda value: type(value) in (int, float) and 0 <= value <= 1,
    "leadEffort": effort_setting,
    "workerEffort": effort_setting,
    "reviewEffort": effort_setting,
}


def apply_settings(raw: dict[str, Any], settings: dict[str, Any]) -> None:
    """Copy the usable values. One that cannot be used is replaced by a safe value and reported in _warnings."""
    def unusable(key: str, value: Any, instead: str) -> None:
        settings["_warnings"].append(f"設定`{key}`の値`{json.dumps(value, ensure_ascii=False)}`は使えないため、{instead}")

    def section(name: str) -> dict[str, Any]:
        value = raw.get(name, {})
        if not isinstance(value, dict):
            unusable(name, value, "書かれていないものとして扱います")
        return value if isinstance(value, dict) else {}

    plans = section("plans")
    for provider, options in PLANS.items():
        if provider not in plans:
            continue
        plan = plans[provider]
        known = isinstance(plan, str) and plan in options
        settings["plans"][provider] = plan if known else "portable"
        if not known:
            unusable(f"plans.{provider}", plan, f"契約プラン不明として扱います。使える値は`{'`と`'.join(options)}`です")
    conserve = raw.get("conserveQuota", False)
    flags = conserve if isinstance(conserve, dict) else {"claude": conserve}
    if set(flags) <= set(PLANS) and all(isinstance(flag, bool) for flag in flags.values()):
        settings["conserveQuota"] = conserve
    else:
        settings["conserveQuota"] = True
        unusable("conserveQuota", conserve, "すべての契約で利用枠を節約します")
    disabled = raw.get("disabledProviders", [])
    # This one stops work on a contract that has ended, so an unreadable value never counts as "everything may be used".
    settings["disabledProviders"] = disabled if providers_setting(disabled) else None
    order = [raw.get("defaultProvider"), *(raw["fallback"] if isinstance(raw.get("fallback"), list) else ())]
    settings["providerOrder"] = [name for name in order if providers_setting([name])]
    research = section("research")
    for key, usable in RESEARCH_SETTINGS.items():
        if key in research and usable(research[key]):
            settings["research"][key] = research[key]
        elif key in research:
            unusable(f"research.{key}", research[key], "既定の動作にします")


def load_shared_settings(explicit: str | None = None) -> tuple[dict[str, Any], str]:
    """Read the first settings file. A file named by the caller is never replaced by another one."""
    settings = json.loads(json.dumps(DEFAULT_SETTINGS))
    settings["_warnings"] = []
    named = [Path(raw).expanduser() for raw in (explicit, os.environ.get("PRO_RESEARCH_MODELS_FILE")) if raw]
    for path in candidate_model_paths(explicit):
        # The folder name of a synced drive contains the account address.
        source = re.sub(r"GoogleDrive-[^/\\]+", "GoogleDrive", str(path).replace(str(Path.home()), "~", 1))
        try:
            if path.is_file() and not path.is_symlink():
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                if not isinstance(raw, dict):
                    raise ValueError("not a JSON object")
                apply_settings(raw, settings)
                return settings, source
            if path not in named:
                continue
            reason = "通常のファイルが見つからない"
        except (OSError, ValueError) as exc:
            reason = f"`{type(exc).__name__}`で読めない"
        settings["_warnings"].append(f"設定ファイル`{source}`は{reason}ため使いません")
        if path in named:
            break
    return settings, "builtin-default"


def runtime_to_provider(runtime: str) -> str:
    return {"agy": "gemini", "claude": "claude", "codex": "codex"}[runtime]


def model_provider(model: str | None) -> str | None:
    """Which provider owns an explicitly requested model ID or alias, or None if generic/unknown."""
    if not model:
        return None
    low = model.strip().lower()
    if low == "inherit":
        return None
    if re.match(r"^(?:claude|opus|sonnet|haiku|fable)(?:[-_ (\t]|$)", low):
        return "claude"
    if re.match(r"^(?:gpt|o[134]|codex|astra|sol|luna)(?:[-_ (\t]|$)", low):
        return "codex"
    if re.match(r"^(?:gemini|carbon|neon|helium|hydrogen|flash)(?:[-_ (\t]|$)", low):
        return "gemini"
    return None


def usable_providers(settings: dict[str, Any]) -> list[str]:
    """The providers that are not switched off, the preferred ones first."""
    return [name for name in dict.fromkeys([*settings["providerOrder"], *PLANS]) if name not in settings["disabledProviders"]]


def switched_off(settings: dict[str, Any], source: str, provider: str) -> str:
    """Why this provider must not be used now, or an empty string."""
    if settings["disabledProviders"] is None:
        return f"設定ファイル`{source}`の`disabledProviders`を読めないため停止しました。{'、'.join(PLANS)}から選んだ配列に直してください"
    if provider not in settings["disabledProviders"]:
        return ""
    others = "、".join(PROVIDER_NAMES[name] for name in usable_providers(settings))
    return (f"{PROVIDER_NAMES[provider]}は設定`disabledProviders`で使わないことになっています。"
            + (f"代わりに{others}の順に選び、同じ作業フォルダで続けてください" if others else "使える環境が残っていないため、設定を確かめてください"))


def is_conserving(settings: dict[str, Any], provider: str) -> bool:
    flag = settings.get("conserveQuota", False)
    if isinstance(flag, bool):
        return flag
    if isinstance(flag, dict):
        return bool(flag.get(provider, False))
    return False


def effective_plan(settings: dict[str, Any], runtime: str) -> str:
    """The plan whose model table applies. An unknown plan never counts as the highest one."""
    provider = runtime_to_provider(runtime)
    plan = settings.get("plans", {}).get(provider)
    if plan is not None and plan not in PLANS[provider]:
        return "portable"
    return PLANS[provider][-1] if is_conserving(settings, provider) else plan or "portable"


DISCONFIRMING = re.compile(r"反証|反対|(?<![障阻災妨])害|回収|早期中止|非劣性|矛盾|不一致|(?<![a-z])(?:safety|harm|rival|counter|disconfirm)", re.I)


def parse_tracks_from_authority_map(path: Path | None, explicit_tracks: list[str], *,
                                    fallback: bool = True) -> list[dict[str, str]]:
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
        pattern = (r"(?m)^([ \t]*)-[ \t]*\{?[ \t]*(?:id|track|row|axis|question)[ \t]*:[ \t]*([^#,\}\s][^,\}\n]*)"
                   r"((?:[,\}][^\n]*)?(?:\n\1[ \t]+[^\n]+)*)")
        for idx, line in enumerate(re.finditer(pattern, text), 1):
            tid = line.group(2).strip().strip("'\"")
            if not tid or tid in ("null", "[]", "{}"):
                continue
            body = line.group(3)
            kind = "disconfirming" if DISCONFIRMING.search(tid + body) else "literature"
            if re.search(r"PMDA|電子添文|厚労省|公的|償還|支払基金|regulatory|label", tid + body, re.I):
                kind = "regulatory"
            summary_match = re.search(r"(?:question|condition|target|summary|title|論点|条件)\s*:\s*([^\n]+)", body)
            summary = summary_match.group(1).strip().strip("'\"") if summary_match else tid
            tracks.append({"id": f"stage2a_{idx}_{tid[:24]}", "kind": kind, "summary": summary})
    if not tracks and fallback:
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
    research_cfg = {**DEFAULT_SETTINGS["research"], **settings.get("research", {})}
    resolved_mode = research_cfg["defaultMode"] if mode == "auto" else mode
    provider = runtime_to_provider(runtime)
    plan_tier = effective_plan(settings, runtime)
    tier_table = PORTABLE_TIER_TABLE[runtime] if plan_tier == "portable" else RUNTIME_MATRIX[runtime][plan_tier]
    warnings = list(settings.get("_warnings", []))

    def choose(role: str, title: str, override: tuple[str | None, str | None], default: dict[str, Any]) -> dict[str, Any]:
        """The command line comes first, then the settings file, then the table."""
        model, effort = override
        configured = research_cfg.get(f"{role}Effort")
        effort = effort or (configured.get(provider) if isinstance(configured, dict) else configured)
        spec = custom_spec(runtime, model, effort) if model else with_effort(runtime, default, effort)
        if effort and spec["effort"] != effort:
            warnings.append(f"{title}の強度`{effort}`は`{spec['cli_model']}`にないため`{spec['effort']}`を使います")
        return spec

    review_tier_name = research_cfg["reviewTier"]
    lead_spec = choose("lead", "主担当", lead_override, tier_table["deep"])
    # One model for everything, except a reviewer that was asked for explicitly.
    worker_spec = (lead_spec if resolved_mode == "uniform"
                   else choose("worker", "収集分担", worker_override, tier_table["standard"]))
    review_spec = choose("review", "独立レビュー", review_override,
                         lead_spec if review_tier_name == "deep" else worker_spec)
    if runtime == "claude" and lead_spec["cli_model"] not in CLAUDE_ALIASES:
        for spec in (lead_spec, worker_spec, review_spec):
            same = spec["cli_model"] == lead_spec["cli_model"]
            spec["subagent_model"] = "inherit" if same else claude_alias(spec["cli_model"])
    if resolved_mode == "uniform" and any(worker_override):
        warnings.append("`uniform`では全工程を主担当のモデルで行うため、収集分担の個別指定は使いません")

    def assign(estimated_tier: str, is_review: bool = False) -> dict[str, Any]:
        if estimated_tier == "none":
            return {"cli_model": "python-stdlib", "subagent_type": "none", "subagent_model": "none", "effort": None, "label": "Python機械検査のみ"}
        if is_review:
            return review_spec
        return lead_spec if estimated_tier == "deep" else worker_spec

    escalate = research_cfg["escalateDisconfirmingTrack"]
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
        "claude": ("会話内のAgent道具では、subagent_modelが'inherit'の担当はmodel欄を省き、会話のモデルを引き継ぐ。"
                   "それ以外はsubagent_modelの短縮名を渡し、effort欄があればeffortも渡す。"
                   "短縮名が指す版はClaude Codeの版で変わるため、会話と同じ系統には短縮名を渡さない。"
                   "会話が主担当と違う系統で動いているときだけ、'inherit'の担当に'opus'などの短縮名を渡す。"
                   "CLI直接起動では--modelにcli_model、--effortにeffortを渡す。"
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
        "warnings": warnings,
        "gemini_weekly_floor": float(research_cfg["geminiWeeklyFloor"]),
        "other_runtimes": [PROVIDER_NAMES[name] for name in usable_providers({**DEFAULT_SETTINGS, **settings}) if name != provider],
        "lead": lead_spec,
        "worker": worker_spec,
        "reviewer": review_spec,
        "dispatch_guide": dispatch_guide,
        "worker_golden_rule": "収集ワーカーは自分の言葉で結論を要約して返さず、必ずsources/への原文保存とledger.py add-batchによる行番号つき逐語登録（1件ならadd-fact）および数値不一致シグナルだけを返す。",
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
        f"- 収集分担モデル：{plan['worker']['label']}",
        f"- 独立レビュー担当：{plan['reviewer']['label']}",
        f"- ほかに使える環境：{'、'.join(plan['other_runtimes']) or 'なし'}",
        f"- 呼び出し規約：{plan['dispatch_guide']}",
        f"- 分担品質規則：{plan['worker_golden_rule']}",
        *(f"- 注意：{warning}" for warning in plan["warnings"]),
        "",
        "| 工程 | 内容 | 推定必要能力 | 割当モデルと強度 | 選定理由 |",
        "|---|---|---|---|---|",
    ]
    tier_ja = {"deep": "上位判断・deep", "standard": "中位収集・standard", "light": "軽量定型・light", "none": "AI不使用"}
    for st in plan["stages"]:
        t_label = tier_ja.get(st["estimated_tier"], st["estimated_tier"])
        cells = (st["stage"], st["title"], t_label, st["assigned"]["label"], st["reason"])
        lines.append("| " + " | ".join(re.sub(r"(?<!\\)\|", r"\\|", cell) for cell in cells) + " |")
    lines.append("")
    return "\n".join(lines)


def parse_agy_usage_json(raw_text: str) -> dict[str, Any]:
    data = json.loads(raw_text)
    out: dict[str, Any] = {}
    for g in ((data.get("command") or {}).get("data") or {}).get("groups") or []:
        for b in g.get("buckets", []) or []:
            bid = b.get("id")
            if bid in ("gemini-weekly", "gemini-5h", "3p-weekly", "3p-5h"):
                out[bid] = {
                    "remaining_fraction": float(b["remaining_fraction"]) if isinstance(b.get("remaining_fraction"), (int, float)) else None,
                    "reset_time": b.get("reset_time") or b.get("resetTime"),
                }
    return out


def identity(model: str, effort: str | None = None) -> tuple[str, str | None]:
    """Family and effort behind a model name from a plan, a dispatch or a log."""
    low = (model or "").lower()
    logged = re.search(r"(?:@(\w+)|[- (](low|medium|high|xhigh)\)?)$", low)
    family = next((name for name in CURRENT_MODELS if re.search(rf"(?<![a-z]){name}(?![a-z])", low)), low.partition("@")[0])
    return family, (logged[1] or logged[2]) if logged else effort


def normalize_rate_key(model_name: str) -> str | None:
    """The price row for a model name in a log, or None when its price is not known."""
    low = (model_name or "").lower()
    listed = [key for key in REFERENCE_RATES_PER_MTOK if low.startswith(key)]
    return max(listed, key=len) if listed else CURRENT_MODELS.get(identity(low)[0])


def estimate_usd(model_name: str, uncached_in: int, cached_in: int, cache_write: int, out_tok: int,
                 cache_write_1h: int = 0) -> float | None:
    """cache_write_1h is the part of cache_write that is kept for an hour, which costs twice the input rate."""
    if not (key := normalize_rate_key(model_name)):
        return None
    rates = REFERENCE_RATES_PER_MTOK[key]
    return (
        uncached_in * rates["input"]
        + cached_in * rates["cached"]
        + (cache_write - cache_write_1h) * rates["cache_write"]
        + cache_write_1h * rates["input"] * 2
        + out_tok * rates["output"]
    ) / 1_000_000.0


def events(path: Path, *containing: str) -> Iterator[tuple[dict[str, Any], str]]:
    """Every JSON object of a log with its raw line. A damaged or cut line is skipped."""
    with path.open(encoding="utf-8", errors="ignore") as stream:
        for line in stream:
            if line.lstrip().startswith("{") and (not containing or any(part in line for part in containing)):
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                yield event, line


USAGE_FIELDS = ("uncached_input_tokens", "cached_input_tokens", "cache_write_tokens", "cache_write_1h_tokens",
                "output_tokens", "reasoning_output_tokens")


def add_usage(buckets: dict[str, dict[str, Any]], key: str, turns: int, *amounts: Any, cost: Any = None) -> None:
    """Add amounts in the order of USAGE_FIELDS. The one-hour cache writes are already part of the cache writes."""
    row = buckets.setdefault(key, {**dict.fromkeys(("turns", *USAGE_FIELDS, "total_tokens"), 0), "native_cost_usd": None})
    values = dict(zip(USAGE_FIELDS, (int(amount or 0) for amount in amounts)))
    for field, value in values.items():
        row[field] += value
        if field in ("uncached_input_tokens", "cached_input_tokens", "cache_write_tokens", "output_tokens"):
            row["total_tokens"] += value
    row["turns"] += turns
    if isinstance(cost, (int, float)):
        row["native_cost_usd"] = (row["native_cost_usd"] or 0.0) + cost


def parse_claude_stream(paths: list[Path]) -> dict[str, Any]:
    """Read `claude -p --output-format stream-json` output, or a saved session together with its subagent files."""
    buckets: dict[str, dict[str, Any]] = {}
    dispatches: dict[Any, str] = {}
    messages: dict[Any, tuple[str, dict[str, Any]]] = {}
    results: dict[Any, dict[str, Any]] = {}
    warnings: list[str] = []
    summaries: set[Any] = set()
    session_model, session_effort, native_usd, duration_ms = None, None, None, 0
    files = [path for log in paths for path in (log, *sorted((log.with_suffix("") / "subagents").rglob("*.jsonl")))]
    for path in dict.fromkeys(files):
        logged: dict[Any, tuple[str, dict[str, Any]]] = {}
        compacted: set[Any] = set()
        streamed = summed = False
        for event, _ in events(path):
            message = event.get("message") or {}
            if event.get("type") == "system" and event.get("subtype") == "init":
                streamed, session_model = True, session_model or event.get("model")
            elif event.get("type") == "assistant":
                model = str(message.get("model") or "")
                if message.get("usage") and model and not model.startswith("<"):
                    session_model = session_model or model
                    if path in paths:
                        session_effort = session_effort or event.get("effort")
                    # A saved session repeats the usage of one message on the line of each content block.
                    logged[message.get("id") or (path, len(logged))] = (model, message["usage"])
                for block in message.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in ("Agent", "Task"):
                        dispatches[block.get("id") or (path, len(dispatches))] = str((block.get("input") or {}).get("model") or "inherit")
            elif event.get("subtype") == "compact_boundary":
                compacted.add(event.get("uuid") or (path, len(compacted)))
            elif event.get("type") == "result":
                duration_ms += int(event.get("duration_ms") or 0)
                summed = summed or bool(event.get("modelUsage"))
                # Each result carries the running total of its session, also after a resume. Only the largest one counts.
                key = event.get("session_id") or path
                if (event.get("total_cost_usd") or 0) >= (results.get(key, {}).get("total_cost_usd") or 0):
                    results[key] = event
        if not summed:
            messages.update(logged)
            summaries |= compacted
            if streamed and logged:
                warnings.append(f"`{path.name}`には集計の行がないため、出力トークンは実際より少なく出ます")
    if summaries:  # The request that writes a summary leaves no usage in a saved session.
        warnings.append(f"会話の要約{len(summaries)}回分の使用量は記録にないため、実際より少なく出ます")
    for event in results.values():
        if isinstance(event.get("total_cost_usd"), (int, float)):
            native_usd = (native_usd or 0.0) + event["total_cost_usd"]
        for model, usage in (event.get("modelUsage") or {}).items():
            add_usage(buckets, model, 1, usage.get("inputTokens"), usage.get("cacheReadInputTokens"),
                      usage.get("cacheCreationInputTokens"), 0, usage.get("outputTokens"),
                      usage.get("thinkingTokens"), cost=usage.get("costUSD"))
    # The tokens of the advisor stand only in the iterations of the reply that asked for the advice.
    advice = [(step["model"], step) for _, usage in messages.values() for step in usage.get("iterations") or []
              if step.get("type") == "advisor_message" and step.get("model")]
    for model, usage in [*messages.values(), *advice]:
        add_usage(buckets, model, 1, usage.get("input_tokens"), usage.get("cache_read_input_tokens"),
                  usage.get("cache_creation_input_tokens"), (usage.get("cache_creation") or {}).get("ephemeral_1h_input_tokens"),
                  usage.get("output_tokens"), (usage.get("output_tokens_details") or {}).get("thinking_tokens"))
    return {
        "buckets": buckets,
        "session_model": session_model,
        "session_effort": session_effort,
        "subagent_dispatches": list(dispatches.values()),
        "warnings": warnings,
        # The cost of a finished run says nothing about a second log that has none.
        "native_total_cost_usd": round(native_usd, 4) if native_usd is not None and not messages else None,
        "duration_seconds": round(duration_ms / 1000.0, 1) if duration_ms else None,
    }


def codex_rollout_files(paths: list[Path], sessions_dir: Path | None) -> list[Path]:
    """The given logs plus every saved session that belongs to the same thread or was started from it."""
    def header(path: Path) -> tuple[set[str], str]:
        try:
            meta = next((event.get("payload") or {} for event, _ in events(path)), {})
        except OSError:
            return set(), ""
        source = meta.get("source")
        spawn = source.get("subagent") if isinstance(source, dict) else None
        spawn = spawn.get("thread_spawn") if isinstance(spawn, dict) else None
        parent = spawn.get("parent_thread_id") if isinstance(spawn, dict) else None
        return {str(value) for value in (meta.get("id"), meta.get("session_id"), parent) if value}, str(meta.get("id") or "")

    threads: set[str] = set()
    for path in paths:
        for event, _ in events(path):
            if event.get("type") in ("thread.started", "session_meta"):
                payload = event.get("payload") or {}
                threads |= {str(value) for value in (event.get("thread_id"), payload.get("id"), payload.get("session_id")) if value}
    files = list(dict.fromkeys(path.resolve() for path in paths))
    if not threads or not sessions_dir or not sessions_dir.is_dir():
        return files
    others = {path: header(path) for path in sorted(sessions_dir.resolve().rglob("*.jsonl")) if path not in files}
    while found := [path for path, (related, _) in others.items() if related & threads]:
        for path in found:
            threads.add(others.pop(path)[1])
            files.append(path)
    return files


def parse_codex_rollouts(paths: list[Path], sessions_dir: Path | None = None) -> dict[str, Any]:
    buckets: dict[str, dict[str, Any]] = {}
    dispatches: list[str] = []
    session_model = None
    files = codex_rollout_files(paths, sessions_dir)
    for path in files:
        model, effort, turns, counted, child, continued = "unknown", "unknown", 0, None, False, False
        for event, _ in events(path):
            payload = event.get("payload") or {}
            kind = payload.get("type") if event.get("type") in ("event_msg", "response_item") else event.get("type")
            if kind == "session_meta":
                child = child or isinstance(payload.get("source"), dict)
            elif kind == "compacted" and counted is None:
                continued = True
            elif kind == "turn_context":
                turns += 1
                model = str(payload.get("model") or model)
                effort = str(payload.get("effort") or payload.get("reasoning_effort") or effort)
                session_model = session_model or (None if child else f"{model}@{effort}")
            elif kind == "function_call" and "spawn_agent" in str(payload.get("name")):
                try:
                    given = json.loads(payload.get("arguments") or "{}")
                except ValueError:
                    given = {}
                dispatches.append(f"{given.get('model') or 'inherit'}@{given.get('reasoning_effort') or 'inherit'}")
            elif kind == "token_count" and isinstance(total := (payload.get("info") or {}).get("total_token_usage"), dict):
                total = {key: value for key, value in total.items() if isinstance(value, int)}
                if counted is None:
                    # The first total includes an earlier session that was carried on. A file that opens with the summary
                    # of that session repeats its total before the first request. Otherwise one request has been made.
                    last = {} if continued else payload["info"].get("last_token_usage") or total
                    counted = {key: value - last.get(key, 0) for key, value in total.items()}
                fresh, cached, written, output, reasoning = (
                    max(0, total.get(key, 0) - counted.get(key, 0))
                    for key in ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens",
                                "reasoning_output_tokens"))
                counted = total
                if fresh or output:
                    add_usage(buckets, f"{model}@{effort}", turns, max(0, fresh - cached - written), cached, written, 0,
                              output, reasoning)
                    turns = 0
    if not buckets:
        # The output of `codex exec --json` names no model. It is used only when the saved session is gone.
        for path in paths:
            for event, _ in events(path):
                item, usage = event.get("item") or {}, event.get("usage")
                if event.get("type") == "item.completed" and "spawn_agent" in str(item.get("name") or item.get("tool") or ""):
                    dispatches.append("inherit@inherit")
                if event.get("type") == "turn.completed" and isinstance(usage, dict):
                    cached = usage.get("cached_input_tokens") or 0
                    add_usage(buckets, "codex-stdout", 1, max(0, (usage.get("input_tokens") or 0) - cached), cached, 0, 0,
                              usage.get("output_tokens"))
    return {
        "buckets": buckets,
        "session_model": session_model,
        "subagent_dispatches": dispatches,
        "warnings": [],
        "rollout_files_counted": len(files),
        "native_total_cost_usd": None,
        "duration_seconds": None,
    }


def agy_usage(event: dict[str, Any]) -> tuple[str, Any, Any, Any] | None:
    """Model, uncached input, cache reads and output of one turn. Antigravity counts cache reads separately."""
    if "model" not in event or not any(key in event for key in ("input_tokens", "output_tokens", "cache_read_tokens")):
        return None
    return (str(event["model"] or "gemini"), event.get("input_tokens"), event.get("cache_read_tokens"), event.get("output_tokens"))


def parse_agy_transcripts(paths: list[Path], brain_root: Path | None = None) -> dict[str, Any]:
    queue, visited = list(paths), set()
    buckets: dict[str, dict[str, Any]] = {}
    dispatches: list[str] = []
    timestamps: list[str] = []
    session_model = None

    while queue:
        cur = queue.pop(0)
        if not cur.is_file() or str(cur.resolve()) in visited:
            continue
        visited.add(str(cur.resolve()))
        for ev, line in events(cur):
            if ev.get("created_at"):
                timestamps.append(str(ev["created_at"]))
            if usage := agy_usage(ev):
                model, fresh, cached, output = usage
                session_model = session_model or model
                add_usage(buckets, model, 1, fresh, cached, 0, 0, output)
            for tc in ev.get("tool_calls") or []:
                if isinstance(tc, dict) and tc.get("name") == "invoke_subagent":
                    args = tc.get("args") or tc.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except ValueError:
                            args = {}
                    dispatches.append(str(args.get("Model") or "inherit").strip('"'))
            text = str(ev.get("content") or "") + "\n" + line
            if "subagent" not in text:
                continue  # Tool results also name other conversations.
            queue += [Path(found) for found in re.findall(r"file://(/[^\s\"'\\]+/transcript\.jsonl)", text)]
            queue += [(brain_root or cur.parent.parent.parent.parent) / found / ".system_generated/logs/transcript.jsonl"
                      for found in re.findall(r"conversationId[\\'\"\s:=]+([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})", text)]

    return {
        "buckets": buckets,
        "session_model": session_model,
        "subagent_dispatches": dispatches,
        "warnings": [],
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
    if agy_brain_root and agy_brain_root.is_dir():
        base = agy_brain_root.parent.parent
        roots = [agy_brain_root, base / "antigravity/brain", base / "antigravity-cli/brain"]
    else:
        roots = [Path.home() / ".gemini" / name / "brain" for name in ("antigravity", "antigravity-cli")]

    other_usd, other_turns = 0.0, 0
    for transcript in {path.resolve() for root in roots for path in root.glob("*/.system_generated/logs/transcript.jsonl")}:
        if str(transcript) in visited_paths:
            continue
        try:
            for ev, _ in events(transcript, "created_at"):
                if min_ts <= str(ev.get("created_at") or "") <= max_ts and (usage := agy_usage(ev)):
                    model, fresh, cached, output = usage
                    other_turns += 1
                    other_usd += estimate_usd(model, int(fresh or 0), int(cached or 0), 0, int(output or 0)) or 0.0
        except OSError:
            continue
    return round(other_usd, 4), other_turns


# Models that the apps start by themselves, such as web page reading, advice and the check of a requested command.
BUILT_IN_HELPERS = ("haiku", "fable", "codex-auto-review")


def same_family(planned: tuple[str, str | None], actual: tuple[str, str | None]) -> bool:
    return planned[0] in actual[0]


def stronger(one: str, other: str) -> bool:
    """Whether a model costs more than another. The price is the only ranking that covers every family."""
    prices = [REFERENCE_RATES_PER_MTOK.get(normalize_rate_key(name) or "", {}).get("output") for name in (one, other)]
    return None not in prices and prices[0] > prices[1]


def planned_models(plan: dict[str, Any] | None, session: tuple[str, str | None]) -> dict[str, tuple[str, str | None]]:
    """Family and effort of each role. A role that inherits its model uses the one the session ran on."""
    planned = {"lead": session, "reviewer": session}
    for role in ("lead", "worker", "reviewer") if plan else ():
        family, effort = identity(plan[role]["cli_model"], plan[role].get("effort"))
        planned[role] = (session[0] if family == "inherit" else family, effort)
    return planned


def classify_bucket_role(bucket_key: str, planned: dict[str, tuple[str, str | None]], session: tuple[str, str | None],
                         dispatches: list[str]) -> str:
    actual, worker = identity(bucket_key), planned.get("worker")
    chosen = {session[0], *(family for family, _ in planned.values()), *(identity(name)[0] for name in dispatches)}
    if actual[0] in BUILT_IN_HELPERS and actual[0] not in chosen:
        return "auxiliary"
    if worker and same_family(worker, actual) and (
            not same_family(planned["lead"], actual) or actual[1] == worker[1] != planned["lead"][1]):
        return "worker"
    return "lead" if actual[0] == session[0] or any(same_family(planned[role], actual) for role in ("lead", "reviewer")) else "other"


def check_plan(plan: dict[str, Any], planned: dict[str, tuple[str, str | None]], session: tuple[str, str | None],
               used: dict[str, int], dispatches: list[str]) -> tuple[bool, bool, str]:
    """Whether the run followed the plan, whether the planned worker model did real work, and the reason."""
    lead, worker = planned["lead"], planned["worker"]
    one_model = plan["resolved_mode"] == "uniform" or worker == lead
    # When lead and worker share a family, only the effort tells a planned worker from a reviewer.
    asked = sum(same_family(worker, call) and (worker[0] != lead[0] or call[1] == worker[1]) for call in map(identity, dispatches))
    # On the level of the worker, the usage of the session itself cannot be told from that of a worker.
    on_worker = not one_model and same_family(worker, session) and (session[1] == worker[1] or worker[0] != lead[0])
    verified = bool(asked and used["worker"]) and not (one_model or on_worker or plan["worker"]["subagent_model"] == "inherit")
    lead_ran = same_family(lead, session) and not on_worker if session[0] else used["lead"]
    # The owner may open the conversation on a stronger model. That does not weaken the judgement stages.
    if not lead_ran and plan["lead"]["cli_model"] != "inherit" and (one_model or not stronger(session[0], lead[0])):
        return False, verified, f"主担当が計画した{plan['lead']['label']}で動いた記録がありません"
    if one_model:
        mixed = used["worker"] + used["other"]
        return not mixed, False, "同一モデルの計画に対して別のモデルが動いています" if mixed else "全工程が同じ系統のモデルで動いたことを確認"
    if plan["worker"]["subagent_model"] == "inherit":
        return True, False, "分担先が会話のモデルを引き継ぐ計画のため、実使用量だけを確認"
    if verified:
        return True, True, "計画した分担モデルの実使用量を確認"
    if used["worker"] and dispatches:  # An agent definition can name the model instead of the call.
        return True, False, "計画した分担モデルの使用量はありますが、それを指定した分担の記録がありません"
    if asked:
        return True, False, f"計画した分担モデルを指定した記録が{asked}件ありますが、その使用量は記録にありません"
    if dispatches:
        return False, False, f"分担{len(dispatches)}件の中に、計画した{plan['worker']['label']}を使ったものがありません"
    return False, False, "分担の記録がなく、主担当がすべての工程を実行しています"


def usage_warnings(plan: dict[str, Any] | None, planned: dict[str, tuple[str, str | None]], session: tuple[str, str | None],
                   rows: dict[str, dict[str, Any]]) -> list[str]:
    """Differences that do not break the plan but change how its numbers read."""
    found = []
    for key, row in rows.items():
        name = key.partition("@")[0]
        rate = normalize_rate_key(name)
        if row["api_equivalent_usd"] is None:
            found.append(f"`{name}`は料金が分からないため、換算使用量に含めていません")
        elif row["native_cost_usd"] is None and rate and not name.lower().startswith(rate) and re.search(r"\d", name):
            found.append(f"`{name}`の換算には`{rate}`の料金を使っています")
        if not plan:
            continue
        if row["role_tier"] == "other":
            found.append(f"計画にない`{name}`の使用量があります")
        versions = {re.sub(r"-(?:low|medium|high|xhigh)$", "", plan[role]["cli_model"]) for role in planned
                    if same_family(planned[role], identity(key))}
        if versions and row["role_tier"] in ("lead", "worker") and not any(
                name.startswith(version) or not re.search(r"\d", version) for version in versions):
            found.append(f"計画した`{'`、`'.join(sorted(versions))}`ではなく`{name}`が動きました")
    if plan and session[0] and not same_family(planned["lead"], session):
        found.append(f"主担当は計画した`{plan['lead']['cli_model']}`ではなく`{normalize_rate_key(session[0]) or session[0]}`で動きました")
    elif plan and session[1] and planned["lead"][1] and session[1] != planned["lead"][1]:
        found.append(f"主担当の強度は計画の`{planned['lead'][1]}`ではなく`{session[1]}`です")
    return found


def read_plan(work_dir: Path) -> tuple[dict[str, Any] | None, str]:
    """The saved plan, and whether its file is ok, missing or unreadable."""
    path = work_dir / "routing-plan.json"
    if not path.exists():
        return None, "missing"
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
        names = [plan["resolved_mode"], plan["lead"]["label"], plan["worker"]["label"], plan["worker"]["subagent_model"],
                 *(plan[role]["cli_model"] for role in ("lead", "worker", "reviewer"))]
    except (OSError, ValueError, LookupError, TypeError):
        return None, "unreadable"
    return (plan, "ok") if all(name and isinstance(name, str) for name in names) else (None, "unreadable")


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
    plan, plan_file = read_plan(work_dir)

    if runtime == "claude":
        parsed = parse_claude_stream(log_paths)
    elif runtime == "codex":
        parsed = parse_codex_rollouts(log_paths, codex_sessions_dir)
    else:
        parsed = parse_agy_transcripts(log_paths, agy_brain_root)

    dispatches = parsed["subagent_dispatches"]
    session = identity(parsed["session_model"] or "", parsed.get("session_effort"))
    planned = planned_models(plan, session)
    used = dict.fromkeys(("lead", "worker", "auxiliary", "other"), 0)
    model_rows: dict[str, dict[str, Any]] = {}
    for key, row in parsed["buckets"].items():
        usd = row["native_cost_usd"]
        if usd is None:
            usd = estimate_usd(key.partition("@")[0], row["uncached_input_tokens"], row["cached_input_tokens"],
                               row["cache_write_tokens"], row["output_tokens"], row["cache_write_1h_tokens"])
        role = classify_bucket_role(key, planned, session, dispatches)
        used[role] += row["total_tokens"]
        model_rows[key] = {**row, "role_tier": role, "api_equivalent_usd": None if usd is None else round(usd, 4)}
    total_tokens = sum(used.values())
    api_usd = parsed["native_total_cost_usd"]
    if api_usd is None:
        api_usd = round(sum(row["api_equivalent_usd"] or 0.0 for row in model_rows.values()), 4)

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

    # None stands for a comparison that could not be made. It is neither a match nor a mismatch.
    compliant, verified, note = ((None, False, "実使用量の記録がありません") if not total_tokens
                                 else check_plan(plan, planned, session, used, dispatches) if plan
                                 else (None, False, {"missing": "計画ファイルなしのため使用量集計のみ実施",
                                                     "unreadable": "`routing-plan.json`を読めないため使用量集計のみ実施"}[plan_file]))
    actual = {
        "schema_version": 1,
        "runtime": runtime,
        "resolved_mode": plan["resolved_mode"] if plan else "unknown",
        "plan_file": plan_file,
        "compliant": compliant,
        "compliance_note": note,
        "tier_delegation_verified": verified,
        "warnings": parsed["warnings"] + usage_warnings(plan, planned, session, model_rows),
        "session_model": parsed["session_model"],
        "wall_seconds": round(wall_seconds, 1) if wall_seconds is not None else parsed.get("duration_seconds"),
        "subagent_dispatches": dispatches,
        "models": model_rows,
        "totals": {
            "total_tokens": total_tokens,
            **{f"{role}_tokens": tokens for role, tokens in used.items()},
            "worker_token_share_pct": round(used["worker"] * 100.0 / total_tokens, 1) if total_tokens else 0.0,
            "api_equivalent_usd": api_usd,
            "api_equivalent_label_ja": f"API料金で${api_usd:.2f}相当の使用量",
        },
        "antigravity_quota": agy_quota_delta,
    }
    return actual


def render_usage_markdown(actual: dict[str, Any]) -> str:
    tot = actual["totals"]
    verdict = {True: "合格", False: "不一致", None: "未確認"}[actual["compliant"]]
    lines = [
        "# モデル実行証跡と使用量集計",
        "",
        f"- 実行環境：{actual['runtime']}",
        f"- 実行モード：{actual['resolved_mode']}",
        f"- 計画との一致：{verdict}・{actual['compliance_note']}",
        f"- 分担モデルの稼働：{'実使用量で確認済み' if actual['tier_delegation_verified'] else '未確認'}",
        f"- 所要時間：{actual['wall_seconds']}秒" if actual.get("wall_seconds") is not None else "- 所要時間：未計測",
        f"- 総トークン数：{tot['total_tokens']:,}トークン",
        f"- 中位分担モデルのトークン比率：{tot['worker_token_share_pct']}%",
        f"- 換算使用量：{tot['api_equivalent_label_ja']}",
        *(f"- 注意：{warning}" for warning in actual["warnings"]),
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
            "| モデルと強度 | 役割階層 | ターン数 | 非キャッシュ入力 | キャッシュ読取 | キャッシュ書込 | 出力トークン | 思考トークン | 合計トークン | 換算使用量 |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
    )
    for m_key, row in actual["models"].items():
        role_ja = {"lead": "上位判断", "worker": "中位収集", "auxiliary": "内蔵補助", "other": "その他"}[row["role_tier"]]
        usd = row["api_equivalent_usd"]
        lines.append(
            f"| {m_key} | {role_ja} | {row['turns']} | {row['uncached_input_tokens']:,} | {row['cached_input_tokens']:,} "
            f"| {row['cache_write_tokens']:,} | {row['output_tokens']:,} | {row['reasoning_output_tokens']:,} | {row['total_tokens']:,} "
            f"| {'料金不明' if usd is None else f'API料金で${usd:.2f}相当の使用量'} |"
        )
    lines.append("")
    return "\n".join(lines)


def cmd_plan(args: argparse.Namespace) -> int:
    runtime = detect_runtime() if args.runtime == "auto" else args.runtime
    settings, source = load_shared_settings(args.models_file)
    checked_providers = [runtime_to_provider(runtime), *(p for m in (args.lead_model, args.worker_model, args.review_model)
                                                         if (p := model_provider(m)))]
    for provider_name in dict.fromkeys(checked_providers):
        if reason := switched_off(settings, source, provider_name):
            sys.stderr.write(reason + "\n")
            return 2
    work_dir = Path(args.work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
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
    for warning in plan["warnings"]:
        sys.stderr.write(f"注意：{warning}\n")
    md = render_routing_markdown(plan)
    (work_dir / "routing-plan.md").write_text(md, encoding="utf-8")
    if args.json:
        sys.stdout.write(json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(md)
    return 0


def cmd_quota_gate(args: argparse.Namespace) -> int:
    settings, source = load_shared_settings(args.models_file)
    sys.stderr.write("".join(f"注意：{warning}\n" for warning in settings["_warnings"]))
    if reason := switched_off(settings, source, "gemini"):
        sys.stderr.write(reason + "\n")
        return 2
    if args.floor is None and re.search(r"設定ファイル`|`research`|geminiWeeklyFloor", "".join(settings["_warnings"])):
        sys.stderr.write("利用枠の下限を設定から読めないため停止しました。設定を直すか、--floorで指定してください。\n")
        return 2
    floor = args.floor if args.floor is not None else float(settings["research"]["geminiWeeklyFloor"])
    try:
        raw = Path(args.usage_file).read_text(encoding="utf-8") if args.usage_file else subprocess.run(
            ["agy", "-p", "/usage", "--output-format", "json"],
            capture_output=True, encoding="utf-8", timeout=30, check=True).stdout
        parsed = parse_agy_usage_json(raw)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"Antigravityの利用枠を取得できません。{type(exc).__name__}\n"
                         "agyの導入とPATHを確認するか、--usage-fileを指定してください。\n")
        return 2
    if args.save_to:
        Path(args.save_to).write_text(raw, encoding="utf-8")
    weekly = (parsed.get("gemini-weekly") or {}).get("remaining_fraction")
    five_h = (parsed.get("gemini-5h") or {}).get("remaining_fraction")
    ok = weekly is not None and weekly >= floor
    payload = {
        "ok": ok,
        "floor_fraction": floor,
        "weekly_remaining_fraction": weekly,
        "weekly_remaining_pct": round(weekly * 100, 3) if weekly is not None else None,
        "five_hour_remaining_pct": round(five_h * 100, 3) if five_h is not None else None,
        "reset_time": (parsed.get("gemini-weekly") or {}).get("reset_time"),
    }
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    if weekly is None:
        sys.stderr.write("Geminiの週間残枠が結果にありません。Antigravityの画面で残りを確かめてください。\n")
        return 2
    if not ok:
        others = "、".join(PROVIDER_NAMES[name] for name in usable_providers(settings) if name != "gemini")
        sys.stderr.write(f"Antigravity週間残枠が下限{floor * 100:.0f}%未満のため停止しました。"
                         + (f"ほかに使える環境は{others}です。" if others else "") + "\n")
        return 4
    return 0


def cmd_audit_usage(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    log_paths: list[Path] = []
    for pattern in map(os.path.expanduser, args.log):
        found = [pattern] if os.path.isfile(pattern) else [name for name in sorted(glob.glob(pattern)) if os.path.isfile(name)]
        if not found:
            sys.stderr.write(f"実行ログがありません：{pattern}\n")
            return 2
        log_paths.extend(map(Path, found))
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
    # A log without usage or a broken plan leaves nothing to check, which must not look like success.
    unchecked = not actual["totals"]["total_tokens"] or actual["plan_file"] == "unreadable"
    return 3 if unchecked or args.strict and not actual["compliant"] else 0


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
    p_plan.add_argument("--lead-effort", choices=EFFORTS, default=None)
    p_plan.add_argument("--worker-model", default=None)
    p_plan.add_argument("--worker-effort", choices=EFFORTS, default=None)
    p_plan.add_argument("--review-model", default=None)
    p_plan.add_argument("--review-effort", choices=EFFORTS, default=None)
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
    p_audit.add_argument("--log", action="append", required=True,
                         help="claude: stream-json output or ~/.claude/projects/<project>/<session>.jsonl; "
                              "codex: `codex exec --json` output or a rollout file; agy: transcript.jsonl")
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
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _core
    _core.ensure_utf8_stdio()
    sys.exit(main())
