# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Profiles between OpenDeck and the Elgato app (streamdeck/profiles.py), on made-up folders."""

from __future__ import annotations

import base64
import fnmatch
import json
import uuid
import zipfile
from pathlib import Path
from typing import Any

import pytest

from blueberry.streamdeck import profiles as pr

DECK = "sd-A"
PLUGIN = "jaipasdblazz.banana-deck"
PNG = b"\x89PNG user icon"


def _config(tmp_path: Path) -> Path:
    """OpenDeck folder with the plugin installed."""
    config = tmp_path / "opendeck"
    plugin = config / "plugins" / f"{PLUGIN}.sdPlugin"
    plugin.mkdir(parents=True)
    (config / "profiles" / DECK).mkdir(parents=True)
    actions = [
        {
            "UUID": f"{PLUGIN}.{kind}", "Name": kind.title(), "Icon": f"imgs/{kind}",
            "PropertyInspectorPath": f"pi/{kind}.html", "Controllers": [controller],
            "States": [{"Image": f"imgs/{kind}", "TitleAlignment": "bottom"}],
        }
        for kind, controller in (("mode", "Keypad"), ("shortcut", "Keypad"), ("dial", "Encoder"))
    ]
    manifest = {"Name": "BananaDeck", "Version": "0.1.0.0", "Actions": actions}
    (plugin / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return config


def _key(context: str, kind: str = "mode", plugin: str = PLUGIN, **state: Any) -> dict[str, Any]:
    look = {"show": True, "alignment": "bottom", "colour": "#FFFFFF", "image": "0.svg", **state}
    return {
        "action": {
            "uuid": f"{plugin}.{kind}", "name": kind.title(), "plugin": f"{plugin}.sdPlugin"
        },
        "context": context, "current_state": 0, "settings": {"of": context}, "states": [look],
        "children": None,
    }


def _page(config: Path, name: str, keys: dict[int, Any], size: int = 32, dials: int = 0) -> None:
    slots = [keys.get(i) for i in range(size)]
    sliders = [_key(f"Encoder.{i}.0", "dial") for i in range(dials)]
    path = config / "profiles" / DECK / f"{name}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"keys": slots, "sliders": sliders, "infobars": []}))


def _load(config: Path, name: str) -> Any:
    return json.loads((config / "profiles" / DECK / f"{name}.json").read_text(encoding="utf-8"))


def _elgato(path: Path, actions: dict[str, Any], model: str = "20GAT9901") -> Path:
    """Export of the Elgato app: an empty default page and one page."""
    root, default, page = "Profiles/P.sdProfile", str(uuid.uuid4()), str(uuid.uuid4())
    manifest = {
        "Name": "Mine", "Device": {"Model": model}, "Pages": {"Default": default, "Pages": [page]}
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{root}/manifest.json", json.dumps(manifest))
        for page_id, content in ((default, None), (page, actions)):
            controllers = [{"Type": "Keypad", "Actions": content}]
            archive.writestr(
                f"{root}/Profiles/{page_id.upper()}/manifest.json",
                json.dumps({"Name": "First", "Controllers": controllers}),
            )
    return path


def test_round_trip_keeps_keys_icons_titles_and_page_numbers(tmp_path: Path) -> None:
    config = _config(tmp_path)
    user = _key("Keypad.9.0", image_override="0-user.png", text_override="Mine", colour="#FF0000")
    _page(config, "Blender/0 Object", {9: user})
    _page(config, "Blender/10 GP Vertex", {31: _key("Keypad.31.0")})
    _page(config, "Blender/2 Sculpt", {0: _key("Keypad.0.0")})
    icon = config / "images" / DECK / "Blender/0 Object/Keypad.9.0/0-user.png"
    icon.parent.mkdir(parents=True)
    icon.write_bytes(PNG)

    exported = pr.read_opendeck(config, DECK, "Blender/", "XL")
    assert [p.name for p in exported.pages[:3]] == ["Object", "", "Sculpt"]
    assert len(exported.pages) == 11, "page 10 stays the 10th: the missing ones are empty"
    file = tmp_path / "Blender.streamDeckProfile"
    pr.write_elgato(exported, file)
    with zipfile.ZipFile(file) as archive:
        package = json.loads(archive.read("package.json"))
        assert package["DeviceModel"] == "20GAT9901"
        assert package["RequiredPlugins"] == [PLUGIN]
        actions = [
            json.loads(archive.read(n))["Controllers"][0]["Actions"] or {}
            for n in archive.namelist()
            if n.count("/") == 4 and n.endswith("manifest.json")
        ]
    assert {at for page in actions for at in page} == {"1,1", "7,3", "0,0"}, "column,row"

    done = pr.install_opendeck(pr.read_elgato(file), config, DECK, "XL")
    assert (done.name, done.pages, done.keys) == ("Blender 2", 3, 3), "the first one is kept"
    assert _load(config, "Blender 2/10 GP Vertex")["keys"][31]["settings"] == {"of": "Keypad.31.0"}
    key = _load(config, "Blender 2/0 Object")["keys"][9]
    assert key["context"] == "Keypad.9.0"
    assert key["action"]["icon"] == f"plugins/{PLUGIN}.sdPlugin/imgs/mode.png"
    state = key["states"][0]
    assert (state["text_override"], state["colour"]) == ("Mine", "#ff0000")
    assert state["image_override"] == "0-user.png"
    copied = config / "images" / DECK / "Blender 2/0 Object/Keypad.9.0/0-user.png"
    assert copied.read_bytes() == PNG


@pytest.mark.parametrize("old", pr.OLD_PLUGIN_UUIDS)
def test_keys_from_before_the_plugin_was_renamed(tmp_path: Path, old: str) -> None:
    config = _config(tmp_path)
    key = {"UUID": f"{old}.mode", "Name": "Mode", "Plugin": {"UUID": old}, "Settings": {"a": 1}}
    file = _elgato(tmp_path / "old.streamDeckProfile", {"2,1": key})
    assert pr.install_opendeck(pr.read_elgato(file), config, DECK, "XL").keys == 1
    assert pr._renamed("com.other.plugin") == "com.other.plugin"

    _page(config, "Blender/0 Object", {9: _key("Keypad.9.0", plugin=old)})
    exported = tmp_path / "new.streamDeckProfile"
    pr.write_elgato(pr.read_opendeck(config, DECK, "Blender/", "XL"), exported)
    with zipfile.ZipFile(exported) as archive:
        assert json.loads(archive.read("package.json"))["RequiredPlugins"] == [PLUGIN]


def test_the_profile_on_the_deck_comes_first(tmp_path: Path) -> None:
    config = _config(tmp_path)
    _page(config, "Audio", {})
    _page(config, "Blender/0 Object", {})
    selected = config / "profiles" / f"{DECK}.json"
    selected.write_text(json.dumps({"selected_profile": "Blender/0 Object"}))
    assert list(pr.opendeck_profiles(config, DECK)) == ["Blender/", "Audio"]


def test_dials_and_keys_without_equivalent(tmp_path: Path) -> None:
    config = _config(tmp_path)
    only_opendeck = _key("Keypad.1.0", "runcommand", "com.amansprojects.starterpack")
    other = _key("Keypad.2.0", "play", "com.example.music")
    _page(config, "Deck", {0: _key("Keypad.0.0"), 1: only_opendeck, 2: other}, size=8, dials=4)
    exported = pr.read_opendeck(config, DECK, "Deck", "Plus")
    assert len(exported.pages[0].dials) == 4
    assert pr.describe_skipped(exported.skipped) == [
        "1 key left out: “Runcommand” only exists in OpenDeck"
    ]
    file = tmp_path / "Deck.streamDeckProfile"
    pr.write_elgato(exported, file)
    profile = pr.read_elgato(file)
    done = pr.install_opendeck(profile, config, DECK, "Plus", "Copy")
    assert _load(config, "Copy/0")["sliders"][3]["context"] == "Encoder.3.0"
    assert list(done.skipped) == ["plugin not installed in OpenDeck (com.example.music)"]
    mini = pr.install_opendeck(profile, config, DECK, "Mini", "Small")
    assert mini.skipped["no such place on a Stream Deck Mini"] == 4


def test_chosen_pages_go_into_the_existing_profile(tmp_path: Path) -> None:
    config = _config(tmp_path)
    for number in range(3):
        _page(config, f"Blender/{number} Mine", {0: _key("Keypad.0.0")})
    old_icon = config / "images" / DECK / "Blender/1 Mine/Keypad.0.0/0-user.png"
    old_icon.parent.mkdir(parents=True)
    old_icon.write_bytes(PNG)
    new = pr.Key(f"{PLUGIN}.mode", {"new": True})
    profile = pr.Profile("Blender", "XL", [pr.Page(n, {(0, 0): new}) for n in ("A", "B", "C", "D")])

    done = pr.install_opendeck(profile, config, DECK, "XL", "", {1, 3}, into_existing=True)
    assert (done.name, done.pages) == ("Blender", 2)
    folder = config / "profiles" / DECK / "Blender"
    found = {f.stem: _load(config, f"Blender/{f.stem}")["keys"][0] for f in folder.iterdir()}
    assert {n for n, k in found.items() if k["settings"] == {"new": True}} == {"1 Mine", "3 D"}
    assert set(found) == {"0 Mine", "1 Mine", "2 Mine", "3 D"}, "the other pages stay"
    assert done.replaced is not None
    assert (done.replaced / "profiles" / DECK / "Blender" / "1 Mine.json").is_file()
    assert (done.replaced / old_icon.relative_to(config)).is_file()
    assert not old_icon.exists(), "the new page does not get the icons of the old one"

    alone = pr.install_opendeck(profile, config, DECK, "XL", "Few", {2})
    assert [f.name for f in (config / "profiles" / DECK / "Few").iterdir()] == ["2 C.json"]
    assert alone.replaced is None
    with pytest.raises(pr.ProfileError, match="No page chosen"):
        pr.install_opendeck(profile, config, DECK, "XL", "None", set())


def test_nothing_is_written_when_no_key_can_be_used(tmp_path: Path) -> None:
    config = _config(tmp_path)
    _page(config, "Mine/0 Old", {})
    file = _elgato(tmp_path / "a.streamDeckProfile", {"0,0": {"UUID": "com.elgato.x", "Name": "X"}})
    with pytest.raises(pr.ProfileError, match="“X” only exists in the Elgato app"):
        pr.install_opendeck(pr.read_elgato(file), config, DECK, "XL", into_existing=True)
    assert (config / "profiles" / DECK / "Mine" / "0 Old.json").is_file()
    assert not list(config.glob(".bcb-*"))


@pytest.mark.parametrize(
    ("hotkey", "expected"),
    [
        ({"KeyCtrl": True, "KeyShift": True, "QTKeyCode": 90}, {"key": "Z", "ctrl": True}),
        ({"KeyModifiers": 16384, "QTKeyCode": 55}, {"key": "NUMPAD_7", "ctrl": False}),
        ({"KeyModifiers": 2, "QTKeyCode": 0x01000030}, {"key": "F1", "ctrl": True}),
        ({"KeyShift": True, "QTKeyCode": 33554431}, {"key": "LEFT_SHIFT", "hold": True}),
    ],
)
def test_hotkeys_become_shortcuts(
    tmp_path: Path, hotkey: dict[str, Any], expected: dict[str, Any]
) -> None:
    config = _config(tmp_path)
    action = {
        "UUID": "com.elgato.streamdeck.system.hotkey", "Settings": {"Hotkeys": [hotkey]},
        "States": [{"Title": "Go"}],
    }
    file = _elgato(tmp_path / "a.streamDeckProfile", {"0,0": action})
    pr.install_opendeck(pr.read_elgato(file), config, DECK, "XL")
    key = _load(config, "Mine/0 First")["keys"][0]
    assert key["action"]["uuid"] == f"{PLUGIN}.shortcut"
    assert key["settings"].items() >= {**expected, "label": "Go"}.items()


def test_live_profile_of_the_elgato_app(tmp_path: Path) -> None:
    """Stream Deck 6 names the page folders in base 32."""
    app, page = tmp_path / "StreamDeck", uuid.uuid4()
    packed = base64.b32hexencode(page.bytes).decode().rstrip("=")
    root = app / "ProfilesV2" / "P.sdProfile"
    folder = root / "Profiles" / (packed.replace("V", "W").replace("U", "V") + "Z")
    (folder / "Images").mkdir(parents=True)
    (folder / "Images" / "A.png").write_bytes(PNG)
    manifest = {"Name": "Blender Plus", "Device": {"Model": "20GBD9901"},
                "Pages": {"Default": str(page), "Pages": [str(page)]}}
    (root / "manifest.json").write_text(json.dumps(manifest))
    action = {"UUID": f"{PLUGIN}.mode", "States": [{"Image": "Images/A.png"}]}
    content = {"Controllers": [{"Type": "Keypad", "Actions": {"3,1": action}}]}
    (folder / "manifest.json").write_text(json.dumps(content))

    assert pr.elgato_profiles(app) == {"ProfilesV2/P.sdProfile": ("Blender Plus", "Plus")}
    file = tmp_path / "b.streamDeckProfile"
    pr.export_elgato(app, "ProfilesV2/P.sdProfile", file)
    profile = pr.read_elgato(file)
    assert (profile.name, profile.model) == ("Blender", "Plus"), "the name the plugin follows"
    assert profile.pages[0].keys[3, 1].looks[0].image == ("png", PNG)


def test_hostile_files_are_refused_or_confined(tmp_path: Path) -> None:
    config = _config(tmp_path)
    (tmp_path / "bad.streamDeckProfile").write_bytes(b"not a zip")
    with pytest.raises(pr.ProfileError):
        pr.read_elgato(tmp_path / "bad.streamDeckProfile")
    action = {"UUID": f"{PLUGIN}.mode", "States": [{"Image": "../../../package.json"}]}
    profile = pr.read_elgato(_elgato(tmp_path / "a.streamDeckProfile", {"0,0": action}))
    assert profile.pages[0].keys[0, 0].looks[0].image is None
    profile.pages[0].name = "../../../out"
    done = pr.install_opendeck(profile, config, DECK, "XL", "../../escape")
    assert "/" not in done.name
    assert (config / "profiles" / DECK / done.name).is_dir()
    assert not list(tmp_path.glob("*escape*")) and not list(tmp_path.glob("*out*"))


def test_filter_glob_survives_blender_truncation():
    # Blender copies each pattern into a 16 byte buffer before matching it.
    assert len(pr.FILTER_GLOB) <= 15
    assert fnmatch.fnmatch(f"Blender{pr.EXTENSION}".lower(), pr.FILTER_GLOB.lower())


def _opendeck_page(keys: int, sliders: int = 0, **first: Any) -> dict[str, Any]:
    key = {
        "action": {"uuid": "jaipasdblazz.banana-deck.shortcut", "name": "Shortcut",
                   "plugin": "jaipasdblazz.banana-deck.sdPlugin"},
        "context": "Keypad.0.0",
        "current_state": 0,
        "settings": {"key": "A"},
        "states": [{"text_override": "Hi", "show": True, **first}],
    }
    return {"infobars": [], "keys": [key, *[None] * (keys - 1)], "sliders": [None] * sliders}


def _zip(target: Path, files: dict[str, Any]) -> Path:
    with zipfile.ZipFile(target, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content if isinstance(content, bytes) else json.dumps(content))
    return target


def test_opendeck_archive_of_one_page_keeps_its_number(tmp_path):
    pages = {"Timeline/22 Timeline.json": _opendeck_page(32)}
    file = _zip(tmp_path / "timeline-opendeck.zip", pages)
    assert pr.holds_opendeck_pages(file)
    profile = pr.read_opendeck_archive(file)
    assert (profile.name, profile.model, profile.numbers) == ("Timeline", "XL", [22])
    key = profile.pages[22].keys[0, 0]
    assert (key.uuid, key.settings, key.looks[0].title) == (
        "jaipasdblazz.banana-deck.shortcut", {"key": "A"}, "Hi")
    # The same pages go through the Elgato format, for the Stream Deck app.
    again = pr.read_elgato(_written(profile, tmp_path / "copy.streamDeckProfile"))
    assert again.numbers == [22] and again.pages[22].keys[0, 0].settings == {"key": "A"}


def _written(profile: Any, target: Path) -> Path:
    pr.write_elgato(profile, target)
    return target


def test_opendeck_archive_of_a_whole_profile(tmp_path):
    pages = {f"Mine/{n} Page {n}.json": _opendeck_page(8, 4) for n in range(3)}
    profile = pr.read_opendeck_archive(_zip(tmp_path / "mine.zip", pages))
    assert (profile.name, profile.model, profile.numbers) == ("Mine", "Plus", [0, 1, 2])
    # Pages zipped without their folder: the profile takes the name of the zip.
    file = _zip(tmp_path / "bare-opendeck.zip", {"0 A.json": _opendeck_page(15)})
    bare = pr.read_opendeck_archive(file)
    assert (bare.name, bare.model) == ("bare", "Standard")


def test_opendeck_archive_reads_nothing_outside_itself(tmp_path):
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"secret")
    inside = "data:image/png;base64," + base64.b64encode(b"icon").decode()
    file = _zip(tmp_path / "a.zip", {
        "P/0 A.json": _opendeck_page(6, image_override=str(secret)),
        "P/1 B.json": _opendeck_page(6, image_override=inside),
    })
    profile = pr.read_opendeck_archive(file, tmp_path)
    assert profile.pages[0].keys[0, 0].looks[0].image is None
    assert profile.pages[1].keys[0, 0].looks[0].image == ("png", b"icon")


def test_opendeck_archive_refuses_what_is_not_one(tmp_path):
    assert not pr.holds_opendeck_pages(_elgato(tmp_path / "a.streamDeckProfile", {}))
    assert not pr.holds_opendeck_pages(_zip(tmp_path / "pack.zip", {"icons/a.svg": b"<svg/>"}))
    with pytest.raises(pr.ProfileError):
        pr.read_opendeck_archive(_zip(tmp_path / "other.zip", {"package.json": {"name": "x"}}))
    with pytest.raises(pr.ProfileError):
        pr.read_opendeck_archive(_zip(tmp_path / "odd.zip", {"P/0.json": _opendeck_page(7)}))
    with pytest.raises(pr.ProfileError):
        pr.read_opendeck_archive(_zip(tmp_path / "two.zip", {
            "A/0.json": _opendeck_page(6), "B/0.json": _opendeck_page(6)}))


def test_opendeck_export_goes_to_another_opendeck(tmp_path: Path) -> None:
    config = _config(tmp_path)
    own = "com.amansprojects.starterpack"
    starter = config / "plugins" / f"{own}.sdPlugin"
    starter.mkdir()
    action = {"UUID": f"{own}.run", "Name": "Run", "Icon": "run", "States": [{"Image": "run"}]}
    (starter / "manifest.json").write_text(json.dumps({"Name": "Starter", "Actions": [action]}))
    _page(config, "Blender/0 Object", {0: _key("Keypad.0.0", image_override="0-user.png")})
    _page(config, "Blender/3 Sculpt", {5: _key("Keypad.5.0", "run", own)})
    icon = config / "images" / DECK / "Blender" / "0 Object" / "Keypad.0.0" / "0-user.png"
    icon.parent.mkdir(parents=True)
    icon.write_bytes(PNG)

    file = tmp_path / "Blender-opendeck.zip"
    assert pr.export_opendeck(config, DECK, "Blender/", file) == (2, 2)
    with zipfile.ZipFile(file) as archive:
        assert sorted(archive.namelist()) == ["Blender/0 Object.json", "Blender/3 Sculpt.json"]
    assert pr.holds_opendeck_pages(file)
    # For the Elgato app the key of OpenDeck's own plugin is left out; for OpenDeck it stays.
    assert not pr.read_opendeck_archive(file).pages[3].keys
    profile = pr.read_opendeck_archive(file, config, for_opendeck=True)
    assert (profile.name, profile.model, profile.numbers) == ("Blender", "XL", [0, 3])
    assert profile.pages[0].keys[0, 0].looks[0].image == ("png", PNG)

    done = pr.install_opendeck(profile, config, "sd-B", "XL")
    assert (done.name, done.pages, done.keys, dict(done.skipped)) == ("Blender", 2, 2, {})
    other = config / "profiles" / "sd-B" / "Blender"
    run = json.loads((other / "3 Sculpt.json").read_text(encoding="utf-8"))["keys"][5]
    assert (run["action"]["uuid"], run["settings"]) == (f"{own}.run", {"of": "Keypad.5.0"})
    copied = config / "images" / "sd-B" / "Blender" / "0 Object" / "Keypad.0.0" / "0-user.png"
    assert copied.read_bytes() == PNG

    # A profile of one page, outside any folder.
    _page(config, "Default", {1: _key("Keypad.1.0")}, size=15)
    single = tmp_path / "Default-opendeck.zip"
    assert pr.export_opendeck(config, DECK, "Default", single) == (1, 1)
    alone = pr.read_opendeck_archive(single)
    assert (alone.name, alone.model, alone.numbers) == ("Default", "Standard", [0])
    with pytest.raises(pr.ProfileError):
        pr.export_opendeck(config, DECK, "Missing/", tmp_path / "no.zip")


def test_pages_shared_as_an_opendeck_zip(tmp_path: Path) -> None:
    from blueberry.streamdeck import share

    config = _config(tmp_path)
    _page(config, "Blender/0 Object", {0: _key("Keypad.0.0", image_override="0-user.png")})
    _page(config, "Blender/2 Sculpt", {4: _key("Keypad.4.0", "shortcut", text_override="Hi")})
    icon = config / "images" / DECK / "Blender" / "0 Object" / "Keypad.0.0" / "0-user.png"
    icon.parent.mkdir(parents=True)
    icon.write_bytes(PNG)
    profile = pr.read_opendeck(config, DECK, "Blender/", "XL")
    shared, info, _ = share.prepare(profile, {0, 2}, share.Info(name="Mine all", author="Me"))
    info.scripts["a.py"] = "print(1)\n"

    file = tmp_path / "mine-opendeck.zip"
    assert not share.write(shared, info, file, config / "plugins")
    with zipfile.ZipFile(file) as archive:
        assert sorted(archive.namelist()) == [
            "Mine all/0 Object.json", "Mine all/2 Sculpt.json", "bananadeck.json", "scripts/a.py"
        ]
    assert pr.holds_opendeck_pages(file)
    back = pr.read_opendeck_archive(file, config, for_opendeck=True)
    assert (back.name, back.model, back.numbers) == ("Mine all", "XL", [0, 2])
    assert back.pages[0].keys[0, 0].looks[0].image == ("png", PNG)
    assert back.pages[2].keys[4, 0].looks[0].title == "Hi"
    read = share.read_info(file)
    assert read is not None and (read.author, read.scripts) == ("Me", {"a.py": "print(1)\n"})
    # Pages whose keys belong to no installed plugin make no file.
    with pytest.raises(pr.ProfileError):
        share.write(shared, info, tmp_path / "none.zip", tmp_path / "nowhere")
    assert not (tmp_path / "none.zip").exists()
