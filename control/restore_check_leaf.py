"""Verify one current, published store inside its existing reader role."""

from pathlib import Path
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import local_leaf
import recovery_files as files
import restore_policy

SCHEMA = 'grove-os-published-store-check/v1'


def main():
    files.require(len(sys.argv) == 4, 'recovery_check_invocation')
    store, context, raw = sys.argv[1:]
    context, realm = restore_policy.target(context)
    files.require(store in local_leaf.STORES, 'recovery_check_store')
    binding = local_leaf.loads(raw)
    module = __import__(local_leaf.STORES[store])
    module.validate_binding(binding)
    files.require(
        raw.encode() == local_leaf.encoded(binding) and binding['realm'] == realm,
        'recovery_check_binding',
    )
    folder = Path(context) / 'stores' / store
    lock = folder / restore_policy.LOCKS[store]
    database = folder / restore_policy.DATABASES[store]
    lock_pin = files.file_signature(lock)
    with module.locked(folder, readonly=True):
        files.require(files.file_signature(lock) == lock_pin, 'recovery_check_lock_changed')
        database_pin = files.file_signature(database)
        files.require(
            0 < database_pin[5] <= restore_policy.LIMITS[store], 'recovery_check_database_bound'
        )
        files.require(
            not any(os.path.lexists(str(database) + suffix) for suffix in restore_policy.SIDECARS),
            'recovery_check_sidecar',
        )
        with module.connect(folder, readonly=True, binding=binding) as db:
            files.require(
                db.execute('PRAGMA journal_mode').fetchone()[0] == 'delete',
                'recovery_check_journal_mode',
            )
            files.require(
                [tuple(row) for row in db.execute('PRAGMA integrity_check(1)')] == [('ok',)]
                and db.execute('PRAGMA foreign_key_check').fetchone() is None,
                'recovery_check_database_integrity',
            )
            module.full_state(db)
        files.require(
            files.file_signature(database) == database_pin
            and files.file_signature(lock) == lock_pin,
            'recovery_check_store_changed',
        )
    response = {
        'schema': SCHEMA,
        'store': store,
        'binding': binding,
        'identity': list(database_pin[:2]),
    }
    sys.stdout.buffer.write(local_leaf.encoded(response) + b'\n')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        sys.stderr.write('app_published_store_rejected\n')
        sys.exit(2)
