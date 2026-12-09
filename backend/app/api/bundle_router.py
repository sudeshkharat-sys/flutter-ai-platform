"""
Studio bundle: download everything from one machine, upload it on another.

The bundle is one zip holding
  data.json          -> apps, models, VIN (master) data, engine data
  models/<id>/...    -> the model files (.pt, .tflite, labels ...)
  reference_images/  -> the reference images used by the tasks

After uploading it on a new machine the user only has to press Build.
The apps keep the same id, the same package name and (important) the same
build number, so the new APK is a normal update of the old one on the phone
and nothing on the phone is wiped.
"""
import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from app.config import settings
from app.connectors.state_db import StateDBConnector
from app.queries import (
    EngineDataQueries,
    MasterDataQueries,
    ModelAssetQueries,
    ProjectQueries,
)

router = APIRouter(prefix="/bundle", tags=["bundle"])

BUNDLE_FORMAT = 1
MODEL_PATH_COLUMNS = ["pt_path", "tflite_path", "labels_path", "charset_path", "meta_path"]


def get_db_connector():
    connector = StateDBConnector()
    try:
        yield connector
    finally:
        pass


def to_json_value(value):
    """Turn a database value into something json.dumps can write."""
    if value is None or isinstance(value, (str, int, float, bool, list, dict)):
        return value
    return str(value)  # datetimes and anything else


def clean_rows(rows):
    return [{key: to_json_value(val) for key, val in row.items()} for row in rows]


def is_safe_name(name):
    """A single file or folder name, no path tricks."""
    return bool(name) and "/" not in name and "\\" not in name and ".." not in name


def model_dir_of(asset):
    """Folder on this machine that holds the files of one model."""
    folder = settings.models_dir / asset["id"]
    if folder.exists():
        return folder
    if asset.get("pt_path"):
        return Path(asset["pt_path"]).parent
    return folder


def relative_to_model_dir(path_text, asset_id):
    """'C:\\x\\models\\<id>\\sub\\a.tflite' -> 'sub/a.tflite'  (works for / and \\)."""
    text = path_text.replace("\\", "/")
    marker = f"/{asset_id}/"
    if marker in text:
        return text.split(marker, 1)[1]
    return text.split("/")[-1]


# --------------------------------------------------------------------------
# Download
# --------------------------------------------------------------------------
def build_bundle(db, apps):
    """Make the zip for the given apps (only their models and images)."""
    # Models used by these apps
    model_ids = []
    for app in apps:
        ids = app.get("model_asset_ids") or []
        if isinstance(ids, str):
            ids = json.loads(ids)
        if app.get("model_asset_id"):
            ids = ids + [app["model_asset_id"]]
        for model_id in ids:
            if model_id not in model_ids:
                model_ids.append(model_id)

    models = []
    for model_id in model_ids:
        models += db.execute_query(ModelAssetQueries.GET_MODEL_BY_ID, {"id": model_id})

    apps = clean_rows(apps)
    models = clean_rows(models)
    master = clean_rows(db.execute_query(MasterDataQueries.GET_ALL_MAPPINGS))
    engine = clean_rows(db.execute_query(EngineDataQueries.GET_ALL_MAPPINGS))

    data = {
        "format": BUNDLE_FORMAT,
        "app_projects": apps,
        "model_assets": models,
        "master_model_mappings": master,
        "engine_model_mappings": engine,
    }

    # Written to a file on disk (not kept in memory): models can be hundreds of MB
    temp_zip = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
    temp_zip.close()
    with zipfile.ZipFile(temp_zip.name, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("data.json", json.dumps(data, indent=2), compress_type=zipfile.ZIP_DEFLATED)

        # Model files
        for asset in models:
            folder = model_dir_of(asset)
            if not folder.exists():
                continue
            for file in folder.rglob("*"):
                if file.is_file():
                    inside = file.relative_to(folder).as_posix()
                    zf.write(file, f"models/{asset['id']}/{inside}")

        # Reference images: only the ones these apps use
        apps_text = json.dumps(apps)
        if settings.reference_images_dir.exists():
            for file in settings.reference_images_dir.iterdir():
                if file.is_file() and file.name in apps_text:
                    zf.write(file, f"reference_images/{file.name}")

    return temp_zip.name


@router.get("/export/{app_id}")
def export_one_app(app_id: str, db: StateDBConnector = Depends(get_db_connector)):
    """Download Build for one app."""
    rows = db.execute_query(ProjectQueries.GET_PROJECT_BY_ID, {"id": app_id})
    if not rows:
        raise HTTPException(status_code=404, detail="App project not found")

    safe_name = re.sub(r"[^a-z0-9]+", "_", rows[0]["name"].lower()).strip("_") or "app"
    zip_path = build_bundle(db, rows)
    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename=f"{safe_name}_build.zip",
        background=BackgroundTask(os.remove, zip_path),  # delete the temp file after sending
    )


