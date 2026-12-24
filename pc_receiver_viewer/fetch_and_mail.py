"""
fetch_and_mail.py -- "program 3": runs on ANY PC that can open the viewer's
web address AND can send mail. It logs in to the viewer, gets one day's
numbers + the NOT OK Excel, and mails them (uses send_report_mail.py's
settings and sender, keep both files together).

The mail has, for every app: All Results (OK / NOT OK) with Shift A/B/C on the
next lines, All VINs (PASS / FAIL) with Shift A/B/C -- and the attached Excel has
one tab per app: those tables, and below them the NOT OK results of that day.

Usage:
    fetch_and_mail.exe                 (double-click: opens a menu - setup, test mail, send; asks the day)
    fetch_and_mail.exe --run           (no menu: mails YESTERDAY; this is what Task Scheduler runs)
    fetch_and_mail.exe review          (same as --review; the dashes are not needed)
    fetch_and_mail.exe --review        (no menu: opens YESTERDAY's mail in Outlook, user checks it and clicks Send)
    python fetch_and_mail.py --setup-viewer   (step 1: only the viewer address + password, NO mail needed)
    python fetch_and_mail.py 2026-11-24 --dry-run   (step 1: shows the table, saves the Excel, sends nothing)
    python fetch_and_mail.py --setup     (step 2: viewer address + password, then mail settings)
    python fetch_and_mail.py             (YESTERDAY -> mail; best for the 8 AM run)
    python fetch_and_mail.py --today     (today so far -> mail)
    python fetch_and_mail.py --setup-outlook   (send through the Outlook on this PC: no SMTP login; asks recipients only)
    python fetch_and_mail.py 2026-11-30 --outlook-show   (opens the finished mail in Outlook, sends nothing)
    python fetch_and_mail.py 2026-11-24  (any date, e.g. for testing)
    add --dry-run to any of them: shows the mail, saves the Excel and a .eml mail preview, sends nothing

Run it every morning with Windows Task Scheduler (see README).
"""

import getpass
import http.cookiejar
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from email.message import EmailMessage

import send_report_mail as mailer

