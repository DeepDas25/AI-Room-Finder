"""Focused tests for Phase 2F.5.1 — Propagating unresolved timetable warnings.

Verifies that uncertainty warnings produced by find_available_rooms() flow
through recommend_rooms(), process_natural_language_request(), and
CSPSolver.solve() without duplication or false warnings.
"""

import datetime
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src.database import init_database, get_connection
from src.room_recommender import recommend_rooms, RecommendationQuery, RecommendedRoom
from src.nlp_assistant import process_natural_language_request
from src.csp_solver import CSPSolver, SessionRequest


def _build_fixture_db(tmp_path: pathlib.Path) -> pathlib.Path:
    """Create a minimal temp SQLite DB with two valid rooms and one unresolved entry."""
    db = tmp_path / "warn_prop.db"
    init_database(db)
    conn = get_connection(db)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO rooms (room_number, building, capacity, room_type, equipment)
        VALUES
            ('TB-102', 'Technology Block', 80, 'Classroom', 'AC, Smartboard, Wi-Fi, Power sockets'),
            ('TB-104', 'Technology Block', 80, 'Classroom', 'AC, Smartboard, Wi-Fi, Power sockets'),
            ('TB-109', 'Technology Block', 80, 'Classroom', 'AC, Smartboard, Wi-Fi, Power sockets'),
            ('TB-102/108', 'Technology Block', NULL, NULL, NULL)
    """)
    # Unresolved combined-room entry on Monday 15:00-15:50
    cur.execute("""
        INSERT INTO timetable_entries
            (room_number, day, start_time, end_time,
             effective_start_date, effective_end_date)
        VALUES ('TB-102/108', 'Monday', '15:00', '15:50', '2026-08-03', '2026-12-15')
    """)
    conn.commit()
    conn.close()
    return db


class TestWarningPropagation(unittest.TestCase):
    """Verify unresolved-entry warnings propagate through Recommender, NLP, and CSP."""

    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db = _build_fixture_db(pathlib.Path(cls.tmpdir.name))
        cls.ref_now = datetime.datetime(2026, 8, 10, 10, 0, 0)

    @classmethod
    def tearDownClass(cls):
        cls.tmpdir.cleanup()

    def test_recommender_preserves_warnings_without_duplication(self):
        """RecommendedRoom.warnings carries deduplicated slot warning when unresolved entries overlap."""
        q = RecommendationQuery(date="2026-08-10", start_time="15:00", end_time="15:50")
        results = recommend_rooms(q, db_path=self.db)
        self.assertEqual(len(results), 2)
        for r in results:
            self.assertEqual(len(r.warnings), 1)
            self.assertIn("TB-102/108", r.warnings[0])
            self.assertIn("manual confirmation", r.warnings[0].lower())

    def test_recommender_no_warning_when_slot_clean(self):
        """RecommendedRoom.warnings is empty when no unresolved entries overlap."""
        q = RecommendationQuery(date="2026-08-10", start_time="11:00", end_time="11:50")
        results = recommend_rooms(q, db_path=self.db)
        self.assertEqual(len(results), 3)
        for r in results:
            self.assertEqual(r.warnings, [])

    @patch("src.nlp_assistant.recommend_rooms")
    def test_nlp_propagates_and_deduplicates_recommender_warnings(self, mock_rec):
        """NLPResponse.warnings receives deduplicated warning from RecommendedRoom.warnings."""
        warn_text = (
            "Note: Some timetable entries during this slot have unknown or combined room "
            "assignments (TB-102/108). Not all listed rooms are affected, but a room shown "
            "as available may require manual confirmation."
        )
        mock_rec.return_value = [
            RecommendedRoom("TB-102", "Technology Block", "TB", 80, "Classroom", "AC", None, None, [warn_text]),
            RecommendedRoom("TB-109", "Technology Block", "TB", 80, "Classroom", "AC", None, None, [warn_text]),
        ]
        res = process_natural_language_request(
            "Find a room on 2026-08-10 at 15:00", reference_now=self.ref_now
        )
        self.assertEqual(res.status, "SUCCESS")
        matched = [w for w in res.warnings if "TB-102/108" in w]
        self.assertEqual(len(matched), 1, "Duplicate warnings across rooms must be deduplicated to 1.")

    @patch("src.nlp_assistant.recommend_rooms")
    def test_nlp_no_warning_when_recommendations_have_none(self, mock_rec):
        """NLPResponse.warnings adds no unresolved warning when recommendations have none."""
        mock_rec.return_value = [
            RecommendedRoom("TB-102", "Technology Block", "TB", 80, "Classroom", "AC", None, None, []),
        ]
        res = process_natural_language_request(
            "Find a room on 2026-08-10 at 11:00",
            reference_now=self.ref_now,
            include_unmapped_buildings=True,
        )
        self.assertEqual(res.status, "SUCCESS")
        self.assertEqual(res.warnings, [])

    def test_csp_propagates_and_deduplicates_warnings(self):
        """AllocationResult.warnings carries deduplicated warning across multiple sessions."""
        solver = CSPSolver(db_path=self.db)
        solver._rooms_cache = None
        s1 = SessionRequest("S1", "2026-08-10", "15:00", "15:50", 40)
        s2 = SessionRequest("S2", "2026-08-10", "15:00", "15:50", 40)
        result = solver.solve([s1, s2])
        self.assertEqual(result.status, "SUCCESS")
        matched = [w for w in result.warnings if "TB-102/108" in w]
        self.assertEqual(len(matched), 1, "Same slot warning across 2 sessions must not repeat.")

    def test_csp_no_warning_when_slot_clean(self):
        """AllocationResult.warnings has no unresolved warning on a clean slot."""
        solver = CSPSolver(db_path=self.db)
        solver._rooms_cache = None
        s1 = SessionRequest("S_clean", "2026-08-10", "11:00", "11:50", 40)
        result = solver.solve([s1])
        self.assertEqual(result.status, "SUCCESS")
        self.assertEqual(result.warnings, [])

    def test_nlp_zero_recommendations_with_unresolved_entries_preserves_warning(self):
        """Phase 2F.5.2: zero recommendations still disclose overlapping unresolved entries."""
        def _fake_rec(query, include_unmapped_buildings=False, warnings_out=None):
            if warnings_out is not None:
                warnings_out.append(
                    "Note: Some timetable entries during this slot have unknown or combined room "
                    "assignments (TB-102/108). Not all listed rooms are affected, but a room shown "
                    "as available may require manual confirmation."
                )
            return []

        with patch("src.nlp_assistant.recommend_rooms", side_effect=_fake_rec):
            res = process_natural_language_request(
                "Find a room for 500 students on 2026-08-10 at 15:00",
                reference_now=self.ref_now,
                include_unmapped_buildings=True,
            )
        self.assertEqual(res.status, "SUCCESS")
        self.assertEqual(res.recommendations, [])
        matched = [w for w in res.warnings if "TB-102/108" in w]
        self.assertEqual(len(matched), 1)

    def test_nlp_zero_recommendations_clean_slot_no_uncertainty_warning(self):
        """Phase 2F.5.2: zero recommendations on clean slot add no uncertainty warning."""
        with patch("src.nlp_assistant.recommend_rooms", return_value=[]):
            res = process_natural_language_request(
                "Find a room for 500 students on 2026-08-10 at 11:00",
                reference_now=self.ref_now,
                include_unmapped_buildings=True,
            )
        self.assertEqual(res.status, "SUCCESS")
        self.assertEqual(res.recommendations, [])
        self.assertEqual(res.warnings, [])

    def test_recommender_warnings_out_with_zero_recommendations_and_dedup(self):
        """Phase 2F.5.2: recommend_rooms populates warnings_out even when filters yield []."""
        q = RecommendationQuery(date="2026-08-10", start_time="15:00", end_time="15:50", min_capacity=500)
        warnings_out = []
        results = recommend_rooms(q, db_path=self.db, warnings_out=warnings_out)
        self.assertEqual(results, [])
        self.assertEqual(len(warnings_out), 1)
        self.assertIn("TB-102/108", warnings_out[0])
        # Calling again with the same warnings_out list must not duplicate
        recommend_rooms(q, db_path=self.db, warnings_out=warnings_out)
        self.assertEqual(len(warnings_out), 1)


if __name__ == "__main__":
    unittest.main()
