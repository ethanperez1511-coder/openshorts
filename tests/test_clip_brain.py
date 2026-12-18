"""Clip Brain: parsing, matching, fair comparison and the report, on made-up
data (the real numbers live in studio_data/, never in the repo)."""
import json
import math
import random

import pytest

from clip_brain import captions, match, mine, report, store


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", str(tmp_path))
    return store.connect()


def _words(text, start=0.0, step=0.4):
    return [{"w": w, "s": round(start + i * step, 3), "e": round(start + i * step + step, 3)}
            for i, w in enumerate(text.split())]


class TestCaptions:
    def test_json3_words_and_times(self):
        data = {"events": [
            {"tStartMs": 1000, "dDurationMs": 2000,
             "segs": [{"utf8": "I"}, {"utf8": " spent", "tOffsetMs": 300}, {"utf8": " money", "tOffsetMs": 900}]},
            {"tStartMs": 3000, "dDurationMs": 10, "segs": [{"utf8": "\n"}]},
            {"tStartMs": 3200, "dDurationMs": 1000, "segs": [{"utf8": "today"}]},
        ]}
        w = captions.parse_json3(data)
        assert [x["w"] for x in w] == ["I", "spent", "money", "today"]
        assert w[1]["s"] == 1.3 and w[1]["e"] == 1.9  # ends where the next word starts
        assert w[3]["s"] == 3.2

    def test_norm(self):
        assert captions.norm("Money!") == "money" and captions.norm("$500,000") == "500000"


class TestMatch:
    def _source(self):
        rnd = random.Random(1)
        vocab = [f"w{i}" for i in range(400)]
        return _words(" ".join(rnd.choice(vocab) for _ in range(3000)))

    def test_contiguous_clip(self):
        src = self._source()
        piece = src[1000:1060]
        short = _words(" ".join(w["w"] for w in piece), start=0.0)
        segs = match.align(short, src)
        assert len(segs) == 1
        assert abs(segs[0][2] - src[1000]["s"]) < 0.01
        d = match.describe(segs)
        assert d["cuts"] == 0 and d["reordered"] == 0

    def test_cut_and_reorder_are_seen(self):
        src = self._source()
        a, b, c = src[500:540], src[600:640], src[200:240]   # jump forward, then back
        short = _words(" ".join(w["w"] for w in a + b + c))
        segs = match.align(short, src)
        d = match.describe(segs)
        assert d["cuts"] == 2 and d["reordered"] == 1

    def test_index_picks_the_right_source_and_refuses_noise(self):
        idx = match.Index()
        src = self._source()
        idx.add("A", src)
        idx.add("B", _words(" ".join(f"z{i}" for i in range(3000))))
        best, conf = idx.best_source(_words(" ".join(w["w"] for w in src[50:90])))
        assert best == "A" and conf > 0.9
        _, conf = idx.best_source(_words("totally different words that never appear anywhere here ok"))
        assert conf < match.MIN_CONFIDENCE


def _seed(con, n_per_channel=30, effect=0.4):
    """Two channels of different size; hook_type=bold_claim truly does better."""
    rnd = random.Random(3)
    for ch, base in (("big", 5.0), ("small", 3.5)):
        con.execute("INSERT INTO channels (id, name, followers) VALUES (?,?,?)", (ch, ch, 10 ** base))
        for i in range(n_per_channel):
            vid = f"{ch}{i}"
            bold = i % 2 == 0
            lv = base + rnd.gauss(0, 0.15) + (effect if bold else 0)
            con.execute("INSERT INTO shorts (id, channel_id, title, upload_date, duration, url, detail_ok)"
                        " VALUES (?,?,?,?,?,?,1)", (vid, ch, f"t{vid}", "20261101", 30 + i % 20,
                                                    f"https://youtu.be/{vid}"))
            con.execute("INSERT INTO metrics VALUES (?,?,?,?,?)", (vid, 1.0, int(10 ** lv), 0, 0))
            labels = {"hook_type": "bold_claim" if bold else "story_open", "format": "single_face_fullscreen",
                      "music": "none", "zoom_punch_ins": i % 3 == 0, "overlay_hook_text": ""}
            con.execute("INSERT INTO labels VALUES (?,?,?,?,?,NULL)", (vid, "m", json.dumps(labels), 0, 1.0))
    con.commit()


class TestFairComparison:
    CFG = {"min_age_days": 7, "max_age_days": 400, "lane": "test"}

    def test_channel_size_is_removed(self, con):
        from datetime import date
        _seed(con)
        data, medians = mine.rows(con, self.CFG, today=date(2026, 12, 18))
        big = [r["perf"] for r in data if r["channel"] == "big"]
        small = [r["perf"] for r in data if r["channel"] == "small"]
        assert abs(mine._median(big)) < 0.3 and abs(mine._median(small)) < 0.3

    def test_real_effect_holds_up_and_noise_does_not(self, con):
        from datetime import date
        _seed(con)
        found, _ = mine.mine(con, self.CFG, log=lambda *a: None, today=date(2026, 12, 18))
        by = {p["id"]: p for p in found}
        assert by["hook_type=bold_claim"]["confidence"] != "not proven"
        assert by["hook_type=bold_claim"]["effect"] > 0.2
        assert by["zoom_punch_ins=true"]["confidence"] == "not proven"
        assert by["hook_type=bold_claim"]["examples"] and by["hook_type=bold_claim"]["counter"]

    def test_too_young_and_too_old_are_left_out(self, con):
        from datetime import date
        _seed(con)
        con.execute("UPDATE shorts SET upload_date='20261216' WHERE id='big0'")
        con.execute("UPDATE shorts SET upload_date='20200101' WHERE id='big1'")
        data, _ = mine.rows(con, self.CFG, today=date(2026, 12, 18))
        ids = {r["id"] for r in data}
        assert "big0" not in ids and "big1" not in ids

    def test_thin_data_proves_nothing(self, con):
        from datetime import date
        _seed(con, n_per_channel=6)
        found, _ = mine.mine(con, self.CFG, log=lambda *a: None, today=date(2026, 12, 18))
        assert all(p["confidence"] == "not proven" for p in found) or not found


