"""Build v0.18 from an exact source lock and publish its complete shell exclusively."""

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shlex
import stat
import tempfile

COORD = Path('/Users/owner/grove/grove-os-revision-integral/work/os-lab-20261125')
WORK = Path(__file__).resolve().parents[3]
APP = Path('/Users/owner/Library/Application Support/Grove OS v0.18 Lab App')
BASE_PIN = '987d39c667e76a4bcd97de44fa62e6285a98a6e78a610ae19786a06598c4e5e6'
PYTHON = '/opt/homebrew/Cellar/python@3.13/3.13.5/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python'
ENTRY = 'demos/os-lab/control/launcher.py'
# Build-time tooling stays outside the operator's runtime. All other inputs come from the v0.17 seal.
ADDITIONS = ()
WRAPPERS = {
    'Probar v0.18': 'open_examples',
    'Renovar sesión v0.18': 'renew_examples',
    'Respaldar v0.18': 'backup',
    'Consultar respaldo v0.18': 'backup_status',
    'Generaciones v0.18': 'generations',
    'Cerrar v0.18': 'stop',
    'Estado v0.18': 'status',
}
LOCK = COORD / 'BUILD_INPUTS.json'


def require(value, message):
    if not value:
        raise ValueError(message)


def encode(value):
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n'
    ).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def store(path, raw, mode):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(raw)
        os.fchmod(stream.fileno(), mode)
        stream.flush()
        os.fsync(stream.fileno())


def publish(source, destination):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renamex_np(os.fsencode(source), os.fsencode(destination), 4) != 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number), str(destination))
    sync_dir(destination.parent)


def source(name):
    root = COORD if name.startswith('public-runtime/') else WORK
    path = root / name
    require(path.resolve(strict=True) == path and path.is_relative_to(root), 'source_path')
    st = path.lstat()
    require(
        stat.S_ISREG(st.st_mode)
        and st.st_uid == os.getuid()
        and st.st_nlink == 1
        and not st.st_mode & 0o022
        and st.st_size <= 134217728,
        'source_custody',
    )
    return path


def baseline():
    base = json.loads((COORD / 'BASE.json').read_text())
    require(base['worktree'] == str(WORK) and base['app'] == str(APP), 'context')
    manifest = (Path(base['sourceCode']).parent / 'release-manifest.json').read_bytes()
    require(sha(manifest) == base['sourceManifestSha256'] == BASE_PIN, 'baseline_pin')
    initial = json.loads(manifest)
    require(
        initial['files'] == base['sourceFiles'] and initial['modes'] == base['sourceModes'],
        'baseline_files',
    )
    return base


def freeze(extras):
    base = baseline()
    require(
        len(extras) == len(ADDITIONS) and set(extras) == set(ADDITIONS), 'release_input_allowlist'
    )
    files, modes = {}, {}
    for name in sorted(set(base['sourceFiles']) | set(extras)):
        path = source(name)
        files[name] = sha(path.read_bytes())
        modes[name] = base['sourceModes'].get(name, 0o600)
        if name.startswith('public-runtime/'):
            require(files[name] == base['sourceFiles'][name], 'public_runtime_changed')
    return {
        'schema': 'grove-app-build-inputs/v1',
        'baseSha256': BASE_PIN,
        'app': str(APP),
        'extras': sorted(extras),
        'files': files,
        'modes': modes,
    }


def entry_script(command, pin, logical):
    entry = logical / 'release' / ENTRY
    script = f"""import hashlib,pathlib,runpy,sys
p=pathlib.Path({str(entry)!r})
if hashlib.sha256(p.read_bytes()).hexdigest() != {pin!r}: raise SystemExit('entry_pin')
sys.argv=[str(p),{command!r},*sys.argv[1:]]
runpy.run_path(str(p),run_name='__main__')
"""
    args = ' "$@"' if command in ('backup', 'backup_status', 'generations') else ''
    return (
        '#!/bin/sh\nexec '
        + shlex.quote(PYTHON)
        + ' -I -S -B -c '
        + shlex.quote(script)
        + args
        + '\n'
    ).encode()


def build(lock, destination, *, logical=APP):
    require(lock == freeze(lock['extras']), 'frozen_input_changed')
    require(not os.path.lexists(destination), 'destination_exists')
    require(
        destination == APP or destination.is_relative_to(COORD / 'build-qa'), 'destination_refused'
    )
    require(destination.parent.resolve(strict=True) == destination.parent, 'destination_parent')
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix='.app-build-') as tmp:
        # Keep the TemporaryDirectory itself in place, so cleanup cannot race a new publication.
        stage = Path(tmp) / 'app'
        stage.mkdir(mode=0o700)
        files, modes = lock['files'], lock['modes']
        for name, expected in files.items():
            data = source(name).read_bytes()
            require(sha(data) == expected, 'input_changed_during_build')
            store(stage / 'release' / name, data, modes[name])
        manifest = encode(
            {
                'schema': 'grove-app-release/v1',
                'goal': 'OS-v0.18-AGENDA-ORGANIZAR',
                'files': files,
                'modes': modes,
            }
        )
        store(stage / 'release-manifest.json', manifest, 0o600)
        store(
            stage / 'current.json',
            encode(
                {
                    'schema': 'grove-app-current/v1',
                    'release': str(logical / 'release'),
                    'releaseManifestSha256': sha(manifest),
                }
            ),
            0o600,
        )
        for label, command in WRAPPERS.items():
            store(stage / (label + '.command'), entry_script(command, files[ENTRY], logical), 0o700)
        for folder, _, _ in os.walk(stage, topdown=False):
            sync_dir(Path(folder))
        publish(stage, destination)
    return {
        'status': 'PUBLISHED',
        'app': str(destination),
        'code': str(destination / 'release'),
        'files': len(files),
        'releaseManifestSha256': sha(manifest),
        'buildLockSha256': sha(encode(lock)),
    }


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    first = sub.add_parser('freeze')
    first.add_argument('--extra', action='append')
    sub.add_parser('install')
    args = parser.parse_args()
    if args.action == 'freeze':
        lock = freeze(ADDITIONS if args.extra is None else args.extra)
        with tempfile.TemporaryDirectory(dir=COORD, prefix='.freeze-') as tmp:
            staged = Path(tmp) / 'build-inputs'
            store(staged, encode(lock), 0o600)
            publish(staged, LOCK)
        return {'status': 'FROZEN', 'lock': str(LOCK), 'sha256': sha(encode(lock))}
    info = LOCK.lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.getuid()
        and info.st_nlink == 1
        and stat.S_IMODE(info.st_mode) == 0o600
        and info.st_size < 2097152,
        'build_lock_custody',
    )
    raw = LOCK.read_bytes()
    lock = json.loads(raw)
    require(encode(lock) == raw, 'build_lock_encoding')
    return build(lock, APP)


if __name__ == '__main__':
    print(json.dumps(main()))
