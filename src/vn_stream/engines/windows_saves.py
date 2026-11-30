"""Identify Windows save records at known game and Wine profile locations."""

import re
from pathlib import Path

from vn_stream.engines.contracts import Inspection, SaveEntry, SaveLocation
from vn_stream.engines.save_files import matching_names, read_signatures
from vn_stream.engines.windows_save_locations import (
    ESCUDE_LOCATIONS,
    PROFILE_DIRS,
    PROJECT_DIRS,
    escude_directory,
    windows_save_locations,
)

__all__ = ["PROFILE_DIRS", "PROJECT_DIRS", "PROVIDER", "escude_directory"]

_ESCUDE_SLOT = re.compile(r"save_([0-9]{3})\.dat")
_ARTEMIS_SLOT = re.compile(r"save([0-9]{4})\.dat")
_ARTEMIS_THUMB = re.compile(r"save[0-9]{4}\.png")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_NM2_SIGNATURE = b"NM2\xfd"
_NM2_SLOT = re.compile(r"(auto)?savedata([0-9]{1,6})\.svd")


def _matches(name: str, *, escude: bool, nm2: bool) -> bool:
    value = name.casefold()
    return (
        value == "saveg.dat"
        or value.endswith(("_tyrano_data.sav", "_sf.sav"))
        or bool(_ARTEMIS_SLOT.fullmatch(value) or _ARTEMIS_THUMB.fullmatch(value))
        or (escude and (value == "game_data.sys" or bool(_ESCUDE_SLOT.fullmatch(value))))
        or (nm2 and (value == "systemdata.dat" or bool(_NM2_SLOT.fullmatch(value))))
    )


class WindowsSaveProvider:
    def locations(
        self, project: Path, inspection: Inspection, *, profile: Path | None = None
    ) -> list[SaveLocation]:
        return windows_save_locations(project, inspection.entry, profile)

    def entries(self, location: SaveLocation) -> list[SaveEntry]:
        escude = location.scope == "wine" and location.directory.casefold() in ESCUDE_LOCATIONS
        nm2 = Path(location.directory).name.casefold() == "savedata"
        files = read_signatures(location, lambda name: _matches(name, escude=escude, nm2=nm2))
        names = matching_names(files)
        result = []
        artemis = False
        for folded, name in names.items():
            if name is None:
                continue
            if nm2 and files[name].head.startswith(_NM2_SIGNATURE):
                if slot := _NM2_SLOT.fullmatch(folded):
                    result.append(
                        SaveEntry(
                            location, name, "auto" if slot[1] else "slot", int(slot[2]), (name,)
                        )
                    )
                    continue
                if folded == "systemdata.dat":
                    result.append(SaveEntry(location, name, "system", None, (name,)))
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
