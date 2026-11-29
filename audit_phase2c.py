import sqlite3, pathlib
db = pathlib.Path('data/room_finder.db')
conn = sqlite3.connect(str(db))
cur = conn.cursor()

excluded = ['EB1-1','EB1-2','EB2-2','EB2-4','IET Amphi / IM Amphi',
            'TB-102/108','TB-102/112','TB- 109','Unassigned','Unspecified / TBD']
qmarks = ','.join(['?' for _ in excluded])
cur.execute('SELECT room_number, COUNT(*) cnt FROM timetable_entries WHERE room_number IN (' + qmarks + ') GROUP BY room_number ORDER BY cnt DESC', excluded)
print('=== Placeholder entry counts ===')
total = 0
for r in cur.fetchall():
    print(r[0], r[1])
    total += r[1]
print('TOTAL:', total)

print()
print('=== Date range ===')
cur.execute('SELECT MIN(effective_start_date), MAX(effective_end_date) FROM timetable_entries')
print(cur.fetchone())

print()
print('=== LRC timetable entries ===')
cur.execute("SELECT room_number, COUNT(*) FROM timetable_entries WHERE room_number IN ('LRC002','LRC007') GROUP BY room_number")
print(cur.fetchall())

print()
print('=== LRC in rooms table ===')
cur.execute("SELECT room_number, capacity, room_type, building FROM rooms WHERE room_number IN ('LRC002','LRC007')")
print(cur.fetchall())

print()
print('=== DB integrity ===')
cur.execute('PRAGMA integrity_check')
print(cur.fetchone())
cur.execute('PRAGMA foreign_key_check')
print('FK violations:', cur.fetchall())
cur.execute('SELECT COUNT(*) FROM rooms')
print('rooms count:', cur.fetchone()[0])
cur.execute('SELECT COUNT(*) FROM timetable_entries')
print('timetable_entries count:', cur.fetchone()[0])

conn.close()
