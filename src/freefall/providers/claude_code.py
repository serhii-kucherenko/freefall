"""Claude Code / cleon plan provider: plans through the user's own Claude CLI.

`claude-code:` runs the official `claude` CLI the user already installed and
signed in with (`claude auth login`), in locked-down print mode (`-p`).
`cleon:@account` (and `cleon:@account:<model>`) does the same by invoking
`claude` directly with `CLAUDE_CONFIG_DIR` pointed at that cleon account —
never `cleon @account …`, because cleon's optional PTY copy wrapper hangs
non-interactive piped commands. Examples: `cleon:@skailex`,
`cleon:@skailex:sonnet`, `cleon:@kucherenko:haiku`.

People with a Claude subscription can then run Freefall without an Anthropic
API key. Switching to the ChatGPT plan is the existing `chatgpt:` provider
(Codex CLI); the two stay independent.

What Freefall does and does not do here:

- It finds `claude` in the usual install folders, then absolute PATH folders
  (never empty, relative or current-folder entries), or takes `claude_cmd` /
  FREEFALL_CLAUDE_CMD when that override names `claude`. The binary and its
  folder must be owned by root or the user and not writable by others. It
  never installs or downloads the CLI, and every Claude command runs with
  that one path, a trimmed environment (no API keys) and an empty folder as
  working folder. For `cleon:@account`, account selection is only via
  `CLAUDE_CONFIG_DIR` (unset for the `.main` account; set to the resolved
  `<cleon_home>/<account>` otherwise).
- It never copies or forwards the user's Claude credentials or OAuth tokens.
  It runs the CLI for planning; sign-in probes use `claude auth status`
  (classified, never printed) with the same `CLAUDE_CONFIG_DIR` rule. For the
  macOS account switcher it also reads only local metadata that cleon itself
  uses: `oauthAccount.emailAddress` (and optional plan) from `.claude.json`,
  plus usage percentages from `quota.json` — never tokens or key material.
  Account discovery follows cleon's `accounts()` rules (`order`, `.main`,
  folders with `.claude.json`), so non-account dirs such as `artifacts/` or
  `desktop-*` are not listed.
- Claude runs locked down: no built-in tools (`--tools ""`), every MCP tool
  denied (`--disallowedTools mcp__*`), no project MCP (`--strict-mcp-config`),
  permission prompts denied (`dontAsk` / `permission-prompts none`), sessions
  not saved (`--no-session-persistence`), and only user setting sources.
  Screenshots go in as stream-json base64 image blocks (no Read tool, no temp
  image files the model can open with tools).
- Lines of reply text are yielded as they stream, so they go through the same
  LineParser, safety gate and mode (dry-run, background, drive) as every other
  provider.

Each `stream()` call is one ephemeral `-p` process: the brain sends a fresh
system prompt and context every turn, so no history is kept in Claude Code.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Sequence

from . import chatgpt
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

# Reuse Codex discovery/trust helpers so PATH and ownership rules stay identical.
ownership_issue = chatgpt.ownership_issue
trusted_executable = chatgpt.trusted_executable
_candidate_dirs = chatgpt._candidate_dirs
_path_dirs = chatgpt._path_dirs
_safe_owner = chatgpt._safe_owner

_ACCOUNT_NAME = re.compile(r"^[a-z0-9-]+$")  # cleon's account name rule
_ACCOUNT_TAG = re.compile(r"^@[a-z0-9-]+$")

SIGN_IN_HINT = "Run `claude auth login` (or `cleon login <name>`) in Terminal and sign in with your Claude account."
INSTALL_HINT = (
    "Freefall could not find a trusted Claude Code CLI. Install it yourself "
    "(see code.claude.com/docs), run `claude auth login`, use `cleon:@account`, "
    "or set claude_cmd / FREEFALL_CLAUDE_CMD to your `claude` binary."
)
CLEON_HINT = (
    "Freefall could not find a trusted `claude` for this cleon account. Install "
    "Claude Code (see code.claude.com/docs), run `cleon login <name>`, or pick "
    "`claude-code:` for the plain Claude CLI."
)

# Isolation env the CLI gets on every Freefall turn (never API keys).
_ISOLATION_ENV = {
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
}


def claude_config_dir(
    account: str | None,
    env: dict[str, str] | None = None,
    home: Path | None = None,
) -> str | None:
    """Resolved `CLAUDE_CONFIG_DIR` for a cleon account, or None to leave unset.

    Main account (name in `<cleon_home>/.main`) and empty/plain Claude Code must
    leave `CLAUDE_CONFIG_DIR` unset — Claude Code rejects an explicit `~/.claude`
    with "OAuth session expired". Non-main accounts use
    `<realpath(cleon_home)>/<account>` (Keychain login is keyed by that path).
    """
    if not account or not str(account).strip():
        return None
    name = normalize_account(account)[1:]  # bare name without @
    root = cleon_home(env, home)
    if name == cleon_main_name(root):
        return None
    return str(root / name)


def child_env(
    exe: str,
    env: dict[str, str] | None = None,
    home: Path | None = None,
    *,
    account: str | None = None,
) -> dict[str, str]:
    """Trimmed environment for the Claude CLI: no Freefall API keys.

    `CLAUDE_CONFIG_DIR` is never copied from the parent. Plain `claude-code:` and
    `cleon:@<main>` leave it unset; non-main `cleon:@account` sets it to the
    resolved account folder. `CLEON_HOME` is kept when the parent has it.
    """
    env = os.environ if env is None else env
    out = chatgpt.child_env(exe, env, home)
    out.update(_ISOLATION_ENV)
    if "CLEON_HOME" in env:
        out["CLEON_HOME"] = env["CLEON_HOME"]
    out.pop("CLAUDE_CONFIG_DIR", None)
    config_dir = claude_config_dir(account, env, home)
    if config_dir:
        out["CLAUDE_CONFIG_DIR"] = config_dir
    return out


def find_binary(name: str, env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Absolute path to a trusted `name` executable, or None."""
    if ownership_issue():
        return None
    env = os.environ if env is None else env
    seen: set[str] = set()
    for folder in [*_candidate_dirs(home or Path.home()), *_path_dirs(env)]:
        if folder in seen or not _safe_owner(Path(folder)):
            continue
        seen.add(folder)
        found = trusted_executable(os.path.join(folder, name))
        if found:
            return found
    return None


