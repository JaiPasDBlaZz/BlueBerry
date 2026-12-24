# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reading Blender brushes into BrushSnapshots. The ONLY brushes->bpy door.

Covers the bulkiest part of context reading: enumerating
local brushes (bpy.data.brushes), built-in “essentials” (assets not loaded,
read READ-ONLY from the bundled .blend files, then cached in the module) AND the
user's asset libraries (Preferences > File Paths > Asset
Libraries, read into a throwaway `bpy.data.temp_data()`, cached as long as the .blend
files do not change). This module also holds the use_paint_* flags, the asset
references and the dedup.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from numpy.typing import NDArray

from ..core.logging import get_logger
from ..core.modes import BRUSH_MODE_FLAGS

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BrushSnapshot:
    """A brush (bpy.data.brushes or a non-loaded “essentials” asset).

    Blender 4.3+: a Brush has NO `.type`; the owning mode is read from the
    asset shelves' `use_paint_*` flags.
    """

    name: str
    mode: str  # Blender object mode identifier (SCULPT, PAINT_GREASE_PENCIL…) or UNKNOWN
    use_fake_user: bool = False
    source: str = "local"  # "local", "essentials" or "library" (user library)
    asset_library_type: str = ""  # "LOCAL", "ESSENTIALS", "CUSTOM" or "" (not activatable)
    asset_library_identifier: str = ""  # library name (CUSTOM)
    relative_asset_identifier: str = ""  # e.g. "brushes/<file>.blend/Brush/<name>"
    activatable: bool = False


# Fields exposed by GET /brushes.
_PUBLIC_FIELDS = (
    "name",
    "mode",
    "use_fake_user",
    "source",
    "activatable",
    "asset_library_type",
    "asset_library_identifier",
    "relative_asset_identifier",
)


def brushes_payload() -> dict[str, Any]:
    """Result of `query.brushes`: brushes sorted by (mode, name) + count."""
    brushes = [
        {k: v for k, v in asdict(b).items() if k in _PUBLIC_FIELDS}
        for b in sorted(read_brushes(), key=lambda b: (b.mode, b.name))
    ]
    return {"brushes": brushes, "count": len(brushes)}


# Mode derived from the .blend file name of the bundled "essentials" library.
# Values = Blender object mode identifiers (ISO, see core/modes.py).
_ESSENTIALS_MODE_BY_FILE: dict[str, str] = {
    "mesh_sculpt": "SCULPT",
    "mesh_texture": "TEXTURE_PAINT",
    "mesh_vertex": "VERTEX_PAINT",
    "mesh_weight": "WEIGHT_PAINT",
    "curve_sculpt": "SCULPT_CURVES",
    "gp_draw": "PAINT_GREASE_PENCIL",
    "gp_sculpt": "SCULPT_GREASE_PENCIL",
    "gp_vertex": "VERTEX_GREASE_PENCIL",
    "gp_weight": "WEIGHT_GREASE_PENCIL",
}

# Module cache: enumerating built-in assets reads the bundled .blend files (I/O, ~50 ms
# measured on 5.3.1). Done ONCE, on the first `query.brushes`: never during
# register() nor in the engine loop. Built-ins do not change.
_essentials_cache: tuple[BrushSnapshot, ...] | None = None
_attempts = 0
_MAX_ATTEMPTS = 5  # beyond that, we freeze an empty cache (machine without essentials)


def read_brushes() -> list[BrushSnapshot]:
    """All available brushes (local + built-in), deduplicated. Never raises.

    Dedup by (name, mode): a locally loaded built-in hides its
    "essentials" equivalent of the same mode. Read on demand only.
    """
    _read_essentials_brushes()
    brushes_list: list[BrushSnapshot] = []
    seen: set[tuple[str, str]] = set()

    # 0) User libraries. They can carry the same name as an
    #    essentials (“Airbrush”): they are different brushes, both kept.
    brushes_list.extend(_read_library_brushes())
    library_files = _library_cache_files()

    # 1) Brushes present in the .blend: custom + built-in already loaded.
    try:
        import bpy

        for brush in bpy.data.brushes:
            # Brush from a user library already in use: linked from its .blend,
            # it is already listed (with its activation reference) in step 0.
            library = getattr(brush, "library", None)
            if (
                library is not None
                and _file_key(bpy.path.abspath(library.filepath)) in library_files
            ):
                continue
            snap = _read_brush(brush)
            if snap is not None and (snap.name, snap.mode) not in seen:
                brushes_list.append(snap)
                seen.add((snap.name, snap.mode))
    except Exception as e:  # noqa: BLE001
        log.debug("error reading bpy.data.brushes: %s", e)

    # 2) Built-in brushes not loaded yet ("essentials" assets), if already warmed up.
    for snap in _essentials_cache or ():
        if (snap.name, snap.mode) not in seen:
            brushes_list.append(snap)
            seen.add((snap.name, snap.mode))

    return brushes_list


