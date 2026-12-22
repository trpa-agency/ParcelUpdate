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

def test_select_change_sets_drops_logged_new_apn_missing_from_master():
    lg = log([("B", "New APN", D(2026, 4, 20)), ("GONE", "New APN", D(2026, 4, 20))])
    _, new = lib.select_change_sets(lg, set(), {"B"}, START)
    assert new == {"B": D(2026, 4, 20)}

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

def test_build_table_rows_falls_back_to_the_new_apn_date():
    ev = lib.classify_events(pairs([("A", "A2", 1.0, 1.0), ("C", "C2", 1.0, 1.0), ("E", "E2", 1.0, 1.0)]))
    rows = lib.build_table_rows(ev, {"A": D(2026, 4, 20), "C": None, "E": None}, set(), set(), set(),
                                D(2027, 1, 5), 2026, {"A2": D(2027, 1, 2), "C2": D(2027, 1, 3), "E2": None})
    r = rows.set_index("apn_old")
    assert (r.loc["A"].change_year, r.loc["A"].change_date) == (2026, "2026-04-20")
    assert (r.loc["C"].change_year, r.loc["C"].change_date) == (2027, "2027-01-03")
    assert (r.loc["E"].change_year, r.loc["E"].change_date) == (2026, None)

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
