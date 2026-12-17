"""
Leftover data on the local disk.

Deleting an app or a model from the dashboard only removes its database row. Its
folder on the disk stays:
  data/exports/<app id>     the generated Flutter project and the built APK
  data/models/<model id>    the uploaded .pt / .tflite files
This router lists those folders that no longer belong to anything in the database
(so the dashboard can show them) and deletes the ones the user selects.
"""
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.config import settings
from app.connectors.state_db import StateDBConnector

router = APIRouter(prefix="/storage", tags=["storage"])

_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# kind -> (folder, table that lists the ids still in use)
_KINDS = {
    "app": (lambda: Path(settings.exports_dir), "app_projects"),
    "model": (lambda: Path(settings.models_dir), "model_assets"),
}


def get_db_connector():
    yield StateDBConnector()


def _ids_in_db(db: StateDBConnector, table: str) -> set:
    rows = db.execute_query(f"SELECT id FROM {table}", {})   # table names come from _KINDS only
    return {str(r["id"]) for r in rows}


def _folder_size(path: Path) -> int:
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def _app_name_hint(folder: Path) -> str:
    """The deleted app's Flutter name, read from its pubspec.yaml, when there is one."""
    for pattern in ("*/pubspec.yaml", "*/*/pubspec.yaml"):
        for pubspec in folder.glob(pattern):
            try:
                for line in pubspec.read_text(errors="ignore").splitlines():
                    if line.startswith("name:"):
                        return line.split(":", 1)[1].strip()
            except OSError:
                pass
    return ""


def _safe_folder(kind: str, item_id: str) -> Path:
    """The folder for this id, only if it is a plain folder directly inside the data folder."""
    if kind not in _KINDS:
        raise HTTPException(status_code=400, detail=f"Unknown kind: {kind}")
    if not _SAFE_ID.match(item_id or ""):
        raise HTTPException(status_code=400, detail="Bad id")
    base = _KINDS[kind][0]().resolve()
    folder = base / item_id
    if folder.is_symlink() or folder.resolve().parent != base:
        raise HTTPException(status_code=400, detail="Bad folder")
    return folder


@router.get("/leftovers")
def list_leftovers(db: StateDBConnector = Depends(get_db_connector)):
    """Folders on the disk whose app / model is no longer in the database, biggest first."""
    items = []
    for kind, (base_of, table) in _KINDS.items():
        base = base_of()
        if not base.is_dir():
            continue
        in_use = _ids_in_db(db, table)
        for folder in base.iterdir():
            if not folder.is_dir() or folder.is_symlink() or folder.name in in_use:
                continue
            if not _SAFE_ID.match(folder.name):
                continue
            try:
                modified = datetime.fromtimestamp(folder.stat().st_mtime).isoformat(timespec="seconds")
            except OSError:
                modified = ""
            items.append({
                "kind": kind,
                "id": folder.name,
                "label": _app_name_hint(folder) if kind == "app" else "",
                "bytes": _folder_size(folder),
                "modified": modified,
            })
    items.sort(key=lambda i: i["bytes"], reverse=True)
    return {"items": items, "total_bytes": sum(i["bytes"] for i in items)}


class LeftoverRef(BaseModel):
    kind: str
    id: str


class LeftoverDelete(BaseModel):
    items: List[LeftoverRef]


@router.post("/leftovers/delete")
def delete_leftovers(body: LeftoverDelete, db: StateDBConnector = Depends(get_db_connector)):
    """Deletes the selected folders. Each one is checked again: a folder whose app / model
    is still in the database is refused, so a live app can never be deleted from here."""
    in_use = {kind: _ids_in_db(db, table) for kind, (_b, table) in _KINDS.items()}
    deleted, failed, freed = [], [], 0
    for ref in body.items:
        folder = _safe_folder(ref.kind, ref.id)
        if ref.id in in_use[ref.kind]:
            failed.append({"kind": ref.kind, "id": ref.id, "reason": "still in use"})
            continue
        if not folder.exists():
            continue
        size = _folder_size(folder)
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():
            failed.append({"kind": ref.kind, "id": ref.id, "reason": "could not delete everything (a file is open?)"})
        else:
            deleted.append({"kind": ref.kind, "id": ref.id})
            freed += size
    return {"deleted": deleted, "failed": failed, "freed_bytes": freed}
