"""App side of the calendar: keep the saved addresses, start the separate program, read its file.

The app itself never reaches the internet. This module names no host: it starts
calendar-feed/fetch_calendar.py in its own sandbox, which can read only its code,
the saved addresses and the time zones, and later reads the one file that program
leaves, checking it again. An address is a key to a whole calendar: it is written
only here, by the owner's own access, and it never leaves this module, not even in an
error. Importing performs no I/O.
"""

from datetime import date, datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import threading
import time
from zoneinfo import ZoneInfo

import candidate

PYTHON = candidate.PYTHON
DATA = candidate.DATA
FOLDER = DATA / 'calendar'
FILE, PARTIAL, LOCK, ADDRESSES, ADDRESSES_PARTIAL = (
    'calendar.json',
    '.calendar.new',
    '.lock',
    'addresses.json',
    '.addresses.new',
)
WITNESS = DATA / 'isolation-witness.txt'
PROGRAM = 'demos/os-lab/calendar-feed/fetch_calendar.py'
SCHEMA = 'grove-calendar/v1'
FILE_SCHEMA = 'grove-calendar-file/v1'
ADDRESSES_SCHEMA = 'grove-calendar-addresses/v1'
ADDRESS = re.compile(
    r'https://calendar\.google\.com/calendar/ical/[A-Za-z0-9._%+-]{1,200}/(?:private-[0-9a-f]{16,64}|public)/basic\.ics'
)
MAX_FILE, MAX_ADDRESSES_FILE, MAX_CALENDARS, MAX_EVENTS, MAX_TITLE, MAX_NAME = (
    4 * 1024 * 1024,
    8192,
    5,
    1500,
    200,
    80,
)
ZONE = ZoneInfo('America/Mazatlan')
ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C', 'TZ': 'UTC'}
TIMEOUT = 90
# Only the fixed Python, its OpenSSL, the public certificate list and the time zones.
READABLE = (
    '/usr/lib',
    '/System/Library',
    '/System/Volumes/Preboot/Cryptexes',
    str(Path(PYTHON).parents[8]),
    '/opt/homebrew/Cellar/openssl@3',
    '/private/var/db/timezone',
)
READABLE_FILES = ('/', '/dev/null', '/dev/urandom', '/opt/homebrew/etc/ca-certificates/cert.pem')
LINKS = ('/usr/share/zoneinfo', '/var/db/timezone/zoneinfo', '/opt/homebrew/opt/openssl@3')
RESOLVER = '/private/var/run/mDNSResponder'


def literal(path):
    return '(literal ' + json.dumps(str(path)) + ')'


def subpath(path):
    return '(subpath ' + json.dumps(str(path)) + ')'