def parse_cmd(raw: str) -> list[str]:
    """Split a wrapper command such as `cleon @skailex` into argv tokens."""
    return shlex.split(raw, posix=os.name != "nt")


def normalize_account(tag: str) -> str:
    """`@skailex` or `skailex` -> `@skailex`. Raises ValueError when invalid."""
    raw = tag.strip()
    if not raw:
        raise ValueError("cleon account is empty")
    if not raw.startswith("@"):
        raw = "@" + raw
    if not _ACCOUNT_TAG.match(raw):
        raise ValueError(
            f"cleon account {tag!r} must be @name with lowercase letters, digits and hyphens"
        )
    return raw


def parse_cleon_rest(rest: str) -> tuple[str, str]:
    """`@skailex:sonnet` -> (`@skailex`, `sonnet`); `@skailex` -> (`@skailex`, ``)."""
    rest = rest.strip()
    if not rest:
        raise ValueError("cleon: needs an account, e.g. cleon:@skailex or cleon:@skailex:sonnet")
    if ":" in rest:
        account, _, model = rest.partition(":")
        return normalize_account(account), model.strip()
    return normalize_account(rest), ""


def cleon_home(env: dict[str, str] | None = None, home: Path | None = None) -> Path:
    """Folder that holds cleon accounts (`~/.cleon` or CLEON_HOME), symlinks resolved."""
    env = os.environ if env is None else env
    raw = (env.get("CLEON_HOME") or "").strip()
    path = Path(os.path.expanduser(raw)) if raw else (home or Path.home()) / ".cleon"
    try:
        return path.resolve()
    except OSError:
        return path


def cleon_main_name(root: Path) -> str:
    """Name of the ~/.claude account from `~/.cleon/.main` (default `main`)."""
    try:
        name = (root / ".main").read_text(encoding="utf-8").strip()
    except OSError:
        name = ""
    return name or "main"


