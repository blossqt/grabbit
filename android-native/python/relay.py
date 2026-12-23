"""A relay on this phone, between aria2 and the web, that fetches in pieces.

Some networks (a ship's) let each TCP connection bring some 20 MB at full speed
and then cut it to about 5 KB/s, while a new connection is fast again. aria2
keeps one connection for as long as it can, so it crawls there. It is given an
address here instead (http://127.0.0.1:port/secret/number/name); each range it
asks for is fetched from the real server in bounded ranges, each on a fresh
connection, and one that crawls or breaks is replaced, going on from the exact
byte. aria2 sees one steady answer, and goes on doing everything it did:
splitting, control files, resume, pause, speed limits, progress.

install() switches it on. The real address is what is saved, shown and logged.
It also has yt-dlp's own downloader ask for a file in pieces.

A link that works only once cannot be fetched so, nor can a torrent.

Certificates are checked, only 127.0.0.1 is listened on, and only addresses
put there from this process can be fetched.
"""

import base64
import http.client
import importlib.machinery
import itertools
import logging
import os
import re
import secrets
import select
import socket
import socketserver
import ssl
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import OrderedDict

log = logging.getLogger('relay')

CARRY = 16 << 20                # bytes one connection is asked to bring
PIECE_LEAST = 1 << 20           # and never fewer than this, however soon they are cut
GROW_MOST = 256 << 20           # the most, where connections stay fast
FAST = 4 << 20                  # bytes a second: faster than this, the next may bring four times as much
CRAWL = 32 << 10                # bytes a second: slower than this, a new connection is tried
LAGGING = 8                     # and so it is when this many times slower than the best so far,
LAG_MOST = 128 << 10            # unless it is still faster than this
WATCH, WATCH_MOST = 4.0, 120.0  # seconds a connection's speed is judged over
FORGET = 1800.0                 # seconds a lowered limit is remembered
STALLED = 15.0                  # seconds without a byte: given up, and a new one made
ANSWER = 30.0                   # seconds a server gets to begin its answer
CONNECT = 10.0                  # seconds for one of a server's addresses
GIVE_UP = 40.0                  # seconds of failing before aria2 is left to wait instead
REFUSED = 10.0                  # seconds of 403 from a server that gave before: it may count connections
ODD = 12                        # answers in a row that are of another file, before it is said
DEAD = 600.0                    # seconds an address that did not answer is tried last
PAUSES = (0.2, 0.5, 1, 2, 3, 5)
BUFFER = 128 << 10
KEPT = 5000                     # addresses remembered
CHUNK = 10 << 20                # what yt-dlp's own downloader asks for at once
YOUTUBE = 10 << 20              # the most at once from there: more is slowed down

REDIRECTS = (301, 302, 303, 307, 308)
_HOP = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'proxy-connection',
        'te', 'trailer', 'transfer-encoding', 'upgrade', 'host', 'range', 'accept-encoding',
        'content-length'}
_PASSED = ('Content-Type', 'Content-Disposition', 'Content-Encoding', 'ETag', 'Last-Modified',
           'Retry-After', 'Accept-Ranges', 'Digest')
_SAFE = "!#$%&'()*+,/:;=?@[]~-._"
_NAMELESS = re.compile(r'(https?://)(?:[^/\s@]*@)?([^\s?]*)(?:\?\S*)?')
_CHANGED = 'The file on the server changed while it was being downloaded'
_POLLRDHUP = getattr(select, 'POLLRDHUP', 0x2000)


class _Gone(Exception):
    """aria2 closed its side."""


def _name_of(url: str) -> str:
    """The last part of an address's path, as it is sent: what aria2 names a file after."""
    return urllib.parse.quote(urllib.parse.urlsplit(url).path, safe=_SAFE).rsplit('/', 1)[-1]


def _strong(etag) -> str:
    return etag if etag and not etag.startswith('W/') else ''


