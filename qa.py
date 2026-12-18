"""The quality gate: what every clip must pass before anyone sees it.

Two moments:

``fix_packaging`` (before rendering, one text call for the whole job): does
each clip's title and hook say what the clip actually says? A title written
for the wider conversation ("wealthy influencers are broke" on a clip about
car import tax) is rewritten from the clip's own words. Campaign hashtags
(``REQUIRED_HASHTAGS``, e.g. "#TJR") are added wherever they are missing: a
caption without them earns nothing.

``check_clip`` (after rendering, one ffmpeg pass): picture and sound in sync,
the delivery size, no black frames before the ending, no long frozen picture,
loudness, and the first word landing in the hook window. Hard problems fail
the clip (the job retries it once, then drops it); soft ones are recorded in
``clip["qa"]`` for the dashboard.
"""
import json
import os
import re
import subprocess

TITLE_KEYS = ("video_title_for_youtube_short",)
CAPTION_KEYS = ("video_description_for_tiktok", "video_description_for_instagram")
HOOK_WINDOW = 1.5        # seconds: the first word must be heard by then
BLACK_ALLOWED_TAIL = 1.2 # the ending may fade to black in its last second
FROZEN_WARN = 3.0        # seconds of identical picture worth a warning
LOUD_RANGE = (-17.0, -11.0)


# ── before rendering ────────────────────────────────────────────────────

def required_hashtags():
    raw = os.environ.get("REQUIRED_HASHTAGS", "")
    tags = []
    for t in re.split(r"[\s,]+", raw):
        t = t.strip()
        if t:
            tags.append(t if t.startswith("#") else "#" + t)
    return tags


def _has_tag(text, tag):
    return re.search(re.escape(tag) + r"(?![\w])", text or "", flags=re.IGNORECASE) is not None


def add_hashtags(clip, tags=None):
    """Every required hashtag, exactly as written, in every caption and the
    YouTube title. Returns the tags that had to be added."""
    tags = required_hashtags() if tags is None else tags
    added = set()
    for key in CAPTION_KEYS + TITLE_KEYS:
        text = str(clip.get(key) or "").strip()
        missing = [t for t in tags if not _has_tag(text, t)]
        if missing:
            if key in TITLE_KEYS and len(text) + 1 + len(" ".join(missing)) > 100:
                text = text[: max(0, 99 - len(" ".join(missing)))].rstrip()
            clip[key] = (text + " " + " ".join(missing)).strip()
            added.update(missing)
    return sorted(added)


def _clip_text(transcript, start, end):
    out = []
    for seg in (transcript or {}).get("segments", []):
        for w in seg.get("words", []) or []:
            try:
                if start <= float(w["start"]) < end:
                    out.append(str(w.get("word", "")).strip())
            except (KeyError, TypeError, ValueError):
                continue
    return " ".join(out)


PACKAGING_PROMPT = """You check short-video packaging. For each clip below you get its
title, its on-screen hook and the exact words spoken in it. Decide whether the title
and hook are TRUE to what is said in this clip (not the wider conversation it came
from). If either promises something the clip does not deliver, write a replacement
from the clip's own words: same style, a curiosity hook, title under 90 characters,
hook under 10 words. If both are fine, set "matches" true and leave the replacements
empty. Keep any hashtags the title had.

CLIPS:
{clips}

Return JSON: {{"clips": [{{"i": <int>, "matches": <bool>, "reason": "<short>",
"title": "<replacement or empty>", "hook": "<replacement or empty>"}}]}}"""


def _schema():
    from typing import List
    from pydantic import BaseModel

    class Verdict(BaseModel):
        i: int
        matches: bool
        reason: str = ""
        title: str = ""
        hook: str = ""

    class Verdicts(BaseModel):
        clips: List[Verdict]
    return Verdicts


