"""Append this year's parcel snapshot to Parcel_Development_History.

Parcel_Master is staged into a scratch feature class shaped like the history
layer, last year's development units are carried over to the same APN, and the
new and retired APNs are written to review lists with a QA summary.

With --write the staged rows are then inserted in a new dated version of the
geodatabase. The script stops there: staff update units by hand, then reconcile
and post. An existing version is never deleted.

Run Genealogy_Update.py first: the review lists take predecessors and
successors from the genealogy table.

    PY Parcel_History_Attributed_Update.py            dry run: stages and writes the CSVs
    PY Parcel_History_Attributed_Update.py --write    versioned insert
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import logging
import os
import sys
from collections import Counter

import arcpy

import Genealogy_Update
from Genealogy_Update import ensure_scratch_gdb, resolve_table, table_to_df
from parcel_history_lib import (
    Units,
    build_new_apn_review,
    build_qa_summary,
    build_retired_review,
    carry_units,
    clean_apn,
    dated_output_path,
    first_few,
    get_logger,
    is_missing,
    load_credentials,
    send_email,
    to_code,
    to_whole_number,
    units_balance,
)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
YEAR = 2026
PREVIOUS_YEAR = YEAR - 1
COPY_ASSESSOR_FIELDS = True
# --write stops when a run passes either limit.
MAX_ROW_CHANGE = 5000  # rows staged compared with the previous year
MAX_NULL_TAZ = 1000
SPATIAL_REFERENCE = 26910
SCRATCH_GDB = r"C:\temp\gis\ParcelHistoryAttributed.gdb"  # same as Genealogy_Update.py
VECTOR_SDE = r"F:\GIS\PARCELUPDATE\Workspace\Vector.sde"
PARCEL_MASTER = VECTOR_SDE + r"\SDE.Parcels\SDE.Parcel_Master"
# The history layer that holds the development units and feeds the Cumulative_Accounting
# map service. Not Parcel_History_Attributed, whose unit fields are empty.
HISTORY_LAYER = "Parcel_Development_History"
HISTORY_ATTRIBUTED = VECTOR_SDE + rf"\SDE.Parcels\SDE.{HISTORY_LAYER}"
SERVER_NAME = "sql12"
DATABASE_NAME = "sde"
PARENT_VERSION = "SDE.DEFAULT"
VERSION_PREFIX = HISTORY_LAYER + "_"
CONNECTION_DIR = os.path.join(SCRIPT_DIR, "db_connections")
CONNECTION_NAME = "HistoryAttributedConnectionFile.sde"
TABULAR_SDE = os.path.join(SCRIPT_DIR, "db_connections", "ConnectionFile_Tabular.sde")
OUT_DIR = os.path.join(SCRIPT_DIR, "outputs")
GENEALOGY_TABLE_NAME = "Tahoe_APN_Genealogy"
TAZ_SOURCE = "https://maps.trpa.org/server/rest/services/Transportation_Planning/MapServer/6"
TAZ_FIELD = "TAZ"
RECEIVER_EMAIL = "mbindl@trpa.gov"

SPATIAL_FIELDS = [
    "REGIONAL_LANDUSE", "PLAN_ID", "PLAN_NAME", "ZONING_ID", "ZONING_DESCRIPTION",
    "TOWN_CENTER", "LOCATION_TO_TOWNCENTER", "WITHIN_TRPA_BNDY", "PARCEL_ACRES",
    "PARCEL_SQFT", "WITHIN_BONUSUNIT_BNDY",
]
ASSESSOR_FIELDS = [
    "PPNO", "APO_ADDRESS", "OWNERSHIP_TYPE", "COUNTY_LANDUSE_DESCRIPTION",
    "EXISTING_LANDUSE", "AS_SUM", "TAX_SUM", "YEAR_BUILT",
]
UNIT_FIELDS = ["Residential_Units", "TouristAccommodation_Units", "CommercialFloorArea_SqFt"]
# The assessor's unit count is text in Parcel_Master (digits or N/A) and a whole number in
# the history layer. It is filled with the other assessor fields (COPY_ASSESSOR_FIELDS).
ASSESSOR_UNITS_SOURCE = "UNITS"
ASSESSOR_UNITS_FIELD = "Assessor_Units"
GENEALOGY_REVIEW_FIELDS = [
    "apn_old", "apn_new", "source", "event_type", "is_primary", "overlap_pct", "verified",
]
# Constants that must be the same here and in Genealogy_Update.py.
SHARED_CONSTANTS = [
    "YEAR", "VECTOR_SDE", "HISTORY_LAYER", "TABULAR_SDE", "GENEALOGY_TABLE_NAME", "SCRATCH_GDB",
    "SPATIAL_REFERENCE",
]

arcpy.env.overwriteOutput = True

log = logging.getLogger("Parcel_History_Attributed_Update")


def copy_fields() -> list[str]:
    """Fields copied from Parcel_Master as they are."""
    return SPATIAL_FIELDS + (ASSESSOR_FIELDS if COPY_ASSESSOR_FIELDS else [])


def STAGED_FIELDS() -> list[str]:
    """Insert field list for both staging and the SDE write."""
    return (["SHAPE@", "YEAR", "APN"] + copy_fields()
            + ["COUNTY", "JURISDICTION", "TAZ"] + UNIT_FIELDS
            + ([ASSESSOR_UNITS_FIELD] if COPY_ASSESSOR_FIELDS else []))


def master_fields() -> list[str]:
    """Attribute fields read from Parcel_Master."""
    return (["APN", "COUNTY", "JURISDICTION"] + copy_fields()
            + ([ASSESSOR_UNITS_SOURCE] if COPY_ASSESSOR_FIELDS else []))


def check_shared_constants() -> None:
    """Stop if a constant differs from the same one in Genealogy_Update.py."""
    mismatches = []
    for name in SHARED_CONSTANTS:
        here, there = globals()[name], getattr(Genealogy_Update, name)
        if here != there:
            mismatches.append(f"{name} is {here} here and {there} in Genealogy_Update.py")
    if mismatches:
        raise SystemExit("The two scripts do not match. " + "; ".join(mismatches))


def check_source_fields(master_fc: str, history_fc: str) -> list[str]:
    """One message per field missing from either input. Empty means ready."""
    checks = [
        ("Parcel_Master", master_fc, master_fields()),
        (HISTORY_LAYER, history_fc,
         [f for f in STAGED_FIELDS() if f != "SHAPE@"]),
    ]
    messages = []
    for label, fc, required in checks:
        fields = {f.name.lower() for f in arcpy.ListFields(fc)}
        messages += [f"{label} is missing field {name}"
                     for name in required if name.lower() not in fields]
    return messages


def warn_spatial_reference(master_fc: str, history_fc: str) -> None:
    for label, fc in (("Parcel_Master", master_fc), (HISTORY_LAYER, history_fc)):
        code = arcpy.Describe(fc).spatialReference.factoryCode
        if code != SPATIAL_REFERENCE:
            log.warning("%s has spatial reference %s, not %s", label, code, SPATIAL_REFERENCE)


def warn_genealogy_source(genealogy) -> None:
    if not (genealogy["source"] == "PARCEL_UPDATE").any():
        log.warning("The genealogy table has no rows with source PARCEL_UPDATE. "
                    "Genealogy_Update.py may not have been run with --write.")


def read_units(history_fc: str, year: int) -> tuple[dict[str, Units], list[str]]:
    """Units summed by APN for one year, and the APNs that appear more than once."""
    units, counts = {}, {}
    with arcpy.da.SearchCursor(history_fc, ["APN"] + UNIT_FIELDS, f"YEAR = {year}") as cursor:
        for apn, res, tau, cfa in cursor:
            apn = clean_apn(apn)
            if apn is None:
                continue
            total = units.get(apn, (0, 0, 0.0))
            units[apn] = (total[0] + int(res or 0), total[1] + int(tau or 0),
                          total[2] + float(cfa or 0))
            counts[apn] = counts.get(apn, 0) + 1
    return units, sorted(apn for apn, count in counts.items() if count > 1)


def count_fractional(rows) -> int:
    """Rows of (res, tau, cfa) whose residential or tourist units are not whole."""
    return sum(1 for row in rows
               if any(not float(value or 0).is_integer() for value in row[:2]))


def total_units(rows) -> Units:
    """Element-wise sum of (res, tau, cfa) rows, with nulls as 0."""
    res, tau, cfa = 0, 0, 0.0
    for row in rows:
        res += int(row[0] or 0)
        tau += int(row[1] or 0)
        cfa += float(row[2] or 0)
    return res, tau, round(cfa, 4)


def taz_by_oid(master_fc: str, taz_source: str, scratch_gdb: str) -> dict[int, float]:
    """Parcel_Master OBJECTID to the TAZ holding the parcel's inside point."""
    zones = os.path.join(scratch_gdb, "hist_taz_zones")
    points = os.path.join(scratch_gdb, "hist_taz_points")
    joined = os.path.join(scratch_gdb, "hist_taz_join")

    with arcpy.EnvManager(outputCoordinateSystem=arcpy.SpatialReference(SPATIAL_REFERENCE)):
        arcpy.management.CopyFeatures(taz_source, zones)
        arcpy.management.FeatureToPoint(master_fc, points, "INSIDE")
        # Keep only the parcel id, so a parcel field cannot shadow the zone's TAZ.
        arcpy.management.DeleteField(points, "ORIG_FID", "KEEP_FIELDS")
        arcpy.analysis.SpatialJoin(points, zones, joined, "JOIN_ONE_TO_ONE",
                                   "KEEP_COMMON", match_option="INTERSECT")

    with arcpy.da.SearchCursor(joined, ["ORIG_FID", TAZ_FIELD]) as cursor:
        return {oid: taz for oid, taz in cursor if taz is not None}


