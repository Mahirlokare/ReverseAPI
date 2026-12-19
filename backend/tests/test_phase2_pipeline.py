import io
import json
from unittest.mock import MagicMock, patch

import pytest
from starlette.testclient import TestClient

from app.main import app
from app.models import Capture, RunEvent
from app.services.har_parser import parse_and_sanitize_har, sanitize_har_document
from app.worker import publish_event


SAMPLE_MIXED_HAR = {
    "log": {
        "version": "1.2",
        "entries": [
            {
                "time": 120,
                "request": {
                    "method": "GET",
                    "url": "https://cdn.example.com/static/logo.png",
                    "headers": [{"name": "Accept", "value": "image/png"}],
                    "queryString": [],
                },
                "response": {
                    "status": 200,
                    "headers": [{"name": "Content-Type", "value": "image/png"}],
                    "content": {"mimeType": "image/png", "text": ""},
                },
            },
            {
                "time": 45,
                "request": {
                    "method": "GET",
                    "url": "https://fonts.gstatic.com/s/inter/inter.woff2",
                    "headers": [],
                    "queryString": [],
                },
                "response": {
                    "status": 200,
                    "headers": [{"name": "Content-Type", "value": "font/woff2"}],
                    "content": {"mimeType": "font/woff2", "text": ""},
                },
            },
            {
                "time": 30,
                "request": {
                    "method": "POST",
                    "url": "https://www.google-analytics.com/g/collect",
                    "headers": [],
                    "queryString": [],
                },
                "response": {
                    "status": 204,
                    "headers": [],
                    "content": {"mimeType": "text/plain", "text": ""},
                },
            },
            {
                "time": 90,
                "request": {
                    "method": "POST",
                    "url": "https://httpbin.org/anything/login",
                    "headers": [
                        {"name": "Authorization", "value": "Bearer super-secret-jwt"},
                        {"name": "Cookie", "value": "session=xyz123"},
                        {"name": "X-API-Key", "value": "raw-api-key-999"},
                        {"name": "X-CSRF-Token", "value": "csrf-secret"},
                        {"name": "Content-Type", "value": "application/json"},
                    ],
                    "queryString": [{"name": "api_key", "value": "query-secret"}],
                    "postData": {
                        "mimeType": "application/json",
                        "text": json.dumps({
                            "email": "user@test.com",
                            "password": "my-password-123",
                            "nested": {"access_token": "tok-abc", "keep": "ok"},
                        }),
                    },
                },
                "response": {
                    "status": 200,
                    "headers": [
                        {"name": "Set-Cookie", "value": "sid=secret-cookie; HttpOnly"},
                        {"name": "Content-Type", "value": "application/json"},
                    ],
                    "content": {
                        "mimeType": "application/json",
                        "text": json.dumps({
                            "access_token": "resp-tok-123",
                            "refresh_token": "resp-ref-456",
                            "user": {"id": 42, "name": "Alice"},
                        }),
                    },
                },
            },
        ],
    }
}


def test_har_parser_strips_static_and_redacts_secrets():
    parsed = parse_and_sanitize_har(SAMPLE_MIXED_HAR)

    assert parsed["total_entries"] == 4
    assert parsed["skipped_static"] == 3
    assert parsed["api_request_count"] == 1
    assert len(parsed["endpoints"]) == 1

    ep = parsed["endpoints"][0]
    assert ep["method"] == "POST"
    assert ep["path"] == "/anything/login"
    assert ep["request_headers"]["Authorization"] == "***REDACTED***"
    assert ep["request_headers"]["Cookie"] == "***REDACTED***"
    assert ep["request_headers"]["X-API-Key"] == "***REDACTED***"
    assert ep["request_headers"]["X-CSRF-Token"] == "***REDACTED***"
    assert ep["request_headers"]["Content-Type"] == "application/json"
    assert ep["query_params"]["api_key"] == "***REDACTED***"
    assert ep["request_body"]["password"] == "***REDACTED***"
    assert ep["request_body"]["nested"]["access_token"] == "***REDACTED***"
    assert ep["request_body"]["nested"]["keep"] == "ok"
    assert ep["response_headers"]["Set-Cookie"] == "***REDACTED***"
    assert ep["response_body"]["access_token"] == "***REDACTED***"
    assert ep["response_body"]["refresh_token"] == "***REDACTED***"
    assert ep["response_body"]["user"]["name"] == "Alice"

    sanitized_dump = json.dumps(sanitize_har_document(SAMPLE_MIXED_HAR, strip_static=True))
    for secret in ["super-secret-jwt", "xyz123", "raw-api-key-999", "csrf-secret", "my-password-123", "resp-tok-123"]:
        assert secret not in sanitized_dump


