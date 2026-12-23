# Parcel_History_Attributed 2026 and Genealogy Update Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Two standalone scripts: one adds the 2026 APN changes to the Tahoe APN Genealogy table, and one appends the 2026 parcel snapshot to `Parcel_History_Attributed` through a versioned edit, with 2025 units carried over by same APN and review lists for everything else.

**Architecture:** All decision logic lives in one pure pandas module, `parcel_history_lib.py`, tested with plain pytest. Each script is a thin arcpy layer (read, intersect, stage, write) around that module, tested against a file geodatabase fixture that stands in for SDE. The versioned SDE write cannot run off the server, so it is isolated in two small functions exercised only by the server dry run and write.

**Tech Stack:** Python 3.13 in `arcgispro-py3` (arcpy, pandas 3.0, pytest 8.4). No new packages.

**Spec:** `docs/superpowers/specs/2026-12-21-parcel-history-attributed-2026-design.md`

## Global Constraints

- Interpreter for every command: `"C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe"`, written below as `PY`.
- Database: server `sql12`. Spatial data in database `sde`, feature dataset `SDE.Parcels`. Tables in database `sde_tabular`.
- Credentials only from `passwords.txt` (keys `sde_username`, `sde_password`). Never in code, logs, or CSVs.
- Both scripts default to a dry run. Only `--write` touches SDE.
- No fields are added to any SDE table or feature class.
- Rows for 2025 and earlier are never modified.
- Never delete an existing SDE version.
- APNs are strings everywhere. Read CSVs with `dtype=str`. Compare APNs only after `clean_apn`.
- Filter by APN sets in Python. Do not build SQL `IN (...)` lists.
- Spatial reference for all scratch data: EPSG 26910.
- Use `logging`, not `print`. No emojis. No README changes.
- Scratch geodatabase: `C:\temp\gis\ParcelHistoryAttributed.gdb`, created if missing and checked for write access at startup (changed Dec. 22, 2026 from `C:\temp\gis\Workspace.gdb`, which `Parcel_History.py` uses). Outputs go to `outputs/`, logs to `logs/`.
- `YEAR = 2026` and `PREVIOUS_YEAR = YEAR - 1` are constants at the top of each script.

## Review Focus

1. **Duplicate APN in Parcel_Master.** Units must land on one row only (the largest polygon), the others get 0, and QA reports the count. Test in Task 4 (`test_carry_units_duplicate_apn_counts_once`).
2. **Null, blank, or space-padded APN.** A padded APN must match its clean twin. A null or blank APN is staged with 0 units, never matched, and counted in QA. Tests in Task 1 (`test_clean_apn`) and Task 4 (`test_carry_units_null_apn_gets_zero`).
3. **Second `--write` run.** The history script must stop when `YEAR = 2026` rows exist. The genealogy script must add zero rows. Tests in Task 6 (`test_year_rows_exist_blocks`) and Task 3 (`test_rerun_adds_nothing`).
4. **County or jurisdiction value that is not a known code or name.** It must be reported and block `--write`, not be written as is. Test in Task 4 (`test_to_code_unmapped_returns_none`) and Task 5 (`test_stage_reports_unmapped_codes`).
5. **Lot line adjustment (two old parcels to two new parcels).** Must produce rows, flagged LOW confidence with a "many to many" note, and must not crash or be labeled a clean split. Test in Task 2 (`test_classify_many_to_many`).

## File Structure

| File | Responsibility |
|---|---|
| `parcel_history_lib.py` (create) | Shared helpers and all pure logic for both scripts. No arcpy import. |
| `Genealogy_Update.py` (create) | Script 1. arcpy reads, overlap computation, table backup and append, `main`. |
| `Parcel_History_Attributed_Update.py` (create) | Script 2. arcpy reads, staging, TAZ join, versioned insert, `main`. |
| `tests/conftest.py` (create) | File geodatabase fixture builders. |
| `tests/test_lib_shared.py`, `tests/test_lib_genealogy.py`, `tests/test_lib_history.py` (create) | Pure logic tests. |
| `tests/test_genealogy_update.py`, `tests/test_history_update.py` (create) | arcpy tests against the fixture geodatabase. |
| `.gitignore` (modify) | Add `outputs/`, `logs/`, `db_connections/HistoryAttributedConnectionFile.sde`, `.pytest_cache/`. |

Run all tests with: `PY -m pytest tests -v`

---

### Task 1: Shared helpers and test scaffolding

**Files:**
- Create: `parcel_history_lib.py`, `tests/conftest.py`, `tests/test_lib_shared.py`
- Modify: `.gitignore`

**Interfaces:**
- Produces:
  - `clean_apn(value) -> str | None`: `str(value).strip()`, and `None` for `None`, NaN, or empty.
  - `load_credentials(path: str) -> dict[str, str]`: `key=value` lines, same format the sibling scripts read.
  - `get_logger(name: str, log_dir: str = "logs") -> logging.Logger`: console plus `logs/<name>_<YYYY-MM-DD_HHMMSS>.log`, format `%(asctime)s | %(levelname)s | %(name)s | %(message)s`, clears existing handlers.
  - `dated_output_path(stem: str, out_dir: str = "outputs", today: datetime.date | None = None) -> str`: returns `<out_dir>/<stem>_<YYYY-MM-DD>.csv`, creating `out_dir`.
  - `send_email(subject: str, body: str, receiver: str, sender: str = "infosys@trpa.org") -> None`: SMTP `mail.smtp2go.com` port 25 with `starttls`, as in `Parcel_History.py`. Logs and swallows any exception.
  - `tests/conftest.py` fixture `gdb(tmp_path) -> str` (a new file geodatabase) and helper `make_fc(gdb: str, name: str, fields: list[tuple[str, str]], rows: list[tuple]) -> str`. Each row is `(xmin, ymin, xmax, ymax, *attribute_values)` and becomes a rectangle polygon in EPSG 26910. Field types are arcpy AddField types (`TEXT`, `LONG`, `DOUBLE`, `SHORT`, `DATE`). Also `make_table(gdb, name, fields, rows) -> str` for non-spatial tables.
  - `tests/conftest.py` constant `GENEALOGY_FIELD_TYPES: list[tuple[str, str]]`, the 23 genealogy columns in table order with the real table's types: `LONG` for `is_el_dorado, is_primary, source_priority, verified, in_fc_old, in_fc_new, lost_apn`; `DOUBLE` for `change_year, n_parents, n_children`; `DATE` for `added_date`; `TEXT` for the rest (including `overlap_pct` and `change_date`).

