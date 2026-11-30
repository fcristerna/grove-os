"""Canonical manual financial records. Never accounts, bank balances or money execution."""

from contextlib import contextmanager
import calendar
from datetime import date, datetime, timedelta, timezone
import base64, fcntl, hashlib, json, os, re, sqlite3, stat, unicodedata
from pathlib import Path
from uuid import UUID, uuid4

SCHEMA = "grove-local-finance/v1"
SOURCE = "local-finance"
DATABASE = "finance.sqlite"
APPLICATION_ID = 1229996885
MAX_OBLIGATIONS = 5000
MAX_PAYMENTS = 20000
MAX_RECEIPTS = 50000
MAX_AMOUNT = 1000000000000
MAX_BACKUP = 67108864
MAX_BACKUPS = 30
CURRENCIES = ("MXN", "USD", "EUR")
DIRECTIONS = ("payable", "receivable")
DDL = (
    "CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL) STRICT",
    "CREATE TABLE obligations(id TEXT PRIMARY KEY,title TEXT NOT NULL,direction TEXT NOT NULL CHECK(direction IN ('payable','receivable')),amount_minor INTEGER NOT NULL CHECK(amount_minor BETWEEN 1 AND 1000000000000),currency TEXT NOT NULL CHECK(currency IN ('MXN','USD','EUR')),due_date TEXT,note TEXT NOT NULL,cancelled INTEGER NOT NULL CHECK(cancelled IN (0,1)),archived INTEGER NOT NULL CHECK(archived IN (0,1)),version INTEGER NOT NULL CHECK(version BETWEEN 1 AND 1000000),created_at TEXT NOT NULL,updated_at TEXT NOT NULL,search_text TEXT NOT NULL) STRICT",
    "CREATE TABLE payments(id TEXT PRIMARY KEY,obligation_id TEXT NOT NULL REFERENCES obligations(id),amount_minor INTEGER NOT NULL CHECK(amount_minor BETWEEN 1 AND 1000000000000),currency TEXT NOT NULL CHECK(currency IN ('MXN','USD','EUR')),paid_on TEXT NOT NULL,note TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('recorded','reversed')),version INTEGER NOT NULL CHECK(version BETWEEN 1 AND 1000000),created_at TEXT NOT NULL,updated_at TEXT NOT NULL,reversal_reason TEXT,reversed_at TEXT,search_text TEXT NOT NULL) STRICT",
    "CREATE TABLE receipts(request_id TEXT PRIMARY KEY,payload_hash TEXT NOT NULL,response TEXT NOT NULL CHECK(json_valid(response)),entity_id TEXT NOT NULL,entity_type TEXT NOT NULL CHECK(entity_type IN ('obligation','payment'))) STRICT",
    "CREATE INDEX obligations_due ON obligations(archived,cancelled,due_date,id)",
    "CREATE INDEX payments_obligation ON payments(obligation_id,status,id)",
)
DDL_NAMES = (
    "metadata",
    "obligations",
    "payments",
    "receipts",
    "obligations_due",
    "payments_obligation",
)


class StoreError(Exception):
    def __init__(self, code, status=400):
        self.code, self.status = code, status
        super().__init__(code)


