"""Patterns, compared fairly.

Raw views are useless across accounts and ages, so every clip is scored
against its own channel: perf = log10(views) - the channel's median, using
only clips old enough to have settled (min_age_days) and young enough that
the channel was the same channel (max_age_days). A rule is kept only when the
bootstrap interval of its effect excludes zero, and it always ships with its
best examples and its counter-examples. Thin data is said out loud."""
import json
import math
import random
import time
from collections import defaultdict
from datetime import date



MIN_GROUP = 8
BOOT = 2000

CATEGORICAL = ("hook_type", "format", "face_on_screen", "caption_style", "caption_position",
               "caption_case", "music", "topic", "emotion", "payoff_type", "loop")
BOOLEAN = ("zoom_punch_ins", "sfx", "broll_or_memes", "ends_cleanly", "comment_bait",
           "share_bait", "save_bait", "has_overlay_hook")
NUMERIC = ("duration", "cuts_per_10s", "words_per_caption_line", "time_to_payoff_s",
           "edit_cuts", "kept_ratio")


def _age_days(upload_date, today=None):
    try:
        d = date(int(upload_date[:4]), int(upload_date[4:6]), int(upload_date[6:8]))
    except (TypeError, ValueError):
        return None
    return ((today or date.today()) - d).days


def rows(con, cfg, today=None):
    """One dict per eligible short: numbers, channel-relative perf, features."""
    latest = {}
    for m in con.execute("SELECT video_id, views, taken_at FROM metrics ORDER BY taken_at"):
        if m["views"] is not None:
            latest[m["video_id"]] = m["views"]
    out = []
    for s in con.execute("SELECT * FROM shorts WHERE detail_ok=1"):
        age = _age_days(s["upload_date"], today)
        views = latest.get(s["id"])
        if age is None or views is None or not (cfg["min_age_days"] <= age <= cfg["max_age_days"]):
            continue
        r = {"id": s["id"], "channel": s["channel_id"], "views": views, "age": age,
             "duration": s["duration"], "title": s["title"], "url": s["url"],
             "lv": math.log10(views + 1)}
        lab = con.execute("SELECT labels_json FROM labels WHERE short_id=?", (s["id"],)).fetchone()
        if lab and lab["labels_json"]:
            L = json.loads(lab["labels_json"])
            for k in CATEGORICAL + BOOLEAN + NUMERIC:
                if k in L:
                    r[k] = L[k]
            r["has_overlay_hook"] = bool(str(L.get("overlay_hook_text") or "").strip())
            r["labelled"] = True
        m = con.execute("SELECT * FROM matches WHERE short_id=? AND source_id IS NOT NULL",
                        (s["id"],)).fetchone()
        if m:
            r["edit_cuts"] = m["cuts"]
            r["kept_ratio"] = round(m["kept_seconds"] / m["source_span"], 3) if m["source_span"] else 1.0
            r["source"] = m["source_id"]
            r["segments"] = json.loads(m["segments_json"] or "[]")
        out.append(r)
    by_ch = defaultdict(list)
    for r in out:
        by_ch[r["channel"]].append(r["lv"])
    medians = {c: sorted(v)[len(v) // 2] for c, v in by_ch.items() if len(v) >= 5}
    for r in out:
        r["perf"] = (r["lv"] - medians[r["channel"]]) if r["channel"] in medians else None
    return [r for r in out if r["perf"] is not None], medians


def _median(v):
    v = sorted(v)
    n = len(v)
    return (v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2) if n else 0.0


def effect(a, b, seed=7):
    """Median(a) - median(b) and a 90% bootstrap interval."""
    rnd = random.Random(seed)
    base = _median(a) - _median(b)
    boots = []
    for _ in range(BOOT):
        boots.append(_median([rnd.choice(a) for _ in a]) - _median([rnd.choice(b) for _ in b]))
    boots.sort()
    return base, boots[int(BOOT * 0.05)], boots[int(BOOT * 0.95)]


def _buckets(data, key):
    vals = sorted(r[key] for r in data if isinstance(r.get(key), (int, float)))
    if len(vals) < 3 * MIN_GROUP:
        return None
    lo, hi = vals[len(vals) // 3], vals[2 * len(vals) // 3]
    if lo == hi:
        return None

    def name(x):
        if x <= lo:
            return f"low (≤{lo:g})"
        if x <= hi:
            return f"mid ({lo:g}–{hi:g})"
        return f"high (>{hi:g})"
    return name


def candidates(data):
    """(feature, value, members) for every testable grouping."""
    labelled = [r for r in data if r.get("labelled")]
    for key in CATEGORICAL + BOOLEAN:
        groups = defaultdict(list)
        for r in labelled:
            if key in r:
                groups[str(r[key]).lower()].append(r)
        for val, members in groups.items():
            yield key, val, members, [r for r in labelled if key in r and str(r[key]).lower() != val]
    for key in NUMERIC:
        pool = labelled if key not in ("duration", "edit_cuts", "kept_ratio") else data
        namer = _buckets(pool, key)
        if not namer:
            continue
        groups = defaultdict(list)
        for r in pool:
            if isinstance(r.get(key), (int, float)):
                groups[namer(r[key])].append(r)
        for val, members in groups.items():
            rest = [r for r in pool if isinstance(r.get(key), (int, float)) and namer(r[key]) != val]
            yield key, val, members, rest


def mine(con, cfg, log=print, today=None):
    data, medians = rows(con, cfg, today)
    log(f"   {len(data)} clip(s) usable for comparison across {len(medians)} channel(s); "
        f"{sum(1 for r in data if r.get('labelled'))} labelled")
    found = []
    for key, val, a, b in candidates(data):
        if len(a) < MIN_GROUP or len(b) < MIN_GROUP:
            continue
        eff, lo, hi = effect([r["perf"] for r in a], [r["perf"] for r in b])
        proven = lo > 0 or hi < 0
        strong = proven and abs(eff) >= 0.15 and len(a) >= 20
        # Examples back the claim, counter-examples go against it: for a rule
        # that lowers views, the examples are the group's weakest clips.
        up = eff >= 0
        best = sorted(a, key=lambda r: -r["perf"] if up else r["perf"])[:3]
        worst = sorted(a, key=lambda r: r["perf"] if up else -r["perf"])[:2]
        ratio = 10 ** eff
        claim = (f"Clips with {key} = {val} get {ratio:.2f}× the views of the other clips "
                 f"on their own channel (median), n={len(a)} vs {len(b)}, "
                 f"90% interval {10 ** lo:.2f}×–{10 ** hi:.2f}×.")
        found.append({
            "id": f"{key}={val}", "feature": key, "value": val, "claim": claim,
            "effect": round(eff, 4), "ci_low": round(lo, 4), "ci_high": round(hi, 4),
            "n_with": len(a), "n_without": len(b),
            "examples": [{"url": r["url"], "views": r["views"], "x_channel": round(10 ** r["perf"], 2),
                          "title": r["title"]} for r in best],
            "counter": [{"url": r["url"], "views": r["views"], "x_channel": round(10 ** r["perf"], 2),
                         "title": r["title"]} for r in worst],
            "confidence": "strong" if strong else ("moderate" if proven else "not proven"),
        })
    now = time.time()
    con.execute("DELETE FROM patterns")
    for p in found:
        con.execute("INSERT INTO patterns VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (p["id"], p["feature"], p["value"], p["claim"], p["effect"], p["ci_low"],
                     p["ci_high"], p["n_with"], p["n_without"], json.dumps(p["examples"]),
                     json.dumps(p["counter"]), p["confidence"], now))
    con.commit()
    proven = [p for p in found if p["confidence"] != "not proven"]
    log(f"   {len(found)} grouping(s) tested, {len(proven)} held up")
    return found, data


def same_moment_pairs(data, min_overlap=0.5):
    """Different channels clipping the same stretch of the same source: the
    fairest comparison there is (same words, different packaging)."""
    by_src = defaultdict(list)
    for r in data:
        if r.get("source") and r.get("segments"):
            s0 = min(s[2] for s in r["segments"])
            s1 = max(s[3] for s in r["segments"])
            by_src[r["source"]].append((r, s0, s1))
    pairs = []
    for items in by_src.values():
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                (a, a0, a1), (b, b0, b1) = items[i], items[j]
                if a["channel"] == b["channel"]:
                    continue
                inter = min(a1, b1) - max(a0, b0)
                union = max(a1, b1) - min(a0, b0)
                if union > 0 and inter / union >= min_overlap:
                    hi, lo = (a, b) if a["perf"] >= b["perf"] else (b, a)
                    pairs.append((hi, lo, round(10 ** (hi["perf"] - lo["perf"]), 2)))
    pairs.sort(key=lambda p: -p[2])
    return pairs
