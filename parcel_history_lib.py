"""Shared helpers and pure logic for Genealogy_Update.py and
Parcel_History_Attributed_Update.py.

No arcpy import here, so everything in this module can be tested with plain pytest.
"""
from __future__ import annotations

import datetime
import logging
import os
import smtplib
import uuid
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import pandas as pd

# Defaults are anchored here so the scripts behave the same from any directory.
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(SCRIPT_DIR, "logs")
OUT_DIR = os.path.join(SCRIPT_DIR, "outputs")


def clean_apn(value) -> str | None:
    """Return the APN as a stripped string, or None for null, NaN, or blank."""
    if value is None or (pd.api.types.is_scalar(value) and pd.isna(value)):
        return None
    return str(value).strip() or None


def first_few(values, limit: int) -> str:
    """The first limit values as text, and how many more there are."""
    values = [str(value) for value in values]
    more = [f"and {len(values) - limit} more"] if len(values) > limit else []
    return ", ".join(values[:limit] + more)


def load_credentials(path: str) -> dict[str, str]:
    """Read key=value lines; blank lines and lines without '=' are skipped."""
    creds = {}
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if not line or "=" not in line:
                continue
            key, value = line.split("=", 1)
            creds[key.strip()] = value.strip()
    return creds


def get_logger(name: str, log_dir: str = LOG_DIR) -> logging.Logger:
    """Logger that writes to the console and a timestamped file in log_dir.

    This module's own messages go to the same two places."""
    os.makedirs(log_dir, exist_ok=True)
    logger = logging.getLogger(name)
    lib_logger = logging.getLogger(__name__)
    for target in (logger, lib_logger):
        target.setLevel(logging.INFO)
        for handler in list(target.handlers):
            target.removeHandler(handler)
            handler.close()

    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    handlers = [
        logging.StreamHandler(),
        logging.FileHandler(os.path.join(log_dir, f"{name}_{stamp}.log"), encoding="utf-8"),
    ]
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        lib_logger.addHandler(handler)
    return logger


def dated_output_path(stem: str, out_dir: str = OUT_DIR,
                      today: datetime.date | None = None) -> str:
    """Return <out_dir>/<stem>_<YYYY-MM-DD>.csv, creating out_dir."""
    os.makedirs(out_dir, exist_ok=True)
    today = today or datetime.date.today()
    return os.path.join(out_dir, f"{stem}_{today:%Y-%m-%d}.csv")


def send_email(subject: str, body: str, receiver: str,
               sender: str = "infosys@trpa.org") -> None:
    """Email a result. A mail problem is logged and never raised."""
    try:
        msg = MIMEMultipart()
        msg["From"] = sender
        msg["To"] = receiver
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))
        with smtplib.SMTP("mail.smtp2go.com", 25, timeout=30) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.sendmail(sender, receiver, msg.as_string())
        logging.getLogger(__name__).info("Email sent to %s", receiver)
    except Exception as e:
        logging.getLogger(__name__).warning("Could not send email: %s", e)


# --- Genealogy pairing -------------------------------------------------------

GENEALOGY_COLUMNS = [
    "event_id", "apn_old", "apn_new", "apn_old_raw", "apn_new_raw", "county",
    "is_el_dorado", "change_year", "change_date", "event_type", "n_parents",
    "n_children", "is_primary", "overlap_pct", "source", "source_priority",
    "confidence", "verified", "notes", "added_date", "in_fc_old", "in_fc_new",
    "lost_apn",
]


def _latest_log_dates(log_df: pd.DataFrame, status: str,
                      start_date: datetime.date) -> dict[str, datetime.date]:
    """Latest discovery date on or after start_date for each APN with status."""
    dates = {}
    rows = log_df[log_df["Status"] == status]
    for apn, found in zip(rows["APN"], rows["DiscoveryDate"]):
        apn = clean_apn(apn)
        if apn is None or pd.isna(found):
            continue
        if isinstance(found, datetime.datetime):
            found = found.date()
        if found >= start_date and (apn not in dates or found > dates[apn]):
            dates[apn] = found
    return dates


