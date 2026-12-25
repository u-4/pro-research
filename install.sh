#!/usr/bin/env bash
# The installer also works as a standalone download. No elevated privileges.
set -eu
exec python3 -I -B -X utf8 - "$0" "$@" <<'PYTHON'
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

if sys.version_info < (3, 10):
    sys.exit(f"Python 3.10以上が必要です。今のpython3は{sys.version.split()[0]}（{sys.executable}）です。")
os.umask(0o077)
os.environ["GIT_TERMINAL_PROMPT"] = "0"
home = Path.home()
config = home / ".config/pro-research"
record = config / "installation.json"
label = "local.pro-research.auto-update"
agents = Path(os.environ.get("PRO_RESEARCH_LAUNCHAGENTS_DIR") or home / "Library/LaunchAgents")
plist = agents / (label + ".plist")
launch = sys.platform == "darwin" and os.environ.get("PRO_RESEARCH_SKIP_LAUNCHCTL") != "1"
domain = f"gui/{os.getuid()}"
repo_url = os.environ.get("PRO_RESEARCH_REPO_URL") or "https://github.com/u-4/pro-research.git"
override = os.environ.get("PRO_RESEARCH_INSTALL_DIR")
default = home / ".local/share/pro-research"
script_dir = Path(sys.argv[1]).resolve().parent
targets = {
    "gemini": home / ".gemini/config/skills/pro-research",
    "codex": home / ".codex/skills/pro-research",
    "agents": home / ".agents/skills/pro-research",
    "claude": home / ".claude/skills/pro-research",
}


def load(path):
    if path.is_symlink():
        raise ValueError(f"リンクの設定ファイルは変更できません {path}")
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"設定を確認してください {path}")
    return data


