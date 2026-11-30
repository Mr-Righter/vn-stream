"""Bounded ZIP transfer and image decoding for opaque save files."""

import io
import os
import stat
import struct
import zipfile
import zlib
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from vn_stream.i18n import text
from vn_stream.imports.directory_uploads import SAVE_UPLOAD_MAX_BYTES
from vn_stream.saves.scoped_files import check_contents, snapshot, validate_relative
from vn_stream.storage.files import open_directory

MAX_MEMBERS = 2
MAX_IMAGE_BYTES = 16 * 1024**2
MAX_IMAGE_PIXELS = 8_388_608


def validate_name(name):
    if len(validate_relative(name)) != 1:
        raise ValueError(text("saveFiles.invalidSelection"))
    return name


def uploaded_files(upload_store, upload_id):
    folder, manifest = upload_store.save_files(upload_id)
    if not 1 <= len(manifest) <= MAX_MEMBERS:
        raise ValueError(text("saveFiles.invalidSelection"))
    files = {}
    remaining = upload_store.maximum
    for name, size in manifest:
        validate_name(name)
        data, _ = snapshot(folder / name, remaining)
        if len(data) != size:
            raise ValueError(text("saves.changed"))
        files[name] = data
        remaining -= size
    if any(Path(name).suffix.casefold() == ".zip" for name in files):
        if len(files) != 1:
            raise ValueError(text("saveFiles.invalidSelection"))
        files = read_save_zip(next(iter(files.values())), upload_store.payload_maximum)
    elif sum(map(len, files.values())) > upload_store.payload_maximum:
        raise ValueError(text("saves.tooLarge"))
    for data in files.values():
        check_contents(data)
        if not data:
            raise ValueError(text("saveFiles.invalidSelection"))
    return files


def read_save_zip(data, maximum):
    files = {}
    names = set()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            if not 1 <= len(members) <= MAX_MEMBERS:
                raise ValueError(text("saveFiles.invalidSelection"))
            for member in members:
                name = validate_name(member.orig_filename)
                folded = name.casefold()
                if (
                    member.filename != name
                    or folded in names
                    or member.is_dir()
                    or stat.S_IFMT(member.external_attr >> 16) not in {0, stat.S_IFREG}
                    or member.flag_bits & 1
                    or member.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
                ):
                    raise ValueError(text("saveFiles.invalidSelection"))
                if member.file_size > maximum:
                    raise ValueError(text("saves.tooLarge"))
                with archive.open(member) as stream:
                    value = stream.read(member.file_size + 1)
                if len(value) != member.file_size:
                    raise ValueError(text("saveFiles.invalidSelection"))
                files[name] = value
                names.add(folded)
                maximum -= len(value)
    except (
        zipfile.BadZipFile,
        NotImplementedError,
        RuntimeError,
        OverflowError,
        zlib.error,
    ) as error:
        raise ValueError(text("saveFiles.invalidSelection")) from error
    return files


def save_zip(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, data in files.items():
            archive.writestr(validate_name(name), data)
    return output.getvalue()


def read_members(folder, names):
    remaining = SAVE_UPLOAD_MAX_BYTES
    files, versions = {}, {}
    for name in names:
        value, info = snapshot(folder / validate_name(name), remaining)
        files[name] = value
        versions[name] = _file_version(info)
        remaining -= len(value)
    with open_directory(folder) as directory:
        for name, previous in versions.items():
            current = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if _file_version(current) != previous:
                raise ValueError(text("saves.changed"))
    return files


def _file_version(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _image_bytes(path):
    with open_directory(path.parent) as parent:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as source:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise ValueError
            header = source.read(6)
            # The KAG record can have save data appended after the BMP image.
            size = (
                struct.unpack_from("<I", header, 2)[0]
                if header.startswith(b"BM")
                else before.st_size
            )
            if not 14 <= size <= min(before.st_size, MAX_IMAGE_BYTES):
                raise ValueError
            source.seek(0)
            data = source.read(size)
            after = os.fstat(fd)
            if (
                len(data) != size
                or after.st_mtime_ns != before.st_mtime_ns
                or after.st_ctime_ns != before.st_ctime_ns
            ):
                raise ValueError
            return data


def thumbnail_png(path):
    try:
        data = _image_bytes(path)
        with Image.open(io.BytesIO(data), formats=["BMP", "PNG"]) as picture:
            if picture.width * picture.height > MAX_IMAGE_PIXELS:
                raise ValueError
            picture.thumbnail((480, 360))
            output = io.BytesIO()
            picture.convert("RGB").save(output, format="PNG")
            return output.getvalue()
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        ValueError,
        struct.error,
    ):
        raise KeyError(path.name) from None
