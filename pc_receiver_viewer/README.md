# PC Receiver Viewer — read-only "Digital Eye Vault" viewer

A **separate, standalone** companion to `pc_receiver/receiver.py`. It does
not run the phone-pairing/upload pipeline and never writes to inspection
data — it only opens (read-only) the same `received_data/` folder and
per-app `data.xlsx` files receiver.py already produces, and serves them to
other users as a password-protected web page with Excel download.

Why this is a separate app instead of new routes in `receiver.py`:
`receiver.py`'s dashboard is deliberately restricted to `127.0.0.1` only —
it was never meant to be reachable off the PC it runs on. This viewer is
the opposite: it's *meant* to be reached by other machines, so it needs its
own login and its own exposure story, kept completely apart from the
phone-pairing security model. Running it as its own process also means a
bug or restart here can never affect the live phone → PC sync pipeline.

## What it does and doesn't do

- ✅ View received inspections (VIN, model, task results, images) across
  every phone/app that has sent data.
- ✅ Filter by VIN/model text, OK/NOT OK, and date range.
- ✅ Download the full running Excel file, or a filtered export.
- ✅ Download the NOT OK training-image dataset as a ZIP, scoped to one app
  (the app you have open), optionally one task within it, and/or a capture
  date range (e.g. "just today's") -- so a repeat pull doesn't have to
  re-download everything again.
- ✅ **Generate Report** (Apps page): one Excel with per-app storage, total / unique / duplicate VINs, scan and VIN pass/fail, plus sheets by day, shift, month, model, task, a duplicate-VIN list and free space on every drive.
- ❌ No pairing, no upload, no delete, no settings, no device management.
  Every route is read-only at the code level (files are only ever opened
  for reading) — the negative-dataset ZIP download above has no delete
  counterpart here; deleting that dataset stays receiver.py/localhost-only.
- ❌ No access to `receiver.py`'s admin dashboard, config, or device list —
  those stay on the receiver, localhost-only, exactly as today.

## Run from source

```bash
cd pc_receiver_viewer
pip install -r requirements.txt
set VIEWER_DATA_DIR=C:\path\to\receiver\received_data   REM see "Pointing at your data" below
python viewer.py
```

On first run, if you haven't set `VIEWER_PASSWORD`, it generates a random
password, prints it once, and writes it to `FIRST_RUN_PASSWORD.txt` next to
the script — share that password with viewers, then delete the file. To set
your own password instead:

```bash
python viewer.py --set-password
```

(or set the `VIEWER_PASSWORD` environment variable before the very first
run, which skips the auto-generated one).

**Changing the password later:** run the same command again any time —
`python viewer.py --set-password` — it always overwrites whatever password
was set before, there's no limit to how many times you can rotate it.
**One thing to remember:** the running viewer process only reads the
password when it starts up, so if the viewer is currently running, stop it
first, run `--set-password`, then start it again — otherwise it keeps
accepting the old password until it's restarted.

## Pointing at your data

This app doesn't ingest anything itself — it just reads a data folder, and
where that folder is is an **admin-only setting** — there is no route in
the web UI to view or change it, so nobody who opens the shared link can
ever see or touch this setting, no matter what they click.

Set (or change) it with:

```bash
python viewer.py --set-data-dir
```

Run with no path, and it opens a native folder-browse window — click your
way to the receiver's data folder instead of typing a path that could have
a typo. (Needs a graphical session to show that window — if you're running
this from a non-graphical/remote console, pass the path directly instead:
`python viewer.py --set-data-dir "S:\PCReceiverData"`.) Either way, use the
exact folder shown in the receiver's own **⚙ Settings** screen, since
that's what it's actually writing to.

This saves the path permanently in `viewer_config.json` next to the
script/exe — re-run the same command any time to point it at a different
folder instead, it always overwrites the previous value. From then on, just
run `viewer.py` (or the `.exe`) normally, no environment variable needed.
Same restart note as the password: if the viewer is already running, stop
it, change the folder, then start it again.

(`VIEWER_DATA_DIR` as an environment variable still works too, e.g. for a
scripted first-run — it's only used if nothing has been saved via
`--set-data-dir` yet, same priority order the receiver itself uses for its
own data-folder setting.)

