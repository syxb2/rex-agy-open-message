#!/usr/bin/python3
"""Open the latest (or Nth latest) Antigravity CLI reply for a Rex pane in the default Markdown app."""

from __future__ import annotations

import ctypes
from datetime import datetime
import glob
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import urllib.parse

OUT_FILE = "/tmp/agy-message.md"
MAP_DIR = Path("/tmp/agy-rex-map")
BRAIN_DIR = Path.home() / ".gemini" / "antigravity-cli" / "brain"
CONVERSATIONS_DIR = Path.home() / ".gemini" / "antigravity-cli" / "conversations"
REX_CANDIDATES = (
    "/opt/homebrew/bin/rex",
    "/usr/local/bin/rex",
    str(
        Path.home()
        / "Library/Application Support/com.superlogical.rex/RexServer/Versions/Current/Rex Server.app/Contents/MacOS/rex"
    ),
)
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
PRESENCE_LOCK_RE = re.compile(r"/\.gemini/antigravity-cli/presence/([0-9a-fA-F-]{36})\.lock$")
DB_PATH_RE = re.compile(r"/\.gemini/antigravity-cli/conversations/([0-9a-fA-F-]{36})\.db$")
BRAIN_PATH_RE = re.compile(r"/\.gemini/antigravity-cli/brain/([0-9a-fA-F-]{36})(?:/|$)")
AGY_NAMES = frozenset({"antigravity", "agy"})

Source = tuple[str, Path]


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
    if p.is_file() and p.stat().st_size > 0:
        return p
    return None


def conv_id_to_source(conv_id: str) -> Source | None:
    if not conv_id or not UUID_RE.match(conv_id):
        return None
    cid = conv_id.lower()
    logs_dir = BRAIN_DIR / cid / ".system_generated" / "logs"

    full_p = logs_dir / "transcript_full.jsonl"
    if full_p.is_file() and full_p.stat().st_size > 0:
        return ("jsonl", full_p)

    db_p = CONVERSATIONS_DIR / f"{cid}.db"
    if db_p.is_file() and db_p.stat().st_size > 0:
        return ("sqlite", db_p)

    compact_p = logs_dir / "transcript.jsonl"
    if compact_p.is_file() and compact_p.stat().st_size > 0:
        return ("jsonl", compact_p)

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


def _append_unique(items: list[str], seen: set[str], value: str) -> None:
    lowered = value.lower()
    if lowered not in seen:
        seen.add(lowered)
        items.append(lowered)


def find_live_conv_via_lsof(agy_pid: int) -> Source | None:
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

    presence_ids: list[str] = []
    db_ids: list[str] = []
    brain_ids: list[str] = []
    seen_presence: set[str] = set()
    seen_db: set[str] = set()
    seen_brain: set[str] = set()

    for line in proc.stdout.splitlines():
        if not line.startswith("n"):
            continue
        target = line[1:]
        m_presence = PRESENCE_LOCK_RE.search(target)
        if m_presence:
            _append_unique(presence_ids, seen_presence, m_presence.group(1))
            continue
        m_db = DB_PATH_RE.search(target)
        if m_db:
            _append_unique(db_ids, seen_db, m_db.group(1))
            continue
        m_brain = BRAIN_PATH_RE.search(target)
        if m_brain:
            _append_unique(brain_ids, seen_brain, m_brain.group(1))

    for cid in presence_ids + db_ids + brain_ids:
        source = conv_id_to_source(cid)
        if source is not None:
            return source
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
) -> tuple[float, Source] | None:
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
                source = conv_id_to_source(str(cmd[i + 1]))
                if source is not None:
                    return parse_rfc3339_ts(str(rec.get("reported_at") or "")), source
    return None