class TestStoreAndReport:
    def test_migrations_are_idempotent(self, con):
        con2 = store.connect()
        assert con2.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(len(store.SCHEMA))

    def test_raw_is_never_overwritten(self, con):
        p1 = store.save_raw("shorts", "abc", {"v": 1})
        p2 = store.save_raw("shorts", "abc", {"v": 2})
        assert p1 == p2 and json.load(open(p1)) == {"v": 1}

    def test_report_writes_rules_with_evidence(self, con):
        from datetime import date
        _seed(con)
        cfg = {**TestFairComparison.CFG}
        found, data = mine.mine(con, cfg, log=lambda *a: None, today=date(2026, 12, 18))
        out = report.write(con, cfg, found, data, log=lambda *a: None)
        text = open(out).read()
        assert "hook_type = bold_claim" in text and "example:" in text and "counter-example" in text
        assert "## Gaps" in text


class TestLearningLoop:
    def test_platform_of(self):
        from clip_brain import track
        assert track.platform_of("https://youtube.com/shorts/abcdefghijk?feature=x") == ("youtube", "abcdefghijk")
        assert track.platform_of("https://www.tiktok.com/@cutdaily_media/video/7451234567890")[0] == "tiktok"
        assert track.platform_of("https://www.tiktok.com/t/ZPFAqPg4r/")[0] == "tiktok"
        assert track.platform_of("https://example.com/x") == (None, None)

    def test_rhythm(self):
        from clip_brain import track
        assert track.due(0.5, None) and track.due(5, 1.0) and not track.due(5, 0.5)
        assert not track.due(30, 3) and track.due(30, 6)
        assert not track.due(100, 12) and track.due(100, 24) and not track.due(200, 999)

    def test_views_flow_back_and_never_go_down(self, con, monkeypatch):
        from clip_brain import track
        sched = {"items": [
            {"id": "p1", "status": "posted", "postUrl": "https://youtube.com/shorts/abcdefghijk",
             "title": "Is TJR scared of getting cancelled?", "date": "2026-12-18", "time": "02:00", "views": "100"},
            {"id": "p2", "status": "planned", "postUrl": "", "views": ""},
            {"id": "p3", "status": "posted", "postUrl": "https://www.tiktok.com/@a/video/1", "views": "9000"}]}
        store_ = {"schedule": sched["items"]}
        monkeypatch.setattr(track, "fetch", lambda url: {"views": 5000 if "youtube" in url else 10,
                                                         "likes": 3})
        monkeypatch.setattr(track, "find_clip", lambda t: None)
        monkeypatch.setattr(track.collect, "_pause", lambda *a: None)
        written = {}
        n = track.run_once(con, lambda name: [dict(i) for i in store_[name]],
                           lambda name, items: written.setdefault(name, items),
                           log=lambda *a: None, now=1797600000.0)
        assert n == 2
        by = {i["id"]: i for i in written["schedule"]}
        assert by["p1"]["views"] == "5000" and by["p3"]["views"] == "9000"
        # measured again too soon: nothing happens
        assert track.run_once(con, lambda name: store_[name], lambda *a: None,
                              log=lambda *a: None, now=1797600000.0 + 60) == 0

    def test_weekly_report(self, con, tmp_path):
        from clip_brain import track
        now = 1797600000.0
        for i in range(6):
            con.execute("INSERT INTO posts (id, platform, url, title, posted_at, predicted) VALUES (?,?,?,?,?,?)",
                        (f"p{i}", "tiktok", f"https://t/{i}", f"clip {i}", now - 3600 * (30 + i), 50 + i * 5))
            con.execute("INSERT INTO post_metrics VALUES (?,?,?,?,?,?,?)",
                        (f"p{i}", now, 30 + i, 1000 * (i + 1) ** 2, 10, 1, 0))
        con.commit()
        text = open(track.weekly(con, str(tmp_path / "W.md"), now=now)).read()
        assert "Posts this week: **6**" in text and "Rank correlation" in text and "1.00" in text
        assert "4 of 6 post(s) passed 5,000" in text

    def test_find_clip_by_title(self, tmp_path):
        from clip_brain import track
        job = tmp_path / "job1"
        job.mkdir()
        (job / "x_metadata.json").write_text(json.dumps({"shorts": [
            {"video_title_for_youtube_short": "Is TJR scared of getting cancelled? #TJR", "rank_score": 77,
             "brain": [{"rule": "hook_type = question"}]}]}))
        got = track.find_clip("Is TJR scared of getting cancelled? #TJR #Shorts", output_dir=str(tmp_path))
        assert got[0] == "job1" and got[2] == 77
        assert track.find_clip("totally unrelated title here", output_dir=str(tmp_path)) is None


def test_a_negative_rule_shows_weak_clips_as_examples(con):
    from datetime import date
    _seed(con)
    found, _ = mine.mine(con, TestFairComparison.CFG, log=lambda *a: None, today=date(2026, 12, 18))
    neg = [p for p in found if p["effect"] < 0 and p["confidence"] != "not proven"][0]
    assert max(e["x_channel"] for e in neg["examples"]) <= min(e["x_channel"] for e in neg["counter"])
