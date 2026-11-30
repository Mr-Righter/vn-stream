"""Windows save transfers through the authenticated project API."""

import io
import json
import os
import pwd
import zipfile

import pytest

from tests.auth_helpers import TestClient, api_data, sign_in
from tests.unit.test_windows import pe
from vn_stream.api.app import create_app
from vn_stream.saves import operations


def register(client, root, name="Haison"):
    project = root / "windows" / name
    project.mkdir(parents=True)
    pe(project / "haison_cn.exe")
    pe(project / "haison_fd2.exe")
    (project / "configure.cfg").write_bytes(
        b"[General]\r\nCompany=ESCUDE\r\nProduct=Haison\r\nTitle=\x82\xa0\r\n"
    )
    (project / "全CG存档/save").mkdir(parents=True)
    (project / "全CG存档/save/game_data.sys").write_bytes(b"bundled")
    games = api_data(client.post("/api/v2/projects/refresh"))
    project_id = next(game["project_id"] for game in games if game["name"] == name)
    url = f"/api/v2/projects/{project_id}"
    selected = api_data(client.put(url + "/launch-entry", json={"entry": "haison_cn.exe"}))
    assert selected["capabilities"]["windows_save_import"]
    return project, project_id, url + "/windows-saves"


def profile(data, project_id):
    prefix = data / "wine-prefixes" / project_id / "prefix"
    account = os.environ.get("USER", pwd.getpwuid(os.getuid()).pw_name)
    root = prefix / "drive_c/users" / account.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    root.mkdir(parents=True)
    (prefix / "system.reg").write_text("WINE REGISTRY Version 2\n")
    return root


def upload(client, url, files):
    created = client.post(
        url + "/uploads",
        json={
            "name": "Save",
            "file_count": len(files),
            "total_bytes": sum(map(len, files.values())),
        },
    )
    assert created.status_code == 201, created.text
    uid = api_data(created)["upload_id"]
    transport = f"{url}/uploads/{uid}"
    manifest = api_data(
        client.post(
            transport + "/manifest",
            json={
                "batch_id": "batch",
                "files": [{"path": name, "size_bytes": len(data)} for name, data in files.items()],
            },
        )
    )["files"]
    assert client.post(transport + "/seal").status_code == 200
    for item in manifest:
        result = client.put(
            f"{transport}/files/{item['file_id']}?offset_bytes=0", content=files[item["path"]]
        )
        assert result.status_code == 200, result.text
    assert client.post(transport + "/complete").status_code == 200
    return uid


def test_bundled_save_uses_the_selected_title_and_only_after_apply(tmp_path):
    data, games = tmp_path / "data", tmp_path / "games"
    with TestClient(create_app(data, [games], "secret", library_root=games)) as client:
        sign_in(client, "secret")
        project, project_id, url = register(client, games)
        status = api_data(client.get(url))
        assert not status["prefix_ready"] and status["bundled_target"] is None
        wine_user = profile(data, project_id)
        other = wine_user.parent / "Public/Documents/ESCUDE/Haison_cn/save"
        other.mkdir(parents=True)
        target = wine_user / "Documents/ESCUDE/Haison_cn/save/game_data.sys"
        status = api_data(client.get(url))
        assert status["prefix_ready"] and status["bundled_target"]
        source = {"source": "bundled"}
        preview = api_data(client.post(url + "/preview", json=source))
        assert preview["target_label"] == "Documents/ESCUDE/Haison_cn/save"
        assert preview["files"] == [{"path": "game_data.sys", "size_bytes": 7, "conflict": False}]
        assert not target.exists()
        result = api_data(
            client.post(
                url + "/apply",
                json={
                    **source,
                    "revision": preview["revision"],
                    "request_id": "bundled",
                },
            )
        )
        assert result == {"backup_id": None, "imported": 1}
        assert target.read_bytes() == b"bundled"
        assert not (other / target.name).exists()
        assert (project / "全CG存档/save/game_data.sys").read_bytes() == b"bundled"


def test_upload_is_project_scoped_and_import_conflicts_are_revision_checked(tmp_path):
    data, games = tmp_path / "data", tmp_path / "games"
    with TestClient(create_app(data, [games], "secret", library_root=games)) as client:
        sign_in(client, "secret")
        project, _, url = register(client, games)
        _, _, other_url = register(client, games, "Other")
        existing = project / "save/Slot.DAT"
        existing.parent.mkdir()
        existing.write_bytes(b"old")
        uid = upload(client, url, {"slot.dat": b"personal", "nested/progress": b"more"})
        assert client.get(f"{other_url}/uploads/{uid}").status_code == 404
        assert client.get(f"/api/v2/uploads/directories/{uid}").status_code == 404
        assert client.post(
            "/api/v2/imports", json={"request_id": "game", "directory_upload_id": uid}
        ).status_code in (404, 409)
        assert api_data(client.get(other_url + "/uploads/active")) is None
        target = next(t for t in api_data(client.get(url))["targets"] if t["label"] == "save")
        source = {"source": "upload", "target_id": target["id"], "upload_id": uid}
        preview = api_data(client.post(url + "/preview", json=source))
        assert [(item["path"], item["conflict"]) for item in preview["files"]] == [
            ("nested/progress", False),
            ("slot.dat", True),
        ]
        assert existing.read_bytes() == b"old"
        existing.write_bytes(b"changed")
        operation = {**source, "revision": preview["revision"], "request_id": "personal"}
        conflict = client.post(url + "/apply", json=operation)
        assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "saves.changed"
        assert not (existing.parent / "nested/progress").exists()
        operation["revision"] = api_data(client.post(url + "/preview", json=source))["revision"]
        applied = api_data(client.post(url + "/apply", json=operation))
        assert applied["imported"] == 2 and applied["backup_id"]
        assert api_data(client.post(url + "/apply", json=operation)) == applied
        assert existing.read_bytes() == b"personal"
        assert (existing.parent / "nested/progress").read_bytes() == b"more"
        assert not (existing.parent / "slot.dat").exists()
        backup_url = f"/backups/{applied['backup_id']}"
        assert client.get(other_url + backup_url).status_code == 404
        response = client.get(url + backup_url)
        assert response.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(response.content)) as backup:
            assert backup.namelist() == ["Slot.DAT"]
            assert backup.read("Slot.DAT") == b"changed"