def _read_reserve(path: Path, default: int = 5) -> int:
    """0–99 from a cleon reserve file; default 5 (same as cleon's saved_reserve)."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return default
    if re.fullmatch(r"0|[1-9][0-9]?", text):
        return int(text)
    return default


def cleon_reserves(root: Path) -> tuple[int, int]:
    """(weekly_reserve_pct, five_hour_reserve_pct) from `.reserve` / `.reserve-5h`."""
    return _read_reserve(root / ".reserve"), _read_reserve(root / ".reserve-5h")


def list_cleon_account_names(env: dict[str, str] | None = None, home: Path | None = None) -> list[str]:
    """Bare account names in cleon priority order (matches `accounts()` in bin/cleon).

    Reads `order` (if present and non-empty) plus `.main`, deduplicated. Keeps a
    name when it is the main account or `CLEON_HOME/<name>` is a directory.
    Only when `order` is absent/empty, also includes subdirectories that contain
    `.claude.json`. Non-account folders such as `artifacts/` or `desktop-*` are
    therefore skipped unless they appear in `order` and exist as directories.
    """
    root = cleon_home(env, home)
    if not root.is_dir():
        return []
    main = cleon_main_name(root)
    order_lines: list[str] = []
    try:
        order_lines = [ln.strip() for ln in (root / "order").read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        pass

    candidates: list[str] = [*order_lines, main]
    if not order_lines:
        try:
            for child in sorted(root.iterdir(), key=lambda p: p.name):
                if child.is_dir() and not child.name.startswith(".") and (child / ".claude.json").is_file():
                    candidates.append(child.name)
        except OSError:
            pass

    out: list[str] = []
    seen: set[str] = set()
    for name in candidates:
        if not name or name in seen:
            continue
        seen.add(name)
        if name == main or (root / name).is_dir():
            out.append(name)
    return out


def list_cleon_accounts(env: dict[str, str] | None = None, home: Path | None = None) -> list[str]:
    """Account tags (`@skailex`, ...) in cleon priority order for the picker."""
    return [f"@{n}" for n in list_cleon_account_names(env, home) if _ACCOUNT_NAME.match(n)]


def cleon_account_paths(
    name: str, *, root: Path, user_home: Path, main: str | None = None
) -> tuple[Path, Path, Path]:
    """`(config_dir, claude_json, quota_json)` for a cleon account name."""
    main = main if main is not None else cleon_main_name(root)
    if name == main:
        config = user_home / ".claude"
        return config, user_home / ".claude.json", config / "quota.json"
    config = root / name
    return config, config / ".claude.json", config / "quota.json"


@dataclass(frozen=True)
class QuotaWindow:
    """One rate-limit window from `quota.json` (5h or weekly)."""

    used_percentage: int
    resets_at: int | None  # Unix seconds; None when unknown or already reset
    known: bool  # False when quota is missing, mismatched, or the window was omitted with no file


@dataclass(frozen=True)
class CleonAccountStatus:
    """Structured status for one cleon account (Settings / CLI)."""

    name: str
    email: str | None
    logged_in: bool
    subscription: str | None
    five_hour: QuotaWindow
    seven_day: QuotaWindow
    quota_known: bool
    status: str  # ready | near_limit | not_logged_in
    reserve_weekly: int
    reserve_5h: int

    @property
    def tag(self) -> str:
        return f"@{self.name}"

    @property
    def status_label(self) -> str:
        if self.status == "not_logged_in":
            return "Not logged in"
        if self.status == "near_limit":
            return "Near limit"
        return "Ready"


def format_reset_span(seconds: int) -> str:
    """Relative reset string like cleon's `span`: `2d 3h`, `1h 12m`, or `5m`."""
    t = max(0, int(seconds))
    if t >= 86400:
        return f"{t // 86400}d {(t % 86400) // 3600}h"
    if t >= 3600:
        return f"{t // 3600}h {(t % 3600) // 60}m"
    return f"{t // 60}m"


