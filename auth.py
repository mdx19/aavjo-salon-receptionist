"""Password hashing, session cookies and sign-in throttling. No third-party service."""
import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

ITERATIONS = 240_000
ALGORITHM = 'pbkdf2_sha256'
COOKIE = 'aavjo_session'
SESSION_DAYS = 7
EMAIL = re.compile(r'^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$')
IST = timezone(timedelta(hours=5, minutes=30))


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, ITERATIONS)
    return f'{ALGORITHM}${ITERATIONS}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}'


def verify_password(password, stored):
    try:
        algorithm, rounds, salt, expected = (stored or '').split('$')
        if algorithm != ALGORITHM:
            return False
        digest = hashlib.pbkdf2_hmac('sha256', password.encode(), base64.b64decode(salt), int(rounds))
        return hmac.compare_digest(digest, base64.b64decode(expected))
    except (ValueError, TypeError):
        return False


def clean_email(value):
    email = (value or '').strip().lower()
    return email if len(email) <= 254 and EMAIL.match(email) else None


def password_problem(password):
    if len(password or '') < 10:
        return 'Use at least 10 characters.'
    if password.lower() in {'password12', 'password123', '12345678910'} or len(set(password)) < 4:
        return 'Choose a less predictable password.'
    return None


def new_token():
    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode()).hexdigest()


def token_hash(token):
    return hashlib.sha256((token or '').encode()).hexdigest()


def expiry():
    return datetime.now(IST) + timedelta(days=SESSION_DAYS)


def cookie_secure(request):
    setting = os.getenv('SALON_COOKIE_SECURE', 'auto').lower()
    if setting in {'0', 'false', 'no'}:
        return False
    if setting in {'1', 'true', 'yes'}:
        return True
    forwarded = request.headers.get('x-forwarded-proto', '')
    return request.url.scheme == 'https' or forwarded.split(',')[0].strip() == 'https'


class Throttle:
    """Per-email and per-client sliding windows, kept in this process."""

    def __init__(self, limit=5, window=300, ip_limit=20):
        self.limit, self.window, self.ip_limit = limit, window, ip_limit
        self.hits = defaultdict(deque)
        self._last_clean = time.monotonic()

    def check(self, email, client):
        now = time.monotonic()
        if now - self._last_clean > self.window:
            for key in [k for k, q in self.hits.items() if not q or now - q[-1] > self.window]:
                self.hits.pop(key, None)
            self._last_clean = now
        for key, cap in ((f'email:{email}', self.limit), (f'ip:{client}', self.ip_limit)):
            queue = self.hits[key]
            while queue and now - queue[0] > self.window:
                queue.popleft()
            if len(queue) >= cap:
                return max(1, round(self.window - (now - queue[0])))
        return 0

    def record(self, email, client):
        now = time.monotonic()
        self.hits[f'email:{email}'].append(now)
        self.hits[f'ip:{client}'].append(now)

    def clear(self, email):
        self.hits.pop(f'email:{email}', None)