# arcpy Field.type to the type name AddFields takes.
ADD_FIELD_TYPES = {
    "String": "TEXT", "Integer": "LONG", "SmallInteger": "SHORT", "BigInteger": "BIGINTEGER",
    "Double": "DOUBLE", "Single": "FLOAT", "Date": "DATE", "DateOnly": "DATEONLY",
}


def create_staged_fc(history_fc: str, scratch_gdb: str, name: str) -> str:
    """Empty scratch feature class with the history layer's attribute fields.

    The fields are added one definition at a time from the history layer's field list. The
    history layer is not used as a template, because CreateFeatureclass does not accept it
    as one on the server (ERROR 000732). Object ID, geometry, global ID, and read-only
    fields are left out; none of them is staged."""
    required = {f.lower() for f in STAGED_FIELDS() if f != "SHAPE@"}
    definitions, unsupported, skipped = [], [], []
    for field in arcpy.ListFields(history_fc):
        if field.type in ("OID", "Geometry", "GlobalID") or not field.editable:
            continue
        if field.type not in ADD_FIELD_TYPES:
            target = unsupported if field.name.lower() in required else skipped
            target.append(f"{field.name} ({field.type})")
            continue
        definition = [field.name, ADD_FIELD_TYPES[field.type], field.aliasName]
        if field.type == "String":
            definition.append(field.length)
        definitions.append(definition)
    if unsupported:
        raise SystemExit(f"{HISTORY_LAYER} has fields of a type this script cannot "
                         "stage: " + ", ".join(unsupported))
    if skipped:
        log.info("Fields left out of the staging layer: %s", ", ".join(skipped))

    described = arcpy.Describe(history_fc)
    arcpy.management.CreateFeatureclass(
        scratch_gdb, name, "POLYGON",
        has_m="ENABLED" if described.hasM else "DISABLED",
        has_z="ENABLED" if described.hasZ else "DISABLED",
        spatial_reference=arcpy.SpatialReference(SPATIAL_REFERENCE))
    staged_fc = os.path.join(scratch_gdb, name)
    arcpy.management.AddFields(staged_fc, definitions)
    return staged_fc


