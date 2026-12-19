import json
import uuid
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.schemas import CaptureResponse, PaginatedResponse
from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_active_user
from app.core.url_security import resolve_safe_storage_path
from app.models import (
    APIEndpoint,
    APIRequest,
    APIResponse,
    Capture,
    Project,
    User,
    UserRole,
    WorkspaceMember,
)
from app.services.har_parser import parse_and_sanitize_har

router = APIRouter()


@router.get("", response_model=PaginatedResponse[CaptureResponse])
async def list_captures(
    project_id: UUID | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    subquery = (
        select(Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(WorkspaceMember.user_id == current_user.id)
    )

    query = select(Capture).where(Capture.project_id.in_(subquery))
    if project_id:
        query = query.where(Capture.project_id == project_id)

    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar_one()

    query = query.order_by(Capture.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    captures = (await db.execute(query)).scalars().all()

    return PaginatedResponse(
        items=[CaptureResponse.model_validate(c) for c in captures],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size,
    )


@router.post("/upload", response_model=CaptureResponse, status_code=status.HTTP_201_CREATED)
async def upload_capture(
    project_id: UUID = Form(...),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Upload, validate, sanitize, and parse a HAR capture file."""
    project_result = await db.execute(
        select(Project)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            Project.id == project_id,
            WorkspaceMember.user_id == current_user.id,
        )
    )
    project = project_result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or not authorized")

    filename = (file.filename or "").lower()
    if not (filename.endswith(".har") or filename.endswith(".json")):
        raise HTTPException(status_code=400, detail="Only .har or .json capture files are allowed.")

    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded HAR file is empty.")
    if len(raw_bytes) > max_bytes:
        raise HTTPException(status_code=413, detail=f"HAR file exceeds {settings.MAX_UPLOAD_SIZE_MB} MB limit.")

    try:
        har_data = json.loads(raw_bytes.decode("utf-8"))
        parsed_result = parse_and_sanitize_har(har_data)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid HAR file: {exc}") from exc

    capture_id = uuid.uuid4()
    captures_dir = resolve_safe_storage_path(
        settings.STORAGE_ROOT,
        Path("projects") / str(project_id) / "captures",
    )
    captures_dir.mkdir(parents=True, exist_ok=True)
    sanitized_path = resolve_safe_storage_path(
        settings.STORAGE_ROOT,
        captures_dir / f"{capture_id}.sanitized.har",
    )
    sanitized_bytes = json.dumps(parsed_result["sanitized_har"], indent=2).encode("utf-8")
    sanitized_path.write_bytes(sanitized_bytes)

    hosts = parsed_result["host_distribution"]
    top_domain = next(iter(hosts.keys()), "unknown")

    capture = Capture(
        id=capture_id,
        project_id=project_id,
        file_path=str(sanitized_path),
        file_size=len(sanitized_bytes),
        request_count=parsed_result["api_request_count"],
        host_distribution=hosts,
        methods_distribution=parsed_result["methods_distribution"],
        target_domain=top_domain,
        is_sanitized=True,
        compatibility_status="compatible",
    )
    db.add(capture)
    await db.flush()

    for ep in parsed_result["endpoints"]:
        endpoint = APIEndpoint(
            project_id=project_id,
            capture_id=capture.id,
            name=ep["name"],
            method=ep["method"],
            path=ep["path"],
            full_url=ep["full_url"],
            host=ep["host"],
            status_code=ep["status_code"],
            source_website=project.target_website,
            purpose="Extracted from uploaded HAR capture",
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

    await db.commit()
    await db.refresh(capture)
    return CaptureResponse.model_validate(capture)


@router.get("/{capture_id}", response_model=CaptureResponse)
async def get_capture(
    capture_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Capture)
        .join(Project, Capture.project_id == Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            Capture.id == capture_id,
            WorkspaceMember.user_id == current_user.id,
        )
    )
    capture = result.scalar_one_or_none()
    if not capture:
        raise HTTPException(status_code=404, detail="Capture not found")
    return CaptureResponse.model_validate(capture)


@router.get("/{capture_id}/download")
async def download_capture(
    capture_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Download a sanitized HAR capture after strict storage-root containment validation."""
    result = await db.execute(
        select(Capture)
        .join(Project, Capture.project_id == Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            Capture.id == capture_id,
            WorkspaceMember.user_id == current_user.id,
        )
    )
    capture = result.scalar_one_or_none()
    if not capture:
        raise HTTPException(status_code=404, detail="Capture not found")

    if capture.file_path:
        safe_path = resolve_safe_storage_path(settings.STORAGE_ROOT, capture.file_path)
        if safe_path.is_file():
            return FileResponse(
                str(safe_path),
                media_type="application/json",
                filename=f"capture-{capture_id}.har",
            )
    return PlainTextResponse("{}", media_type="application/json")


@router.delete("/{capture_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_capture(
    capture_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Capture)
        .join(Project, Capture.project_id == Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            Capture.id == capture_id,
            WorkspaceMember.user_id == current_user.id,
            WorkspaceMember.role.in_([UserRole.OWNER, UserRole.ADMIN, UserRole.DEVELOPER]),
        )
    )
    capture = result.scalar_one_or_none()
    if not capture:
        raise HTTPException(status_code=404, detail="Capture not found or not authorized")

    await db.delete(capture)
    await db.commit()


@router.post("", response_model=CaptureResponse, status_code=status.HTTP_201_CREATED)
async def import_capture(
    file_path: str,
    project_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Import an existing capture strictly located inside STORAGE_ROOT."""
    project_result = await db.execute(
        select(Project)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            Project.id == project_id,
            WorkspaceMember.user_id == current_user.id,
        )
    )
    if not project_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Project not found or not authorized")

    safe_path = resolve_safe_storage_path(settings.STORAGE_ROOT, file_path)
    if not safe_path.is_file():
        raise HTTPException(status_code=404, detail="Capture file not found inside storage root.")

    try:
        parsed_result = parse_and_sanitize_har(json.loads(safe_path.read_text(encoding="utf-8")))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid HAR file: {exc}") from exc

    sanitized_path = resolve_safe_storage_path(
        settings.STORAGE_ROOT,
        Path("projects") / str(project_id) / "captures" / f"{uuid.uuid4()}.sanitized.har",
    )
    sanitized_path.parent.mkdir(parents=True, exist_ok=True)
    sanitized_bytes = json.dumps(parsed_result["sanitized_har"], indent=2).encode("utf-8")
    sanitized_path.write_bytes(sanitized_bytes)

    capture = Capture(
        file_path=str(sanitized_path),
        file_size=len(sanitized_bytes),
        request_count=parsed_result["api_request_count"],
        host_distribution=parsed_result["host_distribution"],
        methods_distribution=parsed_result["methods_distribution"],
        project_id=project_id,
        target_domain=next(iter(parsed_result["host_distribution"].keys()), "unknown"),
        is_sanitized=True,
        compatibility_status="compatible",
    )
    db.add(capture)
    await db.commit()
    await db.refresh(capture)
    return CaptureResponse.model_validate(capture)


@router.post("/{capture_id}/engineer", status_code=status.HTTP_202_ACCEPTED)
async def engineer_from_capture(
    capture_id: UUID,
    output_language: str = Query(default="python", pattern="^(python|typescript|javascript|go|java|csharp|php|ruby|c|powershell)$"),
    ai_provider: str = Query(default="claude"),
    ai_model: str | None = Query(default=None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """PRD Section 3.5 Engineer Mode: trigger client regeneration from a saved compatible capture."""
    from app.api.v1.schemas import RunResponse
    from app.models import DiscoveryRun, ExecutionMode, OutputLanguage, RunStatus
    from app.worker import dispatch_discovery_run

    result = await db.execute(
        select(Capture, Project)
        .join(Project, Capture.project_id == Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            Capture.id == capture_id,
            WorkspaceMember.user_id == current_user.id,
        )
    )
    row = result.first()
    if not row:
        raise HTTPException(status_code=404, detail="Capture not found or not authorized")

    capture, project = row
    if capture.compatibility_status and capture.compatibility_status.lower() not in ("compatible", "valid"):
        raise HTTPException(status_code=400, detail="Capture is not compatible with Engineer Mode.")

    run = DiscoveryRun(
        project_id=project.id,
        user_id=current_user.id,
        workspace_id=project.workspace_id,
        mode=ExecutionMode.ENGINEER,
        target_url=project.target_website,
        task=f"Regenerate {output_language} API client from capture {capture.id}",
        output_language=OutputLanguage(output_language),
        ai_provider=ai_provider,
        model=ai_model,
        status=RunStatus.QUEUED,
        execution_config={
            "source_capture_id": str(capture.id),
            "output_language": output_language,
            "ai_provider": ai_provider,
            "ai_model": ai_model,
        },
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)

    await dispatch_discovery_run(str(run.id))

    return RunResponse.model_validate(run)
