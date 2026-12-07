"""Road Crew: an in-memory, loopback-only service for a private HTTPS proxy."""
import argparse
import base64
import binascii
from collections import deque
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent / 'public'
ROOMS = {}
HAZARD_RATES = {}
LOCK = threading.Condition()
MAX_ROOMS = 8
MAX_MEMBERS = 20
MAX_PENDING = 10
MAX_STREAMS = 48
MAX_STREAMS_PER_MEMBER = 3
MAX_CONNECTIONS = 80
PENDING_TTL = 600
VOICE_TTL = 900
LOCATION_TTL = 180
SMALL_JSON = 4096
VOICE_JSON = 824000
VOICE_MAX = 600000
HOST_KEY = os.environ.get('ROAD_CREW_HOST_KEY','')
PUBLIC_ORIGIN = os.environ.get('ROAD_CREW_PUBLIC_ORIGIN') or os.environ.get('RENDER_EXTERNAL_URL','').rstrip('/')
ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
CODE_RE = re.compile(r'[A-HJ-NP-Z2-9]{24}\Z')
TOKEN_RE = re.compile(r'Bearer ([0-9A-Za-z_-]{43})\Z')
ID_RE = re.compile(r'[A-Za-z0-9_-]{16}\Z')
API = re.compile(r'/api/([A-HJ-NP-Z2-9]{24})/(state|events|location|stop|leave|end|approve|reject|remove|rotate|revoke|voice(?:/[A-Za-z0-9_-]{16})?)\Z')
MIMES = {'audio/webm', 'audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg', 'audio/ogg;codecs=opus'}
OWNERS = {'end', 'approve', 'reject', 'remove', 'rotate', 'revoke'}
STREAMS = {}
WEB_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; "
           "img-src 'self' https://tile.openstreetmap.org; media-src 'self' blob:; "
           "connect-src 'self'; object-src 'none'; frame-src 'none'; "
           "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

