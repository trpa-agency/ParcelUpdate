import datetime as dt
import logging
import os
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
ATTRIBUTE_FIELDS = [(f, "TEXT") for f in TEXT] + NUM
MASTER_FIELDS = ATTRIBUTE_FIELDS + [("UNITS", "TEXT")]   # the assessor's unit count is text
HIST_FIELDS = ATTRIBUTE_FIELDS + [("YEAR", "LONG"), ("TAZ", "DOUBLE"), ("Residential_Units", "LONG"),
                               ("TouristAccommodation_Units", "LONG"), ("CommercialFloorArea_SqFt", "DOUBLE"),
                               ("Assessor_Units", "LONG")]

def master_row(x, apn, county="Washoe County", juris="WA", address="1 Main St", units=None):
    vals = {f: None for f, _ in MASTER_FIELDS}
    vals.update(APN=apn, COUNTY=county, JURISDICTION=juris, APO_ADDRESS=address, PLAN_ID="P1", UNITS=units,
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
    fc = world["SCRATCH_GDB"] + "/Parcel_Development_History_2026_staged"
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

def test_staging_layer_is_built_without_a_template(world, monkeypatch):
    # On the server CreateFeatureclass rejects the history layer as a template (ERROR 000732).
    real = arcpy.management.CreateFeatureclass
    def no_template(*args, **kwargs):
        assert len(args) <= 3 and "template" not in kwargs
        return real(*args, **kwargs)
    monkeypatch.setattr(arcpy.management, "CreateFeatureclass", no_template)
    hu.run(write=False, paths=world)
    fc = world["SCRATCH_GDB"] + "/Parcel_Development_History_2026_staged"
    staged_fields = {f.name: (f.type, f.length) for f in arcpy.ListFields(fc)}
    for f in arcpy.ListFields(world["HISTORY_ATTRIBUTED"]):
        if f.type not in ("OID", "Geometry") and f.editable:
            assert staged_fields[f.name] == (f.type, f.length)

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

def test_assessor_units_come_from_master_units(world, make_fc, caplog):
    world["PARCEL_MASTER"] = make_fc(
        world["SCRATCH_GDB"], "Parcel_Master_units", MASTER_FIELDS,
        [master_row(0, "K", units="3"), master_row(20, "S1", units="N/A"),
         master_row(30, "S2", units="x2"), master_row(500, "FAR", units="0")])
    with caplog.at_level(logging.WARNING):
        hu.run(write=False, paths=world)
    s = staged(world)
    assert [s[apn][8] for apn in ("K", "S1", "S2", "FAR")] == [3, None, None, 0]
    qa = out_csv(world, "qa_summary").set_index("metric").value
    assert qa["unreadable_assessor_units_values"] == "x2" and "x2" in caplog.text
    assert (qa["filled_APN"], qa["filled_Assessor_Units"], qa["filled_TAZ"]) == ("4", "2", "3")
    assert (qa["filled_APO_ADDRESS"], qa["filled_TOWN_CENTER"]) == ("4", "0")

def test_assessor_units_stay_null_when_assessor_fields_are_off(world, make_fc, monkeypatch):
    monkeypatch.setattr(hu, "COPY_ASSESSOR_FIELDS", False)
    # Parcel_Master does not need a UNITS field when the assessor fields are off.
    world["PARCEL_MASTER"] = make_fc(world["SCRATCH_GDB"], "Parcel_Master_no_units", ATTRIBUTE_FIELDS,
                                     [master_row(0, "K")[:-1]])
    hu.run(write=False, paths=world)
    assert staged(world)["K"][8] is None
    assert "filled_Assessor_Units" not in set(out_csv(world, "qa_summary").metric)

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
    assert result["rows_inserted"] == 4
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

def test_dry_run_reports_fractional_duplicate_and_existing_rows(world, make_fc):
    fields = [(f, "DOUBLE") if f == "Residential_Units" else (f, t) for f, t in HIST_FIELDS]
    world["HISTORY_ATTRIBUTED"] = make_fc(
        world["SCRATCH_GDB"], "History_bad", fields,
        [hist_row(0, "K", 2025, 1.5, 0, 0.0), hist_row(0, "K", 2025, 1, 0, 0.0), hist_row(0, "K", 2026, 1, 0, 0.0)])
    result = hu.run(write=False, paths=world)
    text = " ".join(result["blocking"])
    assert "1 rows for 2025 have" in text and "more than once in 2025: K" in text
    assert "already has 1 rows for 2026" in text and result["written"] is False
    metrics = out_csv(world, "qa_summary").set_index("metric").value
    assert metrics["rows_existing_year"] == "1"

def test_no_previous_year_rows_blocks(world):
    with arcpy.da.UpdateCursor(world["HISTORY_ATTRIBUTED"], ["YEAR"], "YEAR = 2025") as cursor:
        for _ in cursor:
            cursor.deleteRow()
    result = hu.run(write=False, paths=world)
    assert any("no rows for 2025" in b for b in result["blocking"])

def test_duplicate_and_blank_apns_in_master(world, make_fc, caplog):
    def sized(apn, width):
        return (20, 0, 20 + width, 10, *master_row(20, apn)[4:])
    world["PARCEL_MASTER"] = make_fc(world["SCRATCH_GDB"], "Parcel_Master_dup", MASTER_FIELDS,
                                     [sized("S", 5), sized("S", 20), sized("  ", 10)])
    with caplog.at_level(logging.WARNING):
        result = hu.run(write=False, paths=world)
    fc = world["SCRATCH_GDB"] + "/Parcel_Development_History_2026_staged"
    rows = sorted(arcpy.da.SearchCursor(fc, ["SHAPE@AREA", "Residential_Units", "TouristAccommodation_Units"],
                                        "APN = 'S'"))
    assert rows == [(50.0, 0, 0), (200.0, 4, 2)]          # the larger polygon holds the units
    qa = out_csv(world, "qa_summary").set_index("metric").value
    assert (qa["duplicate_apn_master"], qa["null_apn"]) == ("1", "1")
    assert result["balance"] == (0, 0, 0.0)
    assert "more than once in Parcel_Master: S" in caplog.text

GOOD_METRICS = {"rows_previous_year": 61000, "rows_staged": 61500, "rows_master": 61500,
                "rows_existing_year": 0, "null_taz": 1000}

def blocking(balance=(0, 0, 0.0), fractional=0, unmapped=None, dup_prev=(), **metrics):
    return hu.find_blocking({**GOOD_METRICS, **metrics}, balance, fractional,
                            unmapped or {"county": [], "jurisdiction": []}, list(dup_prev))

@pytest.mark.parametrize("problem, words", [
    ({"rows_previous_year": 0}, ["no rows for 2025"]),
    ({"res_previous_year": 0, "tau_previous_year": 0, "cfa_previous_year": 0.0},
     ["no development units for 2025"]),
    ({"rows_staged": 0, "rows_master": 0}, ["No rows were staged"]),
    ({"rows_master": 61501}, ["61500", "61501"]),
    ({"rows_previous_year": 56499}, ["61500", "56499", "5000"]),
    ({"null_taz": 1001}, ["1001", "1000"]),
    ({"rows_existing_year": 7}, ["7 rows for 2026"]),
    ({"fractional": 3}, ["3 rows for 2025", "whole number"]),
    ({"balance": (1, 0, 0.0)}, ["residential 1"]),
    ({"unmapped": {"county": ["Alpine"], "jurisdiction": []}}, ["county", "Alpine"]),
    ({"dup_prev": [f"A{i:02d}" for i in range(12)]}, ["12 APNs", "A09", "and 2 more"]),
])
def test_find_blocking(problem, words):
    assert blocking() == [] and blocking(rows_previous_year=56500) == []
    assert blocking(res_previous_year=0, tau_previous_year=0, cfa_previous_year=5.0) == []
    text = " ".join(blocking(**problem))
    assert all(word in text for word in words) and "A10" not in text

def test_count_fractional():
    rows = [(1, 0, 10.5), (None, None, None), (2.0, 0.0, 0), (1.5, 0, 0), (0.5, 0.5, 0)]
    assert hu.count_fractional(rows) == 2                  # floor area may be fractional

@pytest.mark.parametrize("name, value", [
    ("YEAR", 2030), ("VECTOR_SDE", "other"), ("TABULAR_SDE", "other"),
    ("GENEALOGY_TABLE_NAME", "other"), ("HISTORY_LAYER", "other"), ("SCRATCH_GDB", "other"), ("SPATIAL_REFERENCE", 4326)])
def test_shared_constants_must_match(monkeypatch, name, value):
    hu.check_shared_constants()
    monkeypatch.setattr(hu, name, value)
    with pytest.raises(SystemExit) as e:
        hu.run(write=False)
    assert name in str(e.value) and str(value) in str(e.value)

def test_genealogy_table_is_resolved_before_the_slow_steps(monkeypatch):
    def not_found(*args):
        raise SystemExit("Table not found")
    monkeypatch.setattr(arcpy, "Exists", lambda path: True)
    monkeypatch.setattr(hu, "ensure_scratch_gdb", lambda path: None)
    monkeypatch.setattr(hu, "check_source_fields", lambda master, history: [])
    monkeypatch.setattr(hu, "resolve_table", not_found)
    monkeypatch.setattr(hu, "read_units", lambda *a: pytest.fail("a slow step ran first"))
    with pytest.raises(SystemExit, match="Table not found"):
        hu.run(write=False)

def test_input_warnings(monkeypatch, caplog):
    codes = {"master": 26910, "history": 3857}
    monkeypatch.setattr(arcpy, "Describe", lambda fc: types.SimpleNamespace(
        spatialReference=types.SimpleNamespace(factoryCode=codes[fc])))
    with caplog.at_level(logging.WARNING):
        hu.warn_spatial_reference("master", "history")
        hu.warn_genealogy_source(pd.DataFrame({"source": ["ACCELA", None]}))
    assert "Parcel_Development_History" in caplog.text and "3857" in caplog.text
    assert "Parcel_Master" not in caplog.text and "PARCEL_UPDATE" in caplog.text
    caplog.clear()
    hu.warn_genealogy_source(pd.DataFrame({"source": ["ACCELA", "PARCEL_UPDATE"]}))
    assert caplog.text == ""

@pytest.mark.parametrize("problems", [[], ["Problem one.", "Problem two."]])
def test_email_shows_blocking_problems_first(monkeypatch, problems):
    sent = []
    monkeypatch.setattr("sys.argv", ["Parcel_History_Attributed_Update.py"])
    monkeypatch.setattr(hu, "get_logger", lambda name: None)
    monkeypatch.setattr(hu, "run", lambda write: {"rows_staged": 4, "blocking": problems})
    monkeypatch.setattr(hu, "send_email", lambda subject, body, receiver: sent.append((subject, body)))
    hu.main()
    (subject, body), = sent
    if problems:
        assert "2 blocking" in subject and "succeeded" not in subject
        assert body.index("Problem one.") < body.index("Problem two.") < body.index("rows_staged")
    else:
        assert "succeeded" in subject and "blocking" not in subject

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
    deleted = fake_versions(monkeypatch, ["SDE.Parcel_Development_History_2026-12-31"])
    with pytest.raises(SystemExit) as e:
        hu.create_edit_version(dt.date(2026, 12, 31))
    assert "manual edits" in str(e.value) and deleted == []

def test_version_from_another_day_stops_run(monkeypatch):
    names = ["TRPA.parcel_development_history_2026-12-05", "SDE.DEFAULT",
             "SDE.Parcel_Development_History_2026-12-01"]
    deleted = fake_versions(monkeypatch, names)
    with pytest.raises(SystemExit) as e:
        hu.create_edit_version(dt.date(2026, 12, 31))
    message = str(e.value)
    assert names[0] in message and names[2] in message and "SDE.DEFAULT" not in message
    assert message.index(names[2]) < message.index(names[0])      # sorted
    assert "manual edits" in message and deleted == []

def fake_create(monkeypatch, tmp_path, names, owner="SDE", versioned=True, connected_to=None):
    """Let create_edit_version run to the end against fakes. A created version is
    added to names under owner. The connection file reports connected_to, or the
    version it was made for. Returns the CreateVersion and connection calls."""
    created, connections = [], []

    def create_version(*args):
        created.append(args)
        names.append(f"{owner}.{args[2]}")

    def describe(path):
        if path == hu.HISTORY_ATTRIBUTED:
            return types.SimpleNamespace(isVersioned=versioned)
        assert path == str(tmp_path / hu.CONNECTION_NAME)
        version = connections[-1]["version"] if connected_to is None else connected_to
        return types.SimpleNamespace(connectionProperties=types.SimpleNamespace(version=version))

    monkeypatch.setattr(hu, "CONNECTION_DIR", str(tmp_path))
    monkeypatch.setattr(hu, "load_credentials",
                        lambda path: {"sde_username": "test_user", "sde_password": "test_value"})
    monkeypatch.setattr(arcpy.management, "CreateVersion", create_version)
    monkeypatch.setattr(arcpy.management, "CreateDatabaseConnection",
                        lambda **k: connections.append(k))
    monkeypatch.setattr(arcpy, "Describe", describe)
    return created, connections

def test_unrelated_version_does_not_stop_run(monkeypatch, tmp_path):
    names = ["SDE.Parcel_History_Attributed_2026-12-23", "SDE.DEFAULT"]
    deleted = fake_versions(monkeypatch, names)
    created, connections = fake_create(monkeypatch, tmp_path, names)
    name, _ = hu.create_edit_version(dt.date(2026, 12, 31))
    assert name == "SDE.Parcel_Development_History_2026-12-31"
    assert [c[2] for c in created] == ["Parcel_Development_History_2026-12-31"]
    assert [c["version"] for c in connections] == [name] and deleted == []

RUN_DATE = dt.date(2026, 12, 31)
SHORT_NAME = "Parcel_Development_History_2026-12-31"

def test_version_name_comes_from_the_geodatabase(monkeypatch, tmp_path):
    names = ["SDE.DEFAULT"]
    fake_versions(monkeypatch, names)
    _, connections = fake_create(monkeypatch, tmp_path, names, owner="GIS")
    (tmp_path / hu.CONNECTION_NAME).write_text("stale")
    name, connection_file = hu.create_edit_version(RUN_DATE)
    assert name == "GIS." + SHORT_NAME == connections[0]["version"]
    assert connection_file == str(tmp_path / hu.CONNECTION_NAME) and not os.path.exists(connection_file)

def test_unversioned_layer_stops_before_create_version(monkeypatch, tmp_path):
    names = ["SDE.DEFAULT"]
    fake_versions(monkeypatch, names)
    created, connections = fake_create(monkeypatch, tmp_path, names, versioned=False)
    with pytest.raises(SystemExit) as e:
        hu.create_edit_version(RUN_DATE)
    assert "not versioned" in str(e.value) and created == [] and connections == []

@pytest.mark.parametrize("connected_to, words", [
    ("sde.DEFAULT", "sde.DEFAULT"), ("", "could not be confirmed")])
def test_connection_to_another_version_stops_run(monkeypatch, tmp_path, connected_to, words):
    names = ["SDE.DEFAULT"]
    deleted = fake_versions(monkeypatch, names)
    fake_create(monkeypatch, tmp_path, names, connected_to=connected_to)
    with pytest.raises(RuntimeError) as e:
        hu.create_edit_version(RUN_DATE)
    assert "SDE." + SHORT_NAME in str(e.value) and "no saved rows" in str(e.value)
    assert words in str(e.value.__cause__) and deleted == []

def test_failure_after_create_version_names_the_version(monkeypatch, tmp_path):
    names = ["SDE.DEFAULT"]
    deleted = fake_versions(monkeypatch, names)
    fake_create(monkeypatch, tmp_path, names)
    failure = OSError("login failed for test_user test_value")
    def fail(**kwargs):
        raise failure
    monkeypatch.setattr(arcpy.management, "CreateDatabaseConnection", fail)
    with pytest.raises(RuntimeError) as e:
        hu.create_edit_version(RUN_DATE)
    message = str(e.value)
    assert "SDE." + SHORT_NAME in message and "delete it by hand" in message.lower()
    assert "test_user" not in message and "test_value" not in message
    assert e.value.__cause__ is failure and deleted == []

@pytest.fixture
def edit_session(monkeypatch):
    """write_versioned against fakes: 4 rows insert and are found after the save.
    Change the entries of the returned namespace to make a step fail."""
    fake = types.SimpleNamespace(calls=[], deleted=[], counts=[0, 4], insert_error=None, save_error=None)

    class Editor:
        def __init__(self, workspace):
            fake.workspace = workspace
        def startEditing(self, *args):
            fake.calls.append(("startEditing", *args))
        def startOperation(self):
            fake.calls.append(("startOperation",))
        def stopOperation(self):
            fake.calls.append(("stopOperation",))
        def abortOperation(self):
            fake.calls.append(("abortOperation",))
            raise RuntimeError("a second failure must not hide the first")
        def stopEditing(self, save):
            fake.calls.append(("stopEditing", save))
            if save and fake.save_error:
                raise fake.save_error

    def insert(target, staged):
        fake.target = target
        if fake.insert_error:
            raise fake.insert_error
        return 4

    connection_file = os.path.join("C:\\", "connections", "History.sde")
    monkeypatch.setattr(arcpy.da, "Editor", Editor)
    monkeypatch.setattr(arcpy.management, "DeleteVersion", lambda *a, **k: fake.deleted.append(a))
    monkeypatch.setattr(hu, "create_edit_version", lambda run_date: ("SDE." + SHORT_NAME, connection_file))
    monkeypatch.setattr(hu, "insert_staged", insert)
    monkeypatch.setattr(hu, "year_rows_exist", lambda fc, year: fake.counts.pop(0))
    fake.connection_file = connection_file
    return fake

def test_write_versioned_saves_once(edit_session):
    assert hu.write_versioned("staged", RUN_DATE, 4) == ("SDE." + SHORT_NAME, 4)
    assert edit_session.calls == [("startEditing", False, True), ("startOperation",),
                                  ("stopOperation",), ("stopEditing", True)]
    assert edit_session.workspace == edit_session.connection_file
    assert edit_session.target.startswith(edit_session.connection_file + os.sep)

def test_write_versioned_failed_insert_saves_nothing(edit_session):
    edit_session.insert_error = OSError("insert failed")
    with pytest.raises(RuntimeError) as e:
        hu.write_versioned("staged", RUN_DATE, 4)
    assert edit_session.calls[-2:] == [("abortOperation",), ("stopEditing", False)]
    assert ("stopEditing", True) not in edit_session.calls and edit_session.deleted == []
    assert "SDE." + SHORT_NAME in str(e.value) and "no saved rows" in str(e.value)
    assert e.value.__cause__ is edit_session.insert_error

def test_write_versioned_failed_save_does_not_claim_it_is_empty(edit_session):
    edit_session.save_error = OSError("save failed")
    with pytest.raises(RuntimeError) as e:
        hu.write_versioned("staged", RUN_DATE, 4)
    assert edit_session.calls[-1] == ("stopEditing", False) and edit_session.deleted == []
    assert "inspect" in str(e.value).lower() and "no saved rows" not in str(e.value)

def test_write_versioned_existing_rows_stop_before_editing(edit_session):
    edit_session.counts = [9]
    with pytest.raises(RuntimeError) as e:
        hu.write_versioned("staged", RUN_DATE, 4)
    assert edit_session.calls == [] and "9 rows" in str(e.value.__cause__)

@pytest.mark.parametrize("saved, rows_staged", [(3, 4), (4, 5)])
def test_write_versioned_checks_the_saved_rows(edit_session, saved, rows_staged):
    edit_session.counts = [0, saved]
    with pytest.raises(RuntimeError) as e:
        hu.write_versioned("staged", RUN_DATE, rows_staged)
    assert "inspect" in str(e.value).lower() and "SDE." + SHORT_NAME in str(e.value)
    assert edit_session.deleted == []
