"""One pinned offline export/import request. Not imported by the HTTP broker."""

from pathlib import Path
from contextlib import ExitStack
import hashlib, json, os, re, sqlite3, sys, uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime as H
import migration_policy as P
import workspace_store, finance_store, attention_store

MODULES = {'workspace': workspace_store, 'finance': finance_store, 'attention': attention_store}


def require(value, code):
    if not value:
        raise ValueError(code)


def secure_dir(p):
    p = Path(p)
    H.directory(p, private=True)
    require(p.resolve() == p, 'migration_directory_link')
    for item in p.parents:
        require(not item.is_symlink(), 'migration_ancestor_link')
    return p


def private_bytes(p, cap=67108864):
    return H.read_private(Path(p), cap)


def sha(p):
    return hashlib.sha256(private_bytes(p)).hexdigest()


def source_metadata(plan, pin):
    path = Path(plan['source']) / 'context.json'
    raw = private_bytes(path, 65536)
    require(hashlib.sha256(raw).hexdigest() == pin, 'migration_metadata_changed')
    v = H.decode(raw)
    require(
        type(v) is dict
        and set(v)
        == {'schema', 'contextID', 'datasetID', 'realm', 'ownerUid', 'createdAt', 'stores'}
        and v['schema'] == 'grove-app-context/v1'
        and v['realm'] == 'owner'
        and v['ownerUid'] == os.getuid()
        and v['contextID'] == str(uuid.uuid5(uuid.UUID(v['datasetID']), 'owner'))
        and set(v['stores']) == set(P.STORES),
        'migration_source_metadata',
    )
    if plan['sourceKind'] == 'legacy':
        require(
            v['contextID'] == P.LEGACY_CONTEXT and v['datasetID'] == P.LEGACY_DATASET,
            'migration_legacy_identity',
        )
    for kind, m in MODULES.items():
        m.validate_binding(v['stores'][kind])
        require(
            all(
                v['stores'][kind][k] == v[k]
                for k in ('datasetID', 'realm', 'ownerUid', 'createdAt')
            ),
            'migration_store_binding',
        )
    return v


