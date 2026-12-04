"""Build the candidate from an exact source lock and publish its complete shell exclusively."""

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shlex
import stat
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import candidate

COORD = candidate.CONTROL
WORK = Path(__file__).resolve().parents[3]
APP = candidate.APP
# Release manifest of the installed Diario with v0.23 (sealed 2026-12-03, 6fdbcae) that v0.24 starts from.
BASE_PIN = '7bdb305fad3a4a706f7acf6b969b6ce83426b6135b75556c5c4d2ebe7e070863'
PYTHON = candidate.PYTHON
ENTRY = 'demos/os-lab/control/launcher.py'
# Adds the separate calendar program, the app module that starts and reads it, and the
# page module and style that show the events. Tests and notes stay outside the release.
ADDITIONS = (
    'demos/os-lab/calendar-feed/fetch_calendar.py',
    'demos/os-lab/control/calendar_feed.py',
    'demos/os-lab/career-server/web/calendar.mjs',
    'demos/os-lab/career-server/web/calendar.css',
)
# This is a lab candidate: the full lab accesses, as in v0.23 Lab, plus the three of the calendar.
# Its Cerrar only stops; the backup-then-stop close stays a Diario access.
_L = candidate.LABEL
WRAPPERS = {
    'Abrir ' + _L: 'open_owner',
    'Renovar sesión ' + _L: 'renew_owner',
    'Probar ' + _L: 'open_examples',
    'Renovar ejemplos ' + _L: 'renew_examples',
    'Respaldar ' + _L: 'backup',
    'Consultar respaldo ' + _L: 'backup_status',
    'Generaciones ' + _L: 'generations',
    'Cerrar ' + _L: 'stop',
    'Estado ' + _L: 'status',
    'Actualizar tipo de cambio ' + _L: 'refresh_rates',
    'Conectar calendario ' + _L: 'connect_calendar',
    'Actualizar calendario ' + _L: 'refresh_calendar',
    'Desconectar calendario ' + _L: 'disconnect_calendar',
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


CLOSE = """import hashlib,json,pathlib,subprocess,sys
p=pathlib.Path({entry!r})
if hashlib.sha256(p.read_bytes()).hexdigest() != {pin!r}: raise SystemExit('entry_pin')
def run(*args):
    try:
        out=subprocess.run([{python!r},'-I','-S','-B',str(p),*args],cwd='/',env={{'PATH':'/usr/bin:/bin','LANG':'C','TZ':'UTC'}},
            stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=900).stdout
        value=json.loads(out.strip().splitlines()[-1])
        return value if type(value) is dict else {{'status':'error','code':'unreadable_result'}}
    except Exception:
        return {{'status':'error','code':'unreadable_result'}}
print('Respaldando antes de cerrar...',file=sys.stderr,flush=True)
backup=run('backup')
attempt=backup.get('attemptID') if type(backup.get('attemptID')) is str else None
report=run('backup_status',attempt) if attempt else {{}}
complete=report.get('outcome')=='complete' and report.get('attemptID')==attempt
if complete: print('Respaldo completo: '+attempt,file=sys.stderr,flush=True)
else: print('AVISO: el respaldo no quedó completo ('+str(backup.get('code') or report.get('outcome') or 'sin resultado')+'). Grove OS se cierra igual y tus datos no cambian. Vuelve a correr «Respaldar Grove OS» y confírmalo con «Consultar respaldo de Grove OS».',file=sys.stderr,flush=True)
stop=run('stop')
print(json.dumps({{'status':stop.get('status','error'),'backup':{{'complete':complete,'attemptID':attempt,'outcome':report.get('outcome','unknown'),'code':backup.get('code')}},'stop':stop}},ensure_ascii=False,sort_keys=True))
raise SystemExit(0 if complete and stop.get('status')=='stopped' else 2)
"""


def entry_script(command, pin, logical):
    entry = logical / 'release' / ENTRY
    if command == 'close':
        script = CLOSE.format(entry=str(entry), pin=pin, python=PYTHON)
        return (
            '#!/bin/sh\nexec ' + shlex.quote(PYTHON) + ' -I -S -B -c ' + shlex.quote(script) + '\n'
        ).encode()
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
                'goal': candidate.GOAL,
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
