"""Checks the relay (relay.py) on a Linux desktop, with aria2 and the phone's engine.

    python3 check_relay.py [ship pause web tls ytdlp speed app]

A web server of its own imitates the network the relay is for: each connection
is fast for a while, then trickles. Sizes and waits are scaled down. Needs
aria2, yt-dlp and certifi; openssl for the checks over TLS. Nothing outside
127.0.0.1 is touched.
"""

import base64
import hashlib
import http.client
import logging
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ROOT = Path(tempfile.mkdtemp(prefix='grabbit-relay-'))

for name in list(os.environ):
    if name.lower().endswith('_proxy') or name.startswith('ANDROID_'):
        del os.environ[name]
os.environ.update({'ANDROID_PRIVATE': str(ROOT / 'private'), 'HOME': str(ROOT / 'home'),
                   'XDG_CACHE_HOME': str(ROOT / 'cache')})
for folder in (REPO / 'app', REPO / 'android', HERE):
    sys.path.insert(0, str(folder))

import relay                                                    # noqa: E402

PASSED = []
MB = 1 << 20
LOGGED = []


class Keep(logging.Handler):
    def emit(self, record):
        LOGGED.append(self.format(record))


logging.basicConfig(level=logging.INFO, handlers=[Keep()])


def check(what: str, ok, detail='') -> None:
    if not ok:
        raise AssertionError(f'{what}: {detail}' if detail != '' else what)
    PASSED.append(what)
    print('  ok  ', what, flush=True)


def wait(what, found, seconds=30.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = found()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f'timed out waiting for {what}')


def digest(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sha(data) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- the web
class Route:
    def __init__(self, data=b'', **options):
        self.data = data
        self.cut = 0            # a connection trickles once it has brought this much
        self.pace = 0           # bytes a second a connection brings before that, 0: all it can
        self.ranges = True
        self.length = True      # False: sent chunked, no size said
        self.status = 0
        self.headers = {}
        self.redirect = ''
        self.etag = '"one"'
        self.asked = []         # the headers of each request
        self.sent = 0
        self.hook = None
        self.__dict__.update(options)


class Web(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, tls=None):
        super().__init__(('127.0.0.1', 0), Handler)
        self.routes = {}
        self.carried = []       # [bytes] of each connection
        self.open = 0
        self.down = False
        self.tls = tls
        self.lock = threading.Lock()
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.url = f'{"https" if tls else "http"}://127.0.0.1:{self.server_address[1]}'

    def add(self, path, data=b'', **options) -> Route:
        self.routes[path] = Route(data, **options)
        return self.routes[path]

    def get_request(self):
        sock, address = super().get_request()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 64 << 10)
        if self.tls:
            sock = self.tls.wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
        return sock, address

    def handle_error(self, request, client_address):
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_):
        pass

    def handle(self):
        self.brought = [0]
        with self.server.lock:
            self.server.carried.append(self.brought)
            self.server.open += 1
        try:
            super().handle()
        except OSError:
            pass
        finally:
            with self.server.lock:
                self.server.open -= 1

    def do_GET(self):
        if self.server.down:
            self.close_connection = True
            return
        route = self.server.routes.get(self.path.split('?')[0])
        if route is None:
            return self.say(404, {})
        route.asked.append(dict(self.headers))
        if route.hook:
            route.hook(route, self)
        if route.status:
            return self.say(route.status, route.headers)
        if route.redirect:
            return self.say(302, {'Location': route.redirect, **route.headers})
        data, total = route.data, len(route.data)
        start, end = 0, total - 1
        asked = self.headers.get('Range', '')
        partial = route.ranges and asked.startswith('bytes=')
        if partial:
            first, _, last = asked[6:].partition('-')
            start, end = int(first), min(int(last), end) if last else end
            if start > end:
                return self.say(416, {'Content-Range': f'bytes */{total}'})
        self.send_response(206 if partial else 200)
        for key, value in {'Content-Type': 'application/octet-stream', 'ETag': route.etag,
                           **route.headers}.items():
            self.send_header(key, value)
        if partial:
            self.send_header('Content-Range', f'bytes {start}-{end}/{total}')
        if route.length:
            self.send_header('Content-Length', str(end - start + 1))
        else:
            self.send_header('Transfer-Encoding', 'chunked')
        self.end_headers()
        view, at = memoryview(data), start
        began, paced = time.monotonic(), 0
        while at <= end:
            if self.server.down:
                self.close_connection = True
                return
            if route.cut and self.brought[0] >= route.cut:
                step = 512
                time.sleep(0.1)                             # 5 KB a second
            else:
                step = 64 << 10
                if route.cut:
                    step = min(step, route.cut - self.brought[0])
                if route.pace:
                    time.sleep(max(0, began + paced / route.pace - time.monotonic()))
            piece = view[at:min(at + step, end + 1)]
            if route.length:
                self.wfile.write(piece)
            else:
                self.wfile.write(b'%x\r\n%s\r\n' % (len(piece), bytes(piece)))
            at += len(piece)
            paced += len(piece)
            self.brought[0] += len(piece)
            with self.server.lock:
                route.sent += len(piece)
        if not route.length:
            self.wfile.write(b'0\r\n\r\n')

    def say(self, status, headers):
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header('Content-Length', '0')
        self.end_headers()


