"""Speaker labels: the grouping and the tagging, on made-up voices (the real
model is measured on a real interview, see speakers.py)."""
import numpy as np

import speakers as sp
from clip_selection import snap_clip_to_words


def _voices(rng, centres, counts, spread=0.12):
    out, truth = [], []
    for k, (c, n) in enumerate(zip(centres, counts)):
        v = c + rng.normal(0, spread, (n, len(c)))
        out.append(v / np.linalg.norm(v, axis=1, keepdims=True))
        truth += [k] * n
    return np.vstack(out), np.array(truth)


class TestGroupVoices:
    def test_two_voices_split_and_the_talker_is_first(self):
        rng = np.random.default_rng(0)
        a = rng.normal(size=64)
        b = a + rng.normal(0, 0.6, 64)
        a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
        emb, truth = _voices(rng, [a, b], [300, 80], spread=0.02)
        lab = sp.group_voices(emb, np.ones(len(emb)))
        assert lab.max() == 1
        assert (lab[truth == 0] == 0).mean() > 0.95  # the one who talks most is S1
        assert (lab[truth == 1] == 1).mean() > 0.9

    def test_one_voice_stays_one(self):
        rng = np.random.default_rng(1)
        a = rng.normal(size=64)
        emb, _ = _voices(rng, [a / np.linalg.norm(a)], [200], spread=0.02)
        assert sp.group_voices(emb, np.ones(len(emb))).max() == 0

    def test_too_few_stretches_is_one_voice(self):
        assert list(sp.group_voices(np.eye(3), [1, 1, 1])) == [0, 0, 0]


class TestStretches:
    def test_breaks_at_pauses_and_sentence_ends(self):
        words = [{"w": "a", "s": 0.0, "e": 0.5}, {"w": "b.", "s": 0.5, "e": 1.0},
                 {"w": "c", "s": 1.0, "e": 1.5}, {"w": "d", "s": 1.5, "e": 2.0},
                 {"w": "e", "s": 3.0, "e": 3.9}]
        runs = sp.stretches(words, shortest=0.8)
        assert [r[2] for r in runs] == [[0, 1], [2, 3], [4]]


class TestEndsOnTheMainPerson:
    def test_a_clip_ends_on_the_main_person_not_the_reaction(self):
        words = []
        t = 0.0
        for k in range(40):
            words.append({"w": "w." if k % 10 == 9 else "w", "s": t, "e": t + 0.4,
                          "spk": "S1"})
            t += 0.5
        # the interviewer's reaction closes a sentence right where the model ended
        words.append({"w": "crazy.", "s": t, "e": t + 0.4, "spk": "S2"})
        _, end = snap_clip_to_words(0.0, t + 0.4, words, 100.0, min_duration=5.0,
                                    main_speaker="S1")
        assert end < t  # ended on S1's "w." before, not on "crazy."
        _, end_any = snap_clip_to_words(0.0, t + 0.4, words, 100.0, min_duration=5.0)
        assert end_any > t

    def test_unlabelled_words_behave_as_before(self):
        words = [{"w": "w.", "s": i * 0.5, "e": i * 0.5 + 0.4} for i in range(40)]
        assert snap_clip_to_words(0.0, 10.0, words, 100.0, min_duration=5.0, main_speaker="S1") \
            == snap_clip_to_words(0.0, 10.0, words, 100.0, min_duration=5.0)


class TestMelMatchesTheTrainingFeatures:
    def test_shape_and_energy(self):
        wav = np.sin(2 * np.pi * 440 * np.arange(16000) / 16000).astype(np.float32)
        mel = sp.mel_frames(wav)
        assert mel.shape == (101, 40)
        assert np.argmax(mel.mean(axis=0)) < 20  # 440 Hz lands in a low band


class TestEncoder:
    def test_unit_embeddings_from_the_shipped_weights(self):
        import os
        import pytest
        if not os.path.exists(sp.WEIGHTS):
            pytest.skip("voice weights not present")
        enc = sp.VoiceEncoder()
        rng = np.random.default_rng(0)
        out = enc(np.abs(rng.normal(0, 1, (2, 160, 40))).astype(np.float32))
        assert out.shape == (2, 256)
        assert np.allclose(np.linalg.norm(out, axis=1), 1, atol=1e-4)
