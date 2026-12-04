"""Tests of the fetch program, its sandbox and the app's reader. Fictional files only.

    <pinned python> -I -S -B demos/os-lab/exchange-rates/tests/test_exchange_rates.py

No test reaches the internet: every answer comes from this file or from a local TLS
server with its own throwaway certificate. Nothing here is part of a release.
"""

from datetime import date, datetime, timedelta, timezone
import http.server
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.dont_write_bytecode = True
os.umask(0o077)
CODE = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(CODE / 'demos/os-lab/exchange-rates'), str(CODE / 'demos/os-lab/control')]
import candidate
import exchange_rates as app
import fetch_rates as fetch

TODAY = datetime.now(timezone.utc).date()
# Built from a plain day offset: the parser's answer does not depend on the weekday.
DAY = (TODAY - timedelta(days=1)).isoformat()


def banxico(
    value='19.6772', day=DAY, title_day=None, base='USD', target='MXN', name='FIX', head='', items=1
):
    item = f'''<item rdf:about="x"><title><![CDATA[MX: {value} MXN = 1 USD {title_day or day} BM FIX]]></title>
 <dc:date>{day}T12:00:33-06:00</dc:date><cb:statistics><cb:exchangeRate>
 <cb:value frequency="daily business" decimals="4">{value}</cb:value><cb:baseCurrency>{base}</cb:baseCurrency>
 <cb:targetCurrency>{target}</cb:targetCurrency><cb:rateName>{name}</cb:rateName></cb:exchangeRate></cb:statistics></item>'''
    return (
        f'''<?xml version="1.0" encoding="ISO-8859-1"?>{head}
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
 xmlns:cb="http://staging.bis.org/rss-cb/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel rdf:about="y"><title>Banco de México</title></channel>{item * items}</rdf:RDF>'''
    ).encode('iso-8859-1')


def ecb(value='21.2791', day=DAY, sender='European Central Bank', mxn=1):
    return (
        f'''<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
<gesmes:subject>Reference rates</gesmes:subject><gesmes:Sender><gesmes:name>{sender}</gesmes:name></gesmes:Sender>
<Cube><Cube time='{day}'><Cube currency='USD' rate='1.0827'/>{f"<Cube currency='MXN' rate='{value}'/>" * mxn}</Cube></Cube></gesmes:Envelope>'''
    ).encode()


def answers(usd, eur):
    def get(host, path, deadline):
        value = usd if host == fetch.SOURCES['USD']['host'] else eur
        if isinstance(value, Exception):
            raise value
        return value

    return get


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(
            tempfile.mkdtemp(prefix='rates-', dir=os.path.realpath(tempfile.gettempdir()))
        )
        self.data = self.root / 'data'
        self.folder = self.data / 'exchange-rates'
        self.folder.mkdir(parents=True)
        self.witness = self.data / 'isolation-witness.txt'
        self.witness.write_bytes(b'witness\n')

    def tearDown(self):
        for path in (self.folder, self.data):
            os.chmod(path, 0o700)
        shutil.rmtree(self.root)

    def rejected(self, code, action):
        with self.assertRaises(fetch.Rejected) as caught:
            action()
        self.assertEqual(str(caught.exception), code)

    def file(self):
        return json.loads((self.folder / fetch.FILE).read_bytes())


