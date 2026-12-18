"""
Pure helpers for the Gemini clip-selection pipeline.

Standard-library only so both main.py and gemini_worker.py can import it and
the logic stays unit-testable without the heavy video dependencies.
"""
import re
import math

# USD per 1M tokens (input, output incl. thinking), from ai.google.dev pricing.
MODEL_PRICES = {
    "gemini-3.5-flash": (1.50, 9.00),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3-flash-preview": (0.50, 3.00),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.0-flash": (0.10, 0.40),  # deprecated (shut down 2026-06-01)
}


def lookup_model_prices(model_name):
    """Longest-prefix match against MODEL_PRICES; None if unknown."""
    name = str(model_name or "").lower()
    best_key = None
    for key in MODEL_PRICES:
        if name.startswith(key) and (best_key is None or len(key) > len(best_key)):
            best_key = key
    return MODEL_PRICES[best_key] if best_key else None


def clip_count_targets(n_windows):
    """How many clips to ask the detail pass for, given the shortlist size.

    Measured on prod 3-ago-2026: 408 of 429 jobs (95%) delivered 3 clips or
    fewer, the mode being ONE, while the prompt was free to return one per
    shortlisted window. Users who received 1-3 clips came back a second day
    0.4% of the time; those who received 4-9 came back 16.1% — so the clip
    count, not the clip quality, is what the retention curve hangs on.

    The old prompt biased hard the other way ("prefer one great clip per
    candidate window") and handed the model two unbounded licences to drop
    clips (the 2-second rule and STANDS ALONE both end in "or skip it"), with
    no floor to stop it collapsing to a single clip. This puts a floor and a
    realistic ceiling on it instead.

    ``CLIP_TARGET_MIN`` / ``CLIP_TARGET_MAX`` override both for A/B runs
    without a deploy (the reframe-testing harness drives them).
    """
    import os

    n = max(1, int(n_windows or 1))
    # Floor grows with the material: 3 windows -> 3, 5 -> 4, 10+ -> 6.
    low = max(2, min(6, n // 2 + 2))
    # Ceiling allows a rich window to yield more than one without inviting padding.
    high = min(12, max(4, n * 2))
    low = min(low, high)

    def _override(name, current):
        raw = os.environ.get(name)
        if not raw:
            return current
        try:
            return max(1, int(raw))
        except ValueError:
            return current

    low = _override("CLIP_TARGET_MIN", low)
    high = _override("CLIP_TARGET_MAX", high)
    return low, max(low, high)


# --- A long source gives clips in proportion to its length -----------------
# The count used to stop growing at twelve minutes of source: the shortlist
# was capped at 10 windows, so a five-hour video came back with the same 6-12
# clips as a quarter of an hour, while the minutes charged for it grew with
# every minute of it.

DETAIL_GROUP = 10            # windows one detail call reads


def _env_number(name, default):
    import os
    try:
        return max(0.0, float(os.environ.get(name, "") or default))
    except ValueError:
        return float(default)


def max_clips_per_job():
    """The most clips one job delivers (``CLIP_MAX_PER_JOB``, 60)."""
    return max(1, int(_env_number("CLIP_MAX_PER_JOB", 60)))


def targets_pinned():
    """Whether the count was set from outside (``CLIP_TARGET_MIN`` / ``MAX``:
    the user's own number, or the free plan's cap): then nothing here adds to it."""
    import os
    return bool(os.environ.get("CLIP_TARGET_MIN") or os.environ.get("CLIP_TARGET_MAX"))


def length_floor(video_duration):
    """The clips a source this long gives at least: one per
    ``CLIP_LONG_SECONDS_PER_CLIP`` (300, five minutes; 0 turns it off), up to
    ``max_clips_per_job``. 0 while the fixed band already covers the source
    (half an hour is six clips either way) or when the count is pinned."""
    try:
        seconds = float(video_duration or 0)
    except (TypeError, ValueError):
        return 0
    per = _env_number("CLIP_LONG_SECONDS_PER_CLIP", 300)
    if per <= 0 or targets_pinned():
        return 0
    n = int(seconds // per)
    return min(max_clips_per_job(), n) if n > 6 else 0


def shortlist_target(video_duration):
    """How many scored windows the detail pass should get.

    Scales with duration, floored at 3 so a short source still gets a choice.
    Up to half an hour it stops at 10. Past that it follows ``length_floor``:
    five windows for every three clips of the floor, which is the share of a
    group of ten the detail pass is asked to turn into clips
    (``clip_count_targets``), so the floor is reachable without making every
    shortlisted window yield one. ``score_batches`` exists to make this number
    reachable.
    """
    try:
        seconds = float(video_duration or 0)
    except (TypeError, ValueError):
        seconds = 0.0
    base = max(3, min(10, int(seconds // 90) + 2))
    return max(base, math.ceil(length_floor(seconds) * 5 / 3))


def detail_groups(shortlist):
    """The shortlist in the groups the detail pass reads, one call each.

    A shortlist one call can read (``DETAIL_GROUP`` windows) is one group, as
    it always was and in the order it came. A longer one (a long source) goes
    in video order in near-equal groups: each call then covers one stretch of
    the video, asked for its own 6-12 clips, so the clips come from all of it
    and the total follows the length."""
    shortlist = list(shortlist or [])
    if len(shortlist) <= DETAIL_GROUP:
        return [shortlist] if shortlist else []

    def start(w):
        try:
            return float(w.get("start") or 0)
        except (AttributeError, TypeError, ValueError):
            return 0.0
    return score_batches(sorted(shortlist, key=start), DETAIL_GROUP)


def detail_plan(shortlist):
    """``(groups, bands, min_clips, max_clips)`` for the detail pass: each
    group with its own ``clip_count_targets`` band, and the job's totals. One
    group: exactly its band. Several: the sum, the ceiling never past
    ``max_clips_per_job``."""
    groups = detail_groups(shortlist)
    if not groups:
        low, high = clip_count_targets(0)
        return [], [], low, high
    bands = [clip_count_targets(len(g)) for g in groups]
    if len(groups) == 1:
        return groups, bands, bands[0][0], bands[0][1]
    cap = max_clips_per_job()
    low = min(cap, sum(b[0] for b in bands))
    high = max(low, min(cap, sum(b[1] for b in bands)))
    return groups, bands, low, high


def vision_targets(video_duration, n_segments, low, high):
    """``(min per stretch, max per stretch, job minimum, job maximum)`` for the
    vision pass (footage with no speech), from its classic ``low``-``high``.

    It has no scoring windows, so a long source's count comes straight from
    ``length_floor``: at least that many clips, at most twice (never past
    ``max_clips_per_job``), spread over the stretches the model watches.
    Without a floor (a short source, a pinned count) it is what it was: every
    stretch may return up to ``high`` and the job keeps the best ``high``."""
    n = max(1, int(n_segments or 1))
    floor = length_floor(video_duration)
    if not floor:
        return max(1, math.ceil(low / n)), high, low, high
    job_low = max(low, floor)
    job_high = max(high, job_low, min(max_clips_per_job(), 2 * floor))
    per_low = max(1, math.ceil(job_low / n))
    return per_low, max(per_low, math.ceil(job_high / n)), job_low, job_high


def score_batches(windows, batch_size):
    """Split ``windows`` into near-equal scoring batches.

    Two things were wrong with the old ``range(0, n, batch_size)`` walk plus a
    prompt that said "choose up to 3 windows from this batch".

    The cap made the shortlist unreachable. Its real ceiling was
    ``3 * n_batches``, not ``shortlist_target``: measured 22-sep-2026 on a
    9:10 source, 9 windows batched 8 + 1 returned 3 + 1 = 4 windows against a
    target of 8. ``clip_count_targets`` then derives the clip floor from that
    halved shortlist, so the detail pass was asked for 4-8 clips instead of
    6-12 and the job delivered 4 (3 in prod on the same video). Every source
    under ~30 minutes was starved the same way, which is the mechanism behind
    "95% of jobs deliver 3 clips or fewer" — the clip count the retention
    curve hangs on (see clip_count_targets). The prompt now scores every
    window it is given and the shortlist is the global top ``target``, so the
    selection happens where the scores can actually be compared.

    Per-batch selection also threw away the ranking it was computing: a batch
    holding five great moments could only contribute three, while a batch of
    filler still contributed its own three.

    The remainder was its own bug: a trailing batch of one window came back
    with that window whatever its score, because a cap of 3 cannot filter a
    batch of 1 — the tail of the video entered the shortlist by arithmetic
    rather than merit (``window_009`` did exactly that on the measured run).
    Near-equal batches keep that from happening and also keep each score
    comparable, since a window judged alone is judged against nothing.
    """
    windows = list(windows or [])
    n = len(windows)
    if not n:
        return []
    size = max(1, int(batch_size or 1))
    n_batches = max(1, -(-n // size))       # ceil
    base, extra = divmod(n, n_batches)

    out = []
    start = 0
    for index in range(n_batches):
        take = base + (1 if index < extra else 0)
        batch = windows[start:start + take]
        start += take
        if batch:
            out.append(batch)
    return out


def trim_to_best(shorts, max_clips):
    """Cut an over-long detail-pass result down to ``max_clips`` BY SCORE.

    The detail pass hands its clips back in transcript order, batch after
    batch, so slicing the list keeps the EARLIEST clips rather than the best
    ones. On a 9-minute walkthrough that quietly threw away everything past
    minute three: the model proposed clips across the whole video, and the
    ones covering the demo, the MCP walkthrough and the close were the tail
    that got dropped. Worse, the failure scales the wrong way — the more
    generous the model is, the more of the video disappears.

    That sabotages the windowing: get_viral_clips builds scoring windows
    precisely because "a single call over the whole transcript clusters picks
    near the start", and a positional slice puts the clustering right back.

    Ranking is by ``predicted_score`` (the detail prompt already asks for it,
    and nothing else was reading it here). Ties keep transcript order, and the
    survivors come back in transcript order too, so clip numbering still runs
    front to back the way every caller downstream expects.
    """
    max_clips = max(1, int(max_clips or 1))
    if len(shorts) <= max_clips:
        return list(shorts)

    def score(item):
        try:
            return float(item[1].get("predicted_score") or 0)
        except (TypeError, ValueError, AttributeError):
            return 0.0

    indexed = list(enumerate(shorts))
    best = sorted(indexed, key=score, reverse=True)[:max_clips]
    return [item for _, item in sorted(best, key=lambda pair: pair[0])]


def vision_segments(video_duration, segment_seconds, max_segments):
    """Split a silent source into near-equal ``(start, end)`` stretches for
    the vision pass, each at most ``segment_seconds`` long.

    The vision pass sends Gemini the footage itself at ~300 tokens/second, so
    an hour (~1.08M tokens) no longer fits a 1M-token window and a silent
    multi-hour capture failed at the model. Near-equal stretches, not fixed
    ones: a 41-minute source split at 40 minutes would leave a one-minute
    tail that the prompt has to fill with 3+ clips. A source that fits in one
    stretch returns one stretch, so short videos take the single-upload path
    unchanged.

    When the source needs more stretches than ``max_segments`` allows (a
    10-hour stream wants 15 at the 40-minute default, the budget is 8), the
    kept stretches are spread evenly across the WHOLE timeline rather than
    taken from the head. The old code sized each stretch to tile the source
    (``step = duration / n``) but then returned only the first ``n_kept`` of
    them, so a 10-hour capture had only its first ~5.3 hours ever looked at
    and the best moments in the back half could not be found. Spacing the
    budgeted stretches from the first second to the last keeps each one inside
    the token window (still ``<= seg``) while sampling the entire stream; the
    gaps between them are the price of the fixed budget, logged by the caller.
    """
    duration = max(0.0, float(video_duration or 0))
    seg = max(60.0, float(segment_seconds))
    if duration <= seg:
        return [(0.0, round(duration, 3))]
    n = int(math.ceil(duration / seg))
    n_kept = max(1, min(n, int(max_segments)))
    if n_kept >= n:
        # The budget covers the whole source: near-equal tiles, no gaps.
        step = duration / n
        return [(round(i * step, 3), round(min(duration, (i + 1) * step), 3))
                for i in range(n)]
    if n_kept == 1:
        return [(0.0, round(seg, 3))]
    # Budget-limited: anchor the first stretch at 0 and the last at the end,
    # spacing the rest evenly, so the sampled windows span start to finish.
    start_step = (duration - seg) / (n_kept - 1)
    out = []
    for i in range(n_kept):
        start = min(max(0.0, i * start_step), duration - seg)
        out.append((round(start, 3), round(min(duration, start + seg), 3)))
    return out


def clip_duration_bounds():
    """The clip length band (seconds) the selection prompts and word-snapping
    enforce. ``CLIP_MIN_SECONDS`` / ``CLIP_MAX_SECONDS`` override the classic
    15-60 — set per job by /api/process when the user asks for a specific
    length, or by hand for A/B runs. Values are clamped to platform-sane
    limits and re-ordered so bad input degrades instead of breaking the job.
    """
    import os

    def _read(name, default):
        try:
            return float(os.environ.get(name, ""))
        except ValueError:
            return default

    lo = _read("CLIP_MIN_SECONDS", 15.0)
    hi = _read("CLIP_MAX_SECONDS", 60.0)
    lo = min(max(lo, 5.0), 175.0)
    hi = min(max(hi, 10.0), 180.0)
    if hi < lo + 5.0:  # keep a real band: degenerate ranges starve the model
        hi = min(180.0, lo + 5.0)
    return round(lo, 3), round(hi, 3)


def compact_words(words, precision=2):
    """Round word timestamps for prompts — full float precision wastes tokens."""
    return [
        {
            "w": w.get("w", ""),
            "s": round(float(w.get("s", 0)), precision),
            "e": round(float(w.get("e", 0)), precision),
        }
        for w in words
    ]


def build_transcript_windows(transcript_result, video_duration,
                             window_seconds=90, overlap_seconds=30):
    """
    Build scoring windows aligned to Whisper segment boundaries, so a sentence
    (and usually a viral moment) is never cut in half mid-window. Windows grow
    segment by segment to roughly window_seconds (up to 1.25x for the closing
    segment) and the next window starts ~overlap_seconds before the previous
    end, also snapped to a segment start.
    """
    segments = []
    for segment in transcript_result.get("segments", []):
        # With voices known (speakers.py) the model reads who says what.
        text = str(segment.get("speaker_text") or segment.get("text") or "").strip()
        if not text:
            continue
        segments.append((float(segment.get("start", 0)), float(segment.get("end", 0)), text))

    windows = []
    window_index = 1
    i = 0
    n = len(segments)
    while i < n:
        w_start = segments[i][0]
        j = i
        # Extend while the NEXT segment still fits within a tolerant cap, so the
        # window closes on a segment boundary near window_seconds.
        while j + 1 < n and segments[j + 1][1] - w_start <= window_seconds * 1.25:
            j += 1
            if segments[j][1] - w_start >= window_seconds:
                break
        w_end = segments[j][1]
        windows.append({
            "id": f"window_{window_index:03d}",
            "start": round(w_start, 3),
            "end": round(w_end, 3),
            "text": " ".join(seg[2] for seg in segments[i:j + 1]),
        })
        window_index += 1

        if j >= n - 1:
            break
        # Next window starts at the first segment beginning after (end - overlap),
        # but always makes progress.
        target = w_end - overlap_seconds
        k = i + 1
        while k <= j and segments[k][0] < target:
            k += 1
        i = max(k, i + 1)

    if not windows:
        windows.append({
            "id": "window_001",
            "start": 0.0,
            "end": round(float(video_duration), 3),
            "text": str(transcript_result.get("text", "") or ""),
        })
    return windows


def dedupe_overlapping(shorts, ratio=0.25):
    """Drop clips that overlap an already-kept clip by ``ratio`` of the
    shorter one, keeping the higher ``predicted_score`` (earlier on a tie).

    0.25, not 0.5: two clips sharing 25 s of 59 s (42%) both survived the old
    bar and the same punchline came out twice in one batch.

    The detail prompt's DIVERSITY rule is the only thing that stopped two
    clips from sharing the same seconds, and a rule is not a guarantee: two
    picks from one window can cover the same moment with different edges,
    and the user then downloads the same short twice. Survivors come back in
    transcript order, like ``trim_to_best``.
    """
    def _score(c):
        try:
            return float(c.get("predicted_score") or 0)
        except (TypeError, ValueError, AttributeError):
            return 0.0

    def _span(c):
        try:
            return float(c.get("start", 0)), float(c.get("end", 0))
        except (TypeError, ValueError, AttributeError):
            return 0.0, 0.0

    indexed = list(enumerate(shorts))
    kept = []
    for idx, clip in sorted(indexed, key=lambda p: (-_score(p[1]), p[0])):
        s, e = _span(clip)
        clash = False
        for _, other in kept:
            os_, oe = _span(other)
            overlap = min(e, oe) - max(s, os_)
            shorter = max(1e-6, min(e - s, oe - os_))
            if overlap > 0 and overlap / shorter >= ratio:
                clash = True
                break
        if not clash:
            kept.append((idx, clip))
    return [c for _, c in sorted(kept, key=lambda p: p[0])]


_THOUGHT_END_CHARS = ".!?…。！？"
_TRAILING_JUNK = "\"'”’)]}» "


def _ends_thought(text):
    """True when a transcript word closes a sentence (``car.``, ``why?``)."""
    t = str(text or "").rstrip(_TRAILING_JUNK)
    return bool(t) and t[-1] in _THOUGHT_END_CHARS


def extend_end_to_thought(word_idx, clip_start, words, video_duration,
                          max_duration=60.0, max_extend=12.0, min_pause=0.8):
    """Index of the word where the thought that word ``word_idx`` is part of
    finishes: the first word at or after it that ends a sentence, or that is
    followed by a pause of ``min_pause`` seconds. Never past ``max_extend``
    seconds later or past ``max_duration`` from ``clip_start``. Returns
    ``word_idx`` unchanged when no such ending is in reach, so a model end that
    already lands on a finished sentence is left alone.
    """
    n = len(words)
    base_end = float(words[word_idx].get("e", 0))
    for j in range(word_idx, n):
        e = float(words[j].get("e", 0))
        if e - base_end > max_extend or e - clip_start > max_duration:
            break
        if e > float(video_duration):
            break
        if _ends_thought(words[j].get("w")):
            return j
        if j + 1 < n and float(words[j + 1].get("s", 0)) - e >= min_pause:
            return j
    return word_idx


_SENTENCE_OPENERS = frozenset(
    "it so but and the this that these those they we you he she if when what why how "
    "because like now then there here my your our his her their yeah yes no well okay ok "
    "bro look listen honestly actually basically people most some every everyone nobody "
    "one two first second also or at in on for with after before once".split())


# A sentence end the speaker runs straight past ("money. At least...") is not
# where the thought ends, and a clip cut there lands on the next word's first
# sound. The preferred endings have at least this much quiet after them.
END_BREATH = 0.45
# A comma and this long a stop ("form of you, [pause]"), or no punctuation at
# all and a longer one: mid-phrase hesitations ("a gas powered [0.9 s]
# vehicle") are common, so a bare pause has to be clearly longer.
LONG_PAUSE = 0.8
BARE_PAUSE = 1.2

# Words a thought does not end on, however long the pause after them
# ("you have to pay the [pause] ...").
_DANGLING = frozenset(
    "the a an to of and but so with my your our their his her its in on at for "
    "or that this these those is was are were be been if because like um uh".split())

# How sure each kind of ending is, best first (end_kind).
END_KINDS = ("sentence_breath", "pause", "comma_pause", "sentence", "opener", "run_on")


def end_kind(j, words):
    """What kind of place word ``j`` is to end a clip, or None:
    "sentence_breath": closes a sentence and the speaker stops for END_BREATH s
    (or another voice takes over);
    "pause": a BARE_PAUSE s stop after a word a thought can end on;
    "comma_pause": a LONG_PAUSE s stop after a comma ("form of you, [pause]");
    "sentence": closes a sentence with a short stop after it;
    "run_on": closes a sentence with no stop at all (the next word's first
    sound is inside the cut: the last resort);
    "opener": the next word, after a short stop, opens a new sentence (in a
    stretch the transcript never punctuated)."""
    text = str(words[j].get("w") or "").strip()
    bare = text.rstrip(_TRAILING_JUNK)
    gap = (float(words[j + 1].get("s", 0)) - float(words[j].get("e", 0))
           if j + 1 < len(words) else 9.0)
    if _ends_thought(text):
        # Someone else taking over is as good as a breath: the turn is over.
        turn = (j + 1 < len(words) and words[j].get("spk") and words[j + 1].get("spk")
                and words[j].get("spk") != words[j + 1].get("spk"))
        if gap >= END_BREATH or turn:
            return "sentence_breath"
        # No gap at all: the next word's first sound is inside the cut.
        return "sentence" if gap >= 0.2 else "run_on"
    word = re.sub(r"[^a-z']", "", bare.lower())
    if (j + 1 < len(words) and words[j].get("spk") and words[j + 1].get("spk")
            and words[j].get("spk") != words[j + 1].get("spk") and word not in _DANGLING):
        return "pause"  # another voice takes over: this one has finished
    if bare.endswith((",", ";", ":", "-", "—")):
        return "comma_pause" if gap >= LONG_PAUSE else None
    if gap >= BARE_PAUSE:
        return None if word in _DANGLING else "pause"
    if gap >= 0.15 and word not in _DANGLING and j + 1 < len(words):
        nxt = str(words[j + 1].get("w") or "").strip().lstrip("\"'“‘(")
        first = re.split(r"['’,.!?]", nxt.lower())[0]
        if nxt[:1].isupper() and first in _SENTENCE_OPENERS:
            return "opener"
    return None


def _closes_thought(j, words, min_pause=0.8, pauses=True, breath=0.0):
    """True when word ``j`` is a place a clip can end (end_kind): with
    ``pauses`` False only a sentence end, with ``breath`` only one followed by
    that much quiet."""
    kind = end_kind(j, words)
    if kind is None:
        return False
    if breath > 0:
        return kind == "sentence_breath"
    if not pauses:
        return kind in ("sentence_breath", "sentence")
    return True


def settle_start_on_thought(word_idx, words, max_forward=3.0, max_back=2.0):
    """Index of the word a clip that starts near ``word_idx`` should start on.

    A clip that opens on the tail of the previous sentence ("...to make even
    more money. It's an interesting business") opens on words that mean
    nothing. When ``word_idx`` is mid-sentence, the next sentence start within
    ``max_forward`` seconds wins (the fragment is dropped); failing that, the
    one this sentence began on, within ``max_back`` seconds."""
    def opens(j):
        return j == 0 or _closes_thought(j - 1, words)

    if opens(word_idx):
        return word_idx
    base = float(words[word_idx].get("s", 0))
    for j in range(word_idx + 1, len(words)):
        if float(words[j].get("s", 0)) - base > max_forward:
            break
        if opens(j):
            return j
    for j in range(word_idx - 1, -1, -1):
        if base - float(words[j].get("s", 0)) > max_back:
            break
        if opens(j):
            return j
    return word_idx


def _passes(main_speaker):
    """(kinds of ending, voice) in the order they are tried: the surest kind
    first, and the main person's words before anyone's at the two sure kinds."""
    voices = [main_speaker, None] if main_speaker else [None]
    out = []
    for kind in ("sentence_breath", "pause"):
        out += [((kind,), v) for v in voices]
    out += [(("comma_pause",), None)]
    out += [(("sentence",), v) for v in voices]
    out += [(("opener",), None), (("run_on",), None)]
    return out


def _said_by(j, words, speaker, last=3):
    """True when the clip's last ``last`` words up to ``j`` are ``speaker``'s:
    a lone "Well." of theirs after someone else's line is not their ending."""
    if speaker is None:
        return True
    return all(w.get("spk") in (None, speaker) for w in words[max(0, j - last + 1):j + 1])


def settle_end_on_thought(word_idx, clip_start, words, video_duration,
                          min_duration=15.0, max_duration=60.0,
                          max_extend=12.0, backward=True, main_speaker=None):
    """Index of the word a clip that ends near ``word_idx`` should end on.

    A finished sentence first: the first word from ``word_idx`` on that closes
    one, within ``max_extend`` seconds and ``max_duration`` of ``clip_start``
    (the model usually stops a beat early); failing that the last one before
    it, as long as the clip keeps ``min_duration`` and most of its length. A
    clip a little shorter that ends on a full stop beats one that ends on
    "and then I". Only when the transcript has no sentence end in reach does a
    long pause count as one. ``word_idx`` itself when there is neither.

    ``main_speaker`` (the transcript's "S1"): a clip ends on that person's
    words when any in reach close a thought, never on the interviewer's
    reaction or next question."""
    n = len(words)
    base_end = float(words[word_idx].get("e", 0))
    floor = max(float(min_duration), 0.6 * (base_end - clip_start))
    # Forward first, through every kind of ending: the model chose to run to
    # about here, and the payoff is usually what comes next. Backing up to an
    # earlier sentence is the last resort (it can drop the very line the clip
    # is about).
    def ahead(reach, passes):
        for kinds, voice in passes:
            for j in range(word_idx, n):
                e = float(words[j].get("e", 0))
                if (e - base_end > reach or e - clip_start > max_duration
                        or e > float(video_duration)):
                    break
                if end_kind(j, words) in kinds and _said_by(j, words, voice):
                    return j
        return None

    def behind(reach, passes):
        for kinds, voice in passes:
            for j in range(word_idx - 1, -1, -1):
                e = float(words[j].get("e", 0))
                if e - clip_start < floor or base_end - e > reach:
                    break
                if end_kind(j, words) in kinds and _said_by(j, words, voice):
                    return j
        return None

    def behind_closest(passes):
        # Backing up loses content: the nearest usable ending wins, whatever
        # its kind, not the surest one twenty seconds back.
        kinds = {k for p in passes for k in p[0]}
        for j in range(word_idx - 1, -1, -1):
            if float(words[j].get("e", 0)) - clip_start < floor:
                break
            if end_kind(j, words) in kinds and _said_by(j, words, main_speaker if any(
                    p[1] for p in passes) and end_kind(j, words) in ("sentence_breath", "pause")
                    else None):
                return j
        return None

    every = _passes(main_speaker)
    theirs = [p for p in every if p[1] is not None and p[0][0] in ("sentence_breath", "pause")]
    near = min(4.0, max_extend)
    # 1. the main person finishing, just ahead or just behind (the other voice
    #    is usually a short reaction or the next question); 2. any sure ending
    #    a few seconds on; 3. anything as far as ``max_extend``: a weaker ending
    #    right here beats a sure one ten seconds into the next topic, and the
    #    payoff usually comes after where the model stopped; 4. back, last.
    usable = [p for p in every if p[0][0] != "run_on"]
    last_resort = [p for p in every if p[0][0] == "run_on"]
    stages = [lambda: ahead(near, theirs), lambda: behind(6.0, theirs) if backward else None,
              lambda: ahead(near, usable), lambda: ahead(max_extend, usable),
              lambda: behind_closest(usable) if backward else None,
              lambda: ahead(near, last_resort),
              lambda: behind(float("inf"), last_resort) if backward else None]
    for stage in stages:
        found = stage()
        if found is not None:
            return found
    return word_idx


def snap_clip_to_words(start, end, words, video_duration,
                       min_duration=15.0, max_duration=60.0,
                       search_window=1.5, max_lead=0.35, max_tail=0.45,
                       finish_thought=True, end_grace=0.0, main_speaker=None):
    """
    Snap Gemini-proposed clip boundaries onto real word boundaries plus a bit
    of the surrounding silence. LLMs are bad at millisecond arithmetic; the
    word-level timestamps are ground truth, so cuts land in pauses instead of
    mid-word.

    words: [{'w','s','e'}, ...] for the whole video, sorted by start.
    Returns (start, end); falls back to the input if no words are nearby or
    snapping cannot satisfy the duration bounds.

    ``end_grace``: seconds a clip may run past ``max_duration`` to reach the
    end of its sentence. The length limit is a preference; a clip that stops
    in the middle of a sentence is a defect, so the limit gives first.

    ``main_speaker``: with the words labelled by voice (``spk``), the clip
    ends on that person's words when it can (settle_end_on_thought).
    """
    original = (round(float(start), 3), round(float(end), 3))
    if not words:
        return original

    starts = [float(w.get("s", 0)) for w in words]
    ends = [float(w.get("e", 0)) for w in words]

    # START: snap to the nearest word start, then lead into the silence before it.
    new_start = float(start)
    candidates = [s for s in starts if abs(s - new_start) <= search_window]
    if candidates:
        word_start = min(candidates, key=lambda s: abs(s - new_start))
        if finish_thought:
            word_start = starts[settle_start_on_thought(starts.index(word_start), words)]
        prev_ends = [e for e in ends if e <= word_start]
        if prev_ends:
            gap = max(0.0, word_start - max(prev_ends))
            lead = min(max_lead, gap / 2)
        else:
            lead = max_lead
        new_start = max(0.0, word_start - lead)

    # END: snap to the nearest word end, then trail into the silence after it.
    new_end = float(end)
    candidates = [e for e in ends if abs(e - new_end) <= search_window]
    if candidates:
        word_end = min(candidates, key=lambda e: abs(e - new_end))
        if finish_thought:
            # The model often stops a beat early, mid-point. Carry the end on
            # to where the sentence (or the speaker's pause) actually lands.
            idx = ends.index(word_end)
            idx = settle_end_on_thought(idx, new_start, words, video_duration,
                                        min_duration=min_duration,
                                        max_duration=max_duration + end_grace,
                                        main_speaker=main_speaker)
            word_end = ends[idx]
        next_starts = [s for s in starts if s >= word_end]
        if next_starts:
            gap = max(0.0, min(next_starts) - word_end)
            tail = min(max_tail, gap / 2)
        else:
            tail = max_tail
        new_end = min(float(video_duration), word_end + tail)

    def _air_after(word_end, most=0.2):
        # Never into the next word: half the silence after this one, at most.
        nxt = [st for st in starts if st >= word_end]
        return min(most, max(0.0, (min(nxt) - word_end) / 2)) if nxt else most

    # Repair duration bounds while staying on word boundaries.
    if new_end - new_start < min_duration:
        target = new_start + min_duration
        later = sorted(e for e in ends if e >= target)
        if later and later[0] - new_start <= max_duration:
            end_idx = ends.index(later[0])
            if finish_thought:
                end_idx = settle_end_on_thought(
                    end_idx, new_start, words, video_duration,
                    min_duration=min_duration, max_duration=max_duration + end_grace,
                    backward=False, main_speaker=main_speaker)
            new_end = min(float(video_duration), ends[end_idx] + _air_after(ends[end_idx]))
        else:
            return original
    limit = max_duration + (end_grace if finish_thought else 0.0)
    if new_end - new_start > limit:
        target = new_start + limit
        earlier = [e for e in ends if new_start < e <= target]
        # The last finished sentence that fits, before any word that fits.
        closed = []
        for kinds, voice in (_passes(main_speaker) if finish_thought else ()):
            closed = [ends[j] for j in range(len(words))
                      if new_start + min_duration <= ends[j] <= target
                      and end_kind(j, words) in kinds
                      and _said_by(j, words, voice)]
            if closed:
                break
        if closed:
            new_end = max(closed) + _air_after(max(closed))
        else:
            new_end = (max(earlier) + _air_after(max(earlier))) if earlier else target
        new_end = min(new_end, new_start + limit, float(video_duration))

    if new_end <= new_start or new_end - new_start < min_duration:
        return original
    return (round(new_start, 3), round(new_end, 3))
