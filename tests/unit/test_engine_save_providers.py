from io import BytesIO

import pytest
from PIL import Image

from vn_stream.engines.contracts import Inspection
from vn_stream.engines.registry import ADAPTERS, capabilities

ONS_SLOT = b"ONS\x02\x08" + b"\0" * 64
KAG_STATE = b"\xff\xfe" + "(const %[])".encode("utf-16le")
KAG_BINARY_STATE = b"KBAD100\0\x80"


def provider(engine_id):
    result = getattr(ADAPTERS[engine_id], "save_provider", None)
    assert result is not None
    return result


def image(format):
    stream = BytesIO()
    Image.new("RGB", (2, 2)).save(stream, format)
    return stream.getvalue()


def test_ons_locations_separate_slots_keep_related_files_and_system_saves(tmp_path):
    engine = provider("ons")
    assert capabilities("ons")["save_file_management"]
    nested = tmp_path / "game" / "progress"
    nested.mkdir(parents=True)
    (tmp_path / "saves").mkdir()
    (tmp_path / "save").symlink_to(nested, target_is_directory=True)
    (tmp_path / "save1.dat").write_bytes(ONS_SLOT)
    (tmp_path / "save1.bmp").write_bytes(image("BMP"))
    (tmp_path / "gloval.sav").write_bytes(b"\0" * 8)
    (tmp_path / "save2.dat").symlink_to(tmp_path / "save1.dat")
    (nested / "save1.dat").write_bytes(ONS_SLOT)

    locations = engine.locations(
        tmp_path, Inspection("ons", "detected", save_directory="game/progress")
    )
    assert [location.directory for location in locations] == [".", "game/progress", "saves"]
    root = {entry.name: entry for entry in engine.entries(locations[0])}
    assert set(root) == {"save1.dat", "gloval.sav"}
    assert root["save1.dat"].members == ("save1.dat", "save1.bmp")
    assert root["save1.dat"].thumbnail == "save1.bmp"
    assert root["save1.dat"].slot == 1
    assert root["gloval.sav"].kind == "system"
    assert engine.entries(locations[1])[0].name == "save1.dat"


def test_ons_upload_keeps_one_slot_and_rejects_unrelated_or_invalid_members(tmp_path):
    engine = provider("ons")
    location = engine.locations(tmp_path, Inspection("ons", "detected"))[0]
    bmp = image("BMP")
    assert engine.validate_upload(location, {"save2.dat": ONS_SLOT, "save2.bmp": bmp}).slot == 2
    assert engine.validate_upload(location, {"kidoku.dat": b"\0" * 8}).kind == "system"
    for files in (
        {"save2.dat": ONS_SLOT, "save3.dat": ONS_SLOT},
        {"save2.dat": ONS_SLOT, "save3.bmp": bmp},
        {"save2.bmp": bmp},
        {"save2.dat": b"not a slot"},
        {"save2.dat": ONS_SLOT, "save2.bmp": b"BM-invalid"},
        {"../save2.dat": ONS_SLOT},
    ):
        with pytest.raises(ValueError):
            engine.validate_upload(location, files)


def test_kag_pairs_independent_system_copies_and_identifies_embedded_thumbnails(tmp_path):
    engine = provider("krkr")
    assert capabilities("krkr")["save_file_management"]
    savedata = tmp_path / "savedata"
    savedata.mkdir()
    entries = {
        "data0.kdt": KAG_STATE,
        "data_0001_01.bmp": image("BMP") + KAG_STATE,
        "data_quick_01.bmp": image("BMP") + KAG_STATE,
        "data_continue.bmp": image("BMP") + KAG_STATE,
        "lc20.bmp": image("BMP") + KAG_STATE,
        "data10.bmp": image("BMP"),
        "datasc.ksd": KAG_STATE,
        "datasc~.ksd": KAG_STATE,
        "datasu.ksd": KAG_STATE,
        "data_random~.ksd": KAG_STATE,
    }
    for name, content in entries.items():
        (savedata / name).write_bytes(content)

    (location,) = engine.locations(tmp_path, Inspection("krkr", "detected"))
    found = {entry.name: entry for entry in engine.entries(location)}
    assert set(found) == {
        "data0.kdt",
        "data_0001_01.bmp",
        "data_quick_01.bmp",
        "data_continue.bmp",
        "lc20.bmp",
        "datasc.ksd",
        "datasu.ksd",
    }
    assert found["data0.kdt"].slot == 0
    assert found["data_0001_01.bmp"].slot is None
    assert found["data_0001_01.bmp"].thumbnail == "data_0001_01.bmp"
    assert found["data_quick_01.bmp"].kind == "quick"
    assert found["data_continue.bmp"].kind == "continue"
    assert found["datasc.ksd"].members == ("datasc.ksd", "datasc~.ksd")
    assert found["datasu.ksd"].members == ("datasu.ksd",)


