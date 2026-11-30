"""Register the distro Wine packages as an image-owned VN Stream runtime."""

import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path("/opt/vn-stream")
DIRECTORY = ROOT / "bundled-runtimes/windows/wine-debian"
PACKAGES = ("wine", "wine32:i386", "wine64:amd64", "libwine:i386", "libwine:amd64")


def digest(path: Path) -> str:
    with path.open("rb") as binary:
        return hashlib.file_digest(binary, "sha256").hexdigest()


def main():
    packages = {}
    for package in PACKAGES:
        version, source, source_version = subprocess.check_output(
            ("dpkg-query", "-W", "-f=${Version}\t${source:Package}\t${source:Version}", package),
            text=True,
        ).split("\t")
        packages[package] = {"version": version, "source": source, "source_version": source_version}
    version = packages["wine"]["version"]
    notes = {
        "distribution": "Debian Trixie",
        "packages": packages,
        "source": f"https://sources.debian.org/src/wine/{packages['wine']['source_version']}/",
        "copyright": "/usr/share/doc/wine/copyright",
    }
    (DIRECTORY / "package-provenance.json").write_text(json.dumps(notes, indent=2) + "\n")
    files = {
        name: digest(DIRECTORY / name)
        for name in ("wine-run", "wine-server", "package-provenance.json")
    }
    runtime = {
        "schema": 1,
        "id": f"windows:wine:{version}",
        "engine_id": "windows",
        "flavor": "wine",
        "version": version,
        "display_name": f"Wine {version.split('~', 1)[0]}",
        "executable": "wine-run",
        "default": True,
        "validation": "validated",
        "binary_sha256": files["wine-run"],
        "resource_files": files,
    }
    (DIRECTORY / "runtime.json").write_text(json.dumps(runtime, indent=2) + "\n")


if __name__ == "__main__":
    main()
