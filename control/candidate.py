"""Identity, absolute paths and executable pins of this Grove OS candidate.

The single place to change when a new candidate (v0.20, v0.21...) is cut: every
other module imports these names instead of repeating literal paths. Constants
only: importing performs no I/O and imports nothing from the product.

The coordinator lives under grove-os/work, never under the old location. That path is now a symbolic link, which SBPL profiles do
not follow and which directory custody checks refuse.

This is the daily release with v0.24 (2026-12-04): the Diario with v0.23 plus my
Google calendar, read-only, in Agenda and Inicio, fetched by a separate program
(calendar-feed/fetch_calendar.py) from the private address I save myself.
The same folders, ports and data as the daily release adopted on 2026-11-29.
It replaces only the app folder; the data folder is kept in place.
"""

from pathlib import Path

LABEL = 'Diario'
GOAL = 'OS-v0.24-PROMOCION-DIARIO'

_HOME = Path('/Users/owner')
_PERSONAL = _HOME / 'Documents/trabajo/grove/personal'
_SUPPORT = _HOME / 'Library/Application Support'

# Coordinator (build inputs, public runtime, QA receipts) and the git worktree.
CONTROL = _PERSONAL / 'grove-os/work/os-lab-20261204'
WORKTREE = _PERSONAL / '.review-worktrees/os-daily-20261204'
# Installed release and its private data, separate from every other candidate.
APP = _SUPPORT / 'Grove OS Diario App'
DATA = _SUPPORT / 'Grove OS Diario'
# Career private source: read-only, through its reader key only.
CAREER_SOURCE = _SUPPORT / 'Grove OS Career/source'
# Loopback ports of the per-realm Node servers, outside the lab series (19972-19991).
PORTS = {'owner': 19930, 'examples': 19931}
# The Owner realm of this candidate holds real records, so Career is read from its source.
CAREER_FOR_OWNER = True

# The one real Owner admitted for a single read-only copy into this candidate.
# Chosen on 2026-11-29 from metadata and receipts only: v0.12 holds the newest
# parity copy of the legacy Owner (2026-11-24) and no store changed since.
# Rechecked for the Diario the same day: the v0.19 and v0.20 Owners are
# untouched parity copies of v0.12 (no store written after their imports at 19:05
# and 20:54), and the legacy Owner was not written after its copy, so v0.12 stays the source.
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
# Brave updates itself, so it is accepted by its code signature instead of an exact
# hash: the fixed path above (no link, regular file) plus a deep codesign check of
# its app bundle against this requirement (Brave's identifier, Developer ID chain
# anchored at Apple, Team ID KL8N8XSYF4). Brave's installer leaves Finder-info
# attributes on its files, outside the signed content, so the strict checks apply
# except the sideband one.
BRAVE_BUNDLE = '/Applications/Brave Browser.app'
BRAVE_REQUIREMENT = (
    'identifier "com.brave.Browser" and anchor apple generic'
    ' and certificate 1[field.1.2.840.113635.100.6.2.6] exists'
    ' and certificate leaf[field.1.2.840.113635.100.6.1.13] exists'
    ' and certificate leaf[subject.OU] = "KL8N8XSYF4"'
)
CODESIGN = '/usr/bin/codesign'
