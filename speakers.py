"""Who is talking, word by word.

Every transcript word gets a ``speaker`` ("S1", "S2", ...) and the transcript a
``speakers`` summary naming the MAIN speaker: the one who talks the most, which
on an interview or podcast is the guest the video is about. The edit uses it so
that a clip ends on the main person's words and its slow-motion ending replays
the main person, never the interviewer's reaction.

The voice model is Resemblyzer's pretrained speaker encoder (Apache 2.0,
edit_assets/VOICE_ENCODER_LICENSE.txt), its weights converted to plain arrays
(edit_assets/voice_encoder.npz) and run here with numpy: no new dependency.

Off with SPEAKER_LABELS=0. Any failure leaves the transcript unlabelled, which
every reader treats as "one speaker": a labelling problem never costs a clip.
"""
import os
import subprocess

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
WEIGHTS = os.path.join(HERE, "edit_assets", "voice_encoder.npz")

SR = 16000
N_FFT = 400          # 25 ms
HOP = 160            # 10 ms
N_MELS = 40
PARTIAL = 160        # frames per partial utterance (1.6 s)
TARGET_DBFS = -30.0

# Clusters whose centres are this close are one person. Measured on a
# 100-minute two-person interview (17-dec-2026): the two voices' centres sat at
# 0.956, so the line between "one voice" and "two" is high; 0.85-0.94 all gave
# the same split, with the main speaker's group 92% the guest's own shots.
SAME_VOICE = 0.90
# A "speaker" with less than this share of the talking is a mis-hearing (a
# laugh, the same voice further from the mic) and joins the nearest real one.
# A real third guest who says this little does not change who the clip is about.
MIN_SHARE = 0.10


def enabled():
    return os.environ.get("SPEAKER_LABELS", "1").strip() != "0" and os.path.exists(WEIGHTS)


# ── audio ────────────────────────────────────────────────────────────────

def load_audio(path):
    """The whole file as 16 kHz mono int16 (half the memory of float32)."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(SR),
         "-f", "s16le", "-"], capture_output=True, timeout=1800).stdout
    return np.frombuffer(raw, dtype="<i2")


def _hz_to_mel(f):
    f = np.asarray(f, dtype=np.float64)
    lin = f / (200.0 / 3)
    log = 15.0 + np.log(np.maximum(f, 1e-10) / 1000.0) / (np.log(6.4) / 27.0)
    return np.where(f >= 1000.0, log, lin)


def _mel_to_hz(m):
    m = np.asarray(m, dtype=np.float64)
    lin = m * (200.0 / 3)
    log = 1000.0 * np.exp((np.log(6.4) / 27.0) * (m - 15.0))
    return np.where(m >= 15.0, log, lin)


_BASIS = None
_WINDOW = None


def _mel_basis():
    """librosa.filters.mel(sr=16000, n_fft=400, n_mels=40): Slaney scale and
    area normalisation, which is what the encoder was trained on."""
    global _BASIS
    if _BASIS is None:
        fft_freqs = np.linspace(0, SR / 2, 1 + N_FFT // 2)
        mel_f = _mel_to_hz(np.linspace(_hz_to_mel(0.0), _hz_to_mel(SR / 2.0), N_MELS + 2))
        fdiff = np.diff(mel_f)
        ramps = mel_f[:, None] - fft_freqs[None, :]
        lower = -ramps[:-2] / fdiff[:-1, None]
        upper = ramps[2:] / fdiff[1:, None]
        weights = np.maximum(0, np.minimum(lower, upper))
        weights *= (2.0 / (mel_f[2:N_MELS + 2] - mel_f[:N_MELS]))[:, None]
        _BASIS = weights.astype(np.float32)
    return _BASIS


def mel_frames(wav):
    """Mel power spectrogram, (frames, 40), as resemblyzer computes it."""
    global _WINDOW
    if _WINDOW is None:
        _WINDOW = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float32)
    y = np.pad(wav.astype(np.float32), N_FFT // 2, mode="reflect")
    n = 1 + (len(y) - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
    spec = np.abs(np.fft.rfft(y[idx] * _WINDOW, axis=1)) ** 2
    return (spec.astype(np.float32) @ _mel_basis().T).astype(np.float32)


def _normalise(wav):
    rms = np.sqrt(np.mean(wav.astype(np.float64) ** 2)) + 1e-9
    return wav * (10 ** (TARGET_DBFS / 20) / rms)


# ── the voice encoder ────────────────────────────────────────────────────

class VoiceEncoder:
    """Resemblyzer's 3-layer LSTM, forward pass only, in numpy."""

    def __init__(self, path=WEIGHTS):
        w = np.load(path)
        self.layers = [(w[f"lstm.weight_ih_l{k}"], w[f"lstm.weight_hh_l{k}"],
                        w[f"lstm.bias_ih_l{k}"] + w[f"lstm.bias_hh_l{k}"]) for k in range(3)]
        self.lin_w, self.lin_b = w["linear.weight"], w["linear.bias"]

    @staticmethod
    def _sigmoid(x):
        return 0.5 * (np.tanh(0.5 * x) + 1.0)

    def __call__(self, mels):
        """(batch, 160, 40) mel partials -> (batch, 256) unit embeddings."""
        x = mels.astype(np.float32)
        for w_ih, w_hh, b in self.layers:
            batch, steps, _ = x.shape
            hidden = w_hh.shape[1]
            pre = x @ w_ih.T + b  # every step's input part at once
            h = np.zeros((batch, hidden), np.float32)
            c = np.zeros((batch, hidden), np.float32)
            outs = np.empty((batch, steps, hidden), np.float32)
            for t in range(steps):
                g = pre[:, t] + h @ w_hh.T
                i, f = self._sigmoid(g[:, :hidden]), self._sigmoid(g[:, hidden:2 * hidden])
                cand, o = np.tanh(g[:, 2 * hidden:3 * hidden]), self._sigmoid(g[:, 3 * hidden:])
                c = f * c + i * cand
                h = o * np.tanh(c)
                outs[:, t] = h
            x = outs
        emb = np.maximum(0, h @ self.lin_w.T + self.lin_b)
        return emb / (np.linalg.norm(emb, axis=1, keepdims=True) + 1e-9)


