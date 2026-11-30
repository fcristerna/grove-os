"""One durable reservation per operator request. Looking up an attempt never dispatches work."""

import hashlib
import os
import re
import tempfile
import uuid
from pathlib import Path

import recovery
import recovery_files as files
import runtime

REALMS = ('owner', 'examples')
ID = re.compile(r'[0-9a-f]{32}')
require = runtime.require


def root():
    path = runtime.DATA / 'backups'
    runtime.directory(path, private=True)
    return path


def paths(attempt_id):
    require(type(attempt_id) is str and ID.fullmatch(attempt_id), 'backup_attempt_id')
    parent = root()
    return parent / ('attempt-' + attempt_id), parent / ('controller-' + attempt_id + '.json')


def publish_file(path, value):
    with tempfile.TemporaryDirectory(dir=path.parent, prefix='.pending-') as scratch:
        source = Path(scratch) / 'record'
        runtime.write_exclusive(source, value)
        files.rename_exclusive(source, path)


def intent_for(folder, attempt_id, seal_pin):
    value, _ = recovery.canonical_json(folder / 'intent.json')
    require(
        set(value) == {'schema', 'attemptID', 'releaseSha256', 'bundles'}
        and value['schema'] == 'grove-app-backup-intent/v1'
        and value['attemptID'] == attempt_id
        and value['releaseSha256'] == seal_pin
        and recovery.sha256_text(seal_pin)
        and type(value['bundles']) is dict
        and set(value['bundles']) == set(REALMS)
        and all(isinstance(key, str) and ID.fullmatch(key) for key in value['bundles'].values())
        and len(set(value['bundles'].values())) == len(REALMS),
        'backup_attempt_binding',
    )
    return value


def reserve(attempt_id, seal_pin):
    folder, _ = paths(attempt_id)
    require(recovery.sha256_text(seal_pin), 'backup_attempt_seal')
    if os.path.lexists(folder):
        intent_for(folder, attempt_id, seal_pin)
        return False
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix='.reserve-') as scratch:
        stage = Path(scratch) / 'reservation'
        stage.mkdir(mode=0o700)
        runtime.write_exclusive(
            stage / 'intent.json',
            {
                'schema': 'grove-app-backup-intent/v1',
                'attemptID': attempt_id,
                'releaseSha256': seal_pin,
                'bundles': {realm: uuid.uuid4().hex for realm in REALMS},
            },
        )
        files.sync_dir(stage)
        try:
            files.rename_exclusive(stage, folder)
        except FileExistsError:
            intent_for(folder, attempt_id, seal_pin)
            return False
    return True


def source_binding(meta):
    return {
        'contextID': meta['contextID'],
        'datasetID': meta['datasetID'],
        'metaSha256': hashlib.sha256(runtime.packed(meta) + b'\n').hexdigest(),
    }


def committed(bundle, bundle_id, realm, binding):
    manifest, pin, signatures = recovery.bundle_content(bundle, bundle_id, required_realm=realm)
    source = manifest['sourceContext']
    require(
        binding == source_binding(source)
        and all(files.file_signature(k) == v for k, v in signatures.items()),
        'backup_attempt_scope',
    )
    return {
        'status': 'BACKED_UP',
        'bundle': str(bundle),
        'manifestSha256': pin,
        'sourceContextID': source['contextID'],
        'sourceDatasetID': source['datasetID'],
        'realm': realm,
        'stateSha256': {
            store: manifest['stores'][store]['state_sha256'] for store in runtime.STORES
        },
    }


