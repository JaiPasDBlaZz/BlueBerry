# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Brush previews: encoding, references, cache (`query.brush_previews`, `query.brush_preview`)."""

import base64
import contextlib
import os
import struct
import sys
import types
import zlib

import numpy as np
import pytest

from blueberry.bridge.handlers import HandlerContext, query_state
from blueberry.context import brush_reader as br


class _Pixels:
    def __init__(self, data):
        self.data = data

    def foreach_get(self, out):
        out[:] = self.data


class _Preview:
    def __init__(self, w, h, rgba):
        self.image_size = (w, h)
        self.image_pixels_float = _Pixels(np.array(rgba, dtype=np.float32))


def _decode(url):
    png = base64.b64decode(url.split(",", 1)[1])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", png[16:24])
    idat = png[png.index(b"IDAT") + 4 : png.index(b"IEND") - 8]
    raw = zlib.decompress(idat)
    return width, height, raw


def test_preview_downscaled_and_flipped():
    # 4×4: bottom row red (Blender stores bottom to top), the rest white.
    rows = [[1, 0, 0, 1]] * 4 + [[1, 1, 1, 1]] * 12
    url = br._encode_preview(_Preview(4, 4, [c for px in rows for c in px]))
    width, height, raw = _decode(url)
    assert (width, height) == (br.PREVIEW_SIZE, br.PREVIEW_SIZE)
    stride = 1 + width * 4
    top = raw[1:5]
    bottom = raw[(height - 1) * stride + 1 : (height - 1) * stride + 5]
    assert top == bytes([255, 255, 255, 255])
    assert bottom == bytes([255, 0, 0, 255])


def test_file_key_ignores_what_the_system_ignores(monkeypatch):
    # Windows: `C:` or `c:`, `/` or `\\` name the same file.
    import ntpath

    monkeypatch.setattr(os, "path", ntpath)
    assert br._file_key("C:/Lib/Brushes.blend") == br._file_key("c:\\lib\\x\\..\\brushes.blend")
    assert br._file_key("C:/Lib/a.blend") != br._file_key("C:/Lib/b.blend")


def test_preview_empty_or_unreadable():
    assert br._encode_preview(_Preview(0, 0, [])) is None
    assert br._encode_preview(None) is None


def test_key_reuses_the_activation_reference():
    assert (
        br.preview_key("CUSTOM", "Brushes", "a.blend/Brush/X") == "CUSTOM|Brushes|a.blend/Brush/X"
    )


# --- PNG encoder ---------------------------------------------------------------


def test_png_is_valid_and_lossless():
    rgba = np.arange(3 * 2 * 4, dtype=np.uint8).reshape(3, 2, 4)
    png = br._png(rgba)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    chunks, pos = {}, 8
    while pos < len(png):
        (length,) = struct.unpack(">I", png[pos : pos + 4])
        body = png[pos + 4 : pos + 8 + length]
        (crc,) = struct.unpack(">I", png[pos + 8 + length : pos + 12 + length])
        assert crc == zlib.crc32(body)
        chunks[body[:4]] = body[4:]
        pos += 12 + length
    assert list(chunks) == [b"IHDR", b"IDAT", b"IEND"]
    assert struct.unpack(">IIBBBBB", chunks[b"IHDR"]) == (2, 3, 8, 6, 0, 0, 0)
    raw = zlib.decompress(chunks[b"IDAT"])
    rows = [raw[y * 9 : (y + 1) * 9] for y in range(3)]
    assert all(row[0] == 0 for row in rows)  # filter: none
    assert b"".join(row[1:] for row in rows) == rgba.tobytes()


def test_key_preview_size():
    png = br._preview_png(_Preview(4, 4, [1.0] * 64), br.KEY_PREVIEW_SIZE)
    assert struct.unpack(">II", png[16:24]) == (144, 144)


# --- One brush: reference and cache ----------------------------------------------


