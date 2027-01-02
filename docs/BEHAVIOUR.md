# The behaviour reader

Looks at what a person is doing over time and tells a guard in one sentence.
It runs beside the old scoring while it's being tested. It writes only to
`behaviour/`. A human decides what happens next.

**Built so far:** staying near the fence, running, and crossing
the fence. Next: digging,
climbing, person down. Those need a pose model.

## Try it

```bash
python3 read_behaviour.py demo          # made-up walks, no camera or simulator
python3 read_behaviour.py alerts        # alerts from real runs
python3 read_behaviour.py review ID --by "Your name" --verdict real --note "..."
```

Alerts also show in Kestrel Control, with a photo and review buttons
(`./kestrel-control --demo` shows pretend ones).

With `./start_sim.sh linger` (one person by the fence, and a runner) it runs by itself, and its lines start with `BEHAVIOUR`.

## Staying near the fence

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

## Running

Someone is *running* when every 2 seconds of their movement is at least
`speed_mps` (3 m/s), for at least `lasts_s` (3 s). That's 2 points, +1 if they
are heading mostly towards a fence, with the same +1s as above. At a
`shift_changes` time it's normal, except in a restricted zone.

## Crossing the fence

Someone *crossed the fence* when they were clearly on one side and, within
`within_s` (60 s), clearly on the other. "Clearly" means further from the line
than `clear_m` (2 m; at least 4 m for a fence made of GPS pins, which can be a few
metres out) plus how vague their position is. So walking beside it, or wobbling
over the line, doesn't count. That's 3 points, with the same +1s as above.

When flying a [GPS site](KESTREL_CONTROL.md#the-site-page-the-fence-as-gps-pins),
its pins are the fence for these rules; nothing needs setting.

## Hover and watch

A patrolling drone sees people for seconds, too short to judge minutes. So when
someone has been by the fence for 5 seconds, somewhere that isn't normal, the
drone stops where it is and turns the camera to them, for up to `watch_max_s`
(240 s). It never follows. It only moves to back away from someone closer than
the standoff. Low battery, the geofence and a human taking over still come first.

If the tracker changes someone's number, the camera stays on that spot, but the
timing starts again: we don't claim it's the same person.

## Known limits

- The drone watches one person at a time.
- The watch ends before the 7-minute step, so on patrol staying near the fence
  normally tops out at CHECK outside working hours.
- It can't know who is a guard. One standing at the fence for 3 minutes is reported.
- Tested on made-up walks only, not yet on Gazebo or recorded video.

## What is kept

`behaviour/tracks/` (where tracked people were) is deleted after `keep_days`,
1 to 365, which can't be switched off. `alerts.jsonl` and `reviews.jsonl` are kept.
