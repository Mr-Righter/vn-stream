"""Confined Windows save locations and file I/O for import and recovery."""

import hashlib
import os
import pwd
import re
import stat
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from vn_stream.i18n import text
from vn_stream.projects.locations import project
from vn_stream.storage.files import safe

MAX_DEPTH = 16
MAX_DIRECTORIES = 4096
MAX_TARGETS = 256
MAX_SAVE_BYTES = 64 * 1024**2
PROJECT_DIRS = {"save", "saves", "savedata"}
PROFILE_DIRS = ("Documents", "AppData/Roaming", "AppData/Local", "AppData/LocalLow", "Saved Games")
EXECUTABLE_SUFFIXES = frozenset(
    ".ade .adp .app .appx .appxbundle .application .bat .chm .class .cmd .com .command .cpl "
    ".desktop .dll .drv .exe .gadget .hta .inf .ins .isp .jar .js .jse .lnk .lua .msc .msi "
    ".msix .msp .mst .ocx .pif .pl .ps1 .psm1 .py .pyw .rb .reg .run .scr .sct .sh .so "
    ".url .vb .vbe .vbs .vxd .ws .wsc .wsf .wsh .xll".split()
)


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


def validate_relative(relative):
    parts = relative.split("/")
    if (
        len(parts) > MAX_DEPTH
        or len(relative) > 2048
        or any(
            not part
            or len(part.encode("utf-8", errors="surrogatepass")) > 255
            or part.startswith(".")
            or part.endswith((".", " "))
            or any(
                c in '\\:<>"|?*' or ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF
                for c in part
            )
            or re.fullmatch(
                r"CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]", part.split(".")[0].rstrip(), re.I
            )
            for part in parts
        )
        or any(Path(part).suffix.casefold() in EXECUTABLE_SUFFIXES for part in parts)
        or any(
            part.casefold() in {"autorun.inf", "desktop.ini", "startup", "start menu", "microsoft"}
            for part in parts
        )
    ):
        raise ValueError(text("windowsSaves.unsafeFile"))
    return parts


def check_contents(data):
    if data.startswith((b"MZ", b"\x7fELF", b"#!", b"\x4c\x00\x00\x00\x01\x14\x02\x00")):
        raise ValueError(text("windowsSaves.unsafeFile"))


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


def casefold_path(root, relative, cache):
    path = root
    for part in validate_relative(relative):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ValueError(text("windowsSaves.unsafeFile"))
        if path not in cache:
            names = {}
            if path.is_dir():
                with os.scandir(path) as entries:
                    for index, entry in enumerate(entries):
                        if index == MAX_DIRECTORIES:
                            raise ValueError(text("windowsSaves.tooLarge"))
                        names.setdefault(entry.name.casefold(), []).append(entry.name)
            cache[path] = names
        siblings = cache[path].get(part.casefold(), [])
        if len(siblings) > 1:
            raise ValueError(text("windowsSaves.unsafeFile"))
        path /= siblings[0] if siblings else part
    if path.is_symlink():
        raise ValueError(text("windowsSaves.unsafeFile"))
    return path


def available_targets(project_root, profile):
    result = []
    with os.scandir(project_root) as entries:
        result.extend(
            WindowsSaveTarget("project", item.name, Path(item.path))
            for item in islice(entries, MAX_DIRECTORIES)
            if item.name.casefold() in PROJECT_DIRS and item.is_dir(follow_symlinks=False)
        )
    if profile is None:
        return result
    todo = deque()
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


def recovery_target(library, project_id, scope):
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
    return safe(base, relative)


@contextmanager
def open_directory(path, *, create=False):
    """Pin each directory by descriptor so redirected paths cannot be followed."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(text("windowsSaves.unsafeFile"))
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, 0o700, dir_fd=fd)
                os.fsync(fd)
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def snapshot(path, maximum, *, optional=False, header_only=False):
    try:
        with open_directory(path.parent) as directory:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "rb") as file:
                before = os.fstat(fd)
                if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                    raise ValueError(text("windowsSaves.unsafeFile"))
                if before.st_size > maximum:
                    raise ValueError(text("windowsSaves.tooLarge"))
                length = min(before.st_size, 8) if header_only else before.st_size
                data = file.read(length if header_only else length + 1)
                after = os.fstat(fd)
                if (
                    length != len(data)
                    or before.st_mtime_ns != after.st_mtime_ns
                    or before.st_ctime_ns != after.st_ctime_ns
                ):
                    raise ValueError(text("saves.changed"))
                return data, before
    except FileNotFoundError:
        if optional:
            return None
        raise


def replace_save(path, data, pending, *, mtime_ns=None):
    with open_directory(path.parent, create=True) as directory:
        fd = os.open(
            pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory
        )
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            if mtime_ns is not None:
                os.utime(fd, ns=(mtime_ns, mtime_ns))
            os.fsync(fd)
        os.replace(pending, path.name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)


def remove_save(path, names):
    try:
        with open_directory(path.parent) as directory:
            for name in names:
                try:
                    os.unlink(name, dir_fd=directory)
                except FileNotFoundError:
                    pass
            os.fsync(directory)
    except FileNotFoundError:
        pass
