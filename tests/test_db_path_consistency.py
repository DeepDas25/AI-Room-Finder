"""Regression tests for Phase 2E.2 — db_path threading consistency.

Verifies that find_available_rooms(), recommend_rooms(), and CSPSolver
all read timetable availability from the same database when a custom
db_path is supplied, eliminating the split-read inconsistency.

Isolation: Every test in this module uses a temporary SQLite database.
The production database is never opened.
"""

import pathlib
import sys
import tempfile
import unittest

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src.database import init_database, get_connection
from src.availability_engine import find_available_rooms
from src.room_recommender import recommend_rooms, RecommendationQuery
from src.csp_solver import CSPSolver, SessionRequest


def _build_fixture_db(tmp_path: pathlib.Path) -> pathlib.Path:
    """Create a minimal temporary SQLite database for isolation tests.

    Contains:
      - TB-102: Classroom, capacity 80, full equipment metadata.
      - TB-109: Classroom, capacity 80, full equipment metadata.
      - EB1-101: Classroom, capacity 50, partial equipment.
    No timetable entries initially (all rooms are free).
    Returns the path to the created database file.
    """
    db = tmp_path / "test_avail.db"
    init_database(db)
    conn = get_connection(db)
    cur = conn.cursor()

    cur.execute("""
        INSERT INTO rooms (room_number, building, capacity, room_type, equipment)
        VALUES
            ('TB-102',  'Technology Block', 80, 'Classroom', 'AC, Smartboard, Wi-Fi, Power sockets'),
            ('TB-109',  'Technology Block', 80, 'Classroom', 'AC, Smartboard, Wi-Fi, Power sockets'),
            ('EB1-101', 'Engineering Block 1', 50, 'Classroom', 'AC, Projector')
    """)
    conn.commit()
    conn.close()
    return db


def _add_conflict(db: pathlib.Path, room_number: str, day: str,
                   start: str, end: str,
                   eff_start: str = "2026-08-03",
                   eff_end: str = "2026-12-15") -> None:
    """Insert a timetable entry that blocks a room on the given day/time."""
    conn = get_connection(db)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO timetable_entries
            (room_number, day, start_time, end_time,
             effective_start_date, effective_end_date)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (room_number, day, start, end, eff_start, eff_end))
    conn.commit()
    conn.close()


class TestAvailabilityEngineDbPath(unittest.TestCase):
    """find_available_rooms() reads from the supplied db_path, not the production DB."""

    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db = _build_fixture_db(pathlib.Path(cls.tmpdir.name))

    @classmethod
    def tearDownClass(cls):
        cls.tmpdir.cleanup()

    def test_all_rooms_free_when_no_conflicts(self):
        """With no timetable entries all fixture rooms are returned."""
        rooms = find_available_rooms(
            "2026-08-10", "09:00", "10:00", db_path=self.db
        )
        numbers = {r["room_number"] for r in rooms}
        self.assertIn("TB-102", numbers)
        self.assertIn("TB-109", numbers)
        self.assertIn("EB1-101", numbers)

    def test_conflict_excludes_room(self):
        """After inserting a conflict, the blocked room is excluded."""
        # Insert conflict for TB-102 on Monday 09:00-10:00
        _add_conflict(self.db, "TB-102", "Monday", "09:00", "10:00")

        rooms = find_available_rooms(
            "2026-08-10", "09:00", "10:00", db_path=self.db  # 2026-08-10 is a Monday
        )
        numbers = {r["room_number"] for r in rooms}
        self.assertNotIn("TB-102", numbers, "TB-102 must be excluded after adding conflict")
        self.assertIn("TB-109", numbers, "TB-109 must still be available")

    def test_non_overlapping_time_keeps_room_available(self):
        """A conflict at 09:00-10:00 must not block a request at 10:00-11:00."""
        rooms = find_available_rooms(
            "2026-08-10", "10:00", "11:00", db_path=self.db
        )
        numbers = {r["room_number"] for r in rooms}
        self.assertIn("TB-102", numbers, "TB-102 must be free in a non-overlapping slot")

    def test_default_db_path_unchanged(self):
        """Calling without db_path still imports cleanly (signature backward compat)."""
        import inspect
        sig = inspect.signature(find_available_rooms)
        self.assertIn("db_path", sig.parameters)
        self.assertIsNone(sig.parameters["db_path"].default)


