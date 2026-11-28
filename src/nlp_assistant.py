"""Natural Language Search Assistant.

Parses plain-English room requests, extracts structured parameters,
validates constraints, and invokes the recommendation engine.

Public Functions:
- ``process_natural_language_request(user_input, reference_now=None, include_unmapped_buildings=False)``

Behaviors Supported:
A. General search ("Find an empty room now") -> all buildings, current time to +60m.
B. Specific building ("Find an empty room in EB2") -> filter_building="EB2".
C. Ambiguous building ("Find an empty room in this building") -> NEEDS_CLARIFICATION.
D. Nearby search ("Find an empty room near EB2") -> preferred_building="EB2", all buildings.
E. Detailed search -> room type, capacity, date, times, equipment.
"""

from dataclasses import dataclass, field
import datetime
import re
from typing import Optional, List, Dict, Any, Tuple

from src.room_recommender import (
    RecommendationQuery,
    RecommendedRoom,
    recommend_rooms,
    VALID_CAMPUS_NODES,
)
from src.room_catalog import (
    check_date_coverage,
    check_time_coverage,
    get_data_coverage,
    UNMAPPED_COMPUTER_LABS,
)


@dataclass
class NLPResponse:
    """Standardized response from the Natural Language Search Assistant."""
    status: str                                       # "SUCCESS", "NEEDS_CLARIFICATION", "ERROR"
    query: Optional[RecommendationQuery] = None
    recommendations: List[RecommendedRoom] = field(default_factory=list)
    clarification_prompt: Optional[str] = None
    options: List[str] = field(default_factory=list)
    parsed_slots: Dict[str, Any] = field(default_factory=dict)
    error_message: Optional[str] = None
    warnings: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Regular Expressions and Synonyms
# ---------------------------------------------------------------------------

_AMBIGUOUS_BUILDING_PATTERN = re.compile(
    r"\b(?:in\s+this\s+building|this\s+building|in\s+here|here|my\s+building|current\s+building)\b",
    re.IGNORECASE,
)

_BUILDING_PATTERNS = [
    ("EB1", re.compile(r"\b(?:eb\s*[-]?\s*1|engineering\s+block\s*[-]?\s*1|eb\s+1|iet\s+amphi(?:theatre)?)\b", re.IGNORECASE)),
    ("EB2", re.compile(r"\b(?:eb\s*[-]?\s*2|engineering\s+block\s*[-]?\s*2|eb\s+2|aic|atal\s+incubation\s+centre)\b", re.IGNORECASE)),
    ("TB", re.compile(r"\b(?:tb|tech\s+block|technology\s+block|cs\s+labs?|computer\s+science\s+labs?|byod)\b", re.IGNORECASE)),
    ("IM", re.compile(r"\b(?:im|management\s+block|institute\s+of\s+management|im\s+amphi(?:theatre)?)\b", re.IGNORECASE)),
]

_BUILDING_STOPWORDS = {
    "this", "here", "my", "the", "a", "an", "room", "rooms", "classroom", "classrooms",
    "lab", "labs", "seminar", "morning", "afternoon", "evening", "night", "today",
    "tomorrow", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
    "sunday", "mon", "tue", "wed", "thu", "fri", "sat", "sun", "january", "february",
    "march", "april", "may", "june", "july", "august", "september", "october",
    "november", "december", "hours", "hour", "hrs", "hr", "mins", "minutes", "min",
    "advance", "total", "seats", "students", "people", "capacity", "am", "pm", "now",
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
    "there", "any", "some", "our", "all", "campus",
}

_NEARBY_TRIGGER_PATTERN = re.compile(
    r"\b(?:near|around|close\s+to|nearby|next\s+to|adjacent\s+to)\b",
    re.IGNORECASE,
)

_ROOM_TYPE_PATTERNS = [
    ("Computer Lab", re.compile(r"\b(?:computer\s+labs?|comp\s+labs?|pc\s+labs?|systems?\s+labs?|labs?)\b", re.IGNORECASE)),
    ("Seminar Room", re.compile(r"\b(?:seminar\s+rooms?|seminar\s+halls?|conference\s+rooms?)\b", re.IGNORECASE)),
    ("Classroom", re.compile(r"\b(?:classrooms?|class\s*rooms?|lecture\s+halls?|lecture\s+rooms?|class)\b", re.IGNORECASE)),
]

