import datetime as dt
import pathlib, time
import arcpy, pandas as pd, pytest
import parcel_history_lib as lib
import Genealogy_Update as gu
from conftest import GENEALOGY_FIELD_TYPES as GEN_FIELDS

@pytest.fixture
def world(gdb, make_fc, make_table, tmp_path):
    """2025: A (renamed to A2), S (split into S1, S2), K (kept). L is only in Parcel_History."""
    hist = make_fc(gdb, "Parcel_History_Attributed", [("APN", "TEXT"), ("YEAR", "LONG"), ("COUNTY", "TEXT")],
                   [(0, 0, 10, 10, "A", 2025, "EL"), (20, 0, 40, 10, "S", 2025, "WA"),
                    (50, 0, 60, 10, "K", 2025, "WA"), (0, 0, 10, 10, "A", 2024, "EL")])
    ph = make_fc(gdb, "Parcel_History", [("APN", "TEXT")], [(70, 0, 80, 10, "L")])
    master = make_fc(gdb, "Parcel_Master", [("APN", "TEXT")],
                     [(0, 0, 10, 10, "A2"), (20, 0, 32, 10, "S1"), (32, 0, 40, 10, "S2"),
                      (50, 0, 60, 10, "K"), (70, 0, 80, 10, "L2"), (200, 200, 210, 210, "NEWLAND")])
    make_table(gdb, "Parcel_APN_NewOld", [("APN", "TEXT"), ("Status", "TEXT"), ("DiscoveryDate", "DATE")],
               [("A", "Old APN", dt.datetime(2026, 4, 20)), ("A2", "New APN", dt.datetime(2026, 4, 20)),
                ("L", "Old APN", dt.datetime(2026, 9, 2)), ("L2", "New APN", dt.datetime(2026, 9, 2))])
    make_table(gdb, "Tahoe_APN_Genealogy", GEN_FIELDS, [])
    return {"PARCEL_MASTER": master, "HISTORY_ATTRIBUTED": hist, "PARCEL_HISTORY": ph,
            "TABULAR_SDE": gdb, "SCRATCH_GDB": gdb, "OUT_DIR": str(tmp_path / "outputs")}

def table_pairs(paths):
    t = paths["TABULAR_SDE"] + "/Tahoe_APN_Genealogy"
    return sorted(arcpy.da.SearchCursor(t, ["apn_old", "apn_new", "event_type", "is_primary", "change_date"]))

def test_compute_overlaps_shares(gdb, make_fc):
    old = make_fc(gdb, "o", [("APN", "TEXT")], [(0, 0, 20, 10, "S")])
    new = make_fc(gdb, "n", [("APN", "TEXT")], [(0, 0, 12, 10, "S1"), (12, 0, 20, 10, "S2")])
    df = gu.compute_overlaps(old, new).set_index("apn_new")
    assert df.loc["S1", "share_old"] == pytest.approx(0.6) and df.loc["S1", "share_new"] == pytest.approx(1.0)
    assert df.loc["S2", "share_old"] == pytest.approx(0.4)

def test_stacked_duplicates_do_not_make_a_pair(gdb, make_fc):
    old = make_fc(gdb, "o", [("APN", "TEXT")], [(0, 0, 10, 10, "S"), (0, 0, 10, 10, "S")])
    new = make_fc(gdb, "n", [("APN", "TEXT")], [(7, 0, 17, 10, "S1")])
    df = gu.compute_overlaps(old, new)
    assert df.share_old.tolist() == pytest.approx([0.3]) and df.share_new.tolist() == pytest.approx([0.3])
    assert lib.filter_pairs(df, gu.OVERLAP_THRESHOLD).empty

def test_second_write_keeps_first_files(world):
    out = pathlib.Path(world["OUT_DIR"])
    gu.run(write=True, paths=world)
    first_backup = next(out.glob("genealogy_table_backup_*.csv"))
    first_contents = first_backup.read_bytes()

    # A second change turns up later the same day: M becomes M2.
    with arcpy.da.SearchCursor(world["PARCEL_HISTORY"], ["SHAPE@"]) as cursor:
        shape = arcpy.Polygon(arcpy.Array([arcpy.Point(x, y) for x, y in
                              [(100, 0), (100, 10), (110, 10), (110, 0)]]),
                              next(cursor)[0].spatialReference)
    for fc, apn in ((world["PARCEL_HISTORY"], "M"), (world["PARCEL_MASTER"], "M2")):
        with arcpy.da.InsertCursor(fc, ["SHAPE@", "APN"]) as cursor:
            cursor.insertRow([shape, apn])
    log_table = world["TABULAR_SDE"] + "/Parcel_APN_NewOld"
    with arcpy.da.InsertCursor(log_table, ["APN", "Status", "DiscoveryDate"]) as cursor:
        cursor.insertRow(["M", "Old APN", dt.datetime(2026, 10, 1)])

    time.sleep(1.1)  # file names are stamped to the second
    assert gu.run(write=True, paths=world)["pairs_added"] == 1
    assert gu.run(write=True, paths=world)["pairs_added"] == 0

    assert len(list(out.glob("genealogy_table_backup_*.csv"))) == 2
    written = sorted(out.glob("genealogy_new_pairs_*_written_*.csv"))
    assert [len(pd.read_csv(f)) for f in written] == [4, 1]
    assert first_backup.read_bytes() == first_contents

def test_dry_run_writes_csv_but_not_table(world):
    result = gu.run(write=False, paths=world)
    assert result["pairs_added"] == 4 and result["written"] is False
    assert table_pairs(world) == []
    csvs = sorted(p.name for p in __import__("pathlib").Path(world["OUT_DIR"]).iterdir())
    assert any(n.startswith("genealogy_new_pairs_") for n in csvs)
    assert any(n.startswith("genealogy_unpaired_") for n in csvs)

def test_write_appends_expected_pairs(world):
    gu.run(write=True, paths=world)
    assert table_pairs(world) == [
        ("A", "A2", "rename", 1, "2026-04-20"),
        ("L", "L2", "rename", 1, "2026-09-02"),        # geometry came from Parcel_History
        ("S", "S1", "split", 1, None),                 # found by comparison, not in the log
        ("S", "S2", "split", 0, None)]

def test_rerun_adds_nothing(world):
    gu.run(write=True, paths=world)
    second = gu.run(write=True, paths=world)
    assert second["pairs_added"] == 0 and len(table_pairs(world)) == 4

def test_unpaired_lists_new_land(world):
    gu.run(write=False, paths=world)
    f = next(__import__("pathlib").Path(world["OUT_DIR"]).glob("genealogy_unpaired_*.csv"))
    un = pd.read_csv(f, dtype=str)
    assert list(zip(un.apn, un.side)) == [("NEWLAND", "new")]

def test_backup_written_before_append(world):
    gu.run(write=True, paths=world)
    assert list(__import__("pathlib").Path(world["OUT_DIR"]).glob("genealogy_table_backup_*.csv"))

def test_resolve_table_lists_candidates(gdb, make_table):
    make_table(gdb, "Parcel_Genealogy_Other", [("x", "TEXT")], [])
    with pytest.raises(SystemExit) as e:
        gu.resolve_table(gdb, "Tahoe_APN_Genealogy", ["apn_old"])
    assert "Parcel_Genealogy_Other" in str(e.value)