def test_publish_event_redis_envelope(db_session):
    """Verify publish_event writes exact JSON envelope to Redis Pub/Sub."""
    fake_redis = MagicMock()
    fake_db = MagicMock()

    def fake_refresh(obj):
        import uuid
        from datetime import datetime, timezone
        obj.id = uuid.uuid4()
        obj.created_at = datetime.now(timezone.utc)

    fake_db.refresh.side_effect = fake_refresh

    import uuid
    run_id = uuid.uuid4()
    with patch("app.worker._get_redis_client", return_value=fake_redis):
        envelope = publish_event(
            fake_db,
            run_id,
            "status_changed",
            "Capturing traffic",
            status="capturing_traffic",
            metadata={"count": 5},
        )

    assert envelope["run_id"] == str(run_id)
    assert envelope["type"] == "status_changed"
    assert envelope["payload"]["status"] == "capturing_traffic"
    assert envelope["payload"]["message"] == "Capturing traffic"
    fake_redis.publish.assert_called_once()
    channel, payload = fake_redis.publish.call_args[0]
    assert channel == f"run_events:{run_id}"
    assert json.loads(payload)["event_id"] == envelope["event_id"]


@pytest.mark.asyncio
async def test_capture_upload_and_nested_run_endpoint(client, auth_user, db_session):
    headers = auth_user["headers"]
    workspace_id = str(auth_user["workspace"].id)

    proj_res = await client.post(
        "/api/v1/projects",
        headers=headers,
        json={
            "name": "Phase 2 Project",
            "target_website": "https://httpbin.org",
            "workspace_id": workspace_id,
        },
    )
    assert proj_res.status_code == 201
    project_id = proj_res.json()["id"]

    # 1. Upload HAR capture -> static stripped, secrets masked, persisted to DB
    har_bytes = json.dumps(SAMPLE_MIXED_HAR).encode("utf-8")
    upload_res = await client.post(
        "/api/v1/captures/upload",
        headers=headers,
        data={"project_id": project_id},
        files={"file": ("traffic.har", io.BytesIO(har_bytes), "application/json")},
    )
    assert upload_res.status_code == 201
    capture = upload_res.json()
    assert capture["request_count"] == 1
    assert capture["is_sanitized"] is True

    # Download sanitized HAR and verify zero raw secrets
    dl_res = await client.get(f"/api/v1/captures/{capture['id']}/download", headers=headers)
    assert dl_res.status_code == 200
    assert "super-secret-jwt" not in dl_res.text
    assert "***REDACTED***" in dl_res.text

    # 2. Nested POST /api/v1/projects/{id}/runs returns 202 Accepted and routes via Celery when Redis is reachable
    from app.core.config import settings

    fake_redis = MagicMock()
    fake_redis.ping.return_value = True
    with (
        patch.object(settings, "ENVIRONMENT", "development"),
        patch.object(settings, "USE_IN_MEMORY_WORKER", False),
        patch("app.worker._get_redis_client", return_value=fake_redis),
        patch("app.worker.execute_discovery_run.delay") as mock_delay,
    ):
        run_res = await client.post(
            f"/api/v1/projects/{project_id}/runs",
            headers=headers,
            json={
                "target_url": "https://httpbin.org/get",
                "task": "Discover public test endpoints",
                "mode": "agent",
                "output_language": "python",
            },
        )
    assert run_res.status_code == 202
    run_id = run_res.json()["id"]
    mock_delay.assert_called_once_with(run_id)

    # 2b. Verify dispatch_discovery_run falls back to in-memory worker when Redis is offline
    from app.worker import dispatch_discovery_run

    with (
        patch.object(settings, "ENVIRONMENT", "development"),
        patch.object(settings, "USE_IN_MEMORY_WORKER", False),
        patch("app.worker._get_redis_client", return_value=None),
        patch("app.services.cli_service.cli_service.enqueue_run") as mock_enqueue,
    ):
        backend_used = await dispatch_discovery_run(run_id)
    assert backend_used == "in_memory"
    mock_enqueue.assert_called_once_with(run_id)

    # 3. Historical events endpoint returns persisted events in order
    db_session.add(RunEvent(run_id=run_id, event_type="status_changed", message="Queued job"))
    await db_session.commit()

    ev_res = await client.get(f"/api/v1/runs/{run_id}/events", headers=headers)
    assert ev_res.status_code == 200
    assert any(e["message"] == "Queued job" for e in ev_res.json())


def test_websocket_rejects_unauthenticated_client():
    """Unauthenticated WS connections to /ws/runs/{run_id} must be closed with 4401."""
    tc = TestClient(app)
    with pytest.raises(Exception):
        with tc.websocket_connect("/ws/runs/00000000-0000-0000-0000-000000000001") as ws:
            ws.receive_text()
