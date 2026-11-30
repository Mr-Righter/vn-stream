"""Authenticated project save listing, thumbnails, and file operations."""

from datetime import datetime
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from vn_stream.api.routes.directory_uploads import directory_upload_routes
from vn_stream.api.schemas.envelopes import Success
from vn_stream.api.schemas.serialization import success
from vn_stream.i18n import text
from vn_stream.imports.directory_uploads import DirectoryUploadError
from vn_stream.storage.async_io import filesystem_call

PREFIX = "/api/v2/projects/{project_id}/save-files"
FileId = Annotated[str, Field(pattern="^[0-9a-f]{32}$")]
Revision = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
Scope = Literal["project", "wine"]
ATTACHMENTS: dict[int | str, dict[str, Any]] = {
    200: {
        "content": {
            media: {"schema": {"type": "string", "format": "binary"}}
            for media in ("application/zip", "application/octet-stream")
        }
    }
}


class SaveFilesImportedEntry(BaseModel):
    id: str
    name: str
    path: str
    scope: Scope
    modified_at: datetime
    size_bytes: int


class SaveFilesEntry(SaveFilesImportedEntry):
    kind: Literal["slot", "auto", "quick", "continue", "system"]
    slot: int | None
    has_thumbnail: bool


class SaveFilesTarget(BaseModel):
    id: str
    label: str
    scope: Scope


class SaveFilesStatus(BaseModel):
    entries: list[SaveFilesEntry]
    imported_entries: list[SaveFilesImportedEntry] = Field(default_factory=list)
    targets: list[SaveFilesTarget]
    writable: bool
    truncated: bool


class SaveFilesUploadSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    target_id: FileId
    upload_id: FileId


class SaveFilesDelete(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: Revision
    request_id: str = Field(min_length=1, max_length=200)


class SaveFilesUpload(SaveFilesUploadSource, SaveFilesDelete):
    pass


class SaveFilesChange(BaseModel):
    path: str
    size_bytes: int
    action: Literal["add", "replace", "remove"]


class SaveFilesPreview(BaseModel):
    target_label: str
    files: list[SaveFilesChange]
    revision: str
    system: bool


class SaveFilesResult(BaseModel):
    backup_id: str | None


def _call(action, *args, **kwargs):
    try:
        return action(*args, **kwargs)
    except DirectoryUploadError as error:
        raise HTTPException(error.status, error.args[0]) from None
    except KeyError:
        raise HTTPException(404, text("saveFiles.notFound")) from None
    except ValueError as error:
        detail = error.args[0] if error.args else text("saveFiles.invalidSelection")
        raise HTTPException(409, detail) from None
    except OSError:
        raise HTTPException(409, text("saveFiles.ioFailed")) from None


def _attachment(name, media_type, data):
    return Response(
        data,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def save_file_routes(service, jobs):
    router = APIRouter()
    router.include_router(
        directory_upload_routes(
            jobs,
            prefix=PREFIX + "/uploads",
            resolve=lambda project_id: _call(service.upload_store, project_id),
        )
    )

    @router.get(PREFIX, response_model=Success[SaveFilesStatus], response_model_exclude_unset=True)
    def list_save_files(project_id: str):
        return success(_call(service.status, project_id))

    @router.get(
        PREFIX + "/{uid}/thumbnail",
        response_class=Response,
        responses={200: {"content": {"image/png": {}}}},
    )
    def save_file_thumbnail(project_id: str, uid: str):
        return Response(
            _call(service.thumbnail, project_id, uid),
            media_type="image/png",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @router.get(PREFIX + "/{uid}/download", response_class=Response, responses=ATTACHMENTS)
    def download_save_files(project_id: str, uid: str):
        return _attachment(*_call(service.download, project_id, uid))

    @router.get(PREFIX + "/backups/{backup_id}", response_class=Response, responses=ATTACHMENTS)
    def download_save_file_backup(project_id: str, backup_id: str):
        return _attachment(*_call(service.backup, project_id, backup_id))

    @router.post(PREFIX + "/upload-preview", response_model=Success[SaveFilesPreview])
    def preview_save_file_upload(project_id: str, body: SaveFilesUploadSource):
        return success(_call(service.preview_upload, project_id, **body.model_dump()))

    @router.post(PREFIX + "/upload", response_model=Success[SaveFilesResult])
    async def upload_save_files(project_id: str, body: SaveFilesUpload):
        return success(
            await filesystem_call(_call, service.apply_upload, project_id, **body.model_dump())
        )

    @router.get(PREFIX + "/{uid}/delete-preview", response_model=Success[SaveFilesPreview])
    def preview_save_file_delete(project_id: str, uid: str):
        return success(_call(service.preview_delete, project_id, uid))

    @router.delete(PREFIX + "/{uid}", response_model=Success[SaveFilesResult])
    async def delete_save_files(project_id: str, uid: str, body: SaveFilesDelete):
        return success(
            await filesystem_call(_call, service.delete, project_id, uid, **body.model_dump())
        )

    return router
