"""
audit_timetable_vs_pdf.py  -- put this file in the project ROOT and run:  python audit_timetable_vs_pdf.py
Compares EVERY cell of the IET timetable PDFs (1st, 3rd, 5th sem) with data/room_finder.db using the
cell's real x/y position (so the time slot comes from the PDF column, not from text order).
Prints each mismatch. Goal: fix the DB (and the CSVs in data/processed/) until it prints only the
KNOWN-OK items listed at the bottom. Needs: pdfplumber.  (BBA/IM PDF is NOT covered here.)
Issue types: MISSING (PDF has a class, DB has none in that slot) | EXTRA (DB row where PDF cell is empty)
             ROOM_NOT_IN_DB (room named in PDF cell missing in DB slot) | DB_ROOM_NOT_IN_PDF (DB room not in PDF cell)
"""
import re, sqlite3, sys
from pathlib import Path
import pdfplumber
BASE = str(Path(__file__).resolve().parent) + '/'
DAYS={'MON':'Monday','TUE':'Tuesday','WED':'Wednesday','THU':'Thursday','FRI':'Friday'}
TIMEPAT=re.compile(r'^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})')
def hh(h): 
    h=int(h); return h+12 if 1<=h<=8 else h
def page_grid(page):
    words=page.extract_words(x_tolerance=2,y_tolerance=2)
    # header lines
    hdr=[w for w in words if TIMEPAT.match(w['text'])]
    lines=[]
    for w in sorted(hdr,key=lambda w:(round(w['top']),w['x0'])):
        if lines and abs(lines[-1][0]['top']-w['top'])<4: lines[-1].append(w)
        else: lines.append([w])
    out=[]  # list of dict(section, cols[(start,cx)], cells{(day,start):text})
    secs=[w for w in words if w['text']=='Sec' and w['x0']<110]
    daylabs=[w for w in words if w['text'] in DAYS and w['x0']<110]
    for li,L in enumerate(lines):
        top=L[0]['top']; nxt=lines[li+1][0]['top'] if li+1<len(lines) else 10**6
        cols=[]
        for w in L:
            m=TIMEPAT.match(w['text']); cols.append((f"{hh(m.group(1)):02d}:{m.group(2)}",(w['x0']+w['x1'])/2))
        cols.sort(key=lambda c:c[1])
        # section label: nearest 'Sec' to header line
        s=min(secs,key=lambda w:abs(w['top']-top)) if secs else None
        label=None
        if s:
            nxtw=[w['text'] for w in words if abs(w['top']-s['top'])<3 and s['x1']<=w['x0']<110]
            label='Sec '+(nxtw[0] if nxtw else '?')
        days=sorted([d for d in daylabs if top<d['top']<nxt],key=lambda d:d['top'])
        cells={}
        for di,d in enumerate(days):
            y0=d['top']-3; y1=(days[di+1]['top']-3) if di+1<len(days) else (nxt-3 if nxt<10**6 else page.height)
            for w in words:
                if w['x0']<110 and w['text'] in DAYS: continue
                if y0<=w['top']<y1 and w['x0']>=110 and len(w['text'])>0:
                    cx=(w['x0']+w['x1'])/2
                    st=min(cols,key=lambda c:abs(c[1]-cx))[0]
                    cells.setdefault((DAYS[d['text']],st),[]).append(w)
        for k,v in cells.items():
            v.sort(key=lambda w:(round(w['top']/3),w['x0']))
            cells[k]=' '.join(w['text'] for w in v)
        out.append(dict(section=label,cols=[c[0] for c in cols],cells=cells,hdrtop=top))
    return out

