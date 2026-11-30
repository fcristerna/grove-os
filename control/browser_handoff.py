"""One-use private document for opening this app in ordinary installed Brave.

No profile enumeration, remote debugging, cookies, extensions or existing-token
access. The document contains only this controller's fresh activation capability;
its public pathname alone is passed to LaunchServices. Import performs no I/O.
"""

from pathlib import Path
import base64
import hashlib
import json
import os
import re
import stat
import subprocess
import time
import uuid
from datetime import datetime, timezone
import runtime
from browser_private import BRAVE, brave_signed


def require(value, code):
    if not value:
        raise RuntimeError(code)


def signature(info):
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_uid,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def private_directory(path):
    raw = os.fspath(path)
    p = Path(raw)
    require(p.is_absolute() and str(p) == raw and p.resolve() == p, 'handoff_directory_path')
    for item in (p, *p.parents):
        s = item.lstat()
        require(stat.S_ISDIR(s.st_mode) and not stat.S_ISLNK(s.st_mode), 'handoff_directory_link')
    s = p.lstat()
    require(
        s.st_uid == os.getuid() and stat.S_IMODE(s.st_mode) == 0o700, 'handoff_directory_custody'
    )
    return signature(s)


def read_private(path, cap=65536):
    p = Path(path)
    private_directory(p.parent)
    before = p.lstat()
    require(
        stat.S_ISREG(before.st_mode)
        and not stat.S_ISLNK(before.st_mode)
        and before.st_uid == os.getuid()
        and before.st_nlink == 1
        and stat.S_IMODE(before.st_mode) == 0o600
        and before.st_size <= cap,
        'handoff_file_custody',
    )
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(fd)
        raw = os.read(fd, cap + 1)
        after = os.fstat(fd)
    finally:
        os.close(fd)
    require(
        len(raw) == before.st_size
        and signature(before) == signature(opened) == signature(after) == signature(p.lstat()),
        'handoff_file_changed',
    )
    return raw, signature(before)


def origin_for(ready):
    require(
        type(ready) is dict
        and ready.get('schema') == 'grove-app-ready/v1'
        and ready.get('status') == 'ready'
        and ready.get('host') == '127.0.0.1'
        and type(ready.get('port')) is int
        and 1024 <= ready['port'] <= 65535
        and ready.get('realm') in ('owner', 'examples'),
        'handoff_ready',
    )
    for key in ('contextID', 'datasetID', 'instanceID'):
        try:
            require(str(uuid.UUID(ready[key])) == ready[key], 'handoff_identity')
        except (KeyError, TypeError, ValueError):
            raise RuntimeError('handoff_identity') from None
    expected = (
        'http://ctx-' + ready['contextID'].replace('-', '') + '.localhost:' + str(ready['port'])
    )
    require(ready.get('origin') == expected, 'handoff_origin')
    return expected


