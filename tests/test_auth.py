from datetime import date

import pytest
from fastapi.testclient import TestClient

import app as application
from app import app
from schedule import Clock

PASSWORD = 'correct horse battery'
ADMIN = 'Aavjo-demo-admin-2026'


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv('SALON_DB', str(tmp_path / 'auth.sqlite3'))
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.setattr(Clock, 'now', classmethod(lambda _: Clock(date(2026, 12, 23), 650)))
    application.THROTTLE.hits.clear()
    with TestClient(app) as client:
        yield client


def signup(api, email='asha@example.com'):
    return api.post('/api/auth/signup', json={'email': email, 'password': PASSWORD, 'name': 'Asha'})


def book_guest(api):
    session = api.post('/api/sessions').json()['id']
    api.post('/api/sessions/%s/turns' % session, json={'text': 'haircut tomorrow at 11:00', 'language': 'en'})
    done = api.post('/api/sessions/%s/turns' % session, json={'text': 'yes', 'language': 'en'}).json()
    assert done['booking_id']
    return session, done


def test_guest_can_still_book_without_account(api):
    session, done = book_guest(api)
    assert api.get('/api/me').json()['user'] is None
    rows = api.get('/api/schedule').json()['bookings']
    assert any(row['id'] == done['booking_id'] and row['user_id'] is None for row in rows)
    assert not any('customer_email' in row for row in rows)


def test_signup_sets_cookie_and_claims_guest_booking(api):
    session, done = book_guest(api)
    response = api.post('/api/auth/signup', json={'email': 'asha@example.com', 'password': PASSWORD, 'guest': session})
    assert response.status_code == 201
    cookie = response.headers['set-cookie']
    assert 'HttpOnly' in cookie and 'SameSite=lax' in cookie and 'Path=/' in cookie
    assert response.json()['claimed'] == 1
    mine = api.get('/api/me').json()
    assert mine['user']['email'] == 'asha@example.com'
    assert [row['id'] for row in mine['bookings']] == [done['booking_id']]
    assert api.post('/api/me/bookings/%s/cancel' % done['booking_id']).status_code == 200


def test_duplicate_email_and_weak_password_rejected(api):
    assert signup(api).status_code == 201
    assert signup(api).status_code == 409
    weak = api.post('/api/auth/signup', json={'email': 'new@example.com', 'password': 'short'})
    assert weak.status_code == 422


def test_signin_wrong_password_is_throttled(api):
    signup(api)
    api.post('/api/auth/signout')
    for _ in range(5):
        assert api.post('/api/auth/signin', json={'email': 'asha@example.com', 'password': 'wrong password'}).status_code == 401
    blocked = api.post('/api/auth/signin', json={'email': 'asha@example.com', 'password': PASSWORD})
    assert blocked.status_code == 429
    assert blocked.headers['retry-after']


def test_signin_success_and_signout(api):
    signup(api)
    api.post('/api/auth/signout')
    assert api.get('/api/me').json()['user'] is None
    ok = api.post('/api/auth/signin', json={'email': 'ASHA@example.com', 'password': PASSWORD})
    assert ok.status_code == 200 and ok.json()['user']['role'] == 'customer'
    assert api.get('/api/me').json()['user']['email'] == 'asha@example.com'
    api.post('/api/auth/signout')
    assert api.get('/api/me').json()['user'] is None


def test_admin_board_requires_admin_and_can_cancel_block_and_edit(api):
    assert api.get('/api/admin/day').status_code == 403
    signup(api)
    assert api.get('/api/admin/day').status_code == 403
    api.post('/api/auth/signout')
    assert api.post('/api/auth/signin', json={'email': 'admin@aavjo.demo', 'password': ADMIN}).status_code == 200
    board = api.get('/api/admin/day?day=2026-12-24').json()
    assert board['day'] == '2026-12-24'
    assert api.post('/api/admin/blocks', json={'day': '2026-12-24', 'minute': 660, 'reason': 'Lunch'}).status_code == 201
    assert api.post('/api/admin/blocks', json={'day': '2026-12-24', 'minute': 660}).status_code == 409
    assert api.patch('/api/admin/services/facial', json={'price_inr': 950}).json()['services']['facial']['price'] == 950
    assert api.patch('/api/admin/services/facial', json={'duration': 20}).status_code == 422
    seeded = [row for row in board['bookings'] if row['seed']]
    assert api.post('/api/admin/appointments/%s/cancel' % seeded[0]['id']).status_code == 200


def test_blocked_slot_is_not_offered(api):
    api.post('/api/auth/signin', json={'email': 'admin@aavjo.demo', 'password': ADMIN})
    api.post('/api/admin/blocks', json={'day': '2026-12-24', 'minute': 660})
    api.post('/api/auth/signout')
    session = api.post('/api/sessions').json()['id']
    offer = api.post('/api/sessions/%s/turns' % session, json={'text': 'haircut tomorrow at 11:00', 'language': 'en'}).json()
    assert offer['keys'][0] == 'busy'
    assert offer['details']['minute'] != 660
    confirmed = api.post('/api/sessions/%s/turns' % session, json={'text': 'yes', 'language': 'en'}).json()
    assert confirmed['booking_id']
    assert confirmed['details']['minute'] == offer['details']['minute']