def _partials(wav):
    """Mel partials of one stretch of speech: 1.6 s windows, 1.3 a second.
    A stretch under 1.6 s is repeated to fill one (better than silence)."""
    need = PARTIAL * HOP
    if len(wav) < need:
        wav = np.tile(wav, int(np.ceil(need / max(len(wav), 1))))[:need]
    mel = mel_frames(_normalise(wav))
    step = max(1, int(round(SR / 1.3 / HOP)))
    starts = list(range(0, max(1, len(mel) - PARTIAL + 1), step))
    return [mel[s:s + PARTIAL] for s in starts if len(mel[s:s + PARTIAL]) == PARTIAL]


# ── stretches of one voice ───────────────────────────────────────────────

def stretches(words, gap=0.35, longest=3.0, shortest=0.8):
    """Runs of consecutive words, broken at pauses over ``gap`` s, at sentence
    ends and at ``longest`` s: each is very likely one voice. Returns
    [(start, end, [word indexes])], keeping only those of ``shortest`` s+."""
    out, cur = [], []
    for k, w in enumerate(words):
        if cur:
            prev = words[cur[-1]]
            breaks = (w["s"] - prev["e"] > gap or w["e"] - words[cur[0]]["s"] > longest
                      or str(prev["w"]).rstrip().endswith((".", "?", "!")))
            if breaks:
                out.append(cur)
                cur = []
        cur.append(k)
    if cur:
        out.append(cur)
    return [(words[c[0]]["s"], words[c[-1]]["e"], c) for c in out
            if words[c[-1]]["e"] - words[c[0]]["s"] >= shortest]


# ── grouping voices ──────────────────────────────────────────────────────

def _kmeans(x, k, weights, iters=25, seed=0):
    rng = np.random.default_rng(seed)
    centres = [x[rng.choice(len(x), p=weights / weights.sum())]]
    for _ in range(1, k):  # k-means++ on cosine distance
        d = 1 - np.max(x @ np.array(centres).T, axis=1)
        p = np.maximum(d, 0) * weights
        if p.sum() <= 0:
            break
        centres.append(x[rng.choice(len(x), p=p / p.sum())])
    centres = np.array(centres)
    for _ in range(iters):
        assign = np.argmax(x @ centres.T, axis=1)
        new = []
        for j in range(len(centres)):
            m = assign == j
            if not m.any():
                continue
            c = (x[m] * weights[m, None]).sum(axis=0)
            new.append(c / (np.linalg.norm(c) + 1e-9))
        new = np.array(new)
        if new.shape == centres.shape and np.allclose(new, centres, atol=1e-5):
            break
        centres = new
    return centres


def group_voices(emb, seconds, same=SAME_VOICE, min_share=MIN_SHARE):
    """Speaker index of each embedding (0 = the one who talks most).

    Over-split first (k-means into up to 12 groups), then merge the two closest
    groups while their centres sound like one voice, then fold any group with
    under ``min_share`` of the talking into its nearest neighbour."""
    seconds = np.asarray(seconds, dtype=np.float64)
    if len(emb) < 4:
        return np.zeros(len(emb), dtype=int)
    centres = _kmeans(emb, min(12, len(emb)), seconds)
    while len(centres) > 1:
        sim = centres @ centres.T
        np.fill_diagonal(sim, -1)
        a, b = np.unravel_index(np.argmax(sim), sim.shape)
        if sim[a, b] < same:
            break
        assign = np.argmax(emb @ centres.T, axis=1)
        m = (assign == a) | (assign == b)
        c = (emb[m] * seconds[m, None]).sum(axis=0)
        merged = c / (np.linalg.norm(c) + 1e-9)
        centres = np.vstack([np.delete(centres, [a, b], axis=0), merged])
    while True:
        assign = np.argmax(emb @ centres.T, axis=1)
        share = np.array([seconds[assign == j].sum() for j in range(len(centres))])
        share = share / max(share.sum(), 1e-9)
        small = [j for j in range(len(centres)) if share[j] < min_share]
        if not small or len(centres) == 1:
            break
        centres = np.delete(centres, min(small, key=lambda j: share[j]), axis=0)
    assign = np.argmax(emb @ centres.T, axis=1)
    order = np.argsort([-seconds[assign == j].sum() for j in range(len(centres))])
    rank = {int(j): r for r, j in enumerate(order)}
    return np.array([rank[int(j)] for j in assign], dtype=int)