def format_quota_line(window: QuotaWindow, *, now: float | None = None, label: str | None = None) -> str:
    """Compact quota line: `33% · resets in 31m`, or `—` when unknown."""
    if not window.known:
        return "—" if label is None else f"{label} —"
    parts = [f"{window.used_percentage}%"]
    if window.resets_at is not None:
        now = time.time() if now is None else now
        remaining = int(window.resets_at - now)
        if remaining > 0:
            parts.append(f"resets in {format_reset_span(remaining)}")
    text = " · ".join(parts)
    return f"{label} {text}" if label else text


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _oauth_meta(claude_json: Path) -> tuple[str | None, str | None]:
    """`(email, subscriptionType)` from `.claude.json`; tokens are never read."""
    data = _read_json(claude_json)
    if not data:
        return None, None
    oauth = data.get("oauthAccount")
    email = None
    if isinstance(oauth, dict):
        raw = oauth.get("emailAddress")
        if isinstance(raw, str) and raw.strip():
            email = raw.strip()
    sub = data.get("subscriptionType")
    subscription = sub.strip() if isinstance(sub, str) and sub.strip() else None
    return email, subscription


def _quota_window(data: dict[str, Any] | None, key: str, *, email: str | None, now: float) -> QuotaWindow:
    """Parse one window the way cleon's `window()` does (mismatch / expired → 0)."""
    unknown = QuotaWindow(used_percentage=0, resets_at=None, known=False)
    if not email or not data:
        return unknown
    if data.get("account", email) != email:
        return unknown
    raw = data.get(key)
    if not isinstance(raw, dict):
        # File matches this login but the window is absent: treat as 0% known.
        return QuotaWindow(used_percentage=0, resets_at=None, known=True)
    resets = raw.get("resets_at")
    try:
        resets_at = int(float(resets)) if resets is not None else 0
    except (TypeError, ValueError):
        resets_at = 0
    if resets_at <= now:
        return QuotaWindow(used_percentage=0, resets_at=None, known=True)
    used = raw.get("used_percentage", 0)
    try:
        pct = max(0, int(float(used)))
    except (TypeError, ValueError):
        pct = 0
    return QuotaWindow(used_percentage=pct, resets_at=resets_at, known=True)


def cleon_account_status(
    name: str,
    *,
    env: dict[str, str] | None = None,
    home: Path | None = None,
    now: float | None = None,
) -> CleonAccountStatus:
    """Status + quota for one account name (bare, without `@`)."""
    env = os.environ if env is None else env
    user_home = home or Path.home()
    root = cleon_home(env, user_home)
    main = cleon_main_name(root)
    reserve_weekly, reserve_5h = cleon_reserves(root)
    _, claude_json, quota_path = cleon_account_paths(name, root=root, user_home=user_home, main=main)
    email, subscription = _oauth_meta(claude_json)
    logged_in = email is not None
    now_ts = time.time() if now is None else now
    quota = _read_json(quota_path) if logged_in else None
    quota_known = bool(
        logged_in and quota is not None and quota.get("account", email) == email
    )
    five = _quota_window(quota, "five_hour", email=email, now=now_ts)
    week = _quota_window(quota, "seven_day", email=email, now=now_ts)
    if not logged_in:
        status = "not_logged_in"
    elif five.used_percentage >= 100 - reserve_5h or week.used_percentage >= 100 - reserve_weekly:
        status = "near_limit"
    else:
        status = "ready"
    return CleonAccountStatus(
        name=name,
        email=email,
        logged_in=logged_in,
        subscription=subscription,
        five_hour=five,
        seven_day=week,
        quota_known=quota_known,
        status=status,
        reserve_weekly=reserve_weekly,
        reserve_5h=reserve_5h,
    )


def cleon_account_statuses(
    env: dict[str, str] | None = None, home: Path | None = None, now: float | None = None
) -> list[CleonAccountStatus]:
    """Status + quota for every discovered cleon account, in priority order."""
    return [
        cleon_account_status(n, env=env, home=home, now=now)
        for n in list_cleon_account_names(env, home)
        if _ACCOUNT_NAME.match(n)
    ]