- [ ] **Step 1: Write the failing tests** in `tests/test_lib_shared.py`

```python
import datetime, math
import parcel_history_lib as lib

def test_clean_apn():
    assert lib.clean_apn(" 048-042-03 ") == "048-042-03"
    assert lib.clean_apn(None) is None
    assert lib.clean_apn("   ") is None
    assert lib.clean_apn(math.nan) is None

def test_load_credentials(tmp_path):
    p = tmp_path / "passwords.txt"
    p.write_text("sde_username = someone\n\nnot a pair\nsde_password=a=b\n")
    assert lib.load_credentials(str(p)) == {"sde_username": "someone", "sde_password": "a=b"}

def test_dated_output_path(tmp_path):
    out = lib.dated_output_path("qa_summary", str(tmp_path / "o"), datetime.date(2026, 12, 31))
    assert out.endswith("qa_summary_2026-12-31.csv")
    assert (tmp_path / "o").is_dir()

def test_send_email_never_raises(monkeypatch):
    import smtplib
    def boom(*a, **k): raise OSError("no network")
    monkeypatch.setattr(smtplib, "SMTP", boom)
    lib.send_email("s", "b", "x@example.org")

def test_make_fc_fixture(gdb, make_fc):
    import arcpy
    fc = make_fc(gdb, "sq", [("APN", "TEXT")], [(0, 0, 10, 10, "A")])
    rows = list(arcpy.da.SearchCursor(fc, ["APN", "SHAPE@AREA"]))
    assert rows == [("A", 100.0)]
    assert arcpy.Describe(fc).spatialReference.factoryCode == 26910
```

- [ ] **Step 2: Run to verify failure**

Run: `PY -m pytest tests/test_lib_shared.py -v`
Expected: FAIL, `ModuleNotFoundError: No module named 'parcel_history_lib'`

- [ ] **Step 3: Implement** the five functions in `parcel_history_lib.py` and the fixtures in `tests/conftest.py`. `conftest.py` inserts the repo root in `sys.path` and exposes `make_fc` and `make_table` as fixtures that return the helper functions.

- [ ] **Step 4: Add to `.gitignore`**

```
outputs/
logs/
.pytest_cache/
db_connections/HistoryAttributedConnectionFile.sde
```

- [ ] **Step 5: Run to verify pass**

Run: `PY -m pytest tests/test_lib_shared.py -v`
Expected: 5 passed

- [ ] **Step 6: Commit**

```bash
git add parcel_history_lib.py tests/conftest.py tests/test_lib_shared.py .gitignore
git commit -m "Add shared helpers and test fixtures for parcel history scripts"
```

---

### Task 2: Genealogy pairing logic

**Files:**
- Modify: `parcel_history_lib.py`
- Test: `tests/test_lib_genealogy.py`

**Interfaces:**
- Consumes: `clean_apn`.
- Produces:
  - `GENEALOGY_COLUMNS: list[str]`, in this order: `event_id, apn_old, apn_new, apn_old_raw, apn_new_raw, county, is_el_dorado, change_year, change_date, event_type, n_parents, n_children, is_primary, overlap_pct, source, source_priority, confidence, verified, notes, added_date, in_fc_old, in_fc_new, lost_apn`.
  - `select_change_sets(log_df: pd.DataFrame, apns_prev: set[str], apns_master: set[str], start_date: datetime.date) -> tuple[dict[str, datetime.date | None], dict[str, datetime.date | None]]`. `log_df` columns: `APN`, `Status`, `DiscoveryDate`. `DiscoveryDate` may hold `date`, `datetime`, or pandas `Timestamp` values; all are reduced to `date`. Returns `(retired, new)`, each mapping APN to its latest discovery date on or after `start_date`, or `None` when the APN was found only by comparing `apns_prev` with `apns_master`.
    - retired = (log rows with `Status == "Old APN"` on or after `start_date`, plus `apns_prev - apns_master`), minus anything in `apns_master`.
    - new = (log rows with `Status == "New APN"` on or after `start_date`, plus `apns_master - apns_prev`), keeping only APNs in `apns_master`.
  - `filter_pairs(overlaps_df: pd.DataFrame, threshold: float = 0.5) -> pd.DataFrame`. Input columns `apn_old, apn_new, share_old, share_new`. Keeps rows where `share_old >= threshold or share_new >= threshold`. Drops rows where `apn_old == apn_new`.
  - `classify_events(pairs_df: pd.DataFrame) -> pd.DataFrame`. Adds `event_id, event_type, n_parents, n_children, is_primary, many_to_many`.
  - `confidence_for(share_old: float, share_new: float, many_to_many: bool) -> str`.
  - `build_table_rows(events_df, retired: dict, apns_prev: set[str], apns_master: set[str], el_dorado_apns: set[str], run_date: datetime.date, default_year: int) -> pd.DataFrame` with exactly `GENEALOGY_COLUMNS`.
  - `drop_known_pairs(rows_df: pd.DataFrame, existing_pairs: set[tuple[str, str]]) -> pd.DataFrame`.
  - `find_unpaired(retired: dict, new: dict, pairs_df: pd.DataFrame) -> pd.DataFrame` with columns `apn, side, discovery_date`, where `side` is `"retired"` or `"new"`.

**Rules the tests pin**

