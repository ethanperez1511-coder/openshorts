"""The "edit" pass: turns a framed talking clip into something that reads as
edited. One ffmpeg run does all of it, so it costs one encode:

- the kept stretches of speech, joined (crossfade over a removed pause, hard
  cut + punch-in on continuous speech), with a white flash and a whoosh where
  the flash-forward hook hands over to the clip;
- a music bed under the voice that builds and DROPS on the ending;
- the "aura" ending: the last moment replayed in slow motion, graded (darker,
  desaturated, glow, vignette), slowly pushing in, with an impact hit, then
  optional b-roll shots, fading to black.

Music: any audio file in ``studio_data/music/`` (the owner's own tracks, never
committed), else the synthesised beat in ``edit_assets/``. B-roll: any video in
``studio_data/broll/``. Nothing here draws text or a logo.

Every filter keeps a constant frame size. A crop or scale whose size changes
from frame to frame loses frames on some ffmpeg builds, and a clip whose
picture is shorter than its sound is the worst thing this can ship.
"""
import hashlib
import json
import os
import random
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "edit_assets")
MUSIC_DIR = os.path.join(HERE, "studio_data", "music")
BROLL_DIR = os.path.join(HERE, "studio_data", "broll")
AUDIO_EXT = (".mp3", ".m4a", ".wav", ".aac", ".ogg", ".flac")
VIDEO_EXT = (".mp4", ".mov", ".mkv", ".webm", ".m4v")

# Loudness the bed is brought to (RMS dB): well under a voice while someone
# talks, up front once the talking is over.
UNDER_DB = -31.0
DROP_DB = -15.0


def _on(name, default="1"):
    return os.environ.get(name, default).strip() == "1"


def _num(name, default):
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return float(default)


def _files(folder, exts):
    try:
        return sorted(os.path.join(folder, f) for f in os.listdir(folder)
                      if f.lower().endswith(exts) and not f.startswith("."))
    except OSError:
        return []


def _seconds(path):
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", path], capture_output=True, text=True, timeout=60).stdout
        return float(out.strip())
    except (ValueError, OSError, subprocess.SubprocessError):
        return 0.0


def _rate(text):
    """Frames per second from ffprobe's "24000/1001" (or "30")."""
    try:
        num, _, den = str(text).partition("/")
        value = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return 30.0
    return value if 1.0 <= value <= 240.0 else 30.0


def pick(items, key):
    """One of ``items``, the same one every time for the same ``key`` (a clip
    re-rendered keeps its track), spread evenly across clips."""
    if not items:
        return None
    digest = hashlib.sha1(str(key).encode("utf-8", "replace")).hexdigest()
    return items[int(digest[:8], 16) % len(items)]


def music_tracks():
    """The owner's tracks when there are any, otherwise the built-in beat."""
    own = _files(MUSIC_DIR, AUDIO_EXT)
    if own:
        return own
    return _files(ASSETS, (".m4a",))


def _db(x):
    import math
    return 20 * math.log10(max(float(x), 1e-6))


def analyse_track(path, window=0.5):
    """Where a track drops and how loud it is either side of that.

    {"drop": seconds or None, "before_db", "after_db", "seconds"}. The drop is
    the moment the 4 s after are louder than the 4 s before by the widest
    margin; a track that is level all the way through has none. A sidecar
    ``<track>.drop.json`` with {"drop": seconds} pins it by hand."""
    import numpy as np
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", "8000",
         "-f", "s16le", "-"], capture_output=True, timeout=300).stdout
    samples = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
    step = int(8000 * window)
    n = len(samples) // step
    if n < 8:
        return {"drop": None, "before_db": -20.0, "after_db": -20.0,
                "seconds": len(samples) / 8000.0}
    rms = np.sqrt((samples[:n * step].reshape(n, step) ** 2).mean(axis=1) + 1e-12)
    span = int(4 / window)
    drop_i = None
    try:
        with open(path + ".drop.json") as f:
            drop_i = int(round(float(json.load(f)["drop"]) / window))
    except (OSError, ValueError, KeyError, TypeError):
        best = 0.0
        for i in range(span * 2, n - span):
            jump = rms[i:i + span].mean() - rms[i - span:i].mean()
            if jump > best:
                best, drop_i = jump, i
        if drop_i is not None and best < 0.35 * rms.mean():
            drop_i = None
    if drop_i is None or not (0 < drop_i < n):
        level = _db(rms.mean())
        return {"drop": None, "before_db": level, "after_db": level,
                "seconds": n * window, "beat": beat_seconds(samples)}
    after = samples[int(drop_i * window * 8000):]
    return {"drop": round(drop_i * window, 3),
            "before_db": _db(rms[max(0, drop_i - 60):drop_i].mean()),
            "after_db": _db(rms[drop_i:drop_i + span * 2].mean()),
            "seconds": n * window, "beat": beat_seconds(after)}


