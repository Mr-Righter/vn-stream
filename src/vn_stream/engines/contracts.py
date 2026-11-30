"""Typed engine contracts; no registration or filesystem side effects."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, NotRequired, Protocol, TypedDict, runtime_checkable

EngineId = str
SaveKind = Literal["slot", "auto", "quick", "continue", "system"]


class Capabilities(TypedDict):
    assets: bool
    save_management: bool
    save_editing: bool
    save_migration: bool
    native_actions: bool
    exit_mode: str
    uses_original_engine_version: bool
    windows_save_import: NotRequired[bool]
    save_view: NotRequired[bool]
    save_file_management: NotRequired[bool]


@dataclass(frozen=True)
class ExecutableCandidate:
    path: str
    architecture: Literal["x86", "x86_64"]


@dataclass(frozen=True)
class Inspection:
    engine_id: str | None
    status: str
    entry: str | None = None
    engine_version: str | None = None
    evidence: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    canvas: tuple[int, int] | None = None
    save_directory: str | None = None
    encoding: str | None = None
    capabilities: Mapping[str, object] = field(default_factory=dict)
    executables: tuple[ExecutableCandidate, ...] = ()


@dataclass(frozen=True)
class LaunchPlan:
    command: list[str]
    env: dict[str, str]
    cwd: Path
    engine_id: str
    canvas: tuple[int, int] | None = None
    display_policy: Literal["engine_report", "window"] = "window"
    action_policy: Literal["renpy", "none"] = "none"
    cleanup_commands: tuple[tuple[str, ...], ...] = ()
    initial_canvas: tuple[int, int] | None = None


class AssetProvider(Protocol):
    """Optional adapter seam; resources remain original, revision-bound descriptors."""

    categories: tuple[str, ...]

    def enumerate(
        self, project: Path, inspection: Inspection, check: Callable[[], None]
    ) -> tuple[dict[str, dict], list[dict]]: ...


@dataclass(frozen=True)
class SaveLocation:
    scope: Literal["project", "wine"]
    directory: str
    path: Path


@dataclass(frozen=True)
class SaveEntry:
    location: SaveLocation
    name: str
    kind: SaveKind
    slot: int | None
    members: tuple[str, ...]
    thumbnail: str | None = None


class SaveProvider(Protocol):
    """Identify one engine's on-disk saves without evaluating their contents."""

    def locations(
        self, project: Path, inspection: Inspection, *, profile: Path | None = None
    ) -> list[SaveLocation]: ...

    def entries(self, location: SaveLocation) -> list[SaveEntry]: ...


@runtime_checkable
class SaveUploadProvider(SaveProvider, Protocol):
    def validate_upload(self, location: SaveLocation, files: dict[str, bytes]) -> SaveEntry: ...


class EngineAdapter(Protocol):
    """Required operations with optional display metadata and a read-only compatibility hook."""

    engine_id: str
    directory_name: str
    display_name: str
    capabilities: Capabilities

    def inspect_project(self, project: Path) -> Inspection | None: ...
    def resolve_runtime(self, inspection: Inspection, installed: list[dict]) -> dict: ...
    def prepare_launch(
        self, project: Path, inspection: Inspection, runtime: dict
    ) -> LaunchPlan: ...