_EQUIPMENT_PATTERNS = [
    ("Smartboard", re.compile(r"\b(?:smartboard|smart\s*board|interactive\s+board)\b", re.IGNORECASE)),
    ("Projector", re.compile(r"\b(?:projector|screen)\b", re.IGNORECASE)),
    ("Computers", re.compile(r"\b(?:computers?|pcs?|systems?|laptops?)\b", re.IGNORECASE)),
    ("AC", re.compile(r"\b(?:ac|a/c|air\s*condition(?:er|ing)?)\b", re.IGNORECASE)),
    ("Wi-Fi", re.compile(r"\b(?:wi-?fi|wifi|internet|wireless)\b", re.IGNORECASE)),
    ("Power sockets", re.compile(r"\b(?:power\s*sockets?|charging\s*points?|sockets?|power\s*outlets?|outlets?)\b", re.IGNORECASE)),
]

_WEEKDAYS = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}

_MONTHS = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}


# ---------------------------------------------------------------------------
# Slot Extraction Helpers
# ---------------------------------------------------------------------------

def _check_ambiguity(text: str) -> bool:
    """Return True if user asks for 'this building' or 'here' without naming a building."""
    if _AMBIGUOUS_BUILDING_PATTERN.search(text):
        for _, pat in _BUILDING_PATTERNS:
            if pat.search(text):
                return False
        return True
    return False


def _extract_buildings(text: str) -> Tuple[Optional[str], Optional[str]]:
    """Extract (filter_building, preferred_building) from text.

    Special case: the token ``im`` (bare, case-insensitive, 2 characters) is
    only recognised as the IM building when it is explicitly preceded by a
    preposition (in, at, near, around, etc.) within 20 characters.  Without this
    guard, verb phrases such as *"im looking for a room"* (informal spelling of
    "I'm") falsely trigger an IM building match.
    """
    _IM_PREPOSITION = re.compile(
        r"\b(?:in|at|near|around|close\s+to|next\s+to|adjacent\s+to)\s*$",
        re.IGNORECASE,
    )

    identified: List[Tuple[str, int, int]] = []
    for code, pat in _BUILDING_PATTERNS:
        for m in pat.finditer(text):
            matched_text = m.group(0)
            # Suppress bare 'im' matches that are not preceded by a preposition.
            if code == "IM" and matched_text.lower() == "im":
                preceding_20 = text[max(0, m.start() - 20):m.start()]
                if not _IM_PREPOSITION.search(preceding_20):
                    continue
            identified.append((code, m.start(), m.end()))

    if not identified:
        return None, None

    identified.sort(key=lambda x: x[1])

    filter_bldg = None
    pref_bldg = None

    for code, start, _ in identified:
        preceding = text[max(0, start - 25):start]
        if _NEARBY_TRIGGER_PATTERN.search(preceding):
            if pref_bldg is None:
                pref_bldg = code
        else:
            if filter_bldg is None:
                filter_bldg = code

    return filter_bldg, pref_bldg


def _check_unrecognized_building(text: str) -> Optional[str]:
    """Detect explicitly mentioned building/venue that is not a recognized campus node.

    Returns the unrecognized building name if detected, or None.
    """
    clean = text.lower()
    for _, pat in _BUILDING_PATTERNS:
        if pat.search(clean):
            return None

    # 1. Explicit unmapped campus venues like LRC / Library
    lrc_match = re.search(r"\b(lrc|learning\s+resource\s+cent(?:re|er)|library)\b", clean)
    if lrc_match:
        token = lrc_match.group(1)
        return "LRC" if token == "lrc" else token.title()

    # 2. Named building or block: e.g. "management building", "science block", "admin building"
    named_bldg = re.search(
        r"\b(?!(?:this|current|my)\s+)([a-z0-9_-]+(?:\s+[a-z0-9_-]+)?\s+(?:building|block|complex))\b",
        clean,
    )
    if named_bldg:
        bldg_name = named_bldg.group(1).strip()
        bldg_name = re.sub(r"^(?:in|at|near|around|close\s+to|next\s+to)\s+(?:the\s+)?", "", bldg_name)
        if not any(pat.search(bldg_name) for _, pat in _BUILDING_PATTERNS):
            return bldg_name

    # 3. Preposition + candidate building token: e.g. "in LRC", "in Admin", "at Library"
    for prep_match in re.finditer(
        r"\b(?:in|at|near|around|close\s+to|next\s+to)\s+(?:the\s+)?([a-z0-9_:-]+)\b",
        clean,
    ):
        token = prep_match.group(1)
        if token in _BUILDING_STOPWORDS or token.isdigit():
            continue
        # Skip time tokens (e.g. "3pm", "9am", "10:30am", "14:00", "noon", "midnight")
        if token in {"noon", "midnight"} or re.fullmatch(r"\d{1,2}(?::\d{2})?(?:am|pm)?", token):
            continue
        # Skip date fragments and ordinals (e.g. "2026-12-01", "12-01", "12th")
        if re.fullmatch(r"\d{1,4}(?:[-/]\d{1,2}){1,2}", token) or re.fullmatch(r"\d{1,2}(?:st|nd|rd|th)", token):
            continue
        # Skip deictic location pronouns (e.g. "near me", "around us")
        if token in {"me", "us"}:
            continue
        if not any(pat.search(token) for _, pat in _BUILDING_PATTERNS):
            return token.upper() if len(token) <= 4 else token.title()

    return None



