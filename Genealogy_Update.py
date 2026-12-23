"""Add this year's parcel update APN changes to the Tahoe APN Genealogy table.

Retired and new APNs come from the Parcel_APN_NewOld log table and from comparing
the previous year of Parcel_Development_History with Parcel_Master. They are paired
by polygon overlap, and pairs not already in the genealogy table are appended.

Run this before Parcel_History_Attributed_Update.py.

    PY Genealogy_Update.py            dry run: writes the review CSVs only
    PY Genealogy_Update.py --write    backs up the genealogy table, then appends

A write run that appends keeps its backup and its genealogy_new_pairs_*_written_*
file under time-stamped names, which later runs never overwrite.
"""
from __future__ import annotations

import argparse
import datetime
import logging
import os
import sys

import arcpy
import pandas as pd

from parcel_history_lib import (
    GENEALOGY_COLUMNS,
    build_table_rows,
    classify_events,
    clean_apn,
    dated_output_path,
    drop_known_pairs,
    filter_pairs,
    find_unpaired,
    first_few,
    get_logger,
    select_change_sets,
    send_email,
)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
YEAR = 2026
PREVIOUS_YEAR = YEAR - 1
START_DATE = datetime.date(YEAR, 1, 1)
OVERLAP_THRESHOLD = 0.5
SPATIAL_REFERENCE = 26910
# Not C:\temp\gis\Workspace.gdb: Parcel_History.py uses that one, and these scripts overwrite
# their scratch outputs.
SCRATCH_GDB = r"C:\temp\gis\ParcelHistoryAttributed.gdb"
VECTOR_SDE = r"F:\GIS\PARCELUPDATE\Workspace\Vector.sde"
PARCEL_MASTER = VECTOR_SDE + r"\SDE.Parcels\SDE.Parcel_Master"
HISTORY_LAYER = "Parcel_Development_History"  # same as Parcel_History_Attributed_Update.py
HISTORY_ATTRIBUTED = VECTOR_SDE + rf"\SDE.Parcels\SDE.{HISTORY_LAYER}"
PARCEL_HISTORY = VECTOR_SDE + r"\SDE.Parcels\SDE.Parcel_History"
TABULAR_SDE = os.path.join(SCRIPT_DIR, "db_connections", "ConnectionFile_Tabular.sde")
OUT_DIR = os.path.join(SCRIPT_DIR, "outputs")
LOG_TABLE_NAME = "Parcel_APN_NewOld"
# Name not confirmed; if it is wrong, the startup check lists the candidates.
GENEALOGY_TABLE_NAME = "Tahoe_APN_Genealogy"
RECEIVER_EMAIL = "mbindl@trpa.gov"

arcpy.env.overwriteOutput = True

log = logging.getLogger("Genealogy_Update")


def ensure_scratch_gdb(path: str) -> None:
    """Create the scratch file geodatabase if it is missing, and stop if it cannot be written."""
    try:
        if not arcpy.Exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            arcpy.management.CreateFileGDB(os.path.dirname(path), os.path.basename(path))
        probe = arcpy.management.CreateTable(path, "scratch_write_check")[0]
        arcpy.management.Delete(probe)
    except (arcpy.ExecuteError, OSError) as e:
        raise SystemExit(
            f"Scratch geodatabase {path} cannot be written. Close any ArcGIS Pro session or "
            f"script using it, or delete the folder so it is created again, then rerun. "
            f"Cause: {str(e).strip()}") from e


