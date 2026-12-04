"""Trusted process controller. No work occurs on import.

HTTP messages choose only allowlisted domain operations. Roots, profiles,
bindings, executable paths and inherited broker pipes are assigned here.
"""

from pathlib import Path
from datetime import datetime, timedelta, timezone
from contextlib import ExitStack, contextmanager
import fcntl
import hashlib
import json
import os
import secrets
import re
import selectors
import socket
import stat
import subprocess
import threading
import time
import uuid

import candidate
import exchange_rates
import calendar_feed

PYTHON = candidate.PYTHON
NODE = candidate.NODE
DATA = candidate.DATA
CAREER_SOURCE = candidate.CAREER_SOURCE
CAREER_ID = 'c7aaa915-58d1-4857-a0e1-5457162883c9'
CAREER_INSTANCE = '8cb0073e-69c8-455d-8c1c-3fb45257664d'
ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C', 'TZ': 'UTC'}
WIRE_LIMIT = 65536
RESULT_LIMIT = 4194304


# Fictional companies for the examples realm only; shape of the career reader rows.
def _example(identity, status, company, title, city, applied, action, followup):
    return {
        'id': identity,
        'version': 1,
        'status': status,
        'applied_at': applied,
        'next_action': action,
        'next_followup_at': followup,
        'opportunity': {'company': company, 'title': title, 'city': city, 'country': 'MX'},
    }


EXAMPLE_APPLICATIONS = (
    _example(
        '0d7f6c55-2a43-4c5e-9a10-1f0e8c4b2a01',
        'sent',
        'Taller Norte (ejemplo)',
        'Prácticas de software',
        'Guadalajara',
        '2026-11-10T16:00:00Z',
        'Confirmar recepción',
        '2026-12-02T16:00:00Z',
    ),
    _example(
        '0d7f6c55-2a43-4c5e-9a10-1f0e8c4b2a02',
        'sent',
        'Mesa Clara (ejemplo)',
        'Prácticas de datos',
        'Zapopan',
        '2026-11-18T16:00:00Z',
        None,
        None,
    ),
    _example(
        '0d7f6c55-2a43-4c5e-9a10-1f0e8c4b2a03',
        'ack',
        'Puerto Ámbar (ejemplo)',
        'Prácticas de QA',
        'Guadalajara',
        '2026-11-04T16:00:00Z',
        'Preparar portafolio',
        '2026-12-05T16:00:00Z',
    ),
    _example(
        '0d7f6c55-2a43-4c5e-9a10-1f0e8c4b2a04',
        'oa',
        'Cerro Azul (ejemplo)',
        'Prácticas de producto',
        'Remoto',
        '2026-10-28T16:00:00Z',
        'Resolver la evaluación técnica',
        '2026-12-01T16:00:00Z',
    ),
    _example(
        '0d7f6c55-2a43-4c5e-9a10-1f0e8c4b2a05',
        'interview',
        'Faro Bajo (ejemplo)',
        'Prácticas de software',
        'Guadalajara',
        '2026-10-20T16:00:00Z',
        'Ensayar la entrevista técnica',
        '2026-12-03T16:00:00Z',
    ),
    _example(
        '0d7f6c55-2a43-4c5e-9a10-1f0e8c4b2a06',
        'rejected',
        'Río Lento (ejemplo)',
        'Prácticas de diseño',
        'Remoto',
        '2026-10-12T16:00:00Z',
        None,
        None,
    ),
)


def encoded(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False
    ).encode()


def pairs(values):
    obj = {}
    for key, value in values:
        if key in obj:
            raise ValueError('duplicate_key')
        obj[key] = value
    return obj


def loads(value):
    return json.loads(
        value,
        object_pairs_hook=pairs,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite')),
    )


def read_owned(path, cap=65536):
    path = Path(path)
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError('path_refused')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        s = os.fstat(fd)
        if (
            s.st_uid != os.getuid()
            or s.st_nlink != 1
            or s.st_mode & 0o777 != 0o600
            or s.st_size > cap
        ):
            raise ValueError('custody_refused')
        raw = os.read(fd, cap + 1)
        a = os.fstat(fd)
        if len(raw) != s.st_size or (s.st_dev, s.st_ino, s.st_mtime_ns, s.st_ctime_ns) != (
            a.st_dev,
            a.st_ino,
            a.st_mtime_ns,
            a.st_ctime_ns,
        ):
            raise ValueError('input_changed')
        return loads(raw)
    finally:
        os.close(fd)


