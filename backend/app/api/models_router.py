import io
import logging
import json
import os
import re
import shutil
import zipfile
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse, Response
from app.connectors.state_db import StateDBConnector
from app.queries import ModelAssetQueries
from app.schemas.base import ModelAssetResponse, ModelAssetStatus
from app.tasks.convert_model import convert_model_to_tflite
from app.config import settings
import uuid

router = APIRouter(prefix="/models", tags=["models"])

def get_db_connector():
    connector = StateDBConnector()
    try:
        yield connector
    finally:
        pass

@router.get("", response_model=list[ModelAssetResponse])
def list_models(db: StateDBConnector = Depends(get_db_connector)):
    rows = db.execute_query(ModelAssetQueries.GET_ALL_MODELS)
    return rows

def extract_classes_from_pt(pt_path: str) -> list[str]:
    """Helper to load a .pt model and extract class names, in the model's
    actual output-index order (0, 1, 2, ...). Ultralytics can hand back
    model.names with either int or str keys depending on version/how the
    checkpoint was saved -- sorting the keys directly breaks for any model
    with 10+ classes when they come back as strings ('0','1','10','11',...
    '2',... sorts lexicographically, not numerically), silently scrambling
    which label goes with which detection index for every class from index
    10 onward. Sorting by int(key) keeps it correct either way."""
    from ultralytics import YOLO
    try:
        model = YOLO(pt_path)
        if hasattr(model, 'names') and model.names:
            return [model.names[k] for k in sorted(model.names.keys(), key=lambda k: int(k))]
    except Exception as e:
        print(f"Error extracting classes: {e}")
    return []

def extract_imgsz_from_pt(pt_path: str) -> int | None:
    """Training image size recorded in a checkpoint (what a classifier was
    trained at and must be fed at), or None when it isn't stored."""
    from ultralytics import YOLO
    try:
        v = (getattr(YOLO(pt_path), "overrides", None) or {}).get("imgsz")
        if isinstance(v, (list, tuple)):
            v = v[0] if v else None
        return int(v) if v else None
    except Exception as e:
        print(f"Error reading imgsz: {e}")
        return None


def model_task_of_pt(pt_path: str) -> str | None:
    """'detect' / 'segment' / 'classify' ... of a checkpoint, or None."""
    from ultralytics import YOLO
    try:
        return getattr(YOLO(pt_path), "task", None)
    except Exception as e:
        print(f"Error reading task: {e}")
        return None


@router.post("/extract-classes")
def extract_classes_from_file(file: UploadFile = File(...)):
    """Temporary upload to just extract classes from a .pt file."""
    if not file.filename.endswith(".pt"):
        raise HTTPException(status_code=422, detail="Only .pt model files are supported.")
    
    temp_id = str(uuid.uuid4())
    temp_path = settings.models_dir / f"temp_{temp_id}.pt"
    
    try:
        with open(temp_path, "wb") as f:
            shutil.copyfileobj(file.file, f)
        
        classes = extract_classes_from_pt(str(temp_path))
        # "classify" lets the New App screen pre-select model kind "Classifier".
        return {"classes": classes, "task": model_task_of_pt(str(temp_path))}
    finally:
        if temp_path.exists():
            temp_path.unlink()

@router.post("/{model_asset_id}/detect-classes")
def detect_model_classes(model_asset_id: str, db: StateDBConnector = Depends(get_db_connector)):
    """Re-reads class names straight from the .pt checkpoint and saves them,
    in the model's real output-index order -- lets an already-uploaded model
    be fixed (e.g. after the extract_classes_from_pt ordering bug) without
    re-uploading the .pt file. Rebuild/regenerate the app afterwards so the
    corrected labels.txt actually reaches the APK."""
    rows = db.execute_query(ModelAssetQueries.GET_MODEL_BY_ID, {"id": model_asset_id})
    if not rows:
        raise HTTPException(status_code=404, detail="Model asset or .pt file not found")

    asset = rows[0]
    if not asset["pt_path"]:
        raise HTTPException(status_code=404, detail="Model asset missing pt_path")

    classes = extract_classes_from_pt(asset["pt_path"])
    if classes:
        db.execute_update(ModelAssetQueries.UPDATE_MODEL_CLASSES, {
            "id": model_asset_id,
            "classes": json.dumps(classes),
        })
        # If this model already converted, its labels.txt was written from
        # the (possibly wrongly-ordered) classes at conversion time -- fix it
        # in place rather than making the user wait through a full .pt ->
        # tflite re-export just to correct label order.
        if asset.get("labels_path"):
            try:
                Path(asset["labels_path"]).write_text("\n".join(classes))
            except OSError as e:
                print(f"Could not rewrite labels.txt for {model_asset_id}: {e}")

    return {"classes": classes}

