"""
fetch_and_mail.py -- "program 3": runs on ANY PC that can open the viewer's
web address AND can send mail. It logs in to the viewer, gets one day's
numbers + the NOT OK Excel, and mails them (uses send_report_mail.py's
settings and sender, keep both files together).

The mail has, for every app: All Results (OK / NOT OK) with Shift A/B/C on the
next lines, All VINs (PASS / FAIL) with Shift A/B/C -- and the attached Excel has
one tab per app: those tables, and below them the NOT OK results of that day.

Usage:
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
    reply = opener.open(base + "/login", data=data, timeout=60)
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


def main():
    if "--setup-outlook" in sys.argv:
        old = mailer.load_settings()
        if not old.get("viewerUrl"):
            print("Not set up yet. Run first:  python fetch_and_mail.py --setup-viewer")
            sys.exit(1)
        rec = mailer.ask("Recipients (separate with commas)", ", ".join(old.get("recipients", [])))
        old["recipients"] = [r.strip() for r in rec.replace(";", ",").split(",") if r.strip()]
        old["sendVia"] = "outlook"
        mailer.SETTINGS_FILE.write_text(json.dumps(old, indent=2))
        print("Saved. The mail will be sent through Outlook on this PC.")
        print("Look first:  python fetch_and_mail.py 2026-11-30 --outlook-show   (opens the mail, sends nothing)")
        print("Send:        python fetch_and_mail.py 2026-11-30")
        return
    if "--setup-viewer" in sys.argv:
        ask_setup(with_mail=False)
        return
    if "--setup" in sys.argv:
        ask_setup()
        return

    dry = "--dry-run" in sys.argv
    settings = mailer.load_settings()
    if not settings.get("viewerUrl"):
        print("Not set up yet. Run:  python fetch_and_mail.py --setup-viewer")
        sys.exit(1)
    use_outlook = "--outlook" in sys.argv or "--outlook-show" in sys.argv or settings.get("sendVia") == "outlook"
    if not dry and not use_outlook and not settings.get("host"):
        print("Mail is not set up yet. Run:  python fetch_and_mail.py --setup")
        sys.exit(1)

    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--today" in sys.argv:
        day = datetime.now().strftime("%Y-%m-%d")
    elif args:
        day = args[0]
    else:
        day = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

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
            return
        if use_outlook:
            sent_to = send_via_outlook(msg, excel, logo, day, settings, show_only="--outlook-show" in sys.argv)
            if "--outlook-show" in sys.argv:
                print("The mail is open in Outlook. Nothing was sent. Close the window to finish.")
            else:
                print(f"Sent through Outlook to: {', '.join(sent_to)}")
                log_line(f"OK  report for {day} sent through Outlook to {', '.join(sent_to)}")
            return
        mailer.send(settings, msg)
    except Exception as e:
        print(f"FAILED: {e}")
        log_line(f"FAILED  report for {day}: {e}")
        sys.exit(1)
    print(f"Sent to: {msg['To']}")
    log_line(f"OK  report for {day} sent to {msg['To']}")


if __name__ == "__main__":
    main()
