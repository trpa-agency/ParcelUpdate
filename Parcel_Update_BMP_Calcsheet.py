"""
BMP Calc Sheet update

Part 1 (ArcGIS):  Build BMP_Update.csv from SDE.Parcel_Master + R Factor layer.
Part 2 (Excel):   Copy the official bmp_calc.xlsx, load the new parcel data into
                  the Parcels sheet, fix the validapn name and Parcel ranges,
                  update the date and default APN, re-protect, and save under a
                  new name.

Part 2 drives Excel itself (pywin32, included with ArcGIS Pro's Python), so it
must run on a Windows machine with Excel installed. Excel keeps all formatting,
validation, names and protection exactly as it would if done by hand.
"""
import arcpy
import os
import csv
import re
import shutil
import datetime
import win32com.client as win32

arcpy.env.overwriteOutput = True

# =======================================================
# PART 1 - Build BMP_Update.csv (GIS)
# =======================================================

# Paths
filePath = r"F:/GIS/PARCELUPDATE/Workspace"
gdb_path = os.path.join(filePath, "vector.sde")
parcel_master = os.path.join(gdb_path, "SDE.Parcel_Master")

rfactor_fc = r"F:\GIS\GIS_DATA\R Factor\rfactor_a_ca693.shp"

scratch_gdb = arcpy.env.scratchGDB

# Intermediate outputs
parcel_points = os.path.join(scratch_gdb, "parcel_master_pts")
parcel_points_join = os.path.join(scratch_gdb, "parcel_master_pts_join")

# -------------------------------------------------------
# 1. Convert Parcel_Master polygons to points
# -------------------------------------------------------
arcpy.management.FeatureToPoint(
    in_features=parcel_master,
    out_feature_class=parcel_points,
    point_location="INSIDE"
)

# -------------------------------------------------------
# 2. Keep only required fields
# -------------------------------------------------------
keep_fields = ["APN", "APO_ADDRESS", "SOIL_2003", "PARCEL_ACRES"]

all_fields = [f.name for f in arcpy.ListFields(parcel_points)
              if f.type not in ("OID", "Geometry")]

fields_to_delete = [f for f in all_fields if f.upper() not in keep_fields]

if fields_to_delete:
    arcpy.management.DeleteField(parcel_points, fields_to_delete)

# -------------------------------------------------------
# 3. Rename SOIL_2003 to MUSYM
# -------------------------------------------------------
arcpy.management.AlterField(
    in_table=parcel_points,
    field="SOIL_2003",
    new_field_name="MUSYM",
    new_field_alias="MUSYM"
)

# -------------------------------------------------------
# 4. Add R_Factor field
# -------------------------------------------------------
arcpy.management.AddField(
    in_table=parcel_points,
    field_name="R_Factor",
    field_type="DOUBLE"
)

# -------------------------------------------------------
# 5. Spatial join to R Factor layer
# -------------------------------------------------------
arcpy.analysis.SpatialJoin(
    target_features=parcel_points,
    join_features=rfactor_fc,
    out_feature_class=parcel_points_join,
    join_operation="JOIN_ONE_TO_ONE",
    join_type="KEEP_ALL",
    match_option="INTERSECT"
)

# -------------------------------------------------------
# 6. Populate R_Factor from r_mean
# -------------------------------------------------------
arcpy.management.CalculateField(
    in_table=parcel_points_join,
    field="R_Factor",
    expression="!r_mean!",
    expression_type="PYTHON3"
)

# -------------------------------------------------------
# 7. Export final table to c:\temp
# -------------------------------------------------------
out_folder = r"C:\temp"
os.makedirs(out_folder, exist_ok=True)
csv_path = os.path.join(out_folder, "BMP_Update.csv")

final_fields = ["APN", "APO_ADDRESS", "MUSYM", "PARCEL_ACRES", "R_Factor"]
field_mappings = arcpy.FieldMappings()
field_mappings.addTable(parcel_points_join)
for fm in [f.name for f in field_mappings.fields]:
    if fm not in final_fields:
        field_mappings.removeFieldMap(field_mappings.findFieldMapIndex(fm))

arcpy.conversion.TableToTable(
    in_rows=parcel_points_join,
    out_path=out_folder,
    out_name="BMP_Update.csv",
    field_mapping=field_mappings
)

print(f"BMP_Update table saved to {csv_path}")


# =======================================================
# PART 2 - Update the BMP Calc spreadsheet (Excel)
# =======================================================


PASSWORD = "Fordf150"

src_xlsx = (r"F:\Environmental Improvement\Programs\SMP\Resources"
            r"\BMP CalcSheet\Official Version\bmp_calc.xlsx")
calc_folder = r"C:\temp\calc"
work_xlsx = os.path.join(calc_folder, "bmp_calc.xlsx")

