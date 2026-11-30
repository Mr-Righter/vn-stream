"""Service-owned data locations, separate from original game content."""

from dataclasses import dataclass
from pathlib import Path

from vn_stream.storage.files import safe


@dataclass(frozen=True)
class DataPaths:
    root: Path

    def initialize(self) -> None:
        for name in (
            "database",
            "runtimes",
            "uploads",
            "tasks",
            "save-backups",
            "wine-prefixes",
            "cache",
            "tmp",
            "logs",
        ):
            (self.root / name).mkdir(parents=True, exist_ok=True)

    @property
    def database(self) -> Path:
        return self.root / "database/vn-stream.sqlite3"

    @property
    def session(self) -> Path:
        return self.root / "tasks/session"

    @property
    def project_cache(self) -> Path:
        return self.root / "cache/projects"

    def wine_project(self, project_id: str) -> Path:
        if len(project_id) != 32 or any(c not in "0123456789abcdef" for c in project_id):
            raise ValueError("Invalid project identity")
        return safe(self.root, "wine-prefixes/" + project_id)
