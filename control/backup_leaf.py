"""One offline capture under all three existing owner-scoped shared locks."""

from contextlib import ExitStack, closing
import hashlib
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import attention_store
import finance_store
import recovery_files as files
import restore_policy as policy
import runtime as H
import workspace_store

MODULES = dict(zip(H.STORES, (workspace_store, finance_store, attention_store)))


def full_hash(module, database, binding):
    module.validate_schema(database, binding)
    H.require(
        [tuple(row) for row in database.execute('PRAGMA integrity_check')] == [('ok',)]
        and not database.execute('PRAGMA foreign_key_check').fetchone(),
        'backup_store_integrity',
    )
    state = module.full_state(database)
    return hashlib.sha256(H.packed(state)).hexdigest()


def capture(config):
    H.require(
        type(config) is dict and set(config) == {'source', 'stage', 'sourceMetaSha256'},
        'backup_request_shape',
    )
    root = Path(policy.source(config['source'])[0])
    stage = Path(policy.bundle(config['stage'], staging=True))
    batch_id = stage.name.removeprefix('.capture-')
    H.directory(stage, private=True)
    H.require({item.name for item in stage.iterdir()} == {'intent.json'}, 'backup_stage_not_empty')
    source_meta = H.load_context(root)
    metadata = root / 'context.json'
    path_list, sidecar_list = policy.capture_files(root)
    H.require(
        files.hash_file(metadata, 65536)[0] == config['sourceMetaSha256'], 'backup_context_changed'
    )
    source_paths = {name: root / 'stores' / name for name in H.STORES}
    source_files = {Path(item): 65536 for item in path_list}
    for name, folder in source_paths.items():
        source_files[folder / policy.DATABASES[name]] = policy.LIMITS[name]
    lock_paths = [source_paths[name] / policy.LOCKS[name] for name in H.STORES]
    stores = {}
    # Pin each lock inode before waiting so replacing its pathname during
    # acquisition cannot silently exclude writers using a different lock.
    with ExitStack() as locks:
        lock_pins = {}
        for name, lock in zip(H.STORES, lock_paths):
            lock_pins[lock] = files.file_signature(lock)
            locks.enter_context(MODULES[name].locked(source_paths[name], readonly=True))
        H.require(
            not any(os.path.lexists(item) for item in sidecar_list), 'backup_source_sidecar_exists'
        )
        pins = {path: files.hash_file(path, cap) for path, cap in source_files.items()}
        H.require(
            all(pins[path][1] == pin for path, pin in lock_pins.items()), 'backup_lock_changed'
        )
        H.require(pins[metadata][0] == config['sourceMetaSha256'], 'backup_context_changed')
        created = H.timestamp()
        (stage / 'stores').mkdir(mode=0o700)
        for name, module in MODULES.items():
            binding = source_meta['stores'][name]
            folder = stage / 'stores' / name
            folder.mkdir(mode=0o700)
            (folder / 'backups').mkdir(mode=0o700)
            archive = folder / 'backups' / policy.archive_name(name, batch_id)
            module.exclusive_file(archive)
            with module.connect(source_paths[name], readonly=True, binding=binding) as database:
                H.require(
                    database.execute('PRAGMA journal_mode').fetchone()[0] == 'delete',
                    'backup_source_journal_mode',
                )
                state_hash = full_hash(module, database, binding)
                with closing(
                    sqlite3.connect(archive.as_uri() + '?mode=rw', uri=True)
                ) as destination:
                    database.backup(destination)
            with closing(
                sqlite3.connect(archive.as_uri() + '?mode=ro&immutable=1', uri=True)
            ) as copied:
                copied.row_factory = sqlite3.Row
                copied.execute('PRAGMA query_only=ON')
                copied.execute('PRAGMA trusted_schema=OFF')
                H.require(full_hash(module, copied, binding) == state_hash, 'backup_archive_parity')
            digest, signature = files.hash_file(archive, policy.LIMITS[name], sync=True)
            receipt = {
                'schema': module.SCHEMA,
                'source': module.SOURCE,
                'archive': archive.name,
                'bytes': signature[5],
                'sha256': digest,
                'state_sha256': state_hash,
                'createdAt': created,
                'binding': binding,
            }
            H.write_exclusive(archive.with_suffix('.json'), H.packed(receipt))
            files.sync_dir(archive.parent)
            files.sync_dir(folder)
            stores[name] = receipt
        H.require(
            not any(os.path.lexists(item) for item in sidecar_list), 'backup_source_sidecar_exists'
        )
        H.require(
            all(files.hash_file(path, cap) == pins[path] for path, cap in source_files.items()),
            'backup_source_changed',
        )
        manifest = {
            'schema': 'grove-os-recovery-bundle/v1',
            'status': 'COMPLETE',
            'bundleID': batch_id,
            'sourceContext': source_meta,
            'sourceMetaSha256': pins[metadata][0],
            'createdAt': created,
            'stores': stores,
        }
        H.write_exclusive(stage / 'manifest.json', manifest)
        files.sync_dir(stage / 'stores')
        files.sync_dir(stage)
    return {
        'status': 'CAPTURED',
        'bundleID': batch_id,
        'manifestSha256': files.hash_file(stage / 'manifest.json', 65536)[0],
    }


if __name__ == '__main__':
    try:
        request = sys.stdin.buffer.read(65537)
        H.require(len(sys.argv) == 1 and len(request) <= 65536, 'backup_request_bound')
        config = H.decode(request)
        H.require(request == H.packed(config), 'backup_request_canonical')
        sys.stdout.buffer.write(H.packed(capture(config)) + b'\n')
    except Exception as error:
        reason = str(error) if isinstance(error, H.RuntimeErrorClosed) else type(error).__name__
        sys.stderr.write('backup_leaf_rejected:' + reason + '\n')
        sys.exit(2)
