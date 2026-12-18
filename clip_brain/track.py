"""The learning loop: our own posts, measured over time.

Every post marked "posted" with a link in the Schedule tab is fetched on a
widening rhythm (hourly for its first day, every 6 hours to day 3, daily to
day 8, then never again), stored as a time series, and its latest views are
written back to the Schedule so the Campaigns tab's earnings fill themselves
in. YouTube and TikTok both go through yt-dlp, anonymous; a post that cannot
be read keeps the views you typed.

Each post is tied back, when its title matches, to the clip that made it:
its rank and the Brain rules it followed. That is what lets the weekly report
compare what we predicted with what happened."""
import json
import os
import re
import time
from datetime import datetime

from . import collect

SCHEDULE_FILE = os.path.join("studio_data", "schedule.json")
OUTPUT_DIR = "output"


def platform_of(url):
    u = str(url or "").strip()
    m = re.search(r"(?:youtube\.com/(?:shorts/|watch\?v=)|youtu\.be/)([\w-]{11})", u)
    if m:
        return "youtube", m.group(1)
    if re.search(r"tiktok\.com/", u):
        m = re.search(r"/video/(\d+)", u)
        return "tiktok", (m.group(1) if m else u)
    return None, None


def posted_at(item, fallback):
    try:
        return datetime.strptime(f"{item.get('date')} {item.get('time') or '12:00'}",
                                 "%Y-%m-%d %H:%M").timestamp()
    except (TypeError, ValueError):
        return fallback


def due(age_hours, last_taken_hours_ago):
    """Is a new measurement due for a post this old, last measured this long ago?"""
    if age_hours > 8 * 24:
        return False
    if last_taken_hours_ago is None:
        return True
    every = 1 if age_hours < 24 else (6 if age_hours < 72 else 24)
    return last_taken_hours_ago >= every * 0.95


def fetch(url):
    """{'views','likes','comments','shares','title'} or None."""
    with collect._ydl({"ignoreerrors": False}) as y:
        try:
            info = collect._guarded(y.extract_info, url, download=False)
        except Exception as e:
            if collect.is_bot_check(e):
                raise collect.BotCheck(str(e)[:200]) from None
            return None
    if not info:
        return None
    return {"views": info.get("view_count"), "likes": info.get("like_count"),
            "comments": info.get("comment_count"), "shares": info.get("repost_count"),
            "title": info.get("title")}


def _norm_title(t):
    t = re.sub(r"#\w+", "", str(t or "").lower())
    return re.sub(r"[^a-z0-9 ]", "", t).split()


def find_clip(title, output_dir=OUTPUT_DIR):
    """(job_id, clip index, rank score, brain rules) of the clip a post's title
    came from, or None. Titles get hashtags added and trimmed when posted, so
    the match is on the first words."""
    want = _norm_title(title)[:6]
    if len(want) < 3 or not os.path.isdir(output_dir):
        return None
    for job in os.listdir(output_dir):
        folder = os.path.join(output_dir, job)
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if not name.endswith("_metadata.json"):
                continue
            try:
                with open(os.path.join(folder, name)) as f:
                    meta = json.load(f)
            except (OSError, ValueError):
                continue
            for i, c in enumerate(meta.get("shorts") or []):
                for key in ("video_title_for_youtube_short", "viral_hook_text"):
                    if _norm_title(c.get(key))[:len(want)] == want:
                        return job, i, c.get("rank_score") or c.get("predicted_score"), c.get("brain") or []
    return None