# ------------------------------------------------------------ the engine
def scale(**values) -> None:
    """The relay's sizes and waits, small enough for a short run."""
    for name, value in {'CARRY': 768 << 10, 'PIECE_LEAST': 128 << 10, 'FAST': 1 << 40,
                        'WATCH': 1.0, **values}.items():
        setattr(relay, name, value)


class Engine:
    """The phone's MobileEngine, with the relay or without."""

    def __init__(self, name: str, relayed=True):
        from grabbit.settings import Settings
        from grabbit_mobile import engine as module, paths
        module.Aria2Process = ENGINE_PROCESS
        self.relay = None
        if relayed:
            relay.install()
            self.relay = relay._running
        os.environ['ANDROID_PRIVATE'] = str(ROOT / name)
        self.folder = ROOT / name / 'downloads'
        self.folder.mkdir(parents=True, exist_ok=True)
        paths.chosen_downloads_dir = lambda *_: self.folder
        settings = Settings()
        settings.download_dir = str(self.folder)
        self.engine = module.MobileEngine(settings)
        self.logs = ROOT / name / 'grabbit'
        if not self.engine.start():
            raise AssertionError('the engine did not start')

    def add(self, url, **options):
        return self.engine.add_file(url, **options)

    def done(self, task, seconds=40.0):
        wait(f'{task.name} to finish ({task.state} {task.done}/{task.total} {task.error})',
             # The state is set a moment before the path, by another thread
             lambda: task.state == 'error' or task.state == 'completed' and task.file_path, seconds)
        return task

    def raw(self, url, seconds=30.0, **options) -> dict:
        """aria2 alone, as media downloads use it: what it says once it is over."""
        client = self.engine.client
        folder = tempfile.mkdtemp(dir=self.folder)
        gid = client.call('aria2.addUri', [url], {'dir': folder, **options})
        self.engine._media_gids[gid] = 'check'
        return wait(f'aria2 on {url}', lambda: (
            lambda s: s if s['status'] in ('complete', 'error') else None)(
                client.call('aria2.tellStatus', gid, ['status', 'errorCode', 'errorMessage', 'files'])),
            seconds)

    def close(self):
        process = self.engine.process.process
        self.engine.shutdown()
        if process is not None:
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
        if self.relay:
            self.relay.stop()


