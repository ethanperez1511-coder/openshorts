"""Match every short back to the exact moments of the long video it used.

Word 4-grams of the short are looked up in an index of every source's
captions. The source with the most shared 4-grams is the match; then each
short word is placed on that source's timeline and consecutive placements
are joined into segments. A segment that jumps backwards in the source is a
reorder; a jump forward inside the clip is a cut. Below MIN_CONFIDENCE the
short is stored as unmatched, never forced onto a guess."""
import json
import time
from collections import defaultdict

from . import captions

N = 4
MIN_CONFIDENCE = 0.35
JUMP = 1.5      # seconds of source skipped that count as a cut


def grams(words):
    toks = [captions.norm(w["w"]) for w in words]
    out = []
    for i in range(len(toks) - N + 1):
        g = tuple(toks[i:i + N])
        if all(g):
            out.append((i, g))
    return out


class Index:
    def __init__(self):
        self.where = defaultdict(list)   # gram -> [(source, word index)]
        self.words = {}

    def add(self, source_id, words):
        self.words[source_id] = words
        for i, g in grams(words):
            self.where[g].append((source_id, i))

    def best_source(self, short_words):
        votes = defaultdict(set)
        sg = grams(short_words)
        for i, g in sg:
            for src, _ in self.where.get(g, ()):
                votes[src].add(i)
        if not votes or not sg:
            return None, 0.0
        src = max(votes, key=lambda s: len(votes[s]))
        return src, len(votes[src]) / len(sg)


def align(short_words, source_words):
    """Segments [(short_s, short_e, source_s, source_e)] in seconds."""
    pos = defaultdict(list)
    for i, g in grams(source_words):
        pos[g].append(i)
    placed = []   # (short word index, source word index)
    last = None
    for i, g in grams(short_words):
        cands = pos.get(g)
        if not cands:
            continue
        # the occurrence nearest where the previous gram landed (continuity)
        j = min(cands, key=lambda c: abs(c - (last + 1)) if last is not None else 0)
        placed.append((i, j))
        last = j
    if not placed:
        return []
    segs = []
    cur = [placed[0], placed[0]]
    for a, b in zip(placed, placed[1:]):
        si, sj = b
        pi, pj = a
        t_prev = source_words[pj]["s"]
        t_now = source_words[sj]["s"]
        continuous = 0 <= sj - pj <= (si - pi) + 2 and t_now - t_prev <= JUMP + (si - pi) * 0.6
        if continuous:
            cur[1] = b
        else:
            segs.append(tuple(cur))
            cur = [b, b]
    segs.append(tuple(cur))
    out = []
    for (si, sj), (ei, ej) in segs:
        e_short = min(ei + N - 1, len(short_words) - 1)
        e_src = min(ej + N - 1, len(source_words) - 1)
        out.append((short_words[si]["s"], short_words[e_short]["e"],
                    source_words[sj]["s"], source_words[e_src]["e"]))
    # drop specks: a single 4-gram somewhere else is chance, not an edit
    return [s for s in out if s[1] - s[0] >= 0.8] or out[:1]


def describe(segs):
    """What the editor did, from the segments."""
    kept = sum(s[3] - s[2] for s in segs)
    span = max(s[3] for s in segs) - min(s[2] for s in segs)
    order = [s[2] for s in segs]
    reordered = any(b < a - 0.5 for a, b in zip(order, order[1:]))
    cuts = len(segs) - 1
    short_len = sum(s[1] - s[0] for s in segs)
    speed = (kept / short_len) if short_len > 0 else 1.0
    return {"kept_seconds": round(kept, 2), "source_span": round(span, 2), "cuts": cuts,
            "reordered": int(reordered), "speed": round(speed, 3)}


def run(con, log=print):
    index = Index()
    srcs = con.execute("""SELECT s.id FROM sources s JOIN captions c ON c.video_id=s.id
                          WHERE c.n_words > 0""").fetchall()
    for r in srcs:
        index.add(r["id"], captions.words_of(con, r["id"]))
    log(f"   indexed {len(srcs)} source(s)")
    rows = con.execute("""SELECT s.id FROM shorts s JOIN captions c ON c.video_id=s.id
                          LEFT JOIN matches m ON m.short_id=s.id
                          WHERE c.n_words >= 12 AND m.short_id IS NULL""").fetchall()
    matched = 0
    for r in rows:
        sw = captions.words_of(con, r["id"])
        src, conf = index.best_source(sw)
        if not src or conf < MIN_CONFIDENCE:
            con.execute("INSERT OR REPLACE INTO matches (short_id, confidence, notes, matched_at) "
                        "VALUES (?,?,?,?)", (r["id"], round(conf, 3),
                                             "no source found above confidence", time.time()))
            continue
        segs = align(sw, index.words[src])
        if not segs:
            continue
        d = describe(segs)
        con.execute("""INSERT OR REPLACE INTO matches VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (r["id"], src, round(conf, 3), json.dumps(segs), d["kept_seconds"],
                     d["source_span"], d["cuts"], d["reordered"], d["speed"], None, time.time()))
        matched += 1
    con.commit()
    log(f"   {matched} of {len(rows)} short(s) matched to a source")
    return matched
