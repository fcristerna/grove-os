# Decisions

The main design decisions behind Grove OS, with the date each one shows up in the history.
The first group was already in place in the first commit; the rest came while using the app.

## In place at the first commit (29 Nov 2026) · [`49f2893`](https://github.com/fcristerna/grove-os/commit/49f2893be0081fefb15e6619e354b4650400300f)

| Decision | Why | What it costs |
|---|---|---|
| Keep all data on my own Mac: no accounts, no server, no cloud sync. | Tasks, money and job applications are private. Nothing to leak if nothing leaves the laptop. | No phone access yet (see [PHONE_ACCESS.md](PHONE_ACCESS.md)). Backups are my job. |
| The app has no network access: every sandbox profile denies it, and the page only allows `connect-src 'self'`. | A bug or a bad dependency cannot send data anywhere. | Anything online (rates, calendar) needs a separate program. |
| One short-lived process per request, each in a macOS sandbox built for its role, opening only its own SQLite store. | A failure or an exploit in one request cannot reach the other stores. | More moving parts than a single server process; macOS-only for now. |
| The Node.js server never opens a store; it passes allowlisted operations to the controller over two pipes, with size limits. | The part that talks to the browser holds no data and no credentials. | Every new operation has to be added to the allowlist. |
| Job applications live in PostgreSQL with separate reader and writer roles and row-level security; the app only reads. | Reading and writing are separate rights, so the app cannot change an application by mistake. | A second database to run next to SQLite. |
| Offline backup sets, restored into fresh stores and checked after the restore. | A backup is only useful if the restore is proven. | Backups take space; there is no automatic cleanup yet. |

## Added while using it

| Date | Decision | Why | Commit |
|---|---|---|---|
| 29 Nov 2026 | Every install path, port and executable pin lives in one file (`candidate.py`); the launcher runs it only if its hash matches the release manifest. | One place to change per release, and no silent edits. | [`abb64fc`](https://github.com/fcristerna/grove-os/commit/abb64fc2ad12ff3eae4fe8f2d445005e73374a73) |
| 29 Nov 2026 | Charts in plain SVG with no chart library; every block shows its source and last update, and "no data" looks different from "failed". | No third-party code next to my data, and I can tell a quiet week from a broken read. | [`1e053ea`](https://github.com/fcristerna/grove-os/commit/1e053ea4719ff6f3f06d01c34c4de12f19c04fbd) |
| 29 Nov 2026 | Each release runs first as a Lab install with invented data, next to my daily copy; closing the app makes a backup. | I try a release before it touches real records. | [`c80f63a`](https://github.com/fcristerna/grove-os/commit/c80f63a0e852ffe6fbd451bc8d85b03afd9eca35) |
| 29 Nov 2026 | Brave is checked by its Apple code signature instead of a fixed hash. | Brave updates itself; a hash pin would block the app after every update. | [`c80f63a`](https://github.com/fcristerna/grove-os/commit/c80f63a0e852ffe6fbd451bc8d85b03afd9eca35) |
| 2 Dec 2026 | One token file (`tokens.css`) defines every color, size and font; the other stylesheets read from it. | Changing the look means changing one file. | [`db90a19`](https://github.com/fcristerna/grove-os/commit/db90a1925afb9803ca73f08f5efdfc09dd356d77) |
| 3 Dec 2026 | Exchange rates come from a separate sandboxed program that writes one file; the app reads it, checks it again and never stores converted values. | The app stays offline, and an estimate never turns into a record. | [`7a9c474`](https://github.com/fcristerna/grove-os/commit/7a9c4745ecc24a049d9e7d5da5ffeb221d1d6cdb) |
| 3 Dec 2026 | Money I owe and money I am owed are never netted, and estimates in pesos show no centavos. | Netting hid what I actually had to pay; cents on an estimate claimed false precision. | [`111ad55`](https://github.com/fcristerna/grove-os/commit/111ad559d902586bcfc945e28ef0a8296ad33a24) |
| 3 Dec 2026 | The calendar is read-only, fetched by its own sandboxed program (GET to `calendar.google.com` only, no redirects); the app's API never returns the feed address. | The private feed address is a secret; only one small program ever sees it. | [`56805c5`](https://github.com/fcristerna/grove-os/commit/56805c552e8c2fd95abe9df5732954f8e93bddba) |
| 4 Dec 2026 | Use Grove OS from my phone through a private Linux server instead of a native app with iCloud sync. **In progress.** | One app for both devices, no extra Apple fee, data still on machines I control. | [PHONE_ACCESS.md](PHONE_ACCESS.md) |
