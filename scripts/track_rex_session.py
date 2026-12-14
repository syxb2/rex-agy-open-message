#!/usr/bin/env python3
"""Silently maps the owning Rex block to the active Antigravity CLI transcript."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

MAP_DIR = Path("/tmp/agy-rex-map")


def is_subagent(conv_id: str, payload: dict) -> bool:
    """Return True when the conversation is a child/subagent session."""
    art = payload.get("artifactDirectoryPath")
    app_dir = (
        Path(art).parent.parent
        if isinstance(art, str) and Path(art).parent.name == "brain"
        else Path.home() / ".gemini" / "antigravity-cli"
    )
    db = app_dir / "conversation_summaries.db"
    try:
        if not db.exists():
            return False
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=0.5) as con:
            row = con.execute(
                "SELECT parent_conversation_id, nesting_depth "
                "FROM conversation_summaries WHERE conversation_id = ?",
                (conv_id,),
            ).fetchone()
            if row and (row[0] or int(row[1] or 0) > 0):
                return True
    except (OSError, sqlite3.Error, ValueError, TypeError):
        pass
    return False


def track_session(payload: dict) -> None:
    if payload.get("hookEventName") == "PreInvocation" and payload.get("invocationNum", 0) != 0:
        return

    block_id = (os.environ.get("REX_BLOCK") or "").strip()
    if not block_id:
        return

    conv_id = str(payload.get("conversationId") or "").strip()
    transcript_path = str(payload.get("transcriptPath") or "").strip()
    if not conv_id or not transcript_path:
        return

    if is_subagent(conv_id, payload):
        return

    MAP_DIR.mkdir(parents=True, exist_ok=True)
    safe_block = re.sub(r"[^A-Za-z0-9._-]", "_", block_id)
    target = MAP_DIR / f"{safe_block}.json"
    tmp_target = MAP_DIR / f".{safe_block}.{os.getpid()}.tmp"

    data = {
        "block_id": block_id,
        "conversation_id": conv_id,
        "transcript_path": transcript_path,
        "updated_at": time.time(),
    }
    tmp_target.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_target, target)


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if isinstance(payload, dict):
            track_session(payload)
    except Exception:
        pass
    sys.stdout.write("{}\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
