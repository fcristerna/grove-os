"""Ordinary Brave handoff; no profile, cookie, tab or process inspection.

The OS receives only our own private file or public app origin. Browser window
state is deliberately unknown. Stopping revokes our server, never quits Brave.
"""

from pathlib import Path
import subprocess, hashlib
from browser_handoff import Handoff, origin_for, BRAVE, PINS, require


class BrowserOrdinary:
    def __init__(self, run, ready):
        self.run = Path(run)
        self.ready = ready
        self.origin = origin_for(ready)
        self.handoff = None
        self.active = False

    def open_only(self):
        return {'status': 'WAITING_FOR_OWN_HANDOFF', 'ordinaryBrowser': True}

    def activate(self, code, manifest):
        self.handoff = Handoff(self.run, self.ready, code, manifest)
        try:
            self.handoff.open_ordinary()
            result = self.handoff.wait_consumed()
            self.active = True
            return result
        finally:
            if self.handoff and not self.handoff.cleaned:
                self.handoff.cleanup()

    def alive(self):
        # Means a delivered backend session, never observed browser/window liveness.
        return self.active

    def focus(self):
        require(self.active, 'ordinary_session_not_delivered')
        require(
            hashlib.sha256(BRAVE.read_bytes()).hexdigest() == PINS[str(BRAVE)],
            'handoff_browser_pin',
        )
        p = subprocess.run(
            ['/usr/bin/open', '-a', str(BRAVE.parents[2]), self.origin + '/'],
            cwd='/',
            env={'PATH': '/usr/bin:/bin', 'LANG': 'C', 'TZ': 'UTC'},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
        require(p.returncode == 0, 'ordinary_public_reopen_failed')
        return {'status': 'PUBLIC_ORIGIN_DISPATCHED', 'humanUseObserved': False}

    def stop(self):
        self.active = False
        if self.handoff and not self.handoff.cleaned:
            self.handoff.cleanup()
        return {
            'status': 'HANDOFF_CLOSED',
            'ordinaryBrowserQuit': False,
            'tabsInspectedOrClosed': False,
        }