class Problem(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def label(value, field, limit=48, optional=False):
    if not isinstance(value, str) or len(value) > limit or any(unicodedata.category(c) in {'Cc','Cs','Cf'} for c in value):
        raise Problem(400, f'{field} must be at most {limit} characters and contain no control characters.')
    value = value.strip()
    if not value and not optional:
        raise Problem(400, f'{field} is required.')
    return value


def limiter(bucket, now, max_count, per):
    while bucket and bucket[0] <= now-per:
        bucket.popleft()
    if len(bucket) >= max_count:
        raise Problem(429, 'Too many requests. Try again in a moment.')
    bucket.append(now)


def random_code():
    while True:
        code = ''.join(secrets.choice(ALPHABET) for _ in range(24))
        if code not in ROOMS and all(room['invite'] != code for room in ROOMS.values()):
            return code


def purge(now):
    changed = False
    for room in list(ROOMS.values()):
        if room['ends'] <= now:
            del ROOMS[room['code']]
            changed = True
            continue
        clips = [x for x in room['voices'] if x['at'] + VOICE_TTL > now][-12:]
        if len(clips) != len(room['voices']):
            room['voices'] = clips
            changed = True
        for token, m in list(room['members'].items()):
            if m['pending'] and m['created'] + PENDING_TTL <= now:
                del room['members'][token]
                changed = True
            elif m['loc'] and m['loc']['at'] + LOCATION_TTL <= now:
                m['loc'] = None
                changed = True
    if changed:
        LOCK.notify_all()


def collector():
    while True:
        time.sleep(10)
        with LOCK:
            purge(time.time())


def add_member(room, name, now, owner=False):
    members = list(room['members'].values())
    if sum(not m['pending'] for m in members) >= MAX_MEMBERS:
        raise Problem(409, 'This convoy is full.')
    if not owner and sum(m['pending'] for m in members) >= MAX_PENDING:
        raise Problem(409, 'The host needs to review pending requests before more can join.')
    if any(m['name'].casefold() == name.casefold() for m in members):
        raise Problem(409, 'That name is already in use in this convoy.')
    global_id, token = secrets.token_urlsafe(12), secrets.token_urlsafe(32)
    room['members'][token] = dict(id=global_id, name=name, owner=owner, loc=None, pending=not owner,
                                  created=now, lastLocation=0, lastVoice=0, requests=deque())
    result = dict(code=room['code'], token=token, id=global_id, owner=owner, name=name)
    if owner:
        result['invite'] = room['invite']
    else:
        result['pending'] = True
    return result


def state(room, viewer):
    if viewer['pending']:
        return {'pending': True}
    data = {k:room[k] for k in ('title','meeting','ends','code')}
    data['members'] = [{k:m[k] for k in ('id','name','loc')} for m in room['members'].values() if not m['pending']]
    data['voices'] = [{k:x[k] for k in ('id','sender','at')} for x in room['voices']]
    if viewer['owner']:
        data['invite'] = room['invite']
        data['pendingMembers'] = [{k:m[k] for k in ('id','name')} for m in room['members'].values() if m['pending']]
    return data


def numeric(data, key, low, high, required=True):
    n = data.get(key)
    if n is None and not required:
        return None
    if type(n) not in (int, float) or not low <= n <= high or not math.isfinite(n):
        raise Problem(400, f'Invalid {key}.')
    return n


def drop_member(room, token, m):
    del room['members'][token]
    room['voices'] = [x for x in room['voices'] if x['senderId'] != m['id']]


def as_json(status, obj):
    return status, json.dumps(obj, separators=(',',':'), allow_nan=False).encode(), 'application/json; charset=utf-8'


def check_host_key(value):
    if HOST_KEY:
        supplied = value if isinstance(value,str) else ''
        provided = hashlib.sha256(supplied.encode('utf-8', 'surrogatepass')).digest()
        expected = hashlib.sha256(HOST_KEY.encode('utf-8')).digest()
        if not hmac.compare_digest(provided,expected):
            raise Problem(403,'The host key is incorrect.')


class PrivateServer(ThreadingHTTPServer):
    daemon_threads = True
    slots = threading.BoundedSemaphore(MAX_CONNECTIONS)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    server_version = 'RoadCrew'
    sys_version = ''
    timeout = 10

    def log_message(self, *_):
        pass

    def output(self, status, body, ct='application/json; charset=utf-8'):
        self.send_response(status)
        self.send_header('Content-Type', ct)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','strict-origin-when-cross-origin')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Permissions-Policy','geolocation=(self), microphone=(self), camera=()')
        self.send_header('Content-Security-Policy',WEB_CSP)
        self.end_headers()
        self.wfile.write(body)

    def body(self, limit):
        if self.headers.get_content_type() != 'application/json':
            raise Problem(415, 'Expected JSON.')
        lengths = self.headers.get_all('Content-Length', [])
        if len(lengths) != 1 or not re.fullmatch(r'[0-9]{1,7}',lengths[0]) or 'Transfer-Encoding' in self.headers:
            raise Problem(400, 'Invalid request length.')
        n = int(lengths[0])
        if not 1 <= n <= limit:
            raise Problem(413, 'Request too large or empty.')
        try:
            raw = self.rfile.read(n)
            if len(raw) != n:
                raise ValueError()
            data = json.loads(raw.decode('utf-8'))
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (ValueError, UnicodeError, RecursionError):
            raise Problem(400, 'Invalid request.')

    def bearer(self):
        found = TOKEN_RE.fullmatch(self.headers.get('Authorization',''))
        return found[1] if found else ''

    def check_origin(self):
        if self.headers.get('Sec-Fetch-Site','').lower() in {'cross-site','same-site'}:
            raise Problem(403,'Cross-origin requests are not accepted.')
        origin = self.headers.get('Origin')
        if origin:
            if PUBLIC_ORIGIN and origin != PUBLIC_ORIGIN:
                raise Problem(403,'Cross-origin requests are not accepted.')
            try:
                url = urlsplit(origin)
                if url.scheme not in {'http','https'} or not url.hostname or url.username or url.password or url.path or url.query or url.fragment:
                    raise ValueError()
            except ValueError:
                raise Problem(403,'This request has an invalid origin.')

    def stream(self, code):
        token = self.bearer()
        with LOCK:
            purge(time.time())
            room = ROOMS.get(code)
            if not room or token not in room['members']:
                raise Problem(401,'You are no longer in this convoy.')
            if sum(STREAMS.values()) >= MAX_STREAMS or STREAMS.get(token,0) >= MAX_STREAMS_PER_MEMBER:
                raise Problem(429,'Too many live connections. Try again in a moment.')
            STREAMS[token] = STREAMS.get(token,0)+1
        try:
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream; charset=utf-8')
            self.send_header('Cache-Control','no-store, no-transform')
            self.send_header('X-Accel-Buffering','no')
            self.send_header('X-Content-Type-Options','nosniff')
            self.end_headers()
            previous, last = '', 0
            while True:
                with LOCK:
                    purge(time.time())
                    room = ROOMS.get(code)
                    viewer = room['members'].get(token) if room else None
                    current = json.dumps(state(room,viewer),separators=(',',':'),allow_nan=False) if viewer else 'null'
                    now = time.monotonic()
                    if current == previous and now-last < 15:
                        LOCK.wait(max(.1,15-(now-last)))
                        continue
                line = 'data: '+current+'\n\n' if current != previous else ': heartbeat\n\n'
                self.wfile.write(line.encode())
                self.wfile.flush()
                previous,last = current,now
                if current == 'null':
                    return
        finally:
            with LOCK:
                if STREAMS[token] == 1:
                    del STREAMS[token]
                else:
                    STREAMS[token] -= 1

    def route(self):
        try:
            p = urlsplit(self.path).path
        except ValueError:
            raise Problem(400,'Invalid request path.')
        files = {'/':('index.html','text/html'),'/app.js':('app.js','text/javascript'),'/app.css':('app.css','text/css')}
        if self.command == 'GET' and p in files:
            name, ct = files[p]
            return self.output(200, (HERE/name).read_bytes(), ct+'; charset=utf-8')
        if self.command == 'GET' and p == '/api/version':
            return self.output(*as_json(200,{'version':2,'hostKeyRequired':bool(HOST_KEY)}))
        match = API.fullmatch(p)
        if match and match[2] == 'events' and self.command == 'GET':
            return self.stream(match[1])
        if not match and not (self.command == 'POST' and p in ('/api/create','/api/join')):
            raise Problem(404,'Not found.')
        if self.command == 'POST':
            self.check_origin()
        if match and match[2] == 'voice' and self.command == 'POST' and not self.bearer():
            raise Problem(401,'You are no longer in this convoy.')
        data = self.body(VOICE_JSON if match and match[2]=='voice' else SMALL_JSON) if self.command == 'POST' else {}
        with LOCK:
            now = time.time()
            purge(now)
            response = self.api(p,match,data,now)
        return self.output(*response)

    def api(self,p,match,data,now):
        if self.command == 'POST' and p == '/api/create':
            limiter(HAZARD_RATES.setdefault('create',deque()),now,8,60)
            check_host_key(data.get('hostKey'))
            if len(ROOMS) >= MAX_ROOMS:
                raise Problem(429, 'Too many active convoys.')
            duration = numeric(data,'hours',1,24)
            title, name = label(data.get('title'),'Trip name'), label(data.get('name'),'Display name')
            meeting = label(data.get('meeting',''),'Meeting point',150,True)
            code = random_code()
            ROOMS[code] = room = dict(code=code,invite=None,title=title,meeting=meeting,
                                      ends=int(now+duration*3600),members={},voices=[],joins=deque())
            room['invite'] = random_code()
            return as_json(201,add_member(room,name,now,True))
        if self.command == 'POST' and p == '/api/join':
            limiter(HAZARD_RATES.setdefault('join',deque()),now,120,60)
            raw = data.get('code')
            code = re.sub(r'[ -]', '', raw).upper() if isinstance(raw,str) and raw.isascii() and len(raw) < 80 else ''
            room = next((x for x in ROOMS.values() if x['invite'] and code == x['invite']), None) if CODE_RE.fullmatch(code) else None
            if not room:
                raise Problem(404,'This invite is invalid, revoked, or the convoy has ended.')
            limiter(room['joins'],now,25,60)
            result = add_member(room,label(data.get('name'),'Display name'),now)
            LOCK.notify_all()
            return as_json(200,result)
        code, action = match.groups()
        room = ROOMS.get(code)
        token = self.bearer()
        m = room['members'].get(token) if room else None
        if not m:
            raise Problem(401,'You are no longer in this convoy.')
        limiter(m['requests'],now,90,60)
        if self.command == 'GET' and action == 'state':
            return as_json(200,state(room,m))
        if m['pending'] and not (self.command == 'POST' and action == 'leave'):
            raise Problem(403,'Waiting for host approval.')
        if self.command == 'GET' and action.startswith('voice/'):
            clip = next((x for x in room['voices'] if x['id'] == action[6:]),None)
            if not clip:
                raise Problem(404,'This recording has expired.')
            return 200,clip['data'],clip['mime']
        if self.command != 'POST':
            raise Problem(405,'Method not allowed.')
        if action in OWNERS and not m['owner']:
            raise Problem(403,'Only the host can perform this action.')
        result = {'ok':True}
        if action == 'location':
            lat, lng = numeric(data,'lat',-90,90),numeric(data,'lng',-180,180)
            accuracy,speed = numeric(data,'accuracy',0,100000,False),numeric(data,'speed',0,150,False)
            if now - m['lastLocation'] < 4:
                raise Problem(429,'Location updates are rate limited.')
            m['lastLocation'] = now
            m['loc'] = dict(lat=lat,lng=lng,accuracy=accuracy,speed=speed,at=int(now))
        elif action == 'stop':
            m['loc'] = None
        elif action == 'leave':
            if m['owner']:
                raise Problem(409,'End the convoy to leave as host.')
            drop_member(room,token,m)
        elif action == 'end':
            del ROOMS[code]
        elif action in ('approve','reject','remove'):
            ident = data.get('id')
            if not isinstance(ident,str) or not ID_RE.fullmatch(ident):
                raise Problem(400,'Invalid member ID.')
            entry = next(((t,member) for t,member in room['members'].items()
                          if member['id'] == ident and not member['owner']),None)
            if not entry:
                raise Problem(404,'Member not found.')
            member_token, other = entry
            if other['pending'] != (action != 'remove'):
                raise Problem(409,'The member status has changed.')
            if action == 'approve':
                if sum(not x['pending'] for x in room['members'].values()) >= MAX_MEMBERS:
                    raise Problem(409,'This convoy is full.')
                other['pending'] = False
            else:
                drop_member(room,member_token,other)
        elif action in ('rotate','revoke'):
            for member_token, member in list(room['members'].items()):
                if member['pending']:
                    drop_member(room,member_token,member)
            room['invite'] = random_code() if action == 'rotate' else None
            result['invite'] = room['invite']
        elif action == 'voice':
            if now - m['lastVoice'] < 2:
                raise Problem(429,'Wait a moment before sending another message.')
            mime = data.get('mime')
            if not isinstance(mime,str) or mime not in MIMES or not isinstance(data.get('audio'),str):
                raise Problem(400,'Unsupported audio format.')
            try:
                clip = base64.b64decode(data['audio'],validate=True)
            except (binascii.Error,ValueError):
                raise Problem(400,'Invalid audio.')
            if not 1 <= len(clip) <= VOICE_MAX:
                raise Problem(413,'Voice message is empty or too large.')
            m['lastVoice'] = now
            room['voices'] = (room['voices']+[dict(id=secrets.token_urlsafe(12),sender=m['name'],senderId=m['id'],at=int(now),mime=mime,data=clip)])[-12:]
        else:
            raise Problem(405,'Method not allowed.')
        LOCK.notify_all()
        return as_json(200,result)

    def do_GET(self):
        try:
            self.route()
        except Problem as e:
            try:
                self.output(*as_json(e.status,{'error':e.message}))
            except (BrokenPipeError,ConnectionResetError,TimeoutError):
                pass
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    do_POST = do_GET


