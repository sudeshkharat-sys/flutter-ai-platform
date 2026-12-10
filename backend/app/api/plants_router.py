import json
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.config import settings

router = APIRouter(prefix="/plants", tags=["plants"])

# Plants every install starts with. Saved in plants.json the first time.
DEFAULT_PLANTS = [
    {"name": "Nashik Plant 1", "a": "07:00", "b": "15:30", "c": "00:00"},
    {"name": "Haridwar", "a": "06:00", "b": "14:30", "c": "23:10"},
]


class Plant(BaseModel):
    name: str
    a: str  # Shift A start, HH:MM
    b: str  # Shift B start, HH:MM
    c: str  # Shift C start, HH:MM


def read_plants():
    path = settings.plants_file
    if not path.exists():
        return [dict(p) for p in DEFAULT_PLANTS]
    return json.loads(path.read_text(encoding="utf-8"))


def write_plants(plants):
    path = settings.plants_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plants, indent=2), encoding="utf-8")


def valid_time(text):
    try:
        h, m = text.split(":")
        return 0 <= int(h) < 24 and 0 <= int(m) < 60
    except Exception:
        return False


@router.get("")
def list_plants():
    return read_plants()


@router.post("")
def save_plant(plant: Plant):
    """Add a plant, or replace the one with the same name."""
    name = plant.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Plant name is required.")
    for t in (plant.a, plant.b, plant.c):
        if not valid_time(t):
            raise HTTPException(status_code=400, detail="Shift times must look like 06:30.")

    plants = [p for p in read_plants() if p["name"].lower() != name.lower()]
    plants.append({"name": name, "a": plant.a, "b": plant.b, "c": plant.c})
    write_plants(plants)
    return plants


@router.delete("/{name}")
def delete_plant(name: str):
    plants = [p for p in read_plants() if p["name"] != name]
    write_plants(plants)
    return plants
