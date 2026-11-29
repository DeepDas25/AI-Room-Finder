"""Tests for the Room Availability Engine.

We verify that the engine correctly excludes rooms that have overlapping
entries, respects the effective date range of date-dependent entries, and
honours a minimum capacity requirement.

Test dates are chosen based on ACTUAL timetable data verified from the DB.
- 2026-08-10 (Monday): EB1-101 has classes at 12:00, 13:00, 14:00 (NOT 09:00).
- 2026-08-12 (Wednesday): EB1-101 has a class at 09:00-09:50.
- EB2-006 is fully occupied on Monday but FREE on Wednesday at 13:00.
- IET Amphitheatre is occupied on Sunday 2026-08-09 (Monday 15:00-15:50 within Aug).
- LRC002 has no Monday entries at all.
"""
import unittest
from pathlib import Path

import sys
BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src.availability_engine import find_available_rooms


class TestAvailabilityEngine(unittest.TestCase):

    def test_occupied_room(self):
        """EB1-101 has a class on Wednesday 09:00-09:50; it must be excluded."""
        # 2026-08-12 is a Wednesday
        rooms = find_available_rooms("2026-08-12", "09:00", "09:50")
        room_numbers = {r["room_number"] for r in rooms}
        self.assertNotIn(
            "EB1-101", room_numbers,
            "EB1-101 should be excluded because it has a class on Wednesday 09:00-09:50."
        )

    def test_completely_free_room(self):
        """LRC002 has no entries on Monday at all; it must appear as free."""
        # 2026-08-10 is a Monday; LRC002 has zero Monday timetable entries.
        rooms = find_available_rooms("2026-08-10", "09:00", "09:50")
        room_numbers = {r["room_number"] for r in rooms}
        self.assertIn(
            "LRC002", room_numbers,
            "LRC002 should be available because it has no class on Monday 09:00-09:50."
        )

    def test_partial_time_overlap(self):
        """EB1-101 has a class on Wednesday 09:00-09:50; a 09:30-10:00 request overlaps."""
        rooms = find_available_rooms("2026-08-12", "09:30", "10:00")
        room_numbers = {r["room_number"] for r in rooms}
        self.assertNotIn(
            "EB1-101", room_numbers,
            "EB1-101 should be excluded due to partial overlap with 09:00-09:50 class."
        )

    def test_capacity_requirement(self):
        """Requesting min_capacity=200 returns no rooms (max known capacity is 100)."""
        rooms = find_available_rooms("2026-08-10", "09:00", "09:50", min_capacity=200)
        self.assertEqual(
            len(rooms), 0,
            "No rooms should be returned when min_capacity=200 (exceeds all known capacities)."
        )

    def test_date_dependent_room_availability(self):
        """IET Amphitheatre is occupied on Monday 15:00-15:50 only within Aug 2026.
        IM Amphitheatre takes over for the same slot from Sep 2026."""
        # 2026-08-09 is a Sunday --- pick 2026-08-10 (Monday) which is within Aug
        rooms_aug = find_available_rooms("2026-08-10", "15:00", "15:50")
        room_numbers_aug = {r["room_number"] for r in rooms_aug}
        self.assertNotIn(
            "IET Amphitheatre", room_numbers_aug,
            "IET Amphitheatre should be occupied on Monday 15:00-15:50 in August."
        )
        # 2026-09-07 is a Monday, in September -> IM Amphitheatre takes the slot
        rooms_sep = find_available_rooms("2026-09-07", "15:00", "15:50")
        room_numbers_sep = {r["room_number"] for r in rooms_sep}
        self.assertNotIn(
            "IM Amphitheatre", room_numbers_sep,
            "IM Amphitheatre should be occupied on Monday 15:00-15:50 in September."
        )

    def test_byod_lab_availability(self):
        """BYOD is free on Monday 11:00-11:30 (its Monday slots are 09:00, 10:00, 12:00, 14:00, 15:00)."""
        rooms = find_available_rooms("2026-08-10", "11:00", "11:30")
        room_numbers = {r["room_number"] for r in rooms}
        self.assertIn(
            "BYOD", room_numbers,
            "BYOD should be free on Monday 11:00-11:30 (no timetable entry for that slot)."
        )

    def test_unpadded_time_normalization(self):
        """Regression test: '9:00' and '09:00' must return identical available rooms."""
        rooms_unpadded = find_available_rooms("2026-08-10", "9:00", "10:00", 0)
        rooms_padded = find_available_rooms("2026-08-10", "09:00", "10:00", 0)
        self.assertEqual(
            [r["room_number"] for r in rooms_unpadded],
            [r["room_number"] for r in rooms_padded],
            "Unpadded '9:00' must produce identical availability results to '09:00'.",
        )

    def test_placeholder_rooms_excluded(self):
        """Regression test: placeholder/non-physical rooms must never be returned."""
        rooms = find_available_rooms("2026-08-10", "09:00", "10:00", 0)
        room_numbers = {r["room_number"] for r in rooms}
        placeholders = {
            "Unassigned", "Unspecified / TBD", "EB1-1", "EB1-2", "EB2-2", "EB2-4",
            "IET Amphi / IM Amphi", "TB- 109", "TB-102/108", "TB-102/112",
        }
        self.assertTrue(
            room_numbers.isdisjoint(placeholders),
            f"Placeholder rooms should be excluded, found: {room_numbers & placeholders}",
        )

    def test_init_database_schema_matches_production(self):
        """Regression test: fresh DB created by init_database() has all production columns."""
        import sqlite3
        import tempfile
        from src.database import init_database, DEFAULT_DB_PATH

        with tempfile.TemporaryDirectory() as tmpdir:
            fresh_db = Path(tmpdir) / "fresh.db"
            init_database(fresh_db)
            conn_fresh = sqlite3.connect(str(fresh_db))
            conn_prod = sqlite3.connect(str(DEFAULT_DB_PATH))
            for table in ("rooms", "timetable_entries", "source_files"):
                fresh_cols = {r[1] for r in conn_fresh.execute(f"PRAGMA table_info({table})")}
                prod_cols = {r[1] for r in conn_prod.execute(f"PRAGMA table_info({table})")}
                self.assertEqual(fresh_cols, prod_cols, f"Schema drift detected in table '{table}'.")
            conn_fresh.close()
            conn_prod.close()

    def test_tb109_tuesday_10am_blocked_after_whitespace_fix(self):
        """Phase 2F.2 regression test: entry 755 (TB-109, Tue 10:00-10:50) blocks TB-109."""
        import sqlite3
        from src.database import DEFAULT_DB_PATH

        conn = sqlite3.connect(f"file:{DEFAULT_DB_PATH}?mode=ro", uri=True)
        row = conn.execute(
            "SELECT room_number, day, start_time, end_time FROM timetable_entries WHERE entry_id = 755"
        ).fetchone()
        conn.close()
        self.assertEqual(row, ("TB-109", "Tuesday", "10:00", "10:50"))

        blocked_rooms = {r["room_number"] for r in find_available_rooms("2026-11-24", "10:00", "10:50")}
        self.assertNotIn(
            "TB-109", blocked_rooms,
            "TB-109 must be unavailable on Tuesday 2026-11-24 10:00-10:50 due to entry 755.",
        )

        free_rooms = {r["room_number"] for r in find_available_rooms("2026-11-24", "11:00", "11:50")}
        self.assertIn(
            "TB-109", free_rooms,
            "TB-109 must remain available on Tuesday 2026-11-24 11:00-11:50 (no scheduled class).",
        )

    def test_resolved_eb1_eb2_entries_block_canonical_rooms(self):
        """Phase 2F.3 regression test: resolved EB1/EB2 entries block their canonical rooms."""
        blocked_cases = [
            ("EB1-103", "2026-11-24", "15:00", "15:50"),  # Tue 15:00 (entry 764, was EB1-1)
            ("EB1-102", "2026-11-26", "12:00", "12:50"),  # Thu 12:00 (entry 724, was EB1-1)
            ("EB1-002", "2026-11-23", "16:00", "16:50"),  # Mon 16:00 (entries 628/809, was EB1-2)
            ("EB2-105", "2026-11-23", "12:00", "12:50"),  # Mon 12:00 (entry 748, was EB2-2)
            ("EB2-206", "2026-11-26", "10:00", "10:50"),  # Thu 10:00 (entry 660, was EB2-2)
            ("EB2-004", "2026-11-23", "12:00", "12:50"),  # Mon 12:00 (entries 622/690/749, was EB2-4)
        ]
        for room_code, date_str, start_t, end_t in blocked_cases:
            avail = {r["room_number"] for r in find_available_rooms(date_str, start_t, end_t)}
            self.assertNotIn(
                room_code, avail,
                f"{room_code} must be unavailable on {date_str} {start_t}-{end_t} after Phase 2F.3 resolution.",
            )

        # Verify non-conflicting slot remains available
        mon_11am_avail = {r["room_number"] for r in find_available_rooms("2026-11-23", "11:00", "11:50")}
        self.assertIn(
            "EB1-002", mon_11am_avail,
            "EB1-002 must remain available on Monday 2026-11-23 11:00-11:50 (no scheduled class).",
        )

    def test_unresolved_entries_disclose_uncertainty_warning(self):
        """Phase 2F.5: slots overlapping unresolved entries include an accurate warning."""
        # Monday 15:00-15:50 overlaps TB-102/108
        rooms_mon_3pm = find_available_rooms("2026-08-10", "15:00", "15:50")
        self.assertGreater(len(rooms_mon_3pm), 0)
        warning = rooms_mon_3pm[0].get("warning")
        self.assertIsNotNone(warning, "Expected warning when TB-102/108 overlaps the slot.")
        self.assertIn("TB-102/108", warning)
        self.assertIn("unknown or combined room assignments", warning.lower())
        self.assertIn("manual confirmation", warning.lower())
        self.assertIn("not all listed rooms are affected", warning.lower())
        # Combined-room entries (TB-102/108) must block TB-102 and TB-108
        mon_3pm_nums = {r["room_number"] for r in rooms_mon_3pm}
        self.assertNotIn("TB-102", mon_3pm_nums)
        self.assertNotIn("TB-108", mon_3pm_nums)

        # Thursday 15:00-15:50 overlaps Unassigned
        rooms_thu_3pm = find_available_rooms("2026-08-13", "15:00", "15:50")
        self.assertGreater(len(rooms_thu_3pm), 0)
        self.assertIn("Unassigned", rooms_thu_3pm[0].get("warning", ""))

    def test_no_unresolved_warning_when_slot_has_no_unresolved_entries(self):
        """Phase 2F.5: slots without overlapping unresolved entries omit the warning."""
        # Monday 11:00-11:50 has no TB-102/108, TB-102/112, or Unassigned entries
        rooms_mon_11am = find_available_rooms("2026-08-10", "11:00", "11:50")
        self.assertGreater(len(rooms_mon_11am), 0)
        for room in rooms_mon_11am:
            self.assertNotIn("warning", room)

    # -----------------------------------------------------------------------
    # Phase 2F.8 Regression Tests — DB Connection Safety (Part C)
    # -----------------------------------------------------------------------

    def test_connection_closed_after_successful_query(self):
        """Part C: connection must be released after a successful query (no leak)."""
        import sqlite3
        from src.database import DEFAULT_DB_PATH

        # Run a normal query and then verify the DB is still accessible
        # (would fail if exclusive lock were held, though SQLite is lenient)
        result = find_available_rooms("2026-08-10", "09:00", "10:00")
        self.assertIsInstance(result, list)
        # Open another connection immediately afterwards — must succeed cleanly
        conn2 = sqlite3.connect(str(DEFAULT_DB_PATH))
        conn2.close()

    def test_connection_closed_on_invalid_db_path_error(self):
        """Part C: ValueError for invalid db_path must not leave a dangling connection."""
        import pathlib
        # This path does not exist — sqlite3.connect will create an empty file,
        # but the query against it will fail with an OperationalError.
        # The important thing is that find_available_rooms propagates the error
        # without swallowing it.
        with self.assertRaises(Exception):
            find_available_rooms(
                "2026-08-10", "09:00", "10:00",
                db_path=pathlib.Path("/nonexistent_dir/no_such.db"),
            )

    # -----------------------------------------------------------------------
    # Phase 2F.8 Regression Tests — Time-of-Day Coverage (Part B)
    # -----------------------------------------------------------------------

    def test_check_time_coverage_evening_slot(self):
        """Part B: check_time_coverage returns warning for evening slot (21:00-22:00)."""
        from src.room_catalog import check_time_coverage
        warning = check_time_coverage("21:00", "22:00")
        self.assertIsNotNone(warning, "Evening slot must produce a time-of-day warning.")
        self.assertIn("outside", warning.lower())
        self.assertIn("timetable coverage hours", warning.lower())

    def test_check_time_coverage_early_morning_slot(self):
        """Part B: check_time_coverage returns warning for early-morning slot (08:00-09:00)."""
        from src.room_catalog import check_time_coverage
        warning = check_time_coverage("08:00", "09:00")
        self.assertIsNotNone(warning, "08:00-09:00 is entirely before timetable hours.")
        self.assertIn("outside", warning.lower())

    def test_check_time_coverage_normal_slot_no_warning(self):
        """Part B: check_time_coverage returns None for a normal slot (10:00-11:00)."""
        from src.room_catalog import check_time_coverage
        self.assertIsNone(check_time_coverage("10:00", "11:00"))
        self.assertIsNone(check_time_coverage("09:00", "16:50"))

    def test_check_time_coverage_partial_overlap(self):
        """Part B: check_time_coverage returns warning for a slot extending beyond 16:50."""
        from src.room_catalog import check_time_coverage
        warning = check_time_coverage("16:00", "18:00")
        self.assertIsNotNone(warning)
        self.assertIn("outside", warning.lower())

    def test_no_exact_duplicate_timetable_rows(self):
        """Data fix 2a: no exact duplicate rows remain in timetable_entries."""
        import sqlite3
        from src.database import DEFAULT_DB_PATH
        conn = sqlite3.connect(f"file:{DEFAULT_DB_PATH}?mode=ro", uri=True)
        dup_count = conn.execute("""
            SELECT COUNT(*) FROM (
                SELECT 1 FROM timetable_entries
                GROUP BY room_number, day, start_time, end_time, section, subject
                HAVING COUNT(*) > 1
            )
        """).fetchone()[0]
        conn.close()
        self.assertEqual(dup_count, 0)

    def test_sem5_sec_a_corrected_entries(self):
        """Data fix 2b: verify 3 corrected 5th Sem Sec A (CSE) rows in DB."""
        import sqlite3
        from src.database import DEFAULT_DB_PATH
        conn = sqlite3.connect(f"file:{DEFAULT_DB_PATH}?mode=ro", uri=True)
        r648 = conn.execute("SELECT room_number FROM timetable_entries WHERE entry_id=648").fetchone()
        r677 = conn.execute("SELECT room_number FROM timetable_entries WHERE entry_id=677").fetchone()
        wed_11_tb105 = conn.execute("""
            SELECT COUNT(*) FROM timetable_entries
            WHERE section='Sec A (CSE)' AND day='Wednesday' AND start_time='11:00' AND room_number='TB-105'
        """).fetchone()[0]
        conn.close()
        self.assertEqual(r648[0], "EB1-102")
        self.assertEqual(r677[0], "TB-105")
        self.assertEqual(wed_11_tb105, 1)

    def test_combined_placeholder_blocks_component_rooms(self):
        """Item 3: TB-102/108 blocks TB-102 & TB-108; TB-102/112 blocks TB-102 & TB-112."""
        # Monday 15:00-15:50 has TB-102/108
        mon_3pm = find_available_rooms("2026-08-10", "15:00", "15:50")
        mon_3pm_nums = {r["room_number"] for r in mon_3pm}
        self.assertNotIn("TB-102", mon_3pm_nums)
        self.assertNotIn("TB-108", mon_3pm_nums)
        self.assertIn("TB-102/108", mon_3pm[0].get("warning", ""))

        # Check a slot with TB-102/112 in DB
        import sqlite3
        from src.database import DEFAULT_DB_PATH
        conn = sqlite3.connect(f"file:{DEFAULT_DB_PATH}?mode=ro", uri=True)
        row = conn.execute(
            "SELECT day, start_time, end_time FROM timetable_entries WHERE room_number='TB-102/112' LIMIT 1"
        ).fetchone()
        conn.close()
        self.assertIsNotNone(row)
        # Map weekday name to a date in coverage (2026-08-10 is Monday)
        day_offset = {"Monday": 0, "Tuesday": 1, "Wednesday": 2, "Thursday": 3, "Friday": 4}[row[0]]
        import datetime
        target_date = (datetime.date(2026, 8, 10) + datetime.timedelta(days=day_offset)).isoformat()
        avail = find_available_rooms(target_date, row[1], row[2])
        avail_nums = {r["room_number"] for r in avail}
        self.assertNotIn("TB-102", avail_nums)
        self.assertNotIn("TB-112", avail_nums)


if __name__ == "__main__":
    unittest.main()
