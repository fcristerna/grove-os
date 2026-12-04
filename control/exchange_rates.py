"""App side of the exchange rates: start the separate fetch program and read its file.

The app itself never reaches the internet. This module names no host: it starts
exchange-rates/fetch_rates.py in its own sandbox, which can read only its code and
its own folder, and later reads the one file that program leaves, checking it again.
Importing performs no I/O.
"""

from datetime import date
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import threading
import time

import candidate

PYTHON = candidate.PYTHON
DATA = candidate.DATA
FOLDER = DATA / 'exchange-rates'
FILE, PARTIAL, LOCK = 'exchange-rates.json', '.exchange-rates.new', '.lock'
WITNESS = DATA / 'isolation-witness.txt'
PROGRAM = 'demos/os-lab/exchange-rates/fetch_rates.py'
SCHEMA = 'grove-exchange-rates/v1'
FILE_SCHEMA = 'grove-exchange-rates-file/v1'
SOURCES = {'USD': 'banxico-fix', 'EUR': 'ecb-reference'}
RANGES = {'USD': (80000, 600000), 'EUR': (80000, 700000)}
NAMES = {'USD': ('Dólar', 'Banco de México'), 'EUR': ('Euro', 'Banco Central Europeo')}
MAX_FILE = 4096
ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C', 'TZ': 'UTC'}
TIMEOUT = 40
# Only the fixed Python, its OpenSSL and the public certificate list.
READABLE = (
    '/usr/lib',
    '/System/Library',
    '/System/Volumes/Preboot/Cryptexes',
    str(Path(PYTHON).parents[8]),
    '/opt/homebrew/Cellar/openssl@3',
)
READABLE_FILES = ('/', '/dev/null', '/dev/urandom', '/opt/homebrew/etc/ca-certificates/cert.pem')
# Name lookup goes through this system socket. Nothing else local can be reached.
RESOLVER = '/private/var/run/mDNSResponder'


def literal(path):
    return '(literal ' + json.dumps(str(path)) + ')'


def subpath(path):
    return '(subpath ' + json.dumps(str(path)) + ')'


def profile(code, folder=FOLDER):
    """Sandbox of the fetch program, as text. Everything not named here is denied.

    macOS filters by port, not by host name, so it allows any address on 443 except
    this computer. The program itself holds the two hosts and follows no redirect.
    """
    program, files = Path(code) / PROGRAM, [folder / FILE, folder / PARTIAL]
    # Names only, never contents: the links and parent folders on the way to what is readable.
    seen = {
        program,
        folder,
        *files,
        Path('/opt/homebrew/opt/openssl@3'),
        Path(RESOLVER),
        Path('/var'),
        *map(Path, READABLE),
        *map(Path, READABLE_FILES),
    }
    for path in tuple(seen):
        seen.update(path.parents)
    return (
        '\n'.join(
            [
                '(version 1)',
                '(deny default)',
                '(allow process-exec ' + literal(PYTHON) + ')',
                '(allow sysctl-read)',
                '(allow file-read-metadata '
                + ' '.join(literal(path) for path in sorted(seen, key=str))
                + ')',
                '(allow file-read* '
                + ' '.join(
                    [*map(subpath, READABLE), *map(literal, READABLE_FILES), literal(program)]
                )
                + ')',
                '(allow file-read* ' + ' '.join(map(literal, (folder, *files))) + ')',
                '(allow file-write* ' + ' '.join(map(literal, files)) + ')',
                '(allow network-outbound ' + literal(RESOLVER) + ' (remote tcp "*:443"))',
                '(deny network-outbound (remote ip "localhost:*"))',
            ]
        )
        + '\n'
    )