- An event is a connected group of pairs (linked through shared `apn_old` or `apn_new`). One `event_id` per group: `uuid.uuid4().hex[:8]`.
- `event_type`: 1 old and 1 new is `rename`; 1 old and several new is `split`; several old and 1 new is `merge`. Several old and several new sets `many_to_many = True` and is `split` when children are at least as many as parents, else `merge`.
- `n_parents` and `n_children` are the group's actual counts.
- `is_primary`: for each `apn_old`, the row with the highest `share_old` gets 1 and the rest 0. Ties go to the lowest `apn_new`.
- `confidence_for`: `LOW` when `many_to_many`. Otherwise by `max(share_old, share_new)`: `HIGH` at 0.95 or more, `MEDIUM` at 0.75 or more, else `LOW`.
- `build_table_rows` values: `apn_old_raw = apn_old`, `apn_new_raw = apn_new`, `county = None`, `is_el_dorado = 1` when `apn_old` is in `el_dorado_apns`, `change_year` is the discovery date's year or `default_year`, `change_date` is the ISO date string or `None`, `overlap_pct = f"{share_old:.4f}"` (the table stores it as text), `source = "PARCEL_UPDATE"`, `source_priority = 4`, `verified = 0`, `notes = "many to many; review"` for many to many rows else `None`, `added_date = run_date`, `in_fc_old = 1` when `apn_old` is in `apns_prev`, `in_fc_new = 1` when `apn_new` is in `apns_master`, `lost_apn = 0`.

- [ ] **Step 1: Write the failing tests** in `tests/test_lib_genealogy.py`

```python
import datetime as dt
import pandas as pd
import parcel_history_lib as lib

D = dt.date
START = D(2026, 1, 1)

def log(rows):
    return pd.DataFrame(rows, columns=["APN", "Status", "DiscoveryDate"])

def pairs(rows):
    return pd.DataFrame(rows, columns=["apn_old", "apn_new", "share_old", "share_new"])

def test_select_change_sets_from_log_and_comparison():
    lg = log([("A", "Old APN", D(2026, 4, 20)), ("B", "New APN", D(2026, 4, 20)),
              ("Z", "Old APN", D(2025, 11, 1)),          # before start date
              ("R", "Old APN", D(2026, 5, 1))])          # retired then came back
    retired, new = lib.select_change_sets(lg, {"A", "C", "K", "R"}, {"B", "N", "K", "R"}, START)
    assert retired == {"A": D(2026, 4, 20), "C": None}
    assert new == {"B": D(2026, 4, 20), "N": None}

def test_select_change_sets_cleans_apns_and_keeps_latest_date():
    lg = log([(" A ", "Old APN", D(2026, 2, 1)), ("A", "Old APN", D(2026, 9, 2))])
    retired, _ = lib.select_change_sets(lg, {"A"}, set(), START)
    assert retired == {"A": D(2026, 9, 2)}

def test_filter_pairs_threshold_either_side():
    p = pairs([("A", "B", 0.99, 0.99), ("A", "C", 0.33, 1.00),   # child of a 3-way split
               ("A", "D", 0.10, 0.20), ("E", "E", 1.0, 1.0)])
    kept = lib.filter_pairs(p)
    assert list(zip(kept.apn_old, kept.apn_new)) == [("A", "B"), ("A", "C")]

def test_classify_rename_split_merge():
    p = pairs([("R1", "R2", 0.99, 0.99),
               ("S", "S1", 0.60, 1.0), ("S", "S2", 0.40, 1.0),
               ("M1", "M", 1.0, 0.5), ("M2", "M", 1.0, 0.5)])
    out = lib.classify_events(p).set_index(["apn_old", "apn_new"])
    assert out.loc[("R1", "R2"), "event_type"] == "rename"
    assert out.loc[("S", "S1"), "event_type"] == "split"
    assert (out.loc[("S", "S1"), "is_primary"], out.loc[("S", "S2"), "is_primary"]) == (1, 0)
    assert (out.loc[("S", "S1"), "n_parents"], out.loc[("S", "S1"), "n_children"]) == (1, 2)
    assert out.loc[("M1", "M"), "event_type"] == "merge"
    assert (out.loc[("M1", "M"), "is_primary"], out.loc[("M2", "M"), "is_primary"]) == (1, 1)
    assert out.loc[("S", "S1"), "event_id"] == out.loc[("S", "S2"), "event_id"]
    assert out.loc[("S", "S1"), "event_id"] != out.loc[("R1", "R2"), "event_id"]
    assert len(out.loc[("R1", "R2"), "event_id"]) == 8

def test_classify_many_to_many():
    p = pairs([("O1", "N1", 0.8, 0.8), ("O1", "N2", 0.2, 0.2),
               ("O2", "N2", 0.8, 0.8), ("O2", "N1", 0.2, 0.2)])
    out = lib.classify_events(lib.filter_pairs(p, threshold=0.1))
    assert out.many_to_many.all() and (out.event_type == "split").all()
    assert out.event_id.nunique() == 1
    assert lib.confidence_for(0.99, 0.99, True) == "LOW"

def test_is_primary_tie_goes_to_lowest_apn_new():
    out = lib.classify_events(pairs([("S", "S2", 0.5, 1.0), ("S", "S1", 0.5, 1.0)]))
    assert out.set_index("apn_new").is_primary.to_dict() == {"S1": 1, "S2": 0}

def test_confidence_for():
    assert lib.confidence_for(0.95, 0.10, False) == "HIGH"
    assert lib.confidence_for(0.33, 0.80, False) == "MEDIUM"
    assert lib.confidence_for(0.60, 0.74, False) == "LOW"

def test_build_table_rows_values():
    ev = lib.classify_events(pairs([("S", "S1", 0.6, 1.0), ("S", "S2", 0.4, 1.0), ("C", "C2", 1.0, 1.0)]))
    rows = lib.build_table_rows(ev, {"S": D(2026, 4, 20), "C": None}, {"S", "C"}, {"S1", "S2", "C2"},
                                {"S"}, D(2026, 12, 31), 2026)
    assert list(rows.columns) == lib.GENEALOGY_COLUMNS
    r = rows.set_index(["apn_old", "apn_new"])
    s1, c2 = r.loc[("S", "S1")], r.loc[("C", "C2")]
    assert (s1.change_year, s1.change_date, s1.overlap_pct) == (2026, "2026-04-20", "0.6000")
    assert (s1.source, s1.source_priority, s1.verified, s1.lost_apn) == ("PARCEL_UPDATE", 4, 0, 0)
    assert (s1.is_el_dorado, s1.in_fc_old, s1.in_fc_new) == (1, 1, 1)
    assert (s1.apn_old_raw, s1.apn_new_raw, s1.added_date) == ("S", "S1", D(2026, 12, 31))
    assert (c2.change_year, c2.change_date, c2.is_el_dorado, c2.confidence) == (2026, None, 0, "HIGH")

def test_drop_known_pairs_and_find_unpaired():
    ev = lib.classify_events(pairs([("A", "B", 1.0, 1.0), ("C", "D", 1.0, 1.0)]))
    rows = lib.build_table_rows(ev, {"A": None, "C": None, "X": D(2026, 3, 1)}, set(), set(), set(), D(2026, 12, 31), 2026)
    left = lib.drop_known_pairs(rows, {("A", "B")})
    assert list(zip(left.apn_old, left.apn_new)) == [("C", "D")]
    un = lib.find_unpaired({"A": None, "C": None, "X": D(2026, 3, 1)}, {"B": None, "D": None, "Y": None}, ev)
    assert sorted(zip(un.apn, un.side)) == [("X", "retired"), ("Y", "new")]

def test_empty_inputs_return_empty_frames():
    ev = lib.classify_events(lib.filter_pairs(pairs([])))
    rows = lib.build_table_rows(ev, {}, set(), set(), set(), D(2026, 12, 31), 2026)
    assert len(rows) == 0 and list(rows.columns) == lib.GENEALOGY_COLUMNS
```

