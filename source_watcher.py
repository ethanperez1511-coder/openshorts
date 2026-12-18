"""Source watcher (self-host): find new videos the moment they are posted and
send them to the clipper.

Each watcher in the ``watchers`` studio collection follows one source:

- ``youtube``: a channel (``@handle``, channel URL or ``UC...`` id), read from
  YouTube's public RSS feed. No API key, no quota.
- ``kick``: a channel slug (``tjr`` or ``kick.com/tjr``). Its finished stream
  replays (VODs) are read from Kick's public channel API, and whether it is
  live right now is recorded for the dashboard.

A new upload that passes the watcher's filters (skip words such as
"gambling", Shorts, a maximum length) is sent to ``/api/process`` with the
watcher's preset when ``autoStart`` is on and the server has a Gemini key
(``GEMINI_API_KEY`` in .env), else it is listed as found for a one-click send.
The first check of a new watcher only remembers what is already there, so
turning one on never floods the queue with a channel's whole back catalogue
(``backfill`` queues the newest N instead).

What happened is kept in the server-only ``watch_state`` collection: per
watcher, the ids seen, the last check, the last error, live status and the
recent finds with their job ids. Everything is best effort: a source that
fails is logged on its own watcher and the others carry on.

``WATCH_ENABLED=1`` starts the loop; ``WATCH_INTERVAL_MINUTES`` (default 10)
paces it.
"""
import json
import os
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException

import studio_store

router = APIRouter()

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
DEFAULT_SKIP = "stake, gambling, casino, slots, roulette, blackjack"
MAX_SEEN = 400
MAX_FINDS = 40
_check_lock = threading.Lock()
_started = False


# --------------------------------------------------------------------------- #
# Pure helpers (no network): unit-testable
# --------------------------------------------------------------------------- #
def parse_youtube_feed(xml_text):
    """[{id, url, title, published, short}] from a channel's RSS feed."""
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
    root = ET.fromstring(xml_text)
    out = []
    for e in root.findall("a:entry", ns):
        vid = (e.findtext("yt:videoId", default="", namespaces=ns) or "").strip()
        if not vid:
            continue
        link = e.find("a:link", ns)
        href = link.get("href", "") if link is not None else ""
        out.append({
            "id": f"yt:{vid}",
            "url": f"https://www.youtube.com/watch?v={vid}",
            "title": (e.findtext("a:title", default="", namespaces=ns) or "").strip(),
            "published": (e.findtext("a:published", default="", namespaces=ns) or "").strip(),
            "short": "/shorts/" in href,
            "minutes": None,
        })
    return out


def parse_kick_videos(items, slug):
    """[{id, url, title, published, minutes, live}] from Kick's channel videos API."""
    out = []
    for it in items or []:
        video = it.get("video") or {}
        uuid = video.get("uuid")
        if not uuid:
            continue
        dur_ms = it.get("duration") or 0
        out.append({
            "id": f"kick:{uuid}",
            "url": f"https://kick.com/{slug}/videos/{uuid}",
            "title": (it.get("session_title") or "").strip(),
            "published": (it.get("start_time") or it.get("created_at") or "").strip(),
            "minutes": round(dur_ms / 60000, 1) if dur_ms else None,
            "live": bool(it.get("is_live")),
            "short": False,
        })
    return out


def youtube_channel_id(text):
    """A UC… channel id found in a handle/URL itself or in a channel page."""
    m = re.search(r"(UC[\w-]{22})", text or "")
    return m.group(1) if m else None


def kick_slug(value):
    v = (value or "").strip().rstrip("/")
    m = re.search(r"kick\.com/([\w-]+)", v)
    return (m.group(1) if m else v.lstrip("@")).lower()


def skip_words(watcher):
    raw = watcher.get("skipWords")
    raw = DEFAULT_SKIP if raw is None else raw
    return [w.strip().lower() for w in raw.split(",") if w.strip()]


def has_word(title, word):
    """Whole-word match, so "stake" skips "Gambling on Stake" but not
    "my biggest mistakes"."""
    return re.search(r"(?<![\w])" + re.escape(word) + r"(?![\w])", title) is not None


