"""Select a recovered Examples generation while the local lab controller is stopped."""

import os
import re
import uuid

import launcher
import recovery
import recovery_files as files
import runtime

MARKER = 'examples-selection.json'
SCHEMA = 'grove-app-examples-selection/v1'


def context(data, generation):
    if generation == 'original':
        return data / 'contexts/examples'
    runtime.require(
        isinstance(generation, str) and re.fullmatch('[a-f0-9]{32}', generation), 'generation_id'
    )
    return data / ('generation-' + generation) / 'contexts/examples'


def descriptor(data, generation):
    root = context(data, generation)
    meta = runtime.load_context(root)
    result = {'generation': generation, 'contextID': meta['contextID']}
    if generation != 'original':
        receipt, pin = recovery.canonical_json(root / 'recovery.json')
        runtime.require(
            receipt['bundleID'] == generation
            and receipt['realm'] == 'examples'
            and receipt['targetPath'] == str(root)
            and receipt['targetContextID'] == meta['contextID']
            and receipt['targetMetaSha256'] == runtime.digest(root / 'context.json'),
            'generation_binding',
        )
        result['receiptSha256'] = pin
    return result


def selection(data):
    path = data / MARKER
    if not os.path.lexists(path):
        return {
            'schema': SCHEMA,
            'revision': 0,
            'current': descriptor(data, 'original'),
            'previous': None,
        }
    saved, _ = recovery.canonical_json(path)
    runtime.require(
        set(saved) == {'schema', 'revision', 'current', 'previous'}
        and saved['schema'] == SCHEMA
        and type(saved['revision']) is int
        and saved['revision'] > 0,
        'generation_selection_shape',
    )
    for field in ('current', 'previous'):
        value = saved[field]
        runtime.require(
            type(value) is dict and isinstance(value.get('contextID'), str), 'generation_descriptor'
        )
        context(data, value.get('generation'))
        fields = {'generation', 'contextID'}
        if value['generation'] != 'original':
            fields.add('receiptSha256')
            runtime.require(
                recovery.sha256_text(value.get('receiptSha256')), 'generation_receipt_pin'
            )
        runtime.require(set(value) == fields, 'generation_descriptor_shape')
    return saved


def selected_examples(data):
    current = selection(data)['current']
    runtime.require(
        current == descriptor(data, current['generation']), 'selected_generation_changed'
    )
    return context(data, current['generation'])


def switch(rt, operation, expected_revision, bundle_id=None, manifest_pin=None):
    data = runtime.DATA
    # Same locks and order as the installed launcher. A running or unowned
    # controller must never continue serving the old context through a switch.
    with launcher.lifecycle_lock('startup.lock'), launcher.lifecycle_lock('controller.lock'):
        runtime.require(launcher.publication() is None, 'stop_controller_before_switch')
        saved = selection(data)
        runtime.require(
            type(expected_revision) is int and expected_revision == saved['revision'],
            'generation_revision_conflict',
        )
        if operation == 'activate':
            target = context(data, bundle_id)
            runtime.require(
                bundle_id != 'original' and recovery.sha256_text(manifest_pin),
                'bundle_and_pin_required',
            )
            bundle = data / 'backups' / ('recovery-' + bundle_id)
            recovery.Recovery(rt).restore_backup(
                bundle, target, expected_manifest_sha256=manifest_pin
            )
            next_value = descriptor(data, bundle_id)
        elif operation == 'revert':
            runtime.require(saved['previous'] is not None, 'no_previous_generation')
            next_value = saved['previous']
            # Confirm the prior context still has three readable, bound stores before publishing it.
            runtime.require(
                next_value == descriptor(data, next_value['generation']),
                'previous_generation_changed',
            )
            prior = context(data, next_value['generation'])
            for store in runtime.STORES:
                recovery.snapshot_hash(store, rt.leaf(prior, store, 'snapshot'))
        else:
            raise ValueError('unknown_selection_operation')
        if saved['current'] == next_value:
            return saved
        updated = {
            'schema': SCHEMA,
            'revision': saved['revision'] + 1,
            'current': next_value,
            'previous': saved['current'],
        }
        tmp = data / ('.selection-' + uuid.uuid4().hex)
        runtime.write_exclusive(tmp, updated)
        try:
            os.replace(tmp, data / MARKER)
            files.sync_dir(data)
        finally:
            tmp.unlink(missing_ok=True)
        return updated


def main(argv):
    """Used by the pinned, sealed operator entry. Selection accepts no filesystem paths."""
    if argv in ([], ['status']):
        return selection(runtime.DATA)
    runtime.require(
        (len(argv) == 4 and argv[0] == 'activate') or (len(argv) == 2 and argv[0] == 'revert'),
        'generation_command',
    )
    runtime.require(re.fullmatch('0|[1-9][0-9]{0,12}', argv[-1]), 'generation_revision')
    rt = runtime.Runtime(
        code=launcher.CODE,
        runtime=launcher.CODE / 'public-runtime',
        receipts=runtime.DATA / 'generation-receipts',
    )
    return switch(rt, argv[0], int(argv[-1]), *(argv[1:-1]))