@pytest.fixture
def library(tmp_path, monkeypatch):
    """Fake bpy: an essentials folder and two user libraries. Returns the list of reads."""
    for rel in ("data/assets/brushes/e.blend", "one/a.blend", "two/a.blend", "two/b.blend",
                "outside.blend"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    libraries = [types.SimpleNamespace(name=n, path=str(tmp_path / n)) for n in ("one", "two")]
    local = types.SimpleNamespace(asset_data=object(), preview=_Preview(1, 1, [1.0] * 4))
    not_asset = types.SimpleNamespace(asset_data=None, preview=local.preview)
    bpy = types.SimpleNamespace(
        path=types.SimpleNamespace(abspath=lambda p: p),
        utils=types.SimpleNamespace(system_resource=lambda _kind: str(tmp_path / "data")),
        context=types.SimpleNamespace(preferences=types.SimpleNamespace(
            filepaths=types.SimpleNamespace(asset_libraries=libraries))),
        data=types.SimpleNamespace(
            brushes={("Mine", None): local, ("Plain", None): not_asset}),
    )
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    monkeypatch.setattr(br, "_key_preview_cache", {})
    reads = []

    def load(path, name):
        reads.append((os.path.relpath(path, tmp_path).replace(os.sep, "/"), name))
        if name == "Missing":
            return False, None
        if name == "Broken":
            raise RuntimeError("unreadable")
        return True, None if name == "No preview" else f"{len(reads)}".encode()

    monkeypatch.setattr(br, "_load_key_preview", load)
    return types.SimpleNamespace(reads=reads, root=tmp_path, bpy=bpy)


def test_preview_cached_until_the_blend_changes(library):
    ref = ("ESSENTIALS", "", "brushes/e.blend/Brush/Clay Strips")
    assert br.brush_preview_png(*ref) == b"1"
    assert br.brush_preview_png(*ref) == b"1"
    assert library.reads == [("data/assets/brushes/e.blend", "Clay Strips")]
    os.utime(library.root / "data/assets/brushes/e.blend", (1, 1))
    assert br.brush_preview_png(*ref) == b"2"
    assert br.brush_preview_png(*ref) == b"2"
    assert len(br._key_preview_cache) == 1  # the old date is not kept


def test_same_reference_in_two_libraries(library):
    assert br.brush_preview_png("CUSTOM", "one", "a.blend/Brush/X") == b"1"
    assert br.brush_preview_png("CUSTOM", "two", "a.blend/Brush/X") == b"2"
    assert br.brush_preview_png("CUSTOM", "", "a.blend/Brush/X") == b"1"  # first match
    assert br.brush_preview_png("CUSTOM", "", "b.blend/Brush/X") == b"3"
    assert br.brush_preview_png("CUSTOM", "gone", "a.blend/Brush/X") is None


def test_brush_without_preview_is_cached_but_not_unknown_names(library):
    for _ in range(2):
        assert br.brush_preview_png("CUSTOM", "one", "a.blend/Brush/No preview") is None
    assert len(library.reads) == 1
    for name in ("Missing", "Broken"):
        assert br.brush_preview_png("CUSTOM", "one", f"a.blend/Brush/{name}") is None
    assert len(br._key_preview_cache) == 1


@pytest.mark.parametrize("rel", [
    "../outside.blend/Brush/X", "{root}/outside.blend/Brush/X", "gone.blend/Brush/X",
    "a.blend/Material/X", "a.blend/Brush/", "a\0.blend/Brush/X", "X",
])
def test_references_that_read_nothing(library, rel):
    rel = rel.replace("{root}", str(library.root))
    assert br.brush_preview_png("CUSTOM", "one", rel) is None
    assert library.reads == []


def test_local_brush(library):
    assert br.brush_preview_png("LOCAL", "", "Brush/Mine")[:4] == b"\x89PNG"
    assert br.brush_preview_png("LOCAL", "", "Brush/Plain") is None  # not an asset
    assert br.brush_preview_png("LOCAL", "", "Brush/Nobody") is None


@pytest.mark.parametrize("names", [["Other"], ["X"]])
def test_load_reads_only_the_requested_brush(monkeypatch, names):
    linked = types.SimpleNamespace(brushes=[])
    brush = types.SimpleNamespace(preview=_Preview(1, 1, [1.0] * 4))

    @contextlib.contextmanager
    def load(path, link, assets_only):
        yield types.SimpleNamespace(brushes=names), linked
        assert linked.brushes in ([], ["X"])
        linked.brushes = [brush for _ in linked.brushes]

    temp = types.SimpleNamespace(libraries=types.SimpleNamespace(load=load))
    data = types.SimpleNamespace(temp_data=lambda: contextlib.nullcontext(temp))
    monkeypatch.setitem(sys.modules, "bpy", types.SimpleNamespace(data=data))
    exists, png = br._load_key_preview("/a.blend", "X")
    assert exists is (names == ["X"])
    assert (png is not None) is exists


# --- Op ---------------------------------------------------------------------------


@pytest.mark.parametrize(("params", "code"), [
    ({}, 400),
    ({"asset_library_type": "CUSTOM"}, 400),
    ({"relative_asset_identifier": "a.blend/Brush/X"}, 400),
    ({"asset_library_type": "NOPE", "relative_asset_identifier": "a.blend/Brush/X"}, 400),
    ({"asset_library_type": "CUSTOM", "relative_asset_identifier": 3}, 400),
    ({"asset_library_type": "CUSTOM", "relative_asset_identifier": "a.blend/Brush/Missing"}, 404),
    ({"asset_library_type": "CUSTOM", "relative_asset_identifier": "a.blend/Brush/X"}, 200),
])
def test_op_codes(library, params, code):
    result = query_state.query_brush_preview(params, HandlerContext())
    assert result["code"] == code
    if code == 200:
        assert result["result"] == {"preview": br.png_data_url(b"1"), "size": 144}
