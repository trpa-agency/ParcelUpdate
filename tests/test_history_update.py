import datetime as dt
import pathlib
import types
import arcpy, pandas as pd, pytest
import parcel_history_lib as lib
import Parcel_History_Attributed_Update as hu
from conftest import GENEALOGY_FIELD_TYPES

TEXT = ["APN", "COUNTY", "JURISDICTION", "REGIONAL_LANDUSE", "PLAN_ID", "PLAN_NAME", "ZONING_ID",
        "ZONING_DESCRIPTION", "TOWN_CENTER", "LOCATION_TO_TOWNCENTER", "APO_ADDRESS", "OWNERSHIP_TYPE",
        "COUNTY_LANDUSE_DESCRIPTION", "EXISTING_LANDUSE", "YEAR_BUILT"]
NUM = [("WITHIN_TRPA_BNDY", "SHORT"), ("PARCEL_ACRES", "DOUBLE"), ("PARCEL_SQFT", "DOUBLE"),
       ("WITHIN_BONUSUNIT_BNDY", "SHORT"), ("PPNO", "DOUBLE"), ("AS_SUM", "LONG"), ("TAX_SUM", "LONG")]
MASTER_FIELDS = [(f, "TEXT") for f in TEXT] + NUM
HIST_FIELDS = MASTER_FIELDS + [("YEAR", "LONG"), ("TAZ", "DOUBLE"), ("Residential_Units", "LONG"),
                               ("TouristAccommodation_Units", "LONG"), ("CommercialFloorArea_SqFt", "DOUBLE"),
                               ("Assessor_Units", "LONG")]

def master_row(x, apn, county="Washoe County", juris="WA", address="1 Main St"):
    vals = {f: None for f, _ in MASTER_FIELDS}
    vals.update(APN=apn, COUNTY=county, JURISDICTION=juris, APO_ADDRESS=address, PLAN_ID="P1",
                WITHIN_TRPA_BNDY=1, PARCEL_ACRES=0.02, PARCEL_SQFT=1076.0)
    return (x, 0, x + 10, 10, *[vals[f] for f, _ in MASTER_FIELDS])

def hist_row(x, apn, year, res, tau, cfa):
    vals = {f: None for f, _ in HIST_FIELDS}
    vals.update(APN=apn, COUNTY="WA", JURISDICTION="WA", YEAR=year, Residential_Units=res,
                TouristAccommodation_Units=tau, CommercialFloorArea_SqFt=cfa)
    return (x, 0, x + 10, 10, *[vals[f] for f, _ in HIST_FIELDS])

@pytest.fixture
def world(gdb, make_fc, make_table, tmp_path):
    """2025: K (1 unit, kept), S (4 units, split into S1 and S2), Z (0 units, gone), old 2024 row for K."""
    hist = make_fc(gdb, "Parcel_History_Attributed", HIST_FIELDS,
                   [hist_row(0, "K", 2025, 1, 0, 0.0), hist_row(20, "S", 2025, 4, 2, 1200.0),
                    hist_row(60, "Z", 2025, 0, 0, 0.0), hist_row(0, "K", 2024, 9, 9, 9.0)])
    master = make_fc(gdb, "Parcel_Master", MASTER_FIELDS,
                     [master_row(0, "K"), master_row(20, "S1"), master_row(30, "S2"),
                      master_row(500, "FAR", county="City of South Lake Tahoe", juris="City of South Lake Tahoe")])
    taz = make_fc(gdb, "TAZ_src", [("TAZ", "DOUBLE")], [(-5, -5, 100, 15, 369.0)])
    make_table(gdb, "Tahoe_APN_Genealogy", GENEALOGY_FIELD_TYPES, [])
    with arcpy.da.InsertCursor(gdb + "/Tahoe_APN_Genealogy",
                               ["apn_old", "apn_new", "source", "event_type", "is_primary"]) as cur:
        cur.insertRow(("S", "S1", "PARCEL_UPDATE", "split", 1))
        cur.insertRow(("S", "S2", "PARCEL_UPDATE", "split", 0))
    return {"PARCEL_MASTER": master, "HISTORY_ATTRIBUTED": hist, "TABULAR_SDE": gdb, "TAZ_SOURCE": taz,
            "SCRATCH_GDB": gdb, "OUT_DIR": str(tmp_path / "outputs")}

