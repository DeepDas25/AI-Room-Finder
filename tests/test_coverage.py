"""Phase 2C: Data Coverage and Reliability Tests.

Covers:
1. check_date_coverage() — in-range, out-of-range, boundary, and invalid inputs.
2. get_data_coverage()  — structure, counts, and types.
3. recommend_rooms() integration — coverage warning wired into NLPResponse.
4. CSPSolver.solve()   — warnings field populated on out-of-range dates.
5. LRC disclosure      — NLP layer reports excluded unmapped labs.
"""

import datetime
import pathlib
import sys
import unittest

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src.room_catalog import (
    check_date_coverage,
    get_data_coverage,
    TIMETABLE_START,
    TIMETABLE_END,
    PLACEHOLDER_TIMETABLE_COUNTS,
    UNMAPPED_COMPUTER_LABS,
)
from src.csp_solver import CSPSolver, SessionRequest
from src.nlp_assistant import process_natural_language_request


# ---------------------------------------------------------------------------
# 1. check_date_coverage
# ---------------------------------------------------------------------------

class TestCheckDateCoverage(unittest.TestCase):
    """Unit tests for check_date_coverage()."""

    def test_in_range_date_no_warning(self):
        """A date clearly inside the timetable window returns None."""
        result = check_date_coverage("2026-08-10")
        self.assertIsNone(result, "Date inside range must return None.")

    def test_start_boundary_no_warning(self):
        """The first covered date (2026-08-03) must return None."""
        result = check_date_coverage("2026-08-03")
        self.assertIsNone(result, "Start boundary date must return None.")

    def test_end_boundary_no_warning(self):
        """The last covered date (2026-12-15) must return None."""
        result = check_date_coverage("2026-12-15")
        self.assertIsNone(result, "End boundary date must return None.")

    def test_before_range_returns_warning(self):
        """A date before coverage start must return a non-empty warning string."""
        result = check_date_coverage("2026-07-01")
        self.assertIsNotNone(result, "Date before range must return a warning.")
        self.assertIsInstance(result, str)
        self.assertIn("2026-07-01", result)
        self.assertIn(str(TIMETABLE_START), result)
        self.assertIn(str(TIMETABLE_END), result)

    def test_after_range_returns_warning(self):
        """A date after coverage end must return a non-empty warning string."""
        result = check_date_coverage("2026-12-20")
        self.assertIsNotNone(result, "Date after range must return a warning.")
        self.assertIsInstance(result, str)
        self.assertIn("2026-12-20", result)

    def test_one_day_before_start_returns_warning(self):
        """The day immediately before the coverage period must return a warning."""
        one_day_before = (TIMETABLE_START - datetime.timedelta(days=1)).isoformat()
        result = check_date_coverage(one_day_before)
        self.assertIsNotNone(result)

    def test_one_day_after_end_returns_warning(self):
        """The day immediately after the coverage period must return a warning."""
        one_day_after = (TIMETABLE_END + datetime.timedelta(days=1)).isoformat()
        result = check_date_coverage(one_day_after)
        self.assertIsNotNone(result)

    def test_invalid_date_string_returns_none(self):
        """An unparseable date string must return None (not raise)."""
        self.assertIsNone(check_date_coverage("not-a-date"))
        self.assertIsNone(check_date_coverage(""))
        self.assertIsNone(check_date_coverage("2026-13-01"))

    def test_none_input_returns_none(self):
        """None input must return None (not raise)."""
        self.assertIsNone(check_date_coverage(None))  # type: ignore[arg-type]

    def test_warning_mentions_all_rooms_appear_available(self):
        """Warning text must explain the misleading 'all rooms free' implication."""
        result = check_date_coverage("2025-01-01")
        self.assertIsNotNone(result)
        self.assertIn("all rooms will appear available", result)


# ---------------------------------------------------------------------------
# 2. get_data_coverage
# ---------------------------------------------------------------------------

