import io
import zipfile
import subprocess
import sys
from datetime import datetime
from fastapi.responses import Response, StreamingResponse
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.security import get_current_active_user
from app.models import (
    GeneratedClient, GeneratedClientFile, ClientVersion, ClientExecution,
    Project, WorkspaceMember, UserRole, User
)
from app.api.v1.schemas import (
    GeneratedClientResponse, GeneratedClientFileResponse,
    ClientVersionResponse, ClientExecutionResponse,
    PaginatedResponse,
)

router = APIRouter()


@router.get("", response_model=PaginatedResponse[GeneratedClientResponse])
async def list_clients(
    project_id: UUID | None = Query(None),
    run_id: UUID | None = Query(None),
    language: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    # Build query with project access check
    subquery = select(Project.id).join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id).where(
        WorkspaceMember.user_id == current_user.id
    )

    query = select(GeneratedClient).options(selectinload(GeneratedClient.files)).where(GeneratedClient.project_id.in_(subquery))

    if project_id:
        query = query.where(GeneratedClient.project_id == project_id)

    if run_id:
        query = query.where(GeneratedClient.run_id == run_id)

    if language:
        query = query.where(GeneratedClient.language == language)

    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar_one()

    query = query.order_by(GeneratedClient.created_at.desc())
    query = query.offset((page - 1) * page_size).limit(page_size)

    result = await db.execute(query)
    clients = result.scalars().all()

    response_clients = [GeneratedClientResponse.model_validate(c) for c in clients]

    return PaginatedResponse(
        items=response_clients,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size,
    )


@router.get("/{client_id}", response_model=GeneratedClientResponse)
async def get_client(
    client_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(GeneratedClient)
        .join(Project, GeneratedClient.project_id == Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            GeneratedClient.id == client_id,
            WorkspaceMember.user_id == current_user.id,
        )
        .options(selectinload(GeneratedClient.files))
    )
    client = result.scalar_one_or_none()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")

    response = GeneratedClientResponse.model_validate(client)
    response.files = [GeneratedClientFileResponse.model_validate(f) for f in client.files]
    return response