def _read_brush(brush: object) -> BrushSnapshot | None:
    """Build a BrushSnapshot from a bpy.types.Brush (custom or loaded).

    Blender 4.3+: the brush has NO `.type` attribute. The owning mode is read
    via the flag declared by the mode's asset shelf (see core/modes.BRUSH_MODE_FLAGS).
    """
    try:
        mode = _brush_mode(brush)
        name = getattr(brush, "name", "")
        # Activation reference: tell a real LOCAL asset apart from a built-in brush
        # *linked* from the "essentials" library. Both have asset_data, but the
        # linked one has `library != None` -> LOCAL asset_activate fails ("No asset found").
        has_asset = getattr(brush, "asset_data", None) is not None
        library = getattr(brush, "library", None)
        source = "local"
        lib_type = ""
        rel = ""
        activatable = False
        if library is None:
            # Local data: activatable only if marked as an asset in the .blend.
            if has_asset:
                lib_type = "LOCAL"
                rel = f"Brush/{name}"
                activatable = True
        else:
            # Brush linked from a file; we rebuild the essentials reference.
            import os

            filepath = getattr(library, "filepath", "") or ""
            filename = os.path.basename(filepath.replace("\\", "/"))
            if filename.startswith("essentials_brushes-"):
                source = "essentials"
                lib_type = "ESSENTIALS"
                rel = f"brushes/{filename}/Brush/{name}"
                activatable = True
            # Custom library: reference cannot be rebuilt -> not activatable.
        return BrushSnapshot(
            name=name,
            mode=mode,
            use_fake_user=bool(getattr(brush, "use_fake_user", False)),
            source=source,
            asset_library_type=lib_type,
            relative_asset_identifier=rel,
            activatable=activatable,
        )
    except Exception as e:  # noqa: BLE001
        log.debug("error reading brush: %s", e)
        return None


def _read_essentials_brushes() -> tuple[BrushSnapshot, ...]:
    """List ALL built-in brushes of the "essentials" library.

    Since Blender 4.3 built-in brushes are assets: they only appear
    in bpy.data.brushes once activated. So we read the list of assets
    of the bundled .blend files READ-ONLY (assets_only=True adds nothing to bpy.data).

    An empty result (e.g. restricted bpy.data during register) is NOT
    cached: we leave None to retry on the next call, until
    _MAX_ATTEMPTS where we freeze an empty cache (machine without essentials).
    """
    global _essentials_cache, _attempts
    if _essentials_cache is not None:
        return _essentials_cache

    import glob
    import os
    import time

    import bpy

    started = time.monotonic()
    result: list[BrushSnapshot] = []
    try:
        brush_dir = os.path.join(bpy.utils.system_resource("DATAFILES"), "assets", "brushes")
        for path in glob.glob(os.path.join(brush_dir, "essentials_brushes-*.blend")):
            stem = os.path.splitext(os.path.basename(path))[0]
            key = stem.split("essentials_brushes-", 1)[-1]
            mode = _ESSENTIALS_MODE_BY_FILE.get(key, "UNKNOWN")
            try:
                with bpy.data.libraries.load(path, assets_only=True) as (src, _dst):
                    names = list(src.brushes)
            except Exception as e:  # noqa: BLE001
                log.debug("essentials load failed %s: %s", path, e)
                continue
            filename = os.path.basename(path)
            for name in names:
                result.append(
                    BrushSnapshot(
                        name=name,
                        mode=mode,
                        source="essentials",
                        asset_library_type="ESSENTIALS",
                        relative_asset_identifier=f"brushes/{filename}/Brush/{name}",
                        activatable=True,
                    )
                )
    except Exception as e:  # noqa: BLE001
        log.debug("essentials enumeration failed: %s", e)

    _attempts += 1
    if not result and _attempts < _MAX_ATTEMPTS:
        log.debug(
            "essentials enumeration empty (attempt %d/%d) — will retry later",
            _attempts,
            _MAX_ATTEMPTS,
        )
        return ()

    _essentials_cache = tuple(result)
    log.info(
        "built-in (essentials) brushes enumerated: %d in %.2fs",
        len(result),
        time.monotonic() - started,
    )
    return _essentials_cache