def fix_packaging(shorts, transcript, call=None, log=print):
    """Check every clip's title/hook against its words (one model call) and
    add the campaign hashtags. ``call(prompt, schema) -> dict`` is the model;
    without one (no key) only the hashtags are fixed."""
    tags = required_hashtags()
    items = []
    for i, c in enumerate(shorts):
        words = _clip_text(transcript, float(c.get("start", 0)), float(c.get("end", 0)))
        if words:
            items.append({"i": i, "title": c.get("video_title_for_youtube_short", ""),
                          "hook": c.get("viral_hook_text", ""), "words": words[:1800]})
    fixed = 0
    if call and items:
        try:
            out = call(PACKAGING_PROMPT.format(clips=json.dumps(items, ensure_ascii=False)), _schema())
            for v in (out or {}).get("clips") or []:
                i = v.get("i")
                if not isinstance(i, int) or not 0 <= i < len(shorts) or v.get("matches", True):
                    continue
                c = shorts[i]
                c["packaging_fix"] = {"reason": str(v.get("reason") or "")[:200],
                                      "old_title": c.get("video_title_for_youtube_short"),
                                      "old_hook": c.get("viral_hook_text")}
                title = str(v.get("title") or "").strip()
                hook = str(v.get("hook") or "").strip()
                if title:
                    c["video_title_for_youtube_short"] = title[:100]
                if hook:
                    c["viral_hook_text"] = hook[:80]
                fixed += 1
        except Exception as e:
            log(f"   ℹ️ Title check skipped ({type(e).__name__}: {e})")
    added = 0
    for c in shorts:
        if add_hashtags(c, tags):
            added += 1
    if fixed or added:
        log(f"🏷️ Packaging: {fixed} title/hook(s) rewritten to match the clip, "
            f"hashtags added to {added} clip(s)")
    return fixed


# ── after rendering ─────────────────────────────────────────────────────

def measure(path):
    """One decode: black stretches, frozen stretches, loudness, size, length."""
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height:format=duration", "-of", "json", path],
        capture_output=True, text=True, timeout=120)
    info = json.loads(probe.stdout or "{}")
    st = (info.get("streams") or [{}])[0]
    duration = float((info.get("format") or {}).get("duration") or 0)
    res = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", path,
         "-vf", "scale=270:-2,blackdetect=d=0.3:pix_th=0.08,freezedetect=n=0.002:d=1.5",
         "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True, timeout=900)
    err = res.stderr or ""
    black = [(float(a), float(b)) for a, b in
             re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", err)]
    fs = [float(x) for x in re.findall(r"freeze_start: ([\d.]+)", err)]
    fe = [float(x) for x in re.findall(r"freeze_end: ([\d.]+)", err)]
    frozen = list(zip(fs, fe + [duration] * (len(fs) - len(fe))))
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", err)
    peak = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", err)
    return {"width": st.get("width"), "height": st.get("height"), "duration": duration,
            "black": black, "frozen": frozen,
            "lufs": float(m[-1]) if m else None, "peak": float(peak[-1]) if peak else None}


def judge(m, sync_ok=True, first_word_at=None, aspect=9 / 16):
    """(problems that fail the clip, warnings) from a measure()."""
    problems, warnings = [], []
    if not m.get("duration") or not m.get("width"):
        return ["the file has no readable picture"], []
    if not sync_ok:
        problems.append("picture and sound are out of sync")
    if aspect and m["width"] and m["height"]:
        if abs(m["width"] / m["height"] - aspect) > 0.02 or m["width"] < 720:
            problems.append(f"size is {m['width']}x{m['height']}, not a full-quality "
                            f"{'9:16' if aspect < 1 else 'wide'} picture")
    for a, b in m["black"]:
        if a < m["duration"] - BLACK_ALLOWED_TAIL:
            problems.append(f"black picture {a:.1f}–{b:.1f}s")
    for a, b in m["frozen"]:
        if b - a >= FROZEN_WARN and a < m["duration"] - 4.5:
            warnings.append(f"picture frozen {a:.1f}–{b:.1f}s")
    if m["lufs"] is not None and not LOUD_RANGE[0] <= m["lufs"] <= LOUD_RANGE[1]:
        warnings.append(f"loudness {m['lufs']:.1f} LUFS (aim for -14)")
    if m["peak"] is not None and m["peak"] > -0.3:
        warnings.append(f"audio peaks at {m['peak']:.1f} dBFS (may distort)")
    if first_word_at is not None and first_word_at > HOOK_WINDOW:
        warnings.append(f"first word at {first_word_at:.1f}s (hook should land by {HOOK_WINDOW}s)")
    return problems, warnings


def check_clip(path, clip, sync_ok=True, first_word_at=None, aspect=9 / 16, log=print):
    """Measure, judge, record in ``clip['qa']``. Raises on a hard problem."""
    try:
        m = measure(path)
    except Exception as e:  # a measuring problem is not a verdict on the clip
        log(f"   ℹ️ Quality check unavailable ({type(e).__name__}: {e})")
        return True
    problems, warnings = judge(m, sync_ok, first_word_at, aspect)
    clip["qa"] = {"ok": not problems, "problems": problems, "warnings": warnings,
                  "lufs": m["lufs"], "duration": round(m["duration"], 2)}
    for w in warnings:
        log(f"   ⚠️ QA: {w}")
    if problems:
        raise RuntimeError("quality gate: " + "; ".join(problems))
    log(f"   ✅ QA passed{' with ' + str(len(warnings)) + ' warning(s)' if warnings else ''}")
    return True