def select_change_sets(
    log_df: pd.DataFrame, apns_prev: set[str], apns_master: set[str],
    start_date: datetime.date,
) -> tuple[dict[str, datetime.date | None], dict[str, datetime.date | None]]:
    """Return (retired, new) APNs mapped to discovery date, or None when the
    APN was found only by comparing the previous year with Parcel_Master."""
    prev = {clean_apn(a) for a in apns_prev} - {None}
    master = {clean_apn(a) for a in apns_master} - {None}
    log_old = _latest_log_dates(log_df, "Old APN", start_date)
    log_new = _latest_log_dates(log_df, "New APN", start_date)

    retired = (set(log_old) | (prev - master)) - master
    new = (set(log_new) | (master - prev)) & master
    return ({a: log_old.get(a) for a in sorted(retired)},
            {a: log_new.get(a) for a in sorted(new)})


def filter_pairs(overlaps_df: pd.DataFrame, threshold: float = 0.5) -> pd.DataFrame:
    """Keep pairs where either parcel's overlap share reaches the threshold.
    APNs must already be cleaned."""
    enough = ((overlaps_df["share_old"] >= threshold)
              | (overlaps_df["share_new"] >= threshold))
    differs = overlaps_df["apn_old"] != overlaps_df["apn_new"]
    return overlaps_df[enough & differs].reset_index(drop=True)


def classify_events(pairs_df: pd.DataFrame) -> pd.DataFrame:
    """Group pairs that share a parcel into events and describe each event.
    The input has one row per (apn_old, apn_new), with APNs already cleaned."""
    out = pairs_df.reset_index(drop=True).copy()

    # Union-find. Nodes carry their side so old and new APNs never mix.
    parent = {}

    def find(node):
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for old, new in zip(out["apn_old"], out["apn_new"]):
        parent[find(("old", old))] = find(("new", new))

    roots = [find(("old", old)) for old in out["apn_old"]]
    olds, news = {}, {}
    for root, old, new in zip(roots, out["apn_old"], out["apn_new"]):
        olds.setdefault(root, set()).add(old)
        news.setdefault(root, set()).add(new)

    event_ids = {root: uuid.uuid4().hex[:8] for root in olds}
    n_parents = [len(olds[r]) for r in roots]
    n_children = [len(news[r]) for r in roots]

    def event_type(parents, children):
        if parents == 1:
            return "rename" if children == 1 else "split"
        if children == 1:
            return "merge"
        return "split" if children >= parents else "merge"

    out["event_id"] = [event_ids[r] for r in roots]
    out["event_type"] = [event_type(p, c) for p, c in zip(n_parents, n_children)]
    out["n_parents"] = n_parents
    out["n_children"] = n_children
    primary = (out.sort_values(["apn_old", "share_old", "apn_new"],
                               ascending=[True, False, True])
               .drop_duplicates("apn_old").index)
    out["is_primary"] = out.index.isin(primary).astype(int)
    out["many_to_many"] = [p > 1 and c > 1 for p, c in zip(n_parents, n_children)]
    return out


def confidence_for(share_old: float, share_new: float, many_to_many: bool) -> str:
    """HIGH, MEDIUM, or LOW from the larger overlap share."""
    if many_to_many:
        return "LOW"
    share = max(share_old, share_new)
    if share >= 0.95:
        return "HIGH"
    return "MEDIUM" if share >= 0.75 else "LOW"