# User library cache: key = (library, file, modification date)
# of each .blend. Re-read only if a file is added, removed or modified.
_library_cache: tuple[tuple[tuple[str, str, float], ...], tuple[BrushSnapshot, ...]] | None = None


def _file_key(path: str) -> str:
    """Path to compare two files with: Windows ignores the case and mixes `/` and `\\`."""
    import os

    return os.path.normcase(os.path.normpath(path))


def _library_cache_files() -> frozenset[str]:
    """Normalized paths of the user libraries' .blend files (last read)."""
    if _library_cache is None:
        return frozenset()
    return frozenset(_file_key(path) for _name, path, _mtime in _library_cache[0])


def _library_files() -> list[tuple[str, str, str]]:
    """(library name, folder, .blend file) of each user library."""
    import glob
    import os

    import bpy

    files: list[tuple[str, str, str]] = []
    for lib in bpy.context.preferences.filepaths.asset_libraries:
        root = bpy.path.abspath(lib.path)
        if not lib.name or not os.path.isdir(root):
            continue
        for path in sorted(glob.glob(os.path.join(root, "**", "*.blend"), recursive=True)):
            files.append((lib.name, root, path))
    return files


def _brush_mode(brush: object) -> str:
    """Mode of a brush: the brush's own flag, otherwise the same flag in its asset metadata.

    Not every flag is a Brush property: on Blender 5.0, the Grease Pencil sculpt and
    weight brushes only carry theirs (`use_sculpt_grease_pencil`…) in the asset metadata,
    which is what Blender's asset shelves read.
    """
    for mode_name, flag in BRUSH_MODE_FLAGS:
        if getattr(brush, flag, False):
            return mode_name
    metadata = getattr(brush, "asset_data", None)
    if metadata is not None:
        for mode_name, flag in BRUSH_MODE_FLAGS:
            try:
                if metadata.get(flag):
                    return mode_name
            except Exception:  # noqa: BLE001 - unreadable metadata: mode unknown
                break
    return "UNKNOWN"


def _read_library_brushes() -> tuple[BrushSnapshot, ...]:
    """Brushes of the user's asset libraries. Never raises.

    `libraries.load(assets_only=True)` only gives the names: to read the mode (use_paint_*
    flags), we link the brushes into a throwaway `bpy.data.temp_data()`, which does not
    touch the open file (measured: 94 brushes in ~0.2 s). Activation:
    `asset_library_type="CUSTOM"`, `asset_library_identifier=<library name>`,
    `relative_asset_identifier="<.blend path relative to the library>/Brush/<name>"`.
    """
    global _library_cache
    import os
    import time

    import bpy

    try:
        files = _library_files()
        key = tuple((name, path, os.path.getmtime(path)) for name, _root, path in files)
    except Exception as e:  # noqa: BLE001
        log.debug("asset libraries unreadable: %s", e)
        return ()
    if _library_cache is not None and _library_cache[0] == key:
        return _library_cache[1]

    started = time.monotonic()
    result: list[BrushSnapshot] = []
    try:
        with bpy.data.temp_data() as temp:
            for lib_name, root, path in files:
                try:
                    with temp.libraries.load(path, link=True, assets_only=True) as (src, dst):
                        if not src.brushes:
                            continue
                        dst.brushes = list(src.brushes)
                except Exception as e:  # noqa: BLE001
                    log.debug("library %s: %s unreadable: %s", lib_name, path, e)
                    continue
                rel_file = os.path.relpath(path, root).replace("\\", "/")
                for brush in dst.brushes:
                    if brush is None:
                        continue
                    result.append(
                        BrushSnapshot(
                            name=brush.name,
                            mode=_brush_mode(brush),
                            source="library",
                            asset_library_type="CUSTOM",
                            asset_library_identifier=lib_name,
                            relative_asset_identifier=f"{rel_file}/Brush/{brush.name}",
                            activatable=True,
                        )
                    )
    except Exception as e:  # noqa: BLE001
        log.debug("reading libraries failed: %s", e)
        return ()

    _library_cache = (key, tuple(result))
    log.info(
        "user library brushes: %d in %.2fs",
        len(result),
        time.monotonic() - started,
    )
    return _library_cache[1]


# --- Brush previews (`query.brush_previews`) ------------------------------------------
#
# An asset's preview is stored in its .blend: we link the brushes into a
# throwaway `bpy.data.temp_data()` (nothing enters the open file), read
# `brush.preview`, then downscale and encode as PNG. Measured: 64 Sculpt brushes in
# ~30 ms to link. Cached per file as long as its modification date does not change.