def beat_seconds(samples, rate=8000):
    """Length of one beat of a piece of music (mono samples), or None.

    The loudness is followed 100 times a second; where it jumps is a hit
    (kick, clap). The gap those hits repeat at most strongly, between 70 and
    180 beats a minute, is the beat. Good enough to put cuts on the music:
    being out by a factor of two still lands every cut on a beat."""
    import numpy as np
    hop = rate // 100
    n = min(len(samples) // hop, 100 * 60)  # a minute is plenty
    if n < 100 * 4:
        return None
    energy = np.sqrt((samples[:n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-12)
    onset = np.maximum(0.0, np.diff(np.log(energy + 1e-4)))
    # Hits are one sample wide; widened a little, a gap that falls between two
    # samples still lines them up.
    onset = np.convolve(onset, [0.25, 0.6, 1.0, 0.6, 0.25], mode="same")
    onset -= onset.mean()
    if not np.any(onset):
        return None
    def repeat(lag):
        if lag >= len(onset) - 100:
            return 0.0
        return float(np.dot(onset[:-lag], onset[lag:])) / (len(onset) - lag)

    def near(lag, slack):
        # A whole-sample gap, multiplied, drifts off the true one.
        return max(repeat(k) for k in range(lag - slack, lag + slack + 1))

    # A beat is a gap the rhythm repeats at AND at two, four and eight times
    # it (the bar counts double). A syncopated kick repeats every beat and a
    # half, which the bar test throws out.
    best, best_lag = 0.0, None
    for lag in range(int(100 * 60 / 180), int(100 * 60 / 70) + 1):
        score = repeat(lag) + near(lag * 2, 1) + 2 * near(lag * 4, 2) + near(lag * 8, 4)
        if score > best:
            best, best_lag = score, lag
    if best_lag is None:
        return None
    # Sharpen past the 10 ms steps: the same rhythm four beats on.
    fine = max(range(best_lag * 4 - 2, best_lag * 4 + 3), key=repeat)
    finer = max(range(fine * 4 - 2, fine * 4 + 3), key=repeat)  # and sixteen
    return round((finer / 16 if repeat(finer) > 0 else fine / 4) / 100.0, 5)


def montage_plan(beat, replay_seconds, shots, shot_seconds):
    """(replay length, length of each following shot), on the beat.

    The ending starts on the drop, so a shot that lasts a whole number of
    beats cuts on the music. ``beat`` None (no clear rhythm) keeps the plain
    lengths. Shots land between 0.6 and 1.6 s whatever the tempo."""
    if not beat or beat <= 0:
        return replay_seconds, [shot_seconds] * shots
    per = max(1, round(shot_seconds / beat))
    while per > 1 and per * beat > 1.6:
        per -= 1
    while per * beat < 0.6:
        per += 1
    bars = max(per, round(replay_seconds / beat / 2) * 2)  # an even count of beats
    return round(bars * beat, 4), [round(per * beat, 4)] * shots


def aura_source(duration, layout_ranges, want=1.8, least=1.0, prefer=None,
                fallback=True):
    """(start, end) of the stretch of the framed clip the ending replays, or
    None. ``prefer`` is the moment to replay (the main person landing a
    line), clip-relative; without one, or when it does not fit, the clip's
    last moment, unless ``fallback`` is False.

    Either way the stretch has to sit inside ONE shot and that shot has to be
    a face-tracked one: slowing down a stacked or blurred-background frame is
    not a look, and a replay that crosses a cut shows two different shots."""
    ranges = sorted(layout_ranges or [], key=lambda r: r["start"])

    def inside_shot(point):
        if not ranges:
            return (0.0, duration)
        for r in ranges:
            if r["start"] <= point <= r["end"] + 0.25:
                if str(r.get("layout")).lower() != "track":
                    return None
                return (r["start"], min(r["end"], duration))
        return None

    if prefer:
        found = _inside_one_shot(prefer, duration, want, least, inside_shot)
        if found or not fallback:
            return found
    elif not fallback:
        return None
    shot = inside_shot(duration - 0.05)
    if not shot:
        return None
    span = min(want, duration - shot[0] - 0.05, duration)
    if span < least:
        return None
    return (round(duration - span, 3), round(duration, 3))


def _inside_one_shot(prefer, duration, want, least, inside_shot):
    """The last ``want`` s of the clip-relative ``prefer`` span, kept inside
    the one face-framed shot its middle sits in; None if that leaves too little."""
    try:
        p0, p1 = float(prefer[0]), float(prefer[1])
    except (TypeError, ValueError, IndexError):
        return None
    if not 0 <= p0 < p1 <= duration + 0.05:
        return None
    shot = inside_shot((p0 + p1) / 2)
    if not shot:
        return None
    e = min(p1, shot[1], duration)
    s0 = max(shot[0] + 0.05, p0, e - want)
    if e - s0 < least:
        return None
    return (round(s0, 3), round(e, 3))


def _grade(width, height):
    """The ending's look: darker, cooler, less colour, a soft glow, a vignette."""
    return ("eq=contrast=1.32:brightness=-0.03:saturation=0.42:gamma=0.96,"
            "colorbalance=bs=0.08:bm=0.03:rs=-0.04,"
            "split[g0][g1];[g1]gblur=sigma=14[g2];"
            "[g0][g2]blend=all_mode=softlight:all_opacity=0.35,"
            "vignette=angle=PI/4.6,format=yuv420p")


def on_frame_grid(segments, rate):
    """``segments`` with every boundary moved onto a frame of the clip.

    A stretch that starts or ends between two frames comes out a fraction of
    a frame longer in picture than in sound, and twelve of them in a row put
    the captions and the voice visibly apart. On the grid each stretch is a
    whole number of frames and exactly that long in sound."""
    fps = _rate(rate)
    out = []
    for seg in segments:
        k0 = int(round(float(seg["start"]) * fps))
        k1 = max(k0 + 2, int(round(float(seg["end"]) * fps)))
        out.append({"start": round(k0 / fps, 5), "end": round(k1 / fps, 5)})
    return out


def fade_on_grid(fade, rate):
    """A crossfade length that is a whole number of frames (0 stays 0)."""
    fps = _rate(rate)
    return round(max(1, int(round(fade * fps))) / fps, 5) if fade > 0 else 0.0


def render(clip_path, out_path, segments, joins, zooms, fade, video_info,
           video_args, audio_args, scrub, key="", layout_ranges=None,
           teaser=False, aura=None, plain=False):
    """Render the edit of ``clip_path`` (a framed clip) into ``out_path``.

    ``segments`` are the kept stretches, clip-relative and on the frame grid
    (``on_frame_grid``), ``fade`` a whole number of frames (``fade_on_grid``);
    ``joins``/``zooms`` say how stretch k meets the one before it ("fade": a
    crossfade over a removed pause, "cut": a hard cut) and how tight it is
    framed. ``aura`` is the stretch the ending replays (``aura_source``), None
    for no ending. ``plain`` renders the joined speech alone: no music, no
    ending.

    Returns {"duration", "body", "aura", "music", "broll"}: ``body`` is where
    the speech ends on the new timeline, which is all the captions cover.
    Raises RuntimeError with ffmpeg's own words."""
    W, H, rate = video_info
    fps = _rate(rate)
    norm = f"fps={rate},settb=AVTB"
    n = len(segments)
    graph, inputs = [], []

    def add_input(*args):
        inputs.extend(args)
        return (inputs.count("-i")) - 1

    def frames_of(seconds):
        return int(round(seconds * fps))

    # ── the speech ──────────────────────────────────────────────────────
    # One input per stretch (they may run out of order: the flash-forward
    # comes from later in the clip). The seek lands half a frame early, then
    # the picture is cut by frame COUNT and the sound by the same length in
    # samples, so both are exactly as long as each other, every time.
    half = 0.5 / fps
    counts = []
    for i, seg in enumerate(segments):
        k0, count = frames_of(seg["start"]), max(2, frames_of(seg["end"] - seg["start"]))
        counts.append(count)
        seek = max(0.0, k0 / fps - half)
        lead = k0 / fps - seek  # where the stretch's first frame sits after the seek
        k = add_input("-ss", f"{seek:.5f}", "-t", f"{count / fps + 4 / fps:.5f}", "-i", clip_path)
        v = (f"[{k}:v]{norm},trim=start_frame=0:end_frame={count},setpts=PTS-STARTPTS")
        z = zooms[i]
        if abs(z - 1.0) > 1e-3:
            sw, sh = int(W * z) // 2 * 2, int(H * z) // 2 * 2
            v += f",scale={sw}:{sh},crop={W}:{H}:{(sw - W) // 2}:{int((sh - H) * 0.35)}"
        if teaser and i == 1 and not plain:
            v += ",fade=t=in:st=0:d=0.16:c=white"
        # setpts leaves the frame rate unknown, and ffmpeg 7 then refuses
        # xfade ("constant frame rate"): every chain ends on the rate again.
        graph.append(v + f",{norm},setsar=1[v{i}]")
        graph.append(f"[{k}:a]aresample=48000,atrim=start={lead:.5f}:end={lead + count / fps:.5f},"
                     f"asetpts=PTS-STARTPTS[a{i}]")
    fade_frames = frames_of(fade) if fade > 0 else 0
    overlaps = [0.0] * n  # how much of each stretch is spent blending in
    vprev, aprev = "v0", "a0"
    acc = counts[0]
    teaser_end = acc / fps if teaser and n > 1 else None
    for i in range(1, n):
        if joins[i] == "fade" and fade_frames and min(counts[i], counts[i - 1]) > fade_frames + 1:
            d = fade_frames / fps
            graph.append(f"[{vprev}][v{i}]xfade=transition=fade:duration={d:.5f}:"
                         f"offset={(acc - fade_frames) / fps - 0.002:.5f}[vx{i}]")
            graph.append(f"[{aprev}][a{i}]acrossfade=d={d:.5f}:c1=tri:c2=tri[ax{i}]")
            acc += counts[i] - fade_frames
            overlaps[i] = round(d, 5)
        else:
            # A hard cut still needs the sound eased, or it clicks.
            graph.append(f"[{aprev}]afade=t=out:st={max(0.0, acc / fps - 0.012):.5f}:d=0.012[ao{i}]")
            graph.append(f"[a{i}]afade=t=in:st=0:d=0.012[ai{i}]")
            graph.append(f"[{vprev}][ao{i}][v{i}][ai{i}]concat=n=2:v=1:a=1[vc{i}][ax{i}]")
            graph.append(f"[vc{i}]{norm}[vx{i}]")
            acc += counts[i]
        vprev, aprev = f"vx{i}", f"ax{i}"
    body = acc / fps

    # The music is chosen first: the ending is cut to its beat.
    track = pick(music_tracks(), key) if (_on("EDIT_MUSIC") and not plain) else None
    facts = analyse_track(track) if track else None

    # ── the ending ──────────────────────────────────────────────────────
    src = None if plain else aura
    aura_len, used_broll = 0.0, []
    if src:
        slow = max(0.3, min(_num("EDIT_AURA_SPEED", 0.5), 1.0))
        broll = _files(BROLL_DIR, VIDEO_EXT)
        want_shots = max(0, int(_num("EDIT_BROLL_SHOTS", 5))) if broll else 0
        shot, cuts = montage_plan(
            facts.get("beat") if facts and facts["drop"] is not None else None,
            (src[1] - src[0]) / slow, want_shots,
            max(0.6, min(_num("EDIT_BROLL_SHOT_SECONDS", 0.9), 3.0)))
        if want_shots:
            # With shots to cut to, the replay is the opener, not the whole ending.
            shot = min(shot, max(c for c in cuts) * 2)
        slow = min(1.0, (src[1] - src[0]) / shot)  # the replay fills its beats exactly
        # Every cut of the ending is placed on the running total, in frames:
        # rounding each shot on its own lets the cuts slide off the beat.
        edges, clock = [0], 0.0
        for length in [shot] + (cuts if want_shots else []):
            clock += length
            edges.append(max(edges[-1] + 2, frames_of(clock)))
        frames = edges[1]
        k = add_input("-ss", f"{src[0]:.3f}", "-to", f"{src[1]:.3f}", "-i", clip_path)
        # framerate blends the in-between frames: slow motion without the
        # stutter of repeated frames, at a fraction of motion estimation's cost.
        graph.append(
            f"[{k}:v]setpts=(PTS-STARTPTS)/{slow},framerate=fps={rate}:scene=100,"
            f"zoompan=z='1.04+0.12*on/{frames}':x='iw/2-(iw/zoom/2)':"
            f"y='ih*0.36-(ih/zoom*0.36)':d=1:s={W}x{H}:fps={rate},"
            f"tpad=stop_mode=clone:stop_duration=1,trim=end_frame={frames},"
            f"setpts=PTS-STARTPTS,{norm},setsar=1[au0]")
        pieces, total_frames = ["au0"], frames
        rnd = random.Random(str(key))
        rnd.shuffle(broll)
        lengths = {path: _seconds(path) for path in broll}
        longest = (max(cuts) if cuts else 9e9) + 0.3
        broll = [path for path in broll if lengths[path] >= longest]
        # Fewer files than shots: go round them again, from another moment.
        picks = [broll[i % len(broll)] for i in range(want_shots)] if broll else []
        for i, path in enumerate(picks):
            count = edges[i + 2] - edges[i + 1]
            at = rnd.uniform(0.0, lengths[path] - longest)
            k = add_input("-ss", f"{at:.3f}", "-t", f"{count / fps + 0.25:.3f}", "-i", path)
            label = f"au{len(pieces)}"
            graph.append(
                f"[{k}:v]setpts=PTS-STARTPTS,scale={W}:{H}:force_original_aspect_ratio=increase,"
                f"crop={W}:{H},{norm},tpad=stop_mode=clone:stop_duration=1,"
                f"trim=end_frame={count},setpts=PTS-STARTPTS,{norm},setsar=1[{label}]")
            pieces.append(label)
            total_frames += count
            used_broll.append(os.path.basename(path))
        aura_len = total_frames / fps
        joined = "".join(f"[{p}]" for p in pieces)
        if len(pieces) > 1:
            graph.append(f"{joined}concat=n={len(pieces)}:v=1:a=0,{norm}[aucat]")
            joined = "[aucat]"
        graph.append(
            f"{joined}{_grade(W, H)},fade=t=in:st=0:d=0.22:c=white,"
            f"fade=t=out:st={max(0.0, aura_len - 0.45):.3f}:d=0.45,{norm},"
            f"tpad=stop_mode=clone:stop_duration=1,setsar=1[aura]")
        graph.append(f"[{vprev}][aura]concat=n=2:v=1:a=0,{norm}[vout]")
        vprev = "vout"
    total = body + aura_len
    if not aura_len:
        # No ending to cut to: hold the last frame a beat in silence, so the
        # clip lands instead of stopping on the speaker's last sound.
        hold_frames = frames_of(max(0.0, min(_num("EDIT_END_HOLD", 0.35), 1.0)))
        if hold_frames:
            graph.append(f"[{vprev}]tpad=stop_mode=clone:stop_duration={hold_frames / fps + 0.5:.5f},"
                         f"trim=end_frame={acc + hold_frames},{norm}[vhold]")
            vprev = "vhold"
            total = (acc + hold_frames) / fps

    # ── the sound ───────────────────────────────────────────────────────
    mix = []
    graph.append(f"[{aprev}]apad=whole_dur={total:.3f},atrim=0:{total:.3f}[speech]")
    mix.append("speech")
    if track:
        drop = facts["drop"]
        under = max(-30.0, min(UNDER_DB + _num("EDIT_MUSIC_DB", 0) - facts["before_db"], 24.0))
        loud = max(-30.0, min(DROP_DB + _num("EDIT_MUSIC_DB", 0) - facts["after_db"], 24.0))
        delay, seek = 0.0, 0.0
        if aura_len and drop is not None:
            # The drop lands on the first frame of the ending.
            if drop >= body:
                seek = drop - body
            else:
                delay = body - drop
        elif drop is not None:
            seek = max(0.0, drop - total - 1.0)  # no ending: stay in the build
        k = add_input("-ss", f"{seek:.3f}", "-i", track)
        chain = f"[{k}:a]aresample=48000,asetpts=PTS-STARTPTS"
        if aura_len:
            # volume's `t` is the stream's own clock: before the delay is added.
            switch = body - delay
            chain += (f",volume=eval=frame:volume='if(lt(t,{switch:.3f}),"
                      f"{10 ** (under / 20):.4f},{10 ** (loud / 20):.4f})'")
        else:
            chain += f",volume={10 ** (under / 20):.4f}"
        chain += ",afade=t=in:st=0:d=0.8"
        if delay > 0:
            ms = int(delay * 1000)
            chain += f",adelay={ms}|{ms}"
        chain += (f",apad=whole_dur={total:.3f},atrim=0:{total:.3f},"
                  f"afade=t=out:st={max(0.0, total - 0.6):.3f}:d=0.6[music]")
        graph.append(chain)
        mix.append("music")

    def sfx(name, at, gain_db, label):
        path = os.path.join(ASSETS, name)
        if at is None or at < 0 or plain or not os.path.exists(path) or not _on("EDIT_SFX"):
            return
        k = add_input("-i", path)
        ms = int(at * 1000)
        graph.append(f"[{k}:a]aresample=48000,volume={10 ** (gain_db / 20):.4f},"
                     f"adelay={ms}|{ms},apad=whole_dur={total:.3f},atrim=0:{total:.3f}[{label}]")
        mix.append(label)

    if teaser_end:
        sfx("sfx_whoosh.wav", max(0.0, teaser_end - 0.36), -9.0, "whoosh")
    if aura_len:
        sfx("sfx_riser.wav", max(0.0, body - 1.6), -20.0, "riser")
        sfx("sfx_impact.wav", body, -5.0, "impact")
    if len(mix) > 1:
        graph.append("".join(f"[{m}]" for m in mix)
                     + f"amix=inputs={len(mix)}:duration=first:dropout_transition=0:normalize=0,"
                       f"alimiter=limit=0.75:level=disabled[aout]")
        aprev = "aout"
    else:
        aprev = "speech"

    audio = list(audio_args)
    if "-af" in audio:  # the loudness pass already ran on the cut
        i = audio.index("-af")
        del audio[i:i + 2]
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs,
           "-filter_complex", ";".join(graph),
           "-map", f"[{vprev}]", "-map", f"[{aprev}]",
           *video_args, *audio, "-t", f"{total:.3f}",
           *scrub, "-movflags", "+faststart", out_path]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                         text=True, timeout=1800)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg: {(res.stderr or '').strip()[-500:]}")
    return {"duration": round(total, 3), "body": round(body, 3),
            "aura": round(aura_len, 3), "overlaps": overlaps,
            "bpm": round(60.0 / facts["beat"]) if facts and facts.get("beat") else None,
            "music": os.path.basename(track) if track else None,
            "broll": used_broll}


def sync_report(path):
    """How well a file's picture lines up with its sound.

    {"ok", "video", "audio", "gap", "frames"}: ``video`` is where the last
    frame ends, ``audio`` the sound's length, ``gap`` the longest stretch with
    no new frame. A healthy clip has both lengths within a few frames of each
    other and no hole in its picture."""
    def probe(args):
        return subprocess.run(["ffprobe", "-v", "error", *args, path],
                              capture_output=True, text=True, timeout=300).stdout

    times = []
    for line in probe(["-select_streams", "v:0", "-show_entries",
                       "packet=pts_time,duration_time", "-of", "csv=p=0"]).splitlines():
        parts = line.strip().strip(",").split(",")
        try:
            times.append((float(parts[0]), float(parts[1]) if len(parts) > 1 and parts[1] else 0.0))
        except (ValueError, IndexError):
            continue
    if len(times) < 2:
        return {"ok": False, "video": 0.0, "audio": 0.0, "gap": 0.0, "frames": len(times)}
    times.sort()
    steps = [b[0] - a[0] for a, b in zip(times, times[1:])]
    typical = sorted(steps)[len(steps) // 2] or 0.04
    video_end = times[-1][0] + (times[-1][1] or typical) - times[0][0]
    try:
        audio = float(probe(["-select_streams", "a:0", "-show_entries",
                             "stream=duration", "-of", "csv=p=0"]).strip().split("\n")[0])
    except ValueError:
        audio = None
    gap = max(steps)
    ok = gap <= max(0.2, typical * 4)
    if audio is not None:
        ok = ok and abs(video_end - audio) <= 0.35
    return {"ok": bool(ok), "video": round(video_end, 3),
            "audio": None if audio is None else round(audio, 3),
            "gap": round(gap, 3), "frames": len(times)}
