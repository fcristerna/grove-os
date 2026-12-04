"""Installed request-driven controller.

The installer pins this entry before invoking fixed Python. This entry verifies
all release bytes before importing product helpers. It adopts no data or saved
PID, starts no career source, and creates no contexts or store databases.

Importing reads only this release's current.json, its manifest and candidate.py,
and executes candidate.py only after its bytes match the manifest pin. Its
location is derived from this pinned entry, so it imports only where installed.
"""

from pathlib import Path, PurePosixPath
from datetime import datetime, timezone
from contextlib import contextmanager
import ctypes
import errno
import fcntl
import hashlib
import importlib
import json
import os
import queue
import re
import selectors
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import uuid

# Only the location comes from this pinned entry. Every other candidate constant
# comes from candidate.py, read from manifest-pinned bytes (_sealed_candidate).
ENTRY = Path(__file__).absolute()
CODE = ENTRY.parents[3]
APP = CODE.parent
CANDIDATE_FILE = 'demos/os-lab/control/candidate.py'
COMMANDS = frozenset(
    ('open_owner', 'open_examples', 'renew_owner', 'renew_examples', 'status', 'backup', 'stop')
)
# Run without the controller: it starts only the separate fetch program.
REFRESH = 'refresh_rates'
# The calendar accesses also run without the controller. Connecting reads the
# address from the Terminal, never from an argument, so it is not in any process list.
CALENDAR = frozenset(('connect_calendar', 'refresh_calendar', 'disconnect_calendar'))
ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C', 'TZ': 'UTC'}
REQUIRED = (
    'demos/os-lab/control/launcher.py',
    'demos/os-lab/control/browser_private.py',
    'demos/os-lab/control/runtime.py',
    'demos/os-lab/control/runtime_policy.py',
    CANDIDATE_FILE,
    'demos/os-lab/control/browser_handoff.py',
    'demos/os-lab/control/browser_ordinary.py',
    'demos/os-lab/control/migration.py',
    'demos/os-lab/control/migration_leaf.py',
    'demos/os-lab/control/migration_policy.py',
    'demos/os-lab/control/controller.py',
    'demos/os-lab/control/controller_liveness.mjs',
    'demos/os-lab/control/exchange_rates.py',
    'demos/os-lab/exchange-rates/fetch_rates.py',
    'demos/os-lab/control/calendar_feed.py',
    'demos/os-lab/calendar-feed/fetch_calendar.py',
    'demos/os-lab/control/career_reader.py',
    'demos/os-lab/control/backup_attempt.py',
    'demos/os-lab/control/backup_media.py',
    'demos/os-lab/control/backup_generations.py',
    'demos/os-lab/control/recovery.py',
    'demos/os-lab/control/recovery_files.py',
    'demos/os-lab/control/actor_liveness.py',
    'demos/os-lab/control/restore_check_leaf.py',
    'demos/os-lab/career-server/server/work-queue.mjs',
    'demos/os-lab/control/backup_leaf.py',
    'demos/os-lab/control/restore_leaf.py',
    'demos/os-lab/control/restore_policy.py',
    'demos/os-lab/control/local_leaf.py',
    'demos/os-lab/control/workspace_store.py',
    'demos/os-lab/control/finance_store.py',
    'demos/os-lab/control/attention_store.py',
    'demos/os-lab/career-server/web/form-continuity.mjs',
    'demos/os-lab/career-server/web/leave-dialog.css',
    'demos/os-lab/career-server/server/server.mjs',
    'public-runtime/RUNTIME_MANIFEST.json',
)
CONTROL_DIAGNOSTICS = frozenset(
    (
        'browser_executable_pin',
        'node_executable_pin',
        'controller_lifecycle_busy',
        'controller_state_without_socket',
        'controller_socket_without_state',
        'controller_state',
        'controller_socket_identity',
        'controller_publication_changed',
        'controller_peer_unproved',
        'controller_peer_timeout',
        'controller_response_binding',
        'backup_result_unconfirmed',
        'controller_start_failed',
        'controller_start_timeout',
        'controller_cleanup_unconfirmed',
    )
)


def require(value, code):
    if not value:
        raise RuntimeError(code)


def reported_error(error, fallback):
    code = str(error) if type(error) is RuntimeError else None
    return {'status': 'error', 'code': code if code in CONTROL_DIAGNOSTICS else fallback}


def encoded(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False
    ).encode()


def decode(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, 'duplicate_json_key')
            result[key] = value
        return result

    return json.loads(
        raw,
        object_pairs_hook=pairs,
        parse_constant=lambda _: (_ for _ in ()).throw(RuntimeError('nonfinite_json')),
    )


def signature(info):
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


def inode(info):
    return (info.st_dev, info.st_ino)


def present(path):
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def directory(path, private=False, system=False):
    for item in (path, *path.parents):
        info = item.lstat()
        require(stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode), 'directory_link')
    info = path.lstat()
    require(
        info.st_uid in ((0, os.getuid()) if system else (os.getuid(),))
        and not info.st_mode & 0o022,
        'directory_custody',
    )
    if private:
        require(stat.S_IMODE(info.st_mode) == 0o700, 'directory_mode')
    return info


