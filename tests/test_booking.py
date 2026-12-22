from concurrent.futures import ThreadPoolExecutor
from datetime import date

from fastapi.testclient import TestClient

from app import app
from schedule import Clock


def client(tmp_path, monkeypatch):
    monkeypatch.setenv('SALON_DB', str(tmp_path / 'bookings.sqlite3'))
    monkeypatch.setattr(Clock, 'now', classmethod(lambda _: Clock(date(2026, 12, 23), 650)))
    return TestClient(app)


def start(api):
    response = api.post('/api/sessions')
    assert response.status_code == 201
    return response.json()['id']


def turn(api, session, text, language='gu'):
    response = api.post(f'/api/sessions/{session}/turns', json={'text':text,'language':language})
    assert response.status_code == 200, response.text
    return response.json()


def test_gujarati_ambiguous_then_nearest_then_confirm(tmp_path, monkeypatch):
    with client(tmp_path, monkeypatch) as api:
        session = start(api)
        request = turn(api, session, 'મારે કાલે સાંજે પાંચ વાગ્યે haircut કરાવવો છે.')
        assert request['keys'] == ['ambiguous']
        assert request['draft']['minute'] == 1020
        offer = turn(api, session, 'આવતીકાલે')
        assert offer['keys'] == ['busy','confirm']
        assert offer['details']['minute'] == 1050
        assert [b['seed'] for b in offer['bookings']] == [1]
        done = turn(api, session, 'હા, બુક કરો')
        assert done['keys'] == ['done']
        assert done['bookings'][1]['minute'] == 1050
        assert api.get(f'/api/sessions/{session}').json()['bookings'] == done['bookings']
        assert turn(api, session, 'હા, બુક કરો')['booking_id'] is None


def test_hindi_code_switch_and_change(tmp_path, monkeypatch):
    with client(tmp_path, monkeypatch) as api:
        session = start(api)
        unclear = turn(api, session, 'परसों facial करवाना है, शाम चार बजे।')
        assert unclear['language'] == 'hi'
        assert unclear['keys'] == ['ambiguous']
        readback = turn(api, session, 'आने वाले परसों', 'hi')
        assert readback['details']['minute'] == 960
        assert readback['details']['day'] == '2026-12-25'
        update = turn(api, session, 'नहीं, शाम छह बजे कर दीजिए।', 'hi')
        assert update['details']['minute'] == 1080
        assert update['booking_id'] is None
        done = turn(api, session, 'हाँ, बुक करें', 'hi')
        assert done['details']['service'] == 'facial'
        assert done['booking_id']


def test_facial_rejects_overlap_and_late_finish(tmp_path, monkeypatch):
    with client(tmp_path, monkeypatch) as api:
        session = start(api)
        overlap = turn(api, session, 'facial tomorrow at 16:30', 'en')
        assert overlap['keys'][0] == 'busy'
        assert overlap['details']['minute'] == 960
        past = turn(api, session, '18:30', 'en')
        assert past['keys'][0] == 'off'
        assert past['details']['minute'] == 1080
        cancelled = turn(api, session, 'cancel', 'en')
        assert cancelled['keys'] == ['cancel']
        assert not cancelled['booking_id']


def test_sessions_isolated_and_concurrent_confirmation_is_single_write(tmp_path, monkeypatch):
    with client(tmp_path, monkeypatch) as api:
        session, other = start(api), start(api)
        proposed = turn(api, session, 'haircut tomorrow at 11:00', 'en')
        assert proposed['keys'][0] == 'recap'
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(turn,api,session,'yes','en') for _ in range(2)]
            assert sum(bool(job.result()['booking_id']) for job in jobs) == 1
        # The salon schedule is shared, so the other browser sees the same bookings.
        shared = api.get(f'/api/sessions/{other}').json()['bookings']
        assert len(shared) == 2 and all(row['status'] == 'confirmed' for row in shared)


def test_invalid_dates_and_native_digits(tmp_path, monkeypatch):
    with client(tmp_path, monkeypatch) as api:
        session = start(api)
        bad = turn(api, session, 'દાઢી ૩૧/૨/૨૦૨૭ ૧૫:૩૦')
        assert bad['keys'] == ['dateBad']
        good = turn(api, session, '૨૪/૧૨/૨૦૨૬')
        assert good['details']['minute'] == 930
        assert good['details']['day'] == '2026-12-24'
