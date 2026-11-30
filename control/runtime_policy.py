"""Pure sibling-process SBPL construction, with no filesystem I/O.

Only a pinned, trusted controller may supply these arguments. It validates
release bytes, paths, custody, dataset/realm bindings and socket identity before
running a native gate and then the actor. HTTP requests never choose a profile,
root, port, executable or file. This module imports or executes no product code.
"""

from pathlib import PurePosixPath
import json
import os
import re


CONTROL_ROOT = PurePosixPath('/Users/owner/grove/grove-os-revision-integral/work/os-lab-20261125')
QA_CODE_ROOT = PurePosixPath('/Users/owner/grove/.review-worktrees/os-lab-20261125')
APP_ROOT = PurePosixPath('/Users/owner/Library/Application Support/Grove OS v0.18 Lab App')
DATA_ROOT = PurePosixPath('/Users/owner/Library/Application Support/Grove OS v0.18 Lab')
CAREER_SOURCE_ROOT = PurePosixPath(
    '/Users/owner/Library/Application Support/Grove OS Career/source'
)
PYTHON = '/opt/homebrew/Cellar/python@3.13/3.13.5/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python'
PYTHON_SHA256 = '619a54258d9057844c176bfb41b56501ee8d00966929c899c2aae73c7ddac506'
NODE = '/opt/homebrew/Cellar/node/26.12.0/bin/node'
NODE_SHA256 = '958810801e23d50ee96c648b269ab1c37e73510d7de7e38f797e6822b5003b3b'
CAREER_SOURCE_CODE_SHA256 = 'b76f4a13c05f165c84cb11b8da5cc078e2bad9b37d7823a644e1fe3455b52019'
CAREER_SOURCE_FILES = ('source.json', 'connection.json', 'reader.key', 'empty.pgpass')
STORE_NAMES = ('workspace', 'finance', 'attention')
ROLES = frozenset(
    (
        'bootstrap',
        'workspace_reader',
        'workspace_writer',
        'finance_reader',
        'finance_writer',
        'attention_reader',
        'attention_writer',
        'career_reader',
        'node',
    )
)
DENIED_READ_ROOTS = (
    '/Users',
    '/Volumes',
    '/private/tmp',
    '/tmp',
    '/private/var/folders',
    '/var/folders',
    '/Library/Keychains',
)


def _path(value):
    raw = os.fspath(value)
    if type(raw) is not str or '\0' in raw:
        raise ValueError('path_must_be_text')
    result = PurePosixPath(raw)
    if not result.is_absolute() or '..' in result.parts or str(result) != raw:
        raise ValueError('canonical_absolute_path_required')
    return result


def _literal(path):
    return '(literal ' + json.dumps(str(path)) + ')'


def _subpath(path):
    return '(subpath ' + json.dumps(str(path)) + ')'


def _form(operation, filters):
    return '(' + operation + ' ' + ' '.join(filters) + ')'


def _context(path):
    context = _path(path)
    if context in (DATA_ROOT / 'contexts/owner', DATA_ROOT / 'contexts/examples'):
        return context, 'live', context.name
    if re.fullmatch(
        re.escape(str(DATA_ROOT)) + r'/generation-[a-f0-9]{32}/contexts/examples', str(context)
    ):
        return context, 'generation', 'examples'
    match = re.fullmatch(
        re.escape(str(DATA_ROOT)) + r'/(qa|restore)-[a-f0-9]{12}/contexts/(owner|examples)',
        str(context),
    )
    if match is None:
        raise ValueError('unapproved_context_namespace')
    return context, match.group(1), match.group(2)


def _roots(code_root, runtime_root, context_root):
    code, runtime = _path(code_root), _path(runtime_root)
    if (code, runtime) not in {
        (QA_CODE_ROOT, CONTROL_ROOT / 'public-runtime'),
        (APP_ROOT / 'release', APP_ROOT / 'release/public-runtime'),
    }:
        raise ValueError('unapproved_code_runtime_pair')
    context, kind, realm = _context(context_root)
    return code, runtime, context, kind, realm


def _code_inputs(values):
    if values is None:
        return ()
    if type(values) not in (tuple, list):
        raise ValueError('code_inputs_must_be_exact_path_list')
    result = set()
    for value in values:
        path = _path(value)
        # Optional canary/test programs are public Python code in this
        # coordinator only. No JSON store, descriptor or credential exceptions.
        if not path.is_relative_to(CONTROL_ROOT) or path.suffix != '.py':
            raise ValueError('code_input_must_be_app_python_file')
        result.add(path)
    return tuple(sorted(result, key=str))


def _metadata_witnesses(values):
    if values is None:
        return ()
    if type(values) not in (tuple, list):
        raise ValueError('metadata_witnesses_must_be_exact_path_list')
    result = set()
    for value in values:
        path = _path(value)
        if not path.is_relative_to(DATA_ROOT):
            raise ValueError('metadata_witness_must_be_app_owned_path')
        result.add(path)
    return tuple(sorted(result, key=str))


def _activation(value):
    path = _path(value)
    if (
        re.fullmatch(re.escape(str(DATA_ROOT)) + r'/run/[a-f0-9]{12}/activation\.json', str(path))
        is None
    ):
        raise ValueError('unapproved_activation_namespace')
    return path


def _career_socket(value):
    path = _path(value)
    if re.fullmatch(r'/private/tmp/r04s-[a-f0-9]{12}', str(path)) is None:
        raise ValueError('unapproved_R04_socket_namespace')
    if len(str(path / '.s.PGSQL.5432').encode()) >= 104:
        raise ValueError('career_unix_socket_path_too_long')
    return path, path / '.s.PGSQL.5432'


