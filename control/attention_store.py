"""Canonical local presentation preferences; never a task/payment store.

References carry a source version, never source content or authority. Only the
trusted controller resolves authorized source records before dispatch. Expiry
and source drift affect projection; reading never mutates a preference.
"""

from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4
import base64
import fcntl
import hashlib
import json
import os
import re
import sqlite3
import stat

SCHEMA = 'grove-local-attention-preferences/v1'
SOURCE = 'local-attention'
DATABASE = 'attention-preferences.sqlite'
APPLICATION_ID = 1229010004
MAX_PREFERENCES = 20000
MAX_RECEIPTS = 100000
MAX_BACKUP = 67108864
MAX_BACKUPS = 30
MAX_REFS = 200
MAX_PAGE = 100
SOURCE_TYPES = ('task', 'obligation')
KINDS = ('actionable',)
DDL = (
    (
        'table',
        'metadata',
        'metadata',
        'CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL) STRICT',
    ),
    (
        'table',
        'preferences',
        'preferences',
        "CREATE TABLE preferences(id TEXT PRIMARY KEY,source_type TEXT NOT NULL CHECK(source_type IN ('task','obligation')),source_id TEXT NOT NULL,kind TEXT NOT NULL CHECK(kind='actionable'),source_version INTEGER NOT NULL CHECK(source_version BETWEEN 1 AND 1000000),snoozed_until TEXT,version INTEGER NOT NULL CHECK(version BETWEEN 1 AND 1000000),created_at TEXT NOT NULL,updated_at TEXT NOT NULL,UNIQUE(source_type,source_id,kind)) STRICT",
    ),
    (
        'table',
        'receipts',
        'receipts',
        'CREATE TABLE receipts(request_id TEXT PRIMARY KEY,payload_hash TEXT NOT NULL,response TEXT NOT NULL CHECK(json_valid(response)),preference_id TEXT NOT NULL REFERENCES preferences(id)) STRICT',
    ),
    (
        'index',
        'preferences_order',
        'preferences',
        'CREATE INDEX preferences_order ON preferences(updated_at,id)',
    ),
)


class StoreError(Exception):
    def __init__(self, code, status=400):
        self.code, self.status = code, status
        super().__init__(code)


def encoded(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False
    ).encode('utf-8')


def fingerprint(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def canonical_json(value):
    try:
        result = json.loads(value)
        if encoded(result).decode() != value:
            raise ValueError()
        return result
    except (ValueError, UnicodeError, TypeError):
        raise StoreError('invalid_stored_json', 503)


def instant():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def require_uuid(value):
    try:
        if not isinstance(value, str) or str(UUID(value)) != value or UUID(value).version != 4:
            raise ValueError()
    except (ValueError, AttributeError, TypeError):
        raise StoreError('invalid_id')
    return value


def civil(value, nullable=False):
    if value is None and nullable:
        return None
    try:
        if (
            not isinstance(value, str)
            or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value)
            or not 1900 <= date.fromisoformat(value).year <= 2200
        ):
            raise ValueError()
    except (ValueError, TypeError):
        raise StoreError('invalid_date')
    return value


def timestamp(value):
    try:
        if not isinstance(value, str) or not re.fullmatch(
            r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z', value
        ):
            raise ValueError()
        datetime.fromisoformat(value[:-1] + '+00:00')
    except (ValueError, TypeError):
        raise StoreError('invalid_stored_timestamp', 503)
    return value


def version(value, zero=False):
    if type(value) is not int or not (0 if zero else 1) <= value <= 1000000:
        raise StoreError('invalid_version')
    return value


def reference(value, with_version=True):
    if not isinstance(value, dict) or set(value) != (
        {'sourceType', 'sourceId', 'sourceVersion'} if with_version else {'sourceType', 'sourceId'}
    ):
        raise StoreError('invalid_reference')
    if value['sourceType'] not in SOURCE_TYPES:
        raise StoreError('invalid_source_type')
    require_uuid(value['sourceId'])
    if with_version:
        version(value['sourceVersion'])
    return value