def file_bytes(path, *, cap=134217728, private=False, system=False):
    # Only the pinned Python and Node are hashed as system binaries, and every
    # file read here keeps the single-link rule. Brave is accepted by signature.
    require(not system or path in {Path(PY), Path(NODE)}, 'system_binary_path_denied')
    directory(path.parent, system=system)
    before = path.lstat()
    require(
        stat.S_ISREG(before.st_mode)
        and before.st_uid in ((0, os.getuid()) if system else (os.getuid(),))
        and before.st_nlink == 1
        and not before.st_mode & 0o022
        and before.st_size <= cap,
        'file_custody',
    )
    if private:
        require(
            before.st_uid == os.getuid() and stat.S_IMODE(before.st_mode) == 0o600,
            'private_file_mode',
        )
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        opened = os.fstat(stream.fileno())
        raw = stream.read(cap + 1)
        ended = os.fstat(stream.fileno())
    require(
        signature(before) == signature(opened) == signature(ended) == signature(path.lstat())
        and len(raw) == before.st_size,
        'file_changed',
    )
    return raw


def _sealed_candidate():
    """Candidate constants, executed only from bytes pinned by this release's manifest."""
    directory(APP, True)
    directory(CODE, True)
    current = decode(file_bytes(APP / 'current.json', cap=4096, private=True))
    require(
        type(current) is dict
        and current.get('release') == str(CODE)
        and type(current.get('releaseManifestSha256')) is str,
        'current_binding',
    )
    raw = file_bytes(APP / 'release-manifest.json', cap=2097152, private=True)
    require(
        hashlib.sha256(raw).hexdigest() == current['releaseManifestSha256'],
        'release_manifest_changed',
    )
    files = decode(raw).get('files')
    require(
        type(files) is dict and type(files.get(CANDIDATE_FILE)) is str, 'release_missing_runtime'
    )
    source = file_bytes(CODE / CANDIDATE_FILE, cap=65536)
    require(hashlib.sha256(source).hexdigest() == files[CANDIDATE_FILE], 'release_file_changed')
    constants = {'__name__': 'candidate_constants', '__file__': str(CODE / CANDIDATE_FILE)}
    exec(compile(source, str(CODE / CANDIDATE_FILE), 'exec'), constants)
    require(constants['APP'] == APP and constants['DATA'] != APP, 'installed_pinned_entry_required')
    return constants


try:
    _CANDIDATE = _sealed_candidate()
except Exception:
    if __name__ != '__main__':
        raise
    print(json.dumps({'status': 'error', 'code': 'local_launcher_rejected'}))
    raise SystemExit(2)
GOAL = _CANDIDATE['GOAL']
DATA = _CANDIDATE['DATA']
SOCKET = DATA / 'controller.sock'
STATE = DATA / 'controller.json'
PY = _CANDIDATE['PYTHON']
NODE = _CANDIDATE['NODE']
BRAVE = _CANDIDATE['BRAVE']
# Python and Node keep their exact hashes. Brave updates itself, so it is accepted
# by its code signature at its fixed path (brave_signed), not by a hash.
PINS = {PY: _CANDIDATE['PYTHON_SHA256'], NODE: _CANDIDATE['NODE_SHA256']}
BRAVE_BUNDLE = Path(_CANDIDATE['BRAVE_BUNDLE'])
BRAVE_REQUIREMENT = _CANDIDATE['BRAVE_REQUIREMENT']
CODESIGN = _CANDIDATE['CODESIGN']
PORTS = dict(_CANDIDATE['PORTS'])
# Owner holds real records in this candidate: Career is read from its source, read-only.
REAL_CAREER_ENABLED = _CANDIDATE['CAREER_FOR_OWNER'] is True


def new_file(path, value):
    directory(path.parent, True)
    raw = value if type(value) is bytes else encoded(value) + b'\n'
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def lock_file(path, *, create=True):
    directory(DATA, True)
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(path, flags | (os.O_CREAT if create else 0), 0o600)
    try:
        info = os.fstat(fd)
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == 0o600
            and signature(info) == signature(path.lstat()),
            'lock_custody',
        )
    except BaseException:
        os.close(fd)
        raise
    return fd


@contextmanager
def lifecycle_lock(name, *, timeout=0, create=True):
    path = DATA / name
    fd = lock_file(path, create=create)
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                require(time.monotonic() < deadline, 'controller_lifecycle_busy')
                time.sleep(0.05)
            else:
                break
        require(signature(os.fstat(fd)) == signature(path.lstat()), 'lock_changed')
        yield
    finally:
        os.close(fd)


def peer_uid(channel):
    # Darwin getpeereid is the authority, with no platform/TCP fallback.
    libc = ctypes.CDLL(None, use_errno=True)
    operation = getattr(libc, 'getpeereid', None)
    require(operation is not None, 'peer_identity_unavailable')
    uid, gid = ctypes.c_uint(), ctypes.c_uint()
    require(
        operation(channel.fileno(), ctypes.byref(uid), ctypes.byref(gid)) == 0
        and uid.value == os.getuid(),
        'peer_identity_denied',
    )
    return uid.value


def peer_pid(channel):
    # Darwin sys/un.h SOL_LOCAL (0), LOCAL_PEERPID (2). This is the connected
    # peer reported by the kernel. The PID file is only a comparison value.
    try:
        pid = channel.getsockopt(0, 2)
    except OSError:
        raise RuntimeError('controller_peer_unproved') from None
    require(pid > 0, 'controller_peer_unproved')
    return pid