def private(path, kind):
    info = path.lstat()
    if (
        not kind(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != (0o700 if kind is stat.S_ISDIR else 0o600)
    ):
        raise ValueError('exchange_rates_custody')


class Run:
    """One fetch at a time across processes. It can be stopped at any moment."""

    def __init__(self, code, folder=FOLDER, witness=WITNESS):
        self.code, self.folder, self.witness = Path(code), Path(folder), Path(witness)
        self.process, self.stopped, self.guard = None, False, threading.Lock()

    def spawn(self):
        with self.guard:
            if self.stopped:
                return None
            self.process = subprocess.Popen(
                [
                    '/usr/bin/sandbox-exec',
                    '-p',
                    profile(self.code, self.folder),
                    PYTHON,
                    '-I',
                    '-S',
                    '-B',
                    str(self.code / PROGRAM),
                    str(self.folder),
                    str(self.witness),
                ],
                cwd='/',
                env=ENV,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
            return self.process

    def execute(self):
        private(self.folder.parent, stat.S_ISDIR)
        self.witness.read_bytes()  # It must be readable here for its denial there to mean anything.
        if not os.path.lexists(self.folder):
            self.folder.mkdir(mode=0o700)
        private(self.folder, stat.S_ISDIR)
        fd = os.open(self.folder / LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            private(self.folder / LOCK, stat.S_ISREG)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {'status': 'busy'}
            process = self.spawn()
            if process is None:
                return {'status': 'stopped'}
            try:
                output, _ = process.communicate(timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=5)
                return {'status': 'error', 'code': 'exchange_rates_timeout'}
            try:
                value = json.loads(output)
            except ValueError:
                value = None
            value = value if type(value) is dict else {}
            if value.get('status') == 'done' and process.returncode == 0:
                return {'status': 'done'}
            code = value.get('code')
            return {
                'status': 'error',
                'code': code
                if code in ('sandbox_required', 'write_failed')
                else 'exchange_rates_failed',
            }
        finally:
            os.close(fd)

    def stop(self):
        with self.guard:
            self.stopped = True
            if self.process is not None and self.process.poll() is None:
                self.process.kill()


class Background:
    """Refresh while the app opens. A failure here never delays or blocks anything.

    Opening twice within a few minutes asks only once: the sources change once a day.
    """

    GAP = 600

    def __init__(self, code, folder=FOLDER, witness=WITNESS):
        self.code, self.folder, self.witness = Path(code), Path(folder), Path(witness)
        self.run, self.thread, self.started = None, None, None

    def start(self):
        now = time.monotonic()
        if self.thread is not None and (self.thread.is_alive() or now - self.started < self.GAP):
            return False
        self.started = now
        run = self.run = Run(self.code, self.folder, self.witness)

        def work():
            try:
                run.execute()
            except (OSError, ValueError, subprocess.SubprocessError):
                pass

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()
        return True

    def stop(self):
        if self.run is not None:
            self.run.stop()
        if self.thread is not None:
            self.thread.join(5)
        return self.thread is None or not self.thread.is_alive()


def unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('duplicate_key')
        value[key] = item
    return value


def matches(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def is_instant(value):
    return matches(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', value)


def is_day(value):
    return matches(r'\d{4}-\d\d-\d\d', value) and date.fromisoformat(value) is not None


def check(value):
    """The file comes from a program that reached the internet: believe nothing unchecked."""
    if (
        type(value) is not dict
        or set(value) != {'schema', 'rates', 'attempts'}
        or value['schema'] != FILE_SCHEMA
    ):
        raise ValueError('exchange_rates_shape')
    if any(
        type(value[key]) is not dict or not set(value[key]) <= set(SOURCES)
        for key in ('rates', 'attempts')
    ):
        raise ValueError('exchange_rates_shape')
    for currency, rate in value['rates'].items():
        low, high = RANGES[currency]
        if (
            type(rate) is not dict
            or set(rate) != {'perUnit', 'date', 'source', 'fetchedAt'}
            or rate['source'] != SOURCES[currency]
            or type(rate['perUnit']) is not int
            or not low <= rate['perUnit'] <= high
            or not is_day(rate['date'])
            or not is_instant(rate['fetchedAt'])
        ):
            raise ValueError('exchange_rates_rate')
    for attempt in value['attempts'].values():
        if (
            type(attempt) is not dict
            or set(attempt) != {'at', 'result'}
            or not is_instant(attempt['at'])
            or not matches(r'[a-z_]{2,32}', attempt['result'])
        ):
            raise ValueError('exchange_rates_attempt')
    return value


def load(folder):
    private(folder, stat.S_ISDIR)
    fd = os.open(folder / FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        # A link count of zero is a file replaced by a newer one after it was opened.
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink > 1
            or info.st_size > MAX_FILE
        ):
            raise ValueError('exchange_rates_custody')
        raw = stream.read(MAX_FILE + 1)
    if len(raw) != info.st_size:
        raise ValueError('exchange_rates_custody')
    return check(json.loads(raw, object_pairs_hook=unique))


def read(folder=FOLDER):
    """What the app shows. No file yet and a file that cannot be trusted are different answers."""
    state, rates, attempts = 'available', {}, {}
    try:
        value = load(Path(folder))
        rates, attempts = value['rates'], value['attempts']
    except FileNotFoundError:
        state = 'absent'
    except (OSError, ValueError, RecursionError):
        state = 'invalid'
    return {'status': 200, 'schema': SCHEMA, 'state': state, 'rates': rates, 'attempts': attempts}


MONTHS = ('ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic')


def day_label(day):
    value = date.fromisoformat(day)
    return f'{value.day} {MONTHS[value.month - 1]} {value.year}'


def describe(value):
    """One plain line per currency, for the manual access."""
    lines = []
    for currency, (name, source) in NAMES.items():
        rate, attempt = value['rates'].get(currency), value['attempts'].get(currency)
        failed = attempt is not None and attempt['result'] != 'ok'
        kind = 'FIX del ' if currency == 'USD' else 'del '
        shown = (
            f"{rate['perUnit'] // 10000}.{rate['perUnit'] % 10000:04d} MXN, {kind}{day_label(rate['date'])} ({source})"
            if rate
            else None
        )
        if shown:
            lines.append(
                f'{name}: no se pudo actualizar. Se conserva {shown}.'
                if failed
                else f'{name}: {shown}.'
            )
        else:
            lines.append(
                f'{name}: no se pudo consultar.'
                if failed or value['state'] == 'invalid'
                else f'{name}: sin datos.'
            )
    return '\n'.join(lines)


def refresh(code):
    """The manual access: fetch once, then report what the app will show."""
    result = Run(code).execute()
    value = read()
    return {
        **result,
        'state': value['state'],
        'rates': value['rates'],
        'attempts': {key: item['result'] for key, item in value['attempts'].items()},
    }, describe(value)
