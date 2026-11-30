"""Identify ONScripter slots and associated progress files."""

import re
from pathlib import Path

from vn_stream.engines.contracts import Inspection, SaveEntry, SaveLocation
from vn_stream.engines.save_files import (
    Signature,
    directory_names,
    existing_locations,
    matching_names,
    read_signatures,
    single_uploaded_entry,
    uploaded_signatures,
)

_SAVE_DIRS = {"save", "saves", "savedata", "sav"}
_FILE_LOGS = {"nscrflog.dat", "nscrllog.dat"}
_SYSTEM = {"gloval.sav", "kidoku.dat", "envdata"} | _FILE_LOGS
_SLOT = re.compile(r"save([0-9]{1,6})\.dat")
_THUMBNAIL = re.compile(r"save[0-9]{1,6}\.bmp")


def _matches(name: str) -> bool:
    folded = name.casefold()
    return folded in _SYSTEM or bool(_SLOT.fullmatch(folded) or _THUMBNAIL.fullmatch(folded))


def _system_file(name: str, file: Signature) -> bool:
    if name in _FILE_LOGS:
        return bool(re.match(rb"[0-9]+\r?\n", file.head))
    if name in _SYSTEM:
        return file.size >= 4 and not file.head.startswith((b"MZ", b"\x7fELF", b"#!"))
    return False


def _entries(location: SaveLocation, files: dict[str, Signature]) -> list[SaveEntry]:
    names = matching_names(files)
    result = []
    for name, file in files.items():
        folded = name.casefold()
        if names[folded] is None:
            continue
        slot = _SLOT.fullmatch(folded)
        if slot and len(file.head) >= 5 and file.head.startswith(b"ONS"):
            thumbnail = names.get(folded.removesuffix(".dat") + ".bmp")
            if thumbnail is not None and not files[thumbnail].bitmap:
                thumbnail = None
            members = (name, thumbnail) if thumbnail is not None else (name,)
            result.append(SaveEntry(location, name, "slot", int(slot[1]), members, thumbnail))
        elif _system_file(folded, file):
            result.append(SaveEntry(location, name, "system", None, (name,)))
    return result


class OnsSaveProvider:
    def locations(
        self, project: Path, inspection: Inspection, *, profile: Path | None = None
    ) -> list[SaveLocation]:
        conventional = directory_names(project, lambda name: name.casefold() in _SAVE_DIRS)
        declared = [inspection.save_directory] if inspection.save_directory else []
        return existing_locations(project, [".", *declared, *conventional])

    def entries(self, location: SaveLocation) -> list[SaveEntry]:
        return _entries(location, read_signatures(location, _matches))

    def validate_upload(self, location: SaveLocation, files: dict[str, bytes]) -> SaveEntry:
        return single_uploaded_entry(_entries(location, uploaded_signatures(files)), files)


PROVIDER = OnsSaveProvider()