def secure_path(path, directory=False, absent=False):
    p = Path(path)
    if not p.is_absolute() or '..' in p.parts or str(p) != str(p.absolute()):
        raise StoreError('unsafe_path', 503)
    for q in (p, *p.parents):
        try:
            i = q.lstat()
        except FileNotFoundError:
            if q == p and absent:
                continue
            raise StoreError('missing_parent', 503)
        if stat.S_ISLNK(i.st_mode):
            raise StoreError('unsafe_path', 503)
    if absent:
        if os.path.lexists(p):
            raise StoreError('destination_exists', 409)
        return p
    i = p.lstat()
    if (
        not (stat.S_ISDIR if directory else stat.S_ISREG)(i.st_mode)
        or i.st_uid != os.getuid()
        or stat.S_IMODE(i.st_mode) != (0o700 if directory else 0o600)
        or (not directory and i.st_nlink != 1)
    ):
        raise StoreError('unsafe_permissions', 503)
    return p


def sync_dir(path):
    fd = os.open(str(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def exclusive_file(path, raw=b''):
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())


@contextmanager
def locked(root, readonly=False):
    root = secure_path(root, directory=True)
    path = root / '.attention-local.lock'
    fd = os.open(str(path), (os.O_RDONLY if readonly else os.O_RDWR) | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
            or info.st_ino != path.lstat().st_ino
        ):
            raise StoreError('unsafe_lock', 503)
        fcntl.flock(fd, fcntl.LOCK_SH if readonly else fcntl.LOCK_EX)
        yield root
    finally:
        os.close(fd)


def validate_schema(db, binding):
    actual = [
        tuple(r)
        for r in db.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    if (
        actual != sorted(DDL, key=lambda r: r[1])
        or db.execute('PRAGMA user_version').fetchone()[0] != 1
        or db.execute('PRAGMA application_id').fetchone()[0] != APPLICATION_ID
    ):
        raise StoreError('schema_mismatch', 503)
    meta = dict(db.execute('SELECT key,value FROM metadata'))
    if (
        set(meta) != {'schema', 'source', 'revision', 'binding'}
        or meta['schema'] != SCHEMA
        or meta['source'] != SOURCE
        or not re.fullmatch(r'0|[1-9]\d{0,8}', meta['revision'])
    ):
        raise StoreError('schema_mismatch', 503)

    check_binding(db, binding)


@contextmanager
def connect(root, readonly=True, *, binding):
    path = secure_path(Path(root) / DATABASE)
    before = path.stat()
    if before.st_size > MAX_BACKUP:
        raise StoreError('store_capacity', 503)
    db = sqlite3.connect(
        path.as_uri() + ('?mode=ro' if readonly else '?mode=rw'),
        uri=True,
        isolation_level=None,
        timeout=5,
    )
    db.row_factory = sqlite3.Row
    try:
        if (before.st_dev, before.st_ino) != (path.stat().st_dev, path.stat().st_ino):
            raise StoreError('replaced_store', 503)
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        if readonly:
            db.execute('PRAGMA query_only=ON')
        else:
            if db.execute('PRAGMA journal_mode').fetchone()[0] != 'delete':
                raise StoreError('unexpected_journal_mode', 503)
            db.execute('PRAGMA synchronous=FULL')
        validate_schema(db, binding)
        if readonly:
            db.execute("BEGIN")
        db.set_authorizer(
            lambda action, p1, p2, *_: (
                sqlite3.SQLITE_DENY
                if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH)
                or (action == sqlite3.SQLITE_FUNCTION and (p2 or '').lower() == 'load_extension')
                else sqlite3.SQLITE_OK
            )
        )
        yield db
        if (before.st_dev, before.st_ino) != (path.lstat().st_dev, path.lstat().st_ino):
            raise StoreError('replaced_store', 503)
    finally:
        db.close()


def _validate_preference(record):
    fields = {
        'id',
        'kind',
        'source',
        'sourceType',
        'sourceId',
        'sourceVersion',
        'snoozedUntil',
        'version',
        'createdAt',
        'updatedAt',
    }
    if (
        not isinstance(record, dict)
        or set(record) != fields
        or record['source'] != SOURCE
        or record['kind'] != 'actionable'
    ):
        raise StoreError('invalid_stored_preference', 503)
    require_uuid(record['id'])
    reference(
        {
            'sourceType': record['sourceType'],
            'sourceId': record['sourceId'],
            'sourceVersion': record['sourceVersion'],
        }
    )
    version(record['version'])
    civil(record['snoozedUntil'], nullable=True)
    timestamp(record['createdAt'])
    timestamp(record['updatedAt'])
    if record['updatedAt'] < record['createdAt']:
        raise StoreError('invalid_stored_preference', 503)
    return record


def validate_preference(record):
    try:
        return _validate_preference(record)
    except StoreError as error:
        if error.status < 500:
            raise StoreError('invalid_stored_preference', 503) from None
        raise


def record_row(row):
    return validate_preference(
        {
            'id': row['id'],
            'kind': row['kind'],
            'source': SOURCE,
            'sourceType': row['source_type'],
            'sourceId': row['source_id'],
            'sourceVersion': row['source_version'],
            'snoozedUntil': row['snoozed_until'],
            'version': row['version'],
            'createdAt': row['created_at'],
            'updatedAt': row['updated_at'],
        }
    )


def effect(record, today, current_source_version):
    """Pure display rule, no authority assertion and no expiry mutation."""
    civil(today)
    version(current_source_version)
    if record is None:
        return {'snoozed': False, 'reason': 'none'}
    validate_preference(record)
    if record['sourceVersion'] != current_source_version:
        return {'snoozed': False, 'reason': 'source_changed'}
    if record['snoozedUntil'] is None:
        return {'snoozed': False, 'reason': 'cleared'}
    if record['snoozedUntil'] <= today:
        return {'snoozed': False, 'reason': 'expired'}
    return {'snoozed': True, 'reason': 'snoozed'}


def initialize(root, *, binding):
    binding = validate_binding(binding)
    root = Path(root)
    secure_path(root.parent, directory=True)
    secure_path(root, absent=True)
    root.mkdir(mode=0o700)
    (root / 'backups').mkdir(mode=0o700)
    path = root / DATABASE
    exclusive_file(path)
    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.execute('PRAGMA journal_mode=DELETE')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN EXCLUSIVE')
        for _, _, _, sql in DDL:
            db.execute(sql)
        db.executemany(
            'INSERT INTO metadata VALUES(?,?)',
            [
                ('schema', SCHEMA),
                ('source', SOURCE),
                ('revision', '0'),
                ('binding', encoded(binding).decode()),
            ],
        )
        db.execute('PRAGMA application_id=' + str(APPLICATION_ID))
        db.execute('PRAGMA user_version=1')
        validate_schema(db, binding)
        db.commit()
    finally:
        if db.in_transaction:
            db.rollback()
        db.close()
    exclusive_file(root / '.attention-local.lock')
    sync_dir(root)  # The controller, never the leaf, synchronizes root.parent.
    return {'status': 201, 'initialized': True, 'schema': SCHEMA, 'source': SOURCE}


def validate_action(action):
    required = {
        'type',
        'sourceType',
        'sourceId',
        'expectedSourceVersion',
        'expectedVersion',
        'until',
        'idempotency_key',
    }
    if (
        not isinstance(action, dict)
        or set(action) != required
        or action['type'] not in ('snooze_item', 'clear_snooze')
    ):
        raise StoreError('invalid_action')
    reference(
        {
            'sourceType': action['sourceType'],
            'sourceId': action['sourceId'],
            'sourceVersion': action['expectedSourceVersion'],
        }
    )
    version(action['expectedVersion'], zero=True)
    require_uuid(action['idempotency_key'])
    if action['type'] == 'snooze_item':
        civil(action['until'])
    elif action['until'] is not None:
        raise StoreError('invalid_clear')
    return action


def validate_response(response, request_id, preference_id):
    expected_response = {'status', 'outcome', 'preference', 'receipt'}
    expected_receipt = {
        'id',
        'preferenceId',
        'kind',
        'sourceType',
        'sourceId',
        'sourceVersion',
        'operation',
        'version',
        'savedAt',
    }
    if (
        not isinstance(response, dict)
        or set(response) != expected_response
        or response['outcome'] != 'ok'
    ):
        raise StoreError('invalid_stored_receipt', 503)
    snap = validate_preference(response['preference'])
    receipt = response['receipt']
    if (
        not isinstance(receipt, dict)
        or set(receipt) != expected_receipt
        or receipt
        != {
            'id': request_id,
            'preferenceId': snap['id'],
            'kind': 'actionable',
            'sourceType': snap['sourceType'],
            'sourceId': snap['sourceId'],
            'sourceVersion': snap['sourceVersion'],
            'operation': receipt.get('operation'),
            'version': snap['version'],
            'savedAt': snap['updatedAt'],
        }
    ):
        raise StoreError('invalid_stored_receipt', 503)
    if (
        snap['id'] != preference_id
        or receipt['operation'] not in ('snooze_item', 'clear_snooze')
        or (receipt['operation'] == 'clear_snooze') != (snap['snoozedUntil'] is None)
        or type(response['status']) is not int
        or response['status'] != (201 if snap['version'] == 1 else 200)
    ):
        raise StoreError('invalid_stored_receipt', 503)
    return snap, receipt


def lookup_replay(db, action):
    if not isinstance(action, dict):
        raise StoreError('invalid_action')
    identity = require_uuid(action.get('idempotency_key'))
    body_hash = fingerprint(action)
    row = db.execute('SELECT * FROM receipts WHERE request_id=?', (identity,)).fetchone()
    if row is None:
        return None
    if row['payload_hash'] != body_hash:
        raise StoreError('request_conflict', 409)
    response = canonical_json(row['response'])
    snap, receipt = validate_response(response, identity, row['preference_id'])
    validate_action(action)
    if (
        any(
            snap[key] != action[other]
            for key, other in [
                ('sourceType', 'sourceType'),
                ('sourceId', 'sourceId'),
                ('sourceVersion', 'expectedSourceVersion'),
                ('snoozedUntil', 'until'),
            ]
        )
        or snap['version'] != action['expectedVersion'] + 1
        or receipt['operation'] != action['type']
    ):
        raise StoreError('invalid_stored_receipt', 503)
    currentrow = db.execute(
        'SELECT * FROM preferences WHERE id=?', (row['preference_id'],)
    ).fetchone()
    if currentrow is None:
        raise StoreError('invalid_stored_receipt', 503)
    current = record_row(currentrow)
    if (
        any(snap[key] != current[key] for key in ('kind', 'sourceType', 'sourceId', 'createdAt'))
        or snap['version'] > current['version']
        or snap['sourceVersion'] > current['sourceVersion']
        or snap['updatedAt'] > current['updatedAt']
    ):
        raise StoreError('invalid_stored_receipt', 503)
    return {**response, 'status': 200, 'outcome': 'duplicate'}


def mutate(db, action):
    if not isinstance(action, dict):
        raise StoreError('invalid_action')
    require_uuid(action.get('idempotency_key'))
    body_hash = fingerprint(action)
    db.execute('BEGIN IMMEDIATE')
    try:
        duplicate = lookup_replay(db, action)
        if duplicate is not None:
            return duplicate
        validate_action(action)
        row = db.execute(
            "SELECT * FROM preferences WHERE source_type=? AND source_id=? AND kind='actionable'",
            (action['sourceType'], action['sourceId']),
        ).fetchone()
        old = record_row(row) if row else None
        if action['expectedVersion'] != (old['version'] if old else 0):
            raise StoreError('version_conflict', 409)
        if old and action['expectedSourceVersion'] < old['sourceVersion']:
            raise StoreError('source_version_regression', 409)
        if old and old['version'] >= 1000000:
            raise StoreError('version_capacity', 409)
        if (
            old is None
            and db.execute('SELECT count(*) FROM preferences').fetchone()[0] >= MAX_PREFERENCES
        ):
            raise StoreError('preference_capacity', 409)
        if db.execute('SELECT count(*) FROM receipts').fetchone()[0] >= MAX_RECEIPTS:
            raise StoreError('receipt_capacity', 409)
        now = instant()
        if old and now < old['updatedAt']:
            raise StoreError('clock_moved_backwards', 503)
        record = {
            'id': old['id'] if old else str(uuid4()),
            'kind': 'actionable',
            'source': SOURCE,
            'sourceType': action['sourceType'],
            'sourceId': action['sourceId'],
            'sourceVersion': action['expectedSourceVersion'],
            'snoozedUntil': action['until'],
            'version': old['version'] + 1 if old else 1,
            'createdAt': old['createdAt'] if old else now,
            'updatedAt': now,
        }
        validate_preference(record)
        values = (
            record['sourceType'],
            record['sourceId'],
            record['kind'],
            record['sourceVersion'],
            record['snoozedUntil'],
            record['version'],
            record['createdAt'],
            record['updatedAt'],
        )
        if old:
            db.execute(
                'UPDATE preferences SET source_type=?,source_id=?,kind=?,source_version=?,snoozed_until=?,version=?,created_at=?,updated_at=? WHERE id=?',
                (*values, record['id']),
            )
        else:
            db.execute('INSERT INTO preferences VALUES(?,?,?,?,?,?,?,?,?)', (record['id'], *values))
        receipt = {
            'id': action['idempotency_key'],
            'preferenceId': record['id'],
            'kind': 'actionable',
            'sourceType': record['sourceType'],
            'sourceId': record['sourceId'],
            'sourceVersion': record['sourceVersion'],
            'operation': action['type'],
            'version': record['version'],
            'savedAt': now,
        }
        response = {
            'status': 200 if old else 201,
            'outcome': 'ok',
            'preference': record,
            'receipt': receipt,
        }
        db.execute(
            'INSERT INTO receipts VALUES(?,?,?,?)',
            (action['idempotency_key'], body_hash, encoded(response).decode(), record['id']),
        )
        revision = int(db.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0])
        if revision >= 999999999:
            raise StoreError('revision_capacity', 409)
        db.execute("UPDATE metadata SET value=? WHERE key='revision'", (str(revision + 1),))
        if (
            db.execute('PRAGMA page_count').fetchone()[0]
            * db.execute('PRAGMA page_size').fetchone()[0]
            > MAX_BACKUP
        ):
            raise StoreError('storage_capacity', 409)
        db.commit()
        return response
    finally:
        if db.in_transaction:
            db.rollback()