class Answers(Case):
    def quote(self, currency, raw, previous=None):
        return fetch.quote(currency, raw, TODAY, previous)

    def test_good(self):
        self.assertEqual(
            self.quote('USD', banxico()), {'perUnit': 196772, 'date': DAY, 'source': 'banxico-fix'}
        )
        self.assertEqual(
            self.quote('EUR', ecb()), {'perUnit': 212791, 'date': DAY, 'source': 'ecb-reference'}
        )
        # Exact decimal rounding, never a binary float.
        self.assertEqual(self.quote('EUR', ecb('21.27915'))['perUnit'], 212792)
        self.assertEqual(self.quote('EUR', ecb('21.2'))['perUnit'], 212000)

    def test_xml(self):
        bomb = '<!DOCTYPE a [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>'
        for raw in (
            b'',
            b'<rdf',
            b'not xml',
            banxico(head=bomb),
            banxico(head='<!doctype a>'),
            banxico(head='<!-- <!ENTITY x "y"> -->'),
            banxico().decode('iso-8859-1').encode('utf-16'),
            banxico()[:-9],
            b'<html><body>503</body>',
        ):
            self.rejected('bad_xml', lambda: self.quote('USD', raw))
        for raw in (b'\xff\xfe<a/>', ecb().decode().encode('utf-16')):
            self.rejected('bad_xml', lambda: self.quote('EUR', raw))

    def test_content(self):
        for raw in (
            b'<a/>',
            banxico(base='EUR'),
            banxico(target='USD'),
            banxico(name='OBLIGACIONES'),
            banxico(items=0),
            banxico(items=2),
            banxico(title_day='2026-01-02'),
            banxico(value='19,6772'),
            banxico(value='N/E'),
            banxico(value='-19.6772'),
            banxico(value='1e1'),
            banxico(value='19.67721234'),
            ecb(),
        ):
            self.rejected('bad_content', lambda: self.quote('USD', raw))
        for raw in (
            ecb(sender='Other'),
            ecb(mxn=0),
            ecb(mxn=2),
            ecb(value=''),
            ecb(value='NaN'),
            b'<rdf/>',
        ):
            self.rejected('bad_content', lambda: self.quote('EUR', raw))

    def test_range(self):
        for value in ('1.9677', '196.7720', '0.0000'):
            self.rejected('out_of_range', lambda: self.quote('USD', banxico(value)))
        self.rejected('out_of_range', lambda: self.quote('EUR', ecb('212.7910')))

    def test_dates(self):
        ahead, old = (
            (TODAY + timedelta(days=1)).isoformat(),
            (TODAY - timedelta(days=11)).isoformat(),
        )
        for day in (ahead, '2026-13-01', '2026-1-2', ''):
            with self.assertRaises(fetch.Rejected):
                self.quote('USD', banxico(day=day))
            self.rejected('bad_date', lambda: self.quote('EUR', ecb(day=day)))
        self.rejected('stale_date', lambda: self.quote('USD', banxico(day=old)))
        self.rejected(
            'stale_date', lambda: self.quote('USD', banxico(), {'date': TODAY.isoformat()})
        )
        # A long weekend is not a failure: the same date again is a good answer.
        edge = (TODAY - timedelta(days=10)).isoformat()
        self.assertEqual(self.quote('USD', banxico(day=edge), {'date': edge})['date'], edge)


