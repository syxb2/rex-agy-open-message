#!/usr/bin/python3
"""Open the latest (or Nth latest) Antigravity CLI reply for a Rex pane in Markdown Preview."""

from __future__ import annotations

from datetime import datetime
import glob
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys

OUT_FILE = "/tmp/agy-preview.md"
APP_BUNDLE_ID = "sh.pluk.md-preview"
MAP_DIR = Path("/tmp/agy-rex-map")
BRAIN_DIR = Path.home() / ".gemini" / "antigravity-cli" / "brain"
REX_CANDIDATES = (
    "/opt/homebrew/bin/rex",
    "/usr/local/bin/rex",
    str(
        Path.home()
        / "Library/Application Support/com.superlogical.rex/RexServer/Versions/Current/Rex Server.app/Contents/MacOS/rex"
    ),
)
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
DB_PATH_RE = re.compile(r"/\.gemini/antigravity-cli/conversations/([0-9a-fA-F-]{36})\.db$")
AGY_NAMES = frozenset({"antigravity", "agy"})


def find_rex_bin() -> str | None:
    for candidate in REX_CANDIDATES:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return shutil.which("rex")


def prefer_full_transcript(path_str: str) -> Path | None:
    if not path_str:
        return None
    p = Path(path_str).expanduser()
    full_p = p.with_name("transcript_full.jsonl")
    if full_p.is_file() and full_p.stat().st_size > 0:
        return full_p
    if p.is_file():
        return p
    return None


def conv_id_to_transcript(conv_id: str) -> Path | None:
    if not conv_id or not UUID_RE.match(conv_id):
        return None
    logs_dir = BRAIN_DIR / conv_id.lower() / ".system_generated" / "logs"
    full_p = logs_dir / "transcript_full.jsonl"
    if full_p.is_file() and full_p.stat().st_size > 0:
        return full_p
    compact_p = logs_dir / "transcript.jsonl"
    if compact_p.is_file():
        return compact_p
    return None


def run_json(cmd: list[str], env: dict[str, str] | None = None, timeout: float = 2.0) -> dict | None:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            return None
        data = json.loads(proc.stdout)
        return data if isinstance(data, dict) else None
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None