- [ ] **Step 2: Run to verify failure**

Run: `PY -m pytest tests/test_lib_genealogy.py -v`
Expected: FAIL, `AttributeError: module 'parcel_history_lib' has no attribute 'select_change_sets'`

- [ ] **Step 3: Implement** the constants and functions listed under Interfaces. Connected groups: a small union-find over the pair list is enough; no graph library.

- [ ] **Step 4: Run to verify pass**

Run: `PY -m pytest tests/test_lib_genealogy.py -v`
Expected: 10 passed

- [ ] **Step 5: Commit**

```bash
git add parcel_history_lib.py tests/test_lib_genealogy.py
git commit -m "Add genealogy pairing and classification logic"
```

---

### Task 3: `Genealogy_Update.py`

**Files:**
- Create: `Genealogy_Update.py`
- Test: `tests/test_genealogy_update.py`

**Interfaces:**
- Consumes: everything Task 2 produces, plus `get_logger`, `dated_output_path`, `load_credentials`, `send_email`, `clean_apn`.
- Produces (module `Genealogy_Update`):
  - Constants: `YEAR = 2026`, `PREVIOUS_YEAR = YEAR - 1`, `START_DATE = datetime.date(YEAR, 1, 1)`, `OVERLAP_THRESHOLD = 0.5`, `SCRATCH_GDB = r"C:\temp\gis\Workspace.gdb"`, `VECTOR_SDE = r"F:\GIS\PARCELUPDATE\Workspace\Vector.sde"`, `PARCEL_MASTER = VECTOR_SDE + r"\SDE.Parcels\SDE.Parcel_Master"`, `HISTORY_ATTRIBUTED = VECTOR_SDE + r"\SDE.Parcels\SDE.Parcel_History_Attributed"`, `PARCEL_HISTORY = VECTOR_SDE + r"\SDE.Parcels\SDE.Parcel_History"`, `TABULAR_SDE = "db_connections/ConnectionFile_Tabular.sde"`, `LOG_TABLE_NAME = "Parcel_APN_NewOld"`, `GENEALOGY_TABLE_NAME = "Tahoe_APN_Genealogy"` (comment: name not confirmed, the startup check lists candidates), `RECEIVER_EMAIL = "mbindl@trpa.gov"`.
  - `resolve_table(workspace: str, name: str, required_fields: list[str]) -> str`: returns the full path of the table whose unqualified name matches `name` case-insensitively (SDE lists tables as `sde_tabular.SDE.<name>`). Raises `SystemExit` with a message naming the missing table or missing fields, and listing every table in the workspace whose name contains `geneal` (case-insensitive).
  - `table_to_df(table: str, fields: list[str]) -> pd.DataFrame`.
  - `read_apn_set(fc: str, where: str | None = None) -> set[str]`: cleaned, non-null APNs.
  - `read_el_dorado_apns(history_fc: str, year: int) -> set[str]`: APNs with `COUNTY = 'EL'` for that year.
  - `export_by_apn(src_fc: str, apns: set[str], out_fc: str, where: str | None = None) -> set[str]`: writes one `APN` text field plus geometry for rows whose cleaned APN is in `apns`, and returns the APNs written.
  - `compute_overlaps(retired_fc: str, new_fc: str) -> pd.DataFrame` with columns `apn_old, apn_new, share_old, share_new`. Use `arcpy.analysis.PairwiseIntersect`. Shares are intersect area summed per pair, divided by the summed area of all rows for that APN in its own feature class.
  - `backup_table(table: str, out_csv: str) -> int`: row count written.
  - `append_rows(table: str, rows_df: pd.DataFrame) -> int`: insert cursor over `GENEALOGY_COLUMNS`, NaN written as `None`.
  - `run(write: bool, paths: dict | None = None) -> dict`: the whole flow. `paths` overrides the constants by name for tests (`PARCEL_MASTER`, `HISTORY_ATTRIBUTED`, `PARCEL_HISTORY`, `TABULAR_SDE`, `SCRATCH_GDB`, `OUT_DIR`). Returns `{"retired": int, "new": int, "pairs_found": int, "pairs_added": int, "unpaired": int, "written": bool}`.
  - `main()`: argparse with one flag `--write`; calls `run`, logs the recap, emails success or failure, and exits 1 on failure.

**`run` flow**

