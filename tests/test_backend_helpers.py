"""Unit tests for backend helpers that do not require a live database."""

import unittest
from datetime import UTC, datetime

import main


class TestBackendHelpers(unittest.TestCase):
    def test_normalize_database_url_converts_legacy_postgres_scheme(self):
        self.assertEqual(
            main.normalize_database_url(
                "postgres://user:secret@localhost:5432/tickets"
            ),
            "postgresql+psycopg://user:secret@localhost:5432/tickets",
        )

    def test_normalize_database_url_converts_postgresql_scheme(self):
        self.assertEqual(
            main.normalize_database_url(
                "postgresql://user:secret@localhost:5432/tickets"
            ),
            "postgresql+psycopg://user:secret@localhost:5432/tickets",
        )

    def test_normalize_database_url_preserves_other_schemes(self):
        url = "sqlite:///./test.db"
        self.assertEqual(main.normalize_database_url(url), url)

    def test_hash_password_can_be_verified(self):
        password_hash = main.hash_password("Correct-Horse-Battery-7")

        self.assertTrue(password_hash.startswith("pbkdf2_sha256$"))
        self.assertTrue(main.verify_password("Correct-Horse-Battery-7", password_hash))

    def test_hash_password_rejects_wrong_password(self):
        password_hash = main.hash_password("Correct-Horse-Battery-7")

        self.assertFalse(main.verify_password("Wrong-Password", password_hash))

    def test_verify_password_rejects_malformed_hash(self):
        self.assertFalse(main.verify_password("anything", "not-a-valid-hash"))

    def test_naive_database_datetime_is_interpreted_as_utc(self):
        value = datetime(2026, 12, 2, 0, 0, 0)

        converted = main._as_yangon_datetime(value)

        if converted is None:
            self.fail("Expected a Myanmar-aware datetime, got None")
        self.assertIsNotNone(converted.tzinfo)
        self.assertEqual(converted.utcoffset().total_seconds(), 6.5 * 60 * 60)
        self.assertEqual(converted.hour, 6)
        self.assertEqual(converted.minute, 30)

    def test_aware_datetime_is_converted_to_myanmar_time(self):
        value = datetime(2026, 12, 2, 0, 0, 0, tzinfo=UTC)

        converted = main._as_yangon_datetime(value)

        if converted is None:
            self.fail("Expected a Myanmar-aware datetime, got None")
        self.assertEqual(converted.hour, 6)
        self.assertEqual(converted.minute, 30)
        self.assertEqual(converted.date().isoformat(), "2026-12-02")


if __name__ == "__main__":
    unittest.main()
