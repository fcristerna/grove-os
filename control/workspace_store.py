"""Canonical, owner-local personal workspace. No accounts, sources or network.

One database owns tasks, projects, goals, notes, reviews, drafts and receipts.
Opening a reader never initializes or migrates it. Recurrence advances only in
an explicit, version-checked completion transaction. Dates are civil dates.
"""

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import base64
import calendar
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import unicodedata
from uuid import UUID, uuid4, uuid5

SCHEMA = "grove-local-personal-workspace/v3"
SOURCE = "local-personal"
DATABASE = "personal-tasks.sqlite"
APPLICATION_ID = 1229996884
MAX_OBJECTS = 20000
MAX_RECEIPTS = 100000
MAX_BACKUP = 134217728
MAX_BACKUPS = 30
MAX_PAGE = 100
ENTITIES = ("task", "project", "goal", "note", "review", "draft", "target")
DRAFT_KINDS = ("task", "project", "goal", "note", "review")
TRACKS = ("internship_2027", "remote_work", "unspecified")
STAGES = ("exploring", "preparing", "paused")
CHILD_NAMESPACE = UUID("2e0eb281-634f-4321-80ca-051487d744d8")
VIEWS = {v + "s": v for v in ENTITIES}
PRIORITIES = ("low", "normal", "high")
AREAS = ("personal", "studies", "studio")
COMMON = {
    "id",
    "entity",
    "source",
    "title",
    "status",
    "archived",
    "version",
    "createdAt",
    "updatedAt",
}
FIELDS = {
    "task": {
        "description",
        "dueDate",
        "plannedDate",
        "area",
        "priority",
        "projectId",
        "goalId",
        "parentId",
        "completedAt",
        "recurrence",
    },
    "project": {"outcome", "area", "goalId"},
    "goal": {"outcome", "targetDate"},
    "note": {"body", "projectId"},
    "review": {"weekStart", "wins", "obstacles", "nextSteps"},
    "draft": {"kind", "body", "targetId"},
    "target": {
        "company",
        "interestLocation",
        "track",
        "explorationStage",
        "nextActionTaskId",
        "provenance",
    },
}
STATUSES = {
    "task": ("pending", "in_progress", "completed"),
    "project": ("active", "paused", "completed"),
    "goal": ("active", "paused", "completed"),
    "note": ("active",),
    "review": ("draft", "completed"),
    "draft": ("active",),
    "target": STAGES,
}
DDL = (
    "CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL) STRICT",
    "CREATE TABLE objects(id TEXT PRIMARY KEY,entity TEXT NOT NULL CHECK(entity IN ('task','project','goal','note','review','draft','target')),title TEXT NOT NULL,status TEXT NOT NULL,archived INTEGER NOT NULL CHECK(archived IN (0,1)),version INTEGER NOT NULL CHECK(version BETWEEN 1 AND 1000000),created_at TEXT NOT NULL,updated_at TEXT NOT NULL,payload TEXT NOT NULL CHECK(json_valid(payload)),search_text TEXT NOT NULL,UNIQUE(entity,id)) STRICT",
    "CREATE TABLE task_links(task_id TEXT PRIMARY KEY REFERENCES objects(id),project_id TEXT REFERENCES objects(id),goal_id TEXT REFERENCES objects(id),parent_id TEXT REFERENCES objects(id),CHECK(task_id IS NOT parent_id)) STRICT",
    "CREATE TABLE series(id TEXT PRIMARY KEY,frequency TEXT NOT NULL CHECK(frequency IN ('daily','weekly','monthly')),interval INTEGER NOT NULL CHECK(interval BETWEEN 1 AND 12),anchor_date TEXT NOT NULL,template TEXT NOT NULL CHECK(json_valid(template))) STRICT",
    "CREATE TABLE occurrences(series_id TEXT NOT NULL REFERENCES series(id),occurrence INTEGER NOT NULL CHECK(occurrence BETWEEN 0 AND 10000),task_id TEXT NOT NULL UNIQUE REFERENCES objects(id),PRIMARY KEY(series_id,occurrence)) STRICT",
    "CREATE TABLE review_keys(week_start TEXT PRIMARY KEY,review_id TEXT NOT NULL UNIQUE REFERENCES objects(id)) STRICT",
    "CREATE TABLE receipts(request_id TEXT PRIMARY KEY,payload_hash TEXT NOT NULL,response TEXT NOT NULL CHECK(json_valid(response)),entity_id TEXT NOT NULL REFERENCES objects(id)) STRICT",
    "CREATE TABLE target_links(target_id TEXT PRIMARY KEY,target_entity TEXT NOT NULL CHECK(target_entity='target'),task_id TEXT NOT NULL UNIQUE,task_entity TEXT NOT NULL CHECK(task_entity='task'),FOREIGN KEY(target_entity,target_id) REFERENCES objects(entity,id),FOREIGN KEY(task_entity,task_id) REFERENCES objects(entity,id)) STRICT",
    "CREATE TABLE compound_requests(parent_nonce TEXT PRIMARY KEY REFERENCES receipts(request_id),child_nonce TEXT NOT NULL UNIQUE REFERENCES receipts(request_id),command TEXT NOT NULL CHECK(json_valid(command))) STRICT",
    "CREATE INDEX objects_order ON objects(entity,archived,created_at,id)",
    "CREATE INDEX objects_search ON objects(entity,status,archived)",
    "CREATE INDEX links_parent ON task_links(parent_id)",
    "CREATE INDEX links_project ON task_links(project_id)",
)
DDL_NAMES = (
    "metadata",
    "objects",
    "task_links",
    "series",
    "occurrences",
    "review_keys",
    "receipts",
    "target_links",
    "compound_requests",
    "objects_order",
    "objects_search",
    "links_parent",
    "links_project",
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
    path = root / ".personal-workspace.lock"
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
    if (
        actual != expected
        or db.execute("PRAGMA user_version").fetchone()[0] != 3
        or db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
    ):
        raise StoreError("schema_mismatch", 503)
    metadata = dict(db.execute("SELECT key,value FROM metadata"))
    if (
        set(metadata) != {"schema", "source", "revision", "binding"}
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


def field(entity, key, value):
    if entity == "target":
        if key == "company":
            return text(value, 180)
        if key == "interestLocation":
            return None if value is None else text(value, 180)
        if key == "track":
            if value not in TRACKS:
                raise StoreError("invalid_track")
            return value
        if key in ("explorationStage", "status"):
            if value not in STAGES:
                raise StoreError("invalid_exploration_stage")
            return value
        if key == "nextActionTaskId":
            return require_uuid(value)
        if key == "provenance":
            if (
                not isinstance(value, dict)
                or set(value) != {"kind", "reference"}
                or value["kind"] not in ("user_input", "example")
            ):
                raise StoreError("invalid_provenance")
            if value["reference"] is not None:
                text(value["reference"], 200)
            return value
    if key == "title":
        return text(value, 200)
    if key in ("description", "outcome"):
        return text(value, 2000, empty=True, multiline=True)
    if key == "body":
        return text(value, 12000 if entity == "draft" else 8000, empty=True, multiline=True)
    if key in ("wins", "obstacles", "nextSteps", "interestLocation"):
        return text(value, 4000, empty=True, multiline=True)
    if key in ("dueDate", "plannedDate", "targetDate", "weekStart"):
        civil(value)
        if key == "weekStart" and (value is None or date.fromisoformat(value).weekday() != 0):
            raise StoreError("invalid_week_start")
        return value
    if key in ("projectId", "goalId", "parentId", "targetId"):
        return None if value is None else require_uuid(value)
    if key == "status" and value not in STATUSES[entity]:
        raise StoreError("invalid_status")
    if key == "area" and value not in AREAS:
        raise StoreError("invalid_area")
    if key == "priority" and value not in PRIORITIES:
        raise StoreError("invalid_priority")
    if key == "kind" and value not in DRAFT_KINDS:
        raise StoreError("invalid_draft_kind")
    return value


def validate_record(record):
    if not isinstance(record, dict) or record.get("entity") not in ENTITIES:
        raise StoreError("invalid_stored_record", 503)
    entity = record["entity"]
    if set(record) != COMMON | FIELDS[entity] or record["source"] != SOURCE:
        raise StoreError("invalid_stored_record", 503)
    require_uuid(record["id"])
    for key in FIELDS[entity] | {"title", "status"}:
        if key not in ("completedAt", "recurrence"):
            field(entity, key, record[key])
    if (
        type(record["archived"]) is not bool
        or type(record["version"]) is not int
        or not 1 <= record["version"] <= 1000000
    ):
        raise StoreError("invalid_stored_record", 503)
    timestamp(record["createdAt"])
    timestamp(record["updatedAt"])
    if record["updatedAt"] < record["createdAt"]:
        raise StoreError("invalid_stored_record", 503)
    if entity == "task":
        completed = record["completedAt"]
        if completed is not None:
            timestamp(completed)
        if (
            (record["status"] == "completed") != (completed is not None)
            or completed is not None
            and not record["createdAt"] <= completed <= record["updatedAt"]
        ):
            raise StoreError("invalid_stored_record", 503)
        spec = record["recurrence"]
        if spec is not None:
            validate_recurrence(spec, stored=True)
    if entity == "target" and (
        record["title"] != record["company"] or record["status"] != record["explorationStage"]
    ):
        raise StoreError("invalid_stored_record", 503)
    return record


def record_row(row):
    payload = stored_json(row["payload"])
    if not isinstance(payload, dict) or set(payload) != FIELDS[row["entity"]]:
        raise StoreError("invalid_stored_record", 503)
    record = {
        "id": row["id"],
        "entity": row["entity"],
        "source": SOURCE,
        "title": row["title"],
        "status": row["status"],
        "archived": bool(row["archived"]),
        "version": row["version"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        **payload,
    }
    validate_record(record)
    if row["search_text"] != search_text(record):
        raise StoreError("invalid_search_index", 503)
    return record


def search_text(record):
    keys = (
        "title",
        "description",
        "outcome",
        "body",
        "wins",
        "obstacles",
        "nextSteps",
        "interestLocation",
    )
    return normalized("\n".join(record[k] for k in keys if isinstance(record.get(k), str)))


def save_record(db, record, new=False):
    validate_record(record)
    payload = encoded({key: record[key] for key in FIELDS[record["entity"]]}).decode()
    values = (
        record["entity"],
        record["title"],
        record["status"],
        int(record["archived"]),
        record["version"],
        record["createdAt"],
        record["updatedAt"],
        payload,
        search_text(record),
    )
    if new:
        if db.execute("SELECT count(*) FROM objects").fetchone()[0] >= MAX_OBJECTS:
            raise StoreError("object_capacity", 409)
        db.execute("INSERT INTO objects VALUES(?,?,?,?,?,?,?,?,?,?)", (record["id"], *values))
    else:
        db.execute(
            "UPDATE objects SET entity=?,title=?,status=?,archived=?,version=?,created_at=?,updated_at=?,payload=?,search_text=? WHERE id=?",
            (*values, record["id"]),
        )
    if record["entity"] == "target":
        db.execute(
            "INSERT INTO target_links VALUES(?,'target',?,'task') ON CONFLICT(target_id) DO UPDATE SET task_id=excluded.task_id",
            (record["id"], record["nextActionTaskId"]),
        )
    if record["entity"] == "task":
        db.execute(
            "INSERT INTO task_links VALUES(?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET project_id=excluded.project_id,goal_id=excluded.goal_id,parent_id=excluded.parent_id",
            (record["id"], record["projectId"], record["goalId"], record["parentId"]),
        )


def validate_target_realm(db, record):
    if record["entity"] == "target":
        realm = stored_json(
            db.execute("SELECT value FROM metadata WHERE key='binding'").fetchone()[0]
        )["realm"]
        if record["provenance"]["kind"] != ("user_input" if realm == "owner" else "example"):
            raise StoreError("provenance_realm_mismatch", 503)
    return record


def get_record(db, entity, identity):
    if entity not in ENTITIES:
        raise StoreError("invalid_entity")
    require_uuid(identity)
    row = db.execute("SELECT * FROM objects WHERE id=? AND entity=?", (identity, entity)).fetchone()
    if row is None:
        raise StoreError(entity + "_not_found", 404)
    return validate_target_realm(db, record_row(row))


def validate_links(db, record):
    entity = record["entity"]
    for key, wanted in (
        ("projectId", "project"),
        ("goalId", "goal"),
        ("parentId", "task"),
        ("targetId", record.get("kind")),
    ):
        if key in record and record[key] is not None:
            target = get_record(db, wanted, record[key])
            if key != "targetId" and target["archived"] and not record["archived"]:
                raise StoreError("archived_reference", 409)
            if key == "projectId" and entity == "task" and target["area"] != record["area"]:
                raise StoreError("project_area_mismatch", 409)
    if entity == "target":
        next_task = get_record(db, "task", record["nextActionTaskId"])
        if next_task["area"] != "personal":
            raise StoreError("target_next_action_area", 409)
    if entity == "task" and record["parentId"] is not None:
        seen = {record["id"]}
        parent = record["parentId"]
        for _ in range(8):
            if parent in seen:
                raise StoreError("task_cycle", 409)
            seen.add(parent)
            p = get_record(db, "task", parent)
            if (
                p["status"] == "completed"
                and record["status"] != "completed"
                and not record["archived"]
            ):
                raise StoreError("parent_completed", 409)
            parent = p["parentId"]
            if parent is None:
                break
        else:
            raise StoreError("task_depth_limit", 409)
    if entity == "task" and record["status"] == "completed":
        open_children = db.execute(
            "SELECT count(*) FROM objects o JOIN task_links l ON l.task_id=o.id WHERE l.parent_id=? AND o.archived=0 AND o.status!='completed'",
            (record["id"],),
        ).fetchone()[0]
        if open_children:
            raise StoreError("open_subtasks", 409)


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
        db.execute("PRAGMA user_version=3")
        db.execute("PRAGMA application_id=" + str(APPLICATION_ID))
        db.commit()
    exclusive_file(root / ".personal-workspace.lock")
    (root / "backups").mkdir(mode=0o700)
    sync_dir(root)
    return {"status": 201, "initialized": True, "schema": SCHEMA, "source": SOURCE}


def validate_recurrence(spec, stored=False):
    wanted = {"frequency", "interval", "anchorDate"} | (
        {"seriesId", "occurrence"} if stored else set()
    )
    if (
        not isinstance(spec, dict)
        or set(spec) != wanted
        or spec["frequency"] not in ("daily", "weekly", "monthly")
        or type(spec["interval"]) is not int
        or not 1 <= spec["interval"] <= 12
        or spec["anchorDate"] is None
    ):
        raise StoreError("invalid_recurrence")
    civil(spec["anchorDate"])
    if stored:
        require_uuid(spec["seriesId"])
        if type(spec["occurrence"]) is not int or not 0 <= spec["occurrence"] <= 10000:
            raise StoreError("invalid_recurrence")
    return spec


def occurrence_date(spec, number):
    anchor = date.fromisoformat(spec["anchorDate"])
    count = spec["interval"] * number
    try:
        if spec["frequency"] == "monthly":
            month = anchor.year * 12 + anchor.month - 1 + count
            year, month0 = divmod(month, 12)
            result = date(
                year, month0 + 1, min(anchor.day, calendar.monthrange(year, month0 + 1)[1])
            )
        else:
            result = anchor + timedelta(days=count * (7 if spec["frequency"] == "weekly" else 1))
        return civil(result.isoformat())
    except (ValueError, OverflowError):
        raise StoreError("recurrence_date_limit", 409)


CREATE_REQUIRED = {
    "task": {"title", "description", "dueDate", "area"},
    "project": {"title", "outcome", "area", "goalId"},
    "goal": {"title", "outcome", "targetDate"},
    "note": {"title", "body", "projectId"},
    "review": {"weekStart", "wins", "obstacles", "nextSteps"},
    "draft": {"kind", "title", "body", "targetId"},
}
TASK_OPTIONAL = {"plannedDate", "priority", "projectId", "goalId", "parentId", "recurrence"}
UPDATABLE = {
    "task": {
        "title",
        "description",
        "dueDate",
        "plannedDate",
        "area",
        "priority",
        "projectId",
        "goalId",
        "parentId",
    },
    "project": {"title", "outcome", "area", "goalId", "status"},
    "goal": {"title", "outcome", "targetDate", "status"},
    "note": {"title", "body", "projectId"},
    "review": {"wins", "obstacles", "nextSteps", "status"},
    "draft": {"title", "body"},
    "target": {"company", "interestLocation", "track", "explorationStage"},
}


def validate_next_action(action):
    required = {"title", "description", "dueDate", "plannedDate", "priority"}
    if not isinstance(action, dict) or set(action) != required:
        raise StoreError("invalid_next_action")
    for key, value in action.items():
        field("task", key, value)


def validate_action(action):
    if not isinstance(action, dict) or not isinstance(action.get("type"), str):
        raise StoreError("invalid_action")
    require_uuid(action.get("idempotency_key"))
    name = action["type"]
    if name == "create_target":
        if set(action) != {
            "type",
            "idempotency_key",
            "company",
            "interestLocation",
            "track",
            "explorationStage",
            "provenance",
            "nextAction",
        }:
            raise StoreError("invalid_action")
        for key in ("company", "interestLocation", "track", "explorationStage", "provenance"):
            field("target", key, action[key])
        validate_next_action(action["nextAction"])
        return "target", "create"
    if name == "set_target_next_action":
        if set(action) != {
            "type",
            "idempotency_key",
            "targetId",
            "expectedVersion",
            "expectedNextActionVersion",
            "nextAction",
        }:
            raise StoreError("invalid_action")
        require_uuid(action["targetId"])
        for key in ("expectedVersion", "expectedNextActionVersion"):
            if type(action[key]) is not int or not 1 <= action[key] < 1000000:
                raise StoreError("invalid_version")
        validate_next_action(action["nextAction"])
        return "target", "next_action"
    for entity in ENTITIES:
        if name == "create_" + entity:
            required = {"type", "idempotency_key"} | CREATE_REQUIRED[entity]
            optional = TASK_OPTIONAL if entity == "task" else set()
            if not required <= set(action) or not set(action) <= required | optional:
                raise StoreError("invalid_action")
            for key in set(action) - {"type", "idempotency_key", "recurrence"}:
                field(entity, key, action[key])
            if action.get("recurrence") is not None:
                validate_recurrence(action["recurrence"])
            return entity, "create"
        identity = entity + "Id"
        if (
            name in ("update_" + entity, "set_" + entity + "_archived")
            or entity == "task"
            and name == "set_task_status"
        ):
            mode = (
                "update"
                if name.startswith("update_")
                else "archive"
                if name.endswith("_archived")
                else "status"
            )
            field_name = {"update": "changes", "archive": "archived", "status": "status"}[mode]
            required = {"type", "idempotency_key", identity, "expectedVersion", field_name}
            if not required <= set(action) or not set(action) <= required | (
                {"advanceRecurrence"} if mode == "status" else set()
            ):
                raise StoreError("invalid_action")
            require_uuid(action[identity])
            if (
                type(action["expectedVersion"]) is not int
                or not 1 <= action["expectedVersion"] < 1000000
            ):
                raise StoreError("invalid_version")
            if mode == "update":
                changes = action["changes"]
                if (
                    not isinstance(changes, dict)
                    or not changes
                    or not set(changes) <= UPDATABLE[entity]
                ):
                    raise StoreError("invalid_changes")
                for key, value in changes.items():
                    field(entity, key, value)
            elif mode == "archive" and type(action["archived"]) is not bool:
                raise StoreError("invalid_archived")
            elif mode == "status":
                field(entity, "status", action["status"])
                if "advanceRecurrence" in action and type(action["advanceRecurrence"]) is not bool:
                    raise StoreError("invalid_recurrence_advance")
                if action.get("advanceRecurrence") and action["status"] != "completed":
                    raise StoreError("invalid_recurrence_advance")
            return entity, mode
    raise StoreError("invalid_action")


def new_record(entity, action, now):
    payload = {key: action[key] for key in CREATE_REQUIRED[entity] if key != "title"}
    if entity == "task":
        payload.update(
            {
                "plannedDate": None,
                "priority": "normal",
                "projectId": None,
                "goalId": None,
                "parentId": None,
                "completedAt": None,
                "recurrence": None,
            }
        )
        payload.update(
            {key: action[key] for key in TASK_OPTIONAL if key in action and key != "recurrence"}
        )
    return {
        "id": str(uuid4()),
        "entity": entity,
        "source": SOURCE,
        "title": action.get("title", "Revisión · " + action.get("weekStart", "")),
        "status": STATUSES[entity][0],
        "archived": False,
        "version": 1,
        "createdAt": now,
        "updatedAt": now,
        **payload,
    }


def make_next(db, record, now):
    spec = record["recurrence"]
    if spec is None:
        raise StoreError("not_recurring", 409)
    number = spec["occurrence"] + 1
    if number > 10000:
        raise StoreError("recurrence_limit", 409)
    if db.execute(
        "SELECT 1 FROM occurrences WHERE series_id=? AND occurrence=?", (spec["seriesId"], number)
    ).fetchone():
        raise StoreError("recurrence_already_advanced", 409)
    series = db.execute("SELECT * FROM series WHERE id=?", (spec["seriesId"],)).fetchone()
    if series is None:
        raise StoreError("invalid_stored_series", 503)
    original = stored_json(series["template"])
    next_record = dict(record)
    next_record.update(
        id=str(uuid4()),
        status="pending",
        archived=False,
        version=1,
        createdAt=now,
        updatedAt=now,
        completedAt=None,
        recurrence={**spec, "occurrence": number},
    )
    next_anchor = date.fromisoformat(occurrence_date(spec, number))
    anchor = date.fromisoformat(spec["anchorDate"])
    for key in ("dueDate", "plannedDate"):
        next_record[key] = (
            civil((next_anchor + (date.fromisoformat(original[key]) - anchor)).isoformat())
            if original[key] is not None
            else None
        )
    validate_links(db, next_record)
    save_record(db, next_record, new=True)
    db.execute(
        "INSERT INTO occurrences VALUES(?,?,?)", (spec["seriesId"], number, next_record["id"])
    )
    return next_record


def validate_descendant_depth(db, identity):
    """A parent move must preserve depth for its whole existing subtree."""
    queue, seen = [identity], set()
    while queue:
        parent = queue.pop()
        if parent in seen or len(seen) > MAX_OBJECTS:
            raise StoreError("task_cycle", 409)
        seen.add(parent)
        for row in db.execute("SELECT task_id FROM task_links WHERE parent_id=?", (parent,)):
            child = get_record(db, "task", row[0])
            validate_links(db, child)
            queue.append(child["id"])


def mutate(db, action):
    # Public nonces are UUID4; internal child nonces never enter this API.
    if not isinstance(action, dict):
        raise StoreError("invalid_action")
    identity = require_uuid(action.get("idempotency_key"))
    payload_hash = fingerprint(action)
    db.execute("BEGIN IMMEDIATE")
    try:
        old = db.execute("SELECT * FROM receipts WHERE request_id=?", (identity,)).fetchone()
        if old:
            if old["payload_hash"] != payload_hash:
                raise StoreError("request_conflict", 409)
            response = stored_json(old["response"])
            return {**response, "status": 200, "outcome": "duplicate"}
        entity, mode = validate_action(action)
        if entity == "target":
            return mutate_target(db, action, mode, identity, payload_hash)
        if db.execute("SELECT count(*) FROM receipts").fetchone()[0] >= MAX_RECEIPTS:
            raise StoreError("receipt_capacity", 409)
        now = instant()
        next_record = None
        if mode == "create":
            record = new_record(entity, action, now)
            validate_links(db, record)
            if entity == "task" and action.get("recurrence") is not None:
                spec = action["recurrence"]
                if spec["anchorDate"] not in (record["dueDate"], record["plannedDate"]):
                    raise StoreError("recurrence_anchor_mismatch")
                series_id = str(uuid4())
                record["recurrence"] = {**spec, "seriesId": series_id, "occurrence": 0}
                db.execute(
                    "INSERT INTO series VALUES(?,?,?,?,?)",
                    (
                        series_id,
                        spec["frequency"],
                        spec["interval"],
                        spec["anchorDate"],
                        encoded(
                            {"dueDate": record["dueDate"], "plannedDate": record["plannedDate"]}
                        ).decode(),
                    ),
                )
            save_record(db, record, new=True)
            if entity == "task" and record["recurrence"]:
                db.execute(
                    "INSERT INTO occurrences VALUES(?,?,?)",
                    (record["recurrence"]["seriesId"], 0, record["id"]),
                )
            if entity == "review":
                if db.execute(
                    "SELECT 1 FROM review_keys WHERE week_start=?", (record["weekStart"],)
                ).fetchone():
                    raise StoreError("review_week_exists", 409)
                db.execute(
                    "INSERT INTO review_keys VALUES(?,?)", (record["weekStart"], record["id"])
                )
        else:
            record = get_record(db, entity, action[entity + "Id"])
            if record["version"] != action["expectedVersion"]:
                raise StoreError("version_conflict", 409)
            if now < record["updatedAt"]:
                raise StoreError("clock_moved_backwards", 503)
            if mode == "update":
                record.update(action["changes"])
            elif mode == "archive":
                if action["archived"] and entity in ("task", "project", "goal"):
                    # Archived parents would make live references ambiguous.
                    key = {"task": "parentId", "project": "projectId", "goal": "goalId"}[entity]
                    if db.execute(
                        "SELECT count(*) FROM objects WHERE archived=0 AND id!=? AND json_extract(payload,?)=?",
                        (record["id"], "$." + key, record["id"]),
                    ).fetchone()[0]:
                        raise StoreError("active_dependents", 409)
                record["archived"] = action["archived"]
            else:
                if record["archived"]:
                    raise StoreError("task_archived", 409)
                if record["status"] == "completed" and action.get("advanceRecurrence"):
                    raise StoreError("already_completed", 409)
                if (
                    record["status"] == "completed"
                    and action["status"] != "completed"
                    and record["recurrence"]
                    and db.execute(
                        "SELECT 1 FROM occurrences WHERE series_id=? AND occurrence>?",
                        (record["recurrence"]["seriesId"], record["recurrence"]["occurrence"]),
                    ).fetchone()
                ):
                    raise StoreError("recurrence_already_advanced", 409)
                record["status"] = action["status"]
                record["completedAt"] = (
                    (record["completedAt"] or now) if record["status"] == "completed" else None
                )
            record["version"] += 1
            record["updatedAt"] = now
            validate_links(db, record)
            if entity == "project" and "area" in action.get("changes", {}):
                if db.execute(
                    "SELECT count(*) FROM objects WHERE entity='task' AND json_extract(payload,'$.projectId')=? AND json_extract(payload,'$.area')!=?",
                    (record["id"], record["area"]),
                ).fetchone()[0]:
                    raise StoreError("project_area_mismatch", 409)
            save_record(db, record)
            if entity == "task" and "parentId" in action.get("changes", {}):
                validate_descendant_depth(db, record["id"])
            if mode == "status" and action.get("advanceRecurrence"):
                next_record = make_next(db, record, now)
        receipt = {
            "id": identity,
            "entity": entity,
            "entityId": record["id"],
            "operation": action["type"],
            "version": record["version"],
            "savedAt": now,
            "nextTaskId": next_record["id"] if next_record else None,
        }
        response = {
            "status": 201 if mode == "create" else 200,
            "outcome": "ok",
            "receipt": receipt,
            "record": record,
            "nextTask": next_record,
        }
        if entity == "task":
            # A task bound as a target's canonical action stays personal.
            if (
                record["area"] != "personal"
                and db.execute(
                    "SELECT 1 FROM target_links WHERE task_id=?", (record["id"],)
                ).fetchone()
            ):
                raise StoreError("target_next_action_area", 409)
            response["task"] = record
        db.execute(
            "INSERT INTO receipts VALUES(?,?,?,?)",
            (identity, payload_hash, encoded(response).decode(), record["id"]),
        )
        revision = int(db.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0])
        if revision >= 999999999:
            raise StoreError("revision_capacity", 409)
        db.execute("UPDATE metadata SET value=? WHERE key='revision'", (str(revision + 1),))
        if (
            db.execute("PRAGMA page_count").fetchone()[0]
            * db.execute("PRAGMA page_size").fetchone()[0]
            > MAX_BACKUP
        ):
            raise StoreError("storage_capacity", 409)
        db.commit()
        return response
    finally:
        if db.in_transaction:
            db.rollback()


FILTERS = {
    "archived",
    "status",
    "area",
    "projectId",
    "goalId",
    "parentId",
    "priority",
    "plannedDate",
    "plannedFrom",
    "plannedTo",
    "dueFrom",
    "dueTo",
    "calendarMonth",
    "q",
    "weekStart",
    "kind",
    "entity",
    "track",
    "explorationStage",
}
FILTERS_BY_ENTITY = {
    "task": {
        "area",
        "projectId",
        "goalId",
        "parentId",
        "priority",
        "plannedDate",
        "plannedFrom",
        "plannedTo",
        "dueFrom",
        "dueTo",
        "calendarMonth",
    },
    "project": {"area", "goalId"},
    "goal": set(),
    "note": {"projectId", "area"},
    "review": {"weekStart"},
    "draft": {"kind", "area"},
    "target": {"track", "explorationStage"},
}


def query_parts(filters, entity=None):
    if not isinstance(filters, dict) or not set(filters) <= FILTERS:
        raise StoreError("invalid_filters")
    allowed = {"archived", "status", "q"} | FILTERS_BY_ENTITY[entity] if entity else FILTERS
    if not set(filters) <= allowed:
        raise StoreError("invalid_filters")
    where, values = [], []
    if entity:
        where.append("entity=?")
        values.append(entity)
    for key, value in filters.items():
        if key == "q":
            text(value, 200, empty=True)
            if value:
                where.append("instr(search_text,?)>0")
                values.append(normalized(value))
        elif key == "archived":
            if type(value) is not bool:
                raise StoreError("invalid_filters")
            where.append("archived=?")
            values.append(int(value))
        elif key == "area" and entity in ("note", "draft"):
            if value not in AREAS:
                raise StoreError("invalid_filters")
            if entity == "note":
                relation = "parent.id=json_extract(objects.payload,'$.projectId') AND parent.entity='project'"
            else:
                relation = (
                    "parent.id=json_extract(objects.payload,'$.targetId') "
                    "AND parent.entity=json_extract(objects.payload,'$.kind') "
                    "AND (parent.entity='project' OR "
                    "(parent.entity='task' AND parent.status IN ('pending','in_progress')))"
                )
            where.append(
                "EXISTS (SELECT 1 FROM objects AS parent WHERE "
                + relation
                + " AND parent.archived=0 AND json_extract(parent.payload,'$.area')=?)"
            )
            values.append(value)
        elif key == "calendarMonth":
            if (
                entity != "task"
                or not isinstance(value, str)
                or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", value)
            ):
                raise StoreError("invalid_filters")
            civil(value + "-01")
            where.append(
                "(substr(json_extract(payload,'$.plannedDate'),1,7)=? OR "
                "substr(json_extract(payload,'$.dueDate'),1,7)=?)"
            )
            values.extend((value, value))
        elif key in ("status", "entity"):
            allowed_values = (
                ENTITIES
                if key == "entity"
                else (
                    set(STATUSES[entity]) | ({"open"} if entity == "task" else set())
                    if entity
                    else set(sum((list(v) for v in STATUSES.values()), []))
                )
            )
            if not isinstance(value, str) or value not in allowed_values:
                raise StoreError("invalid_filters")
            if key == "status" and value == "open":
                if entity != "task":
                    raise StoreError("invalid_filters")
                where.append("status IN ('pending','in_progress')")
            else:
                where.append(key + "=?")
                values.append(value)
        else:
            target = key
            operator = "="
            if key in ("plannedFrom", "plannedTo", "dueFrom", "dueTo"):
                target = "plannedDate" if key.startswith("planned") else "dueDate"
                operator = ">=" if key.endswith("From") else "<="
            if target.endswith("Id"):
                if value is not None:
                    require_uuid(value)
            elif target in ("plannedDate", "dueDate", "weekStart"):
                civil(value)
                if value is None and key != "plannedDate":
                    raise StoreError("invalid_filters")
            elif (
                target == "area"
                and value not in AREAS
                or target == "priority"
                and value not in PRIORITIES
                or target == "kind"
                and value not in DRAFT_KINDS
            ):
                raise StoreError("invalid_filters")
            if (
                target == "track"
                and value not in TRACKS
                or target == "explorationStage"
                and value not in STAGES
            ):
                raise StoreError("invalid_filters")
            where.append(
                "json_extract(payload,?) " + ("IS NULL" if value is None else operator + " ?")
            )
            values.append("$." + target)
            if value is not None:
                values.append(value)
    for lo, hi in (("plannedFrom", "plannedTo"), ("dueFrom", "dueTo")):
        if lo in filters and hi in filters and filters[lo] > filters[hi]:
            raise StoreError("invalid_date_range")
    return " AND ".join(where) or "1", values


def cursor_encode(body):
    raw = encoded(body)
    return (
        base64.urlsafe_b64encode(
            encoded(
                {"v": body, "h": hashlib.sha256(b"grove-workspace-page-v3\0" + raw).hexdigest()}
            )
        )
        .decode()
        .rstrip("=")
    )


def cursor_decode(value, query, revision, total, limit):
    if (
        not isinstance(value, str)
        or len(value) > 1024
        or not re.fullmatch(r"[A-Za-z0-9_-]+", value)
    ):
        raise StoreError("invalid_cursor")
    try:
        packed = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        body = packed["v"]
        if (
            set(packed) != {"v", "h"}
            or set(body) != {"query", "revision", "offset", "limit"}
            or cursor_encode(body) != value
        ):
            raise ValueError()
        if (
            body["query"] != query
            or body["limit"] != limit
            or type(body["revision"]) is not int
            or type(body["offset"]) is not int
            or body["offset"] <= 0
            or body["offset"] % limit
        ):
            raise ValueError()
        if body["revision"] != revision:
            raise StoreError("stale_cursor", 409)
        if body["offset"] >= total:
            raise ValueError()
        return body["offset"]
    except StoreError:
        raise
    except (ValueError, KeyError, TypeError, UnicodeError):
        raise StoreError("invalid_cursor")


def page(db, action, search=False):
    if not isinstance(action, dict) or not set(action) <= (
        {"q", "limit", "cursor", "filters"} if search else {"view", "limit", "cursor", "filters"}
    ):
        raise StoreError("invalid_request")
    view = "search" if search else action.get("view", "tasks")
    if not search and view not in VIEWS:
        raise StoreError("invalid_view")
    limit = action.get("limit", 50)
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE:
        raise StoreError("invalid_limit")
    filters = (
        dict(action.get("filters", {})) if isinstance(action.get("filters", {}), dict) else None
    )
    if search:
        if "q" not in action or filters is None or "q" in filters:
            raise StoreError("invalid_request")
        text(action["q"], 200)
        filters["q"] = action["q"]
    where, values = query_parts(filters, None if search else VIEWS[view])
    revision = int(db.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()[0])
    total = db.execute("SELECT count(*) FROM objects WHERE " + where, values).fetchone()[0]
    query = fingerprint({"view": view, "filters": filters})
    offset = (
        cursor_decode(action["cursor"], query, revision, total, limit)
        if action.get("cursor") is not None
        else 0
    )
    order = "archived ASC,created_at DESC,id ASC"
    order_values = ()
    if "calendarMonth" in filters:
        # Use the earliest date inside this month, including tasks spanning two months.
        def month_date(field):
            date_value = "json_extract(payload,'$." + field + "')"
            return (
                "CASE WHEN substr(" + date_value + ",1,7)=? THEN " + date_value + " ELSE '9999' END"
            )

        order = "min(" + month_date("plannedDate") + "," + month_date("dueDate") + "), " + order
        order_values = (filters["calendarMonth"], filters["calendarMonth"])
    rows = db.execute(
        "SELECT * FROM objects WHERE " + where + " ORDER BY " + order + " LIMIT ? OFFSET ?",
        (*values, *order_values, limit, offset),
    )
    items = [validate_target_realm(db, record_row(row)) for row in rows]
    counts = {
        row[0]: row[1]
        for row in db.execute(
            "SELECT status,count(*) FROM objects WHERE " + where + " GROUP BY status", values
        )
    }
    next_cursor = (
        cursor_encode(
            {"query": query, "revision": revision, "offset": offset + limit, "limit": limit}
        )
        if offset + limit < total
        else None
    )
    return {
        "schema": SCHEMA,
        "source": SOURCE,
        "view": view,
        "items": items,
        "total": total,
        "limit": limit,
        "nextCursor": next_cursor,
        "revision": revision,
        "counts": counts,
    }


INSIGHT_ZONE = "America/Mazatlan"
INSIGHT_WEEKS = 8
INSIGHT_PROJECTS = 6
# Twelve local weeks of completions by day (Monday first), for the consistency grid.
INSIGHT_DAY_WEEKS = 12
INSIGHT_AREAS = ("personal", "studies", "studio")


def insights(db, action):
    """Aggregates for the visual home: counts only, plus active project names.

    The week runs Monday to Sunday around the civil date the caller sends.
    Completions are bucketed by their local (America/Mazatlan) civil week.
    Archived tasks are left out, except completions, which stay counted.
    """
    if (
        not isinstance(action, dict)
        or set(action) != {"view", "today"}
        or action["view"] != "insights"
        or civil(action["today"]) is None
    ):
        raise StoreError("invalid_request")
    from zoneinfo import ZoneInfo

    zone = ZoneInfo(INSIGHT_ZONE)
    today = date.fromisoformat(action["today"])
    start = today - timedelta(days=today.weekday())
    days = [(start + timedelta(days=i)).isoformat() for i in range(7)]
    planned = "json_extract(payload,'$.plannedDate')"
    due = "json_extract(payload,'$.dueDate')"
    week = {
        day: {"date": day, "planned": 0, "plannedCompleted": 0, "due": 0, "dueOpen": 0}
        for day in days
    }
    for day, total, done in db.execute(
        "SELECT "
        + planned
        + ",count(*),sum(status='completed') FROM objects WHERE entity='task' AND archived=0 AND "
        + planned
        + " BETWEEN ? AND ? GROUP BY 1",
        (days[0], days[-1]),
    ):
        week[day].update(planned=total, plannedCompleted=done)
    for day, total, open_count in db.execute(
        "SELECT "
        + due
        + ",count(*),sum(status!='completed') FROM objects WHERE entity='task' AND archived=0 AND "
        + due
        + " BETWEEN ? AND ? GROUP BY 1",
        (days[0], days[-1]),
    ):
        week[day].update(due=total, dueOpen=open_count)
    open_where = "entity='task' AND archived=0 AND status!='completed'"
    one = lambda sql, values=(): db.execute(sql, values).fetchone()[0]
    tasks = {
        "open": one("SELECT count(*) FROM objects WHERE " + open_where),
        "overdue": one(
            "SELECT count(*) FROM objects WHERE " + open_where + " AND " + due + " < ?",
            (today.isoformat(),),
        ),
        "today": one(
            "SELECT count(*) FROM objects WHERE "
            + open_where
            + " AND ("
            + planned
            + "=? OR "
            + due
            + "=?)",
            (today.isoformat(), today.isoformat()),
        ),
        "unplanned": one(
            "SELECT count(*) FROM objects WHERE " + open_where + " AND " + planned + " IS NULL"
        ),
    }
    first = start - timedelta(weeks=INSIGHT_WEEKS - 1)
    buckets = {(first + timedelta(weeks=i)).isoformat(): 0 for i in range(INSIGHT_WEEKS)}
    first_day = start - timedelta(weeks=INSIGHT_DAY_WEEKS - 1)
    by_day = {(first_day + timedelta(days=i)).isoformat(): 0 for i in range(INSIGHT_DAY_WEEKS * 7)}
    # A UTC day of margin on each side; the local week (or day) decides the bucket.
    lower = (min(first, first_day) - timedelta(days=1)).isoformat()
    for (stamp,) in db.execute(
        "SELECT json_extract(payload,'$.completedAt') FROM objects WHERE entity='task' AND status='completed' AND json_extract(payload,'$.completedAt') >= ?",
        (lower,),
    ):
        local = datetime.fromisoformat(timestamp(stamp)[:-1] + "+00:00").astimezone(zone).date()
        key = (local - timedelta(days=local.weekday())).isoformat()
        if key in buckets:
            buckets[key] += 1
        if local.isoformat() in by_day:
            by_day[local.isoformat()] += 1
    open_by_area = {area: 0 for area in INSIGHT_AREAS}
    for area, total in db.execute(
        "SELECT json_extract(payload,'$.area'),count(*) FROM objects WHERE "
        + open_where
        + " GROUP BY 1"
    ):
        if area in open_by_area:
            open_by_area[area] = total
    projects = []
    rows = db.execute(
        "SELECT p.id,p.title,json_extract(p.payload,'$.area'),count(t.id),coalesce(sum(t.status='completed'),0),"
        "coalesce(sum(t.status!='completed' AND json_extract(t.payload,'$.dueDate') < ?),0),max(p.updated_at,coalesce(max(t.updated_at),'')) "
        "FROM objects p LEFT JOIN objects t ON t.entity='task' AND t.archived=0 AND json_extract(t.payload,'$.projectId')=p.id "
        "WHERE p.entity='project' AND p.archived=0 AND p.status='active' GROUP BY p.id ORDER BY 7 DESC,p.id LIMIT ?",
        (today.isoformat(), INSIGHT_PROJECTS),
    )
    for identity, title, area, total, done, late, _activity in rows:
        projects.append(
            {
                "id": identity,
                "title": title,
                "area": area,
                "tasks": total,
                "completed": done,
                "overdue": late,
            }
        )
    active = one(
        "SELECT count(*) FROM objects WHERE entity='project' AND archived=0 AND status='active'"
    )
    return {
        "schema": SCHEMA,
        "source": SOURCE,
        "view": "insights",
        "today": today.isoformat(),
        "zone": INSIGHT_ZONE,
        "revision": int(business_metadata(db)["revision"]),
        "week": {"start": days[0], "days": [week[d] for d in days]},
        "tasks": tasks,
        "completedByWeek": [{"weekStart": k, "count": v} for k, v in buckets.items()],
        "completedByDay": [{"date": k, "count": v} for k, v in by_day.items()],
        "openByArea": open_by_area,
        "projects": {"total": active, "items": projects},
    }


def dashboard(db, action):
    if (
        not isinstance(action, dict)
        or set(action) != {"view", "today"}
        or action["view"] != "dashboard"
        or civil(action["today"]) is None
    ):
        raise StoreError("invalid_request")
    today = action["today"]
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    week = (
        date.fromisoformat(today) - timedelta(days=date.fromisoformat(today).weekday())
    ).isoformat()

    def preview(view, filters):
        return page(db, {"view": view, "filters": filters, "limit": 5})

    taskfilter = {"archived": False, "status": "open"}
    totals = {
        entity + "s": db.execute(
            "SELECT count(*) FROM objects WHERE entity=? AND archived=0", (entity,)
        ).fetchone()[0]
        for entity in ENTITIES
    }
    totals["openTasks"] = db.execute(
        "SELECT count(*) FROM objects WHERE entity='task' AND archived=0 AND status!='completed'"
    ).fetchone()[0]
    # Open task queries use an explicit allowed internal status predicate rather
    # than fetching/truncating all tasks in a controller.
    result = {
        "schema": SCHEMA,
        "source": SOURCE,
        "today": today,
        "revision": int(business_metadata(db)["revision"]),
        "totals": totals,
        "todayTasks": preview("tasks", {**taskfilter, "plannedDate": today}),
        "overdueTasks": preview("tasks", {**taskfilter, "dueTo": yesterday}),
        "upcomingTasks": preview("tasks", {**taskfilter, "plannedFrom": today}),
        "unplannedTasks": preview("tasks", {**taskfilter, "plannedDate": None}),
        "activeProjects": preview("projects", {"archived": False, "status": "active"}),
        "activeGoals": preview("goals", {"archived": False, "status": "active"}),
        "recentNotes": preview("notes", {"archived": False}),
        "weekReview": preview("reviews", {"archived": False, "weekStart": week}),
    }
    return result


def full_state(db):
    records = [
        validate_target_realm(db, record_row(row))
        for row in db.execute("SELECT * FROM objects ORDER BY id")
    ]
    receipts = [dict(row) for row in db.execute("SELECT * FROM receipts ORDER BY request_id")]
    if len(records) > MAX_OBJECTS or len(receipts) > MAX_RECEIPTS:
        raise StoreError("store_capacity", 503)
    by_id = {r["id"]: r for r in records}
    links = [dict(row) for row in db.execute("SELECT * FROM task_links ORDER BY task_id")]
    expected_links = [
        {
            "task_id": r["id"],
            "project_id": r["projectId"],
            "goal_id": r["goalId"],
            "parent_id": r["parentId"],
        }
        for r in records
        if r["entity"] == "task"
    ]
    if links != expected_links:
        raise StoreError("invalid_stored_links", 503)
    for record in records:
        validate_links(db, record)
    series = [dict(row) for row in db.execute("SELECT * FROM series ORDER BY id")]
    series_by_id = {r["id"]: r for r in series}
    occurrences = [
        dict(row) for row in db.execute("SELECT * FROM occurrences ORDER BY series_id,occurrence")
    ]
    expected_occurrences = []
    for r in records:
        if r["entity"] == "task" and r["recurrence"]:
            spec = r["recurrence"]
            s = series_by_id.get(spec["seriesId"])
            if s is None or (s["frequency"], s["interval"], s["anchor_date"]) != (
                spec["frequency"],
                spec["interval"],
                spec["anchorDate"],
            ):
                raise StoreError("invalid_stored_series", 503)
            expected_occurrences.append(
                {
                    "series_id": spec["seriesId"],
                    "occurrence": spec["occurrence"],
                    "task_id": r["id"],
                }
            )
    if occurrences != sorted(
        expected_occurrences, key=lambda r: (r["series_id"], r["occurrence"])
    ) or set(series_by_id) != {r["series_id"] for r in occurrences}:
        raise StoreError("invalid_stored_series", 503)
    for s in series:
        require_uuid(s["id"])
        validate_recurrence(
            {"frequency": s["frequency"], "interval": s["interval"], "anchorDate": s["anchor_date"]}
        )
        template = stored_json(s["template"])
        if (
            not isinstance(template, dict)
            or set(template) != {"dueDate", "plannedDate"}
            or s["anchor_date"] not in template.values()
        ):
            raise StoreError("invalid_stored_series", 503)
        for value in template.values():
            civil(value)
        numbers = [r["occurrence"] for r in occurrences if r["series_id"] == s["id"]]
        if numbers != list(range(len(numbers))):
            raise StoreError("invalid_stored_series", 503)
        for occurrence in (
            r
            for r in occurrences
            if r["series_id"] == s["id"] and r["occurrence"] < len(numbers) - 1
        ):
            if by_id[occurrence["task_id"]]["status"] != "completed":
                raise StoreError("invalid_stored_series", 503)
    reviews = [dict(row) for row in db.execute("SELECT * FROM review_keys ORDER BY week_start")]
    if reviews != sorted(
        (
            {"week_start": r["weekStart"], "review_id": r["id"]}
            for r in records
            if r["entity"] == "review"
        ),
        key=lambda r: r["week_start"],
    ):
        raise StoreError("invalid_stored_reviews", 503)
    targets = [dict(row) for row in db.execute("SELECT * FROM target_links ORDER BY target_id")]
    expected_targets = [
        {
            "target_id": r["id"],
            "target_entity": "target",
            "task_id": r["nextActionTaskId"],
            "task_entity": "task",
        }
        for r in records
        if r["entity"] == "target"
    ]
    if targets != expected_targets or db.execute("PRAGMA foreign_key_check").fetchall():
        raise StoreError("invalid_stored_target_links", 503)
    compound = [
        dict(row) for row in db.execute("SELECT * FROM compound_requests ORDER BY parent_nonce")
    ]
    compounds = {row["parent_nonce"]: row for row in compound}
    children = {}
    by_nonce = {row["request_id"]: row for row in receipts}
    for row in compound:
        parent = require_uuid(row["parent_nonce"])
        command = stored_json(row["command"])
        entity, mode = validate_action(command)
        if (
            entity != "target"
            or mode not in ("create", "next_action")
            or command["idempotency_key"] != parent
            or row["child_nonce"] != child_nonce(parent)
            or row["child_nonce"] in children
        ):
            raise StoreError("invalid_stored_compound", 503)
        parent_row, child_row = by_nonce.get(parent), by_nonce.get(row["child_nonce"])
        if (
            parent_row is None
            or child_row is None
            or parent_row["payload_hash"] != fingerprint(command)
            or child_row["payload_hash"] != fingerprint(child_command(command))
        ):
            raise StoreError("invalid_stored_compound", 503)
        parent_response, child_response = (
            stored_json(parent_row["response"]),
            stored_json(child_row["response"]),
        )
        if (
            parent_response.get("nextTask") != child_response.get("record")
            or child_response.get("receipt", {}).get("operation") != "create_task"
        ):
            raise StoreError("invalid_stored_compound", 503)
        task, target = child_response["record"], parent_response.get("record", {})
        validate_record(task)
        validate_record(target)
        if (
            task["entity"] != "task"
            or target["entity"] != "target"
            or target["nextActionTaskId"] != task["id"]
            or task["area"] != "personal"
            or task["recurrence"] is not None
            or any(task[key] is not None for key in ("projectId", "goalId", "parentId"))
            or any(task[key] != value for key, value in command["nextAction"].items())
            or child_response["receipt"]["savedAt"] != parent_response["receipt"]["savedAt"]
        ):
            raise StoreError("invalid_stored_compound", 503)
        if (
            mode == "create"
            and any(
                target[key] != command[key]
                for key in (
                    "company",
                    "interestLocation",
                    "track",
                    "explorationStage",
                    "provenance",
                )
            )
            or mode == "next_action"
            and (
                target["id"] != command["targetId"]
                or target["version"] != command["expectedVersion"] + 1
            )
        ):
            raise StoreError("invalid_stored_compound", 503)
        children[row["child_nonce"]] = parent
    history = {r["id"]: [] for r in records}
    for row in receipts:
        if row["request_id"] not in children:
            require_uuid(row["request_id"])
        if not re.fullmatch(r"[0-9a-f]{64}", row["payload_hash"]):
            raise StoreError("invalid_stored_receipt", 503)
        response = stored_json(row["response"])
        if not isinstance(response, dict):
            raise StoreError("invalid_stored_receipt", 503)
        snap, receipt = response.get("record"), response.get("receipt")
        if not isinstance(snap, dict) or not isinstance(receipt, dict):
            raise StoreError("invalid_stored_receipt", 503)
        validate_record(snap)
        validate_target_realm(db, snap)
        entity = snap["entity"]
        required = {"status", "outcome", "receipt", "record", "nextTask"} | (
            {"task"} if entity == "task" else set()
        )
        receipt_fields = {
            "id",
            "entity",
            "entityId",
            "operation",
            "version",
            "savedAt",
            "nextTaskId",
        }
        operations = (
            {"create_" + entity, "update_" + entity, "set_" + entity + "_archived"}
            | ({"set_task_status"} if entity == "task" else set())
            | ({"set_target_next_action"} if entity == "target" else set())
        )
        current = by_id.get(row["entity_id"])
        if (
            set(response) != required
            or set(receipt) != receipt_fields
            or current is None
            or snap["id"] != row["entity_id"]
            or receipt["id"] != row["request_id"]
            or receipt["entity"] != entity
            or receipt["entityId"] != snap["id"]
            or receipt["version"] != snap["version"]
            or receipt["version"] > current["version"]
            or receipt["operation"] not in operations
            or response["outcome"] != "ok"
            or response["status"] != (201 if receipt["operation"] == "create_" + entity else 200)
            or receipt["savedAt"] != snap["updatedAt"]
            or (receipt["operation"] == "create_" + entity) != (snap["version"] == 1)
            or entity == "task"
            and response["task"] != snap
        ):
            raise StoreError("invalid_stored_receipt", 503)
        following = response["nextTask"]
        if following is not None:
            validate_record(following)
            if (
                following["id"] not in by_id
                or receipt["nextTaskId"] != following["id"]
                or following["entity"] != "task"
                or following["status"] != "pending"
                or following["version"] != 1
                or following["createdAt"] != receipt["savedAt"]
            ):
                raise StoreError("invalid_stored_receipt", 503)
            if entity == "target":
                if (
                    receipt["operation"] not in ("create_target", "set_target_next_action")
                    or row["request_id"] not in compounds
                    or snap["nextActionTaskId"] != following["id"]
                ):
                    raise StoreError("invalid_stored_compound", 503)
            elif (
                receipt["operation"] != "set_task_status"
                or entity != "task"
                or snap["status"] != "completed"
                or not snap["recurrence"]
                or not following["recurrence"]
                or following["recurrence"]["seriesId"] != snap["recurrence"]["seriesId"]
                or following["recurrence"]["occurrence"] != snap["recurrence"]["occurrence"] + 1
            ):
                raise StoreError("invalid_stored_receipt", 503)
            if entity == "task":
                history[following["id"]].append(following)
        elif (
            receipt["nextTaskId"] is not None
            or entity == "target"
            and receipt["operation"] in ("create_target", "set_target_next_action")
        ):
            raise StoreError("invalid_stored_receipt", 503)
        history[snap["id"]].append(snap)
    for record in records:
        snapshots = sorted(history[record["id"]], key=lambda value: value["version"])
        if (
            [value["version"] for value in snapshots] != list(range(1, record["version"] + 1))
            or snapshots[-1] != record
            or any(
                a["createdAt"] != b["createdAt"] or a["updatedAt"] > b["updatedAt"]
                for a, b in zip(snapshots, snapshots[1:])
            )
        ):
            raise StoreError("invalid_stored_history", 503)
    if int(business_metadata(db)["revision"]) != len(receipts):
        raise StoreError("invalid_stored_revision", 503)
    return {
        "schema": SCHEMA,
        "source": SOURCE,
        "metadata": business_metadata(db),
        "records": records,
        "links": links,
        "targetLinks": targets,
        "compoundRequests": compound,
        "series": series,
        "occurrences": occurrences,
        "reviews": reviews,
        "receipts": receipts,
    }


def backup(root, db):
    backups = secure_path(root / "backups", directory=True)
    if len(list(backups.iterdir())) >= MAX_BACKUPS * 2:
        raise StoreError("backup_capacity", 409)
    before = full_state(db)
    archive = backups / ("personal-workspace-" + uuid4().hex + ".sqlite")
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
    if operation not in ("init", "read", "get", "write", "search", "backup", "snapshot"):
        raise StoreError("unknown_operation")
    if operation in ("init", "backup", "snapshot") and action is not None:
        raise StoreError("invalid_request")
    if operation == "init":
        return initialize(Path(root), binding=binding)
    with (
        locked(Path(root), readonly=operation not in ("write", "backup")) as root,
        connect(root, readonly=operation != "write", binding=binding) as db,
    ):
        if operation == "read":
            if isinstance(action, dict) and action.get("view") == "target_context":
                return target_context(db, action)
            if isinstance(action, dict) and action.get("view") == "insights":
                return insights(db, action)
            result = (
                dashboard(db, action)
                if isinstance(action, dict) and action.get("view") == "dashboard"
                else page(db, action if action is not None else {})
            )
            return {**result, "tasks": result["items"]} if action is None else result
        if operation == "search":
            return page(db, action, search=True)
        if operation == "get":
            if isinstance(action, dict) and set(action) == {"taskId"}:
                record = get_record(db, "task", action["taskId"])
                return {"status": 200, "record": record, "task": record}
            if not isinstance(action, dict) or set(action) != {"entity", "id"}:
                raise StoreError("invalid_request")
            record = get_record(db, action["entity"], action["id"])
            return (
                {
                    "status": 200,
                    "record": record,
                    "nextActionTask": get_record(db, "task", record["nextActionTaskId"]),
                    "revision": int(business_metadata(db)["revision"]),
                }
                if record["entity"] == "target"
                else {"status": 200, "record": record}
            )
        if operation == "backup":
            return backup(root, db)
        if operation == "snapshot":
            return full_state(db)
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


def child_nonce(parent):
    return str(uuid5(CHILD_NAMESPACE, require_uuid(parent) + ':canonical-next-action'))


def child_command(command):
    return {
        "type": "create_task",
        "idempotency_key": child_nonce(command["idempotency_key"]),
        "area": "personal",
        **command["nextAction"],
    }


def insert_response(
    db, identity, command_hash, entity, record, now, operation, *, next_record=None, created=False
):
    receipt = {
        "id": identity,
        "entity": entity,
        "entityId": record["id"],
        "operation": operation,
        "version": record["version"],
        "savedAt": now,
        "nextTaskId": next_record["id"] if next_record else None,
    }
    response = {
        "status": 201 if created else 200,
        "outcome": "ok",
        "receipt": receipt,
        "record": record,
        "nextTask": next_record,
    }
    if entity == "task":
        response["task"] = record
    db.execute(
        "INSERT INTO receipts VALUES(?,?,?,?)",
        (identity, command_hash, encoded(response).decode(), record["id"]),
    )
    return response


def mutate_target(db, action, mode, identity, payload_hash):
    """Called only inside mutate's one BEGIN IMMEDIATE transaction.

    A reserved child receipt describes the canonical task creation. The parent
    receipt retains the complete command fingerprint; both commit or roll back.
    """
    now = instant()
    count = 2 if mode in ("create", "next_action") else 1
    if db.execute("SELECT count(*) FROM receipts").fetchone()[0] + count > MAX_RECEIPTS:
        raise StoreError("receipt_capacity", 409)
    next_record = None
    if mode == "create":
        realm = stored_json(
            db.execute("SELECT value FROM metadata WHERE key='binding'").fetchone()[0]
        )["realm"]
        if action["provenance"]["kind"] != ("user_input" if realm == "owner" else "example"):
            raise StoreError("provenance_realm_mismatch", 403)
        record = {
            "id": str(uuid4()),
            "entity": "target",
            "source": SOURCE,
            "title": action["company"],
            "status": action["explorationStage"],
            "archived": False,
            "version": 1,
            "createdAt": now,
            "updatedAt": now,
            **{
                key: action[key]
                for key in (
                    "company",
                    "interestLocation",
                    "track",
                    "explorationStage",
                    "provenance",
                )
            },
        }
    else:
        record = get_record(db, "target", action["targetId"])
        if record["version"] != action["expectedVersion"]:
            raise StoreError("version_conflict", 409)
        if now < record["updatedAt"]:
            raise StoreError("clock_moved_backwards", 503)
        previous_task = get_record(db, "task", record["nextActionTaskId"])
        if mode == "next_action":
            if record["archived"]:
                raise StoreError("target_archived", 409)
            if previous_task["version"] != action["expectedNextActionVersion"]:
                raise StoreError("version_conflict", 409)
            if not previous_task["archived"] and previous_task["status"] != "completed":
                raise StoreError("next_action_still_open", 409)
        elif mode == "archive":
            if (
                action["archived"]
                and not previous_task["archived"]
                and previous_task["status"] != "completed"
            ):
                raise StoreError("next_action_still_open", 409)
            record["archived"] = action["archived"]
        elif mode == "update":
            if record["archived"]:
                raise StoreError("target_archived", 409)
            record.update(action["changes"])
            record["title"], record["status"] = record["company"], record["explorationStage"]
        else:
            raise StoreError("invalid_action")
        record["version"] += 1
        record["updatedAt"] = now
    if mode in ("create", "next_action"):
        child = child_command(action)
        nonce = child["idempotency_key"]
        if db.execute("SELECT 1 FROM receipts WHERE request_id=?", (nonce,)).fetchone():
            raise StoreError("reserved_nonce_conflict", 409)
        next_record = new_record("task", child, now)
        validate_links(db, next_record)
        save_record(db, next_record, new=True)
        insert_response(
            db, nonce, fingerprint(child), "task", next_record, now, "create_task", created=True
        )
        record["nextActionTaskId"] = next_record["id"]
    validate_links(db, record)
    save_record(db, record, new=mode == "create")
    result = insert_response(
        db,
        identity,
        payload_hash,
        "target",
        record,
        now,
        action["type"],
        next_record=next_record,
        created=mode == "create",
    )
    if mode in ("create", "next_action"):
        db.execute(
            "INSERT INTO compound_requests VALUES(?,?,?)",
            (identity, child_nonce(identity), encoded(action).decode()),
        )
    revision = int(business_metadata(db)["revision"])
    if revision + count > 999999999:
        raise StoreError("revision_capacity", 409)
    db.execute("UPDATE metadata SET value=? WHERE key='revision'", (str(revision + count),))
    if (
        db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
        > MAX_BACKUP
    ):
        raise StoreError("storage_capacity", 409)
    db.commit()
    return result


def target_context(db, action):
    if (
        set(action) != {"view", "taskIds"}
        or not isinstance(action["taskIds"], list)
        or len(action["taskIds"]) > MAX_PAGE
    ):
        raise StoreError("invalid_request")
    ids = [require_uuid(value) for value in action["taskIds"]]
    if len(ids) != len(set(ids)):
        raise StoreError("duplicate_reference")
    items = []
    for task_id in ids:
        row = db.execute(
            "SELECT o.* FROM target_links l JOIN objects o ON o.id=l.target_id WHERE l.task_id=?",
            (task_id,),
        ).fetchone()
        if row is not None:
            record = validate_target_realm(db, record_row(row))
            items.append(
                {
                    "taskId": task_id,
                    "targetId": record["id"],
                    "targetVersion": record["version"],
                    **{
                        key: record[key]
                        for key in ("company", "track", "explorationStage", "archived")
                    },
                }
            )
    return {
        "schema": SCHEMA,
        "source": SOURCE,
        "view": "target_context",
        "revision": int(business_metadata(db)["revision"]),
        "items": items,
    }


LOCK_NAME = '.personal-workspace.lock'
ARCHIVE_PATTERN = 'personal-workspace-[a-f0-9]{32}\\.sqlite'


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