class _Entry:
    """One address handed to aria2, and what has been learnt about it."""

    def __init__(self, url: str) -> None:
        parts = urllib.parse.urlsplit(url)
        self.given = url                        # as it was given: what is shown in place of ours
        self.auth = ''
        netloc = parts.netloc
        if '@' in netloc:
            login, netloc = netloc.rsplit('@', 1)
            user, _, password = login.partition(':')
            pair = f'{urllib.parse.unquote(user)}:{urllib.parse.unquote(password)}'
            self.auth = 'Basic ' + base64.b64encode(pair.encode()).decode()
        self.url = urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, parts.query, ''))
        self.host = parts.hostname
        self.final = None                       # where it leads, once known
        self.identity = None                    # (size, ETag, Last-Modified) of the file
        self.mismatches = 0                     # in a row
        self.patience = WATCH                   # what a new connection of aria2's is judged over
        self.reached = False
        self.trouble = None                     # (errorCode, message) of a failure of our own
        self.cookies: dict[tuple, tuple] = {}   # (host, name) -> (value, whether below it too, https only)
        self.parked = None                      # (range asked, answer, since), after a redirect of ours

    def set_cookie(self, host: str, line: str) -> None:
        pair, *more = line.split(';')
        name, _, value = pair.partition('=')
        said = {key.strip().lower(): what.strip() for key, _, what in (one.partition('=') for one in more)}
        domain = said.get('domain', '').lstrip('.').lower()
        wide = '.' in domain and (host == domain or host.endswith('.' + domain))
        if value and (wide or not domain):
            self.cookies[domain if wide else host, name.strip()] = (value.strip(), wide, 'secure' in said)

    def cookies_for(self, host: str, secure: bool) -> list:
        return [f'{name}={value}' for (where, name), (value, wide, https) in list(self.cookies.items())
                if (host == where or wide and host.endswith('.' + where)) and (secure or not https)]

    def same_file(self, total: int, headers) -> bool:
        etag, modified = _strong(headers.get('ETag')), headers.get('Last-Modified') or ''
        if self.identity is None:
            self.identity = (total, etag, modified)
            return True
        size, first, when = self.identity
        if size != total:
            return False
        if etag and first:
            return etag == first
        return not (modified and when and not etag and not first and modified != when)


