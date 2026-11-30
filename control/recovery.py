"""Consistent offline backup sets and atomic, same-realm fresh restores."""

from pathlib import Path
import hashlib
import os
import re
import uuid

import recovery_files as files
import restore_policy
import runtime

CAP = 65536
BUNDLE_SCHEMA = 'grove-os-recovery-bundle/v1'
COMMIT_SCHEMA = 'grove-os-recovery-commit/v1'

PROBE = r'''
import json,os,socket,sys
c=json.loads(sys.argv[1]);checks=[]
def opened(path,flags=os.O_RDONLY):
 fd=os.open(path,flags|os.O_NOFOLLOW);os.close(fd)
def denied(name,operation):
 try:operation()
 except PermissionError:checks.append(name);return
 raise AssertionError(name)
try:
 for name,path in c['read']:
  opened(path);checks.append(name+'_read')
  denied(name+'_write',lambda p=path:opened(p,os.O_WRONLY|os.O_APPEND))
 for name,path in c['deny']:
  os.lstat(path);checks.append(name+'_exists')
  denied(name+'_read',lambda p=path:opened(p))
  denied(name+'_write',lambda p=path:opened(p,os.O_WRONLY|os.O_APPEND))
 opened(c['write'],os.O_WRONLY|os.O_APPEND);checks.append('target_write')
 denied('source_listing',lambda:os.listdir(c['source_directory']))
 denied('source_hardlink',lambda:os.link(c['read'][0][1],c['alias']))
 with socket.socket() as listener:
  denied('network_bind',lambda:listener.bind(('127.0.0.1',0)))
 print(json.dumps({'status':'PASS','controls':len(checks),'business_bytes_read':0}))
except BaseException as error:
 print(json.dumps({'status':'FAIL','controls':len(checks),'errorClass':type(error).__name__,
                   'check':str(error) if type(error) is AssertionError else None}));sys.exit(2)
'''


def snapshot_hash(kind, value):
    """Reject leaf errors before interpreting equality as business-state parity."""
    schemas = {
        'workspace': ('grove-local-personal-workspace/v3', 'local-personal'),
        'finance': ('grove-local-finance/v1', 'local-finance'),
        'attention': ('grove-local-attention-preferences/v1', 'local-attention'),
    }
    arrays = {
        'workspace': (
            'records',
            'links',
            'targetLinks',
            'compoundRequests',
            'series',
            'occurrences',
            'reviews',
            'receipts',
        ),
        'finance': ('obligations', 'payments', 'receipts'),
        'attention': ('preferences', 'receipts'),
    }
    fields = {'schema', 'source', 'metadata', *arrays[kind]} | (
        {'scope'} if kind == 'finance' else set()
    )
    runtime.require(
        type(value) is dict
        and set(value) == fields
        and (value['schema'], value['source']) == schemas[kind]
        and type(value['metadata']) is dict
        and set(value['metadata']) == {'schema', 'source', 'revision'}
        and (value['metadata']['schema'], value['metadata']['source']) == schemas[kind]
        and type(value['metadata']['revision']) is str
        and re.fullmatch(r'0|[1-9][0-9]{0,8}', value['metadata']['revision'])
        and all(type(value[name]) is list for name in arrays[kind]),
        'restore_snapshot_rejected',
    )
    if kind == 'finance':
        runtime.require(
            value['scope'] == 'manual_records_only_not_bank_balance', 'restore_finance_scope'
        )
    return hashlib.sha256(runtime.packed(value)).hexdigest()


def backup_receipt(kind, value, binding, state_hash=None):
    schemas = {
        'workspace': ('grove-local-personal-workspace/v3', 'local-personal'),
        'finance': ('grove-local-finance/v1', 'local-finance'),
        'attention': ('grove-local-attention-preferences/v1', 'local-attention'),
    }
    runtime.require(
        type(value) is dict
        and set(value)
        == {
            'schema',
            'source',
            'archive',
            'bytes',
            'sha256',
            'state_sha256',
            'createdAt',
            'binding',
        }
        and (value['schema'], value['source']) == schemas[kind]
        and value['binding'] == binding
        and type(value['archive']) is str
        and re.fullmatch(restore_policy.ARCHIVES[kind], value['archive']) is not None
        and type(value['bytes']) is int
        and 0 < value['bytes'] <= restore_policy.LIMITS[kind]
        and all(
            type(value[name]) is str and re.fullmatch(r'[a-f0-9]{64}', value[name])
            for name in ('sha256', 'state_sha256')
        )
        and runtime.valid_time(value['createdAt'])
        and (state_hash is None or value['state_sha256'] == state_hash),
        'restore_backup_receipt_rejected',
    )
    return value


