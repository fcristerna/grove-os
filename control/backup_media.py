"""Bounded age transport for native Examples backups on an operator's local machine.

Carry the returned descriptor digest separately from the ciphertext. The descriptor
binds one transfer (encryption is randomized) to its verified backup generation.
"""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid

# Allow direct execution using fixed Python -I -S -B as well as normal module imports.
if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import recovery
import recovery_files as files
import restore_policy
import runtime

AGE = Path('/opt/homebrew/Cellar/age/1.3.2/bin/age')
AGE_PIN = '5e5d756f6659ca8fe0a2f2e05f126529e5d36c5d65c961e6912966482f0f8de1'
# age receives input and output through already opened file descriptors. It
# needs no network, Home-directory reads, plugin execution or filesystem writes.
AGE_PROFILE = '\n'.join(
    (
        '(version 1)',
        '(allow default)',
        '(deny network*)',
        '(deny file-write*)',
        '(deny file-read* (subpath "/Users") (subpath "/Volumes") (subpath "/private/tmp") (subpath "/private/var/folders"))',
        '(deny process-exec)',
        '(allow process-exec (literal ' + json.dumps(str(AGE)) + '))',
    )
)
SCHEMA = 'grove-app-examples-media/v1'
CHUNK = 65536
META_LIMIT = recovery.CAP
# Store caps come from the native restore contract. The remainder covers eight tar
# headers and their padding, metadata and bounded age framing overhead.
PLAIN_LIMIT = sum(restore_policy.LIMITS.values()) + 6 * META_LIMIT
CIPHER_LIMIT = PLAIN_LIMIT + 1024 * 1024
require = runtime.require


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def inventory(bundle_id):
    require(
        isinstance(bundle_id, str) and re.fullmatch('[0-9a-f]{32}', bundle_id), 'media_bundle_id'
    )
    result = {'manifest.json': META_LIMIT, 'intent.json': META_LIMIT}
    for store in runtime.STORES:
        archive = Path('stores') / store / 'backups' / restore_policy.archive_name(store, bundle_id)
        result[str(archive)] = restore_policy.LIMITS[store]
        result[str(archive.with_suffix('.json'))] = 4096
    return dict(sorted(result.items()))


@contextmanager
def stable_input(path, limit):
    sig = files.file_signature(path)
    require(0 < sig[5] <= limit, 'media_file_size')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        require(files.signature(os.fstat(fd)) == sig, 'media_input_replaced')
        yield stream, sig[5]
        require(
            files.signature(os.fstat(fd)) == sig and files.file_signature(path) == sig,
            'media_input_changed',
        )


def transfer_exact(src, dest, length):
    digest = hashlib.sha256()
    while length:
        block = src.read(min(length, CHUNK))
        require(bool(block), 'media_unexpected_eof')
        if dest is not None:
            dest.write(block)
        digest.update(block)
        length -= len(block)
    return digest.hexdigest()


def header(name, size):
    info = tarfile.TarInfo(name)
    info.size = size
    info.mode = 0o600
    return info.tobuf(format=tarfile.USTAR_FORMAT)


def pack(bundle, bundle_id, output):
    """Emit a deterministic, uncompressed ustar stream with eight regular files."""
    for name, limit in inventory(bundle_id).items():
        with stable_input(bundle / name, limit) as (src, size):
            output.write(header(name, size))
            transfer_exact(src, output, size)
        output.write(bytes((-size) % 512))
    output.write(bytes(1024))
    require(output.tell() <= PLAIN_LIMIT, 'media_plaintext_limit')


