# Clip Brain (`clip_brain/`)

Learns what wins in one lane from evidence before anything is clipped, and
keeps learning from our own posts.

    docker compose exec backend python -m clip_brain all        # free stages
    docker compose exec backend python -m clip_brain label --limit 150 [--yes]
    docker compose exec backend python -m clip_brain status

Stages (each resumable and idempotent; `runs` records what ran):

1. **collect**: the creator's Shorts tab, Short searches for the lane, then the
   Shorts tabs of every channel that posted at least `min_clips_to_follow_channel`
   relevant ones. Each short is opened once for date, length, views, likes,
   comments (one `metrics` row per fetch; raw answers kept under `raw/`, never
   overwritten). YouTube only, anonymous, paced: TikTok's numbers for other
   people's videos have no official route, so TikTok learning comes from our posts.
2. **sources**: the creator's long uploads and streams, and interviews found by
   `guest_searches`.
3. **captions**: YouTube's automatic captions (json3, word timings) for shorts and
   sources: one small download each instead of hours of Whisper on a laptop.
4. **match**: word 4-grams of each short looked up in an index of every source;
   the best source above `MIN_CONFIDENCE` is aligned word by word into segments
   (cuts, reorders, kept seconds, speed). Below it the short is stored unmatched.
5. **label** (costs money; estimates first, `--yes` to spend): a multimodal model
   labels each short without being shown its numbers (hook, format, captions,
   music, pacing, payoff, loop, bait).
6. **mine**: every clip scored against its own channel
   (`log10(views) - channel median`, clips `min_age_days`-`max_age_days` old), each
   grouping tested with a 90% bootstrap interval; a rule is kept only when the
   interval excludes zero, always with examples and counter-examples.
   Same-moment pairs (two channels clipping the same source stretch) are listed
   separately: the fairest comparison there is.
7. **report**: `studio_data/clip_brain/BRAIN.md`.

Data lives only in `studio_data/clip_brain/` (ignored): the repo is public.
Settings: `studio_data/clip_brain/config.json` (written with defaults on first run).

## Forwards: plan, gate, learn

- **Paper edits** (`paper_edit.py`, `PAPER_EDIT=1`): a job asks for
  `PAPER_EDIT_MULTIPLIER`× the clips, ranks them (model score nudged by proven
  Brain rules on what the picker can tell from words: hook_type, topic,
  payoff_type, emotion, duration), writes `.paper_pending.json` and waits for
  `.paper_approval.json` (the Review screen, `/api/paper`). Only approved clips
  render. On timeout `PAPER_EDIT_ON_TIMEOUT=top` renders the best
  `CLIP_TARGET_MAX` so an unattended job never stalls.
- **Quality gate** (`qa.py`): before rendering, one text call checks each
  title/hook against the clip's own words and rewrites mismatches;
  `REQUIRED_HASHTAGS` are added to every caption and title. After rendering, one
  ffmpeg pass: sync, 9:16 size, no black frames before the ending, frozen
  picture, loudness and peaks, first word inside the hook window. Hard problems
  fail the clip.
- **Learning loop** (`clip_brain/track.py`, `TRACK_ENABLED=1`): every posted
  Schedule item with a link is measured hourly for a day, 6-hourly to day 3,
  daily to day 8; views go back into the Schedule (never down); posts are
  traced to their clip by title for prediction-vs-reality; `WEEKLY.md` is the
  one-page report. The Brain screen (`/api/brain`) shows both reports.