def export(c):
    require(
        set(c)
        == {'sourceContext', 'controlContext', 'batchRoot', 'sourceMetadataSha256', 'allowLegacy'},
        'migration_export_shape',
    )
    p = P.export_plan(
        c['sourceContext'], c['controlContext'], c['batchRoot'], allow_legacy=c['allowLegacy']
    )
    root = secure_dir(p['batch'])
    require(not any(root.iterdir()), 'migration_batch_not_empty')
    meta = source_metadata(p, c['sourceMetadataSha256'])
    results = {}
    before = {}
    states = {}
    with ExitStack() as held:
        for kind, m in MODULES.items():
            held.enter_context(m.locked(Path(p['source']) / 'stores' / kind, readonly=True))
        databases = {}
        for kind, m in MODULES.items():
            folder = Path(p['source']) / 'stores' / kind
            dbpath = folder / P.DATABASES[kind]
            require(
                not any(os.path.lexists(str(dbpath) + s) for s in ('-journal', '-wal', '-shm')),
                'migration_source_journal_present',
            )
            before[kind] = {'database': sha(dbpath), 'lock': sha(folder / P.LOCKS[kind])}
            db = held.enter_context(m.connect(folder, readonly=True, binding=meta['stores'][kind]))
            require(
                db.execute('PRAGMA journal_mode').fetchone()[0] == 'delete',
                'migration_source_journal_mode',
            )
            require(
                db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
                and not db.execute('PRAGMA foreign_key_check').fetchall(),
                'migration_source_integrity',
            )
            states[kind] = m.full_state(db)
            databases[kind] = db
        (root / 'stores').mkdir(mode=0o700)
        for kind, m in MODULES.items():
            folder = root / 'stores' / kind
            folder.mkdir(mode=0o700)
            (folder / 'backups').mkdir(mode=0o700)
            prefix = {
                'workspace': 'personal-workspace',
                'finance': 'finance',
                'attention': 'attention-local',
            }[kind]
            archive = folder / 'backups' / (prefix + '-' + uuid.uuid4().hex + '.sqlite')
            m.exclusive_file(archive)
            with sqlite3.connect(archive.as_uri() + '?mode=rw', uri=True) as dst:
                databases[kind].backup(dst)
            with sqlite3.connect(archive.as_uri() + '?mode=ro&immutable=1', uri=True) as copied:
                copied.row_factory = sqlite3.Row
                copied.execute('PRAGMA query_only=ON')
                copied.execute('PRAGMA trusted_schema=OFF')
                m.validate_schema(copied, meta['stores'][kind])
                require(
                    H.packed(m.full_state(copied)) == H.packed(states[kind]),
                    'migration_archive_parity',
                )
            receipt = {
                'schema': states[kind]['schema'],
                'source': states[kind]['source'],
                'archive': archive.name,
                'bytes': archive.stat().st_size,
                'sha256': sha(archive),
                'state_sha256': hashlib.sha256(H.packed(states[kind])).hexdigest(),
                'createdAt': H.timestamp(),
                'binding': meta['stores'][kind],
            }
            m.exclusive_file(archive.with_suffix('.json'), H.packed(receipt))
            m.sync_dir(archive.parent)
            results[kind] = receipt
        for kind in MODULES:
            folder = Path(p['source']) / 'stores' / kind
            require(
                sha(folder / P.DATABASES[kind]) == before[kind]['database']
                and sha(folder / P.LOCKS[kind]) == before[kind]['lock'],
                'migration_source_changed',
            )
        source_metadata(p, c['sourceMetadataSha256'])
        value = {
            'schema': 'grove-form-migration-export/v1',
            'status': 'COMPLETE_EXPORT',
            'sourceKind': p['sourceKind'],
            'sourceContextID': meta['contextID'],
            'sourceDatasetID': meta['datasetID'],
            'realm': 'owner',
            'ownerUid': os.getuid(),
            'sourceMetadataSha256': c['sourceMetadataSha256'],
            'sourceFileHashes': before,
            'stores': results,
            'createdAt': H.timestamp(),
        }
        H.write_exclusive(root / 'export.json', value)
        workspace_store.sync_dir(root)
    return {
        'status': 'EXPORTED',
        'manifestSha256': sha(root / 'export.json'),
        'sourceUnchanged': True,
        'sourceKind': p['sourceKind'],
        'sourceContextID': meta['contextID'],
        'stateSha256': {k: v['state_sha256'] for k, v in results.items()},
    }


def restore(c):
    require(
        set(c)
        == {
            'store',
            'batchRoot',
            'targetContext',
            'archive',
            'sourceBinding',
            'targetBinding',
            'receipt',
        },
        'migration_import_shape',
    )
    p = P.import_plan(c['store'], c['batchRoot'], c['targetContext'], c['archive'])
    m = MODULES[c['store']]
    m.validate_binding(c['sourceBinding'])
    m.validate_binding(c['targetBinding'])
    value = m.restore_to(
        Path(p['sourceStore']),
        c['receipt'],
        Path(p['target']) / 'stores' / c['store'],
        source_binding=c['sourceBinding'],
        target_binding=c['targetBinding'],
    )
    require(value.get('restored') is True and value.get('status') == 201, 'migration_restore_value')
    return value


def main():
    require(len(sys.argv) == 2 and sys.argv[1] in ('export', 'import'), 'migration_operation')
    raw = sys.stdin.buffer.read(65537)
    require(len(raw) <= 65536, 'migration_request_bound')
    c = H.decode(raw)
    require(type(c) is dict, 'migration_request')
    value = export(c) if sys.argv[1] == 'export' else restore(c)
    out = H.packed(value)
    require(len(out) <= 65536, 'migration_response_bound')
    sys.stdout.buffer.write(out + b'\n')


if __name__ == '__main__':
    try:
        main()
    except BaseException as e:
        sys.stderr.write(
            'app_migration_rejected:' + str(e) + '\n'
            if isinstance(e, (ValueError, H.RuntimeErrorClosed))
            and re.fullmatch(r'[a-zA-Z_]{1,100}', str(e))
            else 'app_migration_rejected:' + type(e).__name__ + '\n'
        )
        sys.exit(2)