today = datetime.date.today()
final_xlsx = os.path.join(calc_folder, f"bmp_calc_{today:%Y%m%d}.xlsx")

CALC_SHEET = "Calc_Sheet"
PARCEL_SHEET_NAMES = ("Parcels", "Parcel")   # whichever exists
DEFAULT_APN = "1318-26-101-011"              # Calc_Sheet C6
EDIT_DATE_CELL = "O81"                       # Calc_Sheet
APN_ENTRY_CELL = "C6"                        # Calc_Sheet
LOCKED_CELLS = ["N8"]                        # Calc_Sheet - Map Unit must stay locked
REHIDE_PARCELS = True                        # put Parcels sheet back to hidden when done

# Excel constants
xlUp = -4162
xlSheetVisible = -1
xlCellTypeFormulas = -4123
xlErrors = 16
xlValidateList = 3
xlOpenXMLWorkbook = 51


def read_bmp_csv(path):
    """Return rows of (APN, ADDRESS, MUSYM, ACRES, R_FACTOR) from BMP_Update.csv."""
    def text(v):
        v = (v or "").strip()
        return v if v else None

    def number(v):
        v = (v or "").strip()
        if not v:
            return None
        try:
            return float(v)
        except ValueError:
            return v

    with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
        reader = csv.DictReader(f)
        cols = {h.strip().upper(): h for h in reader.fieldnames}
        needed = ["APN", "APO_ADDRESS", "MUSYM", "PARCEL_ACRES", "R_FACTOR"]
        missing = [c for c in needed if c not in cols]
        if missing:
            raise ValueError(f"BMP_Update.csv is missing columns: {missing}. "
                             f"Found: {reader.fieldnames}")

        rows, skipped = [], 0
        for r in reader:
            apn = text(r[cols["APN"]])
            if apn is None:
                skipped += 1
                continue
            rows.append((
                apn,                                  # A  APN
                text(r[cols["APO_ADDRESS"]]),         # B  ADDRESS
                text(r[cols["MUSYM"]]),               # C  MUSYM
                number(r[cols["PARCEL_ACRES"]]),      # D  ACRES
                number(r[cols["R_FACTOR"]]),          # E  R_FACTOR
            ))
    if skipped:
        print(f"  Skipped {skipped} CSV rows with no APN")
    return rows


def find_sheet(wb, names):
    existing = {ws.Name.lower(): ws for ws in wb.Worksheets}
    for n in names:
        if n.lower() in existing:
            return existing[n.lower()]
    raise ValueError(f"None of these sheets found: {names}. "
                     f"Sheets in workbook: {list(existing)}")


rows = read_bmp_csv(csv_path)
record_count = len(rows)
new_last_row = record_count + 1          # row 1 is the header
print(f"\nLoaded {record_count} parcels from {csv_path}")

# a. Copy the official workbook to C:\temp\calc
os.makedirs(calc_folder, exist_ok=True)
shutil.copy2(src_xlsx, work_xlsx)
print(f"Copied official workbook to {work_xlsx}")

warnings = []
excel = win32.DispatchEx("Excel.Application")
excel.Visible = False
excel.DisplayAlerts = False
wb = None

