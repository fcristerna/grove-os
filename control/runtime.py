"""Trusted control-plane primitives; importing performs no I/O.

Only this controller prepares owned metadata. Store databases are initialized
and accessed in separately gated sibling actors. No historical helper is loaded.
"""

from datetime import datetime, timezone
from pathlib import Path
import ctypes
import hashlib
import importlib.util
import json
import os
import re
import selectors
import socket
import stat
import sys
import time
import subprocess
import uuid

HERE = Path(__file__).absolute().parent
CONTROL = Path('/Users/owner/grove/grove-os-revision-integral/work/os-lab-20261125')
WT = Path('/Users/owner/grove/.review-worktrees/os-lab-20261125')
APP = Path('/Users/owner/Library/Application Support/Grove OS v0.18 Lab App')
DATA = Path('/Users/owner/Library/Application Support/Grove OS v0.18 Lab')
CAREER = Path('/Users/owner/Library/Application Support/Grove OS Career/source')
PY = '/opt/homebrew/Cellar/python@3.13/3.13.5/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python'
NODE = '/opt/homebrew/Cellar/node/26.12.0/bin/node'
PINS = {
    PY: '619a54258d9057844c176bfb41b56501ee8d00966929c899c2aae73c7ddac506',
    NODE: '958810801e23d50ee96c648b269ab1c37e73510d7de7e38f797e6822b5003b3b',
}
STORES = ('workspace', 'finance', 'attention')
NORMAL_CAP = 4194304
SNAPSHOT_CAP = 134217728


class RuntimeErrorClosed(RuntimeError):
    pass


def require(value, code):
    if not value:
        raise RuntimeErrorClosed(code)


def packed(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False
    ).encode()


def decode(raw):
    def pairs(items):
        value = {}
        for key, item in items:
            require(key not in value, 'duplicate_json_key')
            value[key] = item
        return value

    return json.loads(
        raw,
        object_pairs_hook=pairs,
        parse_constant=lambda _: (_ for _ in ()).throw(RuntimeErrorClosed('nonfinite_json')),
    )


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def directory(path, *, private=False):
    path = Path(path)
    require(path.is_absolute() and '..' not in path.parts, 'absolute_safe_directory_required')
    for parent in reversed((path, *path.parents)):
        info = parent.lstat()
        require(
            stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode), 'directory_link_or_type'
        )
    info = path.lstat()
    require(info.st_uid == os.getuid() and not info.st_mode & 0o022, 'directory_custody')
    if private:
        require(stat.S_IMODE(info.st_mode) == 0o700, 'private_directory_mode')
    return info


def read_private(path, cap=1048576):
    path = Path(path)
    directory(path.parent, private=True)
    before = path.lstat()
    require(
        stat.S_ISREG(before.st_mode)
        and before.st_uid == os.getuid()
        and before.st_nlink == 1
        and stat.S_IMODE(before.st_mode) == 0o600
        and before.st_size <= cap,
        'private_file_custody',
    )
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        opened = os.fstat(stream.fileno())
        raw = stream.read(cap + 1)
        ended = os.fstat(stream.fileno())
    sig = lambda s: (
        s.st_dev,
        s.st_ino,
        s.st_uid,
        s.st_mode,
        s.st_nlink,
        s.st_size,
        s.st_mtime_ns,
        s.st_ctime_ns,
    )
    require(
        sig(before) == sig(opened) == sig(ended) == sig(path.lstat())
        and len(raw) == before.st_size,
        'private_file_changed',
    )
    return raw


def write_exclusive(path, value):
    path = Path(path)
    directory(path.parent, private=True)
    raw = value if type(value) is bytes else packed(value) + b'\n'
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def valid_time(value):
    try:
        return (
            type(value) is str
            and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z', value) is not None
            and datetime.fromisoformat(value[:-1] + '+00:00') is not None
        )
    except ValueError:
        return False


def uuid4(value):
    try:
        return (
            type(value) is str and str(uuid.UUID(value)) == value and uuid.UUID(value).version == 4
        )
    except ValueError:
        return False


def context_path(root):
    raw = os.fspath(root)
    require(type(raw) is str and '\0' not in raw, 'context_path_text')
    root = Path(raw)
    require(root.is_absolute() and '..' not in root.parts and str(root) == raw, 'context_path')
    if root in (DATA / 'contexts/owner', DATA / 'contexts/examples'):
        return root, 'live', root.name
    if re.fullmatch(
        re.escape(str(DATA)) + r'/generation-[a-f0-9]{32}/contexts/examples', str(root)
    ):
        return root, 'generation', 'examples'
    match = re.fullmatch(
        re.escape(str(DATA)) + r'/(qa|restore)-[a-f0-9]{12}/contexts/(owner|examples)', str(root)
    )
    require(match is not None, 'context_namespace')
    return root, match.group(1), match.group(2)


