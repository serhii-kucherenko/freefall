"""Agent CLIs signed in on this computer, with fake CLIs in a throwaway home.

No real codex, claude or agy runs: PATH is empty and the fakes sit in the home's
~/.local/bin, which is searched first. Each fake is a tiny shell script."""

from __future__ import annotations

import stat
import sys
import time
from pathlib import Path

import pytest

from freefall import accounts
from freefall.cli import agent_accounts_check

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="shell-script fakes and POSIX ownership checks")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    (tmp_path / ".local/bin").mkdir(parents=True)
    return tmp_path


def fake(home: Path, name: str, script: str) -> None:
    p = home / ".local/bin" / name
    p.write_text("#!/bin/sh\n" + script + "\n")
    p.chmod(0o755)


def by_id(cli_id: str) -> accounts.AgentCLI:
    return next(c for c in accounts.CLIS if c.id == cli_id)


def only(*ids: str) -> tuple[accounts.AgentCLI, ...]:
    return tuple(by_id(i) for i in ids)


def detect(home: Path, clis=accounts.CLIS, timeout: float = 3, **env: str) -> dict[str, str]:
    return accounts.detect(clis, env={"HOME": str(home), "PATH": "", **env}, home=home, timeout=timeout)


def test_signed_in_signed_out_and_missing(home):
    fake(home, "codex", '[ "$1 $2" = "login status" ] && echo "Logged in using ChatGPT" && exit 0; exit 9')
    fake(home, "claude", '[ "$1 $2" = "auth status" ] || exit 9; echo \'{"loggedIn": false}\'')
    # Only fakes under this home may be found: skip agy (a real one may be installed).
    found = detect(home, only("codex", "claude"))
    assert found == {"codex": accounts.SIGNED_IN, "claude": accounts.SIGNED_OUT}


def test_missing_cli(home, monkeypatch):
    # Nothing under this home, and the usual system folders hidden: not found.
    monkeypatch.setattr(accounts.chatgpt, "_candidate_dirs", lambda h: [str(h / ".local/bin")])
    assert detect(home) == {c.id: accounts.MISSING for c in accounts.CLIS}


def test_every_status_command(home, monkeypatch):
    monkeypatch.setattr(accounts.chatgpt, "_candidate_dirs", lambda h: [str(h / ".local/bin")])
    fake(home, "codex", 'echo "Logged in using an API key - sk-***"')
    fake(
        home,
        "claude",
        '[ "$1 $2" = "auth status" ] || exit 9; echo \'note\'; echo \'{"loggedIn": true, "subscriptionType": "max"}\'',
    )
    fake(home, "agy", '[ "$1 $2" = "login --status" ] && exit 0; exit 1')
    found = detect(home)
    assert found == {"codex": accounts.API_KEY_ONLY, "claude": accounts.SIGNED_IN, "antigravity": accounts.SIGNED_IN}
    lines = accounts.summary(found)
    assert not any("max" in line or "sk-" in line for line in lines)  # only categories
    assert "claude-code:" in lines[1] and "cleon:@" in lines[1]


def test_a_hanging_cli_times_out_without_holding_up_the_others(home, monkeypatch):
    monkeypatch.setattr(accounts.chatgpt, "_candidate_dirs", lambda h: [str(h / ".local/bin")])
    fake(home, "codex", "exec sleep 30")
    fake(home, "claude", "sleep 30 &\nwait")  # leaves a child holding the pipe
    fake(home, "agy", "exit 0")
    # Each probe has its own timeout. 4 s leaves the fast CLI room to start
    # on a loaded machine (at 1 s, `exit 0` itself timed out under load),
    # while the two hanging ones run past it either way.
    timeout = 4
    start = time.monotonic()
    found = detect(home, timeout=timeout)
    took = time.monotonic() - start
    assert found == {"codex": accounts.TIMED_OUT, "claude": accounts.TIMED_OUT, "antigravity": accounts.SIGNED_IN}
    # In turn, the two hanging probes alone would take 2 x timeout.
    assert took < 2 * timeout - 1, f"probes ran in turn or waited past the deadline: {took:.1f}s"


