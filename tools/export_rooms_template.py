"""Export rooms metadata template CSV.

This script reads the existing ``rooms`` table and creates a CSV file with a
header that includes the new metadata columns (``room_type``, ``equipment`` and
``notes``).  All existing records are written with their current values; the
metadata columns are left empty so that they can be filled in manually later.

The generated file is written to ``data/rooms_metadata_template.csv`` relative
to the project root.
"""

import csv
import pathlib
import sqlite3
import sys
from typing import Optional

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "room_finder.db"
OUTPUT_CSV = PROJECT_ROOT / "data" / "rooms_metadata_template.csv"

def export_rooms_template(
    output_path: Optional[pathlib.Path] = None,
    db_path: Optional[pathlib.Path] = None,
) -> None:
    target_db = db_path if db_path is not None else DB_PATH
    target_out = output_path if output_path is not None else OUTPUT_CSV

    conn = sqlite3.connect(str(target_db))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM rooms ORDER BY room_id")
    rows = cur.fetchall()
    if not rows:
        print("No rooms found in the database.")
        return
    # Determine header order – keep original columns then new metadata cols
    fieldnames = [
        "room_id",
        "room_number",
        "building",
        "capacity",
        "room_type",
        "equipment",
        "notes",
    ]
    with open(target_out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            # Fill missing metadata columns with empty strings
            writer.writerow(
                {
                    "room_id": row["room_id"],
                    "room_number": row["room_number"],
                    "building": row["building"],
                    "capacity": row["capacity"],
                    "room_type": row["room_type"] if "room_type" in row.keys() else "",
                    "equipment": row["equipment"] if "equipment" in row.keys() else "",
                    "notes": row["notes"] if "notes" in row.keys() else "",
                }
            )
    print(f"Rooms metadata template written to {target_out}")

if __name__ == "__main__":
    out_arg = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
    export_rooms_template(output_path=out_arg)

