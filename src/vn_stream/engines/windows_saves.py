"""Identify Windows save records at known game and Wine profile locations."""

import os
import re
import stat
from collections import deque
from pathlib import Path

from vn_stream.engines.contracts import Inspection, SaveEntry, SaveLocation
from vn_stream.engines.save_files import (
    directory_names,
    existing_locations,
    matching_names,
    read_signatures,
)
from vn_stream.storage.files import open_directory

PROJECT_DIRS = {"save", "saves", "savedata"}
PROFILE_DIRS = ("Documents", "AppData/Roaming", "AppData/Local", "AppData/LocalLow", "Saved Games")
_PROFILE_SCAN_LIMIT = 128
_PROFILE_SCAN_DEPTH = 4
_PROFILE_LOCATION_LIMIT = 32
_ESCUDE_PROFILES = {
    "haison_cn.exe": ("Haison", "Haison_cn"),
    "haison_fd2.exe": ("Haison_FD2", "Haison_FD2"),
}
_ESCUDE_LOCATIONS = {
    f"documents/escude/{folder.casefold()}/save" for _, folder in _ESCUDE_PROFILES.values()
}
_ESCUDE_SLOT = re.compile(r"save_([0-9]{3})\.dat")
_ARTEMIS_SLOT = re.compile(r"save([0-9]{4})\.dat")
_ARTEMIS_THUMB = re.compile(r"save[0-9]{4}\.png")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def escude_directory(project: Path, entry: str | None) -> str | None:
    if not entry or entry.casefold() not in _ESCUDE_PROFILES:
        return None
    product, folder = _ESCUDE_PROFILES[entry.casefold()]
    try:
        with open_directory(project) as directory:
            fd = os.open(
                "configure.cfg", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
            )
            with os.fdopen(fd, "rb") as file:
                info = os.fstat(file.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536:
                    return None
                settings = file.read(65537)
                updated = os.fstat(file.fileno())
                if (
                    len(settings) != info.st_size
                    or info.st_mtime_ns != updated.st_mtime_ns
                    or info.st_ctime_ns != updated.st_ctime_ns
                ):
                    return None
    except (OSError, ValueError):
        return None
    if len(settings) > 65536:
        return None
    marker = [b"[General]", b"Company=ESCUDE", b"Product=" + product.encode("ascii")]
    if settings.splitlines()[:3] == marker:
        return f"Documents/ESCUDE/{folder}/save"
    return None


def _case_directory(root: Path, relative: str) -> Path | None:
    path = root
    for part in relative.split("/"):

        def matches(name: str, wanted: str = part.casefold()) -> bool:
            return name.casefold() == wanted

        found = directory_names(path, matches)
        if len(found) != 1:
            return None
        path = path / found[0]
    return path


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


def _matches(name: str, *, escude: bool) -> bool:
    value = name.casefold()
    return (
        value == "saveg.dat"
        or value.endswith(("_tyrano_data.sav", "_sf.sav"))
        or bool(_ARTEMIS_SLOT.fullmatch(value) or _ARTEMIS_THUMB.fullmatch(value))
        or (escude and (value == "game_data.sys" or bool(_ESCUDE_SLOT.fullmatch(value))))
    )


class WindowsSaveProvider:
    def locations(
        self, project: Path, inspection: Inspection, *, profile: Path | None = None
    ) -> list[SaveLocation]:
        dirs = directory_names(project, lambda name: name.casefold() in PROJECT_DIRS)
        locations = existing_locations(project, [".", *dirs])
        if profile is None:
            return locations
        profile_dirs = _profile_directories(profile)
        known = escude_directory(project, inspection.entry)
        if known is not None and (path := _case_directory(profile, known)) is not None:
            profile_dirs.append(path.relative_to(profile).as_posix())
        return locations + existing_locations(profile, profile_dirs, "wine")

    def entries(self, location: SaveLocation) -> list[SaveEntry]:
        escude = location.scope == "wine" and location.directory.casefold() in _ESCUDE_LOCATIONS
        files = read_signatures(location, lambda name: _matches(name, escude=escude))
        names = matching_names(files)
        result = []
        artemis = False
        for folded, name in names.items():
            if name is None:
                continue
            if slot := _ARTEMIS_SLOT.fullmatch(folded):
                artemis = True
                image = names.get(folded.removesuffix(".dat") + ".png")
                if image is not None and not files[image].head.startswith(_PNG_SIGNATURE):
                    image = None
                members = (name, image) if image is not None else (name,)
                result.append(SaveEntry(location, name, "slot", int(slot[1]), members, image))
            elif escude and (slot := _ESCUDE_SLOT.fullmatch(folded)):
                result.append(SaveEntry(location, name, "slot", int(slot[1]), (name,)))
            elif folded.endswith("_tyrano_data.sav"):
                companion = names.get(folded.removesuffix("_tyrano_data.sav") + "_sf.sav")
                if companion is not None:
                    result.append(SaveEntry(location, name, "slot", None, (name, companion)))
        if escude and (name := names.get("game_data.sys")) is not None:
            result.append(SaveEntry(location, name, "system", None, (name,)))
        if artemis and (name := names.get("saveg.dat")):
            result.append(SaveEntry(location, name, "system", None, (name,)))
        return result


PROVIDER = WindowsSaveProvider()
