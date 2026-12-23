# Design: Parcel_History_Attributed 2026 Update and Genealogy Table Update

**Date:** Dec. 21, 2026
**Branch:** `parcel-history-attributed-2026`
**Status:** Approved Dec. 21, 2026 (revision 3)

Two scripts, run in this order:

1. `Genealogy_Update.py` adds the 2026 APN changes to the Tahoe APN Genealogy table.
2. `Parcel_History_Attributed_Update.py` appends the 2026 parcels to Parcel_History_Attributed
   and uses the updated genealogy table to build the manual review list.

Sections below cover script 2 first, since it was designed first. Script 1 is under
"Genealogy table update".

## Intent

Add the 2026 year-end parcel snapshot to `SDE.Parcels\SDE.Parcel_History_Attributed` (served as
Cumulative Accounting MapServer layer 0, Parcel Development History). The script copies the
current Parcel_Master parcels and attributes as `YEAR = 2026` rows through a versioned edit.

The `YEAR = 2025` rows hold the base units. Residential Units, Tourist Accommodation Units, and
Commercial Floor Area carry over to the 2026 row with the same APN. Everything else is manual:
staff set units for new APNs, and staff apply the 2026 changes found in the permit data. The
script's job for the manual part is to hand staff a complete, well-researched list.

## Goals

- One standalone script, run on the server, repeatable next year by changing the year.
- 2026 rows match Parcel_Master one to one (geometry and attributes).
- Same-APN parcels start 2026 with their 2025 units.
- A review list of every APN change, with genealogy research attached, so no 2025 development
  is lost without someone seeing it.

## Non-goals

- Assigning units to new APNs. The script suggests predecessors and never writes their units.
- Reading permit data or applying 2026 permit changes. Staff do that by hand in the version.
- Reconcile and post. Left manual, same as `Parcel_History.py`.
- Editing the genealogy table or the Reporting repo.
- Changing any 2025 or earlier rows.

## Anti-goals

- Units on a retired 2025 APN disappearing with no record of where they should go.
- A second run appending a duplicate set of 2026 rows.
- Writing to SDE.DEFAULT directly.

## Constraints

- Same database as Parcel_Master: `sql12`, database `sde`, feature dataset `SDE.Parcels`.
- Target is versioned. Edits go to a dated child version of SDE.DEFAULT.
- Credentials come from `passwords.txt` (gitignored), as in the sibling scripts.
- Runs in `arcgispro-py3` with no extra packages.
- Target schema is fixed. No fields are added to the versioned feature class.

## Approaches considered

1. **Carry over by same APN only; research APN changes into a review list (chosen).** The
   script writes only values it is certain of. Splits, merges, and renames are decided by a
   person, with the updated genealogy table supplying suggestions.
2. **Automatic carry over through genealogy and spatial overlap.** The first draft of this
   design. Rejected: it writes guesses into the layer, and split allocation is a judgment call.
3. **Rerun the full Reporting ETL with a 2026 column.** Not possible yet: the 2026 unit CSVs do
   not exist.

## Design

**Script:** `Parcel_History_Attributed_Update.py` at the repo root. Year, paths, service URLs,
and email addresses are constants at the top. Standard `logging` to console and a dated log
file. Success or failure email with a recap, as in `Parcel_History.py`.

**Modes**

- Default is a dry run: build the 2026 rows in `C:\temp\gis\ParcelHistoryAttributed.gdb`, write the QA and
  review CSVs, and touch nothing in SDE.
- `--write` creates version `SDE.Parcel_History_Attributed_<date>` from SDE.DEFAULT, creates a
  connection file pointed at it, opens an `arcpy.da.Editor` session, and inserts the staged
  rows. Any error discards the edit session.
- `--write` stops if `YEAR = 2026` rows already exist in DEFAULT or in the version.
- `--write` also stops if any version named `Parcel_History_Attributed_<anything>` exists,
  if the QA summary has a blocking problem, if the layer is not registered as versioned, or
  if the new connection file does not point at the new version. After the insert is saved
  it counts the 2026 rows in the version and compares that with the rows staged. (Amended
  during the build, Dec. 21, 2026.)
