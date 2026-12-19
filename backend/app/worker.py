import json
from datetime import datetime, timezone
from uuid import UUID

import redis
from celery import Celery
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.cli_adapter import CLIEngineAdapter
from app.core.config import settings
from app.core.url_security import sanitize_text
from app.models import DiscoveryRun, RunEvent, RunStatus

celery_app = Celery(
    "rae_worker",
    broker=settings.CELERY_BROKER_URL or settings.REDIS_URL,
    backend=settings.CELERY_RESULT_BACKEND or settings.REDIS_URL,
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=settings.CLI_TIMEOUT_SECONDS,
    task_soft_time_limit=max(60, settings.CLI_TIMEOUT_SECONDS - 60),
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=10,
    result_expires=3600,
    beat_schedule={},
)

sync_engine = create_engine(
    settings.SYNC_DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 30}
    if settings.SYNC_DATABASE_URL.startswith("sqlite")
    else {},
)
SyncSession = sessionmaker(bind=sync_engine)


def _get_redis_client():
    try:
        return redis.Redis.from_url(settings.REDIS_URL, decode_responses=True, socket_connect_timeout=2)
    except Exception:
        return None


def publish_event(
    db,
    run_id: str | UUID,
    event_type: str,
    message: str,
    status: str | None = None,
    metadata: dict | None = None,
) -> dict:
    """Persist a RunEvent to DB and publish a JSON envelope to Redis Pub/Sub."""
    run_uuid = run_id if isinstance(run_id, UUID) else UUID(str(run_id))
    safe_message = sanitize_text(str(message))
    meta = dict(metadata or {})
    if status is not None:
        meta.setdefault("status", status)

    ev = RunEvent(
        run_id=run_uuid,
        event_type=event_type,
        message=safe_message,
        event_metadata=meta,
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)

    envelope = {
        "event_id": str(ev.id),
        "run_id": str(run_uuid),
        "timestamp": ev.created_at.isoformat() if ev.created_at else datetime.now(timezone.utc).isoformat(),
        "type": event_type,
        "payload": {
            "status": status,
            "message": safe_message,
            "data": meta,
        },
    }

    r = _get_redis_client()
    if r is not None:
        try:
            r.publish(f"run_events:{run_uuid}", json.dumps(envelope))
        except Exception:
            pass
    return envelope


def _coerce_status(raw_status: str | None) -> RunStatus | None:
    if not raw_status:
        return None
    try:
        return RunStatus(raw_status.lower())
    except ValueError:
        return None


@celery_app.task(name="execute_discovery_run")
def execute_discovery_run(run_id: str):
    """Execute a discovery run inside an isolated CLIEngineAdapter sandbox."""
    db = SyncSession()
    try:
        run_uuid = UUID(str(run_id))
        run = db.query(DiscoveryRun).filter(DiscoveryRun.id == run_uuid).first()
        if not run:
            return {"status": "not_found", "run_id": str(run_id)}

        run.status = RunStatus.INITIALIZING
        run.started_at = datetime.now(timezone.utc)
        db.commit()
        publish_event(
            db,
            run_uuid,
            "status_changed",
            "Initializing isolated execution sandbox",
            status=RunStatus.INITIALIZING.value,
        )

        adapter = CLIEngineAdapter(project_id=str(run.project_id), run_id=str(run.id))
        r = _get_redis_client()

        def on_cli_event(data: dict):
            msg = data.get("message") or data.get("status") or "Engine progress update"
            new_status = _coerce_status(data.get("status"))
            if new_status:
                run.status = new_status
                db.commit()
            publish_event(
                db,
                run_uuid,
                data.get("type", "step_logged"),
                msg,
                status=run.status.value if hasattr(run.status, "value") else str(run.status),
                metadata=data,
            )

        def check_cancelled() -> bool:
            if r is None:
                return False
            try:
                return r.get(f"cancel_run:{run_uuid}") == "1"
            except Exception:
                return False

        lang_val = run.output_language.value if hasattr(run.output_language, "value") else str(run.output_language or "python")
        browser_val = run.browser_provider.value if hasattr(run.browser_provider, "value") else None

        exit_code = adapter.execute_agent_run(
            target_url=run.target_url,
            task_prompt=run.task,
            language=lang_val,
            on_event=on_cli_event,
            is_cancelled=check_cancelled,
            browser_provider=browser_val,
            sdk=run.ai_provider,
        )

        run.exit_code = exit_code
        run.finished_at = datetime.now(timezone.utc)

        if check_cancelled() or exit_code == -15:
            run.status = RunStatus.CANCELLED
            publish_event(db, run_uuid, "run_failed", "Execution cancelled by user.", status="cancelled")
        elif exit_code == 0:
            run.status = RunStatus.COMPLETED
            publish_event(db, run_uuid, "run_completed", "API client generation completed.", status="completed")
        else:
            run.status = RunStatus.FAILED
            err_detail = adapter.last_stderr or f"Engine exited with code {exit_code}"
            run.error_summary = err_detail[:2000]
            publish_event(
                db,
                run_uuid,
                "run_failed",
                run.error_summary,
                status="failed",
                metadata={"exit_code": exit_code},
            )

        db.commit()
        return {"status": run.status.value if hasattr(run.status, "value") else str(run.status), "exit_code": exit_code}
    except Exception as exc:
        db.rollback()
        try:
            run_uuid = UUID(str(run_id))
            run = db.query(DiscoveryRun).filter(DiscoveryRun.id == run_uuid).first()
            if run:
                run.status = RunStatus.FAILED
                run.error_summary = sanitize_text(str(exc))[:2000]
                run.finished_at = datetime.now(timezone.utc)
                db.commit()
                publish_event(db, run_uuid, "run_failed", run.error_summary, status="failed")
        except Exception:
            pass
        raise
    finally:
        db.close()


@celery_app.task(name="cancel_run_task")
def cancel_run_task(run_id: str) -> dict:
    """Signal cancellation for an active run via Redis."""
    r = _get_redis_client()
    if r is not None:
        try:
            r.set(f"cancel_run:{run_id}", "1", ex=3600)
            return {"status": "cancellation_signaled", "run_id": str(run_id)}
        except Exception:
            pass
    return {"status": "redis_unavailable", "run_id": str(run_id)}


@celery_app.task(name="cleanup_old_artifacts")
def cleanup_old_artifacts() -> dict:
    """Periodic placeholder task for artifact retention cleanup."""
    return {"status": "ok"}


@celery_app.task(name="health_check_providers")
def health_check_providers() -> dict:
    """Periodic provider & CLI health check."""
    return CLIEngineAdapter("health", "beat").health_check()


async def dispatch_discovery_run(run_id: str) -> str:
    """Dispatch a run to Celery when configured & reachable, else fall back to in-memory async worker."""
    from app.services.cli_service import cli_service

    if not settings.USE_IN_MEMORY_WORKER and settings.ENVIRONMENT != "test":
        r = _get_redis_client()
        if r is not None:
            try:
                r.ping()
                execute_discovery_run.delay(str(run_id))
                return "celery"
            except Exception:
                pass

    await cli_service.enqueue_run(str(run_id))
    return "in_memory"
