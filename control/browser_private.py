"""Owned installed Brave session via private CDP pipes; import has no I/O.

Only fixed local origins and a fresh run/profile are accepted. No normal
profile, TCP debugging endpoint, URL capability in argv/env, cookie reading,
page evaluation or tab enumeration is provided.
"""

from pathlib import Path
import fcntl
import hashlib
import json
import os
import re
import selectors
import stat
import subprocess
import time

import candidate

DATA = candidate.DATA
PY = candidate.PYTHON
BRAVE = Path(candidate.BRAVE)
BRAVE_BUNDLE = Path(candidate.BRAVE_BUNDLE)
# Python keeps its exact hash. Brave updates itself and is accepted by signature.
PINS = {PY: candidate.PYTHON_SHA256}
ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C', 'TZ': 'UTC'}


def require(value, code):
    if not value:
        raise RuntimeError(code)


def brave_signed(binary=BRAVE, bundle=BRAVE_BUNDLE):
    """True only for the fixed Brave executable of a bundle that passes the signature requirement.

    The path stays fixed: no link anywhere, a regular file owned by root or this
    user, not group/world writable, and the main executable of that bundle. Then
    codesign verifies the whole bundle, nested code included, against Brave's
    identifier and Team ID under an Apple-anchored Developer ID chain.
    """
    binary, bundle = Path(binary), Path(bundle)
    try:
        info = binary.lstat()
        if not (
            binary.is_absolute()
            and binary.resolve(strict=True) == binary
            and bundle.resolve(strict=True) == bundle
            and binary.parent == bundle / 'Contents/MacOS'
            and stat.S_ISREG(info.st_mode)
            and info.st_uid in (0, os.getuid())
            and not info.st_mode & 0o022
        ):
            return False
        run = subprocess.run(
            [
                candidate.CODESIGN,
                '--verify',
                '--deep',
                '--strict=symlinks',
                '-R=' + candidate.BRAVE_REQUIREMENT,
                str(bundle),
            ],
            cwd='/',
            env=ENV,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return run.returncode == 0


def private_directory(path):
    for item in (path, *path.parents):
        info = item.lstat()
        require(
            stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode), 'browser_directory_link'
        )
    info = path.lstat()
    require(
        info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
        'browser_directory_custody',
    )


def private_pipe():
    originals = os.pipe()
    copies = []
    try:
        for descriptor in originals:
            duplicate = fcntl.fcntl(descriptor, fcntl.F_DUPFD, 10)
            os.set_inheritable(duplicate, False)
            copies.append(duplicate)
        return tuple(copies)
    except BaseException:
        for descriptor in copies:
            os.close(descriptor)
        raise
    finally:
        for descriptor in originals:
            os.close(descriptor)


