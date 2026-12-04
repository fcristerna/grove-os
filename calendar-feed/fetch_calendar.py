"""Read the Google calendars whose .ics addresses were saved, and keep only what Agenda shows.

The second program of Grove OS that reaches the internet, under one documented exception. It runs alone in its own native sandbox, started by control/calendar_feed.py.
Of the data folder it reads only the saved addresses, checks them again (only
calendar.google.com), sends one GET per address with no cookies, and writes one file
with the events of a short window: title, start, end and whether it lasts all day.
Descriptions, places, guests, links and e-mail addresses are never kept. On any
failure it keeps the last good events of that calendar.

The sandbox limits ports, not host names: the host is the constant below, the path
must have the exact shape of a Google calendar address, and a redirect is a failure.
"""

from datetime import date, datetime, time as clock, timedelta, timezone
import hashlib
import http.client
import json
import os
import re
import ssl
import stat
import sys
import threading
import time
from itertools import chain
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SCHEMA = 'grove-calendar-file/v1'
ADDRESSES_SCHEMA = 'grove-calendar-addresses/v1'
FILE, PARTIAL, ADDRESSES = 'calendar.json', '.calendar.new', 'addresses.json'
HOST = 'calendar.google.com'
# Private addresses (mine) and public ones (tests). Both only on Google's host.
ADDRESS = re.compile(
    r'https://calendar\.google\.com(/calendar/ical/[A-Za-z0-9._%+-]{1,200}/(?:private-[0-9a-f]{16,64}|public)/basic\.ics)'
)
TRUST = '/opt/homebrew/etc/ca-certificates/cert.pem'
HEADERS = {
    'User-Agent': 'calendar-feed/1.0',
    'Accept': 'text/calendar',
    'Accept-Encoding': 'identity',
    'Connection': 'close',
}
# A calendar file holds its whole history: a personal one can weigh several MB.
MAX_BODY, MAX_FILE, MAX_ADDRESSES_FILE = 32 * 1024 * 1024, 4 * 1024 * 1024, 8192
MAX_CALENDARS, MAX_EVENTS, MAX_TITLE, MAX_NAME = 5, 1500, 200, 80
SOURCE_SECONDS, PROCESS_SECONDS = 30, 75
ZONE = ZoneInfo('America/Mazatlan')
BACK, AHEAD = 7, 90
# A repeating event is followed at most this many periods from its first one.
MAX_PERIODS = 40000
WEEKDAYS = ('MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU')


class Rejected(Exception):
    """A closed code for a whole calendar. It never carries text from the network."""


class Unsupported(Exception):
    """One event that cannot be read exactly. It is counted, never guessed."""


def expect(value, code='bad_calendar'):
    if not value:
        raise Rejected(code)


# ----------------------------------------------------------------------------- download


def trust():
    return ssl.create_default_context(cafile=TRUST)


def download(host, path, deadline, *, port=443, context=None):
    """One GET. Not proxied, not redirected, bounded in time and size."""

    def left():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError()
        return seconds

    try:
        connection = http.client.HTTPSConnection(
            host, port, timeout=left(), context=context or trust()
        )
        try:
            connection.request('GET', path, headers=HEADERS)
            channel = connection.sock
            channel.settimeout(left())
            response = connection.getresponse()
            if 300 <= response.status < 400:
                raise Rejected('redirect')
            # Google answers 404 to an address that was reset or never existed.
            if response.status in (401, 403, 404, 410):
                raise Rejected('address_rejected')
            if response.status != 200:
                raise Rejected('http_status')
            expect(
                response.getheader('Content-Encoding', 'identity').lower() == 'identity',
                'bad_response',
            )
            expect(
                (response.getheader('Content-Type') or '').split(';')[0].strip().lower()
                == 'text/calendar',
                'bad_response',
            )
            raw = bytearray()
            while not response.isclosed():
                channel.settimeout(left())
                part = response.read1(min(1 << 20, MAX_BODY + 1 - len(raw)))
                if not part:
                    break
                raw += part
                if len(raw) > MAX_BODY:
                    raise Rejected('too_large')
            expect(response.length in (None, 0), 'bad_response')
            return bytes(raw)
        finally:
            connection.close()
    except ssl.SSLCertVerificationError:
        raise Rejected('certificate') from None
    except TimeoutError:
        raise Rejected('timeout') from None
    except (http.client.HTTPException, ValueError):
        raise Rejected('bad_response') from None
    except OSError:
        raise Rejected('offline') from None


