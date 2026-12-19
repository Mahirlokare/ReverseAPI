import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from app.cli_adapter import CLIEngineAdapter, resolve_cli_command


def test_isolated_home_and_whitelisted_env(tmp_path: Path, monkeypatch):
    """Subprocess env must isolate HOME/.reverse-api and never leak unrelated host secrets."""
    monkeypatch.setenv("UNRELATED_HOST_SECRET", "super-secret-value-123456")
    adapter = CLIEngineAdapter("proj-1", "run-1", storage_root=tmp_path)

    assert adapter.isolated_home.is_dir()
    assert adapter.reverse_api_home.is_dir()
    assert adapter.output_dir.is_dir()

    env = adapter._build_env()
    assert env["HOME"] == str(adapter.isolated_home)
    assert "UNRELATED_HOST_SECRET" not in env
    if os.name == "nt":
        assert env["USERPROFILE"] == str(adapter.isolated_home)


def test_build_agent_command_uses_argument_array(tmp_path: Path):
    adapter = CLIEngineAdapter("proj-2", "run-2", storage_root=tmp_path)
    cmd = adapter.build_agent_command(
        cmd_prefix=["reverse-api-engineer"],
        target_url="https://httpbin.org",
        task_prompt="find /get endpoint; rm -rf /",
        language="python",
        model="claude-sonnet-5-5",
        headless=True,
    )
    assert cmd[0] == "reverse-api-engineer"
    assert cmd[1] == "agent"
    assert "-u" in cmd and cmd[cmd.index("-u") + 1] == "https://httpbin.org"
    assert "-p" in cmd and cmd[cmd.index("-p") + 1] == "find /get endpoint; rm -rf /"
    assert "-o" in cmd and cmd[cmd.index("-o") + 1] == str(adapter.output_dir)
    assert "--json-stream" in cmd
    assert "--headless" in cmd
    assert "-m" in cmd and cmd[cmd.index("-m") + 1] == "claude-sonnet-5-5"


def test_ndjson_stream_and_stderr_sanitization(tmp_path: Path, monkeypatch):
    """Adapter parses NDJSON lines, falls back on plain text, and sanitizes leaked secrets in stderr."""
    dummy_secret = "dummy-anthropic-redaction-check-999999"
    monkeypatch.setenv("ANTHROPIC_API_KEY", dummy_secret)
    adapter = CLIEngineAdapter("proj-3", "run-3", storage_root=tmp_path)

    script = (
        "import json, sys\n"
        "print(json.dumps({'type': 'status_changed', 'status': 'capturing_traffic', 'message': 'Capturing'}), flush=True)\n"
        "print('plain non-json stdout line', flush=True)\n"
        f"print('error using key {dummy_secret}', file=sys.stderr, flush=True)\n"
        "sys.exit(2)\n"
    )
    events: list[dict] = []
    rc = adapter.execute_agent_run(
        target_url="https://httpbin.org",
        task_prompt="test",
        language="python",
        on_event=events.append,
        is_cancelled=lambda: False,
        cmd_override=[sys.executable, "-c", script],
    )

    assert rc == 2
    assert any(e.get("type") == "status_changed" and e.get("status") == "capturing_traffic" for e in events)
    assert any(e.get("type") == "step_logged" and "plain non-json stdout line" in e.get("message", "") for e in events)
    assert dummy_secret not in adapter.last_stderr
    assert "***REDACTED***" in adapter.last_stderr


def test_process_group_cancellation(tmp_path: Path):
    """Cancellation must terminate a running subprocess cleanly and return -15."""
    adapter = CLIEngineAdapter("proj-4", "run-4", storage_root=tmp_path)
    cancel_flag = {"cancelled": False}

    def trigger_cancel():
        time.sleep(0.4)
        cancel_flag["cancelled"] = True

    t = threading.Thread(target=trigger_cancel, daemon=True)
    t.start()

    script = (
        "import time\n"
        "for i in range(50):\n"
        "    print(f'tick {i}', flush=True)\n"
        "    time.sleep(0.2)\n"
    )
    events: list[dict] = []
    start = time.monotonic()
    rc = adapter.execute_agent_run(
        target_url="https://httpbin.org",
        task_prompt="cancel me",
        language="python",
        on_event=events.append,
        is_cancelled=lambda: cancel_flag["cancelled"],
        cmd_override=[sys.executable, "-c", script],
    )
    elapsed = time.monotonic() - start
    assert rc == -15
    assert elapsed < 8.0


def test_health_check_structure(tmp_path: Path):
    adapter = CLIEngineAdapter("health", "check", storage_root=tmp_path)
    info = adapter.health_check()
    assert "available" in info
    assert "playwright" in info
    print("CLI health_check:", json.dumps(info, indent=2))


def test_real_cli_httpbin_discovery(tmp_path: Path):
    """Verify CLI health & dry-run against https://httpbin.org; run full LLM agent when API key is configured."""
    cmd_prefix = resolve_cli_command()
    if cmd_prefix is None:
        pytest.skip("reverse-api-engineer CLI is not installed in backend/.venv yet.")

    adapter = CLIEngineAdapter("live-test", "httpbin-run", storage_root=tmp_path)
    health = adapter.health_check()
    assert health["available"] is True
    assert health["playwright"]["installed"] is True

    if not os.environ.get("ANTHROPIC_API_KEY"):
        pytest.skip(
            "reverse-api-engineer and Playwright are installed and healthy; "
            "set ANTHROPIC_API_KEY in backend/.env to execute a live LLM discovery against https://httpbin.org."
        )

    events: list[dict] = []
    rc = adapter.execute_agent_run(
        target_url="https://httpbin.org",
        task_prompt="Discover the /get and /json public test endpoints.",
        language="python",
        on_event=events.append,
        is_cancelled=lambda: False,
        timeout_seconds=120,
    )
    print("Live run exit_code:", rc, "stderr:", adapter.last_stderr)
    assert rc == 0
    assert any(adapter.output_dir.iterdir())
