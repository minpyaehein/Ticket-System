"""Unit tests for backend helpers that do not require a live database."""

from datetime import UTC, datetime

import main


def test_normalize_database_url_converts_legacy_postgres_scheme():
    assert main.normalize_database_url(
        "postgres://user:secret@localhost:5432/tickets"
    ) == "postgresql+psycopg://user:secret@localhost:5432/tickets"


def test_normalize_database_url_converts_postgresql_scheme():
    assert main.normalize_database_url(
        "postgresql://user:secret@localhost:5432/tickets"
    ) == "postgresql+psycopg://user:secret@localhost:5432/tickets"


def test_normalize_database_url_preserves_other_schemes():
    url = "sqlite:///./test.db"
    assert main.normalize_database_url(url) == url


def test_hash_password_can_be_verified():
    password_hash = main.hash_password("Correct-Horse-Battery-7")

    assert password_hash.startswith("pbkdf2_sha256$")
    assert main.verify_password("Correct-Horse-Battery-7", password_hash)


def test_hash_password_rejects_wrong_password():
    password_hash = main.hash_password("Correct-Horse-Battery-7")

    assert not main.verify_password("Wrong-Password", password_hash)


def test_verify_password_rejects_malformed_hash():
    assert not main.verify_password("anything", "not-a-valid-hash")


def test_naive_database_datetime_is_interpreted_as_utc():
    value = datetime(2026, 12, 2, 0, 0, 0)

    converted = main._as_yangon_datetime(value)

    assert converted is not None
    assert converted.tzinfo is not None
    assert converted.utcoffset().total_seconds() == 6.5 * 60 * 60
    assert converted.hour == 6
    assert converted.minute == 30


def test_aware_datetime_is_converted_to_myanmar_time():
    value = datetime(2026, 12, 2, 0, 0, 0, tzinfo=UTC)

    converted = main._as_yangon_datetime(value)

    assert converted is not None
    assert converted.hour == 6
    assert converted.minute == 30
    assert converted.date().isoformat() == "2026-12-02"