@router.post("/upload", response_model=ModelAssetResponse)
def upload_model(
    file: UploadFile = File(...),
    model_name: str = Form(...),
    classes: str = Form(None),
    input_size: int = Form(640),
    model_kind: str = Form("detector"),
    db: StateDBConnector = Depends(get_db_connector),
):
    if not file.filename.endswith(".pt"):
        raise HTTPException(status_code=422, detail="Only .pt model files are supported.")
    if model_kind not in ("detector", "detector_char_only", "classifier"):
        raise HTTPException(status_code=422, detail="model_kind must be one of: detector, detector_char_only, classifier")

    class_list = []
    if classes:
        try:
            class_list = json.loads(classes)
        except Exception:
            raise HTTPException(status_code=422, detail="classes must be a JSON array.")

    asset_id = str(uuid.uuid4())
    model_dir = settings.models_dir / asset_id
    model_dir.mkdir(parents=True, exist_ok=True)
    pt_path = model_dir / "model.pt"

    with open(pt_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    task = model_task_of_pt(str(pt_path))
    if model_kind == "classifier":
        if task != "classify":
            shutil.rmtree(model_dir, ignore_errors=True)
            raise HTTPException(status_code=422, detail=f"This is a '{task}' model, not a classifier. Upload the classifier_best.pt downloaded from ai-vision-platform (Models > Classifier).")
        # A classifier has to be fed at the size it was trained at; the app
        # builder has no field for it, so read it from the checkpoint.
        input_size = extract_imgsz_from_pt(str(pt_path)) or 224
        # The classes must be the model's own, in output-index order.
        class_list = extract_classes_from_pt(str(pt_path)) or class_list
    elif task == "classify":
        shutil.rmtree(model_dir, ignore_errors=True)
        raise HTTPException(status_code=422, detail="This is a classifier model. Choose model kind 'Classifier'.")

    if not class_list:
        class_list = extract_classes_from_pt(str(pt_path))

    params = {
        "id": asset_id,
        "vision_project_id": asset_id,
        "vision_project_name": model_name,
        "model_type": "uploaded",
        "model_kind": model_kind,
        "classes": json.dumps(class_list),
        "pt_path": str(pt_path),
        "tflite_path": None,
        "labels_path": None,
        "charset_path": None,
        "meta_path": None,
        "status": "pending",
        "error_message": None,
        "conversion_log": "",
        "input_size": input_size,
        "vision_platform_url": "",
        "vision_platform_token": ""
    }

    db.execute_insert(ModelAssetQueries.INSERT_MODEL, params)

    convert_model_to_tflite.delay(asset_id)

    rows = db.execute_query(ModelAssetQueries.GET_MODEL_BY_ID, {"id": asset_id})
    return rows[0]

@router.post("/{model_asset_id}/replace-pt", response_model=ModelAssetResponse)
def replace_model_pt(
    model_asset_id: str,
    file: UploadFile = File(...),
    db: StateDBConnector = Depends(get_db_connector),
):
    """Swap in an updated .pt for an existing model and re-convert it.

    The model keeps its id, so every app / task that already points at it keeps
    its per-class Mandatory / Ignore rules and wiring -- nothing has to be set
    up again (uploading as a new model would give it a new id and lose all of
    that). Rules are keyed by class name, so they carry over for every class
    that still exists in the new .pt. Rebuild the app afterwards to bundle the
    new model.
    """
    rows = db.execute_query(ModelAssetQueries.GET_MODEL_BY_ID, {"id": model_asset_id})
    if not rows:
        raise HTTPException(status_code=404, detail="Model asset not found")
    asset = rows[0]
    if not file.filename.endswith(".pt"):
        raise HTTPException(status_code=422, detail="Only .pt model files are supported.")
    if not asset["pt_path"]:
        raise HTTPException(status_code=422, detail="This model was not built from a .pt (e.g. an OCR bundle), so its .pt cannot be replaced.")
    if asset["status"] == "converting":
        raise HTTPException(status_code=409, detail="This model is being converted right now. Try again when it finishes.")

    model_dir = Path(asset["pt_path"]).parent
    new_pt = model_dir / "new_upload.pt"
    with open(new_pt, "wb") as f:
        shutil.copyfileobj(file.file, f)

    task = model_task_of_pt(str(new_pt))
    is_classifier = asset["model_kind"] == "classifier"
    if is_classifier and task != "classify":
        new_pt.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=f"This is a '{task}' model, but the model being replaced is a classifier.")
    if not is_classifier and task == "classify":
        new_pt.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="This is a classifier .pt, but the model being replaced is a detector.")

    input_size = (extract_imgsz_from_pt(str(new_pt)) or 224) if is_classifier else asset["input_size"]
    class_list = extract_classes_from_pt(str(new_pt)) or []

    # Clear the previous export so the converter cannot pick up the old .tflite.
    for child in model_dir.iterdir():
        if child == new_pt:
            continue
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
    pt_path = model_dir / "model.pt"
    new_pt.replace(pt_path)

    db.execute_update(ModelAssetQueries.REPLACE_MODEL_PT, {
        "id": model_asset_id,
        "classes": json.dumps(class_list),
        "input_size": input_size,
    })
    convert_model_to_tflite.delay(model_asset_id)

    rows = db.execute_query(ModelAssetQueries.GET_MODEL_BY_ID, {"id": model_asset_id})
    return rows[0]


