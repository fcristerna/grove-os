# Using Grove OS from my phone

**Status: in progress.** Decided on 4 Dec 2026; nothing in this document is built yet. The
current app runs only on my Mac.

## The problem

I want to use Grove OS from my iPhone as comfortably as from my Mac. Today it only runs on the
Mac: the server listens on `127.0.0.1`, and the sandboxing relies on macOS.

## Options I considered

| Option | Good | Bad |
|---|---|---|
| **Mac as the server**, phone connects over a private network | Smallest change; data stays on the Mac | Only works while the Mac is on and awake |
| **Native iPhone app with iCloud sync** | Best phone experience, works offline | iCloud needs the paid Apple Developer Program; a second app to build; sync conflicts are the hardest part |
| **Private Linux server** (chosen) | One app for both devices; the UI already adapts to phones; always available | The phone needs a connection; the sandboxing has to be rebuilt for Linux; a server to keep secure |

A native app is still possible later, as a client of this server instead of iCloud.

## Target design

```mermaid
flowchart LR
    M["Mac<br/>(browser)"] -- "WireGuard" --> V
    P["iPhone<br/>(browser, home-screen app)"] -- "WireGuard" --> V
    subgraph V["Small Linux VM · no public ports except WireGuard"]
        N["Node.js server<br/>passkey login + CSRF"] -- "two pipes" --> C["Python controller"]
        C -- "one sandboxed process per request" --> L["SQLite actors"]
        C --> R["Career reader"] --> PG[("PostgreSQL")]
        X["Rates and calendar fetchers"] -.-> F[("one file each")]
    end
    V -- "encrypted backups" --> B[("Off-server storage<br/>+ copy on my Mac")]
```

- **Network:** the server is reachable only through a WireGuard private network that includes
  my own devices. The firewall leaves no other port open, so the app is not on the public internet.
- **Login:** a passkey on top of the private network, so a lost or shared device on the VPN is not
  enough to get in. The per-session CSRF token stays.
- **Isolation:** the same rule as on the Mac (one short-lived process per request, opening only
  its own store), rebuilt with Linux tools: a separate Unix user per role plus systemd sandboxing
  or Landlock. Which of these, decided during the port.
- **Data:** the SQLite stores and PostgreSQL stay as they are. Disk encryption on the VM.
- **Backups:** the existing offline backup sets, encrypted with `age` before leaving the
  server, kept off the server and copied to my Mac. A restore is checked the same way it is today.
- **Fetchers:** the exchange-rate and calendar programs keep running apart, each writing one file.

## Steps

1. Run the current app and its tests on Linux in a local VM, with the new sandboxing.
2. Add WireGuard and passkey login; keep the Mac version working in parallel.
3. Move the daily data to the server; the Mac keeps a restored copy as a backup.
4. Add it to the iPhone home screen and fix whatever is uncomfortable on a phone.

## Risks

- **A compromised server exposes my data.** No public ports, least privilege per process, disk
  encryption, updates, and backups that are encrypted before they leave.
- **A lost phone.** Passkey login on top of the VPN, and the device can be removed from the
  private network.
- **Costs and lock-in.** A small VM is enough, and nothing here depends on one cloud provider.