def resolve_table(workspace: str, name: str, required_fields: list[str]) -> str:
    """Full path of the table called name, ignoring any database and owner prefix."""
    if not arcpy.Exists(workspace):
        raise SystemExit(f"Connection file not found: {workspace}")
    with arcpy.EnvManager(workspace=workspace):
        tables = arcpy.ListTables() or []
    candidates = [t for t in tables if "geneal" in t.lower()]
    listing = f"Tables in {workspace} containing 'geneal': {', '.join(candidates) or 'none'}"

    named = [t for t in tables if t.split(".")[-1].lower() == name.lower()]
    # One owner.table can be listed twice, with and without a database prefix. Keep the
    # shorter name for each owner; two different owners still stop the run below.
    by_owner = {}
    for t in sorted(named, key=len):
        by_owner.setdefault(".".join(t.split(".")[-2:]).lower(), t)
    matches = list(by_owner.values())
    if len(matches) < len(named):
        log.warning("Table %s is listed more than once (%s). Using %s",
                    name, ", ".join(named), ", ".join(matches))
    if not matches:
        raise SystemExit(f"Table {name} not found. {listing}")
    if len(matches) > 1:
        raise SystemExit(f"More than one table in {workspace} is called {name}: "
                         f"{', '.join(matches)}")
    path = os.path.join(workspace, matches[0])

    fields = {f.name.lower() for f in arcpy.ListFields(path)}
    missing = [f for f in required_fields if f.lower() not in fields]
    if missing:
        raise SystemExit(f"Table {name} is missing fields: {', '.join(missing)}. {listing}")
    return path


def table_to_df(table: str, fields: list[str]) -> pd.DataFrame:
    with arcpy.da.SearchCursor(table, fields) as cursor:
        return pd.DataFrame(list(cursor), columns=fields)


def read_apn_set(fc: str, where: str | None = None) -> set[str]:
    """Cleaned, non-null APNs."""
    with arcpy.da.SearchCursor(fc, ["APN"], where) as cursor:
        return {clean_apn(apn) for apn, in cursor} - {None}


def read_el_dorado_apns(history_fc: str, year: int) -> set[str]:
    return read_apn_set(history_fc, f"YEAR = {year} AND COUNTY = 'EL'")


def export_by_apn(src_fc: str, apns: set[str], out_fc: str,
                  where: str | None = None) -> set[str]:
    """Copy the APN and geometry of rows in apns; return the APNs written."""
    spatial_reference = arcpy.SpatialReference(SPATIAL_REFERENCE)
    arcpy.management.CreateFeatureclass(
        os.path.dirname(out_fc), os.path.basename(out_fc), "POLYGON",
        spatial_reference=spatial_reference)
    arcpy.management.AddField(out_fc, "APN", "TEXT")

    written = set()
    with arcpy.da.SearchCursor(src_fc, ["APN", "SHAPE@"], where,
                               spatial_reference=spatial_reference) as source, \
            arcpy.da.InsertCursor(out_fc, ["APN", "SHAPE@"]) as target:
        for apn, shape in source:
            apn = clean_apn(apn)
            if apn in apns and shape is not None:
                target.insertRow([apn, shape])
                written.add(apn)
    return written


def _area_by_apn(fc: str) -> pd.Series:
    df = table_to_df(fc, ["APN", "SHAPE@AREA"])
    return df.groupby("APN")["SHAPE@AREA"].sum()


def compute_overlaps(retired_fc: str, new_fc: str) -> pd.DataFrame:
    """One row per overlapping (apn_old, apn_new) with the share of each covered."""
    workspace = os.path.dirname(retired_fc)
    # One feature per APN on each side, so stacked duplicate polygons are not
    # counted more than once in the areas or the intersection.
    old_fc = os.path.join(workspace, "gen_retired_dissolved")
    arcpy.analysis.PairwiseDissolve(retired_fc, old_fc, "APN")
    dissolved_new_fc = os.path.join(workspace, "gen_new_dissolved")
    arcpy.analysis.PairwiseDissolve(new_fc, dissolved_new_fc, "APN")
    intersect_fc = os.path.join(workspace, "gen_intersect")
    arcpy.analysis.PairwiseIntersect([old_fc, dissolved_new_fc], intersect_fc)

    # Both inputs have an APN field, so the second one comes out as APN_1.
    parts = table_to_df(intersect_fc, ["APN", "APN_1", "SHAPE@AREA"])
    parts.columns = ["apn_old", "apn_new", "area"]
    pairs = parts.groupby(["apn_old", "apn_new"], as_index=False)["area"].sum()

    pairs["share_old"] = pairs["area"] / pairs["apn_old"].map(_area_by_apn(old_fc))
    pairs["share_new"] = pairs["area"] / pairs["apn_new"].map(_area_by_apn(dissolved_new_fc))
    return pairs[["apn_old", "apn_new", "share_old", "share_new"]]


