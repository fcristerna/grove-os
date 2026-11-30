"""One career read-only Client call in a separately gated sibling process.

Only the trusted controller supplies fixed roots and context binding in argv.
This entry never constructs Source, launches a server, renews a session, copies a
key or calls a writer. No rows, secrets or database diagnostics go to stderr.
"""

import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import types
from uuid import UUID, uuid5

# Run as a script under -I: add only this pinned release directory to reach candidate.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import candidate

SOURCE_ROOT = candidate.CAREER_SOURCE
SOURCE_ID = 'c7aaa915-58d1-4857-a0e1-5457162883c9'
SOURCE_INSTANCE_ID = '8cb0073e-69c8-455d-8c1c-3fb45257664d'
CODE_IDENTITY = 'b76f4a13c05f165c84cb11b8da5cc078e2bad9b37d7823a644e1fe3455b52019'
CODE_PINS = {
    'source.py': 'f29de5483abfbac6ff7577ef9f125153a5c0821adc3d4491059b52e55409ee7a',
    'base.sql': '60fc0d898f03e970596066cd2049395bd8a9e53fa0f94d94790006808df4f610',
    'owner.sql': '599fc6e8b87a4928a1369dfc17086a4120394fe5dbbe581d0a5f08e55f617ffe',
    'contracts/application_writer.sql': '890451cba815ca46c06efd6830bc6390ea006a464dad87bdf2ebd55aa9cac54b',
    'contracts/daily_next_action.sql': 'a9960f4a3840b4173728d5c8231adef9daa66294b5d5034ea8d63cbd20a37b0d',
}
PYTHON = candidate.PYTHON
DYLD_SHIM = (
    "import os,sys;os.environ['DYLD_LIBRARY_PATH']=sys.argv[1];os.execv(sys.argv[2],sys.argv[2:])"
)
MAX_INPUT = 4096
MAX_OUTPUT = 524288


def encoded(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False
    ).encode('utf-8')


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def decode(raw):
    return json.loads(
        raw,
        object_pairs_hook=no_duplicates,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid_number')),
    )


def canonical_path(raw):
    path = Path(raw)
    if not path.is_absolute() or '..' in path.parts or str(path) != raw:
        raise ValueError('invalid_path')
    return path


def context_binding(value):
    if (
        not isinstance(value, dict)
        or set(value) != {'contextID', 'datasetID', 'realm', 'instanceID'}
        or value['realm'] != 'owner'
    ):
        raise ValueError('invalid_context')
    for key in ('datasetID', 'instanceID'):
        if (
            type(value[key]) is not str
            or str(UUID(value[key])) != value[key]
            or UUID(value[key]).version != 4
        ):
            raise ValueError('invalid_context')
    if value['contextID'] != str(uuid5(UUID(value['datasetID']), value['realm'])):
        raise ValueError('invalid_context')
    return value


def code_file(path):
    for parent in path.parents:
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise ValueError('code_custody')
    before = path.lstat()
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_uid != os.getuid()
        or before.st_nlink != 1
        or before.st_size > 1048576
        or stat.S_IMODE(before.st_mode) & 0o022
    ):
        raise ValueError('code_custody')
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(descriptor)
        with os.fdopen(descriptor, 'rb', closefd=False) as stream:
            raw = stream.read(1048577)
        ended = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    signature = lambda info: (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_uid,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )
    if (
        len(raw) != before.st_size
        or signature(before) != signature(opened)
        or signature(opened) != signature(ended)
        or signature(ended) != signature(path.lstat())
    ):
        raise ValueError('code_changed')
    return raw