def cursor_encode(value):
    return (
        base64.urlsafe_b64encode(
            encoded({'value': value, 'hash': fingerprint(['attention-page-v1', value])})
        )
        .decode()
        .rstrip('=')
    )


def page(db, action):
    if not isinstance(action, dict) or not set(action) <= {'limit', 'cursor'}:
        raise StoreError('invalid_request')
    limit = action.get('limit', 100)
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE:
        raise StoreError('invalid_limit')
    revision = int(db.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0])
    total = db.execute('SELECT count(*) FROM preferences').fetchone()[0]
    offset = 0
    if action.get('cursor') is not None:
        token = action['cursor']
        try:
            if (
                not isinstance(token, str)
                or len(token) > 1024
                or not re.fullmatch('[A-Za-z0-9_-]+', token)
            ):
                raise ValueError()
            body = json.loads(base64.urlsafe_b64decode(token + '=' * (-len(token) % 4)))['value']
            if (
                set(body) != {'revision', 'limit', 'offset'}
                or cursor_encode(body) != token
                or body['limit'] != limit
                or type(body['offset']) is not int
                or not 0 < body['offset'] < total
                or body['offset'] % limit
            ):
                raise ValueError()
            if body['revision'] != revision:
                raise StoreError('stale_cursor', 409)
            offset = body['offset']
        except StoreError:
            raise
        except (ValueError, TypeError, KeyError, UnicodeError):
            raise StoreError('invalid_cursor')
    preferences = [
        record_row(row)
        for row in db.execute(
            'SELECT * FROM preferences ORDER BY updated_at DESC,id ASC LIMIT ? OFFSET ?',
            (limit, offset),
        )
    ]
    next_cursor = (
        cursor_encode({'revision': revision, 'limit': limit, 'offset': offset + limit})
        if offset + limit < total
        else None
    )
    return {
        'schema': SCHEMA,
        'source': SOURCE,
        'preferences': preferences,
        'total': total,
        'limit': limit,
        'revision': revision,
        'nextCursor': next_cursor,
    }


