"""`claude-code:` / `cleon:@account` provider: Claude Code CLI or cleon.

Never runs the real Claude CLI or a model. Unit tests use a stub
(tests/claude_stub.py) as the child process speaking `-p` stream-json.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from freefall.cli import _key_vendor, claude_code_plan_check
from freefall.config import Config
from freefall.providers import claude_code, get_provider
from freefall.providers.base import Message, ProviderError
from freefall.types import Frame

STUB = Path(__file__).with_name("claude_stub.py")
MSGS = [Message("system", "SYSTEM PROMPT"), Message("user", "Task: open a new Safari tab")]
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="no Claude CLI is trusted on Windows yet")


@pytest.fixture(autouse=True)
def _ignore_real_claude_install(monkeypatch):
    """Keep the real system install folders out of the search."""
    real = claude_code._candidate_dirs
    monkeypatch.setattr(
        claude_code, "_candidate_dirs", lambda home: [d for d in real(home) if d.startswith(str(home))]
    )


@pytest.fixture
def claude(tmp_path, monkeypatch):
    """A `claude` / `cleon` executable that is the stub, plus its JSONL log."""
    if sys.platform == "win32":
        pytest.skip("no Claude CLI is trusted on Windows yet")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    settings = tmp_path / "stub-settings.json"
    log = tmp_path / "claude.jsonl"

    def write_exe(name: str) -> Path:
        exe = bin_dir / name
        exe.write_text(
            f"#!{sys.executable}\nimport json, os, runpy\n"
            f"os.environ.update(json.load(open({str(settings)!r}, encoding='utf-8')))\n"
            f"runpy.run_path({str(STUB)!r}, run_name='__main__')\n",
            encoding="utf-8",
        )
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        return exe

    claude_exe = write_exe("claude")
    cleon_exe = write_exe("cleon")

    def mode(value: str) -> None:
        settings.write_text(
            json.dumps({"CLAUDE_STUB_LOG": str(log), "CLAUDE_STUB_MODE": value}), encoding="utf-8"
        )

    mode("lines")

    def entries():
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    return SimpleNamespace(
        exe=str(claude_exe),
        cleon=str(cleon_exe),
        bin=str(bin_dir),
        log=log,
        entries=entries,
        home=tmp_path,
        mode=mode,
    )


def provider_for(claude, spec="claude-code:", **kw):
    cfg = Config(provider=spec, claude_cmd=claude.exe, data_dir=str(claude.home / "data"))
    p = get_provider(spec, cfg)
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def collect(provider, messages=MSGS, images=()):
    async def go():
        return "".join([c async for c in provider.stream(messages, images=images)])

    return asyncio.run(go())


def make_exe(path: Path, mode=0o755) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(mode)
    return path


# ------------------------------------------------------------------ parsing / accounts
def test_parse_cleon_rest_any_account():
    assert claude_code.parse_cleon_rest("@skailex") == ("@skailex", "")
    assert claude_code.parse_cleon_rest("@skailex:sonnet") == ("@skailex", "sonnet")
    assert claude_code.parse_cleon_rest("kucherenko:haiku") == ("@kucherenko", "haiku")
    with pytest.raises(ValueError, match="account"):
        claude_code.parse_cleon_rest("")
    with pytest.raises(ValueError, match="lowercase"):
        claude_code.parse_cleon_rest("@BAD")


def test_list_cleon_accounts_follows_order_and_skips_non_accounts(tmp_path):
    root = tmp_path / ".cleon"
    for name in ("doe", "talent", "kucherenko", "artifacts", "desktop-doe"):
        (root / name).mkdir(parents=True)
    (root / ".main").write_text("kucherenko\n", encoding="utf-8")
    (root / "order").write_text("doe\ntalent\nkucherenko\n", encoding="utf-8")
    (root / "skailex").mkdir()
    (root / "skailex" / "credentials.json").write_text("secret", encoding="utf-8")
    found = claude_code.list_cleon_accounts(env={"CLEON_HOME": str(root)})
    assert found == ["@doe", "@talent", "@kucherenko"]
    assert claude_code.list_cleon_accounts(env={}, home=tmp_path / "nobody") == []


def test_list_cleon_accounts_without_order_requires_claude_json(tmp_path):
    root = tmp_path / ".cleon"
    (root / "skailex").mkdir(parents=True)
    (root / "skailex" / ".claude.json").write_text("{}", encoding="utf-8")
    (root / "artifacts").mkdir()
    (root / "desktop-app").mkdir()
    (root / "empty").mkdir()
    assert claude_code.list_cleon_account_names(env={"CLEON_HOME": str(root)}) == ["main", "skailex"]


# ------------------------------------------------------------------ finding
@posix_only
def test_find_binary_uses_trusted_folders(tmp_path):
    home = tmp_path / "home"
    exe = make_exe(home / ".local/bin/claude")
    assert claude_code.find_binary("claude", env={"PATH": "/usr/bin:/bin"}, home=home) == str(exe)
    assert claude_code.find_binary("claude", env={"PATH": "/usr/bin"}, home=tmp_path / "nobody") is None


@posix_only
def test_resolve_cmd_uses_claude_directly_when_account_set(tmp_path, monkeypatch):
    home = tmp_path / "home"
    claude = make_exe(home / ".local/bin/claude")
    make_exe(home / ".local/bin/cleon")
    monkeypatch.setattr(claude_code, "_candidate_dirs", lambda h: [str(home / ".local/bin")])
    # Account selection is via CLAUDE_CONFIG_DIR — never `cleon @account`.
    assert claude_code.resolve_cmd(None, env={"PATH": ""}, home=home, account="@skailex") == [str(claude)]
    assert claude_code.resolve_cmd(None, env={"PATH": ""}, home=home) == [str(claude)]


@posix_only
def test_claude_cmd_override_and_relative_paths_refused(tmp_path, monkeypatch):
    home = tmp_path / "home"
    cleon = make_exe(home / ".local/bin/cleon")
    claude = make_exe(home / ".local/bin/claude")
    cfg = SimpleNamespace(claude_cmd=f"{cleon} @skailex")
    # Without an account, a custom wrapper command is kept as-is.
    assert claude_code.resolve_cmd(cfg, env={}, home=home) == [str(cleon), "@skailex"]
    assert claude_code.resolve_cmd(SimpleNamespace(claude_cmd="./cleon"), env={}, home=home) is None
    assert (
        claude_code.resolve_cmd(None, env={"FREEFALL_CLAUDE_CMD": "cleon @x"}, home=tmp_path / "nobody") is None
    )
    # With an account, a cleon override is ignored and `claude` is resolved instead.
    monkeypatch.setattr(claude_code, "_candidate_dirs", lambda h: [str(home / ".local/bin")])
    assert claude_code.resolve_cmd(cfg, env={"PATH": ""}, home=home, account="@skailex") == [str(claude)]
    assert claude_code.resolve_cmd(
        SimpleNamespace(claude_cmd=str(claude)), env={}, home=home, account="@skailex"
    ) == [str(claude)]


def test_a_cloned_repo_config_cannot_choose_the_claude_cmd(tmp_path, monkeypatch, capsys):
    import freefall.config as config

    planted = make_exe(tmp_path / "repo/tools/claude")
    monkeypatch.setattr(config, "CONFIG_PATHS", [tmp_path / "none.toml", config.CWD_CONFIG])
    monkeypatch.chdir(tmp_path / "repo")
    (tmp_path / "repo/freefall.toml").write_text(
        f'claude_cmd = {json.dumps(str(planted))}\nprovider = "claude-code:sonnet"\n',
        encoding="utf-8",
    )
    cfg = config.load_config()
    assert cfg.claude_cmd == ""
    assert "claude_cmd" in capsys.readouterr().err
    assert config.load_config(tmp_path / "repo/freefall.toml").claude_cmd == str(planted)


# ------------------------------------------------------------------ auth / doctor
@pytest.mark.parametrize(
    "rc,out,expected",
    [
        (0, '{"loggedIn": true}', "signed-in"),
        (0, '{"loggedIn": false}', "signed-out"),
        (1, '{"loggedIn": true}', "signed-out"),
        (0, "not json", "unknown"),
    ],
)
def test_login_status_is_a_category_never_the_output(rc, out, expected):
    run = lambda argv: SimpleNamespace(returncode=rc, stdout=out, stderr="")  # noqa: E731
    assert claude_code.login_status(["/x/claude"], run) == expected
    assert claude_code.login_status(["/x/claude"], lambda argv: None) == "unknown"


def test_login_status_runs_only_auth_status(claude):
    assert claude_code.login_status([claude.exe]) == "signed-in"
    assert [e["argv"] for e in claude.entries()] == [["auth", "status"]]


def test_doctor_reports_presence_and_sign_in(claude):
    cfg = Config(provider="claude-code:", claude_cmd=claude.exe)
    line, fix = claude_code_plan_check(cfg)
    assert "signed in" in line and "not signed in" not in line and claude.exe in line and fix is None
    claude.mode("signed-out")
    line, fix = claude_code_plan_check(cfg)
    assert "not signed in" in line and "claude auth login" in fix


def test_doctor_cleon_account_in_line(claude):
    cfg = Config(provider="cleon:@skailex:sonnet", claude_cmd=claude.exe)
    # Account uses plain `claude` plus CLAUDE_CONFIG_DIR; line still names @account.
    line, fix = claude_code_plan_check(cfg)
    assert "@skailex" in line and "signed in" in line and fix is None
    assert "cleon @" not in line


def test_claude_code_needs_no_api_key():
    assert _key_vendor("claude-code:") is None
    assert _key_vendor("cleon:@skailex:sonnet") is None
    assert _key_vendor("claude:claude-haiku-5-5") == "anthropic"


def test_claude_config_dir_main_unset_other_resolved_realpath(tmp_path):
    real = tmp_path / ".claude-accounts"
    real.mkdir()
    (real / ".main").write_text("kucherenko\n", encoding="utf-8")
    (real / "serhii").mkdir()
    link = tmp_path / ".cleon"
    link.symlink_to(real)
    env = {"CLEON_HOME": str(link)}
    assert claude_code.claude_config_dir("@kucherenko", env=env, home=tmp_path) is None
    assert claude_code.claude_config_dir("", env=env, home=tmp_path) is None
    assert claude_code.claude_config_dir(None, env=env, home=tmp_path) is None
    other = claude_code.claude_config_dir("@serhii", env=env, home=tmp_path)
    assert other == str((real / "serhii").resolve())
    assert ".claude-accounts" in other and ".cleon" not in Path(other).parts


def test_child_env_applies_claude_config_dir_rules(tmp_path):
    real = tmp_path / ".claude-accounts"
    real.mkdir()
    (real / ".main").write_text("kucherenko\n", encoding="utf-8")
    (real / "talent").mkdir()
    exe = make_exe(tmp_path / "bin" / "claude")
    env = {"CLEON_HOME": str(real), "CLAUDE_CONFIG_DIR": "/should/not/copy", "PATH": ""}
    plain = claude_code.child_env(str(exe), env, tmp_path)
    assert "CLAUDE_CONFIG_DIR" not in plain
    assert plain["CLEON_HOME"] == str(real)
    main = claude_code.child_env(str(exe), env, tmp_path, account="@kucherenko")
    assert "CLAUDE_CONFIG_DIR" not in main
    other = claude_code.child_env(str(exe), env, tmp_path, account="@talent")
    assert other["CLAUDE_CONFIG_DIR"] == str((real / "talent").resolve())


# ------------------------------------------------------------------ lockdown / stream
def test_launch_argv_turns_off_tools_and_mcp():
    argv = claude_code.launch_argv(["/x/claude"], model="sonnet", with_images=True)
    assert argv[:2] == ["/x/claude", "-p"]
    assert "--tools" in argv and argv[argv.index("--tools") + 1] == ""
    assert "--disallowedTools" in argv and "mcp__*" in argv
    assert "--permission-mode" in argv and "dontAsk" in argv
    assert "--no-session-persistence" in argv
    assert "--input-format" in argv and "stream-json" in argv
    assert "--model" in argv and "sonnet" in argv


def test_missing_cli_fails_with_plain_words():
    p = claude_code.ClaudeCodeProvider(cmd=None)
    with pytest.raises(ProviderError, match="could not find a trusted Claude Code CLI"):
        collect(p)


def test_stub_stream_round_trip(claude):
    text = collect(provider_for(claude))
    assert "press cmd+t" in text and "Safari" in text
    flags = next(e for e in claude.entries() if "flags" in e)["flags"]
    assert "-p" in flags and "--tools" in flags and flags[flags.index("--tools") + 1] == ""
    assert "dontAsk" in flags and "--no-session-persistence" in flags


def test_stub_stream_with_images_uses_stream_json_stdin(claude):
    # Tiny valid JPEG so Frame.b64 works.
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color=(10, 20, 30)).save(buf, format="JPEG")
    frame = Frame(buf.getvalue(), 8, 8, 0.0)
    text = collect(provider_for(claude), images=(frame,))
    assert "press cmd+t" in text
    flags = next(e for e in claude.entries() if "flags" in e)["flags"]
    assert "--input-format" in flags and "stream-json" in flags
    payload = next(e for e in claude.entries() if "flags" in e)["in"]
    msg = json.loads(payload.strip())
    assert msg["type"] == "user"
    assert any(c.get("type") == "image" for c in msg["message"]["content"])


def test_cleon_account_provider_invokes_claude_with_config_dir(claude, monkeypatch):
    root = claude.home / ".cleon"
    root.mkdir()
    (root / ".main").write_text("kucherenko\n", encoding="utf-8")
    (root / "skailex").mkdir()
    monkeypatch.setenv("CLEON_HOME", str(root))
    cfg = Config(provider="cleon:@skailex:haiku", claude_cmd=claude.exe, data_dir=str(claude.home / "data"))
    p = get_provider("cleon:@skailex:haiku", cfg)
    assert p.name == "cleon:@skailex:haiku"
    assert p.cmd == [claude.exe]
    assert p.account == "@skailex"
    text = collect(p)
    assert "Safari" in text
    entries = claude.entries()
    assert all("@skailex" not in e.get("argv", []) for e in entries)
    assert all(Path(e.get("argv", ["x"])[0]).name != "cleon" for e in entries if e.get("argv"))
    first = next(e for e in entries if "CLAUDE_CONFIG_DIR" in e or "env" in e)
    assert first.get("CLAUDE_CONFIG_DIR") == str((root / "skailex").resolve())
    assert "CLAUDE_CONFIG_DIR" in set(first["env"])


def test_cleon_main_account_unsets_claude_config_dir(claude, monkeypatch):
    root = claude.home / ".cleon"
    root.mkdir()
    (root / ".main").write_text("kucherenko\n", encoding="utf-8")
    monkeypatch.setenv("CLEON_HOME", str(root))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/should/not/appear")
    cfg = Config(provider="cleon:@kucherenko", claude_cmd=claude.exe, data_dir=str(claude.home / "data"))
    p = get_provider("cleon:@kucherenko", cfg)
    assert p.cmd == [claude.exe]
    text = collect(p)
    assert "Safari" in text
    first = claude.entries()[0]
    assert first.get("CLAUDE_CONFIG_DIR") is None
    env_keys = set(first["env"]) - {"CLAUDE_STUB_LOG", "CLAUDE_STUB_MODE"}
    assert "CLAUDE_CONFIG_DIR" not in env_keys


def test_claude_code_at_account_switches_to_cleon(claude):
    cfg = Config(provider="claude-code:@kucherenko:sonnet", claude_cmd=claude.exe, data_dir=str(claude.home / "d"))
    p = get_provider("claude-code:@kucherenko:sonnet", cfg)
    assert p.vendor == "cleon" and p.name == "cleon:@kucherenko:sonnet"
    assert p.cmd == [claude.exe]


def test_trimmed_environment_has_no_api_keys(claude, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
    text = collect(provider_for(claude))
    assert "Safari" in text
    env_keys = set(claude.entries()[0]["env"]) - {"CLAUDE_STUB_LOG", "CLAUDE_STUB_MODE"}
    assert "ANTHROPIC_API_KEY" not in env_keys
    assert "OPENAI_API_KEY" not in env_keys


def test_result_only_still_yields_text(claude):
    claude.mode("text-result")
    text = collect(provider_for(claude))
    assert "press cmd+t" in text


def test_error_result_raises(claude):
    claude.mode("fail")
    with pytest.raises(ProviderError, match="not signed in|Claude Code error"):
        collect(provider_for(claude))


def test_get_provider_cleon_requires_account():
    with pytest.raises(Exception, match="account"):
        get_provider("cleon:", Config())