# ----------------------------------------------------------------------------- reading the file


def unfolded(text):
    """Content lines, with folded lines joined back (RFC 5545, 3.1)."""
    out = []
    for raw in text.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        if raw[:1] in (' ', '\t') and out:
            out[-1] += raw[1:]
        elif raw:
            out.append(raw)
    return out


def split_outside_quotes(text, mark):
    parts, current, quoted = [], [], False
    for char in text:
        if char == '"':
            quoted = not quoted
        if char == mark and not quoted:
            parts.append(''.join(current))
            current = []
        else:
            current.append(char)
    parts.append(''.join(current))
    return parts


def content_line(line):
    """NAME;PARAM=VALUE:VALUE as (name, params, value). The value is never interpreted here."""
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ':' and not quoted:
            break
    else:
        raise Rejected('bad_calendar')
    head, value = line[:index], line[index + 1 :]
    parts = split_outside_quotes(head, ';')
    name = parts[0].upper()
    expect(re.fullmatch(r'[A-Z0-9-]{1,64}', name))
    params = {}
    for part in parts[1:]:
        key, sep, item = part.partition('=')
        expect(sep and re.fullmatch(r'[A-Za-z0-9-]{1,64}', key))
        params[key.upper()] = item.strip('"')
    return name, params, value


KEPT = {'UID', 'SUMMARY', 'DTSTART', 'DTEND', 'DURATION', 'RRULE', 'RECURRENCE-ID', 'STATUS'}


def components(text):
    """The calendar's name and zone, and each event with only the properties used here."""
    calendar, events, stack, current = {'name': None, 'zone': None}, [], [], None
    lines = unfolded(text)
    expect(lines and lines[0].upper() == 'BEGIN:VCALENDAR')
    for line in lines:
        try:
            name, params, value = content_line(line)
        except Rejected:
            # A broken line breaks only what holds it; the structure itself must be sound.
            expect(not re.match(r'(?i)(BEGIN|END)\b', line))
            if current is not None:
                current['extra'].add('broken')
            continue
        if name in ('BEGIN', 'END'):
            kind = value.strip().upper()
            expect(re.fullmatch(r'[A-Z0-9-]{1,64}', kind))
            if name == 'BEGIN':
                stack.append(kind)
                expect(
                    len(stack) <= 8 and stack[0] == 'VCALENDAR' and stack.count('VCALENDAR') == 1
                )
                if stack == ['VCALENDAR', 'VEVENT']:
                    current = {'EXDATE': [], 'RDATE': [], 'extra': set()}
            else:
                expect(stack and stack[-1] == kind)
                if stack == ['VCALENDAR', 'VEVENT']:
                    events.append(current)
                    current = None
                stack.pop()
                if not stack:
                    break
            continue
        if stack == ['VCALENDAR']:
            if name == 'X-WR-CALNAME' and calendar['name'] is None:
                calendar['name'] = plain(value, MAX_NAME)
            elif name == 'X-WR-TIMEZONE' and calendar['zone'] is None:
                calendar['zone'] = value.strip()
        elif stack == ['VCALENDAR', 'VEVENT']:
            if name in ('EXDATE', 'RDATE'):
                current[name].append((params, value))
            elif name in KEPT:
                if name in current:
                    current['extra'].add(name)
                current[name] = (params, value)
    expect(not stack)
    return calendar, events