def policy(
    role,
    code_root,
    runtime_root,
    context_root,
    *,
    server_port=None,
    activation_manifest=None,
    career_socket_root=None,
    code_inputs=None,
    metadata_witnesses=None,
):
    """Build one exact sibling actor profile as text, performing no I/O.

    The controller enforces owner-only/no-link filesystem custody, context.json
    and per-store instance bindings, immutable code/runtime pins and the career
    source/instance/physical-cluster/code identity. A profile alone is not an
    admission receipt or evidence of freshness, ownership or a successful gate.

    Bootstrap may initialize only a fresh selected context. Each SQLite leaf
    gets only that context's metadata and its own store. Career is a dedicated
    read-only career leaf, allowed only in owner or QA-owner contexts. Node uses two
    inherited broker pipes; it has no database, source-key or outbound-network
    access. There is no nested sandbox or operational historical-helper reuse.
    """
    if type(role) is not str or role not in ROLES:
        raise ValueError('unknown_app_role')
    code, runtime, context, kind, realm = _roots(
        code_root,
        runtime_root,
        context_root,
    )
    extra = _code_inputs(code_inputs)
    witnesses = _metadata_witnesses(metadata_witnesses)
    if server_port is not None:
        if role != 'node' or type(server_port) is not int or not 1024 <= server_port <= 65535:
            raise ValueError('invalid_node_loopback_port')
    activation = None
    if activation_manifest is not None:
        if role != 'node':
            raise ValueError('activation_is_node_only')
        activation = _activation(activation_manifest)
    career_directory = career_endpoint = None
    if role == 'career_reader':
        if realm != 'owner' or kind not in ('live', 'qa'):
            raise ValueError('career_reader_requires_owner_or_QA_owner_context')
        if career_socket_root is None:
            raise ValueError('validated_R04_socket_required')
        career_directory, career_endpoint = _career_socket(career_socket_root)
    elif career_socket_root is not None:
        raise ValueError('career_socket_is_career_reader_only')

    metadata_file = context / 'context.json'
    stores = {name: context / 'stores' / name for name in STORE_NAMES}
    metadata = {
        code,
        runtime,
        context,
        context / 'stores',
        metadata_file,
        DATA_ROOT / 'isolation-witness.txt',
        *stores.values(),
        *extra,
        *witnesses,
    }
    if activation is not None:
        metadata.add(activation)
    if role == 'career_reader':
        metadata.update((CAREER_SOURCE_ROOT, career_directory, career_endpoint))
        metadata.update(CAREER_SOURCE_ROOT / name for name in CAREER_SOURCE_FILES)
    for path in tuple(metadata):
        metadata.update(path.parents)
    lines = [
        '(version 1)',
        '(allow default)',
        '(deny network*)',
        '(deny signal)',
        '(deny process-exec)',
        '(deny process-info*)',
        '(allow process-info* (target self) (target children))',
        '(deny sysctl-read)',
        '(allow sysctl-read (sysctl-name-regex #"^hw[.]") (sysctl-name-regex #"^kern[.]os") (sysctl-name "kern.version") (sysctl-name "kern.hostname"))',
        '(deny file-write*)',
        _form('deny file-read*', [_subpath(path) for path in DENIED_READ_ROOTS]),
        _form(
            'allow file-read-metadata',
            [_literal(path) for path in sorted(metadata, key=str)]
            + [_subpath(code), _subpath(runtime)],
        ),
        _form(
            'allow file-read-data',
            [_subpath(code), _subpath(runtime), _literal(metadata_file)]
            + [_literal(path) for path in extra],
        ),
        '(allow file-write* (literal "/dev/null"))',
    ]
    executables = [PYTHON]
    if role == 'bootstrap':
        lines += [
            _form('allow file-read*', [_subpath(context)]),
            _form('allow file-write*', [_subpath(context)]),
        ]
    elif role == 'node':
        executables += [NODE]
        if activation is not None:
            lines += [
                _form('allow file-read-data', [_literal(activation)]),
                _form('allow file-write-unlink', [_literal(activation)]),
            ]
        if server_port is not None:
            # Darwin SBPL requires localhost here. The pinned Node entry itself
            # binds the concrete IPv4 address 127.0.0.1 at this exact port.
            address = json.dumps('localhost:' + str(server_port))
            lines += [
                '(allow network-bind (local ip ' + address + '))',
                '(allow network-inbound (local ip ' + address + '))',
            ]
    elif role == 'career_reader':
        executables += [str(runtime / 'bin/psql')]
        lines += [
            '(allow signal (target children))',
            _form(
                'allow file-read-data',
                [_literal(CAREER_SOURCE_ROOT / name) for name in CAREER_SOURCE_FILES],
            ),
            # Only the exact validated PostgreSQL endpoint, not every Unix
            # socket which could appear in the private directory, is allowed.
            '(allow network-outbound (remote unix-socket ' + _literal(career_endpoint) + '))',
        ]
    else:
        store_name, access = role.rsplit('_', 1)
        store = stores[store_name]
        lines += [_form('allow file-read*', [_subpath(store)])]
        if access == 'writer':
            lines += [_form('allow file-write*', [_subpath(store)])]
    lines += [_form('allow process-exec', [_literal(path) for path in executables])]
    return '\n'.join(lines) + '\n'
