# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Operator param schema (`query.ops`): what it takes to draw the right field."""

from types import SimpleNamespace as NS

from blueberry.bridge.handlers._ops_query import read_op_params


def prop(identifier, type, **kw):
    base = dict(
        identifier=identifier,
        type=type,
        name=identifier.title(),
        description="",
        is_hidden=False,
        is_readonly=False,
        is_required=False,
        array_length=0,
        subtype="NONE",
        unit="NONE",
    )
    base.update(kw)
    return NS(**base)


def rna(*props):
    return NS(properties=[prop("rna_type", "POINTER"), *props])


def test_number_with_bounds_unit_and_default():
    p = read_op_params(
        rna(
            prop(
                "offset",
                "FLOAT",
                hard_min=0.0,
                hard_max=1e6,
                soft_min=0.0,
                soft_max=1.0,
                step=1.0,
                precision=3,
                default=0.0,
                subtype="DISTANCE",
                unit="LENGTH",
            )
        )
    )["offset"]
    assert p["type"] == "float" and p["label"] == "Offset"
    assert (p["min"], p["max"], p["soft_max"], p["precision"]) == (0.0, 1e6, 1.0, 3)
    assert (p["subtype"], p["unit"], p["default"]) == ("DISTANCE", "LENGTH", 0.0)


def test_int_array_and_boolean():
    params = read_op_params(
        rna(
            prop(
                "value",
                "FLOAT",
                array_length=3,
                default_array=[0, 0, 1],
                hard_min=-1,
                hard_max=1,
                soft_min=-1,
                soft_max=1,
                step=1,
                precision=2,
            ),
            prop(
                "segments",
                "INT",
                default=1,
                hard_min=1,
                hard_max=1000,
                soft_min=1,
                soft_max=100,
                step=1,
            ),
            prop("loop_slide", "BOOLEAN", default=True),
        )
    )
    assert params["value"]["array_length"] == 3 and params["value"]["default"] == [0.0, 0.0, 1.0]
    assert params["segments"]["default"] == 1 and "precision" not in params["segments"]
    assert params["loop_slide"]["default"] is True


def test_enum_with_labels_and_flag():
    items = [
        NS(identifier="EDGES", name="Edges", description="Affect edges"),
        NS(identifier="VERTICES", name="Vertices", description=""),
    ]
    params = read_op_params(
        rna(
            prop("affect", "ENUM", enum_items=items, is_enum_flag=False, default="EDGES"),
            prop(
                "types",
                "ENUM",
                enum_items=items,
                is_enum_flag=True,
                default_flag={"VERTICES", "EDGES"},
            ),
        )
    )
    assert params["affect"]["enum"] == ["EDGES", "VERTICES"]
    assert params["affect"]["enum_items"][0] == {
        "id": "EDGES",
        "label": "Edges",
        "description": "Affect edges",
    }
    assert params["affect"]["default"] == "EDGES" and "enum_flag" not in params["affect"]
    assert params["types"]["enum_flag"] is True and params["types"]["default"] == [
        "EDGES",
        "VERTICES",
    ]


def test_hidden_and_read_only_ignored():
    params = read_op_params(
        rna(prop("hidden", "INT", is_hidden=True), prop("ro", "INT", is_readonly=True))
    )
    assert params == {}
