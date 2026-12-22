# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""“Add to deck”: pure validation and deck_slots / deck_add exchange with a client."""

from __future__ import annotations

import json
import threading
import time

from blueberry.tests._ws_client import connect, masked, messages, running
from blueberry.transport import deck, ws_framing


def _send(s, message: dict) -> None:
    s.sendall(masked(ws_framing.OP_TEXT, json.dumps(message).encode()))


def _until(s, buf: bytearray, predicate, timeout: float = 1.0) -> list[dict]:
    got: list[dict] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        got += messages(s, buf, min(deadline, time.monotonic() + 0.05))
        if predicate(got):
            return got
    raise AssertionError(f"condition never met: {got}")


def _wait(predicate, timeout: float = 1.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition never met")
        time.sleep(0.01)


def _in_thread(fn):  # noqa: ANN001, ANN202
    """`fn()` on another thread (Blender's “main thread”); .result() waits."""
    box: dict = {}
    thread = threading.Thread(target=lambda: box.setdefault("r", fn()))
    thread.start()

    class _R:
        @staticmethod
        def result() -> dict:
            thread.join(5)
            return box["r"]

    return _R


# --- pure ----------------------------------------------------------------------


def test_valid_slots_and_duplicates_ignored() -> None:
    slots = deck.parse_slots([
        {"id": "a", "free": True, "label": "x" * 100, "page": 2},
        {"id": "a", "free": False},
        {"id": "b", "free": False, "label": "Bevel"},
    ])
    assert slots == [
        {"id": "a", "free": True, "label": "x" * deck.MAX_LABEL, "page": 2},
        {"id": "b", "free": False, "label": "Bevel"},
    ]
    assert deck.parse_slots([{"id": "a"}]) is None
    assert deck.parse_slots("a") is None
    assert deck.parse_slots([{"id": "", "free": True}]) is None


def test_content_validated_per_kind() -> None:
    payload = {"idname": "mesh.bevel", "args": {"segments": 3}}
    item, err = deck.build_item("operator", "Bevel", payload)
    assert err is None and item == {"kind": "operator", "label": "Bevel", "payload": payload}
    menu, _ = deck.build_item("menu", "Add", {"idname": "VIEW3D_MT_add"}, icon="add")
    assert menu is not None and menu["icon"] == "add"
    assert deck.build_item("brush_asset", "Clay", {"asset_library_type": "ESSENTIALS"})[1]
    assert deck.build_item("nope", "x", {})[1].startswith("kind")
    assert deck.build_item("tool", " ", {"idname": "builtin.move"})[1] == "label required"
    assert deck.build_item("operator", "x", {"idname": "a.b", "args": []})[1]


def test_client_choice() -> None:
    a = [{"id": "a1", "free": False}]
    b = [{"id": "b1", "free": True}]
    assert deck.pick_client([], None) == (None, "no Stream Deck plugin connected")
    assert deck.pick_client([("A", a), ("B", b)], None) == ("B", None)
    assert deck.pick_client([("A", a), ("B", b)], "a1") == ("A", None)
    assert deck.pick_client([("A", a)], None)[1] == "no free slot on the deck"
    assert deck.pick_client([("A", a)], "zz")[1] == "unknown slot: zz"


# --- integration ---------------------------------------------------------------

_ITEM = {"kind": "operator", "label": "Bevel", "payload": {"idname": "mesh.bevel", "args": {}}}


def test_no_plugin_clear_error_without_exception() -> None:
    with running() as transport:
        result = transport.deck_add(_ITEM)
        assert result["code"] == 503 and result["error"] == "no Stream Deck plugin connected"
        assert transport.deck_slots == ()


def test_slots_announced_then_deck_add_acknowledged() -> None:
    with running() as transport:
        s, buf = connect(transport.port), bytearray()
        _until(s, buf, lambda m: any(x["type"] == "welcome" for x in m))
        _send(s, {"type": "deck_slots", "id": 1, "slots": [
            {"id": "ctx-1", "free": False, "label": "Bevel", "page": 0},
            {"id": "ctx-2", "free": True},
        ]})
        got = _until(s, buf, lambda m: any(x["type"] == "result" for x in m))
        assert got[-1] == {"type": "result", "id": 1, "op": "deck_slots", "status": "ok",
                           "code": 200, "result": {"slots": 2}}
        _wait(lambda: len(transport.deck_slots) == 2)
        assert transport.deck_slots[1] == {"id": "ctx-2", "free": True}

        pending = _in_thread(lambda: transport.deck_add(_ITEM))
        got = _until(s, buf, lambda m: any(x["type"] == "deck_add" for x in m))
        sent = next(x for x in got if x["type"] == "deck_add")
        assert sent["slot"] is None and sent["kind"] == "operator"
        assert sent["payload"] == {"idname": "mesh.bevel", "args": {}}
        _send(s, {"type": "result", "id": sent["id"], "status": "ok", "code": 200,
                  "result": {"slot": "ctx-2"}})
        result = pending.result()
        assert result["status"] == "ok" and result["result"] == {"slot": "ctx-2"}
        s.close()
        _wait(lambda: transport.deck_slots == ())


def test_profile_install_is_acknowledged_by_the_plugin() -> None:
    with running() as transport:
        assert transport.profile_install("/a", [0])["code"] == 503
        s, buf = connect(transport.port), bytearray()
        _send(s, {"type": "deck_slots", "id": 1, "slots": []})
        _wait(lambda: bool(transport._announced()))
        pending = _in_thread(lambda: transport.profile_install("/a.streamDeckProfile", [0, 2]))
        got = _until(s, buf, lambda m: any(x["type"] == "profile_install" for x in m))
        sent = next(x for x in got if x["type"] == "profile_install")
        assert (sent["file"], sent["pages"]) == ("/a.streamDeckProfile", [0, 2])
        _send(s, {"type": "result", "id": sent["id"], "status": "error", "code": 500,
                  "error": "no page to install"})
        assert pending.result() == {"op": "profile_install", "status": "error", "code": 500,
                                    "error": "no page to install"}


def test_plugin_settings_are_read_and_changed_through_the_plugin() -> None:
    with running() as transport:
        assert transport.plugin_settings()["code"] == 503
        assert not transport.plugin_connected
        s, buf = connect(transport.port), bytearray()
        _send(s, {"type": "deck_slots", "id": 1, "slots": []})
        _wait(lambda: transport.plugin_connected)
        pending = _in_thread(lambda: transport.plugin_settings({"pages_off": {"A": [2]}}))
        got = _until(s, buf, lambda m: any(x["type"] == "plugin_settings" for x in m))
        sent = next(x for x in got if x["type"] == "plugin_settings")
        assert sent["set"] == {"pages_off": {"A": [2]}}
        state = {"host": "elgato", "decks": [], "globals": {"pages_off": {"A": [2]}}}
        _send(s, {"type": "result", "id": sent["id"], "status": "ok", "code": 0, "result": state})
        assert pending.result()["result"] == state
        pending = _in_thread(lambda: transport.plugin_settings())
        got = _until(s, buf, lambda m: any(x["type"] == "plugin_settings" for x in m))
        sent = next(x for x in got if x["type"] == "plugin_settings")
        assert "set" not in sent
        _send(s, {"type": "result", "id": sent["id"], "status": "ok", "code": 0, "result": {}})
        assert pending.result()["status"] == "ok"
        s.close()


def test_silent_plugin_504_and_full_409() -> None:
    with running() as transport:
        s = connect(transport.port)
        _send(s, {"type": "deck_slots", "id": 1, "slots": [{"id": "x", "free": True}]})
        _wait(lambda: len(transport.deck_slots) == 1)
        result = transport.deck_add(_ITEM, timeout=0.2)
        assert result["code"] == 504
        _send(s, {"type": "deck_slots", "id": 2, "slots": [{"id": "x", "free": False}]})
        _wait(lambda: transport.deck_slots[0]["free"] is False)
        assert transport.deck_add(_ITEM)["code"] == 409
        assert transport.deck_add(_ITEM, slot="y")["code"] == 404
        s.close()


def test_invalid_slots_refused() -> None:
    with running() as transport:
        s, buf = connect(transport.port), bytearray()
        _send(s, {"type": "deck_slots", "id": 7, "slots": [{"id": 3}]})
        got = _until(s, buf, lambda m: any(x["type"] == "result" for x in m))
        assert got[-1]["code"] == 400
        assert transport.deck_slots == ()
        s.close()


def test_brushes_shipped_with_blender_have_no_library_identifier() -> None:
    draw = {
        "asset_library_type": "ESSENTIALS",
        "asset_library_identifier": "",
        "relative_asset_identifier": "brushes/essentials_brushes-mesh_sculpt.blend/Brush/Draw",
    }
    item, problem = deck.build_item("brush_asset", "Draw", draw)
    assert problem is None
    assert item is not None and item["payload"] == draw
    _, problem = deck.build_item("brush_asset", "Draw", {**draw, "asset_library_type": "CUSTOM"})
    assert problem == "payload (brush_asset): asset_library_identifier required"
    _, problem = deck.build_item("brush_asset", "Draw", {**draw, "asset_library_identifier": 3})
    assert problem is not None


def test_asset_kinds_need_a_reference() -> None:
    for kind, folder in (("material", "Material"), ("object", "Object"),
                         ("node_group", "NodeTree")):
        payload = {
            "asset_library_type": "CUSTOM",
            "asset_library_identifier": "Mine",
            "relative_asset_identifier": f"props.blend/{folder}/Red",
        }
        item, problem = deck.build_item(kind, "Red", payload)
        assert problem is None and item is not None and item["payload"] == payload
        assert deck.build_item(kind, "Red", {"asset_library_type": "LOCAL"})[1]
        _, problem = deck.build_item(kind, "Red", {**payload, "asset_library_identifier": ""})
        assert problem == f"payload ({kind}): asset_library_identifier required"


def test_one_deck_one_unnamed_group() -> None:
    slots = deck.parse_slots([
        {"id": "a", "free": True},
        {"id": "b", "free": False, "label": "Bevel", "page": 2},
        {"id": "c", "free": True, "deck": " "},
    ])
    assert slots is not None
    assert [(name, [text for text, _ in group]) for name, group in deck.slot_groups(tuple(slots))] \
        == [("", ["Slot 1", "Bevel · page 2 (replace)", "Slot 3"])]
    assert deck.slot_groups(()) == []


def test_several_decks_group_their_slots() -> None:
    slots = deck.parse_slots([
        {"id": "a", "free": True, "deck": "Stream Deck XL"},
        {"id": "b", "free": False, "label": "Bevel", "deck": "Stream Deck Mini"},
        {"id": "c", "free": True, "deck": "Stream Deck Mini"},
    ])
    assert slots is not None
    groups = deck.slot_groups(tuple(slots))
    assert [(name, [(text, s["id"]) for text, s in group]) for name, group in groups] == [
        ("Stream Deck XL", [("Slot 1", "a")]),
        ("Stream Deck Mini", [("Bevel (replace)", "b"), ("Slot 2", "c")]),
    ]