def staged(world):
    fc = world["SCRATCH_GDB"] + "/Parcel_History_Attributed_2026_staged"
    f = ["APN", "YEAR", "COUNTY", "JURISDICTION", "TAZ", "Residential_Units", "TouristAccommodation_Units",
         "CommercialFloorArea_SqFt", "APO_ADDRESS", "Assessor_Units"]
    return {r[0]: r[1:] for r in arcpy.da.SearchCursor(fc, f)}

def out_csv(world, stem):
    return pd.read_csv(next(pathlib.Path(world["OUT_DIR"]).glob(stem + "_*.csv")), dtype=str)

def test_dry_run_stages_rows_and_carries_same_apn_units(world):
    result = hu.run(write=False, paths=world)
    s = staged(world)
    assert result["rows_staged"] == 4 and result["written"] is False
    assert s["K"] == (2026, "WA", "WA", 369.0, 1, 0, 0.0, "1 Main St", None)
    assert s["S1"][4:7] == (0, 0, 0.0) and s["S2"][4:7] == (0, 0, 0.0)

def test_county_names_become_codes_and_far_parcel_has_null_taz(world):
    hu.run(write=False, paths=world)
    assert staged(world)["FAR"][1:4] == ("EL", "CSLT", None)

def test_previous_years_are_untouched(world):
    before = sorted(arcpy.da.SearchCursor(world["HISTORY_ATTRIBUTED"], ["APN", "YEAR", "Residential_Units"]))
    hu.run(write=False, paths=world)
    assert sorted(arcpy.da.SearchCursor(world["HISTORY_ATTRIBUTED"], ["APN", "YEAR", "Residential_Units"])) == before

def test_review_lists(world):
    result = hu.run(write=False, paths=world)
    new = out_csv(world, "new_apns_2026")
    assert sorted(zip(new.apn_new, new.source)) == [("FAR", "NONE"), ("S1", "PARCEL_UPDATE"), ("S2", "PARCEL_UPDATE")]
    assert new.set_index("apn_new").loc["S1", "res_prev"] == "4"
    ret = out_csv(world, "retired_2025_apns_with_units")
    assert sorted(set(ret.apn_old)) == ["S"]                     # Z had no units
    assert (result["new_apn"], result["retired_apn"], result["retired_with_units"]) == (3, 2, 1)

def test_qa_balance_is_zero(world):
    result = hu.run(write=False, paths=world)
    qa = out_csv(world, "qa_summary").set_index("metric").value
    assert result["balance"] == (0, 0, 0.0) and result["blocking"] == []
    assert (qa["res_previous_year"], qa["res_staged"], qa["res_retired"], qa["res_balance"]) == ("5", "1", "4", "0")
    assert (qa["rows_master"], qa["rows_staged"], qa["null_taz"]) == ("4", "4", "1")

def test_stage_reports_unmapped_codes(world, make_fc):
    world["PARCEL_MASTER"] = make_fc(world["SCRATCH_GDB"], "Parcel_Master_bad", MASTER_FIELDS,
                                     [master_row(0, "K", county="Alpine", juris="Alpine")])
    result = hu.run(write=False, paths=world)
    assert any("Alpine" in b for b in result["blocking"])

def test_assessor_fields_can_be_turned_off(world, monkeypatch):
    monkeypatch.setattr(hu, "COPY_ASSESSOR_FIELDS", False)
    hu.run(write=False, paths=world)
    assert staged(world)["K"][7] is None                          # APO_ADDRESS left null

def test_missing_source_field_stops_with_its_name(world, gdb, make_fc):
    world["PARCEL_MASTER"] = make_fc(gdb, "Parcel_Master_thin", [("APN", "TEXT")], [(0, 0, 10, 10, "K")])
    with pytest.raises(SystemExit) as e:
        hu.run(write=False, paths=world)
    assert "PLAN_ID" in str(e.value)

def count(fc, year):
    return sum(1 for _ in arcpy.da.SearchCursor(fc, ["APN"], f"YEAR = {year}"))

