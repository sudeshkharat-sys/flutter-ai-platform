# Digital Eye Daily Mail - User Guide

`fetch_and_mail.exe` mails the daily inspection report (tables in the mail + Excel attached).
You set it up once. After that it runs by itself every morning.

Python is NOT needed on the PC. It is inside the exe.

---

## 1. What you need on the PC that sends the mail

- **Outlook** installed and signed in (the mail goes out from this account).
- **Network access to the viewer** - you must be able to open the viewer address,
  for example `http://10.3.48.175:8766`, in a browser on this PC.
- **fetch_and_mail.exe** copied into its own folder, for example `C:\DigitalEyeMail\`.
  Do not use a temporary folder. The exe creates these files next to itself:
  - `mail_settings.json` - viewer address, password, recipients
  - `fetch_and_mail.log` - one line for every run

---

## 2. One-time setup (use the menu)

**Double-click `fetch_and_mail.exe`.** A menu opens:

    1. Viewer setup   (address + password)
    2. Outlook setup  (recipients)
    3. Test mail      (opens in Outlook, sends nothing)
    4. Send report now
    5. Exit

The top of the menu shows the saved viewer address and recipients. Setup options show the
saved value in brackets - press **Enter to keep it**. Everything is saved in `mail_settings.json`
by the exe itself, so nobody edits that file by hand.

1. Press **1** - type the viewer address (e.g. `http://10.3.48.175:8766`) and the password
   (not shown while typing).
2. Press **2** - type the recipient emails separated by commas.
3. Press **3** - test mail. Outlook opens the finished mail (table, logo, Excel). Check it and
   close the window. **Nothing is sent.**
4. Press **4** - one real send. Ask a recipient to confirm.

### Choosing the day (options 3 and 4)

    Which day?
      1. Yesterday     (2026-12-02)   <- just press Enter
      2. Today so far  (2026-12-03)
      3. Type a date

- **Enter** = yesterday (most common).
- **3** accepts `02-12-2026`, `2026-12-02`, or only `2` (the 2nd of this month).
  Wrong or future dates are refused.
- Before a real send (option 4) it shows the day and recipients and asks **Send? (y/n)**.

---

## 3. Run it every morning (Task Scheduler)

1. Open **Task Scheduler** -> **Create Task**.
2. **Trigger:** Daily, 08:00 (yesterday's report is complete by about 07:00).
3. **Action:** Start a program
   - Program: `C:\DigitalEyeMail\fetch_and_mail.exe`
   - **Add arguments:** `--run`   (no menu, mails yesterday, never waits for a key)
   - **Start in:** `C:\DigitalEyeMail\` (important - the settings file is looked up here)
4. **General tab:** choose **Run only when user is logged on**
   (Outlook needs the user's session).

The date is automatic: the exe uses the PC's clock and always mails **yesterday**.

### Option B - the user checks the mail and clicks Send

Same Task Scheduler setup, but use **Add arguments:** `review` (`--review` also works).
At 08:00 Outlook opens a finished mail for yesterday (table, logo, Excel attached).
**Nothing is sent by itself.** The user checks it and clicks **Send**.
If they do not click Send, nothing goes out. The log line says "opened in Outlook for review".

---

## 4. Daily routine

Nothing to do. At 08:00 the recipients get
"Digital Eye Inspection Report - <date>" with the Excel attached.

The PC must be ON and the user LOGGED IN at 08:00.

To check a run, open `fetch_and_mail.log`:

    2026-12-03 08:00:12  OK  report for 2026-12-02 sent through Outlook to a@x.com, b@x.com
    2026-12-04 08:00:09  FAILED  report for 2026-12-03: <reason>

---

## 5. Useful commands

| Need | Command |
|---|---|
| Open the menu | double-click the exe (or `fetch_and_mail.exe --menu`) |
| Mail yesterday, no menu (what the scheduler runs) | `fetch_and_mail.exe --run` |
| Mail today so far | `fetch_and_mail.exe --today` |
| Resend a missed day | `fetch_and_mail.exe 2026-12-02` |
| Preview only, send nothing | `fetch_and_mail.exe 2026-12-02 --outlook-show` |
| Change recipients | menu option 2 (or `--setup-outlook`) |
| Viewer address or password changed | menu option 1 (or `--setup-viewer`) |
| Save the Excel and a .eml preview, send nothing | `fetch_and_mail.exe 2026-12-02 --dry-run` |

---

## 6. If something goes wrong

| Problem | Cause and fix |
|---|---|
| "Viewer login failed" | Wrong password, or the viewer is locked for a minute. Use menu option 1 again. |
| Cannot reach the viewer | Viewer PC is off, or address/network is wrong. Open the address in a browser on this PC. |
| No mail at 08:00 and no log line | User not logged in, PC off, or the task's "Start in" folder is wrong. |
| "Not set up yet" | Menu option 1 was skipped. Do the viewer setup first. |
| Antivirus blocks the exe | PyInstaller exes are sometimes flagged. Ask IT to allow it. |
| Missed a day | Run `fetch_and_mail.exe <date>` by hand. |

---

## 7. Good to know

- The viewer password is saved in plain text in `mail_settings.json`.
  Keep the folder on a PC that only trusted people use.
- Because the mail goes through Outlook, a PC that is off or logged out at 08:00 sends nothing.
