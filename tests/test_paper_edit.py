"""Paper edits: ranking with the Brain, the wait, the timeout, the API."""
import json
import os
import sqlite3

import pytest

import paper_edit as pe


def _brain(tmp_path):
    db = tmp_path / "brain.sqlite"
    con = sqlite3.connect(db)
    con.execute("""CREATE TABLE patterns (id TEXT, feature TEXT, value TEXT, claim TEXT, effect REAL,
                   ci_low REAL, ci_high REAL, n_with INTEGER, n_without INTEGER, examples_json TEXT,
                   counter_json TEXT, confidence TEXT, updated_at REAL)""")
    rows = [("hook_type=bold_claim", "hook_type", "bold_claim", "c", 0.301, 0.1, 0.5, 20, 60, "[]", "[]", "strong"),
            ("topic=other", "topic", "other", "c", -0.301, -0.5, -0.1, 12, 60, "[]", "[]", "moderate"),
            ("music=none", "music", "none", "c", 0.5, 0.2, 0.8, 30, 30, "[]", "[]", "strong"),
            ("emotion=calm", "emotion", "calm", "c", 0.4, -0.1, 0.8, 9, 60, "[]", "[]", "not proven"),
            ("duration=low (≤30)", "duration", "low (≤30)", "c", 0.2, 0.05, 0.3, 20, 40, "[]", "[]", "moderate")]
    con.executemany("INSERT INTO patterns VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [r + (0,) for r in rows])
    con.commit()
    return str(db)


def test_only_proven_text_rules_are_used(tmp_path):
    rules = pe.brain_rules(_brain(tmp_path))
    names = {r["id"] for r in rules}
    assert names == {"hook_type=bold_claim", "topic=other", "duration=low (≤30)"}
    assert pe.brain_rules(str(tmp_path / "missing.sqlite")) == []


def test_ranking_follows_the_evidence(tmp_path):
    rules = pe.brain_rules(_brain(tmp_path))
    shorts = [{"start": 0, "end": 40, "predicted_score": 80, "hook_type": "story_open", "topic": "other"},
              {"start": 0, "end": 25, "predicted_score": 75, "hook_type": "bold_claim", "topic": "money"}]
    order = pe.rank(shorts, rules)
    assert order == [1, 0]
    assert shorts[1]["brain"][0]["x"] == 2.0 and shorts[0]["rank_score"] == 70.0


def test_widen_targets(monkeypatch):
    monkeypatch.setenv("CLIP_TARGET_MAX", "6")
    monkeypatch.setenv("CLIP_TARGET_MIN", "6")
    monkeypatch.setenv("PAPER_EDIT_MULTIPLIER", "3")
    assert pe.widen_targets() == 6
    assert os.environ["CLIP_TARGET_MAX"] == "18" and os.environ["CLIP_TARGET_MIN"] == "18"


def test_wait_reads_only_valid_indexes(tmp_path):
    (tmp_path / pe.APPROVAL).write_text(json.dumps({"approved": [0, 2, 99, "x", -1]}))
    got = pe._wait(str(tmp_path), {"created": 0, "timeout_minutes": 10, "order": [1, 0, 2], "top_n": 2},
                   3, clock=lambda: 1, sleep=lambda s: None)
    assert got == {0, 2}


def test_timeout_renders_the_best_or_nothing(tmp_path, monkeypatch):
    pend = {"created": 0, "timeout_minutes": 1, "order": [2, 0, 1], "top_n": 2}
    t = iter([0, 30, 61, 62])
    assert pe._wait(str(tmp_path), pend, 3, clock=lambda: next(t), sleep=lambda s: None) == {2, 0}
    monkeypatch.setenv("PAPER_EDIT_ON_TIMEOUT", "none")
    t = iter([0, 61])
    assert pe._wait(str(tmp_path), pend, 3, clock=lambda: next(t), sleep=lambda s: None) == set()


def test_review_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "brain_rules", lambda *a: [])
    (tmp_path / pe.APPROVAL).write_text(json.dumps({"approved": [1]}))
    data = {"shorts": [{"start": 0, "end": 30, "predicted_score": 90}, {"start": 40, "end": 70, "predicted_score": 60}]}
    tr = {"segments": [{"words": [{"word": " hello", "start": 41, "end": 41.5}]}]}
    keep = pe.review(str(tmp_path), data, tr, 1, log=lambda *a: None)
    assert [c["candidate_index"] for c in keep] == [1]
    assert data["shorts"][0]["review"] == "rejected" and keep[0]["plan"]["first_words"] == "hello"
    assert not (tmp_path / pe.PENDING).exists()


def test_api_paths_are_checked(tmp_path, monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setattr(pe, "OUTPUT_DIR", str(tmp_path))
    with pytest.raises(HTTPException):
        pe._job_dir("../../etc")
    with pytest.raises(HTTPException):
        pe._job_dir("abcdef12-0000-0000-0000-000000000000")
    monkeypatch.setenv("BILLING_ENABLED", "1")
    with pytest.raises(HTTPException) as e:
        pe.list_waiting()
    assert e.value.status_code == 404
