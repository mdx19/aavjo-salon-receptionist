"""One data-access boundary, so the storage engine is a configuration choice.

The SQL is written once with `?` placeholders. A Postgres URL is translated to
`%s` and the right identity type at execution, so moving off SQLite is a
DATABASE_URL change plus the psycopg driver, not a rewrite.
"""
import hashlib
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
ROOT = Path(__file__).resolve().parent
TABLES = ('users', 'auth_sessions', 'guest_sessions', 'appointments', 'blocked_slots', 'services')

SQLITE_SCHEMA = '''
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE, name TEXT NOT NULL DEFAULT '',
    password_hash TEXT, google_sub TEXT UNIQUE,
    role TEXT NOT NULL DEFAULT 'customer' CHECK(role IN ('customer','admin')),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS guest_sessions (
    id TEXT PRIMARY KEY, draft TEXT NOT NULL,
    updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    guest_session TEXT,
    service TEXT NOT NULL, day TEXT NOT NULL, minute INTEGER NOT NULL,
    price_inr INTEGER, seed INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'confirmed' CHECK(status IN ('confirmed','cancelled')),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS appointments_day ON appointments(day, minute);
CREATE TABLE IF NOT EXISTS blocked_slots (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, minute INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT '', UNIQUE(day, minute));
CREATE TABLE IF NOT EXISTS services (
    name TEXT PRIMARY KEY, label TEXT NOT NULL, duration INTEGER NOT NULL,
    price_inr INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1);
'''

POSTGRES_SCHEMA = SQLITE_SCHEMA.replace('INTEGER PRIMARY KEY AUTOINCREMENT', 'SERIAL PRIMARY KEY')
NOTHING = object()


class StorageError(RuntimeError):
    pass


