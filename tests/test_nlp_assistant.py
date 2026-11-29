"""Unit tests for the Natural Language Search Assistant (src/nlp_assistant.py).

Tests are designed to be completely deterministic by injecting fixed
reference datetimes.
"""

import datetime
import pathlib
import sys
import unittest
from unittest.mock import patch

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src.room_recommender import RecommendedRoom
from src.nlp_assistant import (
    process_natural_language_request,
    _extract_capacity,
    _extract_room_type,
    _extract_equipment,
    _extract_buildings,
    _extract_date,
    _extract_times,
)


class TestNLPAssistant(unittest.TestCase):
    """Unit test suite for NLP Search Assistant."""

    def setUp(self):
        # Anchor datetime: Wednesday, 2026-11-18 at 10:00 AM
        self.ref_now = datetime.datetime(2026, 11, 18, 10, 0, 0)

    # -----------------------------------------------------------------------
    # 1. Core Chatbot Behaviors
    # -----------------------------------------------------------------------

    @patch("src.nlp_assistant.recommend_rooms")
    def test_behavior_a_general_search_now(self, mock_rec):
        """A. General search: 'Find an empty room now.' -> all buildings, 60m window."""
        mock_rec.return_value = [
            RecommendedRoom(
                room_number="EB1-101",
                building="Engineering Block (EB)",
                campus_node="EB1",
                capacity=50,
                room_type="Classroom",
                equipment="AC",
                walking_distance=None,
                walking_route=None,
            )
        ]
        res = process_natural_language_request("Find an empty room now.", reference_now=self.ref_now)
        self.assertEqual(res.status, "SUCCESS")
        self.assertIsNotNone(res.query)
        self.assertIsNone(res.query.preferred_building)
        self.assertIsNone(res.query.filter_building)
        self.assertEqual(res.query.date, "2026-11-18")
        self.assertEqual(res.query.start_time, "10:00")
        self.assertEqual(res.query.end_time, "11:00")
        self.assertEqual(res.query.min_capacity, 0)
        self.assertIsInstance(res.recommendations, list)
        self.assertGreater(len(res.recommendations), 0)
        # All walking_distance must be None (no distance bias)
        self.assertTrue(all(r.walking_distance is None for r in res.recommendations))

    @patch("src.nlp_assistant.recommend_rooms")
    def test_behavior_b_specific_building(self, mock_rec):
        """B. Specific building: 'Find an empty room in EB2.' -> filter_building='EB2'."""
        mock_rec.return_value = [
            RecommendedRoom(
                room_number="EB2-101",
                building="Engineering Block 2",
                campus_node="EB2",
                capacity=50,
                room_type="Classroom",
                equipment="AC",
                walking_distance=None,
                walking_route=None,
            )
        ]
        res = process_natural_language_request("Find an empty room in EB2.", reference_now=self.ref_now)
        self.assertEqual(res.status, "SUCCESS")
        self.assertIsNotNone(res.query)
        self.assertEqual(res.query.filter_building, "EB2")
        self.assertIsNone(res.query.preferred_building)
        self.assertTrue(all(r.campus_node == "EB2" for r in res.recommendations))

    def test_behavior_c_ambiguous_building_clarification(self):
        """C. Ambiguous building: 'Find an empty room in this building.' -> NEEDS_CLARIFICATION."""
        queries = [
            "Find an empty room in this building.",
            "Is there a room available here?",
            "Book a class in my building.",
            "Find a classroom in this building tomorrow at 2 PM.",
        ]
        for q in queries:
            res = process_natural_language_request(q, reference_now=self.ref_now)
            self.assertEqual(res.status, "NEEDS_CLARIFICATION", msg=f"Failed for query: {q}")
            self.assertEqual(res.clarification_prompt, "Which building are you referring to?")
            self.assertEqual(res.options, ["EB1", "EB2", "IM", "TB"])
            self.assertEqual(res.recommendations, [])

    @patch("src.nlp_assistant.recommend_rooms")
    def test_behavior_d_nearby_search(self, mock_rec):
        """D. Nearby search: 'Find an empty room near EB2.' -> preferred_building='EB2', all buildings."""
        mock_rec.return_value = [
            RecommendedRoom(
                room_number="EB2-101",
                building="Engineering Block 2",
                campus_node="EB2",
                capacity=50,
                room_type="Classroom",
                equipment="AC",
                walking_distance=0.0,
                walking_route=["EB2"],
            ),
            RecommendedRoom(
                room_number="EB1-101",
                building="Engineering Block 1",
                campus_node="EB1",
                capacity=50,
                room_type="Classroom",
                equipment="AC",
                walking_distance=15.0,
                walking_route=["EB2", "EB1"],
            ),
        ]
        res = process_natural_language_request("Find an empty room near EB2.", reference_now=self.ref_now)
        self.assertEqual(res.status, "SUCCESS")
        self.assertIsNotNone(res.query)
        self.assertEqual(res.query.preferred_building, "EB2")
        self.assertIsNone(res.query.filter_building)
        self.assertGreater(len(res.recommendations), 0)
        # First room must be in EB2 with distance 0.0
        self.assertEqual(res.recommendations[0].campus_node, "EB2")
        self.assertEqual(res.recommendations[0].walking_distance, 0.0)
        # Distances should be sorted ascending
        dists = [r.walking_distance for r in res.recommendations if r.walking_distance is not None]
        self.assertEqual(dists, sorted(dists))

    @patch("src.nlp_assistant.recommend_rooms")
    def test_behavior_e_detailed_search(self, mock_rec):
        """E. Detailed search: classroom, 40 students, in EB2, tomorrow 2 to 3, with projector."""
        mock_rec.return_value = [
            RecommendedRoom(
                room_number="EB2-101",
                building="Engineering Block 2",
                campus_node="EB2",
                capacity=50,
                room_type="Classroom",
                equipment="Projector, AC",
                walking_distance=None,
                walking_route=None,
            )
        ]
        text = "Find a classroom for 40 students in EB2 tomorrow from 2 to 3 with a projector."
        res = process_natural_language_request(text, reference_now=self.ref_now)
        self.assertEqual(res.status, "SUCCESS")
        self.assertIsNotNone(res.query)
        self.assertEqual(res.query.filter_building, "EB2")
        self.assertEqual(res.query.required_room_type, "Classroom")
        self.assertEqual(res.query.min_capacity, 40)
        self.assertEqual(res.query.date, "2026-11-19")   # tomorrow
        self.assertEqual(res.query.start_time, "14:00")  # 2 PM
        self.assertEqual(res.query.end_time, "15:00")    # 3 PM
        self.assertIn("Projector", res.query.required_equipment)
        # Results should be verified
        self.assertTrue(all(r.campus_node == "EB2" for r in res.recommendations))
        self.assertTrue(all(r.capacity >= 40 for r in res.recommendations))
        self.assertTrue(all(r.room_type == "Classroom" for r in res.recommendations))

    # -----------------------------------------------------------------------
    # 2. Building Synonyms and Intent Distinction
    # -----------------------------------------------------------------------

    def test_building_synonyms(self):
        """Building synonyms map to canonical nodes EB1, EB2, TB, IM."""
        synonym_cases = [
            ("in Engineering Block 1", "EB1", None),
            ("in EB-1", "EB1", None),
            ("near Engineering Block 2", None, "EB2"),
            ("in Tech Block", "TB", None),
            ("close to Technology Block", None, "TB"),
            ("in CS Labs", "TB", None),
            ("at Management Block", "IM", None),
            ("near Institute of Management", None, "IM"),
            ("in AIC", "EB2", None),
        ]
        for phrase, expected_filter, expected_pref in synonym_cases:
            fb, pb = _extract_buildings(phrase)
            self.assertEqual(fb, expected_filter, msg=f"Filter mismatch for: {phrase}")
            self.assertEqual(pb, expected_pref, msg=f"Pref mismatch for: {phrase}")

    # -----------------------------------------------------------------------
    # 3. Room Type Synonyms
    # -----------------------------------------------------------------------

    def test_room_type_synonyms(self):
        """Room type synonyms map to Classroom, Computer Lab, Seminar Room."""
        cases = [
            ("Need a classroom for tomorrow", "Classroom"),
            ("Find a lecture hall", "Classroom"),
            ("Need a class", "Classroom"),
            ("Reserve a computer lab", "Computer Lab"),
            ("Find a pc lab", "Computer Lab"),
            ("Need a systems lab", "Computer Lab"),
            ("Looking for a lab", "Computer Lab"),
            ("Need a seminar room", "Seminar Room"),
            ("Find a conference room", "Seminar Room"),
            ("Need a room", None),
        ]
        for phrase, expected in cases:
            self.assertEqual(_extract_room_type(phrase), expected, msg=f"Failed for: {phrase}")

    # -----------------------------------------------------------------------
    # 4. Equipment Synonyms
    # -----------------------------------------------------------------------

    def test_equipment_synonyms(self):
        """Equipment terms map to AC, Computers, Power sockets, Projector, Smartboard, Wi-Fi."""
        cases = [
            ("with a projector and smartboard", ("Projector", "Smartboard")),
            ("needs ac and wifi", ("AC", "Wi-Fi")),
            ("must have computers and power sockets", ("Computers", "Power sockets")),
            ("with charging points and air conditioning", ("AC", "Power sockets")),
            ("with screen and wireless", ("Projector", "Wi-Fi")),
        ]
        for phrase, expected in cases:
            res = _extract_equipment(phrase)
            for item in expected:
                self.assertIn(item, res, msg=f"Missing {item} for '{phrase}'")

    # -----------------------------------------------------------------------
    # 5. Capacity Parsing
    # -----------------------------------------------------------------------

    def test_capacity_extraction(self):
        """Capacity expressions correctly extract integer values."""
        cases = [
            ("for 40 students", 40),
            ("capacity of 75", 75),
            ("seats 60", 60),
            ("at least 30 seats", 30),
            ("capacity 100", 100),
            ("holds 25 people", 25),
            ("room for 50", 50),
            ("room with smartboard", 0),
        ]
        for phrase, expected in cases:
            self.assertEqual(_extract_capacity(phrase), expected, msg=f"Failed for: {phrase}")

    # -----------------------------------------------------------------------
    # 6. Date Parsing (Relative and Explicit)
    # -----------------------------------------------------------------------

    def test_date_parsing_relative(self):
        """Relative date tokens (today, tomorrow, weekday names)."""
        # Ref: Wed 2026-11-18
        self.assertEqual(_extract_date("today", self.ref_now)[0], "2026-11-18")
        self.assertEqual(_extract_date("tomorrow", self.ref_now)[0], "2026-11-19")
        # This Friday (2 days ahead)
        self.assertEqual(_extract_date("this Friday", self.ref_now)[0], "2026-11-20")
        # Next Friday (2 + 7 = 9 days ahead -> 2026-11-27)
        self.assertEqual(_extract_date("next Friday", self.ref_now)[0], "2026-11-27")
        # Next Monday (5 + 7 = 12 days ahead -> 2026-11-30)
        self.assertEqual(_extract_date("next Monday", self.ref_now)[0], "2026-11-30")

    def test_date_parsing_explicit(self):
        """Explicit dates in ISO, DMY, and month name formats."""
        self.assertEqual(_extract_date("on 2026-12-05", self.ref_now)[0], "2026-12-05")
        self.assertEqual(_extract_date("on 25/12/2026", self.ref_now)[0], "2026-12-25")
        self.assertEqual(_extract_date("on 15th December 2026", self.ref_now)[0], "2026-12-15")
        self.assertEqual(_extract_date("November 22", self.ref_now)[0], "2026-11-22")

    # -----------------------------------------------------------------------
    # 7. Time Parsing & University Context Shorthand
    # -----------------------------------------------------------------------

    def test_university_time_shorthand(self):
        """University shorthand (2 to 3 -> 14:00-15:00, 10 to 12 -> 10:00-12:00)."""
        cases = [
            ("from 2 to 3", ("14:00", "15:00")),
            ("2 to 3", ("14:00", "15:00")),
            ("from 10 to 12", ("10:00", "12:00")),
            ("9 to 11", ("09:00", "11:00")),
            ("1 to 2", ("13:00", "14:00")),
            ("from 2pm to 3pm", ("14:00", "15:00")),
            ("from 10am to 11am", ("10:00", "11:00")),
            ("from 11 to 1pm", ("11:00", "13:00")),
            ("from 14:00 to 15:30", ("14:00", "15:30")),
        ]
        for phrase, expected in cases:
            st, et = _extract_times(phrase, self.ref_now)
            self.assertEqual((st, et), expected, msg=f"Failed for: {phrase}")

    def test_duration_parsing(self):
        """Duration expressions: 'at 2 PM for 1 hour', 'at 10:00 for 50 minutes'."""
        st, et = _extract_times("at 2 PM for 1 hour", self.ref_now)
        self.assertEqual((st, et), ("14:00", "15:00"))

        st, et = _extract_times("at 10:00 for 50 minutes", self.ref_now)
        self.assertEqual((st, et), ("10:00", "10:50"))

        st, et = _extract_times("at 2 for 2 hours", self.ref_now)
        self.assertEqual((st, et), ("14:00", "16:00"))

    # -----------------------------------------------------------------------
    # 8. Error and Edge Cases
    # -----------------------------------------------------------------------

    def test_empty_input(self):
        """Empty input returns ERROR status."""
        res = process_natural_language_request("")
        self.assertEqual(res.status, "ERROR")
        self.assertIn("empty", res.error_message.lower())

        res2 = process_natural_language_request("   ")
        self.assertEqual(res2.status, "ERROR")

    def test_invalid_time_interval_rejected(self):
        """Start time >= end time returns ERROR."""
        # e.g. "from 3 PM to 2 PM" -> start 15:00, end 14:00
        res = process_natural_language_request("Find a room from 3 PM to 2 PM today.", reference_now=self.ref_now)
        self.assertEqual(res.status, "ERROR")
        self.assertIn("earlier than end_time", res.error_message)

    def test_required_regression_cases(self):
        """Test all 8 required regression test cases for input validation and error handling."""
        cases = [
            ("Find a room at 25 PM", "hour"),
            ("Find a room at 13 PM", "hour"),
            ("Find a room at 25:00", "hour"),
            ("Find a room at 10:75", "minute"),
            ("Find a room for -2 hours", "positive"),
            ("Find a room for 0 minutes", "positive"),
            ("Find a room on 2026-99-45", "date"),
            ("Find a room from 15 to 10", "earlier than end_time"),
        ]

        for query, expected_snippet in cases:
            res = process_natural_language_request(query, reference_now=self.ref_now)
            self.assertEqual(
                res.status,
                "ERROR",
                msg=f"Expected ERROR for query '{query}', got status '{res.status}'",
            )
            self.assertIsNotNone(res.error_message)
            self.assertIn(
                expected_snippet.lower(),
                res.error_message.lower(),
                msg=f"Snippet '{expected_snippet}' not found in '{res.error_message}' for query '{query}'",
            )
            self.assertEqual(res.recommendations, [])
            if query == "Find a room on 2026-99-45":
                self.assertIsNone(res.query)
                self.assertNotIn("start_time", res.parsed_slots)

    def test_helper_direct_validation_exceptions(self):
        """Verify helper functions raise ValueError directly on invalid input."""
        with self.assertRaises(ValueError):
            _extract_times("at 25 PM", self.ref_now)

        with self.assertRaises(ValueError):
            _extract_times("at 13 PM", self.ref_now)

        with self.assertRaises(ValueError):
            _extract_times("at 25:00", self.ref_now)

        with self.assertRaises(ValueError):
            _extract_times("at 10:75", self.ref_now)

        with self.assertRaises(ValueError):
            _extract_times("for -2 hours", self.ref_now)

        with self.assertRaises(ValueError):
            _extract_times("for 0 minutes", self.ref_now)

        with self.assertRaises(ValueError):
            _extract_times("from 15 to 10", self.ref_now)

        with self.assertRaises(ValueError):
            _extract_date("on 2026-99-45", self.ref_now)

    # -----------------------------------------------------------------------
    # 9. Real Database Integration
    # -----------------------------------------------------------------------

    def test_live_recommendation_integration(self):
        """End-to-end integration test querying live database via natural language."""
        query_text = "Find a classroom for 60 students in TB tomorrow from 10 to 11 with smartboard"
        res = process_natural_language_request(query_text, reference_now=self.ref_now)
        self.assertEqual(res.status, "SUCCESS")
        self.assertGreater(len(res.recommendations), 0)
        for r in res.recommendations:
            self.assertEqual(r.campus_node, "TB")
            self.assertEqual(r.room_type, "Classroom")
            self.assertGreaterEqual(r.capacity, 60)
            self.assertIn("Smartboard", r.equipment)

    # -----------------------------------------------------------------------
    # 10. Date Parsing Regression Tests
    # -----------------------------------------------------------------------

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_hyphenated_date_not_parsed_as_time_range(self, mock_rec):
        """Regression test: '2026-12-01' must not be parsed as a time range."""
        res = process_natural_language_request(
            "Find a room on 2026-12-01 at 10 AM in EB2",
            reference_now=self.ref_now,
        )
        self.assertEqual(res.status, "SUCCESS", msg=f"Error: {res.error_message}")
        self.assertEqual(res.query.date, "2026-12-01")
        self.assertEqual(res.query.start_time, "10:00")

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_date_appearing_after_other_query_info(self, mock_rec):
        """Regression test: date appearing after capacity, time, and building."""
        res = process_natural_language_request(
            "Find a room for 40 students in EB2 from 2 to 3 on 2026-12-01",
            reference_now=self.ref_now,
        )
        self.assertEqual(res.status, "SUCCESS", msg=f"Error: {res.error_message}")
        self.assertEqual(res.query.date, "2026-12-01")
        self.assertEqual(res.query.start_time, "14:00")
        self.assertEqual(res.query.end_time, "15:00")
        self.assertEqual(res.query.filter_building, "EB2")
        self.assertEqual(res.query.min_capacity, 40)

    def test_unsupported_date_expressions_not_silently_treated_as_today(self):
        """Regression test: unsupported date expressions return ERROR instead of today."""
        unsupported_queries = [
            "Find a room next week at 10 AM",
            "Find a room yesterday at 10 AM",
            "Find a room on 2026.12.01 at 10 AM",
            "Find a room on 12/01 at 10 AM",
            "Find a room in December at 10 AM",
        ]
        for q in unsupported_queries:
            res = process_natural_language_request(q, reference_now=self.ref_now)
            self.assertEqual(
                res.status, "ERROR",
                msg=f"Unsupported date query '{q}' should return ERROR, got {res.status} (date={getattr(res.query, 'date', None)})",
            )

    # -----------------------------------------------------------------------
    # Phase 2E.1 Regression Tests
    # -----------------------------------------------------------------------

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_number_before_date_phrasing(self, mock_rec):
        """Phase 2E.1 Defect 1: earlier numbers (capacity, duration) must not mask dates."""
        # 1. Capacity before date
        res1 = process_natural_language_request(
            "Find a room for 40 students on 12 august",
            reference_now=self.ref_now,
        )
        self.assertEqual(res1.status, "SUCCESS", msg=res1.error_message)
        self.assertEqual(res1.query.date, "2026-08-12")
        self.assertEqual(res1.query.min_capacity, 40)

        # 2. People before date
        res2 = process_natural_language_request(
            "Find a room for 30 people on 3 december",
            reference_now=self.ref_now,
        )
        self.assertEqual(res2.status, "SUCCESS", msg=res2.error_message)
        self.assertEqual(res2.query.date, "2026-12-03")
        self.assertEqual(res2.query.min_capacity, 30)

        # 3. Duration before date
        res3 = process_natural_language_request(
            "Find a room for 2 hours on 3 december at 10 AM",
            reference_now=self.ref_now,
        )
        self.assertEqual(res3.status, "SUCCESS", msg=res3.error_message)
        self.assertEqual(res3.query.date, "2026-12-03")
        self.assertEqual(res3.query.start_time, "10:00")
        self.assertEqual(res3.query.end_time, "12:00")

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_weekday_with_explicit_date(self, mock_rec):
        """Phase 2E.1 Defect 2: explicit calendar date takes precedence and validates weekday."""
        # Monday 7 December 2026 is indeed a Monday (2026-12-07)
        res = process_natural_language_request(
            "Find a room on monday 7 december",
            reference_now=self.ref_now,
        )
        self.assertEqual(res.status, "SUCCESS", msg=res.error_message)
        self.assertEqual(res.query.date, "2026-12-07")

        # Inconsistent weekday (7 Dec 2026 is Monday, not Tuesday) -> ERROR
        res_err = process_natural_language_request(
            "Find a room on tuesday 7 december",
            reference_now=self.ref_now,
        )
        self.assertEqual(res_err.status, "ERROR")
        self.assertIn("does not match date", res_err.error_message.lower())

    def test_incomplete_date_not_silently_treated_as_today(self):
        """Phase 2E.1 Defect 3: incomplete ordinal day without month returns ERROR."""
        queries = [
            "Find a room on the 12th",
            "Find a room on 12th",
            "Find a room for 40 students on the 12th",
        ]
        for q in queries:
            res = process_natural_language_request(q, reference_now=self.ref_now)
            self.assertEqual(
                res.status, "ERROR",
                msg=f"Expected ERROR for incomplete date '{q}', got {res.status}",
            )
            self.assertIn("incomplete date", res.error_message.lower())

    def test_unknown_building_clarification(self):
        """Phase 2E.1 Defect 4: unknown or unmapped building returns NEEDS_CLARIFICATION."""
        queries = [
            "Find a room in management building",
            "management building",
            "Find a room in LRC",
            "LRC",
        ]
        for q in queries:
            res = process_natural_language_request(q, reference_now=self.ref_now)
            self.assertEqual(
                res.status, "NEEDS_CLARIFICATION",
                msg=f"Expected NEEDS_CLARIFICATION for '{q}', got {res.status}",
            )
            self.assertIn("unrecognized building", res.clarification_prompt.lower())
            self.assertEqual(res.options, ["EB1", "EB2", "IM", "TB"])

    # -----------------------------------------------------------------------
    # Phase 2E.3 Regression Tests (Unknown-Building False Positives)
    # -----------------------------------------------------------------------

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_unspaced_time_expressions_not_treated_as_building(self, mock_rec):
        """Phase 2E.3: unspaced time expressions like 3pm, 9am, 10:30am must not trigger unknown building."""
        cases = [
            ("Find a room at 3pm", "15:00", "16:00"),
            ("Find a room at 9am", "09:00", "10:00"),
            ("Find a room at 10:30am", "10:30", "11:30"),
        ]
        for query, exp_start, exp_end in cases:
            res = process_natural_language_request(query, reference_now=self.ref_now)
            self.assertEqual(
                res.status, "SUCCESS",
                msg=f"Expected SUCCESS for '{query}', got {res.status} ({res.clarification_prompt or res.error_message})",
            )
            self.assertEqual(res.query.start_time, exp_start)
            self.assertEqual(res.query.end_time, exp_end)
            self.assertIsNone(res.query.filter_building)

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_natural_time_words_not_treated_as_building(self, mock_rec):
        """Phase 2E.3: 'noon' and 'midnight' after 'at' must not trigger unknown building."""
        for query in ["Find a room at noon", "Find a room at midnight"]:
            res = process_natural_language_request(query, reference_now=self.ref_now)
            self.assertNotEqual(
                res.status, "NEEDS_CLARIFICATION",
                msg=f"Unexpected clarification for '{query}': {res.clarification_prompt}",
            )
            self.assertEqual(res.status, "SUCCESS")

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_deictic_location_near_me_not_treated_as_building(self, mock_rec):
        """Phase 2E.3: 'near me' and 'near me now' must not trigger unknown building."""
        for query in ["Find a room near me", "room near me now"]:
            res = process_natural_language_request(query, reference_now=self.ref_now)
            self.assertEqual(
                res.status, "SUCCESS",
                msg=f"Expected SUCCESS for '{query}', got {res.status} ({res.clarification_prompt or res.error_message})",
            )
            self.assertIsNone(res.query.filter_building)
            self.assertIsNone(res.query.preferred_building)

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_date_and_unspaced_time_combinations(self, mock_rec):
        """Phase 2E.3: date + 'at 10am' / 'at 9am' must not trigger unknown building."""
        res1 = process_natural_language_request(
            "Find a room on 2026-12-01 at 10am", reference_now=self.ref_now
        )
        self.assertEqual(res1.status, "SUCCESS", msg=res1.clarification_prompt or res1.error_message)
        self.assertEqual(res1.query.date, "2026-12-01")
        self.assertEqual(res1.query.start_time, "10:00")

        res2 = process_natural_language_request(
            "Find a room on friday at 9am", reference_now=self.ref_now
        )
        self.assertEqual(res2.status, "SUCCESS", msg=res2.clarification_prompt or res2.error_message)
        self.assertEqual(res2.query.date, "2026-11-20")
        self.assertEqual(res2.query.start_time, "09:00")

    def test_genuine_unknown_buildings_still_flagged(self):
        """Phase 2E.3: genuine unknown buildings must still return NEEDS_CLARIFICATION."""
        for query in [
            "Find a room in management building",
            "Find a room in science block",
            "Find a room in LRC",
            "Find a room in Admin",
            "Find a room at 3pm in Admin",
        ]:
            res = process_natural_language_request(query, reference_now=self.ref_now)
            self.assertEqual(
                res.status, "NEEDS_CLARIFICATION",
                msg=f"Expected NEEDS_CLARIFICATION for '{query}', got {res.status}",
            )
            self.assertIn("unrecognized building", res.clarification_prompt.lower())

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_valid_building_query_still_succeeds(self, mock_rec):
        """Phase 2E.3: valid building queries like 'in EB2' continue to succeed."""
        res = process_natural_language_request(
            "Find a room in EB2 at 3pm", reference_now=self.ref_now
        )
        self.assertEqual(res.status, "SUCCESS", msg=res.clarification_prompt or res.error_message)
        self.assertEqual(res.query.filter_building, "EB2")
        self.assertEqual(res.query.start_time, "15:00")

    # -----------------------------------------------------------------------
    # Phase 2F.8 Regression Tests — NLP Bug Fixes
    # -----------------------------------------------------------------------

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_noon_parsed_as_1200(self, mock_rec):
        """Part A1: 'at noon' must parse to start_time=12:00, not current time."""
        res = process_natural_language_request("Find a room at noon", reference_now=self.ref_now)
        self.assertEqual(res.status, "SUCCESS", msg=res.error_message or res.clarification_prompt)
        self.assertEqual(res.query.start_time, "12:00")
        self.assertEqual(res.query.end_time, "13:00")

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_midnight_parsed_as_0000(self, mock_rec):
        """Part A1: 'at midnight' must parse to start_time=00:00, not current time."""
        res = process_natural_language_request("Find a room at midnight", reference_now=self.ref_now)
        self.assertEqual(res.status, "SUCCESS", msg=res.error_message or res.clarification_prompt)
        self.assertEqual(res.query.start_time, "00:00")
        self.assertEqual(res.query.end_time, "01:00")

    def test_large_capacity_returns_error(self):
        """Part A2: capacity > 9999 must not be silently ignored — must return NEEDS_CLARIFICATION."""
        res = process_natural_language_request(
            "Find a room for 100000 students", reference_now=self.ref_now
        )
        # Must NOT silently succeed with min_capacity=0
        self.assertNotEqual(
            res.status, "SUCCESS",
            "100000 students must not silently produce a valid SUCCESS result with capacity=0."
        )
        self.assertIn(res.status, ("NEEDS_CLARIFICATION", "ERROR"))
        # Error message must mention the extracted number
        msg = res.clarification_prompt or res.error_message or ""
        self.assertTrue(
            "100000" in msg or "unreasonably large" in msg.lower() or "large" in msg.lower(),
            f"Expected mention of unreasonable capacity in message: {msg}"
        )

    def test_capacity_within_range_still_works(self):
        """Part A2: normal capacity values must still parse correctly."""
        from src.nlp_assistant import _extract_capacity
        self.assertEqual(_extract_capacity("for 40 students"), 40)
        self.assertEqual(_extract_capacity("capacity of 999"), 999)
        self.assertEqual(_extract_capacity("seats 1000"), 1000)
        self.assertEqual(_extract_capacity("for 9999 people"), 9999)

    def test_capacity_exactly_at_boundary(self):
        """Part A2: capacity of exactly 9999 is accepted; 10000 raises ValueError."""
        from src.nlp_assistant import _extract_capacity
        self.assertEqual(_extract_capacity("for 9999 students"), 9999)
        with self.assertRaises(ValueError):
            _extract_capacity("for 10000 students")

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_im_as_verb_prefix_not_building(self, mock_rec):
        """Part A4: 'im looking for a room' must NOT match the IM building."""
        res = process_natural_language_request(
            "im looking for a room", reference_now=self.ref_now
        )
        self.assertEqual(res.status, "SUCCESS", msg=res.clarification_prompt or res.error_message)
        self.assertIsNone(
            res.query.filter_building,
            "Bare 'im' as verb prefix must not set filter_building=IM."
        )
        self.assertIsNone(res.query.preferred_building)

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_im_after_preposition_matches_building(self, mock_rec):
        """Part A4: 'in IM' must still correctly identify the IM building."""
        res = process_natural_language_request(
            "Find a room in IM at 2pm", reference_now=self.ref_now
        )
        self.assertEqual(res.status, "SUCCESS", msg=res.clarification_prompt or res.error_message)
        self.assertEqual(res.query.filter_building, "IM",
                         "Explicit 'in IM' must set filter_building=IM.")

    def test_meaningless_input_returns_needs_clarification(self):
        """Part A3: meaningless/empty-of-criteria input must return NEEDS_CLARIFICATION, not SUCCESS."""
        meaningless_queries = [
            "hello",
            "asdfghjkl",
            "hi there",
            "good morning",
        ]
        for q in meaningless_queries:
            res = process_natural_language_request(q, reference_now=self.ref_now)
            self.assertIn(
                res.status, ("NEEDS_CLARIFICATION", "ERROR"),
                msg=f"Meaningless input '{q}' must not silently return SUCCESS (got {res.status})."
            )
            # Must not have produced a valid query object with today's fallback time
            if res.status == "SUCCESS":
                self.fail(f"Input '{q}' returned SUCCESS with query={res.query}.")

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_evening_slot_produces_time_coverage_warning(self, mock_rec):
        """Part B: evening slot (21:00-22:00) from '9 to 10 pm' must produce a time-of-day warning."""
        res = process_natural_language_request(
            "Find a room from 9 to 10 pm today", reference_now=self.ref_now
        )
        self.assertEqual(res.status, "SUCCESS", msg=res.error_message)
        self.assertEqual(res.query.start_time, "21:00")
        self.assertEqual(res.query.end_time, "22:00")
        # A warning about time coverage must be present
        self.assertTrue(
            any("outside" in w.lower() and ("timetable" in w.lower() or "coverage" in w.lower())
                for w in res.warnings),
            f"Expected time-of-day coverage warning, got warnings: {res.warnings}"
        )

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_early_morning_slot_produces_time_coverage_warning(self, mock_rec):
        """Part B: early-morning slot (08:00-09:00) must produce a time-of-day warning."""
        res = process_natural_language_request(
            "Find a room from 8am to 9am today", reference_now=self.ref_now
        )
        self.assertEqual(res.status, "SUCCESS", msg=res.error_message)
        self.assertEqual(res.query.start_time, "08:00")
        self.assertEqual(res.query.end_time, "09:00")
        self.assertTrue(
            any("outside" in w.lower() or "coverage" in w.lower() for w in res.warnings),
            f"Expected time-of-day coverage warning, got warnings: {res.warnings}"
        )

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_normal_slot_produces_no_time_coverage_warning(self, mock_rec):
        """Part B: a normal daytime slot (10:00-11:00) must NOT produce a time-of-day warning."""
        res = process_natural_language_request(
            "Find a room from 10 to 11 today", reference_now=self.ref_now
        )
        self.assertEqual(res.status, "SUCCESS", msg=res.error_message)
        # No time-coverage warning expected; date-coverage warnings are ok
        time_cov_warnings = [
            w for w in res.warnings
            if "timetable coverage hours" in w.lower() or "outside the timetable coverage hours" in w.lower()
        ]
        self.assertEqual(
            time_cov_warnings, [],
            f"Unexpected time-coverage warning for normal slot: {time_cov_warnings}"
        )

    # -----------------------------------------------------------------------
    # Phase 2F.9 Regression Tests — Noon Ranges, Date-vs-Capacity, IM Building
    # -----------------------------------------------------------------------

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_noon_and_midnight_time_ranges_and_standalone(self, mock_rec):
        """Phase 2F.9 (1): noon and midnight work in ranges, standalone, and with duration."""
        cases = [
            ("Find a room from 11 to noon", "11:00", "12:00"),
            ("Find a room from noon to 2 pm", "12:00", "14:00"),
            ("Find a room 11 am to noon", "11:00", "12:00"),
            ("Find a room at noon", "12:00", "13:00"),
            ("Find a room at midnight", "00:00", "01:00"),
            ("Find a room at noon for 2 hours", "12:00", "14:00"),
        ]
        for query, exp_start, exp_end in cases:
            res = process_natural_language_request(query, reference_now=self.ref_now)
            self.assertEqual(
                res.status, "SUCCESS",
                msg=f"Expected SUCCESS for '{query}', got {res.status} ({res.error_message or res.clarification_prompt})",
            )
            self.assertEqual(res.query.start_time, exp_start, msg=f"Start mismatch for '{query}'")
            self.assertEqual(res.query.end_time, exp_end, msg=f"End mismatch for '{query}'")

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_dates_after_for_not_confused_with_capacity(self, mock_rec):
        """Phase 2F.9 (2): dates following 'for' must not be extracted as student capacity."""
        cases = [
            ("find a room for 2026-12-01 from 10:00 to 11:00", "2026-12-01", "10:00", "11:00", 0),
            ("find a room for 1 dec 2026", "2026-12-01", "10:00", "11:00", 0),
            ("find a room for 15 december", "2026-12-15", "10:00", "11:00", 0),
            ("find a room for 15 december for 40 students", "2026-12-15", "10:00", "11:00", 40),
            ("find a room for 1000 students", "2026-11-18", "10:00", "11:00", 1000),
            ("find a room capacity 1500", "2026-11-18", "10:00", "11:00", 1500),
        ]
        for query, exp_date, exp_start, exp_end, exp_cap in cases:
            res = process_natural_language_request(query, reference_now=self.ref_now)
            self.assertEqual(
                res.status, "SUCCESS",
                msg=f"Expected SUCCESS for '{query}', got {res.status} ({res.error_message or res.clarification_prompt})",
            )
            self.assertEqual(res.query.date, exp_date, msg=f"Date mismatch for '{query}'")
            self.assertEqual(res.query.start_time, exp_start, msg=f"Start mismatch for '{query}'")
            self.assertEqual(res.query.end_time, exp_end, msg=f"End mismatch for '{query}'")
            self.assertEqual(res.query.min_capacity, exp_cap, msg=f"Capacity mismatch for '{query}'")

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_im_building_recognition_and_informal_im_suppression(self, mock_rec):
        """Phase 2F.9 (3): uppercase IM is recognized everywhere; informal lowercase 'im' is suppressed."""
        cases = [
            ("im looking for a room", None, None),
            ("I'm looking for a room", None, None),
            ("room IM tomorrow", "IM", None),
            ("IM-102 free tomorrow", "IM", None),
            ("Find a room in IM tomorrow", "IM", None),
            ("Find a room near IM", None, "IM"),
            ("at Management Block", "IM", None),
        ]
        for query, exp_filter, exp_pref in cases:
            res = process_natural_language_request(query, reference_now=self.ref_now)
            self.assertEqual(
                res.status, "SUCCESS",
                msg=f"Expected SUCCESS for '{query}', got {res.status} ({res.error_message or res.clarification_prompt})",
            )
            self.assertEqual(res.query.filter_building, exp_filter, msg=f"filter_building mismatch for '{query}'")
            self.assertEqual(res.query.preferred_building, exp_pref, msg=f"preferred_building mismatch for '{query}'")

    def test_informal_im_does_not_mask_unknown_building(self):
        """Phase 2F.9 (3): 'im looking for a room in LRC' must still flag unknown building LRC."""
        res = process_natural_language_request(
            "im looking for a room in LRC", reference_now=self.ref_now
        )
        self.assertEqual(res.status, "NEEDS_CLARIFICATION")
        self.assertIn("lrc", res.clarification_prompt.lower())

    @patch("src.nlp_assistant.recommend_rooms", return_value=[])
    def test_capacity_not_confused_with_time_range(self, mock_rec):
        """Time ranges after 'for' ('for 2 to 3 pm', 'for 10 to 11 am') must not become capacity."""
        res1 = process_natural_language_request("room for 2 to 3 pm", reference_now=self.ref_now)
        self.assertEqual(res1.status, "SUCCESS")
        self.assertEqual(res1.query.min_capacity, 0)
        self.assertEqual((res1.query.start_time, res1.query.end_time), ("14:00", "15:00"))

        res2 = process_natural_language_request("room for 10 to 11 am", reference_now=self.ref_now)
        self.assertEqual(res2.status, "SUCCESS")
        self.assertEqual(res2.query.min_capacity, 0)
        self.assertEqual((res2.query.start_time, res2.query.end_time), ("10:00", "11:00"))

        self.assertEqual(_extract_capacity("room for 40 students"), 40)
        self.assertEqual(_extract_capacity("room for 30"), 30)
        self.assertEqual(_extract_capacity("seats 40"), 40)


if __name__ == "__main__":
    unittest.main()

