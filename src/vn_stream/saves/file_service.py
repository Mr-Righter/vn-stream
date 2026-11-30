"""Read-only save discovery and journaled transfers for native games."""

import hashlib
import json
import logging
import os
import stat
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from vn_stream.engines.contracts import SaveEntry, SaveUploadProvider
from vn_stream.engines.registry import save_provider
from vn_stream.engines.windows import WINDOWS_ENGINE_ID
from vn_stream.i18n import text
from vn_stream.imports.directory_uploads import SAVE_UPLOAD_MAX_BYTES, DirectoryUploads
from vn_stream.projects.locations import project, require_capability
from vn_stream.saves.file_formats import (
    read_members,
    save_zip,
    thumbnail_png,
    uploaded_files,
    validate_name,
)
from vn_stream.saves.operations import NATIVE_SAVE_OPERATION
from vn_stream.saves.scoped_files import casefold_path, snapshot
from vn_stream.saves.windows_import_history import imported_windows_files
from vn_stream.saves.windows_paths import user_profile
from vn_stream.storage.files import open_directory

LOG = logging.getLogger(__name__)
MAX_LIST_ENTRIES = 256


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode())


def _location_id(project_id, location):
    return _digest(project_id, location.scope, location.directory).hexdigest()[:32]


def _entry_id(project_id, entry):
    return _digest(
        project_id, entry.location.scope, entry.location.directory, entry.name
    ).hexdigest()[:32]


def _relative(location, name):
    return (Path(location.directory) / name).as_posix()


def _entry_row(project_id, entry: SaveEntry, directory):
    try:
        source = os.stat(validate_name(entry.name), dir_fd=directory, follow_symlinks=False)
    except (OSError, ValueError):
        return None
    if not stat.S_ISREG(source.st_mode) or source.st_nlink != 1:
        return None
    return {
        "id": _entry_id(project_id, entry),
        "name": entry.name,
        "path": _relative(entry.location, entry.name),
        "scope": entry.location.scope,
        "kind": entry.kind,
        "slot": entry.slot,
        "modified_at": datetime.fromtimestamp(source.st_mtime, tz=UTC),
        "size_bytes": source.st_size,
        "has_thumbnail": entry.thumbnail is not None,
    }


def _imported_row(project_id, item):
    path = item.relative.as_posix()
    return {
        "id": _digest(project_id, item.scope, path).hexdigest()[:32],
        "name": item.relative.name,
        "path": path,
        "scope": item.scope,
        "modified_at": datetime.fromtimestamp(item.info.st_mtime, tz=UTC),
        "size_bytes": item.info.st_size,
    }


@dataclass(frozen=True)
class TransferPlan:
    entry: SaveEntry
    data: dict[Path, bytes | None]
    original: dict[Path, tuple[bytes, os.stat_result] | None]
    revision: str

    def preview(self):
        location = self.entry.location
        files = []
        for path, value in self.data.items():
            previous = self.original[path]
            if value is None:
                if previous is None:
                    continue
                action, size = "remove", len(previous[0])
            else:
                action, size = ("replace" if previous else "add"), len(value)
            files.append(
                {
                    "path": _relative(location, path.name),
                    "action": action,
                    "size_bytes": size,
                }
            )
        return {
            "target_label": location.directory,
            "files": files,
            "revision": self.revision,
            "system": self.entry.kind == "system",
        }


def _plan(project_id, entry, replacements, *, seed, required):
    location = entry.location
    digest = _digest(seed, _entry_id(project_id, entry))
    data, original = {}, {}
    cache: dict[Path, dict[str, list[str]]] = {}
    remaining = SAVE_UPLOAD_MAX_BYTES
    for name, value in replacements.items():
        validate_name(name)
        path = location.path / name
        if casefold_path(location.path, name, cache) != path:
            raise ValueError(text("saveFiles.invalidSelection"))
        previous = snapshot(path, remaining, optional=True)
        if previous is None:
            if required:
                raise ValueError(text("saves.changed"))
            version = None
        else:
            previous_data, info = previous
            remaining -= len(previous_data)
            version = (
                info.st_dev,
                info.st_ino,
                info.st_mtime_ns,
                info.st_ctime_ns,
                hashlib.sha256(previous_data).hexdigest(),
            )
        digest.update(
            _digest(
                name, version, hashlib.sha256(value).hexdigest() if value is not None else None
            ).digest()
        )
        data[path], original[path] = value, previous
    return TransferPlan(entry, data, original, digest.hexdigest())