def require_current_peer(channel, saved_pid, started_process):
    peer_uid(channel)
    pid = peer_pid(channel)
    require(
        pid == saved_pid
        and (
            started_process is None or started_process.poll() is None and pid == started_process.pid
        ),
        'controller_peer_unproved',
    )
    libproc = ctypes.CDLL('/usr/lib/libproc.dylib')
    executable = ctypes.create_string_buffer(4096)
    require(
        libproc.proc_pidpath(pid, executable, len(executable)) > 0
        and os.fsdecode(executable.value) == PY,
        'controller_peer_unproved',
    )


class Seal:
    def __init__(self):
        self.pin = None

    def verify(self):
        directory(APP, True)
        directory(CODE, True)
        current = decode(file_bytes(APP / 'current.json', cap=4096, private=True))
        require(
            type(current) is dict
            and set(current) == {'schema', 'release', 'releaseManifestSha256'}
            and current['schema'] == 'grove-app-current/v1'
            and current['release'] == str(CODE)
            and type(current['releaseManifestSha256']) is str
            and re.fullmatch(r'[a-f0-9]{64}', current['releaseManifestSha256']),
            'current_binding',
        )
        raw = file_bytes(APP / 'release-manifest.json', cap=2097152, private=True)
        pin = hashlib.sha256(raw).hexdigest()
        require(
            pin == current['releaseManifestSha256'] and (self.pin is None or self.pin == pin),
            'release_manifest_changed',
        )
        manifest = decode(raw)
        require(
            type(manifest) is dict
            and set(manifest) == {'schema', 'goal', 'files', 'modes'}
            and manifest['schema'] == 'grove-app-release/v1'
            and manifest['goal'] == GOAL
            and type(manifest['files']) is dict
            and 1 <= len(manifest['files']) <= 5000
            and type(manifest['modes']) is dict
            and set(manifest['modes']) == set(manifest['files'])
            and all(
                type(mode) is int and mode in (0o600, 0o700) for mode in manifest['modes'].values()
            ),
            'release_manifest_shape',
        )
        declared, modes = manifest['files'], manifest['modes']
        require(all(path in declared for path in REQUIRED), 'release_missing_runtime')
        for name, expected in declared.items():
            item = PurePosixPath(name)
            require(
                type(name) is str
                and name == str(item)
                and not item.is_absolute()
                and '..' not in item.parts
                and all(part not in ('', '.') for part in item.parts)
                and type(expected) is str
                and re.fullmatch(r'[a-f0-9]{64}', expected),
                'release_file_entry',
            )
            require(
                hashlib.sha256(file_bytes(CODE / name)).hexdigest() == expected,
                'release_file_changed',
            )
            require(
                stat.S_IMODE((CODE / name).lstat().st_mode) == modes[name],
                'release_file_mode_changed',
            )
        actual = set()
        for root, dirs, files in os.walk(CODE, followlinks=False):
            directory(Path(root))
            for name in dirs:
                require(not (Path(root) / name).is_symlink(), 'release_directory_link')
            for name in files:
                item = Path(root) / name
                require(
                    not item.is_symlink() and stat.S_ISREG(item.lstat().st_mode),
                    'release_file_link_or_type',
                )
                actual.add(item.relative_to(CODE).as_posix())
        require(actual == set(declared), 'release_exact_file_closure')
        self.verify_executable(PY)
        self.pin = pin
        return pin

    def verify_executable(self, executable):
        error = {
            PY: 'python_executable_pin',
            NODE: 'node_executable_pin',
            BRAVE: 'browser_executable_pin',
        }[executable]
        path = Path(executable)
        if executable == BRAVE:
            require(brave_signed(path), error)
            return
        try:
            valid = (
                path.resolve(strict=True) == path
                and hashlib.sha256(file_bytes(path, system=True)).hexdigest() == PINS[executable]
            )
        except (OSError, RuntimeError):
            valid = False
        require(valid, error)


