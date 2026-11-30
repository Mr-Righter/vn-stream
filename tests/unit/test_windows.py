"""Windows discovery and launch selection through the public library API."""

import json
import struct

import pytest

from tests.auth_helpers import TestClient, api_data, sign_in
from vn_stream.api.app import create_app
from vn_stream.engines.registry import inspect_project


def pe(path, machine=0x14C, *, dll=False):
    size, magic = (0xF0, 0x20B) if machine == 0x8664 else (0xE0, 0x10B)
    header = bytearray(0x98 + size + 40)
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 0x3C, 0x80)
    header[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", header, 0x84, machine, 1, 0, 0, 0, size, 2 | (0x2000 if dll else 0))
    struct.pack_into("<H", header, 0x98, magic)
    path.write_bytes(header)


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "games"
    with TestClient(create_app(tmp_path / "data", [root], "secret", library_root=root)) as client:
        sign_in(client, "secret")
        yield client, root


def test_refresh_reports_windows_candidates_and_preserves_project_identity(library):
    client, root = library
    project = root / "windows" / "Publisher" / "Game"
    project.mkdir(parents=True)
    pe(project / "Game.EXE")
    pe(project / "x64.exe", 0x8664)
    pe(project / "library.exe", dll=True)
    pe(project / "Incomplete.exe")
    incomplete = project / "Incomplete.exe"
    incomplete.write_bytes(incomplete.read_bytes()[:-40])
    (project / "fake.exe").write_bytes(b"MZ")
    pe(project / "Arm.exe", 0xAA64)
    second = root / "other"
    second.mkdir()
    pe(second / "tool.exe")

    response = client.post("/api/v2/projects/refresh")
    [game] = api_data(response)
    assert game["engine_id"] == "windows"
    assert response.json()["discovery"]["added_project_ids"] == [game["project_id"]]
    assert game["windows_launch"] == {
        "entry": None,
        "candidates": [
            {"path": "Game.EXE", "architecture": "x86"},
            {"path": "x64.exe", "architecture": "x86_64"},
        ],
    }
    refreshed = client.post("/api/v2/projects/refresh")
    assert refreshed.json()["discovery"]["added_project_ids"] == []
    assert api_data(refreshed)[0]["project_id"] == game["project_id"]


def test_launch_entry_is_explicit_confined_and_revalidated(library):
    client, root = library
    project = root / "windows" / "Game"
    project.mkdir(parents=True)
    pe(project / "Game.exe")
    [game] = api_data(client.post("/api/v2/projects/refresh"))
    path = f"/api/v2/projects/{game['project_id']}"

    assert client.post(path + "/start", json={}).status_code == 409
    assert client.put(path + "/launch-entry", json={"entry": "../Game.exe"}).status_code == 409
    selected = api_data(client.put(path + "/launch-entry", json={"entry": "Game.exe"}))
    assert selected["windows_launch"]["entry"] == "Game.exe"
    assert json.loads((project / ".vn-stream/project.json").read_text())["launch_entry"] == "Game.exe"

    renamed = api_data(client.put(path + "/name", json={"name": "Windows Story"}))
    assert renamed["name"] == "Windows Story"
    assert renamed["project_id"] == game["project_id"]
    assert renamed["windows_launch"]["entry"] == "Game.exe"

    (project / "Game.exe").unlink()
    assert api_data(client.get(path))["windows_launch"] == {"entry": "Game.exe", "candidates": []}
    assert client.post(path + "/start", json={}).status_code == 409


def test_project_name_cannot_make_an_existing_manifest_unreadable(library):
    client, root = library
    project = root / "windows" / "Game"
    project.mkdir(parents=True)
    pe(project / "Game.exe")
    [game] = api_data(client.post("/api/v2/projects/refresh"))
    path = f"/api/v2/projects/{game['project_id']}"
    assert client.put(path + "/launch-entry", json={"entry": "Game.exe"}).status_code == 200
    file = project / ".vn-stream/project.json"
    manifest = json.loads(file.read_text())
    manifest["extension"] = ""
    manifest["extension"] = "x" * (64 * 1024 - len(json.dumps(manifest)) - 50)
    file.write_text(json.dumps(manifest))
    before = file.read_bytes()
    assert api_data(client.get(path))["windows_launch"]["entry"] == "Game.exe"

    response = client.put(path + "/name", json={"name": "新" * 512})
    assert response.status_code == 409
    assert api_data(response)["error"]["code"] == "projects.nameManifestTooLarge"
    assert file.read_bytes() == before
    assert api_data(client.get(path))["windows_launch"]["entry"] == "Game.exe"


def test_windows_executables_do_not_override_native_detection(tmp_path):
    (tmp_path / "game").mkdir()
    (tmp_path / "game/script.rpy").write_text("label start:\n    return\n")
    pe(tmp_path / "Game.exe")
    assert inspect_project(tmp_path).engine_id == "renpy"
    assert inspect_project(tmp_path, engine_id="windows").engine_id == "windows"


def test_archive_prefers_native_project_inside_wrapper_with_windows_setup(library, tmp_path):
    from zipfile import ZipFile

    from tests.unit.test_import_job_api import settle, upload

    client, _ = library
    pe(tmp_path / "setup.exe")
    archive = tmp_path / "story.zip"
    with ZipFile(archive, "w") as output:
        output.write(tmp_path / "setup.exe", "Pack/setup.exe")
        output.writestr("Pack/Story/game/script.rpy", "label start:\n    return\n")
    uid = upload(client, archive.read_bytes())
    job = api_data(client.post("/api/v2/imports", json={"request_id": "game", "upload_id": uid}))
    assert settle(client, job["task_id"])["project"]["engine_id"] == "renpy"


@pytest.mark.parametrize("source", ["archive", "folder"])
def test_windows_browser_import_publishes_full_game(library, tmp_path, source):
    from pathlib import Path
    from zipfile import ZipFile

    from tests.unit.test_directory_uploads import create
    from tests.unit.test_import_job_api import settle, upload

    client, root = library
    pe(tmp_path / "Game.exe", 0x8664)
    fixture = {"Game.exe": (tmp_path / "Game.exe").read_bytes(), "save/progress.bin": b"fixture"}
    if source == "archive":
        archive = tmp_path / "game.zip"
        with ZipFile(archive, "w") as output:
            for name, data in fixture.items():
                output.writestr(f"Wrapper/Game/{name}", data)
        source_data = {"upload_id": upload(client, archive.read_bytes())}
    else:
        uid, entries = create(
            client, [{"path": name, "size_bytes": len(data)} for name, data in fixture.items()]
        )
        url = f"/api/v2/uploads/directories/{uid}"
        assert client.post(url + "/seal").status_code == 200
        for entry, data in zip(entries, fixture.values(), strict=True):
            assert client.put(
                url + "/files/" + entry["file_id"] + "?offset_bytes=0", content=data
            ).status_code == 200
        assert client.post(url + "/complete").status_code == 200
        source_data = {"directory_upload_id": uid}
    job = api_data(client.post("/api/v2/imports", json={"request_id": source, **source_data}))
    finished = settle(client, job["task_id"])
    assert finished["state"] == "completed", finished
    game = finished["project"]
    assert game["engine_id"] == "windows"
    path = Path(game["path"])
    assert path.parent == root / "windows"
    assert (path / "save/progress.bin").read_bytes() == b"fixture"
    assert game["windows_launch"]["candidates"] == [{"architecture": "x86_64", "path": "Game.exe"}]


def test_permanent_deletion_removes_only_its_windows_state(library, tmp_path):
    from tests.unit.test_discovery_deletion import wait_job

    client, root = library
    project = root / "windows" / "Game"
    project.mkdir(parents=True)
    pe(project / "Game.exe")
    [game] = api_data(client.post("/api/v2/projects/refresh"))
    state = tmp_path / "data" / "wine-prefixes" / game["project_id"]
    state.mkdir(parents=True)
    (state / "progress").write_bytes(b"fixture")
    other = state.with_name("other")
    other.mkdir()
    task = api_data(client.delete("/api/v2/projects/" + game["project_id"]))
    assert wait_job(client, task)["state"] == "completed"
    assert not state.exists()
    assert other.exists()


def test_wine_cleanup_refuses_a_missing_or_replaced_prefix(tmp_path):
    import os
    import subprocess
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "containers/wine/wine-server"
    prefix = tmp_path / "prefix"
    prefix.mkdir()
    info = prefix.stat()
    prefix.rename(tmp_path / "original")
    environment = {**os.environ, "WINEPREFIX": str(prefix)}
    args = ["sh", str(script), f"{info.st_dev}:{info.st_ino}"]
    assert subprocess.run(args, env=environment, check=False).returncode != 0
    prefix.mkdir()
    assert subprocess.run(args, env=environment, check=False).returncode != 0


def test_windows_refresh_ignores_executable_name_with_invalid_utf8(library):
    import os

    client, root = library
    project = root / "windows" / "Game"
    project.mkdir(parents=True)
    pe(project / "Game.exe")
    pe(project / "rename.exe")
    os.rename(project / "rename.exe", os.fsencode(project) + b"/\xff.exe")
    [game] = api_data(client.post("/api/v2/projects/refresh"))
    assert game["windows_launch"]["candidates"] == [{"path": "Game.exe", "architecture": "x86"}]
    assert client.get("/api/v2/projects").status_code == 200


def test_windows_scanner_does_not_register_unreadable_empty_directory(library):
    client, root = library
    project = root / "windows" / "Incomplete"
    project.mkdir(parents=True, mode=0o333)
    try:
        assert api_data(client.post("/api/v2/projects/refresh")) == []
    finally:
        project.chmod(0o755)


def test_wine_starts_at_1080p_then_captures_the_measured_window(tmp_path, monkeypatch):
    from dataclasses import replace

    from vn_stream.engines.windows import WindowsAdapter
    from vn_stream.streaming.window_canvas import WindowCanvas

    project = tmp_path / "game"
    project.mkdir()
    pe(project / "Game.exe", 0x8664)
    inspection = replace(inspect_project(project, engine_id="windows"), entry="Game.exe")
    runtime = {"path": str(tmp_path), "executable": "wine-run", "engine_id": "windows"}
    plan = WindowsAdapter.prepare_launch(project, inspection, runtime, prefix=tmp_path / "state")
    applied = []

    def display(width, height):
        applied.append((width, height))
        return width, height

    canvas = WindowCanvas(
        tmp_path,
        "session",
        plan.canvas,
        initial_canvas=plan.initial_canvas,
        apply=display,
        now=0,
    )
    canvas.environment()
    assert applied == [(1920, 1080)]
    assert canvas.status["ready"] is False
    monkeypatch.setattr(
        "vn_stream.streaming.window_canvas.window_geometry", lambda pid: ("0x1", 800, 600)
    )
    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: None)
    canvas.pid = 100
    assert canvas.poll(1)
    assert applied == [(1920, 1080), (800, 600)]
    assert canvas.status["capture"] == [800, 600]
    assert canvas.status["ready"] is True


def test_yuris_uif_game_uses_a_wine_desktop_for_fullscreen_rendering(tmp_path):
    from dataclasses import replace

    from vn_stream.engines.windows import WindowsAdapter

    project = tmp_path / "game"
    project.mkdir()
    pe(project / "Game.exe")
    pe(project / "winmm.dll", dll=True)
    with (project / "winmm.dll").open("ab") as dll:
        dll.write(b"UniversalInjector")
    (project / "uif_config.json").write_text('{"injector": {"enable": true}}')
    (project / "yscfg.dat").touch()
    (project / "pac").mkdir()
    (project / "ysbin").mkdir()
    inspection = replace(inspect_project(project, engine_id="windows"), entry="Game.exe")
    runtime = {"path": str(tmp_path), "executable": "wine-run", "engine_id": "windows"}
    plan = WindowsAdapter.prepare_launch(project, inspection, runtime, prefix=tmp_path / "state")
    assert plan.command[1:] == [
        "explorer", "/desktop=VNStream,800x600", "./Game.exe"
    ]
    assert plan.canvas == (800, 600)
    assert plan.env["WINEDLLOVERRIDES"] == "winmm=n,b"
    assert plan.env["LD_PRELOAD"] == ""
