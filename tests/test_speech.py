import io
import wave

from fastapi.testclient import TestClient

import stt
from app import app


def pcm(seconds=1, rate=16000):
    buffer=io.BytesIO()
    with wave.open(buffer,'wb') as wav:
        wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(rate)
        wav.writeframes(b'\x00\x00'*int(rate*seconds))
    return buffer.getvalue()


def setup(monkeypatch,tmp_path):
    monkeypatch.setenv('SALON_DB',str(tmp_path/'app.sqlite3'))
    monkeypatch.delenv('SALON_SPEECH_MODES',raising=False)
    monkeypatch.delenv('SARVAM_API_KEY',raising=False)


def test_disabled_and_invalid_audio(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    with TestClient(app) as api:
        assert api.get('/api/speech').json()=={'modes':['browser']}
        def post(audio):
            return api.post('/api/speech',data={'backend':'local','language':'gu'},files={'file':('test.wav',audio,'audio/wav')})
        assert post(pcm()).status_code==404
        monkeypatch.setenv('SALON_SPEECH_MODES','local')
        assert post(pcm(rate=8000)).status_code==400
        assert post(pcm(seconds=16)).status_code==413


def test_switch_returns_editable_text_without_booking(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    monkeypatch.setenv('SALON_SPEECH_MODES','local,sarvam')
    monkeypatch.setenv('SARVAM_API_KEY','dummy-test-not-a-real-credential')
    monkeypatch.setattr(stt,'local',lambda audio,lang:'આવતીકાલે હેરકટ')
    monkeypatch.setattr(stt,'sarvam',lambda audio,lang,duration:'कल हेयरकट')
    with TestClient(app) as api:
        assert api.get('/api/speech').json()=={'modes':['browser','local','sarvam']}
        session=api.post('/api/sessions').json()['id']
        for backend,lang in [('local','gu'),('sarvam','hi')]:
            response=api.post('/api/speech',data={'backend':backend,'language':lang},files={'file':('test.wav',pcm(),'audio/wav')})
            assert response.status_code==200
            assert response.json()['backend']==backend
            assert response.json()['text']
        assert all(row['seed'] for row in api.get(f'/api/sessions/{session}').json()['bookings'])


def test_spoken_calendar_date(monkeypatch,tmp_path):
    from datetime import date
    from schedule import Clock
    from dialogue import parse_date
    now=Clock(date(2026,12,23),650)
    assert parse_date('ચોવીસ ડિસેમ્બરે સાંજે છ વાગ્યે',now)==('2026-12-24','  સાંજે છ વાગ્યે')
    assert parse_date('चौबीस दिसंबर शाम छह बजे',now)==('2026-12-24','  शाम छह बजे')
