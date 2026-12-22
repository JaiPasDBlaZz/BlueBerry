# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the Blender extension, in one or two variants.

    python tools/build_release.py [--variant streamdeck|vanilla|all]
                                  [--rust-package <jaipasdblazz.banana-deck.streamDeckPlugin>]
                                  [--blender <path to the Blender executable>]
                                  [--repository <folder>]

Variants (two extensions: enabled together, BlueBerry stands down, see core/coexist.py):
  - streamdeck -> dist/BananaDeck-addon-<v>.zip (id `bananadeck`): everything, with the
    Stream Deck plugin embedded. The artist drops this .zip into Blender, then clicks
    “Install everything”.
  - vanilla    -> dist/BlueBerry-<v>.zip (id `blueberry`): the bridge alone, without the
    `streamdeck/` folder, for developers who write their own client. Needs no plugin package.

Blender is looked up in this order: `--blender`, `BLENDER_BIN` variable, Windows
(Program Files), macOS (/Applications), `blender` from the PATH, Snap, official archive
unpacked (~/blender-*, ~/Applications/blender-*, /opt/blender*), Flatpak.

Steps:
  1. read the version in `blender_manifest.toml`
  2. streamdeck: find the native (Rust) plugin package: `--rust-package`, otherwise `dist/`
     of the BananaDeck clone next to this one (`../BananaDeck` or `../BlenderxStreamDeck`).
     It is the package built by the BananaDeck CI (Windows, macOS, Linux binaries); the
     “Install everything” button uses it without downloading or building anything.
  3. copy the sources of the variant to a temporary folder (the repository is not modified)
  4. `blender --command extension build` then `validate`
  5. `--repository`: copy the .zip files to that folder (it may be `dist` itself) and write
     its `index.json` (`blender --command extension server-generate`). Attached to a GitHub
     release with the .zip files, it makes the release an extensions repository: Blender offers
     and installs the updates of an add-on installed from it (see streamdeck/updates.py). Older .zip
     files of the same variant are removed from the folder.

The streamdeck variant must embed a plugin of the same version as the add-on: the installer
only replaces an installed plugin by a newer one, so a new add-on with an unchanged plugin
version would leave the old plugin in place.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "blueberry"
RUST_PACKAGE_NAME = "jaipasdblazz.banana-deck.streamDeckPlugin"
# Native plugin (BananaDeck): repository name on GitHub, then older names of a local clone.
RUST_REPO_NAMES = ("BananaDeck", "BlendMyDeck", "BlenderxStreamDeck")
RELEASES_URL = "https://github.com/JaiPasDBlaZz/BananaDeck/releases/latest"

STREAMDECK = "streamdeck"
VANILLA = "vanilla"
ZIP_NAMES = {STREAMDECK: "BananaDeck-addon-{}.zip", VANILLA: "BlueBerry-{}.zip"}
# The manifest in the repository is the one of the streamdeck variant.
VANILLA_MANIFEST = {
    "id": "blueberry",
    "name": "BlueBerry",
    "tagline": "Read and drive Blender over WebSocket and HTTP",
    "network": "Local WebSocket and HTTP server",
    "files": "Reads brush libraries, runs the scripts clients ask for",
}
# Permissions only the Stream Deck integration needs (the button that copies a command).
VANILLA_WITHOUT = ("clipboard",)

# System locations (constants: replaceable in tests).
WINDOWS_BASE = Path("C:/Program Files/Blender Foundation")
MACOS_BLENDER = Path("/Applications/Blender.app/Contents/MacOS/Blender")
SNAP_BLENDER = Path("/snap/bin/blender")
OPT_DIR = Path("/opt")
FLATPAK_APP = "org.blender.Blender"


def _version_key(path: Path) -> tuple[int, ...]:
    """'Blender 5.3' / 'blender-5.3.0-linux-x64' -> (5, 3[, 0]): sorted newest first."""
    name = path.parent.name if path.parent.name.lower().startswith("blender") else path.name
    return tuple(int(n) for n in re.findall(r"\d+", name))


def _newest(paths: Iterable[Path]) -> Path | None:
    found = sorted((p for p in paths if p.is_file()), key=_version_key)
    return found[-1] if found else None