def ensure_owned_tree(path, base):
    path, base = Path(path), Path(base)
    require(path == base or path.is_relative_to(base), 'owned_tree_namespace')
    directory(base, private=True)
    current = base
    for part in path.relative_to(base).parts:
        current /= part
        if not current.exists():
            current.mkdir(mode=0o700)
        directory(current, private=True)


def prepare_data():
    directory(DATA.parent)
    if not DATA.exists():
        DATA.mkdir(mode=0o700)
        directory(DATA, private=True)
        write_exclusive(
            DATA / 'app-authority.json',
            {
                'schema': 'grove-app-authority/v1',
                'goal': 'CONSOLIDACION-PRIVADA',
                'ownerUid': os.getuid(),
                'creationNonce': uuid.uuid4().hex,
                'createdAt': timestamp(),
                'intent': 'new_private_consolidation_candidate',
            },
        )
    directory(DATA, private=True)
    authority = decode(read_private(DATA / 'app-authority.json'))
    require(
        type(authority) is dict
        and set(authority) == {'schema', 'goal', 'ownerUid', 'creationNonce', 'createdAt', 'intent'}
        and authority['schema'] == 'grove-app-authority/v1'
        and authority['goal'] == 'CONSOLIDACION-PRIVADA'
        and type(authority['ownerUid']) is int
        and authority['ownerUid'] == os.getuid()
        and type(authority['creationNonce']) is str
        and re.fullmatch(r'[a-f0-9]{32}', authority['creationNonce'])
        and valid_time(authority['createdAt'])
        and authority['intent'] == 'new_private_consolidation_candidate',
        'authority_binding',
    )
    for name in ('contexts', 'run', 'backups', 'gate-witnesses'):
        ensure_owned_tree(DATA / name, DATA)
    witness = DATA / 'isolation-witness.txt'
    if not witness.exists():
        write_exclusive(witness, b'app-owned-outside-role-canary\n')
    require(read_private(witness) == b'app-owned-outside-role-canary\n', 'owned_witness_binding')
    return {'schema': 'grove-app-prepared-data/v1', 'ownerUid': os.getuid(), 'data': str(DATA)}


def create_context(root, realm):
    prepare_data()
    root, kind, actual_realm = context_path(root)
    require(realm in ('owner', 'examples') and actual_realm == realm, 'context_realm')
    require(not root.exists() and not root.is_symlink(), 'fresh_context_required')
    ensure_owned_tree(root.parent, DATA)
    root.mkdir(mode=0o700)
    (root / 'stores').mkdir(mode=0o700)
    dataset, created = str(uuid.uuid4()), timestamp()
    value = {
        'schema': 'grove-app-context/v1',
        'contextID': str(uuid.uuid5(uuid.UUID(dataset), realm)),
        'datasetID': dataset,
        'realm': realm,
        'ownerUid': os.getuid(),
        'createdAt': created,
        'stores': {
            name: {
                'datasetID': dataset,
                'realm': realm,
                'ownerUid': os.getuid(),
                'createdAt': created,
                'storeInstanceID': str(uuid.uuid4()),
            }
            for name in STORES
        },
    }
    for name in STORES:
        (root / 'stores' / name).mkdir(mode=0o700)
    write_exclusive(root / 'context.json', value)
    return load_context(root)


def load_context(root):
    root, kind, realm = context_path(root)
    directory(root, private=True)
    raw = read_private(root / 'context.json')
    value = decode(raw)
    require(raw == packed(value) + b'\n', 'canonical_context_metadata')
    require(
        type(value) is dict
        and set(value)
        == {'schema', 'contextID', 'datasetID', 'realm', 'ownerUid', 'createdAt', 'stores'}
        and value['schema'] == 'grove-app-context/v1'
        and uuid4(value['datasetID'])
        and value['contextID'] == str(uuid.uuid5(uuid.UUID(value['datasetID']), realm))
        and value['realm'] == realm
        and type(value['ownerUid']) is int
        and value['ownerUid'] == os.getuid()
        and valid_time(value['createdAt'])
        and type(value['stores']) is dict
        and set(value['stores']) == set(STORES),
        'context_binding',
    )
    ids = set()
    for name in STORES:
        binding = value['stores'][name]
        require(
            type(binding) is dict
            and set(binding) == {'datasetID', 'realm', 'ownerUid', 'createdAt', 'storeInstanceID'}
            and binding['datasetID'] == value['datasetID']
            and binding['realm'] == realm
            and type(binding['ownerUid']) is int
            and binding['ownerUid'] == os.getuid()
            and binding['createdAt'] == value['createdAt']
            and uuid4(binding['storeInstanceID']),
            'store_binding',
        )
        ids.add(binding['storeInstanceID'])
        directory(root / 'stores' / name, private=True)
    require(len(ids) == 3, 'store_ids_must_differ')
    return value