def read_refs(db, action):
    if (
        not isinstance(action, dict)
        or set(action) != {'refs'}
        or not isinstance(action['refs'], list)
        or len(action['refs']) > MAX_REFS
    ):
        raise StoreError('invalid_references')
    seen = set()
    entries = []
    for ref in action['refs']:
        reference(ref)
        key = (ref['sourceType'], ref['sourceId'])
        if key in seen:
            raise StoreError('duplicate_reference')
        seen.add(key)
        row = db.execute(
            "SELECT * FROM preferences WHERE source_type=? AND source_id=? AND kind='actionable'",
            key,
        ).fetchone()
        entries.append({**ref, 'preference': record_row(row) if row else None})
    return {
        'schema': SCHEMA,
        'source': SOURCE,
        'entries': entries,
        'requested': len(entries),
        'matched': sum(e['preference'] is not None for e in entries),
        'revision': int(
            db.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0]
        ),
    }


def full_state(db):
    prefs = [record_row(row) for row in db.execute('SELECT * FROM preferences ORDER BY id')]
    receipts = [dict(row) for row in db.execute('SELECT * FROM receipts ORDER BY request_id')]
    meta = business_metadata(db)
    if (
        len(prefs) > MAX_PREFERENCES
        or len(receipts) > MAX_RECEIPTS
        or int(meta['revision']) != len(receipts)
    ):
        raise StoreError('invalid_stored_capacity_or_revision', 503)
    by_id = {record['id']: record for record in prefs}
    history = {identity: [] for identity in by_id}
    for row in receipts:
        require_uuid(row['request_id'])
        if (
            not re.fullmatch('[a-f0-9]{64}', row['payload_hash'])
            or row['preference_id'] not in by_id
        ):
            raise StoreError('invalid_stored_receipt', 503)
        response = canonical_json(row['response'])
        snap, receipt = validate_response(response, row['request_id'], row['preference_id'])
        current = by_id[row['preference_id']]
        if (
            snap['id'] != row['preference_id']
            or any(
                snap[key] != current[key] for key in ('kind', 'sourceType', 'sourceId', 'createdAt')
            )
            or snap['version'] > current['version']
            or snap['sourceVersion'] > current['sourceVersion']
            or snap['updatedAt'] > current['updatedAt']
        ):
            raise StoreError('invalid_stored_receipt', 503)
        history[snap['id']].append(snap)
    for record in prefs:
        snapshots = sorted(history[record['id']], key=lambda r: r['version'])
        if (
            [p['version'] for p in snapshots] != list(range(1, record['version'] + 1))
            or snapshots[-1] != record
            or any(
                a['sourceVersion'] > b['sourceVersion'] or a['updatedAt'] > b['updatedAt']
                for a, b in zip(snapshots, snapshots[1:])
            )
        ):
            raise StoreError('invalid_stored_history', 503)
    if db.execute('PRAGMA foreign_key_check').fetchall():
        raise StoreError('invalid_stored_reference', 503)
    return {
        'schema': SCHEMA,
        'source': SOURCE,
        'metadata': meta,
        'preferences': prefs,
        'receipts': receipts,
    }


