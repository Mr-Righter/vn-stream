"""Identify KAG records from their serialization and optional embedded bitmap."""

import re
from pathlib import Path

from vn_stream.engines.contracts import Inspection, SaveEntry, SaveKind, SaveLocation
from vn_stream.engines.save_files import (
    Signature,
    directory_names,
    existing_locations,
    matching_names,
    read_signatures,
    single_uploaded_entry,
    uploaded_signatures,
)

_SAVE_DIRS = {"save", "saves", "savedata"}
_SYSTEM_FILE = re.compile(r".+(?:sc|su)\.ksd")
_SYSTEM_TEMP = re.compile(r".+(?:sc|su)~\.ksd")
_STANDARD_SLOT = re.compile(r"data([0-9]{1,6})\.(?:kdt|bmp)")
_QUICK = re.compile(r"data_quick(?:_[0-9]{1,6})?\.(?:kdt|bmp)")
_CONTINUE = re.compile(r"data_continue\.(?:kdt|bmp)")


def _matches(name: str) -> bool:
    folded = name.casefold()
    return folded.endswith((".kdt", ".bmp")) or bool(
        _SYSTEM_FILE.fullmatch(folded) or _SYSTEM_TEMP.fullmatch(folded)
    )


def _kag_payload(header: bytes) -> bool:
    if header.startswith(b"KBAD100\0"):
        return len(header) > 8
    if header.startswith(b"\xff\xfe"):
        prefix = header[2 : len(header) // 2 * 2].decode("utf-16le", errors="replace")
        return prefix.lstrip().startswith(("(", "%[", "["))
    return (
        len(header) >= 8
        and header[:2] == b"\xfe\xfe"
        and header[2] in (0, 1, 2)
        and header[3:5] == b"\xff\xfe"
    )


def _entries(location: SaveLocation, files: dict[str, Signature]) -> list[SaveEntry]:
    names = matching_names(files)
    result = []
    for name, file in files.items():
        folded = name.casefold()
        if names[folded] is None:
            continue
        if _SYSTEM_FILE.fullmatch(folded) and _kag_payload(file.head):
            sidecar = names.get(folded.removesuffix(".ksd") + "~.ksd")
            if sidecar is not None and not _kag_payload(files[sidecar].head):
                sidecar = None
            members = (name, sidecar) if sidecar is not None else (name,)
            result.append(SaveEntry(location, name, "system", None, members))
            continue
        if folded.endswith(".bmp") and file.bitmap and _kag_payload(file.bitmap_tail):
            thumbnail = name
        elif folded.endswith(".kdt") and _kag_payload(file.head):
            thumbnail = None
        else:
            continue
        slot = _STANDARD_SLOT.fullmatch(folded)
        kind: SaveKind = (
            "quick"
            if _QUICK.fullmatch(folded)
            else "continue"
            if _CONTINUE.fullmatch(folded)
            else "slot"
        )
        result.append(
            SaveEntry(location, name, kind, int(slot[1]) if slot else None, (name,), thumbnail)
        )
    return result


class KrkrSaveProvider:
    def locations(
        self, project: Path, inspection: Inspection, *, profile: Path | None = None
    ) -> list[SaveLocation]:
        conventional = directory_names(project, lambda name: name.casefold() in _SAVE_DIRS)
        declared = [inspection.save_directory] if inspection.save_directory else []
        return existing_locations(project, [*declared, *conventional])

    def entries(self, location: SaveLocation) -> list[SaveEntry]:
        return _entries(location, read_signatures(location, _matches))

    def validate_upload(self, location: SaveLocation, files: dict[str, bytes]) -> SaveEntry:
        return single_uploaded_entry(_entries(location, uploaded_signatures(files)), files)


PROVIDER = KrkrSaveProvider()