def _smooth(labels, starts, ends, max_gap=1.0):
    """A single stretch sandwiched between two of the same other voice, with
    no pause around it, is that voice (an "mm" in the middle of a sentence)."""
    out = list(labels)
    for k in range(1, len(out) - 1):
        if out[k - 1] == out[k + 1] != out[k] and ends[k] - starts[k] < 1.2 \
                and starts[k] - ends[k - 1] < max_gap and starts[k + 1] - ends[k] < max_gap:
            out[k] = out[k - 1]
    return out


# ── the transcript ───────────────────────────────────────────────────────

def embed_stretches(runs, media_path, encoder=None, batch=256):
    """(indexes of the stretches heard, their unit voice embeddings, their
    lengths in seconds), or None when the file has no usable audio."""
    audio = load_audio(media_path)
    if not len(audio):
        return None
    encoder = encoder or VoiceEncoder()
    owner, parts = [], []
    for r, (s, e, _) in enumerate(runs):
        piece = audio[int(s * SR):int(e * SR)].astype(np.float32) / 32768.0
        if len(piece) < SR // 4 or not np.any(piece):
            continue
        for p in _partials(piece):
            owner.append(r)
            parts.append(p)
    if not parts:
        return None
    owner = np.array(owner)
    emb = np.vstack([encoder(np.stack(parts[i:i + batch])) for i in range(0, len(parts), batch)])
    used = sorted(set(owner.tolist()))
    run_emb = np.array([emb[owner == r].mean(axis=0) for r in used])
    run_emb /= np.linalg.norm(run_emb, axis=1, keepdims=True) + 1e-9
    return used, run_emb, [runs[r][1] - runs[r][0] for r in used]


def label_transcript(transcript, media_path, encoder=None, batch=256):
    """Label every word of ``transcript`` in place. Returns the summary
    {"main", "seconds", "count"} or None (left unlabelled)."""
    if not transcript or transcript.get("speakers") or not enabled():
        return (transcript or {}).get("speakers")
    refs, words = [], []
    for seg in transcript.get("segments", []):
        for w in seg.get("words", []) or []:
            try:
                words.append({"w": str(w.get("word", "")), "s": float(w["start"]),
                              "e": float(w["end"])})
                refs.append(w)
            except (KeyError, TypeError, ValueError):
                continue
    order = sorted(range(len(words)), key=lambda k: words[k]["s"])
    words, refs = [words[k] for k in order], [refs[k] for k in order]
    runs = stretches(words)
    if len(runs) < 4:
        return None
    found = embed_stretches(runs, media_path, encoder, batch)
    if found is None:
        return None
    used, run_emb, secs = found
    labels = group_voices(run_emb, secs)
    labels = _smooth(labels, [runs[r][0] for r in used], [runs[r][1] for r in used])

    # Every word takes the voice of its own stretch, or of the nearest one.
    mids = np.array([(runs[r][0] + runs[r][1]) / 2 for r in used])
    by_word = {}
    for r, lab in zip(used, labels):
        for k in runs[r][2]:
            by_word[k] = int(lab)
    talk = {}
    for k, w in enumerate(words):
        lab = by_word.get(k)
        if lab is None:
            lab = int(labels[int(np.argmin(np.abs(mids - (w["s"] + w["e"]) / 2)))])
        name = f"S{lab + 1}"
        refs[k]["speaker"] = name
        talk[name] = talk.get(name, 0.0) + (w["e"] - w["s"])
    for seg in transcript.get("segments", []):
        seg_words = [w for w in seg.get("words", []) or [] if w.get("speaker")]
        if not seg_words:
            continue
        names = [w["speaker"] for w in seg_words]
        seg["speaker"] = max(set(names), key=names.count)
        # The text the clip picker reads: a tag wherever the voice changes.
        parts, last = [], None
        for w in seg_words:
            if w["speaker"] != last:
                parts.append(f"[{w['speaker']}]")
                last = w["speaker"]
            parts.append(str(w.get("word", "")).strip())
        seg["speaker_text"] = " ".join(p for p in parts if p)
    summary = {"main": "S1", "count": len(talk),
               "seconds": {k: round(v, 1) for k, v in sorted(talk.items())}}
    transcript["speakers"] = summary
    return summary


def main_speaker(transcript):
    """The main speaker's label, or None when the transcript is unlabelled
    (or one voice: nothing to tell apart)."""
    info = (transcript or {}).get("speakers") or {}
    return info.get("main") if info.get("count", 0) > 1 else None


def speaker_of(word):
    return (word or {}).get("speaker")
