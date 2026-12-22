# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pages shared with other people (streamdeck/share.py): info, scripts, nothing personal."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from blueberry.streamdeck import profiles as pr
from blueberry.streamdeck import share as sh

PLUGIN = "jaipasdblazz.banana-deck"


def _key(kind: str, **settings: object) -> pr.Key:
    return pr.Key(f"{PLUGIN}.{kind}", dict(settings), kind.title(), PLUGIN, "BananaDeck", "0.1.0.0")


def _profile(home: Path) -> pr.Profile:
    """Pages 0 and 2 (1 is empty); two keys run the same script, one a missing script."""
    scripts = home / "scripts"
    scripts.mkdir(parents=True)
    # Bytes: write_text would turn each "\n" of these Windows line ends into "\r\n" on Windows.
    (scripts / "clean up.py").write_bytes(b"import bpy\r\nprint('clean')\r\n")
    script = str(scripts / "clean up.py")
    return pr.Profile(
        "Blender",
        "XL",
        [
            pr.Page("Object", {
                (0, 0): _key("mode", mode="OBJECT"),
                (1, 0): _key("script", path=script, label="Clean"),
                (2, 0): _key("script", path=script),
                (3, 0): _key("script", path=str(home / "gone.py")),
                (4, 0): _key("script", path=""),
            }),
            pr.Page(),
            pr.Page("Sculpt", {
                (0, 0): _key("brush", name="Clay", asset_library_type="CUSTOM"),
                (1, 0): _key(
                    "operator", idname="wm.open_mainfile", params={"filepath": f"{home}/a.blend"}
                ),
            }, {0: _key("dial", path="tool_settings.sculpt.brush.size")}),
        ],
    )


def test_shared_file_holds_info_and_scripts_but_no_personal_path(tmp_path: Path) -> None:
    home = tmp_path / "home" / "ada"
    profile = _profile(home)
    info = sh.Info(name=" Sculpt set ", author="Ada", description="My brushes.", blender="5.3")
    shared, out, notes = sh.prepare(profile, None, info, home)
    target = tmp_path / "Sculpt set.streamDeckProfile"
    sh.write(shared, out, target)

    assert len(profile.pages[0].keys) == 5, "the profile given is not changed"
    with zipfile.ZipFile(target) as archive:
        names = archive.namelist()
        described = json.loads(archive.read(sh.INFO_FILE))
        script = archive.read("scripts/clean up.py").decode()
        everything = b"".join(archive.read(n) for n in names if n.endswith(".json")).decode()
    assert described == {
        "format": 1, "name": "Sculpt set", "author": "Ada", "description": "My brushes.",
        "license": "CC BY 4.0", "blender": "5.3", "scripts": ["clean up.py"],
    }
    assert script == "import bpy\nprint('clean')\n"
    assert [n for n in names if n.startswith("scripts/")] == ["scripts/clean up.py"]
    assert str(home / "scripts") not in everything, "the path of the script stays here"
    assert everything.count("bananadeck-script:clean up.py") == 2

    text = "\n".join(notes)
    assert "1 script included, readable by everyone: clean up.py" in text
    assert "1 key hold a path of your computer" in text
    assert "1 key use an asset of your own library" in text
    assert "script not found: gone.py" in text
    assert "No author" not in text

    # Still an ordinary profile: pages keep their numbers, the empty script key is gone.
    again = pr.read_elgato(target)
    assert again.name == "Sculpt set"
    assert again.numbers == [0, 2]
    assert sorted(again.pages[0].keys) == [(0, 0), (1, 0), (2, 0)]
    assert sh.read_info(target) == out
    assert out.credit == "Shared by Ada, license CC BY 4.0, made with Blender 5.3"
    assert sh.Info().credit == "Shared author not given, license CC BY 4.0"


def test_what_the_keys_do_is_listed_before_installing(tmp_path: Path) -> None:
    home = tmp_path / "home"
    profile = _profile(home)
    profile.pages[2].keys[2, 0] = _key("shortcut", key="S", ctrl=True)
    profile.pages[2].keys[3, 0] = _key("shortcut", key="Z", ctrl=True, shift=True)
    profile.pages[2].keys[4, 0] = pr.Key("com.other.thing", {}, "Thing", "com.other", "Other")
    shared, _, _ = sh.prepare(profile, None, sh.Info(), home)
    assert sh.describe(shared) == [
        "0 Object: 1 mode (OBJECT); 2 scripts (clean up.py)",
        "2 Sculpt: 1 brush (Clay); 1 operator (wm.open_mainfile); 2 shortcuts (Ctrl S, "
        "Ctrl Shift Z); 1 Other: Thing; 1 dial",
    ]
    assert sh.describe(shared, {0}) == ["0 Object: 1 mode (OBJECT); 2 scripts (clean up.py)"]


