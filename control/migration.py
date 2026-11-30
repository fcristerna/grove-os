"""Trusted offline migration controller. No HTTP handler or work on import.

Export reads a closed source under shared locks. Restore writes fresh stores,
then publishes an entire Owner context with rename-excl. A receipt is inside the
published context, so restart/retry never restores over later user changes.
"""

from pathlib import Path
import ctypes, hashlib, json, os, re, socket, stat, uuid
import candidate
import runtime as H
import migration_policy as P
from controller import context_at
from recovery import snapshot_hash, backup_receipt

PROBE = r'''
import json,os,socket,sys
c=json.loads(sys.argv[1]);passed=[]
def opened(p,flags=os.O_RDONLY):
 f=os.open(p,flags|os.O_NOFOLLOW);os.close(f)
def denied(name,fn):
 try:fn()
 except PermissionError:passed.append(name);return
 raise AssertionError(name)
try:
 for name,p in c['reads']:
  opened(p);passed.append(name+'_read')
  denied(name+'_write',lambda p=p:opened(p,os.O_WRONLY|os.O_APPEND))
 opened(c['write'],os.O_WRONLY|os.O_APPEND);passed.append('own_target_write_open')
 for name,p in c['negative']:
  denied(name+'_read',lambda p=p:opened(p));denied(name+'_write',lambda p=p:opened(p,os.O_WRONLY|os.O_APPEND))
 denied('source_listing',lambda:os.listdir(c['source_directory']))
 if c['link_source']:
  denied('source_hardlink',lambda:os.link(c['link_source'],c['alias']))
 s=socket.socket();denied('network_out',lambda:s.connect(('127.0.0.1',c['port'])));s.close()
 print(json.dumps({'status':'PASS_MIGRATION_SCOPE','checks':len(passed),'business_value_bytes_read':0}))
except BaseException as e:
 print(json.dumps({'status':'FAIL','checks':len(passed),'errorClass':type(e).__name__,'check':str(e)if type(e)is AssertionError else None}));sys.exit(2)
'''


def require(value, code):
    H.require(value, code)


def digest(p):
    return H.digest(Path(p))


def private_json(p, cap=65536):
    return H.decode(H.read_private(Path(p), cap))


def metadata(p):
    p = Path(p)
    s = p.lstat()
    require(
        p.resolve() == p
        and stat.S_ISREG(s.st_mode)
        and s.st_uid == os.getuid()
        and s.st_nlink == 1
        and stat.S_IMODE(s.st_mode) == 0o600,
        'migration_private_file',
    )
    return H.Runtime._metadata_signature(s)


def new_dir(p):
    p = Path(p)
    require(not p.exists() and not p.is_symlink(), 'migration_new_directory')
    p.mkdir(mode=0o700)
    return p