def check_ship(web):
    print('a network that cuts each connection')
    data = os.urandom(12 * MB)
    scale()

    route = web.add('/ship.bin', data, cut=1 * MB)
    plain = Engine('plain', relayed=False)
    try:
        task = plain.add(web.url + '/ship.bin')
        time.sleep(3)
        before = task.done
        time.sleep(3)
        crawl = (task.done - before) / 3
        check(f'without the relay it crawls: {task.done / MB:.1f} MB of 12, then {crawl / 1024:.0f} KB/s',
              task.state == 'downloading' and crawl < 200 << 10, (task.state, task.done, crawl))
        plain.engine.remove([task.id])          # or the next engine takes it up again
    finally:
        plain.close()

    # Paced: a server with no bound fills loopback's own buffers, which nothing real does.
    route = web.add('/ship.bin', data, cut=1 * MB, pace=1 * MB)
    mark = len(web.carried)
    phone = Engine('ship')
    try:
        began = time.monotonic()
        task = phone.done(phone.add(web.url + '/ship.bin'))
        took = time.monotonic() - began
        most = max(c[0] for c in web.carried[mark:])
        check(f'with it the file arrives whole in {took:.1f} s ({12 / took:.0f} MB/s)',
              task.state == 'completed' and digest(task.file_path) == sha(data) and took < 8,
              (task.state, task.error, took))
        check(f'no connection carried more than the limit (most: {most >> 10} KB of 768)',
              most <= relay.CARRY, most)
        # What each of aria2's connections had under way when it ended: the same for any size
        check(f'the server sent {(route.sent - len(data)) >> 10} KB beside the file',
              route.sent <= len(data) + 1 * MB, route.sent)
    finally:
        phone.close()

    print('cut sooner than expected')
    scale(CARRY=3 * MB)
    data = os.urandom(24 * MB)
    route = web.add('/soon.bin', data, cut=1 * MB, pace=8 * MB)
    mark = len(web.carried)
    phone = Engine('soon')
    try:
        began = time.monotonic()
        task = phone.done(phone.add(web.url + '/soon.bin'))
        took = time.monotonic() - began
        limit = phone.relay._host(web.url).limit
        carried = [c[0] for c in web.carried[mark:]]
        trickled = sum(c > 1 * MB for c in carried)
        check(f'the file arrives whole in {took:.1f} s',
              task.state == 'completed' and digest(task.file_path) == sha(data), task.error)
        check(f'the limit is learnt: {limit >> 10} KB where connections are cut at 1024 '
              f'({trickled} of {len(carried)} connections ran into the cut)',
              limit < 1 * MB and trickled <= 12 and len(carried) - trickled > 8, (limit, carried))
        check('and later connections keep to it',
              max(carried[-8:]) <= limit, carried[-8:])
        # What each of aria2's connections had under way when it ended: the same for any size
        check(f'the server sent {(route.sent - len(data)) >> 10} KB beside the file',
              route.sent <= len(data) + 1 * MB, route.sent)
    finally:
        phone.close()


def check_pause_restart(web):
    print('pause, resume, restart')
    scale(CARRY=1 * MB)
    data = os.urandom(12 * MB)
    route = web.add('/pause.bin', data, pace=256 << 10, cut=4 * MB)
    phone = Engine('pause')
    try:
        task = phone.add(web.url + '/pause.bin')
        wait('some of it', lambda: task.done > 2 * MB)
        began = time.monotonic()
        phone.engine.pause([task.id])
        wait('the connections to end', lambda: web.open == 0, 5)
        check(f'pause ends the connections to the server ({time.monotonic() - began:.1f} s)',
              time.monotonic() - began < 2)
        wait('paused', lambda: task.state == 'paused')
        kept, sent = task.done, route.sent
        phone.engine.resume([task.id])
        phone.done(task)
        check('resume finishes the file', digest(task.file_path) == sha(data), task.error)
        check(f'going on rather than starting over ({(route.sent - sent) / MB:.1f} MB more for '
              f'{(len(data) - kept) / MB:.1f} left)',
              route.sent - sent < len(data) - kept + len(data) * 0.1, (route.sent, sent, kept))

        route = web.add('/again.bin', data, pace=256 << 10)
        task = phone.add(web.url + '/again.bin')
        wait('some of it', lambda: task.done > 3 * MB)
        old = phone.relay
    finally:
        phone.close()
    kept, sent = task.done, route.sent
    phone = Engine('pause')                                 # the app again: a new relay and port
    try:
        check('a new start has a new port and secret',
              phone.relay.port != old.port and phone.relay.secret != old.secret)
        task = phone.engine.store.get(task.id)
        phone.done(task)
        check('after a restart it goes on from the control file',
              digest(task.file_path) == sha(data)
              and route.sent - sent < len(data) - kept + len(data) * 0.15,
              (task.error, kept, route.sent - sent))
    finally:
        phone.close()


