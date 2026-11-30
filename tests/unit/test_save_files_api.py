"""Read, transfer and recover opaque save files through the project API."""

import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from tests.auth_helpers import TestClient, api_data, sign_in
from tests.unit.test_windows_saves import profile, register, upload
from vn_stream.api.app import create_app


def image(format):
    output = io.BytesIO()
    Image.new("RGB", (32, 24), "blue").save(output, format=format)
    return output.getvalue()


def add_native(client, games, engine):
    folder = {"ons": "onscripter", "krkr": "kirikiri"}[engine]
    game = games / folder / engine
    saved = game / ("saves" if engine == "ons" else "savedata")
    saved.mkdir(parents=True)
    if engine == "ons":
        (game / "0.txt").write_text('*define\nsavedir "saves"\ngame\n*start\nend\n')
    else:
        (game / "startup.tjs").write_text("// Local save test")
    result = api_data(client.post("/api/v2/projects/refresh"))
    project = next(item for item in result if item["engine_id"] == engine)
    url = f"/api/v2/projects/{project['project_id']}/save-files"
    return game, saved, url


def state(client, url):
    response = client.get(url)
    assert response.status_code == 200, response.text
    return api_data(response)


def test_ons_group_can_be_downloaded_deleted_and_uploaded_with_its_thumbnail(tmp_path, monkeypatch):
    games = tmp_path / "games"
    with TestClient(create_app(tmp_path / "data", [games], "secret", library_root=games)) as client:
        sign_in(client, "secret")
        game, saved, url = add_native(client, games, "ons")
        main, thumb = b"ONS\x02\x08fixture", image("BMP")
        (saved / "save1.dat").write_bytes(main)
        (saved / "save1.bmp").write_bytes(thumb)
        (game / "save1.dat").write_bytes(main + b"other")
        listing = state(client, url)
        assert {row["path"] for row in listing["entries"]} == {"save1.dat", "saves/save1.dat"}
        entry = next(row for row in listing["entries"] if row["has_thumbnail"])
        assert entry["slot"] == 1 and entry["scope"] == "project"
        item = f"{url}/{entry['id']}"
        assert client.get(item + "/thumbnail").content.startswith(b"\x89PNG\r\n\x1a\n")
        download = client.get(item + "/download")
        assert download.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(download.content)) as bundle:
            assert bundle.read("save1.dat") == main
            assert bundle.read("save1.bmp") == thumb
        preview = api_data(client.get(item + "/delete-preview"))
        assert {f["action"] for f in preview["files"]} == {"remove"}
        assert len(preview["files"]) == 2
        request = {"revision": preview["revision"], "request_id": "delete"}
        with monkeypatch.context() as active:
            active.setattr(
                client.app.state.services.sessions,
                "status",
                lambda: {"state": "running", "project_id": url.split("/")[-2]},
            )
            assert not state(client, url)["writable"]
            assert client.get(item + "/download").status_code == 200
            assert (
                client.request("DELETE", item, json=request).json()["error"]["code"]
                == "saves.stopFirst"
            )
        deleted = api_data(client.request("DELETE", item, json=request))
        assert deleted["backup_id"]
        assert api_data(client.request("DELETE", item, json=request)) == deleted
        assert not (saved / "save1.dat").exists() and not (saved / "save1.bmp").exists()
        assert (game / "save1.dat").read_bytes() == main + b"other"
        backup = client.get(f"{url}/backups/{deleted['backup_id']}")
        with zipfile.ZipFile(io.BytesIO(backup.content)) as bundle:
            assert bundle.read("save1.dat") == main and bundle.read("save1.bmp") == thumb
        target = next(t["id"] for t in listing["targets"] if t["label"] == "saves")
        source = {
            "target_id": target,
            "upload_id": upload(client, url, {"slot.zip": download.content}),
        }
        preview = api_data(client.post(url + "/upload-preview", json=source))
        assert {f["action"] for f in preview["files"]} == {"add"}
        request = {**source, "revision": preview["revision"], "request_id": "upload"}
        assert api_data(client.post(url + "/upload", json=request)) == {"backup_id": None}
        assert api_data(client.post(url + "/upload", json=request)) == {"backup_id": None}
        assert (saved / "save1.dat").read_bytes() == main and (
            saved / "save1.bmp"
        ).read_bytes() == thumb