def stage_rows(master_fc: str, history_fc: str, taz: dict[int, float],
               units_prev: dict[str, Units], scratch_gdb: str,
               year: int) -> tuple[str, dict]:
    """Build this year's rows in a scratch feature class with the history layer's fields."""
    spatial_reference = arcpy.SpatialReference(SPATIAL_REFERENCE)
    staged_fc = create_staged_fc(history_fc, scratch_gdb,
                                 f"{HISTORY_LAYER}_{year}_staged")

    copied = copy_fields()
    read_fields = ["OID@", "SHAPE@"] + master_fields()
    with arcpy.da.SearchCursor(master_fc, read_fields,
                               spatial_reference=spatial_reference) as cursor:
        parcels = [dict(zip(read_fields, row)) for row in cursor]
    log.info("Read %s parcels from Parcel_Master. Writing them to the staging layer", len(parcels))
    for parcel in parcels:
        parcel["APN"] = clean_apn(parcel["APN"])
    # Largest polygon first within an APN, so carry_units gives it the units.
    parcels.sort(key=lambda p: (p["APN"] or "",
                                -(p["SHAPE@"].area if p["SHAPE@"] else 0)))

    carried = carry_units([p["APN"] for p in parcels], units_prev)
    unmapped = {"COUNTY": set(), "JURISDICTION": set()}
    null_taz = 0
    unreadable_units = set()
    staged_fields = STAGED_FIELDS()
    filled = Counter()
    with arcpy.da.InsertCursor(staged_fc, staged_fields) as cursor:
        for parcel, units in zip(parcels, carried):
            codes = {}
            for field, values in unmapped.items():
                codes[field] = to_code(parcel[field], field.lower())
                raw = clean_apn(parcel[field])
                if codes[field] is None and raw is not None:
                    values.add(raw)
            zone = taz.get(parcel["OID@"])
            null_taz += zone is None
            row = ([parcel["SHAPE@"], year, parcel["APN"]]
                   + [parcel[field] for field in copied]
                   + [codes["COUNTY"], codes["JURISDICTION"], zone, *units])
            if COPY_ASSESSOR_FIELDS:
                raw_units = parcel[ASSESSOR_UNITS_SOURCE]
                assessor_units = to_whole_number(raw_units)
                if assessor_units is None and not is_missing(raw_units):
                    unreadable_units.add(str(raw_units).strip())
                row.append(assessor_units)
            cursor.insertRow(row)
            filled.update(field for field, value in zip(staged_fields, row)
                          if field != "SHAPE@" and not is_missing(value))

    apn_counts = Counter(p["APN"] for p in parcels if p["APN"] is not None)
    duplicates = sorted(apn for apn, count in apn_counts.items() if count > 1)
    stats = {
        "rows": len(parcels),
        "null_apn": len(parcels) - sum(apn_counts.values()),
        "duplicate_apn": len(duplicates),
        "duplicate_apns": duplicates,
        "unmapped_county": sorted(unmapped["COUNTY"]),
        "unmapped_jurisdiction": sorted(unmapped["JURISDICTION"]),
        "null_taz": null_taz,
        "unreadable_assessor_units": sorted(unreadable_units),
        # Rows with a value, for each staged attribute field.
        "filled": {field: filled[field] for field in staged_fields
                   if field not in ("SHAPE@", "YEAR")},
    }
    return staged_fc, stats