def check_web(web):
    print('names, answers, headers')
    scale(CARRY=256 << 10)
    data = os.urandom(MB + 12345)
    web.add('/plain%20name.bin', data)
    web.add('/start', redirect='/files/the%20final%20%C3%A9.bin')
    web.add('/files/the%20final%20%C3%A9.bin', data)
    web.add('/get', data, headers={'Content-Disposition': 'attachment; filename="given name.bin"'})
    web.add('/moved', redirect='/get')
    web.add('/dir/', data)
    web.add('/gone', status=404)
    addresses = ['/plain%20name.bin', '/plain name.bin?x=1', '/start', '/get', '/moved', '/dir/']
    names, errors = {}, {}
    for mode in (False, True):
        phone = Engine(f'names{int(mode)}', relayed=mode)
        try:
            found = []
            for address in addresses:
                status = phone.raw(web.url + address)
                path = status['files'][0]['path']
                uris = [u['uri'] for u in status['files'][0]['uris']]
                assert status['status'] == 'complete' and digest(path) == sha(data), (address, status)
                if mode:
                    assert not any(phone.relay.secret in u or f':{phone.relay.port}/' in u
                                   for u in uris), uris
                found.append(os.path.basename(path))
            names[mode] = found
            status = phone.raw(web.url + '/gone')
            errors[mode] = status['errorCode']
            if mode:
                check('aria2\'s words and addresses carry the real address only',
                      phone.relay.secret not in str(status)
                      and f':{phone.relay.port}/' not in str(status), status)
        finally:
            phone.close()
    check(f'files are named as without the relay: {names[True]}', names[True] == names[False],
          names)
    check(f'404 is told to aria2 as before (errorCode {errors[True]})', errors[True] == errors[False],
          errors)

    phone = Engine('answers')
    try:
        web.add('/busy', status=429, headers={'Retry-After': '7'})
        task = phone.add(web.url + '/busy')
        wait('the engine to hear of it', lambda: 'Trying again' in (task.progress_note or ''))
        check('429 reaches the engine, which slows down and tries again',
              task.media.get('connections') == 1, (task.progress_note, task.media))
        phone.engine.remove([task.id])

        big = os.urandom(3 * MB)
        route = web.add('/whole.bin', big, ranges=False, pace=1 * MB)
        task = phone.done(phone.add(web.url + '/whole.bin'))
        check('a server without ranges is passed through whole',
              # aria2 tries for parts of it too, and drops those answers as they begin
              digest(task.file_path) == sha(big) and route.sent <= len(big) + (512 << 10),
              (task.error, route.sent))
        web.add('/chunked.bin', big, ranges=False, length=False)
        status = phone.raw(web.url + '/chunked.bin')
        check('so is one that says no size', status['status'] == 'complete'
              and digest(status['files'][0]['path']) == sha(big), status)

        web.add('/empty.bin', b'')
        status = phone.raw(web.url + '/empty.bin')
        check('an empty file arrives', status['status'] == 'complete', status)

        def change(route, handler):
            with handler.server.lock:           # once, however many ask together; the name first,
                if len(route.asked) >= 4 and route.etag != '"two"':     # or old would name new
                    route.etag = '"two"'
                    route.data = os.urandom(len(route.data))

        web.add('/changing.bin', big, hook=change)
        task = phone.done(phone.add(web.url + '/changing.bin'))
        check('a file changed on the way is an error, not a mixture',
              task.state == 'error' and 'changed' in task.error, (task.state, task.error))

        route = web.add('/sent.bin', big)
        task = phone.done(phone.add(web.url.replace('//', '//me:p%40ss@') + '/sent.bin',
                                    name='sent.bin',
                                    headers=['Cookie: a=b', 'X-Mine: yes', 'Referer: http://r/']))
        login = 'Basic ' + base64.b64encode(b'me:p@ss').decode()
        check(f'headers, cookies and the login go with all {len(route.asked)} requests',
              len(route.asked) > 8 and all(
                  a.get('Cookie') == 'a=b' and a.get('X-Mine') == 'yes' and a.get('Referer')
                  and a.get('Authorization') == login and a.get('Accept-Encoding') == 'identity'
                  and a.get('Host') == web.url[7:] and a.get('User-Agent', '').startswith('aria2')
                  for a in route.asked), route.asked[:2])
        other = Web()
        away = other.add('/away.bin', big)
        web.add('/leave', redirect=other.url.replace('127.0.0.1', 'localhost') + '/away.bin')
        task = phone.done(phone.add(web.url + '/leave', name='away.bin',
                                    headers=['Cookie: a=b', 'Authorization: Basic eDp5']))
        check('Cookie and Authorization stay behind when it leads to another host',
              digest(task.file_path) == sha(big) and away.asked and not any(
                  'Cookie' in a or 'Authorization' in a for a in away.asked), away.asked[:2])

        web.add('/ticket', redirect='/t/1')
        tickets = [web.add('/t/1', big, pace=2 * MB)]

        def expire(route, handler):
            if len(route.asked) == 5:
                route.status = 403
                web.routes['/ticket'].redirect = '/t/2'
                tickets.append(web.add('/t/2', big))

        tickets[0].hook = expire
        status = phone.raw(web.url + '/ticket')
        check('an address that runs out is asked for afresh', status['status'] == 'complete'
              and len(tickets) == 2 and digest(status['files'][0]['path']) == sha(big), status)

        route = web.add('/drop.bin', big, pace=512 << 10)
        task = phone.add(web.url + '/drop.bin')
        wait('some of it', lambda: task.done > 256 << 10)
        web.down = True
        time.sleep(3)
        web.down = False
        phone.done(task)
        check('the network going away for a while is waited out',
              digest(task.file_path) == sha(big), task.error)

        print('servers with ways of their own')
        slots = threading.Semaphore(4)

        def counted(route, handler):
            if not slots.acquire(blocking=False):
                route.status = 403
                return
            route.status = 0
            threading.Timer(0.6, slots.release).start()

        web.add('/slots.bin', big, pace=4 * MB, hook=counted)
        task = phone.done(phone.add(web.url + '/slots.bin'))
        check('one that refuses too many connections is waited for',
              task.state == 'completed' and digest(task.file_path) == sha(big), task.error)

        turn = iter(range(10 ** 6))
        web.add('/twins.bin', big, hook=lambda route, _: setattr(route, 'etag', f'"{next(turn) % 2}"'))
        task = phone.done(phone.add(web.url + '/twins.bin'))
        check('two servers that name the same file differently do no harm',
              task.state == 'completed' and digest(task.file_path) == sha(big), task.error)

        web.add('/login', b'<html>sign in</html>', ranges=False)
        route = web.add('/portal.bin', big, pace=MB)
        task = phone.add(web.url + '/portal.bin')
        wait('some of it', lambda: task.done > 256 << 10)
        route.redirect = web.url + '/login'
        time.sleep(2)
        route.redirect = ''
        phone.done(task)
        check('a login page on the way for a while is not taken for the file',
              task.state == 'completed' and digest(task.file_path) == sha(big), task.error)

        entry = relay._Entry('http://www.x.test/a')
        entry.set_cookie('www.x.test', 'a=1; Domain=.x.test; Path=/')
        entry.set_cookie('www.x.test', 'b=2; Secure')
        entry.set_cookie('www.x.test', 'c=3; Domain=y.test')
        check('cookies go where they are meant for',
              entry.cookies_for('dl.x.test', False) == ['a=1'] and entry.cookies_for('z.test', True) == []
              and entry.cookies_for('www.x.test', True) == ['a=1', 'b=2'])
        check('the phone\'s log is told no logins or keys', relay._NAMELESS.sub(
              r'\1\2', 'URI=https://me:pw@host/f.bin?key=1 end') == 'URI=https://host/f.bin end')

        mark = len(web.carried)
        web.add('/limit.bin', big)
        began = time.monotonic()
        status = phone.raw(web.url + '/limit.bin', **{'max-download-limit': '600K'})
        took = time.monotonic() - began
        check(f'aria2\'s speed limit holds ({3072 / took:.0f} KB/s of 600)',
              status['status'] == 'complete' and took > 3.5, (status, took))

        def ask(path, method='GET'):
            connection = http.client.HTTPConnection('127.0.0.1', phone.relay.port, timeout=10)
            connection.request(method, path)
            return connection.getresponse().status

        mine = urllib.parse.urlsplit(phone.relay.address(web.url + '/sent.bin')).path
        check('the right address answers', ask(mine) == 200)
        check('a wrong secret, an unknown number and a proxy\'s request get 404',
              ask(mine.replace(phone.relay.secret, '0' * 32)) == 404
              and ask(f'/{phone.relay.secret}/999999/x') == 404
              and ask(web.url + '/sent.bin') == 404 and ask(mine, 'DELETE') == 404)
        check('magnets, ftp and metalinks are left alone', all(
            phone.relay.address(url) == url for url in (
                'magnet:?xt=urn:btih:' + 'a' * 40, 'ftp://example.invalid/x',
                'https://example.invalid/x.meta4')))
        old, said = phone.relay, ''.join(
            p.read_text(errors='replace') for p in (ROOT / 'answers').rglob('*')
            if p.is_file() and p.suffix in ('.json', '.log'))
        check('no saved list or log holds the relay\'s address or secret',
              old.secret not in said + '\n'.join(LOGGED) and f':{old.port}/' not in said
              and f':{old.port}/' not in '\n'.join(LOGGED) and '/busy' in said,
              [line for line in said.splitlines() if f':{old.port}' in line][:3])
    finally:
        phone.close()