def write_new(path, value):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(encoded(value) + b'\n')
        stream.flush()
        os.fsync(stream.fileno())


def file_signature(info):
    return (
        info.st_dev,
        info.st_ino,
        info.st_uid,
        info.st_mode,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def context_at(path):
    value = read_owned(Path(path) / 'context.json')
    if (
        value.get('schema') != 'grove-app-context/v1'
        or value.get('ownerUid') != os.getuid()
        or value.get('realm') not in ('owner', 'examples')
    ):
        raise ValueError('context_refused')
    if value['contextID'] != str(uuid.uuid5(uuid.UUID(value['datasetID']), value['realm'])):
        raise ValueError('context_identity_refused')
    if set(value.get('stores', {})) != {'workspace', 'finance', 'attention'}:
        raise ValueError('stores_refused')
    for bound in value['stores'].values():
        if any(bound.get(k) != value[k] for k in ('datasetID', 'realm', 'ownerUid', 'createdAt')):
            raise ValueError('store_binding_refused')
    return value


class Broker:
    def __init__(self, rt, root, instance, *, career=True, examples_opener=None):
        self.rt, self.root = rt, Path(root)
        self.context = context_at(root)
        self.instance, self.career, self.examples_opener = instance, career, examples_opener
        self.binding = {k: self.context[k] for k in ('contextID', 'datasetID', 'realm')}
        self.binding['instanceID'] = instance
        self.events = []
        self.session_revoked = threading.Event()

    def store(self, name, operation, params):
        # No init, backup, snapshot, restore, root or binding comes from HTTP.
        if (
            name not in ('workspace', 'finance', 'attention')
            or operation
            not in {
                'workspace': ('read', 'get', 'search', 'write'),
                'finance': ('read', 'get', 'write'),
                'attention': ('read', 'replay', 'write'),
            }[name]
        ):
            return {'status': 403, 'error': 'operation_denied'}
        if name == 'attention' and operation == 'write':
            return self.write_attention(params)
        return self.rt.leaf(self.root, name, operation, params)

    @contextmanager
    def attention_source_lock(self, source):
        # Same lock inode used by the canonical source writers. The broker
        # holds only this descriptor. All database access stays in the leaves.
        name = {'workspace': '.personal-workspace.lock', 'finance': '.finance.lock'}[source]
        path = self.root / 'stores' / source / name
        if path.parent.resolve() != path.parent:
            raise ValueError('attention_source_lock_refused')
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.getuid()
                or info.st_nlink != 1
            ):
                raise ValueError('attention_source_lock_refused')
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            current = path.lstat()
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                raise ValueError('attention_source_lock_refused')
            yield True
        finally:
            os.close(fd)

    def write_attention(self, params):
        replay = self.rt.leaf(self.root, 'attention', 'replay', params)
        if replay.get('status') != 404:
            return replay
        if not isinstance(params, dict) or params.get('sourceType') not in ('task', 'obligation'):
            return {'status': 400, 'error': 'invalid_attention_action'}
        source = 'workspace' if params['sourceType'] == 'task' else 'finance'
        with self.attention_source_lock(source) as acquired:
            # The nonce may have committed since the initial lookup, including
            # immediately before a source writer won the exclusive lock.
            replay = self.rt.leaf(self.root, 'attention', 'replay', params)
            if replay.get('status') != 404:
                return replay
            if not acquired:
                return {'status': 503, 'error': 'attention_source_busy'}
            value = self.rt.leaf(
                self.root,
                source,
                'get',
                {'entity': params['sourceType'], 'id': params.get('sourceId')},
            )
            if value.get('status', 200) >= 400:
                return value
            record = value.get('record') or value.get('obligation')
            if (
                not record
                or record['id'] != params['sourceId']
                or record['version'] != params.get('expectedSourceVersion')
            ):
                return {'status': 409, 'error': 'source_version_conflict'}
            if record['archived'] or (
                record['status'] == 'completed'
                if source == 'workspace'
                else record['cancelled'] or record['remainingMinor'] <= 0
            ):
                return {'status': 409, 'error': 'source_not_actionable'}
            return self.rt.leaf(self.root, 'attention', 'write', params)

    def career_read(self):
        if self.context['realm'] == 'examples':
            # Public fictional read-only material, never a copy of owner rows.
            return {
                'schema': 'grove-career-owned-applications/v1',
                'status': 'available',
                'sourceID': 'bcd65fc4-4e61-46ab-9f3f-51c37bcbd284',
                'instanceID': '8b900094-32ef-4528-a2d3-ed18a0b54d1e',
                'readOnly': True,
                'observedAt': datetime.now(timezone.utc).isoformat(),
                'applications': [dict(row) for row in EXAMPLE_APPLICATIONS],
                'truncated': False,
            }
        unavailable = {
            'schema': 'grove-career-owned-applications/v1',
            'status': 'unavailable',
            'sourceID': CAREER_ID,
            'instanceID': CAREER_INSTANCE,
            'readOnly': True,
            'applications': [],
            'truncated': False,
        }
        if not self.career:
            return unavailable
        try:
            # Only current public descriptors, never writer/bootstrap keys or PGDATA.
            desc = read_owned(CAREER_SOURCE / 'source.json')
            conn = read_owned(CAREER_SOURCE / 'connection.json')
            if (
                desc['sourceID'] != CAREER_ID
                or desc['instanceID'] != CAREER_INSTANCE
                or desc['ownerUid'] != os.getuid()
            ):
                return unavailable
            if (
                conn['sourceID'] != CAREER_ID
                or conn['instanceID'] != CAREER_INSTANCE
                or conn['status'] != 'running'
            ):
                return unavailable
            if (
                desc['clusterSystemIdentifier'] != '7711501173791321929'
                or desc['sourceCodeSha256']
                != 'b76f4a13c05f165c84cb11b8da5cc078e2bad9b37d7823a644e1fe3455b52019'
            ):
                return unavailable
            self.rt.admit_career(
                {
                    k: desc[k]
                    for k in (
                        'sourceID',
                        'instanceID',
                        'clusterSystemIdentifier',
                        'sourceCodeSha256',
                        'ownerUid',
                    )
                }
                | {
                    'descriptorSha256': hashlib.sha256(
                        (CAREER_SOURCE / 'source.json').read_bytes()
                    ).hexdigest(),
                    'connectionSha256': hashlib.sha256(
                        (CAREER_SOURCE / 'connection.json').read_bytes()
                    ).hexdigest(),
                },
                Path(conn['socketDirectory']),
            )
            profile = self.rt.gate(
                'career_reader', self.root, career_socket=Path(conn['socketDirectory'])
            )
            source_code = self.rt.code / 'demos/os-lab/owned-source'
            run = subprocess.run(
                [
                    '/usr/bin/sandbox-exec',
                    '-f',
                    str(profile),
                    PYTHON,
                    '-I',
                    '-S',
                    '-B',
                    str(self.rt.code / 'demos/os-lab/control/career_reader.py'),
                    str(CAREER_SOURCE),
                    str(self.rt.runtime),
                    str(source_code),
                    encoded(self.binding).decode(),
                ],
                input=encoded({'operation': 'read_applications', 'params': {'limit': 20}}),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd='/',
                env=ENV,
                timeout=30,
            )
            if run.returncode or len(run.stdout) > RESULT_LIMIT or len(run.stderr) > 8192:
                return unavailable
            response = loads(run.stdout)
            if (
                set(response) != {'schema', 'binding', 'store', 'operation', 'value'}
                or response['schema'] != 'grove-app-leaf-result/v1'
                or response['binding'] != self.binding
                or response['store'] != 'career'
                or response['operation'] != 'read_applications'
            ):
                return unavailable
            value = response['value']
            if (
                value['sourceID'] != CAREER_ID
                or value['instanceID'] != CAREER_INSTANCE
                or value['readOnly'] is not True
            ):
                return unavailable
            return value
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
            return unavailable

    def dispatch(self, operation, params):
        if context_at(self.root) != self.context:
            raise ValueError('context_changed')
        if operation in {
            f'{s}.{o}'
            for s, ops in [
                ('workspace', ('read', 'get', 'search', 'write')),
                ('finance', ('read', 'get', 'write')),
                ('attention', ('read', 'replay', 'write')),
            ]
            for o in ops
        }:
            store, method = operation.split('.')
            return self.store(store, method, params)
        if operation == 'session.revoked' and params == {'instanceID': self.instance}:
            self.session_revoked.set()
            return {'status': 200, 'revoked': True}
        if operation == 'career.read' and params is None:
            return self.career_read()
        # A reference price written by the separate fetch program, checked again here.
        if operation == 'rates.read' and params is None:
            return exchange_rates.read()
        # Events written by the separate calendar program; the examples realm gets invented ones.
        if operation == 'calendar.read' and params is None:
            return calendar_feed.read(realm=self.context['realm'])
        if operation == 'information.read' and params is None:
            return {
                'status': 200,
                'schema': 'grove-app-information/v1',
                'contextID': self.context['contextID'],
                'local': ['workspace', 'finance', 'attention'],
                'academic': 'not_connected',
                'sharedStudio': 'not_connected',
                'career': self.career_read(),
            }
        if operation == 'examples.open' and params == {}:
            if self.context['realm'] != 'owner' or self.examples_opener is None:
                return {'status': 403, 'error': 'scope_denied'}
            self.examples_opener()
            return {'status': 'opened'}
        return {'status': 403, 'error': 'operation_denied'}

    def serve(self, reader, writer):
        try:
            while True:
                raw = reader.readline(WIRE_LIMIT + 1)
                if not raw:
                    break
                if len(raw) > WIRE_LIMIT or not raw.endswith(b'\n'):
                    raise ValueError('wire_limit')
                request = loads(raw)
                if (
                    not isinstance(request, dict)
                    or set(request) != {'id', 'operation', 'params'}
                    or type(request['id']) is not int
                    or request['id'] < 1
                    or type(request['operation']) is not str
                ):
                    raise ValueError('broker_request')
                # The fixed pipe delivery is authoritative for revocation even
                # when domain metadata validation or its reply later fails.
                # This event only retires a session; it grants no authority.
                if request['operation'] == 'session.revoked' and request['params'] == {
                    'instanceID': self.instance
                }:
                    self.session_revoked.set()
                start = time.monotonic()
                try:
                    result = self.dispatch(request['operation'], request['params'])
                    ok = True
                except Exception as error:
                    result = {'status': 503, 'error': 'source_unavailable'}
                    ok = True
                    self.events.append(
                        {
                            'operation': request['operation'],
                            'error_class': type(error).__name__,
                            'closed_check': str(error)
                            if re.fullmatch(r'[a-z_]{1,100}', str(error))
                            else None,
                        }
                    )
                response = {**self.binding, 'id': request['id'], 'ok': ok, 'value': result}
                raw_result = encoded(response) + b'\n'
                if len(raw_result) > RESULT_LIMIT:
                    raw_result = (
                        encoded(
                            {
                                **self.binding,
                                'id': request['id'],
                                'ok': True,
                                'value': {'status': 503, 'error': 'response_limit'},
                            }
                        )
                        + b'\n'
                    )
                writer.write(raw_result)
                writer.flush()
                self.events.append(
                    {
                        'operation': request['operation'],
                        'status': result.get('status', 200),
                        'elapsed_ms': round((time.monotonic() - start) * 1000),
                        'bytes': len(raw_result),
                    }
                )
        except (OSError, ValueError, TypeError):
            pass
        finally:
            for pipe in (reader, writer):
                try:
                    pipe.close()
                except BrokenPipeError:
                    pass  # The owned Node peer may already be gone.


