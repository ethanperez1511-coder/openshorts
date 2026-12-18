"""The edit pass: the parts that decide timing, which is what broke clips.

A clip whose captions, lips and voice disagree is the worst thing this can
ship, so the arithmetic that keeps them together is pinned here.
"""
import viral_edit as ve


class TestFrameGrid:
    def test_boundaries_land_on_frames(self):
        fps = 24000 / 1001
        segs = ve.on_frame_grid([{"start": 3.6, "end": 7.82}, {"start": 7.82, "end": 13.76}],
                                "24000/1001")
        for seg in segs:
            for t in (seg["start"], seg["end"]):
                assert abs(t * fps - round(t * fps)) < 1e-3

    def test_touching_stretches_still_touch(self):
        segs = ve.on_frame_grid([{"start": 0.0, "end": 4.47}, {"start": 4.47, "end": 9.0}], "30/1")
        assert segs[0]["end"] == segs[1]["start"]

    def test_a_stretch_is_never_empty(self):
        seg = ve.on_frame_grid([{"start": 1.0, "end": 1.001}], "30")[0]
        assert seg["end"] - seg["start"] >= 2 / 30 - 1e-6

    def test_fade_is_whole_frames_and_zero_stays_zero(self):
        assert ve.fade_on_grid(0, "30") == 0.0
        fade = ve.fade_on_grid(0.1, "24000/1001")
        frames = fade * 24000 / 1001
        assert abs(frames - round(frames)) < 1e-3 and round(frames) >= 1

    def test_rate_reads_what_ffprobe_prints(self):
        assert abs(ve._rate("24000/1001") - 23.976) < 0.001
        assert ve._rate("30") == 30.0
        assert ve._rate("0/0") == 30.0
        assert ve._rate("not a rate; rm -rf") == 30.0


class TestAuraSource:
    TRACK = [{"start": 0.0, "end": 20.0, "layout": "track"},
             {"start": 20.0, "end": 30.0, "layout": "track"}]

    def test_defaults_to_the_last_moment_of_the_last_shot(self):
        assert ve.aura_source(30.0, self.TRACK) == (28.2, 30.0)

    def test_never_crosses_a_cut(self):
        ranges = [{"start": 0.0, "end": 28.8, "layout": "track"},
                  {"start": 28.8, "end": 30.0, "layout": "track"}]
        start, end = ve.aura_source(30.0, ranges)
        assert start >= 28.8 and end == 30.0

    def test_a_last_shot_too_short_gives_none(self):
        ranges = [{"start": 0.0, "end": 29.5, "layout": "track"},
                  {"start": 29.5, "end": 30.0, "layout": "track"}]
        assert ve.aura_source(30.0, ranges) is None

    def test_a_stacked_ending_gives_none(self):
        ranges = [{"start": 0.0, "end": 30.0, "layout": "split"}]
        assert ve.aura_source(30.0, ranges) is None

    def test_the_named_moment_wins_and_stays_in_its_shot(self):
        start, end = ve.aura_source(30.0, self.TRACK, prefer=(18.5, 21.0))
        assert (start, end) == (18.5, 20.0)  # never before the line starts, nor past its shot
        start, end = ve.aura_source(30.0, self.TRACK, prefer=(10.0, 12.0))
        assert (start, end) == (10.2, 12.0)

    def test_a_named_moment_outside_the_clip_falls_back(self):
        assert ve.aura_source(30.0, self.TRACK, prefer=(40.0, 42.0)) == (28.2, 30.0)
        assert ve.aura_source(30.0, self.TRACK, prefer=("x", None)) == (28.2, 30.0)


class TestPick:
    def test_same_clip_same_track_and_empty_is_none(self):
        tracks = ["a.mp3", "b.mp3", "c.mp3"]
        assert ve.pick(tracks, "clip_1:12.5") == ve.pick(tracks, "clip_1:12.5")
        assert ve.pick([], "anything") is None