def test_replacing_without_a_thumbnail_previews_removal_and_detects_revision_races(tmp_path):
    games = tmp_path / "games"
    with TestClient(create_app(tmp_path / "data", [games], "secret", library_root=games)) as client:
        sign_in(client, "secret")
        _, saved, url = add_native(client, games, "ons")
        (saved / "save1.dat").write_bytes(b"ONS\x02\x08old")
        (saved / "save1.bmp").write_bytes(image("BMP"))
        listing = state(client, url)
        source = {
            "target_id": next(t["id"] for t in listing["targets"] if t["label"] == "saves"),
            "upload_id": upload(client, url, {"save1.dat": b"ONS\x02\x08new"}),
        }
        preview = api_data(client.post(url + "/upload-preview", json=source))
        assert {Path(f["path"]).name: f["action"] for f in preview["files"]} == {
            "save1.dat": "replace",
            "save1.bmp": "remove",
        }
        (saved / "save1.dat").write_bytes(b"ONS\x02\x08changed")
        request = {**source, "revision": preview["revision"], "request_id": "replace"}
        assert client.post(url + "/upload", json=request).status_code == 409
        assert (saved / "save1.dat").read_bytes() == b"ONS\x02\x08changed"
        assert (saved / "save1.bmp").exists()
        request["revision"] = api_data(client.post(url + "/upload-preview", json=source))[
            "revision"
        ]
        result = api_data(client.post(url + "/upload", json=request))
        assert (saved / "save1.dat").read_bytes() == b"ONS\x02\x08new"
        assert not (saved / "save1.bmp").exists()
        backup = client.get(f"{url}/backups/{result['backup_id']}")
        with zipfile.ZipFile(io.BytesIO(backup.content)) as bundle:
            assert bundle.read("save1.dat") == b"ONS\x02\x08changed"
            assert bundle.read("save1.bmp") == image("BMP")


def test_krkr_embedded_bmp_and_system_copy_use_independent_entries(tmp_path):
    games = tmp_path / "games"
    with TestClient(create_app(tmp_path / "data", [games], "secret", library_root=games)) as client:
        sign_in(client, "secret")
        _, saved, url = add_native(client, games, "krkr")
        payload = b"\xff\xfe" + "(const %[])".encode("utf-16-le")
        original = image("BMP") + payload
        (saved / "data0.bmp").write_bytes(original)
        (saved / "datasu.ksd").write_bytes(payload)
        (saved / "datasu~.ksd").write_bytes(payload)
        (saved / "datasc.ksd").write_bytes(payload)
        listing = state(client, url)
        by_name = {item["name"]: item for item in listing["entries"]}
        assert set(by_name) == {"data0.bmp", "datasc.ksd", "datasu.ksd"}
        slot = f"{url}/{by_name['data0.bmp']['id']}"
        assert client.get(slot + "/download").content == original
        assert client.get(slot + "/thumbnail").content.startswith(b"\x89PNG\r\n\x1a\n")
        item = f"{url}/{by_name['datasu.ksd']['id']}"
        preview = api_data(client.get(item + "/delete-preview"))
        assert preview["system"] and len(preview["files"]) == 2
        response = client.request(
            "DELETE", item, json={"revision": preview["revision"], "request_id": "system"}
        )
        assert api_data(response)["backup_id"]
        assert not (saved / "datasu.ksd").exists() and not (saved / "datasu~.ksd").exists()
        assert (saved / "datasc.ksd").read_bytes() == payload


def test_embedded_thumbnail_is_available_when_the_save_payload_is_large(tmp_path):
    games = tmp_path / "games"
    with TestClient(create_app(tmp_path / "data", [games], "secret", library_root=games)) as client:
        sign_in(client, "secret")
        _, saved, url = add_native(client, games, "krkr")
        with (saved / "data0.bmp").open("wb") as file:
            file.write(image("BMP") + b"\xff\xfe" + "(const %[])".encode("utf-16-le"))
            file.truncate(17 * 1024**2)
        row = state(client, url)["entries"][0]
        assert row["has_thumbnail"]
        assert client.get(f"{url}/{row['id']}/thumbnail").content.startswith(b"\x89PNG")