def run_once(con, read_items, write_items, log=print, now=None):
    """Measure every due post; write the views back. Returns how many were measured."""
    now = now or time.time()
    items = read_items("schedule")
    measured, updates = 0, {}
    for it in items:
        if it.get("status") != "posted" or not it.get("postUrl"):
            continue
        platform, vid = platform_of(it["postUrl"])
        if not platform:
            continue
        pid = str(it.get("id"))
        row = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        if not row:
            link = find_clip(it.get("title"))
            con.execute("""INSERT INTO posts (id, platform, url, video_id, title, campaign_id, posted_at,
                           first_seen, job_id, clip_index, predicted, rules_json)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (pid, platform, it["postUrl"], vid, it.get("title"), it.get("campaignId"),
                         posted_at(it, now), now, link and link[0], link and link[1],
                         link and link[2], json.dumps(link[3]) if link else None))
            row = con.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        age = (now - row["posted_at"]) / 3600
        last = con.execute("SELECT MAX(taken_at) FROM post_metrics WHERE post_id=?", (pid,)).fetchone()[0]
        if not due(age, (now - last) / 3600 if last else None):
            continue
        try:
            got = fetch(it["postUrl"])
        except collect.BotCheck:
            log("   bot check: tracking resumes next round")
            break
        if not got or got.get("views") is None:
            continue
        con.execute("INSERT OR REPLACE INTO post_metrics VALUES (?,?,?,?,?,?,?)",
                    (pid, now, round(age, 2), got["views"], got.get("likes"), got.get("comments"),
                     got.get("shares")))
        measured += 1
        if got["views"] > (int(float(it.get("views") or 0))):
            updates[pid] = got["views"]
        collect._pause(0.5, 1.2)
    con.commit()
    if updates:
        fresh = read_items("schedule")  # the dashboard may have written meanwhile
        for it in fresh:
            v = updates.get(str(it.get("id")))
            if v is not None and v > int(float(it.get("views") or 0)):
                it["views"] = str(v)
                it["viewsUpdatedAt"] = datetime.now().isoformat(timespec="minutes")
        write_items("schedule", fresh)
    if measured:
        log(f"   measured {measured} post(s), {len(updates)} view count(s) updated")
    return measured


def _spearman(xs, ys):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for pos, i in enumerate(order):
            r[i] = pos
        return r
    rx, ry = ranks(xs), ranks(ys)
    n = len(xs)
    d = sum((a - b) ** 2 for a, b in zip(rx, ry))
    return 1 - 6 * d / (n * (n * n - 1)) if n > 2 else None


def weekly(con, path, now=None):
    """The one-page report: what we posted, what hit, what flopped, how good
    our predictions were, and what to do next."""
    now = now or time.time()
    rows = con.execute("SELECT * FROM posts WHERE posted_at >= ? ORDER BY posted_at",
                       (now - 7 * 86400,)).fetchall()
    lines = [f"# Weekly report — {time.strftime('%Y-%m-%d')}", ""]
    if not rows:
        lines.append("_No posts with links in the Schedule tab this week. Mark posts as posted and paste "
                     "their link to start the learning loop._")
    stats = []
    for r in rows:
        series = con.execute("SELECT age_hours, views, likes FROM post_metrics WHERE post_id=? "
                             "ORDER BY taken_at", (r["id"],)).fetchall()
        latest = series[-1]["views"] if series else None
        at24 = next((s["views"] for s in series if s["age_hours"] >= 24), None)
        early = next((s["views"] for s in series if s["age_hours"] <= 3), None)
        stats.append((r, latest, at24, early, series[-1]["likes"] if series else None))
    if rows:
        lines += [f"Posts this week: **{len(rows)}**. Views so far: "
                  f"**{sum(s[1] or 0 for s in stats):,}**.", "",
                  "| posted | platform | title | views now | views at 24h | likes | predicted rank |",
                  "|---|---|---|---|---|---|---|"]
        for r, latest, at24, early, likes in sorted(stats, key=lambda s: -(s[1] or 0)):
            when = time.strftime("%a %H:%M", time.localtime(r["posted_at"]))
            fmt = lambda v, none="—": f"{v:,}" if isinstance(v, (int, float)) else none
            lines.append(f"| {when} | {r['platform']} | [{r['title'] or r['url']}]({r['url']}) | "
                         f"{fmt(latest, '?')} | {fmt(at24)} | {fmt(likes, '?')} | "
                         f"{fmt(r['predicted'])} |")
        judged = [(s[0]["predicted"], s[1]) for s in stats if s[0]["predicted"] is not None and s[1] is not None]
        lines += ["", "## Did the predictions hold?", ""]
        if len(judged) < 5:
            lines.append(f"Only {len(judged)} post(s) can be traced back to their clip's prediction: "
                         f"too few to judge. Keep post titles as the clipper wrote them so they can be traced.")
        else:
            rho = _spearman([j[0] for j in judged], [j[1] for j in judged])
            verdict = ("the ranking works" if rho >= 0.4 else
                       "the ranking barely helps" if rho >= 0.1 else "the ranking is not working yet")
            lines.append(f"Rank correlation between predicted rank and views: **{rho:.2f}** "
                         f"over {len(judged)} posts: {verdict}.")
        payable = sum(1 for s in stats if (s[1] or 0) >= 5000)
        lines += ["", "## Payout check", "",
                  f"{payable} of {len(rows)} post(s) passed 5,000 views (the campaign's payout line)."]
    out = path
    with open(out, "w") as f:
        f.write("\n".join(lines) + "\n")
    return out