def backup_table(table: str, out_csv: str) -> int:
    fields = [f.name for f in arcpy.ListFields(table)
              if f.type not in ("Geometry", "Blob", "Raster")]
    with arcpy.da.SearchCursor(table, fields) as cursor:
        # object dtype keeps integers with nulls from turning into floats
        df = pd.DataFrame(list(cursor), columns=fields, dtype=object)
    df.to_csv(out_csv, index=False, mode="x")  # never overwrite a backup
    return len(df)


def check_text_lengths(table: str, rows_df: pd.DataFrame) -> None:
    """Stop if a value to be appended is too long for its text field."""
    lengths = {f.name.lower(): f.length for f in arcpy.ListFields(table) if f.type == "String"}
    problems = []
    for column in GENEALOGY_COLUMNS:
        values = [str(value) for value in rows_df[column] if not pd.isna(value)]
        longest = max(values, key=len, default="")
        if column in lengths and len(longest) > lengths[column]:
            problems.append(f"{column} holds {lengths[column]} characters, "
                            f"too few for '{longest}'")
    if problems:
        raise SystemExit("Nothing was written. Values do not fit the genealogy table: "
                         + "; ".join(problems))


def append_rows(table: str, rows_df: pd.DataFrame) -> int:
    with arcpy.da.InsertCursor(table, GENEALOGY_COLUMNS) as cursor:
        for row in rows_df[GENEALOGY_COLUMNS].itertuples(index=False, name=None):
            cursor.insertRow([None if pd.isna(value) else value for value in row])
    return len(rows_df)


def check_appended(table: str, rows_df: pd.DataFrame, rows_before: int) -> None:
    """Raise unless the table gained exactly the appended rows."""
    saved = table_to_df(table, ["apn_old", "apn_new"])
    expected = rows_before + len(rows_df)
    if len(saved) != expected:
        raise RuntimeError(f"{table} has {len(saved)} rows after the append; expected {expected}.")
    pairs = set(zip(saved["apn_old"].map(clean_apn), saved["apn_new"].map(clean_apn)))
    missing = [f"{old} to {new}" for old, new in zip(rows_df["apn_old"], rows_df["apn_new"])
               if (clean_apn(old), clean_apn(new)) not in pairs]
    if missing:
        raise RuntimeError(f"{len(missing)} appended pairs are not in {table}: "
                           f"{first_few(missing, 10)}.")


def append_and_check(table: str, rows_df: pd.DataFrame, rows_before: int,
                     written_csv: str) -> int:
    """Append the rows and confirm that they arrived; return the number appended."""
    try:
        appended = append_rows(table, rows_df)
        check_appended(table, rows_df, rows_before)
    except BaseException:
        log.error("The append did not finish cleanly. %s may hold some of the rows in %s. "
                  "Compare the two before any rerun.", table, written_csv)
        raise
    return appended


def _with_suffix(csv_path: str, suffix: str) -> str:
    stem, extension = os.path.splitext(csv_path)
    return f"{stem}_{suffix}{extension}"