class TestCutsOnTheBeat:
    def _rhythm(self, bpm, hits, seconds=30, rate=8000):
        import numpy as np
        out = np.zeros(seconds * rate, dtype="float32")
        beat = 60.0 / bpm
        n = int(0.15 * rate)
        kick = np.sin(2 * np.pi * 60 * np.arange(n) / rate) * np.exp(-np.arange(n) / rate * 25)
        i = 0
        while i * beat / 2 < seconds - 1:
            if (i % 8) / 2 in hits:
                at = int(i * beat / 2 * rate)
                out[at:at + n] += kick
            i += 1
        return out

    def test_finds_the_beat_or_twice_or_half_of_it(self):
        for bpm, hits in ((120, (0, 1, 2, 3)), (95, (0, 2.5)), (140, (0, 1.5, 2.5))):
            beat = ve.beat_seconds(self._rhythm(bpm, hits))
            true = 60.0 / bpm
            assert any(abs(beat - true * k) < 0.01 for k in (0.5, 1, 2)), (bpm, beat)

    def test_silence_and_too_little_audio_give_none(self):
        import numpy as np
        assert ve.beat_seconds(np.zeros(8000 * 20, dtype="float32")) is None
        assert ve.beat_seconds(np.zeros(8000, dtype="float32")) is None

    def test_shots_last_whole_beats_and_stay_watchable(self):
        for beat in (0.33, 0.4286, 0.5, 0.71, 0.86):
            replay, cuts = ve.montage_plan(beat, 3.6, 5, 0.9)
            assert len(cuts) == 5
            for length in cuts + [replay]:
                assert abs(length / beat - round(length / beat)) < 1e-3
            assert 0.6 <= cuts[0] <= 1.72

    def test_no_beat_keeps_the_plain_lengths(self):
        assert ve.montage_plan(None, 3.6, 2, 0.9) == (3.6, [0.9, 0.9])


    def test_without_fallback_a_misfit_gives_none(self):
        ranges = [{"start": 0.0, "end": 30.0, "layout": "split"}]
        assert ve.aura_source(30.0, ranges, prefer=(10.0, 12.0), fallback=False) is None
        assert ve.aura_source(30.0, self_track(), prefer=None, fallback=False) is None


def self_track():
    return [{"start": 0.0, "end": 30.0, "layout": "track"}]


class TestGraphWorksOnStrictFfmpeg:
    """ffmpeg 7 refuses xfade on a stream whose frame rate is unknown, and
    setpts leaves it unknown: every video chain must end on fps again. Every
    edit on the Docker image (ffmpeg 7.1) failed this way on 17-dec-2026."""

    def _graph(self, monkeypatch, **kw):
        import subprocess
        seen = {}

        def fake_run(cmd, *a, **k):
            if "-filter_complex" in cmd:
                seen["graph"] = cmd[cmd.index("-filter_complex") + 1]
            return subprocess.CompletedProcess(cmd, 0, "", "")
        monkeypatch.setattr(ve.subprocess, "run", fake_run)
        monkeypatch.setattr(ve, "_seconds", lambda p: 10.0)
        monkeypatch.setattr(ve, "music_tracks", lambda: [])
        segs = ve.on_frame_grid([{"start": 0, "end": 4}, {"start": 4.5, "end": 9},
                                 {"start": 9, "end": 14}], "30")
        ve.render("in.mp4", "out.mp4", segs, ["fade", "fade", "cut"], [1, 1, 1.12],
                  ve.fade_on_grid(0.1, "30"), (1080, 1920, "30"), [], [], [], **kw)
        return seen["graph"]

    def _check(self, graph):
        for chain in graph.split(";"):
            label = chain.rsplit("[", 1)[-1].rstrip("]")
            if "setpts=PTS-STARTPTS" in chain and not label.startswith("a"):
                after = chain.rsplit("setpts=PTS-STARTPTS", 1)[1]
                assert "fps=" in after, chain

    def test_plain_edit(self, monkeypatch):
        self._check(self._graph(monkeypatch, plain=True))

    def test_edit_with_an_ending(self, monkeypatch):
        self._check(self._graph(monkeypatch, aura=(12.0, 13.8),
                                layout_ranges=[{"start": 0, "end": 14, "layout": "track"}]))

    def test_no_ending_holds_the_last_frame(self, monkeypatch):
        graph = self._graph(monkeypatch, plain=True)
        assert "tpad=stop_mode=clone" in graph