@router.post("/upload-ocr", response_model=ModelAssetResponse)
def upload_ocr_model(
    tflite_file: UploadFile = File(...),
    charset_file: UploadFile = File(...),
    model_name: str = Form(...),
    model_kind: str = Form(...),
    input_size: int = Form(640),
    meta_file: UploadFile = File(None),
    db: StateDBConnector = Depends(get_db_connector),
):
    """
    Register an already-built OCR model bundle (a `.tflite` exported from
    ai-vision-platform's OCR trainer, plus its charset/labels sidecar and
    optional meta.json). For model_kind "ocr_value" (the whole-word reader,
    e.g. PETROL / DIESEL) the "charset" file is ai-vision's value_labels.txt
    (one word per line, in the model's output order). Unlike /upload, this is NOT a YOLO .pt -- it's
    already tflite, so it's registered directly with status="ready" and
    never queued for conversion.
    """
    if model_kind not in ("detector", "ocr_cnn", "ocr_crnn", "ocr_value"):
        raise HTTPException(status_code=422, detail="model_kind must be one of: detector, ocr_cnn, ocr_crnn, ocr_value")
    if not tflite_file.filename.endswith(".tflite"):
        raise HTTPException(status_code=422, detail="tflite_file must be a .tflite file.")

    asset_id = str(uuid.uuid4())
    model_dir = settings.models_dir / asset_id
    model_dir.mkdir(parents=True, exist_ok=True)

    tflite_path = model_dir / "model.tflite"
    with open(tflite_path, "wb") as f:
        shutil.copyfileobj(tflite_file.file, f)

    charset_path = model_dir / "charset.txt"
    with open(charset_path, "wb") as f:
        shutil.copyfileobj(charset_file.file, f)
    class_list = [
        line.strip() for line in charset_path.read_text().splitlines() if line.strip()
    ]

    meta_path = None
    if meta_file is not None and meta_file.filename:
        meta_path = model_dir / "meta.json"
        with open(meta_path, "wb") as f:
            shutil.copyfileobj(meta_file.file, f)

    params = {
        "id": asset_id,
        "vision_project_id": asset_id,
        "vision_project_name": model_name,
        "model_type": "uploaded",
        "model_kind": model_kind,
        "classes": json.dumps(class_list),
        "pt_path": None,
        "tflite_path": str(tflite_path),
        "labels_path": str(charset_path),
        "charset_path": str(charset_path),
        "meta_path": str(meta_path) if meta_path else None,
        "status": "ready",
        "error_message": None,
        "conversion_log": "Registered pre-built OCR tflite bundle -- no conversion needed.\n",
        "input_size": input_size,
        "vision_platform_url": "",
        "vision_platform_token": "",
    }

    db.execute_insert(ModelAssetQueries.INSERT_OCR_MODEL, params)

    rows = db.execute_query(ModelAssetQueries.GET_MODEL_BY_ID, {"id": asset_id})
    return rows[0]


