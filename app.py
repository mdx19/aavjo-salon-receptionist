"""FastAPI serves the page, guest booking, accounts and the admin board."""
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints

import auth
import google_oauth as google
from dialogue import BOOKING_GRAPH, fresh
from repository import Repository
from schedule import Clock
from stt import MAX_BYTES, SpeechError, modes, transcribe

ROOT = Path(__file__).resolve().parent
THROTTLE = auth.Throttle()


def repo():
    return Repository()


@asynccontextmanager
async def lifespan(_):
    store = repo()
    store.initialise()
    store.seed(admin_hash=auth.hash_password(os.getenv('SALON_ADMIN_PASSWORD') or 'Aavjo-demo-admin-2026'))
    yield


app = FastAPI(title='Aavjo Salon demo', version='1.1.0', lifespan=lifespan)
app.mount('/static', StaticFiles(directory=ROOT / 'web'), name='static')


class Input(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=280)]
    language: Literal['gu', 'hi', 'en'] = 'gu'


class Credentials(BaseModel):
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=254)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = ''
    guest: Annotated[str, StringConstraints(max_length=64)] = ''


class Block(BaseModel):
    day: str
    minute: int
    reason: Annotated[str, StringConstraints(max_length=80)] = ''


class ServiceEdit(BaseModel):
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] | None = None
    duration: int | None = None
    price_inr: int | None = None
    active: bool | None = None


def current_user(aavjo_session: Annotated[str | None, Cookie()] = None):
    if not aavjo_session:
        return None
    return repo().user_for_token(auth.token_hash(aavjo_session))


def require_admin(user=Depends(current_user)):
    if not user or user['role'] != 'admin':
        raise HTTPException(403, 'Admin sign-in required.')
    return user


def schedule_payload(store=None, day=None, include_customer=False):
    """Public responses carry the schedule, never a customer's email."""
    store = store or repo()
    bookings = store.appointments(day=day)
    if not include_customer:
        bookings = [{key:value for key, value in row.items() if key not in ('customer_email', 'customer_name')}
                    for row in bookings]
    return {'bookings':bookings, 'blocks':store.blocks(day=day), 'services':store.services()}


def sign_in_response(response, request, user, guest):
    token, digest = auth.new_token()
    repo().start_auth_session(digest, user['id'], auth.expiry())
    claimed = repo().claim_guest_bookings(user['id'], guest) if guest else 0
    response.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True,
                        samesite='lax', secure=auth.cookie_secure(request), path='/')
    return {'user':{'email':user['email'], 'name':user['name'], 'role':user['role']}, 'claimed':claimed}


@app.get('/', include_in_schema=False)
def index():
    return FileResponse(ROOT / 'web' / 'index.html')


@app.get('/health', include_in_schema=False)
def health():
    repo().services()
    return {'status':'ok'}


@app.get('/api/schedule')
def schedule():
    return schedule_payload()


@app.post('/api/sessions', status_code=201)
def create_session():
    session, draft, now = uuid4().hex, fresh(), Clock.now()
    repo().create_guest_session(session, json.dumps(draft))
    return {'id':session, 'draft':draft, 'today':now.day, **schedule_payload()}


@app.get('/api/sessions/{session_id}')
def read_session(session_id: UUID):
    draft = repo().guest_draft(session_id.hex)
    if draft is None:
        raise HTTPException(404, 'Demo session has expired.')
    return {'id':session_id.hex, 'draft':json.loads(draft), 'today':Clock.now().day, **schedule_payload()}


@app.post('/api/sessions/{session_id}/turns')
def turn(session_id: UUID, payload: Input, user=Depends(current_user)):
    session = session_id.hex
    store = repo()
    draft = store.guest_draft(session)
    if draft is None:
        raise HTTPException(404, 'Demo session has expired.')
    services = store.services()
    durations = {name:item['duration'] for name,item in services.items()}
    now = Clock.now()
    booked = store.appointments()
    blocked = {}
    for row in store.blocks():
        blocked.setdefault(row['day'], []).append(row['minute'])
    result = BOOKING_GRAPH.invoke(dict(text=payload.text, language=payload.language, draft=json.loads(draft),
                                       booked=booked, blocked=blocked, durations=durations, now=now))
    commit, booking_id = result.get('commit'), None
    if commit:
        price = services.get(commit['service'], {}).get('price')
        booking_id = store.book(commit, durations, user_id=user['id'] if user else None,
                                guest_session=None if user else session, price=price)
    store.save_guest_draft(session, json.dumps(result['draft']))
    keys = result['keys'] if booking_id or not commit else ['conflict']
    return {'language':result['language'], 'draft':result['draft'], 'keys':keys, 'details':result.get('details'),
            'booking_id':booking_id, 'today':now.day, **schedule_payload(store)}


@app.post('/api/auth/signup', status_code=201)
def signup(payload: Credentials, request: Request, response: Response):
    email = auth.clean_email(payload.email)
    if not email:
        raise HTTPException(422, 'Enter a valid email address.')
    problem = auth.password_problem(payload.password)
    if problem:
        raise HTTPException(422, problem)
    name = payload.name or email.split('@')[0]
    user_id = repo().create_user(email, name, auth.hash_password(payload.password))
    if not user_id:
        raise HTTPException(409, 'That email already has an account. Sign in instead.')
    return sign_in_response(response, request, {'id':user_id, 'email':email, 'name':name, 'role':'customer'}, payload.guest)


