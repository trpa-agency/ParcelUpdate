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