1. Create `SCRATCH_GDB` if missing. Resolve the log table (fields `APN, Status, DiscoveryDate`) and the genealogy table (fields `GENEALOGY_COLUMNS`).
2. `apns_prev = read_apn_set(HISTORY_ATTRIBUTED, f"YEAR = {PREVIOUS_YEAR}")`, `apns_master = read_apn_set(PARCEL_MASTER)`.
3. `retired, new = select_change_sets(...)`.
4. Retired geometry: `export_by_apn` from `HISTORY_ATTRIBUTED` where `YEAR = PREVIOUS_YEAR`; for retired APNs not written, `export_by_apn` from `PARCEL_HISTORY` and append. New geometry: `export_by_apn` from `PARCEL_MASTER`.
5. `compute_overlaps`, `filter_pairs(OVERLAP_THRESHOLD)`, `classify_events`, `build_table_rows`, `drop_known_pairs` against the table's existing `(apn_old, apn_new)` pairs.
6. Always write `genealogy_new_pairs_<date>.csv` and `genealogy_unpaired_<date>.csv` with `dated_output_path`.
7. With `write`: `backup_table` to `genealogy_table_backup_<date>.csv`, then `append_rows`. Skip both when there are no new rows.

- [ ] **Step 1: Write the failing tests** in `tests/test_genealogy_update.py`

```python
import datetime as dt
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
```

The fixture table uses the real table's column types, except `added_date`, which is `DATE` in the fixture and date-only in SDE. `append_rows` passes Python values through unchanged and lets the cursor convert.

- [ ] **Step 2: Run to verify failure**

Run: `PY -m pytest tests/test_genealogy_update.py -v`
Expected: FAIL, `ModuleNotFoundError: No module named 'Genealogy_Update'`

- [ ] **Step 3: Implement `Genealogy_Update.py`** per the Interfaces block and the `run` flow. Module docstring states purpose, run order (before `Parcel_History_Attributed_Update.py`), and the two commands: `PY Genealogy_Update.py` and `PY Genealogy_Update.py --write`.

- [ ] **Step 4: Run to verify pass**

Run: `PY -m pytest tests/test_genealogy_update.py -v`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
git add Genealogy_Update.py tests/test_genealogy_update.py
git commit -m "Add Genealogy_Update script to add parcel update APN changes to the genealogy table"
```

---

### Task 4: History carry over and review logic

**Files:**
- Modify: `parcel_history_lib.py`
- Test: `tests/test_lib_history.py`

**Interfaces:**
- Consumes: `clean_apn`.
- Produces:
  - `Units = tuple[int, int, float]` (residential, tourist accommodation, commercial floor area).
  - `to_code(value, kind: str) -> str | None`, `kind` is `"county"` or `"jurisdiction"`. Case-insensitive, strips a trailing `" county"`. Accepts the codes `WA, CC, DG, EL, PL` and, for jurisdiction, `CSLT`. Names: `washoe -> WA`, `carson city` or `carson -> CC`, `douglas -> DG`, `el dorado -> EL`, `placer -> PL`, `city of south lake tahoe` or `south lake tahoe -> CSLT`. For `kind == "county"`, a `CSLT` result becomes `EL`. Anything else, including `None`, returns `None`.
  - `carry_units(master_apns: list[str | None], units_prev: dict[str, Units]) -> list[Units]`: aligned with `master_apns`. The first occurrence of an APN gets its previous values and later occurrences get `(0, 0, 0.0)`. `None` or unknown APNs get `(0, 0, 0.0)`.
  - `build_new_apn_review(new_apns: set[str], retired_apns: set[str], genealogy_df: pd.DataFrame, units_prev: dict[str, Units]) -> pd.DataFrame` with columns `apn_new, apn_old, source, event_type, is_primary, overlap_pct, verified, res_prev, tau_prev, cfa_prev, old_apn_status`. One row per genealogy row whose `apn_new` is in `new_apns` and `apn_old` is in `retired_apns` or is a key of `units_prev` (amended during the build: a parent that keeps its APN is listed with `old_apn_status = "active"`, a retired one with `"retired"`). A new APN with no such row gets one row with `source = "NONE"` and the other fields empty. Sorted by `apn_new, apn_old`. In both review frames `res_prev` and `tau_prev` are pandas `Int64`, so they write to CSV as `4`, not `4.0`.
  - `build_retired_review(retired_units: dict[str, Units], master_apns: set[str], genealogy_df: pd.DataFrame) -> pd.DataFrame` with columns `apn_old, res_prev, tau_prev, cfa_prev, apn_new, source, event_type, is_primary`. One row per genealogy successor that is in `master_apns`; a retired APN with none gets one row with `source = "NONE"`. Sorted by `apn_old, apn_new`.
  - `units_balance(total_prev: Units, total_staged: Units, total_retired: Units) -> Units`: `prev - staged - retired` per element. All zeros means balanced.
  - `build_qa_summary(metrics: dict[str, object]) -> pd.DataFrame` with columns `metric, value`, in insertion order.

- [ ] **Step 1: Write the failing tests** in `tests/test_lib_history.py`

```python
import pandas as pd
import parcel_history_lib as lib

GEN = pd.DataFrame(
    [("S", "S1", "PARCEL_UPDATE", "split", 1, "0.6000", 0), ("S", "S2", "PARCEL_UPDATE", "split", 0, "0.4000", 0),
     ("OLD", "GONE", "ACCELA", "rename", 1, None, 0), ("K", "S1", "MANUAL", "rename", 1, None, 1)],
    columns=["apn_old", "apn_new", "source", "event_type", "is_primary", "overlap_pct", "verified"])
UNITS = {"S": (4, 0, 1200.0), "K": (1, 0, 0.0), "OLD": (2, 5, 0.0)}

def blank(df):
    """Rows as lists, with every missing value shown as an empty string."""
    return df.astype(object).where(df.notna(), "").values.tolist()

def test_to_code():
    assert lib.to_code("WA", "county") == "WA"
    assert lib.to_code(" washoe County ", "county") == "WA"
    assert lib.to_code("City of South Lake Tahoe", "jurisdiction") == "CSLT"
    assert lib.to_code("CSLT", "county") == "EL"
    assert lib.to_code("El Dorado County", "jurisdiction") == "EL"
    assert lib.to_code("Carson City", "county") == "CC"