def year_rows_exist(history_fc: str, year: int) -> int:
    """Number of rows already in the history layer for one year."""
    with arcpy.da.SearchCursor(history_fc, ["YEAR"], f"YEAR = {year}") as cursor:
        return sum(1 for _ in cursor)


def insert_staged(target_fc: str, staged_fc: str) -> int:
    """Insert every staged row into the target and return the number inserted."""
    rows = 0
    with arcpy.da.SearchCursor(staged_fc, STAGED_FIELDS()) as source, \
            arcpy.da.InsertCursor(target_fc, STAGED_FIELDS()) as target:
        for row in source:
            target.insertRow(row)
            rows += 1
            if rows % 5000 == 0:
                log.info("Inserted %s rows", rows)
    log.info("Inserted %s rows in total", rows)
    return rows


def versions_named(prefix: str) -> list[str]:
    """Full names of the versions, of any owner, whose own name starts with prefix."""
    return sorted(v.name for v in arcpy.da.ListVersions(VECTOR_SDE)
                  if v.name.split(".")[-1].lower().startswith(prefix.lower()))


def empty_version_error(version_name: str, cause: BaseException) -> RuntimeError:
    """Error for a failure after the version was created and before any save.

    Only the type of the cause is given, so that no connection detail can end up
    in the message or in the email."""
    return RuntimeError(
        f"Version {version_name} was created and holds no saved rows. Delete it by hand "
        f"before running --write again. The cause ({type(cause).__name__}) is in the log.")