- Blocking problems: a nonzero unit balance, unmapped county or jurisdiction values,
  duplicate APNs in the 2025 rows, fractional unit values, no 2025 rows, a staged row count
  that differs from Parcel_Master or from 2025 by more than `MAX_ROW_CHANGE`, and more null
  TAZ values than `MAX_NULL_TAZ`.

**Attributes**

| Target field | Source |
|---|---|
| YEAR | 2026 constant |
| Shape, APN, PPNO, APO_ADDRESS, OWNERSHIP_TYPE, COUNTY_LANDUSE_DESCRIPTION, EXISTING_LANDUSE, REGIONAL_LANDUSE, AS_SUM, TAX_SUM, YEAR_BUILT, PLAN_ID, PLAN_NAME, ZONING_ID, ZONING_DESCRIPTION, TOWN_CENTER, LOCATION_TO_TOWNCENTER, WITHIN_TRPA_BNDY, PARCEL_ACRES, PARCEL_SQFT, WITHIN_BONUSUNIT_BNDY, JURISDICTION, COUNTY | Parcel_Master, same field name |
| TAZ | Spatial join of parcel centroid to the TAZ layer, as in the 2025 build |
| Residential_Units, TouristAccommodation_Units, CommercialFloorArea_SqFt | 2025 row with the same APN; 0 when there is none |
| Assessor_Units | Parcel_Master `UNITS`, converted from text to a whole number; `N/A`, blank, and anything that is not a whole number stay null. Filled only when `COPY_ASSESSOR_FIELDS` is on. Changed Dec. 23, 2026 at Mason's request; it was left null before, as it is for all 61,240 rows in 2025 |
| GlobalID, editor tracking fields | Generated by the geodatabase |

The Parcel_Master field names are taken from the sibling scripts and have not been read from
SDE yet. The script checks at startup that every mapped source field exists and stops with a
clear message if one does not.

**Units**

- **Same APN in 2025:** copy the three values.
- **New APN (no 2025 row):** write 0 for all three. The 2025 rows have no nulls in these
  fields, so 0 keeps the layer consistent. The parcel goes on the review list.

**APN change research (read only, feeds the review list)**

For each new 2026 APN, the script looks for predecessors among the retired 2025 APNs (in 2025,
gone from Parcel_Master):

- Genealogy table, read after `Genealogy_Update.py` has run: rows where `apn_new` is the new
  APN and `apn_old` is a 2025 APN. Carries `event_type`, `is_primary`, `overlap_pct`,
  `source`, and `verified`.
- The old APN is usually retired, but not always. When a parcel is split and the parent keeps
  its number, the parent is still active in 2026 and keeps its 2025 units through the same APN
  carry over. Those rows are listed too, marked `old_apn_status = active`, because someone may
  need to move units from the parent to the new child by hand. (Amended during the build,
  Dec. 21, 2026.)

The same lookup runs from the other side for each retired 2025 APN that has nonzero units.
This script does no spatial pairing of its own. Pair detection lives in `Genealogy_Update.py`
so there is one implementation of it. A new or retired APN with no genealogy row is listed
with source NONE.

**Outputs** (dated, in `outputs/`, gitignored)

- `new_apns_2026.csv`: one row per new APN and candidate predecessor. New APN, old APN,
  genealogy source (or NONE), event type, `is_primary`, overlap percent, the old APN's
  2025 residential, TAU, and CFA values, and `old_apn_status` (retired or active). This is the
  manual update list.
- `retired_2025_apns_with_units.csv`: every 2025 APN with nonzero values that is gone in 2026,
  its values, and its candidate successors. Every row here needs a home before the version is
  posted.
