"""Validate save paths and work with confined regular files."""

import os
import re
import stat
from pathlib import Path

from vn_stream.i18n import text
from vn_stream.storage.files import open_directory

MAX_DEPTH = 16
MAX_DIRECTORIES = 4096
MAX_SAVE_BYTES = 64 * 1024**2
EXECUTABLE_SUFFIXES = frozenset(
    ".ade .adp .app .appx .appxbundle .application .bat .chm .class .cmd .com .command .cpl "
    ".desktop .dll .drv .exe .gadget .hta .inf .ins .isp .jar .js .jse .lnk .lua .msc .msi "
    ".msix .msp .mst .ocx .pif .pl .ps1 .psm1 .py .pyw .rb .reg .run .scr .sct .sh .so "
    ".url .vb .vbe .vbs .vxd .ws .wsc .wsf .wsh .xll".split()
)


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


def casefold_path(root, relative, cache):
    path = root
    for part in validate_relative(relative):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ValueError(text("windowsSaves.unsafeFile"))
        if path not in cache:
            names: dict[str, list[str]] = {}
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