def brave_signed(binary, bundle=None):
    """The fixed Brave executable of a bundle that codesign accepts for Brave's Team ID.

    No link anywhere on the path, a regular file owned by root or this user, not
    group/world writable, and the bundle's main executable. Then a deep verify of
    the bundle (nested code included) against BRAVE_REQUIREMENT. The sideband
    check is left out because Brave's installer leaves unsigned Finder info.
    """
    binary, bundle = Path(binary), Path(bundle or BRAVE_BUNDLE)
    try:
        directory(binary.parent, system=True)
        info = binary.lstat()
        if not (
            binary.resolve(strict=True) == binary
            and bundle.resolve(strict=True) == bundle
            and binary.parent == bundle / 'Contents/MacOS'
            and stat.S_ISREG(info.st_mode)
            and info.st_uid in (0, os.getuid())
            and not info.st_mode & 0o022
        ):
            return False
        run = subprocess.run(
            [
                CODESIGN,
                '--verify',
                '--deep',
                '--strict=symlinks',
                '-R=' + BRAVE_REQUIREMENT,
                str(bundle),
            ],
            cwd='/',
            env=ENV,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return False
    return run.returncode == 0


def modules_after_seal(seal):
    seal.verify()
    own = str(CODE / 'demos/os-lab/control')
    sys.path.insert(0, own)
    return tuple(
        importlib.import_module(name) for name in ('runtime', 'controller', 'browser_ordinary')
    )


def publication():
    directory(DATA, True)
    state_info, socket_info = present(STATE), present(SOCKET)
    if state_info is None and socket_info is None:
        return None
    require(state_info is not None, 'controller_socket_without_state')
    require(socket_info is not None, 'controller_state_without_socket')
    return state_info, socket_info


def socket_custody(info):
    return (
        stat.S_ISSOCK(info.st_mode)
        and info.st_uid == os.getuid()
        and stat.S_IMODE(info.st_mode) == 0o600
        and info.st_nlink == 1
    )


def request(command, seal, *, started_process=None, attempt_id=None):
    require(command in COMMANDS, 'command_denied')
    slots = publication()
    require(slots is not None, 'controller_peer_unproved')
    state_info, info = slots
    try:
        state = decode(file_bytes(STATE, cap=8192, private=True))
    except (OSError, ValueError, RuntimeError):
        raise RuntimeError('controller_state') from None
    require(
        type(state) is dict
        and set(state)
        == {
            'schema',
            'ownerUid',
            'pid',
            'controllerID',
            'socket',
            'socketInode',
            'releaseManifestSha256',
        }
        and state['schema'] == 'grove-app-controller/v1'
        and type(state['ownerUid']) is int
        and state['ownerUid'] == os.getuid()
        and state['socket'] == str(SOCKET)
        and type(state['pid']) is int
        and state['pid'] > 0
        and type(state['controllerID']) is str
        and re.fullmatch(r'[a-f0-9]{32}', state['controllerID'])
        and state['releaseManifestSha256'] == seal.pin,
        'controller_state',
    )
    require(
        socket_custody(info) and list(inode(info)) == state['socketInode'],
        'controller_socket_identity',
    )
    try:
        with lifecycle_lock('controller.lock', create=False):
            pass
    except FileNotFoundError:
        raise RuntimeError('controller_peer_unproved') from None
    except RuntimeError as error:
        if str(error) != 'controller_lifecycle_busy':
            raise
    else:
        raise RuntimeError('controller_peer_unproved')
    backup = command == 'backup'
    require(
        not backup or type(attempt_id) is str and re.fullmatch(r'[a-f0-9]{32}', attempt_id),
        'backup_attempt_id',
    )
    nonce = attempt_id if backup else uuid.uuid4().hex
    sent = False
    reply_error = 'backup_result_unconfirmed' if backup else 'controller_response_binding'
    try:
        with socket.socket(socket.AF_UNIX) as channel:
            channel.settimeout(300 if backup else 60)
            channel.connect(str(SOCKET))
            require_current_peer(channel, state['pid'], started_process)
            require(
                signature(SOCKET.lstat()) == signature(info)
                and signature(STATE.lstat()) == signature(state_info),
                'controller_publication_changed',
            )
            # A failed send can deliver some or all of the command. From this
            # point an absent bound result cannot establish the backup outcome.
            body = encoded({'command': command, 'nonce': nonce})
            sent = True
            channel.sendall(body)
            channel.shutdown(socket.SHUT_WR)
            raw = bytearray()
            while True:
                block = channel.recv(4096)
                if not block:
                    break
                raw.extend(block)
                require(len(raw) <= 65536, reply_error)
    except TimeoutError:
        raise RuntimeError(
            'backup_result_unconfirmed' if backup and sent else 'controller_peer_timeout'
        ) from None
    except OSError as error:
        if backup and sent:
            raise RuntimeError('backup_result_unconfirmed') from None
        if error.errno in (errno.ENOENT, errno.ECONNREFUSED, errno.ECONNRESET, errno.EPIPE):
            raise RuntimeError('controller_peer_unproved') from None
        raise
    try:
        value = decode(raw)
    except (ValueError, RuntimeError):
        raise RuntimeError(reply_error) from None
    require(
        type(value) is dict
        and set(value) == {'schema', 'controllerID', 'nonce', 'result'}
        and value['schema'] == 'grove-app-control-response/v1'
        and value['nonce'] == nonce
        and value['controllerID'] == state['controllerID']
        and type(value['result']) is dict,
        reply_error,
    )
    result = value['result']
    if backup:
        if result.get('status') == 'error':
            require(
                set(result) == {'status', 'code'}
                and type(result['code']) is str
                and re.fullmatch(r'[a-z_]{1,96}', result['code']),
                reply_error,
            )
        else:
            require(
                set(result)
                == {'status', 'attemptID', 'receipt', 'sessionRenewalRequired', 'career_operations'}
                and result['status'] == 'backed_up'
                and type(result['receipt']) is str
                and result['attemptID'] == attempt_id
                and result['receipt']
                == str(DATA / 'backups' / ('controller-' + attempt_id + '.json'))
                and result['sessionRenewalRequired'] is True
                and type(result['career_operations']) is int
                and result['career_operations'] == 0,
                reply_error,
            )
    return result


class Controller:
    def __init__(self, seal):
        self.seal = seal
        rt_module, self.api, browser_module = modules_after_seal(seal)
        self.data_inode = inode(directory(DATA, True))
        authority = decode(file_bytes(DATA / 'app-authority.json', cap=4096, private=True))
        require(
            authority.get('schema') == 'grove-app-authority/v1'
            and authority.get('goal') == 'CONSOLIDACION-PRIVADA'
            and authority.get('ownerUid') == os.getuid(),
            'existing_data_authority_required',
        )
        directory(DATA / 'run', True)
        self.rt = rt_module.Runtime(
            code=CODE, runtime=CODE / 'public-runtime', receipts=DATA / 'controller-receipts'
        )
        from backup_generations import selected_examples

        self.contexts = {'owner': DATA / 'contexts/owner', 'examples': selected_examples(DATA)}
        for realm, context in self.contexts.items():
            rt_module.load_context(context)
            for store, database in (
                ('workspace', 'personal-tasks.sqlite'),
                ('finance', 'finance.sqlite'),
                ('attention', 'attention-preferences.sqlite'),
            ):
                path = context / 'stores' / store / database
                info = path.lstat()
                require(
                    stat.S_ISREG(info.st_mode)
                    and info.st_uid == os.getuid()
                    and info.st_nlink == 1
                    and stat.S_IMODE(info.st_mode) == 0o600,
                    'preinitialized_store_required',
                )
        self.browser_class = browser_module.BrowserOrdinary
        import exchange_rates

        self.rates = exchange_rates.Background(CODE)
        import calendar_feed

        self.calendar = calendar_feed.Background(CODE)
        self.id = uuid.uuid4().hex
        self.servers = {}
        self.browsers = {}
        self.activated = {}
        self.cleanup_pending = set()
        self.running = True
        self.listener = None
        self.socket_signature = self.state_signature = None
        self.lock = threading.RLock()
        self.pending = queue.Queue(maxsize=4)
        self.wake_read, self.wake_write = os.pipe()
        os.set_blocking(self.wake_write, False)
        self.run = DATA / 'run' / uuid.uuid4().hex[:12]
        self.run.mkdir(mode=0o700)
        self.audit_path = self.run / 'controller-events.ndjson'
        new_file(self.audit_path, b'')

    def audit(self, event, realm=None, error=None):
        value = {'at': datetime.now(timezone.utc).isoformat(), 'event': event}
        if realm in ('owner', 'examples'):
            value['realm'] = realm
        if error is not None:
            value['error_class'] = type(error).__name__
        raw = encoded(value) + b'\n'
        before = self.audit_path.lstat()
        require(
            stat.S_ISREG(before.st_mode)
            and before.st_uid == os.getuid()
            and before.st_nlink == 1
            and stat.S_IMODE(before.st_mode) == 0o600,
            'audit_custody',
        )
        if before.st_size + len(raw) > 65536:
            return
        fd = os.open(self.audit_path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
        try:
            require(signature(os.fstat(fd)) == signature(before), 'audit_changed')
            os.write(fd, raw)
        finally:
            os.close(fd)

    def status(self):
        return {
            'status': 'ready',
            'controllerID': self.id,
            'releaseManifestSha256': self.seal.pin,
            'contexts': {realm: self.realm_status(realm) for realm in self.contexts},
            'career_started_or_stopped': False,
        }

    def realm_status(self, realm):
        server, browser = self.servers.get(realm), self.browsers.get(realm)
        running = (
            server is not None and server.process is not None and server.process.poll() is None
        )
        healthy = (
            running
            and server.ready is not None
            and server.thread is not None
            and server.thread.is_alive()
        )
        delivered = bool(
            healthy
            and browser is not None
            and browser.alive()
            and not server.broker.session_revoked.is_set()
            and time.monotonic() - self.activated.get(realm, -1e20) < 14395
        )
        return {
            'serverRunning': running,
            'browserWindowObserved': False,
            'sessionDelivered': delivered,
            'backendHealth': 'ready'
            if healthy
            else ('failed' if server is not None else 'inactive'),
            'cleanupPending': realm in self.cleanup_pending or server is not None and not healthy,
            'origin': server.origin if healthy else None,
        }

    def wake(self):
        try:
            os.write(self.wake_write, b'e')
        except BlockingIOError:
            pass

    def enqueue_examples(self):
        self.pending.put_nowait('open_examples')
        self.wake()

    def stop_realm(self, realm):
        self.activated.pop(realm, None)
        self.cleanup_pending.add(realm)
        try:
            browser = self.browsers.get(realm)
            if browser is not None:
                browser.stop()
                self.browsers.pop(realm)
        finally:
            # A handoff cleanup error must not leave the backend listener open.
            server = self.servers.get(realm)
            if server is not None:
                stopped = server.stop()
                require(
                    server.process is None and stopped['cleanup_complete'],
                    'controller_cleanup_unconfirmed',
                )
                self.servers.pop(realm)
                if stopped['status'] == 'failed_stop':
                    self.audit('failed_backend_confirmed_closed', realm)
        self.cleanup_pending.discard(realm)

    def stop_all_realms(self):
        failures = []
        for realm in self.contexts:
            try:
                self.stop_realm(realm)
            except Exception as error:
                failures.append(type(error).__name__)
        return failures

    def open(self, realm, renew=False):
        require(realm in self.contexts, 'realm_denied')
        with self.lock:
            self.seal.verify()
            self.seal.verify_executable(BRAVE)
            # The price is asked for in the background: no internet never delays opening.
            self.rates.start()
            # My calendar only when my own space opens; the examples have invented events.
            if realm == 'owner':
                self.calendar.start()
            browser = self.browsers.get(realm)
            if (
                not renew
                and self.realm_status(realm)['sessionDelivered']
                and realm not in self.cleanup_pending
            ):
                try:
                    browser.focus()
                except (OSError, ValueError, RuntimeError):
                    self.seal.verify_executable(BRAVE)
                else:
                    self.audit('public_origin_dispatched', realm)
                    return self.status()
            self.seal.verify_executable(NODE)
            self.stop_realm(realm)
            server = self.api.Server(
                self.rt,
                self.contexts[realm],
                port=PORTS[realm],
                career=realm == 'owner' and REAL_CAREER_ENABLED,
                examples_opener=self.enqueue_examples if realm == 'owner' else None,
            )
            self.servers[realm] = server
            try:
                server.start()
                browser = self.browser_class(server.activation.parent, server.ready)
                self.browsers[realm] = browser
                browser.open_only()
                browser.activate(server.code, server.activation)
                require(
                    server.process.poll() is None and not server.activation.exists(),
                    'activation_unconfirmed',
                )
                server.code = None
                self.activated[realm] = time.monotonic()
                self.audit('activated', realm)
                return self.status()
            except BaseException as error:
                try:
                    self.audit('open_failed', realm, error)
                finally:
                    self.stop_realm(realm)
                raise

    def backup(self, attempt_id):
        with self.lock:
            self.seal.verify()
            import backup_attempt
            from recovery import Recovery

            folder, _ = backup_attempt.paths(attempt_id)
            backup_attempt.intent_for(folder, attempt_id, self.seal.pin)
            require(not os.path.lexists(folder / 'claim.json'), 'backup_already_dispatched')
            require(not self.stop_all_realms(), 'controller_cleanup_unconfirmed')
            result = backup_attempt.capture(
                Recovery(self.rt), self.contexts, attempt_id, self.seal.pin
            )
            self.audit('backed_up')
            return result

    def dispatch(self, command, attempt_id=None):
        if command == 'status':
            return self.status()
        if command in ('open_owner', 'open_examples', 'renew_owner', 'renew_examples'):
            mode, realm = command.split('_', 1)
            return self.open(realm, renew=mode == 'renew')
        if command == 'backup':
            return self.backup(attempt_id)
        if command == 'stop':
            with self.lock:
                require(not self.stop_all_realms(), 'controller_cleanup_unconfirmed')
                self.running = False
                return {'status': 'stopping', 'ownedChildrenOnly': True, 'career_operations': 0}
        raise RuntimeError('command_denied')

    def bind(self):
        require(publication() is None, 'controller_peer_unproved')
        require(inode(directory(DATA, True)) == self.data_inode, 'controller_publication_changed')
        self.listener = socket.socket(socket.AF_UNIX)
        # This daemon has not started other threads yet. Set the socket's
        # private mode at creation time, before publishing either pathname.
        mask = os.umask(0o177)
        try:
            self.listener.bind(str(SOCKET))
        finally:
            os.umask(mask)
        info = SOCKET.lstat()
        require(socket_custody(info), 'controller_socket_identity')
        self.socket_signature = signature(info)
        self.listener.listen(4)
        value = {
            'schema': 'grove-app-controller/v1',
            'ownerUid': os.getuid(),
            'pid': os.getpid(),
            'controllerID': self.id,
            'socket': str(SOCKET),
            'socketInode': list(inode(info)),
            'releaseManifestSha256': self.seal.pin,
        }
        fd = os.open(STATE, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            try:
                stream.write(encoded(value) + b'\n')
                stream.flush()
                os.fsync(stream.fileno())
            finally:
                self.state_signature = signature(os.fstat(stream.fileno()))

    def check_publication(self):
        require(inode(directory(DATA, True)) == self.data_inode, 'controller_publication_changed')
        for path, expected in ((SOCKET, self.socket_signature), (STATE, self.state_signature)):
            if expected is None:
                continue  # Startup failed before creating this entry.
            info = present(path)
            require(
                info is not None and signature(info) == expected, 'controller_publication_changed'
            )

    def remove_publication(self):
        self.check_publication()
        # Validate both entries before removing either. A failed bind may
        # clean the socket it created without removing a preexisting state.
        if self.socket_signature is not None:
            SOCKET.unlink()
        if self.state_signature is not None:
            STATE.unlink()

    def serve(self, startup_fd):
        try:
            self.bind()
            self.audit('controller_ready')
            os.write(startup_fd, b'1')
        finally:
            os.close(startup_fd)
        with selectors.DefaultSelector() as selected:
            selected.register(self.listener, selectors.EVENT_READ, 'socket')
            selected.register(self.wake_read, selectors.EVENT_READ, 'wake')
            while self.running:
                # A pending local control request gets its turn before an
                # internally queued browser action from the same event set.
                events = sorted(selected.select(), key=lambda event: event[0].data == 'wake')
                for key, _ in events:
                    if not self.running:
                        break
                    if key.data == 'wake':
                        os.read(self.wake_read, 4096)
                        try:
                            command = self.pending.get_nowait()
                        except queue.Empty:
                            continue
                        if not self.running:
                            break
                        try:
                            self.dispatch(command)
                        except Exception as error:
                            try:
                                self.audit('queued_open_failed', 'examples', error)
                            except (OSError, RuntimeError):
                                pass
                        finally:
                            if self.running and not self.pending.empty():
                                self.wake()
                        continue
                    channel, _ = self.listener.accept()
                    with channel:
                        nonce = None
                        try:
                            channel.settimeout(5)
                            peer_uid(channel)
                            raw = bytearray()
                            while True:
                                block = channel.recv(4096)
                                if not block:
                                    break
                                raw.extend(block)
                                require(len(raw) <= 4096, 'control_request_bound')
                            value = decode(raw)
                            require(
                                type(value) is dict
                                and set(value) == {'command', 'nonce'}
                                and value['command'] in COMMANDS
                                and type(value['nonce']) is str
                                and re.fullmatch(r'[a-f0-9]{32}', value['nonce']),
                                'control_request_denied',
                            )
                            nonce = value['nonce']
                            self.check_publication()
                            self.seal.verify()
                            result = self.dispatch(value['command'], nonce)
                        except Exception as error:
                            try:
                                self.audit('command_failed', error=error)
                            except (OSError, RuntimeError):
                                pass
                            result = reported_error(error, 'local_operation_failed')
                        try:
                            channel.sendall(
                                encoded(
                                    {
                                        'schema': 'grove-app-control-response/v1',
                                        'controllerID': self.id,
                                        'nonce': nonce,
                                        'result': result,
                                    }
                                )
                            )
                        except OSError:
                            pass

    def close(self):
        failures = self.stop_all_realms()
        if not self.rates.stop():
            failures.append('exchange_rates_running')
        if not self.calendar.stop():
            failures.append('calendar_running')
        if self.listener is not None:
            self.listener.close()
        for descriptor in (self.wake_read, self.wake_write):
            os.close(descriptor)
        if not failures:
            try:
                self.remove_publication()
            except Exception as error:
                failures.append(type(error).__name__)
        new_file(
            self.run / 'controller-exit.json',
            {
                'schema': 'grove-app-controller-exit/v1',
                'status': 'FAIL_CLEANUP' if failures else 'stopped',
                'failure_classes': failures,
                'career_operations': 0,
            },
        )
        require(not failures, 'controller_cleanup_unconfirmed')


def daemon(seal, startup_fd):
    require(startup_fd > 2 and stat.S_ISFIFO(os.fstat(startup_fd).st_mode), 'startup_pipe_required')
    with lifecycle_lock('controller.lock'):
        controller = Controller(seal)

        def interrupted(_number, _frame):
            controller.running = False
            try:
                os.write(controller.wake_write, b'x')
            except OSError:
                pass

        signal.signal(signal.SIGTERM, interrupted)
        signal.signal(signal.SIGINT, interrupted)
        try:
            controller.serve(startup_fd)
        finally:
            controller.close()
    return 0


def start(seal):
    # The CLI owns startup.lock across classification, spawn and request.
    # A partial or unverifiable publication is evidence to preserve.
    if publication() is not None:
        return request('status', seal)
    with lifecycle_lock('controller.lock'):
        pass
    seal.verify()
    read_fd, write_fd = os.pipe()
    try:
        try:
            process = subprocess.Popen(
                [PY, '-I', '-S', '-B', str(ENTRY), '_daemon', str(write_fd)],
                cwd='/',
                env=ENV,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
                pass_fds=(write_fd,),
            )
        finally:
            os.close(write_fd)
        try:
            with selectors.DefaultSelector() as ready:
                ready.register(read_fd, selectors.EVENT_READ)
                require(ready.select(55), 'controller_start_timeout')
            require(
                os.read(read_fd, 1) == b'1' and process.poll() is None, 'controller_start_failed'
            )
            return request('status', seal, started_process=process)
        except BaseException:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    raise RuntimeError('controller_cleanup_unconfirmed') from None
            raise
    finally:
        os.close(read_fd)


def refresh_rates(seal):
    modules_after_seal(seal)
    import exchange_rates

    if present(DATA) is None:
        return {'status': 'error', 'code': 'data_missing'}
    print('Consultando el tipo de cambio...', file=sys.stderr, flush=True)
    try:
        result, text = exchange_rates.refresh(CODE)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return reported_error(error, 'exchange_rates_failed')
    print(text, file=sys.stderr, flush=True)
    if result['status'] == 'busy':
        print(
            'Ya se estaba consultando. Espera unos segundos y vuelve a intentarlo.',
            file=sys.stderr,
            flush=True,
        )
    return result


def answer(prompt, limit):
    """One line typed in the Terminal; hidden when it is a key. Empty without a Terminal."""
    import getpass

    try:
        if sys.stdin.isatty():
            return getpass.getpass(prompt) if limit > 64 else input(prompt)
        return sys.stdin.readline(limit + 1)[: limit + 1]
    except (EOFError, KeyboardInterrupt, OSError):
        return ''


def calendar_access(command, seal):
    modules_after_seal(seal)
    import calendar_feed

    if present(DATA) is None:
        return {'status': 'error', 'code': 'data_missing'}
    say = lambda text: print(text, file=sys.stderr, flush=True)
    try:
        if command == 'disconnect_calendar':
            sure = (
                answer(
                    'Se olvidarán las direcciones y los eventos guardados aquí. Tu calendario en Google no cambia.\n'
                    'Escribe sí para desconectar: ',
                    16,
                )
                .strip()
                .lower()
            )
            if sure not in ('sí', 'si'):
                say('No se desconectó nada.')
                return {'status': 'cancelled'}
            result = calendar_feed.disconnect()
            say(
                'Calendarios desconectados.'
                if result['status'] == 'disconnected'
                else 'No había calendarios conectados.'
            )
            return result
        if command == 'connect_calendar':
            say(
                'En Google Calendar, en la computadora: Configuración → tu calendario → «Integrar el calendario» → '
                '«Dirección secreta en formato iCal». Cópiala y pégala aquí.'
            )
            text = answer('Dirección (no se verá al pegarla): ', 1024)
            result = calendar_feed.connect(text)
            text = None
            if result['status'] == 'error':
                say(
                    {
                        'calendar_address_refused': 'Eso no parece una dirección de un calendario de Google. No se guardó nada.',
                        'calendar_limit': 'Ya hay 5 calendarios conectados. No se guardó nada.',
                    }.get(result['code'], 'No se guardó nada.')
                )
                return result
            if result['status'] == 'busy':
                say(
                    'Se estaba consultando el calendario. Espera unos segundos y vuelve a intentarlo.'
                )
                return result
            say(
                'Ese calendario ya estaba conectado.'
                if result['status'] == 'already_connected'
                else 'Dirección guardada en esta Mac.'
            )
        say('Consultando tu calendario...')
        fetched, summary = calendar_feed.refresh(CODE)
        say(summary)
        if fetched['status'] == 'busy':
            say('Ya se estaba consultando. Espera unos segundos y vuelve a intentarlo.')
        return {
            **fetched,
            **({'connected': result['status']} if command == 'connect_calendar' else {}),
        }
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return reported_error(error, 'calendar_failed')


def execute(command, seal, attempt_id=None):
    if command == REFRESH:
        return refresh_rates(seal)
    if command in CALENDAR:
        return calendar_access(command, seal)
    if command in ('backup', 'backup_status'):
        modules_after_seal(seal)
        import backup_attempt

        if command == 'backup_status':
            return (
                backup_attempt.lookup(attempt_id, seal.pin)
                if attempt_id
                else backup_attempt.inventory(seal.pin)
            )
        attempt_id = attempt_id or uuid.uuid4().hex
        if not backup_attempt.reserve(attempt_id, seal.pin):
            return backup_attempt.lookup(attempt_id, seal.pin)
        print('Intento de respaldo ' + attempt_id, file=sys.stderr, flush=True)
        try:
            with lifecycle_lock('startup.lock', timeout=55):
                ready = start(seal)
                if ready.get('status') != 'ready':
                    return {
                        'status': 'error',
                        'code': 'backup_result_unconfirmed',
                        'attemptID': attempt_id,
                    }
                result = request('backup', seal, attempt_id=attempt_id)
                return {**result, 'attemptID': attempt_id}
        except Exception as error:
            return {**reported_error(error, 'backup_result_unconfirmed'), 'attemptID': attempt_id}
    opening = command.startswith(('open_', 'renew_'))
    if opening:
        seal.verify_executable(BRAVE)
    if not opening and command != 'start' and present(DATA) is None:
        return {'status': 'stopped'}
    with lifecycle_lock('startup.lock', timeout=55):
        if command == 'start' or opening:
            result = start(seal)
            if command == 'start' or result['status'] != 'ready':
                return result
            return request(command, seal)
        if publication() is None:
            with lifecycle_lock('controller.lock'):
                return {'status': 'stopped'}
        result = request(command, seal)
        if command != 'stop' or result['status'] == 'error':
            return result
        require(result['status'] == 'stopping', 'controller_response_binding')
        with lifecycle_lock('controller.lock', timeout=25, create=False):
            require(publication() is None, 'controller_cleanup_unconfirmed')
        return {**result, 'status': 'stopped', 'controllerPublicationRemoved': True}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    require(
        (len(argv) == 1 and argv[0] in COMMANDS | {'start', 'backup_status', REFRESH} | CALENDAR)
        or (
            len(argv) == 2
            and argv[0] in ('backup', 'backup_status')
            and re.fullmatch(r'[0-9a-f]{32}', argv[1])
        )
        or (len(argv) >= 1 and argv[0] == 'generations')
        or (len(argv) == 2 and argv[0] == '_daemon' and re.fullmatch(r'[0-9]{1,8}', argv[1])),
        'command_denied',
    )
    require(
        Path(__file__).absolute() == ENTRY and Path(sys.executable).resolve() == Path(PY),
        'installed_pinned_entry_required',
    )
    seal = Seal()
    seal.verify()
    command = argv[0]
    if command == '_daemon':
        return daemon(seal, int(argv[1]))
    if command == 'generations':
        modules_after_seal(seal)
        from backup_generations import main as generations

        result = generations(argv[1:])
    else:
        result = execute(command, seal, argv[1] if len(argv) == 2 else None)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 2 if result.get('status') == 'error' else 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps(reported_error(error, 'local_launcher_rejected')))
        raise SystemExit(2)