def find_blender() -> tuple[list[str] | None, list[str]]:
    """Command to launch Blender (first location found) and the locations tried."""
    tried: list[str] = []

    env = os.environ.get("BLENDER_BIN")
    if env:
        tried.append(f"BLENDER_BIN={env}")
        resolved = env if Path(env).is_file() else shutil.which(env)
        if resolved:
            return [resolved], tried

    tried.append(str(WINDOWS_BASE / "Blender */blender.exe"))
    if found := _newest(WINDOWS_BASE.glob("Blender */blender.exe")):
        return [str(found)], tried

    tried.append(str(MACOS_BLENDER))
    if MACOS_BLENDER.is_file():
        return [str(MACOS_BLENDER)], tried

    tried.append("blender (PATH)")
    if found_on_path := shutil.which("blender"):
        return [found_on_path], tried

    tried.append(str(SNAP_BLENDER))
    if SNAP_BLENDER.is_file():
        return [str(SNAP_BLENDER)], tried

    home = Path.home()
    archives = (  # unpacked official archive: (folder, pattern)
        (home, "blender-*/blender"),
        (home / "Applications", "blender-*/blender"),
        (OPT_DIR, "blender*/blender"),
    )
    tried.extend(str(base / pattern) for base, pattern in archives)
    if found := _newest(p for base, pattern in archives for p in base.glob(pattern)):
        return [str(found)], tried

    tried.append(f"flatpak run {FLATPAK_APP}")
    flatpak = shutil.which("flatpak")
    if flatpak and subprocess.run(
        [flatpak, "info", FLATPAK_APP], capture_output=True, check=False
    ).returncode == 0:
        # Explicit access to the repository: the Flatpak sandbox does not see the whole disk.
        return [flatpak, "run", f"--filesystem={ROOT}", FLATPAK_APP], tried

    return None, tried


def default_rust_package() -> Path | None:
    """Native plugin package in `dist/` of the BananaDeck clone next to this one."""
    for name in RUST_REPO_NAMES:
        candidate = ROOT.parent / name / "dist" / RUST_PACKAGE_NAME
        if candidate.is_file():
            return candidate
    return None


def _run(cmd: list[str], cwd: Path) -> None:
    from isolated_blender import isolated_env

    print(f"\n$ {' '.join(cmd)}  (in {cwd})", flush=True)
    with isolated_env() as env:
        result = subprocess.run(cmd, cwd=cwd, env=env, check=False)
    if result.returncode != 0:
        sys.exit(f"failed ({result.returncode}): {' '.join(cmd)}")


def _version() -> str:
    """Version of the add-on: the manifest is the only place that holds it."""
    manifest = tomllib.loads((PACKAGE / "blender_manifest.toml").read_text(encoding="utf-8"))
    return str(manifest["version"])


def _vanilla_manifest(text: str) -> str:
    """Manifest of the vanilla variant: same version, its own id, name and permissions."""
    for key, value in VANILLA_MANIFEST.items():
        text, count = re.subn(rf'^{key} = ".*"$', f'{key} = "{value}"', text, flags=re.M)
        if count != 1:
            sys.exit(f"blender_manifest.toml: {count} `{key}` lines, expected 1")
    for key in VANILLA_WITHOUT:
        text, count = re.subn(rf'^{key} = ".*"\n', "", text, flags=re.M)
        if count != 1:
            sys.exit(f"blender_manifest.toml: {count} `{key}` lines, expected 1")
    return text


def stage(variant: str, target: Path, embedded: Iterable[Path] = ()) -> None:
    """Copy the sources of a variant to `target`, with the plugin packages to embed."""
    ignored = ["__pycache__", "tests", "*.streamDeckPlugin"]
    if variant == VANILLA:
        ignored.append("streamdeck")
    shutil.copytree(PACKAGE, target, ignore=shutil.ignore_patterns(*ignored))
    if variant == VANILLA:
        manifest = target / "blender_manifest.toml"
        manifest.write_text(
            _vanilla_manifest(manifest.read_text(encoding="utf-8")), encoding="utf-8"
        )
    for package in embedded:
        shutil.copy2(package, target / "streamdeck" / package.name)
        print(f"plugin embedded: {package}")


def _build(variant: str, version: str, blender: list[str], embedded: Iterable[Path]) -> Path:
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    zip_path = dist / ZIP_NAMES[variant].format(version)
    # Inside the repository: the Flatpak sandbox only sees this folder.
    with tempfile.TemporaryDirectory(prefix=".build-", dir=dist) as tmp:
        source = Path(tmp) / PACKAGE.name
        stage(variant, source, embedded)
        extension = [*blender, "--factory-startup", "--command", "extension"]
        _run(
            [*extension, "build", "--source-dir", str(source), "--output-filepath", str(zip_path)],
            ROOT,
        )
        _run([*extension, "validate", str(zip_path)], ROOT)
    return zip_path


def plugin_version(package: Path) -> str | None:
    """`Version` in the manifest of a .streamDeckPlugin package."""
    try:
        with zipfile.ZipFile(package) as archive:
            for name in archive.namelist():
                if name.endswith(".sdPlugin/manifest.json"):
                    version = json.loads(archive.read(name).decode("utf-8-sig")).get("Version")
                    return str(version) if version else None
    except (OSError, ValueError, zipfile.BadZipFile):
        pass
    return None


def same_version(addon: str, plugin: str | None) -> bool:
    """'0.2.0' and '0.2.0.0' are the same: Elgato versions have a fourth number."""

    def key(text: str) -> list[str]:
        parts = text.strip().removeprefix("v").split(".")
        while len(parts) > 1 and parts[-1] == "0":
            parts.pop()
        return parts

    return plugin is not None and key(addon) == key(plugin)


def install_link(zip_name: str, blender_version_min: str) -> str:
    """Link to put on the website: dropped on Blender, it adds the repository and installs."""
    return f"{zip_name}?repository=.%2Findex.json&blender_version_min={blender_version_min}"