def check_connection_version(connection_file: str, version_name_full: str,
                             short_name: str) -> None:
    """Raise unless the connection file points at the new version, not DEFAULT."""
    try:
        connected = arcpy.Describe(connection_file).connectionProperties.version
    except Exception as e:
        raise RuntimeError("The version of the connection file could not be confirmed.") from e
    if not connected:
        raise RuntimeError("The version of the connection file could not be confirmed.")
    name = connected.lower()
    if name != version_name_full.lower() and not name.endswith("." + short_name.lower()):
        raise RuntimeError(f"The connection file points at version {connected}, "
                           f"not {version_name_full}.")


def create_edit_version(run_date: datetime.date) -> tuple[str, str]:
    """Create the dated edit version and a connection file pointed at it.

    Returns the full version name and the path of the connection file.
    """
    short_name = f"{VERSION_PREFIX}{run_date:%Y-%m-%d}"
    # Any owner and any date: until it is posted, DEFAULT shows no rows for the
    # year, so a second version would insert a second copy of them.
    found = versions_named(VERSION_PREFIX)
    if found:
        raise SystemExit(
            f"Nothing was written. These versions already exist: {', '.join(found)}. "
            "They may hold an unposted insert for the year or manual edits. "
            "Reconcile and post each one and then delete it, or delete it by hand "
            "if it is confirmed empty, then run again.")
    # On an unversioned layer the edit session would commit to the base table.
    if not arcpy.Describe(HISTORY_ATTRIBUTED).isVersioned:
        raise SystemExit(f"Nothing was written. {HISTORY_LAYER} is not versioned.")

    # Everything that can fail early does so here, before the version exists.
    creds = load_credentials(os.path.join(SCRIPT_DIR, "passwords.txt"))
    username, password = creds["sde_username"], creds["sde_password"]
    os.makedirs(CONNECTION_DIR, exist_ok=True)
    connection_file = os.path.join(CONNECTION_DIR, CONNECTION_NAME)
    if os.path.exists(connection_file):
        os.remove(connection_file)

    arcpy.management.CreateVersion(VECTOR_SDE, PARENT_VERSION, short_name, "PUBLIC")
    version_name_full = short_name  # until the owner is known
    try:
        created = [name for name in versions_named(short_name)
                   if name.split(".")[-1].lower() == short_name.lower()]
        if len(created) != 1:
            raise RuntimeError(f"Expected one version called {short_name}, "
                               f"found {len(created)}.")
        version_name_full = created[0]
        log.info("Created version %s", version_name_full)
        arcpy.management.CreateDatabaseConnection(
            out_folder_path=CONNECTION_DIR,
            out_name=CONNECTION_NAME,
            database_platform="SQL_SERVER",
            instance=SERVER_NAME,
            database=DATABASE_NAME,
            account_authentication="DATABASE_AUTH",
            username=username,
            password=password,
            version_type="TRANSACTIONAL",
            version=version_name_full,
        )
        check_connection_version(connection_file, version_name_full, short_name)
    except BaseException as e:
        raise empty_version_error(version_name_full, e) from e
    return version_name_full, connection_file