def page_grid2(page):
    words=page.extract_words(x_tolerance=2,y_tolerance=2)
    hdr=[w for w in words if TIMEPAT.match(w['text'])]
    lines=[]
    for w in sorted(hdr,key=lambda w:(round(w['top']),w['x0'])):
        if lines and abs(lines[-1][0]['top']-w['top'])<4: lines[-1].append(w)
        else: lines.append([w])
    secs=[w for w in words if w['text']=='Sec' and w['x0']<110]
    daylabs=[w for w in words if w['text'] in DAYS and w['x0']<110]
    tables=page.find_tables()
    cells=[]
    for t in tables: cells+=list(t.cells)
    out=[]
    for li,L in enumerate(lines):
        top=L[0]['top']; nxt=lines[li+1][0]['top'] if li+1<len(lines) else 10**6
        cols=sorted([(f"{hh(TIMEPAT.match(w['text']).group(1)):02d}:{TIMEPAT.match(w['text']).group(2)}",(w['x0']+w['x1'])/2) for w in L],key=lambda c:c[1])
        s=min(secs,key=lambda w:abs(w['top']-top)) if secs else None
        label=None
        if s:
            nx=[w['text'] for w in words if abs(w['top']-s['top'])<3 and s['x1']<=w['x0']<110]
            label='Sec '+(nx[0] if nx else '?')
        days=sorted([d for d in daylabs if top<d['top']<nxt],key=lambda d:d['top'])
        res={}
        for di,d in enumerate(days):
            y0=d['top']-3; y1=(days[di+1]['top']-3) if di+1<len(days) else (nxt-3 if nxt<10**6 else page.height)
            for (x0,t0,x1,b0) in cells:
                if x1<=106 or (x1-x0)<25: continue
                if not (y0<=t0+1<y1): continue
                inside=[w for w in words if x0-1<=(w['x0']+w['x1'])/2<=x1+1 and t0-1<=(w['top']+w['bottom'])/2<=b0+1]
                txt=' '.join(w['text'] for w in sorted(inside,key=lambda w:(round(w['top']/3),w['x0'])))
                cov=[c[0] for c in cols if x0+2<=c[1]<=x1-2]
                for c in cov: res[(DAYS[d['text']],c)]=(res.get((DAYS[d['text']],c),'')+' '+txt).strip()
        out.append(dict(section=label,cols=[c[0] for c in cols],cells=res,hdrtop=top))
    return out

ROOMPATS=[
 (re.compile(r'TB\s*-?\s*(\d{3}(?:/\d{3})?)',re.I),lambda m:'TB-'+m.group(1)),
 (re.compile(r'TB\s*-\s*(\d{2})\b(?![\d/])',re.I),lambda m:'TB-1'+m.group(1)),
 (re.compile(r'(EB[12])\s*-?\s*(\d{3})',re.I),lambda m:m.group(1).upper()+'-'+m.group(2)),
 (re.compile(r'LRC\s*0*(\d{1,3})',re.I),lambda m:'LRC%03d'%int(m.group(1))),
 (re.compile(r'\bBYOD\b',re.I),lambda m:'BYOD'),
 (re.compile(r'AIC\s*-?\s*(\d{3})',re.I),lambda m:'AIC-'+m.group(1)),
 (re.compile(r'\bIM\s*-\s*(\d{3})',re.I),lambda m:'IM-'+m.group(1)),
 (re.compile(r'IET\s*Amphi\w*',re.I),lambda m:'IET Amphitheatre'),
 (re.compile(r'IM\s*Amphi\w*',re.I),lambda m:'IM Amphitheatre'),
]
def rooms_in(text):
    out=set()
    for pat,fn in ROOMPATS:
        for m in pat.finditer(text): out.add(fn(m))
    # wrapped tokens like 'EB1-' ... '103' split across lines
    for m in re.finditer(r'(EB[12])\s*-(?!\s*\d)',text):
        nums=re.findall(r'(?<![\d:/-])\b(\d{3})\b(?!\s*[:/-]\d)',text)
        for n in nums: out.add(m.group(1).upper()+'-'+n)
    return out
def clean(t):
    t=re.sub(r'(?<![\w(])[LUNCH](?![\w).])',' ',t)
    return re.sub(r'\s+',' ',t).strip()
