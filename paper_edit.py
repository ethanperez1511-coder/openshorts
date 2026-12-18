"""Paper edits: approve a plan before anything is rendered.

With ``PAPER_EDIT=1`` a job picks ``PAPER_EDIT_MULTIPLIER`` times the clips it
would normally make, ranks them (the model's score plus what the Clip Brain
has proven about clips like them), writes one plan per candidate and waits.
The dashboard's Review screen shows each plan with a preview cut from the
source; the clips you approve are rendered, the rest never cost a render.

No answer within ``PAPER_EDIT_TIMEOUT_MINUTES`` (240): ``PAPER_EDIT_ON_TIMEOUT``
decides, "top" (default) renders the best ``top_n`` so an unattended job never
stalls, "none" renders nothing. Self-host only: the routes answer 404 with
``BILLING_ENABLED``.

The job and the API talk through two files in the job directory:
``.paper_pending.json`` (written by the job while it waits) and
``.paper_approval.json`` (written by the API when you decide). Both are read
back as data: indexes as integers, nothing else.
"""
import json
import os
import re
import sqlite3
import time

from fastapi import APIRouter, HTTPException, Request

from jsonfile import write_json_atomic

PENDING = ".paper_pending.json"
APPROVAL = ".paper_approval.json"
OUTPUT_DIR = "output"
BRAIN_DB = os.path.join("studio_data", "clip_brain", "brain.sqlite")
# What the clip picker can tell about a moment from its words alone, and so
# what Brain rules can be applied before anything is rendered.
TEXT_FEATURES = ("hook_type", "topic", "payoff_type", "emotion", "duration")

router = APIRouter()
_JOB_ID = re.compile(r"^[0-9a-fA-F-]{8,64}$")


def wanted():
    return os.environ.get("PAPER_EDIT", "0").strip() == "1"


def _int_env(name, default):
    try:
        return int(float(os.environ.get(name, "") or default))
    except ValueError:
        return int(default)


def widen_targets():
    """Ask the clip picker for more candidates than will be posted. Returns
    how many would normally have been made (the number to keep on timeout)."""
    mult = max(1, min(_int_env("PAPER_EDIT_MULTIPLIER", 3), 6))
    hi = _int_env("CLIP_TARGET_MAX", 0)
    lo = _int_env("CLIP_TARGET_MIN", 0)
    top_n = hi or _int_env("PAPER_EDIT_TOP_N", 6)
    if hi:
        os.environ["CLIP_TARGET_MAX"] = str(min(hi * mult, 24))
        os.environ["CLIP_TARGET_MIN"] = str(min(max(lo, 1) * mult, 24))
    else:
        os.environ["CLIP_TARGET_MIN"] = str(min(top_n * mult, 24))
        os.environ["CLIP_TARGET_MAX"] = str(min(top_n * mult, 24))
    return top_n


# ── the Brain's say ─────────────────────────────────────────────────────

def brain_rules(db_path=BRAIN_DB):
    """Proven patterns on features a candidate already has. [] without a Brain."""
    if not os.path.exists(db_path):
        return []
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        rows = con.execute("SELECT * FROM patterns WHERE confidence != 'not proven'").fetchall()
        con.close()
    except sqlite3.Error:
        return []
    return [dict(r) for r in rows if r["feature"] in TEXT_FEATURES]


def _bucket_hit(value, label):
    """Does a number fall in a numeric rule's bucket ("low (≤30)", "mid (30–45)",
    "high (>45)")?"""
    nums = [float(x) for x in re.findall(r"[\d.]+", label)]
    if label.startswith("low") and nums:
        return value <= nums[0]
    if label.startswith("mid") and len(nums) >= 2:
        return nums[0] < value <= nums[1]
    if label.startswith("high") and nums:
        return value > nums[0]
    return False


def brain_notes(clip, rules):
    """Rules that apply to this candidate: [{'rule','x','confidence','n'}]."""
    notes = []
    for r in rules:
        f = r["feature"]
        if f == "duration":
            val = float(clip.get("end", 0)) - float(clip.get("start", 0))
            hit = _bucket_hit(val, r["value"])
        else:
            hit = str(clip.get(f) or "").lower() == str(r["value"]).lower()
        if hit:
            notes.append({"rule": f"{f} = {r['value']}", "x": round(10 ** r["effect"], 2),
                          "confidence": r["confidence"], "n": r["n_with"],
                          "claim": r["claim"]})
    return sorted(notes, key=lambda n: -abs(n["x"] - 1))


def rank(shorts, rules):
    """Each candidate gets brain notes and a rank score: the model's 0-100
    score, nudged by the proven rules (a 2× rule is +10, a 0.5× rule -10)."""
    import math
    for c in shorts:
        c["brain"] = brain_notes(c, rules)
        nudge = sum(10 * math.log2(max(n["x"], 0.05)) for n in c["brain"])
        c["rank_score"] = round(float(c.get("predicted_score") or 50) + max(-25, min(25, nudge)), 1)
    return sorted(range(len(shorts)), key=lambda i: -shorts[i]["rank_score"])


def _clip_text(transcript, start, end):
    words = []
    for seg in (transcript or {}).get("segments", []):
        for w in seg.get("words", []) or []:
            try:
                if start <= float(w["start"]) < end:
                    words.append(str(w.get("word", "")).strip())
            except (KeyError, TypeError, ValueError):
                continue
    return " ".join(words)


# ── the job's side ──────────────────────────────────────────────────────