def _extract_capacity(text: str) -> int:
    """Extract minimum capacity required. Default is 0.

    Returns:
        int: Extracted capacity (0 if none found).

    Raises:
        ValueError: If the requested capacity is unreasonably large (> 9999).
    """
    _MAX_REASONABLE_CAPACITY = 9999

    pat_for = re.search(
        r"\b(?:for|capacity(?:\s+of)?|seats?|holds?|at\s+least|min(?:imum)?)\s*(\d+)\b(?!\s*(?:hours?|hrs?|minutes?|mins?|am|pm|:))",
        text,
        re.IGNORECASE,
    )
    if pat_for:
        val = int(pat_for.group(1))
        if val > _MAX_REASONABLE_CAPACITY:
            raise ValueError(
                f"Requested capacity {val} is unreasonably large. "
                "Campus rooms seat at most a few hundred people. "
                "Please check the number and try again."
            )
        return val

    pat_students = re.search(
        r"\b(\d+)\s*(?:students?|people|seats?|attendees?|persons?)\b",
        text,
        re.IGNORECASE,
    )
    if pat_students:
        val = int(pat_students.group(1))
        if val > _MAX_REASONABLE_CAPACITY:
            raise ValueError(
                f"Requested capacity {val} is unreasonably large. "
                "Campus rooms seat at most a few hundred people. "
                "Please check the number and try again."
            )
        return val

    return 0


def _extract_room_type(text: str) -> Optional[str]:
    """Extract canonical room type or None."""
    for canonical, pat in _ROOM_TYPE_PATTERNS:
        if pat.search(text):
            return canonical
    return None


def _extract_equipment(text: str) -> Tuple[str, ...]:
    """Extract requested equipment items as a tuple of canonical strings."""
    found: List[str] = []
    for canonical, pat in _EQUIPMENT_PATTERNS:
        if pat.search(text):
            found.append(canonical)
    return tuple(found)


def _validate_weekday_consistency(text: str, valid_date: datetime.date) -> None:
    """Validate that any weekday explicitly mentioned in text matches the calendar date."""
    clean_text = text.lower()
    weekdays_re = "|".join(_WEEKDAYS.keys())
    m = re.search(r"\b(" + weekdays_re + r")\b", clean_text)
    if m:
        mentioned_day = m.group(1)
        expected_weekday = _WEEKDAYS[mentioned_day]
        actual_weekday = valid_date.weekday()
        if actual_weekday != expected_weekday:
            raise ValueError(
                f"Weekday '{mentioned_day.capitalize()}' does not match date "
                f"'{valid_date.strftime('%Y-%m-%d')}' ({valid_date.strftime('%A')})."
            )


