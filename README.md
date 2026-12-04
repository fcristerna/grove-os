# Grove OS

A local-first personal operations app for macOS. It keeps my tasks, schedule, studies,
finances and job applications in one place, on my own laptop, without accounts or cloud sync.
I have used it every day since November 2026.

The interface is in Spanish. The screenshots below use the app's built-in preview data
(invented records), not my own.

| Home | Week agenda |
|---|---|
| ![Home: overdue and planned tasks, today's calendar](docs/screenshots/home.png) | ![Agenda: week load and events](docs/screenshots/agenda-week.png) |

| Finances | Job applications |
|---|---|
| ![Finances: manual payables and receivables](docs/screenshots/finances.png) | ![Career: applications by stage](docs/screenshots/career.png) |

## Why I built it

I have a lot going on at once, and I wanted one place for my tasks, priorities, studies,
personal matters, money and job applications, with the numbers I care about on the first
screen. Health and training got an app of their own, Pulse.

## What it does

- **Home (Inicio):** overdue, planned and finished tasks, today's calendar events, weekly load and
  a monthly money summary.
- **Organize and Agenda:** tasks, projects, goals, notes and weekly reviews; day, week and month views.
- **Finances (Cartera):** manual records of what I owe and what I am owed, with dollar and euro
  amounts estimated in pesos. It never connects to a bank or moves money.
- **Career:** job applications by stage, read from a separate PostgreSQL database.
- **Backups:** offline backup sets, restored into fresh stores and checked after the restore.

## How it is built

```
Brave (local tab) ──HTTP──> Node.js server + web UI (career-server/)
                                   │  two pipes
                         Python controller (control/)
             ┌─────────────────────┼──────────────────────┐
     SQLite stores           PostgreSQL reader       Two small fetchers
  (tasks, finances,         (job applications,       (exchange rates,
   preferences)              read-only)               Google Calendar .ics)
```

- **Web UI (`career-server/web/`):** plain JavaScript modules, HTML and CSS. No framework and no
  bundler; the charts are plain SVG, with no chart library.
- **Node.js server (`career-server/server/`):** serves the UI on `127.0.0.1` and checks a
  per-session CSRF token on every request. It has no access to the data: it passes allowlisted
  operations to the controller over two pipes.
- **Python controller (`control/`):** starts one short-lived process per request. Each process
  works on one SQLite store under a macOS sandbox profile built for its role (`runtime_policy.py`).
- **PostgreSQL schema (`owned-source/`):** separate roles for reading and writing job applications,
  with row-level security.
- **Network:** the app itself never reaches the internet. Only `exchange-rates/` and
  `calendar-feed/` do, each in its own sandbox, and each writes one file that the app reads.

More detail in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), and the reasons behind each choice in
[docs/DECISIONS.md](docs/DECISIONS.md).

## What changed after using it

Using it every day showed me where it was wrong. The finances screen once had six large
figures competing for attention, and the exchange-rate block felt noisy. I cut it down: what
I owe and what I am owed are shown apart and never netted, and estimates in pesos drop the
centavos, because cents on an estimate claim a precision it does not have.

## What is next

I want to use it from my phone as comfortably as from my Mac. The plan is to move it to a small
private Linux server that only my own devices can reach over WireGuard, with passkey login and
encrypted backups. It is in progress; the design is in [docs/PHONE_ACCESS.md](docs/PHONE_ACCESS.md).

## Tests

The interface tests run with Node.js 26:

```sh
node --test calendar-feed/tests/calendar_view.test.mjs exchange-rates/tests/rates_view.test.mjs
```

19 tests pass. The Python tests expect the install folders on my Mac, so they do not run from
this copy.

## About this repository

- This is a public copy of my private repository, with personal data and private paths removed
  (paths on my Mac read `/Users/owner`). History starts on 29 Nov 2026.
- Releases are numbered (v0.18, v0.19…). Each one first runs as a "Lab" install with invented
  data, next to the copy I use every day ("Diario"); the "Ship … to the daily install" commits
  move a release there.
- It is a single-user app for my own Mac. It is not packaged for anyone else to install.

© 2026 Luis Fernando Cristerna. Shared to be read; no license is granted.
