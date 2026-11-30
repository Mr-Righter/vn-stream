"""Bounded, descriptor-relative discovery helpers shared by save providers."""

import os
import stat
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from struct import unpack_from
from typing import Literal

from vn_stream.engines.contracts import SaveEntry, SaveLocation
from vn_stream.i18n import text
from vn_stream.storage.files import open_directory, safe

SCAN_LIMIT = 4096
MAX_SAVE_BYTES = 64 * 1024**2
HEADER_BYTES = 64


def filename_allowed(name: str) -> bool:
    return (
        bool(name)
        and not name.startswith(".")
        and not name.endswith((".", " "))
        and not any(
            char in '/\\:<>"|?*'
            or ord(char) < 32
            or ord(char) == 127
            or 0xD800 <= ord(char) <= 0xDFFF
            for char in name
        )
    )


def directory_names(root: Path, matches: Callable[[str], bool]) -> list[str]:
    try:
        with open_directory(root) as directory, os.scandir(directory) as scan:
            return sorted(
                entry.name
                for entry in islice(scan, SCAN_LIMIT)
                if filename_allowed(entry.name)
                and matches(entry.name)
                and entry.is_dir(follow_symlinks=False)
            )
    except OSError:
        return []


def existing_locations(
    root: Path, paths: Iterable[str], scope: Literal["project", "wine"] = "project"
) -> list[SaveLocation]:
    found: dict[Path, SaveLocation] = {}
    for name in paths:
        try:
            relative = Path(name)
            if any(not filename_allowed(part) for part in relative.parts):
                continue
            path = safe(root, name)
            with open_directory(path):
                found[path] = SaveLocation(scope, path.relative_to(root).as_posix(), path)
        except (OSError, ValueError):
            continue
    return list(found.values())


def bitmap_end(head: bytes, size: int) -> int | None:
    if len(head) < 26 or not head.startswith(b"BM"):
        return None
    end, offset, dib_size = unpack_from("<I4xII", head, 2)
    if 12 <= dib_size <= 124 and 14 + dib_size <= offset < end <= size:
        return end
    return None


@dataclass(frozen=True)
class Signature:
    head: bytes
    size: int
    bitmap_tail: bytes = b""

    @property
    def bitmap(self) -> bool:
        return bitmap_end(self.head, self.size) is not None


def read_signatures(location: SaveLocation, matches: Callable[[str], bool]) -> dict[str, Signature]:
    try:
        with open_directory(location.path) as directory, os.scandir(directory) as scan:
            found = {}
            for entry in islice(scan, SCAN_LIMIT):
                if not filename_allowed(entry.name) or not matches(entry.name):
                    continue
                try:
                    fd = os.open(
                        entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
                    )
                    with os.fdopen(fd, "rb") as file:
                        info = os.fstat(fd)
                        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                            continue
                        if not 0 < info.st_size <= MAX_SAVE_BYTES:
                            continue
                        head = file.read(HEADER_BYTES)
                        end = bitmap_end(head, info.st_size)
                        tail = b""
                        if end is not None and end < info.st_size:
                            file.seek(end)
                            tail = file.read(HEADER_BYTES)
                        found[entry.name] = Signature(head, info.st_size, tail)
                except OSError:
                    continue
            return dict(sorted(found.items()))
    except OSError:
        return {}


def uploaded_signatures(files: dict[str, bytes]) -> dict[str, Signature]:
    found = {}
    for name, data in files.items():
        if not filename_allowed(name) or not data or len(data) > MAX_SAVE_BYTES:
            raise ValueError(text("content.invalid"))
        if data.startswith((b"MZ", b"\x7fELF", b"#!")):
            raise ValueError(text("content.invalid"))
        head = data[:HEADER_BYTES]
        end = bitmap_end(head, len(data))
        tail = data[end : end + HEADER_BYTES] if end is not None else b""
        found[name] = Signature(head, len(data), tail)
    return found


def matching_names(files: dict[str, Signature]) -> dict[str, str | None]:
    names: dict[str, str | None] = {}
    for name in files:
        key = name.casefold()
        names[key] = None if key in names else name
    return names


def single_uploaded_entry(entries: list[SaveEntry], files: dict[str, bytes]) -> SaveEntry:
    if len(entries) != 1 or set(entries[0].members) != files.keys():
        raise ValueError(text("content.invalid"))
    return entries[0]
