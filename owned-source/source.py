"""An independent, initially empty Career source. Importing performs no I/O.

Only the trusted control plane constructs Source. An HTTP worker constructs Client,
whose implementation never opens the bootstrap key or database files. The trusted
launcher supplies roots and optional argv adapters; request bodies cannot do so.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import subprocess
import time
import uuid

HERE = Path(__file__).absolute().parent
RUNTIME_PIN = 'ce37d572066c715b588c97173c7c90f36879da4643279e17966279d96fe466b9'
CONTRACT_PINS = {
    'contracts/application_writer.sql': '890451cba815ca46c06efd6830bc6390ea006a464dad87bdf2ebd55aa9cac54b',
    'contracts/daily_next_action.sql': 'a9960f4a3840b4173728d5c8231adef9daa66294b5d5034ea8d63cbd20a37b0d',
}
CODE_FILES = ('source.py', 'base.sql', 'owner.sql', *CONTRACT_PINS)
STATES = frozenset(('sent', 'ack', 'oa', 'interview', 'offer', 'rejected', 'ghosted', 'withdrawn'))
IDENT = re.compile(r'[a-z][a-z0-9_]{0,62}\Z')
HEX = re.compile(r'[a-f0-9]{64}\Z')
UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z')


class SourceError(RuntimeError):
    """A closed, public error code; database diagnostics never escape this class."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def require(condition, code):
    if not condition:
        raise SourceError(code)


def packed(value):
    return (
        json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True) + '\n'
    ).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'duplicate_json_key')
        result[key] = value
    return result


def decode(raw):
    try:
        return json.loads(
            raw,
            object_pairs_hook=no_duplicates,
            parse_constant=lambda _: (_ for _ in ()).throw(SourceError('invalid_json_number')),
        )
    except (ValueError, UnicodeError):
        raise SourceError('invalid_json') from None


def directory(path, *, private=False):
    path = Path(path)
    require(path.is_absolute(), 'absolute_path_required')
    # Check each component without following links, including existing ancestors.
    for part in reversed((path, *path.parents)):
        info = part.lstat()
        require(
            stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode), 'directory_link_or_type'
        )
    info = path.lstat()
    require(
        info.st_uid == os.getuid() and not stat.S_IMODE(info.st_mode) & 0o022,
        'directory_owner_or_mode',
    )
    if private:
        require(stat.S_IMODE(info.st_mode) == 0o700, 'private_directory_mode')
    return info


def read_file(path, cap=262144, *, private=False):
    path = Path(path)
    directory(path.parent)
    first = path.lstat()
    require(
        stat.S_ISREG(first.st_mode)
        and first.st_uid == os.getuid()
        and first.st_nlink == 1
        and first.st_size <= cap
        and not stat.S_IMODE(first.st_mode) & 0o022,
        'regular_file_owner_type_or_bound',
    )
    if private:
        require(stat.S_IMODE(first.st_mode) == 0o600, 'private_file_mode')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(fd)
        raw = bytearray()
        while True:
            part = os.read(fd, min(65536, cap + 1 - len(raw)))
            if not part:
                break
            raw.extend(part)
            require(len(raw) <= cap, 'file_bound')
        ended = os.fstat(fd)
    finally:
        os.close(fd)
    signature = lambda i: (
        i.st_dev,
        i.st_ino,
        i.st_mode,
        i.st_uid,
        i.st_nlink,
        i.st_size,
        i.st_mtime_ns,
        i.st_ctime_ns,
    )
    require(
        signature(first) == signature(opened) == signature(ended) == signature(path.lstat())
        and len(raw) == first.st_size,
        'file_changed_during_read',
    )
    return bytes(raw)


def new_file(path, raw):
    directory(path.parent, private=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'wb', closefd=False) as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.fchmod(fd, 0o600)
        require(os.fstat(fd).st_nlink == 1, 'new_file_linked')
    finally:
        os.close(fd)


def replace_file(path, raw):
    """Atomic replacement of owned runtime metadata; never replaces a linked file."""
    path = Path(path)
    directory(path.parent, private=True)
    if path.exists():
        read_file(path, 65536, private=True)
    temporary = path.with_name('.' + path.name + '-' + secrets.token_hex(8))
    new_file(temporary, raw)
    os.replace(temporary, path)


def identifier(value):
    require(type(value) is str and IDENT.fullmatch(value), 'invalid_identifier')
    return '"' + value + '"'


def literal(value):
    # Every input is encoded into a hex-only SQL literal; no SQL interpolation.
    return "convert_from(decode('" + packed(value).hex() + "','hex'),'UTF8')::jsonb"


def valid_uuid(value):
    return type(value) is str and UUID.fullmatch(value) is not None


def civil(value):
    if value is None:
        return True
    if type(value) is not str or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def text(value, maximum, *, nullable=False):
    return (
        value is None
        and nullable
        or (
            type(value) is str
            and 1 <= len(value) <= maximum
            and value == value.strip()
            and not any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value)
        )
    )


