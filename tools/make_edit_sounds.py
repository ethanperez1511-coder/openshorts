"""Builds the sounds the viral edit uses, from nothing but maths.

Everything here is synthesised (sine waves and noise), so the files are ours:
no samples, no copyrighted music. Run once:

    python3 tools/make_edit_sounds.py

Writes into edit_assets/: music_default.m4a (a dark half-time beat with a
long quiet build and a drop at DROP_SECONDS), sfx_impact.wav, sfx_whoosh.wav,
sfx_riser.wav. The edit lines the drop up with the clip's "aura" ending.
"""
import json
import os
import subprocess
import sys
import wave

import numpy as np

SR = 44100
BPM = 140.0
BEAT = 60.0 / BPM
BAR = BEAT * 4
BUILD_BARS = 40
DROP_BARS = 8
DROP_SECONDS = BUILD_BARS * BAR

rng = np.random.default_rng(7)


def t_axis(seconds):
    return np.arange(int(seconds * SR)) / SR


def highpass(x, passes=2):
    for _ in range(passes):
        x = np.diff(x, prepend=x[:1])
    return x


def lowpass(x, width):
    return np.convolve(x, np.ones(width) / width, mode="same")


def place(track, sound, at):
    i = int(at * SR)
    if i >= len(track):
        return
    n = min(len(sound), len(track) - i)
    track[i:i + n] += sound[:n]


def kick():
    t = t_axis(0.32)
    freq = 45 + 95 * np.exp(-t * 32)
    return np.sin(2 * np.pi * np.cumsum(freq) / SR) * np.exp(-t * 9)


def sub(freq, seconds, drive=1.0):
    t = t_axis(seconds)
    glide = freq * (1 + 0.5 * np.exp(-t * 40))
    wave_ = np.sin(2 * np.pi * np.cumsum(glide) / SR)
    env = np.minimum(1.0, t / 0.005) * np.exp(-t * (1.6 / seconds))
    return np.tanh(wave_ * drive) * env


def hat(decay=0.03, level=1.0):
    t = t_axis(0.09)
    return highpass(rng.standard_normal(len(t)), 3) * np.exp(-t / decay) * level * 0.25


def clap():
    t = t_axis(0.28)
    n = highpass(rng.standard_normal(len(t)), 1)
    n = lowpass(n, 6)
    env = np.zeros_like(t)
    for d in (0.0, 0.011, 0.023):
        env += (t >= d) * np.exp(-np.maximum(t - d, 0) * 38)
    return n * env * 0.5


def pad(freqs, seconds):
    t = t_axis(seconds)
    out = np.zeros_like(t)
    for f in freqs:
        for detune in (0.997, 1.0, 1.003):
            out += np.sin(2 * np.pi * f * detune * t)
            out += 0.3 * np.sin(2 * np.pi * 2 * f * detune * t)
    env = np.minimum(1.0, t / 0.6) * np.minimum(1.0, (seconds - t) / 0.6)
    trem = 0.85 + 0.15 * np.sin(2 * np.pi * t / (BEAT * 2))
    return out / (len(freqs) * 3.9) * env * trem


def pluck(freq):
    t = t_axis(0.35)
    return (np.sin(2 * np.pi * freq * t) + 0.4 * np.sin(2 * np.pi * 2 * freq * t)) \
        * np.exp(-t * 11) * 0.5


# i - VI - III - VII in F minor, two bars each.
CHORDS = [
    ((174.61, 207.65, 261.63), 43.65),   # Fm
    ((138.59, 174.61, 207.65), 34.65),   # Db
    ((207.65, 261.63, 311.13), 51.91),   # Ab
    ((155.56, 196.00, 233.08), 38.89),   # Eb
]
ARP = [349.23, 415.30, 523.25, 415.30, 349.23, 311.13, 415.30, 523.25]


