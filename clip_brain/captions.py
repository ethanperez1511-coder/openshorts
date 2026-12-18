"""Captions with word timings, from YouTube's own automatic captions (json3).

Far cheaper than transcribing: a 3-hour stream's captions are one small
download, where Whisper on a laptop takes hours. Auto captions carry no
punctuation and some misheard words; matching works on word sequences, so it
tolerates both."""
import json
import re
import time

from . import collect

PREFERRED = ("en-orig", "en", "en-US", "en-GB")


def parse_json3(data):
    """YouTube json3 captions -> [{'w','s','e'}] (seconds), in order."""
    words = []
    for ev in data.get("events") or []:
        segs = ev.get("segs")
        if not segs:
            continue
        t0 = (ev.get("tStartMs") or 0) / 1000.0
        dur = (ev.get("dDurationMs") or 0) / 1000.0
        for seg in segs:
            text = str(seg.get("utf8") or "").strip()
            if not text or text == "\n":
                continue
            start = t0 + (seg.get("tOffsetMs") or 0) / 1000.0
            for piece in text.split():
                words.append({"w": piece, "s": round(start, 3), "e": round(t0 + dur, 3)})
    words.sort(key=lambda w: w["s"])
    for a, b in zip(words, words[1:]):  # a word lasts until the next one starts
        if b["s"] > a["s"]:
            a["e"] = min(a["e"], b["s"]) if a["e"] > a["s"] else b["s"]
    return words


def _pick_track(info):
    for kind, pool in (("auto", info.get("automatic_captions") or {}),
                       ("manual", info.get("subtitles") or {})):
        for lang in PREFERRED + tuple(k for k in pool if k.startswith("en")):
            for fmt in pool.get(lang) or []:
                if fmt.get("ext") == "json3" and fmt.get("url"):
                    return kind, lang, fmt["url"]
    return None


def fetch(video_id):
    """(kind, lang, words) or raises."""
    info = collect.video_info(video_id)
    if not info:
        raise RuntimeError("video unavailable")
    track = _pick_track(info)
    if not track:
        raise RuntimeError("no English captions")
    kind, lang, url = track
    with collect._ydl() as y:
        body = collect._guarded(y.urlopen, url).read()
    return kind, lang, parse_json3(json.loads(body))


def fill(con, which, log=print, limit=None):
    """Captions for every short (``which="shorts"``) or source not yet fetched."""
    table = "shorts" if which == "shorts" else "sources"
    extra = "AND s.detail_ok=1" if table == "shorts" else ""
    rows = con.execute(f"""SELECT s.id FROM {table} s LEFT JOIN captions c ON c.video_id=s.id
                           WHERE c.video_id IS NULL {extra} ORDER BY s.first_seen""").fetchall()
    if limit:
        rows = rows[:limit]
    ok = 0
    for i, r in enumerate(rows, 1):
        try:
            kind, lang, words = fetch(r["id"])
            con.execute("INSERT OR REPLACE INTO captions VALUES (?,?,?,?,?,?,NULL)",
                        (r["id"], lang, kind, json.dumps(words, separators=(",", ":")),
                         len(words), time.time()))
            ok += 1
        except collect.BotCheck:
            log("   YouTube bot check: waiting 90s, this video is tried on the next run")
            time.sleep(90)
            continue
        except Exception as e:
            con.execute("INSERT OR REPLACE INTO captions VALUES (?,?,?,?,?,?,?)",
                        (r["id"], None, None, None, 0, time.time(), f"{type(e).__name__}: {e}"[:300]))
        if i % 10 == 0:
            con.commit()
            log(f"   {which}: {i}/{len(rows)} captioned")
        collect._pause(0.3, 0.9)
    con.commit()
    return ok


def words_of(con, video_id):
    row = con.execute("SELECT words_json FROM captions WHERE video_id=?", (video_id,)).fetchone()
    return json.loads(row["words_json"]) if row and row["words_json"] else []


def norm(word):
    return re.sub(r"[^a-z0-9]", "", str(word).lower())