def lookup(attempt_id, seal_pin):
    folder, aggregate = paths(attempt_id)
    realms = {realm: {'status': 'unconfirmed'} for realm in REALMS}
    result = {
        'status': 'backup_report',
        'attemptID': attempt_id,
        'outcome': 'unknown',
        'contexts': realms,
        'aggregate': {'status': 'unconfirmed'},
    }
    if not os.path.lexists(folder):
        return result
    intent = intent_for(folder, attempt_id, seal_pin)
    # Observe aggregate first. Publication while inspecting may understate progress but must never falsely confirm it.
    aggregate_seen = os.path.lexists(aggregate)
    result['outcome'] = 'indeterminate'
    if not os.path.lexists(folder / 'claim.json'):
        require(not aggregate_seen, 'backup_aggregate_without_claim')
        return result
    claim, _ = recovery.canonical_json(folder / 'claim.json')
    require(
        set(claim) == {'schema', 'attemptID', 'sources', 'intentSha256'}
        and claim['schema'] == 'grove-app-backup-claim/v1'
        and claim['attemptID'] == attempt_id
        and claim['intentSha256'] == hashlib.sha256(runtime.packed(intent) + b'\n').hexdigest()
        and type(claim['sources']) is dict
        and set(claim['sources']) == set(REALMS),
        'backup_attempt_claim',
    )
    summaries = {}
    for realm in REALMS:
        bundle_id = intent['bundles'][realm]
        bundle = folder.parent / ('recovery-' + bundle_id)
        if os.path.lexists(bundle):
            summary = committed(bundle, bundle_id, realm, claim['sources'][realm])
            realms[realm] = {
                'status': 'published',
                'bundleID': bundle_id,
                'manifestSha256': summary['manifestSha256'],
            }
            summaries[realm] = summary
    if aggregate_seen:
        receipt, pin = recovery.canonical_json(aggregate)
        require(
            len(summaries) == len(REALMS)
            and type(receipt.get('career_operations')) is int
            and receipt
            == {
                'schema': 'grove-app-controller-backup/v2',
                'contexts': summaries,
                'career_operations': 0,
            },
            'backup_aggregate_binding',
        )
        result.update(
            outcome='complete',
            aggregate={'status': 'published', 'receipt': str(aggregate), 'sha256': pin},
        )
    elif len(summaries) == len(REALMS):
        result['outcome'] = 'awaiting_aggregate'
    elif summaries:
        result['outcome'] = 'partial'
    return result


def inventory(seal_pin):
    # Enumeration exposes this release's references only. Selection is always explicit.
    found = []
    for item in root().iterdir():
        attempt_id = item.name.removeprefix('attempt-')
        if not item.name.startswith('attempt-') or not ID.fullmatch(attempt_id):
            continue
        record, _ = recovery.canonical_json(item / 'intent.json')
        if record.get('releaseSha256') == seal_pin:
            intent_for(item, attempt_id, seal_pin)
            found.append(attempt_id)
    return {'status': 'backup_attempts', 'attemptIDs': sorted(found)}


def capture(actor, contexts, attempt_id, seal_pin):
    folder, aggregate = paths(attempt_id)
    intent = intent_for(folder, attempt_id, seal_pin)
    require(set(contexts) == set(REALMS), 'backup_context_set')
    sources = {}
    for realm in REALMS:
        source = runtime.load_context(contexts[realm])
        require(source['realm'] == realm, 'backup_context_realm')
        sources[realm] = source_binding(source)
    claim = {
        'schema': 'grove-app-backup-claim/v1',
        'attemptID': attempt_id,
        'sources': sources,
        'intentSha256': hashlib.sha256(runtime.packed(intent) + b'\n').hexdigest(),
    }
    # Exclusive claim precedes the first store capture. A replay may only look up the original reference.
    publish_file(folder / 'claim.json', claim)
    summaries = {}
    for realm in REALMS:
        summaries[realm] = actor.backup(contexts[realm], bundle_id=intent['bundles'][realm])
        require(
            summaries[realm]['sourceContextID'] == sources[realm]['contextID']
            and summaries[realm]['sourceDatasetID'] == sources[realm]['datasetID']
            and summaries[realm]['realm'] == realm,
            'backup_source_changed',
        )
    publish_file(
        aggregate,
        {'schema': 'grove-app-controller-backup/v2', 'contexts': summaries, 'career_operations': 0},
    )
    return {
        'status': 'backed_up',
        'attemptID': attempt_id,
        'receipt': str(aggregate),
        'sessionRenewalRequired': True,
        'career_operations': 0,
    }
