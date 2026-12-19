from pathlib import Path

import pytest
from fastapi import HTTPException

from app.cli_adapter import CLIEngineAdapter
from app.core.url_security import resolve_safe_storage_path, validate_target_url


@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://localhost/admin",
        "http://127.0.0.1:8000/api/v1/health",
        "http://[::1]:8000/",
        "http://0.0.0.0:8000/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://192.168.1.1/router",
        "http://172.16.0.5/private",
        "http://[::ffff:127.0.0.1]/secret",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://service.local/status",
        "http://db.internal/health",
        "file:///etc/passwd",
        "ftp://example.com/resource",
        "javascript:alert(1)",
        "",
    ],
)
def test_ssrf_guard_blocks_dangerous_urls(blocked_url: str):
    with pytest.raises(HTTPException) as exc_info:
        validate_target_url(blocked_url, resolve_dns=False)
    assert exc_info.value.status_code == 400


@pytest.mark.parametrize(
    "traversal_path",
    [
        "../../etc/passwd",
        "../../../windows/system32/drivers/etc/hosts",
        r"..\..\secret.env",
        "/etc/passwd",
    ],
)
def test_path_traversal_blocked(tmp_path: Path, traversal_path: str):
    with pytest.raises(HTTPException) as exc_info:
        resolve_safe_storage_path(tmp_path, traversal_path)
    assert exc_info.value.status_code == 403


def test_command_injection_in_task_prompt_stays_literal_arg(tmp_path: Path):
    adapter = CLIEngineAdapter("sec-proj", "sec-run", storage_root=tmp_path)
    payload = 'find api; touch /tmp/pwned && $(whoami) | `id`'
    cmd = adapter.build_agent_command(
        cmd_prefix=["reverse-api-engineer"],
        target_url="https://httpbin.org",
        task_prompt=payload,
        language="python",
    )
    assert isinstance(cmd, list)
    p_idx = cmd.index("-p")
    assert cmd[p_idx + 1] == payload


@pytest.mark.asyncio
async def test_ssrf_blocked_on_project_and_run_creation(client, auth_user):
    headers = auth_user["headers"]
    ws_id = str(auth_user["workspace"].id)

    proj_ssrf = await client.post(
        "/api/v1/projects",
        headers=headers,
        json={
            "name": "SSRF Test",
            "target_website": "http://169.254.169.254/latest/meta-data/",
            "workspace_id": ws_id,
        },
    )
    assert proj_ssrf.status_code == 400

    valid_proj = await client.post(
        "/api/v1/projects",
        headers=headers,
        json={
            "name": "Safe Project",
            "target_website": "https://httpbin.org",
            "workspace_id": ws_id,
        },
    )
    assert valid_proj.status_code == 201
    proj_id = valid_proj.json()["id"]

    run_ssrf = await client.post(
        f"/api/v1/projects/{proj_id}/runs",
        headers=headers,
        json={
            "target_url": "http://10.0.0.1/internal",
            "task": "Attempt SSRF",
            "mode": "agent",
            "output_language": "python",
        },
    )
    assert run_ssrf.status_code == 400


@pytest.mark.asyncio
async def test_unauthenticated_access_rejected(client):
    assert (await client.get("/api/v1/projects")).status_code == 401
    assert (await client.get("/api/v1/runs")).status_code == 401
    assert (await client.get("/api/v1/captures")).status_code == 401
    assert (await client.get("/api/v1/clients")).status_code == 401


@pytest.mark.asyncio
async def test_zip_download_sanitizes_traversal_entries(client, auth_user, db_session):
    import io
    import zipfile
    from app.models import GeneratedClient, GeneratedClientFile, OutputLanguage

    headers = auth_user["headers"]
    proj_res = await client.post(
        "/api/v1/projects",
        headers=auth_user["headers"],
        json={
            "name": "Zip Security Project",
            "target_website": "https://httpbin.org",
            "workspace_id": str(auth_user["workspace"].id),
        },
    )
    assert proj_res.status_code == 201
    proj_id = proj_res.json()["id"]

    gc = GeneratedClient(
        name="safe-client",
        language=OutputLanguage.PYTHON,
        project_id=proj_id,
    )
    db_session.add(gc)
    await db_session.flush()
    db_session.add(GeneratedClientFile(
        client_id=gc.id,
        file_path="../../etc/cron.d/evil.py",
        file_name="evil.py",
        content="print('ok')",
        size=11,
        mime_type="text/x-python",
    ))
    await db_session.commit()

    res = await client.get(f"/api/v1/clients/{gc.id}/download", headers=headers)
    assert res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(res.content), "r") as zf:
        for name in zf.namelist():
            assert ".." not in name
            assert not name.startswith("/")


