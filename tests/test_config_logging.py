import logging

from leadfinder.config import Config, normalize_database_url
from leadfinder.logging_config import RedactFilter


def test_database_url_normalisation():
    assert normalize_database_url("postgres://u:p@h/db").startswith("postgresql+psycopg://")
    assert normalize_database_url("sqlite:///leads.db").endswith("/leads.db") and normalize_database_url("sqlite:///leads.db").startswith("sqlite:////")
    assert normalize_database_url("sqlite:///:memory:") == "sqlite:///:memory:"


def test_config_reads_env(monkeypatch):
    monkeypatch.setenv("PORT", "6000")
    monkeypatch.setenv("GOOGLE_PLACES_API_KEY", "abc")
    monkeypatch.setenv("SECRET_KEY", "s")
    c = Config.from_env()
    assert c.port == 6000 and c.google_api_key == "abc" and "abc" not in repr(c)


def test_log_redaction():
    f = RedactFilter(["mysecretvalue"])
    rec = logging.LogRecord("x", logging.INFO, "", 0, "key=mysecretvalue and AIza" + "B" * 35, (), None)
    f.filter(rec)
    assert "mysecretvalue" not in rec.msg and "AIza" not in rec.msg
