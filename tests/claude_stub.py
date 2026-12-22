#!/usr/bin/env python3
"""Stub Claude Code / cleon CLI for tests/test_claude_code_provider.py.

Speaks a minimal `-p` stream-json protocol over stdout. Settings travel in
CODEX_STUB-style env loaded by the wrapper script (CLAUDE_STUB_MODE,
CLAUDE_STUB_LOG). Never a real Claude or network call.
"""

from __future__ import annotations

import json
import os
import sys

MODE = os.environ.get("CLAUDE_STUB_MODE", "lines")
LOG = os.environ.get("CLAUDE_STUB_LOG", "")


def log(entry: dict) -> None:
    if not LOG:
        return
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def main(argv: list[str]) -> int:
    env_keys = sorted(k for k in os.environ if k not in ("CLAUDE_STUB_MODE", "CLAUDE_STUB_LOG"))
    log(
        {
            "argv": argv[1:],
            "env": env_keys,
            "CLAUDE_CONFIG_DIR": os.environ.get("CLAUDE_CONFIG_DIR"),
            "path": os.environ.get("PATH", ""),
            "cwd": os.getcwd(),
        }
    )

    # Legacy: cleon @account … → strip the account tag (Freefall now invokes claude directly).
    if argv[1:2] and argv[1].startswith("@"):
        argv = [argv[0], *argv[2:]]

    if argv[1:3] == ["auth", "status"]:
        if MODE == "signed-out":
            print(json.dumps({"loggedIn": False}))
            return 1
        if MODE == "auth-garbage":
            print("not json")
            return 0
        print(json.dumps({"loggedIn": True, "authMethod": "claude.ai"}))
        return 0

    if "-p" not in argv and "--print" not in argv:
        print("stub: expected -p", file=sys.stderr)
        return 2

    # Record lockdown flags for tests.
    log({"flags": argv[1:], "in": sys.stdin.read() if not sys.stdin.isatty() else ""})

    if MODE == "hang":
        import time

        time.sleep(30)
        return 0

    if MODE == "fail":
        print(json.dumps({"type": "result", "is_error": True, "result": "not signed in"}), flush=True)
        return 1

    if MODE == "text-result":
        # No stream_event deltas: only a final result.
        print(
            json.dumps(
                {
                    "type": "result",
                    "is_error": False,
                    "result": 'press cmd+t\ndone "opened a new Safari tab"',
                    "usage": {"input_tokens": 100, "output_tokens": 20},
                }
            ),
            flush=True,
        )
        return 0

    # Default: stream text deltas then a result.
    for chunk in ['press cmd+t\n', 'done "opened a new Safari tab"\n']:
        print(
            json.dumps(
                {
                    "type": "stream_event",
                    "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": chunk}},
                }
            ),
            flush=True,
        )
    print(
        json.dumps(
            {
                "type": "result",
                "is_error": False,
                "result": 'press cmd+t\ndone "opened a new Safari tab"',
                "usage": {"input_tokens": 1200, "output_tokens": 30},
            }
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
