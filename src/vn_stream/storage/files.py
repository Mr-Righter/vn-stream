"""Confined paths and durable atomic filesystem publication."""

import json
import os
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from vn_stream.i18n import text


def safe(base, relative):
    parts = Path(relative)
    if parts.is_absolute() or ".." in parts.parts or "\\" in str(relative) or "\0" in str(relative):
        raise ValueError(text("content.invalid"))
    path = base
    for part in parts.parts:
        path = path / part
        if path.is_symlink():
            raise ValueError(text("content.invalid"))
    return path


@contextmanager
def open_directory(path, *, create=False):
    """Pin each directory by descriptor so redirected paths cannot be followed."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(text("content.invalid"))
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


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
        sync_folder(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def sync_folder(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