def write_versioned(staged_fc: str, run_date: datetime.date,
                    rows_staged: int) -> tuple[str, int]:
    """Insert the staged rows in a new edit version and confirm they were saved.

    Returns the full version name and the number of rows inserted. The version
    is left for staff to edit, reconcile, and post.
    """
    version_name_full, connection_file = create_edit_version(run_date)
    history_fc = os.path.join(connection_file, "SDE.Parcels", f"SDE.{HISTORY_LAYER}")
    inspect = (f"Version {version_name_full} needs inspection. Check its {YEAR} rows and "
               "delete it by hand before running --write again.")
    saving = False
    try:
        existing = year_rows_exist(history_fc, YEAR)
        if existing:
            raise SystemExit(f"Version {version_name_full} already has {existing} rows "
                             f"for {YEAR}. Nothing was inserted.")
        editor = arcpy.da.Editor(connection_file)
        editor.startEditing(False, True)
        try:
            editor.startOperation()
            rows = insert_staged(history_fc, staged_fc)
            editor.stopOperation()
            saving = True
            editor.stopEditing(True)
        except BaseException:
            # Save nothing. A second failure here must not hide the first one.
            with contextlib.suppress(Exception):
                editor.abortOperation()
            with contextlib.suppress(Exception):
                editor.stopEditing(False)
            raise
    except BaseException as e:
        if saving:
            raise RuntimeError(f"Saving the edits failed, so some rows may be saved. {inspect}") from e
        raise empty_version_error(version_name_full, e) from e

    try:
        saved = year_rows_exist(history_fc, YEAR)
    except BaseException as e:
        raise RuntimeError(f"The saved rows could not be counted. {inspect}") from e
    if not saved == rows == rows_staged:
        raise RuntimeError(f"{rows_staged} rows were staged, {rows} inserted, and {saved} "
                           f"found after the save. {inspect}")
    return version_name_full, rows


def find_blocking(metrics: dict, balance: Units, fractional_rows: int,
                  unmapped: dict[str, list[str]], dup_prev: list[str]) -> list[str]:
    """One sentence per problem that must stop --write."""
    previous, staged = metrics["rows_previous_year"], metrics["rows_staged"]
    blocking = []
    if previous == 0:
        blocking.append(f"{HISTORY_LAYER} has no rows for {PREVIOUS_YEAR}.")
    unit_totals = [metrics.get(f"{unit}_previous_year") for unit in ("res", "tau", "cfa")]
    if previous and None not in unit_totals and not any(unit_totals):
        blocking.append(f"{HISTORY_LAYER} has no development units for {PREVIOUS_YEAR}: every "
                        "value is zero or null. Check that it is the layer that holds the units.")
    if staged == 0:
        blocking.append("No rows were staged from Parcel_Master.")
    if staged != metrics["rows_master"]:
        blocking.append(f"{staged} rows were staged but Parcel_Master has "
                        f"{metrics['rows_master']}.")
    if abs(staged - previous) > MAX_ROW_CHANGE:
        blocking.append(f"{staged} rows were staged and {PREVIOUS_YEAR} has {previous}, "
                        f"a change of more than {MAX_ROW_CHANGE}.")
    if metrics["null_taz"] > MAX_NULL_TAZ:
        blocking.append(f"{metrics['null_taz']} parcels have no TAZ, "
                        f"more than the limit of {MAX_NULL_TAZ}.")
    if metrics["rows_existing_year"]:
        blocking.append(f"{HISTORY_LAYER} already has "
                        f"{metrics['rows_existing_year']} rows for {YEAR}.")
    if fractional_rows:
        blocking.append(f"{fractional_rows} rows for {PREVIOUS_YEAR} have residential or "
                        "tourist accommodation units that are not a whole number.")
    if any(balance):
        res, tau, cfa = balance
        blocking.append(f"Units do not balance: residential {res}, "
                        f"tourist accommodation {tau}, commercial floor area {cfa}.")
    for kind, values in unmapped.items():
        if values:
            blocking.append(f"Unknown {kind} values: {first_few(values, 10)}.")
    if dup_prev:
        blocking.append(f"{len(dup_prev)} APNs appear more than once in {PREVIOUS_YEAR}: "
                        f"{first_few(dup_prev, 10)}.")
    return blocking