- `qa_summary.csv`: row counts for Parcel_Master, staged 2026, and 2025; duplicate APNs; null
  counts for APN, JURISDICTION, COUNTY, and TAZ; counts of same, new, and retired APNs; and the
  three unit totals for 2025, for 2026 as staged, and for the retired APNs. The staged 2026
  total plus the retired total must equal the 2025 total exactly.

## Genealogy table update (`Genealogy_Update.py`)

**Intent.** The Tahoe APN Genealogy table (Cumulative Accounting MapServer table 1) was last
loaded Mar. 25, 2026. This script adds the APN changes recorded by the parcel updates since
then, so the table is current before the 2026 history rows are built.

**What the parcel update history gives us.** Each county parcel update runs
`CountyParcel_Load_OldNew.py`, which appends to `sde_tabular.Parcel_APN_NewOld` one row per
APN that appeared or disappeared: `APN`, `Status` (`New APN` or `Old APN`), and
`DiscoveryDate`. It records that an APN changed and when. It does not record which old APN
became which new APN, so pairs have to be worked out from geometry.

**Steps**

1. **Retired APNs:** `Old APN` rows in `Parcel_APN_NewOld` with `DiscoveryDate` on or after
   the start date, plus any APN in the `YEAR = 2025` rows of Parcel_History_Attributed that is
   not in Parcel_Master. The second set catches anything the log missed. APNs back in
   Parcel_Master are dropped.
2. **New APNs:** `New APN` rows from the same period, plus any Parcel_Master APN with no 2025
   row. APNs no longer in Parcel_Master are dropped.
3. **Geometry:** retired parcels from the 2025 rows of Parcel_History_Attributed, falling back
   to `SDE.Parcel_History`, which keeps inactive parcels. New parcels from Parcel_Master.
4. **Pairing:** dissolve each side by APN first, so duplicate or stacked polygons for one APN
   cannot inflate an overlap share (amended during the build, Dec. 21, 2026). Then intersect
   retired with new. Keep a pair when the overlap covers at least 50
   percent of the old parcel or at least 50 percent of the new parcel. The second test is what
   catches a split into three or more children. The 50 percent threshold matches
   `SPATIAL_GENEALOGY_OVERLAP_THRESHOLD` in the Reporting ETL.
5. **Classify:** one old to one new is a rename, one old to many is a split, and many old to
   one is a merge. `is_primary = 1` goes to the child with the largest share of the parent.
6. **Skip known pairs:** drop any `apn_old` and `apn_new` pair already in the table.
7. **Write:** append the new rows to the table, and write the same rows to a dated CSV.

**Values written for new rows**

| Field | Value |
|---|---|
| event_id | New 8-character hex id, shared by all rows of one split or merge |
| apn_old, apn_new, apn_old_raw, apn_new_raw | The APNs as stored in the parcel layers |
| change_year, change_date | Year and date of `DiscoveryDate`; 2026 with no date for pairs not in the log |
| event_type, n_parents, n_children, is_primary, overlap_pct | From steps 4 and 5 |
| source, source_priority | `PARCEL_UPDATE`, 4 (same rank as SPATIAL; a new source name so the rows can be traced) |
| confidence | HIGH at 95 percent overlap or more, MEDIUM at 75, LOW below that |
| verified | 0, until a person confirms the pair |
| added_date | Run date |
| is_el_dorado, in_fc_old, in_fc_new, lost_apn | Filled the same way `build_genealogy_tahoe.py` fills them |

**Modes.** Default is a dry run that writes only the CSVs. `--write` appends to the table.
A rerun adds nothing, because known pairs are skipped.

**Outputs** (dated, in `outputs/`, gitignored)

- `genealogy_new_pairs.csv`: the rows added, in the table's column layout. On a `--write` run
  that appends rows, the record is written to `genealogy_new_pairs_<date>_written_<HHMMSS>.csv`
  and is never overwritten. (Amended during the build, Dec. 21, 2026.)
