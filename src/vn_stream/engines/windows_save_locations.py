"""Find declared and conventional Windows save directories inside owned roots."""

import os
import re
import stat
from collections import deque
from pathlib import Path
from typing import Literal

from vn_stream.engines.contracts import SaveLocation
from vn_stream.engines.save_files import (
    SCAN_LIMIT,
    directory_names,
    existing_locations,
    filename_allowed,
)
from vn_stream.storage.files import open_directory

PROJECT_DIRS = {"save", "saves", "savedata"}
PROFILE_DIRS = ("Documents", "AppData/Roaming", "AppData/Local", "AppData/LocalLow", "Saved Games")
_PROFILE_SCAN_LIMIT = 128
_PROFILE_SCAN_DEPTH = 4
_PROFILE_LOCATION_LIMIT = 32
_SAVE_PATH_LIMIT = 16 * 1024
_SAVE_PATH_LINE = re.compile(r"\s*SavePath\s*=(.*)", re.IGNORECASE)
_SAVE_PATH_BASES = {"<mydocuments>": "Documents", "<appdata>": "AppData/Roaming"}
_ESCUDE_PROFILES = {
    "haison_cn.exe": ("Haison", "Haison_cn"),
    "haison_fd2.exe": ("Haison_FD2", "Haison_FD2"),
}
ESCUDE_LOCATIONS = {
    f"documents/escude/{folder.casefold()}/save" for _, folder in _ESCUDE_PROFILES.values()
}


def _read_config(parent: Path, name: str, limit: int) -> bytes | None:
    try:
        with open_directory(parent) as directory:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "rb") as file:
                before = os.fstat(file.fileno())
                if (
                    not stat.S_ISREG(before.st_mode)
                    or before.st_nlink != 1
                    or before.st_size > limit
                ):
                    return None
                data = file.read(limit + 1)
                after = os.fstat(file.fileno())
                if (
                    len(data) != before.st_size
                    or before.st_mtime_ns != after.st_mtime_ns
                    or before.st_ctime_ns != after.st_ctime_ns
                ):
                    return None
                return data
    except (OSError, ValueError):
        return None


def escude_directory(project: Path, entry: str | None) -> str | None:
    if not entry or entry.casefold() not in _ESCUDE_PROFILES:
        return None
    product, folder = _ESCUDE_PROFILES[entry.casefold()]
    settings = _read_config(project, "configure.cfg", 65536)
    marker = [b"[General]", b"Company=ESCUDE", b"Product=" + product.encode("ascii")]
    if settings is not None and settings.splitlines()[:3] == marker:
        return f"Documents/ESCUDE/{folder}/save"
    return None


def _case_entry(root: Path, name: str) -> str | None:
    """Resolve a component only when the scanned directory has one match."""
    found = None
    wanted = name.casefold()
    try:
        with open_directory(root) as directory, os.scandir(directory) as entries:
            for index, entry in enumerate(entries):
                if index == SCAN_LIMIT:
                    return None
                if entry.name.casefold() == wanted:
                    if found is not None:
                        return None
                    found = entry.name
    except (OSError, ValueError):
        return None
    return found


def _case_directory(root: Path, relative: str) -> Path | None:
    path = root
    for part in relative.split("/"):
        if not filename_allowed(part) or (actual := _case_entry(path, part)) is None:
            return None
        path = path / actual
    try:
        with open_directory(path):
            return path
    except (OSError, ValueError):
        return None


def _save_path(project: Path) -> str | None:
    folder = _case_directory(project, "SaveData")
    if folder is None or (name := _case_entry(folder, "SavePath.txt")) is None:
        return None
    data = _read_config(folder, name, _SAVE_PATH_LIMIT)
    if not data:
        return None
    encodings = (
        ("utf-16",) if data.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "cp932")
    )
    for encoding in encodings:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        assignments = [
            match[1].strip()
            for line in text.splitlines()
            if (match := _SAVE_PATH_LINE.fullmatch(line))
        ]
        return assignments[0] if len(assignments) == 1 else None
    return None


def _declared_location(project: Path, profile: Path | None) -> SaveLocation | None:
    declared = _save_path(project)
    if not declared:
        return None
    prefix, _, tail = declared.replace("\\", "/").partition("/")
    if tail.startswith("/"):
        return None
    suffix = tail.removesuffix("/")
    parts = suffix.split("/") if suffix else []
    if len(suffix) > 2048 or len(parts) > 16 or any(not filename_allowed(part) for part in parts):
        return None
    if not parts or parts[-1].casefold() != "savedata":
        parts.append("SaveData")

    scope: Literal["project", "wine"]
    if prefix.casefold() == "<none>":
        root, scope = project, "project"
    elif profile is not None and (base := _SAVE_PATH_BASES.get(prefix.casefold())) is not None:
        root, scope = profile, "wine"
        parts.insert(0, base)
    else:
        return None
    if (path := _case_directory(root, "/".join(parts))) is None:
        return None
    return SaveLocation(scope, path.relative_to(root).as_posix(), path)


def _profile_directories(profile: Path) -> list[str]:
    queue = deque(
        (root, 0) for relative in PROFILE_DIRS if (root := _case_directory(profile, relative))
    )
    paths = []
    for _ in range(_PROFILE_SCAN_LIMIT):
        if not queue:
            break
        directory, depth = queue.popleft()
        if depth == 0 or directory.name.casefold() in PROJECT_DIRS:
            paths.append(directory.relative_to(profile).as_posix())
            if len(paths) == _PROFILE_LOCATION_LIMIT:
                break
        if depth < _PROFILE_SCAN_DEPTH:
            names = directory_names(directory, lambda name: name.casefold() != "escude")
            remaining = _PROFILE_SCAN_LIMIT - len(queue)
            queue.extend((directory / name, depth + 1) for name in names[:remaining])
    return paths


def windows_save_locations(
    project: Path, entry: str | None, profile: Path | None
) -> list[SaveLocation]:
    declared = _declared_location(project, profile)
    dirs = directory_names(project, lambda name: name.casefold() in PROJECT_DIRS)
    locations = ([declared] if declared else []) + existing_locations(project, [".", *dirs])
    if profile is not None:
        profile_dirs = _profile_directories(profile)
        known = escude_directory(project, entry)
        if known is not None and (path := _case_directory(profile, known)) is not None:
            profile_dirs.append(path.relative_to(profile).as_posix())
        locations.extend(existing_locations(profile, profile_dirs, "wine"))
    return list(dict.fromkeys(locations))