def test_write_inserts_staged_rows_into_target(world):
    world["WRITE_TARGET"] = world["HISTORY_ATTRIBUTED"]
    result = hu.run(write=True, paths=world)
    assert result["written"] is True and count(world["HISTORY_ATTRIBUTED"], 2026) == 4
    assert count(world["HISTORY_ATTRIBUTED"], 2025) == 3 and count(world["HISTORY_ATTRIBUTED"], 2024) == 1
    row = next(arcpy.da.SearchCursor(world["HISTORY_ATTRIBUTED"],
               ["Residential_Units", "TAZ", "SHAPE@AREA"], "YEAR = 2026 AND APN = 'K'"))
    assert row == (1, 369.0, 100.0)

def test_year_rows_exist_blocks(world):
    world["WRITE_TARGET"] = world["HISTORY_ATTRIBUTED"]
    hu.run(write=True, paths=world)
    with pytest.raises(SystemExit) as e:
        hu.run(write=True, paths=world)
    assert "2026" in str(e.value) and count(world["HISTORY_ATTRIBUTED"], 2026) == 4

def test_blocking_issue_stops_write(world, make_fc):
    world["WRITE_TARGET"] = world["HISTORY_ATTRIBUTED"]
    world["PARCEL_MASTER"] = make_fc(world["SCRATCH_GDB"], "Parcel_Master_bad2", MASTER_FIELDS,
                                     [master_row(0, "K", county="Alpine", juris="Alpine")])
    with pytest.raises(SystemExit) as e:
        hu.run(write=True, paths=world)
    assert "Alpine" in str(e.value) and count(world["HISTORY_ATTRIBUTED"], 2026) == 0

def fake_versions(monkeypatch, names):
    """Stand in for every call create_edit_version could make to a real geodatabase
    or to passwords.txt. Creating or reading credentials fails the test by default.
    Returns the list of DeleteVersion calls."""
    def forbidden(*args, **kwargs):
        raise AssertionError("the version check must stop the run first")

    deleted = []
    monkeypatch.setattr(arcpy.da, "ListVersions",
                        lambda ws: [types.SimpleNamespace(name=n) for n in names])
    monkeypatch.setattr(arcpy.management, "CreateVersion", forbidden)
    monkeypatch.setattr(arcpy.management, "CreateDatabaseConnection", forbidden)
    monkeypatch.setattr(arcpy.management, "DeleteVersion", lambda *a, **k: deleted.append(a))
    monkeypatch.setattr(hu, "load_credentials", forbidden)
    return deleted

def test_existing_version_is_never_deleted(monkeypatch):
    deleted = fake_versions(monkeypatch, ["SDE.Parcel_History_Attributed_2026-12-31"])
    with pytest.raises(SystemExit) as e:
        hu.create_edit_version(dt.date(2026, 12, 31))
    assert "manual edits" in str(e.value) and deleted == []

def test_version_from_another_day_stops_run(monkeypatch):
    names = ["TRPA.parcel_history_attributed_2026-12-05", "SDE.DEFAULT",
             "SDE.Parcel_History_Attributed_2026-12-01"]
    deleted = fake_versions(monkeypatch, names)
    with pytest.raises(SystemExit) as e:
        hu.create_edit_version(dt.date(2026, 12, 31))
    message = str(e.value)
    assert names[0] in message and names[2] in message and "SDE.DEFAULT" not in message
    assert message.index(names[2]) < message.index(names[0])      # sorted
    assert "manual edits" in message and deleted == []

def test_unrelated_version_does_not_stop_run(monkeypatch, tmp_path):
    deleted = fake_versions(monkeypatch, ["SDE.Parcel_History_2026-12-01", "SDE.DEFAULT"])
    created, connections = [], []
    monkeypatch.setattr(hu, "CONNECTION_DIR", str(tmp_path))
    monkeypatch.setattr(hu, "load_credentials",
                        lambda path: {"sde_username": "test_user", "sde_password": "test_value"})
    monkeypatch.setattr(arcpy.management, "CreateVersion", lambda *a: created.append(a))
    monkeypatch.setattr(arcpy.management, "CreateDatabaseConnection",
                        lambda **k: connections.append(k))
    name, _ = hu.create_edit_version(dt.date(2026, 12, 31))
    assert name == "SDE.Parcel_History_Attributed_2026-12-31"
    assert [c[2] for c in created] == ["Parcel_History_Attributed_2026-12-31"]
    assert [c["version"] for c in connections] == [name] and deleted == []