def test_the_child_gets_no_keys(home):
    fake(home, "claude", '[ -z "$ANTHROPIC_API_KEY$OPENAI_API_KEY" ] || exit 3; echo \'{"loggedIn": true}\'')
    found = detect(home, only("claude"), ANTHROPIC_API_KEY="sk-test", OPENAI_API_KEY="sk-test")
    assert found == {"claude": accounts.SIGNED_IN}


def test_an_untrusted_cli_is_never_run(home, monkeypatch):
    monkeypatch.setattr(accounts.chatgpt, "_candidate_dirs", lambda h: [str(h / ".local/bin")])
    marker = home / "ran"
    fake(home, "agy", f"touch {marker}; exit 0")
    folder = home / ".local/bin"
    folder.chmod(folder.stat().st_mode | stat.S_IWOTH)  # world-writable: anyone could swap it
    try:
        assert detect(home, only("antigravity")) == {"antigravity": accounts.MISSING}
    finally:
        folder.chmod(0o755)
    assert not marker.exists()
    # A relative or current-folder PATH entry is never searched.
    monkeypatch.chdir(folder)
    assert accounts.find(by_id("antigravity"), env={"PATH": ".:bin"}, home=home / "nobody") is None


def test_classify_keeps_a_category_only():
    claude = by_id("claude").classify
    assert claude(0, '{"loggedIn": true}') == accounts.SIGNED_IN
    assert claude(0, "not json") == accounts.UNKNOWN
    assert claude(0, '{"loggedIn": "yes"}') == accounts.UNKNOWN
    assert claude(1, '{"loggedIn": true}') == accounts.SIGNED_OUT
    assert by_id("codex").classify(1, "Not logged in") == accounts.SIGNED_OUT
    assert by_id("antigravity").classify(2, "") == accounts.SIGNED_OUT


def test_doctor_lines_come_from_detect_only():
    lines = agent_accounts_check(lambda: {"codex": accounts.SIGNED_IN, "claude": accounts.MISSING})
    assert lines[0] == "ChatGPT (codex): signed in; use provider chatgpt: (no API key)"
    assert lines[1] == "Claude (claude): not found"
    assert lines[2] == "Antigravity (agy): not found"


# ---------------------------------------------------------------------------
# cleon account discovery + quota (matches bin/cleon on macOS)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_cleon_order_filters_artifacts_and_desktop_folders(tmp_path: Path):
    root = tmp_path / ".cleon"
    for name in ("doe", "talent", "kucherenko", "serhii", "artifacts", "desktop-doe", "desktop-skailex"):
        (root / name).mkdir(parents=True)
    _write(root / ".main", "kucherenko\n")
    _write(root / "order", "doe\ntalent\nkucherenko\nserhii\n")
    names = accounts.list_cleon_account_names(env={"CLEON_HOME": str(root)}, home=tmp_path)
    assert names == ["doe", "talent", "kucherenko", "serhii"]
    assert accounts.list_cleon_accounts(env={"CLEON_HOME": str(root)}, home=tmp_path) == [
        "@doe",
        "@talent",
        "@kucherenko",
        "@serhii",
    ]


def test_cleon_without_order_only_folders_with_claude_json_plus_main(tmp_path: Path):
    root = tmp_path / ".cleon"
    (root / "skailex").mkdir(parents=True)
    _write(root / "skailex" / ".claude.json", "{}")
    (root / "artifacts").mkdir()
    (root / "desktop-talent").mkdir()
    (root / "empty").mkdir()
    assert accounts.list_cleon_account_names(env={"CLEON_HOME": str(root)}, home=tmp_path) == [
        "main",
        "skailex",
    ]
    _write(root / ".main", "kucherenko\n")
    assert accounts.list_cleon_account_names(env={"CLEON_HOME": str(root)}, home=tmp_path) == [
        "kucherenko",
        "skailex",
    ]