def backup(root, db):
    backups = secure_path(root / 'backups', directory=True)
    if len(list(backups.iterdir())) >= MAX_BACKUPS * 2:
        raise StoreError('backup_capacity', 409)
    before = full_state(db)
    archive = backups / ('attention-local-' + uuid4().hex + '.sqlite')
    exclusive_file(archive)
    with sqlite3.connect(archive) as destination:
        db.backup(destination)
    raw = archive.read_bytes()
    if not 0 < len(raw) <= MAX_BACKUP:
        raise StoreError('backup_capacity', 503)
    with archive.open('rb') as f:
        os.fsync(f.fileno())
    receipt = {
        'schema': SCHEMA,
        'source': SOURCE,
        'archive': archive.name,
        'bytes': len(raw),
        'sha256': hashlib.sha256(raw).hexdigest(),
        'state_sha256': fingerprint(before),
        'createdAt': instant(),
        'binding': json.loads(
            db.execute("SELECT value FROM metadata WHERE key='binding'").fetchone()[0]
        ),
    }
    exclusive_file(archive.with_suffix('.json'), encoded(receipt))
    sync_dir(backups)
    return receipt


def dispatch(root, operation, params=None, *, binding):
    binding = validate_binding(binding)
    action = params
    if operation not in ('init', 'read', 'get', 'write', 'replay', 'snapshot', 'backup'):
        raise StoreError('unknown_operation')
    try:
        if len(encoded(action)) > 32768:
            raise StoreError('request_limit')
    except (UnicodeError, TypeError, ValueError):
        raise StoreError('invalid_request')
    if operation in ('init', 'snapshot', 'backup') and action is not None:
        raise StoreError('invalid_request')
    if operation == 'init':
        return initialize(Path(root), binding=binding)
    with (
        locked(Path(root), readonly=operation not in ('write', 'backup')) as root,
        connect(root, readonly=operation != 'write', binding=binding) as db,
    ):
        if operation == 'read':
            return (
                read_refs(db, action)
                if isinstance(action, dict) and 'refs' in action
                else page(db, {} if action is None else action)
            )
        if operation == 'get':
            reference(action, with_version=False)
            row = db.execute(
                "SELECT * FROM preferences WHERE source_type=? AND source_id=? AND kind='actionable'",
                (action['sourceType'], action['sourceId']),
            ).fetchone()
            if row is None:
                raise StoreError('preference_not_found', 404)
            return {'status': 200, 'preference': record_row(row)}
        if operation == 'replay':
            value = lookup_replay(db, action)
            if value is None:
                raise StoreError('receipt_not_found', 404)
            return value
        if operation == 'snapshot':
            return full_state(db)
        if operation == 'backup':
            return backup(root, db)
        return mutate(db, action)


