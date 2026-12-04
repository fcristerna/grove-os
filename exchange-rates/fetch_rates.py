"""Ask two official sources for the reference price of the dollar and the euro.

This is the only program of Grove OS that reaches the internet, under one documented exception. It runs alone in its own native sandbox, started by
control/exchange_rates.py. It sends two fixed GET requests with no cookies, key or
record, and keeps the last good price whenever an answer is not exactly right.

The sandbox limits ports, not host names: the two hosts are the constants below,
no argument or answer can change them, and a redirect is a failure.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
import http.client
import json
import os
import re
import ssl
import stat
import sys
import threading
import time
from pathlib import Path
import xml.etree.ElementTree as ET

SCHEMA = 'grove-exchange-rates-file/v1'
FILE, PARTIAL = 'exchange-rates.json', '.exchange-rates.new'
# Public roots of the fixed Python's own OpenSSL. macOS's file lacks the one the ECB uses.
TRUST = '/opt/homebrew/etc/ca-certificates/cert.pem'
HEADERS = {
    'User-Agent': 'exchange-rates/1.0',
    'Accept': 'application/xml, text/xml',
    'Accept-Encoding': 'identity',
    'Connection': 'close',
}
MAX_BODY, MAX_FILE = 65536, 4096
SOURCE_SECONDS, PROCESS_SECONDS = 15, 30
# Longest real pause of either source is a long weekend; past this the answer is not current.
MAX_AGE_DAYS = 10

RDF = '{http://www.w3.org/1999/02/22-rdf-syntax-ns#}'
RSS = '{http://purl.org/rss/1.0/}'
DC = '{http://purl.org/dc/elements/1.1/}'
CB = '{http://staging.bis.org/rss-cb/1.0/}'
GESMES = '{http://www.gesmes.org/xml/2002-08-01}'
ECB = '{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}'


class Rejected(Exception):
    """A closed code. It never carries text from the network."""


def xml_root(raw, encoding):
    """Parse as the one expected encoding. The text that is scanned is the text that is parsed."""
    try:
        text = bytes(raw).decode(encoding)
        if '\0' in text or re.search(r'<!\s*(?:DOCTYPE|ENTITY)', text, re.IGNORECASE):
            raise Rejected('bad_xml')
        return ET.fromstring(text)
    except (UnicodeDecodeError, ET.ParseError, ValueError):
        raise Rejected('bad_xml') from None


def expect(value):
    if not value:
        raise Rejected('bad_content')


def only(nodes):
    expect(len(nodes) == 1)
    return nodes[0]


def text_of(node):
    return (node.text or '').strip()


def banxico(raw):
    """FIX of the day it was determined. The DOF republishes it on the next business day."""
    root = xml_root(raw, 'iso-8859-1')
    expect(root.tag == RDF + 'RDF')
    item = only(root.findall(RSS + 'item'))
    rate = only(item.findall(CB + 'statistics/' + CB + 'exchangeRate'))

    def field(name):
        return text_of(only(rate.findall(CB + name)))

    expect(
        (field('baseCurrency'), field('targetCurrency'), field('rateName')) == ('USD', 'MXN', 'FIX')
    )
    value, determined = field('value'), text_of(only(item.findall(DC + 'date')))[:10]
    # The title repeats value and date: both must agree, so two dates never get mixed.
    expect(
        text_of(only(item.findall(RSS + 'title'))) == f'MX: {value} MXN = 1 USD {determined} BM FIX'
    )
    return value, determined


def ecb(raw):
    root = xml_root(raw, 'utf-8')
    expect(root.tag == GESMES + 'Envelope')
    expect(
        text_of(only(root.findall(GESMES + 'Sender/' + GESMES + 'name'))) == 'European Central Bank'
    )
    day = only(only(root.findall(ECB + 'Cube')).findall(ECB + 'Cube'))
    peso = only([node for node in day.findall(ECB + 'Cube') if node.get('currency') == 'MXN'])
    return peso.get('rate') or '', day.get('time') or ''


# Range in ten-thousandths of a peso per unit: it catches a misplaced decimal, it is not a forecast.
SOURCES = {
    'USD': {
        'source': 'banxico-fix',
        'host': 'www.banxico.org.mx',
        'path': '/rsscb/rss?BMXC_canal=fix&BMXC_idioma=es',
        'parse': banxico,
        'range': (80000, 600000),
    },
    'EUR': {
        'source': 'ecb-reference',
        'host': 'www.ecb.europa.eu',
        'path': '/stats/eurofxref/eurofxref-daily.xml',
        'parse': ecb,
        'range': (80000, 700000),
    },
}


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
            if response.status != 200:
                raise Rejected('http_status')
            expect(response.getheader('Content-Encoding', 'identity').lower() == 'identity')
            raw = bytearray()
            # The response closes its socket as soon as a declared length is complete.
            while not response.isclosed():
                channel.settimeout(left())
                part = response.read1(MAX_BODY + 1 - len(raw))
                if not part:
                    break
                raw += part
                if len(raw) > MAX_BODY:
                    raise Rejected('too_large')
            expect(response.length in (None, 0))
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


def quote(currency, raw, today, previous):
    """Check one answer. Nothing is returned unless every part is right."""
    spec = SOURCES[currency]
    value, day = spec['parse'](raw)
    expect(re.fullmatch(r'[0-9]{1,3}\.[0-9]{1,6}', value))
    per_unit = int((Decimal(value) * 10000).to_integral_value(ROUND_HALF_UP))
    if not spec['range'][0] <= per_unit <= spec['range'][1]:
        raise Rejected('out_of_range')
    try:
        dated = date.fromisoformat(day)
    except ValueError:
        raise Rejected('bad_date') from None
    if day != dated.isoformat() or dated > today:
        raise Rejected('bad_date')
    if (
        dated < today - timedelta(days=MAX_AGE_DAYS)
        or previous is not None
        and day < previous['date']
    ):
        raise Rejected('stale_date')
    return {'perUnit': per_unit, 'date': day, 'source': spec['source']}


def instant():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def matches(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def is_instant(value):
    return matches(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', value)


def encoded(value):
    return (
        json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode() + b'\n'
    )


def valid_state(value):
    if (
        type(value) is not dict
        or set(value) != {'schema', 'rates', 'attempts'}
        or value['schema'] != SCHEMA
    ):
        return False
    if any(
        type(value[key]) is not dict or not set(value[key]) <= set(SOURCES)
        for key in ('rates', 'attempts')
    ):
        return False
    for currency, rate in value['rates'].items():
        low, high = SOURCES[currency]['range']
        if (
            type(rate) is not dict
            or set(rate) != {'perUnit', 'date', 'source', 'fetchedAt'}
            or rate['source'] != SOURCES[currency]['source']
            or type(rate['perUnit']) is not int
            or not low <= rate['perUnit'] <= high
            or not is_instant(rate['fetchedAt'])
            or not matches(r'\d{4}-\d\d-\d\d', rate['date'])
        ):
            return False
    return all(
        type(a) is dict
        and set(a) == {'at', 'result'}
        and is_instant(a['at'])
        and matches(r'[a-z_]{2,32}', a['result'])
        for a in value['attempts'].values()
    )


def load(folder):
    """The stored file, or an empty state when there is none to trust."""
    empty = {'schema': SCHEMA, 'rates': {}, 'attempts': {}}
    try:
        fd = os.open(folder / FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return empty
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or info.st_size > MAX_FILE
        ):
            return empty
        raw = stream.read(MAX_FILE + 1)
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return empty
    return value if valid_state(value) else empty


def store(folder, state):
    """Replace the file at once, or leave the one that was there."""
    partial, raw = folder / PARTIAL, encoded(state)
    if len(raw) > MAX_FILE or not valid_state(state):
        raise ValueError('state')
    # Only one fetch runs at a time (the starter holds the lock), so a leftover is from a stopped run.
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


def refresh(folder, get=download):
    previous, results = load(folder), {}

    def one(currency):
        spec = SOURCES[currency]
        try:
            raw = get(spec['host'], spec['path'], time.monotonic() + SOURCE_SECONDS)
            today = datetime.now(timezone.utc).date()
            results[currency] = quote(currency, raw, today, previous['rates'].get(currency))
        except Rejected as error:
            results[currency] = str(error)
        except Exception:
            results[currency] = 'internal'

    # One thread per source: name lookup has no timeout of its own, so the wait has one.
    threads = [threading.Thread(target=one, args=(currency,), daemon=True) for currency in SOURCES]
    for thread in threads:
        thread.start()
    until = time.monotonic() + SOURCE_SECONDS + 2
    for thread in threads:
        thread.join(max(0, until - time.monotonic()))
    at = instant()
    state = {
        'schema': SCHEMA,
        'rates': dict(previous['rates']),
        'attempts': dict(previous['attempts']),
    }
    for currency in SOURCES:
        result = results.get(currency, 'timeout')
        good = type(result) is dict
        if good:
            state['rates'][currency] = {**result, 'fetchedAt': at}
        state['attempts'][currency] = {'at': at, 'result': 'ok' if good else result}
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