# --------------------------------------------------------------------------
# Upload
# --------------------------------------------------------------------------
def restore_files(zf, models):
    """Copy model files and reference images from the zip to this machine."""
    for name in zf.namelist():
        if name.endswith("/"):
            continue
        parts = name.split("/")

        if parts[0] == "models" and len(parts) >= 3:
            if not all(is_safe_name(p) for p in parts[1:]):
                continue  # skip anything suspicious
            target = settings.models_dir.joinpath(*parts[1:])
        elif parts[0] == "reference_images" and len(parts) == 2 and is_safe_name(parts[1]):
            target = settings.reference_images_dir / parts[1]
        else:
            continue

        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(name) as source, open(target, "wb") as out:
            shutil.copyfileobj(source, out)


def save_model_assets(db, models):
    for asset in models:
        asset = dict(asset)
        # Point every file path to this machine's models folder
        new_dir = settings.models_dir / asset["id"]
        for column in MODEL_PATH_COLUMNS:
            if asset.get(column):
                inside = relative_to_model_dir(asset[column], asset["id"])
                asset[column] = str(new_dir / inside)
        # Older bundles may miss a column: fill it so the insert never fails
        for column in MODEL_PATH_COLUMNS + ["error_message", "conversion_log"]:
            asset.setdefault(column, None)
        asset.setdefault("status", "pending")
        asset.setdefault("input_size", 640)
        asset.setdefault("vision_platform_url", "")
        asset.setdefault("vision_platform_token", "")
        asset["classes"] = json.dumps(asset.get("classes") or [])
        asset["model_kind"] = asset.get("model_kind") or "detector"

        # Replace the model if it is already here
        db.execute_update(ModelAssetQueries.DELETE_MODEL, {"id": asset["id"]})
        db.execute_insert(ModelAssetQueries.INSERT_MODEL, asset)


def save_apps(db, apps):
    for app in apps:
        old = db.execute_query(ProjectQueries.GET_PROJECT_BY_ID, {"id": app["id"]})
        params = {
            "id": app["id"],
            "name": app["name"],
            "package_name": app["package_name"],
            "model_asset_id": app.get("model_asset_id"),
            "model_asset_ids": json.dumps(app.get("model_asset_ids") or []),
            "inspection_tasks": json.dumps(app.get("inspection_tasks") or []),
            "canvas_state": json.dumps(app.get("canvas_state") or []),
            "app_settings": json.dumps(app.get("app_settings") or {}),
            "build_status": "idle",   # the old APK is not part of the bundle
            "build_log": "",
            "build_step": "",
            "apk_path": "",
        }
        if old:
            db.execute_update(ProjectQueries.UPDATE_PROJECT, params)
        else:
            db.execute_insert(ProjectQueries.INSERT_PROJECT, params)

        # Keep the build number: a lower one would be refused by the phone.
        db.execute_update(
            ProjectQueries.RAISE_BUILD_NUMBER,
            {"id": app["id"], "build_number": int(app.get("build_number") or 0)},
        )


@router.post("/import")
def import_bundle(file: UploadFile = File(...), db: StateDBConnector = Depends(get_db_connector)):
    # Save the upload to disk first (not into memory)
    temp_zip = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
    try:
        shutil.copyfileobj(file.file, temp_zip)
        temp_zip.close()
        return restore_bundle(db, temp_zip.name)
    finally:
        os.remove(temp_zip.name)


def restore_bundle(db, zip_path):
    try:
        zf = zipfile.ZipFile(zip_path)
        data = json.loads(zf.read("data.json"))
    except (zipfile.BadZipFile, KeyError, ValueError):
        raise HTTPException(status_code=400, detail="This is not a Studio bundle zip.")

    if data.get("format") != BUNDLE_FORMAT:
        raise HTTPException(status_code=400, detail="Unknown bundle version.")

    models = data.get("model_assets", [])
    apps = data.get("app_projects", [])
    master = data.get("master_model_mappings", [])
    engine = data.get("engine_model_mappings", [])

    # Files first, then the database rows that point to them
    try:
        restore_files(zf, models)
    finally:
        zf.close()  # must be closed, or Windows cannot delete the temp file
    save_model_assets(db, models)
    save_apps(db, apps)

    for row in master:
        db.execute_update(MasterDataQueries.UPSERT_MAPPING, row)
    for row in engine:
        db.execute_update(EngineDataQueries.UPSERT_MAPPING, row)

    return {
        "apps": len(apps),
        "models": len(models),
        "master_rows": len(master),
        "engine_rows": len(engine),
    }