def validate_binding(binding):
    required = {"datasetID", "realm", "ownerUid", "createdAt", "storeInstanceID"}
    if not isinstance(binding, dict) or set(binding) != required:
        raise StoreError("invalid_binding", 503)
    require_uuid(binding["datasetID"])
    require_uuid(binding["storeInstanceID"])
    if (
        binding["realm"] not in ("owner", "examples")
        or type(binding["ownerUid"]) is not int
        or binding["ownerUid"] != os.getuid()
    ):
        raise StoreError("invalid_binding", 503)
    timestamp(binding["createdAt"])
    return dict(binding)


def check_binding(db, binding):
    wanted = encoded(validate_binding(binding)).decode()
    row = db.execute("SELECT value FROM metadata WHERE key='binding'").fetchone()
    if row is None or row[0] != wanted:
        raise StoreError("binding_mismatch", 503)


def business_metadata(db):
    return {
        key: value
        for key, value in db.execute("SELECT key,value FROM metadata")
        if key != "binding"
    }


LOCK_NAME = '.attention-local.lock'
ARCHIVE_PATTERN = 'attention-local-[a-f0-9]{32}\\.sqlite'


def restore_to(root, receipt, target, *, source_binding, target_binding):
    """Restore only a sealed archive and receipt; never open its live source.

    The offline controller supplies the exact artifact paths and a fresh target.
    Source ancestry is metadata-only. No source DB, lock or session is opened.
    """
    source_binding = validate_binding(source_binding)
    target_binding = validate_binding(target_binding)
    if (
        target_binding["realm"] != source_binding["realm"]
        or target_binding["ownerUid"] != source_binding["ownerUid"]
        or target_binding["datasetID"] == source_binding["datasetID"]
        or target_binding["storeInstanceID"] == source_binding["storeInstanceID"]
    ):
        raise StoreError("invalid_restore_identity", 409)
    required = {
        "schema",
        "source",
        "archive",
        "bytes",
        "sha256",
        "state_sha256",
        "createdAt",
        "binding",
    }
    if (
        not isinstance(receipt, dict)
        or set(receipt) != required
        or receipt["schema"] != SCHEMA
        or receipt["source"] != SOURCE
        or receipt["binding"] != source_binding
        or not isinstance(receipt["archive"], str)
        or not re.fullmatch(ARCHIVE_PATTERN, receipt["archive"])
        or type(receipt["bytes"]) is not int
        or not 0 < receipt["bytes"] <= MAX_BACKUP
        or not all(
            isinstance(receipt[key], str) and re.fullmatch(r"[0-9a-f]{64}", receipt[key])
            for key in ("sha256", "state_sha256")
        )
    ):
        raise StoreError("invalid_backup_receipt")
    timestamp(receipt["createdAt"])
    root = secure_path(root, directory=True)
    archive = secure_path(secure_path(root / "backups", directory=True) / receipt["archive"])
    manifest = secure_path(archive.with_suffix(".json"))

    def signature(info):
        return (
            info.st_dev,
            info.st_ino,
            info.st_mode,
            info.st_uid,
            info.st_nlink,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )

    def read_sealed(path, cap, *, keep=True):
        # Both initial reads and the post-SQLite check use O_NOFOLLOW, private
        # single-link custody and identical before/open/after/path signatures.
        secure_path(path)
        before = path.lstat()
        if before.st_size > cap:
            raise StoreError("backup_artifact_bound", 409)
        descriptor = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW)
        digest = hashlib.sha256()
        parts = []
        size = 0
        try:
            opened = os.fstat(descriptor)
            while True:
                block = os.read(descriptor, min(65536, cap + 1 - size))
                if not block:
                    break
                size += len(block)
                if size > cap:
                    raise StoreError("backup_artifact_bound", 409)
                digest.update(block)
                if keep:
                    parts.append(block)
            ended = os.fstat(descriptor)
        finally:
            os.close(descriptor)
        if (
            size != before.st_size
            or signature(before) != signature(opened)
            or signature(opened) != signature(ended)
            or signature(ended) != signature(path.lstat())
        ):
            raise StoreError("backup_artifact_changed", 409)
        return (b"".join(parts) if keep else None), digest.hexdigest(), signature(before)

    manifest_raw, manifest_hash, manifest_signature = read_sealed(manifest, 4096)
    if manifest_raw != encoded(receipt):
        raise StoreError("backup_manifest_mismatch", 409)
    raw, archive_hash, archive_signature = read_sealed(archive, MAX_BACKUP)
    if len(raw) != receipt["bytes"] or archive_hash != receipt["sha256"]:
        raise StoreError("backup_checksum_mismatch", 409)
    # Immutable mode reads only the exact archive; no live-source journal,
    # WAL, shared-memory file or lock is probed, created or acquired.
    with sqlite3.connect(archive.as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        validate_schema(db, source_binding)
        if (
            db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or db.execute("PRAGMA foreign_key_check").fetchall()
            or fingerprint(full_state(db)) != receipt["state_sha256"]
        ):
            raise StoreError("backup_semantics_mismatch", 409)
    _, checked_archive_hash, checked_archive_signature = read_sealed(
        archive, MAX_BACKUP, keep=False
    )
    _, checked_manifest_hash, checked_manifest_signature = read_sealed(manifest, 4096, keep=False)
    if (checked_archive_hash, checked_archive_signature) != (archive_hash, archive_signature) or (
        checked_manifest_hash,
        checked_manifest_signature,
    ) != (manifest_hash, manifest_signature):
        raise StoreError("backup_artifact_changed", 409)
    target = Path(target)
    secure_path(target.parent, directory=True)
    secure_path(target, absent=True)
    target.mkdir(mode=0o700)
    exclusive_file(target / DATABASE, raw)
    exclusive_file(target / LOCK_NAME)
    (target / "backups").mkdir(mode=0o700)
    with locked(target), connect(target, binding=source_binding, readonly=False) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "UPDATE metadata SET value=? WHERE key='binding'", (encoded(target_binding).decode(),)
        )
        db.commit()
    sync_dir(target)  # The trusted controller alone synchronizes target.parent.
    with (
        locked(target, readonly=True),
        connect(target, readonly=True, binding=target_binding) as restored,
    ):
        if fingerprint(full_state(restored)) != receipt["state_sha256"]:
            raise StoreError("restore_semantics_mismatch", 503)
    return {
        "status": 201,
        "restored": True,
        "schema": SCHEMA,
        "source": SOURCE,
        "state_sha256": receipt["state_sha256"],
        "binding": target_binding,
    }