def sha256_text(value):
    return type(value) is str and re.fullmatch(r'[a-f0-9]{64}', value) is not None


def canonical_json(path):
    raw = runtime.read_private(path, CAP)
    value = runtime.decode(raw)
    runtime.require(
        type(value) is dict and raw == runtime.packed(value) + b'\n', 'recovery_noncanonical_json'
    )
    return value, hashlib.sha256(raw).hexdigest()


def exact_names(path, names):
    runtime.directory(path, private=True)
    runtime.require(
        {item.name for item in path.iterdir()} == set(names), 'recovery_unexpected_artifacts'
    )


def bundle_content(root, name, expected_sha256=None, *, required_realm=None):
    manifest, pin = canonical_json(root / 'manifest.json')
    runtime.require(
        expected_sha256 is None or pin == expected_sha256, 'recovery_bundle_pin_mismatch'
    )
    runtime.require(
        set(manifest)
        == {
            'schema',
            'status',
            'bundleID',
            'sourceContext',
            'sourceMetaSha256',
            'createdAt',
            'stores',
        }
        and manifest['schema'] == BUNDLE_SCHEMA
        and manifest['status'] == 'COMPLETE'
        and manifest['bundleID'] == name
        and type(manifest['sourceContext']) is dict
        and sha256_text(manifest['sourceMetaSha256'])
        and runtime.valid_time(manifest['createdAt'])
        and type(manifest['stores']) is dict
        and set(manifest['stores']) == set(runtime.STORES),
        'recovery_bundle_manifest',
    )
    source = manifest['sourceContext']
    runtime.require(
        set(source)
        == {'schema', 'contextID', 'datasetID', 'realm', 'ownerUid', 'createdAt', 'stores'}
        and source['schema'] == 'grove-app-context/v1'
        and runtime.uuid4(source['datasetID'])
        and source['realm'] in ('owner', 'examples')
        and type(source['ownerUid']) is int
        and source['ownerUid'] == os.getuid()
        and runtime.valid_time(source['createdAt'])
        and type(source['stores']) is dict
        and set(source['stores']) == set(runtime.STORES)
        and source['contextID'] == str(uuid.uuid5(uuid.UUID(source['datasetID']), source['realm']))
        and hashlib.sha256(runtime.packed(source) + b'\n').hexdigest()
        == manifest['sourceMetaSha256'],
        'recovery_bundle_source_binding',
    )
    runtime.require(
        required_realm is None or source['realm'] == required_realm, 'recovery_target_realm'
    )
    exact_names(root, ('intent.json', 'manifest.json', 'stores'))
    intent, _ = canonical_json(root / 'intent.json')
    runtime.require(
        set(intent) == {'schema', 'bundleID', 'sourceContextID', 'sourceMetaSha256', 'createdAt'}
        and intent['schema'] == 'grove-os-backup-intent/v1'
        and intent['bundleID'] == name
        and intent['sourceContextID'] == source['contextID']
        and intent['sourceMetaSha256'] == manifest['sourceMetaSha256']
        and runtime.valid_time(intent['createdAt']),
        'recovery_bundle_intent',
    )
    exact_names(root / 'stores', runtime.STORES)
    signatures = {}
    ids = set()
    for store in runtime.STORES:
        binding = source['stores'][store]
        runtime.require(
            type(binding) is dict
            and set(binding) == {'datasetID', 'realm', 'ownerUid', 'createdAt', 'storeInstanceID'}
            and type(binding['ownerUid']) is int
            and runtime.uuid4(binding['storeInstanceID'])
            and all(
                binding[key] == source[key]
                for key in ('datasetID', 'realm', 'ownerUid', 'createdAt')
            ),
            'recovery_store_binding',
        )
        ids.add(binding['storeInstanceID'])
        receipt = backup_receipt(store, manifest['stores'][store], binding)
        archive_name = restore_policy.archive_name(store, name)
        runtime.require(
            receipt['archive'] == archive_name and receipt['createdAt'] == manifest['createdAt'],
            'recovery_mixed_bundle',
        )
        store_root = root / 'stores' / store
        exact_names(store_root, ('backups',))
        archive = store_root / 'backups' / archive_name
        receipt_path = archive.with_suffix('.json')
        exact_names(archive.parent, (archive.name, receipt_path.name))
        runtime.require(
            runtime.read_private(receipt_path, 4096) == runtime.packed(receipt),
            'recovery_backup_receipt_mismatch',
        )
        digest, signature = files.hash_file(archive, restore_policy.LIMITS[store])
        runtime.require(
            digest == receipt['sha256'] and signature[5] == receipt['bytes'],
            'recovery_backup_archive_mismatch',
        )
        signatures[archive] = signature
        signatures[receipt_path] = files.file_signature(receipt_path)
    runtime.require(len(ids) == len(runtime.STORES), 'recovery_bundle_store_ids')
    runtime.require(canonical_json(root / 'manifest.json')[1] == pin, 'recovery_manifest_changed')
    return manifest, pin, signatures


