import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

from app.core.config import settings
from app.core.url_security import sanitize_text

_PROVIDER_ENV_KEYS = (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
)


def resolve_cli_command(cli_binary: str | None = None) -> list[str] | None:
    """Dynamically resolve the reverse-api-engineer executable command prefix.

    Checks:
      1. Explicit/configured binary path or PATH lookup (`shutil.which`)
      2. Adjacent virtualenv Scripts/bin directory next to `sys.executable`
      3. `python -m reverse_api` fallback when the module is importable
    """
    binary_name = cli_binary or settings.CLI_BINARY or "reverse-api-engineer"

    # 1. Exact path or PATH lookup
    found = shutil.which(binary_name)
    if found:
        return [found]

    # 2. Check venv Scripts/bin next to the active Python interpreter
    exe_dir = Path(sys.executable).resolve().parent
    for candidate_name in (binary_name, f"{binary_name}.exe", f"{binary_name}.cmd"):
        candidate = exe_dir / candidate_name
        if candidate.is_file():
            return [str(candidate)]

    # 3. Module fallback
    if importlib.util.find_spec("reverse_api") is not None:
        return [sys.executable, "-m", "reverse_api"]

    return None


class CLIEngineAdapter:
    """Isolated, cross-platform subprocess adapter for the Reverse API Engineer CLI."""

    def __init__(self, project_id: str, run_id: str, storage_root: Path | None = None):
        self.project_id = str(project_id)
        self.run_id = str(run_id)
        root = Path(storage_root or settings.STORAGE_ROOT).resolve()
        self.run_dir = root / "projects" / self.project_id / "runs" / self.run_id
        self.isolated_home = self.run_dir / "env"
        self.reverse_api_home = self.isolated_home / ".reverse-api"
        self.output_dir = self.run_dir / "output"

        self.isolated_home.mkdir(parents=True, exist_ok=True)
        self.reverse_api_home.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._write_isolated_config()

        self.last_stderr: str = ""

    def _write_isolated_config(self) -> None:
        """Write isolated per-run reverse-api config.json honoring configured free/paid SDK."""
        configured_sdk = (getattr(settings, "RAE_SDK", None) or os.environ.get("RAE_SDK") or "opencode").strip().lower()
        # Automatically fall back to free OpenCode if Claude is selected without an API key
        if configured_sdk == "claude" and not (settings.ANTHROPIC_API_KEY or os.environ.get("ANTHROPIC_API_KEY")):
            configured_sdk = "opencode"

        opencode_provider = (
            getattr(settings, "RAE_OPENCODE_PROVIDER", None)
            or os.environ.get("RAE_OPENCODE_PROVIDER")
            or "opencode"
        ).strip()
        opencode_model = (
            getattr(settings, "RAE_OPENCODE_MODEL", None)
            or os.environ.get("RAE_OPENCODE_MODEL")
            or "big-pickle"
        ).strip()
        opencode_base_url = (
            getattr(settings, "RAE_OPENCODE_BASE_URL", None)
            or os.environ.get("RAE_OPENCODE_BASE_URL")
            or "http://127.0.0.1:4096"
        ).strip()
        ollama_base_url = (
            getattr(settings, "RAE_OLLAMA_BASE_URL", None)
            or os.environ.get("RAE_OLLAMA_BASE_URL")
            or "http://127.0.0.1:11434"
        ).strip()

        config_payload = {
            "sdk": configured_sdk,
            "agent_provider": "chrome-mcp",
            "opencode_provider": opencode_provider,
            "opencode_model": opencode_model,
            "opencode_auto_start": True,
            "opencode_base_url": opencode_base_url,
            "ollama_auto_start": True,
            "ollama_base_url": ollama_base_url,
            "output_dir": str(self.output_dir),
            "real_time_sync": True,
        }
        config_path = self.reverse_api_home / "config.json"
        config_path.write_text(json.dumps(config_payload, indent=2), encoding="utf-8")

    def _secret_values(self) -> list[str]:
        secrets: list[str] = []
        for key in _PROVIDER_ENV_KEYS:
            val = getattr(settings, key, None) or os.environ.get(key)
            if val:
                secrets.append(str(val))
        return secrets

    def _build_env(self) -> dict[str, str]:
        """Build a minimal, whitelisted environment with per-run isolated HOME."""
        env: dict[str, str] = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(self.isolated_home),
            "PYTHONUNBUFFERED": "1",
        }
        # Windows requires USERPROFILE + system/temp/npm vars for Python, Playwright, and npx (OpenCode)
        if os.name == "nt":
            env["USERPROFILE"] = str(self.isolated_home)
            for win_key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT", "APPDATA", "LOCALAPPDATA"):
                if win_key in os.environ:
                    env[win_key] = os.environ[win_key]
        else:
            env["XDG_CONFIG_HOME"] = str(self.isolated_home / ".config")
            env["XDG_DATA_HOME"] = str(self.isolated_home / ".local" / "share")

        # Keep npm/npx cache inside isolated home so opencode-ai can start cleanly
        env.setdefault("npm_config_cache", str(self.isolated_home / ".npm-cache"))

        # Forward OpenCode / Ollama URLs & optional server auth if configured
        for opt_key in ("OPENCODE_SERVER_PASSWORD", "OPENCODE_SERVER_USERNAME", "RAE_OLLAMA_BASE_URL"):
            if opt_key in os.environ and os.environ[opt_key]:
                env[opt_key] = os.environ[opt_key]

        if settings.PLAYWRIGHT_BROWSERS_PATH:
            env["PLAYWRIGHT_BROWSERS_PATH"] = settings.PLAYWRIGHT_BROWSERS_PATH
        elif "PLAYWRIGHT_BROWSERS_PATH" in os.environ:
            env["PLAYWRIGHT_BROWSERS_PATH"] = os.environ["PLAYWRIGHT_BROWSERS_PATH"]

        # Pass only explicitly allowlisted AI provider keys
        for key in _PROVIDER_ENV_KEYS:
            val = getattr(settings, key, None) or os.environ.get(key)
            if val:
                env[key] = str(val)

        return env

    @staticmethod
    def _check_playwright_chromium() -> dict:
        if importlib.util.find_spec("playwright") is None:
            return {"installed": False, "error": "playwright package not installed"}
        return {"installed": True}

    def health_check(self) -> dict:
        """Check CLI executable resolution, version, and Playwright availability."""
        cmd_prefix = resolve_cli_command()
        playwright_status = self._check_playwright_chromium()
        if not cmd_prefix:
            return {
                "available": False,
                "error": (
                    f"CLI binary '{settings.CLI_BINARY}' not found in PATH or virtualenv, "
                    "and 'reverse_api' module is not installed."
                ),
                "playwright": playwright_status,
            }

        try:
            res = subprocess.run(
                [*cmd_prefix, "--version"],
                capture_output=True,
                text=True,
                timeout=10,
                env=self._build_env(),
            )
            return {
                "available": res.returncode == 0,
                "command": cmd_prefix,
                "version": (res.stdout or res.stderr).strip(),
                "playwright": playwright_status,
            }
        except Exception as exc:
            return {
                "available": False,
                "command": cmd_prefix,
                "error": sanitize_text(str(exc), self._secret_values()),
                "playwright": playwright_status,
            }

    _SUPPORTED_CLI_MODELS = frozenset({
        "claude-sonnet-5-5",
        "claude-opus-4-6",
        "claude-opus-5-5",
        "claude-haiku-5-5",
    })

    def build_agent_command(
        self,
        cmd_prefix: list[str],
        target_url: str,
        task_prompt: str,
        language: str,
        browser_provider: Optional[str] = None,
        sdk: Optional[str] = None,
        model: Optional[str] = None,
        headless: bool = True,
    ) -> list[str]:
        """Construct the argument array matching reverse-api-engineer 0.17.x flags (argument arrays only, never shell strings)."""
        cmd = [
            *cmd_prefix,
            "agent",
            "-u",
            target_url,
            "-p",
            task_prompt,
            "-o",
            str(self.output_dir),
            "--json-stream",
        ]
        if headless:
            cmd.append("--headless")
        if model and model in self._SUPPORTED_CLI_MODELS:
            cmd.extend(["-m", model])
        elif sdk and sdk in self._SUPPORTED_CLI_MODELS:
            cmd.extend(["-m", sdk])
        return cmd

    def execute_agent_run(
        self,
        target_url: str,
        task_prompt: str,
        language: str,
        on_event: Callable[[dict], None],
        is_cancelled: Callable[[], bool],
        browser_provider: Optional[str] = None,
        sdk: Optional[str] = None,
        cmd_override: Optional[list[str]] = None,
        timeout_seconds: Optional[int] = None,
    ) -> int:
        """Execute an isolated CLI run, streaming NDJSON stdout and capturing sanitized stderr."""
        if cmd_override is not None:
            cmd = list(cmd_override)
        else:
            cmd_prefix = resolve_cli_command()
            if not cmd_prefix:
                self.last_stderr = (
                    f"CLI binary '{settings.CLI_BINARY}' not found and 'reverse_api' module is not installed."
                )
                on_event({"type": "run_failed", "status": "failed", "message": self.last_stderr})
                return 127
            cmd = self.build_agent_command(
                cmd_prefix=cmd_prefix,
                target_url=target_url,
                task_prompt=task_prompt,
                language=language,
                browser_provider=browser_provider,
                sdk=sdk,
            )

        secrets = self._secret_values()
        popen_kwargs: dict = {
            "cwd": str(self.output_dir),
            "env": self._build_env(),
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "bufsize": 1,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True

        proc = subprocess.Popen(cmd, **popen_kwargs)
        stderr_lines: list[str] = []

        def _drain_stderr() -> None:
            assert proc.stderr is not None
            for raw_err in proc.stderr:
                clean_err = sanitize_text(raw_err.rstrip("\r\n"), secrets)
                if clean_err:
                    stderr_lines.append(clean_err[:500])
                    if len(stderr_lines) > 200:
                        stderr_lines.pop(0)

        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        stderr_thread.start()

        effective_timeout = timeout_seconds or settings.MAX_RUN_TIMEOUT_SECONDS
        timed_out = False
        cancelled = False

        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                if is_cancelled():
                    cancelled = True
                    self._terminate_process_group(proc)
                    break

                line = raw_line.strip()
                if not line:
                    continue

                safe_line = sanitize_text(line, secrets)
                try:
                    parsed = json.loads(safe_line)
                    if isinstance(parsed, dict):
                        on_event(parsed)
                    else:
                        on_event({"type": "step_logged", "message": safe_line[:500]})
                except json.JSONDecodeError:
                    on_event({"type": "step_logged", "message": safe_line[:500]})

            if not cancelled:
                try:
                    proc.wait(timeout=min(30, effective_timeout))
                except subprocess.TimeoutExpired:
                    timed_out = True
                    self._terminate_process_group(proc)
        except subprocess.TimeoutExpired:
            timed_out = True
            self._terminate_process_group(proc)
        finally:
            if proc.poll() is None:
                self._terminate_process_group(proc)
            stderr_thread.join(timeout=5)
            self.last_stderr = "\n".join(stderr_lines).strip()[:2000]

        if cancelled:
            return -15
        if timed_out:
            return -9
        return int(proc.returncode if proc.returncode is not None else -1)

    @staticmethod
    def _terminate_process_group(proc: subprocess.Popen) -> None:
        """Cross-platform process-tree termination (Windows taskkill /T, POSIX killpg)."""
        if proc.poll() is not None:
            return

        terminate_process_tree(proc.pid)
        try:
            proc.wait(timeout=5)
        except Exception:
            if proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except Exception:
                    pass


def terminate_process_tree(pid: int) -> None:
    """Terminate a process and all descendants on Windows (taskkill /F /T) or POSIX (killpg)."""
    if os.name == "nt":
        try:
            taskkill = shutil.which("taskkill")
            if taskkill:
                subprocess.run(
                    [taskkill, "/F", "/T", "/PID", str(pid)],
                    capture_output=True,
                    timeout=5,
                )
                return
        except Exception:
            pass
        try:
            os.kill(pid, signal.CTRL_BREAK_EVENT)
        except Exception:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
    else:
        try:
            pgid = os.getpgid(pid)
            os.killpg(pgid, signal.SIGTERM)
        except Exception:
            try:
                pgid = os.getpgid(pid)
                os.killpg(pgid, signal.SIGKILL)
            except Exception:
                pass