XLSX_TYPE = ("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def ask_setup(with_mail=True):
    old = mailer.load_settings()
    url = mailer.ask("Viewer address (e.g. http://10.3.48.175:8766)", old.get("viewerUrl", ""))
    # typed without showing it on screen; Enter keeps the saved one
    keep = " (Enter = keep the saved one)" if old.get("viewerPassword") else ""
    password = getpass.getpass(f"Viewer login password{keep}: ") or old.get("viewerPassword", "")
    settings = dict(old)
    settings.update({"viewerUrl": url.rstrip("/"), "viewerPassword": password})
    mailer.SETTINGS_FILE.write_text(json.dumps(settings, indent=2))
    if not with_mail:
        print(f"Viewer settings saved to {mailer.SETTINGS_FILE}")
        print("Next:  python fetch_and_mail.py <date> --dry-run   (shows the table and saves the Excel)")
        return
    print("Viewer settings saved. Now the mail settings:\n")
    mailer.setup()


def login(settings):
    """Returns an opener that carries the viewer's login cookie."""
    base = settings["viewerUrl"]
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    data = urllib.parse.urlencode({"password": settings["viewerPassword"]}).encode()
    print(f"Logging in to the viewer at {base} ...")
    try:
        reply = opener.open(base + "/login", data=data, timeout=20)
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError(f"Cannot reach the viewer at {base} ({e}). "
                           "Check that the viewer PC is on, and open this address in a browser on this PC.")
    if "/login" in reply.geturl():          # the viewer sent us back to the login page
        raise RuntimeError("Viewer login failed (wrong password, or locked out for a minute).")
    return opener


def save_excel(folder, day, excel):
    """Saves the Excel. If the usual file is open in Excel (Windows then refuses
    to overwrite it), saves a second copy with the time in its name."""
    path = folder / f"DigitalEye_Daily_{day}.xlsx"
    try:
        path.write_bytes(excel)
    except PermissionError:
        path = folder / f"DigitalEye_Daily_{day}_{datetime.now():%H%M%S}.xlsx"
        path.write_bytes(excel)
        print("(The usual file is open in Excel, so this copy has the time in its name. "
              "Close Excel to reuse the normal name.)")
    return path


def build_day_message(settings, day):
    base = settings["viewerUrl"]
    opener = login(settings)
    query = "?day=" + day

    print(f"Getting the numbers for {day} ...")
    summary = json.loads(opener.open(base + "/api/daily-summary" + query, timeout=600).read())
    # Show what the viewer found, so an empty day is easy to see (and goes into the run log).
    apps = summary.get("apps", [])
    total = sum(a["results"]["total"] for a in apps)
    print(f"The viewer found {total} results in {len(apps)} app(s) for {day}.")
    if total == 0:
        print("WARNING: all zero for this day. Check: (1) is this the right day? The mail is for YESTERDAY "
              "unless you give a date or --today; (2) has the viewer PC received the data for that day "
              "(open the viewer and look at that date)? (3) is this the same viewer address as your normal one? "
              "(night shift after midnight counts with the day before).")
        log_line(f"WARN all zero for {day} ({len(apps)} apps) from {base}")
    print(f"Getting the Excel ({summary['notokRows']} NOT OK rows) ...")
    excel = opener.open(base + "/download/daily-excel" + query, timeout=600).read()

    # the logo for the signature (sent inside the mail, not as a link)
    logo = b""
    try:
        logo = opener.open(base + "/api/mail-logo", timeout=60).read()
    except Exception as e:
        print(f"(Logo not available, the mail goes without it: {e})")
    if not logo:
        summary["html"] = summary["html"].replace('<img src="cid:digitaleyelogo" width="170" alt="Mahindra Digital Eye">', "")

    msg = EmailMessage()
    msg["Subject"] = f"Digital Eye Inspection Report - {day}"
    msg["From"] = settings.get("sender", "")
    msg["To"] = ", ".join(settings.get("recipients", []))
    msg.set_content(summary["plain"])
    msg.add_alternative(summary["html"], subtype="html")
    if logo:
        msg.get_body(preferencelist=("html",)).add_related(logo, "image", "png", cid="<digitaleyelogo>")
    msg.add_attachment(excel, maintype=XLSX_TYPE[0], subtype=XLSX_TYPE[1],
                       filename=f"DigitalEye_Daily_{day}.xlsx")
    return msg, excel, logo


def send_via_outlook(msg, excel, logo, day, settings, show_only=False):
    """Sends (or just opens, with show_only) the mail through the Outlook app installed on this PC.
    No SMTP login is needed: Outlook uses the account it is already signed in with."""
    try:
        import win32com.client
    except ImportError:
        raise RuntimeError("Sending through Outlook needs pywin32. Run:  pip install pywin32")
    recipients = settings.get("recipients") or []
    if not recipients:
        raise ValueError("No recipients saved. Run:  python fetch_and_mail.py --setup-outlook")
    import tempfile
    html = msg.get_body(preferencelist=("html",)).get_content()
    xlsx_path = save_excel(mailer.Path(tempfile.gettempdir()), day, excel)
    outlook = win32com.client.Dispatch("Outlook.Application")
    mail = outlook.CreateItem(0)                      # 0 = a new mail
    mail.To = "; ".join(recipients)
    mail.Subject = msg["Subject"]
    mail.HTMLBody = html
    if logo:
        # the logo goes in as a hidden attachment that the <img src="cid:..."> in the body points to
        logo_path = mailer.Path(tempfile.gettempdir()) / "digitaleyelogo.png"
        logo_path.write_bytes(logo)
        attachment = mail.Attachments.Add(str(logo_path))
        attachment.PropertyAccessor.SetProperty("http://schemas.microsoft.com/mapi/proptag/0x3712001F", "digitaleyelogo")
        attachment.PropertyAccessor.SetProperty("http://schemas.microsoft.com/mapi/proptag/0x7FFE000B", True)
    mail.Attachments.Add(str(xlsx_path))
    if show_only:
        mail.Display()                                # opens the mail window, nothing is sent
    else:
        mail.Send()
    return recipients


def log_line(text):
    """One line per run in fetch_and_mail.log next to the program, so a scheduled run can be checked later."""
    try:
        with open(mailer.APP_DIR / "fetch_and_mail.log", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {text}\n")
    except Exception:
        pass


def parse_date(text):
    """Turns what the user typed into 'YYYY-MM-DD'. Returns None if it is not a date."""
    text = text.strip()
    if text.isdigit() and len(text) <= 2:            # just a day number: this month
        today = datetime.now()
        try:
            return datetime(today.year, today.month, int(text)).strftime("%Y-%m-%d")
        except ValueError:
            return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def pick_day():
    """Asks which day. Enter = yesterday. Returns 'YYYY-MM-DD'."""
    today = datetime.now()
    yesterday = today - timedelta(days=1)
    print("\nWhich day?")
    print(f"  1. Yesterday     ({yesterday:%Y-%m-%d})   <- just press Enter")
    print(f"  2. Today so far  ({today:%Y-%m-%d})")
    print("  3. Type a date")
    while True:
        choice = input("Choice [1]: ").strip() or "1"
        if choice == "1":
            return yesterday.strftime("%Y-%m-%d")
        if choice == "2":
            return today.strftime("%Y-%m-%d")
        if choice == "3":
            day = parse_date(input("Date (like 02-12-2026 or 2026-12-02, or only 2 for the 2nd of this month): "))
            if day is None:
                print("Not a valid date, try again.")
            elif day > today.strftime("%Y-%m-%d"):
                print("That date is in the future, try again.")
            else:
                return day
        else:
            print("Please type 1, 2 or 3.")


def setup_outlook():
    old = mailer.load_settings()
    if not old.get("viewerUrl"):
        print("Not set up yet. Do the viewer setup first.")
        return False
    rec = mailer.ask("Recipients (separate with commas)", ", ".join(old.get("recipients", [])))
    old["recipients"] = [r.strip() for r in rec.replace(";", ",").split(",") if r.strip()]
    old["sendVia"] = "outlook"
    mailer.SETTINGS_FILE.write_text(json.dumps(old, indent=2))
    print("Saved. The mail will be sent through Outlook on this PC.")
    return True


def run_report(day, dry=False, show=False, force_outlook=False):
    """Builds the report for one day and sends it (or only shows it). Returns True if all went well."""
    settings = mailer.load_settings()
    if not settings.get("viewerUrl"):
        print("Not set up yet. Run the viewer setup first (menu option 1).")
        return False
    use_outlook = force_outlook or show or settings.get("sendVia") == "outlook"
    if not dry and not use_outlook and not settings.get("host"):
        print("Mail is not set up yet. Run:  fetch_and_mail.exe --setup")
        return False

    try:
        msg, excel, logo = build_day_message(settings, day)
        if dry:
            folder = mailer.Path(settings.get("reportFolder") or mailer.DOWNLOADS)
            folder.mkdir(parents=True, exist_ok=True)
            path = save_excel(folder, day, excel)
            print("--- DRY RUN: nothing was sent ---\n")
            print(msg.get_body(preferencelist=("plain",)).get_content())
            print(f"Excel saved: {path}")
            # The whole mail as a file: double-click it to open it in Outlook / Mail and see
            # exactly what the receiver sees (table in the body + Excel attached). Nothing is sent.
            if not msg["From"]:
                msg["From"] = "reports@example.com"
            if not msg["To"]:
                msg["To"] = "you@example.com"
            eml_path = folder / f"DigitalEye_Daily_{day}.eml"
            eml_path.write_bytes(bytes(msg))
            print(f"Mail preview saved: {eml_path}  (double-click to open it in Outlook)")
            return True
        if use_outlook:
            sent_to = send_via_outlook(msg, excel, logo, day, settings, show_only=show)
            if show:
                print("The mail is open in Outlook. Nothing was sent. Check it and click Send.")
                log_line(f"OK  mail for {day} opened in Outlook for review (not sent yet)")
            else:
                print(f"Sent through Outlook to: {', '.join(sent_to)}")
                log_line(f"OK  report for {day} sent through Outlook to {', '.join(sent_to)}")
            return True
        mailer.send(settings, msg)
    except Exception as e:
        print(f"FAILED: {e}")
        log_line(f"FAILED  report for {day}: {e}")
        return False
    print(f"Sent to: {msg['To']}")
    log_line(f"OK  report for {day} sent to {msg['To']}")
    return True


def menu():
    """The menu that opens when the exe is double-clicked."""
    while True:
        settings = mailer.load_settings()
        print("\n==============================")
        print("  Digital Eye - Daily Mail")
        print("==============================")
        print("Viewer    :", settings.get("viewerUrl") or "(not set)")
        print("Recipients:", ", ".join(settings.get("recipients", [])) or "(not set)")
        print("\n  1. Viewer setup   (address + password)")
        print("  2. Outlook setup  (recipients)")
        print("  3. Test mail      (opens in Outlook, sends nothing)")
        print("  4. Send report now")
        print("  5. Exit")
        choice = input("Choice: ").strip()
        if choice == "1":
            ask_setup(with_mail=False)
        elif choice == "2":
            setup_outlook()
        elif choice == "3":
            run_report(pick_day(), show=True)
        elif choice == "4":
            day = pick_day()
            to = ", ".join(settings.get("recipients", [])) or "(no recipients saved)"
            print(f"\nAbout to SEND the report for {day}\nTo: {to}")
            if input("Send? (y/n): ").strip().lower() in ("y", "yes"):
                run_report(day)
            else:
                print("Cancelled, nothing sent.")
        elif choice == "5":
            return
        else:
            print("Please type 1, 2, 3, 4 or 5.")


def main():
    args_all = sys.argv[1:]
    # double-click (no arguments, a real console window) -> menu.
    # Task Scheduler runs with --run (or without a console), so it never waits for a key.
    if "--menu" in args_all or (not args_all and sys.stdin is not None and sys.stdin.isatty()):
        menu()
        return
    if "--setup-outlook" in args_all:
        if setup_outlook():
            print("Look first:  fetch_and_mail.exe 2026-11-30 --outlook-show   (opens the mail, sends nothing)")
            print("Send:        fetch_and_mail.exe 2026-11-30")
        return
    if "--setup-viewer" in args_all:
        ask_setup(with_mail=False)
        return
    if "--setup" in args_all:
        ask_setup()
        return

    # review (or --review): open the mail in Outlook so the user can check it and click Send
    review = "--review" in args_all or "review" in [a.lower() for a in args_all]
    args = [a for a in args_all if not a.startswith("--") and a.lower() != "review"]
    if "--today" in args_all:
        day = datetime.now().strftime("%Y-%m-%d")
    elif args:
        day = args[0]
    else:
        day = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

    ok = run_report(day, dry="--dry-run" in args_all, show=review or "--outlook-show" in args_all,
                    force_outlook="--outlook" in args_all)
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
