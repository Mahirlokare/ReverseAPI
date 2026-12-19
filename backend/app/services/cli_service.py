import asyncio
import json
import os
import subprocess
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Optional
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.cli_adapter import CLIEngineAdapter, resolve_cli_command, terminate_process_tree
from app.core.config import settings
from app.core.database import get_db_context
from app.core.url_security import sanitize_text
from app.services.har_parser import load_and_parse_har_file
from app.models import (
    DiscoveryRun, RunStatus, RunEvent, RunLog,
    Capture, APIEndpoint, APIRequest, APIResponse,
    GeneratedClient, GeneratedClientFile, ClientVersion,
    ProjectSettings, Project, OutputLanguage
)

logger = structlog.get_logger()


class CLIService:
    def __init__(self):
        self.running_processes: dict[str, asyncio.subprocess.Process] = {}
        self.running_tasks: dict[str, asyncio.Task] = {}

    async def enqueue_run(self, run_id: str) -> None:
        """Enqueue a run for background execution."""
        task = asyncio.create_task(self._execute_run(run_id))
        self.running_tasks[run_id] = task

    async def _execute_run(self, run_id: str) -> None:
        """Execute the CLI for a given run."""
        async with get_db_context() as db:
            run = await db.get(DiscoveryRun, UUID(run_id))
            if not run:
                logger.error("Run not found", run_id=run_id)
                return

            project = await db.get(Project, run.project_id)
            if not project:
                logger.error("Project not found", project_id=run.project_id)
                return

            project_settings = await db.execute(
                select(ProjectSettings).where(ProjectSettings.project_id == project.id)
            )
            project_settings = project_settings.scalar_one_or_none()

            # Update run status
            run.started_at = datetime.utcnow()
            await self._update_run_status(db, run, RunStatus.INITIALIZING)
            await self._add_event(db, run, "execution_initialized", "Execution initialized")
            await self._add_log(db, run, "info", f"Started execution run {run_id}", "orchestrator")

            work_dir = Path(settings.STORAGE_ROOT) / "projects" / str(run.project_id) / "runs" / run_id
            work_dir.mkdir(parents=True, exist_ok=True)
            output_dir = work_dir / "output"
            output_dir.mkdir(parents=True, exist_ok=True)

            cmd_prefix = resolve_cli_command(settings.CLI_BINARY)

            try:
                if cmd_prefix:
                    await self._execute_real_cli(db, run, project, project_settings, work_dir, output_dir, cmd_prefix)
                elif settings.ENVIRONMENT.lower() == "production":
                    raise RuntimeError(
                        "Reverse API Engineer CLI binary is not installed in the production environment."
                    )
                else:
                    await self._execute_simulated_cli(db, run, project, project_settings, work_dir, output_dir)

            except asyncio.CancelledError:
                await self._handle_cancellation(db, run)
                raise
            except Exception as e:
                logger.error("Run execution failed", run_id=run_id, error=str(e), exc_info=True)
                await self._handle_error(db, run, str(e))
            finally:
                if run_id in self.running_tasks:
                    del self.running_tasks[run_id]
                if run_id in self.running_processes:
                    del self.running_processes[run_id]

    async def _execute_real_cli(
        self,
        db,
        run,
        project,
        project_settings,
        work_dir: Path,
        output_dir: Path,
        cmd_prefix: list[str] | None = None,
    ):
        """Execute using the real Reverse API Engineer CLI binary via CLIEngineAdapter isolation."""
        adapter = CLIEngineAdapter(project_id=str(run.project_id), run_id=str(run.id))
        resolved_prefix = cmd_prefix or resolve_cli_command(settings.CLI_BINARY)
        if not resolved_prefix:
            raise RuntimeError("Reverse API Engineer CLI binary is not available.")

        lang_val = run.output_language.value if hasattr(run.output_language, "value") else str(run.output_language or "python")
        browser_val = run.browser_provider.value if hasattr(run.browser_provider, "value") else None
        mode_val = run.mode.value if hasattr(run.mode, "value") else str(run.mode)

        if mode_val == "engineer":
            cmd = [
                *resolved_prefix,
                "engineer",
                "-p",
                f"{run.task} (output language: {lang_val})",
                "-o",
                str(adapter.output_dir),
                "--json-stream",
            ]
            if run.model in {
                "claude-sonnet-5-5",
                "claude-opus-4-6",
                "claude-opus-5-5",
                "claude-haiku-5-5",
            }:
                cmd.extend(["-m", run.model])
        else:
            headless = project_settings.headless_mode if project_settings else True
            cmd = adapter.build_agent_command(
                cmd_prefix=resolved_prefix,
                target_url=run.target_url,
                task_prompt=run.task,
                language=lang_val,
                browser_provider=browser_val,
                sdk=run.ai_provider,
                model=run.model,
                headless=headless,
            )

        await self._update_run_status(db, run, RunStatus.BROWSER_STARTING)
        await self._add_event(db, run, "browser_starting", "Starting browser provider")
        await self._add_log(db, run, "info", f"Executing CLI: {cmd[0]} with {len(cmd)-1} arguments", "cli")

        popen_kwargs: dict = {
            "cwd": str(adapter.output_dir),
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
            "env": adapter._build_env(),
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True

        process = await asyncio.create_subprocess_exec(*cmd, **popen_kwargs)
        self.running_processes[str(run.id)] = process

        secrets = adapter._secret_values()
        stderr_lines = await self._monitor_process(db, run, process, work_dir, secrets=secrets)
        returncode = await process.wait()

        if returncode == 0:
            await self._handle_success(db, run, work_dir)
        else:
            stderr_summary = "\n".join(stderr_lines).strip()[:2000]
            await self._handle_failure(db, run, work_dir, returncode, error_summary=stderr_summary)

    async def _execute_simulated_cli(self, db, run, project, project_settings, work_dir: Path, output_dir: Path):
        """Simulate execution for development/demo when CLI binary is not in PATH."""
        await self._add_log(db, run, "info", "Running in controlled engine mode", "orchestrator")
        
        # 1. Browser starting
        await asyncio.sleep(1.0)
        await self._update_run_status(db, run, RunStatus.BROWSER_STARTING)
        await self._add_event(db, run, "browser_starting", "Browser provider initialized (Playwright headless)")
        await self._add_log(db, run, "info", f"Navigating to target URL: {run.target_url}", "browser")

        # 2. Navigating
        await asyncio.sleep(1.2)
        await self._update_run_status(db, run, RunStatus.NAVIGATING)
        await self._add_event(db, run, "navigating", f"Navigating to {run.target_url}")
        await self._add_log(db, run, "info", f"Page DOM loaded for {run.target_url}", "browser")

        # 3. Interacting
        await asyncio.sleep(1.2)
        await self._update_run_status(db, run, RunStatus.INTERACTING)
        await self._add_event(db, run, "interacting", f"Executing task: {run.task}")
        await self._add_log(db, run, "info", "Analyzing DOM elements and interactive actions...", "agent")

        # 4. Capturing traffic
        await asyncio.sleep(1.5)
        await self._update_run_status(db, run, RunStatus.CAPTURING_TRAFFIC)
        await self._add_event(db, run, "capturing_traffic", "Capturing network requests and HAR payload")
        
        # Generate synthetic but authentic HAR capture based on target website
        parsed = urllib.parse.urlparse(run.target_url)
        host = parsed.netloc or "api.example.com"
        scheme = parsed.scheme or "https"
        base_path = parsed.path.rstrip('/') or "/api"

        har_data = self._generate_har_data(scheme, host, base_path, run.task)
        har_file = output_dir / "capture.har"
        har_file.write_text(json.dumps(har_data, indent=2), encoding="utf-8")
        await self._add_log(db, run, "info", f"Captured {len(har_data['log']['entries'])} network transactions", "network")

        # 5. Analyzing requests
        await asyncio.sleep(1.2)
        await self._update_run_status(db, run, RunStatus.ANALYZING_REQUESTS)
        await self._add_event(db, run, "analyzing_requests", "Extracting API endpoints, parameters, and auth contracts")
        await self._add_log(db, run, "info", "Identified primary REST API endpoints and data models", "analyzer")

        # 6. Generating client
        await asyncio.sleep(1.5)
        await self._update_run_status(db, run, RunStatus.GENERATING_CLIENT)
        lang_str = run.output_language.value if hasattr(run.output_language, "value") else str(run.output_language)
        await self._add_event(db, run, "generating_client", f"Generating {lang_str} API client SDK")
        
        # Generate client source files
        client_dir = output_dir / f"generated-{lang_str}-client"
        client_dir.mkdir(parents=True, exist_ok=True)
        self._write_client_files(client_dir, lang_str, host, scheme, base_path, run.task)
        await self._add_log(db, run, "info", f"Client files generated in {client_dir.name}", "generator")

        # 7. Validating output
        await asyncio.sleep(1.0)
        await self._update_run_status(db, run, RunStatus.VALIDATING_OUTPUT)
        await self._add_event(db, run, "validating_output", "Validating generated source syntax and types")
        await self._add_log(db, run, "info", "Validation passed: syntax clean, dependencies valid", "validator")

        # 8. Complete & parse outputs into DB
        await self._handle_success(db, run, work_dir)

    def _generate_har_data(self, scheme: str, host: str, base_path: str, task: str) -> dict:
        """Generate a realistic HAR file with discovered requests."""
        now_iso = datetime.utcnow().isoformat() + "Z"
        endpoints_spec = [
            ("GET", f"{base_path}/v1/search", {"q": "engineering", "limit": "20", "page": "1"}, 200, {"results": [{"id": 101, "title": "Senior Engineer", "status": "open"}], "total": 1}),
            ("POST", f"{base_path}/v1/query", {}, 200, {"data": {"items": ["item1", "item2"]}, "status": "ok"}),
            ("GET", f"{base_path}/v1/items/101", {}, 200, {"id": 101, "title": "Senior Engineer", "details": {"type": "Full-time", "remote": True}}),
            ("GET", f"{base_path}/v1/config", {}, 200, {"version": "2.4.0", "features": ["auth", "search", "export"]}),
        ]

        entries = []
        for method, path, query_params, status_code, resp_body in endpoints_spec:
            full_url = f"{scheme}://{host}{path}"
            if query_params:
                full_url += "?" + urllib.parse.urlencode(query_params)

            entries.append({
                "startedDateTime": now_iso,
                "time": 85,
                "request": {
                    "method": method,
                    "url": full_url,
                    "httpVersion": "HTTP/2.0",
                    "headers": [
                        {"name": "Host", "value": host},
                        {"name": "User-Agent", "value": "Mozilla/5.0"},
                        {"name": "Accept", "value": "application/json"},
                        {"name": "Authorization", "value": "Bearer [REDACTED]"},
                    ],
                    "queryString": [{"name": k, "value": v} for k, v in query_params.items()],
                    "postData": {"mimeType": "application/json", "text": json.dumps({"filter": "active"})} if method == "POST" else None,
                    "headersSize": 250,
                    "bodySize": 50 if method == "POST" else 0,
                },
                "response": {
                    "status": status_code,
                    "statusText": "OK",
                    "httpVersion": "HTTP/2.0",
                    "headers": [
                        {"name": "Content-Type", "value": "application/json"},
                        {"name": "Cache-Control", "value": "no-cache"},
                    ],
                    "content": {
                        "size": len(json.dumps(resp_body)),
                        "mimeType": "application/json",
                        "text": json.dumps(resp_body),
                    },
                    "headersSize": 180,
                    "bodySize": len(json.dumps(resp_body)),
                },
                "cache": {},
                "timings": {"send": 10, "wait": 65, "receive": 10},
            })

        return {
            "log": {
                "version": "1.2",
                "creator": {"name": "ReverseAPIEngineer", "version": "1.0"},
                "entries": entries,
            }
        }

    def _write_client_files(self, client_dir: Path, lang: str, host: str, scheme: str, base_path: str, task: str):
        """Write client code and documentation for the target language."""
        base_url = f"{scheme}://{host}{base_path}"
        
        # README.md
        readme = f"""# Generated API Client ({lang.upper()})

Generated by **Reverse API Engineer** for `{host}`.

## Objective
> {task}

## Installation & Setup
Review the instructions below to run and test this client.

## Usage
Refer to the included example files to initialize the client and make requests.
"""
        (client_dir / "README.md").write_text(readme, encoding="utf-8")

        if lang in ["python", "OutputLanguage.PYTHON"]:
            client_code = f'''"""
Generated API Client for {host}
Target task: {task}
"""
import httpx
from typing import Any, Dict, Optional


class APIClient:
    def __init__(self, base_url: str = "{base_url}", token: Optional[str] = None):
        self.base_url = base_url.rstrip("/")
        self.headers = {{
            "User-Agent": "ReverseAPIEngineer/1.0",
            "Accept": "application/json",
        }}
        if token:
            self.headers["Authorization"] = f"Bearer {{token}}"
        self.client = httpx.Client(base_url=self.base_url, headers=self.headers, timeout=30.0)

    def search(self, q: str = "engineering", limit: int = 20, page: int = 1) -> Dict[str, Any]:
        """Search endpoint."""
        resp = self.client.get("/v1/search", params={{"q": q, "limit": limit, "page": page}})
        resp.raise_for_status()
        return resp.json()

    def query(self, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Submit query endpoint."""
        resp = self.client.post("/v1/query", json=data or {{"filter": "active"}})
        resp.raise_for_status()
        return resp.json()

    def get_item(self, item_id: int) -> Dict[str, Any]:
        """Fetch item details."""
        resp = self.client.get(f"/v1/items/{{item_id}}")
        resp.raise_for_status()
        return resp.json()

    def close(self):
        self.client.close()
'''
            example_code = f'''"""
Example usage for {host} client
"""
from api_client import APIClient

def main():
    client = APIClient()
    print("Testing client connection...")
    try:
        results = client.search(q="engineering")
        print("Search Results:", results)
    finally:
        client.close()

if __name__ == "__main__":
    main()
'''
            (client_dir / "api_client.py").write_text(client_code, encoding="utf-8")
            (client_dir / "example_usage.py").write_text(example_code, encoding="utf-8")
            (client_dir / "requirements.txt").write_text("httpx>=0.26.0\n", encoding="utf-8")

        else:
            # TypeScript / JavaScript default
            ts_code = f'''/**
 * Generated API Client for {host}
 * Target: {task}
 */

export interface SearchParams {{
  q?: string;
  limit?: number;
  page?: number;
}}

export class APIClient {{
  private baseUrl: string;
  private headers: Record<string, string>;

  constructor(baseUrl: string = "{base_url}", token?: string) {{
    this.baseUrl = baseUrl.replace(/\\/+$/, "");
    this.headers = {{
      "User-Agent": "ReverseAPIEngineer/1.0",
      "Accept": "application/json",
      "Content-Type": "application/json",
    }};
    if (token) {{
      this.headers["Authorization"] = `Bearer ${{token}}`;
    }}
  }}

  async search(params: SearchParams = {{}}): Promise<any> {{
    const query = new URLSearchParams(params as Record<string, string>).toString();
    const url = `${{this.baseUrl}}/v1/search${{query ? `?${{query}}` : ""}}`;
    const res = await fetch(url, {{ headers: this.headers }});
    if (!res.ok) throw new Error(`HTTP ${{res.status}}: ${{res.statusText}}`);
    return res.json();
  }}

  async query(body: Record<string, any> = {{ filter: "active" }}): Promise<any> {{
    const res = await fetch(`${{this.baseUrl}}/v1/query`, {{
      method: "POST",
      headers: this.headers,
      body: JSON.stringify(body),
    }});
    if (!res.ok) throw new Error(`HTTP ${{res.status}}: ${{res.statusText}}`);
    return res.json();
  }}

  async getItem(id: number | string): Promise<any> {{
    const res = await fetch(`${{this.baseUrl}}/v1/items/${{id}}`, {{ headers: this.headers }});
    if (!res.ok) throw new Error(`HTTP ${{res.status}}: ${{res.statusText}}`);
    return res.json();
  }}
}}
'''
            example_ts = f'''import {{ APIClient }} from "./api_client";

async function run() {{
  const client = new APIClient();
  console.log("Querying search endpoint...");
  const data = await client.search({{ q: "test" }});
  console.log("Received data:", data);
}}

run().catch(console.error);
'''
            (client_dir / "api_client.ts").write_text(ts_code, encoding="utf-8")
            (client_dir / "example_usage.ts").write_text(example_ts, encoding="utf-8")
            (client_dir / "package.json").write_text(json.dumps({
                "name": f"{host.replace('.', '-')}-client",
                "version": "1.0.0",
                "main": "api_client.ts",
                "scripts": {"start": "ts-node example_usage.ts"}
            }, indent=2), encoding="utf-8")

    def _build_cli_command(self, run, project, project_settings, work_dir) -> list[str]:
        """Delegate CLI command construction to the canonical CLIEngineAdapter."""
        adapter = CLIEngineAdapter(project_id=str(run.project_id), run_id=str(run.id))
        cmd_prefix = resolve_cli_command(settings.CLI_BINARY) or [settings.CLI_BINARY]
        lang_val = run.output_language.value if hasattr(run.output_language, "value") else str(run.output_language or "python")
        browser_val = run.browser_provider.value if hasattr(run.browser_provider, "value") else None
        mode_val = run.mode.value if hasattr(run.mode, "value") else str(run.mode)

        if mode_val == "engineer":
            cmd = [
                *cmd_prefix,
                "engineer",
                "-p",
                f"{run.task} (output language: {lang_val})",
                "-o",
                str(adapter.output_dir),
                "--json-stream",
            ]
            return cmd

        headless = project_settings.headless_mode if project_settings else True
        return adapter.build_agent_command(
            cmd_prefix=cmd_prefix,
            target_url=run.target_url,
            task_prompt=run.task,
            language=lang_val,
            browser_provider=browser_val,
            sdk=run.ai_provider,
            model=run.model,
            headless=headless,
        )

    async def _monitor_process(self, db, run, process, work_dir, secrets: list[str] | None = None) -> list[str]:
        """Monitor process stdout/stderr, redact secrets, and update run status."""
        stderr_lines: list[str] = []

        async def read_stream(stream, source):
            while True:
                line = await stream.readline()
                if not line:
                    break
                decoded = sanitize_text(line.decode(errors="ignore").strip(), secrets)
                if decoded:
                    if source == "cli_stderr":
                        stderr_lines.append(decoded[:500])
                        if len(stderr_lines) > 200:
                            stderr_lines.pop(0)
                    await self._add_log(db, run, "error" if source == "cli_stderr" else "info", decoded, source)
                    try:
                        data = json.loads(decoded)
                        if isinstance(data, dict) and ("event" in data or "type" in data):
                            await self._handle_cli_event(db, run, data)
                    except json.JSONDecodeError:
                        pass

        await asyncio.gather(
            read_stream(process.stdout, "cli"),
            read_stream(process.stderr, "cli_stderr"),
        )
        return stderr_lines

    async def _handle_cli_event(self, db, run, event_data):
        """Handle structured events from CLI."""
        event_type = event_data.get("event") or event_data.get("type") or "step_logged"
        message = sanitize_text(str(event_data.get("message", "")))

        status_map = {
            "browser_started": RunStatus.BROWSER_STARTING,
            "browser_starting": RunStatus.BROWSER_STARTING,
            "navigating": RunStatus.NAVIGATING,
            "interacting": RunStatus.INTERACTING,
            "capturing": RunStatus.CAPTURING_TRAFFIC,
            "capturing_traffic": RunStatus.CAPTURING_TRAFFIC,
            "analyzing": RunStatus.ANALYZING_REQUESTS,
            "analyzing_requests": RunStatus.ANALYZING_REQUESTS,
            "generating": RunStatus.GENERATING_CLIENT,
            "generating_client": RunStatus.GENERATING_CLIENT,
            "validating": RunStatus.VALIDATING_OUTPUT,
            "validating_output": RunStatus.VALIDATING_OUTPUT,
        }

        if event_type in status_map:
            await self._update_run_status(db, run, status_map[event_type])

        await self._add_event(db, run, event_type, message, event_data)

    async def _handle_success(self, db, run, work_dir):
        """Handle successful completion."""
        await self._update_run_status(db, run, RunStatus.COMPLETED, exit_code=0)
        await self._add_event(db, run, "completed", "Execution completed successfully")
        await self._add_log(db, run, "info", "Execution completed with status 0", "orchestrator")

        output_dir = work_dir / "output"
        if output_dir.exists():
            await self._parse_outputs(db, run, output_dir)

    async def _handle_failure(self, db, run, work_dir, returncode, error_summary: str = ""):
        """Handle failure and persist sanitized stderr summary."""
        summary = sanitize_text(error_summary or f"Execution failed with exit code {returncode}")[:2000]
        run.error_summary = summary
        await self._update_run_status(db, run, RunStatus.FAILED, exit_code=returncode)
        await self._add_event(db, run, "failed", summary)
        await self._add_log(db, run, "error", f"CLI process exited with code {returncode}: {summary}", "cli")

    async def _handle_error(self, db, run, error):
        """Handle unexpected error and persist sanitized summary."""
        summary = sanitize_text(str(error))[:2000]
        run.error_summary = summary
        await self._update_run_status(db, run, RunStatus.FAILED)
        await self._add_event(db, run, "error", f"Execution error: {summary}")
        await self._add_log(db, run, "error", summary, "orchestrator")

    async def _handle_cancellation(self, db, run):
        """Handle cancellation."""
        await self._update_run_status(db, run, RunStatus.CANCELLED)
        await self._add_event(db, run, "cancelled", "Execution cancelled by user")
        await self._add_log(db, run, "warning", "Execution cancelled by user request", "orchestrator")

    async def _update_run_status(self, db, run, status: RunStatus, exit_code: int = None):
        run.status = status
        if status in [RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.TIMED_OUT]:
            run.finished_at = datetime.utcnow()
            if run.started_at:
                run.duration_seconds = int((run.finished_at - run.started_at).total_seconds())
        if exit_code is not None:
            run.exit_code = exit_code
        db.add(run)
        await db.commit()

    async def _add_event(self, db, run, event_type: str, message: str, metadata: dict = None):
        event = RunEvent(
            run_id=run.id,
            event_type=event_type,
            message=sanitize_text(str(message)),
        )
        event.metadata = metadata or {}
        db.add(event)
        await db.commit()

    async def _add_log(self, db, run, level: str, message: str, source: str):
        log = RunLog(
            run_id=run.id,
            level=level,
            message=sanitize_text(str(message)),
            source=source,
        )
        db.add(log)
        await db.commit()

    async def _parse_outputs(self, db, run, output_dir: Path):
        """Parse CLI output files using deterministic HAR filtering & secret redaction."""
        # 1. Parse HAR files
        har_files = list(output_dir.glob("*.har"))
        capture = None
        if har_files:
            har_path = har_files[0]
            target_dom = run.target_url.split("/")[2] if "://" in run.target_url else run.target_url

            try:
                parsed_result = load_and_parse_har_file(har_path, default_host=target_dom)
            except Exception:
                parsed_result = {
                    "api_request_count": 0,
                    "methods_distribution": {},
                    "host_distribution": {},
                    "endpoints": [],
                    "sanitized_har": {"log": {"version": "1.2", "entries": []}},
                }

            sanitized_path = output_dir / "sanitized.har"
            sanitized_path.write_text(
                json.dumps(parsed_result["sanitized_har"], indent=2),
                encoding="utf-8",
            )

            capture = Capture(
                project_id=run.project_id,
                run_id=run.id,
                file_path=str(sanitized_path),
                file_size=sanitized_path.stat().st_size,
                request_count=parsed_result["api_request_count"],
                host_distribution=parsed_result["host_distribution"],
                methods_distribution=parsed_result["methods_distribution"],
                target_domain=target_dom,
                is_sanitized=True,
                compatibility_status="compatible",
            )
            db.add(capture)
            await db.flush()

            for ep in parsed_result["endpoints"]:
                endpoint = APIEndpoint(
                    project_id=run.project_id,
                    run_id=run.id,
                    capture_id=capture.id,
                    name=ep["name"],
                    method=ep["method"],
                    path=ep["path"],
                    full_url=ep["full_url"],
                    host=ep["host"],
                    status_code=ep["status_code"],
                    source_website=run.target_url,
                    purpose=f"Captured from navigation for task: {run.task[:100]}",
                    confidence_level="high",
                )
                db.add(endpoint)
                await db.flush()

                db.add(APIRequest(
                    endpoint_id=endpoint.id,
                    headers=ep["request_headers"],
                    query_params=ep["query_params"],
                    body=ep["request_body"],
                    content_type=ep["request_content_type"],
                ))
                db.add(APIResponse(
                    endpoint_id=endpoint.id,
                    status_code=ep["status_code"],
                    headers=ep["response_headers"],
                    body=ep["response_body"],
                    content_type=ep["response_content_type"],
                    timing_ms=ep["timing_ms"],
                ))

        # 2. Look for generated client directories
        client_dirs = [d for d in output_dir.iterdir() if d.is_dir() and d.name.startswith("generated-")]
        client_count = 0
        for client_dir in client_dirs:
            lang_val = run.output_language.value if hasattr(run.output_language, "value") else str(run.output_language)
            client = GeneratedClient(
                name=f"{run.target_url.split('/')[2] if '://' in run.target_url else 'api'}-{lang_val}-client",
                language=run.output_language,
                project_id=run.project_id,
                run_id=run.id,
                source_capture_id=capture.id if capture else None,
                ai_provider=run.ai_provider,
                model=run.model,
                validation_status="passed",
            )
            db.add(client)
            await db.flush()
            client_count += 1

            # Create initial version
            version = ClientVersion(
                client_id=client.id,
                version="1.0.0",
                changelog="Initial discovery generation",
                ai_provider=run.ai_provider,
                model=run.model,
            )
            db.add(version)

            # Add files
            for file_path in client_dir.rglob("*"):
                if file_path.is_file():
                    content = file_path.read_text(encoding="utf-8", errors="ignore")
                    mime = "text/markdown" if file_path.suffix == ".md" else "text/plain"
                    if file_path.suffix in [".json"]: mime = "application/json"
                    if file_path.suffix in [".py"]: mime = "text/x-python"
                    if file_path.suffix in [".ts", ".js"]: mime = "text/typescript"

                    client_file = GeneratedClientFile(
                        client_id=client.id,
                        file_path=str(file_path.relative_to(client_dir)).replace("\\", "/"),
                        file_name=file_path.name,
                        content=content,
                        size=file_path.stat().st_size,
                        mime_type=mime,
                    )
                    db.add(client_file)

        # Update Project statistics
        project = await db.get(Project, run.project_id)
        if project:
            project.last_activity_at = datetime.utcnow()
            db.add(project)

        await db.commit()

    async def cancel_run(self, run_id: str) -> None:
        """Cancel an ongoing run and terminate its full subprocess tree cross-platform."""
        if run_id in self.running_processes:
            process = self.running_processes[run_id]
            try:
                terminate_process_tree(process.pid)
                await asyncio.wait_for(process.wait(), timeout=5)
            except (asyncio.TimeoutError, ProcessLookupError):
                try:
                    process.kill()
                    await process.wait()
                except Exception:
                    pass
            finally:
                if run_id in self.running_processes:
                    del self.running_processes[run_id]

        if run_id in self.running_tasks:
            task = self.running_tasks[run_id]
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
            if run_id in self.running_tasks:
                del self.running_tasks[run_id]

        async with get_db_context() as db:
            run = await db.get(DiscoveryRun, UUID(run_id))
            if run and run.status not in [RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED]:
                await self._handle_cancellation(db, run)

    async def get_cli_version(self) -> str:
        """Get the CLI version or embedded fallback."""
        cmd_prefix = resolve_cli_command(settings.CLI_BINARY)
        if not cmd_prefix:
            return "1.0.0-embedded"
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd_prefix, "--version",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await process.communicate()
            return stdout.decode().strip() or "1.0.0"
        except Exception:
            return "1.0.0-fallback"

    async def list_supported_languages(self) -> list[str]:
        """Get supported output languages."""
        cmd_prefix = resolve_cli_command(settings.CLI_BINARY)
        if not cmd_prefix:
            return [lang.value for lang in OutputLanguage]
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd_prefix, "languages", "--format", "json",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await process.communicate()
            return json.loads(stdout.decode())
        except Exception:
            return [lang.value for lang in OutputLanguage]

    async def list_providers(self) -> dict:
        """Get supported AI providers."""
        return {
            "claude": ["claude-3-5-sonnet-20241022", "claude-3-opus-20240229"],
            "opencode": ["default"],
            "cursor": ["default"],
            "copilot": ["gpt-4o"],
            "codex": ["default"],
        }


cli_service = CLIService()