**Negative-dataset folder:** the NOT OK training images live in a separate
folder next to `received_data/` (receiver.py's `negative_dataset/`), so it
has its own setting — `VIEWER_NEGATIVE_DATASET_DIR`. On the same PC as
receiver.py this defaults correctly with nothing to set. Running elsewhere,
point it at a synced copy the same way as `VIEWER_DATA_DIR` above (there's
no `--set-negative-dataset-dir` flag yet — set the environment variable
before starting the viewer).

- **Running on the same PC as receiver.py** (simplest): point it straight
  at the receiver's own data folder — same path, no copying.
- **Running on a different machine**: point it at a synced/shared copy
  (e.g. a mapped network drive, a scheduled `robocopy`/rsync job, or a
  network share the receiver's `received_data/` is redirected to via its
  own Settings). Setting this up is an infra/network task, not something
  this app does for you.

## Security — read before exposing this beyond your own machine

- **Every page and API route requires login** (the shared password above).
  Failed attempts are rate-limited (5 tries, then a 60s lockout per IP).
- **This runs on plain HTTP by default**, same as receiver.py — but unlike
  receiver.py (which only ever talks to `127.0.0.1`), this app is *meant*
  to be reached from other networks. Sending a password over plain HTTP on
  an untrusted path is a real risk. Before exposing this beyond a small
  trusted LAN, do one of:
  - Put it behind a reverse proxy that terminates HTTPS (ask your network
    team — this is also usually the same piece of infrastructure that
    would make it reachable off-network at all, e.g. from a laptop on
    home WiFi).
  - Or set `VIEWER_TLS_CERT` / `VIEWER_TLS_KEY` to a cert/key pair to have
    this process serve HTTPS directly.
- **It listens on `0.0.0.0`** (all network interfaces), not just
  `127.0.0.1` — that's intentional, since the whole point is to be
  reachable by other machines. Whether anyone outside your immediate LAN
  can actually reach it depends on firewall rules and network routing you
  don't control from this app — see the "how do people reach the server at
  all" discussion with your network/security team before deploying.
- The shared-password model is simple but coarse — everyone who has it can
  see everything, and you can't tell who downloaded what. If you need
  per-person accounts or an audit trail later, that's a bigger change;
  happy to build it if/when you need it.

## Configuration reference

| Setting | Env var | Default |
|---|---|---|
| Data folder to read | `VIEWER_DATA_DIR` | `./received_data` next to the script |
| Port | `VIEWER_PORT` | `8766` (different from receiver's `8765`, so both can run on the same PC) |
| Initial password | `VIEWER_PASSWORD` | auto-generated on first run if unset |
| TLS cert/key (optional) | `VIEWER_TLS_CERT` / `VIEWER_TLS_KEY` | none (plain HTTP) |

`viewer_config.json` (created next to the script) persists the password
hash and the session-signing secret across restarts — keep it private, same
as you would `paired_devices.json` for the receiver.

## Building a single .exe (Windows)

Same approach as `pc_receiver/`:

```powershell
pip install -r requirements.txt pyinstaller
pyinstaller --onefile --console --name DigitalEyeViewer --icon icon.ico viewer.py
```

The `--icon icon.ico` gives the exe an orange "V" file/taskbar icon (matching
the Viewer plate color in the app itself) instead of the default Python
icon. `icon.ico` is already in this folder — just run PyInstaller from
inside `pc_receiver_viewer/` as shown so it finds it, or pass a full path
otherwise.

The output is `dist\DigitalEyeViewer.exe` — no Python install required on
the target machine.

## Keeping it running (auto-restart on crash, auto-start after reboot)

Since this is the process other people's browsers actually connect to,
a crash or an accidental window close (or a server reboot) means everyone
loses access until someone notices and restarts it by hand.
`viewer_run_forever.bat` and `viewer_install_autostart.ps1` in this folder
fix that the same way as the receiver's. They're named with a `viewer_`
prefix specifically so they don't collide with the receiver's
identically-purposed files if both apps' files end up copied into the same
folder.

1. Copy `viewer_run_forever.bat` next to `DigitalEyeViewer.exe` (i.e. into
   `dist\`).
2. Run it once by hand to confirm it starts the viewer normally -- it opens
   a window that launches `DigitalEyeViewer.exe` and automatically
   relaunches it if it ever exits, for any reason.
3. To have it also start automatically the next time this Windows account
   logs in (so a reboot doesn't need someone to remember to open it), copy
   `viewer_install_autostart.ps1` next to `viewer_run_forever.bat` and run:
   ```powershell
   powershell -ExecutionPolicy Bypass -File viewer_install_autostart.ps1
   ```
   This registers a Scheduled Task that launches `viewer_run_forever.bat`
   at logon. Run `viewer_uninstall_autostart.ps1` the same way to remove
   it.

The watchdog window it opens **is** what's keeping the viewer alive --
minimize it, don't close it. Its restart log is written to
`viewer_watchdog.log` next to the exe.

## Daily report mail from another PC (`fetch_and_mail.py`)

Use this when the server running the viewer cannot send mail itself. It runs on
**any PC that can open the viewer's web address and can send mail**. Keep
`fetch_and_mail.py` and `send_report_mail.py` in the same folder.

For one day, the mail shows a table per app -- the same numbers as the pie cards
on the app page. Each group is one line of totals (All Results: Total / OK / NOT OK,
All VINs: Total / PASS / FAIL) with Shift A / B / C side by side on the next lines.

The attached Excel (`DigitalEye_Daily_<day>.xlsx`) starts with a **Summary** tab: one table,
two rows per app (Results, VINs), columns All / Shift A / Shift B / Shift C, each with
Total / OK / NOT OK / % (OK share). NOT OK columns have a light red background, and a dark line separates the groups. Apps hidden by the
admin are left out everywhere, and two pie charts per app sit below the table.
After it comes **one tab per app**: the same tables on top,
and below them the VINs that **failed** that day with **every task of each of those VINs**
(OK and NOT OK, NOT OK highlighted), in the same columns as the viewer's data table.

```bash
pip install openpyxl
python fetch_and_mail.py --setup-viewer         # step 1: viewer address + password only (no mail needed)
python fetch_and_mail.py 2026-11-24 --dry-run   # step 1: show the table + save the Excel, send nothing
python fetch_and_mail.py --setup     # step 2: viewer address + password, then mail settings
python fetch_and_mail.py             # YESTERDAY -> mail (use this for the 8 AM run)
python fetch_and_mail.py --today     # today so far -> mail
```

"Day" is the shift day: the part of the night shift after midnight counts with the day before, so
yesterday is complete by 07:00. To run it daily: Windows Task Scheduler -> new
task -> daily 08:00 -> action `python`, arguments `fetch_and_mail.py`, "Start in" =
the folder holding the scripts. Settings (including the passwords) are in
`mail_settings.json` next to the scripts -- it is git-ignored; keep it private.
The viewer serves this through `/api/daily-summary?day=YYYY-MM-DD` and
`/download/daily-excel?day=YYYY-MM-DD`. If the viewer's own PC can send mail,
`python viewer.py --set-mail` makes the viewer send the same mail itself at 08:00.

**No SMTP login (Outlook on the PC):** if the company blocks SMTP login, send through the Outlook app
installed and signed in on the PC that runs `fetch_and_mail.py`:

```bash
pip install pywin32
python fetch_and_mail.py --setup-outlook              # recipients only
python fetch_and_mail.py 2026-11-30 --outlook-show    # opens the finished mail in Outlook, sends nothing
python fetch_and_mail.py 2026-11-30                   # sends it through Outlook
```
For the 08:00 task in Task Scheduler choose "Run only when user is logged on" (Outlook needs the user's session).


## Mailer as an exe (`build_mailer_exe.bat`)
Builds `dist\mailer\fetch_and_mail.exe` (Python and pywin32 inside) so any PC that can reach the viewer can send the daily mail without Python.
1. On a PC with Python (your flutter-ai environment) run `build_mailer_exe.bat`.
2. Copy `fetch_and_mail.exe` to the PC that will send, in its own folder.
3. In that folder run `fetch_and_mail.exe --setup-viewer`, then `--setup-outlook`, then test with `fetch_and_mail.exe 2026-12-01 --outlook-show`.
4. Task Scheduler: Program = the exe, Start in = its folder, "Run only when user is logged on" (Outlook needs the user).
The viewer address and password are NOT inside the exe: they are saved in `mail_settings.json` next to it. Every run adds one line to `fetch_and_mail.log` there.
The mail signature logo is fetched from the viewer (`/api/mail-logo`) and sent inside the mail, not as a link.