def review(output_dir, clips_data, transcript, top_n, log=print):
    """Rank the candidates, publish the plans, wait for a decision. Returns
    the approved candidates (each keeps its ``candidate_index``)."""
    shorts = clips_data.get("shorts") or []
    order = rank(shorts, brain_rules())
    for i, c in enumerate(shorts):
        c["candidate_index"] = i
        c["review"] = "pending"
        text = _clip_text(transcript, float(c["start"]), float(c["end"]))
        c["plan"] = {"first_words": " ".join(text.split()[:14]),
                     "last_words": " ".join(text.split()[-14:]),
                     "words": len(text.split())}
    pending = {"created": time.time(), "top_n": top_n, "order": order,
               "timeout_minutes": _int_env("PAPER_EDIT_TIMEOUT_MINUTES", 240)}
    write_json_atomic(os.path.join(output_dir, PENDING), pending)
    log(f"📝 {len(shorts)} paper edit(s) waiting for your review (best {top_n} render if "
        f"nobody answers in {pending['timeout_minutes']} min).")
    print("PAPER_EDIT_READY", flush=True)
    approved = _wait(output_dir, pending, len(shorts))
    try:
        os.remove(os.path.join(output_dir, PENDING))
    except OSError:
        pass
    for i, c in enumerate(shorts):
        c["review"] = "approved" if i in approved else "rejected"
    keep = [shorts[i] for i in sorted(approved, key=order.index)]
    log(f"✅ Rendering {len(keep)} approved clip(s).")
    return keep


def _read_approval(output_dir, n):
    try:
        with open(os.path.join(output_dir, APPROVAL)) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    out = set()
    for x in data.get("approved") or []:
        if isinstance(x, int) and 0 <= x < n:
            out.add(x)
    return out


def _wait(output_dir, pending, n, poll=5.0, clock=time.time, sleep=time.sleep):
    deadline = pending["created"] + pending["timeout_minutes"] * 60
    while clock() < deadline:
        got = _read_approval(output_dir, n)
        if got is not None:
            return got
        sleep(poll)
    if os.environ.get("PAPER_EDIT_ON_TIMEOUT", "top").strip() == "none":
        return set()
    return set(pending["order"][:pending["top_n"]])


# ── the API's side ──────────────────────────────────────────────────────

def _enabled():
    return os.environ.get("BILLING_ENABLED", "").strip().lower() not in ("1", "true", "yes")


def _job_dir(job_id):
    if not _enabled():
        raise HTTPException(status_code=404, detail="Not found")
    if not _JOB_ID.match(job_id or ""):
        raise HTTPException(status_code=400, detail="Bad job id")
    path = os.path.join(OUTPUT_DIR, job_id)
    if not os.path.isdir(path):
        raise HTTPException(status_code=404, detail="Unknown job")
    return path


def _metadata(path):
    for name in os.listdir(path):
        if name.endswith("_metadata.json"):
            with open(os.path.join(path, name)) as f:
                return json.load(f)
    return None


@router.get("/api/paper")
def list_waiting():
    """Jobs whose plans are waiting for a decision."""
    if not _enabled():
        raise HTTPException(status_code=404, detail="Not found")
    out = []
    if os.path.isdir(OUTPUT_DIR):
        for job_id in os.listdir(OUTPUT_DIR):
            p = os.path.join(OUTPUT_DIR, job_id, PENDING)
            if os.path.exists(p) and _JOB_ID.match(job_id):
                try:
                    with open(p) as f:
                        pend = json.load(f)
                except (OSError, ValueError):
                    continue
                meta = _metadata(os.path.join(OUTPUT_DIR, job_id)) or {}
                out.append({"job_id": job_id, "created": pend.get("created"),
                            "count": len(meta.get("shorts") or []),
                            "top_n": pend.get("top_n"), "timeout_minutes": pend.get("timeout_minutes"),
                            "source": meta.get("source_video")})
    return sorted(out, key=lambda j: -(j["created"] or 0))


@router.get("/api/paper/{job_id}")
def get_plans(job_id: str):
    path = _job_dir(job_id)
    meta = _metadata(path)
    if not meta:
        raise HTTPException(status_code=404, detail="No plans yet")
    pend = {}
    try:
        with open(os.path.join(path, PENDING)) as f:
            pend = json.load(f)
    except (OSError, ValueError):
        pass
    source = meta.get("source_video")
    plans = []
    for i, c in enumerate(meta.get("shorts") or []):
        plans.append({k: c.get(k) for k in (
            "start", "end", "video_title_for_youtube_short", "video_description_for_tiktok",
            "viral_hook_text", "why", "predicted_score", "rank_score", "brain", "plan",
            "hook_type", "topic", "payoff_type", "emotion", "review", "teaser_start", "aura_start")}
                     | {"index": i})
    return {"job_id": job_id, "waiting": bool(pend), "order": pend.get("order"),
            "top_n": pend.get("top_n"), "created": pend.get("created"),
            "timeout_minutes": pend.get("timeout_minutes"),
            "source_url": f"/videos/{job_id}/{source}" if source else None, "plans": plans}


@router.post("/api/paper/{job_id}")
async def decide(job_id: str, request: Request):
    path = _job_dir(job_id)
    if not os.path.exists(os.path.join(path, PENDING)):
        raise HTTPException(status_code=409, detail="This job is not waiting for a review")
    body = await request.json()
    approved = sorted({int(x) for x in (body.get("approved") or [])
                       if isinstance(x, int) or (isinstance(x, str) and x.isdigit())})
    write_json_atomic(os.path.join(path, APPROVAL), {"approved": approved, "at": time.time()})
    return {"ok": True, "approved": approved}