def find_transcript_from_map(block_id: str) -> tuple[float, Source] | None:
    safe_block = re.sub(r"[^A-Za-z0-9._-]", "_", block_id)
    map_file = MAP_DIR / f"{safe_block}.json"
    if not map_file.is_file():
        return None
    try:
        entry = json.loads(map_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    updated_at = float(entry.get("updated_at") or 0.0)
    transcript = prefer_full_transcript(str(entry.get("transcript_path") or ""))
    if transcript is not None:
        return updated_at, ("jsonl", transcript)

    source = conv_id_to_source(str(entry.get("conversation_id") or ""))
    if source is not None:
        return updated_at, source
    return None


def read_proc_env(pid: int) -> dict[str, str]:
    """Read NUL-delimited environment variables of a macOS process via KERN_PROCARGS2."""
    try:
        libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        mib = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN = 1, KERN_PROCARGS2 = 49
        size = ctypes.c_size_t(0)
        if libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or size.value <= 4:
            return {}
        buf = ctypes.create_string_buffer(size.value + 1024)
        buf_size = ctypes.c_size_t(len(buf))
        if libc.sysctl(mib, 3, buf, ctypes.byref(buf_size), None, 0) != 0 or buf_size.value <= 4:
            return {}

        raw = buf.raw[: buf_size.value]
        argc = struct.unpack_from("<i", raw, 0)[0]
        if argc < 0:
            return {}
        pos = 4
        nul = raw.find(b"\x00", pos)
        if nul < 0:
            return {}
        pos = nul
        while pos < len(raw) and raw[pos] == 0:
            pos += 1
        for _ in range(argc):
            nul = raw.find(b"\x00", pos)
            if nul < 0:
                return {}
            pos = nul + 1

        env: dict[str, str] = {}
        while pos < len(raw):
            if raw[pos] == 0:
                pos += 1
                continue
            nul = raw.find(b"\x00", pos)
            if nul < 0:
                entry = raw[pos:]
                pos = len(raw)
            else:
                entry = raw[pos:nul]
                pos = nul + 1
            eq = entry.find(b"=")
            if eq > 0:
                key = entry[:eq].decode("utf-8", errors="replace")
                val = entry[eq + 1 :].decode("utf-8", errors="replace")
                env[key] = val
        return env
    except Exception:
        return {}


def resolve_block_transcript(
    rex_bin: str,
    clean_env: dict[str, str],
    block_id: str,
) -> tuple[Source | None, int | None, str | None]:
    agy_pid = find_agy_pid_in_block(rex_bin, clean_env, block_id)
    if agy_pid is None:
        return None, None, "No Antigravity CLI running in the focused Rex pane."

    live_source = find_live_conv_via_lsof(agy_pid)
    if live_source is not None:
        return live_source, agy_pid, None

    candidates: list[tuple[float, Source]] = []
    mapped = find_transcript_from_map(block_id)
    if mapped is not None:
        candidates.append(mapped)
    resumed = find_transcript_from_resume_records(rex_bin, clean_env, block_id)
    if resumed is not None:
        candidates.append(resumed)

    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1], agy_pid, None

    return None, agy_pid, "No active Antigravity conversation in the focused Rex pane."


def resolve_latest_source() -> Source | None:
    candidates: list[tuple[float, Source]] = []

    pattern_full = os.path.expanduser(
        "~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript_full.jsonl"
    )
    for f in glob.glob(pattern_full):
        p = Path(f)
        if p.is_file() and p.stat().st_size > 0:
            candidates.append((p.stat().st_mtime, ("jsonl", p)))

    if CONVERSATIONS_DIR.is_dir():
        for db in CONVERSATIONS_DIR.glob("*.db"):
            if db.is_file() and db.stat().st_size > 0 and UUID_RE.match(db.stem):
                candidates.append((db.stat().st_mtime, ("sqlite", db)))

    if not candidates:
        pattern_compact = os.path.expanduser(
            "~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl"
        )
        for f in glob.glob(pattern_compact):
            p = Path(f)
            if p.is_file() and p.stat().st_size > 0:
                candidates.append((p.stat().st_mtime, ("jsonl", p)))

    if not candidates:
        return None
    return max(candidates, key=lambda item: item[0])[1]


def extract_replies_from_jsonl(transcript_path: Path) -> list[str]:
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


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    res = 0
    shift = 0
    end = len(buf)
    while pos < end:
        b = buf[pos]
        pos += 1
        res |= (b & 0x7F) << shift
        if not (b & 0x80):
            return res, pos
        shift += 7
        if shift > 63:
            raise ValueError("Varint overflow")
    raise ValueError("Truncated varint")


def _parse_pb_fields(buf: bytes) -> list[tuple[int, int, object]]:
    pos = 0
    end = len(buf)
    fields: list[tuple[int, int, object]] = []
    while pos < end:
        tag, pos = _read_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 7
        if wire_type == 0:
            val, pos = _read_varint(buf, pos)
        elif wire_type == 1:
            if pos + 8 > end:
                raise ValueError("Truncated 64-bit field")
            val = buf[pos : pos + 8]
            pos += 8
        elif wire_type == 2:
            length, pos = _read_varint(buf, pos)
            if length < 0 or pos + length > end:
                raise ValueError("Truncated length-delimited field")
            val = buf[pos : pos + length]
            pos += length
        elif wire_type == 5:
            if pos + 4 > end:
                raise ValueError("Truncated 32-bit field")
            val = buf[pos : pos + 4]
            pos += 4
        else:
            raise ValueError(f"Unsupported protobuf wire type: {wire_type}")
        fields.append((field_num, wire_type, val))
    return fields


def _open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    wal_path = db_path.with_name(db_path.name + "-wal")
    quoted = urllib.parse.quote(str(db_path))
    uri = f"file:{quoted}?mode=ro" if wal_path.exists() else f"file:{quoted}?mode=ro&immutable=1"

    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(uri, uri=True, timeout=1.0)
        con.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        return con
    except sqlite3.OperationalError:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass
        con = sqlite3.connect(str(db_path), timeout=1.0)
        con.execute("PRAGMA query_only = ON")
        return con