class BrowserPrivate:
    def __init__(self, run, origin):
        raw = os.fspath(run)
        self.run = Path(raw)
        require(
            str(self.run) == raw
            and re.fullmatch(re.escape(str(DATA)) + r'/run/[a-f0-9]{12}', raw) is not None,
            'browser_run_namespace',
        )
        require(origin in ('http://127.0.0.1:19950', 'http://127.0.0.1:19951'), 'browser_origin')
        self.origin = origin
        self.profile = self.run / 'brave-profile'
        self.process = None
        self.send = self.receive = None
        self.serial = 0
        self.buffer = bytearray()
        self.target = None

    def open_only(self):
        require(self.process is None, 'browser_already_started')
        private_directory(self.run)
        require(
            not self.profile.exists() and not self.profile.is_symlink(),
            'browser_fresh_profile_required',
        )
        self.profile.mkdir(mode=0o700)
        private_directory(self.profile)
        for binary, pin in PINS.items():
            path = Path(binary)
            require(
                path.resolve(strict=True) == path
                and stat.S_ISREG(path.lstat().st_mode)
                and hashlib.sha256(path.read_bytes()).hexdigest() == pin,
                'browser_executable_pin',
            )
        require(brave_signed(), 'browser_executable_pin')
        child_read = child_write = None
        try:
            child_read, self.send = private_pipe()
            self.receive, child_write = private_pipe()
            os.set_blocking(self.send, False)
            os.set_blocking(self.receive, False)
            shim = "import os,sys;a,b=int(sys.argv[1]),int(sys.argv[2]);os.dup2(a,3,inheritable=True);os.dup2(b,4,inheritable=True);os.close(a);os.close(b);os.execv(sys.argv[3],sys.argv[3:])"
            self.process = subprocess.Popen(
                [
                    PY,
                    '-I',
                    '-S',
                    '-B',
                    '-c',
                    shim,
                    str(child_read),
                    str(child_write),
                    str(BRAVE),
                    '--user-data-dir=' + str(self.profile),
                    '--remote-debugging-pipe',
                    '--no-first-run',
                    '--no-default-browser-check',
                    '--disable-background-networking',
                    '--disable-sync',
                    '--disable-extensions',
                    '--no-startup-window',
                ],
                cwd='/',
                env=ENV,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                pass_fds=(child_read, child_write),
            )
            os.close(child_read)
            child_read = None
            os.close(child_write)
            child_write = None
            self._cdp('Browser.getVersion', {})
            return {'status': 'browser_open', 'private_profile': True}
        except BaseException:
            self.stop()
            raise
        finally:
            for descriptor in (child_read, child_write):
                if descriptor is not None:
                    os.close(descriptor)

    def _cdp(self, method, params):
        require(
            method
            in (
                'Browser.getVersion',
                'Browser.close',
                'Target.createTarget',
                'Target.activateTarget',
                'Target.closeTarget',
            )
            and type(params) is dict,
            'browser_method_denied',
        )
        if method in ('Target.activateTarget', 'Target.closeTarget'):
            require(
                self.target is not None and params == {'targetId': self.target},
                'browser_owned_target_required',
            )
        if method == 'Target.createTarget':
            require(
                set(params) == {'url'}
                and type(params['url']) is str
                and re.fullmatch(
                    re.escape(self.origin) + r'/#activate=[A-Za-z0-9_-]{43}', params['url']
                )
                is not None,
                'browser_activation_url',
            )
        require(
            self.process is not None
            and self.process.poll() is None
            and self.send is not None
            and self.receive is not None,
            'browser_pipe_unavailable',
        )
        self.serial += 1
        serial = self.serial
        frame = (
            json.dumps(
                {'id': serial, 'method': method, 'params': params}, separators=(',', ':')
            ).encode()
            + b'\0'
        )
        require(len(frame) <= 4096, 'browser_command_bound')
        deadline = time.monotonic() + 15
        written = 0
        events = 0
        with selectors.DefaultSelector() as selected:
            selected.register(self.send, selectors.EVENT_WRITE)
            while written < len(frame):
                remaining = deadline - time.monotonic()
                require(remaining > 0 and bool(selected.select(remaining)), 'browser_pipe_timeout')
                try:
                    written += os.write(self.send, frame[written:])
                except BlockingIOError:
                    continue
            selected.unregister(self.send)
            selected.register(self.receive, selectors.EVENT_READ)
            while True:
                while b'\0' in self.buffer:
                    raw, _, rest = self.buffer.partition(b'\0')
                    self.buffer = bytearray(rest)
                    require(bool(raw), 'browser_empty_frame')
                    response = json.loads(raw)
                    events += 1
                    require(type(response) is dict and events <= 256, 'browser_response_shape')
                    if response.get('id') == serial:
                        require(
                            'error' not in response and type(response.get('result')) is dict,
                            'browser_command_failed',
                        )
                        return response['result']
                remaining = deadline - time.monotonic()
                require(remaining > 0 and bool(selected.select(remaining)), 'browser_pipe_timeout')
                try:
                    block = os.read(self.receive, 65536)
                except BlockingIOError:
                    continue
                require(bool(block), 'browser_pipe_closed')
                self.buffer.extend(block)
                require(len(self.buffer) <= 1048576, 'browser_response_bound')

    def activate(self, code, activation_manifest):
        require(
            type(code) is str and re.fullmatch(r'[A-Za-z0-9_-]{43}', code) is not None,
            'browser_activation_shape',
        )
        activation_manifest = Path(activation_manifest)
        require(
            activation_manifest.parent == self.run
            and activation_manifest.name == 'activation.json',
            'browser_activation_binding',
        )
        before = activation_manifest.lstat()
        require(
            stat.S_ISREG(before.st_mode)
            and before.st_uid == os.getuid()
            and before.st_nlink == 1
            and stat.S_IMODE(before.st_mode) == 0o600,
            'browser_activation_custody',
        )
        created = self._cdp('Target.createTarget', {'url': self.origin + '/#activate=' + code})
        require(
            type(created.get('targetId')) is str and 1 <= len(created['targetId']) <= 200,
            'browser_target_unconfirmed',
        )
        previous = self.target
        self.target = created['targetId']
        if previous is not None:
            current = self.target
            self.target = previous
            try:
                require(
                    self._cdp('Target.closeTarget', {'targetId': previous}).get('success') is True,
                    'browser_owned_target_close',
                )
            finally:
                self.target = current
        deadline = time.monotonic() + 12
        while True:
            try:
                current = activation_manifest.lstat()
            except FileNotFoundError:
                break  # The owned server consumed it.
            require(
                stat.S_ISREG(current.st_mode)
                and current.st_uid == os.getuid()
                and current.st_nlink == 1
                and stat.S_IMODE(current.st_mode) == 0o600
                and (before.st_dev, before.st_ino) == (current.st_dev, current.st_ino),
                'browser_activation_replaced',
            )
            require(
                time.monotonic() < deadline and self.process.poll() is None,
                'browser_activation_unconfirmed',
            )
            time.sleep(0.05)  # Bounded explicit activation handoff; not a monitor.
        self.focus()
        return {'status': 'activated', 'private_profile': True}

    def focus(self):
        self._cdp('Target.activateTarget', {'targetId': self.target})
        return {'status': 'focused', 'private_profile': True}

    def alive(self):
        return self.process is not None and self.process.poll() is None and self.target is not None

    def stop(self):
        process = self.process
        forced = False
        try:
            if process is not None and process.poll() is None:
                try:
                    self._cdp('Browser.close', {})
                except (OSError, ValueError, RuntimeError):
                    pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    forced = True
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)
            return {'status': 'stopped', 'forced': forced, 'profile_retained': True}
        finally:
            if process is None or process.poll() is not None:
                self.process = None
                self.target = None
            for name in ('send', 'receive'):
                descriptor = getattr(self, name)
                if descriptor is not None:
                    os.close(descriptor)
                    setattr(self, name, None)
            self.buffer.clear()
