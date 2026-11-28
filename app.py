"""
AI Room Finder — Web Interface
--------------------------------
Flask front-end exposing the project's NLP assistant, room recommender,
availability engine, A* campus routing, CSP allocation solver, and
timetable / room schedule explorer.
"""

from __future__ import annotations

import datetime
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from flask import Flask, jsonify, render_template, request

from src.astar_search import find_shortest_route
from src.availability_engine import find_available_rooms
from src.building_mapper import get_campus_node
from src.campus_graph import CAMPUS_BUILDINGS, CAMPUS_GRAPH
from src.csp_solver import CSPSolver, SessionRequest
from src.database import DEFAULT_DB_PATH
from src.nlp_assistant import process_natural_language_request
from src.room_recommender import (
    RecommendationQuery,
    _ALIAS_TO_CANONICAL,
    _ALIAS_TO_GROUP,
    _load_room_metadata,
    recommend_rooms,
)

BASE_DIR = Path(__file__).resolve().parent

DAY_ORDER = {
    "Monday": 1,
    "Tuesday": 2,
    "Wednesday": 3,
    "Thursday": 4,
    "Friday": 5,
    "Saturday": 6,
    "Sunday": 7,
}

app = Flask(
    __name__,
    template_folder=str(BASE_DIR / "web" / "templates"),
    static_folder=str(BASE_DIR / "web" / "static"),
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _serialize_room(room: Any) -> Dict[str, Any]:
    """Convert RecommendedRoom / dict room into a JSON-safe dict."""
    if isinstance(room, dict):
        return {
            "room_number": room.get("room_number"),
            "building": room.get("building"),
            "campus_node": room.get("campus_node"),
            "capacity": room.get("capacity"),
            "room_type": room.get("room_type"),
            "equipment": room.get("equipment"),
            "walking_distance": room.get("walking_distance"),
            "walking_route": room.get("walking_route"),
        }
    return {
        "room_number": room.room_number,
        "building": room.building,
        "campus_node": room.campus_node,
        "capacity": room.capacity,
        "room_type": room.room_type,
        "equipment": room.equipment,
        "walking_distance": room.walking_distance,
        "walking_route": room.walking_route,
    }


def _campus_stats() -> Dict[str, Any]:
    """Aggregate campus inventory and timetable metadata for the UI."""
    try:
        metadata = _load_room_metadata(DEFAULT_DB_PATH)
        canonical_rooms = {
            _ALIAS_TO_CANONICAL.get(room_num, room_num)
            for room_num in metadata
        }
        equipment_set: Set[str] = set()
        room_types: Set[str] = set()
        for meta in metadata.values():
            room_types.add(meta["room_type"])
            for item in meta["equipment_raw"].split(","):
                clean = item.strip()
                if clean:
                    equipment_set.add(clean)

        conn = sqlite3.connect(str(DEFAULT_DB_PATH))
        cur = conn.cursor()
        entries = cur.execute("SELECT COUNT(*) FROM timetable_entries").fetchone()[0]
        depts = [
            r[0] for r in cur.execute(
                "SELECT DISTINCT department FROM timetable_entries WHERE department IS NOT NULL ORDER BY department"
            ).fetchall()
        ]
        sems = [
            r[0] for r in cur.execute(
                "SELECT DISTINCT semester FROM timetable_entries WHERE semester IS NOT NULL ORDER BY semester"
            ).fetchall()
        ]
        date_bounds = cur.execute(
            "SELECT MIN(effective_start_date), MAX(effective_end_date) FROM timetable_entries"
        ).fetchone()
        conn.close()
    except Exception:
        canonical_rooms = set()
        equipment_set = set()
        room_types = set()
        entries = 0
        depts = []
        sems = []
        date_bounds = (None, None)

    return {
        "rooms": len(canonical_rooms),
        "timetable_entries": entries,
        "buildings": sorted(CAMPUS_BUILDINGS),
        "departments": depts,
        "semesters": sems,
        "room_types": sorted(room_types),
        "equipment_options": sorted(equipment_set),
        "effective_start": date_bounds[0],
        "effective_end": date_bounds[1],
    }


def _busy_rooms_for_slot(
    date_str: str,
    start_time: str,
    end_time: str,
    building_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return timetable bookings that overlap the requested slot (for UI contrast)."""
    try:
        request_date = datetime.datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return []
    weekday = request_date.strftime("%A")

    conn = sqlite3.connect(str(DEFAULT_DB_PATH))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    rows = cur.execute(
        """
        SELECT room_number, day, start_time, end_time, subject, department, semester, section
        FROM timetable_entries
        WHERE day = ?
          AND (effective_start_date IS NULL OR effective_start_date <= ?)
          AND (effective_end_date IS NULL OR effective_end_date >= ?)
          AND NOT (end_time <= ? OR start_time >= ?)
        ORDER BY room_number, start_time
        """,
        (weekday, date_str, date_str, start_time, end_time),
    ).fetchall()
    conn.close()

    busy: List[Dict[str, Any]] = []
    seen = set()
    for row in rows:
        room = row["room_number"]
        node = get_campus_node(room)
        if building_filter:
            if node != building_filter and not str(room).upper().startswith(building_filter):
                continue
        key = (room, row["start_time"], row["end_time"])
        if key in seen:
            continue
        seen.add(key)
        busy.append({
            "room_number": room,
            "campus_node": node,
            "start_time": row["start_time"],
            "end_time": row["end_time"],
            "subject": row["subject"],
            "department": row["department"],
            "semester": row["semester"],
            "section": row["section"],
        })
    return busy


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html", stats=_campus_stats())


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

@app.route("/api/stats")
def api_stats():
    return jsonify(_campus_stats())


@app.route("/api/nlp", methods=["POST"])
def api_nlp():
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    if not query:
        return jsonify({"status": "ERROR", "error_message": "Please enter a search request."}), 400

    reference_now = datetime.datetime.now()
    raw_now = (data.get("reference_now") or "").strip()
    if raw_now:
        try:
            reference_now = datetime.datetime.fromisoformat(raw_now)
        except ValueError:
            return jsonify({
                "status": "ERROR",
                "error_message": "Invalid reference_now. Use ISO format, e.g. 2026-08-10T14:00:00",
            }), 400

    include_unmapped = bool(data.get("include_unmapped_buildings", False))
    response = process_natural_language_request(
        query,
        reference_now=reference_now,
        include_unmapped_buildings=include_unmapped,
    )
    payload: Dict[str, Any] = {
        "status": response.status,
        "clarification_prompt": response.clarification_prompt,
        "options": response.options,
        "parsed_slots": response.parsed_slots,
        "error_message": response.error_message,
        "recommendations": [_serialize_room(r) for r in response.recommendations],
        "reference_now": reference_now.isoformat(timespec="minutes"),
        "busy": [],
    }
    if response.query is not None:
        q = response.query
        payload["query"] = {
            "preferred_building": q.preferred_building,
            "filter_building": q.filter_building,
            "date": q.date,
            "start_time": q.start_time,
            "end_time": q.end_time,
            "min_capacity": q.min_capacity,
            "required_room_type": q.required_room_type,
            "required_equipment": list(q.required_equipment),
        }
        building = q.filter_building
        payload["busy"] = _busy_rooms_for_slot(
            q.date, q.start_time, q.end_time, building_filter=building
        )
    elif response.parsed_slots.get("date") and response.parsed_slots.get("start_time"):
        slots = response.parsed_slots
        building = slots.get("filter_building")
        payload["busy"] = _busy_rooms_for_slot(
            slots["date"],
            slots["start_time"],
            slots.get("end_time") or slots["start_time"],
            building_filter=building,
        )
    return jsonify(payload)


@app.route("/api/recommend", methods=["POST"])
def api_recommend():
    data = request.get_json(silent=True) or {}
    try:
        equipment_raw = data.get("required_equipment") or []
        if isinstance(equipment_raw, str):
            equipment = tuple(e.strip() for e in equipment_raw.split(",") if e.strip())
        else:
            equipment = tuple(equipment_raw)

        preferred = (data.get("preferred_building") or "").strip().upper() or None
        filter_b = (data.get("filter_building") or "").strip().upper() or None
        room_type = (data.get("required_room_type") or "").strip() or None
        include_unmapped = bool(data.get("include_unmapped_buildings", False))

        query = RecommendationQuery(
            preferred_building=preferred,
            filter_building=filter_b,
            date=data.get("date") or "",
            start_time=data.get("start_time") or "",
            end_time=data.get("end_time") or "",
            min_capacity=int(data.get("min_capacity") or 0),
            required_room_type=room_type,
            required_equipment=equipment,
        )
        rooms = recommend_rooms(query, include_unmapped_buildings=include_unmapped)
        return jsonify({
            "status": "SUCCESS",
            "count": len(rooms),
            "recommendations": [_serialize_room(r) for r in rooms],
            "busy": _busy_rooms_for_slot(
                query.date, query.start_time, query.end_time, building_filter=query.filter_building
            ),
        })
    except ValueError as exc:
        return jsonify({"status": "ERROR", "error_message": str(exc)}), 400
    except Exception as exc:
        return jsonify({"status": "ERROR", "error_message": f"Recommendation failed: {exc}"}), 500


@app.route("/api/availability", methods=["POST"])
def api_availability():
    data = request.get_json(silent=True) or {}
    try:
        date_str = data.get("date") or ""
        start_time = data.get("start_time") or ""
        end_time = data.get("end_time") or ""
        min_capacity = int(data.get("min_capacity") or 0)
        building_filter = (data.get("building") or "").strip().upper() or None

        raw_rooms = find_available_rooms(
            date_str=date_str,
            start_time_str=start_time,
            end_time_str=end_time,
            min_capacity=min_capacity,
        )
        raw_names = {r["room_number"] for r in raw_rooms}

        # Apply cross-alias conflict protection & deduplication matching room_recommender
        blocked: Set[str] = set()
        for name in raw_names:
            if name in _ALIAS_TO_GROUP:
                for sibling in _ALIAS_TO_GROUP[name]:
                    if sibling not in raw_names:
                        blocked.update(_ALIAS_TO_GROUP[name])
                        break

        metadata = _load_room_metadata(DEFAULT_DB_PATH)
        enriched: List[Dict[str, Any]] = []
        seen_canonical: Set[str] = set()

        for r in raw_rooms:
            room_num = r["room_number"]
            if room_num in blocked or room_num not in metadata:
                continue
            canonical = _ALIAS_TO_CANONICAL.get(room_num, room_num)
            if canonical in seen_canonical:
                continue
            seen_canonical.add(canonical)
            meta = metadata.get(canonical, metadata[room_num])
            node = get_campus_node(meta["room_number"], meta["building"])
            if building_filter and node != building_filter:
                continue
            enriched.append({
                "room_number": meta["room_number"],
                "building": meta["building"],
                "campus_node": node,
                "capacity": meta["capacity"],
                "room_type": meta["room_type"],
                "equipment": meta["equipment_raw"],
            })

        enriched.sort(key=lambda item: (item["capacity"], item["room_number"]))
        return jsonify({
            "status": "SUCCESS",
            "count": len(enriched),
            "rooms": enriched,
            "busy": _busy_rooms_for_slot(date_str, start_time, end_time, building_filter=building_filter),
        })
    except ValueError as exc:
        return jsonify({"status": "ERROR", "error_message": str(exc)}), 400
    except Exception as exc:
        return jsonify({"status": "ERROR", "error_message": f"Availability check failed: {exc}"}), 500


@app.route("/api/route", methods=["POST"])
def api_route():
    data = request.get_json(silent=True) or {}
    start = (data.get("start") or "").strip().upper()
    goal = (data.get("goal") or "").strip().upper()
    try:
        result = find_shortest_route(start, goal)
        return jsonify({
            "status": "SUCCESS",
            "path": result["path"],
            "total_distance": result["total_distance"],
            "graph": CAMPUS_GRAPH,
        })
    except ValueError as exc:
        return jsonify({"status": "ERROR", "error_message": str(exc)}), 400


@app.route("/api/allocate", methods=["POST"])
def api_allocate():
    data = request.get_json(silent=True) or {}
    sessions_raw: List[Dict[str, Any]] = data.get("sessions") or []
    if not sessions_raw:
        return jsonify({"status": "ERROR", "error_message": "Add at least one session."}), 400

    try:
        sessions: List[SessionRequest] = []
        for i, s in enumerate(sessions_raw, start=1):
            equipment_raw = s.get("required_equipment") or []
            if isinstance(equipment_raw, str):
                equipment = tuple(e.strip() for e in equipment_raw.split(",") if e.strip())
            else:
                equipment = tuple(equipment_raw)
            room_type = (s.get("required_room_type") or "").strip() or None
            sessions.append(
                SessionRequest(
                    session_id=(s.get("session_id") or f"Session-{i}").strip(),
                    date=s.get("date") or "",
                    start_time=s.get("start_time") or "",
                    end_time=s.get("end_time") or "",
                    expected_students=int(s.get("expected_students") or 0),
                    required_room_type=room_type,
                    required_equipment=equipment,
                )
            )
        result = CSPSolver().solve(sessions)
        return jsonify({
            "status": result.status,
            "allocations": result.allocations,
            "reason": result.reason,
            "metrics": result.metrics,
        })
    except ValueError as exc:
        return jsonify({"status": "ERROR", "error_message": str(exc)}), 400
    except Exception as exc:
        return jsonify({"status": "ERROR", "error_message": f"Allocation failed: {exc}"}), 500


@app.route("/api/rooms")
def api_rooms():
    """Return physical rooms with campus node, aliases, and weekly booking counts."""
    try:
        metadata = _load_room_metadata(DEFAULT_DB_PATH)
        conn = sqlite3.connect(str(DEFAULT_DB_PATH))
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        notes_map = {
            r["room_number"]: r["notes"]
            for r in cur.execute("SELECT room_number, notes FROM rooms").fetchall()
        }
        booking_counts = {
            r["room_number"]: r["cnt"]
            for r in cur.execute(
                "SELECT room_number, COUNT(*) AS cnt FROM timetable_entries GROUP BY room_number"
            ).fetchall()
        }
        conn.close()

        rooms: List[Dict[str, Any]] = []
        for room_num, meta in metadata.items():
            # Skip secondary aliases; surface them under their canonical room
            canonical = _ALIAS_TO_CANONICAL.get(room_num, room_num)
            if room_num != canonical:
                continue

            aliases = sorted(a for a in _ALIAS_TO_GROUP.get(room_num, ()) if a != room_num)
            group = _ALIAS_TO_GROUP.get(room_num, frozenset({room_num}))
            total_bookings = sum(booking_counts.get(member, 0) for member in group)

            rooms.append({
                "room_number": meta["room_number"],
                "building": meta["building"],
                "campus_node": get_campus_node(meta["room_number"], meta["building"]),
                "capacity": meta["capacity"],
                "room_type": meta["room_type"],
                "equipment": meta["equipment_raw"],
                "notes": notes_map.get(room_num) or "",
                "aliases": aliases,
                "booking_count": total_bookings,
            })

        rooms.sort(key=lambda r: (r["campus_node"] or "ZZZ", r["room_number"]))
        return jsonify({"status": "SUCCESS", "count": len(rooms), "rooms": rooms})
    except Exception as exc:
        return jsonify({"status": "ERROR", "error_message": str(exc)}), 500


@app.route("/api/room/<path:room_number>/schedule")
def api_room_schedule(room_number: str):
    """Return metadata and full weekly schedule for a room (including any venue aliases)."""
    try:
        metadata = _load_room_metadata(DEFAULT_DB_PATH)
        canonical = _ALIAS_TO_CANONICAL.get(room_number, room_number)
        meta = metadata.get(canonical) or metadata.get(room_number)

        group = sorted(_ALIAS_TO_GROUP.get(canonical, frozenset({room_number})))
        placeholders = ",".join("?" for _ in group)

        conn = sqlite3.connect(str(DEFAULT_DB_PATH))
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        rows = cur.execute(
            f"""
            SELECT room_number, department, semester, section, subject, day,
                   start_time, end_time, effective_start_date, effective_end_date,
                   schedule_type, notes
            FROM timetable_entries
            WHERE room_number IN ({placeholders})
            ORDER BY start_time, end_time
            """,
            group,
        ).fetchall()
        conn.close()

        entries = [dict(r) for r in rows]
        entries.sort(key=lambda e: (DAY_ORDER.get(e["day"], 99), e["start_time"] or ""))

        return jsonify({
            "status": "SUCCESS",
            "room": {
                "room_number": meta["room_number"] if meta else room_number,
                "building": meta["building"] if meta else "",
                "campus_node": get_campus_node(
                    meta["room_number"] if meta else room_number,
                    meta["building"] if meta else None,
                ),
                "capacity": meta["capacity"] if meta else None,
                "room_type": meta["room_type"] if meta else None,
                "equipment": meta["equipment_raw"] if meta else "",
                "aliases": [a for a in group if a != (meta["room_number"] if meta else room_number)],
            },
            "count": len(entries),
            "entries": entries,
        })
    except Exception as exc:
        return jsonify({"status": "ERROR", "error_message": str(exc)}), 500


@app.route("/api/timetable")
def api_timetable():
    """Filterable view over the 856 timetable entries."""
    day = (request.args.get("day") or "").strip()
    building = (request.args.get("building") or "").strip().upper()
    department = (request.args.get("department") or "").strip()
    semester = (request.args.get("semester") or "").strip()
    q = (request.args.get("q") or "").strip().lower()
    limit = min(int(request.args.get("limit") or 120), 500)

    clauses = ["1=1"]
    params: List[Any] = []
    if day:
        clauses.append("day = ?")
        params.append(day)
    if department:
        clauses.append("department = ?")
        params.append(department)
    if semester:
        clauses.append("semester = ?")
        params.append(semester)
    if q:
        clauses.append(
            "(LOWER(room_number) LIKE ? OR LOWER(COALESCE(subject, '')) LIKE ? OR LOWER(COALESCE(section, '')) LIKE ?)"
        )
        like = f"%{q}%"
        params.extend([like, like, like])

    try:
        conn = sqlite3.connect(str(DEFAULT_DB_PATH))
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        rows = cur.execute(
            f"""
            SELECT room_number, department, semester, section, subject, day,
                   start_time, end_time, effective_start_date, effective_end_date
            FROM timetable_entries
            WHERE {' AND '.join(clauses)}
            ORDER BY start_time, room_number
            """,
            params,
        ).fetchall()
        conn.close()

        results: List[Dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            node = get_campus_node(item["room_number"])
            if building:
                if building == "UNMAPPED":
                    if node is not None:
                        continue
                elif node != building:
                    continue
            item["campus_node"] = node
            results.append(item)

        results.sort(key=lambda e: (DAY_ORDER.get(e["day"], 99), e["start_time"] or "", e["room_number"]))
        total = len(results)
        return jsonify({
            "status": "SUCCESS",
            "total": total,
            "entries": results[:limit],
        })
    except Exception as exc:
        return jsonify({"status": "ERROR", "error_message": str(exc)}), 500


if __name__ == "__main__":
    print("AI Room Finder interface -> http://127.0.0.1:5000")
    app.run(debug=True, port=5000)