class Server:
    def __init__(self, rt, root, *, port=None, career=True, examples_opener=None):
        self.rt, self.root = rt, Path(root)
        self.port, self.career, self.examples_opener = port, career, examples_opener
        self.process = None
        self.ready = None
        self.code = None
        self.thread = None
        self.stderr = bytearray()
        self.stdout = bytearray()
        self.activation = self.activation_identity = self.activation_dir = self.guard_writer = None
        self.broker = self.broker_reader = self.broker_writer = None
        self.error_thread = self.output_thread = None
        self.stop_result = None
        self.forced_stop = False

    @property
    def origin(self):
        if self.ready is not None:
            return self.ready['origin']
        ctx = context_at(self.root)
        return 'http://ctx-' + ctx['contextID'].replace('-', '') + '.localhost:' + str(self.port)

    def start(self, *, activation_ttl=480):
        if type(activation_ttl) is not int or not 2 <= activation_ttl <= 600:
            raise ValueError('activation_ttl')
        if self.process is not None or self.activation is not None or self.stop_result is not None:
            raise ValueError('server_already_started')
        try:
            return self._start(activation_ttl)
        except BaseException:
            self.stop()
            raise

    def _start(self, activation_ttl):
        ctx = context_at(self.root)
        instance = str(uuid.uuid4())
        with socket.socket() as chosen:
            chosen.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            chosen.bind(('127.0.0.1', self.port or 0))
            self.port = chosen.getsockname()[1]
        run = DATA / 'run' / secrets.token_hex(6)
        run.mkdir(mode=0o700)
        self.activation = run / 'activation.json'
        self.code = secrets.token_urlsafe(32)
        binding = {k: ctx[k] for k in ('contextID', 'datasetID', 'realm')}
        binding['instanceID'] = instance
        manifest = {
            'schema': 'grove-app-activation/v1',
            **binding,
            'activationHash': hashlib.sha256(self.code.encode()).hexdigest(),
            'expiresAt': (
                datetime.now(timezone.utc) + timedelta(seconds=activation_ttl)
            ).isoformat(),
        }
        self.activation_dir = os.open(run, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        fd = os.open(
            self.activation.name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=self.activation_dir,
        )
        with os.fdopen(fd, 'wb') as stream:
            try:
                stream.write(encoded(manifest) + b'\n')
                stream.flush()
                os.fsync(stream.fileno())
            finally:
                self.activation_identity = file_signature(os.fstat(stream.fileno()))
        profile = self.rt.gate('node', self.root, port=self.port, activation=self.activation)
        self.broker = Broker(
            self.rt, self.root, instance, career=self.career, examples_opener=self.examples_opener
        )
        with ExitStack() as temporary:

            def pipe():
                ends = os.pipe()
                for fd in ends:
                    temporary.callback(os.close, fd)
                return ends

            node_read, broker_write = pipe()
            broker_read, node_write = pipe()
            guard_read, guard_write = pipe()
            inherited = []
            for fd in (node_read, node_write, guard_read):
                child_fd = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10)
                temporary.callback(os.close, child_fd)
                inherited.append(child_fd)
            self.broker_reader = os.fdopen(os.dup(broker_read), 'rb')
            self.broker_writer = os.fdopen(os.dup(broker_write), 'wb')
            self.guard_writer = os.dup(guard_write)
            shim = (
                "import os,sys\n"
                "for target, value in enumerate(sys.argv[1:4], 3):\n"
                " source = int(value)\n"
                " os.dup2(source, target, inheritable=True)\n"
                " os.close(source)\n"
                "os.execv(sys.argv[4], sys.argv[4:])"
            )
            argv = [
                '/usr/bin/sandbox-exec',
                '-f',
                str(profile),
                PYTHON,
                '-I',
                '-S',
                '-B',
                '-c',
                shim,
                *map(str, inherited),
                NODE,
                '--import',
                str(self.rt.code / 'demos/os-lab/control/controller_liveness.mjs'),
                str(self.rt.code / 'demos/os-lab/career-server/server/server.mjs'),
                '--port',
                str(self.port),
                '--context-file',
                str(self.root / 'context.json'),
                '--activation-manifest',
                str(self.activation),
                '--instance-id',
                instance,
                '--broker-in',
                '3',
                '--broker-out',
                '4',
            ]
            self.process = subprocess.Popen(
                argv,
                cwd='/',
                env=ENV,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                close_fds=True,
                pass_fds=inherited,
            )
        self.thread = threading.Thread(
            target=self.broker.serve, args=(self.broker_reader, self.broker_writer), daemon=True
        )
        self.thread.start()

        def drain(stream, target):
            for block in iter(lambda: stream.read(4096), b''):
                target.extend(block[: max(0, 8192 - len(target))])
            stream.close()

        self.error_thread = threading.Thread(
            target=drain, args=(self.process.stderr, self.stderr), daemon=True
        )
        self.error_thread.start()
        with selectors.DefaultSelector() as select:
            select.register(self.process.stdout, selectors.EVENT_READ)
            os.set_blocking(self.process.stdout.fileno(), False)
            raw = bytearray()
            deadline = time.monotonic() + 25
            while b'\n' not in raw:
                remain = deadline - time.monotonic()
                if remain <= 0 or not select.select(remain):
                    raise ValueError('ready_timeout')
                part = os.read(self.process.stdout.fileno(), 8193 - len(raw))
                if not part:
                    raise ValueError('server_exited_before_ready')
                raw.extend(part)
                if len(raw) > 8192:
                    raise ValueError('ready_limit')
            self.ready = loads(raw)
            if (
                any(self.ready[k] != v for k, v in binding.items())
                or self.ready['pid'] != self.process.pid
                or self.ready['port'] != self.port
                or self.ready['host'] != '127.0.0.1'
                or self.ready['origin']
                != 'http://ctx-'
                + ctx['contextID'].replace('-', '')
                + '.localhost:'
                + str(self.port)
            ):
                raise ValueError('ready_binding')
            os.set_blocking(self.process.stdout.fileno(), True)
            self.output_thread = threading.Thread(
                target=drain, args=(self.process.stdout, self.stdout), daemon=True
            )
            self.output_thread.start()
            return self.ready

    def retire_activation(self):
        if self.activation_dir is None:
            return
        try:
            info = os.stat(self.activation.name, dir_fd=self.activation_dir, follow_symlinks=False)
        except FileNotFoundError:
            return  # A successful activation consumes it.
        if (
            file_signature(info) != self.activation_identity
            or not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
        ):
            raise ValueError('activation_cleanup_identity')
        os.unlink(self.activation.name, dir_fd=self.activation_dir)

    def stop(self):
        if self.stop_result is not None:
            return self.stop_result
        proc = self.process
        self.code = None
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=4)
                self.forced_stop = True
        if self.guard_writer is not None:
            os.close(self.guard_writer)
            self.guard_writer = None
        for thread, timeout in ((self.thread, 3), (self.error_thread, 2), (self.output_thread, 2)):
            if thread is not None and thread.ident is not None:
                thread.join(timeout)
        broker_ended = self.thread is None or not self.thread.is_alive()
        if broker_ended:
            for stream in (self.broker_reader, self.broker_writer):
                if stream is not None:
                    stream.close()
        output_ended = all(
            thread is None or not thread.is_alive()
            for thread in (self.error_thread, self.output_thread)
        )
        if proc is not None and output_ended:
            proc.stderr.close()
            proc.stdout.close()
        activation_removed = True
        try:
            self.retire_activation()
            if self.activation_dir is not None:
                os.close(self.activation_dir)
                self.activation_dir = None
        except (OSError, ValueError):
            activation_removed = False
        returncode = proc.returncode if proc is not None else None
        # This process owns the listener directly. Reaping that exact child proves
        # closure of its sockets even if an unrelated process later binds the port.
        result = {
            'status': 'not_started'
            if proc is None
            else ('stopped' if returncode == 0 and not self.forced_stop else 'failed_stop'),
            'returncode': returncode,
            'forced': self.forced_stop,
            'owned_listener_closed': True,
            'broker_ended': broker_ended,
            'output_ended': output_ended,
            'activation_removed': activation_removed,
            'cleanup_complete': broker_ended and output_ended and activation_removed,
        }
        if result['cleanup_complete']:
            self.process = None
            self.stop_result = result
        return result
