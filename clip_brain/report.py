"""The human-readable mirror of the Brain: BRAIN.md next to the database."""
import time
from collections import defaultdict

from . import mine, store

DIFF_KEYS = ("hook_type", "format", "caption_style", "music", "zoom_punch_ins",
             "has_overlay_hook", "duration", "cuts_per_10s", "loop")


def counts(con):
    q = lambda sql: con.execute(sql).fetchone()[0]
    return {
        "channels": q("SELECT COUNT(*) FROM channels"),
        "shorts listed": q("SELECT COUNT(*) FROM shorts"),
        "shorts opened": q("SELECT COUNT(*) FROM shorts WHERE detail_ok=1"),
        "sources": q("SELECT COUNT(*) FROM sources"),
        "captions": q("SELECT COUNT(*) FROM captions WHERE n_words>0"),
        "matched": q("SELECT COUNT(*) FROM matches WHERE source_id IS NOT NULL"),
        "unmatched": q("SELECT COUNT(*) FROM matches WHERE source_id IS NULL"),
        "labelled": q("SELECT COUNT(*) FROM labels WHERE labels_json IS NOT NULL"),
        "spent ($)": round(q("SELECT COALESCE(SUM(cost_usd),0) FROM costs"), 3),
    }


def write(con, cfg, found=None, data=None, log=print):
    if found is None:
        found, data = mine.mine(con, cfg, log=lambda *a: None)
    c = counts(con)
    lines = [f"# Clip Brain — {cfg['lane']}", "",
             f"_Updated {time.strftime('%Y-%m-%d %H:%M')}. Every number below comes from the "
             f"database next to this file; nothing is estimated._", "", "## What it knows", ""]
    lines += [f"- {k}: {v}" for k, v in c.items()]
    lines += ["", "## Channels (clips old enough to compare)", "",
              "| channel | followers | clips | median views |", "|---|---|---|---|"]
    by_ch = defaultdict(list)
    for r in data or []:
        by_ch[r["channel"]].append(r["views"])
    names = {r["id"]: (r["name"], r["followers"], r["is_creator"])
             for r in con.execute("SELECT id, name, followers, is_creator FROM channels")}
    for ch, views in sorted(by_ch.items(), key=lambda kv: -sorted(kv[1])[len(kv[1]) // 2]):
        name, fol, creator = names.get(ch, (ch, None, 0))
        lines.append(f"| {name or ch}{' (creator)' if creator else ''} | {fol or '?'} | "
                     f"{len(views)} | {sorted(views)[len(views) // 2]:,} |")
    for title, keep in (("Patterns that held up", lambda p: p["confidence"] != "not proven"),
                        ("Tested, not proven (do not act on these)",
                         lambda p: p["confidence"] == "not proven")):
        lines += ["", f"## {title}", ""]
        group = sorted([p for p in found if keep(p)], key=lambda p: -abs(p["effect"]))
        if not group:
            lines.append("_None yet._")
        for p in group[:25]:
            lines.append(f"- **[{p['confidence']}]** {p['claim']}")
            for e in p["examples"][:2]:
                lines.append(f"  - example: [{e['title']}]({e['url']}): {e['views']:,} views, "
                             f"{e['x_channel']}× its channel")
            for e in p["counter"][:1]:
                lines.append(f"  - counter-example: [{e['title']}]({e['url']}): {e['views']:,} views, "
                             f"{e['x_channel']}× its channel")
    pairs = mine.same_moment_pairs(data or [])
    lines += ["", "## Same moment, different packaging", ""]
    if not pairs:
        lines.append("_No two channels clipped the same moment yet (needs matched clips)._")
    for hi, lo, x in pairs[:12]:
        diffs = [f"{k}: {hi.get(k)} vs {lo.get(k)}" for k in DIFF_KEYS
                 if hi.get(k) is not None and hi.get(k) != lo.get(k)]
        lines.append(f"- [{hi['title']}]({hi['url']}) beat [{lo['title']}]({lo['url']}) by {x}× "
                     f"(channel-adjusted). Differences: {'; '.join(diffs) or 'none labelled yet'}")
    lines += ["", "## Gaps", "",
              "- TikTok numbers for other people's clips are not collected (no official access); "
              "TikTok learning comes from our own posts.",
              "- Views are a single snapshot per clip; a clip's age is controlled by comparing "
              f"only clips {cfg['min_age_days']}-{cfg['max_age_days']} days old within their own channel."]
    if c["labelled"] < 60:
        lines.append(f"- Only {c['labelled']} clip(s) labelled: patterns about how clips look need more.")
    out = store.path("BRAIN.md")
    with open(out, "w") as f:
        f.write("\n".join(lines) + "\n")
    log(f"   wrote {out}")
    return out