def check_tls():
    print('over TLS')
    if not shutil.which('openssl'):
        print('  --   openssl is not installed: not checked')
        return
    cert, key = ROOT / 'cert.pem', ROOT / 'key.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                    '-keyout', str(key), '-out', str(cert), '-subj', '/CN=127.0.0.1',
                    '-addext', 'subjectAltName=IP:127.0.0.1'], check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    web = Web(tls=context)
    scale()
    data = os.urandom(8 * MB)
    from grabbit_mobile import bootstrap
    real = bootstrap.ca_bundle
    phone = Engine('untrusted')
    try:
        web.add('/a.bin', data)
        task = phone.add(web.url + '/a.bin')
        wait('word of the certificate', lambda: 'SSL' in str(task.log) or task.state == 'error')
        check('a certificate that does not check out is refused, and said so',
              task.state == 'error' or 'ssl' in (task.progress_note + str(task.log)).lower(),
              (task.state, task.error, task.progress_note))
    finally:
        phone.close()
    bootstrap.ca_bundle = lambda: str(cert)
    phone = Engine('trusted')
    try:
        route = web.add('/b.bin', data, cut=1 * MB)
        mark = len(web.carried)
        task = phone.done(phone.add(web.url + '/b.bin'))
        check('with one that does, the file arrives whole over TLS',
              task.state == 'completed' and digest(task.file_path) == sha(data), task.error)
        route = web.add('/c.bin', data, cut=512 << 10)
        task = phone.done(phone.add(web.url + '/c.bin'))
        check('and crawling TLS connections are replaced without a byte spoilt',
              task.state == 'completed' and digest(task.file_path) == sha(data), task.error)
    finally:
        phone.close()
        bootstrap.ca_bundle = real
        web.shutdown()


