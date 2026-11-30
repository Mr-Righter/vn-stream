"""Resolve files recorded by completed Windows save imports."""

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from vn_stream.saves.operations import WINDOWS_IMPORT
from vn_stream.saves.scoped_files import casefold_path
from vn_stream.saves.windows_paths import imported_target
from vn_stream.storage.files import open_directory

MAX_IMPORTS = 64
MAX_FILES = 4096


@dataclass(frozen=True)
class ImportedWindowsFile:
    relative: Path
    scope: Literal["project", "wine"]
    info: os.stat_result


def _completed_imports(library, project_id):
    with library.db.transaction() as db:
        return db.execute(
            "SELECT record FROM content_operations WHERE project_id = ? AND kind = ? "
            "AND state = 'completed' ORDER BY rowid DESC LIMIT ?",
            (project_id, WINDOWS_IMPORT, MAX_IMPORTS + 1),
        ).fetchall()


def _record(raw):
    try:
        record = json.loads(raw)
        scope, entries = record["scope"], record["entries"]
        root, directory = scope["root"], scope["directory"]
    except (ValueError, KeyError, TypeError):
        return None
    if (
        root not in ("project", "profile")
        or not isinstance(directory, str)
        or not isinstance(entries, list)
    ):
        return None
    return root, directory, entries


def _member_path(entry, target, cache):
    name = entry.get("relative") if isinstance(entry, dict) else None
    if not isinstance(name, str):
        return None
    try:
        return casefold_path(target, name, cache)
    except (OSError, ValueError):
        return None


def _regular_file(path):
    try:
        with open_directory(path.parent) as folder:
            info = os.stat(path.name, dir_fd=folder, follow_symlinks=False)
    except OSError:
        return None
    if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
        return info
    return None


def imported_windows_files(
    library, project_id: str, recognized: set[Path]
) -> tuple[list[ImportedWindowsFile], bool]:
    rows = _completed_imports(library, project_id)
    targets: dict[tuple[str, str], tuple[Path, Path] | None] = {}
    cache: dict[Path, dict[str, list[str]]] = {}
    seen = set(recognized)
    files: list[ImportedWindowsFile] = []
    remaining = MAX_FILES
    for (raw,) in rows[:MAX_IMPORTS]:
        record = _record(raw)
        if record is None:
            continue
        root, directory, entries = record
        key = (root, directory)
        if key not in targets:
            try:
                targets[key] = imported_target(
                    library, project_id, {"root": root, "directory": directory}, cache
                )
            except (OSError, KeyError, ValueError):
                targets[key] = None
        resolved = targets[key]
        if resolved is None:
            continue
        target, relative = resolved
        for entry in entries:
            if remaining == 0:
                return files, True
            remaining -= 1
            path = _member_path(entry, target, cache)
            if path is None or path in seen:
                continue
            seen.add(path)
            if (info := _regular_file(path)) is not None:
                files.append(
                    ImportedWindowsFile(
                        relative / path.relative_to(target),
                        "wine" if root == "profile" else "project",
                        info,
                    )
                )
    return files, len(rows) > MAX_IMPORTS
