"""Blind labels: what each short looks and sounds like, judged by a
multimodal model that is never shown its numbers (no hindsight bias).
The only stage that costs money: it estimates first and asks before running."""
import json
import os
import tempfile
import time

from . import collect, store

VIDEO_TOKENS_PER_SECOND = 300      # Gemini: frames + audio, default resolution
PROMPT_TOKENS = 900
OUTPUT_TOKENS = 450
FALLBACK_PRICES = (0.10, 0.40)     # $ per million tokens in / out

PROMPT = """You are labelling one short-form video clip for a dataset. Watch it all,
including the sound. Describe ONLY what is in the video; you are not told how it
performed and must not guess. Use the exact option names where options are given.

Fields:
- hook_type: bold_claim | question | number_or_money | story_open | conflict | joke | reaction | lesson | other
  (what the first 2 seconds do to stop a scroller)
- hook_text: the first spoken sentence, verbatim (empty if none)
- overlay_hook_text: text shown on screen in the first 3 seconds that is NOT a caption of the speech (empty if none)
- first_frame: one sentence describing the very first frame
- format: single_face_fullscreen | two_person_split | two_shot_wide | facecam_plus_screen | screen_only | other
- face_on_screen: main_person | other_person | both | none   (main person = the one the clip is about)
- cuts_per_10s: average number of picture changes (cuts, zoom jumps) per 10 seconds
- zoom_punch_ins: true if the framing pushes in/out for emphasis
- caption_style: word_by_word_highlight | word_by_word_plain | line_by_line | none
- caption_position: top | middle | lower_third | bottom | none
- words_per_caption_line: typical number of words shown at once (0 if no captions)
- caption_case: upper | mixed | none
- music: none | background_low | prominent
- sfx: true if sound effects (whooshes, hits, risers) are added
- broll_or_memes: true if footage other than the speakers appears (b-roll, memes, charts, images)
- topic: money_lifestyle | trading_lesson | mindset_motivation | personal_story | hot_take_opinion | funny_banter | other
- emotion: inspiring | funny | shocking | serious | controversial | calm
- payoff_type: punchline | lesson | reveal_number | twist | emotional | none
- time_to_payoff_s: seconds from the start to the payoff (0 if none)
- loop: open_loop | closed   (does the ending invite a rewatch or leave a question?)
- ends_cleanly: true if the last spoken thought is finished (not cut mid-sentence)
- comment_bait: true if it invites people to argue or answer
- share_bait: true if people would send it to a friend
- save_bait: true if people would save it for later (a tip, a rule, a lesson)
- summary: one sentence on what happens
Return JSON only."""


def _schema():
    from pydantic import BaseModel

    class Labels(BaseModel):
        hook_type: str
        hook_text: str
        overlay_hook_text: str = ""
        first_frame: str = ""
        format: str
        face_on_screen: str
        cuts_per_10s: float
        zoom_punch_ins: bool
        caption_style: str
        caption_position: str
        words_per_caption_line: int
        caption_case: str = "none"
        music: str
        sfx: bool
        broll_or_memes: bool
        topic: str
        emotion: str
        payoff_type: str
        time_to_payoff_s: float
        loop: str
        ends_cleanly: bool
        comment_bait: bool
        share_bait: bool
        save_bait: bool
        summary: str = ""
    return Labels


def model_name():
    return os.environ.get("CLIP_BRAIN_MODEL") or os.environ.get("GEMINI_MODEL") or "gemini-3.1-flash-lite"


def prices(model):
    try:
        from clip_selection import lookup_model_prices
        found = lookup_model_prices(model)
        if found:
            return found
    except Exception:
        pass
    return FALLBACK_PRICES


def todo(con, limit):
    """Shorts not yet labelled, numbers-eligible first (old enough to judge)."""
    return con.execute("""SELECT s.id, s.duration FROM shorts s LEFT JOIN labels l ON l.short_id=s.id
                          WHERE s.detail_ok=1 AND (l.short_id IS NULL OR l.labels_json IS NULL)
                          ORDER BY s.upload_date ASC LIMIT ?""", (limit,)).fetchall()


def estimate(rows, model=None):
    pin, pout = prices(model or model_name())
    secs = sum((r["duration"] or 45) for r in rows)
    tin = secs * VIDEO_TOKENS_PER_SECOND + PROMPT_TOKENS * len(rows)
    tout = OUTPUT_TOKENS * len(rows)
    return round(tin / 1e6 * pin + tout / 1e6 * pout, 4)


def _download(video_id, folder):
    out = os.path.join(folder, f"{video_id}.mp4")
    with collect._ydl({"skip_download": False, "outtmpl": out, "noplaylist": True,
                       "format": "18/worst[ext=mp4][acodec!=none][vcodec!=none]/worst"}) as y:
        collect._guarded(y.download, [f"https://www.youtube.com/watch?v={video_id}"])
    return out if os.path.exists(out) else None


def label_one(client, model, video_path, Labels):
    from google.genai import types
    with open(video_path, "rb") as f:
        data = f.read()
    resp = client.models.generate_content(
        model=model,
        contents=[types.Part.from_bytes(data=data, mime_type="video/mp4"), PROMPT],
        config={"response_mime_type": "application/json", "response_schema": Labels,
                "temperature": 0.2})
    labels = json.loads(resp.text)
    usage = getattr(resp, "usage_metadata", None)
    tin = getattr(usage, "prompt_token_count", 0) or 0
    tout = getattr(usage, "candidates_token_count", 0) or 0
    pin, pout = prices(model)
    return labels, tin, tout, tin / 1e6 * pin + tout / 1e6 * pout


def run(con, limit, yes=False, log=print):
    rows = todo(con, limit)
    if not rows:
        log("   nothing to label")
        return 0
    model = model_name()
    cost = estimate(rows, model)
    log(f"   {len(rows)} short(s) to label with {model}: about ${cost:.2f}")
    if not yes:
        log("   (dry run) add --yes to spend it")
        return 0
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise SystemExit("GEMINI_API_KEY is not set in .env")
    from google import genai
    client = genai.Client(api_key=key)
    Labels = _schema()
    done, spent = 0, 0.0
    with tempfile.TemporaryDirectory() as tmp:
        for r in rows:
            try:
                path = _download(r["id"], tmp)
                if not path:
                    raise RuntimeError("download failed")
                labels, tin, tout, c = label_one(client, model, path, Labels)
                con.execute("INSERT OR REPLACE INTO labels VALUES (?,?,?,?,?,NULL)",
                            (r["id"], model, json.dumps(labels), round(c, 5), time.time()))
                store.log_cost(con, "label", model, tin + tout, c)
                spent += c
                done += 1
                os.remove(path)
            except Exception as e:
                con.execute("INSERT OR REPLACE INTO labels VALUES (?,?,NULL,0,?,?)",
                            (r["id"], model, time.time(), f"{type(e).__name__}: {e}"[:300]))
            con.commit()
            if done and done % 10 == 0:
                log(f"   {done}/{len(rows)} labelled, ${spent:.3f} so far")
            collect._pause(0.2, 0.6)
    log(f"   labelled {done}, spent ${spent:.3f}")
    return done