def validate_action(action):
    require(type(action) is dict, 'invalid_action')
    kind = action.get('type')
    fields = {
        'capture_application': {
            'type',
            'idempotency_key',
            'company',
            'title',
            'country',
            'city',
            'appliedOn',
        },
        'set_application_status': {
            'type',
            'idempotency_key',
            'applicationId',
            'expectedVersion',
            'status',
        },
        'set_next_action': {
            'type',
            'idempotency_key',
            'applicationId',
            'expectedVersion',
            'text',
            'dueOn',
        },
    }
    require(
        type(kind) is str
        and kind in fields
        and set(action) == fields[kind]
        and valid_uuid(action['idempotency_key']),
        'invalid_action',
    )
    if kind == 'capture_application':
        require(
            text(action['company'], 180)
            and text(action['title'], 300)
            and text(action['country'], 300, nullable=True)
            and text(action['city'], 300, nullable=True)
            and civil(action['appliedOn']),
            'invalid_capture',
        )
    else:
        require(
            valid_uuid(action['applicationId'])
            and type(action['expectedVersion']) is int
            and 1 <= action['expectedVersion'] <= 9007199254740991,
            'invalid_version_or_identity',
        )
        if kind == 'set_application_status':
            require(type(action['status']) is str and action['status'] in STATES, 'invalid_status')
        else:
            require(
                text(action['text'], 500, nullable=True)
                and civil(action['dueOn'])
                and (action['text'] is not None or action['dueOn'] is None),
                'invalid_next_action',
            )
    return dict(action)


def code_identity():
    hashes = {name: digest(read_file(HERE / name, 1048576)) for name in CODE_FILES}
    require(
        all(hashes[name] == pin for name, pin in CONTRACT_PINS.items()),
        'canonical_contract_changed',
    )
    return digest(packed(hashes)), hashes


def runtime_identity(runtime):
    directory(runtime)
    raw = read_file(runtime / 'RUNTIME_MANIFEST.json', 1048576)
    require(digest(raw) == RUNTIME_PIN, 'runtime_manifest_pin')
    manifest = decode(raw)
    require(type(manifest) is dict and len(manifest) == 1610, 'runtime_manifest_shape')
    selected = {
        name: pin for name, pin in manifest.items() if name.split('/')[0] in ('bin', 'lib', 'share')
    }
    require(len(selected) == 738, 'runtime_closure_count')
    for name, pin in selected.items():
        require(
            type(name) is str
            and not Path(name).is_absolute()
            and '..' not in Path(name).parts
            and type(pin) is str
            and HEX.fullmatch(pin),
            'runtime_path_or_pin',
        )
        require(digest(read_file(runtime / name, 134217728)) == pin, 'runtime_file_pin')
    return RUNTIME_PIN


def _descriptor(root):
    directory(root, private=True)
    value = decode(read_file(root / 'source.json', 65536, private=True))
    fields = {
        'schema',
        'sourceID',
        'instanceID',
        'domain',
        'ownerUid',
        'ownerScope',
        'initializationIntent',
        'createdAt',
        'database',
        'roles',
        'clusterSystemIdentifier',
        'sourceCodeSha256',
        'runtimeManifestSha256',
    }
    require(
        type(value) is dict
        and set(value) == fields
        and value['schema'] == 'grove-career-owned-source/v1'
        and valid_uuid(value['sourceID'])
        and valid_uuid(value['instanceID'])
        and value['domain'] == 'owner-private-career:' + value['instanceID']
        and type(value['ownerUid']) is int
        and value['ownerUid'] == os.getuid()
        and value['ownerScope'] == 'local-owner:' + str(os.getuid())
        and value['initializationIntent'] == 'new_empty_owner_private_instance'
        and type(value['roles']) is dict
        and set(value['roles']) == {'bootstrap', 'owner', 'reader', 'writer'}
        and all(type(v) is str and IDENT.fullmatch(v) for v in value['roles'].values())
        and len(set(value['roles'].values())) == 4
        and IDENT.fullmatch(value['database'])
        and type(value['clusterSystemIdentifier']) is str
        and re.fullmatch(r'[1-9]\d{9,24}', value['clusterSystemIdentifier'])
        and value['runtimeManifestSha256'] == RUNTIME_PIN,
        'source_descriptor_binding',
    )
    require(value['sourceCodeSha256'] == code_identity()[0], 'source_code_binding')
    return value


def connection(root, descriptor):
    value = decode(read_file(root / 'connection.json', 65536, private=True))
    require(
        type(value) is dict
        and set(value)
        == {
            'schema',
            'sourceID',
            'instanceID',
            'socketDirectory',
            'socketInode',
            'postgresPid',
            'status',
        }
        and value['schema'] == 'grove-career-owned-connection/v1'
        and value['sourceID'] == descriptor['sourceID']
        and value['instanceID'] == descriptor['instanceID']
        and value['status'] == 'running'
        and type(value['postgresPid']) is int
        and value['postgresPid'] > 1
        and type(value['socketDirectory']) is str
        and re.fullmatch(r'/private/tmp/r04s-[a-f0-9]{12}', value['socketDirectory'])
        and type(value['socketInode']) is list
        and len(value['socketInode']) == 2
        and all(type(n) is int and n >= 0 for n in value['socketInode']),
        'connection_binding',
    )
    socket_root = Path(value['socketDirectory'])
    info = directory(socket_root, private=True)
    require(value['socketInode'] == [info.st_dev, info.st_ino], 'socket_directory_identity')
    return value, socket_root