def test_save_zip_framing_does_not_count_against_the_raw_save_limit(tmp_path, monkeypatch):
    limit = 4096
    monkeypatch.setenv("VN_STREAM_UPLOAD_MAX_BYTES", str(limit))
    games = tmp_path / "games"
    with TestClient(create_app(tmp_path / "data", [games], "secret", library_root=games)) as client:
        sign_in(client, "secret")
        _, saved, url = add_native(client, games, "ons")
        thumb = image("BMP")
        main = b"ONS\x02\x08".ljust(limit - len(thumb), b"\x00")
        (saved / "save1.dat").write_bytes(main)
        (saved / "save1.bmp").write_bytes(thumb)
        listing = state(client, url)
        item = url + "/" + listing["entries"][0]["id"]
        archive = client.get(item + "/download").content
        assert len(archive) > limit
        target = next(t["id"] for t in listing["targets"] if t["label"] == "saves")
        source = {"target_id": target, "upload_id": upload(client, url, {"slot.zip": archive})}
        assert client.post(url + "/upload-preview", json=source).status_code == 200


@pytest.mark.parametrize("unsafe", ["../../save1.dat", "save1.dat/extra", "other.dat"])
def test_single_slot_zip_rejects_unrelated_or_escaping_members(tmp_path, unsafe):
    games = tmp_path / "games"
    with TestClient(create_app(tmp_path / "data", [games], "secret", library_root=games)) as client:
        sign_in(client, "secret")
        _, saved, url = add_native(client, games, "ons")
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("save1.dat", b"ONS\x02\x08data")
            bundle.writestr(unsafe, b"ONS\x02\x08data")
        target = next(t["id"] for t in state(client, url)["targets"] if t["label"] == "saves")
        stage = upload(client, url, {"transfer.zip": archive.getvalue()})
        assert (
            client.post(
                url + "/upload-preview", json={"target_id": target, "upload_id": stage}
            ).status_code
            == 409
        )
        assert list(saved.iterdir()) == []


def test_windows_can_only_view_its_current_saves_without_the_bundled_source(tmp_path):
    data, games = tmp_path / "data", tmp_path / "games"
    with TestClient(create_app(data, [games], "secret", library_root=games)) as client:
        sign_in(client, "secret")
        game, project_id, endpoint = register(client, games)
        saved = game / "savedata"
        saved.mkdir()
        (saved / "save0001.dat").write_bytes(b"opaque")
        (saved / "save0001.png").write_bytes(image("PNG"))
        (saved / "save_015.dat").write_bytes(b"same name outside the ESCUDE directory")
        escude = profile(data, project_id) / "Documents/ESCUDE/Haison_cn/save"
        escude.mkdir(parents=True)
        target = next(
            item["id"]
            for item in state(client, endpoint)["targets"]
            if item["label"] == "Documents/ESCUDE/Haison_cn/save"
        )
        files = {
            "game_data.sys": b"progress",
            "save_001.dat": b"first personal save",
            "SAVE_014.DAT": b"last personal save",
        }
        source = {
            "source": "upload",
            "target_id": target,
            "upload_id": upload(client, endpoint, files),
        }
        preview = api_data(client.post(endpoint + "/preview", json=source))
        applied = api_data(
            client.post(
                endpoint + "/apply",
                json={**source, "revision": preview["revision"], "request_id": "escude-slots"},
            )
        )
        assert applied["imported"] == 3
        url = endpoint.removesuffix("/windows-saves") + "/save-files"
        listing = state(client, url)
        assert not listing["writable"] and listing["targets"] == []
        assert {item["path"]: (item["kind"], item["slot"]) for item in listing["entries"]} == {
            "savedata/save0001.dat": ("slot", 1),
            "Documents/ESCUDE/Haison_cn/save/game_data.sys": ("system", None),
            "Documents/ESCUDE/Haison_cn/save/save_001.dat": ("slot", 1),
            "Documents/ESCUDE/Haison_cn/save/SAVE_014.DAT": ("slot", 14),
        }
        assert {name: (escude / name).read_bytes() for name in files} == files
        entry = next(item for item in listing["entries"] if item["name"] == "save0001.dat")
        assert client.get(f"{url}/{entry['id']}/thumbnail").status_code == 200
        assert client.get(f"{url}/{entry['id']}/download").status_code == 409
        assert client.get(f"{url}/{entry['id']}/delete-preview").status_code == 409