class _Host:
    """How much a connection to one server is asked for."""

    def __init__(self, netloc: str = '') -> None:
        self.most = YOUTUBE if netloc.split(':')[0].endswith('.googlevideo.com') else GROW_MOST
        self.limit = CARRY
        self.lowered = 0.0
        self.grown = CARRY
        self.best = 0.0

    def size(self) -> int:
        if self.limit < CARRY and time.monotonic() - self.lowered > FORGET:
            self.limit = self.grown = CARRY
        return min(self.most, self.limit if self.limit < CARRY else self.grown)

    def cut(self, carried: int) -> None:
        self.limit = max(PIECE_LEAST, min(self.limit, carried * 3 // 4))
        self.lowered = time.monotonic()
        self.grown = CARRY

    def finished(self, size: int, seconds: float) -> None:
        if size >= PIECE_LEAST:
            fast = size / max(seconds, 1e-6) >= FAST
            self.grown = min(self.grown * 4, max(GROW_MOST, CARRY)) if fast else CARRY


class _Answer:
    """One answer from the real server, on a connection of its own."""

    def __init__(self, connection, sock, response, url: str) -> None:
        self.connection, self.sock, self.response, self.url = connection, sock, response, url
        self.status, self.headers = response.status, response.headers

    def close(self) -> None:
        for thing in (self.response, self.connection, self.sock):
            try:
                thing.close()
            except OSError:
                pass


class _Exchange:
    """One of aria2's connections to us: what the watcher looks at."""

    def __init__(self, client) -> None:
        self.client = client
        self.entry = None
        self.lock = threading.Lock()
        self.gone = threading.Event()
        self.upstream = None            # the socket to the real server
        self.way = 0                    # which of its addresses to try first
        self.watch = WATCH
        self.host = None                # judged for crawling while set
        self.crawled = False
        self.since = self.sent = 0.0
        self.sending = 0.0
        self.counted = 0
        self.good = 0.0                 # the best this connection has done

    def hold(self, sock) -> None:
        with self.lock:
            self.upstream, self.host, self.crawled = sock, None, False
            if self.gone.is_set():
                _kill(sock)

    def judge(self, host) -> None:
        with self.lock:
            self.since, self.sent, self.counted, self.good = time.monotonic(), 0.0, 0, 0.0
            self.crawled, self.host = False, host

    def unjudge(self) -> None:
        with self.lock:
            self.host = None

    def check(self, now: float) -> None:
        with self.lock:
            if self.host is None or self.sending or self.crawled:
                return
            spent = now - self.since - self.sent
            if spent < self.watch:
                return
            rate = self.counted / spent
            if rate < self.threshold():
                # Perhaps no connection does better: each new one is given longer
                self.watch = min(self.watch * 2, WATCH_MOST)
                self.crawled = True
                _kill(self.upstream)
            else:
                self.watch = WATCH
                self.entry.patience = WATCH
                self.good = max(self.good, rate)
                self.host.best = max(self.host.best, rate)
                self.since, self.sent, self.counted = now, 0.0, 0

    def threshold(self) -> float:
        return max(CRAWL, min(self.host.best / LAGGING, LAG_MOST))

    def send(self, data) -> None:
        began = self.sending = time.monotonic()
        try:
            self.client.sendall(data)
        except OSError:
            self.gone.set()
            raise _Gone from None
        finally:
            self.sent += time.monotonic() - began
            self.sending = 0.0


def _kill(sock) -> None:
    """End a connection from another thread, whatever it is waiting for. Not by
    SSLSocket.shutdown, which would leave a reader being handed what is still encrypted."""
    if sock is not None:
        try:
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
        except OSError:
            pass


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    block_on_close = False
    request_queue_size = 128

    def process_request(self, request, client_address):
        try:
            before = threading.stack_size(512 << 10)
        except (ValueError, RuntimeError):
            before = None
        try:
            super().process_request(request, client_address)
        finally:
            if before is not None:
                threading.stack_size(before)

    def handle_error(self, request, client_address):
        kind = sys.exc_info()[0]                    # its words could carry an address
        log.warning('a connection failed: %s', getattr(kind, '__name__', kind))


class Relay:
    def __init__(self, cafile: str = '') -> None:
        self.cafile = cafile
        self.secret = secrets.token_hex(16)
        self.stopping = threading.Event()
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._hosts: dict[str, _Host] = {}
        self._exchanges: set[_Exchange] = set()
        self._number = 0
        self._dead: dict[tuple, float] = {}     # addresses that did not answer, and when
        self._context = None
        relay = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                relay._serve(self.request)

        self.server = _Server(('127.0.0.1', 0), Handler)
        self.port = self.server.server_address[1]
        self.base = f'http://127.0.0.1:{self.port}/{self.secret}/'
        # A port and part of the secret may be all that is left of an address cut short in a log.
        self._ours = re.compile(rf'http://127\.0\.0\.1:{self.port}/[0-9a-f]*(?:/(\d+))?[^\s\'"]*')
        for target, name in ((self.server.serve_forever, 'relay'), (self._watch, 'relay-watch')):
            threading.Thread(target=target, name=name, daemon=True).start()

    def stop(self) -> None:
        self.stopping.set()
        self.server.shutdown()
        self.server.server_close()
        with self._lock:
            exchanges = list(self._exchanges)
        for exchange in exchanges:
            exchange.gone.set()
            _kill(exchange.upstream)
            _kill(exchange.client)

    # ------------------------------------------------------------ addresses
    def address(self, url: str) -> str:
        """The address aria2 is given for url; url itself if it is not one to relay."""
        if not isinstance(url, str) or self.stopping.is_set():
            return url
        try:
            parts = urllib.parse.urlsplit(url.strip())
            if parts.scheme.lower() not in ('http', 'https') or not parts.hostname:
                return url
            parts.port                              # raises for a port that is not one
            proxy = self._proxy(parts.scheme.lower(), parts.hostname)
            if proxy and urllib.parse.urlsplit(proxy).scheme != 'http':
                return url                          # a kind of proxy only aria2 can use
            name = _name_of(url.strip())
            # A metalink's addresses may be written relative to its own: aria2 needs the real one.
            if name.lower().endswith(('.metalink', '.meta4')):
                return url
            entry = _Entry(url.strip())
        except ValueError:
            return url
        with self._lock:
            self._number += 1
            number = str(self._number)
            self._entries[number] = entry
            while len(self._entries) > KEPT:
                self._entries.popitem(last=False)
        return f'{self.base}{number}/{name}'

    def entry(self, address: str):
        found = self._ours.search(address or '')
        return self._entries.get(found.group(1) or '') if found else None

    def scrub(self, text: str) -> str:
        """text with every address of ours put back to the real one."""
        if f'127.0.0.1:{self.port}/' not in text:
            return text

        def real(found):
            entry = self._entries.get(found.group(1) or '')
            return entry.given if entry else '(address)'

        return self._ours.sub(real, text).replace(self.secret, '')

    # -------------------------------------------------------------- watching
    def _watch(self) -> None:
        while not self.stopping.wait(0.2):
            try:
                self._look()
            except Exception:
                log.exception('the relay could not look round')

    def _look(self) -> None:
        with self._lock:
            exchanges = list(self._exchanges)
            parked = [e for e in self._entries.values() if e.parked]
        now = time.monotonic()
        poll = select.poll()
        clients = {}
        for exchange in exchanges:
            try:
                clients[exchange.client.fileno()] = exchange
                poll.register(exchange.client, _POLLRDHUP)
            except (OSError, ValueError):
                continue
        for number, events in poll.poll(0):
            if events & (_POLLRDHUP | select.POLLHUP | select.POLLERR):
                exchange = clients[number]
                exchange.gone.set()
                with exchange.lock:
                    _kill(exchange.upstream)
        for exchange in exchanges:
            exchange.check(now)
        for entry in parked:
            held = entry.parked
            if held and now - held[2] > 10:
                entry.parked = None
                held[1].close()

    # ------------------------------------------------------------- aria2's side
    def _serve(self, client) -> None:
        exchange = _Exchange(client)
        with self._lock:
            self._exchanges.add(exchange)
        try:
            client.settimeout(5)                            # till it has shown that it knows the way
            client.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 256 << 10)
            reader = client.makefile('rb')
            view = memoryview(bytearray(BUFFER))
            while not self.stopping.is_set():
                line = reader.readline(65537).split()
                if len(line) != 3:
                    break
                headers = http.client.parse_headers(reader)
                method, path = line[0].decode('latin-1'), line[1].decode('latin-1')
                pieces = path.split('/', 3)
                entry = None
                if (method in ('GET', 'HEAD') and len(pieces) == 4
                        and secrets.compare_digest(pieces[1].encode('latin-1'), self.secret.encode())):
                    entry = self._entries.get(pieces[2])
                if entry is None:
                    client.sendall(b'HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
                    break
                client.settimeout(900)
                entry.trouble = None
                name = pieces[3].split('?', 1)[0]
                if not self._answer(exchange, entry, pieces[2], method, name, headers, view):
                    break
        except (_Gone, OSError, http.client.HTTPException):
            pass
        finally:
            exchange.gone.set()
            with self._lock:
                self._exchanges.discard(exchange)

    def _reply(self, exchange, status: int, reason: str, headers: list) -> None:
        text = f'HTTP/1.1 {status} {reason}\r\n'
        text += ''.join(f'{key}: {value}\r\n' for key, value in headers)
        exchange.send((text + '\r\n').encode('latin-1', 'replace'))

    def _fail(self, exchange, entry, status: int, reason: str, code: str, message: str) -> bool:
        """A failure of our own finding, which aria2 is told as a status and the engine in words."""
        entry.trouble = (code, message)
        self._reply(exchange, status, reason, [('Content-Length', '0')])
        return True

    def _answer(self, exchange, entry, number: str, method: str, name: str, asked, view) -> bool:
        """One request of aria2's. True if its connection can take another."""
        wanted = asked.get('Range')
        found = re.fullmatch(r'bytes=(\d+)-(\d*)', wanted.strip()) if wanted else None
        if wanted and not found:
            found_start, found_end = 0, None
        else:
            found_start = int(found.group(1)) if found else 0
            found_end = int(found.group(2)) + 1 if found and found.group(2) else None
        if exchange.entry is not entry:
            exchange.entry, exchange.watch = entry, entry.patience
        host = self._host(entry.final or entry.url)
        upto = found_start + host.size()
        ranged = f'bytes={found_start}-{min(upto, found_end or upto) - 1}'
        if method == 'HEAD' or (wanted and not found):
            ranged = wanted                                 # as aria2 asked it

        parked, entry.parked = entry.parked, None
        if parked and parked[0] == wanted:
            answer = parked[1]
            exchange.hold(answer.sock)
        else:
            if parked:
                parked[1].close()
            answer = self._first(exchange, entry, method, asked, ranged)
            if answer is None:
                return False
            if entry.identity and wanted and not isinstance(answer, tuple):
                answer = self._insist(exchange, entry, method, asked, ranged, answer)
                if answer is None:
                    return False
            if isinstance(answer, tuple):
                # Not 502: aria2 would ask again for ever, and nobody would hear why.
                return self._fail(exchange, entry, 400, 'Bad Request', *answer)
        try:
            if ranged and not wanted and answer.status in (400, 405, 416, 501):
                answer.close()                              # no ranges here, or an empty file
                ranged = None
                answer = self._open(exchange, entry, method, asked, None)
            if answer.status in (200, 206):
                kind = (answer.headers.get('Content-Type') or '').lower()
                final = _name_of(answer.url)
                if 'metalink' in kind:
                    self._redirect(exchange, answer.url)
                    return True
                # Named after where it led, as it would be if aria2 had gone there itself.
                if not wanted and answer.url != entry.url and final != name and method == 'GET':
                    entry.parked = (wanted, answer, time.monotonic())
                    exchange.hold(None)
                    self._redirect(exchange, f'{self.base}{number}/{final}')
                    answer = None
                    return True
            if answer.status == 206 and ranged and method == 'GET' and (found or not wanted):
                said = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', answer.headers.get('Content-Range') or '')
                if said and int(said.group(1)) == found_start:
                    return self._pieces(exchange, entry, asked, answer, int(said.group(3)),
                                        found_start, found_end, bool(wanted), view)
                answer.close()                              # no size given: as one, as aria2 asked
                answer = self._open(exchange, entry, method, asked, wanted)
            return self._as_it_is(exchange, method, answer, view)
        finally:
            if answer is not None:
                answer.close()

    def _redirect(self, exchange, where: str) -> None:
        where = urllib.parse.quote(where, safe=_SAFE)
        self._reply(exchange, 302, 'Found', [('Location', where), ('Content-Length', '0')])

    def _first(self, exchange, entry, method: str, asked, ranged):
        """The answer to begin with, tried for a while; (errorCode, message) if it cannot ever
        come, None if aria2 is to be left to try again."""
        since, failed = time.monotonic(), 0
        while True:
            try:
                return self._open(exchange, entry, method, asked, ranged)
            except ssl.SSLCertVerificationError as error:
                return '1', f'SSL/TLS handshake failure: {error.verify_message}'
            except socket.gaierror as error:
                if not entry.reached:
                    return '19', f'Failed to resolve the hostname {entry.host}, cause: {error.strerror}'
            except ValueError:
                return '1', 'That address could not be read'
            except (OSError, http.client.HTTPException):
                pass
            exchange.way += 1
            entry.final = None
            if time.monotonic() - since > GIVE_UP or not self._pause(exchange, PAUSES[min(failed, 5)]):
                return None
            failed += 1

    def _insist(self, exchange, entry, method: str, asked, ranged, answer):
        """The answer, asked for again where it is not from the server known to send this file in
        parts: a login page on the way, or a refusal while it still counts a connection just ended."""
        since, failed = time.monotonic(), 0
        while answer.status == 200 or answer.status == 403 and time.monotonic() - since < REFUSED:
            answer.close()
            entry.final = None
            if time.monotonic() - since > GIVE_UP or not self._pause(exchange, PAUSES[min(failed, 5)]):
                return None
            failed += 1
            answer = self._first(exchange, entry, method, asked, ranged)
            if answer is None or isinstance(answer, tuple):
                break
        return answer

    def _pause(self, exchange, seconds: float) -> bool:
        return not exchange.gone.wait(seconds) and not self.stopping.is_set()

    def _as_it_is(self, exchange, method: str, answer, view) -> bool:
        """An answer passed on whole, over its one connection."""
        response = answer.response
        headers = [(key, value) for key in _PASSED for value in (answer.headers.get_all(key) or [])]
        if answer.headers.get('Content-Range'):
            headers.append(('Content-Range', answer.headers['Content-Range']))
        bodiless = method == 'HEAD' or answer.status in (204, 304)
        said = answer.headers.get('Content-Length')
        length = None if response.chunked else said
        if length is not None:
            headers.append(('Content-Length', length))
        elif not bodiless:
            headers.append(('Transfer-Encoding', 'chunked'))
        self._reply(exchange, answer.status, response.reason, headers)
        if bodiless:
            return True
        answer.sock.settimeout(ANSWER * 2)
        left = int(length) if length is not None else None
        while left != 0:
            data = response.read1(BUFFER if left is None else min(left, BUFFER))
            if exchange.gone.is_set() or self.stopping.is_set():
                raise _Gone
            if not data:
                break
            if left is None:
                exchange.send(b'%x\r\n%s\r\n' % (len(data), data))
            else:
                exchange.send(data)
                left -= len(data)
        if left is None:
            # http.client raises when a chunked answer is cut; one ended by closing cannot be told.
            exchange.send(b'0\r\n\r\n')
            return True
        return left == 0                                    # short of what was promised: hang up

    def _pieces(self, exchange, entry, asked, answer, total: int, start: int, stop, ranged: bool,
                view) -> bool:
        """Bytes from start to stop of a file of total bytes, a connection at a time."""
        if not entry.same_file(total, answer.headers):
            entry.mismatches += 1
            answer.close()
            entry.final = None
            if entry.mismatches < ODD:
                return False                        # another of its servers may have the right one
            return self._fail(exchange, entry, 412, 'Precondition Failed', '1', _CHANGED)
        end = min(total, stop or total)
        headers = [(key, value) for key in _PASSED if key != 'Accept-Ranges'
                   for value in (answer.headers.get_all(key) or [])]
        headers += [('Accept-Ranges', 'bytes'), ('Content-Length', end - start)]
        if ranged:
            headers.append(('Content-Range', f'bytes {start}-{end - 1}/{total}'))
        at, since, failed = start, time.monotonic(), 0
        try:
            self._reply(exchange, 206 if ranged else 200, 'Partial Content' if ranged else 'OK', headers)
            while True:
                before = at
                if answer is not None:
                    at, whole = self._pump(exchange, answer, at, end, view)
                    answer.close()
                    answer = None
                    if at >= end:
                        return True
                    if not whole:
                        exchange.way += 1           # crawled or broke: another of its addresses
                if at > before:                     # on to the next at once
                    since, failed = time.monotonic(), 0
                    entry.mismatches = 0
                elif time.monotonic() - since > GIVE_UP or not self._pause(exchange, PAUSES[min(failed, 5)]):
                    entry.patience = exchange.watch
                    return False
                else:
                    failed += 1
                upto = min(end, at + self._host(entry.final or entry.url).size())
                try:
                    answer = self._open(exchange, entry, 'GET', asked, f'bytes={at}-{upto - 1}')
                except (OSError, ValueError, http.client.HTTPException):
                    exchange.way += 1
                    entry.final = None
                    continue
                if answer.status != 206:
                    status = answer.status
                    wait = answer.headers.get('Retry-After') or ''
                    answer.close()
                    answer = None
                    if status == 429 or status >= 500:
                        if wait.isdigit() and not self._pause(exchange, min(int(wait), 20)):
                            return False
                        continue
                    if status == 403 and at > start and time.monotonic() - since < REFUSED:
                        continue                    # it may still count the connection just ended
                    if status == 200:
                        entry.final = None
                        continue                    # not the part asked for: another try
                    return False                    # aria2 asks again, and hears it from the server
                said = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', answer.headers.get('Content-Range') or '')
                if not said or int(said.group(1)) != at:
                    answer.close()
                    answer = None
                    entry.final = None
                elif not entry.same_file(int(said.group(3)), answer.headers):
                    entry.mismatches += 1
                    if entry.mismatches >= ODD:
                        return False                # never two files in one
                    answer.close()                  # another of its servers may have the right one
                    answer = None
                    entry.final = None
                    exchange.way += 1
        finally:
            if answer is not None:
                answer.close()

    def _pump(self, exchange, answer, at: int, end: int, view) -> tuple:
        """This connection's bytes, on to aria2: (where they got to, whether that is all it
        was asked for)."""
        said = re.match(r'bytes \d+-(\d+)/', answer.headers.get('Content-Range') or '')
        end = min(end, int(said.group(1)) + 1)
        response, host = answer.response, self._host(answer.url)
        began, first = time.monotonic(), at
        # As long as it is judged over: slow TLS hands nothing on till a whole record is there
        answer.sock.settimeout(max(STALLED, exchange.watch))
        exchange.judge(host)
        try:
            while at < end and not exchange.crawled:
                room = min(end - at, len(view))
                if response.chunked:
                    data = response.read1(room)
                else:
                    data = view[:response.fp.readinto1(view[:room]) or 0]
                if exchange.gone.is_set() or self.stopping.is_set():
                    raise _Gone
                if not len(data):
                    break
                exchange.counted += len(data)
                exchange.send(data)
                at += len(data)
        except (OSError, http.client.HTTPException):
            if exchange.gone.is_set():
                raise _Gone from None
        finally:
            crawled = exchange.crawled
            # A connection that was good and then was not: the next ones are asked for less.
            if crawled and at - first >= PIECE_LEAST and exchange.good >= 4 * exchange.threshold():
                host.cut(at - first)
            exchange.unjudge()
        if at >= end:
            host.finished(at - first, time.monotonic() - began)
        return at, at >= end

    # --------------------------------------------------------- the server's side
    def _host(self, url: str) -> _Host:
        key = urllib.parse.urlsplit(url).netloc
        with self._lock:
            return self._hosts.setdefault(key, _Host(key))

    @staticmethod
    def _proxy(scheme: str, host: str) -> str:
        proxies = urllib.request.getproxies_environment()
        proxy = proxies.get(scheme) or proxies.get('all') or ''
        if not proxy or urllib.request.proxy_bypass_environment(host, proxies):
            return ''
        return proxy if '://' in proxy else f'http://{proxy}'

    def _reach(self, exchange, address) -> socket.socket:
        """socket.create_connection, starting from another of the server's addresses each time
        one has failed or crawled; IPv6 and IPv4 in turn, the preferred first."""
        found = socket.getaddrinfo(*address, 0, socket.SOCK_STREAM)
        preferred = [info for info in found if info[0] == found[0][0]]
        others = [info for info in found if info[0] != found[0][0]]
        ways = [info for pair in itertools.zip_longest(preferred, others) for info in pair if info]
        first = exchange.way % len(ways)
        now = time.monotonic()
        ways = sorted(ways[first:] + ways[:first], key=lambda way: now - self._dead.get(way[4], -DEAD) < DEAD)
        trouble = None
        for family, how, protocol, _, where in ways:
            sock = None
            try:
                sock = socket.socket(family, how, protocol)
                sock.settimeout(CONNECT)
                sock.connect(where)
                self._dead.pop(where, None)
                return sock
            except OSError as error:
                trouble = error
                self._dead[where] = time.monotonic()
                if sock:
                    sock.close()
            if exchange.gone.is_set():
                break
        raise trouble or OSError('the server has no address')

    def _send(self, exchange, method: str, url: str, headers: list):
        parts = urllib.parse.urlsplit(url)
        secure = parts.scheme.lower() == 'https'
        host = parts.hostname.encode('idna').decode('ascii')
        port = parts.port or (443 if secure else 80)
        path = urllib.parse.quote((parts.path or '/') + (f'?{parts.query}' if parts.query else ''),
                                  safe=_SAFE)
        kind, to = http.client.HTTPConnection, (host, port)
        if secure:
            if self._context is None:
                self._context = ssl.create_default_context(cafile=self.cafile or None)
            kind = http.client.HTTPSConnection
        proxy = self._proxy(parts.scheme.lower(), host)
        login = []
        if proxy:
            via = urllib.parse.urlsplit(proxy)
            to = (via.hostname, via.port or 80)
            if via.username:
                pair = f'{urllib.parse.unquote(via.username)}:{urllib.parse.unquote(via.password or "")}'
                login = [('Proxy-Authorization', 'Basic ' + base64.b64encode(pair.encode()).decode())]
        options = {'context': self._context} if secure else {}
        connection = kind(*to, timeout=ANSWER, **options)
        connection._create_connection = lambda address, *_, **__: self._reach(exchange, address)
        named = f'[{host}]' if ':' in host else host
        if port != (443 if secure else 80):
            named += f':{port}'
        if proxy and secure:
            connection.set_tunnel(host, port, dict(login))
        elif proxy:
            path = f'http://{named}{path}'
        try:
            connection.connect()
            sock = connection.sock
            sock.settimeout(ANSWER)
            exchange.hold(sock)
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            connection.putheader('Host', named)
            for key, value in headers + ([] if secure else login):
                connection.putheader(key, value)
            connection.endheaders()
            response = connection.getresponse()
        except BaseException:
            connection.close()
            raise
        return _Answer(connection, sock, response, url)

    def _open(self, exchange, entry, method: str, asked, ranged) -> _Answer:
        """Ask the server, following where it leads."""
        url = entry.final or entry.url
        for _ in range(21):
            if exchange.gone.is_set() or self.stopping.is_set():
                raise _Gone
            parts = urllib.parse.urlsplit(url)
            if parts.scheme.lower() not in ('http', 'https') or not parts.hostname:
                raise ValueError('not an address')
            home = parts.hostname == entry.host
            headers = [(key, value) for key, value in asked.items()
                       if key.lower() not in _HOP
                       and (home or key.lower() not in ('authorization', 'cookie'))]
            if home and entry.auth and not any(key.lower() == 'authorization' for key, _ in headers):
                headers.append(('Authorization', entry.auth))
            set_on_the_way = entry.cookies_for(parts.hostname, parts.scheme.lower() == 'https')
            if set_on_the_way:
                given = [value for key, value in headers if key.lower() == 'cookie']
                headers = [(key, value) for key, value in headers if key.lower() != 'cookie']
                headers.append(('Cookie', '; '.join(given + set_on_the_way)))
            headers += [('Accept-Encoding', 'identity'), ('Connection', 'close')]
            if ranged:
                headers.append(('Range', ranged))
            answer = self._send(exchange, method, url, headers)
            entry.reached = True
            for cookie in answer.headers.get_all('Set-Cookie') or []:
                entry.set_cookie(parts.hostname, cookie)
            where = answer.headers.get('Location')
            if answer.status in REDIRECTS and where:
                answer.close()
                # http.client reads a header's bytes as Latin-1; an address there is often UTF-8.
                try:
                    where = where.encode('latin-1').decode('utf-8')
                except UnicodeError:
                    pass
                url = urllib.parse.urljoin(url, where)
                continue
            if answer.status in (403, 404, 410) and url != entry.url and url == entry.final:
                answer.close()                      # that address has run out: the first one again
                entry.final, url = None, entry.url
                continue
            # Not a whole page where a part was asked for: it may be a login page on the way
            if answer.status == 206 or answer.status == 200 and not ranged:
                entry.final = url
            return answer
        raise ValueError('too many redirects')


# ------------------------------------------------------------------ aria2's end
def _restore(relay, value, troubles: dict):
    """An answer of aria2's with the real addresses in it, and our failures in words."""
    if isinstance(value, str):
        return relay.scrub(value)
    if isinstance(value, list):
        return [_restore(relay, item, troubles) for item in value]
    if isinstance(value, dict):
        value = {key: _restore(relay, item, troubles) for key, item in value.items()}
        if value.get('errorCode') not in (None, '0'):
            for entry in troubles.get(value.get('gid'), ()):
                if entry.trouble:
                    value['errorCode'], value['errorMessage'] = entry.trouble
        return value
    if isinstance(value, Exception):
        value.args = tuple(_restore(relay, item, troubles) for item in value.args)
        if isinstance(getattr(value, 'message', None), str):
            value.message = relay.scrub(value.message)
    return value


def _adopt(relay, client) -> None:
    """Have an Aria2Client hand aria2 our addresses, and give back the real ones."""
    call, multicall = client.call, client.multicall
    given: OrderedDict[str, list] = OrderedDict()           # gid -> the entries of its addresses

    def relayed_call(method, *params):
        entries = []
        if method == 'aria2.addUri' and params:
            uris = [relay.address(uri) for uri in params[0]]
            entries = [entry for entry in map(relay.entry, uris) if entry]
            params = (uris, *params[1:])
        try:
            result = call(method, *params)
        except Exception as error:
            raise _restore(relay, error, given)
        if entries:
            given[result] = entries
            while len(given) > KEPT:
                given.popitem(last=False)
        # tellStatus is asked about one download, whether or not it says which
        if method == 'aria2.tellStatus' and isinstance(result, dict) and params:
            named = 'gid' in result
            result = _restore(relay, {**result, 'gid': params[0]}, given)
            if not named:
                del result['gid']
            return result
        return _restore(relay, result, given)

    client.call = relayed_call
    client.multicall = lambda calls: _restore(relay, multicall(calls), given)


class _AriaLog(logging.Filter):
    """aria2's warnings, with the real addresses, into the file it would have written."""

    def __init__(self, relay) -> None:
        super().__init__()
        self.relay, self.path = relay, None

    def filter(self, record) -> bool:
        if record.msg != 'aria2: %s':
            return True
        line = self.relay.scrub(str(record.args[0] if isinstance(record.args, tuple) else record.args))
        record.args = (_NAMELESS.sub(r'\1\2', line),)          # the phone's own log: no logins, no keys
        if self.path:
            try:
                with open(self.path, 'a', encoding='utf-8', errors='replace') as out:
                    out.write(line + '\n')
            except OSError:
                pass
        return True


def relayed_process(base, relay):
    """Aria2Process, with its downloads going through relay."""
    keep = _AriaLog(relay)
    logging.getLogger('grabbit.aria2rpc').addFilter(keep)

    class RelayedAria2Process(base):
        def __init__(self, exe, options, log_path=None):
            options = dict(options)
            # aria2 names addresses in its log: it writes to us instead, and we to the file.
            options.update({'log': '-', 'log-level': 'warn'})
            direct = os.environ.get('no_proxy') or os.environ.get('NO_PROXY') or ''
            options['no-proxy'] = ','.join(filter(None, [direct, '127.0.0.1']))
            relay.cafile = options.get('ca-certificate') or relay.cafile
            keep.path = log_path
            super().__init__(exe, options, None)

        def start(self, attempts=3):
            client = super().start(attempts)
            _adopt(relay, client)
            return client

    return RelayedAria2Process


# ------------------------------------------------------------------ yt-dlp's end
class _Sized:
    """yt-dlp's object, with a connection of its own for each piece (they would share one if
    the requests library were there), and asking again for the whole file where a part comes
    with no size: taken as it came, the first piece would be saved as all of it."""

    def __init__(self, ydl) -> None:
        self._ydl = ydl

    def __getattr__(self, name):
        return getattr(self._ydl, name)

    def urlopen(self, request):
        request.headers['Connection'] = 'close'
        response = self._ydl.urlopen(request)
        if (response.headers.get('Content-Range') or '').endswith('/*'):
            response.close()
            request = request.copy()
            request.headers.pop('Range', None)
            response = self._ydl.urlopen(request)
        return response


def _in_pieces(module) -> None:
    """yt-dlp's HttpFD, which fetches fragments too, asking for CHUNK bytes at a time.
    _Sized gives each a connection of its own."""
    real_download = module.HttpFD.real_download

    def pieces(self, filename, info_dict):
        # Not where a part of a file is what is wanted: yt-dlp would go past its end and fail.
        if any(key.lower() == 'range' for key in info_dict.get('http_headers') or {}):
            return real_download(self, filename, info_dict)
        info_dict['downloader_options'] = {'http_chunk_size': CHUNK,
                                           **(info_dict.get('downloader_options') or {})}
        if not isinstance(self.ydl, _Sized):    # for good: fragments share this, on several threads
            self.ydl = _Sized(self.ydl)
        return real_download(self, filename, info_dict)

    module.HttpFD.real_download = pieces


class _OnImport:
    """Changes yt-dlp's downloader when it is first imported: it is slow to import."""

    NAME = 'yt_dlp.downloader.http'

    def find_spec(self, name, path=None, target=None):
        if name != self.NAME:
            return None
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        if spec is not None:
            run = spec.loader.exec_module

            def exec_module(module):
                run(module)
                _in_pieces(module)

            spec.loader.exec_module = exec_module
        return spec


_running = None


def install() -> None:
    """Have the engine's aria2 and yt-dlp fetch in pieces. To be called before the engine
    starts; if the relay cannot start, aria2 gets the real addresses as before."""
    global _running
    if _OnImport.NAME in sys.modules:
        _in_pieces(sys.modules[_OnImport.NAME])
    else:
        sys.meta_path.insert(0, _OnImport())
    from grabbit_mobile import engine
    from grabbit_mobile.bootstrap import ca_bundle
    _running = Relay(ca_bundle() or '')
    engine.Aria2Process = relayed_process(engine.Aria2Process, _running)


def stop() -> None:
    if _running is not None:
        _running.stop()
