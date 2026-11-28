"""Room Catalog Service Layer.

Provides centralized access to room metadata, canonical inventory resolution,
static requirement matching, timetable coverage checks, and data-quality
disclosure across the application.
"""

import datetime
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, Set, List

from src.database import get_connection, DEFAULT_DB_PATH
from src.room_metadata import (
    EXCLUDED_PLACEHOLDER_ROOMS,
    PHYSICAL_ALIASES_MAP,
    get_canonical_room_name,
)

# ---------------------------------------------------------------------------
# Timetable coverage period (semester Aug 3 – Dec 15, 2026)
# ---------------------------------------------------------------------------

TIMETABLE_START: datetime.date = datetime.date(2026, 8, 3)
TIMETABLE_END: datetime.date = datetime.date(2026, 12, 15)

# ---------------------------------------------------------------------------
# Placeholder rooms that appear in timetable_entries but are never physical
# venues.  Availability queries against these codes silently miss conflicts
# for the real rooms they represent.
# ---------------------------------------------------------------------------

# Exact entry counts verified from production DB (Phase 2C audit, 2026-11-28).
PLACEHOLDER_TIMETABLE_COUNTS: Dict[str, int] = {
    "TB-102/108": 26,
    "TB-102/112": 13,
    "EB2-4":      11,
    "Unassigned":  9,
    "EB1-2":       8,
    "EB1-1":       7,
    "EB2-2":       5,
    "TB- 109":     1,
}

# ---------------------------------------------------------------------------
# Unmapped computer labs (no campus graph node — cannot be distance-ranked)
# ---------------------------------------------------------------------------

UNMAPPED_COMPUTER_LABS: Tuple[str, ...] = ("LRC002", "LRC007")


def check_date_coverage(date_str: str) -> Optional[str]:
    """Return a human-readable warning if ``date_str`` is outside timetable coverage.

    The production timetable covers **2026-08-03 to 2026-12-15** (Semester 5,
    academic year 2026-27).  Queries for dates outside this window will find no
    conflicts in ``timetable_entries`` and will therefore report every room as
    available — which is misleading rather than accurate.

    Args:
        date_str: ISO-format date string ``YYYY-MM-DD``.

    Returns:
        A warning string if the date is outside the coverage period, or
        ``None`` if the date is within range (or cannot be parsed — invalid
        dates are left for the caller to handle separately).
    """
    try:
        d = datetime.date.fromisoformat(date_str)
    except (ValueError, TypeError):
        return None  # unparseable dates: let callers handle validation

    if d < TIMETABLE_START or d > TIMETABLE_END:
        return (
            f"Date {date_str} is outside the timetable coverage period "
            f"({TIMETABLE_START} to {TIMETABLE_END}). "
            "No conflict data exists for this date; all rooms will appear available."
        )
    return None


# ---------------------------------------------------------------------------
# Timetable time-of-day coverage (09:00–16:50)
# ---------------------------------------------------------------------------

TIMETABLE_FIRST_START: datetime.time = datetime.time(9, 0)
TIMETABLE_LAST_END: datetime.time = datetime.time(16, 50)


def check_time_coverage(start_time_str: str, end_time_str: str) -> Optional[str]:
    """Return a human-readable warning if the requested slot is outside timetable hours.

    The production timetable records classes between **09:00 and 16:50**.
    Requests for slots that begin before 09:00 or end after 16:50 will find no
    conflicts in ``timetable_entries`` for that portion of the slot and will
    therefore report rooms as available even if they are actually occupied.

    Args:
        start_time_str: 24-hour ``HH:MM`` string.
        end_time_str: 24-hour ``HH:MM`` string.

    Returns:
        A warning string if any part of the slot is outside timetable hours,
        or ``None`` if the slot is entirely within covered hours (or cannot be
        parsed — parsing errors are left for the caller to handle separately).
    """
    try:
        start = datetime.time.fromisoformat(start_time_str)
        end = datetime.time.fromisoformat(end_time_str)
    except (ValueError, TypeError):
        return None  # unparseable times: let callers handle validation

    entirely_before = end <= TIMETABLE_FIRST_START
    entirely_after = start >= TIMETABLE_LAST_END
    if entirely_before or entirely_after:
        return (
            f"The requested time slot ({start_time_str}–{end_time_str}) is entirely outside "
            f"the timetable coverage hours ({TIMETABLE_FIRST_START.strftime('%H:%M')}–"
            f"{TIMETABLE_LAST_END.strftime('%H:%M')}). "
            "No conflict data exists for this period; all rooms will appear available."
        )

    if start < TIMETABLE_FIRST_START or end > TIMETABLE_LAST_END:
        return (
            f"The requested time slot ({start_time_str}–{end_time_str}) extends outside "
            f"the timetable coverage hours ({TIMETABLE_FIRST_START.strftime('%H:%M')}–"
            f"{TIMETABLE_LAST_END.strftime('%H:%M')}). "
            "Availability outside these hours may not reflect actual room use."
        )

    return None


