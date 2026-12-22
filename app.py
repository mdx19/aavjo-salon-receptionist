"""FastAPI serves the page and isolated, SQLite-backed demo sessions."""
import json
import os
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints

from dialogue import BOOKING_GRAPH, fresh
from schedule import Clock

ROOT = Path(__file__).resolve().parent


@contextmanager
def connection():
    path = os.getenv('SALON_DB', str(ROOT / 'salon.sqlite3'))
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    try:
        with conn:
            yield conn
    finally:
        conn.close()


@asynccontextmanager
async def lifespan(_):
    with connection() as db:
        db.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY, draft TEXT NOT NULL, updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS appointments (
            id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            service TEXT NOT NULL CHECK(service IN ('haircut','beard','facial')),
            day TEXT NOT NULL, minute INTEGER NOT NULL, seed INTEGER NOT NULL DEFAULT 0,
            UNIQUE(session_id, day, minute)
        );
        ''')
    yield


app = FastAPI(title='Aavjo Salon demo', version='1.0.0', lifespan=lifespan)
app.mount('/static', StaticFiles(directory=ROOT / 'web'), name='static')


class Input(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=280)]
    language: Literal['gu', 'hi', 'en'] = 'gu'


def rows(db, session):
    query = 'SELECT id, service, day, minute, seed FROM appointments WHERE session_id=? ORDER BY day, minute'
    return [dict(row) for row in db.execute(query, (session,))]


@app.get('/', include_in_schema=False)
def index():
    return FileResponse(ROOT / 'web' / 'index.html')


@app.get('/health', include_in_schema=False)
def health():
    with connection() as db:
        db.execute('SELECT 1 FROM sessions LIMIT 1')
    return {'status':'ok'}


@app.post('/api/sessions', status_code=201)
def create_session():
    session, draft, now = uuid4().hex, fresh(), Clock.now()
    with connection() as db:
        db.execute("DELETE FROM sessions WHERE updated < datetime('now', '-2 days')")
        db.execute('INSERT INTO sessions(id,draft) VALUES (?,?)', (session, json.dumps(draft)))
        tomorrow = (now.day + timedelta(days=1)).isoformat()
        db.execute('INSERT INTO appointments(session_id,service,day,minute,seed) VALUES (?,?,?,?,1)',
                   (session, 'haircut', tomorrow, 17 * 60))
        return dict(id=session, draft=draft, bookings=rows(db, session), today=now.day)


@app.get('/api/sessions/{session_id}')
def read_session(session_id: UUID):
    session = session_id.hex
    with connection() as db:
        row = db.execute('SELECT draft FROM sessions WHERE id=?', (session,)).fetchone()
        if not row:
            raise HTTPException(404, 'Demo session has expired.')
        return dict(id=session, draft=json.loads(row['draft']), bookings=rows(db, session), today=Clock.now().day)


@app.post('/api/sessions/{session_id}/turns')
def turn(session_id: UUID, payload: Input):
    session = session_id.hex
    with connection() as db:
        # Lock before reading availability and writing the resulting booking.
        # A second request must see the first request's committed state.
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT draft FROM sessions WHERE id=?', (session,)).fetchone()
        if not row:
            raise HTTPException(404, 'Demo session has expired.')
        booked = rows(db, session)
        now = Clock.now()
        result = BOOKING_GRAPH.invoke(dict(text=payload.text, language=payload.language,
                                           draft=json.loads(row['draft']), booked=booked, now=now))
        commit = result.get('commit')
        booking_id = None
        if commit:
            cursor = db.execute('INSERT INTO appointments(session_id,service,day,minute) VALUES (?,?,?,?)',
                                (session, commit['service'], commit['day'], commit['minute']))
            booking_id = cursor.lastrowid
        db.execute('UPDATE sessions SET draft=?, updated=CURRENT_TIMESTAMP WHERE id=?', (json.dumps(result['draft']), session))
        return dict(language=result['language'], draft=result['draft'], keys=result['keys'], details=result.get('details'),
                    booking_id=booking_id, bookings=rows(db, session), today=now.day)