def test_to_code_unmapped_returns_none():
    assert lib.to_code("Alpine", "county") is None
    assert lib.to_code(None, "jurisdiction") is None
    assert lib.to_code("CSLT ", "jurisdiction") == "CSLT"

def test_carry_units_same_apn_and_new_apn():
    assert lib.carry_units(["K", "S1"], UNITS) == [(1, 0, 0.0), (0, 0, 0.0)]

def test_carry_units_duplicate_apn_counts_once():
    assert lib.carry_units(["S", "S"], UNITS) == [(4, 0, 1200.0), (0, 0, 0.0)]

def test_carry_units_null_apn_gets_zero():
    assert lib.carry_units([None, "K"], UNITS) == [(0, 0, 0.0), (1, 0, 0.0)]

def test_new_apn_review():
    out = lib.build_new_apn_review({"S1", "S2", "FRESH"}, {"S", "OLD"}, GEN, UNITS)
    assert list(out.columns) == ["apn_new", "apn_old", "source", "event_type", "is_primary",
                                 "overlap_pct", "verified", "res_prev", "tau_prev", "cfa_prev"]
    assert str(out.res_prev.dtype) == "Int64" and str(out.tau_prev.dtype) == "Int64"
    rows = blank(out)
    assert rows[0][:3] == ["FRESH", "", "NONE"]
    assert rows[1] == ["S1", "S", "PARCEL_UPDATE", "split", 1, "0.6000", 0, 4, 0, 1200.0]
    assert rows[2][:2] == ["S2", "S"]
    assert len(rows) == 3          # the K to S1 row is ignored because K is not retired

def test_retired_review():
    out = lib.build_retired_review({"S": UNITS["S"], "OLD": UNITS["OLD"]}, {"S1", "S2", "K"}, GEN)
    rows = blank(out)
    assert rows[0] == ["OLD", 2, 5, 0.0, "", "NONE", "", ""]     # successor GONE is not in master
    assert [r[4] for r in rows[1:]] == ["S1", "S2"]

def test_units_balance():
    assert lib.units_balance((10, 5, 100.0), (6, 5, 60.0), (4, 0, 40.0)) == (0, 0, 0.0)
    assert lib.units_balance((10, 5, 100.0), (6, 5, 60.0), (3, 0, 40.0)) == (1, 0, 0.0)

def test_build_qa_summary_keeps_order():
    out = lib.build_qa_summary({"rows_master": 3, "rows_staged": 3})
    assert out.values.tolist() == [["rows_master", 3], ["rows_staged", 3]]
