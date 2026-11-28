"""Room Recommendation Engine.

Combines room availability, room metadata, campus building mapping, and A* shortest-path
search to recommend suitable available rooms, ranked by walking distance from a user's
preferred campus building.

Workflow::

    query = RecommendationQuery(
        preferred_building="TB",
        date="2026-08-10",
        start_time="09:00",
        end_time="10:00",
        min_capacity=30,
        required_room_type="Classroom",
        required_equipment=("AC", "Smartboard"),
    )
    results = recommend_rooms(query)
    for r in results:
        print(r.room_number, r.walking_distance, r.walking_route)

Physical Venue Alias Protection
--------------------------------
**EB-006 (IET) / IET Amphitheatre alias pair:**
    Both database records represent the same physical venue (IET Amphitheatre in EB1).
    Cross-alias conflict detection is implemented in the recommendation layer via
    ``_PHYSICAL_VENUE_ALIAS_GROUPS``. If either alias is booked in the timetable, the
    entire venue is treated as unavailable and neither alias appears in results. When the
    venue is free, only the canonical name (``IET Amphitheatre``) is returned — the
    secondary alias ``EB-006 (IET)`` is suppressed so the venue appears exactly once.
    Database records and the availability engine are not modified.

Reused Modules
--------------
- ``src.availability_engine.find_available_rooms`` – timetable conflict checking.
- ``src.astar_search.find_shortest_route``          – A* campus walking distance.
- ``src.building_mapper.get_campus_node``           – room → campus graph node.
"""

import datetime
import pathlib
import sqlite3
from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Dict, Any, Set

from src.availability_engine import find_available_rooms
from src.astar_search import find_shortest_route
from src.building_mapper import get_campus_node
from src.campus_graph import CAMPUS_BUILDINGS
from src.room_catalog import load_room_catalog, check_room_requirements

# ---------------------------------------------------------------------------
# Database path – same convention used across the project
# ---------------------------------------------------------------------------
BASE_DIR = pathlib.Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "room_finder.db"

# ---------------------------------------------------------------------------
# Valid campus graph nodes accepted as preferred building input
# ---------------------------------------------------------------------------
VALID_CAMPUS_NODES: frozenset = frozenset(CAMPUS_BUILDINGS)  # {'EB1', 'EB2', 'TB', 'IM'}

# ---------------------------------------------------------------------------
# Centralized Room Metadata, Exclusions, and Physical Venue Alias Groups
# ---------------------------------------------------------------------------
from src.room_metadata import (
    EXCLUDED_PLACEHOLDER_ROOMS as _EXCLUDED_ROOM_CODES,
    PHYSICAL_VENUE_ALIAS_GROUPS as _PHYSICAL_VENUE_ALIAS_GROUPS,
    ALIAS_TO_CANONICAL as _ALIAS_TO_CANONICAL,
)

# Maps every alias -> frozenset of all sibling aliases (including itself)
_ALIAS_TO_GROUP: Dict[str, frozenset] = {
    alias: frozenset(group)
    for group in _PHYSICAL_VENUE_ALIAS_GROUPS
    for alias in group
}


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RecommendationQuery:
    """Encapsulates all parameters for a room recommendation request.

    Attributes
    ----------
    preferred_building : Optional[str]
        Campus graph node the user is closest to / starting from.
        When provided, must be one of: 'EB1', 'EB2', 'TB', 'IM'.
        When None, a campus-wide search is performed with no A* distance calculation.
    date : str
        Target date in ``YYYY-MM-DD`` format.
    start_time : str
        Session start in ``HH:MM`` (24-hour) format.
    end_time : str
        Session end in ``HH:MM`` (24-hour) format.
    min_capacity : int
        Minimum number of seats required. Must be non-negative.
    required_room_type : Optional[str]
        Required room type (e.g. 'Classroom', 'Seminar Room', 'Computer Lab').
        Case-insensitive. ``None`` means no room-type restriction.
    required_equipment : Tuple[str, ...]
        Each item must be present in the room's equipment list.
        Case-insensitive item-by-item comparison. Empty tuple means no restriction.
    filter_building : Optional[str]
        When specified, restricts recommendations strictly to rooms whose
        canonical campus node matches this building (e.g. 'EB2').
        Must be one of: 'EB1', 'EB2', 'TB', 'IM' if provided.
        When None, rooms across all buildings are eligible.
    """
    preferred_building: Optional[str] = None
    date: str = ""
    start_time: str = ""
    end_time: str = ""
    min_capacity: int = 0
    required_room_type: Optional[str] = None
    required_equipment: Tuple[str, ...] = field(default_factory=tuple)
    filter_building: Optional[str] = None


