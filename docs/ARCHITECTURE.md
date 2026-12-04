# Architecture

Grove OS runs on one Mac for one person. The design goal is simple: my data stays on my laptop,
and each piece of code can only reach what it needs.

```mermaid
flowchart LR
    B["Brave<br/>(fresh profile)"] -- "HTTP on 127.0.0.1<br/>CSRF token" --> N["Node.js server<br/>career-server/server"]
    N -- "JSON over two pipes" --> C["Python controller<br/>control/controller.py"]
    C -- "one sandboxed process<br/>per request" --> L["SQLite actor<br/>control/local_leaf.py"]
    L --> S[("SQLite stores<br/>tasks · finances · preferences")]
    C -- "read-only, own process" --> R["Career reader<br/>control/career_reader.py"]
    R --> P[("PostgreSQL<br/>owned-source/")]
    X["exchange-rates/<br/>fetch_rates.py"] -. "writes one file" .-> FX[("last good rates")]
    G["calendar-feed/<br/>fetch_calendar.py"] -. "writes one file" .-> FC[("calendar events")]
    C -. "reads and checks again" .-> FX
    C -. "reads and checks again" .-> FC
```

## A request, step by step

1. The launcher opens Brave on a per-session host (`ctx-<id>.localhost`) bound to `127.0.0.1`.
   Every request carries the session's CSRF token and context id.
2. The Node.js server serves the static UI. Data requests become allowlisted operations sent as
   JSON over two pipes it inherited from the controller (`broker-client.mjs`); the server
   never opens a store itself. Sizes are capped: commands 32 KiB, metadata 4 KiB, replies 4 MiB
   (`json-limits.mjs`).
3. The controller validates the operation and starts one short-lived process for it
   (`local_leaf.py`). The store, role and root come from the controller as arguments; the request
   only supplies the operation and its parameters on stdin.
4. That process runs under a `sandbox-exec` profile built for its role (`runtime_policy.py`): it
   can open its own store and nothing else, and it has no network.

## Data

- **SQLite stores** (`workspace_store.py`, `finance_store.py`, `attention_store.py`): tasks,
  projects, notes, finances and preferences. The home page reads aggregate, read-only queries.
- **PostgreSQL** (`owned-source/`): job applications, with separate reader and writer roles and
  row-level security. The app only reads it, through `career_reader.py` in its own process.
- **Backups** (`recovery.py`, `backup_*.py`, `restore_*.py`): consistent offline backup sets. A
  restore writes fresh stores, publishes them as a whole and then checks each one
  (`restore_check_leaf.py`).

## Network

The app has no network access: every sandbox profile denies it, and the page's Content Security
Policy only allows `connect-src 'self'`. Two small programs are the exception, and they run
apart from the app:

- `exchange-rates/fetch_rates.py` asks Banco de México and the European Central Bank for the
  reference price of the dollar and the euro.
- `calendar-feed/fetch_calendar.py` downloads the private `.ics` feeds I connect, with GET
  requests only to `calendar.google.com` and no redirects.

Each one runs in its own sandbox, keeps the last good result in one file, and never sees the
app's data. The app reads that file and validates it again before showing it.

## Web UI

Plain ES modules with no framework and no bundler. `app.mjs` starts the shell (`shell.mjs`) and
one view per section (`home-view.mjs`, `day-view.mjs`, `finance-view.mjs`, `career-view.mjs`, …).
The charts are small SVG helpers written for this app (`charts.mjs`, `week-charts.mjs`,
`section-charts.mjs`). All colors, type and spacing come from `tokens.css`; `theme.css` sits on top.

## Releases

`candidate.py` holds every install path, port and executable pin. `build_candidate.py` builds a
release from an exact source lock and writes its manifest; the launcher only runs
`candidate.py` after its hash matches that manifest. A new release first runs as a Lab install
with invented data, and moves to the daily install once I have used and checked it.
