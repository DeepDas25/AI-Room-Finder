"""Centralized Room Metadata, Exclusions, and Physical Venue Aliases.

This module provides a single source of truth for:
1. Placeholder and non-physical room codes that must never be presented as valid
   available rooms or assigned to sessions.
2. Physical venue aliases (e.g., 'EB-006 (IET)' vs 'IET Amphitheatre') so all
   backend modules consistently treat co-referent identifiers as one venue.
3. Lightweight helper functions for canonical alias resolution and group lookup.
"""

from typing import Dict, FrozenSet, Tuple


# ---------------------------------------------------------------------------
# Canonical excluded room codes.
# These codes represent combined notations, invalid strings, unapproved aliases,
# or placeholder markers from timetable PDFs that are not physical rooms.
# ---------------------------------------------------------------------------
EXCLUDED_PLACEHOLDER_ROOMS: FrozenSet[str] = frozenset({
    "EB1-1",
    "EB1-2",
    "EB2-2",
    "EB2-4",
    "IET Amphi / IM Amphi",
    "TB-102/108",
    "TB-102/112",
    "TB- 109",           # Spaced alias/duplicate – excluded permanently
    "Unassigned",
    "Unspecified / TBD",
})


# ---------------------------------------------------------------------------
# Physical venue alias groups.
# Each tuple lists identifiers that refer to the same physical room.
# Element [0] is the canonical display name used in recommendation and solver results.
# ---------------------------------------------------------------------------
PHYSICAL_VENUE_ALIAS_GROUPS: Tuple[Tuple[str, ...], ...] = (
    ("IET Amphitheatre", "EB-006 (IET)"),
)

# Direct lookup: alias -> canonical room_number
ALIAS_TO_CANONICAL: Dict[str, str] = {
    alias: group[0]
    for group in PHYSICAL_VENUE_ALIAS_GROUPS
    for alias in group
}

# Non-canonical aliases mapping strictly to their canonical target:
# e.g., {'EB-006 (IET)': 'IET Amphitheatre'}
PHYSICAL_ALIASES_MAP: Dict[str, str] = {
    alias: group[0]
    for group in PHYSICAL_VENUE_ALIAS_GROUPS
    for alias in group[1:]
}

# Canonical name -> set of all sibling alias names (excluding canonical itself)
CANONICAL_TO_ALIASES: Dict[str, FrozenSet[str]] = {
    group[0]: frozenset(group[1:])
    for group in PHYSICAL_VENUE_ALIAS_GROUPS
}


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------

def get_canonical_room_name(room_number: str) -> str:
    """Return the canonical physical room name for a given room code.
    
    If the code is an alias (e.g. 'EB-006 (IET)'), returns 'IET Amphitheatre'.
    Otherwise returns the room_number unchanged.
    """
    return ALIAS_TO_CANONICAL.get(room_number, room_number)


def get_venue_aliases(room_number: str) -> FrozenSet[str]:
    """Return all known alias names for a given canonical room.
    
    If room_number is not a canonical venue with aliases, returns an empty frozenset.
    """
    return CANONICAL_TO_ALIASES.get(room_number, frozenset())


def is_placeholder_room(room_number: str) -> bool:
    """Return True if room_number is a recognized non-physical or placeholder code."""
    return room_number in EXCLUDED_PLACEHOLDER_ROOMS