@pytest.mark.asyncio
async def test_security_headers_and_stats_auth(client, auth_user):
    # /api/v1/health/stats must require auth
    unauth_stats = await client.get("/api/v1/health/stats")
    assert unauth_stats.status_code == 401

    auth_stats = await client.get("/api/v1/health/stats", headers=auth_user["headers"])
    assert auth_stats.status_code == 200
    assert auth_stats.headers.get("x-content-type-options") == "nosniff"
    assert auth_stats.headers.get("x-frame-options") == "DENY"
    assert auth_stats.headers.get("cache-control") == "no-store"


@pytest.mark.asyncio
async def test_cross_tenant_user_idor_blocked(client, auth_user):
    other_reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "other-tenant@example.com",
            "password": "StrongPassword123!",
            "full_name": "Other Tenant",
        },
    )
    assert other_reg.status_code == 201
    other_id = other_reg.json()["id"]

    idor_res = await client.get(f"/api/v1/users/{other_id}", headers=auth_user["headers"])
    assert idor_res.status_code == 403


@pytest.mark.asyncio
async def test_client_execute_rejects_traversal_and_no_fake_success(client, auth_user, db_session):
    from app.models import GeneratedClient, GeneratedClientFile, OutputLanguage

    headers = auth_user["headers"]
    proj_res = await client.post(
        "/api/v1/projects",
        headers=headers,
        json={
            "name": "Sandbox Test Project",
            "target_website": "https://httpbin.org",
            "workspace_id": str(auth_user["workspace"].id),
        },
    )
    proj_id = proj_res.json()["id"]

    gc = GeneratedClient(name="sandbox-client", language=OutputLanguage.PYTHON, project_id=proj_id)
    db_session.add(gc)
    await db_session.flush()
    db_session.add(GeneratedClientFile(
        client_id=gc.id,
        file_path="example_usage.py",
        file_name="example_usage.py",
        content="print('hello')",
        size=14,
        mime_type="text/x-python",
    ))
    await db_session.commit()

    bad = await client.post(
        f"/api/v1/clients/{gc.id}/execute?entry_point=../evil.py",
        headers=headers,
    )
    assert bad.status_code == 400

    # When Docker sandbox is disabled, must return honest 503 instead of fake 200
    disabled = await client.post(
        f"/api/v1/clients/{gc.id}/execute?entry_point=example_usage.py",
        headers=headers,
    )
    assert disabled.status_code == 503


@pytest.mark.asyncio
async def test_engineer_mode_from_capture(client, auth_user):
    import io
    import json
    from unittest.mock import patch

    headers = auth_user["headers"]
    proj_res = await client.post(
        "/api/v1/projects",
        headers=headers,
        json={
            "name": "Engineer Mode Project",
            "target_website": "https://httpbin.org",
            "workspace_id": str(auth_user["workspace"].id),
        },
    )
    proj_id = proj_res.json()["id"]

    har = {"log": {"version": "1.2", "entries": []}}
    up = await client.post(
        "/api/v1/captures/upload",
        headers=headers,
        data={"project_id": proj_id},
        files={"file": ("cap.har", io.BytesIO(json.dumps(har).encode()), "application/json")},
    )
    assert up.status_code == 201
    cap_id = up.json()["id"]

    from unittest.mock import MagicMock
    from app.core.config import settings

    fake_redis = MagicMock()
    fake_redis.ping.return_value = True
    with (
        patch.object(settings, "ENVIRONMENT", "development"),
        patch.object(settings, "USE_IN_MEMORY_WORKER", False),
        patch("app.worker._get_redis_client", return_value=fake_redis),
        patch("app.worker.execute_discovery_run.delay") as mock_delay,
    ):
        eng = await client.post(
            f"/api/v1/captures/{cap_id}/engineer?output_language=python",
            headers=headers,
        )
    assert eng.status_code == 202
    assert eng.json()["mode"] == "engineer"
    mock_delay.assert_called_once()


def test_legacy_ws_rejects_unauthenticated_client():
    from starlette.testclient import TestClient
    from app.main import app

    tc = TestClient(app)
    with pytest.raises(Exception):
        with tc.websocket_connect("/api/v1/runs/00000000-0000-0000-0000-000000000001/ws") as ws:
            ws.receive_text()


@pytest.mark.asyncio
async def test_weak_password_rejected_on_register(client):
    res = await client.post(
        "/api/v1/auth/register",
        json={"email": "weak@example.com", "password": "123", "full_name": "Weak"},
    )
    assert res.status_code == 422


@pytest.mark.asyncio
async def test_production_rejects_default_secret_key(monkeypatch):
    from app.core.config import settings
    from app.main import app, lifespan

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "SECRET_KEY", "reverse-api-engineer-jwt-secret-key-development-mode-min-32-chars")
    with pytest.raises(RuntimeError, match="default development SECRET_KEY"):
        async with lifespan(app):
            pass