def test_only_the_chosen_pages_and_their_scripts(tmp_path: Path) -> None:
    profile = _profile(tmp_path / "home")
    shared, out, notes = sh.prepare(profile, {2}, sh.Info(), tmp_path / "home")
    assert shared.numbers == [2] and len(shared.pages) == 3
    assert out.scripts == {} and out.name == "Blender"
    assert any("No author" in n for n in notes)
    with pytest.raises(pr.ProfileError, match="No page chosen"):
        sh.prepare(profile, {1}, sh.Info())


def test_scripts_are_installed_only_when_accepted(tmp_path: Path) -> None:
    home = tmp_path / "home"
    mine = sh.Info(name="Sculpt set", author="Ada")
    shared, out, _ = sh.prepare(_profile(home), None, mine, home)
    target = tmp_path / "shared.streamDeckProfile"
    sh.write(shared, out, target)
    received, info = pr.read_elgato(target), sh.read_info(target)
    assert info is not None
    assert sh.script_keys(received) == {"clean up.py": 2}
    assert sh.script_keys(received, {2}) == {}

    # Refused: no file, and the keys that need the script are left out.
    folder = tmp_path / "other" / "scripts"
    refused, written = sh.install_scripts(received, info, folder, accepted=False)
    assert written == [] and not folder.exists()
    assert sorted(refused.pages[0].keys) == [(0, 0)]
    assert sum(refused.skipped.values()) == 2
    assert all("script not installed" in why for why in refused.skipped)
    assert len(received.pages[0].keys) == 3, "the profile read is not changed"

    # Accepted: written once, in a folder of their own, and the keys point to it.
    accepted, written = sh.install_scripts(received, info, folder, accepted=True)
    assert written == [folder / "Sculpt set" / "clean up.py"]
    assert written[0].read_text(encoding="utf-8") == "import bpy\nprint('clean')\n"
    paths = {k.settings["path"] for k in accepted.pages[0].keys.values() if "path" in k.settings}
    assert paths == {str(written[0])}
    assert accepted.pages[0].keys[1, 0].settings["label"] == "Clean"

    # Installed again: the same file is used. Another script of that name never replaces it.
    assert sh.install_scripts(received, info, folder, accepted=True)[1] == written
    info.scripts["clean up.py"] = "print('other')\n"
    other = sh.install_scripts(received, info, folder, accepted=True)[1]
    assert other == [folder / "Sculpt set" / "clean up 2.py"]
    assert written[0].read_text(encoding="utf-8") == "import bpy\nprint('clean')\n"


def test_hostile_shared_files(tmp_path: Path) -> None:
    home = tmp_path / "home"
    shared, out, _ = sh.prepare(_profile(home), {0}, sh.Info(name="../../up", author="x"), home)
    target = tmp_path / "s.streamDeckProfile"
    sh.write(shared, out, target)

    def rewritten(change: dict[str, object], extra: dict[str, str]) -> Path:
        copy = tmp_path / "copy.streamDeckProfile"
        with zipfile.ZipFile(target) as source, zipfile.ZipFile(copy, "w") as archive:
            for name in source.namelist():
                data = source.read(name)
                if name == sh.INFO_FILE:
                    data = json.dumps({**json.loads(data), **change}).encode()
                archive.writestr(name, data)
            for name, text in extra.items():
                archive.writestr(name, text)
        return copy

    # Names that are not plain .py file names, or not in the file, are not scripts.
    file = rewritten(
        {"scripts": ["../evil.py", "/abs.py", "a/b.py", "x.sh", "ghost.py", 3, "clean up.py"]},
        {"scripts/../evil.py": "x", "scripts/x.sh": "x"},
    )
    info = sh.read_info(file)
    assert info is not None and list(info.scripts) == ["clean up.py"]

    # A key that asks for a script the file does not hold is left out, even when accepted.
    info.scripts.clear()
    folder = tmp_path / "scripts"
    done, written = sh.install_scripts(pr.read_elgato(file), info, folder, accepted=True)
    assert written == [] and "script missing from the file" in next(iter(done.skipped))
    assert sorted(done.pages[0].keys) == [(0, 0)]

    # The name of the pages never takes the scripts out of their folder.
    info = sh.read_info(target)
    assert info is not None
    _, written = sh.install_scripts(pr.read_elgato(target), info, folder, accepted=True)
    assert written == [folder / "up" / "clean up.py"]

    with pytest.raises(pr.ProfileError, match="newer BananaDeck"):
        sh.read_info(rewritten({"format": 2}, {}))
    with pytest.raises(pr.ProfileError):
        sh.read_info(rewritten({"scripts": ["big.py"]}, {"scripts/big.py": "#" * (513 * 1024)}))
    (tmp_path / "bad.streamDeckProfile").write_text("not a zip")
    with pytest.raises(pr.ProfileError):
        sh.read_info(tmp_path / "bad.streamDeckProfile")
    # An ordinary profile has no info.
    plain = tmp_path / "plain.streamDeckProfile"
    pr.write_elgato(shared, plain)
    assert sh.read_info(plain) is None