class SaveFiles:
    def __init__(self, saves, jobs):
        self.saves = saves
        self.jobs = jobs
        self.library = saves.library
        self.uploads = DirectoryUploads(self.library, jobs, save_scope="native")

    def _context(self, project_id, *, manage=False):
        capability = "save_file_management" if manage else "save_view"
        require_capability(self.library, project_id, capability)
        root = project(self.library, project_id)
        game = self.library.get(project_id)
        provider = save_provider(game.engine_id)
        if provider is None or (manage and not isinstance(provider, SaveUploadProvider)):
            raise ValueError(text("engine.unsupported"))
        profile = (
            user_profile(self.library, project_id) if game.engine_id == WINDOWS_ENGINE_ID else None
        )
        locations = provider.locations(root, self.library.inspect_game(game), profile=profile)
        return game.engine_id, provider, locations

    def upload_store(self, project_id):
        require_capability(self.library, project_id, "save_file_management")
        project(self.library, project_id)
        return self.uploads.for_project_saves(project_id)

    def status(self, project_id):
        engine_id, provider, locations = self._context(project_id)
        managed = isinstance(provider, SaveUploadProvider)
        entries: list[dict] = []
        recognized: set[Path] = set()
        for location in locations:
            try:
                with open_directory(location.path) as directory:
                    for entry in provider.entries(location):
                        if (row := _entry_row(project_id, entry, directory)) is not None:
                            entries.append(row)
                            recognized.update(location.path / member for member in entry.members)
            except (FileNotFoundError, NotADirectoryError):
                continue
        entries.sort(key=lambda item: (item["modified_at"], item["path"]), reverse=True)
        visible = entries[:MAX_LIST_ENTRIES]
        truncated = len(entries) > MAX_LIST_ENTRIES
        result = {
            "entries": visible,
            "truncated": truncated,
            "targets": [
                {
                    "id": _location_id(project_id, location),
                    "label": location.directory,
                    "scope": location.scope,
                }
                for location in locations
                if managed and location.scope == "project"
            ],
            "writable": managed and self.saves.writable(project_id),
        }
        if engine_id == WINDOWS_ENGINE_ID:
            imported, history_truncated = imported_windows_files(
                self.library, project_id, recognized
            )
            imported.sort(key=lambda item: (item.info.st_mtime_ns, item.relative), reverse=True)
            remaining = MAX_LIST_ENTRIES - len(visible)
            result["imported_entries"] = [
                _imported_row(project_id, item) for item in imported[:remaining]
            ]
            result["truncated"] = truncated or history_truncated or len(imported) > remaining
        return result

    def _entry(self, project_id, uid, *, manage=False):
        self.uploads.valid_id(uid)
        _, provider, locations = self._context(project_id, manage=manage)
        for location in locations:
            for entry in provider.entries(location):
                if _entry_id(project_id, entry) == uid:
                    return entry
        raise KeyError(uid)

    def thumbnail(self, project_id, uid):
        entry = self._entry(project_id, uid)
        if entry.thumbnail is None:
            raise KeyError(uid)
        return thumbnail_png(entry.location.path / validate_name(entry.thumbnail))

    def download(self, project_id, uid):
        entry = self._entry(project_id, uid, manage=True)
        files = read_members(entry.location.path, entry.members)
        if len(files) == 1:
            return entry.name, "application/octet-stream", files[entry.name]
        return entry.name + ".zip", "application/zip", save_zip(files)

    def _upload_plan(self, project_id, target_id, upload_id):
        _, provider, locations = self._context(project_id, manage=True)
        target = next(
            (
                location
                for location in locations
                if _location_id(project_id, location) == target_id and location.scope == "project"
            ),
            None,
        )
        if target is None:
            raise ValueError(text("saveFiles.invalidTarget"))
        files = uploaded_files(self.uploads.for_project_saves(project_id), upload_id)
        entry = provider.validate_upload(target, files)
        existing = next(
            (item for item in provider.entries(target) if item.name == entry.name), None
        )
        members = existing.members if existing else ()
        replacements = dict.fromkeys(members)
        replacements.update(files)
        plan = _plan(project_id, entry, replacements, seed=(target_id, upload_id), required=False)
        if any(
            path.name not in members and previous is not None
            for path, previous in plan.original.items()
        ):
            raise ValueError(text("saveFiles.invalidTarget"))
        return plan

    def preview_upload(self, project_id, target_id, upload_id):
        return self._upload_plan(project_id, target_id, upload_id).preview()

    def _delete_plan(self, project_id, uid):
        entry = self._entry(project_id, uid, manage=True)
        return _plan(project_id, entry, dict.fromkeys(entry.members), seed="delete", required=True)

    def preview_delete(self, project_id, uid):
        return self._delete_plan(project_id, uid).preview()

    def _confirmed(self, project_id, request_id, receipt):
        with self.library.db.transaction() as db:
            existing = db.execute(
                "SELECT record FROM content_operations "
                "WHERE project_id = ? AND kind = ? AND json_extract(record, '$.request_id') = ?",
                (project_id, NATIVE_SAVE_OPERATION, request_id),
            ).fetchone()
        if existing is None:
            return None
        record = json.loads(existing[0])
        if record["state"] != "completed" or record["receipt"] != receipt:
            raise ValueError(text("saves.changed"))
        return record

    @staticmethod
    def _result(record):
        backup = record["id"] if any(entry["existed"] for entry in record["entries"]) else None
        return {"backup_id": backup}

    def _commit(self, project_id, plan, revision, request_id, receipt):
        if plan.revision != revision:
            raise ValueError(text("saves.changed"))
        record = self.saves.commit_native(
            project_id,
            _entry_id(project_id, plan.entry),
            plan.entry.location.path,
            plan.data,
            plan.original,
            request_id=request_id,
            receipt=receipt,
        )
        return self._result(record)

    def apply_upload(self, project_id, target_id, upload_id, revision, request_id):
        receipt = _digest("upload", target_id, upload_id, revision).hexdigest()
        with self.jobs.operation(), self.library.lock:
            store = self.upload_store(project_id)
            previous = self._confirmed(project_id, request_id, receipt)
            if previous:
                return self._result(previous)
            self.saves.require_writable(project_id)
            plan = self._upload_plan(project_id, target_id, upload_id)
            result = self._commit(project_id, plan, revision, request_id, receipt)
            try:
                store.remove(upload_id)
            except (KeyError, OSError):
                LOG.warning("Save file staging cleanup failed: upload_id=%s", upload_id)
            return result

    def delete(self, project_id, uid, revision, request_id):
        receipt = _digest("delete", uid, revision).hexdigest()
        with self.jobs.operation(), self.library.lock:
            require_capability(self.library, project_id, "save_file_management")
            previous = self._confirmed(project_id, request_id, receipt)
            if previous:
                return self._result(previous)
            self.saves.require_writable(project_id)
            return self._commit(
                project_id, self._delete_plan(project_id, uid), revision, request_id, receipt
            )

    def backup(self, project_id, backup_id):
        require_capability(self.library, project_id, "save_file_management")
        project(self.library, project_id)
        self.uploads.valid_id(backup_id)
        with self.library.db.transaction() as db:
            row = db.execute(
                "SELECT record FROM content_operations WHERE id = ? AND project_id = ? "
                "AND kind = ? AND state = 'completed'",
                (backup_id, project_id, NATIVE_SAVE_OPERATION),
            ).fetchone()
        if row is None:
            raise KeyError(backup_id)
        entries = [entry for entry in json.loads(row[0])["entries"] if entry["existed"]]
        if not entries:
            raise KeyError(backup_id)
        folder = self.saves.root / project_id / backup_id
        files = read_members(folder, [entry["backup"] for entry in entries])
        return (
            "save-backup.zip",
            "application/zip",
            save_zip({entry["relative"]: files[entry["backup"]] for entry in entries}),
        )
