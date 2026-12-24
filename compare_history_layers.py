"""Read-only comparison of the parcel history layers in SDE.Parcels.

For Parcel_History_Attributed and Parcel_Development_History, shows the
rows per year and the unit totals for each, lists the edit versions, and compares the
previous year's units APN by APN between Parcel_History_Attributed and
Parcel_Development_History. Nothing is edited.

Run: python compare_history_layers.py
"""

import argparse
import logging
import os
from collections import Counter

import arcpy
import pandas as pd

from parcel_history_lib import clean_apn, dated_output_path, get_logger
from Parcel_History_Attributed_Update import (
    PREVIOUS_YEAR, STAGED_FIELDS, UNIT_FIELDS, VECTOR_SDE, YEAR,
)

DATASET = "SDE.Parcels"
LAYER_A = "Parcel_History_Attributed"
LAYER_B = "Parcel_Development_History"

log = logging.getLogger("compare_history_layers")


def history_layers(workspace: str, dataset: str) -> dict[str, str]:
    """Short name to full path, for the two layers being compared."""
    with arcpy.EnvManager(workspace=workspace):
        names = arcpy.ListFeatureClasses(feature_dataset=dataset) or []
    folder = os.path.join(workspace, dataset) if dataset else workspace
    return {n.split(".")[-1]: os.path.join(folder, n) for n in names
            if n.split(".")[-1] in (LAYER_A, LAYER_B)}


def describe_layer(name: str, path: str) -> pd.DataFrame:
    """Units and APN for every row of the last two years; logs the layer's shape."""
    fields = {f.name.lower(): f for f in arcpy.ListFields(path)}
    missing = [f for f in STAGED_FIELDS() if f != "SHAPE@" and f.lower() not in fields]
    try:
        versioned = arcpy.Describe(path).isVersioned
    except Exception:
        versioned = "unknown"
    log.info("%s | versioned: %s | fields: %s | fields the update script needs that are missing: %s",
             name, versioned, len(fields), ", ".join(missing) or "none")
    empty = pd.DataFrame(columns=["YEAR", "APN"] + UNIT_FIELDS)
    if "year" not in fields:
        log.info("%s | no YEAR field, so it is not a year-by-year layer; skipped", name)
        return empty

    with arcpy.da.SearchCursor(path, ["YEAR"]) as cursor:
        years = Counter(year for year, in cursor)
    log.info("%s | rows by year: %s", name,
             ", ".join(f"{y}: {n}" for y, n in sorted(years.items(), key=lambda p: str(p[0]))))

    if any(f.lower() not in fields for f in ["APN"] + UNIT_FIELDS):
        log.info("%s | no APN or unit fields, so units are not compared", name)
        return empty
    with arcpy.da.SearchCursor(path, ["YEAR", "APN"] + UNIT_FIELDS,
                               f"YEAR >= {PREVIOUS_YEAR}") as cursor:
        df = pd.DataFrame(list(cursor), columns=["YEAR", "APN"] + UNIT_FIELDS)
    df["APN"] = df["APN"].map(clean_apn)
    for year, group in df.groupby("YEAR"):
        totals = ", ".join(f"{f}: {group[f].fillna(0).sum():,.0f}" for f in UNIT_FIELDS)
        log.info("%s | %s | rows: %s | %s", name, year, len(group), totals)
    return df


def compare_units(a: pd.DataFrame, b: pd.DataFrame, year: int) -> pd.DataFrame:
    """One row per APN whose units differ, or that is in only one layer, for one year."""
    def by_apn(df):
        rows = df[(df["YEAR"] == year) & df["APN"].notna()]
        return rows.groupby("APN")[UNIT_FIELDS].sum()

    merged = by_apn(a).join(by_apn(b), how="outer", lsuffix="_A", rsuffix="_B", sort=True)
    in_a = merged[[f + "_A" for f in UNIT_FIELDS]].notna().any(axis=1)
    in_b = merged[[f + "_B" for f in UNIT_FIELDS]].notna().any(axis=1)
    merged.insert(0, "in_A", in_a)
    merged.insert(1, "in_B", in_b)
    differs = ~(in_a & in_b)
    for f in UNIT_FIELDS:
        differs |= (merged[f + "_A"].fillna(0) - merged[f + "_B"].fillna(0)).abs() > 0.0001
    return merged[differs].reset_index()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workspace", default=VECTOR_SDE)
    parser.add_argument("--dataset", default=DATASET)
    args = parser.parse_args()
    get_logger("compare_history_layers")

    layers = history_layers(args.workspace, args.dataset)
    log.info("History layers in %s: %s", args.dataset or args.workspace, ", ".join(layers) or "none")
    units = {name: describe_layer(name, path) for name, path in layers.items()}

    try:
        versions = [v.name for v in arcpy.da.ListVersions(args.workspace)]
        log.info("Versions: %s", ", ".join(versions))
    except Exception as e:
        log.info("Versions could not be listed (%s)", type(e).__name__)

    if LAYER_A in units and LAYER_B in units:
        for year in (PREVIOUS_YEAR, YEAR):
            diff = compare_units(units[LAYER_A], units[LAYER_B], year)
            only_a = int((diff["in_A"] & ~diff["in_B"]).sum())
            only_b = int((~diff["in_A"] & diff["in_B"]).sum())
            log.info("%s | APNs that differ: %s (only in %s: %s, only in %s: %s, in both with "
                     "different units: %s)", year, len(diff), LAYER_A, only_a, LAYER_B, only_b,
                     len(diff) - only_a - only_b)
            if len(diff):
                path = dated_output_path(f"history_layer_differences_{year}")
                diff.to_csv(path, index=False)
                log.info("Wrote %s (A is %s, B is %s)", path, LAYER_A, LAYER_B)
    else:
        log.info("%s and %s were not both found, so units were not compared", LAYER_A, LAYER_B)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