def check_ytdlp(web):
    print('yt-dlp\'s own downloader')
    relay.install()
    relay._running.stop()
    relay.CHUNK = 512 << 10
    from yt_dlp import YoutubeDL
    from yt_dlp.downloader.hls import HlsFD
    from yt_dlp.downloader.http import HttpFD
    data = os.urandom(3 * MB)
    scale(CHUNK=512 << 10)
    options = {'quiet': True, 'noprogress': True, 'retries': 1, 'fragment_retries': 1,
               'concurrent_fragment_downloads': 4}
    ydl = YoutubeDL(options)

    def fetch(path, **info):
        target = ROOT / 'ytdlp' / path.strip('/')
        target.parent.mkdir(exist_ok=True)
        ok = HttpFD(ydl, ydl.params).download(str(target), {'url': web.url + path, **info})[0]
        return ok and target.read_bytes()

    route = web.add('/y.bin', data, cut=1 * MB)
    mark = len(web.carried)
    check('a file is asked for in pieces, each on a connection of its own',
          fetch('/y.bin') == data and len(route.asked) >= 6
          and max(c[0] for c in web.carried[mark:]) <= relay.CHUNK, len(route.asked))
    web.add('/noranges.bin', data, ranges=False)
    check('a server without ranges still works', fetch('/noranges.bin') == data)
    web.add('/noranges-nosize.bin', data, ranges=False, length=False)
    check('and one that says no size', fetch('/noranges-nosize.bin') == data)

    def unsized(route, handler):
        said = handler.send_header

        def send_header(key, value):
            if key == 'Content-Range':
                value = value.rsplit('/', 1)[0] + '/*'
            said(key, value)

        handler.send_header = send_header

    web.add('/unsized.bin', data, hook=unsized)
    check('a part that comes with no size is not taken for the whole', fetch('/unsized.bin') == data)
    web.add('/part.bin', data)
    check('a part asked for by its bytes is left as it was',
          fetch('/part.bin', http_headers={'Range': 'bytes=100-999999'}) == data[100:1000000])

    segments = [os.urandom(700 << 10) for _ in range(3)]
    routes = [web.add(f'/s{n}.ts', piece, cut=1 * MB) for n, piece in enumerate(segments)]
    web.add('/list.m3u8', ('#EXTM3U\n#EXT-X-TARGETDURATION:4\n' + ''.join(
        f'#EXTINF:4,\ns{n}.ts\n' for n in range(3)) + '#EXT-X-ENDLIST\n').encode())
    mark = len(web.carried)
    target = ROOT / 'ytdlp' / 'hls.ts'
    ydl = YoutubeDL(options)                # with none of the connections used above
    HlsFD(ydl, ydl.params).download(str(target), {'url': web.url + '/list.m3u8', 'protocol':
                                                  'm3u8_native', 'ext': 'ts'})
    check('HLS fragments too: in pieces, no connection used twice',
          target.read_bytes() == b''.join(segments) and all(len(r.asked) == 2 for r in routes)
          and max(c[0] for c in web.carried[mark:]) <= relay.CHUNK,
          [len(r.asked) for r in routes])