def unpack(plain, stage, bundle_id):
    stage.mkdir(mode=0o700)
    for name, limit in inventory(bundle_id).items():
        raw = plain.read(512)
        require(len(raw) == 512 and raw[156:157] == tarfile.REGTYPE, 'media_header')
        info = tarfile.TarInfo.frombuf(raw, encoding='utf-8', errors='strict')
        require(0 < info.size <= limit and raw == header(name, info.size), 'media_member_or_size')
        path = stage / name
        runtime.ensure_owned_tree(path.parent, stage)
        fd = os.open(path, os.O_WRONLY | os.O_EXCL | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as out:
            transfer_exact(plain, out, info.size)
            out.flush()
            os.fsync(fd)
        padding = (-info.size) % 512
        require(plain.read(padding) == bytes(padding), 'media_member_padding')
    require(plain.read(1025) == bytes(1024), 'media_archive_closure')
    for current, _, _ in os.walk(stage, topdown=False):
        files.sync_dir(current)


def run_age(arguments, src, dest, cap, inherited=()):
    require(AGE.is_file() and runtime.digest(AGE) == AGE_PIN, 'media_age_executable')
    total = 0
    digest = hashlib.sha256()
    with subprocess.Popen(
        ['/usr/bin/sandbox-exec', '-p', AGE_PROFILE, str(AGE), *arguments],
        stdin=src,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        pass_fds=inherited,
        cwd='/',
        env={'PATH': '/usr/bin:/bin', 'LANG': 'C'},
    ) as child:
        try:
            deadline = time.monotonic() + 120
            with selectors.DefaultSelector() as ready:
                ready.register(child.stdout, selectors.EVENT_READ)
                while True:
                    left = deadline - time.monotonic()
                    require(left > 0 and ready.select(left), 'media_age_timeout')
                    block = os.read(child.stdout.fileno(), CHUNK)
                    if not block:
                        break
                    total += len(block)
                    require(total <= cap, 'media_output_bound')
                    dest.write(block)
                    digest.update(block)
            require(
                child.wait(timeout=max(0.01, deadline - time.monotonic())) == 0, 'media_age_failed'
            )
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    require(total > 0, 'media_empty_output')
    dest.flush()
    return total, digest.hexdigest()


def check_parts(root, bundle_id, manifest_pin, intent_pin=None):
    manifest, _, _ = recovery.bundle_content(
        root, bundle_id, manifest_pin, required_realm='examples'
    )
    _, intent_hash = recovery.canonical_json(root / 'intent.json')
    require(intent_pin is None or intent_pin == intent_hash, 'media_intent_pin')
    return manifest, intent_hash


def export_examples(bundle, manifest_pin, recipient, media_dir, descriptor_dir):
    bundle = Path(restore_policy.bundle(bundle))
    media_dir, descriptor_dir = Path(media_dir), Path(descriptor_dir)
    require(recovery.sha256_text(manifest_pin), 'media_manifest_pin')
    for directory in (media_dir, descriptor_dir):
        runtime.directory(directory, private=True)
    require(
        not media_dir.is_relative_to(descriptor_dir)
        and not descriptor_dir.is_relative_to(media_dir),
        'media_reference_separation',
    )
    require(
        isinstance(recipient, str)
        and re.fullmatch(r'age1[023456789acdefghjklmnpqrstuvwxyz]{58}', recipient),
        'media_x25519_recipient',
    )
    bundle_id = bundle.name.removeprefix('recovery-')
    _, intent_pin = check_parts(bundle, bundle_id, manifest_pin)
    transfer_id = uuid.uuid4().hex
    ciphertext = media_dir / (transfer_id + '.age')
    descriptor = descriptor_dir / (transfer_id + '.json')
    with tempfile.TemporaryDirectory(dir=media_dir, prefix='.export-') as tmp:
        staging = Path(tmp) / 'payload.age'
        with (
            tempfile.TemporaryFile(dir=bundle.parent) as plain,
            os.fdopen(
                os.open(staging, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'wb'
            ) as encrypted,
        ):
            pack(bundle, bundle_id, plain)
            size = plain.tell()
            plain.seek(0)
            plain_pin = transfer_exact(plain, None, size)
            plain.seek(0)
            # Validate what was actually packed, against independently verified native receipts.
            with tempfile.TemporaryDirectory(
                dir=bundle.parent, prefix='.media-verify-'
            ) as verify_dir:
                copy = Path(verify_dir) / bundle.name
                unpack(plain, copy, bundle_id)
                check_parts(copy, bundle_id, manifest_pin, intent_pin)
            plain.seek(0)
            encrypted_size, cipher_pin = run_age(['-r', recipient], plain, encrypted, CIPHER_LIMIT)
            os.fsync(encrypted.fileno())
        value = {
            'schema': SCHEMA,
            'realm': 'examples',
            'bundleID': bundle_id,
            'manifestSha256': manifest_pin,
            'intentSha256': intent_pin,
            'plaintextBytes': size,
            'plaintextSha256': plain_pin,
            'encryptedBytes': encrypted_size,
            'encryptedSha256': cipher_pin,
        }
        # A descriptor is the commit record. A failed second publication leaves only
        # an unreferenced encrypted file, never an overwritten or authoritative copy.
        with tempfile.TemporaryDirectory(dir=descriptor_dir, prefix='.receipt-') as scratch:
            ref = Path(scratch) / 'descriptor.json'
            runtime.write_exclusive(ref, value)
            files.rename_exclusive(staging, ciphertext)
            files.rename_exclusive(ref, descriptor)
    return {
        'status': 'EXPORTED',
        'bundleID': bundle_id,
        'descriptor': str(descriptor),
        'descriptorSha256': sha(runtime.packed(value) + b'\n'),
        'ciphertext': str(ciphertext),
        'encryptedBytes': encrypted_size,
        'manifestSha256': manifest_pin,
    }


def read_descriptor(path, trusted_pin):
    require(recovery.sha256_text(trusted_pin), 'media_descriptor_pin')
    raw = runtime.read_private(path, META_LIMIT)
    require(sha(raw) == trusted_pin, 'media_descriptor_pin')
    value = runtime.decode(raw)
    keys = {
        'schema',
        'realm',
        'bundleID',
        'manifestSha256',
        'intentSha256',
        'plaintextBytes',
        'plaintextSha256',
        'encryptedBytes',
        'encryptedSha256',
    }
    require(
        type(value) is dict
        and set(value) == keys
        and raw == runtime.packed(value) + b'\n'
        and value['schema'] == SCHEMA
        and value['realm'] == 'examples',
        'media_descriptor',
    )
    inventory(value['bundleID'])
    for key in ('manifestSha256', 'intentSha256', 'plaintextSha256', 'encryptedSha256'):
        require(recovery.sha256_text(value[key]), 'media_digest_shape')
    for key, limit in [('plaintextBytes', PLAIN_LIMIT), ('encryptedBytes', CIPHER_LIMIT)]:
        require(type(value[key]) is int and 0 < value[key] <= limit, 'media_size_bound')
    return value


def import_examples(ciphertext, descriptor, descriptor_pin, identity, *, destination=None):
    """Import to the bound runtime backups namespace or one private transfer receiver."""
    ciphertext, descriptor, identity = map(Path, (ciphertext, descriptor, identity))
    directory = Path(destination) if destination is not None else runtime.DATA / 'backups'
    alternate = runtime.DATA / 'transfer-receivers'
    require(
        directory == runtime.DATA / 'backups'
        or (
            directory.parent.parent == alternate
            and directory.name == 'backups'
            and re.fullmatch(r'[0-9a-f]{32}', directory.parent.name)
        ),
        'media_receiver_namespace',
    )
    runtime.directory(directory, private=True)
    for side_dir in (descriptor.parent, identity.parent):
        require(
            not ciphertext.parent.is_relative_to(side_dir)
            and not side_dir.is_relative_to(ciphertext.parent),
            'media_reference_separation',
        )
    value = read_descriptor(descriptor, descriptor_pin)
    bundle_id = value['bundleID']
    target = directory / ('recovery-' + bundle_id)
    key = runtime.read_private(identity, 4096)
    # Only one native X25519 identity is admitted: no plugins, aliases or passphrase prompts.
    key_lines = [s for s in key.splitlines() if s and not s.startswith(b'#')]
    require(
        len(key_lines) == 1 and re.fullmatch(rb'AGE-SECRET-KEY-1[0-9A-Z]{58}', key_lines[0]),
        'media_x25519_identity',
    )
    with tempfile.TemporaryDirectory(dir=directory, prefix='.receive-') as tmp:
        stage = Path(tmp) / target.name
        with (
            stable_input(ciphertext, CIPHER_LIMIT) as (src, encrypted_size),
            tempfile.TemporaryFile(dir=tmp) as plain,
            tempfile.TemporaryFile(dir=tmp) as identity_fd,
        ):
            require(encrypted_size == value['encryptedBytes'], 'media_ciphertext_size')
            require(
                transfer_exact(src, None, encrypted_size) == value['encryptedSha256'],
                'media_ciphertext_pin',
            )
            src.seek(0)
            identity_fd.write(key_lines[0] + b'\n')
            identity_fd.seek(0)
            fd = identity_fd.fileno()
            size, plain_pin = run_age(
                ['-d', '-i', f'/dev/fd/{fd}'], src, plain, value['plaintextBytes'], (fd,)
            )
            require(
                size == value['plaintextBytes'] and plain_pin == value['plaintextSha256'],
                'media_plaintext_pin',
            )
            plain.seek(0)
            unpack(plain, stage, bundle_id)
        check_parts(stage, bundle_id, value['manifestSha256'], value['intentSha256'])
        try:
            files.rename_exclusive(stage, target)
            status = 'IMPORTED'
        except FileExistsError:
            check_parts(target, bundle_id, value['manifestSha256'], value['intentSha256'])
            status = 'DUPLICATE'
    return {
        'status': status,
        'bundleID': bundle_id,
        'bundle': str(target),
        'manifestSha256': value['manifestSha256'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    exporter = commands.add_parser('export')
    for name in ('bundle', 'manifest-pin', 'recipient', 'media-dir', 'descriptor-dir'):
        exporter.add_argument(name)
    importer = commands.add_parser('import')
    for name in ('ciphertext', 'descriptor', 'descriptor-pin', 'identity'):
        importer.add_argument(name)
    args = vars(parser.parse_args())
    command = args.pop('command')
    args = {k.replace('-', '_'): v for k, v in args.items()}
    print(json.dumps(export_examples(**args) if command == 'export' else import_examples(**args)))


if __name__ == '__main__':
    main()