class TestRecommenderDbPath(unittest.TestCase):
    """recommend_rooms() uses the supplied db_path for BOTH metadata AND availability."""

    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db = _build_fixture_db(pathlib.Path(cls.tmpdir.name))

    @classmethod
    def tearDownClass(cls):
        cls.tmpdir.cleanup()

    def test_free_room_appears_in_recommendations(self):
        """With no conflicts all fixture rooms with metadata appear."""
        query = RecommendationQuery(
            date="2026-08-10",
            start_time="11:00",
            end_time="12:00",
            min_capacity=0,
        )
        results = recommend_rooms(query, db_path=self.db)
        numbers = {r.room_number for r in results}
        self.assertIn("TB-102", numbers)
        self.assertIn("TB-109", numbers)

    def test_blocked_room_excluded_from_recommendations(self):
        """A room blocked in the fixture DB must not appear in recommendations."""
        # Block TB-109 on Monday 13:00-14:00
        _add_conflict(self.db, "TB-109", "Monday", "13:00", "14:00")

        query = RecommendationQuery(
            date="2026-08-10",   # Monday
            start_time="13:00",
            end_time="14:00",
            min_capacity=0,
        )
        results = recommend_rooms(query, db_path=self.db)
        numbers = {r.room_number for r in results}
        self.assertNotIn("TB-109", numbers, "TB-109 blocked in fixture DB must not appear")
        self.assertIn("TB-102", numbers, "TB-102 is still free and must appear")

    def test_recommender_does_not_read_production_db(self):
        """Recommender with fixture DB must not contain production room numbers.

        The fixture only has 3 rooms (TB-102, TB-109, EB1-101).
        If production DB were silently used, far more rooms would appear.
        """
        query = RecommendationQuery(
            date="2026-08-11",   # Tuesday, no conflicts in fixture
            start_time="09:00",
            end_time="10:00",
            min_capacity=0,
        )
        results = recommend_rooms(query, db_path=self.db)
        self.assertLessEqual(
            len(results), 3,
            "Fixture DB only has 3 rooms; more results means production DB was read",
        )


class TestCSPSolverDbPath(unittest.TestCase):
    """CSPSolver uses the supplied db_path for BOTH room catalog AND availability."""

    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db = _build_fixture_db(pathlib.Path(cls.tmpdir.name))

    @classmethod
    def tearDownClass(cls):
        cls.tmpdir.cleanup()

    def _solver(self):
        s = CSPSolver(db_path=self.db)
        s._rooms_cache = None   # ensure fresh load from fixture DB
        return s

    def test_csp_allocates_from_fixture_rooms(self):
        """CSPSolver with fixture DB allocates rooms from the fixture only."""
        solver = self._solver()
        session = SessionRequest("S1", "2026-08-10", "15:00", "16:00", 40)
        result = solver.solve([session])
        self.assertEqual(result.status, "SUCCESS")
        # Allocated room must be one of the 3 fixture rooms
        allocated = set(result.allocations[s]["room_number"] for s in result.allocations)
        self.assertTrue(
            allocated.issubset({"TB-102", "TB-109", "EB1-101"}),
            f"Unexpected rooms from production DB: {allocated - {'TB-102','TB-109','EB1-101'}}",
        )

    def test_csp_respects_timetable_conflict_in_fixture_db(self):
        """A conflict in the fixture DB blocks the room from CSP allocation."""
        # Block TB-102 on Monday 09:00-10:00 in fixture DB
        _add_conflict(self.db, "TB-102", "Monday", "09:00", "10:00")

        solver = self._solver()
        session = SessionRequest("S_blocked", "2026-08-10", "09:00", "10:00", 40)
        result = solver.solve([session])
        self.assertEqual(result.status, "SUCCESS")

        allocated_room = result.allocations[session.session_id]["room_number"]
        self.assertNotEqual(
            allocated_room, "TB-102",
            "TB-102 is blocked in fixture DB and must not be allocated",
        )

    def test_csp_does_not_read_production_db(self):
        """CSP room catalog from fixture DB must contain only fixture rooms."""
        solver = self._solver()
        rooms = solver._get_valid_physical_rooms()
        self.assertLessEqual(
            len(rooms), 3,
            "Fixture DB only has 3 rooms; more means production DB was read",
        )
        self.assertTrue(
            set(rooms.keys()).issubset({"TB-102", "TB-109", "EB1-101"}),
            f"Unexpected rooms from production DB: {set(rooms.keys()) - {'TB-102','TB-109','EB1-101'}}",
        )


if __name__ == "__main__":
    unittest.main()