PREVIEW_SIZE = 96

# File key (path, date) -> {brush name: data URL}.
_preview_cache: dict[tuple[str, float], dict[str, str]] = {}


def preview_key(lib_type: str, lib_id: str, rel: str) -> str:
    """Preview key: the brush's activation reference."""
    return f"{lib_type}|{lib_id}|{rel}"


def asset_roots() -> tuple[str, dict[str, str]]:
    """(folder of the essentials or "", {user library name: folder}). Never raises."""
    import os

    import bpy

    roots: dict[str, str] = {}
    try:
        roots = {
            lib.name: bpy.path.abspath(lib.path)
            for lib in bpy.context.preferences.filepaths.asset_libraries
        }
    except Exception as e:  # noqa: BLE001
        log.debug("asset libraries unreadable: %s", e)
    essentials = ""
    try:
        essentials = os.path.join(bpy.utils.system_resource("DATAFILES"), "assets")
    except Exception as e:  # noqa: BLE001
        log.debug("essentials folder not found: %s", e)
    return essentials, roots


def brush_previews(mode: str | None = None) -> dict[str, Any]:
    """Result of `query.brush_previews`: `{previews: {key: PNG data URL}, size}`.

    `mode` (`query.brushes` vocabulary) limits to the brushes of that mode. A brush
    without a readable preview is absent. Never raises.
    """
    import os

    import bpy

    brushes = [b for b in read_brushes() if b.activatable and (not mode or b.mode == mode)]
    # Brushes to read, grouped by .blend file.
    by_file: dict[str, list[BrushSnapshot]] = {}
    essentials, roots = asset_roots()
    previews: dict[str, str] = {}
    for b in brushes:
        key = preview_key(
            b.asset_library_type, b.asset_library_identifier, b.relative_asset_identifier
        )
        if b.asset_library_type == "LOCAL":
            brush = bpy.data.brushes.get(b.name)
            url = encode_preview(getattr(brush, "preview", None)) if brush else None
            if url:
                previews[key] = url
            continue
        root = (
            essentials
            if b.asset_library_type == "ESSENTIALS"
            else roots.get(b.asset_library_identifier)
        )
        rel_file = b.relative_asset_identifier.rsplit("/Brush/", 1)[0]
        if not root or not rel_file:
            continue
        by_file.setdefault(os.path.normpath(os.path.join(root, rel_file)), []).append(b)

    for path, items in by_file.items():
        found = _file_previews(path)
        for b in items:
            url = found.get(b.name)
            if url:
                key = preview_key(
                    b.asset_library_type, b.asset_library_identifier, b.relative_asset_identifier
                )
                previews[key] = url
    return {"previews": previews, "size": PREVIEW_SIZE}


def _file_previews(path: str) -> dict[str, str]:
    """Previews of all the brushes of a .blend (cached). Never raises."""
    import os

    import bpy

    try:
        cache_key = (path, os.path.getmtime(path))
    except OSError:
        return {}
    cached = _preview_cache.get(cache_key)
    if cached is not None:
        return cached
    found: dict[str, str] = {}
    try:
        with bpy.data.temp_data() as temp:
            with temp.libraries.load(path, link=True, assets_only=True) as (src, dst):
                dst.brushes = list(src.brushes)
            for brush in dst.brushes:
                if brush is None:
                    continue
                url = encode_preview(brush.preview)
                if url:
                    found[brush.name] = url
    except Exception as e:  # noqa: BLE001
        log.debug("previews unreadable %s: %s", path, e)
    for key in [k for k in _preview_cache if k[0] == path]:
        del _preview_cache[key]
    _preview_cache[cache_key] = found
    return found


# --- Preview of one brush (`query.brush_preview`) -------------------------------------
#
# Linking and encoding a whole essentials file at this size takes up to 300 ms, on
# Blender's main thread; a single brush takes 10 to 25 ms (measured on 5.3.1). So only
# the requested brush is read, and the cache is per brush.

KEY_PREVIEW_SIZE = 144  # pixels: the largest key of the usual control surfaces

# (.blend path, brush name) -> (modification date, PNG or None without a preview).
_key_preview_cache: dict[tuple[str, str], tuple[float, bytes | None]] = {}


