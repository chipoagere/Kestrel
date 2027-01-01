#!/usr/bin/env python3
"""
Try the behaviour reader, and answer its alerts.

    python3 read_behaviour.py demo                 # made-up walks, no camera needed
    python3 read_behaviour.py demo --runs 50       # more goes at each, with different position mistakes
    python3 read_behaviour.py alerts               # alerts from real runs, and who reviewed them
    python3 read_behaviour.py review ID --by NAME --verdict real|false [--note TEXT]
    python3 read_behaviour.py replay behaviour/tracks/DATE.jsonl --at 23:00 --config sim/kestrel_sim.yaml
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "sim"))

from kestrel_core import config  # noqa: E402
from kestrel_core.behaviour import records  # noqa: E402


def demo(runs: int) -> int:
    import paths
    missed = false = should = quiet = 0
    for name, w in paths.WALKS.items():
        results = [paths.play(w, seed) for seed in range(runs)]
        got = [r[-1].split(":")[0] if r else None for r in results]
        right = sum(g == w.expect for g in got)
        if w.expect:
            should += runs
            missed += runs - right
        else:
            quiet += runs
            false += runs - right
        print(f"{'ok  ' if right == runs else 'FAIL'} {right}/{runs}  {w.about}")
        print(f"             {results[0][-1] if results[0] else '(nothing reported)'}")
    print(f"\nMissed or wrong level: {missed} of {should} walks that should be reported")
    print(f"False alarms:          {false} of {quiet} walks that should stay quiet")
    print("These are made-up walks. They test the rules, not the camera or the AI.")
    return 1 if missed or false else 0


def show_alerts(rec: records.Records) -> int:
    answers = {r.get("alert"): r for r in records.read(rec.reviews_path)}      # the last answer wins
    alerts = records.read(rec.alerts_path)
    for a in alerts:
        r = answers.get(a["id"])
        print(f"{a['id']}  {a['time']}  person #{a['person']}\n    {a['text']}\n    "
              + (f"reviewed by {r['by']}: {r['verdict']} {r['note']}".rstrip() if r else "NOT REVIEWED"))
    print(f"{len(alerts)} alert(s)")
    return 0


def replay(path: str, cfg, at: str) -> int:
    """Run recorded positions through the rules again, e.g. after changing a limit."""
    from kestrel_core.behaviour.reader import BehaviourReader
    from kestrel_core.behaviour.tracks import Observation
    hour, minute = (int(v) for v in at.split(":"))
    reader = BehaviourReader(cfg, minute_of_day=lambda: hour * 60 + minute)
    lines = records.read(path)
    alerts = []
    for x in lines:
        ground = None if x["north"] is None else (x["north"], x["east"])
        alerts += reader.observe(x["t"], [Observation(x["t"], x["person"], ground, x["error_m"], x["detector"])])
    print(f"{len(lines)} points, {len({x['person'] for x in lines})} tracker numbers, {len(alerts)} alert(s)")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--folder", default=os.path.join(HERE, records.DIRNAME), help="where the records are")
    sub = p.add_subparsers(dest="what", required=True)
    sub.add_parser("demo").add_argument("--runs", type=int, default=10)
    sub.add_parser("alerts")
    r = sub.add_parser("review")
    r.add_argument("id")
    r.add_argument("--by", required=True, help="the reviewer's name")
    r.add_argument("--verdict", required=True, choices=records.VERDICTS)
    r.add_argument("--note", default="")
    r = sub.add_parser("replay")
    r.add_argument("file")
    r.add_argument("--config", default="config.yaml")
    r.add_argument("--at", required=True, help="time of day to pretend it is, HH:MM")
    a = p.parse_args()
    if a.what == "demo":
        return demo(max(1, a.runs))
    if a.what == "replay":
        return replay(a.file, config.load(a.config), a.at)
    rec = records.Records(a.folder, keep_days=30)
    if a.what == "alerts":
        return show_alerts(rec)
    try:
        rec.review(a.id, a.by, a.verdict, a.note)
    except ValueError as e:
        print(e)
        return 1
    print("saved")
    return 0


if __name__ == "__main__":
    sys.exit(main())
