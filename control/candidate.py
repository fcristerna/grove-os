"""Identity, absolute paths and executable pins of this Grove OS candidate.

The single place to change when a new candidate (v0.20, v0.21...) is cut: every
other module imports these names instead of repeating literal paths. Constants
only: importing performs no I/O and imports nothing from the product.

The coordinator lives under grove-os/work, never under the old location. That path is now a symbolic link, which SBPL profiles do
not follow and which directory custody checks refuse.

v0.24 (2026-12-03) starts from the Diario with v0.23 and adds my Google calendar,
read-only, to Agenda and Inicio. A separate program (calendar-feed/fetch_calendar.py)
reads the private address I save myself. It is a lab candidate with its own
folders and ports and fictional records only; the Diario stays the only place that
receives writes, and v0.24 reaches it only with my OK.
"""

from pathlib import Path

LABEL = 'v0.24 Lab'
GOAL = 'OS-v0.24-CALENDARIO'

_HOME = Path('/Users/owner')
_PERSONAL = _HOME / 'Documents/trabajo/grove/personal'
_SUPPORT = _HOME / 'Library/Application Support'

# Coordinator (build inputs, public runtime, QA receipts) and the git worktree.
CONTROL = _PERSONAL / 'grove-os/work/os-lab-20261203'
WORKTREE = _PERSONAL / '.review-worktrees/os-lab-20261203'
# Installed release and its private data, separate from every other candidate.
APP = _SUPPORT / 'Grove OS v0.24 Lab App'
DATA = _SUPPORT / 'Grove OS v0.24 Lab'
# Career private source: read-only, through its reader key only.
CAREER_SOURCE = _SUPPORT / 'Grove OS Career/source'
# Loopback ports of the per-realm Node servers: unassigned to any installed candidate on 2026-12-03.
PORTS = {'owner': 19984, 'examples': 19985}
# The Owner realm of this candidate holds real records, so Career is read from its source.
CAREER_FOR_OWNER = True

# The one real Owner admitted for a single read-only copy into this candidate.
# Since 2026-11-30 the Diario is the only place that receives my writes, so its
# Owner is the source. Identity from the import receipt (MIGRATION_REAL.json,
# target). v0.24 creates no Owner: its review uses fictional records only.
REAL_SOURCE = {
    'kind': 'Diario',
    'context': _SUPPORT / 'Grove OS Diario/contexts/owner',
    'contextID': '9c6574a6-6e8a-57b5-b024-9e1cee29bd7b',
    'datasetID': '05d448ef-a4e4-4126-936f-7332ea593ddb',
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