def _public(value):
    return {
        'schema': 'grove-career-owned-description/v1',
        'sourceID': value['sourceID'],
        'instanceID': value['instanceID'],
        'domain': value['domain'],
        'ownerUid': value['ownerUid'],
        'ownerScope': value['ownerScope'],
        'initializationIntent': value['initializationIntent'],
        'createdAt': value['createdAt'],
        'sourceCodeSha256': value['sourceCodeSha256'],
        'runtimeManifestSha256': value['runtimeManifestSha256'],
        'persistent': True,
    }


class Client:
    """Bound ordinary-role client. No method reads bootstrap.key or pg/ files."""

    def __init__(self, root, runtime, *, argv_adapter=None):
        self.root = Path(root).absolute()
        self.runtime = Path(runtime).absolute()
        self.argv_adapter = argv_adapter or (lambda role, argv: argv)
        self._runtime_checked = None

    def describe(self):
        return _public(_descriptor(self.root))

    def _runtime(self):
        # Validate the complete immutable runtime closure once per worker/client.
        # Individual executed binaries are checked again before every invocation.
        if self._runtime_checked is None:
            runtime_identity(self.runtime)
            self._runtime_checked = True

    def _environment(self, role):
        key = read_file(self.root / (role + '.key'), 128, private=True).strip()
        require(len(key) == 64 and HEX.fullmatch(key.decode('ascii')), 'invalid_role_key')
        require(read_file(self.root / 'empty.pgpass', 1, private=True) == b'', 'passfile_not_empty')
        return {
            'PATH': '/usr/bin:/bin',
            'LANG': 'C',
            'LC_ALL': 'C',
            'TZ': 'UTC',
            'DYLD_LIBRARY_PATH': str(self.runtime / 'lib'),
            'PGPASSWORD': key.decode('ascii'),
            'PGPASSFILE': str(self.root / 'empty.pgpass'),
            'PGSSLMODE': 'disable',
            'PGAPPNAME': 'grove_career_r04_' + role,
            'PGCONNECT_TIMEOUT': '5',
            'PGOPTIONS': '-c statement_timeout=8000 -c lock_timeout=5000 -c search_path=pg_catalog -c row_security=on',
        }

    def _psql(self, role, query, *, descriptor=None, database=None):
        require(role in ('reader', 'writer'), 'ordinary_role_required')
        descriptor = descriptor or _descriptor(self.root)
        self._runtime()
        manifest = decode(read_file(self.runtime / 'RUNTIME_MANIFEST.json', 1048576))
        require(
            digest(read_file(self.runtime / 'bin/psql', 134217728)) == manifest['bin/psql'],
            'psql_pin',
        )
        _, socket_root = connection(self.root, descriptor)
        endpoint = socket_root / '.s.PGSQL.5432'
        info = endpoint.lstat()
        require(
            stat.S_ISSOCK(info.st_mode)
            and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o700,
            'private_source_socket',
        )
        argv = [
            str(self.runtime / 'bin/psql'),
            '-X',
            '-qAtw',
            '-h',
            str(socket_root),
            '-p',
            '5432',
            '-U',
            descriptor['roles'][role],
            '-d',
            database or descriptor['database'],
            '-v',
            'ON_ERROR_STOP=1',
            '-v',
            'VERBOSITY=verbose',
        ]
        result = subprocess.run(
            self.argv_adapter(role, argv),
            input=query.encode(),
            capture_output=True,
            cwd=self.root,
            env=self._environment(role),
            timeout=15,
        )
        if result.returncode:
            match = re.search(rb'ERROR:\s+([A-Z0-9]{5}):', result.stderr)
            raise SourceError(match.group(1).decode() if match else 'source_unavailable')
        require(0 < len(result.stdout) <= 262144, 'source_response_bound')
        return decode(result.stdout)

    def _binding_sql(self, descriptor):
        return (
            "SELECT jsonb_build_object('sourceID',source_id,'instanceID',instance_id,'ownerUid',owner_uid,"
            "'clusterSystemIdentifier',cluster_system_identifier,'database',database_name,'sourceCodeSha256',code_sha256) "
            "FROM career_owner_meta.instance WHERE singleton"
        )

    def read_applications(self, limit=20):
        require(type(limit) is int and 1 <= limit <= 20, 'read_limit')
        descriptor = _descriptor(self.root)
        # The identity row, privileges and business rows share a single read-only snapshot.
        query = (
            """BEGIN READ ONLY ISOLATION LEVEL REPEATABLE READ;
SELECT jsonb_build_object(
 'binding',("""
            + self._binding_sql(descriptor)
            + """),
 'reader',jsonb_build_object('role',current_user,'readOnly',current_setting('transaction_read_only'),
   'isolation',current_setting('transaction_isolation'),
   'super',(SELECT rolsuper FROM pg_roles WHERE rolname=current_user),
   'bypass',(SELECT rolbypassrls FROM pg_roles WHERE rolname=current_user),
   'createRole',(SELECT rolcreaterole FROM pg_roles WHERE rolname=current_user),
   'createDB',(SELECT rolcreatedb FROM pg_roles WHERE rolname=current_user),
   'replication',(SELECT rolreplication FROM pg_roles WHERE rolname=current_user),
   'writes',has_table_privilege('faro.applications','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
     OR has_any_column_privilege('faro.applications','INSERT,UPDATE,REFERENCES')
     OR has_table_privilege('faro.opportunities','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
     OR has_any_column_privilege('faro.opportunities','INSERT,UPDATE,REFERENCES'),
   'writerExecute',(SELECT EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
     WHERE n.nspname IN ('faro_application_write','career_owner_write') AND has_function_privilege(p.oid,'EXECUTE'))),
   'objectOwner',(SELECT EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
     WHERE n.nspname IN ('faro','faro_application_write','career_owner_write','career_owner_meta')
       AND c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user))),
   'member',(SELECT EXISTS(SELECT 1 FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=current_user)))),
 'observedAt',CURRENT_TIMESTAMP,
 'rows',COALESCE((SELECT jsonb_agg(to_jsonb(r) ORDER BY r.id) FROM (
   SELECT a.id,a.opportunity_id,a.status,a.version,a.applied_at,a.next_followup_at,a.next_action,
     jsonb_build_object('id',o.id,'company',o.company,'title',o.title,'country',o.country,'city',o.city) opportunity
   FROM faro.applications a LEFT JOIN faro.opportunities o ON o.id=a.opportunity_id
   ORDER BY a.id LIMIT """
            + str(limit + 1)
            + """) r),'[]'::jsonb));
COMMIT;
"""
        )
        try:
            value = self._psql('reader', query, descriptor=descriptor)
            expected = {
                'sourceID': descriptor['sourceID'],
                'instanceID': descriptor['instanceID'],
                'ownerUid': descriptor['ownerUid'],
                'clusterSystemIdentifier': descriptor['clusterSystemIdentifier'],
                'database': descriptor['database'],
                'sourceCodeSha256': descriptor['sourceCodeSha256'],
            }
            require(
                value['binding'] == expected
                and value['reader']
                == {
                    'role': descriptor['roles']['reader'],
                    'readOnly': 'on',
                    'isolation': 'repeatable read',
                    'super': False,
                    'bypass': False,
                    'member': False,
                    'createRole': False,
                    'createDB': False,
                    'replication': False,
                    'writes': False,
                    'writerExecute': False,
                    'objectOwner': False,
                },
                'ordinary_reader_binding',
            )
            rows = value['rows']
            require(type(rows) is list and len(rows) <= limit + 1, 'read_rows_bound')
            seen = set()
            for row in rows:
                require(
                    type(row) is dict
                    and set(row)
                    == {
                        'id',
                        'opportunity_id',
                        'status',
                        'version',
                        'applied_at',
                        'next_followup_at',
                        'next_action',
                        'opportunity',
                    }
                    and valid_uuid(row['id'])
                    and row['id'] not in seen
                    and valid_uuid(row['opportunity_id'])
                    and row['status'] in STATES
                    and type(row['version']) is int
                    and 1 <= row['version'] <= 9007199254740991
                    and civil(row['applied_at'])
                    and civil(row['next_followup_at'])
                    and text(row['next_action'], 500, nullable=True),
                    'invalid_source_application',
                )
                opportunity = row['opportunity']
                require(
                    type(opportunity) is dict
                    and set(opportunity) == {'id', 'company', 'title', 'country', 'city'}
                    and opportunity['id'] == row['opportunity_id']
                    and text(opportunity['company'], 180)
                    and all(
                        text(opportunity[k], 300, nullable=True)
                        for k in ('title', 'country', 'city')
                    ),
                    'invalid_source_relationship',
                )
                seen.add(row['id'])
            require(rows == sorted(rows, key=lambda row: row['id']), 'source_order')
            return {
                'schema': 'grove-career-owned-applications/v1',
                'status': 'available',
                'sourceID': descriptor['sourceID'],
                'instanceID': descriptor['instanceID'],
                'readOnly': True,
                'observedAt': value['observedAt'],
                'applications': rows[:limit],
                'truncated': len(rows) > limit,
            }
        except (SourceError, OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError):
            return {
                'schema': 'grove-career-owned-applications/v1',
                'status': 'unavailable',
                'sourceID': descriptor['sourceID'],
                'instanceID': descriptor['instanceID'],
                'readOnly': True,
                'applications': [],
                'truncated': False,
            }

    def dispatch(self, action):
        action = validate_action(action)
        kind = action['type']
        descriptor = _descriptor(self.root)
        payload = literal(action)
        if kind == 'capture_application':
            expression = "career_owner_write.capture_application((j->>'idempotency_key')::uuid,j-'type'-'idempotency_key')"
        elif kind == 'set_application_status':
            expression = "faro_application_write.set_application_status((j->>'idempotency_key')::uuid,(j->>'applicationId')::uuid,(j->>'expectedVersion')::bigint,j->>'status')"
        else:
            expression = "faro_application_write.set_next_action((j->>'idempotency_key')::uuid,(j->>'applicationId')::uuid,(j->>'expectedVersion')::bigint,j->>'text',(j->>'dueOn')::date)"
        expected = {
            'sourceID': descriptor['sourceID'],
            'instanceID': descriptor['instanceID'],
            'ownerUid': descriptor['ownerUid'],
            'clusterSystemIdentifier': descriptor['clusterSystemIdentifier'],
            'database': descriptor['database'],
            'sourceCodeSha256': descriptor['sourceCodeSha256'],
        }
        guard = (
            "DO $binding$ BEGIN IF ("
            + self._binding_sql(descriptor)
            + ") IS DISTINCT FROM "
            + literal(expected)
            + " THEN RAISE EXCEPTION USING ERRCODE='42501',MESSAGE='Source binding changed'; END IF; END $binding$;\n"
        )
        query = (
            "BEGIN ISOLATION LEVEL READ COMMITTED;\n"
            + guard
            + "WITH input AS (SELECT "
            + payload
            + " AS j) SELECT "
            + expression
            + " FROM input;\nCOMMIT;"
        )
        try:
            receipt = self._psql('writer', query, descriptor=descriptor)
            require(
                type(receipt) is dict
                and receipt.get('request_id') == action['idempotency_key']
                and valid_uuid(receipt.get('application_id'))
                and type(receipt.get('version')) is int
                and 1 <= receipt['version'] <= 9007199254740991,
                'invalid_write_receipt',
            )
            return {
                'schema': 'grove-career-owned-write/v1',
                'outcome': 'ok',
                'sourceID': descriptor['sourceID'],
                'instanceID': descriptor['instanceID'],
                'receipt': receipt,
            }
        except SourceError as error:
            mapping = {
                'FW001': 'conflict',
                'FW002': 'conflict',
                'P0002': 'not_found',
                '23503': 'invalid',
                '22023': 'invalid',
                '22007': 'invalid',
                '22008': 'invalid',
            }
            return {
                'schema': 'grove-career-owned-write/v1',
                'outcome': mapping.get(error.code, 'unavailable'),
                'code': error.code if error.code in mapping else 'source_unavailable',
                'sourceID': descriptor['sourceID'],
                'instanceID': descriptor['instanceID'],
            }
        except (OSError, subprocess.SubprocessError):
            return {
                'schema': 'grove-career-owned-write/v1',
                'outcome': 'unavailable',
                'code': 'source_unavailable',
                'sourceID': descriptor['sourceID'],
                'instanceID': descriptor['instanceID'],
            }

    def counts(self):
        # Ordinary-reader counts never open receipts or the capture-intent ledger.
        return self._psql(
            'reader',
            "BEGIN READ ONLY ISOLATION LEVEL REPEATABLE READ; SELECT jsonb_build_object('applications',(SELECT count(id) FROM faro.applications),'opportunities',(SELECT count(id) FROM faro.opportunities)); COMMIT;",
        )