def extract_replies_from_sqlite(db_path: Path) -> list[str]:
    final_replies: list[str] = []
    all_replies: list[str] = []
    con: sqlite3.Connection | None = None
    try:
        con = _open_sqlite_readonly(db_path)
        rows = con.execute("SELECT step_payload FROM steps WHERE step_type = 15 ORDER BY idx")
        for (blob,) in rows:
            if not blob:
                continue
            try:
                top = _parse_pb_fields(bytes(blob))
                planner_bytes: bytes | None = None
                for field_num, wire_type, val in top:
                    if field_num == 20 and wire_type == 2 and isinstance(val, bytes):
                        planner_bytes = val
                        break
                if not planner_bytes:
                    continue

                raw_response = ""
                modified_response = ""
                has_tool_calls = False
                for sub_num, sub_wire, sub_val in _parse_pb_fields(planner_bytes):
                    if sub_wire != 2 or not isinstance(sub_val, bytes):
                        continue
                    if sub_num == 1:
                        raw_response = sub_val.decode("utf-8", errors="replace").strip()
                    elif sub_num == 8:
                        modified_response = sub_val.decode("utf-8", errors="replace").strip()
                    elif sub_num == 7:
                        has_tool_calls = True
            except ValueError:
                continue

            content = modified_response or raw_response
            if not content:
                continue
            all_replies.append(content)
            if not has_tool_calls:
                final_replies.append(content)
    except (sqlite3.Error, OSError):
        return []
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass

    return final_replies if final_replies else all_replies


def extract_replies(source: Source) -> list[str]:
    kind, path = source
    if kind == "sqlite":
        return extract_replies_from_sqlite(path)
    return extract_replies_from_jsonl(path)


def resolve_target_app(cli_app: str | None, agy_pid: int | None) -> str:
    if cli_app and cli_app.strip():
        return cli_app.strip()
    env_app = (os.environ.get("AGY_OPEN_MESSAGE_APP") or "").strip()
    if env_app:
        return env_app
    if agy_pid is not None:
        proc_app = (read_proc_env(agy_pid).get("AGY_OPEN_MESSAGE_APP") or "").strip()
        if proc_app:
            return proc_app
    return ""


def build_open_cmd(file_path: str, app_name: str = "") -> tuple[list[str], str]:
    app = app_name.strip()
    if not app:
        return ["/usr/bin/open", file_path], "default Markdown app"
    if "/" not in app and "." in app and not app.lower().endswith(".app"):
        return ["/usr/bin/open", "-b", app, file_path], app
    return ["/usr/bin/open", "-a", app, file_path], app


def parse_args(argv: list[str]) -> tuple[str | None, str | None, str]:
    block_id: str | None = None
    app_name: str | None = None
    positional: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--block":
            if i + 1 >= len(argv):
                return block_id, app_name, "__MISSING_BLOCK__"
            block_id = argv[i + 1].strip()
            i += 2
            continue
        if arg.startswith("--block="):
            block_id = arg.split("=", 1)[1].strip()
            i += 1
            continue
        if arg == "--app":
            if i + 1 >= len(argv):
                return block_id, app_name, "__MISSING_APP__"
            app_name = argv[i + 1].strip()
            i += 2
            continue
        if arg.startswith("--app="):
            app_name = arg.split("=", 1)[1].strip()
            i += 1
            continue
        positional.append(arg)
        i += 1

    raw_n = positional[0].strip() if positional else ""
    if len(positional) > 1:
        raw_n = " ".join(positional).strip()
    return block_id, app_name, raw_n


def main() -> int:
    block_id, cli_app, raw_arg = parse_args(sys.argv[1:])
    if raw_arg == "__MISSING_BLOCK__":
        print("Missing value for --block.")
        return 1
    if raw_arg == "__MISSING_APP__":
        print("Missing value for --app.")
        return 1

    if raw_arg == "":
        index = 1
    elif re.fullmatch(r"[1-9]\d*", raw_arg):
        index = int(raw_arg)
    else:
        print("Invalid argument: expected a positive integer (e.g. 2).")
        return 1

    source: Source | None = None
    agy_pid: int | None = None
    rex_bin = find_rex_bin()
    clean_env = os.environ.copy()
    for var_name in ("REX_BLOCK", "REX_SESSION", "REX_WINDOW"):
        clean_env.pop(var_name, None)

    if block_id:
        if not rex_bin:
            print("Rex CLI not found.")
            return 1
        source, agy_pid, err = resolve_block_transcript(rex_bin, clean_env, block_id)
        if err:
            print(err)
            return 1
    elif rex_bin:
        focused_block = get_focused_rex_block(rex_bin, clean_env)
        if focused_block:
            source, agy_pid, err = resolve_block_transcript(rex_bin, clean_env, focused_block)
            if err:
                print(err)
                return 1

    if source is None:
        source = resolve_latest_source()

    if source is None or not source[1].is_file():
        print("Conversation transcript not found.")
        return 1

    replies = extract_replies(source)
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

    target_app = resolve_target_app(cli_app, agy_pid)
    open_cmd, target_label = build_open_cmd(OUT_FILE, target_app)
    if os.environ.get("AGY_OPEN_MESSAGE_NO_OPEN") != "1":
        proc = subprocess.run(
            open_cmd,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
            print(f"Failed to open Markdown file: {err}")
            return 1

    print(f"Opened response #{index} of {total} in {target_label}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