class Recovery:
    def __init__(self, rt):
        runtime.require(isinstance(rt, runtime.Runtime), 'recovery_runtime')
        self.rt = rt
        self.code = rt.code / 'demos/os-lab/control'
        self.pins = {
            self.code / name: runtime.digest(self.code / name)
            for name in (
                'recovery.py',
                'recovery_files.py',
                'backup_leaf.py',
                'restore_leaf.py',
                'restore_check_leaf.py',
                'restore_policy.py',
                'workspace_store.py',
                'finance_store.py',
                'attention_store.py',
                'local_leaf.py',
                'runtime.py',
            )
        }
        self.receipts = []

    def _pin_check(self):
        runtime.require(
            all(runtime.digest(path) == pin for path, pin in self.pins.items()),
            'recovery_code_changed',
        )
        runtime.require(
            runtime.digest(self.rt.policy_file) == self.rt.policy_sha, 'runtime_policy_changed'
        )

    def _gate(self, label, make_policy, reads, negative, destination, source_directory):
        self._pin_check()
        attempt = self.rt.receipts / ('recovery-gate-' + uuid.uuid4().hex[:12])
        attempt.mkdir(mode=0o700)
        profile = attempt / 'policy.sb'
        witness = destination / ('.recovery-witness-' + uuid.uuid4().hex)
        alias = witness.with_name(witness.name + '-alias')
        runtime.write_exclusive(witness, b'owned-recovery-gate\n')
        witness_signature = files.file_signature(witness)
        config = {
            'read': [(name, str(path)) for name, path in reads],
            'deny': [(name, str(path)) for name, path in negative],
            'write': str(witness),
            'alias': str(alias),
            'source_directory': str(source_directory),
        }
        result = {'status': 'FAIL_CLOSED'}
        failure = None
        try:
            text = make_policy([path for _, path in negative])
            pin = hashlib.sha256(text.encode()).hexdigest()
            runtime.write_exclusive(profile, text.encode())
            runtime.write_exclusive(attempt / 'INTENT.json', {'gate': label, 'profileSha256': pin})
            run = runtime.capture(
                [
                    '/usr/bin/sandbox-exec',
                    '-f',
                    str(profile),
                    runtime.PY,
                    '-I',
                    '-S',
                    '-B',
                    '-c',
                    PROBE,
                    runtime.packed(config).decode(),
                ],
                cap=CAP,
                timeout=15,
                supervision_root=self.rt.code,
            )
            result.update(
                exit=run.returncode,
                probe=runtime.decode(run.stdout),
                stderrSha256=hashlib.sha256(run.stderr).hexdigest(),
            )
            runtime.require(
                run.returncode == 0 and result['probe']['status'] == 'PASS',
                'recovery_scope_gate_failed',
            )
        except BaseException as error:
            failure = error
            result['errorClass'] = type(error).__name__
        finally:
            try:
                runtime.require(
                    not os.path.lexists(alias)
                    and files.file_signature(witness) == witness_signature
                    and runtime.read_private(witness) == b'owned-recovery-gate\n',
                    'recovery_gate_witness_changed',
                )
                witness.unlink()
                result['cleanup'] = 'PASS_OWN_WITNESS_REMOVED'
            except BaseException as error:
                failure = error
                result['cleanup'] = 'FAIL_CLOSED'
            if failure is None:
                result['status'] = 'PASS_RECOVERY_SCOPE'
            runtime.write_exclusive(attempt / 'RESULT.json', result)
        if failure is not None:
            raise runtime.RuntimeErrorClosed('recovery_scope_gate_failed') from failure
        self.receipts.append(
            {
                'path': str(attempt / 'RESULT.json'),
                'sha256': runtime.digest(attempt / 'RESULT.json'),
            }
        )
        return profile, pin

    def _actor(self, filename, grant, argv=(), request=None, *, timeout=90):
        self._pin_check()
        profile, pin = grant
        runtime.require(
            hashlib.sha256(runtime.read_private(profile, CAP)).hexdigest() == pin,
            'recovery_profile_changed',
        )
        run = runtime.capture(
            [
                '/usr/bin/sandbox-exec',
                '-f',
                str(profile),
                runtime.PY,
                '-I',
                '-S',
                '-B',
                str(self.code / filename),
                *argv,
            ],
            payload=runtime.packed(request),
            cap=CAP,
            timeout=timeout,
            supervision_root=self.rt.code,
        )
        if run.returncode:
            reason = run.stderr.decode(errors='replace').strip()
            if filename == 'restore_check_leaf.py':
                raise runtime.RuntimeErrorClosed('recovery_published_store_invalid')
            runtime.require(
                False,
                reason
                if re.fullmatch(r'backup_leaf_rejected:[A-Za-z_]{1,100}', reason)
                else 'recovery_actor_rejected',
            )
        return runtime.decode(run.stdout)

    def backup(self, source_context, *, bundle_id=None):
        """Capture all stores at a common locked point and publish one immutable set."""
        source = Path(restore_policy.source(source_context)[0])
        meta = runtime.load_context(source)
        source_pin = hashlib.sha256(runtime.packed(meta) + b'\n').hexdigest()
        self._pin_check()
        parent = runtime.DATA / 'backups'
        runtime.directory(parent, private=True)
        name = uuid.uuid4().hex if bundle_id is None else bundle_id
        runtime.require(
            type(name) is str
            and re.fullmatch(r'[a-f0-9]{32}', name)
            and not os.path.lexists(parent / ('recovery-' + name)),
            'backup_bundle_id',
        )
        stage = parent / ('.capture-' + name)
        stage.mkdir(mode=0o700)
        runtime.write_exclusive(
            stage / 'intent.json',
            {
                'schema': 'grove-os-backup-intent/v1',
                'bundleID': name,
                'sourceContextID': meta['contextID'],
                'sourceMetaSha256': source_pin,
                'createdAt': runtime.timestamp(),
            },
        )
        files.sync_dir(stage)
        files.sync_dir(parent)
        read_paths, _ = restore_policy.capture_files(source)
        reads = [(f'source_file_{index}', path) for index, path in enumerate(read_paths)]
        negative = [('outside_scope', runtime.DATA / 'isolation-witness.txt')]
        grant = self._gate(
            'capture',
            lambda witnesses: restore_policy.capture_policy(
                self.rt.code, self.rt.runtime, source, stage, witnesses=witnesses
            ),
            reads,
            negative,
            stage,
            source / 'stores' / 'workspace',
        )
        result = self._actor(
            'backup_leaf.py',
            grant,
            request={'source': str(source), 'stage': str(stage), 'sourceMetaSha256': source_pin},
        )
        runtime.require(
            type(result) is dict
            and set(result) == {'status', 'bundleID', 'manifestSha256'}
            and result['status'] == 'CAPTURED'
            and result['bundleID'] == name
            and sha256_text(result['manifestSha256']),
            'recovery_capture_envelope',
        )
        manifest, pin, signatures = bundle_content(stage, name, result['manifestSha256'])
        runtime.require(
            manifest['sourceContext'] == meta
            and all(files.file_signature(path) == item for path, item in signatures.items()),
            'recovery_capture_changed_before_publish',
        )
        target = parent / ('recovery-' + name)
        files.rename_exclusive(stage, target)
        return {
            'status': 'BACKED_UP',
            'bundle': str(target),
            'manifestSha256': pin,
            'sourceContextID': meta['contextID'],
            'sourceDatasetID': meta['datasetID'],
            'realm': meta['realm'],
            'stateSha256': {
                kind: manifest['stores'][kind]['state_sha256'] for kind in runtime.STORES
            },
        }

    def _restore_grant(self, bundle, stage, store, receipt):
        self.rt.gate(store + '_writer', stage)
        _, archive, manifest = restore_policy.archive_paths(store, bundle, receipt['archive'])
        auxiliaries = [
            ('bundle_manifest', bundle / 'manifest.json'),
            ('outside_scope', runtime.DATA / 'isolation-witness.txt'),
        ]
        batch_id = bundle.name.removeprefix('recovery-')
        for other in runtime.STORES:
            if other != store:
                _, other_archive, _ = restore_policy.archive_paths(
                    other, bundle, restore_policy.archive_name(other, batch_id)
                )
                auxiliaries.append((other + '_archive', other_archive))
        return self._gate(
            'restore_' + store,
            lambda witnesses: restore_policy.policy(
                self.rt.code,
                self.rt.runtime,
                store,
                bundle,
                stage,
                receipt['archive'],
                metadata_witnesses=witnesses,
            ),
            [('archive', archive), ('receipt', manifest)],
            auxiliaries,
            stage / 'stores' / store,
            archive.parent,
        )

    def _restore_store(self, bundle, stage, store, receipt, binding, grant):
        folder = stage / 'stores' / store
        before = runtime.directory(folder, private=True)
        runtime.require(
            not any(folder.iterdir())
            and files.signature(before) == files.signature(folder.lstat()),
            'recovery_store_not_fresh',
        )
        folder.rmdir()
        result = self._actor(
            'restore_leaf.py',
            grant,
            (
                store,
                str(bundle),
                str(stage),
                runtime.packed(receipt['binding']).decode(),
                runtime.packed(binding).decode(),
            ),
            receipt,
        )
        runtime.require(
            type(result) is dict
            and set(result) == {'schema', 'store', 'sourceBinding', 'targetBinding', 'value'}
            and result['schema'] == 'grove-app-restore-result/v1'
            and result['store'] == store
            and result['sourceBinding'] == receipt['binding']
            and result['targetBinding'] == binding
            and result['value']
            == {
                'status': 201,
                'restored': True,
                'schema': receipt['schema'],
                'source': receipt['source'],
                'binding': binding,
                'state_sha256': receipt['state_sha256'],
            },
            'recovery_restore_envelope',
        )
        database, lock = restore_policy.DATABASES[store], restore_policy.LOCKS[store]
        exact_names(folder, (database, lock, 'backups'))
        exact_names(folder / 'backups', ())
        files.hash_file(folder / database, restore_policy.LIMITS[store], sync=True)
        files.hash_file(folder / lock, CAP, sync=True)
        files.sync_dir(folder / 'backups')
        files.sync_dir(folder)
        files.sync_dir(folder.parent)

    @staticmethod
    def _commit(target, meta, manifest, pin):
        source = manifest['sourceContext']
        return {
            'schema': COMMIT_SCHEMA,
            'manifestSha256': pin,
            'bundleID': manifest['bundleID'],
            'targetPath': str(target),
            'sourceContextID': source['contextID'],
            'sourceDatasetID': source['datasetID'],
            'realm': source['realm'],
            'targetContextID': meta['contextID'],
            'targetDatasetID': meta['datasetID'],
            'targetMetaSha256': hashlib.sha256(runtime.packed(meta) + b'\n').hexdigest(),
            'stateSha256': {
                kind: manifest['stores'][kind]['state_sha256'] for kind in runtime.STORES
            },
        }

    def _check_published_store(self, target, store, binding, identity):
        profile = self.rt.gate(store + '_reader', target)
        profile_pin = hashlib.sha256(runtime.read_private(profile, CAP)).hexdigest()
        result = self._actor(
            'restore_check_leaf.py',
            (profile, profile_pin),
            (store, str(target), runtime.packed(binding).decode()),
            timeout=45,
        )
        runtime.require(
            result
            == {
                'schema': 'grove-os-published-store-check/v1',
                'store': store,
                'binding': binding,
                'identity': list(identity),
            },
            'recovery_published_store_envelope',
        )

    def _published(self, target, manifest, pin, status):
        runtime.require(os.path.lexists(target), 'recovery_existing_target_conflict')
        meta = runtime.load_context(target)
        commit, receipt_pin = canonical_json(target / 'recovery.json')
        runtime.require(
            commit == self._commit(target, meta, manifest, pin), 'recovery_existing_target_conflict'
        )
        identities = {}
        for store in runtime.STORES:
            folder = target / 'stores' / store
            database = folder / restore_policy.DATABASES[store]
            signature = files.file_signature(database)
            runtime.require(
                0 < signature[5] <= restore_policy.LIMITS[store], 'recovery_published_store_bound'
            )
            files.file_signature(folder / restore_policy.LOCKS[store])
            runtime.directory(folder / 'backups', private=True)
            identities[store] = (database, signature[:2])
        if status == 'DUPLICATE_ALREADY_RESTORED':
            for store, (_, identity) in identities.items():
                self._check_published_store(target, store, meta['stores'][store], identity)
            runtime.require(
                runtime.load_context(target) == meta
                and canonical_json(target / 'recovery.json')[1] == receipt_pin
                and all(
                    files.file_signature(path)[:2] == identity
                    for path, identity in identities.values()
                ),
                'recovery_published_target_changed',
            )
        files.sync_dir(target.parents[1].parent)
        return {
            **commit,
            'status': status,
            'targetContext': str(target),
            'receiptSha256': receipt_pin,
            'dataRewritten': False,
            'career_operations': 0,
            'HTTP_restore_endpoint': False,
        }

    def restore_backup(self, bundle_root, target_context=None, *, expected_manifest_sha256=None):
        """Retry by the same bundle and target, even after a lost publication reply."""
        bundle = Path(restore_policy.bundle(bundle_root))
        bundle_id = bundle.name.removeprefix('recovery-')
        if expected_manifest_sha256 is not None:
            runtime.require(sha256_text(expected_manifest_sha256), 'recovery_bundle_pin_shape')
        required_realm = None
        if target_context is not None:
            target_context, required_realm = restore_policy.target(target_context)
        manifest, pin, originals = bundle_content(
            bundle, bundle_id, expected_manifest_sha256, required_realm=required_realm
        )
        realm = manifest['sourceContext']['realm']
        target = Path(
            target_context or runtime.DATA / ('restore-' + bundle_id[:12]) / 'contexts' / realm
        )
        target_root = target.parents[1]
        if os.path.lexists(target_root):
            return self._published(target, manifest, pin, 'DUPLICATE_ALREADY_RESTORED')
        self._pin_check()
        stage_root = runtime.DATA / ('restore-' + uuid.uuid4().hex[:12])
        stage_root.mkdir(mode=0o700)
        runtime.write_exclusive(
            stage_root / 'intent.json',
            {
                'schema': 'grove-os-restore-intent/v1',
                'manifestSha256': pin,
                'bundleID': bundle_id,
                'targetPath': str(target),
                'createdAt': runtime.timestamp(),
            },
        )
        files.sync_dir(stage_root)
        files.sync_dir(stage_root.parent)
        stage = stage_root / 'contexts' / realm
        meta = runtime.create_context(stage, realm)
        grants = {
            kind: self._restore_grant(bundle, stage, kind, manifest['stores'][kind])
            for kind in runtime.STORES
        }
        # The normal runtime cannot load a partially restored stage. Restore
        # workers use only their validated binding and exact archive artifacts.
        files.rename_exclusive(stage / 'context.json', stage / 'context.pending.json')
        for store in runtime.STORES:
            self._restore_store(
                bundle,
                stage,
                store,
                manifest['stores'][store],
                meta['stores'][store],
                grants[store],
            )
            runtime.write_exclusive(
                stage_root / (store + '.json'),
                {
                    'store': store,
                    'manifestSha256': pin,
                    'stateSha256': manifest['stores'][store]['state_sha256'],
                },
            )
            files.sync_dir(stage_root)
        runtime.require(
            canonical_json(bundle / 'manifest.json')[1] == pin
            and all(files.file_signature(path) == item for path, item in originals.items()),
            'recovery_source_bundle_changed',
        )
        commit = self._commit(target, meta, manifest, pin)
        runtime.write_exclusive(stage / 'recovery.json', commit)
        files.rename_exclusive(stage / 'context.pending.json', stage / 'context.json')
        runtime.require(runtime.load_context(stage) == meta, 'recovery_stage_context_changed')
        files.sync_dir(stage / 'stores')
        files.sync_dir(stage)
        files.sync_dir(stage.parent)
        files.sync_dir(stage_root)
        try:
            files.rename_exclusive(stage_root, target_root)
        except FileExistsError:
            return self._published(target, manifest, pin, 'DUPLICATE_ALREADY_RESTORED')
        return self._published(target, manifest, pin, 'PASS_THREE_STORE_RESTORE')

    def restore(self, source_context, target_context=None):
        """Back up a current context, then restore the resulting sealed set."""
        _, realm = restore_policy.source(source_context)
        if target_context is not None:
            target, target_realm = restore_policy.target(target_context)
            runtime.require(
                realm == target_realm and not os.path.lexists(target.parents[1]),
                'recovery_fresh_target_required',
            )
        backup = self.backup(source_context)
        result = self.restore_backup(
            backup['bundle'], target_context, expected_manifest_sha256=backup['manifestSha256']
        )
        return {
            **result,
            'bundle': backup['bundle'],
            'fresh_identity': True,
            'snapshots_equal': True,
            'state_sha256': result['stateSha256'],
            'gates': self.receipts.copy(),
        }