def _extract_date(text: str, ref_now: datetime.datetime) -> Tuple[str, str]:
    """Extract target date string (YYYY-MM-DD) and clean reference.

    Raises:
        ValueError: If an explicit date in query is invalid or impossible.
    """
    clean_text = text.lower()
    month_names_re = "|".join(_MONTHS.keys())

    # 1. Check explicit calendar dates first (ISO, DMY, Month-name formats)
    iso_pat = re.search(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b", text)
    if iso_pat:
        y, m, d = int(iso_pat.group(1)), int(iso_pat.group(2)), int(iso_pat.group(3))
        try:
            valid_date = datetime.date(y, m, d)
        except ValueError as exc:
            raise ValueError(f"Invalid date '{iso_pat.group(0)}': {exc}")
        _validate_weekday_consistency(clean_text, valid_date)
        return valid_date.strftime("%Y-%m-%d"), iso_pat.group(0)

    dmy_pat = re.search(r"\b(\d{1,2})[-/](\d{1,2})[-/](\d{4})\b", text)
    if dmy_pat:
        d, m, y = int(dmy_pat.group(1)), int(dmy_pat.group(2)), int(dmy_pat.group(3))
        try:
            valid_date = datetime.date(y, m, d)
        except ValueError as exc:
            raise ValueError(f"Invalid date '{dmy_pat.group(0)}': {exc}")
        _validate_weekday_consistency(clean_text, valid_date)
        return valid_date.strftime("%Y-%m-%d"), dmy_pat.group(0)

    month_name_pat = re.search(
        r"\b(?:on\s+)?(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?("
        + month_names_re
        + r")(?:\s*,?\s*(\d{4}))?\b",
        clean_text,
    )
    if month_name_pat:
        d = int(month_name_pat.group(1))
        m = _MONTHS[month_name_pat.group(2)]
        y = int(month_name_pat.group(3)) if month_name_pat.group(3) else ref_now.year
        try:
            valid_date = datetime.date(y, m, d)
        except ValueError as exc:
            raise ValueError(f"Invalid date '{month_name_pat.group(0)}': {exc}")
        _validate_weekday_consistency(clean_text, valid_date)
        return valid_date.strftime("%Y-%m-%d"), month_name_pat.group(0)

    month_first_pat = re.search(
        r"\b(" + month_names_re + r")\s+(\d{1,2})(?:st|nd|rd|th)?(?:\s*,?\s*(\d{4}))?\b",
        clean_text,
    )
    if month_first_pat:
        m = _MONTHS[month_first_pat.group(1)]
        d = int(month_first_pat.group(2))
        y = int(month_first_pat.group(3)) if month_first_pat.group(3) else ref_now.year
        try:
            valid_date = datetime.date(y, m, d)
        except ValueError as exc:
            raise ValueError(f"Invalid date '{month_first_pat.group(0)}': {exc}")
        _validate_weekday_consistency(clean_text, valid_date)
        return valid_date.strftime("%Y-%m-%d"), month_first_pat.group(0)

    # 2. Check relative date keywords (tomorrow, today, pure weekday)
    if re.search(r"\btomorrow\b", clean_text):
        target = ref_now.date() + datetime.timedelta(days=1)
        return target.strftime("%Y-%m-%d"), "tomorrow"

    if re.search(r"\b(?:today|now)\b", clean_text):
        return ref_now.date().strftime("%Y-%m-%d"), "today"

    weekday_pat = re.search(
        r"\b(this|next)?\s*(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)\b",
        clean_text,
    )
    if weekday_pat:
        modifier = (weekday_pat.group(1) or "").strip()
        day_str = weekday_pat.group(2).strip()
        target_weekday = _WEEKDAYS[day_str]
        current_weekday = ref_now.weekday()

        if modifier == "next":
            days_ahead = ((target_weekday - current_weekday) % 7) + 7
        else:
            days_ahead = (target_weekday - current_weekday) % 7
            if days_ahead == 0 and "this" not in modifier and ref_now.hour >= 20:
                days_ahead = 7

        target = ref_now.date() + datetime.timedelta(days=days_ahead)
        return target.strftime("%Y-%m-%d"), weekday_pat.group(0)

    # 3. Reject incomplete, ambiguous, or unsupported date expressions
    unsupported_rel = re.search(
        r"\b(?:yesterday|day\s+after\s+tomorrow|last\s+(?:week|month|year|monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)|next\s+(?:week|month|year)|this\s+(?:week|month|weekend)|in\s+\d+\s+(?:days?|weeks?|months?))\b",
        clean_text,
    )
    if unsupported_rel:
        raise ValueError(
            f"Unsupported date expression '{unsupported_rel.group(0)}'. "
            "Please specify a concrete date (e.g. 'today', 'tomorrow', 'Monday', or 'YYYY-MM-DD')."
        )

    unsupported_fmt = re.search(
        r"\b\d{4}\.\d{1,2}\.\d{1,2}\b|\b\d{1,2}\.\d{1,2}\.\d{2,4}\b|\b\d{1,2}[-/]\d{1,2}[-/]\d{2}\b|\bon\s+\d{1,2}[-/]\d{1,2}\b",
        clean_text,
    )
    if unsupported_fmt:
        raise ValueError(
            f"Unsupported or ambiguous date format '{unsupported_fmt.group(0)}'. "
            "Please use YYYY-MM-DD, DD/MM/YYYY, or a month name (e.g. '15 December 2026')."
        )

    incomplete_day = re.search(
        r"\b(?:on\s+the\s+\d{1,2}(?:st|nd|rd|th)?|on\s+\d{1,2}(?:st|nd|rd|th)|the\s+\d{1,2}(?:st|nd|rd|th))\b"
        r"(?!\s*(?:floor|sem|semester|year|block|level|grade|hours?|hrs?|minutes?|mins?))",
        clean_text,
    )
    if incomplete_day:
        raise ValueError(
            f"Incomplete date '{incomplete_day.group(0)}': please include a month (e.g. '12 August')."
        )

    month_only = re.search(
        r"\b(?:on|in|for)\s+(" + month_names_re + r")\b",
        clean_text,
    )
    if month_only:
        raise ValueError(
            f"Incomplete date '{month_only.group(0)}': please include a day of the month."
        )

    return ref_now.date().strftime("%Y-%m-%d"), "today"


def _extract_duration(text: str) -> Tuple[Optional[datetime.timedelta], bool]:
    """Extract explicit duration if specified.

    Returns:
        (timedelta, True) if an explicit duration was found.
        (None, False) if no duration was found.

    Raises:
        ValueError: If duration is negative, zero, or invalid.
    """
    pat = re.search(
        r"\b(?:for|duration(?:\s+of)?)\s+(-?\d+(?:\.\d+)?)\s*(hours?|hrs?|minutes?|mins?)\b",
        text,
        re.IGNORECASE,
    )
    if not pat:
        return None, False

    val_str = pat.group(1)
    unit_str = pat.group(2).lower()
    try:
        val = float(val_str)
    except ValueError:
        raise ValueError(f"Invalid duration value '{val_str}'.")

    if val <= 0:
        raise ValueError(f"Duration must be strictly positive, got {val_str} {unit_str}.")

    if "min" in unit_str:
        delta = datetime.timedelta(minutes=int(val))
    else:
        delta = datetime.timedelta(hours=val)

    if delta <= datetime.timedelta(0):
        raise ValueError(f"Duration must be strictly positive, got {val_str} {unit_str}.")

    return delta, True


def _parse_time_token(token: str, default_meridiem: Optional[str] = None) -> Tuple[int, int]:
    """Parse string like '2', '2:30', '2pm', '14:00' into (hour, minute).

    Raises:
        ValueError: If time format, hour, or minute is invalid.
    """
    token = token.strip().lower()
    if not token:
        raise ValueError("Time string cannot be empty.")

    meridiem = None
    if token.endswith("am"):
        meridiem = "am"
        token = token[:-2].strip()
    elif token.endswith("pm"):
        meridiem = "pm"
        token = token[:-2].strip()
    elif default_meridiem:
        meridiem = default_meridiem

    if ":" in token:
        parts = token.split(":")
        if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
            raise ValueError(f"Invalid time format '{token}'.")
        raw_h, raw_m = int(parts[0]), int(parts[1])
    else:
        if not token.isdigit():
            raise ValueError(f"Invalid time format '{token}'.")
        raw_h, raw_m = int(token), 0

    if not (0 <= raw_m <= 59):
        raise ValueError(f"Minute must be between 0 and 59, got {raw_m}.")

    if meridiem is not None:
        if not (1 <= raw_h <= 12):
            raise ValueError(
                f"12-hour format hour must be between 1 and 12 with {meridiem.upper()}, got {raw_h}."
            )
        if meridiem == "pm":
            h = 12 if raw_h == 12 else raw_h + 12
        else:  # am
            h = 0 if raw_h == 12 else raw_h
    else:
        if not (0 <= raw_h <= 23):
            raise ValueError(f"Hour must be between 0 and 23, got {raw_h}.")
        if 1 <= raw_h <= 7:
            h = raw_h + 12
        else:
            h = raw_h

    if not (0 <= h <= 23):
        raise ValueError(f"Derived hour out of range (0-23): {h}.")

    return h, raw_m


def _extract_times(text: str, ref_now: datetime.datetime) -> Tuple[str, str]:
    """Extract start_time and end_time (HH:MM).

    Raises:
        ValueError: If time expressions, intervals, or durations are invalid.
    """
    clean = text.lower()

    # Remove ISO-format dates (YYYY-MM-DD and DD/MM/YYYY) from the text before
    # attempting time-range extraction.  Without this, a query such as
    # "Find a room on 2026-12-01 at 10 AM" is misread: the range pattern matches
    # "2026" (as t1) and "12" (as t2), producing hour=26 which is out of range.
    # Stripping the date string first prevents the false match.
    clean_for_time = re.sub(
        r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b"   # ISO or DD/MM/YYYY with 4-digit year
        r"|\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b",  # DMY with 4-digit year
        " ",
        clean,
    )

    # 1. Extract and validate duration if present
    duration_delta, explicit_duration = _extract_duration(clean_for_time)

    # 0. Handle named time literals: 'noon' (12:00) and 'midnight' (00:00).
    #    These must be resolved before the numeric range/single-time patterns
    #    so they produce correct HH:MM values instead of falling through to the
    #    current-time default.
    noon_match = re.search(r"\bnoon\b", clean)
    midnight_match = re.search(r"\bmidnight\b", clean)
    if noon_match or midnight_match:
        if noon_match:
            sh, sm = 12, 0
        else:
            sh, sm = 0, 0
        start_dt = ref_now.replace(hour=sh, minute=sm, second=0, microsecond=0)
        delta = duration_delta if explicit_duration else datetime.timedelta(minutes=60)
        end_dt = start_dt + delta

        if explicit_duration and end_dt.date() > start_dt.date():
            raise ValueError("Requested duration extends beyond the end of the day.")

        if end_dt.date() > start_dt.date():
            end_t = "23:59"
        else:
            end_t = end_dt.strftime("%H:%M")

        if start_dt.strftime("%H:%M") >= end_t:
            raise ValueError(
                f"start_time ({start_dt.strftime('%H:%M')}) must be strictly earlier than end_time ({end_t})."
            )

        return start_dt.strftime("%H:%M"), end_t

    # 2. Check for time range pattern ("from 2 to 3", "2 to 3", "from 15 to 10")
    # The pattern is applied to clean_for_time (date strings already removed) so
    # hyphen-separated date components cannot be misidentified as time ranges.
    range_pat = re.search(
        r"(?:from\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s*(?:to|–|-)\s*(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b(?!\s*(?:students?|people|seats?|attendees?|persons?))",
        clean_for_time,
    )
    if range_pat:
        t1_raw = range_pat.group(1).strip()
        t2_raw = range_pat.group(2).strip()

        t2_has_am = "am" in t2_raw
        t2_has_pm = "pm" in t2_raw
        t1_has_meridiem = "am" in t1_raw or "pm" in t1_raw

        inherited = None
        if not t1_has_meridiem:
            if t2_has_pm:
                t1_num = int(t1_raw.split(":")[0])
                t2_clean = t2_raw.replace("pm", "").strip()
                t2_num = int(t2_clean.split(":")[0])
                if t1_num <= t2_num:
                    inherited = "pm"
            elif t2_has_am:
                inherited = "am"

        h1, m1 = _parse_time_token(t1_raw, default_meridiem=inherited)
        h2, m2 = _parse_time_token(t2_raw)

        if (h1, m1) >= (h2, m2):
            raise ValueError(
                f"start_time ({h1:02d}:{m1:02d}) must be strictly earlier than end_time ({h2:02d}:{m2:02d})."
            )

        return f"{h1:02d}:{m1:02d}", f"{h2:02d}:{m2:02d}"

    # 3. Check for single start time with "at" or explicit time formatting
    # Applied to the original clean text so "at 10 AM" after a date still matches.
    single_at = re.search(
        r"\bat\s+(\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?)\b(?!\s*(?:students?|people|seats?|attendees?|persons?|capacity))",
        clean,
    )
    explicit_time = re.search(
        r"\b(\d{1,2}:\d{2}(?:\s*(?:am|pm))?|\d{1,2}\s*(?:am|pm))\b(?!\s*(?:students?|people|seats?|attendees?|persons?))",
        clean_for_time,
    )

    time_token = None
    if single_at:
        time_token = single_at.group(1).strip()
    elif explicit_time:
        time_token = explicit_time.group(1).strip()

    if time_token is not None:
        sh, sm = _parse_time_token(time_token)
        start_dt = ref_now.replace(hour=sh, minute=sm, second=0, microsecond=0)
        delta = duration_delta if explicit_duration else datetime.timedelta(minutes=60)
        end_dt = start_dt + delta

        if explicit_duration and end_dt.date() > start_dt.date():
            raise ValueError("Requested duration extends beyond the end of the day.")

        if end_dt.date() > start_dt.date():
            end_t = "23:59"
        else:
            end_t = end_dt.strftime("%H:%M")

        if start_dt.strftime("%H:%M") >= end_t:
            raise ValueError(
                f"start_time ({start_dt.strftime('%H:%M')}) must be strictly earlier than end_time ({end_t})."
            )

        return start_dt.strftime("%H:%M"), end_t

    # 4. Default / relative ("now" or query without explicit start time)
    start_t = ref_now.strftime("%H:%M")
    delta = duration_delta if explicit_duration else datetime.timedelta(minutes=60)
    end_dt = ref_now + delta

    if explicit_duration and end_dt.date() > ref_now.date():
        raise ValueError("Requested duration extends beyond the end of the day.")

    if end_dt.date() > ref_now.date():
        end_t = "23:59"
    else:
        end_t = end_dt.strftime("%H:%M")

    if start_t >= end_t:
        raise ValueError(f"start_time ({start_t}) must be strictly earlier than end_time ({end_t}).")

    return start_t, end_t


# ---------------------------------------------------------------------------
# Public Assistant Function
# ---------------------------------------------------------------------------

def process_natural_language_request(
    user_input: str,
    reference_now: Optional[datetime.datetime] = None,
    include_unmapped_buildings: bool = False,
) -> NLPResponse:
    """Parse a plain-English room request and return recommendations or clarification.

    Args:
        user_input: Natural language user query.
        reference_now: Optional datetime anchor for testing and relative dates/times.
        include_unmapped_buildings: Whether unmapped buildings should be included.

    Returns:
        NLPResponse with status SUCCESS, NEEDS_CLARIFICATION, or ERROR.
    """
    if not user_input or not user_input.strip():
        return NLPResponse(
            status="ERROR",
            error_message="User query cannot be empty.",
        )

    ref_now = reference_now or datetime.datetime.now()

    if _check_ambiguity(user_input):
        return NLPResponse(
            status="NEEDS_CLARIFICATION",
            clarification_prompt="Which building are you referring to?",
            options=sorted(list(VALID_CAMPUS_NODES)),
        )

    unrecognized_bldg = _check_unrecognized_building(user_input)
    if unrecognized_bldg:
        return NLPResponse(
            status="NEEDS_CLARIFICATION",
            clarification_prompt=f"Unrecognized building '{unrecognized_bldg}'. Which building are you referring to?",
            options=sorted(list(VALID_CAMPUS_NODES)),
            error_message=f"Unrecognized building '{unrecognized_bldg}'.",
        )

    # 1. Date extraction & validation (fail-fast, before time derivation)
    try:
        date_str, _ = _extract_date(user_input, ref_now)
    except ValueError as exc:
        return NLPResponse(
            status="ERROR",
            error_message=str(exc),
        )

    # 2. Time extraction & validation (duration, bounds, ranges)
    try:
        start_time, end_time = _extract_times(user_input, ref_now)
    except ValueError as exc:
        return NLPResponse(
            status="ERROR",
            error_message=str(exc),
        )

    if not start_time or not end_time:
        return NLPResponse(
            status="ERROR",
            error_message="Could not determine valid time interval.",
        )

    filter_bldg, pref_bldg = _extract_buildings(user_input)
    try:
        capacity = _extract_capacity(user_input)
    except ValueError as exc:
        return NLPResponse(
            status="NEEDS_CLARIFICATION",
            clarification_prompt=str(exc),
            error_message=str(exc),
        )
    room_type = _extract_room_type(user_input)
    equipment = _extract_equipment(user_input)

    # Guard against completely meaningless input that has no actionable content.
    # A query with neither explicit search criteria nor any room-domain vocabulary
    # cannot be sensibly handled; silently falling through to the current-time
    # default would be misleading.
    #
    # Strategy: a query passes this guard if it contains ANY of:
    #   (a) an explicit time, date, building, capacity, room type, or equipment, OR
    #   (b) a domain keyword that shows clear room-search intent (room, find, available,
    #       empty, free, booking, etc.) — these queries legitimately default to now+60m.
    #
    # Only inputs with NEITHER criterion (pure greetings, random characters, etc.)
    # are blocked.
    _DOMAIN_KEYWORDS = re.compile(
        r"\b(?:room|rooms|classroom|classrooms|lab|labs|hall|halls|venue|venues|"
        r"find|search|look|looking|available|availability|empty|free|book|booking|"
        r"reserve|reservation|space|spaces|now|near|nearby|around)\b",
        re.IGNORECASE,
    )
    _has_explicit_time = bool(
        re.search(r"\b(?:noon|midnight|\d{1,2}(?::\d{2})?\s*(?:am|pm)|from\s+\d|at\s+\d)\b", user_input, re.IGNORECASE)
    )
    _has_explicit_date = bool(
        re.search(
            r"\b(?:today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
            r"mon|tue|tues|wed|thu|thurs|fri|sat|sun|\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4}|"
            r"january|february|march|april|may|june|july|august|september|october|november|december|"
            r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\b",
            user_input,
            re.IGNORECASE,
        )
    )
    _has_any_criterion = (
        _has_explicit_time
        or _has_explicit_date
        or filter_bldg is not None
        or pref_bldg is not None
        or capacity > 0
        or room_type is not None
        or len(equipment) > 0
        or bool(_DOMAIN_KEYWORDS.search(user_input))
    )
    if not _has_any_criterion:
        return NLPResponse(
            status="NEEDS_CLARIFICATION",
            clarification_prompt=(
                "I couldn't find enough information to search for a room. "
                "Please include at least a time (e.g. 'at 10 AM', 'from 2 to 3'), "
                "a date (e.g. 'today', 'Monday'), a building (e.g. 'in EB2'), "
                "or a room requirement (e.g. 'for 30 students', 'with projector')."
            ),
        )

    parsed_slots = {
        "preferred_building": pref_bldg,
        "filter_building": filter_bldg,
        "date": date_str,
        "start_time": start_time,
        "end_time": end_time,
        "min_capacity": capacity,
        "required_room_type": room_type,
        "required_equipment": equipment,
    }

    try:
        query = RecommendationQuery(
            preferred_building=pref_bldg,
            filter_building=filter_bldg,
            date=date_str,
            start_time=start_time,
            end_time=end_time,
            min_capacity=capacity,
            required_room_type=room_type,
            required_equipment=equipment,
        )
    except ValueError as exc:
        return NLPResponse(
            status="ERROR",
            parsed_slots=parsed_slots,
            error_message=str(exc),
        )

    # Collect data-coverage and availability-uncertainty warnings for the caller
    nlp_warnings: List[str] = []
    try:
        recommendations = recommend_rooms(
            query=query,
            include_unmapped_buildings=include_unmapped_buildings,
            warnings_out=nlp_warnings,
        )
    except Exception as exc:
        return NLPResponse(
            status="ERROR",
            query=query,
            parsed_slots=parsed_slots,
            error_message=f"Recommender error: {exc}",
        )

    # 1. Date outside timetable coverage period
    cov_warning = check_date_coverage(date_str)
    if cov_warning and cov_warning not in nlp_warnings:
        nlp_warnings.append(cov_warning)

    # 2. Time slot outside timetable coverage hours (09:00–16:50)
    time_cov_warning = check_time_coverage(start_time, end_time)
    if time_cov_warning and time_cov_warning not in nlp_warnings:
        nlp_warnings.append(time_cov_warning)

    # 3. LRC computer labs silently excluded when include_unmapped_buildings=False
    if not include_unmapped_buildings:
        coverage = get_data_coverage()
        lrc_labs = coverage["unmapped_computer_labs"]
        if lrc_labs:
            nlp_warnings.append(
                f"The following computer lab(s) could not be distance-ranked and were "
                f"excluded from results: {', '.join(lrc_labs)}. "
                "Re-query with include_unmapped_buildings=True to include them."
            )

    # 3. Propagate deduplicated availability uncertainty warnings from recommendations
    for rec in recommendations:
        for w in getattr(rec, "warnings", ()):
            if w and w not in nlp_warnings:
                nlp_warnings.append(w)

    return NLPResponse(
        status="SUCCESS",
        query=query,
        recommendations=recommendations,
        parsed_slots=parsed_slots,
        warnings=nlp_warnings,
    )