class TestGetDataCoverage(unittest.TestCase):
    """Unit tests for get_data_coverage()."""

    def setUp(self):
        self.coverage = get_data_coverage()

    def test_returns_dict(self):
        self.assertIsInstance(self.coverage, dict)

    def test_required_keys_present(self):
        for key in ("placeholder_entry_total", "placeholder_entry_counts",
                    "unmapped_computer_labs", "timetable_start", "timetable_end"):
            self.assertIn(key, self.coverage, f"Key '{key}' missing from coverage dict.")

    def test_placeholder_entry_total_is_80(self):
        """Total placeholder entries must equal 80 (Phase 2C audit)."""
        self.assertEqual(self.coverage["placeholder_entry_total"], 80)

    def test_placeholder_entry_counts_sum_matches_total(self):
        """Per-code counts must sum to the total."""
        per_code = self.coverage["placeholder_entry_counts"]
        self.assertEqual(sum(per_code.values()), self.coverage["placeholder_entry_total"])

    def test_placeholder_entry_counts_known_codes(self):
        """The per-code breakdown must include all known placeholder codes."""
        per_code = self.coverage["placeholder_entry_counts"]
        expected_codes = set(PLACEHOLDER_TIMETABLE_COUNTS.keys())
        self.assertEqual(set(per_code.keys()), expected_codes)

    def test_placeholder_largest_code_is_tb_102_108(self):
        """TB-102/108 (26 entries) must be the highest-count placeholder."""
        per_code = self.coverage["placeholder_entry_counts"]
        top_code = max(per_code, key=per_code.__getitem__)
        self.assertEqual(top_code, "TB-102/108")
        self.assertEqual(per_code[top_code], 26)

    def test_unmapped_computer_labs_contains_lrc(self):
        """LRC002 and LRC007 must appear in unmapped_computer_labs."""
        labs = self.coverage["unmapped_computer_labs"]
        self.assertIn("LRC002", labs)
        self.assertIn("LRC007", labs)

    def test_timetable_period_correct(self):
        """Coverage period must match the production timetable range."""
        self.assertEqual(self.coverage["timetable_start"], datetime.date(2026, 8, 3))
        self.assertEqual(self.coverage["timetable_end"], datetime.date(2026, 12, 15))


# ---------------------------------------------------------------------------
# 3. NLP layer: coverage warning wired into NLPResponse.warnings
# ---------------------------------------------------------------------------

class TestNLPCoverageWarning(unittest.TestCase):
    """Integration tests for NLP → coverage warning propagation."""

    def _nlp(self, user_input: str, ref: datetime.datetime = None, **kwargs):
        from unittest.mock import patch
        ref = ref or datetime.datetime(2026, 8, 10, 10, 0, 0)
        with patch("src.nlp_assistant.recommend_rooms", return_value=[]):
            return process_natural_language_request(user_input, reference_now=ref, **kwargs)

    def test_in_range_date_no_warning_in_nlp(self):
        """In-range query must have an empty warnings list."""
        resp = self._nlp("Find a room on 2026-08-10 from 10 to 11")
        self.assertEqual(resp.status, "SUCCESS")
        # Filter to date-coverage warnings only
        date_warnings = [w for w in resp.warnings if "timetable coverage" in w]
        self.assertEqual(date_warnings, [], "No date-coverage warning expected for in-range date.")

    def test_out_of_range_date_produces_warning(self):
        """Out-of-range query must include a timetable coverage warning."""
        resp = self._nlp("Find a room on 2027-01-15 from 10 to 11")
        self.assertEqual(resp.status, "SUCCESS")
        date_warnings = [w for w in resp.warnings if "timetable coverage" in w]
        self.assertEqual(len(date_warnings), 1, "Exactly one coverage warning expected.")
        self.assertIn("2027-01-15", date_warnings[0])

    def test_lrc_exclusion_warning_present_when_unmapped_excluded(self):
        """When include_unmapped_buildings=False, LRC rooms should be disclosed in warnings."""
        resp = self._nlp(
            "Find a room on 2026-08-10 from 10 to 11",
            include_unmapped_buildings=False,
        )
        lrc_warnings = [w for w in resp.warnings if "LRC" in w]
        self.assertEqual(len(lrc_warnings), 1, "One LRC exclusion warning expected.")
        self.assertIn("LRC002", lrc_warnings[0])
        self.assertIn("LRC007", lrc_warnings[0])

    def test_no_lrc_warning_when_unmapped_included(self):
        """When include_unmapped_buildings=True, no LRC exclusion warning should fire."""
        resp = self._nlp(
            "Find a room on 2026-08-10 from 10 to 11",
            include_unmapped_buildings=True,
        )
        lrc_warnings = [w for w in resp.warnings if "LRC" in w]
        self.assertEqual(lrc_warnings, [], "No LRC warning expected when unmapped rooms are included.")

    def test_warnings_field_is_list(self):
        """NLPResponse.warnings must always be a list (never None)."""
        resp = self._nlp("Find a room on 2026-08-10 from 10 to 11")
        self.assertIsInstance(resp.warnings, list)


# ---------------------------------------------------------------------------
# 4. CSP solver: warnings field populated on out-of-range dates
# ---------------------------------------------------------------------------