def get_last_focused_rex_session() -> str | None:
    try:
        proc = subprocess.run(
            ["/usr/bin/defaults", "export", "com.superlogical.rex", "-"],
            capture_output=True,
            timeout=2,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            return None
        pl = plistlib.loads(proc.stdout)
    except (OSError, subprocess.SubprocessError, plistlib.InvalidFileException):
        return None

    raw = pl.get("Workspace.lastFocusedSession")
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        raw = raw.strip()
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    sid = parsed.get("sessionID")
                    return str(sid) if sid else None
            except json.JSONDecodeError:
                return None
        return raw or None
    if isinstance(raw, dict):
        sid = raw.get("sessionID")
        return str(sid) if sid else None
    return None


def get_focused_rex_block(rex_bin: str, clean_env: dict[str, str]) -> str | None:
    session_id = get_last_focused_rex_session()
    view = None
    if session_id:
        view = run_json([rex_bin, "api", "call", "-s", session_id, "session.view"], env=clean_env)

    if view is None:
        ls_data = run_json([rex_bin, "session", "ls", "--json"], env=clean_env)
        sessions = (ls_data or {}).get("sessions") or []
        if len(sessions) == 1 and sessions[0].get("session_id"):
            view = run_json(
                [rex_bin, "api", "call", "-s", sessions[0]["session_id"], "session.view"],
                env=clean_env,
            )

    if not view:
        return None

    windows = view.get("windows") or []
    if not windows:
        return None
    active_win_id = view.get("active_window_id")
    active_win = next(
        (w for w in windows if w.get("window_id") == active_win_id),
        windows[0],
    )
    focused_block = active_win.get("focused_block_id")
    return str(focused_block) if focused_block else None


def find_agy_pid_in_block(rex_bin: str, clean_env: dict[str, str], block_id: str) -> int | None:
    proc_info = run_json([rex_bin, "block", "call", "-b", block_id, "process"], env=clean_env)
    if not proc_info:
        return None

    candidates: list[dict] = []
    fg = proc_info.get("foreground")
    if isinstance(fg, dict):
        candidates.append(fg)
    ancestors = proc_info.get("ancestors")
    if isinstance(ancestors, list):
        candidates.extend(a for a in ancestors if isinstance(a, dict))

    for proc in candidates:
        name = str(proc.get("name") or "").lower()
        path = str(proc.get("path") or "").lower()
        if name in AGY_NAMES or path.endswith("/antigravity") or path.endswith("/agy"):
            pid = proc.get("pid")
            if isinstance(pid, int) and pid > 0:
                return pid
    return None


def find_live_conv_via_lsof(agy_pid: int) -> Path | None:
    try:
        proc = subprocess.run(
            ["/usr/sbin/lsof", "-Fn", "-p", str(agy_pid)],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if proc.returncode != 0 and not proc.stdout:
            return None
    except (OSError, subprocess.SubprocessError):
        return None

    for line in proc.stdout.splitlines():
        if not line.startswith("n"):
            continue
        m = DB_PATH_RE.search(line[1:])
        if m:
            transcript = conv_id_to_transcript(m.group(1))
            if transcript is not None:
                return transcript
    return None


def parse_rfc3339_ts(ts: str) -> float:
    if not ts:
        return 0.0
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def find_transcript_from_resume_records(
    rex_bin: str,
    clean_env: dict[str, str],
    block_id: str,
) -> tuple[float, Path] | None:
    data = run_json([rex_bin, "block", "call", "-b", block_id, "program_resume_records"], env=clean_env)
    records = (data or {}).get("records") or []
    if not records:
        return None

    chosen = [r for r in records if isinstance(r, dict) and r.get("chosen")]
    ordered = chosen + [r for r in records if isinstance(r, dict) and not r.get("chosen")]
    for rec in ordered:
        cmd = rec.get("command") or []
        if not isinstance(cmd, list):
            continue
        for i, token in enumerate(cmd[:-1]):
            if token == "--resume" and UUID_RE.match(str(cmd[i + 1])):
                transcript = conv_id_to_transcript(str(cmd[i + 1]))
                if transcript is not None:
                    return parse_rfc3339_ts(str(rec.get("reported_at") or "")), transcript
    return None


def find_transcript_from_map(block_id: str) -> tuple[float, Path] | None:
    safe_block = re.sub(r"[^A-Za-z0-9._-]", "_", block_id)
    map_file = MAP_DIR / f"{safe_block}.json"
    if not map_file.is_file():
        return None
    try:
        entry = json.loads(map_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    transcript = prefer_full_transcript(str(entry.get("transcript_path") or ""))
    if transcript is None:
        return None
    return float(entry.get("updated_at") or 0.0), transcript


def resolve_block_transcript(
    rex_bin: str,
    clean_env: dict[str, str],
    block_id: str,
) -> tuple[Path | None, str | None]:
    agy_pid = find_agy_pid_in_block(rex_bin, clean_env, block_id)
    if agy_pid is None:
        return None, "No Antigravity CLI running in the focused Rex pane."

    live_path = find_live_conv_via_lsof(agy_pid)
    if live_path is not None:
        return live_path, None

    candidates: list[tuple[float, Path]] = []
    mapped = find_transcript_from_map(block_id)
    if mapped is not None:
        candidates.append(mapped)
    resumed = find_transcript_from_resume_records(rex_bin, clean_env, block_id)
    if resumed is not None:
        candidates.append(resumed)

    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1], None

    return None, "No active Antigravity conversation in the focused Rex pane."


def resolve_latest_transcript() -> Path | None:
    pattern_full = os.path.expanduser(
        "~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript_full.jsonl"
    )
    candidates = [Path(f) for f in glob.glob(pattern_full)]
    if not candidates:
        pattern_compact = os.path.expanduser(
            "~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl"
        )
        candidates = [Path(f) for f in glob.glob(pattern_compact)]

    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def extract_replies(transcript_path: Path) -> list[str]:
    final_replies: list[str] = []
    all_replies: list[str] = []

    with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("type") != "PLANNER_RESPONSE":
                continue
            content = (obj.get("content") or "").strip()
            if not content:
                continue
            all_replies.append(content)
            if not obj.get("tool_calls"):
                final_replies.append(content)

    return final_replies if final_replies else all_replies


def parse_args(argv: list[str]) -> tuple[str | None, str]:
    block_id: str | None = None
    positional: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--block":
            if i + 1 >= len(argv):
                return block_id, "__MISSING_BLOCK__"
            block_id = argv[i + 1].strip()
            i += 2
            continue
        if arg.startswith("--block="):
            block_id = arg.split("=", 1)[1].strip()
            i += 1
            continue
        positional.append(arg)
        i += 1

    raw_n = positional[0].strip() if positional else ""
    if len(positional) > 1:
        raw_n = " ".join(positional).strip()
    return block_id, raw_n


def main() -> int:
    block_id, raw_arg = parse_args(sys.argv[1:])
    if raw_arg == "__MISSING_BLOCK__":
        print("Missing value for --block.")
        return 1

    if raw_arg == "":
        index = 1
    elif re.fullmatch(r"[1-9]\d*", raw_arg):
        index = int(raw_arg)
    else:
        print("Invalid argument: expected a positive integer (e.g. 2).")
        return 1

    transcript: Path | None = None
    rex_bin = find_rex_bin()
    clean_env = os.environ.copy()
    clean_env.pop("REX_BLOCK", None)

    if block_id:
        if not rex_bin:
            print("Rex CLI not found.")
            return 1
        transcript, err = resolve_block_transcript(rex_bin, clean_env, block_id)
        if err:
            print(err)
            return 1
    elif rex_bin:
        focused_block = get_focused_rex_block(rex_bin, clean_env)
        if focused_block:
            transcript, err = resolve_block_transcript(rex_bin, clean_env, focused_block)
            if err:
                print(err)
                return 1

    if transcript is None:
        transcript = resolve_latest_transcript()

    if transcript is None or not transcript.is_file():
        print("Transcript file not found.")
        return 1

    replies = extract_replies(transcript)
    total = len(replies)
    if total == 0:
        print("No assistant responses available.")
        return 1

    if index > total:
        msg = "Only 1 response available." if total == 1 else f"Only {total} responses available."
        print(msg)
        return 1

    target_reply = replies[-index]
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        f.write(target_reply.rstrip() + "\n")

    if os.environ.get("AGY_MDP_NO_OPEN") != "1":
        proc = subprocess.run(
            ["/usr/bin/open", "-b", APP_BUNDLE_ID, OUT_FILE],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
            print(f"Failed to open Markdown Preview: {err}")
            return 1

    print(f"Opened response #{index} of {total} in Markdown Preview.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