def resolve_binary(
    name: str, config: Any = None, env: dict[str, str] | None = None, home: Path | None = None
) -> str | None:
    """Resolve `name` via `claude_cmd` override (when its binary matches) or PATH search."""
    env = os.environ if env is None else env
    home = home or Path.home()
    raw = (getattr(config, "claude_cmd", "") or env.get("FREEFALL_CLAUDE_CMD") or "").strip()
    if raw:
        parts = parse_cmd(raw)
        if parts:
            binary = parts[0]
            expanded = os.path.expanduser(binary)
            if os.path.isabs(expanded):
                if Path(expanded).name == name or name in expanded:
                    return trusted_executable(expanded)
            elif expanded == name and "/" not in binary and "\\" not in binary:
                return find_binary(name, env, home)
    return find_binary(name, env, home)


def resolve_cmd(
    config: Any = None,
    env: dict[str, str] | None = None,
    home: Path | None = None,
    *,
    account: str | None = None,
    prefer: str = "claude",
) -> list[str] | None:
    """Argv prefix: `[claude]` or a custom FREEFALL_CLAUDE_CMD that names `claude`.

    When `account` is set, Freefall still returns `[claude]` only — never
    `cleon @account`. Account selection is applied via `CLAUDE_CONFIG_DIR` in
    `child_env`. When `claude_cmd` / FREEFALL_CLAUDE_CMD is set and no account
    is forced, that command is used as-is. Relative paths are refused.
    """
    if ownership_issue():
        return None
    env = os.environ if env is None else env
    home = home or Path.home()

    if account:
        normalize_account(account)  # validate; argv stays plain `claude`
        raw = (getattr(config, "claude_cmd", "") or env.get("FREEFALL_CLAUDE_CMD") or "").strip()
        if raw:
            parts = parse_cmd(raw)
            if parts:
                binary = parts[0]
                expanded = os.path.expanduser(binary)
                # Only honor overrides that name the `claude` binary; a `cleon`
                # wrapper would hang non-interactive piped commands.
                if Path(expanded).name == "claude":
                    if os.path.isabs(expanded):
                        exe = trusted_executable(expanded)
                        return [exe] if exe else None
                    if expanded == binary and "/" not in binary and "\\" not in binary:
                        found = find_binary("claude", env, home)
                        return [found] if found else None
        found = find_binary("claude", env, home)
        return [found] if found else None

    raw = (getattr(config, "claude_cmd", "") or env.get("FREEFALL_CLAUDE_CMD") or "").strip()
    if raw:
        parts = parse_cmd(raw)
        if not parts:
            return None
        binary, *rest = parts
        expanded = os.path.expanduser(binary)
        if os.path.isabs(expanded):
            exe = trusted_executable(expanded)
            return [exe, *rest] if exe else None
        if expanded != binary or "/" in binary or "\\" in binary:
            return None
        found = find_binary(binary, env, home)
        return [found, *rest] if found else None

    found = find_binary(prefer, env, home)
    return [found] if found else None


def _run(
    argv: list[str],
    timeout: float = 15,
    *,
    account: str | None = None,
    env: dict[str, str] | None = None,
    home: Path | None = None,
) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=child_env(argv[0], env, home, account=account),
            cwd=str((home or Path.home())),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def login_status(
    cmd: Sequence[str],
    run: Callable[..., Any] = _run,
    *,
    account: str | None = None,
) -> str:
    """`signed-in`, `signed-out` or `unknown`. Classifies `claude auth status`
    JSON; the output itself is never returned or printed."""
    argv = [*cmd, "auth", "status"]
    # Default `_run` applies CLAUDE_CONFIG_DIR; injected test doubles take argv only.
    r = _run(argv, account=account) if run is _run else run(argv)
    if r is None:
        return "unknown"
    text = f"{r.stdout or ''}\n{r.stderr or ''}"
    if r.returncode != 0:
        return "signed-out"
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start : end + 1]) if start >= 0 < end else None
    except ValueError:
        return "unknown"
    logged_in = data.get("loggedIn") if isinstance(data, dict) else None
    if not isinstance(logged_in, bool):
        return "unknown"
    return "signed-in" if logged_in else "signed-out"