def build_table_rows(
    events_df: pd.DataFrame, retired: dict, apns_prev: set[str],
    apns_master: set[str], el_dorado_apns: set[str],
    run_date: datetime.date, default_year: int, new: dict | None = None,
) -> pd.DataFrame:
    """Shape classified pairs into genealogy table rows. APNs must already be
    cleaned. The change date is the retired APN's discovery date, or the new
    APN's (from new) when the retired APN has none."""
    new = new or {}
    rows = []
    for pair in events_df.itertuples(index=False):
        found = retired.get(pair.apn_old) or new.get(pair.apn_new)
        rows.append({
            "event_id": pair.event_id,
            "apn_old": pair.apn_old,
            "apn_new": pair.apn_new,
            "apn_old_raw": pair.apn_old,
            "apn_new_raw": pair.apn_new,
            "county": None,
            "is_el_dorado": int(pair.apn_old in el_dorado_apns),
            "change_year": found.year if found else default_year,
            "change_date": found.isoformat() if found else None,
            "event_type": pair.event_type,
            "n_parents": pair.n_parents,
            "n_children": pair.n_children,
            "is_primary": pair.is_primary,
            "overlap_pct": f"{pair.share_old:.4f}",  # text field in the table
            "source": "PARCEL_UPDATE",
            "source_priority": 4,
            "confidence": confidence_for(pair.share_old, pair.share_new,
                                         pair.many_to_many),
            "verified": 0,
            "notes": "many to many; review" if pair.many_to_many else None,
            "added_date": run_date,
            "in_fc_old": int(pair.apn_old in apns_prev),
            "in_fc_new": int(pair.apn_new in apns_master),
            "lost_apn": 0,
        })
    # object dtype keeps None as None instead of NaN
    return pd.DataFrame(rows, columns=GENEALOGY_COLUMNS, dtype=object)


def drop_known_pairs(rows_df: pd.DataFrame,
                     existing_pairs: set[tuple[str, str]]) -> pd.DataFrame:
    """Remove rows whose (apn_old, apn_new) is already in the table.
    APNs must already be cleaned on both sides."""
    fresh = [pair not in existing_pairs
             for pair in zip(rows_df["apn_old"], rows_df["apn_new"])]
    return rows_df[pd.Series(fresh, index=rows_df.index, dtype=bool)]


def find_unpaired(retired: dict, new: dict, pairs_df: pd.DataFrame) -> pd.DataFrame:
    """Retired and new APNs that did not end up in any pair."""
    rows = []
    for side, apns, column in (("retired", retired, "apn_old"),
                               ("new", new, "apn_new")):
        paired = set(pairs_df[column])
        rows += [(apn, side, found) for apn, found in apns.items() if apn not in paired]
    return pd.DataFrame(rows, columns=["apn", "side", "discovery_date"], dtype=object)


# --- History carry over and review -------------------------------------------

# (residential units, tourist accommodation units, commercial floor area)
Units = tuple[int, int, float]

NO_UNITS: Units = (0, 0, 0.0)

COUNTY_CODES = {"WA", "CC", "DG", "EL", "PL"}

PLACE_NAMES = {
    "washoe": "WA",
    "carson city": "CC",
    "carson": "CC",
    "douglas": "DG",
    "el dorado": "EL",
    "placer": "PL",
    "city of south lake tahoe": "CSLT",
    "south lake tahoe": "CSLT",
}

NEW_REVIEW_COLUMNS = [
    "apn_new", "apn_old", "source", "event_type", "is_primary",
    "overlap_pct", "verified", "res_prev", "tau_prev", "cfa_prev",
    "old_apn_status",
]

RETIRED_REVIEW_COLUMNS = [
    "apn_old", "res_prev", "tau_prev", "cfa_prev", "apn_new",
    "source", "event_type", "is_primary",
]


def to_code(value, kind: str) -> str | None:
    """Return the county or jurisdiction code for a code or name, else None.
    kind is "county" or "jurisdiction"."""
    text = clean_apn(value)  # same null and blank handling as an APN
    if text is None:
        return None
    name = text.lower().removesuffix(" county").strip()
    upper = name.upper()
    code = upper if upper in COUNTY_CODES | {"CSLT"} else PLACE_NAMES.get(name)
    # the city is inside El Dorado County
    if kind == "county" and code == "CSLT":
        return "EL"
    return code


MISSING_TEXT = {"", "N/A", "NA", "NONE", "NULL"}


def is_missing(value) -> bool:
    """True for None, NaN, blank text, and text that stands for no value, such as N/A."""
    if value is None or value != value:
        return True
    return str(value).strip().upper() in MISSING_TEXT


def to_whole_number(value) -> int | None:
    """Whole number, zero or more, from a number or from text such as '12' or '12.0'.

    None when the value is missing or is not a whole number."""
    if is_missing(value) or isinstance(value, bool):
        return None
    try:
        number = float(str(value).strip())
    except ValueError:
        return None
    if number != number or number < 0 or not number.is_integer():
        return None
    return int(number)


