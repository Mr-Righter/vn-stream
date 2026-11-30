"""Authenticated Windows save preview, import and backup download API."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from vn_stream.api.routes.directory_uploads import directory_upload_routes
from vn_stream.api.schemas.envelopes import Success
from vn_stream.api.schemas.serialization import success
from vn_stream.i18n import text
from vn_stream.imports.directory_uploads import DirectoryUploadError

PREFIX = "/api/v2/projects/{project_id}/windows-saves"


class WindowsSaveTarget(BaseModel):
    id: str
    label: str


class WindowsSaveStatus(BaseModel):
    targets: list[WindowsSaveTarget]
    bundled_target: str | None
    writable: bool
    prefix_ready: bool


class WindowsSaveSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source: Literal["bundled", "upload"]
    target_id: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")
    upload_id: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")


class WindowsSaveFile(BaseModel):
    path: str
    size_bytes: int
    conflict: bool


class WindowsSavePreview(BaseModel):
    target_label: str
    files: list[WindowsSaveFile]
    revision: str


class WindowsSaveApply(WindowsSaveSource):
    revision: str = Field(pattern="^[0-9a-f]{64}$")
    request_id: str = Field(min_length=1, max_length=200)


class WindowsSaveResult(BaseModel):
    backup_id: str | None
    imported: int


def windows_save_routes(service, jobs):
    router = APIRouter()

    def call(action, *args, **kwargs):
        try:
            return action(*args, **kwargs)
        except DirectoryUploadError as error:
            raise HTTPException(error.status, error.args[0]) from None
        except KeyError:
            raise HTTPException(404, text("windowsSaves.notFound")) from None
        except ValueError as error:
            raise HTTPException(
                409, error.args[0] if error.args else text("common.requestFailed")
            ) from None
        except OSError:
            raise HTTPException(409, text("windowsSaves.ioFailed")) from None

    router.include_router(
        directory_upload_routes(
            jobs,
            prefix=PREFIX + "/uploads",
            resolve=lambda project_id: call(service.upload_store, project_id),
        )
    )

    @router.get(PREFIX, response_model=Success[WindowsSaveStatus])
    def windows_save_status(project_id: str):
        return success(call(service.status, project_id))

    @router.post(PREFIX + "/preview", response_model=Success[WindowsSavePreview])
    def windows_save_preview(project_id: str, body: WindowsSaveSource):
        return success(call(service.preview, project_id, **body.model_dump()))

    @router.post(PREFIX + "/apply", response_model=Success[WindowsSaveResult])
    def windows_save_apply(project_id: str, body: WindowsSaveApply):
        return success(call(service.apply, project_id, **body.model_dump()))

    @router.get(
        PREFIX + "/backups/{backup_id}",
        response_class=Response,
        responses={
            200: {
                "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}
            }
        },
    )
    def windows_save_backup(project_id: str, backup_id: str):
        return Response(
            call(service.backup, project_id, backup_id),
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="windows-save-backup.zip"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return router
