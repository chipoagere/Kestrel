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
   `python3 patrol.py`

## Settings

Edit the values at the top of `patrol.py`:

| Setting | Default | What it does |
|---|---|---|
| `ALTITUDE` | 10 m | Patrol height |
| `SIDE` | 20 m | Size of the patrol square |
| `BATTERY_LIMIT` | 30% | When to return home |
| `SCAN_SPEED` | 30°/s | How fast it turns while scanning |

## Roadmap

- [ ] Custom perimeter routes shaped like a real site boundary
- [ ] Simulated camera in Gazebo
- [ ] AI detection of people and vehicles
- [ ] Alerts to a security dashboard
- [ ] Testing on real hardware (PX4/ArduPilot dev kit)
- [ ] Drone-in-a-box: automatic docking and recharging

---
Built by Chipo Agere · Quorin Technologies