def db_rows(sem_like):
    c=sqlite3.connect(BASE+'data/room_finder.db')
    d={}
    for sem,sec,day,st,room,subj,eid in c.execute("select semester,section,day,start_time,room_number,subject,entry_id from timetable_entries where semester=?",(sem_like,)):
        d.setdefault((sec,day,st),[]).append((room,eid,subj))
    return d
def to_m(t): h,m=t.split(':'); return int(h)*60+int(m)
def db_rows_overlap(sem):
    c=sqlite3.connect(BASE+'data/room_finder.db'); d={}
    for sec,day,st,en,room,eid,subj in c.execute("select section,day,start_time,end_time,room_number,entry_id,subject from timetable_entries where semester=?",(sem,)):
        d.setdefault((sec,day),[]).append((to_m(st),to_m(en),room,eid,subj))
    return d
def default_room(page,words_hdr_top,first_day_top):
    ws=page.extract_words(x_tolerance=2,y_tolerance=2)
    t=' '.join(w['text'] for w in ws if w['x0']<110 and words_hdr_top-30<=w['top']<first_day_top)
    r=rooms_in(t); return next(iter(r)) if r else None

def audit2(pdf_name,sem,sec_map,gridfn):
    """overlap-based: DB row covers slot if start<slot_end and end>slot_start"""
    dbo=db_rows_overlap(sem); issues=[]
    with pdfplumber.open(BASE+'data/timetable_pdfs/'+pdf_name) as pdf:
        for pi,pg in enumerate(pdf.pages):
            for g in gridfn(pg):
                sec=sec_map(g['section']); dflt=default_room(pg,g['hdrtop'],g['hdrtop']+60)
                for day in ['Monday','Tuesday','Wednesday','Thursday','Friday']:
                    for st in g['cols']:
                        txt=clean(g['cells'].get((day,st),'')); txt=re.sub(r'^[-\s]+$','',txt)
                        s0=to_m(st); s1=s0+50
                        rows=[r for r in dbo.get((sec,day),[]) if r[0]<s1 and r[1]>s0]
                        dbrooms={r[2] for r in rows}; pdfrooms=rooms_in(txt)
                        if txt and not rows: issues.append(('MISSING',pi,sec,day,st,sorted(pdfrooms),txt[:60]))
                        elif not txt and rows: issues.append(('EXTRA',pi,sec,day,st,sorted(dbrooms),[r[3] for r in rows]))
                        elif txt:
                            miss=pdfrooms-dbrooms
                            if miss: issues.append(('ROOM_NOT_IN_DB',pi,sec,day,st,sorted(miss),'db',sorted(dbrooms)))
                            extra=dbrooms-pdfrooms-({dflt} if dflt else set())-{'Unassigned'}
                            if extra: issues.append(('DB_ROOM_NOT_IN_PDF',pi,sec,day,st,sorted(extra),'pdf',sorted(pdfrooms),[r[3] for r in rows if r[2] in extra]))
    return issues

SECMAP5={'Sec A':'Sec A (CSE)','Sec B':'Sec B (CSE)','Sec C':'Sec C (CSAI)','Sec D':'Sec D (CSAI)'}
JOBS=[('Time Table 1st Sem.pdf','1st Semester',lambda s:s),
      ('Time Table 3rd sem.pdf','3rd Semester',lambda s:s),
      ('Time Table-5th Sem (1).pdf','5th Semester',lambda s:SECMAP5.get(s,s))]
# KNOWN-OK (not errors): ('ROOM_NOT_IN_DB', ... 'TB-110') -> TB-110 is not in rooms table; Coding Hours rooms 'Unassigned'.
if __name__=='__main__':
    total=0
    for pdf,sem,mp in JOBS:
        iss=audit2(pdf,sem,mp,page_grid2)
        print(f"===== {sem}: {len(iss)} issue(s)")
        for i in iss: print("  ",i)
        total+=len(iss)
    print("TOTAL",total); sys.exit(1 if total else 0)