```

- [ ] **Step 2: Run to verify failure**

Run: `PY -m pytest tests/test_lib_history.py -v`
Expected: FAIL, `AttributeError: module 'parcel_history_lib' has no attribute 'to_code'`

- [ ] **Step 3: Implement** the functions listed under Interfaces.

- [ ] **Step 4: Run to verify pass**

Run: `PY -m pytest tests/test_lib_history.py -v`
Expected: 9 passed

- [ ] **Step 5: Commit**

```bash
git add parcel_history_lib.py tests/test_lib_history.py
git commit -m "Add unit carry over, code conversion, and review list logic"
```

---

### Task 5: `Parcel_History_Attributed_Update.py` dry run (staging and outputs)

**Files:**
- Create: `Parcel_History_Attributed_Update.py`
- Test: `tests/test_history_update.py`

**Interfaces:**
- Consumes: Task 1 and Task 4 functions from `parcel_history_lib`; `Genealogy_Update.resolve_table` and `Genealogy_Update.table_to_df` (import them, do not copy them).
- Produces (module `Parcel_History_Attributed_Update`):
  - Constants: `YEAR = 2026`, `PREVIOUS_YEAR = YEAR - 1`, `COPY_ASSESSOR_FIELDS = True`, `SCRATCH_GDB`, `VECTOR_SDE`, `PARCEL_MASTER`, `HISTORY_ATTRIBUTED` (same values as Task 3), `TABULAR_SDE`, `GENEALOGY_TABLE_NAME = "Tahoe_APN_Genealogy"`, `TAZ_SOURCE = "https://maps.trpa.org/server/rest/services/Transportation_Planning/MapServer/6"`, `TAZ_FIELD = "TAZ"`, `RECEIVER_EMAIL = "mbindl@trpa.gov"`.
  - `SPATIAL_FIELDS = ["REGIONAL_LANDUSE", "PLAN_ID", "PLAN_NAME", "ZONING_ID", "ZONING_DESCRIPTION", "TOWN_CENTER", "LOCATION_TO_TOWNCENTER", "WITHIN_TRPA_BNDY", "PARCEL_ACRES", "PARCEL_SQFT", "WITHIN_BONUSUNIT_BNDY"]`
  - `ASSESSOR_FIELDS = ["PPNO", "APO_ADDRESS", "OWNERSHIP_TYPE", "COUNTY_LANDUSE_DESCRIPTION", "EXISTING_LANDUSE", "AS_SUM", "TAX_SUM", "YEAR_BUILT"]`
  - `UNIT_FIELDS = ["Residential_Units", "TouristAccommodation_Units", "CommercialFloorArea_SqFt"]`
  - `copy_fields() -> list[str]`: `SPATIAL_FIELDS`, plus `ASSESSOR_FIELDS` when `COPY_ASSESSOR_FIELDS`.
  - `STAGED_FIELDS() -> list[str]`: `["SHAPE@", "YEAR", "APN"] + copy_fields() + ["COUNTY", "JURISDICTION", "TAZ"] + UNIT_FIELDS`. This is the insert field list for both staging and the SDE write. `GlobalID` and editor tracking fields are never in it. Changed Dec. 23, 2026: `Assessor_Units` is added at the end when `COPY_ASSESSOR_FIELDS` is on, filled from Parcel_Master `UNITS`, and the QA summary gains a `filled_<field>` count for each staged field.
  - `check_source_fields(master_fc: str, history_fc: str) -> list[str]`: messages for every name in `["APN", "COUNTY", "JURISDICTION"] + copy_fields()` missing from Parcel_Master, and every name in `STAGED_FIELDS()` (other than `SHAPE@`) missing from the history feature class. Empty list means ready.
  - `read_units(history_fc: str, year: int) -> tuple[dict[str, Units], int]`: per-APN sums for that year and the count of APNs that appear more than once. Null values count as 0.
  - `taz_by_oid(master_fc: str, taz_source: str, scratch_gdb: str) -> dict[int, float]`: Parcel_Master OBJECTID to TAZ. Copy the TAZ source into the scratch geodatabase, make inside points with `arcpy.management.FeatureToPoint(..., "INSIDE")`, and `arcpy.analysis.SpatialJoin` them to TAZ with `INTERSECT`. A parcel outside every zone is absent from the dict.
  - `stage_rows(master_fc, history_fc, taz: dict[int, float], units_prev: dict[str, Units], scratch_gdb: str, year: int) -> tuple[str, dict]`: creates `Parcel_History_Attributed_<year>_staged` in the scratch geodatabase using the history feature class as the template (`arcpy.management.CreateFeatureclass(..., template=history_fc, spatial_reference=26910)`), reads Parcel_Master ordered by `APN` then area descending so `carry_units` gives units to the largest polygon of a duplicated APN, and inserts `STAGED_FIELDS()`. Returns the staged path and stats: `{"rows": int, "null_apn": int, "duplicate_apn": int, "unmapped_county": list[str], "unmapped_jurisdiction": list[str], "null_taz": int}`. An unmapped county or jurisdiction is staged as `None` and its original value collected (distinct, sorted).
  - `run(write: bool, paths: dict | None = None) -> dict`: Task 5 implements the dry run half. `paths` overrides constants by name for tests (`PARCEL_MASTER`, `HISTORY_ATTRIBUTED`, `TABULAR_SDE`, `TAZ_SOURCE`, `SCRATCH_GDB`, `OUT_DIR`). Returns `{"rows_staged": int, "same_apn": int, "new_apn": int, "retired_apn": int, "retired_with_units": int, "balance": Units, "blocking": list[str], "written": bool, "version": str | None}`.
  - `main()`: argparse with `--write`; logs the recap, emails success or failure, exits 1 on failure.

**`run` dry run flow**

1. Create `SCRATCH_GDB` if missing. `check_source_fields`; if not empty, log each message and raise `SystemExit` with them joined.
2. `units_prev, dup_prev = read_units(HISTORY_ATTRIBUTED, PREVIOUS_YEAR)`.
3. `taz_by_oid`, then `stage_rows`.
4. Sets: `master_apns` from the staged rows, `new_apns = master_apns - units_prev.keys()`, `retired = units_prev.keys() - master_apns`, `retired_units` = retired APNs with any nonzero value.
5. Genealogy: `resolve_table(TABULAR_SDE, GENEALOGY_TABLE_NAME, [...])` and `table_to_df` for `apn_old, apn_new, source, event_type, is_primary, overlap_pct, verified`.
6. Write with `dated_output_path`: `new_apns_<YEAR>`, `retired_<PREVIOUS_YEAR>_apns_with_units`, `qa_summary`.
7. `blocking` collects, as plain sentences: a nonzero `balance`, any unmapped county or jurisdiction values (listing them), and `dup_prev > 0`.

**`qa_summary` metrics, in this order:** `rows_master`, `rows_staged`, `rows_previous_year`, `same_apn`, `new_apn`, `retired_apn`, `retired_apn_with_units`, `null_apn`, `duplicate_apn_master`, `duplicate_apn_previous_year`, `null_county`, `null_jurisdiction`, `null_taz`, `unmapped_county_values`, `unmapped_jurisdiction_values`, then for each of `res`, `tau`, `cfa`: `<x>_previous_year`, `<x>_staged`, `<x>_retired`, `<x>_balance`.

- [ ] **Step 1: Write the failing tests** in `tests/test_history_update.py`

```python
import pathlib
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
```

- [ ] **Step 2: Run to verify failure**

Run: `PY -m pytest tests/test_history_update.py -v`
Expected: FAIL, `ModuleNotFoundError: No module named 'Parcel_History_Attributed_Update'`

- [ ] **Step 3: Implement `Parcel_History_Attributed_Update.py`** per the Interfaces block and the dry run flow. With `write=True`, `run` raises `NotImplementedError` for now. Module docstring states purpose, that `Genealogy_Update.py` runs first, and the two commands.

- [ ] **Step 4: Run to verify pass**

Run: `PY -m pytest tests/test_history_update.py -v`
Expected: 8 passed

- [ ] **Step 5: Commit**

```bash
git add Parcel_History_Attributed_Update.py tests/test_history_update.py
git commit -m "Add Parcel_History_Attributed_Update dry run: staging, review lists, and QA"
```

---

### Task 6: `Parcel_History_Attributed_Update.py` write mode

**Files:**
- Modify: `Parcel_History_Attributed_Update.py`
- Test: `tests/test_history_update.py`

**Interfaces:**
- Consumes: Task 5's `run`, `stage_rows`, `STAGED_FIELDS`.
- Produces:
  - Constants: `SERVER_NAME = "sql12"`, `DATABASE_NAME = "sde"`, `PARENT_VERSION = "SDE.DEFAULT"`, `CONNECTION_DIR = "db_connections"`, `CONNECTION_NAME = "HistoryAttributedConnectionFile.sde"`.
  - `year_rows_exist(history_fc: str, year: int) -> int`: row count for that year.
  - `insert_staged(target_fc: str, staged_fc: str) -> int`: insert cursor over `STAGED_FIELDS()` from staged to target; returns rows inserted. Logs progress every 5,000 rows.
  - Amended during the build: the existing-version check matches any version whose short name starts with `Parcel_History_Attributed_` (any date, any owner), not only today's; see the design's amendments.
  - `create_edit_version(run_date: datetime.date) -> tuple[str, str]`: returns `(version_name_full, versioned_history_fc_path)`. Version short name is `Parcel_History_Attributed_<YYYY-MM-DD>`, full name `SDE.<short name>`. The version check comes first, before credentials are read: if that version is already in `arcpy.da.ListVersions(VECTOR_SDE)`, raise `SystemExit` with a message that contains the version name and the words "manual edits". Otherwise `arcpy.management.CreateVersion(VECTOR_SDE, PARENT_VERSION, short_name, "PUBLIC")` and `arcpy.management.CreateDatabaseConnection` into `CONNECTION_DIR/CONNECTION_NAME` (`SQL_SERVER`, `DATABASE_AUTH`, credentials from `passwords.txt`, `version_type="TRANSACTIONAL"`, `version=version_name_full`), deleting a stale connection file of that name first.
  - `write_versioned(staged_fc: str, run_date: datetime.date) -> tuple[str, int]`: calls `create_edit_version`; stops with `SystemExit` if `year_rows_exist` on the versioned path is nonzero; opens `arcpy.da.Editor(connection_file)`, `startEditing(False, True)`, `startOperation()`, `insert_staged`, `stopOperation()`, `stopEditing(True)`. On any exception, `stopEditing(False)` and re-raise. Returns `(version_name_full, rows_inserted)`.
  - `run(write=True, ...)`: after the dry run steps, stop with `SystemExit` listing `blocking` if it is not empty; stop if `year_rows_exist(HISTORY_ATTRIBUTED, YEAR)` is nonzero on the default version. Then, when `paths` contains `"WRITE_TARGET"` (tests only), call `insert_staged(paths["WRITE_TARGET"], staged_fc)` directly; otherwise call `write_versioned`. The result has `written = True` and the version name (`None` in the test path).
  - Success email body ends with: `Edits are in version <name>. Update units for the parcels in the review lists, then reconcile and post.`

- [ ] **Step 1: Write the failing tests** (append to `tests/test_history_update.py`)

```python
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

