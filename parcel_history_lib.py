"""Shared helpers and pure logic for Genealogy_Update.py and
Parcel_History_Attributed_Update.py.

No arcpy import here, so everything in this module can be tested with plain pytest.
"""
import datetime
import logging
import os
import smtplib
import uuid
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import pandas as pd


def clean_apn(value) -> str | None:
    """Return the APN as a stripped string, or None for null, NaN, or blank."""
    if value is None or (pd.api.types.is_scalar(value) and pd.isna(value)):
        return None
    return str(value).strip() or None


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


def get_logger(name: str, log_dir: str = "logs") -> logging.Logger:
    """Logger that writes to the console and a timestamped file in log_dir."""
    os.makedirs(log_dir, exist_ok=True)
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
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
    return logger


def dated_output_path(stem: str, out_dir: str = "outputs",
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
        with smtplib.SMTP("mail.smtp2go.com", 25) as smtp:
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
    """Keep pairs where either parcel's overlap share reaches the threshold."""
    enough = ((overlaps_df["share_old"] >= threshold)
              | (overlaps_df["share_new"] >= threshold))
    differs = overlaps_df["apn_old"] != overlaps_df["apn_new"]
    return overlaps_df[enough & differs].reset_index(drop=True)


def classify_events(pairs_df: pd.DataFrame) -> pd.DataFrame:
    """Group pairs that share a parcel into events and describe each event."""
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
    run_date: datetime.date, default_year: int,
) -> pd.DataFrame:
    """Shape classified pairs into genealogy table rows."""
    rows = []
    for pair in events_df.itertuples(index=False):
        found = retired.get(pair.apn_old)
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
    """Remove rows whose (apn_old, apn_new) is already in the table."""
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
