"""The Brain in the dashboard: its report, the weekly report, and the
background loop that measures our posts (TRACK_ENABLED=1, every
TRACK_INTERVAL_MINUTES, default 30). Self-host only."""
import os
import threading
import time

from fastapi import APIRouter, HTTPException

import studio_store

from . import report, store, track

router = APIRouter()
_state = {"last_track": None, "last_error": None, "measured": 0}
_started = False
_lock = threading.Lock()


def _check():
    if not studio_store._enabled():
        raise HTTPException(status_code=404, detail="Not found")


def _read(name):
    try:
        with open(store.path(name)) as f:
            return f.read()
    except OSError:
        return ""


def track_now(log=print):
    with _lock:
        con = store.connect()
        try:
            n = track.run_once(con, studio_store.read_items, studio_store.write_items, log=log)
            track.weekly(con, store.path("WEEKLY.md"))
            _state.update(last_track=time.time(), measured=n, last_error=None)
            return n
        except Exception as e:
            _state["last_error"] = f"{type(e).__name__}: {e}"[:300]
            raise
        finally:
            con.close()


def _loop():
    every = max(10, int(float(os.environ.get("TRACK_INTERVAL_MINUTES", "30") or 30))) * 60
    time.sleep(90)  # let the server finish starting
    while True:
        try:
            track_now(log=lambda *a: print("[track]", *a, flush=True))
        except Exception as e:
            print(f"[track] round failed: {type(e).__name__}: {e}", flush=True)
        time.sleep(every)


def start():
    global _started
    if _started or os.environ.get("TRACK_ENABLED", "1") != "1" or not studio_store._enabled():
        return
    _started = True
    threading.Thread(target=_loop, name="post-tracker", daemon=True).start()


@router.get("/api/brain")
def brain():
    _check()
    con = store.connect()
    try:
        counts = report.counts(con)
        posts = con.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
    finally:
        con.close()
    return {"brain_md": _read("BRAIN.md"), "weekly_md": _read("WEEKLY.md"),
            "counts": counts | {"our posts tracked": posts}, "tracker": dict(_state),
            "tracking": _started}


@router.post("/api/brain/track")
def brain_track():
    _check()
    n = track_now(log=lambda *a: None)
    return {"measured": n}