def plain(value, limit):
    """Text of one line: escapes undone, control characters and repeated spaces removed."""
    text = re.sub(r'\\([\\;,nN])', lambda m: ' ' if m[1] in 'nN' else m[1], value)
    text = re.sub(r'[\x00-\x1f\x7f\u2028\u2029\u202a-\u202e\u2066-\u2069]', ' ', text)
    text = ' '.join(text.split())
    return text[:limit].rstrip()


def zone(name):
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_+-]{0,30}(?:/[A-Za-z0-9_+-]{1,30}){0,2}', name or ''):
        raise Unsupported()
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise Unsupported() from None


def moment(params, value, floating):
    """A date, or a wall time with its zone. A time with no zone takes the calendar's."""
    value = value.strip()
    kind = params.get('VALUE', '').upper()
    if kind == 'DATE' or (not kind and re.fullmatch(r'\d{8}', value)):
        if not re.fullmatch(r'\d{8}', value):
            raise Unsupported()
        try:
            return date(int(value[:4]), int(value[4:6]), int(value[6:8]))
        except ValueError:
            raise Unsupported() from None
    if kind not in ('', 'DATE-TIME'):
        raise Unsupported()
    m = re.fullmatch(r'(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)(Z?)', value)
    if not m:
        raise Unsupported()
    try:
        wall = datetime(*map(int, m.groups()[:6]))
    except ValueError:
        raise Unsupported() from None
    if m[7]:
        return wall.replace(tzinfo=timezone.utc)
    return wall.replace(tzinfo=zone(params['TZID']) if 'TZID' in params else floating)


def duration(value):
    m = re.fullmatch(
        r'([+-]?)P(?:(\d{1,4})W|(?:(\d{1,4})D)?(?:T(?:(\d{1,4})H)?(?:(\d{1,4})M)?(?:(\d{1,6})S)?)?)',
        value.strip(),
    )
    if not m or value.strip() in ('P', '+P', '-P') or value.strip().endswith('T'):
        raise Unsupported()
    weeks, days, hours, minutes, seconds = (int(x or 0) for x in m.groups()[1:])
    span = timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)
    return -span if m[1] == '-' else span


# ----------------------------------------------------------------------------- repetition


def recurrence(value):
    """The supported part of RRULE. Anything else makes the event Unsupported."""
    rule = {}
    for part in value.strip().split(';'):
        key, sep, item = part.partition('=')
        key = key.upper()
        if not sep or key in rule:
            raise Unsupported()
        rule[key] = item.upper()
    if not set(rule) <= {
        'FREQ',
        'INTERVAL',
        'COUNT',
        'UNTIL',
        'BYDAY',
        'BYMONTHDAY',
        'BYMONTH',
        'WKST',
    }:
        raise Unsupported()
    if rule.get('FREQ') not in ('DAILY', 'WEEKLY', 'MONTHLY', 'YEARLY') or (
        'COUNT' in rule and 'UNTIL' in rule
    ):
        raise Unsupported()

    def number(text, low, high):
        if not re.fullmatch(r'[+-]?\d{1,5}', text) or not low <= int(text) <= high:
            raise Unsupported()
        return int(text)

    out = {
        'freq': rule['FREQ'],
        'interval': number(rule.get('INTERVAL', '1'), 1, 1000),
        'count': number(rule['COUNT'], 1, 100000) if 'COUNT' in rule else None,
        'until': None,
        'wkst': WEEKDAYS.index(rule['WKST']) if rule.get('WKST') in WEEKDAYS else 0,
        'byday': [],
        'bymonthday': [],
        'bymonth': [],
    }
    if 'WKST' in rule and rule['WKST'] not in WEEKDAYS:
        raise Unsupported()
    if 'UNTIL' in rule:
        out['until'] = moment({}, rule['UNTIL'], timezone.utc)
    for item in filter(None, rule.get('BYDAY', '').split(',')):
        m = re.fullmatch(r'([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)', item)
        if not m:
            raise Unsupported()
        ordinal = int(m[1]) if m[1] else None
        if ordinal is not None and (
            ordinal == 0 or abs(ordinal) > 5 or out['freq'] not in ('MONTHLY', 'YEARLY')
        ):
            raise Unsupported()
        out['byday'].append((ordinal, WEEKDAYS.index(m[2])))
    for item in filter(None, rule.get('BYMONTHDAY', '').split(',')):
        day = number(item, -31, 31)
        if day == 0:
            raise Unsupported()
        out['bymonthday'].append(day)
    for item in filter(None, rule.get('BYMONTH', '').split(',')):
        out['bymonth'].append(number(item, 1, 12))
    if (
        out['freq'] == 'YEARLY'
        and any(o is not None for o, _ in out['byday'])
        and not out['bymonth']
    ):
        raise Unsupported()
    if out['freq'] in ('DAILY', 'WEEKLY') and out['bymonthday']:
        raise Unsupported()
    return out