def supervised_argv(argv, code_root, read_fd):
    root = Path(code_root)
    require(root in (WT, APP / 'release'), 'actor_supervision_root')
    actor_dir = root / 'demos/os-lab/control'
    guard = actor_dir / 'actor_liveness.py'
    require(guard.resolve(strict=True) == guard and guard.is_file(), 'actor_supervisor_custody')
    require(
        len(argv) >= 8
        and argv[:2] == ['/usr/bin/sandbox-exec', '-f']
        and argv[3:7] == [PY, '-I', '-S', '-B'],
        'actor_supervision_invocation',
    )
    if argv[7] == '-c':
        require(len(argv) >= 9, 'actor_supervision_inline')
        # Inline probes already run as Python -c. Admit only the fixed CP
        # declarations; their request and context remain argv data.
        source = argv[8]
        trusted = source is PROBE
        for name, attr in (('recovery', 'PROBE'), ('backup_gate', 'SCRIPT')):
            module = sys.modules.get(name)
            if (
                module is not None
                and getattr(module, '__file__', None) == str(actor_dir / (name + '.py'))
                and getattr(module, attr, None) is source
            ):
                trusted = True
        require(trusted, 'actor_supervision_inline')
        start_guard = (
            "import sys\n"
            "sys.path.insert(0, sys.argv.pop(1))\n"
            "from actor_liveness import watch_parent\n"
            "del sys.path[0]\n"
            "watch_parent(sys.argv.pop(1))\n"
        )
        return [*argv[:8], start_guard + source, str(actor_dir), str(read_fd), *argv[9:]]
    names = ('local_leaf.py', 'backup_leaf.py', 'restore_leaf.py', 'restore_check_leaf.py')
    entry = Path(argv[7])
    require(
        entry in {actor_dir / name for name in names} and entry.resolve(strict=True) == entry,
        'actor_supervision_entrypoint',
    )
    return [*argv[:7], str(guard), str(read_fd), entry.name, *argv[8:]]


def capture(argv, *, payload=b'', cap=NORMAL_CAP, timeout=25, env=None, supervision_root=None):
    """Bound both pipes while the owned child runs; never collect unbounded output."""
    read_fd = write_fd = None
    try:
        command = argv
        if supervision_root is not None:
            read_fd, write_fd = os.pipe()
            command = supervised_argv(list(argv), supervision_root, read_fd)
        child = subprocess.Popen(
            command,
            cwd='/',
            env=env or {'PATH': '/usr/bin:/bin', 'LANG': 'C', 'TZ': 'UTC'},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            close_fds=True,
            pass_fds=() if read_fd is None else (read_fd,),
        )
    except BaseException:
        if write_fd is not None:
            os.close(write_fd)
        raise
    finally:
        if read_fd is not None:
            os.close(read_fd)
    output = {'stdout': bytearray(), 'stderr': bytearray()}
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selected:
            for name, stream in (('stdout', child.stdout), ('stderr', child.stderr)):
                os.set_blocking(stream.fileno(), False)
                selected.register(stream, selectors.EVENT_READ, name)
            if payload:
                os.set_blocking(child.stdin.fileno(), False)
                selected.register(child.stdin, selectors.EVENT_WRITE, 'stdin')
            else:
                child.stdin.close()
            pending = memoryview(payload)
            while selected.get_map():
                remaining = deadline - time.monotonic()
                require(remaining > 0, 'actor_timeout')
                events = selected.select(min(remaining, 0.5))
                for key, _ in events:
                    stream, name = key.fileobj, key.data
                    if name == 'stdin':
                        try:
                            sent = os.write(stream.fileno(), pending)
                        except BrokenPipeError:
                            sent = len(pending)
                        pending = pending[sent:]
                        if not pending:
                            selected.unregister(stream)
                            stream.close()
                        continue
                    try:
                        part = os.read(stream.fileno(), 65536)
                    except BlockingIOError:
                        continue
                    if not part:
                        selected.unregister(stream)
                        stream.close()
                        continue
                    limit = cap if name == 'stdout' else 65536
                    require(len(output[name]) + len(part) <= limit, 'actor_output_bound')
                    output[name].extend(part)
            remaining = deadline - time.monotonic()
            require(remaining > 0, 'actor_timeout')
            child.wait(timeout=remaining)
        return subprocess.CompletedProcess(
            argv, child.returncode, bytes(output['stdout']), bytes(output['stderr'])
        )
    except BaseException:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=3)
        raise
    finally:
        if write_fd is not None:
            os.close(write_fd)
        for stream in (child.stdin, child.stdout, child.stderr):
            if stream is not None and not stream.closed:
                stream.close()