def check_app(web):
    print('through the native app\'s downloader')
    import check_native
    app, lib = check_native.lay_out()
    if not (app / 'relay.py').exists():
        shutil.copy(HERE / 'relay.py', app / 'relay.py')
    route = web.add('/small.bin', os.urandom(300_000))
    phone = check_native.Phone(app, lib, check_native.ROOT / 'relayed')
    try:
        phone.ready()
        phone.add(web.url + '/small.bin')
        done = wait('the file', lambda: [t for t in phone.ask('snapshot')['tasks'] if t['finished']])
        check('native_main switches the relay on',
              done and any(a.get('Range') == 'bytes=0-16777215' for a in route.asked), route.asked)
        phone.close()
        check('and it ends cleanly', phone.process.returncode == 0)
    finally:
        phone.kill()
        shutil.rmtree(check_native.ROOT, ignore_errors=True)


def speed():
    print('loopback speed, a server that cuts nothing')

    class Fast(Handler):
        def do_GET(self):
            total = 1024 * MB
            start, end = 0, total - 1
            asked = self.headers.get('Range', '')
            if asked:
                first, _, last = asked[6:].partition('-')
                start, end = int(first), int(last) if last else end
            self.send_response(206 if asked else 200)
            if asked:
                self.send_header('Content-Range', f'bytes {start}-{end}/{total}')
            self.send_header('Content-Length', str(end - start + 1))
            self.end_headers()
            block, left = bytes(MB), end - start + 1
            while left:
                self.connection.sendall(block[:left])
                left -= min(left, MB)

    class Server(Web):
        def get_request(self):
            return ThreadingHTTPServer.get_request(self)

    server = Server()
    server.RequestHandlerClass = Fast
    scale(CARRY=16 * MB, PIECE_LEAST=MB, FAST=4 * MB, WATCH=4.0)
    through = relay.Relay()
    rates = {}
    try:
        for what, url in (('direct', server.url + '/x'), ('relay', through.address(server.url + '/x'))):
            began = time.monotonic()
            subprocess.run(['aria2c', '--no-conf', '--quiet=true', '-x8', '-s8', '-k1M',
                            '--file-allocation=none', '--allow-overwrite=true', '-d', str(ROOT),
                            '-o', 'speed.bin', url], check=True, timeout=120)
            rates[what] = 1024 / (time.monotonic() - began)
            assert (ROOT / 'speed.bin').stat().st_size == 1024 * MB
            (ROOT / 'speed.bin').unlink()
    finally:
        through.stop()
        server.shutdown()
    check(f'1 GB: {rates["direct"]:.0f} MB/s direct, {rates["relay"]:.0f} MB/s through the relay',
          rates['relay'] > 50, rates)


def main() -> int:
    global ENGINE_PROCESS
    if not shutil.which('aria2c'):
        print('aria2c is not installed; this check needs it')
        return 2
    print(f'Python {sys.version.split()[0]}, working in {ROOT}')
    from grabbit_mobile import engine
    ENGINE_PROCESS = engine.Aria2Process
    web = Web()
    began = time.monotonic()
    try:
        for name, run in {'ship': lambda: check_ship(web), 'pause': lambda: check_pause_restart(web),
                          'web': lambda: check_web(web), 'tls': check_tls,
                          'ytdlp': lambda: check_ytdlp(web), 'speed': speed,
                          'app': lambda: check_app(web)}.items():
            if not sys.argv[1:] or name in sys.argv[1:]:
                run()
    except Exception:
        traceback.print_exc()
        print(f'\nFAILED after {len(PASSED)} checks; logs are in {ROOT}')
        print('\n'.join(LOGGED[-60:]))
        return 1
    print(f'\nall {len(PASSED)} checks passed in {time.monotonic() - began:.0f} s')
    shutil.rmtree(ROOT, ignore_errors=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
