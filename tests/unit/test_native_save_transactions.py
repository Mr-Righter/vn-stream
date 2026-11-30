"""Exercise a native file group without loading or changing a real game."""

import json

import pytest

from vn_stream.projects.catalog import ProjectCatalog
from vn_stream.saves import operations
from vn_stream.saves.scoped_files import snapshot


class Idle:
    def status(self):
        return {"state": "stopped", "project_id": None}


@pytest.fixture
def game(tmp_path):
    games = tmp_path / "games"
    root = games / "fixture"
    root.mkdir(parents=True)
    (root / "0.txt").write_text("*define\ngame\n*start\nend\n")
    library = ProjectCatalog(tmp_path / "data", [games])
    pid = library.register(root, "Fixture", engine_id="ons").project_id
    return operations.Saves(library, Idle()), pid, root


def originals(data):
    return {path: snapshot(path, 1024, optional=True) for path in data}


def commit(saves, pid, target, data, original=None):
    with saves.library.lock:
        saves.require_writable(pid)
        return saves.commit_native(
            pid,
            "slot",
            target,
            data,
            originals(data) if original is None else original,
            request_id="request",
            receipt="receipt",
        )


def journal(saves):
    with saves.library.db.transaction() as db:
        kind, state, record = db.execute(
            "SELECT kind,state,record FROM content_operations"
        ).fetchone()
    return kind, state, json.loads(record)


def test_native_root_replace_and_delete_preserve_original_group(game):
    saves, pid, root = game
    slot, thumb = root / "save1.dat", root / "save1.bmp"
    slot.write_bytes(b"original")
    thumb.write_bytes(b"screenshot")

    record = commit(saves, pid, root, {slot: b"new", thumb: None})

    assert slot.read_bytes() == b"new"
    assert not thumb.exists()
    assert (operations.NATIVE_SAVE_OPERATION, "completed", record) == journal(saves)
    assert record["scope"] == {"root": "project", "directory": "."}
    backup = saves.root / pid / record["id"]
    assert {
        entry["relative"]: (backup / entry["backup"]).read_bytes() for entry in record["entries"]
    } == {"save1.dat": b"original", "save1.bmp": b"screenshot"}
    assert saves.backups(pid, "slot") == []
    with pytest.raises(KeyError):
        saves.backup_file(pid, "slot", record["id"])


def test_native_commit_rechecks_the_original_snapshot(game):
    saves, pid, root = game
    slot = root / "save1.dat"
    slot.write_bytes(b"original")
    data = {slot: b"replacement"}
    original = originals(data)
    slot.write_bytes(b"externally changed")

    with pytest.raises(ValueError) as error:
        commit(saves, pid, root, data, original)

    assert error.value.args[0].code == "saves.changed"
    assert slot.read_bytes() == b"externally changed"
    assert not list((saves.root / pid).iterdir())


def test_native_recovery_restores_deleted_member_and_removes_added_member(game, monkeypatch):
    saves, pid, root = game
    target = root / "progress"
    target.mkdir()
    slot, thumb, extra = target / "save1.dat", target / "save1.bmp", target / "extra.dat"
    slot.write_bytes(b"original slot")
    thumb.write_bytes(b"original screenshot")
    expected = originals({slot: b"new", thumb: None})
    replace = operations.replace_save

    def interrupt(path, data, pending, **kwargs):
        if path == slot:
            slot.with_name(pending).write_bytes(b"incomplete write")
            raise SystemExit("worker stopped")
        return replace(path, data, pending, **kwargs)

    with monkeypatch.context() as failure:
        failure.setattr(operations, "replace_save", interrupt)
        with pytest.raises(SystemExit, match="worker stopped"):
            commit(saves, pid, target, {thumb: None, extra: b"added", slot: b"new"})

    assert not thumb.exists()
    assert extra.read_bytes() == b"added"
    assert journal(saves)[1] == "running"

    operations.Saves(saves.library, Idle())

    assert slot.read_bytes() == expected[slot][0]
    assert thumb.read_bytes() == expected[thumb][0]
    assert thumb.stat().st_mtime_ns == expected[thumb][1].st_mtime_ns
    assert not extra.exists()
    assert not list(target.glob(".vn-stream-*"))
    assert journal(saves)[1] == "recovered"


def test_native_mutation_cannot_follow_a_redirected_target(game, tmp_path):
    saves, pid, root = game
    external = tmp_path / "outside"
    external.mkdir()
    source = external / "save1.dat"
    source.write_bytes(b"outside")
    target = root / "save"
    target.symlink_to(external, target_is_directory=True)
    slot = target / source.name

    with pytest.raises(ValueError):
        commit(saves, pid, target, {slot: b"changed"}, {slot: None})

    assert source.read_bytes() == b"outside"