def test_kag_upload_preserves_embedded_bitmap_and_validates_system_pair(tmp_path):
    engine = provider("krkr")
    savedata = tmp_path / "savedata"
    savedata.mkdir()
    (location,) = engine.locations(tmp_path, Inspection("krkr", "detected"))
    payload = image("BMP") + KAG_STATE
    assert engine.validate_upload(location, {"lc20.bmp": payload}).thumbnail == "lc20.bmp"
    assert engine.validate_upload(location, {"data1.kdt": KAG_BINARY_STATE}).slot == 1
    assert engine.validate_upload(
        location, {"datasu.ksd": KAG_STATE, "datasu~.ksd": KAG_STATE}
    ).members == ("datasu.ksd", "datasu~.ksd")
    for files in (
        {"data00.bmp": image("BMP")},
        {"datasu.ksd": KAG_STATE, "datasc~.ksd": KAG_STATE},
        {"datasc.ksd": KAG_STATE, "datasu.ksd": KAG_STATE},
        {"datasu~.ksd": KAG_STATE},
        {"datasu.ksd": b"MZ"},
    ):
        with pytest.raises(ValueError):
            engine.validate_upload(location, files)


def test_windows_recognizes_artemis_tyrano_and_the_selected_escude_profile(tmp_path):
    engine = provider("windows")
    assert capabilities("windows")["save_view"]
    assert not capabilities("windows").get("save_file_management")
    project = tmp_path / "game"
    profile = tmp_path / "profile"
    (project / "savedata").mkdir(parents=True)
    (project / "savedata" / "save0001.dat").write_bytes(b"ARTEMIS")
    (project / "savedata" / "save0001.png").write_bytes(image("PNG"))
    (project / "savedata" / "saveg.dat").write_bytes(b"global")
    (project / "vn_sf.sav").write_bytes(b"global")
    (project / "vn_tyrano_data.sav").write_bytes(b"slots")
    (project / "unrelated_sf.sav").write_bytes(b"anything")
    (project / "configure.cfg").write_bytes(b"[General]\r\nCompany=ESCUDE\r\nProduct=Haison\r\n")
    for name in ("Haison_cn", "Haison_FD2"):
        folder = profile / "Documents" / "ESCUDE" / name / "save"
        folder.mkdir(parents=True)
        (folder / "game_data.sys").write_bytes(b"system")
        (folder / "save_007.dat").write_bytes(b"numbered save")
    inspection = Inspection("windows", "detected", "haison_cn.exe")

    locations = engine.locations(project, inspection, profile=profile)
    found = {
        (entry.location.directory, entry.name): entry
        for loc in locations
        for entry in engine.entries(loc)
    }
    assert set(found) == {
        (".", "vn_tyrano_data.sav"),
        ("savedata", "save0001.dat"),
        ("savedata", "saveg.dat"),
        ("Documents/ESCUDE/Haison_cn/save", "game_data.sys"),
        ("Documents/ESCUDE/Haison_cn/save", "save_007.dat"),
    }
    assert found[".", "vn_tyrano_data.sav"].members == ("vn_tyrano_data.sav", "vn_sf.sav")
    assert found["savedata", "save0001.dat"].thumbnail == "save0001.png"
    assert found["Documents/ESCUDE/Haison_cn/save", "game_data.sys"].location.scope == "wine"
    assert found["Documents/ESCUDE/Haison_cn/save", "save_007.dat"].slot == 7
