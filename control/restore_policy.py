"""Offline profiles scoped to the exact source files and one owned writer."""

from pathlib import PurePosixPath
import json
import os
import re

import runtime_policy

ARCHIVES = {
    'workspace': r'personal-workspace-[a-f0-9]{32}\.sqlite',
    'finance': r'finance-[a-f0-9]{32}\.sqlite',
    'attention': r'attention-local-[a-f0-9]{32}\.sqlite',
}
PREFIXES = {'workspace': 'personal-workspace', 'finance': 'finance', 'attention': 'attention-local'}
DATABASES = {
    'workspace': 'personal-tasks.sqlite',
    'finance': 'finance.sqlite',
    'attention': 'attention-preferences.sqlite',
}
LOCKS = {
    'workspace': '.personal-workspace.lock',
    'finance': '.finance.lock',
    'attention': '.attention-local.lock',
}
LIMITS = {'workspace': 134217728, 'finance': 67108864, 'attention': 67108864}
SIDECARS = ('-journal', '-wal', '-shm')


def path(value):
    raw = os.fspath(value)
    if type(raw) is not str or '\0' in raw:
        raise ValueError('recovery_path_text')
    item = PurePosixPath(raw)
    if not item.is_absolute() or '..' in item.parts or str(item) != raw:
        raise ValueError('recovery_canonical_path')
    return item


def source(value):
    root, kind, realm = runtime_policy._context(value)
    if kind not in ('live', 'qa', 'generation'):
        raise ValueError('backup_context_namespace')
    return root, realm


def target(value):
    root, kind, realm = runtime_policy._context(value)
    if kind not in ('restore', 'generation'):
        raise ValueError('restore_target_namespace')
    return root, realm


def bundle(value, *, staging=False):
    item = path(value)
    parent = runtime_policy.DATA_ROOT / 'backups'
    prefix = '.capture-' if staging else 'recovery-'
    if (
        item.parent != parent
        or re.fullmatch(re.escape(prefix) + r'[a-f0-9]{32}', item.name) is None
    ):
        raise ValueError('recovery_bundle_namespace')
    return item


def capture_files(value):
    root, _ = source(value)
    files = [root / 'context.json']
    sidecars = []
    for name in DATABASES:
        store = root / 'stores' / name
        database = store / DATABASES[name]
        files.extend((database, store / LOCKS[name]))
        sidecars.extend(PurePosixPath(str(database) + suffix) for suffix in SIDECARS)
    return files, sidecars


def archive_name(store, batch_id):
    return PREFIXES[store] + '-' + batch_id + '.sqlite'


def archive_paths(store, bundle_root, archive):
    root = bundle(bundle_root)
    if (
        type(store) is not str
        or store not in DATABASES
        or archive != archive_name(store, root.name.removeprefix('recovery-'))
    ):
        raise ValueError('restore_archive_name')
    source_store = root / 'stores' / store
    item = source_store / 'backups' / archive
    return source_store, item, item.with_suffix('.json')


def literal(item):
    return '(literal ' + json.dumps(str(item)) + ')'


def subpath(item):
    return '(subpath ' + json.dumps(str(item)) + ')'


def form(operation, filters):
    return '(' + operation + ' ' + ' '.join(filters) + ')\n'


def metadata(paths):
    values = set(map(path, paths))
    data = runtime_policy.DATA_ROOT
    if any(item == data or not item.is_relative_to(data) for item in values):
        raise ValueError('recovery_metadata_witness_namespace')
    for item in tuple(values):
        values.update(item.parents)
    return form('allow file-read-metadata', map(literal, sorted(values, key=str)))


def capture_policy(code_root, runtime_root, source_context, stage, *, witnesses=()):
    root, _ = source(source_context)
    staging = bundle(stage, staging=True)
    reads, sidecars = capture_files(root)
    metadata_scope = metadata([*reads, *sidecars, *witnesses, staging])
    base = runtime_policy.policy('workspace_reader', code_root, runtime_root, root)
    return (
        base
        + form('deny file-read*', [subpath(root)])
        + metadata_scope
        + form('allow file-read-data', map(literal, reads))
        + form('allow file-read*', [subpath(staging)])
        + form('allow file-write*', [subpath(staging)])
        + '(deny file-link file-clone)\n'
    )


def policy(
    code_root, runtime_root, store, bundle_root, target_context, archive, *, metadata_witnesses=()
):
    target_root, _ = target(target_context)
    _, database, receipt = archive_paths(store, bundle_root, archive)
    metadata_scope = metadata([database, receipt, *metadata_witnesses])
    base = runtime_policy.policy(store + '_writer', code_root, runtime_root, target_root)
    return (
        base
        + metadata_scope
        + form('allow file-read-data', map(literal, (database, receipt)))
        + '(deny file-link file-clone)\n'
    )