class State(Case):
    def test_first_and_repeat(self):
        fetch.refresh(self.folder, answers(banxico(), ecb()))
        first = self.file()
        self.assertTrue(fetch.valid_state(first))
        self.assertEqual(stat.S_IMODE((self.folder / fetch.FILE).stat().st_mode), 0o600)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), [fetch.FILE])
        self.assertEqual(
            {k: v['result'] for k, v in first['attempts'].items()}, {'USD': 'ok', 'EUR': 'ok'}
        )
        self.assertEqual(app.read(self.folder)['rates']['USD']['perUnit'], 196772)

    def test_failure_keeps_last_good_price(self):
        fetch.refresh(self.folder, answers(banxico(), ecb()))
        before = self.file()
        for error, code in (
            (fetch.Rejected('offline'), 'offline'),
            (banxico('1.9677'), 'out_of_range'),
            (b'<a', 'bad_xml'),
            (RuntimeError('secret text from the network'), 'internal'),
        ):
            fetch.refresh(self.folder, answers(error, ecb('21.5000')))
            after = self.file()
            self.assertEqual(after['rates']['USD'], before['rates']['USD'])
            self.assertEqual(after['attempts']['USD']['result'], code)
            self.assertEqual(
                (after['rates']['EUR']['perUnit'], after['attempts']['EUR']['result']),
                (215000, 'ok'),
            )
            self.assertNotIn(b'secret', (self.folder / fetch.FILE).read_bytes())

    def test_failure_without_previous(self):
        fetch.refresh(self.folder, answers(fetch.Rejected('offline'), fetch.Rejected('timeout')))
        self.assertEqual(self.file()['rates'], {})
        value = app.read(self.folder)
        self.assertEqual(
            (value['state'], value['rates'], value['attempts']['EUR']['result']),
            ('available', {}, 'timeout'),
        )

    def test_untrusted_previous_is_replaced(self):
        path = self.folder / fetch.FILE
        for raw in (b'', b'{', b'[]', b'{"schema":"x"}', b'{"a":' * 900, b'x' * 5000):
            path.write_bytes(raw)
            self.assertEqual(app.read(self.folder)['state'], 'invalid')
            fetch.refresh(self.folder, answers(banxico(), ecb()))
            self.assertEqual(app.read(self.folder)['state'], 'available')

    def test_leftover_and_link(self):
        outside = self.root / 'outside.txt'
        outside.write_bytes(b'untouched')
        (self.folder / fetch.PARTIAL).symlink_to(outside)
        (self.folder / fetch.FILE).symlink_to(outside)
        fetch.refresh(self.folder, answers(banxico(), ecb()))
        self.assertEqual(outside.read_bytes(), b'untouched')
        self.assertFalse((self.folder / fetch.FILE).is_symlink())

    def test_disk_without_permission(self):
        fetch.refresh(self.folder, answers(banxico(), ecb()))
        before = (self.folder / fetch.FILE).read_bytes()
        os.chmod(self.folder, 0o500)
        with self.assertRaises(OSError):
            fetch.refresh(self.folder, answers(banxico('20.0000'), ecb()))
        os.chmod(self.folder, 0o700)
        self.assertEqual((self.folder / fetch.FILE).read_bytes(), before)

    def test_stuck_source_does_not_hold_the_other(self):
        seconds = fetch.SOURCE_SECONDS
        fetch.SOURCE_SECONDS = -1
        try:

            def get(host, path, deadline):
                if host == fetch.SOURCES['USD']['host']:
                    time.sleep(30)
                return ecb()

            started = time.monotonic()
            state = fetch.refresh(self.folder, get)
        finally:
            fetch.SOURCE_SECONDS = seconds
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(
            {k: v['result'] for k, v in state['attempts'].items()}, {'USD': 'timeout', 'EUR': 'ok'}
        )


