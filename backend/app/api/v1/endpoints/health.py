from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli_adapter import CLIEngineAdapter
from app.core.database import engine, get_db
from app.core.security import get_current_active_user
from app.models import (
    APIEndpoint,
    Capture,
    DiscoveryRun,
    GeneratedClient,
    Project,
    RunStatus,
    User,
    WorkspaceMember,
)

router = APIRouter()


@router.get("")
@router.get("/")
async def health_check():
    adapter = CLIEngineAdapter("health", "check")
    return {
        "status": "healthy",
        "api": "ok",
        "service": "reverse-api-engineer",
        "engine": adapter.health_check(),
    }


@router.get("/ready")
async def readiness_check():
    db_ok = False
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    engine_info = CLIEngineAdapter("health", "ready").health_check()
    is_ready = db_ok and bool(engine_info.get("available"))
    payload = {
        "status": "ready" if is_ready else "degraded",
        "checks": {
            "database": "connected" if db_ok else "unavailable",
            "cli": "available" if engine_info.get("available") else "unavailable",
            "engine": engine_info,
        },
    }
    return JSONResponse(status_code=200 if is_ready else 503, content=payload)


@router.get("/live")
async def liveness_check():
    return {"status": "alive"}


@router.get("/stats")
async def get_dashboard_stats(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Return workspace-scoped statistics for the authenticated user's dashboard."""
    user_project_ids = (
        select(Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(WorkspaceMember.user_id == current_user.id)
    )

    total_projects = (
        await db.execute(select(func.count()).select_from(user_project_ids.subquery()))
    ).scalar_one() or 0
    total_runs = (
        await db.execute(
            select(func.count(DiscoveryRun.id)).where(DiscoveryRun.project_id.in_(user_project_ids))
        )
    ).scalar_one() or 0
    successful_runs = (
        await db.execute(
            select(func.count(DiscoveryRun.id)).where(
                DiscoveryRun.project_id.in_(user_project_ids),
                DiscoveryRun.status == RunStatus.COMPLETED,
            )
        )
    ).scalar_one() or 0
    failed_runs = (
        await db.execute(
            select(func.count(DiscoveryRun.id)).where(
                DiscoveryRun.project_id.in_(user_project_ids),
                DiscoveryRun.status == RunStatus.FAILED,
            )
        )
    ).scalar_one() or 0
    running_jobs = (
        await db.execute(
            select(func.count(DiscoveryRun.id)).where(
                DiscoveryRun.project_id.in_(user_project_ids),
                DiscoveryRun.status.in_([
                    RunStatus.QUEUED,
                    RunStatus.INITIALIZING,
                    RunStatus.BROWSER_STARTING,
                    RunStatus.NAVIGATING,
                    RunStatus.INTERACTING,
                    RunStatus.CAPTURING_TRAFFIC,
                    RunStatus.ANALYZING_REQUESTS,
                    RunStatus.GENERATING_CLIENT,
                    RunStatus.VALIDATING_OUTPUT,
                ]),
            )
        )
    ).scalar_one() or 0
    total_endpoints = (
        await db.execute(
            select(func.count(APIEndpoint.id)).where(APIEndpoint.project_id.in_(user_project_ids))
        )
    ).scalar_one() or 0
    total_clients = (
        await db.execute(
            select(func.count(GeneratedClient.id)).where(GeneratedClient.project_id.in_(user_project_ids))
        )
    ).scalar_one() or 0
    total_captures = (
        await db.execute(
            select(func.count(Capture.id)).where(Capture.project_id.in_(user_project_ids))
        )
    ).scalar_one() or 0

    return {
        "total_projects": total_projects,
        "total_runs": total_runs,
        "successful_runs": successful_runs,
        "failed_runs": failed_runs,
        "running_jobs": running_jobs,
        "total_endpoints": total_endpoints,
        "total_clients": total_clients,
        "total_captures": total_captures,
    }