- `genealogy_unpaired.csv`: retired APNs with no successor and new APNs with no predecessor.
  New APNs with no predecessor are often new subdivisions of land that had no parcel, or
  parcels that entered the TRPA boundary filter. These need a manual look.

**Start date.** A constant, set to Jan. 1, 2026, not Mar. 25. The table has only 23 rows for
2026, and pairs already in it are skipped, so starting at Jan. 1 closes any gap at no cost.

**Where the table lives.** `sde_tabular` on `sql12`, the same database as
`Parcel_APN_NewOld`. The table is unversioned, so `--write` appends with a plain insert cursor
through `db_connections/ConnectionFile_Tabular.sde`, the way `CountyParcel_Load_OldNew.py`
writes to `Parcel_APN_NewOld`. No version or edit session is involved.

- The table's name in `sde_tabular` is not confirmed. It is a constant at the top of the
  script. At startup the script checks that the table exists and has the expected columns. If
  it does not, the script stops and lists the tables in `sde_tabular` with "geneal" in the name.
- Before appending, `--write` exports the current table to a dated, time-stamped CSV in
  `outputs/` as a backup. A backup is never overwritten, so a second write on the same day
  keeps the first run's backup. (Amended during the build, Dec. 21, 2026.)
- The Reporting repo builds `apn_genealogy_tahoe.csv` from four source files, and no script in
  either repo loads it to SDE. If the table is ever reloaded from that CSV, rows appended here
  would be wiped. `genealogy_new_pairs.csv` is the record to merge back into the Reporting
  source files so that cannot lose anything.

## Amendments found while planning (Dec. 21, 2026)

- **Assessor attributes are null in every existing year.** PPNO, APO_ADDRESS, OWNERSHIP_TYPE,
  COUNTY_LANDUSE_DESCRIPTION, EXISTING_LANDUSE, AS_SUM, TAX_SUM, and YEAR_BUILT have no values
  for 2012 through 2025. The 2026 rows will be the first with these filled from Parcel_Master.
  A constant, `COPY_ASSESSOR_FIELDS`, turns this off if 2026 should match earlier years.
- **COUNTY and JURISDICTION are two to four letter codes** in the layer (WA, CC, DG, EL, PL,
  and CSLT for jurisdiction). Parcel_Master values are converted to these codes. Any value that
  cannot be converted is reported in QA and blocks `--write`.
- **The history script reads the genealogy table from `sde_tabular`,** the same table
  `Genealogy_Update.py` writes, not the REST service.
- **An existing edit version is never deleted.** It may hold manual unit edits. `--write`
  stops if any version named `Parcel_History_Attributed_<anything>` exists, whatever its date
  or owner, and names it. DEFAULT has no 2026 rows until the version is posted, so checking
  only today's version name would let a second `--write` on a later day insert the year
  twice. After posting, delete the version before running `--write` again. (Amended during
  the build, Dec. 21, 2026.)

## Known data notes

- Service 2025 totals today are 49,019 residential units, 10,761 TAUs, and 6,583,769 square
  feet of CFA. The April 2026 build notes show 49,078, 10,738, and 6,533,405. The carry over
  uses what is in SDE now.
- The genealogy table was loaded Mar. 25, 2026 and has 23 rows with `change_year = 2026`.
  Later changes come from `Genealogy_Update.py`.
- The genealogy table has a 2026 pair recorded in both directions (090-153-012 and
  090-153-013). The history script only uses a pair when the old APN is absent from
  Parcel_Master and the new APN is present.
- `Parcel_APN_NewOld` skips APNs with certain prefixes (880, 881, 910, and others) and, for
  new APNs, parcels outside the TRPA boundary. The comparison against the 2025 rows covers
  what that filter leaves out.
- TAZ is null on 124 of the 2025 rows. Expect a similar count in 2026.

## Left to the builder

- Exact TAZ layer path (SDE feature class or the service used by the Reporting ETL).
- Batch size and progress logging for the insert.
- Whether the spatial step runs in `memory` or the scratch geodatabase.