def test_cleon_main_account_paths_and_status(tmp_path: Path):
    root = tmp_path / ".cleon"
    root.mkdir()
    _write(root / ".main", "kucherenko\n")
    _write(root / "order", "kucherenko\ndoe\n")
    (root / "doe").mkdir()
    _write(tmp_path / ".claude.json", '{"oauthAccount": {"emailAddress": "main@example.com"}}')
    _write(
        tmp_path / ".claude" / "quota.json",
        '{"account": "main@example.com", "updated_at": 1000000,'
        ' "five_hour": {"used_percentage": 33, "resets_at": 1000600},'
        ' "seven_day": {"used_percentage": 40, "resets_at": 1086400}}',
    )
    _write(root / "doe" / ".claude.json", "{}")  # not logged in
    now = 1_000_000.0
    statuses = accounts.cleon_account_statuses(env={"CLEON_HOME": str(root)}, home=tmp_path, now=now)
    assert [s.name for s in statuses] == ["kucherenko", "doe"]
    main = statuses[0]
    assert main.email == "main@example.com"
    assert main.logged_in and main.status == "ready"
    assert main.five_hour.used_percentage == 33 and main.five_hour.resets_at == 1_000_600
    assert main.seven_day.used_percentage == 40
    assert statuses[1].status == "not_logged_in" and statuses[1].status_label == "Not logged in"


def test_cleon_quota_expired_mismatch_missing_and_near_limit(tmp_path: Path):
    root = tmp_path / ".cleon"
    (root / "doe").mkdir(parents=True)
    _write(root / ".main", "main\n")
    _write(root / "order", "doe\n")
    _write(root / ".reserve-5h", "5\n")
    _write(root / ".reserve", "5\n")
    _write(root / "doe" / ".claude.json", '{"oauthAccount": {"emailAddress": "doe@example.com"}}')
    now = 1_000_000.0

    # Expired 5h window → 0%; missing weekly on a matching file → 0% known.
    _write(
        root / "doe" / "quota.json",
        '{"account": "doe@example.com", "five_hour": {"used_percentage": 90, "resets_at": 999000}}',
    )
    st = accounts.cleon_account_status("doe", env={"CLEON_HOME": str(root)}, home=tmp_path, now=now)
    assert st.five_hour == accounts.QuotaWindow(0, None, True)
    assert st.seven_day == accounts.QuotaWindow(0, None, True)
    assert st.quota_known and st.status == "ready"

    # Mismatched account email → stale / unknown quota.
    _write(
        root / "doe" / "quota.json",
        '{"account": "other@example.com", "five_hour": {"used_percentage": 50, "resets_at": 1000600},'
        ' "seven_day": {"used_percentage": 50, "resets_at": 1086400}}',
    )
    st = accounts.cleon_account_status("doe", env={"CLEON_HOME": str(root)}, home=tmp_path, now=now)
    assert not st.quota_known
    assert st.five_hour.known is False and st.seven_day.known is False

    # Near the 5h reserve (96% with reserve 5 → max 95).
    _write(
        root / "doe" / "quota.json",
        '{"account": "doe@example.com",'
        ' "five_hour": {"used_percentage": 96, "resets_at": 1000600},'
        ' "seven_day": {"used_percentage": 10, "resets_at": 1086400}}',
    )
    st = accounts.cleon_account_status("doe", env={"CLEON_HOME": str(root)}, home=tmp_path, now=now)
    assert st.status == "near_limit" and st.status_label == "Near limit"
    assert st.five_hour.used_percentage == 96


def test_cleon_format_reset_span_and_quota_line():
    assert accounts.format_reset_span(31 * 60) == "31m"
    assert accounts.format_reset_span(3600 + 12 * 60) == "1h 12m"
    assert accounts.format_reset_span(3 * 86400 + 20 * 3600) == "3d 20h"
    window = accounts.QuotaWindow(33, 1_000_000 + 31 * 60, True)
    assert accounts.format_quota_line(window, now=1_000_000) == "33% · resets in 31m"
    assert accounts.format_quota_line(window, now=1_000_000, label="5h") == "5h 33% · resets in 31m"
    assert accounts.format_quota_line(accounts.QuotaWindow(0, None, False)) == "—"


def test_claude_config_dir_main_nil_other_realpath(tmp_path: Path):
    real = tmp_path / ".claude-accounts"
    real.mkdir()
    _write(real / ".main", "kucherenko\n")
    (real / "serhii").mkdir()
    link = tmp_path / ".cleon"
    link.symlink_to(real)
    env = {"CLEON_HOME": str(link)}
    assert accounts.claude_config_dir("@kucherenko", env=env, home=tmp_path) is None
    assert accounts.claude_config_dir("", env=env, home=tmp_path) is None
    path = accounts.claude_config_dir("@serhii", env=env, home=tmp_path)
    assert path == str((real / "serhii").resolve())
    assert path == str(accounts.cleon_home(env, tmp_path) / "serhii")