@dataclass
class RecommendedRoom:
    """A single room recommendation result.

    Attributes
    ----------
    room_number : str
        Canonical room identifier (e.g. 'EB2-104', 'TB-109').
    building : str
        Raw database building name (preserved; never modified).
    campus_node : Optional[str]
        Campus graph node ('EB1', 'EB2', 'TB', 'IM') or ``None`` if unmapped.
    capacity : int
        Room seating capacity.
    room_type : str
        Room type classification (e.g. 'Classroom').
    equipment : str
        Raw comma-separated equipment string as stored in the database.
    walking_distance : Optional[float]
        A* shortest walking distance in metres from ``preferred_building``,
        or ``None`` for unmapped rooms.
    walking_route : Optional[List[str]]
        Ordered list of campus nodes from start to this room's building,
        or ``None`` for unmapped rooms.
    """
    room_number: str
    building: str
    campus_node: Optional[str]
    capacity: int
    room_type: str
    equipment: str
    walking_distance: Optional[float]
    walking_route: Optional[List[str]]
    warnings: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _validate_query(query: RecommendationQuery) -> None:
    """Raise ``ValueError`` for any malformed query field.

    Validates:
    - ``preferred_building`` is a known campus graph node if provided.
    - ``filter_building`` is a known campus graph node if provided.
    - ``date`` follows ``YYYY-MM-DD``.
    - ``start_time`` and ``end_time`` follow ``HH:MM`` (24-hour).
    - ``start_time`` is strictly earlier than ``end_time``.
    - ``min_capacity`` is non-negative.
    """
    if query.preferred_building is not None:
        if query.preferred_building not in VALID_CAMPUS_NODES:
            raise ValueError(
                f"Invalid preferred_building '{query.preferred_building}'. "
                f"Must be one of: {sorted(VALID_CAMPUS_NODES)}."
            )

    if query.filter_building is not None:
        if query.filter_building not in VALID_CAMPUS_NODES:
            raise ValueError(
                f"Invalid filter_building '{query.filter_building}'. "
                f"Must be one of: {sorted(VALID_CAMPUS_NODES)}."
            )

    try:
        datetime.datetime.strptime(query.date, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(
            f"Invalid date format '{query.date}'. Expected YYYY-MM-DD."
        ) from exc

    try:
        t_start = datetime.datetime.strptime(query.start_time, "%H:%M").time()
    except ValueError as exc:
        raise ValueError(
            f"Invalid start_time format '{query.start_time}'. Expected HH:MM (24-hour)."
        ) from exc

    try:
        t_end = datetime.datetime.strptime(query.end_time, "%H:%M").time()
    except ValueError as exc:
        raise ValueError(
            f"Invalid end_time format '{query.end_time}'. Expected HH:MM (24-hour)."
        ) from exc

    if t_start >= t_end:
        raise ValueError(
            f"start_time ({query.start_time}) must be strictly earlier than "
            f"end_time ({query.end_time})."
        )

    if query.min_capacity < 0:
        raise ValueError(
            f"min_capacity cannot be negative (got {query.min_capacity})."
        )


def _load_room_metadata(db_path: pathlib.Path = DB_PATH) -> Dict[str, Dict[str, Any]]:
    """Load complete, valid room metadata records from the database.

    Delegates to the shared room_catalog service layer with canonical_only=False
    to retrieve all metadata-complete room records (35 rooms).

    Preserved as a wrapper function to maintain 100% backward compatibility
    with callers and existing test suites that mock this function.
    """
    return load_room_catalog(canonical_only=False, db_path=db_path)


def _meets_requirements(
    room_meta: Dict[str, Any],
    min_capacity: int,
    required_room_type: Optional[str],
    required_equipment: Tuple[str, ...],
) -> bool:
    """Return True if the room meets all static requirements.

    Delegates to check_room_requirements in the shared room_catalog service layer.
    """
    return check_room_requirements(
        room=room_meta,
        min_capacity=min_capacity,
        required_room_type=required_room_type,
        required_equipment=required_equipment,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def recommend_rooms(
    query: RecommendationQuery,
    include_unmapped_buildings: bool = False,
    db_path: pathlib.Path = DB_PATH,
    warnings_out: Optional[List[str]] = None,
) -> List[RecommendedRoom]:
    """Find and rank available rooms for a given recommendation query.

    Steps
    -----
    A. Validate query parameters (raises ``ValueError`` on bad input).
    B. Call ``find_available_rooms()`` to get rooms free in the timetable.
    C. Enrich with metadata from the database; discard invalid/incomplete rooms.
    D. Filter by min_capacity, required_room_type, and required_equipment.
    E. Map each candidate to a campus graph node via ``get_campus_node()``.
    F. For mapped rooms, compute walking distance/route via ``find_shortest_route()``.
       For unmapped rooms: skip A* (never invent distances); include or exclude
       them based on ``include_unmapped_buildings``.
    G. Sort results deterministically:
       1. Mapped rooms before unmapped.
       2. Walking distance ascending (mapped only).
       3. Capacity ascending.
       4. Room number ascending.

    Parameters
    ----------
    query : RecommendationQuery
        All search parameters (building, date, time, capacity, type, equipment).
    include_unmapped_buildings : bool, optional
        When ``True``, unmapped rooms (campus_node=None) are appended after
        all mapped rooms. Their walking_distance and walking_route remain None.
        Default: ``False`` (unmapped rooms are excluded).
    db_path : pathlib.Path, optional
        Path to the SQLite database. Defaults to the project-standard DB_PATH.

    Returns
    -------
    List[RecommendedRoom]
        Ranked list of RecommendedRoom objects. Empty list if no rooms qualify.

    Raises
    ------
    ValueError
        For any invalid query parameter.

    Notes
    -----
    **Physical Venue Alias Protection:**
        ``EB-006 (IET)`` and ``IET Amphitheatre`` represent the same physical venue.
        Cross-alias conflict detection ensures that if either alias is booked,
        neither is recommended. When free, only the canonical name (``IET Amphitheatre``)
        is returned.
    """
    # Step A: Input validation
    _validate_query(query)

    # Step B: Availability filtering – delegate entirely to the existing engine
    available = find_available_rooms(
        date_str=query.date,
        start_time_str=query.start_time,
        end_time_str=query.end_time,
        min_capacity=0,  # capacity pre-filter done below after metadata enrichment
        db_path=db_path,
    )
    slot_warnings: List[str] = []
    for r in available:
        w = r.get("warning")
        if w and w not in slot_warnings:
            slot_warnings.append(w)
    if warnings_out is not None:
        for w in slot_warnings:
            if w and w not in warnings_out:
                warnings_out.append(w)
    raw_available_numbers: Set[str] = {r["room_number"] for r in available}

    # Step B2: Cross-alias conflict detection
    # For every alias group: if ANY member is missing from raw_available_numbers,
    # the physical venue is booked. Remove ALL members from the available set.
    blocked_rooms: Set[str] = set()
    for alias_room in raw_available_numbers:
        if alias_room in _ALIAS_TO_GROUP:
            for sibling in _ALIAS_TO_GROUP[alias_room]:
                if sibling not in raw_available_numbers:
                    blocked_rooms.update(_ALIAS_TO_GROUP[alias_room])
                    break
    available_room_numbers_set = raw_available_numbers - blocked_rooms

    # Step B3: Deduplication to canonical name
    # Of all aliases that remain available, retain only the canonical name.
    # Non-canonical aliases are discarded so the physical venue appears at most once.
    canonical_seen: Set[str] = set()
    deduplicated_rooms: Set[str] = set()
    for room_num in available_room_numbers_set:
        canonical = _ALIAS_TO_CANONICAL.get(room_num, room_num)
        if canonical not in canonical_seen:
            canonical_seen.add(canonical)
            deduplicated_rooms.add(canonical)

    available_room_numbers: frozenset = frozenset(deduplicated_rooms)

    # Step C: Metadata enrichment – load validated room records
    metadata = _load_room_metadata(db_path)

    # Step D: Requirement filtering
    candidates: List[Dict[str, Any]] = []
    for room_num, room_meta in metadata.items():
        if room_num not in available_room_numbers:
            continue
        if not _meets_requirements(
            room_meta,
            query.min_capacity,
            query.required_room_type,
            query.required_equipment,
        ):
            continue
        candidates.append(room_meta)

    # Steps E & F: Building mapping and A* distance computation
    mapped_results: List[RecommendedRoom] = []
    unmapped_results: List[RecommendedRoom] = []

    for room_meta in candidates:
        campus_node = get_campus_node(room_meta["room_number"], room_meta["building"])

        # If filter_building is specified, only include rooms matching that canonical node
        if query.filter_building is not None and campus_node != query.filter_building:
            continue

        if campus_node is not None:
            # Mapped room: compute A* walking distance only if preferred_building is specified
            if query.preferred_building is not None:
                route_result = find_shortest_route(query.preferred_building, campus_node)
                dist: Optional[float] = route_result["total_distance"]
                route: Optional[List[str]] = route_result["path"]
            else:
                dist = None
                route = None

            mapped_results.append(RecommendedRoom(
                room_number=room_meta["room_number"],
                building=room_meta["building"],
                campus_node=campus_node,
                capacity=room_meta["capacity"],
                room_type=room_meta["room_type"],
                equipment=room_meta["equipment_raw"],
                walking_distance=dist,
                walking_route=route,
                warnings=list(slot_warnings),
            ))
        else:
            # Unmapped room: never invent distance or route
            unmapped_results.append(RecommendedRoom(
                room_number=room_meta["room_number"],
                building=room_meta["building"],
                campus_node=None,
                capacity=room_meta["capacity"],
                room_type=room_meta["room_type"],
                equipment=room_meta["equipment_raw"],
                walking_distance=None,
                walking_route=None,
                warnings=list(slot_warnings),
            ))

    # Step G: Deterministic ranking
    if query.preferred_building is not None:
        # Distance-ranked: ascending (distance, capacity, room_number)
        mapped_results.sort(
            key=lambda r: (r.walking_distance, r.capacity, r.room_number)
        )
    else:
        # Campus-wide search without preferred building: no distance bias
        mapped_results.sort(
            key=lambda r: (r.capacity, r.room_number)
        )

    # Unmapped rooms (if included): ascending (capacity, room_number)
    unmapped_results.sort(key=lambda r: (r.capacity, r.room_number))

    if include_unmapped_buildings:
        return mapped_results + unmapped_results
    return mapped_results