class TestCSPSolverWarnings(unittest.TestCase):
    """Integration tests for AllocationResult.warnings on date-coverage."""

    def setUp(self):
        from unittest.mock import patch
        self.solver = CSPSolver()
        self.solver._rooms_cache = {
            "EB1-101": {
                "room_id": 1,
                "room_number": "EB1-101",
                "building": "Engineering Block 1",
                "capacity": 50,
                "room_type": "Classroom",
                "equipment_raw": "AC, Projector",
                "equipment_set": {"ac", "projector"},
                "equipment_items": {"ac", "projector"},
            }
        }
        self.patcher = patch(
            "src.csp_solver.find_available_rooms",
            return_value=[{"room_number": "EB1-101", "building": "Engineering Block 1", "capacity": 50}],
        )
        self.mock_far = self.patcher.start()

    def tearDown(self):
        self.patcher.stop()

    def test_warnings_is_list_on_success(self):
        """AllocationResult.warnings must be a list even on a normal in-range solve."""
        sessions = [SessionRequest(
            session_id="S1",
            date="2026-08-05",
            start_time="08:00",
            end_time="09:00",
            expected_students=10,
        )]
        result = self.solver.solve(sessions)
        self.assertIsInstance(result.warnings, list)

    def test_in_range_date_no_warnings(self):
        """A session on an in-range date must produce no date-coverage warnings."""
        sessions = [SessionRequest(
            session_id="S1",
            date="2026-09-10",
            start_time="10:00",
            end_time="11:00",
            expected_students=5,
        )]
        result = self.solver.solve(sessions)
        date_warnings = [w for w in result.warnings if "timetable coverage" in w]
        self.assertEqual(date_warnings, [])

    def test_out_of_range_date_produces_warning(self):
        """A session outside the coverage period must carry a date-coverage warning."""
        sessions = [SessionRequest(
            session_id="S1",
            date="2027-03-01",
            start_time="10:00",
            end_time="11:00",
            expected_students=5,
        )]
        result = self.solver.solve(sessions)
        date_warnings = [w for w in result.warnings if "timetable coverage" in w]
        self.assertEqual(len(date_warnings), 1)
        self.assertIn("2027-03-01", date_warnings[0])

    def test_mixed_dates_produces_warning_for_out_of_range_only(self):
        """Only out-of-range session dates should contribute warnings."""
        sessions = [
            SessionRequest(
                session_id="S1",
                date="2026-08-05",
                start_time="08:00",
                end_time="09:00",
                expected_students=5,
            ),
            SessionRequest(
                session_id="S2",
                date="2027-01-10",
                start_time="10:00",
                end_time="11:00",
                expected_students=5,
            ),
        ]
        result = self.solver.solve(sessions)
        date_warnings = [w for w in result.warnings if "timetable coverage period" in w]
        self.assertEqual(len(date_warnings), 1)
        self.assertIn("2027-01-10", date_warnings[0])

    def test_duplicate_out_of_range_dates_produce_one_warning(self):
        """Two sessions on the same out-of-range date should produce exactly one warning."""
        sessions = [
            SessionRequest(
                session_id="S1",
                date="2027-03-01",
                start_time="08:00",
                end_time="09:00",
                expected_students=5,
            ),
            SessionRequest(
                session_id="S2",
                date="2027-03-01",
                start_time="10:00",
                end_time="11:00",
                expected_students=5,
            ),
        ]
        result = self.solver.solve(sessions)
        date_warnings = [w for w in result.warnings if "timetable coverage period" in w]
        self.assertEqual(len(date_warnings), 1, "Duplicate out-of-range dates must produce exactly one warning.")


# ---------------------------------------------------------------------------
# 5. Constants integrity
# ---------------------------------------------------------------------------

class TestCoverageConstants(unittest.TestCase):
    """Sanity checks on module-level constants in room_catalog."""

    def test_timetable_start_before_end(self):
        self.assertLess(TIMETABLE_START, TIMETABLE_END)

    def test_placeholder_counts_all_positive(self):
        for code, cnt in PLACEHOLDER_TIMETABLE_COUNTS.items():
            self.assertGreater(cnt, 0, f"Count for '{code}' must be > 0.")

    def test_unmapped_computer_labs_tuple(self):
        self.assertIsInstance(UNMAPPED_COMPUTER_LABS, tuple)
        self.assertGreater(len(UNMAPPED_COMPUTER_LABS), 0)


if __name__ == "__main__":
    unittest.main()