class Database:
    """A DB-API connection factory that hides the placeholder difference."""

    def __init__(self, url=None):
        self.url = url or os.getenv('DATABASE_URL') or f'sqlite:///{os.getenv("SALON_DB", str(ROOT / "salon.sqlite3"))}'
        self.dialect = 'postgres' if self.url.startswith(('postgres://', 'postgresql://')) else 'sqlite'
        self._lock = threading.Lock()

    @property
    def schema(self):
        return POSTGRES_SCHEMA if self.dialect == 'postgres' else SQLITE_SCHEMA

    def connect(self):
        if self.dialect == 'sqlite':
            path = self.url.removeprefix('sqlite:///')
            conn = sqlite3.connect(path, timeout=10, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys=ON')
            return conn
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise StorageError('Postgres needs the psycopg driver: pip install psycopg[binary]') from exc
        return psycopg.connect(self.url, row_factory=dict_row)

    def statement(self, sql):
        return sql.replace('?', '%s') if self.dialect == 'postgres' else sql

    @contextmanager
    def transaction(self, write=False):
        conn = self.connect()
        try:
            if self.dialect == 'sqlite':
                conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            cursor = conn.cursor()
            yield cursor
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def rows(self, cursor):
        return [dict(row) for row in cursor.fetchall()]


class Repository:
    """All reads and writes the app performs. Nothing above this layer holds SQL."""

    def __init__(self, database=None):
        self.db = database or Database()
        self._lock = threading.Lock()

    # Schema and seed
    def initialise(self):
        conn = self.db.connect()
        try:
            for statement in filter(str.strip, self.db.schema.split(';')):
                conn.execute(self.db.statement(statement))
            if self.db.dialect == 'sqlite':
                conn.execute('PRAGMA journal_mode=WAL')
            conn.commit()
        finally:
            conn.close()
        self.seed()

    def seed(self, admin_email='admin@aavjo.demo', admin_hash=None):
        services = [('haircut', 'Haircut', 30, 250), ('beard', 'Beard trim', 30, 150), ('facial', 'Facial', 60, 900)]
        with self.db.transaction(write=True) as cur:
            for row in services:
                cur.execute(self.db.statement(
                    'INSERT INTO services(name,label,duration,price_inr) VALUES (?,?,?,?) ON CONFLICT(name) DO NOTHING'), row)
            if admin_hash:
                cur.execute(self.db.statement(
                    "INSERT INTO users(email,name,password_hash,role) VALUES (?,?,?,'admin') ON CONFLICT(email) DO NOTHING"),
                    (admin_email, 'Demo admin', admin_hash))
            tomorrow = (datetime.now(IST).date() + timedelta(days=1)).isoformat()
            existing = self._one(cur, 'SELECT id FROM appointments WHERE seed=1 AND day=?', (tomorrow,))
            if not existing:
                cur.execute(self.db.statement(
                    "INSERT INTO appointments(service,day,minute,price_inr,seed) VALUES ('haircut',?,?,?,1)"),
                    (tomorrow, 17 * 60, 250))

    def _one(self, cur, sql, params=()):
        cur.execute(self.db.statement(sql), params)
        row = cur.fetchone()
        return dict(row) if row else None

    # Services
    def services(self):
        with self.db.transaction() as cur:
            cur.execute('SELECT name,label,duration,price_inr,active FROM services ORDER BY duration, name')
            return {row['name']: {'label':row['label'], 'duration':row['duration'], 'price':row['price_inr'], 'active':bool(row['active'])}
                    for row in self.db.rows(cur)}

    def update_service(self, name, label=None, duration=None, price=None, active=None):
        fields, values = [], []
        for column, value in (('label', label), ('duration', duration), ('price_inr', price), ('active', active)):
            if value is not None:
                fields.append(f'{column}=?')
                values.append(int(value) if column == 'active' else value)
        if not fields:
            return False
        with self.db.transaction(write=True) as cur:
            cur.execute(self.db.statement(f"UPDATE services SET {', '.join(fields)} WHERE name=?"), (*values, name))
            return cur.rowcount > 0

    # Guest conversation drafts
    def create_guest_session(self, session_id, draft_json):
        with self.db.transaction(write=True) as cur:
            cur.execute(self.db.statement('DELETE FROM guest_sessions WHERE updated < ?'),
                        ((datetime.now(IST) - timedelta(days=2)).isoformat(sep=' '),))
            cur.execute(self.db.statement('INSERT INTO guest_sessions(id,draft) VALUES (?,?)'), (session_id, draft_json))

    def guest_draft(self, session_id):
        with self.db.transaction() as cur:
            row = self._one(cur, 'SELECT draft FROM guest_sessions WHERE id=?', (session_id,))
            return row['draft'] if row else None

    def save_guest_draft(self, session_id, draft_json):
        with self.db.transaction(write=True) as cur:
            cur.execute(self.db.statement('UPDATE guest_sessions SET draft=? WHERE id=?'), (draft_json, session_id))
            return cur.rowcount > 0

    # Users and sessions
    def create_user(self, email, name, password_hash, role='customer'):
        try:
            with self.db.transaction(write=True) as cur:
                cur.execute(self.db.statement('INSERT INTO users(email,name,password_hash,role) VALUES (?,?,?,?)'),
                            (email, name, password_hash, role))
                return self._last_id(cur)
        except Exception as exc:
            if 'unique' in str(exc).lower() or 'duplicate' in str(exc).lower():
                return None
            raise

    def _last_id(self, cur):
        if self.db.dialect == 'postgres':
            cur.execute('SELECT LASTVAL() AS id')
            return dict(cur.fetchone())['id']
        return cur.lastrowid

    def user_by_email(self, email):
        with self.db.transaction() as cur:
            return self._one(cur, 'SELECT id,email,name,password_hash,role FROM users WHERE email=?', (email,))

    def user_by_id(self, user_id):
        with self.db.transaction() as cur:
            return self._one(cur, 'SELECT id,email,name,password_hash,role FROM users WHERE id=?', (user_id,))

    def start_auth_session(self, token_hash, user_id, expires):
        with self.db.transaction(write=True) as cur:
            cur.execute(self.db.statement('DELETE FROM auth_sessions WHERE expires < ?'),
                        (datetime.now(IST).isoformat(sep=' '),))
            cur.execute(self.db.statement('INSERT INTO auth_sessions(token_hash,user_id,expires) VALUES (?,?,?)'),
                        (token_hash, user_id, expires.isoformat(sep=' ')))

    def user_for_token(self, token_hash):
        with self.db.transaction() as cur:
            return self._one(cur, '''SELECT u.id,u.email,u.name,u.role FROM auth_sessions s
                                     JOIN users u ON u.id=s.user_id
                                     WHERE s.token_hash=? AND s.expires > ?''',
                             (token_hash, datetime.now(IST).isoformat(sep=' ')))

    def end_auth_session(self, token_hash):
        with self.db.transaction(write=True) as cur:
            cur.execute(self.db.statement('DELETE FROM auth_sessions WHERE token_hash=?'), (token_hash,))

    def claim_guest_bookings(self, user_id, guest_session):
        """Attach bookings this browser made as a guest to the account that signs in."""
        with self.db.transaction(write=True) as cur:
            cur.execute(self.db.statement(
                'UPDATE appointments SET user_id=? WHERE guest_session=? AND user_id IS NULL'), (user_id, guest_session))
            return cur.rowcount

    # Appointments
    def appointments(self, day=None, user_id=None):
        sql = '''SELECT a.id,a.user_id,a.service,a.day,a.minute,a.price_inr,a.seed,a.status,
                        u.email AS customer_email, u.name AS customer_name
                 FROM appointments a LEFT JOIN users u ON u.id=a.user_id WHERE a.status='confirmed' '''
        params = []
        if day:
            sql += ' AND a.day=?'
            params.append(day)
        if user_id is not None:
            sql += ' AND a.user_id=?'
            params.append(user_id)
        sql += ' ORDER BY a.day, a.minute'
        with self.db.transaction() as cur:
            cur.execute(self.db.statement(sql), tuple(params))
            return self.db.rows(cur)

    def blocks(self, day=None):
        sql = 'SELECT id,day,minute,reason FROM blocked_slots'
        params = ()
        if day:
            sql, params = sql + ' WHERE day=?', (day,)
        with self.db.transaction() as cur:
            cur.execute(self.db.statement(sql + ' ORDER BY day, minute'), params)
            return self.db.rows(cur)

    def add_block(self, day, minute, reason=''):
        try:
            with self.db.transaction(write=True) as cur:
                cur.execute(self.db.statement('INSERT INTO blocked_slots(day,minute,reason) VALUES (?,?,?)'), (day, minute, reason))
                return True
        except Exception as exc:
            if 'unique' in str(exc).lower() or 'duplicate' in str(exc).lower():
                return False
            raise

    def remove_block(self, block_id):
        with self.db.transaction(write=True) as cur:
            cur.execute(self.db.statement('DELETE FROM blocked_slots WHERE id=?'), (block_id,))
            return cur.rowcount > 0

    def book(self, slot, durations, user_id=None, guest_session=None, price=None):
        """Check and insert inside one write transaction so two confirmations cannot both win."""
        day, minute, service = slot['day'], slot['minute'], slot['service']
        with self.db.transaction(write=True) as cur:
            cur.execute(self.db.statement(
                "SELECT service,minute FROM appointments WHERE day=? AND status='confirmed'"), (day,))
            taken = self.db.rows(cur)
            cur.execute(self.db.statement('SELECT minute FROM blocked_slots WHERE day=?'), (day,))
            blocked = {row['minute'] for row in self.db.rows(cur)}
            start, end = minute, minute + durations[service]
            for row in taken:
                if row['minute'] < end and start < row['minute'] + durations.get(row['service'], 30):
                    return None
            if any(b < end and start < b + 30 for b in blocked):
                return None
            cur.execute(self.db.statement(
                'INSERT INTO appointments(user_id,guest_session,service,day,minute,price_inr) VALUES (?,?,?,?,?,?)'),
                (user_id, guest_session, service, day, minute, price))
            return self._last_id(cur)

    def cancel(self, booking_id, user_id=None):
        with self.db.transaction(write=True) as cur:
            if user_id is None:
                cur.execute(self.db.statement("UPDATE appointments SET status='cancelled' WHERE id=? AND status='confirmed'"), (booking_id,))
            else:
                cur.execute(self.db.statement(
                    "UPDATE appointments SET status='cancelled' WHERE id=? AND user_id=? AND status='confirmed'"),
                    (booking_id, user_id))
            return cur.rowcount > 0

    def find_blocking(self, slot, durations):
        """Availability for the dialogue, read without holding a write lock."""
        day = slot['day']
        with self.db.transaction() as cur:
            cur.execute(self.db.statement(
                "SELECT service,minute FROM appointments WHERE day=? AND status='confirmed'"), (day,))
            taken = self.db.rows(cur)
            cur.execute(self.db.statement('SELECT minute FROM blocked_slots WHERE day=?'), (day,))
            blocked = [row['minute'] for row in self.db.rows(cur)]
        return taken, blocked