def write_repository(target: Path, built: Iterable[Path], blender: list[str]) -> None:
    """Make `target` an extensions repository holding the .zip files just built."""
    built = list(built)
    target.mkdir(parents=True, exist_ok=True)
    dist = ROOT / "dist"
    # Generated inside the repository (the Flatpak sandbox only sees this folder), then copied.
    with tempfile.TemporaryDirectory(prefix=".repository-", dir=dist) as tmp:
        for path in built:
            shutil.copy2(path, Path(tmp) / path.name)
        _run(
            [*blender, "--factory-startup", "--command", "extension", "server-generate",
             f"--repo-dir={tmp}"],
            ROOT,
        )
        index = Path(tmp) / "index.json"
        if not index.is_file():
            sys.exit("server-generate wrote no index.json")
        names = {path.name for path in built}
        for pattern in ZIP_NAMES.values():
            for old in target.glob(pattern.format("*")):
                if old.name not in names:
                    old.unlink()
                    print(f"removed from the repository: {old.name}")
        for path in built:
            if path.resolve() != (target / path.name).resolve():
                shutil.copy2(path, target / path.name)
        shutil.copy2(index, target / "index.json")
    minimum = str(
        tomllib.loads((PACKAGE / "blender_manifest.toml").read_text(encoding="utf-8"))[
            "blender_version_min"
        ]
    )
    print(f"\nExtensions repository ready: {target / 'index.json'}")
    print("Links for a web page next to it (a click downloads, a drop on Blender installs):")
    for path in built:
        print(f"  {install_link(path.name, minimum)}")


def core_differences(vanilla: Path, full: Path) -> list[str]:
    """Files that break the rule “streamdeck variant = vanilla + `streamdeck/`”.

    Both .zip files must hold the same core, byte for byte. Only the manifest differs.
    """

    def core(path: Path) -> dict[str, bytes]:
        with zipfile.ZipFile(path) as archive:
            return {
                name: archive.read(name)
                for name in archive.namelist()
                if not name.endswith("/")
                and not name.startswith("streamdeck/")
                and name != "blender_manifest.toml"
            }

    ours, theirs = core(vanilla), core(full)
    return sorted(n for n in ours.keys() | theirs.keys() if ours.get(n) != theirs.get(n))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--variant",
        choices=(STREAMDECK, VANILLA, "all"),
        default=STREAMDECK,
        help="what to build (default: streamdeck)",
    )
    parser.add_argument(
        "--rust-package",
        type=Path,
        help=".streamDeckPlugin package of the native plugin (BananaDeck release) to embed",
    )
    parser.add_argument("--blender", type=Path, help="Blender executable (otherwise: search)")
    parser.add_argument(
        "--repository",
        type=Path,
        help="folder that gets the .zip files and the index.json listing them: attached to\n"
        "the GitHub release, they make it an extensions repository",
    )
    args = parser.parse_args()

    variants = (STREAMDECK, VANILLA) if args.variant == "all" else (args.variant,)

    rust_package = args.rust_package or default_rust_package()
    if STREAMDECK in variants:
        if rust_package is None:
            sys.exit(
                f"native plugin package not found: pass --rust-package <{RUST_PACKAGE_NAME}> "
                f"(download it from {RELEASES_URL}), or build only --variant vanilla"
            )
        if not rust_package.is_file():
            sys.exit(f"native plugin package not found: {rust_package}")

    if args.blender is not None:
        if not args.blender.is_file():
            sys.exit(f"Blender not found: {args.blender}")
        blender = [str(args.blender)]
    else:
        found, tried = find_blender()
        if found is None:
            sys.exit(
                "Blender not found. Locations tried:\n  - "
                + "\n  - ".join(tried)
                + "\nPass --blender <path> or set BLENDER_BIN."
            )
        blender = found
    print(f"Blender : {' '.join(blender)}")

    version = _version()
    print(f"Release v{version}")
    if STREAMDECK in variants and rust_package is not None:
        embedded_version = plugin_version(rust_package)
        if not same_version(version, embedded_version):
            sys.exit(
                f"the add-on is v{version} and the plugin package is v{embedded_version}: "
                "they must be the same, or an update of the add-on would leave the old plugin "
                "installed (the installer only replaces it by a newer version)"
            )

    with tempfile.TemporaryDirectory() as tmp:
        embedded: list[Path] = []
        if STREAMDECK in variants and rust_package is not None:
            # The addon looks for this exact name, whatever the given file is called.
            embedded.append(Path(shutil.copy2(rust_package, Path(tmp) / RUST_PACKAGE_NAME)))
        built = [
            _build(variant, version, blender, embedded if variant == STREAMDECK else ())
            for variant in variants
        ]
    if len(built) == 2:
        full, vanilla = built
        if different := core_differences(vanilla, full):
            sys.exit("the two variants do not share the same core: " + ", ".join(different))
        print("\nSame core in both variants")
    for path in built:
        print(f"\nExtension ready: {path}  ({path.stat().st_size // 1024} KB)")
    if args.repository is not None:
        write_repository(args.repository, built, blender)


if __name__ == "__main__":
    main()
