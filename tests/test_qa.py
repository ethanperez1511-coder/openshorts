"""Quality gate: hashtags, the title check, and the judgement of a measured clip."""
import qa


def test_hashtags_added_once_and_exactly(monkeypatch):
    monkeypatch.setenv("REQUIRED_HASHTAGS", "#TJR, tjrtrades")
    clip = {"video_description_for_tiktok": "Big money #tjr #fyp",
            "video_description_for_instagram": "",
            "video_title_for_youtube_short": "How TJR made 135k"}
    added = qa.add_hashtags(clip)
    assert "#tjrtrades" in clip["video_description_for_tiktok"]
    assert clip["video_description_for_tiktok"].count("#tjr ") + clip["video_description_for_tiktok"].count("#TJR") == 1
    assert clip["video_title_for_youtube_short"].endswith("#TJR #tjrtrades")
    assert added == ["#TJR", "#tjrtrades"]
    assert qa.add_hashtags(clip) == []          # idempotent


def test_title_stays_under_100(monkeypatch):
    monkeypatch.setenv("REQUIRED_HASHTAGS", "#TJR")
    clip = {"video_title_for_youtube_short": "x" * 99}
    qa.add_hashtags(clip)
    assert len(clip["video_title_for_youtube_short"]) <= 100 and clip["video_title_for_youtube_short"].endswith("#TJR")


def test_title_check_rewrites_only_mismatches(monkeypatch):
    monkeypatch.setenv("REQUIRED_HASHTAGS", "")
    shorts = [{"start": 0, "end": 10, "video_title_for_youtube_short": "Influencers are broke",
               "viral_hook_text": "Fake wealth"},
              {"start": 10, "end": 20, "video_title_for_youtube_short": "Fine", "viral_hook_text": "ok"}]
    tr = {"segments": [{"words": [{"word": " car", "start": 1, "end": 1.2},
                                  {"word": " tax", "start": 12, "end": 12.2}]}]}
    seen = {}

    def call(prompt, schema):
        seen["prompt"] = prompt
        return {"clips": [{"i": 0, "matches": False, "reason": "about car tax",
                           "title": "The tax nobody tells you about cars", "hook": "30% just to ship it"},
                          {"i": 1, "matches": True}, {"i": 7, "matches": False, "title": "x"}]}
    assert qa.fix_packaging(shorts, tr, call=call, log=lambda *a: None) == 1
    assert shorts[0]["video_title_for_youtube_short"].startswith("The tax")
    assert shorts[0]["packaging_fix"]["old_title"] == "Influencers are broke"
    assert shorts[1]["video_title_for_youtube_short"] == "Fine"
    assert "car" in seen["prompt"]


def test_a_failing_model_never_blocks(monkeypatch):
    monkeypatch.setenv("REQUIRED_HASHTAGS", "#TJR")
    shorts = [{"start": 0, "end": 5, "video_title_for_youtube_short": "t"}]
    tr = {"segments": [{"words": [{"word": "hi", "start": 1, "end": 2}]}]}

    def boom(p, s):
        raise RuntimeError("quota")
    qa.fix_packaging(shorts, tr, call=boom, log=lambda *a: None)
    assert "#TJR" in shorts[0]["video_title_for_youtube_short"]


def _m(**kw):
    base = {"width": 1080, "height": 1920, "duration": 40.0, "black": [], "frozen": [],
            "lufs": -14.0, "peak": -1.0}
    base.update(kw)
    return base


def test_judge():
    assert qa.judge(_m()) == ([], [])
    p, _ = qa.judge(_m(black=[(10.0, 11.0)]))
    assert p and "black" in p[0]
    assert qa.judge(_m(black=[(39.2, 40.0)])) == ([], [])          # the ending may fade out
    p, _ = qa.judge(_m(width=1920, height=1080))
    assert p and "9:16" in p[0]
    assert qa.judge(_m(width=1216, height=2160))[0] == []           # bigger 9:16 is fine
    _, w = qa.judge(_m(frozen=[(5.0, 9.0)], lufs=-20.0, peak=0.2), first_word_at=2.4)
    assert len(w) == 4
    assert qa.judge(_m(duration=0, width=None))[0] == ["the file has no readable picture"]
    p, _ = qa.judge(_m(), sync_ok=False)
    assert p == ["picture and sound are out of sync"]