def encoded(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def fingerprint(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def stored_json(raw):
    """Persisted JSON is canonical, without hidden duplicate/extra fields."""
    try:
        result = json.loads(raw)
        if encoded(result).decode() != raw:
            raise ValueError()
        return result
    except (ValueError, TypeError, UnicodeError):
        raise StoreError("invalid_stored_json", 503)


def instant():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def require_uuid(value):
    try:
        if not isinstance(value, str) or str(UUID(value)) != value or UUID(value).version != 4:
            raise ValueError()
    except (ValueError, AttributeError, TypeError):
        raise StoreError("invalid_id")
    return value


def text(value, maximum, empty=False, multiline=False):
    if (
        not isinstance(value, str)
        or len(value) > maximum
        or value != value.strip()
        or (not value and not empty)
    ):
        raise StoreError("invalid_text")
    if any(
        unicodedata.category(c) in ("Cc", "Cs") and not (multiline and c == "\n") for c in value
    ) or any(c in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069" for c in value):
        raise StoreError("invalid_text")
    return value


def civil(value):
    if value is None:
        return None
    try:
        if (
            not isinstance(value, str)
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
            or not 1900 <= date.fromisoformat(value).year <= 2200
        ):
            raise ValueError()
    except ValueError:
        raise StoreError("invalid_date")
    return value


def timestamp(value):
    try:
        if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z", value
        ):
            raise ValueError()
        datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise StoreError("invalid_stored_timestamp", 503)
    return value


def normalized(value):
    return "".join(
        c for c in unicodedata.normalize("NFKD", value.casefold()) if not unicodedata.combining(c)
    )


def secure_path(path, directory=False, absent=False):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts or str(path) != str(path.absolute()):
        raise StoreError("unsafe_path", 503)
    for candidate in (path, *path.parents):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            if candidate == path and absent:
                continue
            raise StoreError("missing_parent", 503)
        if stat.S_ISLNK(info.st_mode):
            raise StoreError("unsafe_path", 503)
    if absent:
        if os.path.lexists(path):
            raise StoreError("destination_exists", 409)
        return path
    info = path.lstat()
    if (
        not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)
        or (not directory and info.st_nlink != 1)
    ):
        raise StoreError("unsafe_permissions", 503)
    return path


def sync_dir(path):
    fd = os.open(str(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def exclusive_file(path, content=b""):
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


@contextmanager
def locked(root, readonly=False):
    root = secure_path(root, directory=True)
    path = root / ".finance.lock"
    fd = os.open(str(path), (os.O_RDONLY if readonly else os.O_RDWR) | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or path.lstat().st_ino != info.st_ino
        ):
            raise StoreError("unsafe_lock", 503)
        fcntl.flock(fd, fcntl.LOCK_SH if readonly else fcntl.LOCK_EX)
        yield root
    finally:
        os.close(fd)


def validate_schema(db, binding):
    expected = sorted(
        (
            (
                "index" if sql.startswith("CREATE INDEX") else "table",
                name,
                (sql.split(" ON ")[1].split("(")[0] if sql.startswith("CREATE INDEX") else name),
                sql,
            )
            for name, sql in zip(DDL_NAMES, DDL)
        ),
        key=lambda r: r[1],
    )
    actual = [
        tuple(row)
        for row in db.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    metadata = dict(db.execute("SELECT key,value FROM metadata")) if actual == expected else {}
    if (
        actual != expected
        or db.execute("PRAGMA user_version").fetchone()[0] != 1
        or db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
        or set(metadata) != {"schema", "source", "revision", "binding"}
        or metadata["schema"] != SCHEMA
        or metadata["source"] != SOURCE
        or not re.fullmatch(r"0|[1-9]\d{0,8}", metadata["revision"])
    ):
        raise StoreError("schema_mismatch", 503)

    check_binding(db, binding)


@contextmanager
def connect(root, readonly=False, *, binding):
    path = secure_path(Path(root) / DATABASE)
    before = path.stat()
    if before.st_size > MAX_BACKUP:
        raise StoreError("store_capacity", 503)
    db = sqlite3.connect(
        path.as_uri() + ("?mode=ro" if readonly else "?mode=rw"),
        uri=True,
        timeout=5,
        isolation_level=None,
    )
    db.row_factory = sqlite3.Row
    try:
        if (before.st_dev, before.st_ino) != (path.stat().st_dev, path.stat().st_ino):
            raise StoreError("replaced_store", 503)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if readonly:
            db.execute("PRAGMA query_only=ON")
        else:
            if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                raise StoreError("unexpected_journal_mode", 503)
            db.execute("PRAGMA synchronous=FULL")
        validate_schema(db, binding)
        if readonly:
            db.execute("BEGIN")
        db.set_authorizer(
            lambda action, p1, p2, *_: (
                sqlite3.SQLITE_DENY
                if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH)
                or (action == sqlite3.SQLITE_FUNCTION and (p2 or "").lower() == "load_extension")
                else sqlite3.SQLITE_OK
            )
        )
        yield db
        if (before.st_dev, before.st_ino) != (path.lstat().st_dev, path.lstat().st_ino):
            raise StoreError("replaced_store", 503)
    finally:
        db.close()


def initialize(root, *, binding):
    binding = validate_binding(binding)
    root = Path(root)
    secure_path(root.parent, directory=True)
    secure_path(root, absent=True)
    root.mkdir(mode=0o700)
    exclusive_file(root / DATABASE)
    with sqlite3.connect(root / DATABASE, isolation_level=None) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        for sql in DDL:
            db.execute(sql)
        db.executemany(
            "INSERT INTO metadata VALUES(?,?)",
            (
                ("schema", SCHEMA),
                ("source", SOURCE),
                ("revision", "0"),
                ("binding", encoded(binding).decode()),
            ),
        )
        db.execute("PRAGMA user_version=1")
        db.execute("PRAGMA application_id=" + str(APPLICATION_ID))
        db.commit()
    exclusive_file(root / ".finance.lock")
    (root / "backups").mkdir(mode=0o700)
    sync_dir(root)
    return {"status": 201, "initialized": True, "schema": SCHEMA, "source": SOURCE}


def integer(value, maximum=MAX_AMOUNT, minimum=1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise StoreError('invalid_amount' if maximum == MAX_AMOUNT else 'invalid_version')
    return value


def enum(value, choices, code):
    if not isinstance(value, str) or value not in choices:
        raise StoreError(code)
    return value


def index_text(title, note):
    return normalized(title + '\n' + note)


def obligation_status(cancelled, paid, amount):
    return (
        'cancelled'
        if cancelled
        else 'recorded_paid'
        if paid == amount
        else 'partial'
        if paid
        else 'open'
    )


OBLIGATION_FIELDS = {
    'id',
    'entity',
    'source',
    'title',
    'direction',
    'amountMinor',
    'currency',
    'dueDate',
    'note',
    'cancelled',
    'archived',
    'version',
    'createdAt',
    'updatedAt',
    'paidMinor',
    'remainingMinor',
    'status',
}
PAYMENT_FIELDS = {
    'id',
    'entity',
    'source',
    'obligationId',
    'amountMinor',
    'currency',
    'paidOn',
    'note',
    'status',
    'version',
    'createdAt',
    'updatedAt',
    'reversalReason',
    'reversedAt',
}


def validate_obligation(record):
    if (
        not isinstance(record, dict)
        or set(record) != OBLIGATION_FIELDS
        or record['entity'] != 'obligation'
        or record['source'] != SOURCE
    ):
        raise StoreError('invalid_stored_obligation', 503)
    require_uuid(record['id'])
    text(record['title'], 200)
    text(record['note'], 2000, empty=True, multiline=True)
    enum(record['direction'], DIRECTIONS, 'invalid_direction')
    enum(record['currency'], CURRENCIES, 'invalid_currency')
    integer(record['amountMinor'])
    integer(record['version'], 1000000)
    civil(record['dueDate'])
    if any(type(record[k]) is not bool for k in ('cancelled', 'archived')):
        raise StoreError('invalid_stored_obligation', 503)
    integer(record['paidMinor'], record['amountMinor'], 0)
    integer(record['remainingMinor'], record['amountMinor'], 0)
    if (
        record['paidMinor'] + record['remainingMinor'] != record['amountMinor']
        or record['cancelled']
        and record['paidMinor']
        or record['status']
        != obligation_status(record['cancelled'], record['paidMinor'], record['amountMinor'])
    ):
        raise StoreError('invalid_stored_obligation', 503)
    timestamp(record['createdAt'])
    timestamp(record['updatedAt'])
    if record['updatedAt'] < record['createdAt']:
        raise StoreError('invalid_stored_obligation', 503)
    return record


def validate_payment(record):
    if (
        not isinstance(record, dict)
        or set(record) != PAYMENT_FIELDS
        or record['entity'] != 'payment'
        or record['source'] != SOURCE
    ):
        raise StoreError('invalid_stored_payment', 503)
    require_uuid(record['id'])
    require_uuid(record['obligationId'])
    integer(record['amountMinor'])
    integer(record['version'], 1000000)
    enum(record['currency'], CURRENCIES, 'invalid_currency')
    enum(record['status'], ('recorded', 'reversed'), 'invalid_status')
    civil(record['paidOn'])
    text(record['note'], 2000, empty=True, multiline=True)
    if record['paidOn'] is None:
        raise StoreError('invalid_stored_payment', 503)
    timestamp(record['createdAt'])
    timestamp(record['updatedAt'])
    if record['updatedAt'] < record['createdAt']:
        raise StoreError('invalid_stored_payment', 503)
    if record['status'] == 'recorded':
        if (
            record['reversalReason'] is not None
            or record['reversedAt'] is not None
            or record['version'] != 1
        ):
            raise StoreError('invalid_stored_payment', 503)
    else:
        text(record['reversalReason'], 500)
        timestamp(record['reversedAt'])
        if record['version'] != 2 or record['reversedAt'] != record['updatedAt']:
            raise StoreError('invalid_stored_payment', 503)
    return record


def paid_minor(db, identity):
    return db.execute(
        "SELECT coalesce(sum(amount_minor),0) FROM payments WHERE obligation_id=? AND status='recorded'",
        (identity,),
    ).fetchone()[0]


def obligation_row(db, row):
    record = {
        'id': row['id'],
        'entity': 'obligation',
        'source': SOURCE,
        'title': row['title'],
        'direction': row['direction'],
        'amountMinor': row['amount_minor'],
        'currency': row['currency'],
        'dueDate': row['due_date'],
        'note': row['note'],
        'cancelled': bool(row['cancelled']),
        'archived': bool(row['archived']),
        'version': row['version'],
        'createdAt': row['created_at'],
        'updatedAt': row['updated_at'],
        'paidMinor': paid_minor(db, row['id']),
    }
    record['remainingMinor'] = record['amountMinor'] - record['paidMinor']
    record['status'] = obligation_status(
        record['cancelled'], record['paidMinor'], record['amountMinor']
    )
    if row['search_text'] != index_text(record['title'], record['note']):
        raise StoreError('invalid_search_index', 503)
    return validate_obligation(record)


def payment_row(row):
    record = {
        'id': row['id'],
        'entity': 'payment',
        'source': SOURCE,
        'obligationId': row['obligation_id'],
        'amountMinor': row['amount_minor'],
        'currency': row['currency'],
        'paidOn': row['paid_on'],
        'note': row['note'],
        'status': row['status'],
        'version': row['version'],
        'createdAt': row['created_at'],
        'updatedAt': row['updated_at'],
        'reversalReason': row['reversal_reason'],
        'reversedAt': row['reversed_at'],
    }
    if row['search_text'] != normalized(record['note']):
        raise StoreError('invalid_search_index', 503)
    return validate_payment(record)


def get_record(db, entity, identity):
    require_uuid(identity)
    if entity not in ('obligation', 'payment'):
        raise StoreError('invalid_entity')
    row = db.execute(
        'SELECT * FROM '
        + ('obligations' if entity == 'obligation' else 'payments')
        + ' WHERE id=?',
        (identity,),
    ).fetchone()
    if row is None:
        raise StoreError(entity + '_not_found', 404)
    return obligation_row(db, row) if entity == 'obligation' else payment_row(row)


def obligation_save(db, r, new=False):
    validate_obligation(r)
    values = (
        r['title'],
        r['direction'],
        r['amountMinor'],
        r['currency'],
        r['dueDate'],
        r['note'],
        int(r['cancelled']),
        int(r['archived']),
        r['version'],
        r['createdAt'],
        r['updatedAt'],
        index_text(r['title'], r['note']),
    )
    if new:
        db.execute('INSERT INTO obligations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', (r['id'], *values))
    else:
        db.execute(
            'UPDATE obligations SET title=?,direction=?,amount_minor=?,currency=?,due_date=?,note=?,cancelled=?,archived=?,version=?,created_at=?,updated_at=?,search_text=? WHERE id=?',
            (*values, r['id']),
        )


def payment_save(db, r, new=False):
    validate_payment(r)
    values = (
        r['obligationId'],
        r['amountMinor'],
        r['currency'],
        r['paidOn'],
        r['note'],
        r['status'],
        r['version'],
        r['createdAt'],
        r['updatedAt'],
        r['reversalReason'],
        r['reversedAt'],
        normalized(r['note']),
    )
    if new:
        db.execute('INSERT INTO payments VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', (r['id'], *values))
    else:
        db.execute(
            'UPDATE payments SET obligation_id=?,amount_minor=?,currency=?,paid_on=?,note=?,status=?,version=?,created_at=?,updated_at=?,reversal_reason=?,reversed_at=?,search_text=? WHERE id=?',
            (*values, r['id']),
        )


ACTION_FIELDS = {
    'create_obligation': {'title', 'direction', 'amountMinor', 'currency', 'dueDate', 'note'},
    'update_obligation': {'obligationId', 'expectedVersion', 'changes'},
    'set_obligation_archived': {'obligationId', 'expectedVersion', 'archived'},
    'set_obligation_cancelled': {'obligationId', 'expectedVersion', 'cancelled'},
    'record_payment': {
        'obligationId',
        'expectedObligationVersion',
        'amountMinor',
        'currency',
        'paidOn',
        'note',
    },
    'reverse_payment': {'paymentId', 'expectedVersion', 'expectedObligationVersion', 'reason'},
}
UPDATE_FIELDS = {'title', 'direction', 'amountMinor', 'currency', 'dueDate', 'note'}


def validate_field(key, value):
    if key == 'title':
        text(value, 200)
    elif key in ('note', 'reason'):
        text(value, 500 if key == 'reason' else 2000, empty=key == 'note', multiline=key == 'note')
    elif key in ('direction', 'currency'):
        enum(value, DIRECTIONS if key == 'direction' else CURRENCIES, 'invalid_' + key)
    elif key == 'amountMinor':
        integer(value)
    elif key in ('dueDate', 'paidOn'):
        civil(value)
        if key == 'paidOn' and value is None:
            raise StoreError('invalid_date')
    elif key.endswith('Id'):
        require_uuid(value)
    elif key.startswith('expected'):
        integer(value, 999999)
    elif key in ('archived', 'cancelled'):
        if type(value) is not bool:
            raise StoreError('invalid_' + key)


def mutate(db, action):
    if not isinstance(action, dict):
        raise StoreError('invalid_action')
    identity = require_uuid(action.get('idempotency_key'))
    payload_hash = fingerprint(action)
    db.execute('BEGIN IMMEDIATE')
    try:
        previous = db.execute('SELECT * FROM receipts WHERE request_id=?', (identity,)).fetchone()
        if previous:
            if previous['payload_hash'] != payload_hash:
                raise StoreError('request_conflict', 409)
            return {**stored_json(previous['response']), 'status': 200, 'outcome': 'duplicate'}
        kind = action.get('type')
        if (
            not isinstance(kind, str)
            or kind not in ACTION_FIELDS
            or set(action) != {'type', 'idempotency_key'} | ACTION_FIELDS[kind]
        ):
            raise StoreError('invalid_action')
        for key, value in action.items():
            if key not in ('type', 'idempotency_key', 'changes'):
                validate_field(key, value)
        if db.execute('SELECT count(*) FROM receipts').fetchone()[0] >= MAX_RECEIPTS:
            raise StoreError('receipt_capacity', 409)
        now = instant()
        payment = None
        if kind == 'create_obligation':
            if db.execute('SELECT count(*) FROM obligations').fetchone()[0] >= MAX_OBLIGATIONS:
                raise StoreError('obligation_capacity', 409)
            obligation = {
                'id': str(uuid4()),
                'entity': 'obligation',
                'source': SOURCE,
                **{k: action[k] for k in UPDATE_FIELDS},
                'cancelled': False,
                'archived': False,
                'version': 1,
                'createdAt': now,
                'updatedAt': now,
                'paidMinor': 0,
                'remainingMinor': action['amountMinor'],
                'status': 'open',
            }
            obligation_save(db, obligation, new=True)
            record = obligation
        else:
            if kind == 'reverse_payment':
                payment = get_record(db, 'payment', action['paymentId'])
                obligation = get_record(db, 'obligation', payment['obligationId'])
                if (
                    payment['version'] != action['expectedVersion']
                    or obligation['version'] != action['expectedObligationVersion']
                ):
                    raise StoreError('version_conflict', 409)
            else:
                obligation = get_record(db, 'obligation', action['obligationId'])
                expected = (
                    action['expectedObligationVersion']
                    if kind == 'record_payment'
                    else action['expectedVersion']
                )
                if obligation['version'] != expected:
                    raise StoreError('version_conflict', 409)
            if now < obligation['updatedAt'] or payment is not None and now < payment['updatedAt']:
                raise StoreError('clock_moved_backwards', 503)
            if obligation['archived'] and kind != 'set_obligation_archived':
                raise StoreError('obligation_archived', 409)
            if kind == 'update_obligation':
                changes = action['changes']
                if (
                    not isinstance(changes, dict)
                    or not changes
                    or not set(changes) <= UPDATE_FIELDS
                ):
                    raise StoreError('invalid_changes')
                for key, value in changes.items():
                    validate_field(key, value)
                history = db.execute(
                    'SELECT count(*) FROM payments WHERE obligation_id=?', (obligation['id'],)
                ).fetchone()[0]
                if history and any(
                    key in changes and changes[key] != obligation[key]
                    for key in ('currency', 'direction')
                ):
                    raise StoreError('payment_history_currency_direction_locked', 409)
                if changes.get('amountMinor', obligation['amountMinor']) < obligation['paidMinor']:
                    raise StoreError('amount_below_recorded', 409)
                obligation.update(changes)
            elif kind == 'set_obligation_archived':
                obligation['archived'] = action['archived']
            elif kind == 'set_obligation_cancelled':
                if action['cancelled'] and obligation['paidMinor']:
                    raise StoreError('recorded_payments_exist', 409)
                obligation['cancelled'] = action['cancelled']
            elif kind == 'record_payment':
                if obligation['cancelled']:
                    raise StoreError('obligation_cancelled', 409)
                if action['currency'] != obligation['currency']:
                    raise StoreError('currency_mismatch', 409)
                if action['amountMinor'] > obligation['remainingMinor']:
                    raise StoreError('overpayment', 409)
                if db.execute('SELECT count(*) FROM payments').fetchone()[0] >= MAX_PAYMENTS:
                    raise StoreError('payment_capacity', 409)
                payment = {
                    'id': str(uuid4()),
                    'entity': 'payment',
                    'source': SOURCE,
                    'obligationId': obligation['id'],
                    'amountMinor': action['amountMinor'],
                    'currency': obligation['currency'],
                    'paidOn': action['paidOn'],
                    'note': action['note'],
                    'status': 'recorded',
                    'version': 1,
                    'createdAt': now,
                    'updatedAt': now,
                    'reversalReason': None,
                    'reversedAt': None,
                }
                payment_save(db, payment, new=True)
                obligation['paidMinor'] += payment['amountMinor']
            elif kind == 'reverse_payment':
                if payment['status'] != 'recorded':
                    raise StoreError('payment_already_reversed', 409)
                payment.update(
                    status='reversed',
                    version=2,
                    updatedAt=now,
                    reversalReason=action['reason'],
                    reversedAt=now,
                )
                payment_save(db, payment)
                obligation['paidMinor'] -= payment['amountMinor']
            obligation['remainingMinor'] = obligation['amountMinor'] - obligation['paidMinor']
            obligation['status'] = obligation_status(
                obligation['cancelled'], obligation['paidMinor'], obligation['amountMinor']
            )
            obligation['version'] += 1
            obligation['updatedAt'] = now
            obligation_save(db, obligation)
            record = payment if kind in ('record_payment', 'reverse_payment') else obligation
        receipt = {
            'id': identity,
            'entity': record['entity'],
            'entityId': record['id'],
            'obligationId': obligation['id'],
            'operation': kind,
            'version': record['version'],
            'obligationVersion': obligation['version'],
            'savedAt': now,
        }
        response = {
            'status': 201 if kind in ('create_obligation', 'record_payment') else 200,
            'outcome': 'ok',
            'receipt': receipt,
            'record': record,
            'obligation': obligation,
            'payment': payment,
        }
        db.execute(
            'INSERT INTO receipts VALUES(?,?,?,?,?)',
            (identity, payload_hash, encoded(response).decode(), record['id'], record['entity']),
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


PAID_SQL = "coalesce((SELECT sum(p.amount_minor) FROM payments p WHERE p.obligation_id=o.id AND p.status='recorded'),0)"
STATUS_SQL = (
    "CASE WHEN o.cancelled=1 THEN 'cancelled' WHEN "
    + PAID_SQL
    + "=o.amount_minor THEN 'recorded_paid' WHEN "
    + PAID_SQL
    + ">0 THEN 'partial' ELSE 'open' END"
)


def query_parts(view, filters):
    if not isinstance(filters, dict):
        raise StoreError('invalid_filters')
    allowed = (
        {
            'archived',
            'direction',
            'currency',
            'status',
            'q',
            'dueFrom',
            'dueTo',
            'dueDate',
            'outstanding',
        }
        if view == 'obligations'
        else {'currency', 'status', 'q', 'obligationId', 'paidFrom', 'paidTo'}
    )
    if not set(filters) <= allowed:
        raise StoreError('invalid_filters')
    clauses = []
    values = []
    prefix = 'o' if view == 'obligations' else 'p'
    for key, value in filters.items():
        if key == 'q':
            text(value, 200, empty=True)
            if value:
                clauses.append('instr(' + prefix + '.search_text,?)>0')
                values.append(normalized(value))
        elif key in ('archived', 'outstanding'):
            if type(value) is not bool:
                raise StoreError('invalid_filters')
            clauses.append(
                'o.archived=?'
                if key == 'archived'
                else 'o.cancelled=0 AND o.amount_minor>' + PAID_SQL
                if value
                else '(o.cancelled=1 OR o.amount_minor=' + PAID_SQL + ')'
            )
            if key == 'archived':
                values.append(int(value))
        elif key in ('currency', 'direction'):
            enum(value, CURRENCIES if key == 'currency' else DIRECTIONS, 'invalid_' + key)
            clauses.append(prefix + '.' + key + '=?')
            values.append(value)
        elif key == 'status':
            choices = (
                ('open', 'partial', 'recorded_paid', 'cancelled')
                if view == 'obligations'
                else ('recorded', 'reversed')
            )
            enum(value, choices, 'invalid_status')
            clauses.append('(' + STATUS_SQL + ')=?' if view == 'obligations' else 'p.status=?')
            values.append(value)
        elif key == 'dueDate':
            civil(value)
            clauses.append('o.due_date IS NULL' if value is None else 'o.due_date=?')
            if value is not None:
                values.append(value)
        elif key == 'obligationId':
            require_uuid(value)
            clauses.append('p.obligation_id=?')
            values.append(value)
        else:
            if civil(value) is None:
                raise StoreError('invalid_date')
            column = 'o.due_date' if key.startswith('due') else 'p.paid_on'
            clauses.append(column + ('>=?' if key.endswith('From') else '<=?'))
            values.append(value)
    for lo, hi in (('dueFrom', 'dueTo'), ('paidFrom', 'paidTo')):
        if lo in filters and hi in filters:
            days = (date.fromisoformat(filters[hi]) - date.fromisoformat(filters[lo])).days
            if not 0 <= days <= 61:
                raise StoreError('invalid_date_range')
    return ' AND '.join('(' + part + ')' for part in clauses) or '1', values


def cursor_encode(body):
    return (
        base64.urlsafe_b64encode(
            encoded(
                {
                    'v': body,
                    'h': hashlib.sha256(b'grove-finance-page-v1\0' + encoded(body)).hexdigest(),
                }
            )
        )
        .decode()
        .rstrip('=')
    )


def cursor_decode(value, query, revision, total, limit):
    if (
        not isinstance(value, str)
        or len(value) > 1024
        or not re.fullmatch(r'[A-Za-z0-9_-]+', value)
    ):
        raise StoreError('invalid_cursor')
    try:
        packed = json.loads(base64.urlsafe_b64decode(value + '=' * (-len(value) % 4)))
        body = packed['v']
        if (
            not isinstance(body, dict)
            or set(packed) != {'v', 'h'}
            or set(body) != {'query', 'revision', 'offset', 'limit'}
            or cursor_encode(body) != value
            or body['query'] != query
            or body['limit'] != limit
        ):
            raise ValueError()
        if body['revision'] != revision:
            raise StoreError('stale_cursor', 409)
        if (
            type(body['offset']) is not int
            or not 0 < body['offset'] < total
            or body['offset'] % limit
        ):
            raise ValueError()
        return body['offset']
    except StoreError:
        raise
    except (ValueError, KeyError, TypeError, UnicodeError):
        raise StoreError('invalid_cursor')


def page(db, action):
    if not isinstance(action, dict) or not set(action) <= {'view', 'limit', 'cursor', 'filters'}:
        raise StoreError('invalid_request')
    view = action.get('view', 'obligations')
    limit = action.get('limit', 50)
    if view not in ('obligations', 'payments'):
        raise StoreError('invalid_view')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise StoreError('invalid_limit')
    filters = action.get('filters', {})
    where, values = query_parts(view, filters)
    revision = int(db.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0])
    query = fingerprint({'view': view, 'filters': filters})
    table = 'obligations o' if view == 'obligations' else 'payments p'
    total = db.execute('SELECT count(*) FROM ' + table + ' WHERE ' + where, values).fetchone()[0]
    offset = (
        cursor_decode(action['cursor'], query, revision, total, limit)
        if action.get('cursor') is not None
        else 0
    )
    order = (
        'o.archived ASC,o.cancelled ASC,o.due_date IS NULL ASC,o.due_date ASC,o.created_at DESC,o.id ASC'
        if view == 'obligations'
        else 'p.paid_on DESC,p.created_at DESC,p.id ASC'
    )
    rows = db.execute(
        'SELECT '
        + ('o' if view == 'obligations' else 'p')
        + '.* FROM '
        + table
        + ' WHERE '
        + where
        + ' ORDER BY '
        + order
        + ' LIMIT ? OFFSET ?',
        (*values, limit, offset),
    ).fetchall()
    records = [
        obligation_row(db, row) if view == 'obligations' else payment_row(row) for row in rows
    ]
    count_expr = STATUS_SQL if view == 'obligations' else 'p.status'
    counts = {
        row[0]: row[1]
        for row in db.execute(
            'SELECT '
            + count_expr
            + ' AS record_status,count(*) FROM '
            + table
            + ' WHERE '
            + where
            + ' GROUP BY record_status',
            values,
        )
    }
    return {
        'schema': SCHEMA,
        'source': SOURCE,
        'view': view,
        'items': records,
        'total': total,
        'limit': limit,
        'nextCursor': cursor_encode(
            {'query': query, 'revision': revision, 'offset': offset + limit, 'limit': limit}
        )
        if offset + limit < total
        else None,
        'revision': revision,
        'counts': counts,
    }


def insights(db, action):
    """Month outflows and the next payment for the visual home: sums per currency.

    Month = the civil month of the caller's date. "Due" sums payables due in that
    month; "paid" sums recorded payments on payables dated in that month.
    """
    if (
        not isinstance(action, dict)
        or set(action) != {'view', 'today'}
        or action['view'] != 'insights'
        or civil(action['today']) is None
    ):
        raise StoreError('invalid_request')
    today = date.fromisoformat(action['today'])
    first = today.replace(day=1)
    last = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    span = (first.isoformat(), last.isoformat())
    live = "o.archived=0 AND o.cancelled=0 AND o.direction='payable'"
    totals = {}

    def bucket(currency):
        return totals.setdefault(
            currency,
            {
                'currency': currency,
                'dueInMonth': {'count': 0, 'amountMinor': 0, 'paidMinor': 0, 'remainingMinor': 0},
                'paidInMonthMinor': 0,
                'overdueMinor': 0,
                'overdueCount': 0,
            },
        )

    for currency, count, amount, paid in db.execute(
        'SELECT o.currency,count(*),sum(o.amount_minor),sum('
        + PAID_SQL
        + ') FROM obligations o WHERE '
        + live
        + ' AND o.due_date BETWEEN ? AND ? GROUP BY o.currency',
        span,
    ):
        bucket(currency)['dueInMonth'] = {
            'count': count,
            'amountMinor': amount,
            'paidMinor': paid,
            'remainingMinor': amount - paid,
        }
    for currency, paid in db.execute(
        "SELECT o.currency,sum(p.amount_minor) FROM payments p JOIN obligations o ON o.id=p.obligation_id WHERE p.status='recorded' AND o.direction='payable' AND p.paid_on BETWEEN ? AND ? GROUP BY o.currency",
        span,
    ):
        bucket(currency)['paidInMonthMinor'] = paid
    for currency, count, remaining in db.execute(
        'SELECT o.currency,count(*),sum(o.amount_minor-'
        + PAID_SQL
        + ') FROM obligations o WHERE '
        + live
        + ' AND o.due_date < ? AND o.amount_minor>'
        + PAID_SQL
        + ' GROUP BY o.currency',
        (today.isoformat(),),
    ):
        bucket(currency).update(overdueMinor=remaining, overdueCount=count)
    row = db.execute(
        'SELECT o.* FROM obligations o WHERE '
        + live
        + ' AND o.due_date >= ? AND o.amount_minor>'
        + PAID_SQL
        + ' ORDER BY o.due_date,o.created_at,o.id LIMIT 1',
        (today.isoformat(),),
    ).fetchone()
    revision = int(db.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0])
    return {
        'schema': SCHEMA,
        'source': SOURCE,
        'view': 'insights',
        'today': today.isoformat(),
        'month': today.isoformat()[:7],
        'revision': revision,
        'currencies': [totals[k] for k in sorted(totals)],
        'nextPayable': obligation_row(db, row) if row is not None else None,
    }


def dashboard(db, action):
    if (
        not isinstance(action, dict)
        or set(action) != {'view', 'today'}
        or action['view'] != 'dashboard'
        or civil(action['today']) is None
    ):
        raise StoreError('invalid_request')
    today = action['today']
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    end = min(date(2200, 12, 31), date.fromisoformat(today) + timedelta(days=7)).isoformat()
    totals = {}
    for row in db.execute('SELECT * FROM obligations WHERE archived=0 AND cancelled=0 ORDER BY id'):
        o = obligation_row(db, row)
        key = (o['currency'], o['direction'])
        if key not in totals:
            totals[key] = {
                'currency': key[0],
                'direction': key[1],
                'obligationCount': 0,
                'amountMinor': 0,
                'recordedMinor': 0,
                'remainingMinor': 0,
                'overdueMinor': 0,
                'upcomingMinor': 0,
                'undatedMinor': 0,
            }
        t = totals[key]
        t['obligationCount'] += 1
        t['amountMinor'] += o['amountMinor']
        t['recordedMinor'] += o['paidMinor']
        t['remainingMinor'] += o['remainingMinor']
        field = (
            'undatedMinor'
            if o['dueDate'] is None
            else 'overdueMinor'
            if o['dueDate'] < today
            else 'upcomingMinor'
            if o['dueDate'] <= end
            else None
        )
        if field:
            t[field] += o['remainingMinor']
    defaults = {'archived': False, 'outstanding': True}
    preview = lambda filters: page(
        db, {'view': 'obligations', 'limit': 5, 'filters': {**defaults, **filters}}
    )
    revision = int(db.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0])
    undated = preview({'dueDate': None})
    return {
        'schema': SCHEMA,
        'source': SOURCE,
        'today': today,
        'totals': [totals[k] for k in sorted(totals)],
        'upcoming': preview({'dueFrom': today, 'dueTo': end}),
        'overdue': preview({'dueTo': yesterday})
        if yesterday >= '1900-01-01'
        else {
            'schema': SCHEMA,
            'source': SOURCE,
            'view': 'obligations',
            'items': [],
            'total': 0,
            'limit': 5,
            'nextCursor': None,
            'revision': revision,
            'counts': {},
        },
        'undated': undated,
        'revision': revision,
        'scope': 'manual_records_only_not_bank_balance',
    }


def validate_history(history, current, final_payments):
    """A backup must describe the same legal transitions as the command writer."""
    history = sorted(history, key=lambda r: r['obligation']['version'])
    original = history[0]
    previous = original['obligation']
    payments = {}
    if (
        original['receipt']['operation'] != 'create_obligation'
        or previous['version'] != 1
        or previous['createdAt'] != previous['updatedAt']
        or previous['archived']
        or previous['cancelled']
        or previous['paidMinor']
        or previous['status'] != 'open'
    ):
        raise StoreError('invalid_stored_history', 503)
    for response in history[1:]:
        o = response['obligation']
        p = response['payment']
        operation = response['receipt']['operation']
        if (
            operation == 'create_obligation'
            or o['createdAt'] != previous['createdAt']
            or o['updatedAt'] < previous['updatedAt']
            or previous['archived']
            and operation != 'set_obligation_archived'
        ):
            raise StoreError('invalid_stored_history', 503)
        expected = dict(previous)
        if operation == 'update_obligation':
            for key in UPDATE_FIELDS:
                expected[key] = o[key]
            if (
                payments
                and any(o[k] != previous[k] for k in ('currency', 'direction'))
                or o['amountMinor'] < previous['paidMinor']
            ):
                raise StoreError('invalid_stored_history', 503)
        elif operation == 'set_obligation_archived':
            expected['archived'] = o['archived']
        elif operation == 'set_obligation_cancelled':
            if o['cancelled'] and previous['paidMinor']:
                raise StoreError('invalid_stored_history', 503)
            expected['cancelled'] = o['cancelled']
        elif operation == 'record_payment':
            if (
                previous['cancelled']
                or p['id'] in payments
                or p['currency'] != previous['currency']
                or p['createdAt'] != p['updatedAt']
                or p['amountMinor'] > previous['remainingMinor']
            ):
                raise StoreError('invalid_stored_history', 503)
            payments[p['id']] = p
            expected['paidMinor'] += p['amountMinor']
        elif operation == 'reverse_payment':
            before = payments.get(p['id'])
            if (
                before is None
                or before['status'] != 'recorded'
                or any(
                    p[k] != before[k]
                    for k in (
                        'id',
                        'entity',
                        'source',
                        'obligationId',
                        'amountMinor',
                        'currency',
                        'paidOn',
                        'note',
                        'createdAt',
                    )
                )
            ):
                raise StoreError('invalid_stored_history', 503)
            payments[p['id']] = p
            expected['paidMinor'] -= p['amountMinor']
        else:
            raise StoreError('invalid_stored_history', 503)
        expected['remainingMinor'] = expected['amountMinor'] - expected['paidMinor']
        expected['status'] = obligation_status(
            expected['cancelled'], expected['paidMinor'], expected['amountMinor']
        )
        expected['version'] += 1
        expected['updatedAt'] = o['updatedAt']
        if expected != o:
            raise StoreError('invalid_stored_history', 503)
        previous = o
    if previous != current or payments != final_payments:
        raise StoreError('invalid_stored_history', 503)


def full_state(db):
    obligations = [
        obligation_row(db, row) for row in db.execute('SELECT * FROM obligations ORDER BY id')
    ]
    payments = [payment_row(row) for row in db.execute('SELECT * FROM payments ORDER BY id')]
    receipts = [dict(row) for row in db.execute('SELECT * FROM receipts ORDER BY request_id')]
    if (
        len(obligations) > MAX_OBLIGATIONS
        or len(payments) > MAX_PAYMENTS
        or len(receipts) > MAX_RECEIPTS
    ):
        raise StoreError('store_capacity', 503)
    ob = {r['id']: r for r in obligations}
    pay = {r['id']: r for r in payments}
    versions = {i: [] for i in ob}
    paymentversions = {i: [] for i in pay}
    histories = {i: [] for i in ob}
    for p in payments:
        o = ob.get(p['obligationId'])
        if o is None or p['currency'] != o['currency'] or p['updatedAt'] > o['updatedAt']:
            raise StoreError('invalid_stored_payment_link', 503)
    for row in receipts:
        require_uuid(row['request_id'])
        if not re.fullmatch(r'[0-9a-f]{64}', row['payload_hash']):
            raise StoreError('invalid_stored_receipt', 503)
        response = stored_json(row['response'])
        if (
            not isinstance(response, dict)
            or set(response) != {'status', 'outcome', 'receipt', 'record', 'obligation', 'payment'}
            or response['outcome'] != 'ok'
        ):
            raise StoreError('invalid_stored_receipt', 503)
        receipt = response['receipt']
        record = response['record']
        o = validate_obligation(response['obligation'])
        p = validate_payment(response['payment']) if response['payment'] is not None else None
        if (
            not isinstance(receipt, dict)
            or set(receipt)
            != {
                'id',
                'entity',
                'entityId',
                'obligationId',
                'operation',
                'version',
                'obligationVersion',
                'savedAt',
            }
            or receipt['id'] != row['request_id']
            or receipt['entity'] != row['entity_type']
            or receipt['entityId'] != row['entity_id']
            or receipt['obligationId'] != o['id']
            or o['id'] not in ob
            or receipt['operation'] not in ACTION_FIELDS
            or response['status']
            != (201 if receipt['operation'] in ('create_obligation', 'record_payment') else 200)
            or receipt['obligationVersion'] != o['version']
            or receipt['savedAt'] != o['updatedAt']
            or o['version'] > ob[o['id']]['version']
        ):
            raise StoreError('invalid_stored_receipt', 503)
        if receipt['operation'] in ('record_payment', 'reverse_payment'):
            if (
                p is None
                or p['id'] not in pay
                or record != p
                or p['obligationId'] != o['id']
                or p['currency'] != o['currency']
                or p['updatedAt'] != receipt['savedAt']
                or receipt['entity'] != 'payment'
                or receipt['version'] != p['version']
                or p['version'] > pay[p['id']]['version']
            ):
                raise StoreError('invalid_stored_receipt', 503)
            if (
                receipt['operation'] == 'record_payment'
                and (p['status'] != 'recorded' or p['version'] != 1)
                or receipt['operation'] == 'reverse_payment'
                and (p['status'] != 'reversed' or p['version'] != 2)
            ):
                raise StoreError('invalid_stored_receipt', 503)
            paymentversions[p['id']].append(p['version'])
            if p['version'] == pay[p['id']]['version'] and p != pay[p['id']]:
                raise StoreError('invalid_stored_receipt', 503)
        elif (
            p is not None
            or record != o
            or receipt['entity'] != 'obligation'
            or receipt['version'] != o['version']
        ):
            raise StoreError('invalid_stored_receipt', 503)
        versions[o['id']].append(o['version'])
        histories[o['id']].append(response)
        if o['version'] == ob[o['id']]['version'] and o != ob[o['id']]:
            raise StoreError('invalid_stored_receipt', 503)
    for i, o in ob.items():
        if sorted(versions[i]) != list(range(1, o['version'] + 1)):
            raise StoreError('invalid_stored_history', 503)
        validate_history(histories[i], o, {p['id']: p for p in payments if p['obligationId'] == i})
    for i, p in pay.items():
        if sorted(paymentversions[i]) != list(range(1, p['version'] + 1)):
            raise StoreError('invalid_stored_history', 503)
    metadata = business_metadata(db)
    if int(metadata['revision']) != len(receipts):
        raise StoreError('invalid_stored_revision', 503)
    return {
        'schema': SCHEMA,
        'source': SOURCE,
        'scope': 'manual_records_only_not_bank_balance',
        'metadata': metadata,
        'obligations': obligations,
        'payments': payments,
        'receipts': receipts,
    }


def backup(root, db):
    backups = secure_path(root / "backups", directory=True)
    if len(list(backups.iterdir())) >= MAX_BACKUPS * 2:
        raise StoreError("backup_capacity", 409)
    before = full_state(db)
    archive = backups / ("finance-" + uuid4().hex + ".sqlite")
    exclusive_file(archive)
    with sqlite3.connect(archive) as destination:
        db.backup(destination)
        if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise StoreError("backup_integrity", 503)
    raw = archive.read_bytes()
    if not 0 < len(raw) <= MAX_BACKUP:
        raise StoreError("backup_capacity", 503)
    with archive.open("rb") as stream:
        os.fsync(stream.fileno())
    receipt = {
        "schema": SCHEMA,
        "source": SOURCE,
        "archive": archive.name,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "state_sha256": fingerprint(before),
        "createdAt": instant(),
        "binding": json.loads(
            db.execute("SELECT value FROM metadata WHERE key='binding'").fetchone()[0]
        ),
    }
    exclusive_file(archive.with_suffix(".json"), encoded(receipt))
    sync_dir(backups)
    return receipt


def dispatch(root, operation, params=None, *, binding):
    binding = validate_binding(binding)
    action = params
    try:
        if len(encoded(action)) > 32768:
            raise StoreError("request_limit")
    except (ValueError, TypeError, UnicodeError):
        raise StoreError("invalid_request")
    if operation not in ('init', 'read', 'get', 'write', 'snapshot', 'backup'):
        raise StoreError('unknown_operation')
    if operation in ('init', 'snapshot', 'backup') and action is not None:
        raise StoreError('invalid_request')
    if operation == 'init':
        return initialize(Path(root), binding=binding)
    with (
        locked(Path(root), readonly=operation not in ('write', 'backup')) as root,
        connect(root, readonly=operation != 'write', binding=binding) as db,
    ):
        if operation == 'read':
            if isinstance(action, dict) and action.get('view') == 'insights':
                return insights(db, action)
            return (
                dashboard(db, action)
                if isinstance(action, dict) and action.get('view') == 'dashboard'
                else page(db, action if action is not None else {})
            )
        if operation == 'get':
            if not isinstance(action, dict) or set(action) != {'entity', 'id'}:
                raise StoreError('invalid_request')
            return {'status': 200, 'record': get_record(db, action['entity'], action['id'])}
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


LOCK_NAME = '.finance.lock'
ARCHIVE_PATTERN = 'finance-[a-f0-9]{32}\\.sqlite'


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
