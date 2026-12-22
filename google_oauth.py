"""Google sign-in: the authorization-code flow with no extra packages."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

AUTHORIZE = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN = 'https://oauth2.googleapis.com/token'
USERINFO = 'https://openidconnect.googleapis.com/v1/userinfo'


class GoogleError(Exception):
    """Google did not complete the exchange."""


def client():
    return os.getenv('GOOGLE_CLIENT_ID', '').strip(), os.getenv('GOOGLE_CLIENT_SECRET', '').strip()


def enabled():
    return all(client())


def redirect_uri(request):
    configured = os.getenv('GOOGLE_REDIRECT_URI', '').strip()
    if configured:
        return configured
    base = os.getenv('PUBLIC_BASE_URL', '').strip()
    if base:
        return base.rstrip('/') + '/auth/google/callback'
    proto = request.headers.get('x-forwarded-proto') or request.url.scheme
    host = request.headers.get('x-forwarded-host') or request.headers.get('host') or request.url.netloc
    return f'{proto}://{host}/auth/google/callback'


def authorize_url(request, state):
    client_id, _ = client()
    query = {'client_id':client_id, 'redirect_uri':redirect_uri(request), 'response_type':'code',
             'scope':'openid email profile', 'state':state, 'prompt':'select_account'}
    return AUTHORIZE + '?' + urlencode(query)


def _read(url, data=None, token=None):
    headers = {'Accept':'application/json'}
    if data is not None:
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
        data = urlencode(data).encode()
    if token:
        headers['Authorization'] = f'Bearer {token}'
    try:
        with urlopen(Request(url, data=data, headers=headers), timeout=15) as response:
            return json.load(response)
    except (HTTPError, URLError, ValueError) as error:
        raise GoogleError(str(error)) from error


def exchange(code, request):
    """Trade the code for a profile: email, name and whether Google verified it."""
    client_id, secret = client()
    tokens = _read(TOKEN, {'code':code, 'client_id':client_id, 'client_secret':secret,
                           'redirect_uri':redirect_uri(request), 'grant_type':'authorization_code'})
    access = tokens.get('access_token')
    if not access:
        raise GoogleError('No access token returned.')
    profile = _read(USERINFO, token=access)
    email = (profile.get('email') or '').strip().lower()
    return {'email':email, 'name':(profile.get('name') or '').strip() or email.split('@')[0],
            'verified':bool(profile.get('email_verified')), 'sub':profile.get('sub') or ''}