def get_data_coverage() -> Dict[str, Any]:
    """Return a snapshot of known data-quality limitations.

    This function documents **static** limitations that are built into the
    production dataset and cannot be resolved at query time:

    - **placeholder_entries**: Timetable entries recorded against non-physical
      room codes (e.g. ``TB-102/108``, ``EB1-1``, ``Unassigned``).  Conflicts
      for these codes are **not** propagated to any physical room, so the ~80
      affected sessions appear as "free" time for the rooms they actually
      occupied.
    - **unmapped_computer_labs**: Rooms that exist in the room catalog but
      have no campus-graph node and therefore cannot be distance-ranked.
    - **timetable_period**: The inclusive date range covered by the timetable.

    Returns:
        Dict with keys:
        - ``"placeholder_entry_total"`` (int): Total entries on placeholder codes.
        - ``"placeholder_entry_counts"`` (Dict[str, int]): Per-code breakdown.
        - ``"unmapped_computer_labs"`` (Tuple[str, ...]): LRC room codes.
        - ``"timetable_start"`` (datetime.date): First covered date.
        - ``"timetable_end"`` (datetime.date): Last covered date.
    """
    return {
        "placeholder_entry_total": sum(PLACEHOLDER_TIMETABLE_COUNTS.values()),
        "placeholder_entry_counts": dict(PLACEHOLDER_TIMETABLE_COUNTS),
        "unmapped_computer_labs": UNMAPPED_COMPUTER_LABS,
        "timetable_start": TIMETABLE_START,
        "timetable_end": TIMETABLE_END,
    }


def load_room_catalog(
    canonical_only: bool = True,
    db_path: Optional[Path] = None,
) -> Dict[str, Dict[str, Any]]:
    """Load complete, validated room metadata from SQLite.

    Args:
        canonical_only: If True, excludes non-canonical aliases (e.g. 'EB-006 (IET)'),
                        returning exactly the 34 canonical physical venues.
                        If False, includes valid aliases with complete metadata,
                        returning all 35 metadata-complete records.
        db_path: Path to SQLite database. Defaults to DEFAULT_DB_PATH.

    Returns:
        Dict[str, Dict[str, Any]]: Mapping of room_number -> room metadata dict.
    """
    path = db_path if db_path is not None else DEFAULT_DB_PATH
    excluded = set(EXCLUDED_PLACEHOLDER_ROOMS)
    if canonical_only:
        excluded |= set(PHYSICAL_ALIASES_MAP.keys())

    conn = get_connection(path)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT room_id, room_number, building, capacity, room_type, equipment
            FROM rooms
            WHERE capacity IS NOT NULL
              AND room_type IS NOT NULL
              AND equipment IS NOT NULL
        """)
        catalog: Dict[str, Dict[str, Any]] = {}
        for row in cur.fetchall():
            room_num = (row["room_number"] or "").strip()
            room_type = (row["room_type"] or "").strip()
            raw_eq = (row["equipment"] or "").strip()
            cap = row["capacity"]

            # Filter out empty codes or excluded/placeholder rooms
            if not room_num or room_num in excluded:
                continue
            if not room_type or not raw_eq:
                continue
            if not isinstance(cap, int) or cap <= 0:
                continue

            # Parse comma-separated equipment into a normalized lower-case set
            equipment_set: Set[str] = {
                eq.strip().lower() for eq in raw_eq.split(",") if eq.strip()
            }
            if not equipment_set:
                continue

            catalog[room_num] = {
                "room_id": row["room_id"],
                "room_number": room_num,
                "building": row["building"],
                "capacity": cap,
                "room_type": room_type,
                "equipment_raw": raw_eq,
                "equipment_set": equipment_set,
                "equipment_items": equipment_set,  # alias for 100% backward compatibility
            }
        return catalog
    finally:
        conn.close()


def get_room(
    room_number: str,
    db_path: Optional[Path] = None,
    resolve_alias: bool = False,
) -> Optional[Dict[str, Any]]:
    """Retrieve metadata for a specific room code.

    Args:
        room_number: The room identifier (e.g. 'EB2-104', 'EB-006 (IET)').
        db_path: Optional custom database path.
        resolve_alias: If True, resolves alias codes to their canonical name
                       (e.g. 'EB-006 (IET)' -> 'IET Amphitheatre') before lookup.
                       If False (default), looks up the exact room_number.

    Returns:
        Optional[Dict[str, Any]]: Room metadata dict or None if not found/invalid.
    """
    clean_num = (room_number or "").strip()
    if not clean_num:
        return None

    target = get_canonical_room_name(clean_num) if resolve_alias else clean_num
    catalog = load_room_catalog(canonical_only=False, db_path=db_path)
    return catalog.get(target)


def check_room_requirements(
    room: Dict[str, Any],
    min_capacity: int = 0,
    required_room_type: Optional[str] = None,
    required_equipment: Tuple[str, ...] = (),
) -> bool:
    """Check if a room satisfies capacity, room type, and equipment requirements.

    Args:
        room: Room metadata dictionary (must contain 'capacity', 'room_type', and 'equipment_set' or 'equipment_items').
        min_capacity: Minimum seats required.
        required_room_type: Optional case-insensitive room type string.
        required_equipment: Tuple of equipment items that must all be present.

    Returns:
        bool: True if all requirements are satisfied, False otherwise.
    """
    if room["capacity"] < min_capacity:
        return False

    if required_room_type is not None:
        if room["room_type"].lower() != required_room_type.strip().lower():
            return False

    eq_set = room.get("equipment_set") or room.get("equipment_items") or set()
    for item in required_equipment:
        if item.strip().lower() not in eq_set:
            return False

    return True
