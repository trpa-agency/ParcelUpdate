"""Export the cumulative accounting data to CSV files. Read-only.

Writes one CSV per table to outputs/cumulative_accounting_csv_<date>/:
  - every SDE.Development_Right_* table in sde_tabular
  - the Tahoe APN Genealogy table
  - Parcel_Development_History attributes (no shapes), one file per year

Run:
    PY export_cumulative_accounting_csv.py                  this year's parcels
    PY export_cumulative_accounting_csv.py --years 2025 2026
    PY export_cumulative_accounting_csv.py --years all      every year, one file each
"""

import argparse
import datetime
import logging
import os

import arcpy
import pandas as pd

from parcel_history_lib import get_logger
from Parcel_History_Attributed_Update import (
    GENEALOGY_TABLE_NAME, HISTORY_ATTRIBUTED, HISTORY_LAYER, OUT_DIR, TABULAR_SDE, YEAR,
)

TABLE_PREFIX = "Development_Right_"
SKIP_FIELD_TYPES = {"Blob", "Raster", "Geometry"}
WHOLE_NUMBER_TYPES = {"SmallInteger", "Integer", "BigInteger", "OID"}

log = logging.getLogger("export_cumulative_accounting_csv")


def tabular_tables(workspace: str) -> dict[str, str]:
    """Short name to listed name for the tables to export. A table listed twice is kept once."""
    with arcpy.EnvManager(workspace=workspace):
        names = arcpy.ListTables() or []
    wanted = {}
    for name in sorted(names, key=len):
        short = name.split(".")[-1]
        if short.lower().startswith(TABLE_PREFIX.lower()) or short.lower() == GENEALOGY_TABLE_NAME.lower():
            wanted.setdefault(short, name)
    return dict(sorted(wanted.items()))


def export_rows(source: str, path: str, where: str | None = None) -> int:
    """Write the rows of a table or feature class to a CSV, without shapes. Returns the row count."""
    described = [f for f in arcpy.ListFields(source)
                 if f.type not in SKIP_FIELD_TYPES and not f.name.lower().startswith("shape")]
    fields = [f.name for f in described]
    with arcpy.da.SearchCursor(source, fields, where) as cursor:
        df = pd.DataFrame(list(cursor), columns=fields)
    # A whole-number field with blanks would otherwise be written as 2.0.
    for f in described:
        if f.type in WHOLE_NUMBER_TYPES:
            df[f.name] = df[f.name].astype("Int64")
    df.to_csv(path, index=False, encoding="utf-8-sig")
    log.info("%s | rows: %s | columns: %s", os.path.basename(path), len(df), len(fields))
    return len(df)


def history_years(history_fc: str) -> list[int]:
    with arcpy.da.SearchCursor(history_fc, ["YEAR"], sql_clause=("DISTINCT", None)) as cursor:
        return sorted({int(year) for year, in cursor if year is not None})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--years", nargs="+", default=[str(YEAR)],
                        help=f"years of {HISTORY_LAYER} to export, or 'all' (default {YEAR})")
    parser.add_argument("--tabular", default=TABULAR_SDE, help="sde_tabular connection")
    parser.add_argument("--history", default=HISTORY_ATTRIBUTED, help=f"{HISTORY_LAYER} path")
    parser.add_argument("--out-dir", default=OUT_DIR)
    args = parser.parse_args()
    get_logger("export_cumulative_accounting_csv")

    folder = os.path.join(args.out_dir, f"cumulative_accounting_csv_{datetime.date.today():%Y-%m-%d}")
    os.makedirs(folder, exist_ok=True)
    log.info("Writing to %s", folder)

    available = history_years(args.history)
    if [y.lower() for y in args.years] == ["all"]:
        years = available
    else:
        years = [int(y) for y in args.years]
        missing = [y for y in years if y not in available]
        if missing:
            raise SystemExit(f"{HISTORY_LAYER} has no rows for {missing}. It has {available}.")

    tables = tabular_tables(args.tabular)
    if not tables:
        raise SystemExit(f"No {TABLE_PREFIX} tables were found in {args.tabular}.")
    for short, listed in tables.items():
        export_rows(os.path.join(args.tabular, listed), os.path.join(folder, short + ".csv"))
    for year in years:
        export_rows(args.history, os.path.join(folder, f"{HISTORY_LAYER}_{year}.csv"),
                    f"YEAR = {year}")

    log.info("Done. %s tables and %s years of %s exported.", len(tables), len(years), HISTORY_LAYER)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