def test_existing_version_is_never_deleted(monkeypatch):
    import datetime as dt, types
    name = "SDE.Parcel_History_Attributed_2026-12-31"
    deleted = []
    monkeypatch.setattr(arcpy.da, "ListVersions", lambda ws: [types.SimpleNamespace(name=name)])
    monkeypatch.setattr(arcpy.management, "DeleteVersion", lambda *a, **k: deleted.append(a))
    with pytest.raises(SystemExit) as e:
        hu.create_edit_version(dt.date(2026, 12, 31))
    assert "manual edits" in str(e.value) and deleted == []
```

- [ ] **Step 2: Run to verify failure**

Run: `PY -m pytest tests/test_history_update.py -v`
Expected: the four new tests FAIL (`NotImplementedError` or `AttributeError: ... 'create_edit_version'`), the eight from Task 5 pass.

- [ ] **Step 3: Implement** the functions listed under Interfaces and finish `run`.

- [ ] **Step 4: Run the full suite**

Run: `PY -m pytest tests -v`
Expected: 43 passed

- [ ] **Step 5: Commit**

```bash
git add Parcel_History_Attributed_Update.py tests/test_history_update.py
git commit -m "Add versioned write mode to Parcel_History_Attributed_Update"
```

---

### Task 7: Server run (manual, on the machine with `F:\GIS\PARCELUPDATE` and `passwords.txt`)

Nothing here can run on the development machine. Each step is run by the analyst and checked before the next.

Before starting:

- Run the scripts from the repo folder with the ArcGIS Pro Python (`PY`).
- Close any `outputs/*.csv` file that is open in Excel before a `--write` run. A locked file stops the run.
- Do not run `Parcel_History.py` for a new year between Step 6 and the post in Step 7. When it adds a new year field it unregisters the `SDE.Parcels` feature dataset as versioned (`NO_KEEP_EDIT`), which discards edits in unposted child versions, including the 2026 rows and the manual unit edits. Confirm the current year field already exists in `SDE.Parcel_History` before Step 6.
- If a `--write` fails after it has created the version, the error names the version. Confirm in ArcGIS Pro that it holds no 2026 rows, delete it by hand, fix the cause, and rerun. The script never deletes a version.
- If a genealogy `--write` fails partway, compare the table with the `_written_` CSV before any rerun.

- [ ] **Step 1: Genealogy dry run**

Run: `PY Genealogy_Update.py`
Expected: exit 0. If it stops with "table not found", set `GENEALOGY_TABLE_NAME` in both scripts to the right name from the listed candidates and rerun.

- [ ] **Step 2: Review `outputs/genealogy_new_pairs_<date>.csv` and `outputs/genealogy_unpaired_<date>.csv`**

Spot check five pairs in ArcGIS Pro. Check that the pair count is plausible for a year of parcel updates (tens to low hundreds, not thousands).

- [ ] **Step 3: Genealogy write**

Run: `PY Genealogy_Update.py --write`
Expected: log line with rows appended equal to the dry run's pair count, and two new files in `outputs/`: `genealogy_table_backup_<date>_<HHMMSS>.csv` (the table before the append) and `genealogy_new_pairs_<date>_written_<HHMMSS>.csv` (the rows appended). Write-run files carry a time stamp and are never overwritten; together they are the undo record for the unversioned table.

- [ ] **Step 4: History dry run**

Run: `PY Parcel_History_Attributed_Update.py`
Expected: exit 0. A missing Parcel_Master field stops the run and names the field; fix the field list constants and rerun.

- [ ] **Step 5: Review `outputs/qa_summary_<date>.csv`**

Required before writing: `res_balance`, `tau_balance`, and `cfa_balance` are 0; `unmapped_county_values` and `unmapped_jurisdiction_values` are empty; `rows_staged` equals `rows_master` and is within a few hundred of `rows_previous_year` (61,240); `null_taz` is near 124.

- [ ] **Step 6: History write**

Run: `PY Parcel_History_Attributed_Update.py --write`
Expected: email naming version `SDE.Parcel_History_Attributed_<date>` and the row count.

- [ ] **Step 7: Manual unit edits, then reconcile and post**

In the version: set units for the parcels in `new_apns_2026_<date>.csv`, confirm every row of `retired_2025_apns_with_units_<date>.csv` has a home, apply the 2026 permit changes, then reconcile and post.