def passes(item, watcher):
    """(ok, reason) for one candidate against a watcher's filters."""
    if item.get("live"):
        return False, "still live"
    if item.get("short") and not watcher.get("includeShorts"):
        return False, "a Short"
    title = (item.get("title") or "").lower()
    for w in skip_words(watcher):
        if has_word(title, w):
            return False, f'title has "{w}"'
    must = [w.strip().lower() for w in (watcher.get("needWords") or "").split(",") if w.strip()]
    if must and not any(has_word(title, w) for w in must):
        return False, "none of the required words"
    mins, cap = item.get("minutes"), watcher.get("maxMinutes")
    try:
        cap = float(cap) if cap not in (None, "") else None
    except ValueError:
        cap = None
    if cap and mins and mins > cap:
        return False, f"{mins:.0f} min is over the {cap:.0f} min limit"
    return True, ""


def new_items(items, seen, initialized, backfill=0):
    """Items not seen before, oldest first. On a watcher's first check,
    nothing is new except the newest ``backfill``."""
    fresh = [i for i in items if i["id"] not in seen]
    if not initialized:
        fresh = items[:max(0, int(backfill or 0))]
    return list(reversed(fresh))


def process_payload(url, preset, first_minutes=None, minutes=None):
    """The /api/process body for a URL with a studio preset (the batch
    queue's processBody, in Python). ``first_minutes`` clips only the start
    of a source longer than that (a 2-hour stream on a laptop)."""
    p = preset or {}
    hook_on = p.get("autoHook") is not False
    body = {
        "url": url,
        "acknowledged": True,
        "output_format": p.get("outputFormat") or "vertical",
        "target_clips": p.get("targetClips") or None,
        "clip_min_seconds": p.get("clipMinSeconds") or None,
        "clip_max_seconds": p.get("clipMaxSeconds") or None,
        "auto_hook": "1" if hook_on else "0",
        "auto_hook_style": (p.get("autoHookStyle") or "pill") if hook_on else None,
        "layouts": p.get("layout") if p.get("layout") not in (None, "", "auto") else None,
    }
    try:
        cap = float(first_minutes) if first_minutes not in (None, "") else None
    except ValueError:
        cap = None
    if cap and (minutes is None or minutes > cap):
        body["source_start"] = "0"
        body["source_end"] = str(int(cap * 60))
    return {k: v for k, v in body.items() if v is not None}


# --------------------------------------------------------------------------- #
# Network
# --------------------------------------------------------------------------- #
def _get(url, accept="*/*", timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept,
                                               "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def resolve_youtube(watcher):
    cid = youtube_channel_id(watcher.get("channel"))
    if cid:
        return cid
    handle = (watcher.get("channel") or "").strip()
    if not handle.startswith("http"):
        handle = "https://www.youtube.com/" + (handle if handle.startswith("@") else "@" + handle)
    page = _get(handle, accept="text/html")
    m = re.search(r'"externalId":"(UC[\w-]{22})"', page) or \
        re.search(r'channel_id=(UC[\w-]{22})', page) or \
        re.search(r'"channelId":"(UC[\w-]{22})"', page)
    if not m:
        raise RuntimeError("could not find this YouTube channel")
    return m.group(1)


def fetch_youtube(watcher, state):
    cid = state.get("channelId") or resolve_youtube(watcher)
    state["channelId"] = cid
    return parse_youtube_feed(_get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}",
                                   accept="application/atom+xml"))


def fetch_kick(watcher, state):
    slug = kick_slug(watcher.get("channel"))
    try:
        chan = json.loads(_get(f"https://kick.com/api/v2/channels/{slug}", accept="application/json"))
        state["live"] = bool(chan.get("livestream"))
        state["liveTitle"] = ((chan.get("livestream") or {}).get("session_title") or "") if state["live"] else ""
    except Exception:
        state["live"] = None
    vids = json.loads(_get(f"https://kick.com/api/v2/channels/{slug}/videos", accept="application/json"))
    if isinstance(vids, dict):
        vids = vids.get("data") or vids.get("videos") or []
    return parse_kick_videos(vids, slug)