def save(path, data):
    if path.is_symlink():
        raise ValueError(f"既存リンクを保護しました {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, dict):
        data = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def identity(path):
    info = path.lstat()
    return [info.st_dev, info.st_ino, info.st_ctime_ns]


def owns_plist(state):
    saved = state.get("plist") or [None]
    return (plist.is_file() and not plist.is_symlink() and saved[0] == str(plist)
            and saved[-1] == hashlib.sha256(plist.read_bytes()).hexdigest())


def loaded():
    return subprocess.run(["launchctl", "print", f"{domain}/{label}"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def enable_updates(root, state):
    git = shutil.which("git")
    command = [git, "-C", str(root), "pull", "--ff-only"]
    if sys.platform != "darwin" and "PRO_RESEARCH_LAUNCHAGENTS_DIR" not in os.environ:
        cron = "15 9 * * * GIT_TERMINAL_PROMPT=0 " + shlex.join(command).replace("%", r"\%") + " >/dev/null 2>&1"
        print("Linuxでは crontab -e で次の行を1回だけ登録してください。\n" + cron)
        state["cron"] = cron
        save(record, state)
        return
    if not owns_plist(state):
        if plist.exists() or plist.is_symlink() or (launch and loaded()):
            print(f"警告：既存の自動更新設定を保護しました {plist}", file=sys.stderr)
            return
        save(plist, plistlib.dumps(dict(Label=label, ProgramArguments=command, RunAtLoad=True,
                                        StartInterval=86400, EnvironmentVariables={"GIT_TERMINAL_PROMPT": "0"},
                                        StandardOutPath="/dev/null", StandardErrorPath="/dev/null")))
        state["plist"] = [str(plist), identity(plist), hashlib.sha256(plist.read_bytes()).hexdigest()]
        save(record, state)
    if launch and not loaded():
        subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True)


def uninstall(root, state):
    if not state:
        return
    if owns_plist(state):
        if launch and loaded():
            subprocess.run(["launchctl", "bootout", domain, str(plist)], check=True)
        plist.unlink()
    if "cron" in state:
        print("crontabに登録した場合は次の行を外してください。\n" + state["cron"])
    for key, link in targets.items():
        if key in state.get("links", {}) and link.is_symlink() and link.readlink() == root / "skills/pro-research":
            link.unlink()
    record.unlink()
    print("管理対象のリンクと自動更新設定を解除しました。")
    if kept := [str(p) for p in (*targets.values(), plist) if p.exists() or p.is_symlink()]:
        print("警告：導入時の内容と一致しないため残しました\n" + "\n".join(kept), file=sys.stderr)


def install():
    parser = argparse.ArgumentParser(prog="install.sh")
    parser.add_argument("--codex-plan", choices=("plus", "pro"))
    parser.add_argument("--gemini-plan", choices=("pro_ultra", "plus_free"))
    parser.add_argument("--claude-plan", choices=("pro", "max"))
    parser.add_argument("--with-claude", action="store_true")
    parser.add_argument("--auto-update", action="store_true")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--update", action="store_true")
    action.add_argument("--uninstall", action="store_true")
    args = parser.parse_args(sys.argv[2:])
    if args.update and (args.codex_plan or args.gemini_plan or args.claude_plan or args.with_claude or args.auto_update):
        parser.error("--updateは単独で指定してください。プランや自動更新の設定は--updateを外して実行します")
    state = load(record)
    own = (script_dir / ".git").exists() and (script_dir / "skills/pro-research/SKILL.md").is_file()
    root = Path(override or state.get("root") or (script_dir if own else default)).expanduser().absolute()
    if state and state.get("root") != str(root):
        raise ValueError("別の導入先が登録されています。先に元の導入先で解除してください。")
    if args.uninstall:
        uninstall(root, state)
        return
    if root.is_symlink():
        raise ValueError(f"別の導入先を指定してください {root}")
    skill = root / "skills/pro-research"
    if (root / ".git").exists():
        remote = subprocess.check_output(["git", "-C", root, "remote", "get-url", "origin"],
                                         encoding="utf-8").strip()
        if remote != repo_url and not (own and root == script_dir and not os.environ.get("PRO_RESEARCH_REPO_URL")):
            raise ValueError("既存のGit作業場所の取得元が違います。")
        if skill.is_symlink() or not (skill / "SKILL.md").is_file():
            raise ValueError("既存の作業場所にスキルがありません。")
        subprocess.run(["git", "-C", root, "pull", "--ff-only"], check=True)
    elif args.update:
        raise ValueError("更新対象がありません。先に導入してください。")
    else:
        subprocess.run(["git", "clone", "--", repo_url, root], check=True)
    if (root / "skills").is_symlink() or skill.is_symlink() or (skill / "SKILL.md").is_symlink():
        raise ValueError("取得したスキルのリンクを確認してください。")
    header = (skill / "SKILL.md").read_text(encoding="utf-8")
    version = re.search(r'(?m)^  version: "([0-9.]+)"', header)
    if not version or "\nname: pro-research\n" not in header:
        raise ValueError("スキル名または版番号が不明です。")
    print("pro-research v" + version[1])
    if args.update:
        return
    plans = {k: v for k, v in dict(codex=args.codex_plan, gemini=args.gemini_plan, claude=args.claude_plan).items() if v}
    if plans:
        models = config / "models.json"
        data = load(models)
        if not isinstance(data.setdefault("plans", {}), dict):
            raise ValueError("models.jsonのplans欄を確認してください。")
        data["plans"].update(plans)
        save(models, data)
    state["root"] = str(root)
    links = state.setdefault("links", {})
    save(record, state)
    for key, link in targets.items():
        if key == "claude" and not (args.with_claude or (home / ".claude").is_dir()):
            continue
        if link.is_symlink() and link.readlink() == skill:
            continue
        if link.exists() or link.is_symlink():
            print(f"警告：既存の場所を保護し、スキップしました {link}", file=sys.stderr)
            continue
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(skill, target_is_directory=True)
        links[key] = identity(link)
        save(record, state)
        print(f"{link} -> {skill}")
    if args.auto_update:
        enable_updates(root, state)


try:
    install()
except (ValueError, OSError, subprocess.CalledProcessError) as exc:
    sys.exit(f"導入処理を停止しました。{exc}")
PYTHON
