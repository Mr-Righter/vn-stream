"""Preview and apply an opaque Windows save folder without executing game code."""

import hashlib
import io
import json
import logging
import zipfile
from pathlib import Path

from vn_stream.i18n import text
from vn_stream.imports.directory_uploads import (
    SAVE_UPLOAD_MAX_BYTES,
    SAVE_UPLOAD_MAX_FILES,
    DirectoryUploads,
)
from vn_stream.projects.locations import project, require_capability
from vn_stream.saves.operations import WINDOWS_IMPORT
from vn_stream.saves.windows_paths import (
    WindowsSaveTarget,
    available_targets,
    casefold_path,
    check_contents,
    snapshot,
    user_profile,
    validate_relative,
)

LOG = logging.getLogger(__name__)
BUNDLED_FILE = "全CG存档/save/game_data.sys"
RECIPES = {"haison_cn.exe": ("Haison", "Haison_cn"), "haison_fd2.exe": ("Haison_FD2", "Haison_FD2")}


def _recipe(root, selected_entry, profile):
    if not selected_entry or profile is None or selected_entry.casefold() not in RECIPES:
        return None
    product, folder = RECIPES[selected_entry.casefold()]
    try:
        settings, _ = snapshot(root / "configure.cfg", 64 * 1024)
        lines = settings.splitlines()
        marker = [b"[General]", b"Company=ESCUDE", b"Product=" + product.encode()]
        if lines[:3] != marker:
            return None
        bundled, _ = snapshot(root / BUNDLED_FILE, SAVE_UPLOAD_MAX_BYTES, header_only=True)
        check_contents(bundled)
        path = casefold_path(profile, f"Documents/ESCUDE/{folder}/save", {})
        if path.exists() and not path.is_dir():
            return None
        return WindowsSaveTarget("profile", path.relative_to(profile).as_posix(), path)
    except (OSError, ValueError):
        return None


def _revision_seed(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode())