def month_days(year, month):
    first = date(year, month, 1)
    following = date(year + month // 12, month % 12 + 1, 1)
    return [first + timedelta(days=i) for i in range((following - first).days)]


def in_month(year, month, rule, start):
    """The days of one month that the rule picks."""
    days = month_days(year, month)
    picked = days
    if rule['bymonthday']:
        last = len(days)
        wanted = {d if d > 0 else last + d + 1 for d in rule['bymonthday']}
        picked = [d for d in picked if d.day in wanted]
    if rule['byday']:
        chosen = set()
        for ordinal, weekday in rule['byday']:
            matching = [d for d in days if d.weekday() == weekday]
            if ordinal is None:
                chosen.update(matching)
            elif abs(ordinal) <= len(matching):
                chosen.add(matching[ordinal - 1 if ordinal > 0 else ordinal])
        picked = [d for d in picked if d in chosen]
    if not rule['bymonthday'] and not rule['byday']:
        picked = [d for d in days if d.day == start.day]
    return picked


def candidates(rule, start, last_day):
    """Days the rule picks, period by period, from the first one. Stops after last_day."""
    first = start
    if rule['freq'] == 'WEEKLY':
        first = start - timedelta(days=(start.weekday() - rule['wkst']) % 7)
    for period in range(MAX_PERIODS):
        step = period * rule['interval']
        if rule['freq'] == 'DAILY':
            day = first + timedelta(days=step)
            days = [day]
            if rule['byday']:
                days = [d for d in days if d.weekday() in {w for _, w in rule['byday']}]
            beginning = day
        elif rule['freq'] == 'WEEKLY':
            week = first + timedelta(days=7 * step)
            weekdays = {w for _, w in rule['byday']} or {start.weekday()}
            days = [
                week + timedelta(days=i)
                for i in range(7)
                if (week + timedelta(days=i)).weekday() in weekdays
            ]
            beginning = week
        elif rule['freq'] == 'MONTHLY':
            index = start.month - 1 + step
            year, month = start.year + index // 12, index % 12 + 1
            if year > 9998:
                return
            days = in_month(year, month, rule, start)
            beginning = date(year, month, 1)
        else:
            year = start.year + step
            if year > 9998:
                return
            days = []
            for month in rule['bymonth'] or [start.month]:
                days += in_month(year, month, rule, start)
            beginning = date(year, 1, 1)
        if beginning > last_day:
            return
        if rule['bymonth'] and rule['freq'] != 'YEARLY':
            days = [d for d in days if d.month in rule['bymonth']]
        yield from sorted(days)
    raise Unsupported()


# ----------------------------------------------------------------------------- events


def key_of(value, timed):
    """What identifies one occurrence: its date, or its instant."""
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if timed else value.date()
    return value


def occurrences(event, floating, last_day):
    """Start of every occurrence (date, or aware datetime), in order, up to last_day."""
    start = moment(*event['DTSTART'], floating)
    timed = isinstance(start, datetime)
    if 'RRULE' not in event:
        yield start
        return
    rule = recurrence(event['RRULE'][1])
    first_day = start.date() if timed else start
    emitted = 0
    # The first occurrence is always the event's own start (RFC 5545), even off the rule.
    for day in chain([first_day], candidates(rule, first_day, last_day)):
        if day < first_day or (emitted and day == first_day):
            continue
        value = (
            datetime.combine(day, start.timetz()).replace(tzinfo=start.tzinfo, fold=0)
            if timed
            else day
        )
        until = rule['until']
        if until is not None:
            if (
                isinstance(until, datetime)
                and timed
                and value.astimezone(timezone.utc) > until.astimezone(timezone.utc)
            ):
                return
            if isinstance(until, datetime) and not timed and day > until.date():
                return
            if (
                isinstance(until, date)
                and not isinstance(until, datetime)
                and (value.date() if timed else value) > until
            ):
                return
        emitted += 1
        if rule['count'] is not None and emitted > rule['count']:
            return
        yield value


def span_of(event, start, floating):
    """How long it lasts: whole days for all-day events, exact time otherwise."""
    timed = isinstance(start, datetime)
    if 'DTEND' in event:
        end = moment(*event['DTEND'], floating)
        if isinstance(end, datetime) != timed:
            raise Unsupported()
        span = (
            (end.astimezone(timezone.utc) - start.astimezone(timezone.utc))
            if timed
            else timedelta(days=(end - start).days)
        )
    elif 'DURATION' in event:
        span = duration(event['DURATION'][1])
        if not timed:
            span = timedelta(days=span.days)
    else:
        span = timedelta(0) if timed else timedelta(days=1)
    if span < timedelta(0):
        raise Unsupported()
    if not timed and span < timedelta(days=1):
        span = timedelta(days=1)
    return span


def shown(start, span, title, window):
    """One occurrence as stored, in the app's zone, or None outside the window."""
    first, last = window
    if isinstance(start, datetime):
        begin = start.astimezone(ZONE)
        end = (start.astimezone(timezone.utc) + span).astimezone(ZONE)
        window_start = datetime.combine(first, clock(0), ZONE)
        window_end = datetime.combine(last + timedelta(days=1), clock(0), ZONE)
        if begin >= window_end or (end <= window_start and not (end == begin == window_start)):
            return None
        return {
            'title': title,
            'start': begin.strftime('%Y-%m-%dT%H:%M'),
            'end': end.strftime('%Y-%m-%dT%H:%M'),
            'allDay': False,
        }
    end = start + span
    if start > last or end <= first:
        return None
    return {'title': title, 'start': start.isoformat(), 'end': end.isoformat(), 'allDay': True}


def calendar_events(text, today):
    """Name, events of the window and how many could not be read exactly."""
    calendar, raw_events = components(text)
    floating = ZONE
    if calendar['zone']:
        try:
            floating = zone(calendar['zone'])
        except Unsupported:
            pass
    window = (today - timedelta(days=BACK), today + timedelta(days=AHEAD))
    skipped, events = 0, []
    series, overrides = {}, []
    for event in raw_events:
        if (
            event['extra'] & {'DTSTART', 'RRULE', 'RECURRENCE-ID', 'broken'}
            or 'DTSTART' not in event
        ):
            skipped += 1
            continue
        if 'RECURRENCE-ID' in event:
            overrides.append(event)
        else:
            series.setdefault(event.get('UID', (None, ''))[1].strip() or id(event), []).append(
                event
            )
    replaced = {}
    for event in overrides:
        try:
            uid = event.get('UID', (None, ''))[1].strip()
            start = moment(*event['DTSTART'], floating)
            original = moment(*event['RECURRENCE-ID'], floating)
            replaced.setdefault(uid, {})[key_of(original, isinstance(original, datetime))] = event
        except Unsupported:
            skipped += 1
    for uid, masters in series.items():
        for master in masters:
            try:
                status = master.get('STATUS', ({}, ''))[1].strip().upper()
                if status == 'CANCELLED':
                    replaced.pop(uid, None)
                    continue
                if master['RDATE']:
                    raise Unsupported()
                start = moment(*master['DTSTART'], floating)
                timed = isinstance(start, datetime)
                span = span_of(master, start, floating)
                title = plain(master.get('SUMMARY', ({}, ''))[1], MAX_TITLE) or 'Sin título'
                excluded = set()
                for params, value in master['EXDATE']:
                    for item in value.split(','):
                        moment_value = moment(params, item, start.tzinfo if timed else floating)
                        excluded.add(key_of(moment_value, timed))
                        if timed and not isinstance(moment_value, datetime):
                            excluded.add(moment_value)
                mine = replaced.pop(uid, {}) if isinstance(uid, str) and 'RRULE' in master else {}
                for value in occurrences(master, floating, window[1]):
                    key = key_of(value, timed)
                    if key in excluded or (timed and value.date() in excluded):
                        continue
                    if key in mine:
                        continue
                    item = shown(value, span, title, window)
                    if item:
                        events.append(item)
                for override in mine.values():
                    events.extend(override_events(override, floating, window))
            except Unsupported:
                skipped += 1
    # Changes to one occurrence of a series that is not in this file stand on their own.
    for group in replaced.values():
        for override in group.values():
            try:
                events.extend(override_events(override, floating, window))
            except Unsupported:
                skipped += 1
    events.sort(key=lambda e: (e['start'], e['end'], e['title']))
    truncated = len(events) > MAX_EVENTS
    return {
        'name': calendar['name'] or 'Calendario',
        'from': window[0].isoformat(),
        'to': window[1].isoformat(),
        'events': events[:MAX_EVENTS],
        'skipped': skipped,
        'truncated': truncated,
    }


def override_events(event, floating, window):
    if event.get('STATUS', ({}, ''))[1].strip().upper() == 'CANCELLED':
        return []
    start = moment(*event['DTSTART'], floating)
    item = shown(
        start,
        span_of(event, start, floating),
        plain(event.get('SUMMARY', ({}, ''))[1], MAX_TITLE) or 'Sin título',
        window,
    )
    return [item] if item else []


def parse(raw, today):
    """A whole answer: UTF-8 text of one calendar, or Rejected."""
    try:
        text = bytes(raw).decode('utf-8')
    except UnicodeDecodeError:
        raise Rejected('bad_calendar') from None
    if text.startswith('\ufeff'):
        text = text[1:]
    expect('\0' not in text)
    return calendar_events(text, today)


# ----------------------------------------------------------------------------- the files


def instant():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def matches(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def identity(address):
    return hashlib.sha256(address.encode()).hexdigest()[:16]


def private_file(path, limit):
    """Bytes of a regular file of this user, mode 0600, one link, within a size limit."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
            or info.st_size > limit
        ):
            raise ValueError('custody')
        return stream.read(limit + 1)


def saved(folder):
    """The saved addresses, each checked again. No file means no calendar."""
    try:
        raw = private_file(folder / ADDRESSES, MAX_ADDRESSES_FILE)
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        raise Rejected('addresses_unreadable') from None
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        raise Rejected('addresses_unreadable') from None
    if (
        type(value) is not dict
        or set(value) != {'schema', 'addresses'}
        or value['schema'] != ADDRESSES_SCHEMA
        or type(value['addresses']) is not list
        or len(value['addresses']) > MAX_CALENDARS
    ):
        raise Rejected('addresses_unreadable')
    out, seen = [], set()
    for item in value['addresses']:
        if (
            type(item) is not dict
            or set(item) != {'id', 'address', 'addedAt'}
            or not matches(ADDRESS.pattern, item['address'])
            or item['id'] != identity(item['address'])
            or item['id'] in seen
            or not matches(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', item['addedAt'])
        ):
            raise Rejected('addresses_unreadable')
        seen.add(item['id'])
        out.append({'id': item['id'], 'path': ADDRESS.fullmatch(item['address'])[1]})
    return out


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


def valid_state(value):
    if (
        type(value) is not dict
        or set(value) != {'schema', 'calendars', 'attempts'}
        or value['schema'] != SCHEMA
    ):
        return False
    if any(
        type(value[key]) is not dict
        or len(value[key]) > MAX_CALENDARS
        or not all(matches(r'[0-9a-f]{16}', k) for k in value[key])
        for key in ('calendars', 'attempts')
    ):
        return False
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
            return False
    return all(
        type(a) is dict
        and set(a) == {'at', 'result'}
        and matches(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', a['at'])
        and matches(r'[a-z_]{2,32}', a['result'])
        for a in value['attempts'].values()
    )


def encoded(value):
    return (
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False
        ).encode()
        + b'\n'
    )


def load(folder):
    """The stored events, or an empty state when there is none to trust."""
    empty = {'schema': SCHEMA, 'calendars': {}, 'attempts': {}}
    try:
        value = json.loads(private_file(folder / FILE, MAX_FILE))
    except (OSError, ValueError, RecursionError):
        return empty
    return value if valid_state(value) else empty


def store(folder, state):
    """Replace the file at once, or leave the one that was there."""
    partial, raw = folder / PARTIAL, encoded(state)
    if len(raw) > MAX_FILE or not valid_state(state):
        raise ValueError('state')
    # Only one run at a time (the starter holds the lock), so a leftover is from a stopped run.
    try:
        partial.unlink()
    except FileNotFoundError:
        pass
    fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(partial, folder / FILE)
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def refresh(folder, get=download, today=None):
    addresses, previous, results = saved(folder), load(folder), {}

    def one(entry):
        try:
            raw = get(HOST, entry['path'], time.monotonic() + SOURCE_SECONDS)
            results[entry['id']] = parse(raw, today or datetime.now(ZONE).date())
        except Rejected as error:
            results[entry['id']] = str(error)
        except Exception:
            results[entry['id']] = 'internal'

    # One thread per calendar: name lookup has no timeout of its own, so the wait has one.
    threads = [threading.Thread(target=one, args=(entry,), daemon=True) for entry in addresses]
    for thread in threads:
        thread.start()
    until = time.monotonic() + SOURCE_SECONDS + 5
    for thread in threads:
        thread.join(max(0, until - time.monotonic()))
    at = instant()
    # Only the calendars still saved stay: removing an address removes its events.
    state = {'schema': SCHEMA, 'calendars': {}, 'attempts': {}}
    for entry in addresses:
        key, result = entry['id'], results.get(entry['id'], 'timeout')
        if type(result) is dict:
            state['calendars'][key] = {**result, 'fetchedAt': at}
        elif key in previous['calendars']:
            state['calendars'][key] = previous['calendars'][key]
        state['attempts'][key] = {'at': at, 'result': 'ok' if type(result) is dict else result}
    store(folder, state)
    return state


def confined(witness):
    """True only inside the sandbox: a readable file of this user must be out of reach."""
    for action in (
        lambda: os.close(os.open(witness, os.O_RDONLY | os.O_NOFOLLOW)),
        lambda: os.listdir(witness.parent),
    ):
        try:
            action()
        except PermissionError:
            continue
        except OSError:
            return False
        return False
    return True


def main(argv):
    if len(argv) != 2:
        return {'status': 'error', 'code': 'invocation'}
    folder, witness = map(Path, argv)
    # Without the sandbox it stops here, before any connection.
    if not confined(witness):
        return {'status': 'error', 'code': 'sandbox_required'}
    try:
        state = refresh(folder)
    except Rejected as error:
        return {'status': 'error', 'code': str(error)}
    except (OSError, ValueError):
        return {'status': 'error', 'code': 'write_failed'}
    return {
        'status': 'done',
        'attempts': {key: value['result'] for key, value in state['attempts'].items()},
    }


if __name__ == '__main__':
    os.umask(0o077)
    watchdog = threading.Timer(PROCESS_SECONDS, os._exit, (3,))
    watchdog.daemon = True
    watchdog.start()
    outcome = main(sys.argv[1:])
    sys.stdout.write(json.dumps(outcome, sort_keys=True) + '\n')
    sys.stdout.flush()
    os._exit(0 if outcome['status'] == 'done' else 2)