class Source(Client):
    """Trusted controller. Its Popen object is the sole authority for stop()."""

    def __init__(self, root, runtime, *, argv_adapter=None):
        super().__init__(root, runtime, argv_adapter=argv_adapter)
        self._server = None
        self._log = None
        self._initial_descriptor = None
        self.socket_root = None
        self._socket_info = None
        self.phase = 'not_initialized'

    def _progress(self, phase, status='running'):
        require(
            phase
            in (
                'initdb',
                'start',
                'roles',
                'base',
                'canonical_writer',
                'nextaction',
                'owner',
                'meta',
                'counts',
                'stop',
            ),
            'invalid_initialization_phase',
        )
        self.phase = phase
        replace_file(
            self.root / 'initialization-progress.json',
            packed(
                {
                    'schema': 'grove-career-owned-initialization-progress/v1',
                    'phase': phase,
                    'status': status,
                    'at': now(),
                    'businessEmptyVerified': status == 'complete',
                }
            ),
        )

    def _reserve_socket(self):
        require(self.socket_root is None, 'socket_already_reserved')
        path = Path('/private/tmp') / ('r04s-' + secrets.token_hex(6))
        path.mkdir(mode=0o700)
        info = directory(path, private=True)
        self.socket_root = path
        self._socket_info = [info.st_dev, info.st_ino]

    def _connection(self, status, pid=None):
        value = self._initial_descriptor or _descriptor(self.root)
        info = directory(self.socket_root, private=True)
        require([info.st_dev, info.st_ino] == self._socket_info, 'socket_directory_identity')
        result = {
            'schema': 'grove-career-owned-connection/v1',
            'sourceID': value['sourceID'],
            'instanceID': value['instanceID'],
            'socketDirectory': str(self.socket_root),
            'socketInode': self._socket_info,
            'postgresPid': pid,
            'status': status,
        }
        replace_file(self.root / 'connection.json', packed(result))

    def client(self):
        return Client(self.root, self.runtime, argv_adapter=self.argv_adapter)

    def _admin(self, query, *, database=None, descriptor=None):
        descriptor = descriptor or self._initial_descriptor or _descriptor(self.root)
        self._runtime()
        require(self.socket_root is not None, 'owned_socket_required')
        argv = [
            str(self.runtime / 'bin/psql'),
            '-X',
            '-qAtw',
            '-h',
            str(self.socket_root),
            '-p',
            '5432',
            '-U',
            descriptor['roles']['bootstrap'],
            '-d',
            database or descriptor['database'],
            '-v',
            'ON_ERROR_STOP=1',
            '-v',
            'VERBOSITY=verbose',
        ]
        result = subprocess.run(
            self.argv_adapter('bootstrap', argv),
            input=query.encode(),
            capture_output=True,
            cwd=self.root,
            env=self._environment('bootstrap'),
            timeout=20,
        )
        require(result.returncode == 0 and len(result.stdout) <= 262144, 'bootstrap_sql_failed')
        return result.stdout.strip()

    def initialize(self):
        require(self._server is None, 'source_already_running')
        if self.root.exists():
            if (self.root / 'source.json').exists():
                return self.describe()
            raise SourceError('incomplete_initialization_retained')
        directory(self.root.parent)
        runtime_identity(self.runtime)
        self._runtime_checked = True
        code_sha, _ = code_identity()
        self.root.mkdir(mode=0o700)
        directory(self.root, private=True)
        for name in ('backups',):
            (self.root / name).mkdir(mode=0o700)
        for role in ('bootstrap', 'reader', 'writer'):
            new_file(self.root / (role + '.key'), (secrets.token_hex(32) + '\n').encode())
        new_file(self.root / 'empty.pgpass', b'')
        instance = str(uuid.uuid4())
        suffix = instance.replace('-', '')[:12]
        value = {
            'schema': 'grove-career-owned-source/v1',
            'sourceID': str(uuid.uuid4()),
            'instanceID': instance,
            'domain': 'owner-private-career:' + instance,
            'ownerUid': os.getuid(),
            'ownerScope': 'local-owner:' + str(os.getuid()),
            'initializationIntent': 'new_empty_owner_private_instance',
            'createdAt': now(),
            'database': 'career_r04_' + suffix,
            'roles': {
                role: 'career_' + role + '_' + suffix
                for role in ('bootstrap', 'owner', 'reader', 'writer')
            },
            'clusterSystemIdentifier': 'pending',
            'sourceCodeSha256': code_sha,
            'runtimeManifestSha256': RUNTIME_PIN,
        }
        new_file(self.root / 'initialization-intent.json', packed(value))
        self._initial_descriptor = value
        self._reserve_socket()
        self._connection('starting')
        argv = [
            str(self.runtime / 'bin/initdb'),
            '-D',
            str(self.root / 'pg'),
            '-L',
            str(self.runtime / 'share/postgresql'),
            '-U',
            value['roles']['bootstrap'],
            '--no-locale',
            '--encoding=UTF8',
            '--auth-local=scram-sha-256',
            '--auth-host=reject',
            '--pwfile',
            str(self.root / 'bootstrap.key'),
        ]
        try:
            self._progress('initdb')
            result = subprocess.run(
                self.argv_adapter('bootstrap', argv),
                cwd=self.root,
                env={
                    'PATH': '/usr/bin:/bin',
                    'LANG': 'C',
                    'LC_ALL': 'C',
                    'TZ': 'UTC',
                    'DYLD_LIBRARY_PATH': str(self.runtime / 'lib'),
                },
                capture_output=True,
                timeout=45,
            )
            require(result.returncode == 0, 'owned_initdb_failed')
            self._progress('start')
            self.start()
            require(
                self._admin("SELECT current_setting('server_version_num');", database='postgres')
                == b'160011',
                'postgres_version',
            )
            value['clusterSystemIdentifier'] = self._admin(
                'SELECT system_identifier FROM pg_control_system();', database='postgres'
            ).decode()
            self._admin(
                'CREATE DATABASE ' + identifier(value['database']) + ';', database='postgres'
            )
            self._progress('roles')
            reader = identifier(value['roles']['reader'])
            writer = identifier(value['roles']['writer'])
            owner = identifier(value['roles']['owner'])
            bootstrap = identifier(value['roles']['bootstrap'])
            database = identifier(value['database'])
            reader_key = read_file(self.root / 'reader.key', 128, private=True).decode().strip()
            writer_key = read_file(self.root / 'writer.key', 128, private=True).decode().strip()
            # Keys are hex-only, generated above and never included in exceptions/logs.
            roles = f"CREATE ROLE {owner} NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;\nCREATE ROLE {reader} LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD '{reader_key}';\nCREATE ROLE {writer} LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD '{writer_key}';\nREVOKE ALL ON DATABASE {database} FROM PUBLIC; GRANT CONNECT ON DATABASE {database} TO {reader},{writer}; REVOKE ALL ON SCHEMA public FROM PUBLIC;"
            self._admin(roles)
            del reader_key, writer_key, roles
            substitute = lambda raw: (
                raw.replace('__OWNER__', owner)
                .replace('__READER__', reader)
                .replace('__WRITER__', writer)
            )
            self._progress('base')
            self._admin(substitute(read_file(HERE / 'base.sql').decode()))
            for name, pin in CONTRACT_PINS.items():
                self._progress(
                    'canonical_writer' if name.endswith('application_writer.sql') else 'nextaction'
                )
                raw = read_file(HERE / name, 1048576)
                require(digest(raw) == pin, 'canonical_contract_changed')
                # These absent, unrelated roles occurred only in original REVOKE lists.
                # Preserve original bytes on disk; do not create unused identity roles.
                ddl = (
                    raw.decode()
                    .replace(', anon, authenticated, service_role', '')
                    .replace(',anon,authenticated,service_role', '')
                )
                self._admin(ddl)
            self._progress('owner')
            self._admin(substitute(read_file(HERE / 'owner.sql').decode()))
            self._progress('meta')
            body = literal(
                {
                    'source_id': value['sourceID'],
                    'instance_id': instance,
                    'owner_uid': os.getuid(),
                    'cluster_system_identifier': value['clusterSystemIdentifier'],
                    'database_name': value['database'],
                    'code_sha256': code_sha,
                }
            )
            self._admin(
                "WITH input AS(SELECT "
                + body
                + " j) INSERT INTO career_owner_meta.instance(source_id,instance_id,owner_uid,initialization_intent,cluster_system_identifier,database_name,code_sha256) SELECT (j->>'source_id')::uuid,(j->>'instance_id')::uuid,(j->>'owner_uid')::bigint,'new_empty_owner_private_instance',j->>'cluster_system_identifier',j->>'database_name',j->>'code_sha256' FROM input;"
            )
            self._progress('counts')
            counts = self.counts()
            require(all(number == 0 for number in counts.values()), 'new_source_not_empty')
            self._progress('stop')
            self.stop()
            new_file(self.root / 'source.json', packed(value))
            self._progress('counts', 'complete')
        except BaseException:
            self._progress(self.phase, 'failed')
            raise
        finally:
            if self._server is not None or self.socket_root is not None:
                self.stop()
        self._initial_descriptor = None
        return self.describe()

    def start(self):
        require(self._server is None, 'source_already_running')
        value = self._initial_descriptor or _descriptor(self.root)
        directory(self.root, private=True)
        directory(self.root / 'pg', private=True)
        require(
            not (self.root / 'pg/postmaster.pid').exists(), 'existing_postmaster_requires_review'
        )
        if self.socket_root is None:
            self._reserve_socket()
        directory(self.socket_root, private=True)
        require(len(str(self.socket_root / '.s.PGSQL.5432').encode()) < 104, 'socket_path_too_long')
        require(
            not (self.socket_root / '.s.PGSQL.5432').exists(), 'existing_socket_requires_review'
        )
        self._connection('starting')
        runtime_identity(self.runtime)
        self._runtime_checked = True
        require(
            read_file(self.root / 'pg/PG_VERSION', 32, private=True).strip() == b'16',
            'owned_pg_major',
        )
        log_path = self.root / 'postgres.log'
        fd = os.open(log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        require(
            os.fstat(fd).st_nlink == 1
            and os.fstat(fd).st_uid == os.getuid()
            and stat.S_ISREG(os.fstat(fd).st_mode)
            and stat.S_IMODE(os.fstat(fd).st_mode) == 0o600,
            'private_log',
        )
        self._log = os.fdopen(fd, 'ab', buffering=0)
        argv = [
            str(self.runtime / 'bin/postgres'),
            '-D',
            str(self.root / 'pg'),
            '-h',
            '',
            '-k',
            str(self.socket_root),
            '-p',
            '5432',
            '-c',
            'unix_socket_permissions=0700',
            '-c',
            'shared_buffers=16MB',
            '-c',
            'shared_memory_type=mmap',
            '-c',
            'dynamic_shared_memory_type=mmap',
            '-c',
            'timezone=UTC',
            '-c',
            'log_statement=none',
            '-c',
            'log_min_error_statement=panic',
        ]
        try:
            self._server = subprocess.Popen(
                self.argv_adapter('postgres', argv),
                cwd=self.root,
                env={
                    'PATH': '/usr/bin:/bin',
                    'LANG': 'C',
                    'LC_ALL': 'C',
                    'TZ': 'UTC',
                    'DYLD_LIBRARY_PATH': str(self.runtime / 'lib'),
                },
                stdin=subprocess.DEVNULL,
                stdout=self._log,
                stderr=self._log,
            )
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                require(self._server.poll() is None, 'owned_postgres_exited')
                if (self.socket_root / '.s.PGSQL.5432').exists():
                    try:
                        require(
                            decode(
                                self._admin(
                                    "SELECT jsonb_build_object('tcp',current_setting('listen_addresses'),'socket',current_setting('unix_socket_directories'),'version',current_setting('server_version_num'));",
                                    database='postgres',
                                )
                            )
                            == {'tcp': '', 'socket': str(self.socket_root), 'version': '160011'},
                            'server_settings',
                        )
                        break
                    except SourceError:
                        # Readiness only: bounded retries of our just-spawned cluster.
                        pass
                time.sleep(0.05)
            else:
                raise SourceError('owned_postgres_timeout')
            if value['clusterSystemIdentifier'] != 'pending':
                actual = self._admin(
                    'SELECT system_identifier FROM pg_control_system();', database='postgres'
                )
                require(
                    actual == value['clusterSystemIdentifier'].encode('ascii'),
                    'physical_cluster_identity_changed',
                )
        except BaseException:
            self.stop()
            raise
        self._connection('running', self._server.pid)
        return {
            'status': 'running',
            'instanceID': value['instanceID'],
            'pid': self._server.pid,
            'socketDirectory': str(self.socket_root),
        }

    def stop(self):
        server, self._server = self._server, None
        try:
            if server is not None:
                if server.poll() is None:
                    server.send_signal(signal.SIGINT)  # PostgreSQL fast shutdown; only our child.
                    try:
                        server.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        self._server = server
                        raise SourceError('owned_stop_timeout') from None
                require(server.returncode == 0, 'owned_postgres_stop_failed')
                require(
                    not (self.root / 'pg/postmaster.pid').exists()
                    and not (self.socket_root / '.s.PGSQL.5432').exists(),
                    'owned_stop_files_remain',
                )
            if self.socket_root is not None and self._server is None:
                self._connection('stopped')
                # Only remove our newly reserved, identity-checked empty socket directory.
                info = directory(self.socket_root, private=True)
                require(
                    [info.st_dev, info.st_ino] == self._socket_info, 'socket_directory_identity'
                )
                self.socket_root.rmdir()
                self.socket_root = None
                self._socket_info = None
        finally:
            if self._server is None and self._log is not None:
                self._log.close()
                self._log = None
        return {'status': 'stopped', 'ownedChildOnly': True}

    def counts(self):
        return decode(
            self._admin(
                "SELECT jsonb_build_object('opportunities',(SELECT count(*) FROM faro.opportunities),'applications',(SELECT count(*) FROM faro.applications),'receipts',(SELECT count(*) FROM faro_application_write.receipts),'captureIntents',(SELECT count(*) FROM career_owner_write.capture_intents));"
            )
        )

    def backup(self, destination):
        require(self._server is not None and self._server.poll() is None, 'owned_server_required')
        destination = Path(destination).absolute()
        directory(destination.parent)
        require(not destination.exists(), 'backup_destination_exists')
        destination.mkdir(mode=0o700)
        value = _descriptor(self.root)
        self._runtime()
        argv = [
            str(self.runtime / 'bin/pg_dump'),
            '-h',
            str(self.socket_root),
            '-p',
            '5432',
            '-U',
            value['roles']['bootstrap'],
            '-d',
            value['database'],
            '-Fc',
            '--no-password',
            '--data-only',
            '--schema=faro',
            '--schema=faro_application_write',
            '--schema=career_owner_write',
        ]
        result = subprocess.run(
            self.argv_adapter('bootstrap', argv),
            capture_output=True,
            cwd=self.root,
            env=self._environment('bootstrap'),
            timeout=30,
        )
        require(
            result.returncode == 0
            and result.stdout.startswith(b'PGDMP')
            and len(result.stdout) <= 16777216,
            'owned_backup_failed',
        )
        new_file(destination / 'career.dump', result.stdout)
        receipt = {
            'schema': 'grove-career-owned-backup/v1',
            'sourceID': value['sourceID'],
            'instanceID': value['instanceID'],
            'createdAt': now(),
            'archive': 'career.dump',
            'sha256': digest(result.stdout),
            'bytes': len(result.stdout),
            'counts': self.counts(),
            'sourceCodeSha256': value['sourceCodeSha256'],
            'scope': 'business_data_only_no_identity_roles_or_keys',
        }
        new_file(destination / 'receipt.json', packed(receipt))
        return receipt

    def restore(self, archive, destination):
        """Restore only our business tables into a new, freshly keyed Source.

        Prefer passing a preconstructed Source destination so the launcher can bind
        an independent argv_adapter to that target's source and socket directories.
        No original identity, credentials, roles, or runtime connection are restored.
        """
        archive = Path(archive).absolute()
        directory(archive, private=True)
        receipt = decode(read_file(archive / 'receipt.json', 65536, private=True))
        require(
            type(receipt) is dict
            and set(receipt)
            == {
                'schema',
                'sourceID',
                'instanceID',
                'createdAt',
                'archive',
                'sha256',
                'bytes',
                'counts',
                'sourceCodeSha256',
                'scope',
            }
            and receipt['schema'] == 'grove-career-owned-backup/v1'
            and valid_uuid(receipt['sourceID'])
            and valid_uuid(receipt['instanceID'])
            and receipt['archive'] == 'career.dump'
            and receipt['scope'] == 'business_data_only_no_identity_roles_or_keys'
            and receipt['sourceCodeSha256'] == code_identity()[0]
            and type(receipt['counts']) is dict
            and set(receipt['counts'])
            == {'opportunities', 'applications', 'receipts', 'captureIntents'}
            and all(type(v) is int and v >= 0 for v in receipt['counts'].values()),
            'backup_receipt_binding',
        )
        raw = read_file(archive / 'career.dump', 16777216, private=True)
        require(
            raw.startswith(b'PGDMP')
            and len(raw) == receipt['bytes']
            and digest(raw) == receipt['sha256'],
            'backup_archive_integrity',
        )
        target = (
            destination
            if isinstance(destination, Source)
            else Source(destination, self.runtime, argv_adapter=self.argv_adapter)
        )
        require(
            target.root != self.root
            and not target.root.exists()
            and target.runtime == self.runtime,
            'restore_requires_fresh_destination',
        )
        target.initialize()
        description = target.describe()
        require(
            description['sourceID'] != receipt['sourceID']
            and description['instanceID'] != receipt['instanceID'],
            'restore_identity_not_independent',
        )
        try:
            target.start()
            value = _descriptor(target.root)
            argv = [
                str(target.runtime / 'bin/pg_restore'),
                '-h',
                str(target.socket_root),
                '-p',
                '5432',
                '-U',
                value['roles']['bootstrap'],
                '-d',
                value['database'],
                '--no-password',
                '--single-transaction',
                '--exit-on-error',
                '--no-owner',
                '--no-privileges',
                '--data-only',
            ]
            result = subprocess.run(
                target.argv_adapter('bootstrap', argv),
                input=raw,
                capture_output=True,
                cwd=target.root,
                env=target._environment('bootstrap'),
                timeout=30,
            )
            require(result.returncode == 0, 'owned_restore_failed')
            require(target.counts() == receipt['counts'], 'restore_business_counts_changed')
            after = target.client().read_applications()
            require(after['status'] == 'available', 'restored_reader_unavailable')
            return {
                'schema': 'grove-career-owned-restore/v1',
                'status': 'restored',
                'backupSourceID': receipt['sourceID'],
                'backupInstanceID': receipt['instanceID'],
                'newSource': description,
                'counts': receipt['counts'],
                'freshCredentials': True,
                'originalIdentityRestored': False,
            }
        finally:
            target.stop()
