"""Recognize Windows executables statically and launch them with packaged Wine."""

import json
import os
import stat
import struct
from pathlib import Path
from typing import Literal, TypeGuard

from vn_stream.engines.contracts import Capabilities, ExecutableCandidate, Inspection, LaunchPlan
from vn_stream.engines.windows_saves import PROVIDER as SAVE_PROVIDER
from vn_stream.i18n import text
from vn_stream.runtimes.native import native_environment, resolve_native_runtime
from vn_stream.storage.files import safe

WINDOWS_ENGINE_ID = "windows"
_ARCHITECTURES: dict[tuple[int, int], Literal["x86", "x86_64"]] = {
    (0x14C, 0x10B): "x86",
    (0x8664, 0x20B): "x86_64",
}


def pe_architecture(path: Path, *, dll: bool = False) -> Literal["x86", "x86_64"] | None:
    """Read only PE headers; refuse links, devices and incomplete copies."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode):
                return None
            dos = file.read(64)
            if len(dos) != 64 or dos[:2] != b"MZ":
                return None
            offset = struct.unpack_from("<I", dos, 60)[0]
            if not 64 <= offset <= info.st_size - 26:
                return None
            file.seek(offset)
            header = file.read(26)
            if len(header) != 26 or header[:4] != b"PE\0\0":
                return None
            machine, sections, _, _, _, optional_size, flags, magic = struct.unpack(
                "<HHIIIHHH", header[4:]
            )
            minimum = 112 if magic == 0x20B else 96
            if (
                not 1 <= sections <= 96
                or optional_size < minimum
                or offset + 24 + optional_size + sections * 40 > info.st_size
                or not flags & 2
                or bool(flags & 0x2000) != dll
            ):
                return None
            return _ARCHITECTURES.get((machine, magic))
    except OSError:
        return None


def valid_entry_name(value: object) -> TypeGuard[str]:
    return (
        isinstance(value, str)
        and not value.startswith(".")
        and value.lower().endswith(".exe")
        and not any(c in "/\\:" or ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value)
    )


def inspect_project(project: Path) -> Inspection | None:
    try:
        str(project).encode("utf-8")
    except UnicodeEncodeError:
        return None
    candidates = []
    with os.scandir(project) as entries:
        for index, entry in enumerate(entries):
            if index == 4096:
                return None
            name = entry.name
            if not valid_entry_name(name) or not entry.is_file(follow_symlinks=False):
                continue
            if architecture := pe_architecture(Path(entry.path)):
                candidates.append(ExecutableCandidate(name, architecture))
                if len(candidates) > 64:
                    return None
    if not candidates:
        return None
    return Inspection(
        WINDOWS_ENGINE_ID,
        "recognized",
        evidence=("windows_pe",),
        executables=tuple(sorted(candidates, key=lambda item: (item.path.casefold(), item.path))),
    )


def runtime_compatibility(project, inspection, runtime):
    if any(item.path == inspection.entry for item in inspection.executables):
        return None
    return {"code": "windows.entryInvalid" if inspection.entry else "windows.entryRequired", "params": {}}


def _uif_override(project: Path, architecture: str) -> bool:
    config = project / "uif_config.json"
    dll = project / "winmm.dll"
    try:
        if (
            config.is_symlink()
            or not config.is_file()
            or config.stat().st_size > 64 * 1024
            or pe_architecture(dll, dll=True) != architecture
            or dll.stat().st_size > 16 * 1024**2
        ):
            return False
        with config.open("rb") as file:
            settings = json.loads(file.read(64 * 1024 + 1))
        if not isinstance(settings, dict) or not isinstance(settings.get("injector"), dict):
            return False
        return settings["injector"].get("enable") is True and b"UniversalInjector" in dll.read_bytes()
    except (OSError, ValueError, RecursionError):
        return False


class WindowsAdapter:
    engine_id = WINDOWS_ENGINE_ID
    directory_name = "windows"
    display_name = "Windows"
    display_name_key = "engine.name.windows"
    fallback_detection = True
    required_resources = ("wine-run", "wine-server")
    capabilities: Capabilities = {
        "assets": False,
        "save_management": False,
        "save_editing": False,
        "save_migration": False,
        "windows_save_import": True,
        "save_view": True,
        "native_actions": False,
        "exit_mode": "stop",
        "uses_original_engine_version": False,
    }
    inspect_project = staticmethod(inspect_project)
    save_provider = SAVE_PROVIDER
    resolve_runtime = staticmethod(resolve_native_runtime)
    runtime_compatibility = staticmethod(runtime_compatibility)

    @staticmethod
    def prepare_launch(
        project: Path, inspection: Inspection, runtime: dict, *, prefix: Path | None = None
    ) -> LaunchPlan:
        entry = next((item for item in inspection.executables if item.path == inspection.entry), None)
        if entry is None or prefix is None or prefix.is_symlink():
            raise ValueError(text("windows.entryRequired"))
        wine_prefix = safe(prefix, "prefix")
        home = safe(prefix, "home")
        prefix.mkdir(mode=0o700, exist_ok=True)
        wine_prefix.mkdir(mode=0o700, exist_ok=True)
        identity = wine_prefix.stat()
        executable, env = native_environment(project, runtime, home=home)
        uif = _uif_override(project, entry.architecture)
        env.update(
            WINEPREFIX=str(wine_prefix),
            WINEARCH="win64",
            LANG="ja_JP.UTF-8",
            LC_ALL="ja_JP.UTF-8",
            WINEDLLOVERRIDES="winmm=n,b" if uif else "",
            # Selkies injects a 64-bit webcam shim, which a 32-bit Wine process cannot load.
            LD_PRELOAD="",
        )
        command = [str(executable), str(safe(project, entry.path))]
        canvas = None
        if (
            uif
            and entry.architecture == "x86"
            and safe(project, "yscfg.dat").is_file()
            and safe(project, "pac").is_dir()
            and safe(project, "ysbin").is_dir()
        ):
            # Host fullscreen swaps can be black on Xvfb for legacy YU-RIS games.
            # Wine owns the virtual desktop and exposes it as a normal X11 window.
            canvas = (800, 600)
            command = [str(executable), "explorer", "/desktop=VNStream,800x600", f"./{entry.path}"]
        server = str(safe(Path(runtime["path"]), "wine-server"))
        return LaunchPlan(
            command,
            env,
            project,
            WINDOWS_ENGINE_ID,
            canvas=canvas,
            cleanup_commands=((server, f"{identity.st_dev}:{identity.st_ino}"),),
            # Some games size their render target from the desktop at startup.
            initial_canvas=(1920, 1080),
        )