def carry_units(master_apns: list[str | None],
                units_prev: dict[str, Units]) -> list[Units]:
    """Previous units aligned with master_apns. A repeated APN gets its units on
    the first occurrence only, so totals are not counted twice. The keys of
    units_prev must already be cleaned APNs."""
    seen = set()
    carried = []
    for apn in map(clean_apn, master_apns):
        if apn is None or apn in seen:
            carried.append(NO_UNITS)
            continue
        seen.add(apn)
        carried.append(units_prev.get(apn, NO_UNITS))
    return carried


def _genealogy_records(genealogy_df: pd.DataFrame) -> list[dict]:
    """Genealogy rows as dicts with cleaned apn_old and apn_new."""
    records = genealogy_df.to_dict("records")
    for record in records:
        record["apn_old"] = clean_apn(record["apn_old"])
        record["apn_new"] = clean_apn(record["apn_new"])
    return records


def _units_fields(units: Units | None) -> dict:
    """Review columns for previous units; empty when there are none."""
    res, tau, cfa = units if units is not None else (None, None, None)
    return {"res_prev": res, "tau_prev": tau, "cfa_prev": cfa}


def _review_frame(rows: list[dict], columns: list[str],
                  sort_by: tuple[str, str]) -> pd.DataFrame:
    """Sorted review rows with whole-number unit and flag columns."""
    rows = sorted(rows, key=lambda r: tuple(r[c] or "" for c in sort_by))
    # object dtype keeps None as None and whole numbers as int
    out = pd.DataFrame(rows, columns=columns, dtype=object)
    whole = [c for c in ("res_prev", "tau_prev", "is_primary", "verified") if c in columns]
    return out.astype(dict.fromkeys(whole, "Int64"))


def build_new_apn_review(
    new_apns: set[str], retired_apns: set[str], genealogy_df: pd.DataFrame,
    units_prev: dict[str, Units],
) -> pd.DataFrame:
    """Each new APN with its predecessors and their previous units. A
    predecessor is retired, or active when it kept its APN (parent of a split).
    APNs in the sets and in units_prev must already be cleaned."""
    rows = []
    for record in _genealogy_records(genealogy_df):
        old, new = record["apn_old"], record["apn_new"]
        if new not in new_apns or old == new:
            continue
        if old in retired_apns or old in units_prev:
            rows.append({**record, **_units_fields(units_prev.get(old)),
                         "old_apn_status":
                             "retired" if old in retired_apns else "active"})
    matched = {row["apn_new"] for row in rows}
    rows += [{**dict.fromkeys(NEW_REVIEW_COLUMNS), "apn_new": apn, "source": "NONE"}
             for apn in new_apns - matched]
    return _review_frame(rows, NEW_REVIEW_COLUMNS, ("apn_new", "apn_old"))


def build_retired_review(
    retired_units: dict[str, Units], master_apns: set[str],
    genealogy_df: pd.DataFrame,
) -> pd.DataFrame:
    """Each retired APN with its previous units and successors in Parcel_Master.
    APNs in retired_units and master_apns must already be cleaned."""
    rows = []
    for record in _genealogy_records(genealogy_df):
        if record["apn_old"] in retired_units and record["apn_new"] in master_apns:
            rows.append({**record,
                         **_units_fields(retired_units[record["apn_old"]])})
    matched = {row["apn_old"] for row in rows}
    rows += [{**dict.fromkeys(RETIRED_REVIEW_COLUMNS), "apn_old": apn,
              "source": "NONE", **_units_fields(units)}
             for apn, units in retired_units.items() if apn not in matched]
    return _review_frame(rows, RETIRED_REVIEW_COLUMNS, ("apn_old", "apn_new"))


def units_balance(total_prev: Units, total_staged: Units,
                  total_retired: Units) -> Units:
    """prev - staged - retired per element. All zeros means balanced."""
    res, tau, cfa = (p - s - r for p, s, r in
                     zip(total_prev, total_staged, total_retired))
    # floor area is a float; rounding removes summation noise
    return res, tau, round(cfa, 4)


def build_qa_summary(metrics: dict[str, object]) -> pd.DataFrame:
    """One row per metric, in insertion order."""
    return pd.DataFrame(list(metrics.items()), columns=["metric", "value"],
                        dtype=object)