class WindowsSaveImport:
    def __init__(self, saves, jobs):
        self.saves = saves
        self.jobs = jobs
        self.library = saves.library
        self.uploads = DirectoryUploads(self.library, jobs, project_saves=True)

    def require_project(self, project_id):
        require_capability(self.library, project_id, "windows_save_import")
        return project(self.library, project_id)

    def upload_store(self, project_id):
        with self.library.lock:
            self.require_project(project_id)
        return self.uploads.for_project_saves(project_id)

    def _targets(self, project_id, root):
        game = self.library.get(project_id)
        inspection = self.library.inspect_game(game)
        selected = next(
            (item.path for item in inspection.executables if item.path == inspection.entry), None
        )
        profile = user_profile(self.library, project_id)
        bundled = _recipe(root, selected, profile)
        targets = {target.id: target for target in available_targets(root, profile)}
        if bundled and bundled.path.is_dir():
            targets[bundled.id] = bundled
        return targets, bundled, profile is not None

    def status(self, project_id):
        with self.library.lock:
            root = self.require_project(project_id)
            targets, bundled, ready = self._targets(project_id, root)
            return {
                "targets": [
                    {"id": target.id, "label": target.directory}
                    for target in sorted(
                        targets.values(), key=lambda item: item.directory.casefold()
                    )
                ],
                "bundled_target": bundled.id if bundled else None,
                "writable": self.saves.writable(project_id),
                "prefix_ready": ready,
            }

    def _plan(self, project_id, root, source, target_id, upload_id):
        targets, bundled, _ = self._targets(project_id, root)
        if source == "bundled":
            if upload_id is not None:
                raise ValueError(text("windowsSaves.invalidSource"))
            if bundled is None or target_id not in {None, bundled.id}:
                raise ValueError(text("windowsSaves.invalidTarget"))
            target = bundled
            stage = root / Path(BUNDLED_FILE).parent
            files = [(Path(BUNDLED_FILE).name, None)]
        else:
            target = targets.get(target_id)
            if target is None:
                raise ValueError(text("windowsSaves.invalidTarget"))
            if upload_id is None:
                raise ValueError(text("windowsSaves.invalidSource"))
            stage, files = self.uploads.for_project_saves(project_id).save_files(upload_id)
        if not 1 <= len(files) <= SAVE_UPLOAD_MAX_FILES:
            raise ValueError(text("windowsSaves.tooLarge"))
        digest = _revision_seed((project_id, source, target.id, upload_id))
        pending, original, listing, cache = {}, {}, [], {}
        input_remaining = destination_remaining = SAVE_UPLOAD_MAX_BYTES
        incoming_names = {}
        for name, size in files:
            parts = validate_relative(name)
            for index in range(1, len(parts) + 1):
                path = "/".join(parts[:index])
                if incoming_names.setdefault(path.casefold(), path) != path:
                    raise ValueError(text("windowsSaves.unsafeFile"))
            data, _ = snapshot(stage / name, input_remaining)
            check_contents(data)
            if size is not None and size != len(data):
                raise ValueError(text("saves.changed"))
            path = casefold_path(target.path, name, cache)
            saved = snapshot(path, destination_remaining, optional=True)
            if saved is not None:
                check_contents(saved[0])
                destination_remaining -= len(saved[0])
            input_remaining -= len(data)
            listing.append({"path": name, "size_bytes": len(data), "conflict": saved is not None})
            digest.update(
                _revision_seed((name, path.relative_to(target.path).as_posix(), len(data))).digest()
            )
            digest.update(hashlib.sha256(data).digest())
            if saved:
                original_data, info = saved
                digest.update(
                    _revision_seed(
                        (
                            len(original_data),
                            info.st_dev,
                            info.st_ino,
                            info.st_mtime_ns,
                            info.st_ctime_ns,
                        )
                    ).digest()
                )
                digest.update(hashlib.sha256(original_data).digest())
            else:
                digest.update(b"missing")
            pending[path], original[path] = data, saved
        return target, pending, original, listing, digest.hexdigest()

    def preview(self, project_id, source, target_id, upload_id):
        with self.jobs.operation(), self.library.lock:
            root = self.require_project(project_id)
            target, _, _, listing, revision = self._plan(
                project_id, root, source, target_id, upload_id
            )
            return {"target_label": target.directory, "files": listing, "revision": revision}

    @staticmethod
    def _result(record):
        return {
            "backup_id": record["id"]
            if any(item["existed"] for item in record["entries"])
            else None,
            "imported": len(record["entries"]),
        }

    def apply(self, project_id, source, target_id, upload_id, revision, request_id):
        with self.jobs.operation(), self.library.lock:
            root = self.require_project(project_id)
            receipt = _revision_seed((source, target_id, upload_id, revision)).hexdigest()
            with self.library.db.transaction() as db:
                existing = db.execute(
                    "SELECT record FROM content_operations "
                    "WHERE project_id = ? AND kind = ? AND json_extract(record, '$.request_id') = ?",
                    (project_id, WINDOWS_IMPORT, request_id),
                ).fetchone()
            if existing:
                record = json.loads(existing[0])
                if record["state"] != "completed" or record["receipt"] != receipt:
                    raise ValueError(text("windowsSaves.invalidSource"))
                return self._result(record)
            self.saves.require_writable(project_id)
            target, pending, original, _, current = self._plan(
                project_id, root, source, target_id, upload_id
            )
            if current != revision:
                raise ValueError(text("saves.changed"))
            record = self.saves.commit_files(
                project_id,
                target.id,
                pending,
                pending,
                WINDOWS_IMPORT,
                request_id=request_id,
                windows={"scope": target.record(), "receipt": receipt, "original": original},
            )
            if upload_id is not None:
                try:
                    self.uploads.for_project_saves(project_id).remove(upload_id)
                except (KeyError, OSError):
                    LOG.warning("Windows save upload cleanup failed: upload_id=%s", upload_id)
            return self._result(record)

    def backup(self, project_id, backup_id):
        self.uploads.valid_id(backup_id)
        with self.library.lock:
            self.require_project(project_id)
            with self.library.db.transaction() as db:
                row = db.execute(
                    "SELECT record FROM content_operations WHERE id = ? AND project_id = ? "
                    "AND kind = ? AND state = 'completed'",
                    (backup_id, project_id, WINDOWS_IMPORT),
                ).fetchone()
            if not row:
                raise KeyError(backup_id)
            record = json.loads(row[0])
            if self._result(record)["backup_id"] is None:
                raise KeyError(backup_id)
            folder = self.saves.root / project_id / backup_id
            output = io.BytesIO()
            remaining = SAVE_UPLOAD_MAX_BYTES
            with zipfile.ZipFile(output, "w") as archive:
                for entry in record["entries"]:
                    if not entry["existed"]:
                        continue
                    relative = entry["relative"]
                    validate_relative(relative)
                    data, _ = snapshot(folder / entry["backup"], remaining)
                    remaining -= len(data)
                    archive.writestr(relative, data)
            return output.getvalue()