def launch_argv(cmd: Sequence[str], model: str = "", *, with_images: bool = False) -> list[str]:
    """Locked-down `claude -p` command line (account via `CLAUDE_CONFIG_DIR`)."""
    argv: list[str] = [*cmd, "-p"]
    if with_images:
        argv += ["--input-format", "stream-json"]
    argv += [
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--tools",
        "",
        "--disallowedTools",
        "mcp__*",
        "--strict-mcp-config",
        "--permission-mode",
        "dontAsk",
        "--permission-prompts",
        "none",
        "--no-session-persistence",
        "--setting-sources",
        "user",
        "--max-turns",
        "1",
    ]
    if model:
        argv += ["--model", model]
    return argv


def build_prompt(messages: Sequence[Message]) -> tuple[str, str]:
    """(system prompt, user text) for one Freefall turn."""
    system = "\n\n".join(m.content for m in messages if m.role == "system" and m.content)
    convo = [m for m in messages if m.role != "system" and m.content]
    if len(convo) == 1:
        text = convo[0].content
    else:
        text = "\n\n".join(f"[{m.role}]\n{m.content}" for m in convo)
    preamble = (
        "You are running inside Freefall through the Claude Code CLI. "
        "Reply with Freefall command lines only (one command per line), "
        "nothing else — no markdown, no explanation, no tool calls.\n\n"
    )
    return preamble + system, text or "Look at the screen and choose the next commands."


def stream_json_user_line(text: str, images: Sequence[Frame]) -> str:
    """One newline-terminated stream-json user message with optional images."""
    content: list[dict[str, Any]] = []
    if text:
        content.append({"type": "text", "text": text})
    for frame in images:
        content.append(
            {
                "type": "image",
                "source": {"type": "base64", "media_type": frame.mime, "data": frame.b64()},
            }
        )
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}}, separators=(",", ":")) + "\n"


def text_delta_from_event(msg: dict) -> str | None:
    """Streaming text from a stream-json line, or None."""
    if msg.get("type") == "stream_event":
        event = msg.get("event") if isinstance(msg.get("event"), dict) else {}
        delta = event.get("delta") if isinstance(event.get("delta"), dict) else {}
        if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str) and delta["text"]:
            return delta["text"]
    return None


def result_error(msg: dict) -> str | None:
    """Error text from a stream-json `result` line, or None when the turn succeeded."""
    if msg.get("type") != "result":
        return None
    if msg.get("is_error"):
        text = msg.get("result")
        if isinstance(text, str) and text.strip():
            return text.strip()[:300]
        return "Claude Code reported an error"
    return None