def test_rejects_running_target_and_requires_matching_bundled_markers(tmp_path, monkeypatch):
    data, games = tmp_path / "data", tmp_path / "games"
    with TestClient(create_app(data, [games], "secret", library_root=games)) as client:
        sign_in(client, "secret")
        project, project_id, url = register(client, games)
        wine_user = profile(data, project_id)
        project_url = url.removesuffix("/windows-saves")
        assert (
            client.put(project_url + "/launch-entry", json={"entry": "haison_fd2.exe"}).status_code
            == 200
        )
        assert api_data(client.get(url))["bundled_target"] is None
        (project / "configure.cfg").write_bytes(b"[General]\nCompany=ESCUDE\nProduct=Haison_FD2\n")
        operation = {"source": "bundled"}
        preview = api_data(client.post(url + "/preview", json=operation))
        assert preview["target_label"] == "Documents/ESCUDE/Haison_FD2/save"
        with monkeypatch.context() as active:
            active.setattr(
                client.app.state.services.sessions,
                "status",
                lambda: {
                    "state": "running",
                    "project_id": project_id,
                },
            )
            assert api_data(client.get(url))["writable"] is False
            response = client.post(
                url + "/apply",
                json={
                    **operation,
                    "revision": preview["revision"],
                    "request_id": "running",
                },
            )
            assert (
                response.status_code == 409
                and response.json()["error"]["code"] == "saves.stopFirst"
            )
        assert not (wine_user / "Documents/ESCUDE/Haison_FD2/save/game_data.sys").exists()


def test_rejects_unsafe_windows_paths_and_opaque_executables(tmp_path):
    data, games = tmp_path / "data", tmp_path / "games"
    with TestClient(create_app(data, [games], "secret", library_root=games)) as client:
        sign_in(client, "secret")
        project, _, url = register(client, games)
        target = project / "saves"
        target.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (target / "nested").symlink_to(outside)
        target_id = api_data(client.get(url))["targets"][0]["id"]
        for files in (
            {"nested/progress": b"save"},
            {"malware.bin": (project / "haison_cn.exe").read_bytes()},
            {"Launch.CMD": b"other data"},
            {"RESERVE/AUX.sav": b"other data"},
            {"Case/file1": b"a", "case/file2": b"b"},
        ):
            uid = upload(client, url, files)
            operation = {"source": "upload", "target_id": target_id, "upload_id": uid}
            response = client.post(url + "/preview", json=operation)
            assert response.status_code == 409, response.text
            assert response.json()["error"]["code"] == "windowsSaves.unsafeFile"
            assert client.delete(f"{url}/uploads/{uid}").status_code == 200
        assert list(outside.iterdir()) == []


def test_recovery_resumes_after_an_interrupted_restore(tmp_path, monkeypatch):
    data, games = tmp_path / "data", tmp_path / "games"
    with TestClient(create_app(data, [games], "secret", library_root=games)) as client:
        sign_in(client, "secret")
        _, project_id, url = register(client, games)
        saves = profile(data, project_id) / "AppData/Roaming/Example/save"
        saves.mkdir(parents=True)
        slot = saves / "original.dat"
        slot.write_bytes(b"before")
        uid = upload(
            client,
            url,
            {"original.dat": b"after", "sub/new.dat": b"new", "sub/z.dat": b"interrupted"},
        )
        target = next(
            item
            for item in api_data(client.get(url))["targets"]
            if item["label"] == "AppData/Roaming/Example/save"
        )
        source = {"source": "upload", "target_id": target["id"], "upload_id": uid}
        revision = api_data(client.post(url + "/preview", json=source))["revision"]
        services = client.app.state.services
        actual_replace = operations.replace_save

        def interrupt(path, contents, pending, **kwargs):
            if pending.endswith(".recovery"):
                path.with_name(pending).write_bytes(b"partial")
                raise OSError("restart with a pending recovery write")
            if path.name == "z.dat":
                raise OSError("interrupted import")
            return actual_replace(path, contents, pending, **kwargs)

        with monkeypatch.context() as failure:
            failure.setattr(operations, "replace_save", interrupt)
            with pytest.raises(OSError, match="pending recovery write"):
                services.windows_saves.apply(
                    project_id, **source, revision=revision, request_id="crash"
                )
        assert slot.read_bytes() == b"after"
        assert (saves / "sub/new.dat").is_file()
        with services.catalog.db.transaction() as db:
            [(record,)] = db.execute(
                "SELECT record FROM content_operations WHERE kind = ?", (operations.WINDOWS_IMPORT,)
            )
        assert json.loads(record)["state"] == "running"
    with TestClient(create_app(data, [games], "secret", library_root=games)) as client:
        assert slot.read_bytes() == b"before"
        assert not (saves / "sub/new.dat").exists()
        assert not list(saves.rglob("*.recovery"))
        with client.app.state.services.catalog.db.transaction() as db:
            assert db.execute(
                "SELECT state FROM content_operations WHERE kind = ?", (operations.WINDOWS_IMPORT,)
            ).fetchone() == ("recovered",)