def run(write: bool, paths: dict | None = None) -> dict:
    """Find this year's APN pairs, write the review CSVs, and append if write."""
    config = {
        "PARCEL_MASTER": PARCEL_MASTER,
        "HISTORY_ATTRIBUTED": HISTORY_ATTRIBUTED,
        "PARCEL_HISTORY": PARCEL_HISTORY,
        "TABULAR_SDE": TABULAR_SDE,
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
    log_table = resolve_table(tabular, LOG_TABLE_NAME, ["APN", "Status", "DiscoveryDate"])
    genealogy_table = resolve_table(tabular, GENEALOGY_TABLE_NAME, GENEALOGY_COLUMNS)

    apns_prev = read_apn_set(history, f"YEAR = {PREVIOUS_YEAR}")
    if not apns_prev:
        raise SystemExit(f"No APNs found for {PREVIOUS_YEAR} in {history}. Nothing was written.")
    apns_master = read_apn_set(master)
    if not apns_master:
        raise SystemExit(f"No APNs found in Parcel_Master ({master}). Nothing was written.")
    retired, new = select_change_sets(
        table_to_df(log_table, ["APN", "Status", "DiscoveryDate"]),
        apns_prev, apns_master, START_DATE)
    log.info("%d retired APNs, %d new APNs", len(retired), len(new))

    # Retired geometry comes from last year's snapshot, then from Parcel_History.
    retired_fc = os.path.join(scratch, "gen_retired")
    written = export_by_apn(history, set(retired), retired_fc, f"YEAR = {PREVIOUS_YEAR}")
    missing = set(retired) - written
    if missing:
        fallback_fc = os.path.join(scratch, "gen_retired_fallback")
        missing -= export_by_apn(config["PARCEL_HISTORY"], missing, fallback_fc)
        arcpy.management.Append(fallback_fc, retired_fc, "NO_TEST")
    if missing:
        log.warning("No geometry found for %d retired APNs: %s",
                    len(missing), first_few(sorted(missing), 50))

    new_fc = os.path.join(scratch, "gen_new")
    missing_new = set(new) - export_by_apn(master, set(new), new_fc)
    if missing_new:
        log.warning("No geometry found for %d new APNs: %s",
                    len(missing_new), first_few(sorted(missing_new), 50))

    pairs = filter_pairs(compute_overlaps(retired_fc, new_fc), OVERLAP_THRESHOLD)
    rows = build_table_rows(
        classify_events(pairs), retired, apns_prev, apns_master,
        read_el_dorado_apns(history, PREVIOUS_YEAR), run_date, YEAR, new)

    with arcpy.da.SearchCursor(genealogy_table, ["apn_old", "apn_new"]) as cursor:
        known = {(clean_apn(old), clean_apn(new_apn)) for old, new_apn in cursor}
    rows = drop_known_pairs(rows, known)
    unpaired = find_unpaired(retired, new, pairs)

    unpaired_csv = out_path("genealogy_unpaired")
    unpaired.to_csv(unpaired_csv, index=False)
    log.info("Wrote %s", unpaired_csv)

    pairs_csv = out_path("genealogy_new_pairs")
    wrote = write and not rows.empty
    if not wrote:
        rows.to_csv(pairs_csv, index=False)
        log.info("Wrote %s", pairs_csv)
    else:
        check_text_lengths(genealogy_table, rows)
        # These two files are the undo record, so they are time stamped and never
        # overwritten. Both are on disk before the first row is inserted.
        stamp = datetime.datetime.now().strftime("%H%M%S")
        backup_csv = _with_suffix(out_path("genealogy_table_backup"), stamp)
        rows_before = backup_table(genealogy_table, backup_csv)
        log.info("Backed up %d rows to %s", rows_before, backup_csv)
        written_csv = _with_suffix(pairs_csv, f"written_{stamp}")
        rows.to_csv(written_csv, index=False, mode="x")
        log.info("Wrote %s", written_csv)
        appended = append_and_check(genealogy_table, rows, rows_before, written_csv)
        log.info("Appended %d rows to %s", appended, genealogy_table)

    return {"retired": len(retired), "new": len(new), "pairs_found": len(pairs),
            "pairs_added": len(rows), "unpaired": len(unpaired), "written": wrote}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true",
                        help="append to the genealogy table (default is a dry run)")
    args = parser.parse_args()
    get_logger("Genealogy_Update")
    mode = "write" if args.write else "dry run"

    try:
        result = run(args.write)
    except (Exception, SystemExit) as e:
        log.exception("Genealogy update failed")
        send_email(f"Genealogy update FAILED ({mode})",
                   f"The {YEAR} genealogy update failed.\n\n{e}", RECEIVER_EMAIL)
        sys.exit(1)

    recap = "\n".join([f"Genealogy update {YEAR} ({mode})"]
                      + [f"{key}: {value}" for key, value in result.items()])
    log.info(recap)
    send_email(f"Genealogy update succeeded ({mode})", recap, RECEIVER_EMAIL)


if __name__ == "__main__":
    main()
