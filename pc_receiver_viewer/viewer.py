"""
PC Receiver Viewer -- "Mahindra Digital Eye Vault (Read-Only Viewer)"

A separate, standalone companion to receiver.py. It does NOT run the
pairing/upload pipeline and never writes to the inspection data at all --
it only opens (read-only) the same `received_data/` folder + per-app
data.xlsx files that receiver.py already produces, and serves them to
other users as a password-protected web page with an Excel download.

Why a separate app instead of adding routes to receiver.py:
  - receiver.py's dashboard is deliberately restricted to 127.0.0.1 only
    (see its module docstring) -- it was never designed to be reachable
    from the network. This app is the opposite: it's MEANT to be reached
    by other machines, so it needs its own auth (a password) and its own
    exposure story, kept completely separate from the phone-pairing
    security model.
  - Keeping this as its own process means a bug, restart, or crash here
    can never affect the live phone -> PC sync pipeline receiver.py runs.
  - It can run on the same PC as receiver.py (different port) or point at
    a synced copy of the data elsewhere -- see README.md.

Security model (read this before deploying):
  - Every page and API route requires a valid login (single shared
    password by default; see README.md for how to set/rotate it).
  - This process is plain HTTP by default, same as receiver.py. Unlike
    receiver.py (LAN-only, low practical exposure), THIS app is meant to
    be reached from other networks/WiFi -- sending a password over plain
    HTTP on an untrusted path is a real risk. Put this behind HTTPS
    (a reverse proxy, or the built-in optional TLS -- see README.md)
    before exposing it beyond a trusted LAN.
  - Every route here is read-only: no upload, no delete, no settings,
    no device pairing. Files are only ever opened for reading.
"""

import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shutil
import zipfile
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import mimetypes

import uvicorn
from fastapi import Cookie, Depends, FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from starlette.concurrency import run_in_threadpool

from assets import FAVICON_PNG_BASE64, LOGO_PNG_BASE64


def _pause_briefly(seconds: int = 15):
    """Waits for a keypress or `seconds`, whichever comes first, before
    returning -- so someone who double-clicked the exe directly still has
    time to read whatever was just printed, but the process still exits
    on its own if nothing responds. A plain blocking input() would
    otherwise leave the watchdog's auto-restart loop (viewer_run_forever.bat)
    stuck waiting forever for a keypress no unattended process can ever
    provide -- the exe would look "stuck"/"not restarting", when it's
    actually just paused on this exact prompt."""
    print(f"(Closing automatically in {seconds}s -- press Enter to close sooner.)")
    try:
        import msvcrt
        end = time.time() + seconds
        while time.time() < end:
            if msvcrt.kbhit():
                msvcrt.getch()
                return
            time.sleep(0.1)
    except ImportError:
        # Not Windows (e.g. running from source during development) --
        # msvcrt doesn't exist, just wait out the same duration.
        time.sleep(seconds)
    except Exception:
        pass


def _pause_on_crash(exc_type, exc, tb):
    """Installed as sys.excepthook below. Double-clicking the packaged .exe
    opens a console window that Windows closes the instant this process
    exits -- whether that's a clean exit or an unhandled exception. Without
    this, any startup failure (unwritable folder, bad config, an unexpected
    error anywhere in this module, even before main() runs) flashes a
    traceback for a fraction of a second and vanishes, which looks exactly
    like the app "crashing" for no visible reason. Printing the traceback
    and pausing briefly keeps the window open long enough to actually read
    what happened, without blocking forever if this exe is running
    unattended under the auto-restart watchdog."""
    import traceback
    print("\n[fatal] Digital Eye Vault Viewer stopped unexpectedly:\n")
    traceback.print_exception(exc_type, exc, tb)
    _pause_briefly()


sys.excepthook = _pause_on_crash

# ── Paths (works both as a plain script and a PyInstaller --onefile exe) ───

APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
CONFIG_FILE = APP_DIR / "viewer_config.json"


def _load_config() -> dict:
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text())
        except Exception:
            return {}
    return {}


def _save_config(cfg: dict):
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2))


def _ensure_app_dir_writable():
    """Proves APP_DIR (where viewer_config.json / FIRST_RUN_PASSWORD.txt
    live) is actually writable before anything tries to write to it --
    without this, dropping the exe in Program Files or a read-only network
    location made the very first config write throw an unguarded
    PermissionError/OSError at import time, before the app ever got a
    chance to explain what was wrong."""
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        probe = APP_DIR / ".pcviewer_write_test"
        probe.write_text("ok")
        probe.unlink()
    except OSError as e:
        # Plain sys.exit(message) would flash and vanish on a double-clicked
        # .exe (Windows closes the console the instant the process exits),
        # so print + pause directly instead of relying on sys.excepthook,
        # which SystemExit deliberately bypasses.
        print(
            f"Could not write to {APP_DIR} ({e})\n"
            f"This app needs to run from a folder this Windows account can write "
            f"to (e.g. Desktop, Documents, or a plain local folder) -- not "
            f"Program Files or a read-only network location."
        )
        _pause_briefly()
        sys.exit(1)


_ensure_app_dir_writable()
_config = _load_config()

# ── Where the (read-only) inspection data lives ─────────────────────────────
# This must point at the SAME folder receiver.py writes to -- either the
# literal same path (if this runs on the same PC as receiver.py), or a
# synced/shared copy of it if this runs elsewhere. See README.md.
DATA_DIR = Path(
    _config.get("dataDir")
    or os.environ.get("VIEWER_DATA_DIR")
    or (APP_DIR / "received_data")
)
if not DATA_DIR.exists():
    print(f"[warn] Data folder {DATA_DIR} does not exist yet -- the viewer will "
          f"show no data until it does. Set VIEWER_DATA_DIR to point at the "
          f"receiver's data folder.")

# Same idea as DATA_DIR above, but for receiver.py's negative_dataset/ store
# (NOT OK training images) -- a separate folder next to received_data/, not
# inside it, so it needs its own path. Download-only here (no delete: that
# stays receiver.py/localhost-only, see README). Defaults to the sibling of
# received_data/ when DATA_DIR wasn't overridden, matching receiver.py's own
# APP_DIR/negative_dataset default; set VIEWER_NEGATIVE_DATASET_DIR explicitly
# if this viewer's data folder was repointed at a synced copy elsewhere.
NEGATIVE_DATASET_DIR = Path(
    _config.get("negativeDatasetDir")
    or os.environ.get("VIEWER_NEGATIVE_DATASET_DIR")
    or (APP_DIR / "negative_dataset")
)

PORT = int(os.environ.get("VIEWER_PORT", "8766"))
TLS_CERT = os.environ.get("VIEWER_TLS_CERT")
TLS_KEY = os.environ.get("VIEWER_TLS_KEY")

SESSION_TTL_SECONDS = 12 * 3600  # a logged-in session stays valid 12h
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 60
MAX_ROWS_RETURNED = 30000  # keeps very large datasets from freezing the browser

# ── One-time secrets: session-signing key, and the login password hash ─────
# Both are generated on first run and persisted in viewer_config.json so
# a restart doesn't invalidate existing sessions or reset the password.

if "sessionSecret" not in _config:
    _config["sessionSecret"] = secrets.token_hex(32)
    _save_config(_config)
SESSION_SECRET = _config["sessionSecret"].encode()


def _hash_password(password: str, salt: str) -> str:
    return hashlib.sha256((salt + password).encode()).hexdigest()


def _set_password(password: str):
    salt = secrets.token_hex(16)
    _config["passwordSalt"] = salt
    _config["passwordHash"] = _hash_password(password, salt)
    _save_config(_config)


if "passwordHash" not in _config:
    env_password = os.environ.get("VIEWER_PASSWORD")
    if env_password:
        _set_password(env_password)
        print("[info] Viewer password set from VIEWER_PASSWORD environment variable.")
    else:
        generated = secrets.token_urlsafe(9)
        _set_password(generated)
        note_path = APP_DIR / "FIRST_RUN_PASSWORD.txt"
        note_path.write_text(
            "This is the one-time generated login password for the Digital Eye "
            "Viewer.\nShare it with the people who need to view data, then "
            "delete this file -- it is not needed again.\n\n"
            f"Password: {generated}\n"
        )
        print("=" * 70)
        print(f"  Generated viewer login password: {generated}")
        print(f"  Also saved to: {note_path}")
        print("  Share it with viewers, then delete that file.")
        print("  To set your own password instead, run:")
        print("    python viewer.py --set-password")
        print("=" * 70)


def _verify_password(password: str) -> bool:
    salt = _config.get("passwordSalt", "")
    expected = _config.get("passwordHash", "")
    return hmac.compare_digest(_hash_password(password, salt), expected)


# ── Login rate limiting (mirrors receiver.py's approach) ───────────────────

_lock = threading.Lock()
_failed_attempts: dict[str, list[float]] = {}

# Incremental cache for flattened rows, keyed by device_dir path -- see
# receiver.py's identical cache for why: batch folders are immutable once
# written, so a batch already parsed never needs re-reading. Without this,
# every /api/data call re-read and re-JSON-parsed every manifest.json on
# disk, which got slow once a plant's data grew into the thousands of sends.
_rows_cache_lock = threading.Lock()
_rows_cache: dict[str, dict] = {}  # str(device_dir) -> {"batches": set[str], "rows": list[dict], "seen_keys": set}


def _is_locked_out(ip: str) -> bool:
    with _lock:
        attempts = [t for t in _failed_attempts.get(ip, []) if time.time() - t < LOCKOUT_SECONDS]
        _failed_attempts[ip] = attempts
        return len(attempts) >= MAX_FAILED_ATTEMPTS


def _record_failure(ip: str):
    with _lock:
        _failed_attempts.setdefault(ip, []).append(time.time())


def _clear_failures(ip: str):
    with _lock:
        _failed_attempts.pop(ip, None)


# ── Signed session cookie (no extra dependency -- same hand-rolled HMAC
#    style receiver.py already uses for its upload signatures) ─────────────

def _make_session_cookie() -> str:
    expires_at = str(int(time.time()) + SESSION_TTL_SECONDS)
    sig = hmac.new(SESSION_SECRET, expires_at.encode(), hashlib.sha256).hexdigest()
    return f"{expires_at}.{sig}"


def _session_valid(cookie_value: str | None) -> bool:
    if not cookie_value or "." not in cookie_value:
        return False
    expires_at, _, sig = cookie_value.partition(".")
    if not expires_at.isdigit():
        return False
    expected_sig = hmac.new(SESSION_SECRET, expires_at.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return False
    return int(expires_at) > time.time()


def _require_session(viewer_session: str | None = Cookie(default=None)):
    if not _session_valid(viewer_session):
        raise HTTPException(status_code=401, detail="Login required")


app = FastAPI()

# Unlike receiver.py (localhost-only, so no real network bottleneck), this
# app is fetched over actual WiFi -- /api/app-data's uncompressed JSON can
# run several MB on a data-heavy app, and that's genuinely bandwidth-bound
# on WiFi even though it's instant over loopback. JSON compresses extremely
# well (typically 80-90% smaller), so gzip-ing responses directly cuts the
# transfer time that's slow on a remote laptop but fine on the server itself.
app.add_middleware(GZipMiddleware, minimum_size=500)


# ── Data helpers (read-only; mirrors receiver.py's own flattening logic so
#    the Excel columns/shape match what people already see from receiver's
#    Vault tab) ───────────────────────────────────────────────────────────

EXCEL_COLUMNS = [
    ("VIN", "vin"),
    ("Model Code", "modelCode"),
    ("Model Name", "modelName"),
    ("Model Variant", "modelVariant"),
    ("Date", "date"),
    ("Time", "time"),
    ("Shift", "shift"),
    ("Shift Date", "shiftDate"),
    ("Task", "taskName"),
    ("Detected", "className"),
    ("Result", "result"),
    ("Device", "device"),
    ("App", "appName"),
    ("Batch", "batch"),
]


def _safe_name(name: str) -> str:
    cleaned = "".join(c for c in name if c.isalnum() or c in (" ", "-", "_")).strip()
    return cleaned.replace(" ", "_") or "unknown"


def _resolve_under_data_dir(rel_path: str) -> Path:
    target = (DATA_DIR / rel_path).resolve()
    try:
        target.relative_to(DATA_DIR.resolve())
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")
    if not target.exists():
        raise HTTPException(status_code=404, detail="Not found")
    return target


HEARTBEATS_FILE_NAME = "_heartbeats.json"


def _load_heartbeats() -> dict[tuple[str, str], int]:
    """(safe device-folder-name, safe app-folder-name) -> most recent
    lastHeartbeatMs seen for that exact pairing. Written by receiver.py's
    /heartbeat endpoint under DATA_DIR precisely so this separate,
    read-only process can see it without ever talking to receiver.py
    directly (see this module's docstring). A phone pings this every ~45s
    while its app is open and a PC is paired, independent of actual data
    uploads -- so "Online" here can reflect real recent reachability
    instead of only "did data arrive lately".

    Keyed by the (device, app) pair, not device name alone -- one phone
    can be paired to more than one app, and receiver.py only disambiguates
    duplicate typed device names *within the same app*, so two unrelated
    pairings can legitimately share a device name across different apps.
    Keying by device name alone would let one app's heartbeat mark a
    completely different app "Online" just because they happen to share
    a device folder."""
    path = DATA_DIR / HEARTBEATS_FILE_NAME
    out: dict[tuple[str, str], int] = {}
    if not path.exists():
        return out
    try:
        raw = json.loads(path.read_text())
    except Exception:
        return out
    for entry in raw.values():
        key = (_safe_name(entry.get("deviceName", "")), _safe_name(entry.get("appName", "")))
        ms = entry.get("lastHeartbeatMs", 0)
        if key[0] and ms > out.get(key, 0):
            out[key] = ms
    return out


HIDDEN_DEVICES_FILE_NAME = "_hidden_devices.json"


def _load_display_names() -> dict[str, str]:
    """{safe app name -> friendly name} an admin set in receiver.py's Admin
    Edit tab (see _app_display_names there). Display only: grouping and
    queries still use the real app name. Re-read each call (small file)."""
    path = DATA_DIR / "_app_display_names.json"
    try:
        raw = json.loads(path.read_text())
        return {k: v for k, v in raw.items() if isinstance(v, str) and v.strip()}
    except Exception:
        return {}


def _load_hidden() -> set[tuple[str, str]]:
    """Device/app pairs an admin has hidden from this viewer via
    receiver.py's Admin Edit tab -- written under DATA_DIR (same trick as
    heartbeats) so this read-only process can see it without ever talking
    to receiver.py directly. Re-read on every call (cheap, small file) so
    a hide/unhide takes effect immediately without restarting this
    process."""
    path = DATA_DIR / HIDDEN_DEVICES_FILE_NAME
    if not path.exists():
        return set()
    try:
        raw = json.loads(path.read_text())
    except Exception:
        return set()
    out = set()
    for key, hidden in raw.items():
        if not hidden or "|" not in key:
            continue
        device_safe, app_safe = key.split("|", 1)
        out.add((device_safe, app_safe))
    return out


def _is_hidden(hidden: set, device_safe: str, app_safe: str) -> bool:
    """Hidden on its own, or because the whole device is hidden ("*")."""
    return ((device_safe, app_safe) in hidden or (device_safe, "*") in hidden
            or ("*", app_safe) in hidden)


def _app_master_dir(app_name: str) -> Path:
    """Where an app's aggregated master workbook lives -- must match
    receiver.py's _app_master_dir exactly, since this viewer reads the
    same DATA_DIR receiver.py writes to (see this module's docstring).
    Kept under a folder prefix that can't collide with a real phone name."""
    return DATA_DIR / "_master" / _safe_name(app_name)


def _list_groups() -> list[dict]:
    """Every device/app folder pair under DATA_DIR, with basic stats.
    Derived purely from the folder layout -- unlike receiver.py's device
    list, this doesn't depend on paired_devices.json, so it still shows
    historical data for a device that has since been un-paired.

    "hasExcel" reflects the app-wide master workbook (shared across every
    device paired under that app -- see receiver.py's _app_master_dir),
    not a per-device file: receiver.py stopped writing a separate
    data.xlsx per device once every phone under the same app started
    sharing one continuous workbook, so checking the old per-device path
    here would report "no data" for anything received after that change."""
    groups = []
    if not DATA_DIR.exists():
        return groups
    heartbeats = _load_heartbeats()
    hidden = _load_hidden()
    for device_dir in sorted(DATA_DIR.iterdir()):
        if not device_dir.is_dir() or device_dir.name == "_master":
            continue
        for app_dir in sorted(device_dir.iterdir()):
            if not app_dir.is_dir():
                continue
            if _is_hidden(hidden, device_dir.name, app_dir.name):
                continue
            batch_dirs = sorted([p for p in app_dir.iterdir() if p.is_dir()])
            xlsx_path = _app_master_dir(app_dir.name) / "data.xlsx"
            _, total_bytes = _dir_stats(app_dir)
            groups.append({
                "device": device_dir.name,
                "appName": app_dir.name,
                "batchCount": len(batch_dirs),
                "totalBytes": total_bytes,
                "lastReceivedAt": batch_dirs[-1].name if batch_dirs else None,
                "lastHeartbeatAtMs": heartbeats.get((device_dir.name, app_dir.name)),
                "hasExcel": xlsx_path.exists(),
            })
    groups.sort(key=lambda g: g["lastReceivedAt"] or "", reverse=True)
    return groups


def _dedup_key(row: dict) -> tuple:
    """A physical scan event's natural identity -- stable across re-sends
    of the same data, unlike the phone-local inspection id (which resets
    to 1 after an app reinstall, so it can collide with an unrelated
    inspection from a different install)."""
    return (row.get("vin"), row.get("date"), row.get("time"), row.get("taskName"))


def _flatten_rows(device: str, app_name: str) -> list[dict]:
    device_dir = DATA_DIR / _safe_name(device) / _safe_name(app_name)
    if not device_dir.exists():
        return []

    cache_key = str(device_dir)
    batch_dirs = sorted(p for p in device_dir.iterdir() if p.is_dir())

    with _rows_cache_lock:
        entry = _rows_cache.get(cache_key)
        if entry is None:
            entry = {"batches": set(), "rows": [], "seen_keys": set()}
            _rows_cache[cache_key] = entry

        new_batch_dirs = [b for b in batch_dirs if b.name not in entry["batches"]]
        if not new_batch_dirs:
            return list(entry["rows"])

        # Read every new batch's manifest.json in parallel -- on a big or
        # network-backed data folder this file I/O is what dominates the
        # first load, and it's independent per batch.
        def _read_manifest(b):
            mp = b / "manifest.json"
            try:
                return json.loads(mp.read_text()) if mp.exists() else None
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=8) as _pool:
            _manifests = list(_pool.map(_read_manifest, new_batch_dirs))

        for batch_dir, inspections in zip(new_batch_dirs, _manifests):
            entry["batches"].add(batch_dir.name)
            if inspections is None:
                continue

            def _image_url(rel, _batch=batch_dir.name):
                if not rel:
                    return None
                return (
                    f"/api/image?device={device}&appName={app_name}"
                    f"&batch={_batch}&rel={rel}"
                )

            for insp in inspections:
                tasks = insp.get("tasks") or [{}]
                for task in tasks:
                    row = {
                        "device": device,
                        "appName": app_name,
                        "batch": batch_dir.name,
                        "inspectionId": insp.get("inspectionId"),
                        "vin": insp.get("vin"),
                        "modelCode": insp.get("modelCode"),
                        "modelName": insp.get("modelName"),
                        "modelVariant": insp.get("modelVariant"),
                        "date": insp.get("date"),
                        "time": insp.get("time"),
                        "shift": insp.get("shift"),
                        "shiftDate": insp.get("shiftDate") or insp.get("date"),
                        "taskName": task.get("taskName"),
                        "className": task.get("className"),
                        "result": "OK" if task.get("success") else "NOT OK",
                        "imageUrl": _image_url(task.get("imagePath")),
                    }
                    # A phone can legitimately re-send data it already sent
                    # before (a forced "Resync All", a retried upload,
                    # re-pairing after a reinstall) -- each send lands in its
                    # own batch folder, so without this the same inspection
                    # would show up once per batch it was sent in.
                    key = _dedup_key(row)
                    if key in entry["seen_keys"]:
                        continue
                    entry["seen_keys"].add(key)
                    entry["rows"].append(row)

        entry["rows"].sort(key=lambda r: (r["date"] or "", r["time"] or ""), reverse=True)
        return list(entry["rows"])


