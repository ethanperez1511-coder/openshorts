"""Evidence: the lane's short clips with their numbers, and the long videos
they may have come from. YouTube only, through yt-dlp, anonymous (no account
cookies), paced. TikTok's numbers for other people's videos are not available
through any official route, so the Brain learns TikTok from our own posts.
"""
import random
import time

from . import store



def _ydl(extra=None):
    import yt_dlp
    opts = {
        "quiet": True, "no_warnings": True, "skip_download": True,
        "socket_timeout": 20, "retries": 2, "ignoreerrors": True,
        "extractor_args": {"youtube": {"player_client": ["default", "mweb"]}},
    }
    opts.update(extra or {})
    return yt_dlp.YoutubeDL(opts)


def _guarded(fn, *a, **k):
    try:
        import ssrf_guard
        with ssrf_guard.guarded():
            return fn(*a, **k)
    except ImportError:
        return fn(*a, **k)


def _pause(lo=0.6, hi=1.6):
    time.sleep(random.uniform(lo, hi))


def flat_list(url, limit):
    """Entries of a channel tab or a search, without opening each video."""
    with _ydl({"extract_flat": "in_playlist", "playlistend": limit}) as y:
        info = _guarded(y.extract_info, url, download=False) or {}
    return [e for e in (info.get("entries") or []) if e and e.get("id")][:limit]


class BotCheck(RuntimeError):
    """YouTube asked this connection to prove it is not a bot."""


def is_bot_check(text):
    t = str(text).lower()
    return "not a bot" in t or "sign in to confirm" in t or "http error 429" in t


def video_info(video_id):
    """yt-dlp's answer for one video; BotCheck when YouTube wants a sign-in
    (worth waiting and trying again), None when the video is really gone."""
    with _ydl({"ignoreerrors": False}) as y:
        try:
            return _guarded(y.extract_info, f"https://www.youtube.com/watch?v={video_id}",
                            download=False)
        except Exception as e:
            if is_bot_check(e):
                raise BotCheck(str(e)[:200]) from None
            return None


# After a bot check: wait this long, then this much longer each time in a row.
BOT_WAIT = 60
BOT_GIVE_UP = 4   # checks in a row before the stage stops for today


def relevant(entry, words):
    text = " ".join(str(entry.get(k) or "") for k in ("title", "description", "channel",
                                                     "uploader"))
    text += " " + " ".join(entry.get("tags") or [])
    low = text.lower()
    return any(w.lower() in low for w in words)


def _upsert_channel(con, cid, name=None, handle=None, followers=None, creator=False, via=None):
    if not cid:
        return
    con.execute("INSERT OR IGNORE INTO channels (id, first_seen) VALUES (?,?)", (cid, time.time()))
    con.execute("""UPDATE channels SET name=COALESCE(?,name), handle=COALESCE(?,handle),
                   followers=COALESCE(?,followers), is_creator=MAX(is_creator, ?),
                   discovered_via=COALESCE(discovered_via, ?) WHERE id=?""",
                (name, handle, followers, int(creator), via, cid))


def _add_short(con, entry, via):
    con.execute("""INSERT OR IGNORE INTO shorts (id, channel_id, title, url, first_seen)
                   VALUES (?,?,?,?,?)""",
                (entry["id"], entry.get("channel_id"), entry.get("title"),
                 f"https://www.youtube.com/shorts/{entry['id']}", time.time()))
    _upsert_channel(con, entry.get("channel_id"), entry.get("channel") or entry.get("uploader"),
                    via=via)


def discover(con, cfg, log=print):
    """Find shorts: the creator's own Shorts tab, searches, then the Shorts
    tabs of every channel that posted at least a few relevant ones."""
    found = 0
    for cid in cfg["creator_channel_ids"]:
        _upsert_channel(con, cid, creator=True, via="config")
        for e in flat_list(f"https://www.youtube.com/channel/{cid}/shorts", cfg["max_per_channel"]):
            e.setdefault("channel_id", cid)
            _add_short(con, e, "creator")
            found += 1
        _pause()
    per_channel = {}
    skipped = 0
    for term in cfg["search_terms"]:
        try:
            # "ytsearchN:" is yt-dlp's own search: a results-page URL with a
            # Shorts filter came back empty (17-dec-2026).
            entries = flat_list(f"ytsearch80:{term} #shorts", 80)
            if not entries:
                log(f"   search '{term}': no results")
        except Exception as e:
            log(f"   search '{term}' failed: {type(e).__name__}: {e}")
            continue
        for e in entries:
            dur = e.get("duration")
            if dur and dur > cfg["max_short_seconds"]:
                continue
            if not relevant(e, cfg["relevance_words"]):
                skipped += 1
                continue
            _add_short(con, e, f"search:{term}")
            per_channel[e.get("channel_id")] = per_channel.get(e.get("channel_id"), 0) + 1
            found += 1
        con.commit()
        _pause()
    followed = [c for c, n in per_channel.items()
                if c and n >= cfg["min_clips_to_follow_channel"] and c not in cfg["creator_channel_ids"]]
    for cid in followed:
        try:
            entries = flat_list(f"https://www.youtube.com/channel/{cid}/shorts", cfg["max_per_channel"])
        except Exception as e:
            log(f"   channel {cid} failed: {type(e).__name__}: {e}")
            continue
        for e in entries:
            if relevant(e, cfg["relevance_words"]):
                e.setdefault("channel_id", cid)
                _add_short(con, e, "clip-channel")
                found += 1
        con.commit()
        _pause()
    log(f"   {found} short listings seen ({skipped} search results not about the creator), "
        f"{len(followed)} clip channel(s) followed")
    return found