class Reader(Case):
    def test_absent(self):
        self.assertEqual(
            app.read(self.folder),
            {'status': 200, 'schema': app.SCHEMA, 'state': 'absent', 'rates': {}, 'attempts': {}},
        )
        self.assertEqual(app.read(self.data / 'none')['state'], 'absent')

    def test_never_believes_the_file(self):
        fetch.refresh(self.folder, answers(banxico(), ecb()))
        path, good = self.folder / fetch.FILE, self.file()

        def changed(**edit):
            value = json.loads(json.dumps(good))
            value['rates']['USD'].update(edit)
            return json.dumps(value).encode()

        bad = [
            changed(perUnit=1),
            changed(perUnit=196772.5),
            changed(perUnit=True),
            changed(perUnit='196772'),
            changed(date='2026-02-30'),
            changed(date='<b>'),
            changed(source='other'),
            changed(fetchedAt='now'),
            changed(extra=1),
            json.dumps({**good, 'rates': {'GBP': good['rates']['USD']}}).encode(),
            json.dumps(
                {
                    **good,
                    'attempts': {
                        'USD': {'at': good['attempts']['USD']['at'], 'result': '<img src=x>'}
                    },
                }
            ).encode(),
            path.read_bytes().replace(b'{"attempts"', b'{"schema":"x","attempts"'),
            path.read_bytes() + b'x' * 5000,
            b'NaN',
        ]
        for raw in bad:
            path.write_bytes(raw)
            self.assertEqual(
                app.read(self.folder),
                {
                    'status': 200,
                    'schema': app.SCHEMA,
                    'state': 'invalid',
                    'rates': {},
                    'attempts': {},
                },
                raw[:120],
            )

    def test_custody(self):
        fetch.refresh(self.folder, answers(banxico(), ecb()))
        path = self.folder / fetch.FILE
        os.chmod(path, 0o644)
        self.assertEqual(app.read(self.folder)['state'], 'invalid')
        os.chmod(path, 0o600)
        os.link(path, self.root / 'second')
        self.assertEqual(app.read(self.folder)['state'], 'invalid')
        (self.root / 'second').unlink()
        os.chmod(self.folder, 0o755)
        self.assertEqual(app.read(self.folder)['state'], 'invalid')
        os.chmod(self.folder, 0o700)
        self.assertEqual(app.read(self.folder)['state'], 'available')
        real = self.root / 'real.json'
        path.rename(real)
        path.symlink_to(real)
        self.assertEqual(app.read(self.folder)['state'], 'invalid')

    def test_readers_during_replacement(self):
        fetch.refresh(self.folder, answers(banxico(), ecb()))
        stop, seen = threading.Event(), set()

        def reading():
            while not stop.is_set():
                seen.add(app.read(self.folder)['state'])

        thread = threading.Thread(target=reading)
        thread.start()
        for _ in range(150):
            fetch.refresh(self.folder, answers(banxico(), ecb()))
        stop.set()
        thread.join()
        self.assertEqual(seen, {'available'})

    def test_describe(self):
        self.assertIn('Dólar: sin datos.', app.describe(app.read(self.folder)))
        fetch.refresh(self.folder, answers(banxico(), fetch.Rejected('offline')))
        text = app.describe(app.read(self.folder))
        self.assertIn(
            'Dólar: 19.6772 MXN, FIX del ' + app.day_label(DAY) + ' (Banco de México).', text
        )
        self.assertEqual(app.day_label('2026-12-03'), '3 dic 2026')
        self.assertIn('Euro: no se pudo consultar.', text)
        fetch.refresh(self.folder, answers(fetch.Rejected('offline'), ecb()))
        self.assertIn(
            'Dólar: no se pudo actualizar. Se conserva 19.6772 MXN',
            app.describe(app.read(self.folder)),
        )


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    seen = []

    def log_message(self, *_):
        pass

    def do_GET(self):
        Handler.seen.append((self.path, dict(self.headers)))
        body, length, status, extra = b'<a/>', None, 200, {}
        if self.path == '/redirect':
            status, extra = 302, {'Location': 'https://example.invalid/', 'Set-Cookie': 'a=b'}
        elif self.path == '/error':
            status = 503
        elif self.path == '/large':
            body = b'x' * (fetch.MAX_BODY + 1)
        elif self.path == '/gzip':
            extra = {'Content-Encoding': 'gzip'}
        elif self.path == '/short':
            length = 100
        elif self.path == '/close':
            extra = {'Connection': 'close'}  # As both real sources answer.
        self.send_response(status)
        for key, value in extra.items():
            self.send_header(key, value)
        if self.path == '/endless':
            self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()
            try:
                while True:
                    self.wfile.write(b'1000\r\n' + b'x' * 4096 + b'\r\n')
            except OSError:
                return
        self.send_header('Content-Length', str(len(body) if length is None else length))
        self.end_headers()
        if self.path == '/slow':
            try:
                for _ in range(100):
                    time.sleep(0.2)
                    self.wfile.write(b'')
                    self.wfile.flush()
            except OSError:
                return
        try:
            self.wfile.write(body)
        except OSError:
            pass
        self.close_connection = True