@router.get("/{client_id}/files", response_model=list[GeneratedClientFileResponse])
async def get_client_files(
    client_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    # Verify access
    result = await db.execute(
        select(GeneratedClient)
        .join(Project, GeneratedClient.project_id == Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            GeneratedClient.id == client_id,
            WorkspaceMember.user_id == current_user.id,
        )
    )
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Client not found")

    files_result = await db.execute(
        select(GeneratedClientFile).where(GeneratedClientFile.client_id == client_id)
    )
    files = files_result.scalars().all()

    return [GeneratedClientFileResponse.model_validate(f) for f in files]


@router.get("/{client_id}/versions", response_model=list[ClientVersionResponse])
async def get_client_versions(
    client_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    # Verify access
    result = await db.execute(
        select(GeneratedClient)
        .join(Project, GeneratedClient.project_id == Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            GeneratedClient.id == client_id,
            WorkspaceMember.user_id == current_user.id,
        )
    )
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Client not found")

    versions_result = await db.execute(
        select(ClientVersion).where(ClientVersion.client_id == client_id)
        .order_by(ClientVersion.created_at.desc())
    )
    versions = versions_result.scalars().all()

    return [ClientVersionResponse.model_validate(v) for v in versions]


@router.get("/{client_id}/executions", response_model=list[ClientExecutionResponse])
async def get_client_executions(
    client_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    # Verify access
    result = await db.execute(
        select(GeneratedClient)
        .join(Project, GeneratedClient.project_id == Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            GeneratedClient.id == client_id,
            WorkspaceMember.user_id == current_user.id,
        )
    )
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Client not found")

    executions_result = await db.execute(
        select(ClientExecution).where(ClientExecution.client_id == client_id)
        .order_by(ClientExecution.created_at.desc())
    )
    executions = executions_result.scalars().all()

    return [ClientExecutionResponse.model_validate(e) for e in executions]


@router.post("/{client_id}/execute", response_model=ClientExecutionResponse, status_code=status.HTTP_201_CREATED)
async def execute_client(
    client_id: UUID,
    entry_point: str,
    parameters: dict = {},
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Execute a generated client entrypoint inside an isolated sandbox (no fake outputs)."""
    import os
    import re
    import shutil
    import tempfile
    import time
    from pathlib import Path

    # Validate entrypoint to prevent path traversal or shell metacharacters
    if not entry_point or ".." in entry_point or "/" in entry_point or "\\" in entry_point:
        raise HTTPException(status_code=400, detail="Invalid entry_point filename.")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", entry_point):
        raise HTTPException(status_code=400, detail="Entry point contains disallowed characters.")

    # Verify access
    result = await db.execute(
        select(GeneratedClient)
        .join(Project, GeneratedClient.project_id == Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            GeneratedClient.id == client_id,
            WorkspaceMember.user_id == current_user.id,
        )
    )
    client = result.scalar_one_or_none()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")

    files_result = await db.execute(
        select(GeneratedClientFile).where(GeneratedClientFile.client_id == client_id)
    )
    files = files_result.scalars().all()
    target_file = next((f for f in files if f.file_name == entry_point or f.file_path == entry_point), None)
    if not target_file:
        raise HTTPException(status_code=404, detail="Requested entry point file not found in client.")

    # Enforce explicit opt-in isolated Docker execution (PRD Section 16.2)
    docker_bin = shutil.which("docker")
    sandbox_enabled = os.getenv("ENABLE_DOCKER_SANDBOX", "false").lower() == "true"
    if not (sandbox_enabled and docker_bin):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Sandboxed client execution is disabled or Docker is unavailable on this host. "
                "Download the client ZIP to run locally, or enable ENABLE_DOCKER_SANDBOX=true with Docker."
            ),
        )

    lang_val = client.language.value if hasattr(client.language, "value") else str(client.language)
    if lang_val != "python" or not entry_point.endswith(".py"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Sandboxed runner currently supports Python (.py) entrypoints only.",
        )

    execution = ClientExecution(
        client_id=client_id,
        entry_point=entry_point,
        parameters=parameters,
        status="running",
    )
    db.add(execution)
    await db.commit()
    await db.refresh(execution)

    start_t = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="rae-sandbox-") as tmpdir:
        tmp_root = Path(tmpdir).resolve()
        for f in files:
            safe_rel = (f.file_path or f.file_name or "").replace("\\", "/").lstrip("/")
            parts = [p for p in safe_rel.split("/") if p and p not in (".", "..")]
            if not parts:
                continue
            dest = (tmp_root / Path(*parts)).resolve()
            dest.relative_to(tmp_root)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(f.content or "", encoding="utf-8")

        cmd = [
            docker_bin, "run", "--rm",
            "--read-only",
            "--memory=512m",
            "--cpus=0.5",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=64",
            "-v", f"{tmp_root}:/sandbox:ro",
            "-w", "/sandbox",
            "python:3.11-slim",
            "python", f"/sandbox/{entry_point}",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            exit_c = proc.returncode
            out = (proc.stdout + ("\n" + proc.stderr if proc.stderr else "")).strip()[:16000]
            exec_status = "completed" if exit_c == 0 else "failed"
        except subprocess.TimeoutExpired:
            exit_c = -9
            out = "Execution timed out after 30s."
            exec_status = "failed"

    execution.status = exec_status
    execution.exit_code = exit_c
    execution.output = out
    execution.finished_at = datetime.utcnow()
    execution.duration_ms = int((time.monotonic() - start_t) * 1000)
    await db.commit()
    await db.refresh(execution)

    return ClientExecutionResponse.model_validate(execution)


@router.get("/{client_id}/download")
async def download_client_zip(
    client_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Download the complete generated API client project as a ZIP archive."""
    result = await db.execute(
        select(GeneratedClient)
        .join(Project, GeneratedClient.project_id == Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            GeneratedClient.id == client_id,
            WorkspaceMember.user_id == current_user.id,
        )
    )
    client = result.scalar_one_or_none()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")

    files_result = await db.execute(
        select(GeneratedClientFile).where(GeneratedClientFile.client_id == client_id)
    )
    files = files_result.scalars().all()

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            raw_name = (f.file_path or f.file_name or "file.txt").replace("\\", "/").lstrip("/")
            safe_parts = [p for p in raw_name.split("/") if p and p not in (".", "..")]
            safe_arcname = "/".join(safe_parts) or "file.txt"
            zf.writestr(safe_arcname, f.content or "")

    zip_buffer.seek(0)
    import re
    safe_base = re.sub(r"[^A-Za-z0-9._-]", "_", client.name or "api-client")[:80]
    filename = f"{safe_base}.zip"

    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_client(
    client_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(GeneratedClient)
        .join(Project, GeneratedClient.project_id == Project.id)
        .join(WorkspaceMember, Project.workspace_id == WorkspaceMember.workspace_id)
        .where(
            GeneratedClient.id == client_id,
            WorkspaceMember.user_id == current_user.id,
            WorkspaceMember.role.in_([UserRole.OWNER, UserRole.ADMIN, UserRole.DEVELOPER]),
        )
    )
    client = result.scalar_one_or_none()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found or not authorized")

    await db.delete(client)
    await db.commit()