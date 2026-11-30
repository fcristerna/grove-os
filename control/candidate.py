"""Identity, absolute paths and executable pins of this Grove OS candidate.

The single place to change when a new candidate (v0.20, v0.21...) is cut: every
other module imports these names instead of repeating literal paths. Constants
only: importing performs no I/O and imports nothing from the product.

The coordinator lives under grove-os/work, never under the old location. That path is now a symbolic link, which SBPL profiles do
not follow and which directory custody checks refuse.
"""

from pathlib import Path

LABEL = 'v0.20'
GOAL = 'OS-v0.20-DEPURACION-VISUAL'

_HOME = Path('/Users/owner')
_PERSONAL = _HOME / 'Documents/trabajo/grove/personal'
_SUPPORT = _HOME / 'Library/Application Support'

# Coordinator (build inputs, public runtime, QA receipts) and the git worktree.
CONTROL = _PERSONAL / 'grove-os/work/os-lab-20261129'
WORKTREE = _PERSONAL / '.review-worktrees/os-lab-20261129'
# Installed release and its private data, separate from every other candidate.
APP = _SUPPORT / 'Grove OS v0.20 Lab App'
DATA = _SUPPORT / 'Grove OS v0.20 Lab'
# Career private source: read-only, through its reader key only.
CAREER_SOURCE = _SUPPORT / 'Grove OS Career/source'
# Loopback ports of the per-realm Node servers.
PORTS = {'owner': 19990, 'examples': 19991}
# The Owner realm of this candidate holds real records, so Career is read from its source.
CAREER_FOR_OWNER = True

# The one real Owner admitted for a single read-only copy into this candidate.
# Chosen on 2026-11-29 from metadata and receipts only: v0.12 holds the newest
# parity copy of the legacy Owner (2026-11-24) and no store changed since.
# Rechecked for v0.20 the same day: the v0.19 Owner is an untouched parity copy of
# v0.12 (no store written after its 19:05 import), so v0.12 stays the admitted source.
REAL_SOURCE = {
    'kind': 'v0.12',
    'context': _SUPPORT / 'Grove OS v0.12/contexts/owner',
    'contextID': 'aef46243-2d7d-5d33-afc1-f4d2c6830603',
    'datasetID': '8e767c7c-020e-4513-bd16-371002e22ded',
}

PYTHON = '/opt/homebrew/Cellar/python@3.13/3.13.5/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python'
NODE = '/opt/homebrew/Cellar/node/26.12.0/bin/node'
BRAVE = '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser'
PYTHON_SHA256 = '619a54258d9057844c176bfb41b56501ee8d00966929c899c2aae73c7ddac506'
NODE_SHA256 = '958810801e23d50ee96c648b269ab1c37e73510d7de7e38f797e6822b5003b3b'
BRAVE_SHA256 = '019e37a757d8dca6dadf7d8e2407d90bd52a0ac31a4e5a49d1cf0a444ab3d3d0'