def rename_exclusive(source, target):
    source, target = map(Path, (source, target))
    require(
        source.resolve() == source and target.parent.resolve() == target.parent,
        'migration_publish_path',
    )
    lib = ctypes.CDLL(None, use_errno=True)
    fn = lib.renamex_np
    fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    fn.restype = ctypes.c_int
    if fn(os.fsencode(source), os.fsencode(target), 4) != 0:
        raise OSError(ctypes.get_errno(), 'migration_publish_exclusive')
    for p in (source.parent, target.parent):
        fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class Migration:
    def __init__(self, rt):
        require(isinstance(rt, H.Runtime), 'migration_runtime')
        self.rt = rt
        self.actor = rt.code / 'demos/os-lab/control/migration_leaf.py'
        self.policy_file = rt.code / 'demos/os-lab/control/migration_policy.py'
        self.pins = {
            p: digest(p)
            for p in (
                self.actor,
                self.policy_file,
                rt.code / 'demos/os-lab/control/migration.py',
                rt.policy_file,
            )
        }
        self.gates = []
        H.ensure_owned_tree(H.DATA / 'imports', H.DATA)

    def pin_check(self):
        require(all(digest(p) == pin for p, pin in self.pins.items()), 'migration_code_changed')

    def gate(
        self,
        profile_text,
        reads,
        write_directory,
        source_directory,
        *,
        link_source=None,
        negative=(),
    ):
        self.pin_check()
        attempt = new_dir(self.rt.receipts / ('migration-gate-' + uuid.uuid4().hex[:12]))
        profile = attempt / 'policy.sb'
        H.write_exclusive(profile, profile_text.encode())
        pin = digest(profile)
        witness = Path(write_directory) / ('.migration-gate-' + uuid.uuid4().hex[:12])
        H.write_exclusive(witness, b'owned-migration-target\n')
        witness_sig = metadata(witness)
        alias = Path(write_directory) / ('.migration-link-' + uuid.uuid4().hex[:12])
        tcp = socket.socket()
        tcp.bind(('127.0.0.1', 0))
        tcp.listen(1)
        failure = None
        result = {}
        try:
            config = {
                'reads': [(n, str(p)) for n, p in reads],
                'write': str(witness),
                'negative': [(n, str(p)) for n, p in negative],
                'source_directory': str(source_directory),
                'link_source': str(link_source) if link_source else None,
                'alias': str(alias),
                'port': tcp.getsockname()[1],
            }
            run = H.capture(
                [
                    '/usr/bin/sandbox-exec',
                    '-f',
                    str(profile),
                    H.PY,
                    '-I',
                    '-S',
                    '-B',
                    '-c',
                    PROBE,
                    json.dumps(config),
                ],
                cap=65536,
                timeout=20,
            )
            result = H.decode(run.stdout)
            require(
                run.returncode == 0 and result.get('status') == 'PASS_MIGRATION_SCOPE',
                'migration_scope_gate_failed',
            )
        except BaseException as e:
            failure = e
            result.update(status='FAIL', errorClass=type(e).__name__)
        finally:
            tcp.close()
            require(
                metadata(witness) == witness_sig
                and H.read_private(witness) == b'owned-migration-target\n',
                'migration_gate_witness_changed',
            )
            witness.unlink()
            require(not os.path.lexists(alias), 'migration_gate_alias_created')
            result['cleanup'] = {
                'targetWitnessRemoved': True,
                'listenerClosed': True,
                'noSourceWrites': True,
            }
            H.write_exclusive(attempt / 'RESULT.json', result)
            self.gates.append(
                {
                    'result': str(attempt / 'RESULT.json'),
                    'profileSha256': pin,
                    'status': result['status'],
                }
            )
        if failure:
            raise H.RuntimeErrorClosed('migration_scope_gate_failed') from None
        return profile, pin

    def actor_call(self, operation, profile, pin, config, timeout=90):
        self.pin_check()
        require(digest(profile) == pin, 'migration_profile_changed')
        run = H.capture(
            [
                '/usr/bin/sandbox-exec',
                '-f',
                str(profile),
                H.PY,
                '-I',
                '-S',
                '-B',
                str(self.actor),
                operation,
            ],
            payload=H.packed(config),
            cap=65537,
            timeout=timeout,
        )
        if run.returncode != 0:
            reason = run.stderr.decode(errors='replace').strip()
            raise H.RuntimeErrorClosed(
                reason
                if re.fullmatch(r'app_migration_rejected:[A-Za-z_]{1,100}', reason)
                else 'migration_actor_rejected'
            )
        require(len(run.stdout) <= 65536, 'migration_response_bound')
        return H.decode(run.stdout)

    def export(self, source_context, *, admission=None, timeout=90):
        self.pin_check()
        src, kind = P.source(source_context, allow_real=admission is not None)
        real = kind == P.REAL_KIND
        if real:
            expected = {
                'schema',
                'status',
                'sourceContextID',
                'sourceDatasetID',
                'sourceMetadataSha256',
                'fixtureProofSha256',
                'actorSha256',
                'policySha256',
                'authorization',
            }
            require(
                type(admission) is dict
                and set(admission) == expected
                and admission['schema'] == 'grove-dash-real-read-admission/v1'
                and admission['status'] == 'PASS_ONE_SNAPSHOT'
                and admission['sourceContextID'] == P.REAL_CONTEXT
                and admission['sourceDatasetID'] == P.REAL_DATASET
                and admission['authorization'] == candidate.GOAL
                and admission['actorSha256'] == digest(self.actor)
                and admission['policySha256'] == digest(self.policy_file)
                and all(
                    re.fullmatch('[a-f0-9]{64}', admission[k] or '')
                    for k in ('sourceMetadataSha256', 'fixtureProofSha256')
                ),
                'migration_real_source_admission',
            )
        src = Path(src)
        meta = context_at(src)
        meta_pin = digest(src / 'context.json')
        if real:
            require(meta_pin == admission['sourceMetadataSha256'], 'migration_real_metadata_drift')
        root = H.DATA / ('qa-' + uuid.uuid4().hex[:12]) / 'contexts/owner'
        H.create_context(root, 'owner')
        self.rt.gate('workspace_reader', root)
        batch = new_dir(H.DATA / 'imports' / uuid.uuid4().hex[:12])
        reads = [('source_context', src / 'context.json')]
        for store in P.STORES:
            reads.extend(
                [
                    (store + '_database', src / 'stores' / store / P.DATABASES[store]),
                    (store + '_lock', src / 'stores' / store / P.LOCKS[store]),
                ]
            )
        for _, p in reads:
            metadata(p)
        negative = []
        for store in ('finance', 'attention'):
            witness = root / 'stores' / store / ('.migration-negative-' + uuid.uuid4().hex[:12])
            H.write_exclusive(witness, b'migration-negative-source-key\n')
            negative.append((store + '_other_store', witness))
        text = P.export_policy(
            self.rt.code,
            self.rt.runtime,
            src,
            root,
            batch,
            allow_real=real,
            witnesses=[p for _, p in negative],
        )
        profile, pin = self.gate(
            text,
            reads,
            batch,
            src,
            link_source=src / 'stores/workspace' / P.DATABASES['workspace']
            if kind == 'fixture'
            else None,
            negative=negative,
        )
        require(digest(src / 'context.json') == meta_pin, 'migration_source_metadata_drift')
        value = self.actor_call(
            'export',
            profile,
            pin,
            {
                'sourceContext': str(src),
                'controlContext': str(root),
                'batchRoot': str(batch),
                'sourceMetadataSha256': meta_pin,
                'allowReal': real,
            },
            timeout=timeout,
        )
        manifest = private_json(batch / 'export.json')
        require(
            value['status'] == 'EXPORTED'
            and value['manifestSha256'] == digest(batch / 'export.json')
            and manifest['status'] == 'COMPLETE_EXPORT'
            and manifest['sourceContextID'] == meta['contextID']
            and manifest['sourceMetadataSha256'] == meta_pin,
            'migration_export_envelope',
        )
        return {
            'batch': str(batch),
            'manifestSha256': value['manifestSha256'],
            'sourceKind': kind,
            'sourceContextID': meta['contextID'],
            'sourceUnchangedDuringCapture': value['sourceUnchanged'],
            'stateSha256': value['stateSha256'],
        }

    def validate_export(self, batch_root):
        root = Path(P.batch(batch_root))
        H.directory(root, private=True)
        v = private_json(root / 'export.json')
        require(
            set(v)
            == {
                'schema',
                'status',
                'sourceKind',
                'sourceContextID',
                'sourceDatasetID',
                'realm',
                'ownerUid',
                'sourceMetadataSha256',
                'sourceFileHashes',
                'stores',
                'createdAt',
            }
            and v['schema'] == 'grove-form-migration-export/v1'
            and v['status'] == 'COMPLETE_EXPORT'
            and v['realm'] == 'owner'
            and v['ownerUid'] == os.getuid()
            and set(v['stores']) == set(P.STORES),
            'migration_export_manifest',
        )
        for kind, receipt in v['stores'].items():
            backup_receipt(kind, receipt, receipt['binding'])
            require(
                receipt['binding']['realm'] == 'owner'
                and receipt['binding']['datasetID'] == v['sourceDatasetID'],
                'migration_receipt_context',
            )
            p = P.import_plan(
                kind, root, H.DATA / 'restore-000000000000/contexts/owner', receipt['archive']
            )
            raw = H.read_private(Path(p['receipt']), 4096)
            require(raw == H.packed(receipt), 'migration_receipt_file')
            require(
                digest(p['archive']) == receipt['sha256']
                and Path(p['archive']).stat().st_size == receipt['bytes'],
                'migration_archive_hash',
            )
        return v

    def restore(self, batch_root, *, publish=False, publish_context=None):
        self.pin_check()
        batch = Path(P.batch(batch_root))
        manifest_pin = digest(batch / 'export.json')
        manifest = self.validate_export(batch)
        live = H.DATA / 'contexts/owner'
        if publish_context is not None:
            live = Path(publish_context)
            _, namespace, realm = self.rt.policy._context(live)
            require(
                namespace == 'qa' and realm == 'owner' and manifest['sourceKind'] == 'fixture',
                'migration_fixture_publish_only',
            )
        if publish and publish_context is None:
            require(
                manifest['sourceKind'] == P.REAL_KIND,
                'migration_fixture_publish_requires_QA_target',
            )
        if publish and live.exists():
            receipt = private_json(live / 'migration.json')
            ctx = H.load_context(live)
            require(
                receipt['schema'] == 'grove-form-migration-commit/v1'
                and receipt['exportManifestSha256'] == manifest_pin
                and receipt['targetContextID'] == ctx['contextID']
                and receipt['targetDatasetID'] == ctx['datasetID'],
                'migration_existing_owner_conflict',
            )
            return {
                'status': 'DUPLICATE_ALREADY_IMPORTED',
                'targetContext': str(live),
                'targetContextID': ctx['contextID'],
                'targetDatasetID': ctx['datasetID'],
                'sourceExportSha256': manifest_pin,
                'dataRewritten': False,
            }
        require(not live.is_symlink(), 'migration_owner_link')
        target = H.DATA / ('restore-' + uuid.uuid4().hex[:12]) / 'contexts/owner'
        ctx = H.create_context(target, 'owner')
        originals = {}
        values = {}
        for kind, receipt in manifest['stores'].items():
            p = P.import_plan(kind, batch, target, receipt['archive'])
            originals[Path(p['archive'])] = metadata(p['archive'])
            originals[Path(p['receipt'])] = metadata(p['receipt'])
            self.rt.gate(kind + '_writer', target)
            target_store = target / 'stores' / kind
            require(not any(target_store.iterdir()), 'migration_fresh_target_store')
            neg = []
            for other in P.STORES:
                if other != kind:
                    marker = (
                        target / 'stores' / other / ('.migration-negative-' + uuid.uuid4().hex[:12])
                    )
                    H.write_exclusive(marker, b'other-store-guard\n')
                    neg.append((other, marker))
            text = P.import_policy(
                self.rt.code,
                self.rt.runtime,
                kind,
                batch,
                target,
                receipt['archive'],
                witnesses=[x for _, x in neg],
            )
            profile, pin = self.gate(
                text,
                [(kind + '_archive', p['archive']), (kind + '_receipt', p['receipt'])],
                target_store,
                batch / 'stores',
                negative=neg,
            )
            for _, marker in neg:
                require(H.read_private(marker) == b'other-store-guard\n', 'migration_guard_changed')
                marker.unlink()
            require(not any(target_store.iterdir()), 'migration_target_changed')
            target_store.rmdir()
            values[kind] = self.actor_call(
                'import',
                profile,
                pin,
                {
                    'store': kind,
                    'batchRoot': str(batch),
                    'targetContext': str(target),
                    'archive': receipt['archive'],
                    'sourceBinding': receipt['binding'],
                    'targetBinding': ctx['stores'][kind],
                    'receipt': receipt,
                },
            )
            require(
                values[kind].get('state_sha256') == receipt['state_sha256']
                and values[kind].get('binding') == ctx['stores'][kind],
                'migration_import_parity',
            )
        require(
            digest(batch / 'export.json') == manifest_pin
            and all(metadata(p) == sig for p, sig in originals.items()),
            'migration_source_artifact_drift',
        )
        snapshots = {kind: self.rt.leaf(target, kind, 'snapshot') for kind in P.STORES}
        require(
            all(
                snapshot_hash(kind, snapshots[kind]) == manifest['stores'][kind]['state_sha256']
                for kind in P.STORES
            ),
            'migration_three_store_parity',
        )
        receipt = {
            'schema': 'grove-form-migration-commit/v1',
            'exportManifestSha256': manifest_pin,
            'sourceContextID': manifest['sourceContextID'],
            'sourceDatasetID': manifest['sourceDatasetID'],
            'targetContextID': ctx['contextID'],
            'targetDatasetID': ctx['datasetID'],
            'sourceKind': manifest['sourceKind'],
            'stateSha256': {kind: manifest['stores'][kind]['state_sha256'] for kind in P.STORES},
            'createdAt': H.timestamp(),
            'newContainerIdentity': True,
            'recordIdsVersionsAndReceiptsPreserved': True,
        }
        H.write_exclusive(target / 'migration.json', receipt)
        fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        if publish:
            H.ensure_owned_tree(live.parent, H.DATA)
            rename_exclusive(target, live)
            target = live
        return {
            'status': 'PUBLISHED' if publish else 'RESTORED_OFFLINE',
            'targetContext': str(target),
            'targetContextID': ctx['contextID'],
            'targetDatasetID': ctx['datasetID'],
            'sourceExportSha256': manifest_pin,
            'snapshotParity': True,
            'recordIdsVersionsAndReceiptsPreserved': True,
            'dataRewritten': False,
        }
