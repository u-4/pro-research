"""Run an installed browser without a window. It uses an empty profile of its own, never the reader's."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess

FLAGS = ("--headless=new", "--disable-gpu", "--no-first-run", "--disable-background-networking", "--disable-extensions",
         "--disable-sync",
         # Without these two, Chrome on a Mac can ask on screen for the login keychain's password.
         "--use-mock-keychain", "--password-store=basic")
MISSING = "画像の作成にはChrome、Edge、Chromiumのいずれかが必要です。HTMLは作れます"
# What a browser prints when another sandbox around it does not let it set up its own (ignoring non-fatal WARNING lines).
OUTER_SANDBOX = re.compile(
    rb"(?:no usable|failed to [^\r\n]{0,40}|setuid|without --no-)[\s_-]*sandbox"
    rb"|sandbox[\s_-]+initialization[\s_-]+failed"
    rb"|MachPortRendezvous|Permission denied \(1100\)"
    rb"|Failed to move to new namespace|zygote|Trace/BPT trap|Running as root",
    re.I,
)


def browser():
    candidates = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "msedge",
                  "chrome", "microsoft-edge", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "/opt/google/chrome/chrome"]
    for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if root := os.environ.get(key):
            candidates.extend(str(Path(root) / path) for path in (
                "Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"))
    for name in candidates:
        if path := shutil.which(name):
            return path
    for root in (Path("/ms-playwright"), Path.home() / ".cache/ms-playwright", Path("/opt/pw-browsers")):
        for pattern in ("chromium*/chrome-linux*/chrome", "chromium*/chrome-linux*/headless_shell",
                        "chromium*/chrome-headless-shell-linux*/chrome-headless-shell"):
            for path in sorted(root.glob(pattern), reverse=True):
                if path.is_file() and os.access(path, os.X_OK):
                    return str(path)
    return None


def launches(chrome, folder):
    """The two ways to start it, in the order to try them. Ask may_drop_sandbox() before the second."""
    yield [chrome, *FLAGS, f"--user-data-dir={folder / 'browser'}"]
    # Outer OS sandboxes (e.g. macOS Seatbelt / exebox) block nested Chromium sandbox creation.
    yield [chrome, *FLAGS, "--no-sandbox", "--disable-crash-reporter", f"--user-data-dir={folder / 'browser-outer-sandbox'}"]


def may_drop_sandbox(stderr):
    """Whether a start that failed may be tried again without the browser's own sandbox, given what it printed."""
    fatal_lines = b"\n".join(
        line for line in (stderr or b"").splitlines()
        if not re.search(rb"(?:^|[:\s\[])warning[:\]]", line, re.I)
    )
    return bool(OUTER_SANDBOX.search(fatal_lines))


def open_page(page, folder, *options, usable, timeout=60):
    """Open a page made in the temporary folder and return what usable() makes of the finished run, or raise when that never worked."""
    if page.is_symlink() or not page.is_file() or not page.resolve().is_relative_to(folder.resolve()):
        raise ValueError("ブラウザーで開けるのは、一時フォルダの中に作ったページだけです")
    chrome = browser()
    if not chrome:
        raise ValueError(MISSING)
    problem, said = None, b""
    for command in launches(chrome, folder):
        if "--no-sandbox" in command and not may_drop_sandbox(said):
            break
        try:
            run = subprocess.run([*command, "--hide-scrollbars", *options, page.as_uri()], capture_output=True, timeout=timeout)
            said = run.stderr
            if (result := usable(run)) is not None:
                return result
        except (OSError, subprocess.SubprocessError) as exc:
            problem, said = exc, getattr(exc, "stderr", None) or said
    raise ValueError("ブラウザーでページを開けませんでした。ブラウザーの更新中でないかを確かめて、もう一度実行してください") from problem