def submit(url, preset, first_minutes=None, minutes=None):
    """Start a clip job on this server. Returns (job_id, error)."""
    port = os.environ.get("PORT", "8000")
    data = json.dumps(process_payload(url, preset, first_minutes, minutes)).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/process", data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            res = json.loads(r.read().decode() or "{}")
    except Exception as e:  # HTTPError carries the server's reason
        body = getattr(e, "read", lambda: b"")()
        return None, (body.decode("utf-8", "replace")[:200] if body else str(e))[:200]
    if res.get("needs_confirmation"):
        return None, "low source quality, not started"
    return res.get("job_id"), None


# --------------------------------------------------------------------------- #
# One pass over every watcher
# --------------------------------------------------------------------------- #
def server_key():
    return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("LLM_BASE_URL"))


def check_all():
    with _check_lock:
        watchers = studio_store.read_items("watchers")
        presets = {p.get("id"): p for p in studio_store.read_items("presets")}
        states = {s.get("id"): s for s in studio_store.read_items("watch_state")}
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        summary = []
        for w in watchers:
            wid = w.get("id")
            if not wid:
                continue
            st = states.setdefault(wid, {"id": wid, "seen": [], "finds": [], "initialized": False})
            if not w.get("enabled", True):
                continue
            try:
                kind = w.get("type", "youtube")
                items = fetch_kick(w, st) if kind == "kick" else fetch_youtube(w, st)
                seen = set(st.get("seen") or [])
                fresh = new_items(items, seen, st.get("initialized"), w.get("backfill"))
                for it in fresh:
                    ok, why = passes(it, w)
                    if it.get("live"):
                        continue  # not seen yet: picked up once the replay is final
                    seen.add(it["id"])
                    find = {"id": it["id"], "url": it["url"], "title": it["title"],
                            "published": it["published"], "minutes": it.get("minutes"),
                            "foundAt": now, "presetId": w.get("presetId") or ""}
                    if not ok:
                        find.update(status="skipped", reason=why)
                    elif w.get("autoStart", True) and server_key():
                        job, err = submit(it["url"], presets.get(w.get("presetId")),
                                          w.get("firstMinutes"), it.get("minutes"))
                        find.update(status="submitted" if job else "error", jobId=job,
                                    reason=err or "")
                    else:
                        find.update(status="found",
                                    reason="" if server_key() else "no server Gemini key: send it from here")
                    st["finds"] = ([find] + (st.get("finds") or []))[:MAX_FINDS]
                    summary.append(f"{w.get('name') or kind}: {find['status']} {it['title'][:60]}")
                # remember everything listed (and keep the list bounded)
                st["seen"] = list({i["id"] for i in items if not i.get("live")} | seen)[-MAX_SEEN:]
                st["initialized"] = True
                st["lastError"] = ""
            except Exception as e:
                st["lastError"] = f"{type(e).__name__}: {e}"[:200]
            st["lastChecked"] = now
        studio_store.write_items("watch_state", list(states.values()))
        return summary


def _loop():
    try:
        minutes = max(2.0, float(os.environ.get("WATCH_INTERVAL_MINUTES", "10")))
    except ValueError:
        minutes = 10.0
    time.sleep(30)  # let the API finish starting before the first check
    while True:
        try:
            for line in check_all():
                print(f"[watcher] {line}")
        except Exception as e:
            print(f"[watcher] check failed: {e}")
        time.sleep(minutes * 60)


def start():
    """Start the background loop once (WATCH_ENABLED=1, self-host only)."""
    global _started
    if _started or os.environ.get("WATCH_ENABLED", "0") != "1" or not studio_store._enabled():
        return
    _started = True
    threading.Thread(target=_loop, name="source-watcher", daemon=True).start()
    print("[watcher] started")


@router.post("/api/studio-watch/check")
async def check_now():
    if not studio_store._enabled():
        raise HTTPException(status_code=404, detail="Not found")
    import asyncio
    lines = await asyncio.get_event_loop().run_in_executor(None, check_all)
    return {"ok": True, "found": lines}


@router.get("/api/studio-watch/status")
async def status():
    if not studio_store._enabled():
        raise HTTPException(status_code=404, detail="Not found")
    return {"enabled": os.environ.get("WATCH_ENABLED", "0") == "1",
            "serverKey": server_key(),
            "intervalMinutes": os.environ.get("WATCH_INTERVAL_MINUTES", "10")}
