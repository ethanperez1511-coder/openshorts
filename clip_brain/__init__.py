"""Clip Brain: learn what wins in a lane from evidence, before clipping.

Backwards first: collect a creator's short clips with their numbers, pull the
captions of the shorts and of the long videos they came from, match every
short to the exact moments it used, label each short blind (no numbers in
sight), then compare fairly and keep only patterns the data supports, each
with its evidence and its counter-examples.

Everything lives in one SQLite file under studio_data/clip_brain/ (never in
the repo: the repo is public). Every stage is resumable and idempotent:
running it again fills gaps and never duplicates rows.

    python -m clip_brain status
    python -m clip_brain all              # collect -> sources -> captions -> match -> mine -> report
    python -m clip_brain label --limit 150 [--yes]   # the only stage that costs money

Run inside the backend container (it has the network):
    docker compose exec backend python -m clip_brain all
"""