if __name__ == '__main__':
    if HOST_KEY and len(HOST_KEY) < 24:
        raise SystemExit('ROAD_CREW_HOST_KEY must contain at least 24 characters.')
    if PUBLIC_ORIGIN:
        public = urlsplit(PUBLIC_ORIGIN)
        if public.scheme!='https' or not public.hostname or public.username or public.password or public.path or public.query or public.fragment:
            raise SystemExit('ROAD_CREW_PUBLIC_ORIGIN must be an HTTPS origin without a trailing slash.')
        if not HOST_KEY:
            raise SystemExit('ROAD_CREW_HOST_KEY is required with ROAD_CREW_PUBLIC_ORIGIN.')
    threading.Thread(target=collector,daemon=True).start()
    args = argparse.ArgumentParser()
    args.add_argument('--port', type=int, default=int(os.environ.get('PORT','8787')))
    args.add_argument('--host', choices=['127.0.0.1','0.0.0.0'], default='127.0.0.1')
    args.add_argument('--strictPort', action='store_true')
    opts = args.parse_args()
    port = opts.port
    if opts.host == '0.0.0.0' and not (PUBLIC_ORIGIN and HOST_KEY):
        raise SystemExit('Public listening requires ROAD_CREW_HOST_KEY and an HTTPS public origin.')
    with PrivateServer((opts.host,port), Handler) as app:
        print(f'Convoy is listening on http://{opts.host}:{port}',flush=True)
        app.serve_forever()
