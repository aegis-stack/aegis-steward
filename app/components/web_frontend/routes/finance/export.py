"""Settings > Export everything (#623): Steward's data, in the archive
``data export`` writes and ``data restore`` reads.

Built as a job (``imports_job``'s ``export`` run) because the archive takes
long enough to stall a web process; the finished frame links the file it
left on the shared volume, which is handed out once and then deleted.
Admin-only: it is everything.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.background import BackgroundTask
from starlette.responses import FileResponse, Response

from app.components.web_frontend.rendering import templates
from app.components.web_frontend.routes.finance.settings import SECTION
from app.core.time import utcnow
from app.services.auth.deps import require_admin
from app.services.finance.service import imports_job

router = APIRouter(
    prefix=SECTION.path + "/export", dependencies=[Depends(require_admin)]
)


def export_path(key: str = "") -> str:
    """Where an export starts, and where its archive downloads."""
    return f"{router.prefix}/{key}" if key else router.prefix


templates.env.globals["export_path"] = export_path


def export_name() -> str:
    return f"steward-{utcnow():%Y-%m-%d}.jsonl.gz"


@router.post("", include_in_schema=False)
async def start(request: Request) -> Response:
    # Everything, every owner's: there is no one owner to scope to.
    job_id = await imports_job.start_import(
        "", file_name=export_name(), account_id=None, owner_user_id=None, kind="export"
    )
    return templates.TemplateResponse(
        request=request,
        name="partials/settings/exporting.html",
        context={"job_id": job_id},
    )


@router.get("/{name}", include_in_schema=False)
async def download(name: str) -> Response:
    from app.services.system import portability

    path = portability.finished_export(name)
    if path is None:
        raise HTTPException(status_code=404)
    # Every export is a new copy of everything: none is kept once it left.
    return FileResponse(
        path,
        media_type="application/gzip",
        filename=export_name(),
        background=BackgroundTask(path.unlink, missing_ok=True),
    )
