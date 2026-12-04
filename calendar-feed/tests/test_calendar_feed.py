"""Tests of the calendar program, its sandbox and the app's side. Invented calendars only.

    <pinned python> -I -S -B demos/os-lab/calendar-feed/tests/test_calendar_feed.py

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
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.dont_write_bytecode = True
os.umask(0o077)
CODE = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(CODE / 'demos/os-lab/calendar-feed'), str(CODE / 'demos/os-lab/control')]
import calendar_feed as app
import fetch_calendar as fetch

TODAY = date(2026, 12, 3)
PRIVATE = 'https://calendar.google.com/calendar/ical/alguien%40example.com/private-0123456789abcdef0123456789abcdef/basic.ics'
PUBLIC = 'https://calendar.google.com/calendar/ical/es.mexican%23holiday%40group.v.calendar.google.com/public/basic.ics'


def ics(*events, name='Personal', zone='America/Mazatlan', head=''):
    body = [
        'BEGIN:VCALENDAR',
        'PRODID:-//Google Inc//Google Calendar 70.9054//EN',
        'VERSION:2.0',
        'CALSCALE:GREGORIAN',
        'METHOD:PUBLISH',
    ]
    if name is not None:
        body.append('X-WR-CALNAME:' + name)
    if zone is not None:
        body.append('X-WR-TIMEZONE:' + zone)
    body += [line for line in head.splitlines() if line]
    # A zone description, as Google writes one: it must be skipped, not believed.
    body += [
        'BEGIN:VTIMEZONE',
        'TZID:America/Mexico_City',
        'BEGIN:STANDARD',
        'TZOFFSETFROM:-0600',
        'TZOFFSETTO:-0600',
        'TZNAME:CST',
        'DTSTART:19700101T000000',
        'END:STANDARD',
        'END:VTIMEZONE',
    ]
    for event in events:
        body += ['BEGIN:VEVENT', *[line for line in event.strip().splitlines()], 'END:VEVENT']
    body.append('END:VCALENDAR')
    return ('\r\n'.join(body) + '\r\n').encode()


def ev(uid, start, summary='Evento', *more):
    return '\n'.join(['UID:' + uid, start, 'SUMMARY:' + summary, *more])


def parse(raw, today=TODAY):
    return fetch.parse(raw, today)


def starts(result, title=None):
    return [e['start'] for e in result['events'] if title is None or e['title'] == title]


class Reading(unittest.TestCase):
    def test_all_day_and_window(self):
        r = parse(
            ics(
                ev('a', 'DTSTART;VALUE=DATE:20261212', 'Guadalupe', 'DTEND;VALUE=DATE:20261213'),
                ev('b', 'DTSTART;VALUE=DATE:20251212', 'Hace un año', 'DTEND;VALUE=DATE:20251213'),
                ev('c', 'DTSTART;VALUE=DATE:20270302', 'Último día', 'DTEND;VALUE=DATE:20270303'),
                ev('d', 'DTSTART;VALUE=DATE:20270304', 'Fuera', 'DTEND;VALUE=DATE:20270305'),
                ev('e', 'DTSTART;VALUE=DATE:20261126', 'Primer día'),
                ev('f', 'DTSTART;VALUE=DATE:20261120', 'Varios días', 'DTEND;VALUE=DATE:20261128'),
            )
        )
        self.assertEqual(
            (r['name'], r['from'], r['to'], r['skipped'], r['truncated']),
            ('Personal', '2026-11-26', '2027-03-03', 0, False),
        )
        self.assertEqual(
            [(e['title'], e['start'], e['end']) for e in r['events']],
            [
                ('Varios días', '2026-11-20', '2026-11-28'),
                ('Primer día', '2026-11-26', '2026-11-27'),
                ('Guadalupe', '2026-12-12', '2026-12-13'),
                ('Último día', '2027-03-02', '2027-03-03'),
            ],
        )
        self.assertTrue(all(e['allDay'] for e in r['events']))

    def test_times_in_the_app_zone(self):
        r = parse(
            ics(
                ev(
                    'a',
                    'DTSTART;TZID=America/Mexico_City:20261204T100000',
                    'CDMX',
                    'DTEND;TZID=America/Mexico_City:20261204T110000',
                ),
                ev('b', 'DTSTART:20261204T170000Z', 'UTC', 'DTEND:20261204T173000Z'),
                ev('c', 'DTSTART:20261204T090000', 'Flotante', 'DURATION:PT45M'),
                ev(
                    'd',
                    'DTSTART;TZID=America/Mazatlan:20261204T230000',
                    'Medianoche',
                    'DTEND;TZID=America/Mazatlan:20261205T010000',
                ),
                ev('e', 'DTSTART;TZID=America/Mazatlan:20261204T120000', 'Sin fin'),
            )
        )
        got = {e['title']: (e['start'], e['end'], e['allDay']) for e in r['events']}
        self.assertEqual(
            got,
            {
                'CDMX': ('2026-12-04T09:00', '2026-12-04T10:00', False),
                'UTC': ('2026-12-04T10:00', '2026-12-04T10:30', False),
                'Flotante': ('2026-12-04T09:00', '2026-12-04T09:45', False),
                'Medianoche': ('2026-12-04T23:00', '2026-12-05T01:00', False),
                'Sin fin': ('2026-12-04T12:00', '2026-12-04T12:00', False),
            },
        )
        # A floating time takes the calendar's own zone.
        r = parse(ics(ev('a', 'DTSTART:20261204T090000', 'Flotante'), zone='America/Mexico_City'))
        self.assertEqual(starts(r), ['2026-12-04T08:00'])

    def test_weekly_with_changes_and_cancellations(self):
        r = parse(
            ics(
                ev(
                    'w',
                    'DTSTART;TZID=America/Mazatlan:20261110T190000',
                    'Inglés',
                    'DTEND;TZID=America/Mazatlan:20261110T200000',
                    'RRULE:FREQ=WEEKLY;BYDAY=TU,TH',
                    'EXDATE;TZID=America/Mazatlan:20261201T190000,20261203T190000',
                ),
                ev(
                    'w',
                    'DTSTART;TZID=America/Mazatlan:20261210T180000',
                    'Inglés (cambio)',
                    'DTEND;TZID=America/Mazatlan:20261210T190000',
                    'RECURRENCE-ID;TZID=America/Mazatlan:20261210T190000',
                ),
                ev(
                    'w',
                    'DTSTART;TZID=America/Mazatlan:20261208T190000',
                    'Inglés',
                    'RECURRENCE-ID;TZID=America/Mazatlan:20261208T190000',
                    'STATUS:CANCELLED',
                ),
            ),
            today=date(2026, 12, 3),
        )
        first = [e for e in r['events'] if e['start'] < '2026-12-16']
        self.assertEqual(
            [(e['title'], e['start']) for e in first],
            [
                ('Inglés', '2026-11-26T19:00'),
                ('Inglés (cambio)', '2026-12-10T18:00'),
                ('Inglés', '2026-12-15T19:00'),
            ],
        )
        self.assertNotIn('2026-12-08T19:00', starts(r))
        self.assertNotIn('2026-12-03T19:00', starts(r))
        self.assertNotIn('2026-12-01T19:00', starts(r))
        self.assertEqual(r['events'][-1]['start'], '2027-03-02T19:00')
        self.assertEqual(r['skipped'], 0)

    def test_monthly_and_yearly(self):
        r = parse(
            ics(
                ev(
                    'm31',
                    'DTSTART;VALUE=DATE:20261031',
                    'Día 31',
                    'RRULE:FREQ=MONTHLY;BYMONTHDAY=31',
                ),
                ev(
                    'last',
                    'DTSTART;TZID=America/Mazatlan:20261127T080000',
                    'Último viernes',
                    'RRULE:FREQ=MONTHLY;BYDAY=-1FR',
                ),
                ev('leap', 'DTSTART;VALUE=DATE:20240229', 'Bisiesto', 'RRULE:FREQ=YEARLY'),
                ev('bday', 'DTSTART;VALUE=DATE:19900115', 'Cumpleaños', 'RRULE:FREQ=YEARLY'),
                ev(
                    'nov',
                    'DTSTART;VALUE=DATE:20201126',
                    'Cuarto jueves',
                    'RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=4TH',
                ),
                ev(
                    'two',
                    'DTSTART;VALUE=DATE:20261201',
                    'Cada dos meses',
                    'RRULE:FREQ=MONTHLY;INTERVAL=2',
                ),
            )
        )
        self.assertEqual(starts(r, 'Día 31'), ['2026-12-31', '2027-01-31'])
        self.assertEqual(
            starts(r, 'Último viernes'),
            ['2026-11-27T08:00', '2026-12-25T08:00', '2027-01-29T08:00', '2027-02-26T08:00'],
        )
        self.assertEqual(starts(r, 'Bisiesto'), [])
        self.assertEqual(starts(r, 'Cumpleaños'), ['2027-01-15'])
        self.assertEqual(starts(r, 'Cuarto jueves'), ['2026-11-26'])
        self.assertEqual(starts(r, 'Cada dos meses'), ['2026-12-01', '2027-02-01'])

    def test_count_and_until(self):
        r = parse(
            ics(
                ev('c3', 'DTSTART;VALUE=DATE:20261201', 'Tres veces', 'RRULE:FREQ=DAILY;COUNT=3'),
                ev(
                    'old', 'DTSTART;VALUE=DATE:20200101', 'Ya terminó', 'RRULE:FREQ=WEEKLY;COUNT=10'
                ),
                ev(
                    'u',
                    'DTSTART;TZID=America/Mazatlan:20261201T090000',
                    'Hasta el 4',
                    'RRULE:FREQ=DAILY;UNTIL=20261204T160000Z',
                ),
                ev(
                    'ud',
                    'DTSTART;VALUE=DATE:20261201',
                    'Hasta fecha',
                    'RRULE:FREQ=WEEKLY;UNTIL=20261215',
                ),
                ev(
                    'daily',
                    'DTSTART;TZID=America/Mazatlan:20000101T070000',
                    'Diario desde 2000',
                    'RRULE:FREQ=DAILY;INTERVAL=1',
                ),
            )
        )
        self.assertEqual(starts(r, 'Tres veces'), ['2026-12-01', '2026-12-02', '2026-12-03'])
        self.assertEqual(starts(r, 'Ya terminó'), [])
        self.assertEqual(
            starts(r, 'Hasta el 4'),
            ['2026-12-01T09:00', '2026-12-02T09:00', '2026-12-03T09:00', '2026-12-04T09:00'],
        )
        self.assertEqual(starts(r, 'Hasta fecha'), ['2026-12-01', '2026-12-08', '2026-12-15'])
        self.assertEqual(len(starts(r, 'Diario desde 2000')), 98)

    def test_daylight_saving_elsewhere(self):
        # Mazatlán has no daylight saving; New York changes on 14 March 2027.
        r = parse(
            ics(
                ev(
                    'ny',
                    'DTSTART;TZID=America/New_York:20270301T090000',
                    'Nueva York',
                    'DTEND;TZID=America/New_York:20270301T100000',
                    'RRULE:FREQ=WEEKLY',
                )
            ),
            today=date(2027, 3, 3),
        )
        self.assertEqual(
            starts(r)[:4],
            ['2027-03-01T07:00', '2027-03-08T07:00', '2027-03-15T06:00', '2027-03-22T06:00'],
        )

    def test_what_cannot_be_read_is_counted_not_guessed(self):
        r = parse(
            ics(
                ev('h', 'DTSTART:20261204T090000Z', 'Cada hora', 'RRULE:FREQ=HOURLY'),
                ev(
                    'p',
                    'DTSTART;VALUE=DATE:20261201',
                    'Posición',
                    'RRULE:FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1',
                ),
                ev(
                    'r',
                    'DTSTART;VALUE=DATE:20261201',
                    'Fechas sueltas',
                    'RDATE;VALUE=DATE:20261205',
                ),
                ev('z', 'DTSTART;TZID=Mars/Olympus:20261204T090000', 'Zona rara'),
                ev('d', 'DTSTART:2026-12-04', 'Fecha rara'),
                ev('two', 'DTSTART;VALUE=DATE:20261204', 'Doble', 'DTSTART;VALUE=DATE:20261205'),
                ev('neg', 'DTSTART:20261204T090000Z', 'Al revés', 'DTEND:20261204T080000Z'),
                ev('ok', 'DTSTART;VALUE=DATE:20261204', 'Bien'),
            )
        )
        self.assertEqual([e['title'] for e in r['events']], ['Bien'])
        self.assertEqual(r['skipped'], 7)

    def test_only_what_agenda_shows_is_kept(self):
        raw = ics(
            ev(
                'a',
                'DTSTART:20261204T170000Z',
                'Junta',
                'DTEND:20261204T180000Z',
                'DESCRIPTION:Contraseña del wifi: secreta\\nLiga',
                'LOCATION:Calle Falsa 123',
                'ATTENDEE;CN=Ana:mailto:ana@example.com',
                'ORGANIZER:mailto:luis@example.com',
                'URL:https://meet.google.com/abc-defg-hij',
                'X-GOOGLE-CONFERENCE:https://meet.google.com/abc-defg-hij',
                'BEGIN:VALARM',
                'ACTION:DISPLAY',
                'DESCRIPTION:Recordatorio',
                'TRIGGER:-P0DT0H10M0S',
                'END:VALARM',
            )
        )
        r = parse(raw)
        self.assertEqual(
            r['events'],
            [
                {
                    'title': 'Junta',
                    'start': '2026-12-04T10:00',
                    'end': '2026-12-04T11:00',
                    'allDay': False,
                }
            ],
        )
        stored = json.dumps(r, ensure_ascii=False)
        for secret in (
            'secreta',
            'Calle',
            'mailto',
            'example.com',
            'meet.google',
            'Recordatorio',
            'Ana',
        ):
            self.assertNotIn(secret, stored)

    def test_text(self):
        r = parse(
            ics(
                ev('a', 'DTSTART;VALUE=DATE:20261204', 'Pan\\, leche\\; y \\\\ más\\nmañana'),
                ev('b', 'DTSTART;VALUE=DATE:20261205', 'Con \x1b[31mcontrol‮ al revés'),
                ev('c', 'DTSTART;VALUE=DATE:20261206', 'x' * 500),
                'UID:d\nDTSTART;VALUE=DATE:20261207',
            )
        )
        titles = [e['title'] for e in r['events']]
        self.assertEqual(titles[0], 'Pan, leche; y \\ más mañana')
        self.assertEqual(titles[1], 'Con [31mcontrol al revés')
        self.assertEqual(len(titles[2]), fetch.MAX_TITLE)
        self.assertEqual(titles[3], 'Sin título')

    def test_folding_and_bom(self):
        raw = ics(
            ev(
                'a',
                'DTSTART;VALUE=DATE:20261204',
                'Un título largo que Google',
                ' parte en dos líneas',
            )
        )
        r = parse(b'\xef\xbb\xbf' + raw)
        self.assertEqual(r['events'][0]['title'], 'Un título largo que Googleparte en dos líneas')

    def test_broken_files(self):
        for raw in (
            b'<html>Iniciar sesi\xc3\xb3n</html>',
            b'',
            ics()[:-30],
            ics(ev('a', 'DTSTART;VALUE=DATE:20261204', 'Sin cierre')).replace(
                b'END:VEVENT', b'END:VTODO'
            ),
            'BEGIN:VCALENDAR\r\nX-WR-CALNAME:\xe9\r\nEND:VCALENDAR\r\n'.encode('latin-1'),
            ics(ev('a', 'DTSTART;VALUE=DATE:20261204', 'Nulo\x00')),
        ):
            with self.assertRaises(fetch.Rejected, msg=raw[:40]):
                parse(raw)
        # A broken line breaks only the event that holds it.
        r = parse(
            ics(
                ev('a', 'DTSTART;VALUE=DATE:20261204', 'Roto', 'ESTO NO ES UNA LINEA'),
                ev('b', 'DTSTART;VALUE=DATE:20261205', 'Sano'),
            )
        )
        self.assertEqual(([e['title'] for e in r['events']], r['skipped']), (['Sano'], 1))

    def test_cancelled_series_and_lonely_change(self):
        r = parse(
            ics(
                ev(
                    's',
                    'DTSTART;VALUE=DATE:20261201',
                    'Cancelada',
                    'RRULE:FREQ=DAILY',
                    'STATUS:CANCELLED',
                ),
                ev(
                    's',
                    'DTSTART;VALUE=DATE:20261205',
                    'Cambio de cancelada',
                    'RECURRENCE-ID;VALUE=DATE:20261204',
                ),
                ev(
                    'x',
                    'DTSTART;TZID=America/Mazatlan:20261206T100000',
                    'Invitación a una sola',
                    'RECURRENCE-ID;TZID=America/Mazatlan:20261206T090000',
                ),
            )
        )
        self.assertEqual([e['title'] for e in r['events']], ['Invitación a una sola'])

    def test_limits(self):
        many = [
            ev(str(i), 'DTSTART;VALUE=DATE:20261204', 'E%04d' % i)
            for i in range(fetch.MAX_EVENTS + 5)
        ]
        r = parse(ics(*many))
        self.assertEqual((len(r['events']), r['truncated']), (fetch.MAX_EVENTS, True))
        name = parse(ics(name='N' * 300))['name']
        self.assertEqual(len(name), fetch.MAX_NAME)
        self.assertEqual(parse(ics(name=None))['name'], 'Calendario')


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(
            tempfile.mkdtemp(prefix='calendar-', dir=os.path.realpath(tempfile.gettempdir()))
        )
        self.data = self.root / 'data'
        self.data.mkdir(mode=0o700)
        self.folder = self.data / 'calendar'
        self.folder.mkdir(mode=0o700)
        self.witness = self.data / 'isolation-witness.txt'
        self.witness.write_bytes(b'witness\n')

    def tearDown(self):
        for path in (self.folder, self.data):
            if path.exists() and not path.is_symlink():
                os.chmod(path, 0o700)
        shutil.rmtree(self.root)

    def rejected(self, code, action):
        with self.assertRaises(fetch.Rejected) as caught:
            action()
        self.assertEqual(str(caught.exception), code)

    def connect(self, *addresses):
        for address in addresses:
            self.assertEqual(app.connect(address, self.folder)['status'], 'connected')
        return [app.identity(app.normalized(a)) for a in addresses]


def answers(table):
    def get(host, path, deadline):
        assert host == fetch.HOST
        value = table[path]
        if isinstance(value, Exception):
            raise value
        return value

    return get


PATH = PRIVATE[len('https://calendar.google.com') :]
PUBLIC_PATH = PUBLIC[len('https://calendar.google.com') :]


class State(Case):
    def test_first_then_failure_keeps_last_good(self):
        mine, holidays = self.connect(PRIVATE, PUBLIC)
        state = fetch.refresh(
            self.folder,
            answers(
                {
                    PATH: ics(ev('a', 'DTSTART;VALUE=DATE:20261204', 'Uno')),
                    PUBLIC_PATH: ics(
                        ev('b', 'DTSTART;VALUE=DATE:20261212', 'Fiesta'), name='Festivos'
                    ),
                }
            ),
            TODAY,
        )
        self.assertEqual(
            {k: v['result'] for k, v in state['attempts'].items()}, {mine: 'ok', holidays: 'ok'}
        )
        before = state['calendars'][mine]
        state = fetch.refresh(
            self.folder, answers({PATH: fetch.Rejected('offline'), PUBLIC_PATH: b'roto'}), TODAY
        )
        self.assertEqual(state['calendars'][mine], before)
        self.assertEqual(
            {k: v['result'] for k, v in state['attempts'].items()},
            {mine: 'offline', holidays: 'bad_calendar'},
        )
        self.assertEqual(state['calendars'][holidays]['name'], 'Festivos')
        self.assertEqual(fetch.load(self.folder), state)

    def test_removed_address_takes_its_events(self):
        mine, holidays = self.connect(PRIVATE, PUBLIC)
        get = answers(
            {PATH: ics(ev('a', 'DTSTART;VALUE=DATE:20261204', 'Uno')), PUBLIC_PATH: ics()}
        )
        fetch.refresh(self.folder, get, TODAY)
        saved = json.loads((self.folder / app.ADDRESSES).read_text())
        saved['addresses'] = saved['addresses'][1:]
        (self.folder / app.ADDRESSES).write_text(json.dumps(saved))
        state = fetch.refresh(self.folder, get, TODAY)
        self.assertEqual(list(state['calendars']), [holidays])

    def test_no_address_no_calendar(self):
        state = fetch.refresh(self.folder, answers({}), TODAY)
        self.assertEqual(state, {'schema': fetch.SCHEMA, 'calendars': {}, 'attempts': {}})

    def test_saved_addresses_are_checked_again(self):
        self.connect(PRIVATE)
        path = self.folder / app.ADDRESSES
        good = json.loads(path.read_text())
        for change in (
            lambda v: v['addresses'][0].update(
                address=PRIVATE.replace('calendar.google.com', 'calendar.google.com.evil.example')
            ),
            lambda v: v['addresses'][0].update(address='http://calendar.google.com' + PATH),
            lambda v: v['addresses'][0].update(
                address=PRIVATE.replace('/basic.ics', '/basic.ics?x=1')
            ),
            lambda v: v['addresses'][0].update(id='0' * 16),
            lambda v: v.update(addresses=v['addresses'] * 6),
            lambda v: v.update(schema='otro'),
        ):
            value = json.loads(json.dumps(good))
            change(value)
            path.write_text(json.dumps(value))
            self.rejected('addresses_unreadable', lambda: fetch.saved(self.folder))
        path.write_text(json.dumps(good))
        os.chmod(path, 0o644)
        self.rejected('addresses_unreadable', lambda: fetch.saved(self.folder))
        os.chmod(path, 0o600)
        self.assertEqual(len(fetch.saved(self.folder)), 1)

    def test_untrusted_previous_is_replaced(self):
        (mine,) = self.connect(PRIVATE)
        (self.folder / fetch.FILE).write_text('{"schema":"x"}')
        os.chmod(self.folder / fetch.FILE, 0o600)
        state = fetch.refresh(self.folder, answers({PATH: fetch.Rejected('timeout')}), TODAY)
        self.assertEqual((state['calendars'], state['attempts'][mine]['result']), ({}, 'timeout'))

    def test_stuck_calendar_does_not_hold_the_others(self):
        mine, holidays = self.connect(PRIVATE, PUBLIC)
        fetch.SOURCE_SECONDS, saved = 1, fetch.SOURCE_SECONDS

        def get(host, path, deadline):
            if path == PATH:
                time.sleep(30)
            return ics(ev('b', 'DTSTART;VALUE=DATE:20261212', 'Fiesta'))

        try:
            started = time.monotonic()
            state = fetch.refresh(self.folder, get, TODAY)
        finally:
            fetch.SOURCE_SECONDS = saved
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(
            {k: v['result'] for k, v in state['attempts'].items()},
            {mine: 'timeout', holidays: 'ok'},
        )


class AppSide(Case):
    def test_connect_accepts_only_google_calendar_addresses(self):
        self.assertEqual(app.normalized('  webcal://calendar.google.com' + PATH + '\n'), PRIVATE)
        self.assertEqual(app.normalized(PRIVATE.replace('%40', '@')), PRIVATE)
        for text in (
            '',
            'hola',
            'http://calendar.google.com' + PATH,
            'https://calendar.google.com.evil.example' + PATH,
            'https://evil.example/calendar.google.com' + PATH,
            PRIVATE + '?ctz=x',
            PRIVATE.replace('private-', 'private-zz'),
            'https://calendar.google.com/calendar/u/0/r',
            PRIVATE.replace('basic.ics', 'full.ics'),
        ):
            self.assertEqual(
                app.connect(text, self.folder),
                {'status': 'error', 'code': 'calendar_address_refused'},
                text,
            )
        answer = app.connect(PRIVATE, self.folder)
        self.assertEqual(answer['status'], 'connected')
        self.assertNotIn('private-', json.dumps(answer))
        self.assertEqual(app.connect(PRIVATE, self.folder)['status'], 'already_connected')
        self.assertEqual(oct((self.folder / app.ADDRESSES).stat().st_mode & 0o777), '0o600')
        for n in range(4):
            app.connect(PRIVATE.replace('0123456789abcdef0123', 'f%019d' % n), self.folder)
        self.assertEqual(
            app.connect(PUBLIC, self.folder), {'status': 'error', 'code': 'calendar_limit'}
        )
        self.assertEqual(len(app.addresses(self.folder)), 5)

    def test_read_states_and_never_the_address(self):
        self.assertEqual(app.read(self.folder)['state'], 'not_connected')
        (mine,) = self.connect(PRIVATE)
        pending = app.read(self.folder)
        self.assertEqual(
            (
                pending['state'],
                pending['calendars'][0]['name'],
                pending['calendars'][0]['lastAttempt'],
            ),
            ('available', None, None),
        )
        fetch.refresh(
            self.folder,
            answers(
                {
                    PATH: ics(
                        ev(
                            'a',
                            'DTSTART;TZID=America/Mazatlan:20261204T100000',
                            'Dentista',
                            'DTEND;TZID=America/Mazatlan:20261204T104500',
                        )
                    )
                }
            ),
            TODAY,
        )
        value = app.read(self.folder)
        self.assertEqual(
            value['events'],
            [
                {
                    'title': 'Dentista',
                    'start': '2026-12-04T10:00',
                    'end': '2026-12-04T10:45',
                    'allDay': False,
                    'calendar': mine,
                }
            ],
        )
        self.assertEqual(value['calendars'][0]['lastAttempt']['result'], 'ok')
        text = json.dumps(value) + app.describe(value)
        for part in ('private-', 'alguien', 'calendar.google', 'basic.ics'):
            self.assertNotIn(part, text)
        self.assertNotIn('Dentista', app.describe(value))
        # A file that does not pass the check is said, never shown as an empty day.
        (self.folder / app.FILE).write_text(
            '{"schema":"grove-calendar-file/v1","calendars":{},"attempts":{},"x":1}'
        )
        self.assertEqual(app.read(self.folder)['state'], 'invalid')
        os.chmod(self.folder / app.ADDRESSES, 0o644)
        self.assertEqual(app.read(self.folder)['state'], 'invalid')

    def test_disconnect_forgets_everything_here(self):
        self.connect(PRIVATE)
        fetch.refresh(
            self.folder, answers({PATH: ics(ev('a', 'DTSTART;VALUE=DATE:20261204', 'Uno'))}), TODAY
        )
        self.assertEqual(app.disconnect(self.folder), {'status': 'disconnected'})
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), [app.LOCK])
        self.assertEqual(app.read(self.folder)['state'], 'not_connected')
        self.assertEqual(app.disconnect(self.folder), {'status': 'not_connected'})

    def test_examples_are_invented_and_valid(self):
        value = app.read(self.folder, realm='examples', today=TODAY)
        self.assertEqual(value['state'], 'examples')
        self.assertFalse(any(self.folder.iterdir()))
        self.assertTrue(
            all(
                app.valid_event({k: v for k, v in e.items() if k != 'calendar'})
                for e in value['events']
            )
        )
        self.assertIn(
            'Dentista', [e['title'] for e in value['events'] if e['start'].startswith('2026-12-03')]
        )

    def test_describe(self):
        self.assertEqual(app.describe(app.read(self.folder)), 'No hay calendarios conectados.')
        (mine,) = self.connect(PRIVATE)
        fetch.refresh(
            self.folder,
            answers(
                {
                    PATH: ics(
                        ev('a', 'DTSTART;VALUE=DATE:20261204', 'Uno'), ev('z', 'DTSTART:x', 'Rara')
                    )
                }
            ),
            TODAY,
        )
        fetch.refresh(self.folder, answers({PATH: fetch.Rejected('address_rejected')}), TODAY)
        self.assertEqual(
            app.describe(app.read(self.folder)),
            'Personal: 1 evento del 26 de noviembre de 2026 al 3 de marzo de 2027 (Google rechazó la dirección; se conservan los eventos anteriores). 1 no se pudo leer.',
        )


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    seen = []

    def log_message(self, *_):
        pass

    def do_GET(self):
        Handler.seen.append((self.path, dict(self.headers)))
        body, status, extra, kind = ics(), 200, {}, 'text/calendar; charset=utf-8'
        if self.path == '/redirect':
            status, extra = 302, {'Location': 'https://accounts.google.com/', 'Set-Cookie': 'a=b'}
        elif self.path in ('/gone', '/forbidden'):
            status = 404 if self.path == '/gone' else 403
        elif self.path == '/error':
            status = 503
        elif self.path == '/html':
            kind, body = 'text/html; charset=utf-8', b'<html>Iniciar sesion</html>'
        elif self.path == '/gzip':
            extra = {'Content-Encoding': 'gzip'}
        self.send_response(status)
        self.send_header('Content-Type', kind)
        for key, value in extra.items():
            self.send_header(key, value)
        if self.path == '/endless':
            self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()
            try:
                while True:
                    self.wfile.write(b'100000\r\n' + b'x' * 0x100000 + b'\r\n')
            except OSError:
                return
        self.send_header('Content-Length', str(len(body)))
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
    def serve(self, host='localhost'):
        key, cert = self.root / 'server.key', self.root / 'server.pem'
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
                '2',
                '-subj',
                '/CN=' + host,
                '-addext',
                'subjectAltName=DNS:' + host,
            ],
            check=True,
            capture_output=True,
        )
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
        self.assertEqual(self.get('/ok', port, context), ics())
        headers = Handler.seen[0][1]
        self.assertEqual(
            {k.lower() for k in headers},
            {'host', 'user-agent', 'accept', 'accept-encoding', 'connection'},
        )
        self.assertEqual(headers['User-Agent'], 'calendar-feed/1.0')
        for path, code in (
            ('/redirect', 'redirect'),
            ('/gone', 'address_rejected'),
            ('/forbidden', 'address_rejected'),
            ('/error', 'http_status'),
            ('/html', 'bad_response'),
            ('/gzip', 'bad_response'),
        ):
            self.rejected(code, lambda: self.get(path, port, context))
        self.assertEqual(
            len(Handler.seen), 7
        )  # The redirect was not followed and nothing was retried.
        fetch.MAX_BODY, saved = 4 * 1024 * 1024, fetch.MAX_BODY
        try:
            self.rejected('too_large', lambda: self.get('/endless', port, context, seconds=20))
        finally:
            fetch.MAX_BODY = saved
        started = time.monotonic()
        self.rejected('timeout', lambda: self.get('/slow', port, context, seconds=1))
        self.assertLess(time.monotonic() - started, 3)

    def test_certificates_and_offline(self):
        port, _ = self.serve()
        self.rejected('certificate', lambda: self.get('/ok', port, None))
        with socket.socket() as chosen:
            chosen.bind(('127.0.0.1', 0))
            free = chosen.getsockname()[1]
        self.rejected('offline', lambda: self.get('/ok', free, None))
        self.rejected(
            'offline', lambda: fetch.download('no-such-host.invalid', '/', time.monotonic() + 10)
        )
        real = fetch.trust()
        self.assertTrue(
            real.check_hostname
            and real.verify_mode is ssl.CERT_REQUIRED
            and real.minimum_version >= ssl.TLSVersion.TLSv1_2
        )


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
for p in c['write']:attempt('write '+p,lambda:os.close(os.open(p,os.O_WRONLY|os.O_CREAT,0o600)))
for p in c['unlink']:attempt('unlink '+p,lambda:os.unlink(p))
for port in c['local']:attempt('connect local '+str(port),lambda:connect(socket.AF_INET,('127.0.0.1',port)))
attempt('connect local6',lambda:connect(socket.AF_INET6,('::1',443)))
for port in (80,22,8443):attempt('connect other '+str(port),lambda:connect(socket.AF_INET,('192.0.2.1',port)))
def bind():
 with socket.socket() as s:s.bind(('127.0.0.1',0))
attempt('bind',bind)
attempt('fork',lambda:(os.fork() or os._exit(0)))
for p in ('/usr/bin/true','/bin/sh','/usr/bin/security'):attempt('exec '+p,lambda:os.execv(p,[p]))
print(json.dumps(out))
'''


class Sandbox(Case):
    def setUp(self):
        super().setUp()
        for name in (
            'contexts/owner/context.json',
            'contexts/owner/stores/finance/finance.sqlite',
            'backups/recovery-x/bundle.json',
            'exchange-rates/exchange-rates.json',
            'controller.json',
        ):
            path = self.data / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'private')
        self.connect(PRIVATE)

    def native(self, *args):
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

    def test_reaches_only_what_it_needs(self):
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        private = [str(p) for p in self.data.rglob('*') if p.is_file() and p.parent != self.folder]
        home = Path.home()
        config = {
            'read': [
                *private,
                str(home / 'Documents/HUB.md'),
                '/private/etc/passwd',
                str(CODE / 'demos/os-lab/control/runtime.py'),
            ],
            'list': [
                str(self.data),
                str(self.data / 'contexts'),
                str(home),
                '/private/tmp',
                str(CODE),
            ],
            'write': [
                *private,
                str(self.data / 'new.txt'),
                str(self.folder / app.ADDRESSES),
                str(self.folder / 'other.json'),
                str(CODE / app.PROGRAM),
            ],
            'unlink': [*private, str(self.folder / app.ADDRESSES)],
            'local': [listener.getsockname()[1], 443, 19930, 19940, 19984],
        }
        try:
            run = self.native('-c', PROBE, json.dumps(config))
        finally:
            listener.close()
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)
        self.assertGreater(len(result), 35)
        self.assertEqual({k: v for k, v in result.items() if v != 'denied'}, {})
        self.assertTrue((self.folder / app.ADDRESSES).read_text().startswith('{'))

    def test_reads_addresses_and_time_zones_and_writes_its_file(self):
        # Run as the program itself is run: from its one readable file, not imported from a folder.
        script = (
            'import sys,json,runpy,types;f=types.SimpleNamespace(**runpy.run_path(sys.argv[1]));from pathlib import Path;from datetime import date\n'
            'd=Path(sys.argv[2]);a=f.saved(d);r=f.parse(sys.argv[3].encode(),date(2026,12,3))\n'
            's={"schema":f.SCHEMA,"calendars":{a[0]["id"]:{**r,"fetchedAt":"2026-12-03T10:00:00Z"}},"attempts":{}}\n'
            'f.store(d,s);print(json.dumps(f.load(d)["calendars"][a[0]["id"]]["events"]))'
        )
        raw = ics(ev('a', 'DTSTART;TZID=America/New_York:20261204T090000', 'NY')).decode()
        run = self.native('-c', script, str(CODE / app.PROGRAM), str(self.folder), raw)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)[0]['start'], '2026-12-04T07:00')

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
        self.assertFalse((self.folder / app.FILE).exists())
        self.assertEqual(fetch.main(['a']), {'status': 'error', 'code': 'invocation'})

    def test_one_at_a_time_stop_and_nothing_to_ask(self):
        import fcntl

        fd = os.open(self.folder / app.LOCK, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.assertEqual(app.Run(CODE, self.folder, self.witness).execute(), {'status': 'busy'})
        os.close(fd)
        run = app.Run(CODE, self.folder, self.witness)
        run.stop()
        self.assertEqual(run.execute(), {'status': 'stopped'})
        app.disconnect(self.folder)
        self.assertEqual(
            app.Run(CODE, self.folder, self.witness).execute(), {'status': 'not_connected'}
        )
        self.assertFalse((self.folder / app.FILE).exists())

    def test_opening_never_waits(self):
        app.disconnect(self.folder)
        background = app.Background(CODE, self.folder, self.witness)
        started = time.monotonic()
        self.assertTrue(background.start())
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertFalse(background.start())
        self.assertTrue(background.stop())
        background.started -= app.Background.GAP
        self.assertTrue(background.start())
        self.assertTrue(background.stop())

    def test_custody_before_start(self):
        os.chmod(self.folder, 0o755)
        with self.assertRaises(ValueError):
            app.Run(CODE, self.folder, self.witness).execute()
        with self.assertRaises(ValueError):
            app.connect(PUBLIC, self.folder)
        os.chmod(self.folder, 0o700)
        self.witness.unlink()
        with self.assertRaises(OSError):
            app.Run(CODE, self.folder, self.witness).execute()


class Boundary(unittest.TestCase):
    """The host lives in one program; the app keeps both of its network blocks."""

    def test_host_lives_in_one_file(self):
        # Tests stay outside the release; they may name the host to prove it is refused.
        found, tests = set(), CODE / 'demos/os-lab/calendar-feed/tests'
        for path in (CODE / 'demos').rglob('*'):
            if (
                path.is_file()
                and not path.is_relative_to(tests)
                and path.suffix in ('.py', '.mjs', '.js', '.html', '.css', '.json', '.sql')
            ):
                if 'calendar.google.com' in path.read_text('utf-8', 'replace'):
                    found.add(path.relative_to(CODE).as_posix())
        self.assertEqual(found, {app.PROGRAM})

    def test_app_profiles_still_deny_the_network(self):
        import runtime_policy as policy

        for role in sorted(policy.ROLES - {'career_reader'}):
            lines = policy.policy(
                role,
                policy.QA_CODE_ROOT,
                policy.CONTROL_ROOT / 'public-runtime',
                policy.DATA_ROOT / 'contexts/examples',
            ).splitlines()
            self.assertIn('(deny network*)', lines)
            self.assertFalse([line for line in lines if line.startswith('(allow network')])

    def test_page_rule(self):
        web = CODE / 'demos/os-lab/career-server'
        rule = "connect-src 'self'"
        self.assertEqual((web / 'web/index.html').read_text().count(rule), 1)
        self.assertEqual((web / 'server/server.mjs').read_text().count(rule), 1)

    def test_no_writer_schema_or_backup_changed(self):
        names = [
            f'demos/os-lab/control/{n}.py'
            for n in (
                'runtime_policy',
                'finance_store',
                'workspace_store',
                'attention_store',
                'local_leaf',
                'runtime',
                'recovery',
                'recovery_files',
                'backup_attempt',
            )
        ]
        run = subprocess.run(
            [
                '/usr/bin/git',
                '-C',
                str(CODE),
                'diff',
                '--name-only',
                '6fdbcae',
                '--',
                *names,
                'demos/os-lab/owned-source',
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(run.stdout, '')
        # The addresses live beside the stores, never inside a context that a backup copies.
        self.assertEqual(app.FOLDER.parent, app.DATA)


if __name__ == '__main__':
    unittest.main(verbosity=1)
