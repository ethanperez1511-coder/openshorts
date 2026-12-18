"""Personal studio data for a self-hosted install: the campaign tracker,
campaign presets, posting schedule and batch queue the dashboard keeps.

Plain JSON files under ``STUDIO_DATA_DIR`` (default ``studio_data/``, next to
the code, so they survive container rebuilds through the bind mount). Each
collection is one list of objects that the dashboard reads whole and writes
whole: a single person's notes, not a database. Self-host only: with
``BILLING_ENABLED`` the routes answer 404, so a hosted deployment never
exposes one shared file to every account.
"""
import json
import os
import threading

from fastapi import APIRouter, HTTPException, Request

from jsonfile import write_json_atomic

router = APIRouter()

COLLECTIONS = {"campaigns", "presets", "schedule", "batch", "watchers", "watch_state"}
# Written only by the backend (source_watcher.py); the dashboard just reads it.
SERVER_ONLY = {"watch_state"}
MAX_BYTES = 2 * 1024 * 1024
_lock = threading.Lock()


def _enabled():
    return os.environ.get("BILLING_ENABLED", "").strip().lower() not in ("1", "true", "yes")


def _dir():
    path = os.environ.get("STUDIO_DATA_DIR", "studio_data")
    os.makedirs(path, exist_ok=True)
    return path


def _path(name):
    if name not in COLLECTIONS:
        raise HTTPException(status_code=404, detail="Unknown collection")
    return os.path.join(_dir(), f"{name}.json")


def read_items(name):
    try:
        with open(_path(name)) as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return []
    items = data.get("items") if isinstance(data, dict) else None
    return items if isinstance(items, list) else []


@router.get("/api/studio/{name}")
async def get_collection(name: str):
    if not _enabled():
        raise HTTPException(status_code=404, detail="Not found")
    return {"items": read_items(name)}


@router.put("/api/studio/{name}")
async def put_collection(name: str, request: Request):
    if not _enabled():
        raise HTTPException(status_code=404, detail="Not found")
    raw = await request.body()
    if len(raw) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="Too much data")
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Body must be JSON")
    items = body.get("items") if isinstance(body, dict) else None
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise HTTPException(status_code=400, detail="'items' must be a list of objects")
    if name in SERVER_ONLY:
        raise HTTPException(status_code=403, detail="This collection is written by the server")
    write_items(name, items)
    return {"ok": True, "count": len(items)}


def write_items(name, items):
    """Replace a collection (used by the PUT route and by source_watcher)."""
    path = _path(name)
    with _lock:
        write_json_atomic(path, {"items": items}, indent=2)
