import datetime, logging, math
import pytest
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

def test_send_email_has_a_timeout(monkeypatch):
    import smtplib
    calls = []
    def smtp(*a, **k):
        calls.append(k)
        raise OSError("no network")
    monkeypatch.setattr(smtplib, "SMTP", smtp)
    lib.send_email("s", "b", "x@example.org")
    assert calls == [{"timeout": 30}]

def test_default_folders_do_not_depend_on_the_current_directory():
    import inspect, os
    here = os.path.dirname(os.path.abspath(lib.__file__))
    assert inspect.signature(lib.get_logger).parameters["log_dir"].default == os.path.join(here, "logs")
    assert inspect.signature(lib.dated_output_path).parameters["out_dir"].default == os.path.join(here, "outputs")

def test_first_few():
    assert lib.first_few(["b", "a"], 10) == "b, a"
    assert lib.first_few(["a", "b", "c"], 2) == "a, b, and 1 more"

@pytest.fixture
def clean_loggers():
    yield
    for name in ("test_script", "parcel_history_lib"):
        logger = logging.getLogger(name)
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()

def test_lib_messages_reach_the_script_log_once(tmp_path, clean_loggers):
    lib.get_logger("test_script", str(tmp_path / "logs"))
    logger = lib.get_logger("test_script", str(tmp_path / "logs"))    # twice on purpose
    logging.getLogger("parcel_history_lib").info("from the lib")
    logger.info("from the script")
    text = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "logs").glob("*.log"))
    assert text.count("from the lib") == 1 and text.count("from the script") == 1

def test_make_fc_fixture(gdb, make_fc):
    import arcpy
    fc = make_fc(gdb, "sq", [("APN", "TEXT")], [(0, 0, 10, 10, "A")])
    rows = list(arcpy.da.SearchCursor(fc, ["APN", "SHAPE@AREA"]))
    assert rows == [("A", 100.0)]
    assert arcpy.Describe(fc).spatialReference.factoryCode == 26910