class ClaudeCodeProvider:
    """Plans with the user's Claude subscription through Claude Code or cleon."""

    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(
        self,
        model: str = "",
        *,
        cmd: list[str] | None = None,
        account: str | None = None,
        vendor: str = "claude-code",
        workdir: str | None = None,
        turn_timeout_s: float = 120.0,
        run: Callable[..., Any] | None = None,
    ):
        self.model = "" if model in ("", "default") else model
        self.account = account
        self.vendor = vendor
        if vendor == "cleon" and account:
            self.name = f"cleon:{account}" + (f":{self.model}" if self.model else "")
        else:
            self.name = f"claude-code:{self.model or 'default'}"
        self.cmd = cmd
        self.workdir = workdir
        self.turn_timeout_s = turn_timeout_s
        self._run = run or _run
        self.timing = StreamTiming()

    def _cmd(self) -> list[str]:
        if not self.cmd:
            hint = CLEON_HINT if self.vendor == "cleon" else INSTALL_HINT
            raise ProviderError(ownership_issue() or hint)
        return list(self.cmd)

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        cmd = self._cmd()
        system, user_text = build_prompt(messages)
        with_images = bool(images)
        argv = launch_argv(cmd, self.model, with_images=with_images)
        argv += ["--system-prompt", system]
        if not with_images:
            argv.append(user_text)
            stdin_payload = b""
        else:
            stdin_payload = stream_json_user_line(user_text, images).encode("utf-8")

        if self.workdir:
            Path(self.workdir).mkdir(mode=0o700, parents=True, exist_ok=True)
        cwd = self.workdir or str(Path.home())
        env = child_env(cmd[0], account=self.account)

        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=cwd,
                env=env,
                stdin=asyncio.subprocess.PIPE if stdin_payload else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=32 * 1024 * 1024,
            )
        except OSError as exc:
            raise ProviderError(f"could not start the Claude Code CLI ({exc.strerror or exc})") from exc

        self.timing.mark_headers()
        assert proc.stdout is not None
        err_tail: list[str] = []

        async def _drain_stderr() -> None:
            assert proc.stderr is not None
            while line := await proc.stderr.readline():
                err_tail.append(line.decode("utf-8", "replace").rstrip())
                if len(err_tail) > 20:
                    err_tail.pop(0)

        err_task = asyncio.create_task(_drain_stderr())
        got_text = False
        result_text = ""
        try:
            if stdin_payload and proc.stdin:
                proc.stdin.write(stdin_payload)
                await proc.stdin.drain()
                proc.stdin.close()

            deadline = asyncio.get_running_loop().time() + self.turn_timeout_s
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError
                try:
                    async with asyncio.timeout(remaining):
                        line = await proc.stdout.readline()
                except TimeoutError as exc:
                    raise TimeoutError from exc
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                err = result_error(msg)
                if err is not None:
                    raise ProviderError(f"Claude Code error: {err}")
                delta = text_delta_from_event(msg)
                if delta:
                    self.timing.mark_token()
                    got_text = True
                    yield delta
                elif msg.get("type") == "result":
                    if isinstance(msg.get("result"), str):
                        result_text = msg["result"]
                    usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
                    if usage.get("input_tokens") is not None:
                        self.timing.input_tokens = usage.get("input_tokens")
                    if usage.get("output_tokens") is not None:
                        self.timing.output_tokens = usage.get("output_tokens")

            code = await proc.wait()
            if not got_text and result_text.strip():
                self.timing.mark_token()
                yield result_text.strip() + "\n"
                got_text = True
            if code != 0 and not got_text:
                tail = " | ".join(err_tail[-3:])[-400:]
                detail = f": {tail}" if tail else ""
                raise ProviderError(f"the Claude Code CLI exited with code {code}{detail}")
        except TimeoutError as exc:
            raise ProviderError(f"the Claude Code turn took longer than {self.turn_timeout_s:.0f} s") from exc
        finally:
            err_task.cancel()
            if proc.returncode is None:
                try:
                    proc.terminate()
                    try:
                        async with asyncio.timeout(3):
                            await proc.wait()
                    except TimeoutError:
                        proc.kill()
                        await proc.wait()
                except (ProcessLookupError, OSError):
                    pass
            self.timing.mark_done()


def create(model: str, config: Any, *, vendor: str = "claude-code") -> ClaudeCodeProvider:
    """Build a provider. `vendor` is `claude-code` or `cleon`; for `cleon`,
    `model` is the rest of the spec (`@account` or `@account:<model>`)."""
    from ..config import ConfigError

    data_dir = Path(getattr(config, "data_dir", "") or Path.home() / ".freefall").expanduser()
    account: str | None = None
    model_name = model
    if vendor == "cleon":
        try:
            account, model_name = parse_cleon_rest(model)
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
        cmd = resolve_cmd(config, account=account)
    else:
        # Optional `@account:model` on claude-code: for people who set no
        # FREEFALL_CLAUDE_CMD but still want a cleon account in the string.
        if model.startswith("@"):
            try:
                account, model_name = parse_cleon_rest(model)
            except ValueError as exc:
                raise ConfigError(str(exc)) from exc
            cmd = resolve_cmd(config, account=account)
            vendor = "cleon"
        else:
            cmd = resolve_cmd(config)
    return ClaudeCodeProvider(
        model_name,
        cmd=cmd,
        account=account,
        vendor=vendor,
        workdir=str(data_dir / "claude-code-workdir"),
    )
