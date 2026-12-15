"""
tester_pack.py -- "Download Tester Pack": a zip with the APK tester platform (apk_tester/) and THIS app's
models + settings already inside, so on the PC you unzip it, double-click run.bat and test a photo.

Layout of the zip:
    apk_tester/              app.py, ocr_seg.py, index.html, run.bat, requirements.txt, README.md
    apk_tester/lighting_test/    the light filters (lighting_test.py, more_filters.py)
    apk_tester/builds/<app>/     models/model_N.tflite, labels_N.txt, charset_N.txt, meta_N.json,
                                 models_manifest.json, tester_config.json   (same as inside the APK)
"""
import io
import json
import os
import re
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
TESTER_DIR = REPO_ROOT / "apk_tester"
FILTER_DIR = REPO_ROOT / "lighting_test"
TESTER_FILES = ["app.py", "ocr_seg.py", "index.html", "run.bat", "requirements.txt", "README.md"]
FILTER_FILES = ["lighting_test.py", "more_filters.py"]


def _safe(name):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name or "app")).strip("_") or "app"


def build_tester_pack(app_name, flutter_zip_bytes, model_assets):
    """-> zip bytes. [flutter_zip_bytes] is generate_flutter_project()'s result (for the manifest + config);
    [model_assets] are the same model rows, in the same order, that were given to the generator."""
    if not TESTER_DIR.is_dir():
        raise ValueError(f"The tester files were not found on the server ({TESTER_DIR}).")

    base = f"apk_tester/builds/{_safe(app_name)}"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in TESTER_FILES:
            if (TESTER_DIR / f).exists():
                z.write(TESTER_DIR / f, f"apk_tester/{f}")
        for f in FILTER_FILES:
            if (FILTER_DIR / f).exists():
                z.write(FILTER_DIR / f, f"apk_tester/lighting_test/{f}")

        # settings of the app (the same two files the APK carries)
        with zipfile.ZipFile(io.BytesIO(flutter_zip_bytes)) as fz:
            for name in fz.namelist():
                for want in ("assets/models_manifest.json", "assets/tester_config.json"):
                    if name.endswith(want):
                        z.writestr(f"{base}/{want.split('/')[-1]}", fz.read(name))

        # models, named like inside the APK (same index as in the generated app)
        count = 0
        for idx, ma in enumerate(model_assets):
            if not ma.get("tflite_path") or not os.path.exists(ma["tflite_path"]):
                continue
            z.write(ma["tflite_path"], f"{base}/models/model_{idx}.tflite")
            classes = ma.get("classes", [])
            if isinstance(classes, str):
                classes = json.loads(classes)
            z.writestr(f"{base}/models/labels_{idx}.txt", "\n".join(classes or []))
            if ma.get("charset_path") and os.path.exists(ma["charset_path"]):
                z.write(ma["charset_path"], f"{base}/models/charset_{idx}.txt")
            if ma.get("meta_path") and os.path.exists(ma["meta_path"]):
                z.write(ma["meta_path"], f"{base}/models/meta_{idx}.json")
            count += 1
        if count == 0:
            raise ValueError("This app has no converted .tflite models yet (add a model and wait for the conversion).")
    return out.getvalue()