@router.get("/{model_asset_id}", response_model=ModelAssetResponse)
def get_model(model_asset_id: str, db: StateDBConnector = Depends(get_db_connector)):
    rows = db.execute_query(ModelAssetQueries.GET_MODEL_BY_ID, {"id": model_asset_id})
    if not rows:
        raise HTTPException(status_code=404, detail="Model asset not found")
    return rows[0]

@router.get("/{model_asset_id}/status", response_model=ModelAssetStatus)
def get_model_status(model_asset_id: str, db: StateDBConnector = Depends(get_db_connector)):
    rows = db.execute_query(ModelAssetQueries.GET_MODEL_BY_ID, {"id": model_asset_id})
    if not rows:
        raise HTTPException(status_code=404, detail="Model asset not found")
    
    asset = rows[0]
    return ModelAssetStatus(
        id=asset["id"],
        status=asset["status"],
        error_message=asset["error_message"],
        tflite_path=asset["tflite_path"],
    )

@router.get("/{model_asset_id}/download-pt")
def download_pt(model_asset_id: str, db: StateDBConnector = Depends(get_db_connector)):
    """Download the original uploaded .pt model file, e.g. to resume training."""
    rows = db.execute_query(ModelAssetQueries.GET_MODEL_BY_ID, {"id": model_asset_id})
    if not rows:
        raise HTTPException(status_code=404, detail="Model asset not found")

    asset = rows[0]
    if not asset["pt_path"]:
        raise HTTPException(status_code=404, detail="Model asset missing pt_path")

    if not os.path.exists(asset["pt_path"]):
        raise HTTPException(status_code=404, detail="PT file not found on disk")

    filename = f"{asset['vision_project_name'].lower().replace(' ', '_')}.pt"
    return FileResponse(
        asset["pt_path"],
        media_type="application/octet-stream",
        filename=filename,
    )

@router.get("/{model_asset_id}/download-tflite")
def download_tflite(model_asset_id: str, db: StateDBConnector = Depends(get_db_connector)):
    """Download the phone model (.tflite) and its labels.txt together in one zip."""
    rows = db.execute_query(ModelAssetQueries.GET_MODEL_BY_ID, {"id": model_asset_id})
    if not rows:
        raise HTTPException(status_code=404, detail="Model asset not found")

    asset = rows[0]
    tflite_path = asset["tflite_path"]
    if not tflite_path or not os.path.exists(tflite_path):
        raise HTTPException(status_code=404, detail=f"TFLite file not found on disk: {tflite_path}")

    try:
        base = "".join(c if c.isalnum() else "_" for c in asset["vision_project_name"].lower()) or "model"
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(tflite_path, f"{base}.tflite")
            labels_path = asset.get("labels_path")
            if labels_path and os.path.exists(labels_path):
                z.write(labels_path, "labels.txt")
        data = buffer.getvalue()
    except Exception as e:
        # a clear JSON error (an unhandled crash reaches the browser only as "Network Error")
        logging.getLogger(__name__).error("Could not make the zip: %s", e)
        raise HTTPException(status_code=500, detail="Could not make the zip")

    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{base}_tflite.zip"'},
    )

@router.delete("/{model_asset_id}")
def delete_model(model_asset_id: str, db: StateDBConnector = Depends(get_db_connector)):
    deleted = db.execute_update(ModelAssetQueries.DELETE_MODEL, {"id": model_asset_id})
    if deleted == 0:
        raise HTTPException(status_code=404, detail="Model asset not found")
    # also remove the model's files (.pt / .tflite), so they do not fill the disk
    if re.match(r"^[A-Za-z0-9_-]{1,64}$", model_asset_id):
        shutil.rmtree(settings.models_dir / model_asset_id, ignore_errors=True)
    return {"deleted": True}
