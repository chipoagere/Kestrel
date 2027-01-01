# The behaviour reader

Looks at what a person is doing over time and tells a guard in one sentence.
It runs beside the old scoring while it's being tested, writes only to
`behaviour/`, and can't move the drone. A human decides what happens next.

**Built so far:** staying near the fence. Next: running, digging, climbing,
person down.

## Try it

```bash
python3 read_behaviour.py demo          # made-up walks, no camera or simulator
python3 read_behaviour.py alerts        # alerts from real runs
python3 read_behaviour.py review ID --by "Your name" --verdict real --note "..."
```

With `./start_sim.sh` it runs by itself, and its lines start with `BEHAVIOUR`.

## The rule

Someone is *staying near the fence* when they are within `distance_m` of it and
stay on one `stretch_m` length of it. A guard walking along it doesn't count.
Only time actually watched is counted. A new tracker number starts from zero.

| Points | |
|---|---|
| Watched there 1, 3 or 7 minutes | 1, 2 or 3 |
| Outside working hours | +1 |
| Inside a restricted zone | +1 |

2 points = WATCH, 3 = CHECK, 4 or more = ALERT. In working hours, a marked work
area or a gate is normal and reports nothing.

Confidence starts at high and drops a step for each of: position only roughly
known, not in view the whole time, unclear picture. Someone too small, cut off
or too far away to place is "can't tell", never an alert.

Every limit is under `behaviour:` in the settings file, with the defaults
explained in `default_behaviour()` in `kestrel_core/config.py`. Without a
fence set there, the reader is off.

## Known limits

- A patrolling drone sees a person for seconds at a time, so it will rarely
  watch anyone for a full minute until it can hover and watch.
- It can't know who is a guard. One standing at the fence for 3 minutes is reported.
- Tested on made-up walks only, not yet on Gazebo or recorded video.

## What is kept

`behaviour/tracks/` (where tracked people were) is deleted after `keep_days`,
1 to 365, which can't be switched off. `alerts.jsonl` and `reviews.jsonl` are kept.