def details(con, cfg, log=print, limit=None):
    """Open each short once for its date, length, numbers and caption list;
    a short already opened today is not opened again."""
    # -1 = could not be opened last time (often a bot check): tried again.
    rows = con.execute("SELECT id FROM shorts WHERE detail_ok IN (0, -1) "
                       "ORDER BY detail_ok DESC, first_seen").fetchall()
    rows = rows[: (limit or cfg["max_shorts"])]
    done = 0
    strikes = 0
    for r in rows:
        try:
            info = video_info(r["id"])
            strikes = 0
        except BotCheck:
            strikes += 1
            if strikes >= BOT_GIVE_UP:
                log("   YouTube keeps asking for a sign-in: stopping here, the rest "
                    "is tried on the next run")
                break
            wait = BOT_WAIT * strikes
            log(f"   YouTube bot check: waiting {wait}s (left for the next run: {r['id']})")
            time.sleep(wait)
            continue
        if not info:
            con.execute("UPDATE shorts SET detail_ok=-1 WHERE id=?", (r["id"],))
            continue
        raw = store.save_raw("shorts", r["id"], _slim(info))
        dur = info.get("duration") or 0
        con.execute("""UPDATE shorts SET channel_id=COALESCE(?,channel_id), title=?, description=?,
                       upload_date=?, duration=?, raw_path=?, detail_ok=? WHERE id=?""",
                    (info.get("channel_id"), info.get("title"), (info.get("description") or "")[:4000],
                     info.get("upload_date"), dur, raw,
                     1 if 0 < dur <= cfg["max_short_seconds"] else -2, r["id"]))
        _upsert_channel(con, info.get("channel_id"), info.get("channel"),
                        info.get("uploader_id"), info.get("channel_follower_count"))
        con.execute("INSERT OR IGNORE INTO metrics VALUES (?,?,?,?,?)",
                    (r["id"], time.time(), info.get("view_count"), info.get("like_count"),
                     info.get("comment_count")))
        done += 1
        if done % 10 == 0:
            con.commit()
            log(f"   {done}/{len(rows)} shorts opened")
        _pause(0.4, 1.0)
    con.commit()
    return done


def sources(con, cfg, log=print):
    """The long videos the clips may come from: the creator's uploads and
    streams, and interviews/podcasts they were a guest on."""
    n = 0
    for cid in cfg["creator_channel_ids"]:
        for tab in ("videos", "streams"):
            try:
                entries = flat_list(f"https://www.youtube.com/channel/{cid}/{tab}",
                                    cfg["max_sources"] // 2)
            except Exception as e:
                log(f"   {tab} failed: {type(e).__name__}: {e}")
                continue
            for e in entries:
                if (e.get("duration") or 999) < 120:
                    continue
                con.execute("""INSERT OR IGNORE INTO sources (id, channel_id, title, duration, url,
                               kind, first_seen) VALUES (?,?,?,?,?,?,?)""",
                            (e["id"], cid, e.get("title"), e.get("duration"),
                             f"https://www.youtube.com/watch?v={e['id']}", tab, time.time()))
                n += 1
            _pause()
    for term in cfg["guest_searches"]:
        try:
            entries = flat_list(f"ytsearch30:{term}", 30)
        except Exception as e:
            log(f"   search '{term}' failed: {type(e).__name__}: {e}")
            continue
        for e in entries:
            if (e.get("duration") or 0) < 600 or not relevant(e, cfg["relevance_words"]):
                continue
            con.execute("""INSERT OR IGNORE INTO sources (id, channel_id, title, duration, url,
                           kind, first_seen) VALUES (?,?,?,?,?,?,?)""",
                        (e["id"], e.get("channel_id"), e.get("title"), e.get("duration"),
                         f"https://www.youtube.com/watch?v={e['id']}", "guest", time.time()))
            n += 1
        _pause()
    con.commit()
    log(f"   {n} source listing(s) seen")
    return n


def _slim(info):
    """What is worth keeping of yt-dlp's answer (formats are hundreds of
    signed, expiring URLs: noise, and not ours to store)."""
    keep = ("id", "title", "description", "channel", "channel_id", "uploader_id",
            "channel_follower_count", "upload_date", "timestamp", "duration", "view_count",
            "like_count", "comment_count", "tags", "categories", "width", "height", "fps",
            "language", "chapters")
    out = {k: info.get(k) for k in keep if k in info}
    out["caption_langs"] = sorted((info.get("automatic_captions") or {}).keys())[:5]
    out["subtitle_langs"] = sorted((info.get("subtitles") or {}).keys())[:5]
    return out