def run(write: bool, paths: dict | None = None) -> dict:
    """Stage this year's rows and write the review lists and QA summary.

    With write, also insert the staged rows once the checks pass. A
    "WRITE_TARGET" entry in paths (tests) replaces the versioned insert.
    """
    check_shared_constants()
    config = {
        "PARCEL_MASTER": PARCEL_MASTER,
        "HISTORY_ATTRIBUTED": HISTORY_ATTRIBUTED,
        "TABULAR_SDE": TABULAR_SDE,
        "TAZ_SOURCE": TAZ_SOURCE,
        "SCRATCH_GDB": SCRATCH_GDB,
        "OUT_DIR": OUT_DIR,
        **(paths or {}),
    }
    master = config["PARCEL_MASTER"]
    history = config["HISTORY_ATTRIBUTED"]
    scratch = config["SCRATCH_GDB"]
    tabular = os.path.abspath(config["TABULAR_SDE"])
    run_date = datetime.date.today()

    def out_path(stem):
        return dated_output_path(stem, out_dir=config["OUT_DIR"], today=run_date)

    ensure_scratch_gdb(scratch)
    problems = check_source_fields(master, history)
    if problems:
        for message in problems:
            log.error(message)
        raise SystemExit("; ".join(problems))
    genealogy_table = resolve_table(tabular, GENEALOGY_TABLE_NAME, GENEALOGY_REVIEW_FIELDS)
    warn_spatial_reference(master, history)

    log.info("Inputs checked. Reading %s units from the history layer", PREVIOUS_YEAR)
    units_prev, dup_prev = read_units(history, PREVIOUS_YEAR)
    log.info("Read units for %s APNs. Finding the TAZ of each parcel", len(units_prev))
    taz = taz_by_oid(master, config["TAZ_SOURCE"], scratch)
    log.info("Found a TAZ for %s parcels. Staging %s rows from Parcel_Master", len(taz), YEAR)
    staged_fc, stats = stage_rows(master, history, taz, units_prev, scratch, YEAR)
    log.info("Staged %s rows in %s. Building the review lists and QA summary",
             stats["rows"], staged_fc)
    staged = table_to_df(staged_fc, ["APN", "COUNTY", "JURISDICTION"] + UNIT_FIELDS)

    master_apns = {clean_apn(apn) for apn in staged["APN"]} - {None}
    new_apns = master_apns - units_prev.keys()
    retired = units_prev.keys() - master_apns
    retired_units = {apn: units_prev[apn] for apn in retired if any(units_prev[apn])}

    genealogy = table_to_df(genealogy_table, GENEALOGY_REVIEW_FIELDS)
    for column in ("apn_old", "apn_new"):
        genealogy[column] = genealogy[column].map(clean_apn)
    warn_genealogy_source(genealogy)

    new_review = build_new_apn_review(new_apns, retired, genealogy, units_prev)
    retired_review = build_retired_review(retired_units, master_apns, genealogy)

    # Totals come from every previous year row, so units on a row with no APN
    # show up in the balance instead of disappearing.
    with arcpy.da.SearchCursor(history, UNIT_FIELDS, f"YEAR = {PREVIOUS_YEAR}") as cursor:
        previous_rows = list(cursor)
    totals = {
        "previous_year": total_units(previous_rows),
        "staged": total_units(staged[UNIT_FIELDS].itertuples(index=False, name=None)),
        "retired": total_units(units_prev[apn] for apn in retired),
    }
    totals["balance"] = units_balance(
        totals["previous_year"], totals["staged"], totals["retired"])

    metrics = {
        "rows_master": int(arcpy.management.GetCount(master)[0]),
        "rows_staged": len(staged),
        "rows_previous_year": len(previous_rows),
        "rows_existing_year": year_rows_exist(history, YEAR),
        "same_apn": len(master_apns & units_prev.keys()),
        "new_apn": len(new_apns),
        "retired_apn": len(retired),
        "retired_apn_with_units": len(retired_units),
        "null_apn": stats["null_apn"],
        "duplicate_apn_master": stats["duplicate_apn"],
        "duplicate_apn_previous_year": len(dup_prev),
        "null_county": int(staged["COUNTY"].isna().sum()),
        "null_jurisdiction": int(staged["JURISDICTION"].isna().sum()),
        "null_taz": stats["null_taz"],
        "unmapped_county_values": "; ".join(stats["unmapped_county"]),
        "unmapped_jurisdiction_values": "; ".join(stats["unmapped_jurisdiction"]),
    }
    for i, unit in enumerate(("res", "tau", "cfa")):
        for part, values in totals.items():
            metrics[f"{unit}_{part}"] = values[i]
    metrics["unreadable_assessor_units_values"] = "; ".join(stats["unreadable_assessor_units"])
    for field, count in stats["filled"].items():
        metrics[f"filled_{field}"] = count

    new_review.to_csv(out_path(f"new_apns_{YEAR}"), index=False)
    retired_review.to_csv(out_path(f"retired_{PREVIOUS_YEAR}_apns_with_units"), index=False)
    build_qa_summary(metrics).to_csv(out_path("qa_summary"), index=False)

    unmapped = {kind: stats[f"unmapped_{kind}"] for kind in ("county", "jurisdiction")}
    if dup_prev:
        log.warning("%d APNs appear more than once in %d: %s",
                    len(dup_prev), PREVIOUS_YEAR, first_few(dup_prev, 50))
    if stats["duplicate_apns"]:
        log.warning("%d APNs appear more than once in Parcel_Master: %s",
                    stats["duplicate_apn"], first_few(stats["duplicate_apns"], 50))
    for kind, values in unmapped.items():
        if values:
            log.warning("%d unknown %s values: %s", len(values), kind, first_few(values, 50))
    if stats["unreadable_assessor_units"]:
        log.warning("%s values in Parcel_Master that are not whole numbers were left null in %s: %s",
                    ASSESSOR_UNITS_SOURCE, ASSESSOR_UNITS_FIELD,
                    first_few(stats["unreadable_assessor_units"], 50))

    blocking = find_blocking(metrics, totals["balance"], count_fractional(previous_rows),
                             unmapped, dup_prev)
    for sentence in blocking:
        log.warning(sentence)

    result = {"rows_staged": len(staged), "same_apn": metrics["same_apn"],
              "new_apn": len(new_apns), "retired_apn": len(retired),
              "retired_with_units": len(retired_units), "balance": totals["balance"],
              "blocking": blocking, "written": False, "version": None, "rows_inserted": 0}
    if not write:
        return result

    if blocking:
        raise SystemExit("Nothing was written. " + " ".join(blocking))
    existing = year_rows_exist(history, YEAR)
    if existing:
        raise SystemExit(f"Nothing was written. {HISTORY_LAYER} already has "
                         f"{existing} rows for {YEAR}.")
    if "WRITE_TARGET" in config:
        result["rows_inserted"] = insert_staged(config["WRITE_TARGET"], staged_fc)
    else:
        result["version"], result["rows_inserted"] = write_versioned(
            staged_fc, run_date, len(staged))
    result["written"] = True
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true",
                        help=f"insert into {HISTORY_LAYER} (default is a dry run)")
    args = parser.parse_args()
    get_logger("Parcel_History_Attributed_Update")
    mode = "write" if args.write else "dry run"

    try:
        result = run(args.write)
    except (Exception, SystemExit) as e:
        log.exception("Parcel history update failed")
        send_email(f"Parcel history update FAILED ({mode})",
                   f"The {YEAR} parcel history update failed.\n\n{e}", RECEIVER_EMAIL)
        sys.exit(1)

    blocking = result["blocking"]
    lines = [f"Parcel history update {YEAR} ({mode})"]
    subject = f"Parcel history update succeeded ({mode})"
    if blocking:
        subject = f"Parcel history update has {len(blocking)} blocking problems ({mode})"
        lines += ["", "These problems stop --write until they are fixed:", *blocking, ""]
    lines += [f"{key}: {value}" for key, value in result.items() if key != "blocking"]
    if args.write:
        lines += ["", f"{result['rows_inserted']} rows were inserted in version "
                      f"{result['version']}. Update units for the parcels in the review "
                      "lists, then reconcile and post."]
    recap = "\n".join(lines)
    log.info(recap)
    send_email(subject, recap, RECEIVER_EMAIL)


if __name__ == "__main__":
    main()