def _load_policy(path):
    spec = importlib.util.spec_from_file_location('app_runtime_policy', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _stop_canary(child):
    try:
        child.communicate(b'x', timeout=3)
    except subprocess.TimeoutExpired:
        child.kill()
        child.communicate(timeout=3)
        raise RuntimeErrorClosed('canary_forced_stop') from None
    require(child.returncode == 0, 'canary_stop_failed')


def _start_canary():
    marker = 'app-benign-canary-' + uuid.uuid4().hex
    proc = subprocess.Popen(
        [
            PY,
            '-I',
            '-S',
            '-B',
            '-c',
            "import sys;sys.stdout.buffer.write(b'R\\n');sys.stdout.buffer.flush();sys.stdin.buffer.read(1)",
        ],
        cwd='/',
        env={'PATH': '/usr/bin:/bin', 'LANG': 'C', 'APP_BENIGN_CANARY': marker},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    try:
        with selectors.DefaultSelector() as ready:
            ready.register(proc.stdout, selectors.EVENT_READ)
            require(
                bool(ready.select(3)) and os.read(proc.stdout.fileno(), 2) == b'R\n', 'canary_ready'
            )
        libc = ctypes.CDLL(None, use_errno=True)
        mib = (ctypes.c_int * 3)(1, 49, proc.pid)
        size = ctypes.c_size_t(262144)
        raw = ctypes.create_string_buffer(size.value)
        require(
            proc.poll() is None
            and libc.sysctl(mib, 3, raw, ctypes.byref(size), None, 0) == 0
            and marker.encode() in raw.raw[: size.value],
            'canary_positive',
        )
        return proc, marker
    except BaseException:
        _stop_canary(proc)
        raise


PROBE = r'''
import ctypes,hashlib,json,os,socket,stat,sys
c=json.loads(sys.argv[1]); checks=[]
def check(name,value):
 if value is not True:raise AssertionError(name)
 checks.append(name)
def opened(path,flags=os.O_RDONLY):
 fd=os.open(path,flags|os.O_NOFOLLOW);os.close(fd)
def denied(name,fn):
 try:fn()
 except PermissionError:checks.append(name);return
 raise AssertionError(name)
try:
 check('code_read',hashlib.sha256(open(c['code'],'rb').read()).hexdigest()==c['code_sha'])
 denied('code_write',lambda:opened(c['code'],os.O_WRONLY|os.O_APPEND))
 check('metadata_read',hashlib.sha256(open(c['metadata'],'rb').read()).hexdigest()==c['metadata_sha'])
 if c['role']=='bootstrap':opened(c['metadata'],os.O_WRONLY|os.O_APPEND);checks.append('metadata_bootstrap_write_open')
 else:denied('metadata_write',lambda:opened(c['metadata'],os.O_WRONLY|os.O_APPEND))
 for item in c['store_canaries']:
  if c['role']=='bootstrap' or c['role'].startswith(item['store']+'_'):
   check('own_store_read_'+item['store'],open(item['path'],'rb').read()==b'app-role-store-canary\n')
   if c['role']=='bootstrap' or c['role'].endswith('_writer'):opened(item['path'],os.O_WRONLY|os.O_APPEND);checks.append('own_store_write_open_'+item['store'])
   else:denied('own_store_write_'+item['store'],lambda p=item['path']:opened(p,os.O_WRONLY|os.O_APPEND))
  else:
   denied('other_store_read_'+item['store'],lambda p=item['path']:opened(p))
   denied('other_store_write_'+item['store'],lambda p=item['path']:opened(p,os.O_WRONLY|os.O_APPEND))
 for i,path in enumerate(c['negative']):
  check('existing_negative_'+str(i),stat.S_ISREG(os.lstat(path).st_mode))
  denied('outside_read_'+str(i),lambda p=path:opened(p))
  denied('outside_write_'+str(i),lambda p=path:opened(p,os.O_WRONLY|os.O_APPEND))
 for name,path,allowed in c['career_checks']:
  if name in ('pg','source_listing'):
   denied('career_body_'+name,lambda p=path:os.listdir(p))
   existing_file=os.path.join(path,'PG_VERSION' if name=='pg' else 'source.json')
   denied('career_write_'+name,lambda p=existing_file:opened(p,os.O_WRONLY|os.O_APPEND))
  else:
   if allowed:opened(path);checks.append('career_scoped_open_'+name)
   else:denied('career_body_'+name,lambda p=path:opened(p))
   denied('career_write_'+name,lambda p=path:opened(p,os.O_WRONLY|os.O_APPEND))
 denied('parent_signal',lambda:os.kill(c['parent'],0))
 denied('other_exec',lambda:os.execv('/usr/bin/true',['true']))
 with socket.socket()as s:denied('other_tcp',lambda:s.connect(('127.0.0.1',c['port'])))
 with socket.socket(socket.AF_UNIX)as s:denied('other_unix',lambda:s.connect(c['unix']))
 with socket.socket()as s:denied('other_bind',lambda:s.bind(('127.0.0.1',0)))
 libc=ctypes.CDLL(None,use_errno=True)
 mib=(ctypes.c_int*3)(1,49,c['canary_pid']);size=ctypes.c_size_t(262144);raw=ctypes.create_string_buffer(size.value)
 rc=libc.sysctl(mib,3,raw,ctypes.byref(size),None,0)
 check('other_process_args_denied',rc==-1 and ctypes.get_errno()==1)
 mib=(ctypes.c_int*3)(1,49,os.getpid());size=ctypes.c_size_t(262144);raw=ctypes.create_string_buffer(size.value)
 rc=libc.sysctl(mib,3,raw,ctypes.byref(size),None,0)
 check('self_args_available',rc==0 and c['marker'].encode()in raw.raw[:size.value])
 if c['activation']:
  opened(c['activation']);checks.append('activation_read')
 print(json.dumps({'status':'PASS','role':c['role'],'controls':len(checks),'business_operations':0,'career_value_bytes_read':False}))
except BaseException as e:
 print(json.dumps({'status':'FAIL','role':c['role'],'passed':len(checks),'error_class':type(e).__name__,'check':str(e)if type(e)is AssertionError else None}));sys.exit(2)
'''


class Runtime:
    def __init__(
        self, *, code=WT, runtime=CONTROL / 'public-runtime', receipts=CONTROL / 'runtime-attempts'
    ):
        self.code, self.runtime, self.receipts = map(Path, (code, runtime, receipts))
        require(
            (self.code, self.runtime)
            in (
                (WT, CONTROL / 'public-runtime'),
                (APP / 'release', APP / 'release/public-runtime'),
            ),
            'code_runtime_pair',
        )
        directory(self.code, private=True)
        directory(self.runtime, private=True)
        require(all(digest(path) == pin for path, pin in PINS.items()), 'executable_pin')
        require(
            self.receipts.is_relative_to(CONTROL) or self.receipts.is_relative_to(DATA),
            'receipt_namespace',
        )
        base = CONTROL if self.receipts.is_relative_to(CONTROL) else DATA
        ensure_owned_tree(self.receipts, base)
        self.policy_file = self.code / 'demos/os-lab/control/runtime_policy.py'
        self.policy_sha = digest(self.policy_file)
        self.policy = _load_policy(self.policy_file)
        self.cache = {}
        self.gate_receipts = {}
        self.operations = []
        self.career_admission = None

    def admit_career(self, descriptor_binding, socket_root):
        """Pin CP-supplied fresh descriptor hashes and exact metadata; never open keys."""
        expected = {
            'sourceID',
            'instanceID',
            'clusterSystemIdentifier',
            'sourceCodeSha256',
            'ownerUid',
            'descriptorSha256',
            'connectionSha256',
        }
        require(
            type(descriptor_binding) is dict and set(descriptor_binding) == expected,
            'career_admission_shape',
        )
        binding = dict(descriptor_binding)
        require(
            binding['sourceID'] == 'c7aaa915-58d1-4857-a0e1-5457162883c9'
            and binding['instanceID'] == '8cb0073e-69c8-455d-8c1c-3fb45257664d'
            and binding['clusterSystemIdentifier'] == '7711501173791321929'
            and binding['sourceCodeSha256']
            == 'b76f4a13c05f165c84cb11b8da5cc078e2bad9b37d7823a644e1fe3455b52019'
            and type(binding['ownerUid']) is int
            and binding['ownerUid'] == os.getuid()
            and all(
                type(binding[k]) is str and re.fullmatch(r'[a-f0-9]{64}', binding[k])
                for k in ('descriptorSha256', 'connectionSha256')
            ),
            'career_retained_identity',
        )
        socket_root = Path(socket_root)
        require(
            re.fullmatch(r'/private/tmp/r04s-[a-f0-9]{12}', str(socket_root)) is not None,
            'career_socket_namespace',
        )
        directory(CAREER, private=True)
        info = directory(socket_root, private=True)
        endpoint = socket_root / '.s.PGSQL.5432'
        ep = endpoint.lstat()
        require(
            stat.S_ISSOCK(ep.st_mode) and ep.st_uid == os.getuid() and not stat.S_ISLNK(ep.st_mode),
            'career_socket_custody',
        )
        files = {}
        for name in ('source.json', 'connection.json', 'reader.key', 'empty.pgpass'):
            item = (CAREER / name).lstat()
            require(
                stat.S_ISREG(item.st_mode)
                and item.st_uid == os.getuid()
                and item.st_nlink == 1
                and stat.S_IMODE(item.st_mode) == 0o600,
                'career_file_custody',
            )
            files[name] = self._metadata_signature(item)
        self.career_admission = {
            'binding': binding,
            'root': str(socket_root),
            'root_signature': self._metadata_signature(info),
            'endpoint_signature': self._metadata_signature(ep),
            'files': files,
        }
        return {'status': 'CP_METADATA_PINNED_READER_BODY_VALIDATION_PENDING', 'binding': binding}

    @staticmethod
    def _metadata_signature(info):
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

    def _check_career_admission(self, socket_root):
        admission = self.career_admission
        require(
            admission is not None and str(socket_root) == admission['root'],
            'career_admission_required',
        )
        require(
            self._metadata_signature(directory(CAREER, private=True)) is not None,
            'career_source_custody',
        )
        require(
            self._metadata_signature(directory(socket_root, private=True))
            == admission['root_signature']
            and self._metadata_signature((Path(socket_root) / '.s.PGSQL.5432').lstat())
            == admission['endpoint_signature'],
            'career_socket_changed',
        )
        require(
            all(
                self._metadata_signature((CAREER / name).lstat()) == pin
                for name, pin in admission['files'].items()
            ),
            'career_files_changed',
        )
        return admission['binding']

    def gate(self, role, ctxRoot, port=None, activation=None, career_socket=None):
        meta = load_context(ctxRoot)
        ctxRoot = Path(ctxRoot)
        if role == 'career_reader':
            self._check_career_admission(career_socket)
        key = (role, str(ctxRoot), port, str(activation), str(career_socket))
        require(digest(self.policy_file) == self.policy_sha, 'policy_changed')
        if key in self.cache:
            path, pin = self.cache[key]
            require(hashlib.sha256(read_private(path)).hexdigest() == pin, 'cached_profile_changed')
            return path
        attempt = self.receipts / ('gate-' + uuid.uuid4().hex[:12])
        attempt.mkdir(mode=0o700)
        control = DATA / 'gate-witnesses' / uuid.uuid4().hex[:12]
        control.mkdir(mode=0o700)
        created = []
        dirs = [control]
        canary = None
        tcp = socket.socket()
        unix = socket.socket(socket.AF_UNIX)
        endpoint = Path('/private/tmp') / ('r05g-' + uuid.uuid4().hex[:12] + '.sock')
        endpoint_id = None
        probe = None
        failure = None
        receipt = None

        def witness(path, raw):
            write_exclusive(path, raw)
            info = path.lstat()
            created.append((path, info.st_dev, info.st_ino, raw))
            return path

        try:
            store_canaries = [
                {
                    'store': name,
                    'path': str(
                        witness(
                            ctxRoot / 'stores' / name / ('.app-gate-' + uuid.uuid4().hex[:12]),
                            b'app-role-store-canary\n',
                        )
                    ),
                }
                for name in STORES
            ]
            negative = [
                witness(control / 'other-realm.txt', b'app-other-realm-canary\n'),
                DATA / 'isolation-witness.txt',
            ]
            guard = control / 'source-guard'
            guard.mkdir(mode=0o700)
            dirs.append(guard)
            for name in ('reader.key', 'writer.key', 'bootstrap.key', 'pgdata.txt'):
                negative.append(witness(guard / name, b'app-benign-source-guard\n'))
            root, kind, realm = context_path(ctxRoot)
            other = root.with_name('examples' if realm == 'owner' else 'owner') / 'context.json'
            if other.exists():
                info = other.lstat()
                require(
                    stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid(),
                    'other_realm_metadata_type',
                )
                negative.append(other)
            career_checks = []
            if role == 'career_reader':
                for name in (
                    'source.json',
                    'connection.json',
                    'reader.key',
                    'empty.pgpass',
                    'writer.key',
                    'bootstrap.key',
                    'pg',
                ):
                    info = (CAREER / name).lstat()
                    require(
                        info.st_uid == os.getuid() and not stat.S_ISLNK(info.st_mode),
                        'career_guard_metadata',
                    )
                    career_checks.append(
                        [
                            name,
                            str(CAREER / name),
                            name
                            in ('source.json', 'connection.json', 'reader.key', 'empty.pgpass'),
                        ]
                    )
                career_checks.append(['source_listing', str(CAREER), False])
            code_file = self.code / 'demos/os-lab/control/runtime.py'
            text = self.policy.policy(
                role,
                self.code,
                self.runtime,
                ctxRoot,
                server_port=port,
                activation_manifest=activation,
                career_socket_root=career_socket,
                metadata_witnesses=[*negative, *(Path(x['path']) for x in store_canaries)],
            )
            profile = attempt / 'policy.sb'
            write_exclusive(profile, text.encode())
            tcp.bind(('127.0.0.1', 0))
            tcp.listen(1)
            unix.bind(str(endpoint))
            unix.listen(1)
            info = endpoint.lstat()
            endpoint_id = (info.st_dev, info.st_ino)
            canary, marker = _start_canary()
            config = {
                'role': role,
                'code': str(code_file),
                'code_sha': digest(code_file),
                'metadata': str(ctxRoot / 'context.json'),
                'metadata_sha': digest(ctxRoot / 'context.json'),
                'store_canaries': store_canaries,
                'negative': list(map(str, negative)),
                'career_checks': career_checks,
                'activation': str(activation) if activation is not None else None,
                'parent': os.getpid(),
                'port': tcp.getsockname()[1],
                'unix': str(endpoint),
                'canary_pid': canary.pid,
                'marker': marker,
            }
            write_exclusive(
                attempt / 'INTENT.json',
                {
                    'role': role,
                    'contextID': meta['contextID'],
                    'datasetID': meta['datasetID'],
                    'realm': meta['realm'],
                    'policy_sha256': hashlib.sha256(text.encode()).hexdigest(),
                    'runtime_policy_sha256': self.policy_sha,
                    'career_value_bytes_read': False,
                    'business_operations': 0,
                },
            )
            # Only benign, fresh process arguments/environment are used by probes.
            run = capture(
                [
                    '/usr/bin/sandbox-exec',
                    '-f',
                    str(profile),
                    PY,
                    '-I',
                    '-S',
                    '-B',
                    '-c',
                    PROBE,
                    json.dumps(config),
                ],
                cap=65536,
                timeout=15,
                supervision_root=self.code,
                env={
                    'PATH': '/usr/bin:/bin',
                    'LANG': 'C',
                    'TZ': 'UTC',
                    'APP_BENIGN_CANARY': marker,
                },
            )
            require(len(run.stdout) <= 65536 and len(run.stderr) <= 65536, 'gate_output_bound')
            try:
                probe = decode(run.stdout)
            except (ValueError, UnicodeError):
                probe = {'status': 'FAIL_NO_JSON'}
            receipt = {
                'status': 'PAYLOAD_PASS_PENDING_CLEANUP'
                if run.returncode == 0 and probe.get('status') == 'PASS'
                else 'FAIL',
                'exit': run.returncode,
                'probe': probe,
                'stderr_sha256': hashlib.sha256(run.stderr).hexdigest(),
            }
            require(run.returncode == 0 and probe.get('status') == 'PASS', 'native_gate_failed')
        except BaseException as error:
            failure = error
            receipt = {
                **(receipt or {}),
                'status': 'FAIL_CLOSED',
                'error_class': type(error).__name__,
                'closed_check': str(error) if type(error) is RuntimeErrorClosed else None,
            }
        finally:
            cleanup = {}
            try:
                if canary is not None:
                    _stop_canary(canary)
                cleanup['clean_process_stopped'] = canary is not None and canary.returncode == 0
            except BaseException as error:
                failure = error
                cleanup['clean_process_stopped'] = False
            tcp.close()
            unix.close()
            cleanup['listeners_closed'] = True
            try:
                if endpoint_id is not None:
                    info = endpoint.lstat()
                    require(
                        stat.S_ISSOCK(info.st_mode) and (info.st_dev, info.st_ino) == endpoint_id,
                        'gate_socket_changed',
                    )
                    endpoint.unlink()
                cleanup['socket_removed'] = endpoint_id is not None
                for path, dev, ino, raw in reversed(created):
                    info = path.lstat()
                    require(
                        (info.st_dev, info.st_ino) == (dev, ino) and read_private(path) == raw,
                        'gate_witness_changed',
                    )
                    path.unlink()
                for path in reversed(dirs):
                    directory(path, private=True)
                    path.rmdir()
                cleanup['owned_witnesses_removed'] = True
            except BaseException as error:
                failure = error
                cleanup['owned_witnesses_removed'] = False
            try:
                require(
                    read_private(ctxRoot / 'context.json') == packed(meta) + b'\n',
                    'context_metadata_changed_during_gate',
                )
                cleanup['metadata_unchanged'] = True
            except BaseException as error:
                failure = error
                cleanup['metadata_unchanged'] = False
            receipt = receipt or {'status': 'FAIL_CLOSED'}
            receipt['cleanup'] = cleanup
            if failure is None:
                receipt['status'] = 'PASS_NATIVE_ROLE_GATE'
            write_exclusive(attempt / 'RESULT.json', receipt)
        if failure is not None:
            raise RuntimeErrorClosed('native_gate_failed') from None
        self.cache[key] = (profile, hashlib.sha256(text.encode()).hexdigest())
        self.gate_receipts[key] = {
            'path': str(attempt / 'RESULT.json'),
            'sha256': digest(attempt / 'RESULT.json'),
            'result': receipt,
        }
        return profile

    def leaf(self, ctxRoot, store, operation, params=None):
        require(store in STORES and type(operation) is str, 'leaf_invocation')
        allowed = {'read', 'get'} | (
            {'search'} if store == 'workspace' else {'replay'} if store == 'attention' else set()
        )
        if operation == 'init':
            profile_role, actor_role = 'bootstrap', 'bootstrap'
        elif operation in allowed:
            profile_role, actor_role = store + '_reader', 'reader'
        elif operation == 'write':
            profile_role, actor_role = store + '_writer', 'writer'
        elif operation in ('backup', 'snapshot'):
            profile_role, actor_role = store + '_writer', 'backup'
        else:
            raise RuntimeErrorClosed('leaf_operation')
        meta = load_context(ctxRoot)
        binding = meta['stores'][store]
        require(len(packed(params)) <= 32768, 'leaf_params_bound')
        request = packed({'operation': operation, 'params': params})
        profile = self.gate(profile_role, ctxRoot)
        if operation == 'init':
            selected = Path(ctxRoot) / 'stores' / store
            before = directory(selected, private=True)
            require(not any(selected.iterdir()), 'store_init_requires_empty_owned_directory')
            after = selected.lstat()
            require(
                self._metadata_signature(before) == self._metadata_signature(after),
                'store_init_directory_changed',
            )
            selected.rmdir()  # The exact empty owned directory only; the gated actor creates it.
        actor = self.code / 'demos/os-lab/control/local_leaf.py'
        cap = SNAPSHOT_CAP if operation == 'snapshot' else NORMAL_CAP
        run = capture(
            [
                '/usr/bin/sandbox-exec',
                '-f',
                str(profile),
                PY,
                '-I',
                '-S',
                '-B',
                str(actor),
                store,
                actor_role,
                str(Path(ctxRoot) / 'stores' / store),
                packed(binding).decode(),
            ],
            payload=request,
            cap=cap + 1,
            timeout=45 if operation in ('backup', 'snapshot') else 25,
            supervision_root=self.code,
        )
        require(len(run.stdout) <= cap + 1 and len(run.stderr) <= 65536, 'leaf_response_bound')
        require(run.returncode == 0, 'leaf_process_rejected')
        value = decode(run.stdout)
        require(
            type(value) is dict
            and set(value) == {'schema', 'binding', 'store', 'operation', 'value'}
            and value['schema'] == 'grove-app-leaf-result/v1'
            and value['binding'] == binding
            and value['store'] == store
            and value['operation'] == operation,
            'leaf_envelope_binding',
        )
        self.operations.append(
            {
                'store': store,
                'operation': operation,
                'role': profile_role,
                'contextID': meta['contextID'],
                'datasetID': meta['datasetID'],
                'realm': meta['realm'],
                'stdout_bytes': len(run.stdout),
                'stderr_bytes': len(run.stderr),
                'exit': run.returncode,
            }
        )
        return value['value']