def _style_worksheet(ws, n_cols: int):
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(n_cols)}{max(ws.max_row, 1)}"
    for i, (label, _key) in enumerate(EXCEL_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = max(12, len(label) + 4)


def _build_workbook(rows: list[dict]) -> io.BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append([label for label, _key in EXCEL_COLUMNS])
    for row in rows:
        ws.append([row.get(key, "") for _label, key in EXCEL_COLUMNS])
    _style_worksheet(ws, len(EXCEL_COLUMNS))
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# ── Auth routes ──────────────────────────────────────────────────────────

@app.get("/login", response_class=HTMLResponse)
async def login_page(error: str = ""):
    error_html = f'<div class="error">{error}</div>' if error else ""
    return LOGIN_HTML.replace("__ERROR__", error_html).replace("__FAVICON_B64__", FAVICON_PNG_BASE64)


@app.post("/login")
async def login_submit(request: Request):
    ip = request.client.host if request.client else "unknown"
    if _is_locked_out(ip):
        return RedirectResponse(
            url="/login?error=Too+many+attempts.+Wait+a+minute+and+try+again.", status_code=303)

    form = await request.form()
    password = str(form.get("password", ""))

    if not _verify_password(password):
        _record_failure(ip)
        return RedirectResponse(url="/login?error=Incorrect+password", status_code=303)

    _clear_failures(ip)
    resp = RedirectResponse(url="/", status_code=303)
    resp.set_cookie(
        "viewer_session",
        _make_session_cookie(),
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=bool(TLS_CERT),
    )
    return resp


@app.get("/logout")
async def logout():
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie("viewer_session")
    return resp


# ── Read-only data routes (all require a valid session) ─────────────────────

def _annotate_rescans(rows: list[dict]) -> list[dict]:
    """Adds scanNo / scanCount / isFinal to every row. A "scan" is one
    (vin, date, time) event; the oldest scan of a VIN is scanNo 0 and each
    later scan of the same VIN is a rescan (1, 2, ...). The newest scan of a
    VIN that was scanned more than once is flagged isFinal. Computed over the
    full history (before any date filter) so a rescan keeps its number even
    when only today's rows are requested. Returns copies -- the cached rows
    are left untouched."""
    events: dict[str, set] = {}
    for r in rows:
        vin = r.get("vin")
        if vin:
            events.setdefault(vin, set()).add((r.get("date") or "", r.get("time") or ""))
    order = {vin: {ev: i for i, ev in enumerate(sorted(evs))} for vin, evs in events.items()}
    out = []
    for r in rows:
        r = dict(r)
        vin = r.get("vin")
        if vin:
            idx = order[vin][(r.get("date") or "", r.get("time") or "")]
            count = len(order[vin])
            r["scanNo"] = idx
            r["scanCount"] = count
            r["isFinal"] = count > 1 and idx == count - 1
        out.append(r)
    return out


@app.get("/api/groups")
def api_groups(_: None = Depends(_require_session)):
    return _list_groups()


@app.get("/api/data")
def api_data(device: str, appName: str, _: None = Depends(_require_session)):
    """Returns every row for this device/app, unfiltered -- same pattern
    receiver.py's own dashboard uses (fetch once per device, then filter,
    chart, and group entirely client-side), so filtering/charting/expand-
    collapse all react instantly without a round trip per keystroke."""
    if _is_hidden(_load_hidden(), _safe_name(device), _safe_name(appName)):
        raise HTTPException(status_code=404, detail="Not found")
    rows = _annotate_rescans(_flatten_rows(device, appName))
    truncated = len(rows) > MAX_ROWS_RETURNED
    return {"rows": rows[:MAX_ROWS_RETURNED], "totalCount": len(rows), "truncated": truncated}


def _device_dirs_for_app(app_name_safe: str) -> list[str]:
    """Every device's safe folder name that has data for this exact app
    name. Unlike receiver.py's equivalent, this has no alias/merge concept
    of its own -- it's derived purely from the folder layout (same as
    _list_groups), so it always reflects whatever receiver.py's own Apps
    tab has already merged on disk structure, nothing more."""
    devices = []
    if not DATA_DIR.exists():
        return devices
    hidden = _load_hidden()
    for device_dir in DATA_DIR.iterdir():
        if not device_dir.is_dir() or device_dir.name == "_master":
            continue
        if _is_hidden(hidden, device_dir.name, app_name_safe):
            continue
        if (device_dir / app_name_safe).exists():
            devices.append(device_dir.name)
    return devices


@app.get("/api/apps")
def api_apps(_: None = Depends(_require_session)):
    """Same idea as /api/groups, but grouped by app instead of by device --
    lets the Apps tab show one continuous dataset per app instead of
    switching between each device paired under it."""
    by_app: dict[str, dict] = {}
    for g in _list_groups():
        safe = _safe_name(g["appName"])
        bucket = by_app.setdefault(safe, {
            "appName": g["appName"], "appNameSafe": safe,
            "deviceCount": 0, "batchCount": 0, "totalBytes": 0, "lastReceivedAt": None,
            "lastHeartbeatAtMs": None, "hasExcel": g["hasExcel"],
        })
        bucket["deviceCount"] += 1
        bucket["batchCount"] += g["batchCount"]
        bucket["totalBytes"] += g["totalBytes"]
        bucket["hasExcel"] = bucket["hasExcel"] or g["hasExcel"]
        if g["lastReceivedAt"] and (not bucket["lastReceivedAt"] or g["lastReceivedAt"] > bucket["lastReceivedAt"]):
            bucket["lastReceivedAt"] = g["lastReceivedAt"]
        if g["lastHeartbeatAtMs"] and (not bucket["lastHeartbeatAtMs"] or g["lastHeartbeatAtMs"] > bucket["lastHeartbeatAtMs"]):
            bucket["lastHeartbeatAtMs"] = g["lastHeartbeatAtMs"]
    names = _load_display_names()
    result = list(by_app.values())
    for a in result:
        a["displayName"] = names.get(a["appNameSafe"]) or a["appName"]
    result.sort(key=lambda a: a["lastReceivedAt"] or "", reverse=True)
    return result


# Walking every photo under a folder (rglob + stat) is slow with thousands of
# images. Once a folder's totals are known they're ALWAYS returned instantly;
# if older than the TTL, a background thread refreshes them for next time, so
# no page waits on a re-walk. Only the very first look walks synchronously
# (and _warm_caches() does that at startup in the background).
_DIR_STATS_TTL_SEC = 90
_dir_stats_cache: dict[str, tuple[float, int, int]] = {}
_dir_stats_refreshing: set[str] = set()
_dir_stats_lock = threading.Lock()


def _walk_dir_stats(path: Path) -> tuple[int, int]:
    count = total = 0
    for f in path.rglob("*"):
        try:
            if f.is_file():
                count += 1
                total += f.stat().st_size
        except OSError:
            continue
    return count, total


def _refresh_dir_stats(key: str):
    try:
        path = Path(key)
        count, total = _walk_dir_stats(path) if path.exists() else (0, 0)
        with _dir_stats_lock:
            _dir_stats_cache[key] = (time.time(), count, total)
    finally:
        with _dir_stats_lock:
            _dir_stats_refreshing.discard(key)


def _dir_stats(path: Path):
    key = str(path)
    with _dir_stats_lock:
        hit = _dir_stats_cache.get(key)
        if hit:
            if time.time() - hit[0] >= _DIR_STATS_TTL_SEC and key not in _dir_stats_refreshing:
                _dir_stats_refreshing.add(key)
                threading.Thread(target=_refresh_dir_stats, args=(key,), daemon=True).start()
            return hit[1], hit[2]
    if not path.exists():
        return 0, 0
    count, total = _walk_dir_stats(path)
    with _dir_stats_lock:
        _dir_stats_cache[key] = (time.time(), count, total)
    return count, total


def _warm_caches():
    """Runs once in the background at startup: sizes for the app list and the
    parsed inspection rows for every device/app, so the first page open isn't
    the one that pays for reading every manifest.json from disk."""
    try:
        _list_groups()
        if DATA_DIR.exists():
            for device_dir in sorted(DATA_DIR.iterdir()):
                if not device_dir.is_dir() or device_dir.name == "_master":
                    continue
                for app_dir in sorted(device_dir.iterdir()):
                    if app_dir.is_dir():
                        _flatten_rows(device_dir.name, app_dir.name)
    except Exception as e:
        print(f"[warn] cache warm-up stopped: {e}")


@app.get("/api/storage")
def api_storage(_: None = Depends(_require_session)):
    """Read-only size summary -- how much data each app/device has on disk,
    mirroring receiver.py's Vault tab but with no delete capability, since
    this dashboard is view-only."""
    tree = {}
    if not DATA_DIR.exists():
        return tree
    hidden = _load_hidden()
    for device_dir in sorted(DATA_DIR.iterdir()):
        if not device_dir.is_dir() or device_dir.name == "_master":
            continue
        apps = {}
        for app_dir in sorted(device_dir.iterdir()):
            if not app_dir.is_dir():
                continue
            if _is_hidden(hidden, device_dir.name, app_dir.name):
                continue
            batches = []
            for batch_dir in sorted(app_dir.iterdir(), reverse=True):
                if not batch_dir.is_dir():
                    continue
                file_count, size = _dir_stats(batch_dir)
                batches.append({"batch": batch_dir.name, "fileCount": file_count, "sizeBytes": size})
            if batches:
                apps[app_dir.name] = batches
        if apps:
            tree[device_dir.name] = apps
    return tree


@app.get("/api/app-data")
def api_app_data(appName: str, startDate: str = "", endDate: str = "", _: None = Depends(_require_session)):
    """Every row for this app, merged across every device that has data
    for it -- the Apps-tab equivalent of /api/data.

    startDate/endDate (both "YYYY-MM-DD", inclusive) let the caller scope
    this to a date range instead of pulling the app's entire history every
    time. The landing view asks for just today+yesterday by default (fast
    regardless of how much history exists); picking an older date in the
    UI re-requests this with that date as both bounds."""
    app_name_safe = _safe_name(appName)
    device_dirs = _device_dirs_for_app(app_name_safe)
    rows: list[dict] = []
    # Each device's manifest.json files are read from disk independently, so
    # fanning the (I/O-bound, uncached-batches-only thanks to _rows_cache)
    # reads out across a small thread pool cuts wall-clock time roughly
    # proportional to device count instead of paying for every device's
    # read serially -- the main source of the "takes too long to load"
    # first-open delay when an app has many paired devices.
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(device_dirs)))) as pool:
        for device_rows in pool.map(lambda d: _flatten_rows(d, app_name_safe), device_dirs):
            rows.extend(device_rows)
    rows = _annotate_rescans(rows)
    if startDate or endDate:
        rows = [
            r for r in rows
            if (not startDate or (r["date"] or "") >= startDate)
            and (not endDate or (r["date"] or "") <= endDate)
        ]
    rows.sort(key=lambda r: (r["date"] or "", r["time"] or ""), reverse=True)
    truncated = len(rows) > MAX_ROWS_RETURNED
    return {"rows": rows[:MAX_ROWS_RETURNED], "totalCount": len(rows), "truncated": truncated}


@app.get("/api/image")
async def api_image(device: str, appName: str, batch: str, rel: str, _: None = Depends(_require_session)):
    if _is_hidden(_load_hidden(), _safe_name(device), _safe_name(appName)):
        raise HTTPException(status_code=404, detail="Not found")
    rel_path = f"{_safe_name(device)}/{_safe_name(appName)}/{batch}/{rel}"
    target = _resolve_under_data_dir(rel_path)
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return Response(content=target.read_bytes(), media_type=media_type)


@app.get("/download/excel")
async def download_master_excel(appName: str, device: str = "", _: None = Depends(_require_session)):
    """The receiver's own running data.xlsx for this app -- always current
    as of the last successful upload from any device paired under it,
    downloaded as-is. [device] is accepted (unused for the file lookup) so
    the existing per-device "Download Excel" links/buttons keep working
    without needing their own change -- see receiver.py's equivalent
    /api/export/master-excel route for why this is now app-wide rather
    than per-device.

    That raw workbook aggregates every device paired under the app,
    including ones hidden from this viewer -- so if any device for this
    app is currently hidden, a filtered copy is built from the same
    (already hidden-aware) per-device rows /api/app-data uses instead of
    serving the file as-is."""
    app_name_safe = _safe_name(appName)
    xlsx_path = _app_master_dir(appName) / "data.xlsx"
    if not xlsx_path.exists():
        raise HTTPException(status_code=404, detail="No data received yet")

    hidden = _load_hidden()
    if ("*", app_name_safe) in hidden:
        raise HTTPException(status_code=404, detail="Not found")
    app_has_hidden_device = any(
        app == app_name_safe or (app == "*" and (DATA_DIR / dev / app_name_safe).exists())
        for dev, app in hidden
    )
    if not app_has_hidden_device:
        return FileResponse(xlsx_path, filename=f"{app_name_safe}.xlsx")

    device_dirs = _device_dirs_for_app(app_name_safe)
    rows: list[dict] = []
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(device_dirs)))) as pool:
        for device_rows in pool.map(lambda d: _flatten_rows(d, app_name_safe), device_dirs):
            rows.extend(device_rows)
    rows.sort(key=lambda r: (r["date"] or "", r["time"] or ""), reverse=True)
    buf = _build_workbook(rows)
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{app_name_safe}.xlsx"'},
    )


@app.get("/download/excel-month")
async def download_month_excel(appName: str, year: str, month: str, _: None = Depends(_require_session)):
    """Same rows as /download/excel (the app's whole history) but scoped to
    one calendar month -- offered alongside the full download so a
    data-heavy app doesn't force everyone into downloading its entire
    history just to check one month. Built fresh from the flattened rows
    (not MAX_ROWS_RETURNED-limited -- this is an explicit narrower export,
    not the on-screen table) rather than reading data.xlsx, since that file
    is the unfiltered whole-history export."""
    if not (len(year) == 4 and year.isdigit() and len(month) == 2 and month.isdigit()):
        raise HTTPException(status_code=422, detail="year must be YYYY and month must be MM")
    app_name_safe = _safe_name(appName)
    device_dirs = _device_dirs_for_app(app_name_safe)
    prefix = f"{year}-{month}"
    rows: list[dict] = []
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(device_dirs)))) as pool:
        for device_rows in pool.map(lambda d: _flatten_rows(d, app_name_safe), device_dirs):
            rows.extend(r for r in device_rows if (r["date"] or "").startswith(prefix))
    rows.sort(key=lambda r: (r["date"] or "", r["time"] or ""), reverse=True)
    buf = _build_workbook(rows)
    filename = f"{app_name_safe}_{year}-{month}.xlsx"
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/download/excel-range")
async def download_range_excel(appName: str = "", year: str = "", month: str = "", _: None = Depends(_require_session)):
    """Excel for the gear panel on the main page: one app or every app
    (appName empty), for a whole year / one month / all time. Rows are
    shift-day based so Shift C lands in the previous day's month."""
    if year and not (len(year) == 4 and year.isdigit()):
        raise HTTPException(status_code=422, detail="year must be YYYY")
    if month and not (len(month) == 2 and month.isdigit()):
        raise HTTPException(status_code=422, detail="month must be MM")
    prefix = (year + ("-" + month if month else "")) if year else ""
    if month and not year:
        raise HTTPException(status_code=422, detail="pick a year with the month")

    def build():
        names = [_safe_name(appName)] if appName else sorted({_safe_name(g["appName"]) for g in _list_groups()})
        rows: list[dict] = []
        for safe in names:
            for d in _device_dirs_for_app(safe):
                rows.extend(r for r in _flatten_rows(d, safe) if (_shift_day(r) or "").startswith(prefix))
        rows.sort(key=lambda r: (r["date"] or "", r["time"] or ""), reverse=True)
        return _build_workbook(rows)

    buf = await run_in_threadpool(build)
    label = "_".join(x for x in (_safe_name(appName) if appName else "AllApps", year, month) if x) or "All"
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{label}.xlsx"'},
    )


@app.post("/download/excel-filtered")
async def download_filtered_excel(request: Request, _: None = Depends(_require_session)):
    """Takes the exact rows the browser currently has filtered/displayed
    (sent in the request body) and turns them straight into a workbook --
    guarantees the download always matches what's on screen, instead of
    re-deriving a filter server-side that could drift out of sync with
    whatever filter combination the client-side table actually applied."""
    body = await request.json()
    rows = body.get("rows") or []
    device = _safe_name(body.get("device", "data"))
    app_name = _safe_name(body.get("appName", "app"))
    buf = _build_workbook(rows)
    filename = f"{device}_{app_name}_filtered.xlsx"
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Management report (multi-sheet Excel) ────────────────────────────────
# One workbook covering every app: storage, VIN counts (total / unique /
# duplicate), pass/fail, and breakdowns by day, shift and month. Built from
# the same flattened rows the screens use, so numbers match the dashboard.
# Read-only: nothing is written to the data folders.