def load_read_client(code):
    files = {name: code_file(code / name) for name in CODE_PINS}
    hashes = {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()}
    packed = (
        json.dumps(hashes, ensure_ascii=True, sort_keys=True, separators=(',', ':')) + '\n'
    ).encode()
    if hashes != CODE_PINS or hashlib.sha256(packed).hexdigest() != CODE_IDENTITY:
        raise ValueError('code_pin')
    # Execute exactly the already hashed, import-safe module bytes. This avoids
    # reopening a file between pin verification and import under a changed path.
    module = types.ModuleType('grove_r05_pinned_read_client')
    module.__file__ = str(code / 'source.py')
    exec(compile(files['source.py'], module.__file__, 'exec'), module.__dict__)
    return module


def unavailable():
    return {
        'schema': 'grove-career-owned-applications/v1',
        'status': 'unavailable',
        'sourceID': SOURCE_ID,
        'instanceID': SOURCE_INSTANCE_ID,
        'readOnly': True,
        'applications': [],
        'truncated': False,
    }


def read_once(root, runtime, code, limit):
    module = load_read_client(code)
    if module.code_identity()[0] != CODE_IDENTITY:
        raise ValueError('code_pin')

    def reader_adapter(role, argv):
        if (
            role != 'reader'
            or type(argv) is not list
            or not argv
            or argv[0] != str(runtime / 'bin/psql')
            or any(type(arg) is not str for arg in argv)
        ):
            raise ValueError('reader_only')
        # The containing process is already under its native reader profile.
        # No nested sandbox: set DYLD after sandbox-exec/SIP, then exec psql.
        return [PYTHON, '-I', '-S', '-B', '-c', DYLD_SHIM, str(runtime / 'lib'), *argv]

    client = module.Client(root, runtime, argv_adapter=reader_adapter)
    metadata = client.describe()
    if (
        metadata['sourceID'] != SOURCE_ID
        or metadata['instanceID'] != SOURCE_INSTANCE_ID
        or metadata['sourceCodeSha256'] != CODE_IDENTITY
        or metadata['ownerUid'] != os.getuid()
    ):
        raise ValueError('source_binding')
    # One call, no retries. The retained client validates read-only transaction,
    # physical cluster binding, reader privileges, relationships and max rows.
    result = client.read_applications(limit=limit)
    if (
        not isinstance(result, dict)
        or result.get('schema') != 'grove-career-owned-applications/v1'
        or result.get('status') not in ('available', 'unavailable')
        or result.get('sourceID') != SOURCE_ID
        or result.get('instanceID') != SOURCE_INSTANCE_ID
        or result.get('readOnly') is not True
        or type(result.get('applications')) is not list
        or len(result['applications']) > limit
        or type(result.get('truncated')) is not bool
    ):
        raise ValueError('result_binding')
    return result


def main():
    if len(sys.argv) != 5:
        raise ValueError('invalid_invocation')
    root, runtime, code = [canonical_path(raw) for raw in sys.argv[1:4]]
    if root != SOURCE_ROOT:
        raise ValueError('fixed_source_required')
    binding = context_binding(decode(sys.argv[4]))
    if sys.argv[4].encode() != encoded(binding):
        raise ValueError('noncanonical_context')
    raw = sys.stdin.buffer.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError('request_limit')
    request = decode(raw)
    if (
        not isinstance(request, dict)
        or set(request) != {'operation', 'params'}
        or request['operation'] != 'read_applications'
        or not isinstance(request['params'], dict)
        or set(request['params']) != {'limit'}
    ):
        raise ValueError('read_only_request')
    limit = request['params']['limit']
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('read_limit')
    try:
        value = read_once(root, runtime, code, limit)
    except Exception:
        value = unavailable()
    response = {
        'schema': 'grove-app-leaf-result/v1',
        'binding': binding,
        'store': 'career',
        'operation': 'read_applications',
        'value': value,
    }
    raw = encoded(response)
    if len(raw) > MAX_OUTPUT:
        response['value'] = unavailable()
        raw = encoded(response)
    sys.stdout.buffer.write(raw + b'\n')
    sys.stdout.buffer.flush()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        sys.stderr.write('app_career_reader_rejected\n')
        sys.stderr.flush()
        sys.exit(2)
