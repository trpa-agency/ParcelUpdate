"""Append this year's parcel snapshot to Parcel_History_Attributed.

Parcel_Master is staged into a scratch feature class shaped like the history
layer, last year's development units are carried over to the same APN, and the
new and retired APNs are written to review lists with a QA summary.

Run Genealogy_Update.py first: the review lists take predecessors and
successors from the genealogy table.

    PY Parcel_History_Attributed_Update.py            dry run: stages and writes the CSVs
    PY Parcel_History_Attributed_Update.py --write    versioned insert (not available yet)
"""
import argparse
import datetime
import logging
import os
import sys
from collections import Counter

import arcpy

from Genealogy_Update import resolve_table, table_to_df
from parcel_history_lib import (
    Units,
    build_new_apn_review,
    build_qa_summary,
    build_retired_review,
    carry_units,
    clean_apn,
    dated_output_path,
    get_logger,
    send_email,
    to_code,
    units_balance,
)

YEAR = 2026
PREVIOUS_YEAR = YEAR - 1
COPY_ASSESSOR_FIELDS = True
SPATIAL_REFERENCE = 26910
SCRATCH_GDB = r"C:\temp\gis\Workspace.gdb"
VECTOR_SDE = r"F:\GIS\PARCELUPDATE\Workspace\Vector.sde"
PARCEL_MASTER = VECTOR_SDE + r"\SDE.Parcels\SDE.Parcel_Master"
HISTORY_ATTRIBUTED = VECTOR_SDE + r"\SDE.Parcels\SDE.Parcel_History_Attributed"
TABULAR_SDE = "db_connections/ConnectionFile_Tabular.sde"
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
GENEALOGY_REVIEW_FIELDS = [
    "apn_old", "apn_new", "source", "event_type", "is_primary", "overlap_pct", "verified",
]

arcpy.env.overwriteOutput = True

log = logging.getLogger("Parcel_History_Attributed_Update")


def copy_fields() -> list[str]:
    """Fields copied from Parcel_Master as they are."""
    return SPATIAL_FIELDS + (ASSESSOR_FIELDS if COPY_ASSESSOR_FIELDS else [])


def STAGED_FIELDS() -> list[str]:
    """Insert field list for both staging and the SDE write."""
    return (["SHAPE@", "YEAR", "APN"] + copy_fields()
            + ["COUNTY", "JURISDICTION", "TAZ"] + UNIT_FIELDS)


def check_source_fields(master_fc: str, history_fc: str) -> list[str]:
    """One message per field missing from either input. Empty means ready."""
    checks = [
        ("Parcel_Master", master_fc, ["APN", "COUNTY", "JURISDICTION"] + copy_fields()),
        ("Parcel_History_Attributed", history_fc,
         [f for f in STAGED_FIELDS() if f != "SHAPE@"]),
    ]
    messages = []
    for label, fc, required in checks:
        fields = {f.name.lower() for f in arcpy.ListFields(fc)}
        messages += [f"{label} is missing field {name}"
                     for name in required if name.lower() not in fields]
    return messages


def read_units(history_fc: str, year: int) -> tuple[dict[str, Units], int]:
    """Units summed by APN for one year, and how many APNs appear more than once."""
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
    return units, sum(1 for count in counts.values() if count > 1)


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


def stage_rows(master_fc: str, history_fc: str, taz: dict[int, float],
               units_prev: dict[str, Units], scratch_gdb: str,
               year: int) -> tuple[str, dict]:
    """Build this year's rows in a scratch copy of the history schema."""
    spatial_reference = arcpy.SpatialReference(SPATIAL_REFERENCE)
    name = f"Parcel_History_Attributed_{year}_staged"
    staged_fc = os.path.join(scratch_gdb, name)
    arcpy.management.CreateFeatureclass(
        scratch_gdb, name, "POLYGON", template=history_fc,
        spatial_reference=spatial_reference)

    copied = copy_fields()
    read_fields = ["OID@", "SHAPE@", "APN", "COUNTY", "JURISDICTION"] + copied
    with arcpy.da.SearchCursor(master_fc, read_fields,
                               spatial_reference=spatial_reference) as cursor:
        parcels = [dict(zip(read_fields, row)) for row in cursor]
    for parcel in parcels:
        parcel["APN"] = clean_apn(parcel["APN"])
    # Largest polygon first within an APN, so carry_units gives it the units.
    parcels.sort(key=lambda p: (p["APN"] or "",
                                -(p["SHAPE@"].area if p["SHAPE@"] else 0)))

    carried = carry_units([p["APN"] for p in parcels], units_prev)
    unmapped = {"COUNTY": set(), "JURISDICTION": set()}
    null_taz = 0
    with arcpy.da.InsertCursor(staged_fc, STAGED_FIELDS()) as cursor:
        for parcel, units in zip(parcels, carried):
            codes = {}
            for field, values in unmapped.items():
                codes[field] = to_code(parcel[field], field.lower())
                raw = clean_apn(parcel[field])
                if codes[field] is None and raw is not None:
                    values.add(raw)
            zone = taz.get(parcel["OID@"])
            null_taz += zone is None
            cursor.insertRow(
                [parcel["SHAPE@"], year, parcel["APN"]]
                + [parcel[field] for field in copied]
                + [codes["COUNTY"], codes["JURISDICTION"], zone, *units])

    apn_counts = Counter(p["APN"] for p in parcels if p["APN"] is not None)
    stats = {
        "rows": len(parcels),
        "null_apn": len(parcels) - sum(apn_counts.values()),
        "duplicate_apn": sum(1 for count in apn_counts.values() if count > 1),
        "unmapped_county": sorted(unmapped["COUNTY"]),
        "unmapped_jurisdiction": sorted(unmapped["JURISDICTION"]),
        "null_taz": null_taz,
    }
    return staged_fc, stats