def brush_preview_png(lib_type: str, lib_id: str, rel: str) -> bytes | None:
    """PNG of KEY_PREVIEW_SIZE px of one brush, or None (no such brush, or no preview).

    The arguments are the brush's activation reference. For "CUSTOM", an empty `lib_id`
    searches every user library. Never raises.
    """
    import bpy

    if lib_type == "LOCAL":
        # Not cached: the preview belongs to the open file and can change at any time.
        brush = bpy.data.brushes.get((rel.removeprefix("Brush/"), None))
        if brush is None or brush.asset_data is None:
            return None
        return _preview_png(brush.preview, KEY_PREVIEW_SIZE)
    stem, found, name = rel.partition(".blend/Brush/")
    if not found or not name:
        return None
    essentials, roots = asset_roots()
    if lib_type == "ESSENTIALS":
        candidates = [essentials]
    elif lib_type == "CUSTOM":
        candidates = [roots.get(lib_id, "")] if lib_id else list(roots.values())
    else:
        return None
    for root in candidates:
        path = _path_in_root(root, f"{stem}.blend")
        png = _cached_key_preview(path, name) if path else None
        if png:
            return png
    return None


def _path_in_root(root: str, rel_file: str) -> str | None:
    """Path of a library's file, or None if it is outside `root` (`..`, absolute path)."""
    import os
    from pathlib import Path

    if not root:
        return None
    root = os.path.normpath(root)
    path = os.path.normpath(os.path.join(root, rel_file))
    return path if Path(path).is_relative_to(root) else None


def _cached_key_preview(path: str, name: str) -> bytes | None:
    """PNG of a .blend's brush, read again only if the file has changed. Never raises."""
    import os

    try:
        mtime = os.path.getmtime(path)
    except (OSError, ValueError):  # ValueError: null character in the path
        return None
    cached = _key_preview_cache.get((path, name))
    if cached is not None and cached[0] == mtime:
        return cached[1]
    _key_preview_cache.pop((path, name), None)
    try:
        exists, png = _load_key_preview(path, name)
    except Exception as e:  # noqa: BLE001
        log.debug("preview unreadable %s: %s", path, e)
        return None
    if exists:  # unknown names are not kept: a client could send any number of them
        _key_preview_cache[(path, name)] = (mtime, png)
    return png


def _load_key_preview(path: str, name: str) -> tuple[bool, bytes | None]:
    """(brush found, PNG or None), read without touching the open file."""
    import bpy

    with bpy.data.temp_data() as temp:
        with temp.libraries.load(path, link=True, assets_only=True) as (src, dst):
            if name not in src.brushes:
                return False, None
            dst.brushes = [name]
        brush = dst.brushes[0]
        if brush is None:
            return False, None
        return True, _preview_png(brush.preview, KEY_PREVIEW_SIZE)


def encode_preview(preview: object) -> str | None:
    """`bpy.types.ImagePreview` -> square PNG data URL of PREVIEW_SIZE px, or None."""
    png = _preview_png(preview, PREVIEW_SIZE)
    return png_data_url(png) if png else None


def png_data_url(png: bytes) -> str:
    import base64

    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def _preview_png(preview: object, size: int) -> bytes | None:
    """`bpy.types.ImagePreview` -> square PNG of `size` px, or None."""
    try:
        import numpy as np

        width, height = (int(v) for v in preview.image_size)  # type: ignore[attr-defined]
        if width <= 0 or height <= 0:
            return None
        pixels = np.empty(width * height * 4, dtype=np.float32)
        preview.image_pixels_float.foreach_get(pixels)  # type: ignore[attr-defined]
        image = pixels.reshape(height, width, 4)[::-1]  # Blender: bottom to top
        # Downscaling: average of 2×2 samples per output pixel.
        ys = np.clip(((np.arange(size * 2) + 0.5) * height / (size * 2)).astype(int), 0, height - 1)
        xs = np.clip(((np.arange(size * 2) + 0.5) * width / (size * 2)).astype(int), 0, width - 1)
        sampled = image[ys][:, xs].reshape(size, 2, size, 2, 4).mean(axis=(1, 3))
        rgba = (np.clip(sampled, 0.0, 1.0) * 255 + 0.5).astype(np.uint8)
        return _png(rgba)
    except Exception as e:  # noqa: BLE001
        log.debug("preview unreadable: %s", e)
        return None


def _png(rgba: NDArray[Any]) -> bytes:
    """(h, w, 4) uint8 array -> PNG (no dependency)."""
    import struct
    import zlib

    height, width = rgba.shape[0], rgba.shape[1]
    raw = b"".join(b"\x00" + rgba[y].tobytes() for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
