"""Confined Windows save locations for import and recovery."""

import hashlib
import os
import pwd
from collections import deque
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from vn_stream.engines.windows_saves import PROFILE_DIRS, PROJECT_DIRS
from vn_stream.i18n import text
from vn_stream.projects.locations import project
from vn_stream.saves.scoped_files import MAX_DIRECTORIES, casefold_path, validate_relative
from vn_stream.storage.files import safe

MAX_TARGETS = 256


@dataclass(frozen=True)
class WindowsSaveTarget:
    scope: str
    directory: str
    path: Path

    @property
    def id(self):
        return hashlib.sha256(f"{self.scope}\0{self.path}".encode()).hexdigest()[:32]

    def record(self):
        return {"root": self.scope, "directory": self.directory}


def available_directory(path):
    return path.is_dir() and not any(p.is_symlink() for p in (path, *path.parents))


def user_profile(library, project_id):
    try:
        prefix = safe(library.paths.wine_project(project_id), "prefix")
        system = safe(prefix, "system.reg")
        # Wine uses USER first, with the real UID's passwd name as a fallback.
        name = os.environ.get("USER")
        if name is None:
            try:
                name = pwd.getpwuid(os.getuid()).pw_name
            except KeyError:
                name = "wine"
        name = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        if not name or name in {".", ".."} or name.casefold() in {"public", "all users", "default"}:
            return None
        path = safe(prefix, "drive_c/users/" + name)
        if system.is_file() and available_directory(path):
            return path
    except (ValueError, OSError):
        pass
    return None


def available_targets(project_root, profile):
    result: list[WindowsSaveTarget] = []
    with os.scandir(project_root) as entries:
        result.extend(
            WindowsSaveTarget("project", item.name, Path(item.path))
            for item in islice(entries, MAX_DIRECTORIES)
            if item.name.casefold() in PROJECT_DIRS and item.is_dir(follow_symlinks=False)
        )
    if profile is None:
        return result
    todo: deque[tuple[Path, int]] = deque()
    for label in PROFILE_DIRS:
        try:
            path = casefold_path(profile, label, {})
            if available_directory(path):
                todo.append((path, 0))
        except (OSError, ValueError):
            continue
    budget = MAX_DIRECTORIES
    while todo and budget > 0 and len(result) < MAX_TARGETS:
        parent, depth = todo.popleft()
        with os.scandir(parent) as entries:
            for item in entries:
                budget -= 1
                if budget < 0 or len(result) == MAX_TARGETS:
                    break
                if not item.is_dir(follow_symlinks=False):
                    continue
                path = Path(item.path)
                relative = path.relative_to(profile).as_posix()
                try:
                    validate_relative(relative)
                except ValueError:
                    continue
                result.append(WindowsSaveTarget("profile", relative, path))
                if depth < 5:
                    todo.append((path, depth + 1))
    return result


def _target_root(library, project_id, scope):
    root = scope["root"]
    relative = scope["directory"]
    validate_relative(relative)
    if root == "project" and relative.casefold() in PROJECT_DIRS:
        base = project(library, project_id)
    elif root == "profile" and any(
        relative.casefold().startswith(allowed.casefold() + "/") for allowed in PROFILE_DIRS
    ):
        base = user_profile(library, project_id)
        if base is None:
            raise ValueError(text("windowsSaves.invalidTarget"))
    else:
        raise ValueError(text("windowsSaves.invalidTarget"))
    return base, relative


def recovery_target(library, project_id, scope):
    base, relative = _target_root(library, project_id, scope)
    return safe(base, relative)


def imported_target(library, project_id, scope, cache):
    base, relative = _target_root(library, project_id, scope)
    path = casefold_path(base, relative, cache)
    return path, path.relative_to(base)
