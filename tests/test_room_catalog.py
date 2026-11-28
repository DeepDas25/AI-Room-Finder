"""Unit tests for the Room Catalog Service Layer (src/room_catalog.py).

Test-isolation note (Phase 2C):
    The first two test classes (TestRoomCatalog, TestRoomCatalogTempDB) use
    the production database (data/room_finder.db) in read-only mode.  The
    count assertions (34 canonical / 35 total) are intentionally coupled to
    the Phase 2 production dataset and serve as regression guards.
    TestRoomCatalogTempDB creates a fully isolated temporary database for
    structural and requirement tests; no writes touch the production database.
"""

import pathlib
import sys
import tempfile
import unittest

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src.database import DEFAULT_DB_PATH, init_database, get_connection
from src.room_metadata import EXCLUDED_PLACEHOLDER_ROOMS
from src.room_catalog import (
    load_room_catalog,
    get_room,
    check_room_requirements,
)


class TestRoomCatalog(unittest.TestCase):
    """Test suite for Room Catalog functions."""

    @classmethod
    def setUpClass(cls):
        """Create an isolated temporary SQLite database fixture for structural and lookup tests."""
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.fixture_db = pathlib.Path(cls.tmpdir.name) / "fixture_catalog.db"
        init_database(cls.fixture_db)
        conn = get_connection(cls.fixture_db)
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO rooms (room_number, building, capacity, room_type, equipment)
            VALUES
                ('EB1-101', 'Engineering Block 1', 50, 'Classroom', 'AC, Projector'),
                ('EB-006 (IET)', 'Engineering Block 1', 100, 'Seminar Room', 'AC, Smartboard'),
                ('IET Amphitheatre', 'Engineering Block 1', 100, 'Seminar Room', 'AC, Smartboard'),
                ('BYOD', 'Technology Block', 60, 'Computer Lab', 'Computers, AC, Projector'),
                ('EB1-1', 'Engineering Block 1', NULL, NULL, NULL),
                ('Unassigned', 'Unknown', 0, 'Classroom', 'None')
        """)
        conn.commit()
        conn.close()

    @classmethod
    def tearDownClass(cls):
        cls.tmpdir.cleanup()

    def test_canonical_catalog_count_is_34(self):
        """Canonical catalog (canonical_only=True) must return exactly 34 physical venues.
        
        Intentional production-data regression guard: validates live database integrity.
        """
        catalog = load_room_catalog(canonical_only=True)
        self.assertEqual(len(catalog), 34)
        # Canonical IET Amphitheatre must be present, secondary alias EB-006 (IET) excluded
        self.assertIn("IET Amphitheatre", catalog)
        self.assertNotIn("EB-006 (IET)", catalog)

    def test_metadata_complete_catalog_count_is_35(self):
        """Full metadata catalog (canonical_only=False) must return exactly 35 records.
        
        Intentional production-data regression guard: validates live database integrity.
        """
        catalog = load_room_catalog(canonical_only=False)
        self.assertEqual(len(catalog), 35)
        # Both records must be present in the complete metadata catalog
        self.assertIn("IET Amphitheatre", catalog)
        self.assertIn("EB-006 (IET)", catalog)

    def test_placeholder_rooms_excluded(self):
        """None of the known placeholder or non-physical codes should ever be in the catalog."""
        for canonical_only in [True, False]:
            catalog = load_room_catalog(canonical_only=canonical_only, db_path=self.fixture_db)
            for placeholder in EXCLUDED_PLACEHOLDER_ROOMS:
                self.assertNotIn(
                    placeholder,
                    catalog,
                    f"Placeholder '{placeholder}' unexpectedly found in catalog (canonical_only={canonical_only}).",
                )

    def test_dictionary_structure_and_types(self):
        """Each catalog entry must contain all required keys with exact types."""
        catalog = load_room_catalog(canonical_only=False, db_path=self.fixture_db)
        for room_num, room in catalog.items():
            self.assertIsInstance(room["room_id"], int)
            self.assertIsInstance(room["room_number"], str)
            self.assertEqual(room["room_number"], room_num)
            self.assertIsInstance(room["building"], str)
            self.assertIsInstance(room["capacity"], int)
            self.assertGreater(room["capacity"], 0)
            self.assertIsInstance(room["room_type"], str)
            self.assertTrue(len(room["room_type"]) > 0)
            self.assertIsInstance(room["equipment_raw"], str)
            self.assertTrue(len(room["equipment_raw"]) > 0)
            self.assertIsInstance(room["equipment_set"], set)
            self.assertIsInstance(room["equipment_items"], set)
            # Both keys must reference the exact same parsed set
            self.assertIs(room["equipment_set"], room["equipment_items"])

    def test_equipment_normalization(self):
        """Equipment must be parsed into lowercase trimmed items without empty entries."""
        catalog = load_room_catalog(canonical_only=False, db_path=self.fixture_db)
        byod = catalog.get("BYOD")
        self.assertIsNotNone(byod)
        # All items in set must be non-empty and lowercase
        for item in byod["equipment_set"]:
            self.assertEqual(item, item.lower())
            self.assertEqual(item, item.strip())
            self.assertTrue(len(item) > 0)
        # BYOD has computers, ac, projector, etc.
        self.assertIn("computers", byod["equipment_set"])

    def test_get_room_direct_lookup(self):
        """get_room retrieves exact room records when present."""
        room = get_room("EB1-101", db_path=self.fixture_db)
        self.assertIsNotNone(room)
        self.assertEqual(room["room_number"], "EB1-101")
        self.assertEqual(room["room_type"], "Classroom")

        # Non-existent or placeholder returns None
        self.assertIsNone(get_room("NON_EXISTENT_ROOM", db_path=self.fixture_db))
        self.assertIsNone(get_room("EB1-1", db_path=self.fixture_db))  # placeholder
        self.assertIsNone(get_room("", db_path=self.fixture_db))
        self.assertIsNone(get_room("   ", db_path=self.fixture_db))

    def test_get_room_alias_resolution(self):
        """get_room respects resolve_alias flag for co-referent venues."""
        # Without alias resolution: returns the exact record for 'EB-006 (IET)'
        direct = get_room("EB-006 (IET)", resolve_alias=False, db_path=self.fixture_db)
        self.assertIsNotNone(direct)
        self.assertEqual(direct["room_number"], "EB-006 (IET)")

        # With alias resolution: resolves to canonical 'IET Amphitheatre'
        resolved = get_room("EB-006 (IET)", resolve_alias=True, db_path=self.fixture_db)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["room_number"], "IET Amphitheatre")

        # Whitespace stripping
        spaced = get_room("  EB-006 (IET)  ", resolve_alias=True, db_path=self.fixture_db)
        self.assertIsNotNone(spaced)
        self.assertEqual(spaced["room_number"], "IET Amphitheatre")

    def test_check_room_requirements_capacity(self):
        """Capacity filtering checks strictly greater-than-or-equal."""
        room = {
            "capacity": 60,
            "room_type": "Classroom",
            "equipment_set": {"ac", "projector"},
        }
        self.assertTrue(check_room_requirements(room, min_capacity=50))
        self.assertTrue(check_room_requirements(room, min_capacity=60))
        self.assertFalse(check_room_requirements(room, min_capacity=70))

    def test_check_room_requirements_room_type(self):
        """Room type matching is case-insensitive."""
        room = {
            "capacity": 60,
            "room_type": "Classroom",
            "equipment_set": {"ac", "projector"},
        }
        self.assertTrue(check_room_requirements(room, required_room_type="Classroom"))
        self.assertTrue(check_room_requirements(room, required_room_type="classroom"))
        self.assertTrue(check_room_requirements(room, required_room_type=" CLASSROOM "))
        self.assertFalse(check_room_requirements(room, required_room_type="Computer Lab"))
        # None matches any type
        self.assertTrue(check_room_requirements(room, required_room_type=None))

    def test_check_room_requirements_equipment(self):
        """Each required equipment item must be present in the room's equipment set."""
        room = {
            "capacity": 80,
            "room_type": "Seminar Room",
            "equipment_set": {"ac", "smartboard", "wi-fi", "projector"},
        }
        self.assertTrue(check_room_requirements(room, required_equipment=("AC",)))
        self.assertTrue(check_room_requirements(room, required_equipment=("ac", "Smartboard")))
        self.assertTrue(check_room_requirements(room, required_equipment=("wi-fi", "PROJECTOR")))
        self.assertFalse(check_room_requirements(room, required_equipment=("Computers",)))
        self.assertFalse(check_room_requirements(room, required_equipment=("AC", "Computers")))

    def test_custom_database_path_support(self):
        """load_room_catalog and get_room work correctly with an isolated custom database."""
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_db = pathlib.Path(tmpdir) / "test_catalog.db"
            init_database(temp_db)

            # Insert custom test rooms
            conn = get_connection(temp_db)
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO rooms (room_number, building, capacity, room_type, equipment)
                VALUES 
                    ('TEST-101', 'Test Block', 40, 'Classroom', 'AC, Projector'),
                    ('TEST-102', 'Test Block', 60, 'Computer Lab', 'Computers, AC'),
                    ('EB1-1', 'Test Block', NULL, NULL, NULL)
            """)
            conn.commit()
            conn.close()

            # Load catalog from custom db
            custom_catalog = load_room_catalog(canonical_only=True, db_path=temp_db)
            self.assertEqual(len(custom_catalog), 2)
            self.assertIn("TEST-101", custom_catalog)
            self.assertIn("TEST-102", custom_catalog)
            self.assertNotIn("EB1-1", custom_catalog)

            # Lookup from custom db
            room = get_room("TEST-101", db_path=temp_db)
            self.assertIsNotNone(room)
            self.assertEqual(room["capacity"], 40)
            self.assertIn("projector", room["equipment_set"])


if __name__ == "__main__":
    unittest.main()