def run(write: bool, paths: dict | None = None) -> dict:
    """Stage this year's rows and write the review lists and QA summary."""
    if write:
        raise NotImplementedError("The versioned write is not available yet; run without --write.")
    config = {
        "PARCEL_MASTER": PARCEL_MASTER,
        "HISTORY_ATTRIBUTED": HISTORY_ATTRIBUTED,
        "TABULAR_SDE": TABULAR_SDE,
        "TAZ_SOURCE": TAZ_SOURCE,
        "SCRATCH_GDB": SCRATCH_GDB,
        "OUT_DIR": "outputs",
        **(paths or {}),
    }
    master = config["PARCEL_MASTER"]
    history = config["HISTORY_ATTRIBUTED"]
    scratch = config["SCRATCH_GDB"]
    tabular = os.path.abspath(config["TABULAR_SDE"])
    run_date = datetime.date.today()

    def out_path(stem):
        return dated_output_path(stem, out_dir=config["OUT_DIR"], today=run_date)

    if not arcpy.Exists(scratch):
        os.makedirs(os.path.dirname(scratch), exist_ok=True)
        arcpy.management.CreateFileGDB(os.path.dirname(scratch), os.path.basename(scratch))
    problems = check_source_fields(master, history)
    if problems:
        for message in problems:
            log.error(message)
        raise SystemExit("; ".join(problems))

    units_prev, dup_prev = read_units(history, PREVIOUS_YEAR)
    taz = taz_by_oid(master, config["TAZ_SOURCE"], scratch)
    staged_fc, stats = stage_rows(master, history, taz, units_prev, scratch, YEAR)
    staged = table_to_df(staged_fc, ["APN", "COUNTY", "JURISDICTION"] + UNIT_FIELDS)

    master_apns = {clean_apn(apn) for apn in staged["APN"]} - {None}
    new_apns = master_apns - units_prev.keys()
    retired = units_prev.keys() - master_apns
    retired_units = {apn: units_prev[apn] for apn in retired if any(units_prev[apn])}

    genealogy_table = resolve_table(tabular, GENEALOGY_TABLE_NAME, GENEALOGY_REVIEW_FIELDS)
    genealogy = table_to_df(genealogy_table, GENEALOGY_REVIEW_FIELDS)
    for column in ("apn_old", "apn_new"):
        genealogy[column] = genealogy[column].map(clean_apn)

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
        "same_apn": len(master_apns & units_prev.keys()),
        "new_apn": len(new_apns),
        "retired_apn": len(retired),
        "retired_apn_with_units": len(retired_units),
        "null_apn": stats["null_apn"],
        "duplicate_apn_master": stats["duplicate_apn"],
        "duplicate_apn_previous_year": dup_prev,
        "null_county": int(staged["COUNTY"].isna().sum()),
        "null_jurisdiction": int(staged["JURISDICTION"].isna().sum()),
        "null_taz": stats["null_taz"],
        "unmapped_county_values": "; ".join(stats["unmapped_county"]),
        "unmapped_jurisdiction_values": "; ".join(stats["unmapped_jurisdiction"]),
    }
    for i, unit in enumerate(("res", "tau", "cfa")):
        for part, values in totals.items():
            metrics[f"{unit}_{part}"] = values[i]

    new_review.to_csv(out_path(f"new_apns_{YEAR}"), index=False)
    retired_review.to_csv(out_path(f"retired_{PREVIOUS_YEAR}_apns_with_units"), index=False)
    build_qa_summary(metrics).to_csv(out_path("qa_summary"), index=False)

    blocking = []
    if any(totals["balance"]):
        res, tau, cfa = totals["balance"]
        blocking.append(f"Units do not balance: residential {res}, "
                        f"tourist accommodation {tau}, commercial floor area {cfa}.")
    for kind in ("county", "jurisdiction"):
        if stats[f"unmapped_{kind}"]:
            blocking.append(f"Unknown {kind} values: {', '.join(stats[f'unmapped_{kind}'])}.")
    if dup_prev > 0:
        blocking.append(f"{dup_prev} APNs appear more than once in {PREVIOUS_YEAR}.")

    return {"rows_staged": len(staged), "same_apn": metrics["same_apn"],
            "new_apn": len(new_apns), "retired_apn": len(retired),
            "retired_with_units": len(retired_units), "balance": totals["balance"],
            "blocking": blocking, "written": False, "version": None}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true",
                        help="insert into Parcel_History_Attributed (default is a dry run)")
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

    recap = "\n".join([f"Parcel history update {YEAR} ({mode})"]
                      + [f"{key}: {value}" for key, value in result.items()])
    log.info(recap)
    send_email(f"Parcel history update succeeded ({mode})", recap, RECEIVER_EMAIL)


if __name__ == "__main__":
    main()
