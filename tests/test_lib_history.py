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

def test_to_whole_number():
    assert [lib.to_whole_number(v) for v in ("3", " 12 ", "0", 2, 4.0, "5.0")] == [3, 12, 0, 2, 4, 5]
    for value in (None, "", "N/A", "n/a", "x2", "1.5", 1.5, -1, "-2", float("nan"), True):
        assert lib.to_whole_number(value) is None

def test_is_missing():
    assert all(lib.is_missing(v) for v in (None, "", "  ", "N/A", "n/a", float("nan")))
    assert not any(lib.is_missing(v) for v in ("x2", "0", 0, 0.0, "1.5"))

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
                                 "overlap_pct", "verified", "res_prev", "tau_prev", "cfa_prev",
                                 "old_apn_status"]
    assert str(out.res_prev.dtype) == "Int64" and str(out.tau_prev.dtype) == "Int64"
    rows = blank(out)
    assert rows[0][:3] == ["FRESH", "", "NONE"]
    assert rows[0][-1] == ""
    # K is not retired but existed last year, so it is listed as an active predecessor
    assert rows[1] == ["S1", "K", "MANUAL", "rename", 1, "", 1, 1, 0, 0.0, "active"]
    assert rows[2] == ["S1", "S", "PARCEL_UPDATE", "split", 1, "0.6000", 0, 4, 0, 1200.0, "retired"]
    assert rows[3][:2] == ["S2", "S"]
    assert len(rows) == 4

def test_new_apn_review_skips_self_pair():
    gen = GEN.assign(apn_old="K", apn_new="K").head(1)
    out = lib.build_new_apn_review({"K"}, set(), gen, UNITS)
    assert [r[:3] for r in blank(out)] == [["K", "", "NONE"]]

def test_retired_review():
    out = lib.build_retired_review({"S": UNITS["S"], "OLD": UNITS["OLD"]}, {"S1", "S2", "K"}, GEN)
    assert list(out.columns) == ["apn_old", "res_prev", "tau_prev", "cfa_prev", "apn_new",
                                 "source", "event_type", "is_primary"]
    assert str(out.res_prev.dtype) == "Int64" and str(out.tau_prev.dtype) == "Int64"
    rows = blank(out)
    assert rows[0] == ["OLD", 2, 5, 0.0, "", "NONE", "", ""]     # successor GONE is not in master
    assert [r[4] for r in rows[1:]] == ["S1", "S2"]

def test_review_flags_stay_whole_numbers_with_nulls():
    gen = GEN.assign(is_primary=[1, 0, 1, None], verified=[0, None, 0, 1])     # float columns with NaN
    out = lib.build_new_apn_review({"S1", "S2", "FRESH"}, {"S", "OLD"}, gen, UNITS)
    assert str(out.is_primary.dtype) == "Int64" and str(out.verified.dtype) == "Int64"
    assert "1.0" not in out[["is_primary", "verified"]].to_csv()
    ret = lib.build_retired_review({"S": UNITS["S"], "OLD": UNITS["OLD"]}, {"S1", "S2"}, gen)
    assert str(ret.is_primary.dtype) == "Int64" and "verified" not in ret.columns

def test_units_balance():
    assert lib.units_balance((10, 5, 100.0), (6, 5, 60.0), (4, 0, 40.0)) == (0, 0, 0.0)
    assert lib.units_balance((10, 5, 100.0), (6, 5, 60.0), (3, 0, 40.0)) == (1, 0, 0.0)
    assert lib.units_balance((0, 0, 0.1 + 0.2), (0, 0, 0.3), (0, 0, 0.0)) == (0, 0, 0.0)

def test_build_qa_summary_keeps_order():
    out = lib.build_qa_summary({"rows_master": 3, "rows_staged": 3})
    assert out.values.tolist() == [["rows_master", 3], ["rows_staged", 3]]