class Handoff:
    def __init__(self, run, ready, code, activation_manifest):
        self.run = Path(run)
        self.origin = origin_for(ready)
        self.path = self.run / 'open-grove.html'
        self.cleaned = False
        require(
            re.fullmatch(re.escape(str(runtime.DATA)) + r'/run/[a-f0-9]{12}', str(self.run))
            is not None,
            'handoff_run_namespace',
        )
        private_directory(self.run)
        require(
            type(code) is str and re.fullmatch(r'[A-Za-z0-9_-]{43}', code) is not None,
            'handoff_capability',
        )
        self.activation = Path(activation_manifest)
        require(self.activation == self.run / 'activation.json', 'handoff_activation_path')
        raw, self.activation_signature = read_private(self.activation, 4096)
        v = runtime.decode(raw)
        require(
            set(v)
            == {
                'schema',
                'contextID',
                'datasetID',
                'realm',
                'instanceID',
                'activationHash',
                'expiresAt',
            }
            and v['schema'] == 'grove-app-activation/v1'
            and all(v[k] == ready[k] for k in ('contextID', 'datasetID', 'realm', 'instanceID'))
            and v['activationHash'] == hashlib.sha256(code.encode()).hexdigest(),
            'handoff_binding',
        )
        try:
            parsed = datetime.fromisoformat(v['expiresAt'])
            require(
                parsed.tzinfo is not None and parsed.utcoffset().total_seconds() == 0,
                'handoff_expiry_timezone',
            )
            self.expires = parsed.timestamp()
        except (ValueError, TypeError):
            raise RuntimeError('handoff_expiry') from None
        require(time.time() < self.expires <= time.time() + 600, 'handoff_expiry')
        self.metadata = {k: ready[k] for k in ('contextID', 'datasetID', 'realm', 'instanceID')}
        script = (
            'location.replace('
            + json.dumps(self.origin + '/#activate=' + code, separators=(',', ':'))
            + ');'
        )
        script_hash = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        csp = (
            "default-src 'none'; base-uri 'none'; form-action 'none'; script-src 'sha256-"
            + script_hash
            + "'"
        )
        document = (
            '<!doctype html><html lang="es"><meta charset="utf-8">'
            '<meta name="referrer" content="no-referrer">'
            '<meta http-equiv="Content-Security-Policy" content="' + csp + '">'
            '<title>Grove OS</title><p>Abriendo Grove OS…</p><script>' + script + '</script>'
            '<noscript>Activa JavaScript para abrir Grove OS.</noscript></html>'
        ).encode()
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(document)
            stream.flush()
            os.fsync(stream.fileno())
        self.file_signature = signature(self.path.lstat())
        self.document_sha = hashlib.sha256(document).hexdigest()
        self.verify()

    def verify(self):
        require(not self.cleaned, 'handoff_already_cleaned')
        private_directory(self.run)
        raw, sig = read_private(self.path)
        require(
            sig == self.file_signature and hashlib.sha256(raw).hexdigest() == self.document_sha,
            'handoff_document_replaced',
        )
        require(self.activation_present(), 'handoff_already_consumed')
        require(time.time() < self.expires, 'handoff_expired')
        return {
            'status': 'HANDOFF_VERIFIED',
            'path': str(self.path),
            'origin': self.origin,
            **self.metadata,
        }

    def activation_present(self):
        try:
            self.activation.lstat()
        except FileNotFoundError:
            return False
        _, sig = read_private(self.activation, 4096)
        require(sig == self.activation_signature, 'handoff_activation_replaced')
        return True

    def launch_plan(self):
        self.verify()
        # Brave is accepted by its code signature (it updates itself), at its fixed path.
        binary = BRAVE
        require(
            binary.resolve() == binary
            and stat.S_ISREG(binary.lstat().st_mode)
            and brave_signed(binary),
            'handoff_browser_pin',
        )
        return [str(binary), self.path.as_uri()]

    def open_ordinary(self):
        # Brave receives only the private document URI. LaunchServices can update a
        # file's last-used metadata, which changes its ctime during verification.
        argv = self.launch_plan()
        try:
            process = subprocess.Popen(
                argv,
                cwd='/',
                env={'PATH': '/usr/bin:/bin', 'LANG': 'C', 'TZ': 'UTC'},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
            require(process.poll() in (None, 0), 'handoff_launch_failed')
        except BaseException:
            self.cleanup('launch_failed')
            raise
        return {
            'status': 'HANDOFF_DISPATCHED_NOT_HUMAN_OBSERVED',
            'origin': self.origin,
            **self.metadata,
        }

    def wait_consumed(self, timeout=25):
        require(type(timeout) in (int, float) and 0 <= timeout <= 30, 'handoff_wait_bound')
        deadline = time.monotonic() + timeout
        while self.activation_present():
            self.verify()
            require(time.monotonic() < deadline, 'handoff_consumption_timeout')
            time.sleep(0.04)
        self.cleanup('consumed')
        return {
            'status': 'HANDOFF_CONSUMED',
            'humanUseObserved': False,
            'origin': self.origin,
            **self.metadata,
        }

    def cleanup(self, reason='closed'):
        require(
            reason in ('closed', 'consumed', 'launch_failed', 'expired'), 'handoff_cleanup_reason'
        )
        if self.cleaned:
            return {'status': 'HANDOFF_ALREADY_CLEANED'}
        raw, sig = read_private(self.path)
        require(
            sig == self.file_signature and hashlib.sha256(raw).hexdigest() == self.document_sha,
            'handoff_cleanup_identity',
        )
        self.path.unlink()
        self.cleaned = True
        fd = os.open(self.run, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return {'status': 'HANDOFF_REMOVED', 'reason': reason, 'capabilityRecorded': False}