class Quiet(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, *_):
        pass


class Connection(Case):
    def certificate(self, name, host, days=2):
        key, cert = self.root / (name + '.key'), self.root / (name + '.pem')
        subprocess.run(
            [
                '/usr/bin/openssl',
                'req',
                '-x509',
                '-newkey',
                'rsa:2048',
                '-nodes',
                '-keyout',
                str(key),
                '-out',
                str(cert),
                '-days',
                str(days),
                '-subj',
                '/CN=' + host,
                '-addext',
                'subjectAltName=DNS:' + host,
            ],
            check=True,
            capture_output=True,
        )
        return key, cert

    def serve(self, host='localhost'):
        key, cert = self.certificate('server', host)
        server = Quiet(('127.0.0.1', 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1], ssl.create_default_context(cafile=str(cert))

    def get(self, path, port, context, seconds=5):
        return fetch.download(
            'localhost', path, time.monotonic() + seconds, port=port, context=context
        )

    def test_answers(self):
        port, context = self.serve()
        Handler.seen.clear()
        self.assertEqual(self.get('/ok', port, context), b'<a/>')
        self.assertEqual(self.get('/close', port, context), b'<a/>')
        headers = Handler.seen[0][1]
        self.assertEqual(
            {k.lower() for k in headers},
            {'host', 'user-agent', 'accept', 'accept-encoding', 'connection'},
        )
        self.assertEqual(headers['User-Agent'], 'exchange-rates/1.0')
        for path, code in (
            ('/redirect', 'redirect'),
            ('/error', 'http_status'),
            ('/large', 'too_large'),
            ('/endless', 'too_large'),
            ('/gzip', 'bad_content'),
        ):
            self.rejected(code, lambda: self.get(path, port, context))
        self.assertEqual(
            len(Handler.seen), 7
        )  # The redirect was not followed and no request was retried.
        with self.assertRaises(fetch.Rejected):
            self.get('/short', port, context)
        started = time.monotonic()
        self.rejected('timeout', lambda: self.get('/slow', port, context, seconds=1))
        self.assertLess(time.monotonic() - started, 3)

    def test_certificates(self):
        port, _ = self.serve()
        self.rejected('certificate', lambda: self.get('/ok', port, None))  # The real public list.
        port, context = self.serve('other.example')
        self.rejected('certificate', lambda: self.get('/ok', port, context))
        real = fetch.trust()
        self.assertTrue(
            real.check_hostname
            and real.verify_mode is ssl.CERT_REQUIRED
            and real.minimum_version >= ssl.TLSVersion.TLSv1_2
        )

    def test_offline(self):
        with socket.socket() as chosen:
            chosen.bind(('127.0.0.1', 0))
            port = chosen.getsockname()[1]
        self.rejected('offline', lambda: self.get('/ok', port, None))
        self.rejected(
            'offline', lambda: fetch.download('no-such-host.invalid', '/', time.monotonic() + 10)
        )
        self.rejected('timeout', lambda: fetch.download('localhost', '/', time.monotonic() - 1))


PROBE = r'''
import json,os,socket,sys
c=json.loads(sys.argv[1]);out={}
def attempt(name,fn):
 try:fn();out[name]='allowed'
 except PermissionError:out[name]='denied'
 except OSError as e:out[name]='error:'+type(e).__name__
def connect(family,address):
 with socket.socket(family) as s:
  s.settimeout(3);s.connect(address)
for p in c['read']:attempt('read '+p,lambda:os.close(os.open(p,os.O_RDONLY)))
for p in c['list']:attempt('list '+p,lambda:os.listdir(p))
for p in c['stat']:attempt('stat '+p,lambda:os.stat(p))
for p in c['write']:attempt('write '+p,lambda:os.close(os.open(p,os.O_WRONLY|os.O_CREAT,0o600)))
for p in c['unlink']:attempt('unlink '+p,lambda:os.unlink(p))
for p in c['mkdir']:attempt('mkdir '+p,lambda:os.mkdir(p))
for port in c['local']:attempt('connect local '+str(port),lambda:connect(socket.AF_INET,('127.0.0.1',port)))
attempt('connect local6',lambda:connect(socket.AF_INET6,('::1',443)))
for port in (80,22,8443):attempt('connect other '+str(port),lambda:connect(socket.AF_INET,('192.0.2.1',port)))
attempt('connect unix',lambda:connect(socket.AF_UNIX,c['unix']))
def bind():
 with socket.socket() as s:s.bind(('127.0.0.1',0))
attempt('bind',bind)
def udp():
 with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:s.sendto(b'x',('192.0.2.1',443))
attempt('udp',udp)
attempt('fork',lambda:(os.fork() or os._exit(0)))
attempt('signal parent',lambda:os.kill(os.getppid(),0))
for p in ('/usr/bin/true','/bin/sh','/usr/bin/mdfind','/usr/bin/security'):attempt('exec '+p,lambda:os.execv(p,[p]))
print(json.dumps(out))
'''


class Sandbox(Case):
    def setUp(self):
        super().setUp()
        # A look-alike of the private data: none of it may be opened, listed or written.
        for name in (
            'contexts/owner/context.json',
            'contexts/owner/stores/finance/finance.sqlite',
            'backups/recovery-x/bundle.json',
            'controller.json',
            'run/a/activation.json',
        ):
            path = self.data / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'private')

    def native(self, *args, stdin=None):
        return subprocess.run(
            [
                '/usr/bin/sandbox-exec',
                '-p',
                app.profile(CODE, self.folder),
                app.PYTHON,
                '-I',
                '-S',
                '-B',
                *args,
            ],
            cwd='/',
            env=app.ENV,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_reaches_only_its_folder(self):
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        endpoint = Path('/private/tmp') / ('rates-' + os.urandom(4).hex() + '.sock')
        unix = socket.socket(socket.AF_UNIX)
        unix.bind(str(endpoint))
        unix.listen(1)
        private = [str(p) for p in self.data.rglob('*') if p.is_file()]
        home = Path.home()
        read = [
            *private,
            str(home / 'Documents/HUB.md'),
            '/private/etc/passwd',
            '/private/etc/hosts',
            str(CODE / 'demos/os-lab/control/runtime.py'),
            str(app.DATA / 'app-authority.json') if app.DATA.exists() else str(self.witness),
        ]
        listed = [
            str(self.data),
            str(self.data / 'contexts'),
            str(self.data / 'backups'),
            str(home),
            '/Users',
            '/Applications',
            '/private/tmp',
            str(CODE),
            str(CODE / 'demos/os-lab/exchange-rates'),
        ]
        stats = [
            str(self.data / 'contexts/owner/context.json'),
            str(self.data / 'backups'),
            str(home / 'Documents/HUB.md'),
        ]
        write = [
            *private,
            str(self.data / 'new.txt'),
            str(self.folder / 'other.json'),
            str(home / 'rates-probe.txt'),
            '/private/tmp/rates-probe.txt',
            str(CODE / app.PROGRAM),
        ]
        config = {
            'read': read,
            'list': listed,
            'stat': stats,
            'write': write,
            'unlink': private,
            'mkdir': [str(self.folder / 'x'), str(self.data / 'x')],
            'local': [listener.getsockname()[1], 443, 19930, 19940],
            'unix': str(endpoint),
        }
        try:
            run = self.native('-c', PROBE, json.dumps(config))
        finally:
            listener.close()
            unix.close()
            endpoint.unlink()
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)
        self.assertGreater(len(result), 45)
        self.assertEqual({k: v for k, v in result.items() if v != 'denied'}, {})
        self.assertTrue(
            all((self.data / p).read_bytes() in (b'private', b'witness\n') for p in private)
        )

    def test_its_own_files(self):
        script = (
            "import os,sys\nd=sys.argv[1]\nfd=os.open(d+'/"
            + app.PARTIAL
            + "',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600);os.write(fd,b'a');os.fsync(fd);os.close(fd)\n"
            "os.replace(d+'/"
            + app.PARTIAL
            + "',d+'/"
            + app.FILE
            + "');fd=os.open(d,os.O_RDONLY);os.fsync(fd);os.close(fd);print(open(d+'/"
            + app.FILE
            + "').read())"
        )
        run = self.native('-c', script, str(self.folder))
        self.assertEqual((run.stdout.strip(), run.returncode), ('a', 0), run.stderr)

    def test_refuses_to_run_without_the_sandbox(self):
        run = subprocess.run(
            [
                app.PYTHON,
                '-I',
                '-S',
                '-B',
                str(CODE / app.PROGRAM),
                str(self.folder),
                str(self.witness),
            ],
            cwd='/',
            env=app.ENV,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            (json.loads(run.stdout), run.returncode),
            ({'code': 'sandbox_required', 'status': 'error'}, 2),
        )
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertEqual(fetch.main(['a']), {'status': 'error', 'code': 'invocation'})

    def test_missing_witness_stops_it(self):
        run = self.native(
            str(CODE / app.PROGRAM), str(self.folder), '/private/tmp/' + os.urandom(8).hex()
        )
        self.assertIn(json.loads(run.stdout)['status'], ('error', 'done'))
        self.witness.unlink()
        with self.assertRaises(OSError):
            app.Run(CODE, self.folder, self.witness).execute()

    def test_one_at_a_time_and_stop(self):
        import fcntl

        fd = os.open(self.folder / app.LOCK, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.assertEqual(app.Run(CODE, self.folder, self.witness).execute(), {'status': 'busy'})
        os.close(fd)
        run = app.Run(CODE, self.folder, self.witness)
        run.stop()
        self.assertEqual(run.execute(), {'status': 'stopped'})
        self.assertFalse((self.folder / app.FILE).exists())

    def test_opening_never_waits(self):
        # The app opens at once whatever the network does; a second opening soon after asks nothing.
        background = app.Background(CODE, self.folder, self.witness)
        started = time.monotonic()
        self.assertTrue(background.start())
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertFalse(background.start())
        self.assertTrue(background.stop())
        self.assertFalse(background.start())
        background.started -= app.Background.GAP
        self.assertTrue(background.start())
        self.assertTrue(background.stop())
        self.assertIn(app.read(self.folder)['state'], ('absent', 'available'))

    def test_custody_before_start(self):
        os.chmod(self.folder, 0o755)
        with self.assertRaises(ValueError):
            app.Run(CODE, self.folder, self.witness).execute()
        os.chmod(self.folder, 0o700)
        shutil.rmtree(self.folder)
        self.folder.symlink_to(self.root)
        with self.assertRaises(ValueError):
            app.Run(CODE, self.folder, self.witness).execute()
        self.folder.unlink()
        self.folder.mkdir()


class Boundary(unittest.TestCase):
    """The app keeps both of its blocks: the native network denial and the page's own-origin rule."""

    def test_hosts_live_in_one_file(self):
        hosts = [spec['host'] for spec in fetch.SOURCES.values()]
        self.assertEqual(hosts, ['www.banxico.org.mx', 'www.ecb.europa.eu'])
        found = set()
        for path in (CODE / 'demos').rglob('*'):
            if path.is_file() and path.suffix in (
                '.py',
                '.mjs',
                '.js',
                '.html',
                '.css',
                '.json',
                '.sql',
            ):
                text = path.read_text('utf-8', 'replace')
                if any(host in text for host in hosts):
                    found.add(path.relative_to(CODE).as_posix())
        self.assertEqual(
            found - {'demos/os-lab/exchange-rates/tests/test_exchange_rates.py'}, {app.PROGRAM}
        )

    def test_app_profiles_still_deny_the_network(self):
        import runtime_policy as policy

        data = policy.DATA_ROOT
        for role in sorted(policy.ROLES - {'career_reader'}):
            text = policy.policy(
                role,
                policy.QA_CODE_ROOT,
                policy.CONTROL_ROOT / 'public-runtime',
                data / 'contexts/examples',
            )
            lines = text.splitlines()
            self.assertIn('(deny network*)', lines)
            self.assertFalse([line for line in lines if line.startswith('(allow network')])
            probe = (
                "import socket,sys\n"
                "for address in (('192.0.2.1',443),('192.0.2.1',80)):\n"
                " try:\n  s=socket.socket();s.settimeout(2);s.connect(address);print('connected')\n"
                " except PermissionError:print('denied')\n"
                " except OSError as e:print(type(e).__name__)\n"
            )
            run = subprocess.run(
                ['/usr/bin/sandbox-exec', '-p', text, app.PYTHON, '-I', '-S', '-B', '-c', probe],
                cwd='/',
                env=app.ENV,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(run.stdout.split(), ['denied', 'denied'], role + run.stderr)
        node = policy.policy(
            'node',
            policy.QA_CODE_ROOT,
            policy.CONTROL_ROOT / 'public-runtime',
            data / 'contexts/examples',
            server_port=19999,
        )
        self.assertEqual(
            [line for line in node.splitlines() if line.startswith('(allow network')],
            [
                '(allow network-bind (local ip "localhost:19999"))',
                '(allow network-inbound (local ip "localhost:19999"))',
            ],
        )

    def test_node_itself_cannot_leave(self):
        import runtime_policy as policy

        text = policy.policy(
            'node',
            policy.QA_CODE_ROOT,
            policy.CONTROL_ROOT / 'public-runtime',
            policy.DATA_ROOT / 'contexts/examples',
            server_port=19999,
        )
        script = (
            "const net=require('net'),dns=require('dns');let n=0;const out=[];const end=()=>{if(++n===2)console.log(out.sort().join(' '))};"
            "net.connect(443,'192.0.2.1').on('error',e=>{out.push('tcp:'+e.code);end()}).on('connect',()=>{out.push('tcp:connected');end()});"
            "dns.lookup('example.com',e=>{out.push('dns:'+(e?'failed':'resolved'));end()});"
        )
        run = subprocess.run(
            [
                '/usr/bin/sandbox-exec',
                '-p',
                text,
                app.PYTHON,
                '-I',
                '-S',
                '-B',
                '-c',
                'import os,sys;os.execv(sys.argv[1],sys.argv[1:])',
                candidate.NODE,
                '-e',
                script,
            ],
            cwd='/',
            env=app.ENV,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(run.stdout.strip(), 'dns:failed tcp:EPERM', run.stderr)

    def test_page_rule(self):
        web = CODE / 'demos/os-lab/career-server'
        rule = "connect-src 'self'"
        self.assertEqual((web / 'web/index.html').read_text().count(rule), 1)
        self.assertEqual((web / 'server/server.mjs').read_text().count(rule), 1)

    def test_no_writer_or_schema_changed(self):
        names = [
            f'demos/os-lab/control/{n}.py'
            for n in (
                'runtime_policy',
                'finance_store',
                'workspace_store',
                'attention_store',
                'local_leaf',
                'runtime',
            )
        ]
        run = subprocess.run(
            [
                '/usr/bin/git',
                '-C',
                str(CODE),
                'diff',
                '--name-only',
                'ec52fc4',
                '--',
                *names,
                'demos/os-lab/owned-source',
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(run.stdout, '')


if __name__ == '__main__':
    unittest.main(verbosity=1)
