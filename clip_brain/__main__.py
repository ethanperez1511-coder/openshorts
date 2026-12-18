import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _env():
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(ROOT, ".env"))
    except ImportError:
        pass


def main(argv=None):
    _env()
    from clip_brain import captions, collect, label, match, mine, report, store, track
    p = argparse.ArgumentParser(prog="clip_brain")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("collect")
    sub.add_parser("sources")
    c = sub.add_parser("captions")
    c.add_argument("--limit", type=int)
    sub.add_parser("match")
    lb = sub.add_parser("label")
    lb.add_argument("--limit", type=int, default=150)
    lb.add_argument("--yes", action="store_true")
    sub.add_parser("mine")
    sub.add_parser("report")
    sub.add_parser("all")
    sub.add_parser("track")
    sub.add_parser("weekly")
    a = p.parse_args(argv)
    con = store.connect()
    cfg = store.load_config()
    say = lambda *x: print(*x, flush=True)

    def step(name, fn):
        say(f"▶ {name}")
        t = time.time()
        with store.Run(con, name):
            out = fn()
        say(f"  done in {time.time() - t:.0f}s")
        return out

    if a.cmd == "status":
        for k, v in report.counts(con).items():
            say(f"{k:>16}: {v}")
        for r in con.execute("SELECT stage, started, finished, ok, detail FROM runs ORDER BY id DESC LIMIT 6"):
            say(f"  {time.strftime('%m-%d %H:%M', time.localtime(r['started']))} {r['stage']:<10} "
                f"{'ok' if r['ok'] else ('running/failed' if not r['finished'] else 'failed')} {r['detail'] or ''}")
        return
    if a.cmd in ("collect", "all"):
        step("discover shorts", lambda: collect.discover(con, cfg, say))
        step("open shorts", lambda: collect.details(con, cfg, say))
    if a.cmd in ("sources", "all"):
        step("list sources", lambda: collect.sources(con, cfg, say))
    if a.cmd in ("captions", "all"):
        lim = getattr(a, "limit", None)
        step("short captions", lambda: captions.fill(con, "shorts", say, lim))
        step("source captions", lambda: captions.fill(con, "sources", say, lim))
    if a.cmd in ("match", "all"):
        step("match", lambda: match.run(con, say))
    if a.cmd == "label":
        step("label", lambda: label.run(con, a.limit, a.yes, say))
    if a.cmd == "track":
        import studio_store
        step("track posts", lambda: track.run_once(con, studio_store.read_items,
                                                   studio_store.write_items, say))
    if a.cmd in ("track", "weekly"):
        say(f"   wrote {track.weekly(con, store.path('WEEKLY.md'))}")
    if a.cmd in ("mine", "report", "all"):
        found, data = step("mine", lambda: mine.mine(con, cfg, say))
        step("report", lambda: report.write(con, cfg, found, data, say))


if __name__ == "__main__":
    main()