def _shift_day(row: dict) -> str:
    """The after-midnight part of a night shift belongs to the previous day -- same
    rule as the on-screen shiftGroupDate(). Shift times differ per plant, so the
    clock time is checked too: a C shift may start before midnight."""
    d = row.get("date") or ""
    t = str(row.get("time") or "")
    shift = row.get("shift")
    after_midnight = (shift == "C" and t < "12:00") or (shift == "B" and t < "05:00")
    if not after_midnight or not d:
        return d
    try:
        return (datetime.strptime(d, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    except ValueError:
        return d


def _scan_events(rows: list[dict]) -> list[dict]:
    """Collapse task rows into one record per physical scan of a VIN
    (vin+date+time). A scan passes only if every task in it is OK."""
    events: dict[tuple, dict] = {}
    for r in rows:
        key = (r.get("vin"), r.get("date"), r.get("time"))
        ev = events.get(key)
        if ev is None:
            ev = events[key] = {
                "vin": r.get("vin") or "", "date": r.get("date") or "",
                "time": r.get("time") or "", "shift": r.get("shift") or "Unknown",
                "shiftDay": _shift_day(r), "model": r.get("modelName") or r.get("modelCode") or "Unknown",
                "device": r.get("device") or "", "pass": True,
            }
        if r.get("result") != "OK":
            ev["pass"] = False
    return list(events.values())


def _pct(part: int, whole: int) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


def _disk_rows() -> list[list]:
    """Every drive that matters: all Windows drive letters (deploy vs
    storage drives), plus the drives holding the data / negative-dataset /
    app folders, flagged by role."""
    roles: dict[str, list[str]] = {}
    for label, p in (("Viewer app (deploy)", APP_DIR), ("Received data", DATA_DIR),
                     ("Negative dataset", NEGATIVE_DATASET_DIR)):
        try:
            anchor = Path(p).resolve().anchor or str(Path(p).resolve())
        except Exception:
            continue
        roles.setdefault(anchor, []).append(label)
    anchors = set(roles)
    if os.name == "nt":
        import string
        for letter in string.ascii_uppercase:
            if os.path.exists(f"{letter}:\\"):
                anchors.add(f"{letter}:\\")
    out = []
    for a in sorted(anchors):
        try:
            total, used, free = shutil.disk_usage(a)
        except Exception:
            continue
        out.append([a, ", ".join(roles.get(a, [])) or "-", round(total / 1024**3, 1),
                    round(used / 1024**3, 1), round(free / 1024**3, 1), _pct(used, total)])
    return out


def _build_report_workbook(only_day: str | None = None) -> io.BytesIO:
    """only_day = "YYYY-MM-DD" keeps just that shift day."""
    from openpyxl.styles import Alignment, Font, PatternFill

    head_fill = PatternFill("solid", fgColor="C8102E")
    head_font = Font(bold=True, color="FFFFFF")

    wb = Workbook()
    wb.remove(wb.active)

    def sheet(title: str, headers: list[str], data: list[list], widths: list[int] | None = None):
        ws = wb.create_sheet(title[:31])
        ws.append(headers)
        for c in ws[1]:
            c.fill, c.font = head_fill, head_font
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for row in data:
            ws.append(row)
        ws.freeze_panes = "A2"
        if data:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(data) + 1}"
        for i, h in enumerate(headers, start=1):
            w = (widths[i - 1] if widths and i <= len(widths) else max(12, len(h) + 4))
            ws.column_dimensions[get_column_letter(i)].width = w
        return ws

    # Storage per app: received_data (all devices) + negative_dataset.
    app_names: dict[str, str] = {}
    for g in _list_groups():
        app_names.setdefault(_safe_name(g["appName"]), g["appName"])

    summary, daily, shifts, monthly, dups, tasks, models = [], [], [], [], [], [], []
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    if only_day:
        generated += f" -- showing shift day {only_day} only"
    grand = {"bytes": 0, "neg": 0, "rows": 0, "scans": 0, "vins": 0, "dupvins": 0, "pass": 0, "fail": 0}

    for safe, display in sorted(app_names.items()):
        device_dirs = _device_dirs_for_app(safe)
        rows: list[dict] = []
        recv_bytes = 0
        batches = 0
        for d in device_dirs:
            rows.extend(_flatten_rows(d, safe))
            app_dir = DATA_DIR / _safe_name(d) / safe
            recv_bytes += _dir_stats(app_dir)[1]
            batches += sum(1 for p in app_dir.iterdir() if p.is_dir()) if app_dir.exists() else 0
        if only_day:
            rows = [r for r in rows if _shift_day(r) == only_day]
        neg_files, neg_bytes = _dir_stats(NEGATIVE_DATASET_DIR / safe)

        events = _scan_events(rows)
        by_vin: dict[str, list[dict]] = {}
        for ev in events:
            by_vin.setdefault(ev["vin"], []).append(ev)
        unique_vins = len(by_vin)
        dup_vins = {v: evs for v, evs in by_vin.items() if len(evs) > 1}
        dup_extra_scans = sum(len(e) - 1 for e in dup_vins.values())
        scan_pass = sum(1 for e in events if e["pass"])
        scan_fail = len(events) - scan_pass
        # VIN-level verdict = result of that VIN's most recent scan
        vin_pass = vin_fail = 0
        for evs in by_vin.values():
            last = max(evs, key=lambda e: (e["date"], e["time"]))
            if last["pass"]:
                vin_pass += 1
            else:
                vin_fail += 1
        dates = sorted(e["date"] for e in events if e["date"])

        summary.append([
            display, len(device_dirs), batches,
            round(recv_bytes / 1024**2, 1), round(neg_bytes / 1024**2, 1),
            round((recv_bytes + neg_bytes) / 1024**3, 3),
            len(events), unique_vins, len(dup_vins), dup_extra_scans,
            scan_pass, scan_fail, _pct(scan_pass, len(events)),
            vin_pass, vin_fail, _pct(vin_pass, unique_vins),
            dates[0] if dates else "", dates[-1] if dates else "",
        ])
        grand["bytes"] += recv_bytes; grand["neg"] += neg_bytes
        grand["scans"] += len(events); grand["vins"] += unique_vins
        grand["dupvins"] += len(dup_vins); grand["pass"] += scan_pass; grand["fail"] += scan_fail

        def bucket(keyfn):
            out: dict = {}
            for e in events:
                b = out.setdefault(keyfn(e), {"scans": 0, "vins": set(), "pass": 0, "fail": 0})
                b["scans"] += 1
                b["vins"].add(e["vin"])
                b["pass" if e["pass"] else "fail"] += 1
            return out

        for day, b in sorted(bucket(lambda e: e["shiftDay"]).items()):
            daily.append([display, day, b["scans"], len(b["vins"]), b["pass"], b["fail"], _pct(b["pass"], b["scans"])])
        for (month, sh), b in sorted(bucket(lambda e: ((e["shiftDay"] or "")[:7], e["shift"])).items()):
            shifts.append([display, month, sh, b["scans"], len(b["vins"]), b["pass"], b["fail"], _pct(b["pass"], b["scans"])])
        for month, b in sorted(bucket(lambda e: (e["shiftDay"] or "")[:7]).items()):
            monthly.append([display, month, b["scans"], len(b["vins"]), b["pass"], b["fail"], _pct(b["pass"], b["scans"])])
        for model, b in sorted(bucket(lambda e: e["model"]).items()):
            models.append([display, model, b["scans"], len(b["vins"]), b["pass"], b["fail"], _pct(b["pass"], b["scans"])])

        # Per-task pass/fail (what is actually failing)
        t: dict[str, list[int]] = {}
        for r in rows:
            c = t.setdefault(r.get("taskName") or "Unknown", [0, 0])
            c[0 if r.get("result") == "OK" else 1] += 1
        for name, (ok, nok) in sorted(t.items()):
            tasks.append([display, name, ok + nok, ok, nok, _pct(ok, ok + nok)])

        for vin, evs in sorted(dup_vins.items(), key=lambda kv: -len(kv[1])):
            evs = sorted(evs, key=lambda e: (e["date"], e["time"]))
            dups.append([display, vin, len(evs), sum(1 for e in evs if e["pass"]), sum(1 for e in evs if not e["pass"]),
                         evs[0]["date"] + " " + evs[0]["time"], evs[-1]["date"] + " " + evs[-1]["time"],
                         "PASS" if evs[-1]["pass"] else "FAIL",
                         ", ".join(sorted({e["device"] for e in evs}))])

    summary.append([
        "ALL APPS", "", "", round(grand["bytes"] / 1024**2, 1), round(grand["neg"] / 1024**2, 1),
        round((grand["bytes"] + grand["neg"]) / 1024**3, 3),
        grand["scans"], grand["vins"], grand["dupvins"], "",
        grand["pass"], grand["fail"], _pct(grand["pass"], grand["scans"]), "", "", "", "", "",
    ])

    ws = sheet("Summary", [
        "App", "Devices", "Batches received", "Received data (MB)", "Negative images (MB)", "Total storage (GB)",
        "Total scans", "Unique VINs", "Duplicate VINs", "Extra (repeat) scans",
        "Scans PASS", "Scans FAIL", "Scan pass %",
        "VINs PASS (latest scan)", "VINs FAIL (latest scan)", "VIN pass %",
        "First scan", "Last scan",
    ], summary, [28, 9, 11, 14, 14, 13, 11, 11, 11, 12, 10, 10, 10, 14, 14, 10, 12, 12])
    ws.row_dimensions[1].height = 45
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    ws.cell(row=ws.max_row + 2, column=1, value=f"Generated {generated}. A scan = one VIN inspected at one date/time; "
                                                  f"it PASSES only if every task in it is OK. Shift C counts toward the previous day.")

    sheet("Storage Drives", ["Drive", "Used for", "Total (GB)", "Used (GB)", "Free (GB)", "Used %"], _disk_rows(), [12, 40, 12, 12, 12, 10])
    sheet("By Day", ["App", "Shift day", "Scans", "Unique VINs", "PASS", "FAIL", "Pass %"], daily, [28, 12, 10, 12, 10, 10, 10])
    sheet("By Shift", ["App", "Month", "Shift", "Scans", "Unique VINs", "PASS", "FAIL", "Pass %"], shifts, [28, 10, 8, 10, 12, 10, 10, 10])
    sheet("By Month", ["App", "Month", "Scans", "Unique VINs", "PASS", "FAIL", "Pass %"], monthly, [28, 10, 10, 12, 10, 10, 10])
    sheet("By Model", ["App", "Model", "Scans", "Unique VINs", "PASS", "FAIL", "Pass %"], models, [28, 28, 10, 12, 10, 10, 10])
    sheet("By Task", ["App", "Task", "Checks", "OK", "NOT OK", "OK %"], tasks, [28, 32, 10, 10, 10, 10])
    sheet("Duplicate VINs", ["App", "VIN", "Times scanned", "PASS", "FAIL", "First scan", "Last scan", "Latest result", "Devices"],
          dups, [28, 24, 13, 8, 8, 20, 20, 13, 30])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


@app.get("/download/report")
async def download_report(day: str = "", _: None = Depends(_require_session)):
    """/download/report = everything. /download/report?day=2026-11-24 = only that
    shift day (used by fetch_and_mail.py for the daily mail)."""
    if day:
        try:
            datetime.strptime(day, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="day must look like 2026-11-24")
    buf = await run_in_threadpool(_build_report_workbook, day or None)
    name_part = day if day else datetime.now().strftime('%Y-%m-%d_%H%M')
    filename = f"DigitalEye_Report_{name_part}.xlsx"
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


_NEG_FILENAME_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def _negative_dataset_file_date(f: Path) -> str | None:
    """Pulls the capture date (YYYY-MM-DD) out of the filename itself --
    the phone names these '<task>_<OK/NOT_OK>_YYYY-MM-DD_HH-MM-SS.jpg', so
    this is the actual capture date, not just whenever receiver.py happened
    to copy the file in (which can lag behind, e.g. a phone that synced late
    after being offline)."""
    m = _NEG_FILENAME_DATE_RE.search(f.name)
    return m.group(1) if m else None


def _iter_negative_dataset_files(app_name: str | None, task: str | None, since: str | None, until: str | None):
    """Yields (file, arcname) pairs under NEGATIVE_DATASET_DIR, filtered by
    app/task subfolder and/or capture-date range. since/until are inclusive
    YYYY-MM-DD strings; a file whose name has no parseable date is only
    included when no date filter was requested (better to withhold an
    unparseable file from a date-scoped export than silently guess)."""
    if not NEGATIVE_DATASET_DIR.exists():
        return
    root = NEGATIVE_DATASET_DIR
    if app_name:
        root = root / _safe_name(app_name)
        if task:
            root = root / _safe_name(task)
    if not root.exists():
        return
    for f in root.rglob("*"):
        if not f.is_file():
            continue
        if since or until:
            file_date = _negative_dataset_file_date(f)
            if file_date is None:
                continue
            if since and file_date < since:
                continue
            if until and file_date > until:
                continue
        yield f, f.relative_to(NEGATIVE_DATASET_DIR)


def _build_negative_dataset_zip(app_name: str | None, task: str | None, since: str | None, until: str | None) -> bytes:
    """Blocking: zips the (optionally filtered) negative_dataset store in
    memory. Run via run_in_threadpool, same as the Excel builders above."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f, arcname in _iter_negative_dataset_files(app_name, task, since, until):
            zf.write(f, arcname)
    return buf.getvalue()


@app.get("/api/negative-dataset/tasks")
async def api_negative_dataset_tasks(appName: str, _: None = Depends(_require_session)):
    """Task list + file counts for one app's negative dataset, so the UI can
    offer a task dropdown scoped to whichever app is currently open."""
    app_dir = NEGATIVE_DATASET_DIR / _safe_name(appName)
    tasks: list[dict] = []
    if app_dir.exists():
        for task_dir in sorted(app_dir.iterdir()):
            if not task_dir.is_dir():
                continue
            count = sum(1 for f in task_dir.rglob("*") if f.is_file())
            if count:
                tasks.append({"task": task_dir.name, "fileCount": count})
    return {"tasks": tasks}


@app.get("/download/negative-dataset")
async def download_negative_dataset(
    appName: str = "",
    task: str = "",
    since: str = "",
    until: str = "",
    _: None = Depends(_require_session),
):
    """Lets any logged-in viewer pull a ZIP of the NOT OK training images
    receiver.py has accumulated -- same data receiver.py's own (localhost-only)
    Download ZIP button offers, just reachable over the network here since
    this viewer is already the app people use to grab data off-PC (the Excel
    downloads above work the same way). Delete deliberately has no viewer
    equivalent -- that destructive action stays receiver.py/localhost-only.

    appName/task narrow to one app or one task within it; since/until (both
    YYYY-MM-DD, inclusive) narrow by capture date -- e.g. set since=today to
    grab only what's new since yesterday's pull, instead of re-downloading
    the whole accumulated dataset every time."""
    for label, value in (("since", since), ("until", until)):
        if value and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise HTTPException(status_code=422, detail=f"{label} must be YYYY-MM-DD")
    has_match = any(True for _ in _iter_negative_dataset_files(appName or None, task or None, since or None, until or None))
    if not has_match:
        raise HTTPException(status_code=404, detail="No negative-dataset images match that filter")
    zip_bytes = await run_in_threadpool(_build_negative_dataset_zip, appName or None, task or None, since or None, until or None)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="negative_dataset_{stamp}.zip"'},
    )


@app.get("/", response_class=HTMLResponse)
async def home(viewer_session: str | None = Cookie(default=None)):
    if not _session_valid(viewer_session):
        return RedirectResponse(url="/login")
    return (
        VIEWER_HTML
        .replace("__FAVICON_B64__", FAVICON_PNG_BASE64)
        .replace("__LOGO_B64__", LOGO_PNG_BASE64)
    )


# ── HTML (kept in the same visual style as receiver.py's dashboard) ────────

LOGIN_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Digital Eye Viewer -- Login</title>
<link rel="icon" type="image/png" href="data:image/png;base64,__FAVICON_B64__">
<style>
  :root { --crimson: #DC143C; --crimson-dark: #B01030; --navy: #151923; --bg: #f7f7fa; --border: #e6e6ec; }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, Segoe UI, Roboto, Arial, sans-serif; background: var(--bg);
         display: flex; align-items: center; justify-content: center; height: 100vh; }
  .card { background: #fff; border: 1px solid var(--border); border-radius: 14px; padding: 32px; width: 320px;
          box-shadow: 0 4px 20px rgba(0,0,0,0.08); }
  h1 { font-size: 16px; margin: 0 0 4px; color: var(--navy); }
  p.sub { margin: 0 0 20px; font-size: 12px; color: #6b7280; }
  input[type=password] { width: 100%; padding: 10px 12px; border: 1px solid var(--border); border-radius: 8px;
                          font-size: 14px; margin-bottom: 14px; }
  button { width: 100%; padding: 11px; border: none; border-radius: 8px; background: var(--crimson); color: #fff;
           font-weight: 700; font-size: 13px; cursor: pointer; }
  button:hover { background: var(--crimson-dark); }
  .error { background: #fdeaea; color: var(--crimson-dark); padding: 8px 10px; border-radius: 6px; font-size: 12px;
           margin-bottom: 14px; }
</style>
</head>
<body>
  <form class="card" method="post" action="/login">
    <h1>Digital Eye Viewer</h1>
    <p class="sub">Read-only. Enter the viewer password to continue.</p>
    __ERROR__
    <input type="password" name="password" placeholder="Password" autofocus required>
    <button type="submit">View Data</button>
  </form>
</body>
</html>
"""

VIEWER_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mahindra Digital Eye Vault -- Viewer</title>
<link rel="icon" type="image/png" href="data:image/png;base64,__FAVICON_B64__">
<style>
  :root {
    --crimson: #DC143C; --crimson-dark: #B01030; --navy: #151923; --navy-light: #1f2430;
    --bg: #f7f7fa; --card: #ffffff; --border: #e6e6ec; --text: #1c1f26; --muted: #6b7280; --green: #1f9d55;
    /* EYE lettering in the logo: E1 red, Y reddish-orange, E2 gold -- the
       app-name plate next to the logo reuses these so each app carries the
       same color as its letter (Receiver = E1, Viewer = Y, next app built
       = E2, reserved). */
    --eye-red: #f30222; --eye-orange: #f85813; --eye-gold: #fdaf04;
  }
  * { box-sizing: border-box; }
  /* Deliberately NOT a fixed-height/flex "app shell" layout -- this page
     flows top-to-bottom normally and lets the browser's own document
     scrollbar handle everything. A fixed-viewport layout with the table in
     a flex:1 internal-scroll box (which is what receiver.py's own
     dashboard does) squeezes the table into a sliver whenever the charts
     panel above it grows or the window is short -- on a small screen it
     can end up showing a single row. Scrolling the whole page avoids that
     failure mode entirely, at the cost of the table header no longer
     staying stuck to the top while you scroll (an acceptable trade). */
  html, body { margin: 0; }
  body { font-family: -apple-system, Segoe UI, Roboto, Arial, sans-serif; background: var(--bg); color: var(--text); }
  header { background: var(--card); color: var(--text); padding: 14px 24px; display: flex; align-items: center; gap: 14px;
           border-bottom: 1px solid var(--border); }
  header img { height: 68px; margin: 6px 0; }
  header .titles { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; }
  header .titles p { margin: 0; font-size: 11px; color: var(--muted); max-width: 380px; }
  .app-plate {
    display: inline-flex; align-items: center;
    padding: 4px 12px; border-radius: 5px;
    font-size: 12px; font-weight: 800; letter-spacing: 0.8px;
    color: #fff; white-space: nowrap;
  }
  .plate-recv { background: var(--eye-red); }
  .plate-view { background: var(--eye-orange); }
  .plate-future { background: var(--eye-gold); }
  header .spacer { flex: 1; }
  .gear-btn { background: #fff; border: 1px solid var(--border); border-radius: 8px; font-size: 20px; width: 38px; height: 38px; cursor: pointer; color: var(--text); }
  .gear-btn:hover { color: var(--crimson); }
  .gear-overlay { position: fixed; inset: 0; background: rgba(0,0,0,.45); z-index: 1000; display: flex; align-items: center; justify-content: center; }
  .gear-box { background: var(--card); border-radius: 12px; padding: 20px; width: min(420px, 92vw); }
  .gear-section { display: flex; flex-direction: column; gap: 8px; padding: 12px 0; border-top: 1px solid var(--border); }
  .gear-section label { display: flex; align-items: center; gap: 8px; font-size: 13px; }
  .gear-section select { flex: 1; padding: 7px; border: 1px solid var(--border); border-radius: 8px; }
  header a { color: var(--muted); font-size: 12px; text-decoration: none; }
  header a:hover { color: var(--crimson); }

  /* Full width, edge to edge -- matches receiver.py's own data-viewer
     overlay, which has no max-width at all. */
  main { padding: 20px 24px 60px; width: 100%; }
  .toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 14px; }
  .status-dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%; flex-shrink: 0; }
  .status-dot.online { background: var(--green); }
  .status-dot.offline { background: var(--crimson); }
  .status-label { font-size: 12px; font-weight: 700; }
  .status-label.online { color: var(--green); }
  .status-label.offline { color: var(--crimson); }
  .status-sub { font-size: 10px; color: var(--muted); font-weight: 400; }
  #truncatedBanner { background: #fff4e5; border: 1px solid #f0c987; color: #8a5a00; font-size: 12px; font-weight: 600;
                      padding: 8px 14px; border-radius: 8px; margin-bottom: 12px; }
  #rangeBanner { background: #eef4ff; border: 1px solid #c7d9f7; color: #2a4d8f; font-size: 12px; font-weight: 600;
                 padding: 8px 14px; border-radius: 8px; margin-bottom: 12px; }
  #sizeWarnBanner { background: #fff4e5; border: 1px solid #f0c987; color: #8a5a00; font-size: 12px; font-weight: 600;
                     padding: 8px 14px; border-radius: 8px; margin-bottom: 12px; }
  select, input[type=text], input[type=date] {
    padding: 8px 10px; border: 1px solid var(--border); border-radius: 8px; font-size: 12px;
  }
  .filters input, .filters select { width: 130px; }
  .filters { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; background: var(--card);
             border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; margin-bottom: 14px; }
  .filter-count { font-size: 11px; color: var(--muted); margin-left: auto; white-space: nowrap; }
  button.primary { background: var(--crimson); color: #fff; border: none; padding: 9px 14px; border-radius: 8px;
                   font-size: 13px; font-weight: 600; cursor: pointer; }
  button.primary:hover { background: var(--crimson-dark); }
  button.secondary { background: #fff; border: 1px solid var(--border); padding: 8px 12px; border-radius: 8px;
                      font-size: 12px; font-weight: 600; cursor: pointer; color: var(--text); }
  button.secondary:hover { background: #fafafc; }
  /* Back button matches "View Data" (button.primary) rather than the
     neutral secondary style, so it doesn't read as a disabled/plain
     white button against the crimson-accented rest of the page. */
  button.btn-back { background: var(--crimson); color: #fff; border: none; padding: 9px 16px; border-radius: 8px;
                     font-size: 13px; font-weight: 600; cursor: pointer; }
  button.btn-back:hover { background: var(--crimson-dark); }

  /* Charts panel -- kept as its own small scrollable widget (a fixed max-
     height here is fine, it's a compact area of its own, not the thing
     that starves the table below it of space). */
  .charts-panel { background: var(--card); border: 1px solid var(--border); border-radius: 10px;
                  padding: 4px 16px; margin-bottom: 14px; max-height: 300px; overflow-y: auto; }
  /* Centered as a group -- only wraps to the next line when the sections
     actually run out of horizontal room, instead of hugging the left
     edge or each section claiming a full-width row regardless of size. */
  .charts-flow { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: center; gap: 22px; }
  .chart-row { margin: 10px 0; }
  /* Only sections marked as the start of a new group (task-level Overall
     charts vs. VIN-level charts vs. the By VIN/Day/Month extras) get a
     divider -- not every section, so "Overall Result" and "Overall Result
     by Shift" sit together with no line between them, then one divider,
     then "VIN Result (Pass/Fail)" and "VIN Result by Shift" together. */
  .chart-row.group-start { border-left: 1px dashed var(--border); padding-left: 22px; }
  .chart-row-title { font-size: 12px; font-weight: 700; color: var(--muted); margin-bottom: 6px;
                      text-transform: uppercase; letter-spacing: 0.4px; display: flex; align-items: center; gap: 6px; }
  .chart-close { background: none; border: none; color: var(--muted); cursor: pointer; font-size: 12px; padding: 0 2px; }
  .chart-close:hover { color: var(--crimson); }
  .chart-cards { display: flex; gap: 14px; flex-wrap: wrap; }
  .chart-card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 10px;
                text-align: center; width: 112px; }
  /* Headline totals (Overall Result, VIN Result) read bigger than their
     per-shift breakdowns, so the "main" number is visually distinct from
     the supporting detail underneath it. */
  .chart-card.chart-card-lg { width: 132px; padding: 14px; }
  .chart-card.chart-card-lg .chart-label { font-size: 13px; }
  .chart-card.chart-card-lg .chart-meta { font-size: 11px; }
  .chart-card.chart-card-sm { width: 84px; padding: 6px; }
  .chart-card.chart-card-sm .chart-label { font-size: 10px; }
  .chart-card.chart-card-sm .chart-meta { font-size: 9px; }
  .chart-card.clickable-chart { cursor: pointer; transition: box-shadow 0.15s, border-color 0.15s; }
  .chart-card.clickable-chart:hover { border-color: var(--crimson); box-shadow: 0 2px 8px rgba(220,20,60,0.15); }
  .chart-card .chart-label { font-size: 11px; font-weight: 700; margin-top: 4px; white-space: nowrap;
                              overflow: hidden; text-overflow: ellipsis; }
  .chart-card .chart-meta { font-size: 10px; color: var(--muted); margin-top: 2px; }
  .chart-note { font-size: 12px; color: var(--muted); font-style: italic; max-width: 280px; }
  .chart-hidden-bar { font-size: 11px; color: var(--muted); margin: 8px 0; display: flex; align-items: center; gap: 10px; }
  .chart-hidden-bar b { color: var(--text); }

  .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; overflow: hidden; }
  /* The data table has grown a Variant column alongside VIN/Model Code/
     Model Name -- too many nowrap columns for most screens to show at once
     even before that. .card's own overflow:hidden clips the rest of the
     row instead of scrolling it, so the table gets its own scroll
     container here rather than relying on the card's.

     Capped at a viewport-relative height (with its own vertical scroll)
     rather than left to grow with however many rows there are -- an
     uncapped table put its horizontal scrollbar at the very bottom of
     potentially hundreds of rows, so reaching it meant scrolling all the
     way down first. This keeps the horizontal scrollbar always within
     reach near the top of the page, and the header sticky so column
     names stay visible while scrolling down through rows. */
  .table-scroll { overflow: auto; max-height: calc(100vh - 260px); }
  table.data-table { width: 100%; min-width: 900px; border-collapse: collapse; font-size: 13px; }
  table.data-table thead th { background: #fafafc; border-bottom: 2px solid var(--border);
                               padding: 10px; text-align: left; white-space: nowrap;
                               position: sticky; top: 0; z-index: 1; }
  table.data-table td { padding: 8px 10px; border-bottom: 1px solid var(--border); white-space: nowrap; }
  tr.group-row { cursor: pointer; }
  tr.group-row:hover { background: #fbfbfd; }
  tr.group-row .chevron { display: inline-block; transition: transform 0.15s; color: var(--muted); }
  tr.group-row.expanded .chevron { transform: rotate(90deg); }
  tr.detail-row { display: none; background: #fafafc; }
  tr.detail-row.open { display: table-row; }
  tr.detail-row td { padding: 10px 10px 14px 34px !important; }
  table.mini-table { width: 100%; border-collapse: collapse; font-size: 11px; }
  table.mini-table th { text-align: left; padding: 4px 8px; color: var(--muted); font-weight: 600;
                         border-bottom: 1px solid var(--border); }
  table.mini-table td { padding: 5px 8px; border-bottom: 1px solid #f0f0f3; }
  .rescan-badge { display:inline-block; font-size:10px; font-weight:700; padding:1px 6px; margin-left:4px; border-radius:8px; background:#fff3cd; color:#8a6100; border:1px solid #f0d98a; white-space:nowrap; }
  .rescan-badge.final { background:#d4edda; color:#1e6b34; border-color:#a8d5b5; }
  .task-count-ok, .badge-ok { color: var(--green); font-weight: 700; }
  .task-count-fail, .badge-fail { color: var(--crimson-dark); font-weight: 700; }
  .img-link { color: var(--crimson); cursor: pointer; text-decoration: underline; font-size: 11px;
              background: none; border: none; padding: 0; }
  .img-link:disabled { color: var(--muted); text-decoration: none; cursor: default; }
  .muted { color: var(--muted); font-size: 12px; }
  .empty { padding: 40px; text-align: center; color: var(--muted); }

  .lightbox { position: fixed; inset: 0; background: rgba(10,12,18,0.85); display: none;
              align-items: center; justify-content: center; z-index: 70; }
  .lightbox.open { display: flex; }
  .lightbox img { max-width: 90vw; max-height: 85vh; border-radius: 8px; }
  .lightbox .lb-close { position: absolute; top: 20px; right: 28px; color: #fff; font-size: 28px;
                          cursor: pointer; background: none; border: none; }

  /* App list -- the only landing view now: status, then app name + stats,
     then a "View Data" button. Nothing about individual devices here --
     the table's own Device column is what tells you which phone a row
     came from.

     Fixed-shape cards in a responsive grid rather than full-width rows --
     a full-width row stretches its few pieces of content across the whole
     window on a wide screen, leaving large dead gaps between them. A grid
     of fixed-size cards keeps each card's content close together and just
     reflows into more/fewer columns as the window resizes. */
  .apps-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 14px; }
  /* A quick highlight fade on every refresh (auto or manual) so an update
     is visibly noticeable instead of numbers silently changing underneath
     you -- restarted each time by toggling this class off and back on. */
  .apps-grid.flash-update, #appsList.flash-update { animation: appsFlash 0.9s ease-out; }
  /* Line tabs (All apps / STCF line / New TCF line) and the section headers on "All apps" */
  .line-tabs { display: flex; flex-wrap: wrap; gap: 8px; margin: 0 0 14px; }
  .line-tab { display: flex; align-items: center; gap: 8px; padding: 8px 16px; border-radius: 999px;
              border: 1px solid var(--border); background: #fff; color: var(--text);
              font-size: 13px; font-weight: 600; cursor: pointer; }
  .line-tab:hover { background: #fafafc; }
  .line-tab.active { background: var(--crimson); border-color: var(--crimson); color: #fff; }
  .line-tab .line-count { font-size: 11px; font-weight: 700; border-radius: 999px; padding: 1px 8px;
                          background: #eef0f4; color: #3d4452; }
  .line-tab.active .line-count { background: rgba(255,255,255,0.25); color: #fff; }
  .line-section { margin-bottom: 22px; }
  .line-head { display: flex; align-items: center; gap: 10px; padding: 10px 14px; margin-bottom: 12px;
               background: var(--card); border: 1px solid var(--border); border-left: 6px solid var(--muted);
               border-radius: 10px; }
  .line-head h3 { margin: 0; font-size: 15px; }
  @keyframes appsFlash {
    0% { background: rgba(220,20,60,0.08); border-radius: 12px; }
    100% { background: transparent; }
  }
  .app-card { display: flex; flex-direction: column; gap: 10px; padding: 16px; border: 1px solid var(--border);
              border-radius: 12px; background: var(--card); box-shadow: 0 1px 3px rgba(0,0,0,0.04); }
  .app-card .a-status { display: flex; align-items: center; gap: 6px; }
  .app-card .status-sub { margin-left: 4px; }
  .app-card .a-name { font-weight: 700; font-size: 15px; line-height: 1.25; }
  .app-card .a-meta { font-size: 11px; color: var(--muted); margin-top: 2px; }
  .app-card .a-stats { display: flex; gap: 22px; font-size: 11px; color: var(--muted);
                        border-top: 1px solid var(--border); margin-top: 2px; padding-top: 10px; }
  .app-card .a-stats b { display: block; font-size: 15px; color: var(--text); }
  .app-card button.primary { width: 100%; }

  /* Data view header -- matches receiver.py's viewer-page header (Back
     button + title + download actions) instead of a toolbar bolted onto
     the app-shell layout. */
  .data-header { display: flex; align-items: center; gap: 16px; margin-bottom: 16px; }
  .data-header h2 { margin: 0; font-size: 17px; }
  .data-header p { margin: 2px 0 0; font-size: 12px; color: var(--muted); }

  /* Logo loader shown while a data fetch is in flight, in place of a
     generic spinner -- the actual app logo (same asset as the header),
     centered dead-center on screen and pulsing gently while data loads. */
  .eye-loader-overlay { display: none; position: fixed; inset: 0; align-items: center;
                         justify-content: center; flex-direction: column; gap: 16px;
                         background: var(--bg); z-index: 50; }
  .eye-loader-overlay.show { display: flex; }
  .eye-loader-overlay .msg { font-size: 13px; color: var(--muted); font-weight: 600; }
  .eye-loader-overlay img { width: 240px; height: auto; display: block;
                             animation: logoPulse 1.7s ease-in-out infinite; }
  @keyframes logoPulse {
    0%, 100% { opacity: 1; transform: scale(1); }
    50% { opacity: 0.45; transform: scale(0.97); }
  }
</style>
</head>
<body>
<header>
  <img src="data:image/png;base64,__LOGO_B64__" alt="logo">
  <div class="titles">
    <span class="app-plate plate-view">Viewer</span>
    <p>Read-only. View inspections and download Excel.</p>
  </div>
  <div class="spacer"></div>
  <button class="gear-btn" id="gearBtn" title="Downloads &amp; reports" onclick="openGear()">&#9881;</button>
  <a href="/logout">Log out</a>
</header>
<div id="gearModal" class="gear-overlay" style="display:none;" onclick="if(event.target===this)closeGear()">
  <div class="gear-box">
    <div style="display:flex;align-items:center;margin-bottom:12px;">
      <h3 style="margin:0;flex:1;">&#9881; Downloads &amp; Reports</h3>
      <button class="secondary" onclick="closeGear()">&#10005;</button>
    </div>
    <div class="gear-section">
      <b>Download Excel</b>
      <label>App <select id="gApp"><option value="">All apps</option></select></label>
      <label>Year <select id="gYear"><option value="">All</option></select></label>
      <label>Month <select id="gMonth"><option value="">All</option>
        <option value="01">Jan</option><option value="02">Feb</option><option value="03">Mar</option><option value="04">Apr</option>
        <option value="05">May</option><option value="06">Jun</option><option value="07">Jul</option><option value="08">Aug</option>
        <option value="09">Sep</option><option value="10">Oct</option><option value="11">Nov</option><option value="12">Dec</option></select></label>
      <button class="btn-back" onclick="gearDownload()">Download Excel</button>
      <span class="muted" style="font-size:11px;">Year All = everything. Pick a year for the whole year, add a month for just that month.</span>
    </div>
    <div class="gear-section">
      <b>Generate Report</b>
      <span class="muted" style="font-size:12px;">All apps: storage, total / unique / duplicate VINs, pass-fail by day, shift and month, drive space.</span>
      <button class="btn-back" onclick="window.location='/download/report'">&#128202; Generate Report</button>
    </div>
    <div class="gear-section">
      <b>Daily Summary Report</b>
      <span class="muted" style="font-size:12px;">Summary tab (All / Shift A / B / C: Total, OK, NOT OK per app) with pie charts, then one tab per app with its NOK VINs. Shift C counts with the day before.</span>
      <label>Day <input type="date" id="gDay"></label>
      <button class="btn-back" onclick="gearDailyReport()">&#128202; Download Daily Summary</button>
    </div>
  </div>
</div>
<main>
  <div id="appsListView">
    <div class="toolbar">
      <h2 style="margin:0;">Apps</h2>
      <span style="flex:1"></span>
      <span class="muted" id="appsUpdatedAt" style="font-size:11px;"></span>
      <button class="secondary" onclick="loadApps()">Refresh</button>
    </div>
    <p class="muted" id="offlineNote" style="margin:-6px 0 14px; display:none;">Offline: WiFi dropped, phone's off, or the app isn't open — nothing wrong on the receiving PC.</p>
    <div id="lineTabs" class="line-tabs"></div>
    <div id="appsList"><div class="empty">Loading...</div></div>
  </div>

  <div id="dataView" style="display:none;">
  <div class="data-header">
    <button class="btn-back" onclick="closeDataViewer()">&larr; Back</button>
    <div>
      <h2 id="dataViewTitle">App Data</h2>
      <p id="dataViewSubtitle"></p>
    </div>
    <span style="flex:1"></span>
    <select id="dlYear"></select>
    <select id="dlMonth">
      <option value="01">Jan</option><option value="02">Feb</option><option value="03">Mar</option>
      <option value="04">Apr</option><option value="05">May</option><option value="06">Jun</option>
      <option value="07">Jul</option><option value="08">Aug</option><option value="09">Sep</option>
      <option value="10">Oct</option><option value="11">Nov</option><option value="12">Dec</option>
    </select>
    <button class="secondary" id="downloadMonthBtn">Download Month</button>
    <button class="secondary" id="downloadFullBtn">Download Full Excel</button>
    <button class="primary" id="downloadFilteredBtn">Download Filtered Excel</button>
  </div>
  <div class="data-header" id="negDatasetRow" style="border-top:1px dashed var(--border); padding-top:10px;">
    <span class="muted" style="font-size:12px;">NOT OK training dataset:</span>
    <select id="negTask" title="Leave as All Tasks to download everything for this app">
      <option value="">All Tasks</option>
    </select>
    <input id="negSince" type="date" title="Only images captured on/after this date">
    <span class="muted" style="font-size:12px;">to</span>
    <input id="negUntil" type="date" title="Only images captured on/before this date">
    <button class="secondary" id="negClearRange" title="Clear the date range">Clear Dates</button>
    <span style="flex:1"></span>
    <button class="secondary" id="downloadNegBtn">Download ZIP</button>
  </div>
  <div id="sizeWarnBanner" style="display:none;"></div>
  <div id="truncatedBanner" style="display:none;"></div>
  <div id="rangeBanner" style="display:none;"></div>
  <div id="eyeLoader" class="eye-loader-overlay"><img src="data:image/png;base64,__LOGO_B64__" alt="loading"><div class="msg">Loading data...</div></div>

  <div id="dataContent">
  <div class="filters">
    <input id="fVin" placeholder="Filter VIN..." oninput="renderTable()">
    <input id="fModel" placeholder="Filter Model Code..." oninput="renderTable()">
    <input id="fModelName" placeholder="Filter Model Name..." oninput="renderTable()">
    <input id="fModelVariant" placeholder="Filter Variant..." oninput="renderTable()">
    <input id="fDate" type="date" title="Pick a date to load that day's data (today + yesterday load by default)" onchange="onDateFilterChange()">
    <button class="secondary" onclick="showRecentData()" title="Back to today + yesterday">Show Recent</button>
    <select id="fYear" onchange="renderTable()"><option value="">All Years</option></select>
    <select id="fMonth" onchange="renderTable()">
      <option value="">All Months</option>
      <option value="01">Jan</option><option value="02">Feb</option><option value="03">Mar</option>
      <option value="04">Apr</option><option value="05">May</option><option value="06">Jun</option>
      <option value="07">Jul</option><option value="08">Aug</option><option value="09">Sep</option>
      <option value="10">Oct</option><option value="11">Nov</option><option value="12">Dec</option>
    </select>
    <select id="fShift" onchange="renderTable()">
      <option value="">All Shifts</option>
      <option value="A">Shift A</option><option value="B">Shift B</option><option value="C">Shift C</option>
    </select>
    <input id="fTask" placeholder="Filter Task..." oninput="renderTable()">
    <input id="fClass" placeholder="Filter Detected..." oninput="renderTable()">
    <select id="fResult" onchange="renderTable()">
      <option value="">All Results</option>
      <option value="OK">OK</option>
      <option value="NOT OK">NOT OK</option>
    </select>
    <input id="fBatch" placeholder="Filter Send/Batch..." oninput="renderTable()">
    <select id="fDevice" onchange="renderTable()">
      <option value="">All Devices</option>
    </select>
    <button class="secondary" onclick="clearFilters()">Clear Filters</button>
    <div class="filter-count" id="filterCount"></div>
  </div>

  <div class="charts-panel" id="chartsPanel"></div>

  <div class="card">
    <div class="table-scroll">
    <table class="data-table">
      <thead>
        <tr>
          <th></th><th>VIN</th><th>Model Code</th><th>Model Name</th><th>Variant</th><th>Date</th><th>Time</th>
          <th>Shift</th><th>Tasks</th><th>Result</th><th>Batch</th><th>Device</th>
        </tr>
      </thead>
      <tbody id="viewerRows"></tbody>
    </table>
    </div>
  </div>
  </div>
  </div>
</main>

<div class="lightbox" id="lightbox" onclick="closeLightbox()">
  <button class="lb-close" onclick="closeLightbox()">&#10005;</button>
  <img id="lightboxImg" src="" alt="Inspection image">
</div>

<script>
let apps = [];
let viewerRows = [];
let currentDevice = '', currentAppName = '';
let currentAppTotalBytes = 0;
// Past this, "Download Full Excel" gets a heads-up nudging people toward
// "Download Month" instead -- a data-heavy app's full history export can
// itself become the same slow-download problem in a different shape.
const FULL_DOWNLOAD_WARN_BYTES = 50 * 1024 * 1024;

// Landing view: just the app list (name, device count, sends, size, a "View
// Data" button) -- same shape as receiver.py's own Apps tab. No device
// picker, no per-device browsing here; the table's own Device column is
// what tells you which phone a row came from.
let appsLastUpdatedAt = null;

async function loadApps() {
  try {
    const res = await fetch('/api/apps');
    if (res.status === 401) { window.location = '/login'; return; }
    apps = await res.json();
    renderApps();
    appsLastUpdatedAt = new Date();
    updateAppsUpdatedLabel();
    // A brief flash on the grid so a refresh is visibly noticeable instead
    // of numbers silently changing underneath you -- restart the CSS
    // animation each time by removing then re-adding the class on the
    // next frame.
    const grid = document.getElementById('appsList');
    grid.classList.remove('flash-update');
    void grid.offsetWidth; // force reflow so the animation can restart
    grid.classList.add('flash-update');
  } catch (e) {
    document.getElementById('appsList').innerHTML = '<div class="empty">Could not load apps.</div>';
  }
  scheduleAppsRefresh();
}

function updateAppsUpdatedLabel() {
  const el = document.getElementById('appsUpdatedAt');
  if (el && appsLastUpdatedAt) el.textContent = `Updated ${timeAgo(appsLastUpdatedAt)}`;
}
setInterval(updateAppsUpdatedLabel, 5000);

function renderApps() {
  const el = document.getElementById('appsList');
  const offlineNote = document.getElementById('offlineNote');
  if (!apps.length) {
    el.innerHTML = '<div class="empty">No data received yet.</div>';
    offlineNote.style.display = 'none';
    return;
  }
  // Resolve online/offline once per app up front (instead of inline inside
  // the render map) so the "what does Offline mean" note below can check
  // whether it's actually relevant right now, instead of always showing.
  const withStatus = apps.map(a => {
    let online, statusSub;
    if (a.lastHeartbeatAtMs) {
      // A real liveness signal (the phone pings every ~45s while its app
      // is open, independent of actual data uploads) -- so a much tighter
      // threshold than the old "last data received" heuristic is safe,
      // and correctly tells "connected, nothing new to send" apart from
      // "actually dropped off WiFi a while ago".
      const hbDate = new Date(a.lastHeartbeatAtMs);
      const minsAgo = (Date.now() - a.lastHeartbeatAtMs) / 60000;
      online = minsAgo <= HEARTBEAT_ONLINE_THRESHOLD_MINUTES;
      statusSub = online ? `active ${timeAgo(hbDate)}` : `last seen ${timeAgo(hbDate)}`;
    } else {
      // No heartbeat data yet -- either an older app build that predates
      // this feature, or it just hasn't pinged since the viewer started.
      // Fall back to the coarser "last data received" heuristic so status
      // still degrades gracefully instead of showing nothing.
      const lastTs = parseBatchTimestamp(a.lastReceivedAt);
      const minsAgo = lastTs ? (Date.now() - lastTs.getTime()) / 60000 : Infinity;
      online = minsAgo <= APP_ONLINE_THRESHOLD_MINUTES;
      statusSub = lastTs ? `last send ${timeAgo(lastTs)}` : 'no data yet';
    }
    return { app: a, online, statusSub };
  });

  offlineNote.style.display = withStatus.some(s => !s.online) ? 'block' : 'none';

  // Same card as before; only the grouping below is new.
  const cardHtml = ({ app: a, online, statusSub }) => {
    const statusText = online ? 'Online' : 'Offline';
    return `
    <div class="app-card">
      <div class="a-status">
        <span class="status-dot ${online ? 'online' : 'offline'}"></span>
        <span class="status-label ${online ? 'online' : 'offline'}">${statusText}</span><span class="status-sub">${statusSub}</span>
      </div>
      <div>
        <div class="a-name">${a.displayName || a.appName}</div>
        <div class="a-meta">${a.deviceCount} device${a.deviceCount === 1 ? '' : 's'} paired</div>
      </div>
      <div class="a-stats">
        <div><b>${a.batchCount}</b>sends</div>
        <div><b>${fmtBytes(a.totalBytes)}</b>size</div>
      </div>
      <button class="primary" onclick="openAppDataViewer('${a.appNameSafe.replace(/'/g, "\\'")}', '${a.appName.replace(/'/g, "\\'")}', '${(a.displayName || a.appName).replace(/'/g, "\\'")}')">View Data</button>
    </div>
  `;
  };

  renderLineTabs(withStatus);
  const tab = getLineTab();
  if (tab !== 'all') {
    const list = withStatus.filter(x => lineOfApp(x.app) === tab);
    el.innerHTML = list.length
      ? `<div class="apps-grid">${list.map(cardHtml).join('')}</div>`
      : '<div class="empty">No apps in this line yet.</div>';
    return;
  }
  // "All apps": one section per line, same cards inside each
  el.innerHTML = APP_LINES.map(l => {
    const list = withStatus.filter(x => lineOfApp(x.app) === l.id);
    if (!list.length) return '';
    const onlineCount = list.filter(x => x.online).length;
    return `<div class="line-section">
      <div class="line-head" style="border-left-color:${l.color}"><h3>${l.title}</h3>
        <span class="muted">${list.length} app${list.length === 1 ? '' : 's'}, ${onlineCount} online</span></div>
      <div class="apps-grid">${list.map(cardHtml).join('')}</div></div>`;
  }).join('');
}

// ── Lines: an app whose name STARTS with "STCF" or "New TCF" goes to that line; any other
// name goes to "Other apps" so nothing is hidden. Spaces, "_" and "-" count the same and
// capital letters do not matter ("New_TCF_Door", "new-tcf door" and "New TCF Door" are the same).
const APP_LINES = [
  { id: 'stcf', title: 'STCF line', color: '#DC143C' },
  { id: 'new', title: 'New TCF line', color: '#1b5fa8' },
  { id: 'other', title: 'Other apps', color: '#6b7280' },
];
function normalizeLineName(name) {
  return String(name || '').toLowerCase().replace(/[ _-]+/g, ' ').trim();
}
function lineOfApp(a) {
  // the name shown in the viewer first, then the real app name
  for (const n of [a.displayName, a.appName]) {
    const t = normalizeLineName(n);
    if (t.startsWith('new tcf')) return 'new';
    if (t.startsWith('stcf')) return 'stcf';
  }
  return 'other';
}
function getLineTab() {
  let t = 'all';
  try { t = localStorage.getItem('viewerLineTab') || 'all'; } catch (e) {}
  return (t === 'all' || APP_LINES.some(l => l.id === t)) ? t : 'all';
}
function setLineTab(t) {
  try { localStorage.setItem('viewerLineTab', t); } catch (e) {}
  renderApps();
}
function renderLineTabs(withStatus) {
  const tabs = [{ id: 'all', title: 'All apps' }, ...APP_LINES.filter(l => l.id !== 'other' || withStatus.some(x => lineOfApp(x.app) === 'other'))];
  const cur = getLineTab();
  document.getElementById('lineTabs').innerHTML = tabs.map(t => {
    const n = t.id === 'all' ? withStatus.length : withStatus.filter(x => lineOfApp(x.app) === t.id).length;
    return `<button class="line-tab${cur === t.id ? ' active' : ''}" onclick="setLineTab('${t.id}')">${t.title}<span class="line-count">${n}</span></button>`;
  }).join('');
}

// Auto-refresh so an app's status flips to Offline on its own once 15
// minutes pass, without requiring a manual "Refresh" click.
let appsRefreshTimer = null;
function scheduleAppsRefresh() {
  clearTimeout(appsRefreshTimer);
  appsRefreshTimer = setTimeout(() => {
    if (document.getElementById('appsListView').style.display !== 'none') loadApps();
  }, 30000);
}

// Bumped on every openAppDataViewer call so a slow, superseded fetch can
// tell it's no longer the latest request and drop its response instead of
// overwriting the screen with stale data from an app the user already
// clicked away from (this is what caused the "old data" flashes -- two
// fetches in flight, and whichever happened to resolve last used to win
// regardless of which one the user actually asked for last).
let dataRequestSeq = 0;

// Local (not UTC) YYYY-MM-DD, matching the format row.date already comes
// in as (see shiftGroupDate below) and what <input type="date"> uses.
function localISO(d) { return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; }
function todayISO() { return localISO(new Date()); }
function yesterdayISO() { const d = new Date(); d.setDate(d.getDate() - 1); return localISO(d); }
function nextDayISO(dateStr) {
  const [y, m, d] = dateStr.split('-').map(Number);
  const dt = new Date(y, m - 1, d);
  dt.setDate(dt.getDate() + 1);
  return localISO(dt);
}

function populateDownloadMonthYears() {
  const now = new Date();
  const sel = document.getElementById('dlYear');
  const thisYear = now.getFullYear();
  const years = [thisYear, thisYear - 1, thisYear - 2, thisYear - 3, thisYear - 4];
  sel.innerHTML = years.map(y => `<option value="${y}">${y}</option>`).join('');
  sel.value = String(thisYear);
  document.getElementById('dlMonth').value = String(now.getMonth() + 1).padStart(2, '0');
}

async function openAppDataViewer(appNameSafe, appNameDisplay, shownName) {
  currentDevice = 'AllDevices';
  currentAppName = appNameDisplay;
  currentAppTotalBytes = (apps.find(a => a.appName === appNameDisplay) || {}).totalBytes || 0;
  document.getElementById('appsListView').style.display = 'none';
  document.getElementById('dataView').style.display = '';
  document.getElementById('dataViewTitle').textContent = shownName || appNameDisplay;
  document.getElementById('fDate').value = '';
  populateDownloadMonthYears();
  populateNegDatasetTasks(appNameDisplay);
  const warnBanner = document.getElementById('sizeWarnBanner');
  if (currentAppTotalBytes > FULL_DOWNLOAD_WARN_BYTES) {
    warnBanner.style.display = 'block';
    warnBanner.textContent = `This app has ${fmtBytes(currentAppTotalBytes)} of data -- "Download Full Excel" may take a while. Prefer "Download Month" for a specific month where possible.`;
  } else {
    warnBanner.style.display = 'none';
  }
  // Landing view only pulls today + yesterday -- fast regardless of how
  // much history the app has piled up. Pick an older date (below) to load
  // that day specifically; "Show Recent" comes back to this.
  await loadAppData(yesterdayISO(), todayISO(), 'today and yesterday');
}

// [startDate, endDate] are "YYYY-MM-DD", inclusive, or '' for "no bound"
// (used by onDateFilterChange's "load everything up to this date" case is
// intentionally not offered -- every load here is bounded on both ends so
// a single date pick can never silently re-trigger a full-history fetch).
async function loadAppData(startDate, endDate, rangeLabel) {
  const seq = ++dataRequestSeq;
  pinnedDay = null;
  document.getElementById('dataViewSubtitle').textContent = 'Loading...';
  document.getElementById('viewerRows').innerHTML = '';
  document.getElementById('truncatedBanner').style.display = 'none';
  document.getElementById('dataContent').style.visibility = 'hidden';
  document.getElementById('eyeLoader').classList.add('show');
  let res, data;
  try {
    res = await fetch('/api/app-data?' + new URLSearchParams({ appName: currentAppName, startDate, endDate }));
    if (res.status === 401) { window.location = '/login'; return; }
    data = await res.json();
  } finally {
    if (seq === dataRequestSeq) document.getElementById('eyeLoader').classList.remove('show');
  }
  if (seq !== dataRequestSeq) return; // a newer request superseded this one while it was in flight
  document.getElementById('dataContent').style.visibility = '';
  viewerRows = data.rows;
  document.getElementById('dataViewSubtitle').textContent =
    `${viewerRows.length.toLocaleString()} task result(s) merged across every device paired under this app`;
  const truncBanner = document.getElementById('truncatedBanner');
  if (data.truncated) {
    truncBanner.style.display = 'block';
    truncBanner.textContent = `Showing the newest ${data.rows.length.toLocaleString()} of ${data.totalCount.toLocaleString()} total rows in this range -- narrow the filters, or download the full/monthly Excel below to get everything.`;
  } else {
    truncBanner.style.display = 'none';
  }
  const rangeBanner = document.getElementById('rangeBanner');
  rangeBanner.style.display = 'block';
  rangeBanner.textContent = `Showing ${rangeLabel} (${viewerRows.length.toLocaleString()} row(s)). Pick a date above to load an older day, or "Show Recent" to come back.`;
  populateYearOptions();
  clearFilters();
}

function onDateFilterChange() {
  const picked = document.getElementById('fDate').value;
  if (!picked) { showRecentData(); return; }
  // Shift C (00:00-07:00) is the tail end of the shift that started with
  // the previous day's A/B, but its rows carry *that next* calendar date
  // (a 2am scan is stored as tomorrow's date) -- fetching only [picked,
  // picked] would silently exclude that entire shift, since the server
  // filters on the row's real, unmodified date. Widening the fetch one
  // day forward gets those rows in; the fDate filter below (which already
  // matches on shiftGroupDate, not raw date) narrows the *displayed* rows
  // back down to exactly this shift-day, so Shift C shows up under the
  // day it belongs to instead of vanishing.
  loadAppData(picked, nextDayISO(picked), `${picked}`);
}

function showRecentData() {
  document.getElementById('fDate').value = '';
  loadAppData(yesterdayISO(), todayISO(), 'today and yesterday');
}

function closeDataViewer() {
  document.getElementById('dataView').style.display = 'none';
  document.getElementById('appsListView').style.display = '';
  // The 30s auto-refresh loop pauses itself while this view (or any other
  // non-Apps view) is showing -- see scheduleAppsRefresh -- and nothing
  // else restarts it, so without this the Apps list would sit frozen on
  // whatever it last showed until a full page reload. Refreshing right
  // away both shows current data immediately and kicks the loop going
  // again.
  loadApps();
}

function fmtBytes(n) {
  if (!n) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return n.toFixed(i === 0 ? 0 : 1) + ' ' + units[i];
}

// Apps tab: per-app "is any device under it actually still sending data"
// status, so a dropped WiFi connection shows up as "Offline" instead of
// silently looking like no new inspections happened.
//
// Preferred signal: the phone's heartbeat ping (every ~45s while its app
// is open and paired -- see receiver.py's /heartbeat), which is a real
// liveness check independent of data uploads, so a much tighter threshold
// is safe -- two missed pings, not "could be up to 15 minutes stale".
const HEARTBEAT_ONLINE_THRESHOLD_MINUTES = 2;
// Fallback when no heartbeat data exists yet (an older app build, or it
// simply hasn't pinged since this viewer started) -- based on how long
// it's been since the app's last data batch arrived instead, a much
// coarser signal since a connected phone can go a while between sends.
const APP_ONLINE_THRESHOLD_MINUTES = 15;

// Batch folder names are "YYYYMMDD_HHMMSS" (server local receive time).
function parseBatchTimestamp(name) {
  if (!name || name.length < 15) return null;
  const y = +name.slice(0, 4), mo = +name.slice(4, 6) - 1, d = +name.slice(6, 8);
  const h = +name.slice(9, 11), mi = +name.slice(11, 13), s = +name.slice(13, 15);
  const dt = new Date(y, mo, d, h, mi, s);
  return isNaN(dt.getTime()) ? null : dt;
}

function timeAgo(date) {
  if (!date) return 'no data received yet';
  const secs = Math.floor((Date.now() - date.getTime()) / 1000);
  if (secs < 5) return 'just now';
  if (secs < 60) return secs + 's ago';
  const mins = Math.floor(secs / 60);
  if (mins < 60) return mins + 'm ago';
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return hrs + 'h ago';
  return Math.floor(hrs / 24) + 'd ago';
}

function populateYearOptions() {
  const years = [...new Set(viewerRows.map(r => (r.date || '').slice(0, 4)).filter(Boolean))].sort().reverse();
  const sel = document.getElementById('fYear');
  const current = sel.value;
  sel.innerHTML = '<option value="">All Years</option>' + years.map(y => `<option value="${y}">${y}</option>`).join('');
  sel.value = current;

  // Device dropdown: only meaningfully different from "All Devices" in the
  // merged Apps view, but harmless (a single option) in the per-device
  // Devices view too -- so it's always populated the same way.
  const devices = [...new Set(viewerRows.map(r => r.device).filter(Boolean))].sort();
  const deviceSel = document.getElementById('fDevice');
  const currentDeviceFilter = deviceSel.value;
  deviceSel.innerHTML = '<option value="">All Devices</option>' + devices.map(d => `<option value="${d}">${d}</option>`).join('');
  deviceSel.value = devices.includes(currentDeviceFilter) ? currentDeviceFilter : '';
}

function clearFilters() {
  // fDate is deliberately left alone here -- it doubles as "which day is
  // currently loaded" (see loadAppData/onDateFilterChange), so clearing
  // filters after a date-scoped load shouldn't blank out what's showing.
  ['fVin','fModel','fModelName','fModelVariant','fTask','fClass','fBatch'].forEach(id => document.getElementById(id).value = '');
  ['fYear','fMonth','fShift','fResult','fDevice'].forEach(id => document.getElementById(id).value = '');
  pinnedDay = null;
  renderTable();
}

// ── Filtering (client-side, mirrors receiver.py's own dashboard so every
//    filter reacts instantly against the rows already fetched) ──────────
// Date/Shift Date columns always show the row's real, unmodified date --
// but for grouping/filtering "by day", Shift C (00:00-07:00) is really the
// tail end of the previous day's shift (which started with that day's A/B),
// so it's counted against the previous day here without changing anything
// that's actually displayed or stored.
function shiftGroupDate(row) {
  // Only the part of a night shift that is after midnight moves to the day before. Shift times
  // differ per plant, so this looks at the clock time too (C may start before midnight).
  const t = row.time || '';
  const afterMidnight = (row.shift === 'C' && t < '12:00') || (row.shift === 'B' && t < '05:00');
  if (!afterMidnight || !row.date) return row.date;
  const [y, m, d] = row.date.split('-').map(Number);
  if (!y || !m || !d) return row.date;
  const dt = new Date(y, m - 1, d);
  dt.setDate(dt.getDate() - 1);
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
}

function getFilteredRows() {
  const vin = document.getElementById('fVin').value.toLowerCase();
  const model = document.getElementById('fModel').value.toLowerCase();
  const modelName = document.getElementById('fModelName').value.toLowerCase();
  const modelVariant = document.getElementById('fModelVariant').value.toLowerCase();
  const date = document.getElementById('fDate').value;
  const year = document.getElementById('fYear').value;
  const month = document.getElementById('fMonth').value;
  const shift = document.getElementById('fShift').value;
  const task = document.getElementById('fTask').value.toLowerCase();
  const cls = document.getElementById('fClass').value.toLowerCase();
  const result = document.getElementById('fResult').value;
  const batch = document.getElementById('fBatch').value.toLowerCase();
  const device = document.getElementById('fDevice').value;

  return viewerRows.filter(row => {
    const rowGroupDate = shiftGroupDate(row) || '';
    const rowYear = rowGroupDate.slice(0, 4);
    const rowMonth = rowGroupDate.slice(5, 7);
    return (!vin || (row.vin || '').toLowerCase().includes(vin)) &&
      (!model || (row.modelCode || '').toLowerCase().includes(model)) &&
      (!modelName || (row.modelName || '').toLowerCase().includes(modelName)) &&
      (!modelVariant || (row.modelVariant || '').toLowerCase().includes(modelVariant)) &&
      (!date || shiftGroupDate(row) === date) &&
      (!year || rowYear === year) &&
      (!month || rowMonth === month) &&
      (!pinnedDay || shiftGroupDate(row) === pinnedDay) &&
      (!shift || row.shift === shift) &&
      (!task || (row.taskName || '').toLowerCase().includes(task)) &&
      (!cls || (row.className || '').toLowerCase().includes(cls)) &&
      (!result || row.result === result) &&
      (!batch || (row.batch || '').toLowerCase().includes(batch)) &&
      (!device || row.device === device);
  });
}

// One row per VIN scan (inspection), tasks nested underneath -- matches
// receiver.py's grouping so a multi-task VIN shows as one expandable row.
function groupRowsByInspection(rows) {
  const groups = {}; const order = [];
  rows.forEach(r => {
    const key = `${r.batch}|${r.inspectionId ?? ''}|${r.vin}|${r.date}|${r.time}`;
    if (!groups[key]) {
      groups[key] = { key, vin: r.vin, modelCode: r.modelCode, modelName: r.modelName, modelVariant: r.modelVariant,
                      date: r.date, time: r.time, shift: r.shift, shiftDate: r.shiftDate, batch: r.batch, device: r.device,
                      scanNo: r.scanNo || 0, scanCount: r.scanCount || 1, isFinal: !!r.isFinal, tasks: [] };
      order.push(key);
    }
    groups[key].tasks.push(r);
  });
  return order.map(k => groups[k]);
}

const _expandedGroups = new Set();
function toggleGroup(key) {
  if (_expandedGroups.has(key)) _expandedGroups.delete(key); else _expandedGroups.add(key);
  renderTable();
}

// "Rescan 2" on every scan after a VIN's first, plus "Final" on the latest of
// a VIN that was scanned more than once. The first scan has no label.
function rescanBadge(g) {
  if (!g.scanCount || g.scanCount < 2) return '';
  let out = '';
  if (g.scanNo > 0) out += ` <span class="rescan-badge">Rescan ${g.scanNo}</span>`;
  if (g.isFinal) out += ' <span class="rescan-badge final">Final</span>';
  return out;
}

function escapeAttr(s) { return String(s).replace(/&/g, '&amp;').replace(/"/g, '&quot;'); }

function renderTable() {
  const filtered = getFilteredRows();
  document.getElementById('filterCount').textContent = `${filtered.length} of ${viewerRows.length} row(s)`;
  renderCharts(filtered);

  const tbody = document.getElementById('viewerRows');
  if (!filtered.length) {
    tbody.innerHTML = '<tr><td colspan="12" class="empty">No rows match these filters.</td></tr>';
    return;
  }

  const groups = groupRowsByInspection(filtered);
  tbody.innerHTML = groups.map(g => {
    const okCount = g.tasks.filter(t => t.result === 'OK').length;
    const failCount = g.tasks.length - okCount;
    const expanded = _expandedGroups.has(g.key);
    const taskSummary = g.tasks.length === 1
      ? `<span class="${okCount ? 'task-count-ok' : 'task-count-fail'}">${g.tasks[0].result}</span>`
      : `<span class="task-count-ok">${okCount} OK</span>${failCount ? ` / <span class="task-count-fail">${failCount} NOT OK</span>` : ''} (${g.tasks.length} tasks)`;
    const vinResult = failCount === 0 ? 'PASS' : 'FAIL';

    // Building this markup is the expensive part of a render (it's the
    // per-task breakdown, so its cost scales with total row count, not
    // group count) -- on first load and after every filter keystroke,
    // zero groups start expanded, so computing it for a collapsed group
    // is pure waste. Skip it until the group is actually opened.
    const detailRows = expanded ? g.tasks.map(t => `
      <tr>
        <td>${t.taskName || ''}</td>
        <td>${t.className || ''}</td>
        <td class="${t.result === 'OK' ? 'badge-ok' : 'badge-fail'}">${t.result || ''}</td>
        <td>${t.imageUrl ? `<button class="img-link" onclick="openLightbox('${t.imageUrl}')">View</button>` : '<button class="img-link" disabled>-</button>'}</td>
      </tr>`).join('') : '';

    return `
      <tr class="group-row ${expanded ? 'expanded' : ''}" onclick="toggleGroup('${g.key.replace(/'/g, "\\\\'")}')">
        <td><span class="chevron">&#9656;</span></td>
        <td>${g.vin || ''}${rescanBadge(g)}</td><td>${g.modelCode || ''}</td><td>${g.modelName || ''}</td><td>${g.modelVariant || ''}</td>
        <td>${g.date || ''}</td><td>${g.time || ''}</td><td>${g.shift || ''}</td>
        <td>${taskSummary}</td>
        <td class="${vinResult === 'PASS' ? 'badge-ok' : 'badge-fail'}">${vinResult}</td>
        <td>${g.batch || ''}</td>
        <td>${g.device || ''}</td>
      </tr>
      <tr class="detail-row ${expanded ? 'open' : ''}" data-key="${escapeAttr(g.key)}">
        <td colspan="12">
          <table class="mini-table">
            <thead><tr><th>Task</th><th>Detected</th><th>Result</th><th>Image</th></tr></thead>
            <tbody>${detailRows}</tbody>
          </table>
        </td>
      </tr>`;
  }).join('');
}

// ── Pie charts (hand-drawn SVG, ported from receiver.py's dashboard) ────
function pieSvg(ok, fail, size) {
  size = size || 82;
  const total = ok + fail;
  const r = size / 2 - 4, cx = size / 2, cy = size / 2;
  if (total === 0) return `<svg width="${size}" height="${size}"><circle cx="${cx}" cy="${cy}" r="${r}" fill="#eee"/></svg>`;
  const p = ok / total;
  let slices;
  if (p >= 0.999) {
    slices = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="#1f9d55"/>`;
  } else if (p <= 0.001) {
    slices = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="#DC143C"/>`;
  } else {
    const toXY = (deg) => { const rad = (deg - 90) * Math.PI / 180; return [cx + r * Math.cos(rad), cy + r * Math.sin(rad)]; };
    const angle = p * 360;
    const [sx, sy] = toXY(0); const [ex, ey] = toXY(angle);
    const greenPath = `M${cx},${cy} L${sx},${sy} A${r},${r} 0 ${angle > 180 ? 1 : 0} 1 ${ex},${ey} Z`;
    const [sx2, sy2] = toXY(angle); const [ex2, ey2] = toXY(360);
    const redPath = `M${cx},${cy} L${sx2},${sy2} A${r},${r} 0 ${(360 - angle) > 180 ? 1 : 0} 1 ${ex2},${ey2} Z`;
    slices = `<path d="${greenPath}" fill="#1f9d55"/><path d="${redPath}" fill="#DC143C"/>`;
  }
  // Rounding to a whole percent can display "100%" (or "0%") even when
  // real failures (or passes) exist, once one side is a small enough
  // fraction of a large total -- e.g. 7891 OK / 18 NOT OK rounds to 100%.
  // Clamp away from the misleading extremes whenever the other side is
  // genuinely non-zero, so "100%" always means zero failures.
  let pct = Math.round(p * 100);
  if (fail > 0 && pct >= 100) pct = 99;
  if (ok > 0 && pct <= 0) pct = 1;
  return `<svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">${slices}
    <circle cx="${cx}" cy="${cy}" r="${r * 0.55}" fill="white"/>
    <text x="${cx}" y="${cy + 4}" text-anchor="middle" font-size="12" font-weight="700" fill="#1c1f26">${pct}%</text></svg>`;
}

// sizeClass: 'lg' for the single headline totals (Overall Result, VIN
// Result), 'sm' for their per-shift breakdowns -- same information density,
// but visually smaller so the headline number reads as the "main" figure
// and the per-shift ones read as supporting detail underneath it.
const CHART_PIE_PX = { lg: 100, sm: 62, '': 82 };

function chartCard(label, ok, fail, section, value, okLabel, failLabel, sizeClass) {
  okLabel = okLabel || 'OK'; failLabel = failLabel || 'NOT OK';
  sizeClass = sizeClass || '';
  const sizeClassAttr = sizeClass ? ` chart-card-${sizeClass}` : '';
  const attrs = section
    ? ` data-section="${section}" data-value="${escapeAttr(value)}" class="chart-card${sizeClassAttr} clickable-chart" title="Click to filter to ${escapeAttr(label)}"`
    : ` class="chart-card${sizeClassAttr}"`;
  // Exact percentage (one decimal), shown as text alongside the raw counts
  // -- the donut itself always shows a whole number clamped away from a
  // misleading 100%/0%, so this is where the real, unrounded figure lives.
  const total = ok + fail;
  const exactPct = total > 0 ? (ok / total * 100).toFixed(1) : '0.0';
  return `<div${attrs}>${pieSvg(ok, fail, CHART_PIE_PX[sizeClass])}
    <div class="chart-label" title="${label}">${label}</div>
    <div class="chart-meta">${ok} ${okLabel} / ${fail} ${failLabel} (${exactPct}%)</div></div>`;
}

function bucketize(rows, keyFn) {
  const buckets = {};
  for (const r of rows) {
    const k = keyFn(r);
    if (k === null || k === undefined || k === '') continue;
    if (!buckets[k]) buckets[k] = { ok: 0, fail: 0 };
    if (r.result === 'OK') buckets[k].ok++; else buckets[k].fail++;
  }
  return buckets;
}

const MAX_PIE_BUCKETS = 12;
let pinnedDay = null;
let hiddenChartSections = new Set(JSON.parse(localStorage.getItem('viewerHiddenChartSections') || '[]'));
const CORE_CHART_TITLES = new Set(['Overall (current filters)', 'Overall Result by Shift', 'VIN Result (Pass/Fail)', 'VIN Result by Shift']);
let extrasVisible = localStorage.getItem('viewerChartExtrasVisible') === '1';

function hideChartSection(title) {
  hiddenChartSections.add(title);
  localStorage.setItem('viewerHiddenChartSections', JSON.stringify([...hiddenChartSections]));
  renderTable();
}
function showAllChartSections() {
  hiddenChartSections.clear();
  localStorage.setItem('viewerHiddenChartSections', '[]');
  extrasVisible = true;
  localStorage.setItem('viewerChartExtrasVisible', '1');
  renderTable();
}
function hideExtraChartSections() {
  extrasVisible = false;
  localStorage.setItem('viewerChartExtrasVisible', '0');
  renderTable();
}
function clearPinnedDay() { pinnedDay = null; renderTable(); }

// Which visual group a chart section belongs to -- used to draw one
// divider between groups (Overall | VIN Result | extras), not one before
// every single section.
function sectionFamily(title) {
  if (title.startsWith('Overall')) return 'overall';
  if (title.startsWith('VIN Result')) return 'vinresult';
  return 'extras'; // This VIN / By VIN / By Day / By Month
}

function renderCharts(filtered) {
  const el = document.getElementById('chartsPanel');
  if (!filtered.length) { el.innerHTML = ''; return; }

  const overallOk = filtered.filter(r => r.result === 'OK').length;
  const overallFail = filtered.length - overallOk;
  const sections = [];
  sections.push({ title: 'Overall (current filters)', cards: [chartCard('All Results', overallOk, overallFail, null, null, null, null, 'lg')] });

  const byShift = bucketize(filtered, r => r.shift);
  const shiftKeys = Object.keys(byShift).sort();
  if (shiftKeys.length) {
    sections.push({ title: 'Overall Result by Shift', cards: shiftKeys.map(k => chartCard('Shift ' + k, byShift[k].ok, byShift[k].fail, 'shift', k, null, null, 'sm')) });
  }

  const inspectionGroups = groupRowsByInspection(filtered);
  let vinPass = 0, vinFail = 0;
  inspectionGroups.forEach(g => { if (g.tasks.some(t => t.result !== 'OK')) vinFail++; else vinPass++; });
  sections.push({ title: 'VIN Result (Pass/Fail)', cards: [chartCard('All VIN Scans', vinPass, vinFail, null, null, 'Pass', 'Fail', 'lg')] });

  // Same VIN Pass/Fail-per-scan count as above, broken out per shift --
  // how many VINs passed/failed within Shift A vs. B vs. C.
  const vinResultByShift = {};
  inspectionGroups.forEach(g => {
    const shiftKey = g.shift || 'Unknown';
    if (!vinResultByShift[shiftKey]) vinResultByShift[shiftKey] = { pass: 0, fail: 0 };
    if (g.tasks.some(t => t.result !== 'OK')) vinResultByShift[shiftKey].fail++; else vinResultByShift[shiftKey].pass++;
  });
  const vinShiftKeys = Object.keys(vinResultByShift).sort();
  if (vinShiftKeys.length) {
    sections.push({
      title: 'VIN Result by Shift',
      cards: vinShiftKeys.map(k => chartCard('Shift ' + k, vinResultByShift[k].pass, vinResultByShift[k].fail, 'shift', k, 'Pass', 'Fail', 'sm')),
    });
  }

  const byVin = bucketize(filtered, r => r.vin);
  const vinKeys = Object.keys(byVin);
  if (vinKeys.length === 1) {
    sections.push({ title: 'This VIN', cards: [chartCard(vinKeys[0], byVin[vinKeys[0]].ok, byVin[vinKeys[0]].fail)] });
  } else if (vinKeys.length > 1 && vinKeys.length <= MAX_PIE_BUCKETS) {
    sections.push({ title: 'By VIN', cards: vinKeys.map(k => chartCard(k, byVin[k].ok, byVin[k].fail, 'vin', k)) });
  } else if (vinKeys.length > MAX_PIE_BUCKETS) {
    sections.push({ title: 'By VIN', note: `${vinKeys.length} VINs in view -- filter down to ${MAX_PIE_BUCKETS} or fewer to see per-VIN pies.` });
  }

  const byDay = bucketize(filtered, shiftGroupDate);
  const dayKeys = Object.keys(byDay).sort();
  if (dayKeys.length && dayKeys.length <= MAX_PIE_BUCKETS) {
    sections.push({ title: 'By Day (shift-day)', cards: dayKeys.map(k => chartCard(k, byDay[k].ok, byDay[k].fail, 'day', k)) });
  } else if (dayKeys.length > MAX_PIE_BUCKETS) {
    sections.push({ title: 'By Day (shift-day)', note: `${dayKeys.length} days in view -- pick a Month filter to see day-wise pies.` });
  }

  const byMonth = bucketize(filtered, r => (r.date || '').slice(0, 7));
  const monthKeys = Object.keys(byMonth).sort();
  if (monthKeys.length && monthKeys.length <= MAX_PIE_BUCKETS) {
    sections.push({ title: 'By Month', cards: monthKeys.map(k => chartCard(k, byMonth[k].ok, byMonth[k].fail, 'month', k)) });
  } else if (monthKeys.length > MAX_PIE_BUCKETS) {
    sections.push({ title: 'By Month', note: `${monthKeys.length} months in view -- pick a Year filter to see month-wise pies.` });
  }

  const inPlay = extrasVisible ? sections : sections.filter(s => CORE_CHART_TITLES.has(s.title));
  const foldedCount = extrasVisible ? 0 : sections.length - inPlay.length;
  const visible = inPlay.filter(s => !hiddenChartSections.has(s.title));
  const hidden = inPlay.filter(s => hiddenChartSections.has(s.title));

  let html = '';
  if (hidden.length) {
    html += `<div class="chart-hidden-bar">Hidden: ${hidden.map(s => s.title).join(', ')}
      <button class="secondary" onclick="showAllChartSections()">Show All</button></div>`;
  }
  if (!extrasVisible && foldedCount > 0) {
    html += `<div class="chart-hidden-bar">${foldedCount} more chart${foldedCount === 1 ? '' : 's'} available (By VIN, By Day, By Month...)
      <button class="secondary" onclick="showAllChartSections()">Show All Charts</button></div>`;
  } else if (extrasVisible) {
    html += `<div class="chart-hidden-bar"><button class="secondary" onclick="hideExtraChartSections()">Show Fewer</button></div>`;
  }
  if (pinnedDay) {
    html += `<div class="chart-hidden-bar">Pinned to day: <b>${pinnedDay}</b> <button class="secondary" onclick="clearPinnedDay()">Clear</button></div>`;
  }
  html += '<div class="charts-flow">' + visible.map((s, i) => {
    const family = sectionFamily(s.title);
    const prevFamily = i > 0 ? sectionFamily(visible[i - 1].title) : null;
    const groupStart = i > 0 && family !== prevFamily;
    return `
    <div class="chart-row${groupStart ? ' group-start' : ''}">
      <div class="chart-row-title">${s.title}
        <button class="chart-close" title="Hide this chart" onclick="hideChartSection('${s.title.replace(/'/g, "\\\\'")}')">&#10005;</button>
      </div>
      ${s.note ? `<div class="chart-note">${s.note}</div>` : `<div class="chart-cards">${s.cards.join('')}</div>`}
    </div>`;
  }).join('') + '</div>';
  el.innerHTML = html;

  el.querySelectorAll('.chart-card.clickable-chart').forEach(card => {
    card.addEventListener('click', () => {
      const section = card.dataset.section, value = card.dataset.value;
      if (section === 'shift') document.getElementById('fShift').value = value;
      else if (section === 'vin') document.getElementById('fVin').value = value;
      else if (section === 'month') { const [y, m] = value.split('-'); document.getElementById('fYear').value = y; document.getElementById('fMonth').value = m; }
      else if (section === 'day') pinnedDay = value;
      renderTable();
    });
  });
}

function openLightbox(url) {
  document.getElementById('lightboxImg').src = url;
  document.getElementById('lightbox').classList.add('open');
}
function closeLightbox() {
  document.getElementById('lightbox').classList.remove('open');
  document.getElementById('lightboxImg').src = '';
}

async function downloadBlob(url, body, filename) {
  const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (res.status === 401) { window.location = '/login'; return; }
  const blob = await res.blob();
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

document.getElementById('downloadFullBtn').addEventListener('click', () => {
  window.location = '/download/excel?' + new URLSearchParams({ device: currentDevice, appName: currentAppName });
});
async function openGear() {
  document.getElementById('gearModal').style.display = 'flex';
  const yr = document.getElementById('gYear');
  if (yr.options.length === 1) {
    for (let y = new Date().getFullYear(); y >= 2024; y--) yr.add(new Option(y, y));
  }
  const sel = document.getElementById('gApp');
  if (sel.options.length === 1) {
    try {
      const apps = await (await fetch('/api/apps')).json();
      apps.forEach(a => sel.add(new Option(a.displayName || a.appName, a.appName)));
    } catch (e) {}
  }
}
function closeGear() { document.getElementById('gearModal').style.display = 'none'; }
function gearDailyReport() {
  var d = document.getElementById('gDay').value;
  if (!d) { alert('Pick a day first.'); return; }
  window.location = '/download/daily-excel?day=' + d;
}
// default the day picker to yesterday
(function () {
  var t = new Date(); t.setDate(t.getDate() - 1);
  var m = String(t.getMonth() + 1).padStart(2, '0'), dd = String(t.getDate()).padStart(2, '0');
  var el = document.getElementById('gDay');
  if (el) el.value = t.getFullYear() + '-' + m + '-' + dd;
})();
function gearDownload() {
  const year = document.getElementById('gYear').value, month = document.getElementById('gMonth').value;
  if (month && !year) { alert('Pick a year along with the month.'); return; }
  window.location = '/download/excel-range?' + new URLSearchParams({ appName: document.getElementById('gApp').value, year, month });
}
document.getElementById('downloadMonthBtn').addEventListener('click', () => {
  const year = document.getElementById('dlYear').value;
  const month = document.getElementById('dlMonth').value;
  window.location = '/download/excel-month?' + new URLSearchParams({ appName: currentAppName, year, month });
});
document.getElementById('downloadFilteredBtn').addEventListener('click', () => {
  const rows = getFilteredRows();
  downloadBlob('/download/excel-filtered', { rows, device: currentDevice, appName: currentAppName },
    `${currentDevice}_${currentAppName}_filtered.xlsx`);
});
async function populateNegDatasetTasks(appNameDisplay) {
  const sel = document.getElementById('negTask');
  sel.innerHTML = '<option value="">All Tasks</option>';
  try {
    const res = await fetch('/api/negative-dataset/tasks?' + new URLSearchParams({ appName: appNameDisplay }));
    if (res.status === 401) { window.location = '/login'; return; }
    const data = await res.json();
    for (const t of (data.tasks || [])) {
      const opt = document.createElement('option');
      opt.value = t.task;
      opt.textContent = `${t.task} (${t.fileCount})`;
      sel.appendChild(opt);
    }
  } catch { /* leave just "All Tasks" if this fails -- download still works */ }
}
document.getElementById('negClearRange').addEventListener('click', () => {
  document.getElementById('negSince').value = '';
  document.getElementById('negUntil').value = '';
});
document.getElementById('downloadNegBtn').addEventListener('click', () => {
  const since = document.getElementById('negSince').value;
  const until = document.getElementById('negUntil').value;
  if (since && until && since > until) { alert('"From" date must be before "To" date.'); return; }
  const params = { appName: currentAppName };
  const task = document.getElementById('negTask').value;
  if (task) params.task = task;
  if (since) params.since = since;
  if (until) params.until = until;
  window.location = '/download/negative-dataset?' + new URLSearchParams(params);
});

loadApps();
</script>
</body>
</html>
"""


def _cli_set_password():
    import getpass
    pw = getpass.getpass("New viewer password: ")
    if len(pw) < 6:
        print("Password must be at least 6 characters.")
        sys.exit(1)
    confirm = getpass.getpass("Confirm password: ")
    if pw != confirm:
        print("Passwords did not match.")
        sys.exit(1)
    _set_password(pw)
    print("Viewer password updated.")


def _pick_folder_dialog() -> str | None:
    """Opens a native OS folder-browser window on top of everything else --
    same approach receiver.py already uses for its own data-folder Settings.
    Typing a path by hand risks a typo that silently points the viewer at
    the wrong (or a nonexistent) folder; browsing to it removes that risk.
    Returns None if the user cancels."""
    import tkinter
    from tkinter import filedialog

    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        chosen = filedialog.askdirectory(title="Choose the receiver's data folder (e.g. its 'received_data' or S:\\... folder)")
    finally:
        root.destroy()
    return chosen or None


def _cli_set_data_dir(path_str: str | None):
    """Admin-only, one-time: permanently points this viewer at the
    receiver's data folder. Saved in viewer_config.json, so once set it's
    used on every future launch -- no env var needed, and nothing about
    this path is ever reachable through the web UI/shared link, since no
    route exists there to read or change it.

    Can be re-run any time to point at a different folder -- it always
    overwrites the previous value."""
    if path_str is None:
        path_str = _pick_folder_dialog()
        if not path_str:
            print("Cancelled -- data folder not changed.")
            sys.exit(0)
    path = Path(path_str)
    if not path.exists():
        print(f"'{path}' does not exist. Double-check the path (it should match "
              f"the data folder shown in the receiver's Settings screen).")
        sys.exit(1)
    if not path.is_dir():
        print(f"'{path}' is not a folder.")
        sys.exit(1)
    _config["dataDir"] = str(path.resolve())
    _save_config(_config)
    print(f"Viewer data folder set to: {path.resolve()}")
    print("This is saved permanently -- restart the viewer normally (no env var needed) to use it.")


# ── Daily report mail ─────────────────────────────────────────────────────
# Every day at the configured time (default 08:00) this mails yesterday's
# report (Excel attached + a short summary in the mail body).
# "Yesterday" means yesterday's SHIFT day, so Shift C (00:00-07:00 today)
# is already included -- it has finished by 08:00.
# Settings live in viewer_config.json under "mail" (set with --set-mail).
# The mail password can come from the VIEWER_MAIL_PASSWORD environment
# variable (safer) or from the config file.

MAIL_RETRY_MINUTES = 15
MAIL_MAX_TRIES_PER_DAY = 5


def _mail_password() -> str:
    return os.environ.get("VIEWER_MAIL_PASSWORD") or _config.get("mailPassword", "")


def _yesterday_str() -> str:
    return (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")


SHIFT_NAMES = ["A", "B", "C"]


def _rows_for_day(day: str) -> dict[str, list[dict]]:
    """{app display name: every task row of that SHIFT day}. Apps hidden by the admin
    are NOT included (same as the viewer). Shift C (00:00-07:00) counts with the day
    before, same as the on-screen cards."""
    app_names: dict[str, str] = {}
    for g in _list_groups():                       # _list_groups already skips hidden apps
        app_names.setdefault(_safe_name(g["appName"]), g["appName"])
    display_names = _load_display_names()
    out: dict[str, list[dict]] = {}
    for safe, real_name in sorted(app_names.items()):
        rows: list[dict] = []
        for d in _device_dirs_for_app(safe):       # skips hidden devices too
            rows.extend(_flatten_rows(d, safe))
        label = display_names.get(safe) or real_name
        if label in out:                           # two apps with the same display name
            label = f"{label} ({safe})"
        out[label] = [r for r in rows if _shift_day(r) == day]
    # A to Z by the name shown in the viewer (the display name), not by the internal folder name
    return dict(sorted(out.items(), key=lambda item: item[0].lower()))


def _blank_count() -> dict:
    return {"total": 0, "ok": 0, "notok": 0}


def _add_count(counts: dict, is_ok: bool):
    counts["total"] += 1
    counts["ok" if is_ok else "notok"] += 1


def _pct_text(c: dict) -> str:
    """OK share of Total, e.g. '95.2%' ('-' when there is nothing)."""
    return f"{c['ok'] * 100 / c['total']:.1f}%" if c["total"] else "-"


def _app_stats(display: str, rows: list[dict]) -> dict:
    """The same four groups as the pie cards on the viewer's app page:
    All Results, Results by Shift, All VINs (pass/fail), VINs by Shift."""
    results, vins = _blank_count(), _blank_count()
    results_shift = {s: _blank_count() for s in SHIFT_NAMES}
    vins_shift = {s: _blank_count() for s in SHIFT_NAMES}
    for r in rows:                       # one row = one task result
        ok = r.get("result") == "OK"
        _add_count(results, ok)
        _add_count(results_shift.setdefault(r.get("shift") or "Unknown", _blank_count()), ok)
    for e in _scan_events(rows):         # one event = one VIN scan (PASS only if every task is OK)
        _add_count(vins, e["pass"])
        _add_count(vins_shift.setdefault(e["shift"] or "Unknown", _blank_count()), e["pass"])
    return {"app": display, "results": results, "resultsByShift": results_shift,
            "vins": vins, "vinsByShift": vins_shift}


def _all_apps_stats(per_app: list[dict]) -> dict:
    total = _app_stats("ALL APPS", [])
    for st in per_app:
        for group in ("results", "vins"):
            for k in ("total", "ok", "notok"):
                total[group][k] += st[group][k]
        for group in ("resultsByShift", "vinsByShift"):
            for shift, c in st[group].items():
                t = total[group].setdefault(shift, _blank_count())
                for k in ("total", "ok", "notok"):
                    t[k] += c[k]
    return total


# Signature at the bottom of the mail. The logo is NOT a web link: the sender attaches it
# to the mail (content id "digitaleyelogo"), so it also shows for people outside the network.
MAIL_LOGO_CID = "digitaleyelogo"
MAIL_SIGNATURE_HTML = (
    '<table style="border-collapse:collapse;margin-top:18px;font-family:Arial;"><tr>'
    f'<td style="padding-right:14px;border-right:3px solid #C8102E;"><img src="cid:{MAIL_LOGO_CID}" width="170" alt="Mahindra Digital Eye"></td>'
    '<td style="padding-left:14px;font-size:12px;color:#444;line-height:1.5;">'
    '<b style="color:#222;font-size:13px;">Digital Eye Inspection</b><br>'
    'Automated Quality Inspection | Mahindra<br>'
    '<span style="color:#888;">This is an automatic mail. Please do not reply.</span></td>'
    '</tr></table>')


def _mail_logo_bytes() -> bytes:
    """The logo for the mail signature, shrunk to about 240 px wide (about 11 KB).
    Without Pillow the full-size logo is used."""
    import base64
    original = base64.b64decode(LOGO_PNG_BASE64)
    try:
        from PIL import Image
        with Image.open(io.BytesIO(original)) as img:
            img = img.resize((240, max(1, int(img.height * 240 / img.width))))
            buf = io.BytesIO()
            img.save(buf, "PNG", optimize=True)
            return buf.getvalue()
    except Exception:
        return original


# The mail groups the apps into lines, the same way the viewer's tabs do: a name that STARTS
# with "STCF" or "New TCF" goes to that line (spaces, "_" and "-" count the same, capital
# letters do not matter); every other app goes to "Other apps", so nothing is left out.
MAIL_LINES = [
    ("stcf", "STCF line", "#C8102E"),
    ("new", "New TCF line", "#1B5FA8"),
    ("other", "Other apps", "#6B7280"),
]


def _mail_line_of(name: str) -> str:
    text = re.sub(r"[ _-]+", " ", str(name or "").lower()).strip()
    if text.startswith("new tcf"):
        return "new"
    if text.startswith("stcf"):
        return "stcf"
    return "other"


def _render_day_mail(day: str, per_app: list[dict]) -> tuple[str, str]:
    """Plain-text and HTML mail body.
    - A small overview on top (all apps together).
    - Then one table PER LINE (STCF line, New TCF line, Other apps), each with its own
      heading, and a line total row when the line has more than one app.
    - Each table has the same columns as the Excel Summary tab: All, Shift A, Shift B,
      Shift C, each with Total / OK / NOT OK / %, and two rows per app (Results, VINs).
    Only plain tables and inline styles are used, so it looks the same in Outlook."""
    def nums(c):
        return [c["total"], c["ok"], c["notok"], _pct_text(c)]

    def row_values(total, by_shift):
        values = nums(total)
        for sh in SHIFT_NAMES:
            values += nums(by_shift.get(sh, _blank_count()))
        return values

    cell = 'style="border:1px solid #ccc;padding:4px 8px;min-width:46px;text-align:center;"'
    left = 'style="border:1px solid #ccc;padding:4px 8px;min-width:170px;text-align:left;font-weight:bold;"'
    head = 'style="border:1px solid #ccc;padding:4px 8px;background:#C8102E;color:#fff;text-align:center;"'
    sub = 'style="border:1px solid #ccc;padding:4px 8px;background:#eee;font-weight:bold;text-align:center;"'
    nok_head = 'style="border:1px solid #ccc;padding:4px 8px;background:#F8D7DA;font-weight:bold;text-align:center;"'
    nok_cell = 'style="border:1px solid #ccc;padding:4px 8px;min-width:46px;text-align:center;background:#F8D7DA;"'
    zero_cell = 'style="border:1px solid #ccc;padding:4px 8px;min-width:46px;text-align:center;background:#99FF99;"'   # NOT OK = 0 -> green
    total_cell = 'style="border:1px solid #ccc;padding:4px 8px;min-width:46px;text-align:center;background:#f2f2f2;font-weight:bold;"'
    total_left = 'style="border:1px solid #ccc;padding:4px 8px;min-width:170px;text-align:left;background:#f2f2f2;font-weight:bold;"'
    bar = "border-left:3px solid #333;"      # dark line on the left of each group (All / Shift A / B / C)
    def with_bar(style):
        return style[:-1] + bar + '"'        # added at the END so it wins over the grey border before it
    def cell_for_nok(value):
        return zero_cell if value == 0 else nok_cell     # 0 NOT OK = green, anything else = red
    head_app = head[:-1] + 'min-width:170px;"'      # same width in every table, so they line up
    head_g, sub_g, nok_head_g = with_bar(head), with_bar(sub), with_bar(nok_head)
    cell_g, nok_cell_g, total_cell_g = with_bar(cell), with_bar(nok_cell), with_bar(total_cell)

    plain = ["Dear Team,", "",
             f"Please find the Digital Eye Inspection Report for {day} below. The detailed Excel is attached.", ""]
    html = ["<p>Dear Team,</p>",
            f"<p>Please find the <b>Digital Eye Inspection Report</b> for <b>{day}</b> below. The detailed Excel is attached.</p>"]

    # ── overview (all apps together) ──
    everything = _all_apps_stats(per_app)
    res = everything["results"]
    tiles = (("Results", str(res["total"]), "#222"), ("OK", str(res["ok"]), "#1F7A3E"),
             ("NOT OK", str(res["notok"]), "#C8102E" if res["notok"] else "#1F7A3E"),
             ("OK %", _pct_text(res), "#222"))
    html.append('<table style="border-collapse:separate;border-spacing:8px 0;margin:0 0 6px -8px;font-family:Arial;"><tr>'
                + "".join(f'<td style="border:1px solid #ddd;border-top:3px solid {color};padding:8px 18px;'
                          f'text-align:center;background:#fafafa;min-width:70px;">'
                          f'<div style="font-size:20px;font-weight:bold;color:{color};">{value}</div>'
                          f'<div style="font-size:11px;color:#666;">{label}</div></td>'
                          for label, value, color in tiles)
                + "</tr></table>")
    plain.append("Overview (all apps): " + ", ".join(f"{label} {value}" for label, value, _c in tiles))
    plain.append("")

    def table(apps, total_label):
        """The table for one group of apps. Returns (html parts, plain lines)."""
        rows = list(apps)
        line_total = None
        if total_label and len(apps) > 1:
            line_total = _all_apps_stats(apps)
            line_total["app"] = total_label
            rows.append(line_total)
        out = ['<table style="border-collapse:collapse;font-family:Arial;font-size:12px;">',
               f'<tr><th {head_app} rowspan="2">App</th><th {head} rowspan="2">Measure</th>'
               + "".join(f'<th {head_g} colspan="4">{g}</th>' for g in ("All", "Shift A", "Shift B", "Shift C"))
               + "</tr><tr>" + f"<th {sub_g}>Total</th><th {sub}>OK</th><th {nok_head}>NOT OK</th><th {sub}>%</th>" * 4 + "</tr>"]
        text = ["App".ljust(24) + "Measure".ljust(9) + "".join(g.ljust(28) for g in ("All", "Shift A", "Shift B", "Shift C")),
                " " * 33 + "".join(h.ljust(7) for _ in range(4) for h in ("Total", "OK", "NOT OK", "%"))]
        for st in rows:
            is_total = st is line_total
            for i, (measure, total, by_shift) in enumerate((("Results", st["results"], st["resultsByShift"]),
                                                            ("VINs", st["vins"], st["vinsByShift"]))):
                values = row_values(total, by_shift)
                name = st["app"] if i == 0 else ""
                name_style = total_left if is_total else left
                plain_cell = total_cell if is_total else cell
                bar_cell = total_cell_g if is_total else cell_g
                out.append(f'<tr><td {name_style}>{name}</td><td {plain_cell}>{measure}</td>'
                           + "".join(f"<td {(cell_for_nok(v) if k % 4 == 2 else bar_cell if k % 4 == 0 else plain_cell)}>{v}</td>"
                                     for k, v in enumerate(values)) + "</tr>")
                text.append(name.ljust(24) + measure.ljust(9) + "".join(str(v).ljust(7) for v in values))
        out.append("</table>")
        return out, text

    # ── one section per line ──
    groups = [(title, color, [st for st in per_app if _mail_line_of(st["app"]) == key])
              for key, title, color in MAIL_LINES]
    groups = [g for g in groups if g[2]]
    only_other = len(groups) == 1 and groups[0][0] == "Other apps"
    for title, color, apps in groups:
        if only_other:
            # no STCF / New TCF app at all: one plain table, like before
            parts, text = table(apps, "ALL APPS")
        else:
            parts, text = table(apps, f"{title} total")
            count = f"{len(apps)} app{'' if len(apps) == 1 else 's'}"
            html.append('<table style="border-collapse:collapse;margin:18px 0 6px 0;font-family:Arial;"><tr>'
                        f'<td style="border-left:6px solid {color};background:#f4f4f6;padding:6px 14px;font-size:14px;'
                        f'font-weight:bold;color:#222;">{title} <span style="font-weight:normal;font-size:12px;color:#666;">'
                        f'&nbsp;{count}</span></td></tr></table>')
            plain += [title.upper() + f" ({count})", "-" * 40]
        html += parts
        plain += text + [""]

    note = ("The attached Excel starts with a Summary tab (this table with pie charts), then one tab per app "
            "with the NOT OK VINs of that day and all their tasks. Shift C is counted with the day before it.")
    plain += [note, "", "Regards,", "Digital Eye Inspection", "Automated Quality Inspection | Mahindra",
              "This is an automatic mail. Please do not reply."]
    html += [f'<p style="margin-top:18px;">{note}</p>', "<p>Regards,</p>", MAIL_SIGNATURE_HTML]
    return "\n".join(plain), "".join(html)


def _sheet_title(name: str, used: set) -> str:
    """Excel tab names: max 31 characters, no []:*?/\\, and unique."""
    cleaned = "".join("_" if c in '[]:*?/\\' else c for c in name).strip() or "App"
    title, n = cleaned[:31], 2
    while title.lower() in used:
        suffix = f" ({n})"
        title = cleaned[:31 - len(suffix)] + suffix
        n += 1
    used.add(title.lower())
    return title


IMAGE_WIDTH = 360      # pixels: width of the photo when its row is opened in the Excel


def _row_image_file(row: dict):
    """The saved photo of a task row (a file under the data folder), or None."""
    url = row.get("imageUrl")
    if not url:
        return None
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    try:
        rel = f"{_safe_name(q['device'][0])}/{_safe_name(q['appName'][0])}/{q['batch'][0]}/{q['rel'][0]}"
        target = _resolve_under_data_dir(rel)
    except Exception:
        return None
    return target if target.is_file() else None


def _add_image_row(ws, image_col: int, row: dict, col_px: list):
    """Call right after a NOT OK task row was written. If the task has a photo, a hidden
    row is added right below it, holding the photo (stored inside the file, no link) and
    a short centered text next to it. In Excel the small [+] at the left of the task row
    opens it, [-] closes it, so only that row gets taller, on the same page.
    Without Pillow, or without a readable photo, nothing is added."""
    try:
        from PIL import Image as PILImage
        from openpyxl.drawing.image import Image as XlImage
        from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor
        from openpyxl.styles import Alignment, Font
    except ImportError:
        return
    path = _row_image_file(row)
    if path is None:
        return
    try:
        with PILImage.open(path) as img:
            img = img.convert("RGB")
            height = max(1, int(img.height * IMAGE_WIDTH / img.width))
            img = img.resize((IMAGE_WIDTH, height))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=75)
    except Exception:
        return
    buf.seek(0)

    task_row = ws.max_row
    view = ws.cell(row=task_row, column=image_col, value="View photo  (click + on the left)")
    view.font = Font(color="0563C1", underline="single")
    view.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[task_row].collapsed = True

    photo_row = task_row + 1
    ws.cell(row=photo_row, column=1)                     # makes the row exist, so the next task starts below it
    ws.row_dimensions[photo_row].height = height * 0.75 + 12     # pixels -> points
    ws.row_dimensions[photo_row].outlineLevel = 1
    ws.row_dimensions[photo_row].hidden = True           # closed until [+] is clicked

    # the photo starts in column A and ends inside the column where IMAGE_WIDTH is used up
    left, end_col = IMAGE_WIDTH, 0
    while end_col < len(col_px) - 1 and left > col_px[end_col]:
        left -= col_px[end_col]
        end_col += 1
    picture = XlImage(buf)
    picture.anchor = TwoCellAnchor(
        editAs="twoCell",                                # follows its row: hidden when the row is closed
        _from=AnchorMarker(col=0, colOff=0, row=photo_row - 1, rowOff=6 * 9525),
        to=AnchorMarker(col=end_col, colOff=left * 9525, row=photo_row - 1, rowOff=(height + 6) * 9525))
    ws.add_image(picture)

    # the details, next to the photo, centered in the opened row so they are easy to read
    text_col = end_col + 2
    ws.merge_cells(start_row=photo_row, start_column=text_col, end_row=photo_row, end_column=text_col + 4)
    detail = ws.cell(row=photo_row, column=text_col)
    detail.value = (f"VIN: {row.get('vin', '')}\nTask: {row.get('taskName', '')}\n"
                    f"Detected: {row.get('className', '')}\nResult: {row.get('result', '')}\n"
                    f"{row.get('date', '')} {row.get('time', '')}")
    detail.font = Font(size=12, bold=True)
    detail.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _build_day_workbook(per_app: list[dict], by_app: dict[str, list[dict]]) -> bytes:
    """One Excel for the day.
    - First tab "Summary": every visible app one after another (display name on
      top, the All Results / All VINs tables, some space between apps).
    - Then one tab per app: the same tables on top, and below them the VINs that
      failed that day, with every task of each of those VINs (OK and NOT OK) in
      the same columns as the viewer's data table."""
    from openpyxl.styles import Alignment, Font, PatternFill

    red = PatternFill("solid", fgColor="C8102E")
    grey = PatternFill("solid", fgColor="EEEEEE")
    light_red = PatternFill("solid", fgColor="F8D7DA")
    light_green = PatternFill("solid", fgColor="99FF99")      # NOT OK = 0
    center = Alignment(horizontal="center")
    result_col = [k for _l, k in EXCEL_COLUMNS].index("result") + 1

    def style_row(ws, row, n_cols, fill=None, font=None, align=None):
        for col in range(1, n_cols + 1):
            c = ws.cell(row=row, column=col)
            if fill:
                c.fill = fill
            if font:
                c.font = font
            if align:
                c.alignment = align

    def write_app_tables(ws, st):
        """App name, then the All Results and All VINs tables. Ends with a blank row."""
        ws.append([st["app"]])
        style_row(ws, ws.max_row, 4, fill=red, font=Font(bold=True, size=14, color="FFFFFF"))
        ws.append([])
        for name, total, by_shift, good, bad in (
                ("All Results", st["results"], st["resultsByShift"], "OK", "NOT OK"),
                ("All VINs", st["vins"], st["vinsByShift"], "PASS", "FAIL")):
            ws.append([name, "Total", good, bad])
            style_row(ws, ws.max_row, 4, fill=grey, font=Font(bold=True), align=center)
            ws.append(["", total["total"], total["ok"], total["notok"]])
            style_row(ws, ws.max_row, 4, align=center)
            shifts = list(by_shift)
            ws.append(["Shift"] + shifts)
            style_row(ws, ws.max_row, len(shifts) + 1, fill=grey, font=Font(bold=True), align=center)
            for label, key in (("Total", "total"), (good, "ok"), (bad, "notok")):
                ws.append([label] + [by_shift[sh][key] for sh in shifts])
                style_row(ws, ws.max_row, len(shifts) + 1, align=center)
                ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
            ws.append([])

    wb = Workbook()
    wb.remove(wb.active)
    used: set = {"summary"}
    stats_by_app = {st["app"]: st for st in per_app}

    # Tab 1: Summary -- one compact table (2 rows per app) + pie charts
    from openpyxl.chart import PieChart, Reference
    from openpyxl.chart.label import DataLabelList
    from openpyxl.chart.series import DataPoint
    from openpyxl.drawing.text import CharacterProperties, ParagraphProperties

    def four(c):
        """Total, OK, NOT OK and OK % (a real number, shown as a percent)."""
        return [c["total"], c["ok"], c["notok"], (c["ok"] / c["total"]) if c["total"] else None]

    N_COLS = 18                                  # App, Measure + 4 groups x 4 columns
    ws = wb.create_sheet("Summary")
    ws.append(["Daily summary"])
    style_row(ws, 1, N_COLS, font=Font(bold=True, size=14))
    # header row 1: group names (merged over 4 columns), row 2: Total / OK / NOT OK / %
    ws.append(["App", "Measure", "All", "", "", "", "Shift A", "", "", "", "Shift B", "", "", "", "Shift C", "", "", ""])
    ws.append(["", ""] + ["Total", "OK", "NOT OK", "%"] * 4)
    for col in (1, 2):
        ws.merge_cells(start_row=2, start_column=col, end_row=3, end_column=col)
    for start in (3, 7, 11, 15):
        ws.merge_cells(start_row=2, start_column=start, end_row=2, end_column=start + 3)
    style_row(ws, 2, N_COLS, fill=red, font=Font(bold=True, color="FFFFFF"), align=Alignment(horizontal="center", vertical="center"))
    style_row(ws, 3, N_COLS, fill=grey, font=Font(bold=True), align=center)
    for col in range(5, N_COLS + 1, 4):          # NOK columns: light red
        ws.cell(row=3, column=col).fill = light_red
    for st in per_app:
        for measure, total, by_shift in (("Results", st["results"], st["resultsByShift"]),
                                         ("VINs", st["vins"], st["vinsByShift"])):
            row = [st["app"] if measure == "Results" else "", measure] + four(total)
            for sh in SHIFT_NAMES:
                row += four(by_shift.get(sh, _blank_count()))
            ws.append(row)
            style_row(ws, ws.max_row, N_COLS, align=center)
            for col in range(5, N_COLS + 1, 4):  # NOK columns: red, or green when the number is 0
                cell = ws.cell(row=ws.max_row, column=col)
                cell.fill = light_green if cell.value == 0 else light_red
            for col in range(6, N_COLS + 1, 4):  # % columns: show as 95.2%
                ws.cell(row=ws.max_row, column=col).number_format = "0.0%"
            ws.cell(row=ws.max_row, column=1).alignment = Alignment(horizontal="left")
            ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    # Dark line between the groups (All | Shift A | Shift B | Shift C), top to bottom
    from openpyxl.styles import Border, Side
    dark = Side(style="medium", color="000000")
    last_row = ws.max_row
    for r in range(2, last_row + 1):
        for col in (3, 7, 11, 15):
            ws.cell(row=r, column=col).border = Border(left=dark)
        ws.cell(row=r, column=N_COLS).border = Border(right=dark)
    if not per_app:
        ws.append(["No visible apps found."])
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 10
    for i in range(3, N_COLS + 1):
        ws.column_dimensions[get_column_letter(i)].width = 9

    # Numbers for the pie charts (plain numbers, far right, columns U:W)
    CD = 21                                      # column U
    ws.cell(row=2, column=CD, value="Chart data")
    ws.cell(row=2, column=CD + 1, value="OK / PASS")
    ws.cell(row=2, column=CD + 2, value="NOT OK / FAIL")
    chart_row = ws.max_row + 3
    data_row = 3
    for st in per_app:
        ws.cell(row=data_row, column=CD, value=f"{st['app']} - Results")
        ws.cell(row=data_row, column=CD + 1, value=st["results"]["ok"])
        ws.cell(row=data_row, column=CD + 2, value=st["results"]["notok"])
        ws.cell(row=data_row + 1, column=CD, value=f"{st['app']} - VINs")
        ws.cell(row=data_row + 1, column=CD + 1, value=st["vins"]["ok"])
        ws.cell(row=data_row + 1, column=CD + 2, value=st["vins"]["notok"])
        for i, (title, anchor_col) in enumerate((("Results", "A"), ("VINs", "H"))):
            pie = PieChart()
            # Short title, in a small font, NOT drawn over the pie, so it cannot
            # mix with the slice numbers. The legend sits at the bottom.
            pie.title = f"{st['app']} - {title}"
            pie.title.overlay = False
            small = CharacterProperties(sz=1000, b=True)
            pie.title.tx.rich.p[0].pPr = ParagraphProperties(defRPr=small)
            for run in pie.title.tx.rich.p[0].r:
                run.rPr = small
            row = data_row + i
            # series = the two numbers of this row; labels = the two header names
            pie.add_data(Reference(ws, min_col=CD + 1, max_col=CD + 2, min_row=row), from_rows=True, titles_from_data=False)
            pie.set_categories(Reference(ws, min_col=CD + 1, max_col=CD + 2, min_row=2))
            for idx, colour in ((0, "1F9D55"), (1, "DC143C")):     # green OK, red NOT OK
                point = DataPoint(idx=idx)
                point.graphicalProperties.solidFill = colour
                pie.series[0].dPt.append(point)
            pie.dataLabels = DataLabelList()
            pie.dataLabels.showVal = True
            pie.dataLabels.showCatName = False
            pie.dataLabels.showSerName = False
            pie.dataLabels.showLeaderLines = False
            pie.dataLabels.showLegendKey = False
            pie.dataLabels.position = "bestFit"
            pie.legend.position = "b"
            pie.height, pie.width = 9, 12
            ws.add_chart(pie, f"{anchor_col}{chart_row}")
        data_row += 2
        chart_row += 20       # next app's two pies go below
    ws.column_dimensions["U"].width = 30
    ws.column_dimensions["V"].width = 14
    ws.column_dimensions["W"].width = 16

    # Then one tab per app
    for app_name, rows in by_app.items():
        ws = wb.create_sheet(_sheet_title(app_name, used))
        write_app_tables(ws, stats_by_app[app_name])

        scans: dict[tuple, list[dict]] = {}
        for r in rows:
            scans.setdefault((r.get("vin"), r.get("date"), r.get("time")), []).append(r)
        failed = [tasks for tasks in scans.values() if any(t.get("result") != "OK" for t in tasks)]
        failed.sort(key=lambda tasks: (tasks[0].get("date") or "", tasks[0].get("time") or ""), reverse=True)

        ws.append([f"NOT OK vehicles of this day ({len(failed)} VINs failed, all their tasks shown)"])
        style_row(ws, ws.max_row, 1, font=Font(bold=True, size=12))
        ws.append([label for label, _k in EXCEL_COLUMNS] + ["Image"])
        style_row(ws, ws.max_row, len(EXCEL_COLUMNS) + 1, fill=red, font=Font(bold=True, color="FFFFFF"), align=center)
        image_col = len(EXCEL_COLUMNS) + 1
        ws.sheet_properties.outlinePr.summaryBelow = False       # the [+] sits on the task row, the photo opens below it
        ws.sheet_format.outlineLevelRow = 1                      # shows the [+] / [-] buttons at the left
        col_px = [int((26 if i == 1 else max(14, len(label) + 4)) * 7 + 5) for i, (label, _k) in enumerate(EXCEL_COLUMNS, start=1)]
        col_px.append(int(30 * 7 + 5))
        for tasks in failed:
            for r in tasks:
                ws.append([r.get(k, "") for _l, k in EXCEL_COLUMNS])
                if r.get("result") != "OK":
                    ws.cell(row=ws.max_row, column=result_col).fill = light_red
                    _add_image_row(ws, image_col, r, col_px)       # NOT OK rows only: opens with [+]
        for i, (label, _k) in enumerate(EXCEL_COLUMNS, start=1):
            ws.column_dimensions[get_column_letter(i)].width = max(14, len(label) + 4)
        ws.column_dimensions["A"].width = 26
        ws.column_dimensions[get_column_letter(len(EXCEL_COLUMNS) + 1)].width = 30

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _daily_package(day: str) -> dict:
    """Everything one daily mail needs: summary numbers, mail bodies, and the
    Excel (one tab per app, bytes) for that shift day."""
    by_app = _rows_for_day(day)
    per_app = [_app_stats(display, rows) for display, rows in by_app.items()]
    plain, html = _render_day_mail(day, per_app)
    notok_count = sum(1 for rows in by_app.values() for r in rows if r.get("result") != "OK")
    return {"day": day, "apps": per_app, "plain": plain, "html": html,
            "excel": _build_day_workbook(per_app, by_app), "notokRows": notok_count}


def _check_day(day: str) -> str:
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="day must look like 2026-11-24")
    return day


@app.get("/api/daily-summary")
async def api_daily_summary(day: str, _: None = Depends(_require_session)):
    """Numbers + ready-made mail text for one shift day (used by fetch_and_mail.py)."""
    pkg = await run_in_threadpool(_daily_package, _check_day(day))
    return {k: pkg[k] for k in ("day", "apps", "plain", "html", "notokRows")}


@app.get("/api/mail-logo")
async def api_mail_logo(_: None = Depends(_require_session)):
    """The small logo for the mail signature (used by fetch_and_mail.py)."""
    return Response(content=_mail_logo_bytes(), media_type="image/png")


@app.get("/download/daily-excel")
async def download_daily_excel(day: str, _: None = Depends(_require_session)):
    """The Excel (one tab per app) for one shift day."""
    pkg = await run_in_threadpool(_daily_package, _check_day(day))
    return Response(
        content=pkg["excel"],
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="DigitalEye_Daily_{day}.xlsx"'},
    )


def _send_daily_report(day: str):
    """Builds the day's mail and sends it. Raises an Exception on any
    problem (caller prints it) so a failure is never silent."""
    import smtplib
    from email.message import EmailMessage

    mail = _config.get("mail") or {}
    host, sender = mail.get("host"), mail.get("sender")
    recipients = mail.get("recipients") or []
    if not host or not sender or not recipients:
        raise ValueError("Mail is not set up. Run: python viewer.py --set-mail")

    pkg = _daily_package(day)
    msg = EmailMessage()
    msg["Subject"] = f"Digital Eye Inspection Report - {day}"
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg.set_content(pkg["plain"])
    msg.add_alternative(pkg["html"], subtype="html")
    msg.get_body(preferencelist=("html",)).add_related(_mail_logo_bytes(), "image", "png", cid=f"<{MAIL_LOGO_CID}>")
    msg.add_attachment(pkg["excel"], maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       filename=f"DigitalEye_Daily_{day}.xlsx")

    port = int(mail.get("port") or 587)
    security = (mail.get("security") or "starttls").lower()   # starttls / ssl / none
    password = _mail_password()
    if security == "ssl":
        server = smtplib.SMTP_SSL(host, port, timeout=60)
    else:
        server = smtplib.SMTP(host, port, timeout=60)
    try:
        if security == "starttls":
            server.starttls()
        if mail.get("username") and password:
            server.login(mail["username"], password)
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except Exception:
            pass


def _mail_scheduler():
    """Background loop: once a day, at/after the send time, mail yesterday's
    report. If the viewer was off at 08:00 it sends when it next starts
    (the same day). Failed sends are retried every 15 minutes, up to 5 times."""
    tries_today = {"day": "", "count": 0, "next": 0.0}
    while True:
        time.sleep(30)
        try:
            mail = _config.get("mail") or {}
            if not mail.get("enabled"):
                continue
            now = datetime.now()
            today = now.strftime("%Y-%m-%d")
            if _config.get("mailLastSentDay") == today:
                continue
            hh, mm = (mail.get("sendTime") or "08:00").split(":")
            if now < now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0):
                continue
            if tries_today["day"] != today:
                tries_today.update(day=today, count=0, next=0.0)
            if tries_today["count"] >= MAIL_MAX_TRIES_PER_DAY or time.time() < tries_today["next"]:
                continue
            tries_today["count"] += 1
            try:
                day = _yesterday_str()
                _send_daily_report(day)
                _config["mailLastSentDay"] = today
                _save_config(_config)
                print(f"[mail] Daily report for {day} sent to {', '.join(mail.get('recipients') or [])}")
            except Exception as e:
                tries_today["next"] = time.time() + MAIL_RETRY_MINUTES * 60
                print(f"[mail] Sending failed (try {tries_today['count']} of {MAIL_MAX_TRIES_PER_DAY}): {e}")
        except Exception as e:
            print(f"[mail] Scheduler error: {e}")


def _cli_set_mail():
    """Admin-only: asks for the mail settings and saves them. Press Enter to
    keep the value shown in [brackets]."""
    import getpass

    old = _config.get("mail") or {}

    def ask(label, key, default=""):
        cur = old.get(key, default)
        val = input(f"{label} [{cur}]: ").strip()
        return val or cur

    print("Daily report mail settings (Enter = keep the value in brackets)")
    host = ask("SMTP host (e.g. smtp.gmail.com)", "host")
    port = int(ask("SMTP port (587 = STARTTLS, 465 = SSL, 25 = plain)", "port", 587))
    security = ask("Security (starttls / ssl / none)", "security", "starttls")
    username = ask("Login user (blank if the server needs no login)", "username")
    sender = ask("Sender address (From)", "sender", username)
    recipients_raw = ask("Recipients (separate with commas)", "recipients", "")
    if isinstance(recipients_raw, list):
        recipients_raw = ", ".join(recipients_raw)
    send_time = ask("Send time, 24h HH:MM", "sendTime", "08:00")
    try:
        datetime.strptime(send_time, "%H:%M")
    except ValueError:
        print("Send time must look like 08:00. Nothing saved.")
        sys.exit(1)
    recipients = [r.strip() for r in recipients_raw.replace(";", ",").split(",") if r.strip()]
    if not host or not sender or not recipients:
        print("Host, sender and at least one recipient are required. Nothing saved.")
        sys.exit(1)

    pw = getpass.getpass("Mail password / app password (Enter = keep current): ")
    if pw:
        _config["mailPassword"] = pw
    _config["mail"] = {"enabled": True, "host": host, "port": port, "security": security.lower(),
                       "username": username, "sender": sender, "recipients": recipients,
                       "sendTime": send_time}
    _save_config(_config)
    print(f"Saved. A report for the previous day will be mailed daily at {send_time} to: {', '.join(recipients)}")
    print("Test it now with:  python viewer.py --send-test-mail")
    print("Restart the viewer so the schedule starts using the new settings.")


def _cli_send_test_mail():
    """Sends the report right now. Optional date: --send-test-mail 2026-11-24
    (default = yesterday). Does NOT count as today's daily mail."""
    idx = sys.argv.index("--send-test-mail")
    day = sys.argv[idx + 1] if idx + 1 < len(sys.argv) and not sys.argv[idx + 1].startswith("--") else _yesterday_str()
    print(f"Sending report for {day} ...")
    try:
        _send_daily_report(day)
    except Exception as e:
        print(f"FAILED: {e}")
        sys.exit(1)
    print("Sent. Check the inbox (and spam folder).")


if __name__ == "__main__":
    if "--set-password" in sys.argv:
        _cli_set_password()
        sys.exit(0)

    if "--set-data-dir" in sys.argv:
        idx = sys.argv.index("--set-data-dir")
        # With a path argument: use it directly (scripted setups).
        # Without one: open a native folder-browse window instead, so
        # there's no path to mistype.
        has_path_arg = idx + 1 < len(sys.argv) and not sys.argv[idx + 1].startswith("--")
        _cli_set_data_dir(sys.argv[idx + 1] if has_path_arg else None)
        sys.exit(0)

    if "--set-mail" in sys.argv:
        _cli_set_mail()
        sys.exit(0)

    if "--send-test-mail" in sys.argv:
        _cli_send_test_mail()
        sys.exit(0)

    local_ip = "0.0.0.0"
    print("Mahindra Digital Eye Vault -- Viewer (read-only)")
    print(f"Data folder: {DATA_DIR}")
    print(f"Listening on: http://{local_ip}:{PORT}  (reachable from the network)")
    if not TLS_CERT:
        print("[warn] Running over plain HTTP. Put this behind HTTPS (reverse proxy, or set")
        print("       VIEWER_TLS_CERT / VIEWER_TLS_KEY) before exposing it beyond a trusted LAN.")

    threading.Thread(target=_warm_caches, daemon=True).start()
    threading.Thread(target=_mail_scheduler, daemon=True).start()

    ssl_kwargs = {}
    if TLS_CERT and TLS_KEY:
        ssl_kwargs = {"ssl_certfile": TLS_CERT, "ssl_keyfile": TLS_KEY}

    try:
        uvicorn.run(app, host="0.0.0.0", port=PORT, **ssl_kwargs)
    except OSError as e:
        # Most commonly a second copy of this exe already running and
        # holding the port -- without this, that crashed with a raw
        # traceback and (launched by double-click) the window closed
        # before anyone could read it, looking like the app just silently
        # refused to start at all.
        print(f"[error] Could not start on port {PORT}: {e}")
        print("        Check Task Manager for another DigitalEyeViewer.exe already running,")
        print(f"        or set VIEWER_PORT to a different port if something else on this PC uses {PORT}.")
        _pause_briefly()
        sys.exit(1)