@app.post('/api/auth/signin')
def signin(payload: Credentials, request: Request, response: Response):
    email = auth.clean_email(payload.email) or ''
    client = request.client.host if request.client else 'unknown'
    wait = THROTTLE.check(email, client)
    if wait:
        raise HTTPException(429, f'Too many attempts. Try again in {wait} seconds.', headers={'Retry-After':str(wait)})
    user = repo().user_by_email(email)
    if not user or not user['password_hash'] or not auth.verify_password(payload.password, user['password_hash']):
        THROTTLE.record(email, client)
        raise HTTPException(401, 'Email or password is not correct.')
    THROTTLE.clear(email)
    return sign_in_response(response, request, user, payload.guest)


@app.post('/api/auth/signout')
def signout(response: Response, aavjo_session: Annotated[str | None, Cookie()] = None):
    if aavjo_session:
        repo().end_auth_session(auth.token_hash(aavjo_session))
    response.delete_cookie(auth.COOKIE, path='/')
    return {'signed_out':True}


@app.get('/api/auth/methods')
def auth_methods():
    return {'google':google.enabled(), 'password':True}


GOOGLE_STATE = 'aavjo_oauth_state'


@app.get('/auth/google/start', include_in_schema=False)
def google_start(request: Request, guest: str = ''):
    if not google.enabled():
        raise HTTPException(503, 'Google sign-in is not configured on this deployment.')
    state = secrets.token_urlsafe(24)
    response = RedirectResponse(google.authorize_url(request, state), status_code=303)
    response.set_cookie(GOOGLE_STATE, f'{state}:{guest[:64]}', max_age=600, httponly=True,
                        samesite='lax', secure=auth.cookie_secure(request), path='/')
    return response


@app.get('/auth/google/callback', include_in_schema=False)
def google_callback(request: Request, code: str = '', state: str = '', error: str = '',
                    aavjo_oauth_state: Annotated[str | None, Cookie()] = None):
    if error or not code:
        return RedirectResponse('/?google=denied', status_code=303)
    expected, _, guest = (aavjo_oauth_state or '').partition(':')
    if not expected or not secrets.compare_digest(expected, state):
        return RedirectResponse('/?google=state', status_code=303)
    try:
        profile = google.exchange(code, request)
    except google.GoogleError:
        return RedirectResponse('/?google=error', status_code=303)
    if not profile['email'] or not profile['verified']:
        return RedirectResponse('/?google=unverified', status_code=303)
    user = repo().user_by_email(profile['email'])
    if not user:
        user_id = repo().create_user(profile['email'], profile['name'], None)
        user = repo().user_by_id(user_id) if user_id else repo().user_by_email(profile['email'])
    if not user:
        return RedirectResponse('/?google=error', status_code=303)
    response = RedirectResponse('/', status_code=303)
    sign_in_response(response, request, user, guest)
    response.delete_cookie(GOOGLE_STATE, path='/')
    return response


@app.get('/api/me')
def me(user=Depends(current_user)):
    if not user:
        return {'user':None, 'bookings':[]}
    return {'user':{'email':user['email'], 'name':user['name'], 'role':user['role']},
            'bookings':repo().appointments(user_id=user['id'])}


@app.post('/api/me/bookings/{booking_id}/cancel')
def cancel_own(booking_id: int, user=Depends(current_user)):
    if not user:
        raise HTTPException(401, 'Sign in to manage your bookings.')
    if not repo().cancel(booking_id, user_id=user['id']):
        raise HTTPException(404, 'No such booking on this account.')
    return {'cancelled':booking_id, **schedule_payload()}


@app.get('/api/admin/day')
def admin_day(day: str | None = None, user=Depends(require_admin)):
    target = day or Clock.now().day
    return {'day':target, **schedule_payload(day=target, include_customer=True)}


@app.post('/api/admin/appointments/{booking_id}/cancel')
def admin_cancel(booking_id: int, user=Depends(require_admin)):
    if not repo().cancel(booking_id):
        raise HTTPException(404, 'Booking not found or already cancelled.')
    return {'cancelled':booking_id}


@app.post('/api/admin/blocks', status_code=201)
def admin_block(payload: Block, user=Depends(require_admin)):
    if not 0 <= payload.minute < 1440 or payload.minute % 30:
        raise HTTPException(422, 'Block a half-hour start between 00:00 and 23:30.')
    if not repo().add_block(payload.day, payload.minute, payload.reason):
        raise HTTPException(409, 'That slot is already blocked.')
    return {'blocked':{'day':payload.day, 'minute':payload.minute}}


@app.delete('/api/admin/blocks/{block_id}')
def admin_unblock(block_id: int, user=Depends(require_admin)):
    if not repo().remove_block(block_id):
        raise HTTPException(404, 'Block not found.')
    return {'removed':block_id}


@app.patch('/api/admin/services/{name}')
def admin_service(name: str, payload: ServiceEdit, user=Depends(require_admin)):
    if name not in repo().services():
        raise HTTPException(404, 'Unknown service.')
    if payload.duration is not None and payload.duration not in (15, 30, 45, 60, 90):
        raise HTTPException(422, 'Duration must be 15, 30, 45, 60 or 90 minutes.')
    if payload.price_inr is not None and not 0 <= payload.price_inr <= 100000:
        raise HTTPException(422, 'Enter a price between 0 and 100000.')
    changed = repo().update_service(name, label=payload.label, duration=payload.duration, price=payload.price_inr,
                                    active=None if payload.active is None else int(payload.active))
    if not changed:
        raise HTTPException(404, 'Nothing changed.')
    return {'services':repo().services()}


@app.get('/api/speech')
def speech_options():
    return {'modes':modes()}


@app.post('/api/speech')
def speech_to_text(backend: Annotated[Literal['local', 'sarvam'], Form()],
                   language: Annotated[Literal['gu', 'hi', 'en'], Form()],
                   file: Annotated[UploadFile, File()]):
    try:
        return transcribe(file.file.read(MAX_BYTES + 1), language, backend)
    except SpeechError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    finally:
        file.file.close()