try:
    wb = excel.Workbooks.Open(work_xlsx)

    # b. Unprotect workbook and every sheet (remember which were protected)
    wb.Unprotect(PASSWORD)
    protected_sheets = set()
    for ws in wb.Worksheets:
        if ws.ProtectContents:
            protected_sheets.add(ws.Name)
        ws.Unprotect(PASSWORD)

    # c. Unhide the Parcels sheet
    parcel_ws = find_sheet(wb, PARCEL_SHEET_NAMES)
    original_visibility = parcel_ws.Visible
    parcel_ws.Visible = xlSheetVisible

    # Replace columns A-E (headers in row 1 are kept)
    old_last_row = parcel_ws.Cells(parcel_ws.Rows.Count, 1).End(xlUp).Row
    clear_to = max(old_last_row, new_last_row)
    parcel_ws.Range(f"A2:E{clear_to}").ClearContents()
    parcel_ws.Range(f"A2:A{new_last_row}").NumberFormat = "@"   # keep APNs as text
    parcel_ws.Range(f"A2:E{new_last_row}").Value = rows
    print(f"{parcel_ws.Name}: replaced A-E "
          f"({old_last_row - 1} old records -> {record_count} new records)")

    # Name Manager: update validapn to the new record count
    validapn = None
    for nm in wb.Names:
        if nm.Name.split("!")[-1].lower() == "validapn":
            validapn = nm
            break
    if validapn is None:
        warnings.append("Name 'validapn' not found in Name Manager.")
    else:
        old_ref = validapn.RefersTo
        if re.search(r"\d+$", old_ref):
            # e.g. =Parcels!$A$2:$A$61234  -> set the last row
            new_ref = re.sub(r"\d+$", str(new_last_row), old_ref)
        elif re.search(r"OFFSET\(", old_ref, re.I):
            # e.g. =OFFSET(Parcels!$A$2,0,0,61233,1) -> set the row count
            new_ref = re.sub(r"(OFFSET\([^,]+,[^,]+,[^,]+,\s*)\d+",
                             rf"\g<1>{record_count}", old_ref, flags=re.I)
        else:
            new_ref = old_ref
            warnings.append(f"validapn refers to '{old_ref}' - not a pattern "
                            f"this script recognises. Update it by hand.")
        if new_ref != old_ref:
            validapn.RefersTo = new_ref
        print(f"validapn: {old_ref}  ->  {new_ref}")

    # d. Make sure every formula that reads the Parcels sheet covers ALL parcels
    #    e.g. DGET(Parcel!A1:D62000,"ADDRESS",Parcel!F1:F2)
    #    Small ranges (like the F1:F2 criteria) are left alone.
    sheet = re.escape(parcel_ws.Name)
    range_re = re.compile(
        rf"((?:'{sheet}'|{sheet})!\$?[A-Z]{{1,3}}\$?)(\d+)(:\$?[A-Z]{{1,3}}\$?)(\d+)",
        re.I)

    def widen(m):
        start, end = int(m.group(2)), int(m.group(4))
        if end - start < 10 or end >= new_last_row:
            return m.group(0)
        return f"{m.group(1)}{m.group(2)}{m.group(3)}{new_last_row}"

    formula_changes = 0
    for ws in wb.Worksheets:
        if ws.Name == parcel_ws.Name:
            continue
        try:
            cells = ws.UsedRange.SpecialCells(xlCellTypeFormulas)
        except Exception:
            continue  # no formulas on this sheet
        for cell in cells:
            f = cell.Formula
            nf = range_re.sub(widen, f)
            if nf == f:
                continue
            if cell.HasArray:
                warnings.append(f"{ws.Name}!{cell.Address} is an array formula "
                                f"with a short Parcel range - check by hand.")
                continue
            cell.Formula = nf
            formula_changes += 1
            print(f"  {ws.Name}!{cell.Address}: {f}  ->  {nf}")
    print(f"Formulas widened to row {new_last_row}: {formula_changes}")

    calc_ws = wb.Worksheets(CALC_SHEET)

    # Verify the APN entry field's data validation
    try:
        v = calc_ws.Range(APN_ENTRY_CELL).Validation
        print(f"{CALC_SHEET}!{APN_ENTRY_CELL} validation: type={v.Type}, "
              f"source={v.Formula1}")
        if v.Type != xlValidateList or "validapn" not in str(v.Formula1).lower():
            warnings.append(f"{APN_ENTRY_CELL} validation is not a list using "
                            f"validapn (source: {v.Formula1}). Check it.")
    except Exception:
        warnings.append(f"No data validation found on {CALC_SHEET}!{APN_ENTRY_CELL}.")

    # Edit date (O81) -> today
    date_cell = calc_ws.Range(EDIT_DATE_CELL)
    date_cell.Value = (today - datetime.date(1899, 12, 30)).days  # Excel date serial
    if date_cell.NumberFormat == "General":
        date_cell.NumberFormat = "m/d/yyyy"

    # Default APN (C6)
    calc_ws.Range(APN_ENTRY_CELL).Value = DEFAULT_APN

    # Map Unit (N8) stays locked
    for addr in LOCKED_CELLS:
        calc_ws.Range(addr).Locked = True

    # Recalculate and look for errors on the calc sheet
    excel.CalculateFull()
    try:
        err_cells = calc_ws.UsedRange.SpecialCells(xlCellTypeFormulas, xlErrors)
        warnings.append(f"{err_cells.Count} formula cell(s) on {CALC_SHEET} show "
                        f"errors with APN {DEFAULT_APN}: {err_cells.Address}")
    except Exception:
        print(f"No formula errors on {CALC_SHEET} with APN {DEFAULT_APN}")

    # Put Parcels sheet back the way it was
    if REHIDE_PARCELS:
        parcel_ws.Visible = original_visibility

    # Protect sheets and workbook, save under a new name
    for ws in wb.Worksheets:
        if ws.Name in protected_sheets or ws.Name.lower() == CALC_SHEET.lower():
            ws.Protect(PASSWORD)
    wb.Protect(PASSWORD, True, False)   # protect structure
    wb.SaveAs(final_xlsx, FileFormat=xlOpenXMLWorkbook)
    print(f"\nSaved updated calc sheet to {final_xlsx}")

finally:
    if wb is not None:
        wb.Close(SaveChanges=False)
    excel.Quit()

if warnings:
    print("\nCHECK THESE:")
    for w in warnings:
        print(f"  - {w}")