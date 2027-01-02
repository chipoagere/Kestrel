# Kestrel 

Autonomous patrol drones for protecting mines and critical infrastructure.

Kestrel is an early-stage autonomy project by Quorin Technologies. The goal is drones that patrol a site by themselves, scan for intrusions, and return home safely, with no pilot needed.

## What it can do so far

- **Autonomous takeoff and landing** to a set patrol altitude
- **Repeating patrol laps** around a defined route
- **Slow 360° scan at each waypoint**, paced for a future camera
- **Low-battery return-to-home**: flies back and lands by itself at 30%

## How it works

Kestrel runs on [ArduPilot](https://ardupilot.org), the open-source autopilot, and is controlled from Python using [pymavlink](https://github.com/ArduPilot/pymavlink) over MAVLink. It is currently developed and tested in ArduPilot's software-in-the-loop (SITL) simulator.

## Running it

1. Start the simulator (from the `ardupilot` folder):
   `Tools/autotest/sim_vehicle.py -v ArduCopter --console --map -w`
2. Wait for GPS lock, then in a second terminal:
   `source ~/kestrel-ai/bin/activate && python3 kestrel.py`

`kestrel.py` first asks for the mission settings (press Enter to accept a
default) and saves them to `config.yaml`. Next time it shows the saved
settings and asks whether to **use**, **edit** or **start new**.
Use `--config other.yaml` to keep settings for several sites.

After the settings it asks `Take off and start the patrol?`. Then it patrols,
scans, investigates suspicious people from a safe standoff, records evidence
to `intrusions.log` and `snapshots/`, and returns home on low battery.
Ctrl+C or `q` = return home. `--use-saved` skips the questions.

Simulator test with animated people: `./start_sim.sh`, see [docs/SIM_TEST.md](docs/SIM_TEST.md).

**Kestrel Control** is a watch-only desktop app with a live map, telemetry and
alert review: `./kestrel-control` (or `--demo`). See
[docs/KESTREL_CONTROL.md](docs/KESTREL_CONTROL.md).
Kestrel only observes, records and alerts; a human decides what happens next.

## Settings

| Setting | Default | Allowed | What it does |
|---|---|---|---|
| `patrol_altitude_m` | 10 m | 5–120 | Patrol height |
| `perimeter` | 4 points | ≥3, no crossings | Route as (north, east) metres from take-off |
| `geofence_margin_m` | 10 m | 2–100 | How far outside the perimeter the drone may go |
| `battery_return_pct` | 30% | 15–80 | When to return home |
| `scan_speed_dps` | 30°/s | 5–90 | How fast it turns while scanning |
| `standoff_m` | 15 m | **≥10** | Closest it may get to a person |
| `min_investigate_alt_m` | 8 m | **≥5** | Lowest it may fly while investigating |
| `observe_seconds` | 20 s | 5–300 | How long to record a suspicious person |
| `lost_timeout_s` | 10 s | 2–120 | Give up if the person is out of view this long |
| `working_hours` | 06:00-18:00 | HH:MM-HH:MM | Overnight windows like 22:00-06:00 work |
| `zones` | none | | Named polygons: `work_area`, `restricted`, `fence_buffer` |
| `assessment` | see file | | Suspicion weights and thresholds (used from Phase 4) |

Every value is checked whenever the file is loaded, including after hand
edits; unknown keys are rejected so a typo can't silently disable a limit.

## Tests

`source ~/kestrel-ai/bin/activate && python -m pytest`

No simulator needed.

## Roadmap

- [x] Setup wizard and validated config file
- [x] Custom perimeter routes shaped like a real site boundary
- [x] Simulated camera in Gazebo
- [x] AI detection of people (vehicles to come)
- [x] Fence from exact GPS pins: typed, clicked on a map, or uploaded
- [ ] Ground-following height, for pits and rock dumps (now: metres above take-off)
- [ ] Zones and gates as GPS pins
- [ ] Splitting a big site into sectors automatically
- [ ] Alerts to a security dashboard
- [ ] Testing on real hardware (PX4/ArduPilot dev kit)
- [ ] Drone-in-a-box: automatic docking and recharging

---
Built by Chipo Agere · Quorin Technologies
