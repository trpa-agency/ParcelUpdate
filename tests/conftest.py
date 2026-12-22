"""Fixtures that build a small file geodatabase standing in for SDE."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SPATIAL_REFERENCE = 26910

# The 23 genealogy columns in table order, with the real table's types.
GENEALOGY_FIELD_TYPES: list[tuple[str, str]] = [
    ("event_id", "TEXT"),
    ("apn_old", "TEXT"),
    ("apn_new", "TEXT"),
    ("apn_old_raw", "TEXT"),
    ("apn_new_raw", "TEXT"),
    ("county", "TEXT"),
    ("is_el_dorado", "LONG"),
    ("change_year", "DOUBLE"),
    ("change_date", "TEXT"),
    ("event_type", "TEXT"),
    ("n_parents", "DOUBLE"),
    ("n_children", "DOUBLE"),
    ("is_primary", "LONG"),
    ("overlap_pct", "TEXT"),
    ("source", "TEXT"),
    ("source_priority", "LONG"),
    ("confidence", "TEXT"),
    ("verified", "LONG"),
    ("notes", "TEXT"),
    ("added_date", "DATE"),
    ("in_fc_old", "LONG"),
    ("in_fc_new", "LONG"),
    ("lost_apn", "LONG"),
]


def _add_fields(table: str, fields: list[tuple[str, str]]) -> None:
    import arcpy

    # One call: AddField costs over a second per field.
    if fields:
        arcpy.management.AddFields(table, [[name, type_] for name, type_ in fields])


def _make_fc(gdb: str, name: str, fields: list[tuple[str, str]], rows: list[tuple]) -> str:
    """Polygon feature class; each row is (xmin, ymin, xmax, ymax, *attributes)."""
    import arcpy

    spatial_reference = arcpy.SpatialReference(SPATIAL_REFERENCE)
    fc = arcpy.management.CreateFeatureclass(
        gdb, name, "POLYGON", spatial_reference=spatial_reference)[0]
    _add_fields(fc, fields)
    with arcpy.da.InsertCursor(fc, ["SHAPE@"] + [f[0] for f in fields]) as cursor:
        for xmin, ymin, xmax, ymax, *values in rows:
            corners = [(xmin, ymin), (xmin, ymax), (xmax, ymax), (xmax, ymin), (xmin, ymin)]
            ring = arcpy.Array([arcpy.Point(x, y) for x, y in corners])
            cursor.insertRow([arcpy.Polygon(ring, spatial_reference)] + values)
    return fc


def _make_table(gdb: str, name: str, fields: list[tuple[str, str]], rows: list[tuple]) -> str:
    """Non-spatial table; each row holds the attribute values in field order."""
    import arcpy

    table = arcpy.management.CreateTable(gdb, name)[0]
    _add_fields(table, fields)
    with arcpy.da.InsertCursor(table, [f[0] for f in fields]) as cursor:
        for row in rows:
            cursor.insertRow(row)
    return table


@pytest.fixture
def gdb(tmp_path) -> str:
    import arcpy

    return arcpy.management.CreateFileGDB(str(tmp_path), "fixture.gdb")[0]


@pytest.fixture
def make_fc():
    return _make_fc


@pytest.fixture
def make_table():
    return _make_table