def profile(code, folder=FOLDER):
    """Sandbox of the calendar program, as text. Everything not named here is denied.

    macOS filters by port, not by host name, so it allows any address on 443 except
    this computer. The program itself holds the host and follows no redirect.
    """
    program, written = Path(code) / PROGRAM, [folder / FILE, folder / PARTIAL]
    seen = {
        program,
        folder,
        folder / ADDRESSES,
        *written,
        Path(RESOLVER),
        Path('/var'),
        *map(Path, LINKS),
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
                '(allow file-read* '
                + ' '.join(map(literal, (folder, folder / ADDRESSES, *written)))
                + ')',
                '(allow file-write* ' + ' '.join(map(literal, written)) + ')',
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
        raise ValueError('calendar_custody')


def folder_ready(folder=FOLDER):
    private(folder.parent, stat.S_ISDIR)
    if not os.path.lexists(folder):
        folder.mkdir(mode=0o700)
    private(folder, stat.S_ISDIR)


class locked:
    """One change at a time across processes: a fetch, a new address or a removal."""

    def __init__(self, folder, wait):
        self.folder, self.wait, self.fd = folder, wait, None

    def __enter__(self):
        self.fd = os.open(self.folder / LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            private(self.folder / LOCK, stat.S_ISREG)
            deadline = time.monotonic() + self.wait
            while True:
                try:
                    fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return True
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        return False
                    time.sleep(0.2)
        except BaseException:
            os.close(self.fd)
            raise

    def __exit__(self, *_):
        os.close(self.fd)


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
        folder_ready(self.folder)
        self.witness.read_bytes()  # It must be readable here for its denial there to mean anything.
        # No address saved: nothing to ask, and no program to start.
        if not os.path.lexists(self.folder / ADDRESSES):
            return {'status': 'not_connected'}
        with locked(self.folder, 0) as held:
            if not held:
                return {'status': 'busy'}
            process = self.spawn()
            if process is None:
                return {'status': 'stopped'}
            try:
                output, _ = process.communicate(timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=5)
                return {'status': 'error', 'code': 'calendar_timeout'}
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
                if code in ('sandbox_required', 'write_failed', 'addresses_unreadable')
                else 'calendar_failed',
            }

    def stop(self):
        with self.guard:
            self.stopped = True
            if self.process is not None and self.process.poll() is None:
                self.process.kill()


class Background:
    """Refresh while the app opens. A failure here never delays or blocks anything.

    Opening twice within a few minutes asks only once.
    """

    GAP = 300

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


# ----------------------------------------------------------------------------- addresses


def identity(address):
    return hashlib.sha256(address.encode()).hexdigest()[:16]


def instant():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def matches(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def private_bytes(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        # A link count of zero is a file replaced by a newer one after it was opened.
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink > 1
            or info.st_size > limit
        ):
            raise ValueError('calendar_custody')
        raw = stream.read(limit + 1)
    if len(raw) != info.st_size:
        raise ValueError('calendar_custody')
    return raw


def unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('duplicate_key')
        value[key] = item
    return value


def addresses(folder=FOLDER):
    """The saved entries, checked. Only this module ever holds them."""
    try:
        value = json.loads(
            private_bytes(folder / ADDRESSES, MAX_ADDRESSES_FILE), object_pairs_hook=unique
        )
    except FileNotFoundError:
        return []
    if (
        type(value) is not dict
        or set(value) != {'schema', 'addresses'}
        or value['schema'] != ADDRESSES_SCHEMA
        or type(value['addresses']) is not list
        or len(value['addresses']) > MAX_CALENDARS
    ):
        raise ValueError('calendar_addresses')
    for item in value['addresses']:
        if (
            type(item) is not dict
            or set(item) != {'id', 'address', 'addedAt'}
            or not matches(ADDRESS.pattern, item['address'])
            or item['id'] != identity(item['address'])
            or not matches(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', item['addedAt'])
        ):
            raise ValueError('calendar_addresses')
    if len({item['id'] for item in value['addresses']}) != len(value['addresses']):
        raise ValueError('calendar_addresses')
    return value['addresses']


def write_private(folder, name, partial, raw):
    path = folder / partial
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(path, folder / name)
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def normalized(text):
    """What the owner pasted, as one address. Google shows it with or without the scheme's case."""
    address = (text or '').strip()
    if address.startswith('webcal://'):
        address = 'https://' + address[len('webcal://') :]
    address = address.replace('@', '%40')
    return address if ADDRESS.fullmatch(address) else None


def connect(text, folder=FOLDER):
    """Save one more address. The answer never contains it."""
    address = normalized(text)
    if address is None:
        return {'status': 'error', 'code': 'calendar_address_refused'}
    folder_ready(folder)
    with locked(folder, 30) as held:
        if not held:
            return {'status': 'busy'}
        saved = addresses(folder)
        key = identity(address)
        if any(item['id'] == key for item in saved):
            return {'status': 'already_connected', 'calendar': key, 'calendars': len(saved)}
        if len(saved) >= MAX_CALENDARS:
            return {'status': 'error', 'code': 'calendar_limit'}
        saved = [*saved, {'id': key, 'address': address, 'addedAt': instant()}]
        raw = (
            json.dumps(
                {'schema': ADDRESSES_SCHEMA, 'addresses': saved},
                sort_keys=True,
                separators=(',', ':'),
            ).encode()
            + b'\n'
        )
        write_private(folder, ADDRESSES, ADDRESSES_PARTIAL, raw)
    return {'status': 'connected', 'calendar': key, 'calendars': len(saved)}


def disconnect(folder=FOLDER):
    """Forget every address and the events kept from them. Google is not touched."""
    if not os.path.lexists(folder):
        return {'status': 'not_connected'}
    private(folder, stat.S_ISDIR)
    with locked(folder, 30) as held:
        if not held:
            return {'status': 'busy'}
        removed = 0
        for name in (ADDRESSES, ADDRESSES_PARTIAL, FILE, PARTIAL):
            try:
                (folder / name).unlink()
                removed += 1
            except FileNotFoundError:
                pass
    return {'status': 'disconnected' if removed else 'not_connected'}


# ----------------------------------------------------------------------------- what the app shows


def valid_event(event):
    if (
        type(event) is not dict
        or set(event) != {'title', 'start', 'end', 'allDay'}
        or type(event['allDay']) is not bool
    ):
        return False
    shape = r'\d{4}-\d\d-\d\d' if event['allDay'] else r'\d{4}-\d\d-\d\dT\d\d:\d\d'
    return (
        type(event['title']) is str
        and 0 < len(event['title']) <= MAX_TITLE
        and matches(shape, event['start'])
        and matches(shape, event['end'])
        and event['start'] <= event['end']
    )


def check(value):
    """The file comes from a program that reached the internet: believe nothing unchecked."""
    if (
        type(value) is not dict
        or set(value) != {'schema', 'calendars', 'attempts'}
        or value['schema'] != FILE_SCHEMA
    ):
        raise ValueError('calendar_shape')
    for key in ('calendars', 'attempts'):
        if (
            type(value[key]) is not dict
            or len(value[key]) > MAX_CALENDARS
            or not all(matches(r'[0-9a-f]{16}', k) for k in value[key])
        ):
            raise ValueError('calendar_shape')
    for entry in value['calendars'].values():
        if (
            type(entry) is not dict
            or set(entry) != {'name', 'from', 'to', 'events', 'skipped', 'truncated', 'fetchedAt'}
            or type(entry['name']) is not str
            or not 0 < len(entry['name']) <= MAX_NAME
            or not matches(r'\d{4}-\d\d-\d\d', entry['from'])
            or not matches(r'\d{4}-\d\d-\d\d', entry['to'])
            or type(entry['events']) is not list
            or len(entry['events']) > MAX_EVENTS
            or type(entry['skipped']) is not int
            or entry['skipped'] < 0
            or type(entry['truncated']) is not bool
            or not matches(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', entry['fetchedAt'])
            or not all(valid_event(event) for event in entry['events'])
        ):
            raise ValueError('calendar_events')
    for attempt in value['attempts'].values():
        if (
            type(attempt) is not dict
            or set(attempt) != {'at', 'result'}
            or not matches(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', attempt['at'])
            or not matches(r'[a-z_]{2,32}', attempt['result'])
        ):
            raise ValueError('calendar_attempt')
    return value


def read(folder=FOLDER, realm='owner', today=None):
    """What the app shows. Never an address: calendars are known by a short fingerprint."""
    if realm == 'examples':
        return examples(today or datetime.now(ZONE).date())
    empty = {'status': 200, 'schema': SCHEMA, 'calendars': [], 'events': []}
    try:
        saved = addresses(folder)
    except (OSError, ValueError, RecursionError):
        return {**empty, 'state': 'invalid'}
    if not saved:
        return {**empty, 'state': 'not_connected'}
    try:
        value = check(json.loads(private_bytes(folder / FILE, MAX_FILE), object_pairs_hook=unique))
    except FileNotFoundError:
        value = {'calendars': {}, 'attempts': {}}
    except (OSError, ValueError, RecursionError):
        return {**empty, 'state': 'invalid'}
    calendars, events = [], []
    for item in saved:
        key, entry, attempt = (
            item['id'],
            value['calendars'].get(item['id']),
            value['attempts'].get(item['id']),
        )
        calendars.append(
            {
                'id': key,
                'name': entry['name'] if entry else None,
                'fetchedAt': entry['fetchedAt'] if entry else None,
                'from': entry['from'] if entry else None,
                'to': entry['to'] if entry else None,
                'skipped': entry['skipped'] if entry else 0,
                'truncated': entry['truncated'] if entry else False,
                'lastAttempt': attempt,
            }
        )
        if entry:
            events += [{**event, 'calendar': key} for event in entry['events']]
    events.sort(key=lambda e: (e['start'], e['end'], e['title']))
    return {**empty, 'state': 'available', 'calendars': calendars, 'events': events}


def examples(today):
    """Invented events for the examples realm, around today. No file is read."""

    def at(offset, hour, minute, minutes):
        start = datetime.combine(today + timedelta(days=offset), datetime.min.time()).replace(
            hour=hour, minute=minute
        )
        return start.strftime('%Y-%m-%dT%H:%M'), (start + timedelta(minutes=minutes)).strftime(
            '%Y-%m-%dT%H:%M'
        )

    def day(offset, days=1):
        return (today + timedelta(days=offset)).isoformat(), (
            today + timedelta(days=offset + days)
        ).isoformat()

    personal, family = 'e0a1b2c3d4e5f601', 'e0a1b2c3d4e5f602'
    events = []

    def timed(calendar, title, offset, hour, minute, minutes):
        start, end = at(offset, hour, minute, minutes)
        events.append(
            {'calendar': calendar, 'title': title, 'start': start, 'end': end, 'allDay': False}
        )

    def whole(calendar, title, offset, days=1):
        start, end = day(offset, days)
        events.append(
            {'calendar': calendar, 'title': title, 'start': start, 'end': end, 'allDay': True}
        )

    timed(personal, 'Llamada con la imprenta', 0, 10, 0, 45)
    timed(personal, 'Dentista', 0, 16, 30, 45)
    whole(family, 'Cumpleaños de Sofía', 1)
    timed(personal, 'Taller de tipografía', 2, 9, 0, 240)
    whole(personal, 'Viaje a Mazatlán', 5, 3)
    timed(family, 'Comida familiar', 6, 14, 0, 120)
    for offset in range(-7, 91):
        weekday = (today + timedelta(days=offset)).weekday()
        if weekday in (1, 3):
            timed(personal, 'Clase de inglés', offset, 19, 0, 60)
    events.sort(key=lambda e: (e['start'], e['end'], e['title']))
    now = instant()
    window = ((today - timedelta(days=7)).isoformat(), (today + timedelta(days=90)).isoformat())
    calendars = [
        {
            'id': key,
            'name': name,
            'fetchedAt': now,
            'from': window[0],
            'to': window[1],
            'skipped': 0,
            'truncated': False,
            'lastAttempt': {'at': now, 'result': 'ok'},
        }
        for key, name in ((personal, 'Personal'), (family, 'Familia'))
    ]
    return {
        'status': 200,
        'schema': SCHEMA,
        'state': 'examples',
        'calendars': calendars,
        'events': events,
    }


RESULTS = {
    'ok': 'al día',
    'offline': 'sin internet',
    'timeout': 'no respondió a tiempo',
    'address_rejected': 'Google rechazó la dirección',
    'redirect': 'respuesta inesperada',
    'http_status': 'respuesta inesperada',
    'bad_response': 'respuesta inesperada',
    'too_large': 'el calendario es demasiado grande',
    'bad_calendar': 'no se pudo leer',
    'certificate': 'certificado no válido',
}


MONTHS = (
    'enero',
    'febrero',
    'marzo',
    'abril',
    'mayo',
    'junio',
    'julio',
    'agosto',
    'septiembre',
    'octubre',
    'noviembre',
    'diciembre',
)


def span(first, last):
    """'del 26 de noviembre de 2026 al 3 de marzo de 2027', the year only when it helps."""
    if not first or not last:
        return 'sin fechas todavía'
    a, b = date.fromisoformat(first), date.fromisoformat(last)
    year = a.year != b.year or a.year != datetime.now(ZONE).year
    text = lambda d: f'{d.day} de {MONTHS[d.month - 1]}' + (f' de {d.year}' if year else '')
    return f'del {text(a)} al {text(b)}'


def describe(value):
    """A few plain lines for the accesses. Names and counts only, never an address or a title."""
    if value['state'] == 'not_connected':
        return 'No hay calendarios conectados.'
    if value['state'] == 'invalid':
        return 'El archivo del calendario no se pudo leer. Usa «Actualizar calendario».'
    lines = []
    for calendar in value['calendars']:
        count = sum(1 for event in value['events'] if event['calendar'] == calendar['id'])
        name = calendar['name'] or 'Calendario nuevo'
        attempt = calendar['lastAttempt']
        result = (
            RESULTS.get(attempt['result'], 'no se pudo actualizar')
            if attempt
            else 'aún sin consultar'
        )
        if attempt and attempt['result'] != 'ok' and calendar['fetchedAt']:
            result += '; se conservan los eventos anteriores'
        skipped = calendar['skipped']
        lines.append(
            f'{name}: {count} evento{"" if count == 1 else "s"} {span(calendar["from"], calendar["to"])} ({result}).'
            + (
                ''
                if not skipped
                else ' 1 no se pudo leer.'
                if skipped == 1
                else f' {skipped} no se pudieron leer.'
            )
        )
    return '\n'.join(lines)


def refresh(code, folder=FOLDER):
    """The manual access: fetch once, then report what the app will show."""
    result = Run(code, folder).execute()
    value = read(folder)
    return {
        **result,
        'state': value['state'],
        'calendars': len(value['calendars']),
        'events': len(value['events']),
        'attempts': {c['id']: (c['lastAttempt'] or {}).get('result') for c in value['calendars']},
    }, describe(value)