def music():
    total = (BUILD_BARS + DROP_BARS) * BAR
    track = np.zeros(int(total * SR) + SR)
    for bar in range(BUILD_BARS + DROP_BARS):
        start = bar * BAR
        chord, root = CHORDS[(bar // 2) % 4]
        dropped = bar >= BUILD_BARS
        if bar % 2 == 0:
            place(track, pad(chord, BAR * 2) * (0.30 if dropped else 0.22), start)
        if not dropped:
            # The build sits under someone talking: a soft low pulse, hats
            # that arrive late, nothing sharp in the range of a voice.
            place(track, sub(root * 2, BEAT * 3) * 0.30, start)
            if bar >= 16:
                for eighth in range(8):
                    place(track, hat(0.02, 0.35 if eighth % 2 else 0.55), start + eighth * BEAT / 2)
            if bar >= 28 and bar % 2 == 1:
                place(track, clap() * 0.35, start + BEAT * 2)
            if bar >= BUILD_BARS - 2:
                for k in range(16):
                    level = 0.15 + 0.5 * ((bar - (BUILD_BARS - 2)) * 16 + k) / 32
                    place(track, clap() * level * 0.6, start + k * BEAT / 4)
        else:
            for beat in (0.0, 1.5, 2.5):
                place(track, kick() * 0.95, start + beat * BEAT)
            place(track, sub(root, BEAT * 1.4, drive=1.1) * 0.85, start)
            place(track, sub(root, BEAT * 1.4, drive=1.1) * 0.85, start + BEAT * 2.5)
            place(track, clap() * 0.9, start + BEAT * 2)
            for eighth in range(8):
                place(track, hat(0.025, 0.8), start + eighth * BEAT / 2)
            for k in range(4):
                place(track, hat(0.015, 0.6), start + BEAT * 3 + k * BEAT / 4)
            for eighth in range(8):
                place(track, pluck(ARP[eighth]) * 0.22, start + eighth * BEAT / 2)
    # A rising hiss into the drop.
    t = t_axis(BAR * 2)
    riser = highpass(rng.standard_normal(len(t)), 2) * (t / t[-1]) ** 2 * 0.10
    place(track, riser, DROP_SECONDS - BAR * 2)
    track = track[:int(total * SR)]
    fade = int(1.5 * SR)
    track[-fade:] *= np.linspace(1, 0, fade)
    return track


def impact():
    t = t_axis(1.8)
    freq = 32 + 70 * np.exp(-t * 9)
    boom = np.tanh(np.sin(2 * np.pi * np.cumsum(freq) / SR) * 1.1) * np.exp(-t * 2.4)
    click = lowpass(rng.standard_normal(len(t)), 4) * np.exp(-t * 60) * 0.5
    return boom + click


def whoosh():
    t = t_axis(0.6)
    n = lowpass(highpass(rng.standard_normal(len(t)), 1), 5)
    env = np.exp(-((t - 0.36) / 0.13) ** 2)
    return n * env * 0.9


def riser():
    t = t_axis(1.6)
    n = highpass(rng.standard_normal(len(t)), 2) * 0.35
    tone = np.sin(2 * np.pi * np.cumsum(200 + 900 * (t / t[-1]) ** 2) / SR) * 0.25
    return (n + tone) * (t / t[-1]) ** 2


def write_wav(path, samples, peak=0.89):
    samples = samples / (np.abs(samples).max() or 1.0) * peak
    data = (np.stack([samples, samples], axis=1) * 32767).astype("<i2")
    with wave.open(path, "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes(data.tobytes())


def main():
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "edit_assets")
    os.makedirs(out, exist_ok=True)
    write_wav(os.path.join(out, "sfx_impact.wav"), impact())
    write_wav(os.path.join(out, "sfx_whoosh.wav"), whoosh())
    write_wav(os.path.join(out, "sfx_riser.wav"), riser())
    import tempfile
    wav = os.path.join(tempfile.mkdtemp(prefix="edit_sounds_"), "music_default.wav")
    write_wav(wav, music())
    m4a = os.path.join(out, "music_default.m4a")
    res = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav,
                          "-c:a", "aac", "-b:a", "160k", m4a])
    if res.returncode != 0:
        sys.exit("ffmpeg could not encode the music")
    with open(os.path.join(out, "music_default.m4a.drop.json"), "w") as f:
        json.dump({"drop": round(DROP_SECONDS, 3)}, f)
    print("wrote", sorted(os.listdir(out)))


if __name__ == "__main__":
    main()
