"""Closed offline migration rights: exact source reads and a fresh private target.

No network, source writes, source listing, arbitrary paths, browser authority or
HTTP operation. The legacy source is an explicit trusted-controller admission; the default
accepts only v0.12 QA Owner fixtures. This module has no filesystem I/O.
"""

from pathlib import PurePosixPath
import json, os, re
import runtime_policy

STORES = ('workspace', 'finance', 'attention')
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
ARCHIVES = {
    'workspace': r'personal-workspace-[a-f0-9]{32}\.sqlite',
    'finance': r'finance-[a-f0-9]{32}\.sqlite',
    'attention': r'attention-local-[a-f0-9]{32}\.sqlite',
}
LEGACY_OWNER = PurePosixPath(
    '/Users/owner/Library/Application Support/Grove OS v0.5/contexts/owner'
)
LEGACY_CONTEXT = 'e092843d-2499-540a-962c-0416fbadbc3a'
LEGACY_DATASET = 'd2998835-25b2-49b9-bbc4-654fb93b1386'


def path(value):
    raw = os.fspath(value)
    p = PurePosixPath(raw)
    if (
        type(raw) is not str
        or '\0' in raw
        or not p.is_absolute()
        or '..' in p.parts
        or str(p) != raw
    ):
        raise ValueError('migration_path')
    return p


def source(value, allow_legacy=False):
    p = path(value)
    if p == LEGACY_OWNER:
        if allow_legacy is not True:
            raise ValueError('migration_legacy_admission_required')
        return p, 'legacy'
    p, kind, realm = runtime_policy._context(p)
    if kind != 'qa' or realm != 'owner':
        raise ValueError('migration_QA_owner_source_only')
    return p, 'fixture'


def batch(value):
    p = path(value)
    if (
        re.fullmatch(re.escape(str(runtime_policy.DATA_ROOT)) + r'/imports/[a-f0-9]{12}', str(p))
        is None
    ):
        raise ValueError('migration_batch_namespace')
    return p


def control(value):
    p, kind, realm = runtime_policy._context(value)
    if kind != 'qa' or realm != 'owner':
        raise ValueError('migration_control_context')
    return p


def staged_target(value):
    p, kind, realm = runtime_policy._context(value)
    if kind != 'restore' or realm != 'owner':
        raise ValueError('migration_fresh_owner_target')
    return p


def _metadata(paths):
    values = {path(p) for p in paths}
    for p in tuple(values):
        values.update(p.parents)
    return (
        '(allow file-read-metadata '
        + ' '.join('(literal ' + json.dumps(str(p)) + ')' for p in sorted(values, key=str))
        + ')\n'
    )


def _read(paths):
    return (
        '(allow file-read-data '
        + ' '.join('(literal ' + json.dumps(str(p)) + ')' for p in paths)
        + ')\n'
    )


def export_plan(source_context, control_context, batch_root, *, allow_legacy=False):
    src, kind = source(source_context, allow_legacy)
    ctx = control(control_context)
    dst = batch(batch_root)
    files = [src / 'context.json']
    metadata = [src, src / 'stores', ctx, dst]
    for store in STORES:
        folder = src / 'stores' / store
        db = folder / DATABASES[store]
        files.extend([db, folder / LOCKS[store]])
        metadata.extend(
            [
                folder,
                db,
                folder / LOCKS[store],
                *(PurePosixPath(str(db) + s) for s in ('-journal', '-wal', '-shm')),
            ]
        )
    return {
        'source': src,
        'sourceKind': kind,
        'control': ctx,
        'batch': dst,
        'readFiles': files,
        'metadata': metadata,
    }


def export_policy(
    code, runtime, source_context, control_context, batch_root, *, allow_legacy=False, witnesses=()
):
    p = export_plan(source_context, control_context, batch_root, allow_legacy=allow_legacy)
    base = runtime_policy.policy('workspace_reader', code, runtime, p['control'])
    # Explicitly deny link/clone operations, so read-source/write-target rights
    # cannot be combined into a writeable alias of a source inode.
    return (
        base
        + '(deny file-link file-clone)\n'
        + _metadata([*p['metadata'], *p['readFiles'], *witnesses])
        + _read(p['readFiles'])
        + '(allow file-read* (subpath '
        + json.dumps(str(p['batch']))
        + '))\n'
        + '(allow file-write* (subpath '
        + json.dumps(str(p['batch']))
        + '))\n'
    )


def import_plan(store, batch_root, target_context, archive):
    if (
        store not in STORES
        or type(archive) is not str
        or re.fullmatch(ARCHIVES[store], archive) is None
    ):
        raise ValueError('migration_archive')
    root = batch(batch_root)
    target = staged_target(target_context)
    source_store = root / 'stores' / store
    return {
        'store': store,
        'batch': root,
        'target': target,
        'sourceStore': source_store,
        'archive': source_store / 'backups' / archive,
        'receipt': source_store / 'backups' / archive.replace('.sqlite', '.json'),
    }


def import_policy(code, runtime, store, batch_root, target_context, archive, *, witnesses=()):
    p = import_plan(store, batch_root, target_context, archive)
    reads = [p['archive'], p['receipt']]
    base = runtime_policy.policy(store + '_writer', code, runtime, p['target'])
    return base + '(deny file-link file-clone)\n' + _metadata([*reads, *witnesses]) + _read(reads)
