"""Restore one store from the exact files of a sealed offline set."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import local_leaf
import restore_policy

SCHEMA = 'grove-app-restore-result/v1'


def main():
    if len(sys.argv) != 6:
        raise ValueError('restore_invocation')
    store, bundle, target, raw_source, raw_target = sys.argv[1:]
    # Structural paths and bindings are rejected before archive contents.
    restore_policy.bundle(bundle)
    target_context, realm = restore_policy.target(target)
    if store not in local_leaf.STORES:
        raise ValueError('restore_store')
    source_binding, target_binding = map(local_leaf.loads, (raw_source, raw_target))
    if raw_source.encode() != local_leaf.encoded(
        source_binding
    ) or raw_target.encode() != local_leaf.encoded(target_binding):
        raise ValueError('restore_binding_canonical')
    module = __import__(local_leaf.STORES[store])
    module.validate_binding(source_binding)
    module.validate_binding(target_binding)
    if source_binding['realm'] != realm or target_binding['realm'] != realm:
        raise ValueError('restore_binding_realm')
    raw = sys.stdin.buffer.read(4097)
    if len(raw) > 4096:
        raise ValueError('restore_receipt_limit')
    receipt = local_leaf.loads(raw)
    local_leaf.bounded(receipt)
    if type(receipt) is not dict or raw != local_leaf.encoded(receipt):
        raise ValueError('restore_receipt_canonical')
    root, _, _ = restore_policy.archive_paths(store, bundle, receipt.get('archive'))
    value = module.restore_to(
        Path(root),
        receipt,
        Path(target_context) / 'stores' / store,
        source_binding=source_binding,
        target_binding=target_binding,
    )
    response = {
        'schema': SCHEMA,
        'store': store,
        'sourceBinding': source_binding,
        'targetBinding': target_binding,
        'value': value,
    }
    encoded = local_leaf.encoded(response)
    if len(encoded) > 65536:
        raise ValueError('restore_response_limit')
    sys.stdout.buffer.write(encoded + b'\n')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        sys.stderr.write('app_restore_rejected\n')
        sys.exit(2)
