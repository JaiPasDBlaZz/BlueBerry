# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build BlueBerry, the Blender extension.

    python tools/build_release.py [--blender <path to the Blender executable>]
                                  [--repository <folder>]

It writes `dist/BlueBerry-<v>.zip` (id `blueberry`).

Blender is looked up in this order: `--blender`, `BLENDER_BIN` variable, Windows
(Program Files), macOS (/Applications), `blender` from the PATH, Snap, official archive
unpacked (~/blender-*, ~/Applications/blender-*, /opt/blender*), Flatpak.

Steps:
  1. read the version in `blender_manifest.toml`
  2. copy the sources to a temporary folder (the repository is not modified)
  3. `blender --command extension build` then `validate`
  4. `--repository`: copy the .zip file to that folder (it may be `dist` itself) and write
     its `index.json` (`blender --command extension server-generate`). Served next to the .zip
     file, it makes the folder an extensions repository: Blender offers and installs the updates
     of an add-on installed from it. Older .zip files of the same name are removed from the
     folder.

An add-on built on the bridge (`blueberry/core/integration.py`) is built from its own
repository, with the functions of this file: `find_blender`, `stage`, `build`,
`write_repository`. They take the folders they work in, so nothing here is tied to this one.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "blueberry"
ZIP_NAME = "BlueBerry-{}.zip"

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


def find_blender(root: Path = ROOT) -> tuple[list[str] | None, list[str]]:
    """Command to launch Blender (first location found) and the locations tried.

    `root`: the folder a sandboxed Blender (Flatpak) must be able to read and write.
    """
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
        return [flatpak, "run", f"--filesystem={root}", FLATPAK_APP], tried

    return None, tried


def _run(cmd: list[str], cwd: Path) -> None:
    from isolated_blender import isolated_env

    print(f"\n$ {' '.join(cmd)}  (in {cwd})", flush=True)
    with isolated_env() as env:
        result = subprocess.run(cmd, cwd=cwd, env=env, check=False)
    if result.returncode != 0:
        sys.exit(f"failed ({result.returncode}): {' '.join(cmd)}")


def version(package: Path = PACKAGE) -> str:
    """Version of the add-on: the manifest is the only place that holds it."""
    manifest = tomllib.loads((package / "blender_manifest.toml").read_text(encoding="utf-8"))
    return str(manifest["version"])


def stage(target: Path) -> None:
    """Copy the sources of the bridge to `target`, as they go in the extension."""
    shutil.copytree(PACKAGE, target, ignore=shutil.ignore_patterns("__pycache__", "tests"))


def build(source: Path, zip_path: Path, blender: list[str], root: Path = ROOT) -> Path:
    """Build and validate the extension whose sources are in `source`. Returns `zip_path`."""
    extension = [*blender, "--factory-startup", "--command", "extension"]
    _run(
        [*extension, "build", "--source-dir", str(source), "--output-filepath", str(zip_path)],
        root,
    )
    _run([*extension, "validate", str(zip_path)], root)
    return zip_path


def _build(blender: list[str]) -> Path:
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    # Inside the repository: the Flatpak sandbox only sees this folder.
    with tempfile.TemporaryDirectory(prefix=".build-", dir=dist) as tmp:
        source = Path(tmp) / PACKAGE.name
        stage(source)
        return build(source, dist / ZIP_NAME.format(version()), blender)


def install_link(zip_name: str, blender_version_min: str) -> str:
    """Link to put on the website: dropped on Blender, it adds the repository and installs."""
    return f"{zip_name}?repository=.%2Findex.json&blender_version_min={blender_version_min}"


def write_repository(
    target: Path,
    built: Iterable[Path],
    blender: list[str],
    root: Path = ROOT,
    patterns: Iterable[str] = (ZIP_NAME,),
    minimum: str | None = None,
) -> None:
    """Make `target` an extensions repository holding the .zip files just built.

    `root`: the repository to work in (its `dist/`). `patterns`: the names of the .zip files
    whose older versions are removed from `target`, with `{}` for the version. `minimum`: the
    oldest Blender of the links printed, read from the manifest of the bridge when not given.
    """
    built = list(built)
    target.mkdir(parents=True, exist_ok=True)
    dist = root / "dist"
    dist.mkdir(exist_ok=True)
    # Generated inside the repository (the Flatpak sandbox only sees this folder), then copied.
    with tempfile.TemporaryDirectory(prefix=".repository-", dir=dist) as tmp:
        for path in built:
            shutil.copy2(path, Path(tmp) / path.name)
        _run(
            [*blender, "--factory-startup", "--command", "extension", "server-generate",
             f"--repo-dir={tmp}"],
            root,
        )
        index = Path(tmp) / "index.json"
        if not index.is_file():
            sys.exit("server-generate wrote no index.json")
        names = {path.name for path in built}
        for pattern in patterns:
            for old in target.glob(pattern.format("*")):
                if old.name not in names:
                    old.unlink()
                    print(f"removed from the repository: {old.name}")
        for path in built:
            if path.resolve() != (target / path.name).resolve():
                shutil.copy2(path, target / path.name)
        shutil.copy2(index, target / "index.json")
    if minimum is None:
        manifest = tomllib.loads((PACKAGE / "blender_manifest.toml").read_text(encoding="utf-8"))
        minimum = str(manifest["blender_version_min"])
    print(f"\nExtensions repository ready: {target / 'index.json'}")
    print("Links for a web page next to it (a click downloads, a drop on Blender installs):")
    for path in built:
        print(f"  {install_link(path.name, minimum)}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--blender", type=Path, help="Blender executable (otherwise: search)")
    parser.add_argument(
        "--repository",
        type=Path,
        help="folder that gets the .zip file and the index.json listing it: served together,\n"
        "they make an extensions repository",
    )
    args = parser.parse_args()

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
    print(f"Release v{version()}")

    built = _build(blender)
    print(f"\nExtension ready: {built}  ({built.stat().st_size // 1024} KB)")
    if args.repository is not None:
        write_repository(args.repository, [built], blender)


if __name__ == "__main__":
    main()
