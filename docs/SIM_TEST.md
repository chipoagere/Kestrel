# Testing Kestrel in the simulator

The scenario: three people, each testing a different rule. The site is
about 45 m across, with a work area, a restricted fuel store and a strip along the
north edge of the patrol perimeter. The layout is in `sim/kestrel_sim.yaml`, and the people
positions are in `sim/people.py`.

```
 north
   ^          walker (57,20) walks south to (35,20), just outside the fence
   |               |
 38|               v    +----------+
 32|=================== |fuel store|      === north fence, also the patrol's north edge
   |    ##########      |          |      ### north fence strip: north 27..32, east 8..22
   |                    | intruder |  |   restricted zone
   |                    |  (28,36) |  |
   |  +--------+        +----------+  |
   |  |  pit   |                      |
   |  | worker |                      |   work area
   |  | (8,4)  |                      |
 -5 +--+--------+---------------------+
   -5   home (0,0)                    40  -> east
```

## Quick start

```bash
./start_sim.sh           # animated people
./start_sim.sh linger    # one person staying by the fence, and a runner
./start_sim.sh still     # the old still figures (fallback)
```

This uses `sim/worlds/kestrel_site.sdf`, our copy of `iris_runway` with a
second, zoomed camera on the drone. The animated person ("actor" by Mingfei,
CC BY 4.0) is downloaded from Gazebo Fuel to `~/models/actor` the first time.

### Animated people

Everyone in the table below starts by themselves and keeps going round. To add
someone again later, in the `shell` tab:

```bash
python3 sim/people.py list                  # scenarios, and any missing files
python3 sim/people.py play run              # start one
python3 sim/people.py play pass pace        # or several together
python3 sim/people.py play all --repeat 3
```

| Scenario | What happens |
|---|---|
| `worker` | walks round inside the pit |
| `pace` | paces beside the fuel store for 90 s |
| `run` | runs at 4 m/s to 3 m outside the north fence, then stands there |
| `linger` | stands 2.5 m outside the north fence for 4 minutes |
| `pass` | walks past, 5 m outside the north fence |
| `dig`, `crouch`, `climb`, `carry` | need your own Mixamo files, see below |

Everyone stands where the patrol in `sim/kestrel_sim.yaml` looks. From 10 m up,
with the camera tilted 45 deg, that's about 5 to 20 m in front of the drone. If
you change the waypoints, run `pytest tests/test_animated_people.py`: it names
anyone the drone would no longer see.

Gazebo can't remove an animated person, so each leaves by itself at the end
of its script. `people.py clear` only removes the still figures.

### Your own animations

Put `dig`, `crouch`, `climb` and `carry` in `sim/actors/` as `.dae`
(Mixamo: Format *Collada*, Skin *With Skin*). Missing ones are skipped and
named. `python3 sim/clips.py sim/actors/dig.dae` checks a file's scale and hip
height. If a `.dae` is broken, download the `.fbx` and run
`BLENDER=/path/to/blender-4.5/blender sim/convert_fbx.sh dig` (Blender 5 can't
write `.dae`). They're kept out of git because Mixamo files may not be shared.

### The truth records

Every `play` writes one JSON file per scenario to `sim/truth/`: who did what,
where (zones), from/to, and start and end times, plus their path. Times come
twice: `*_sim` is simulator time and always exact. `*_real` and `*_local` are
clock time, to compare with `intrusions.log`; they're `null` if `people.py`
was stopped before that moment.

If Gazebo runs slower than real time (`sim_speed` in the file), Kestrel, which
uses the real clock, sees people move that much slower: at 0.4, a 4 m/s
runner looks like 1.6 m/s and won't trigger the "running" rule.

### The two cameras

| | Wide (patrol) | Zoomed (also on while investigating) |
|---|---|---|
| Picture | 640x480, 57.3 deg | 1280x960, 30 deg |
| 1.7 m person, 15 m away, drone at 10 m | about 48 px | about 198 px |
| Same, from the 17 m watch point | about 46 px | about 186 px |

Tracking, positions and the standoff always use the wide view. The lens angles
in `sim/kestrel_sim.yaml` must match the world file (a test checks this).

## 0. One-time setup

1. Gazebo needs to find the person meshes. Your `~/models/person` model refers
   to its meshes as `model://person_standing`, so give the folder that name too:

   ```bash
   ln -s ~/models/person ~/models/person_standing
   export GZ_SIM_RESOURCE_PATH=$HOME/models:$GZ_SIM_RESOURCE_PATH
   ```

   Put the `export` in `~/.bashrc` so it's set in every terminal.

2. Optional but recommended: make ArduPilot fly home by itself if Kestrel
   dies. In the MAVProxy console run `param set FS_GCS_ENABLE 1`.
   Kestrel sends a heartbeat every second, and this tells ArduPilot to RTL
   if the heartbeats stop. While MAVProxy is also connected, its own heartbeat
   keeps this from triggering, so it matters most on the real drone.

## 1. Start everything (four terminals)

```bash
# T1: Gazebo, then switch the camera stream on
gz sim -v4 -r iris_runway.sdf
gz topic -t /world/iris_runway/model/iris_with_gimbal/model/gimbal/link/pitch_link/sensor/camera/image/enable_streaming -m gz.msgs.Boolean -p "data: 1"

# T2: ArduPilot SITL (from ~/ardupilot)
Tools/autotest/sim_vehicle.py -v ArduCopter -f gazebo-iris --model JSON \
  --add-param-file=$HOME/gz_ws/src/ardupilot_gazebo/config/gazebo-iris-gimbal.parm --map --console

# T3: people
cd ~/kestrel && python3 sim/people.py spawn

# T4: Kestrel
cd ~/kestrel && source ~/kestrel-ai/bin/activate
python kestrel.py --config sim/kestrel_sim.yaml
```

Kestrel shows the saved settings. Press Enter to use them, then type `y`
to take off.

When the drone has done one lap, start the walker in T3:

```bash
python3 sim/people.py walk            # 1.2 m/s walk
python3 sim/people.py walk --speed 4  # or: running
```

`python3 sim/people.py clear` removes everyone again.

## 2. What you should see

Scores use the default weights in the config file. "Day" means inside
working hours (06:00-18:00); "night" means 19:00-05:00.

| Person | Day score | Day result | Night score | Night result |
|---|---|---|---|---|
| **worker** in pit | −2 work area −1 hours = **−3** | LOW: logged once, **not investigated** | −2 +2 outside hours +2 night = **2** | LOW |
| worker after standing still 60 s | +2 loitering = **−1** | LOW | **4** | MEDIUM: alert + investigate |
| **intruder** in fuel store | +4 restricted −1 hours = **3** | **MEDIUM**: alert, investigate, observe | 4 +2 +2 = **8** | **HIGH** |
| intruder after 60 s | +2 loitering = **5** | MEDIUM | **10** | HIGH |
| **walker** approaching fence | +4 approaching −1 = **3** | **MEDIUM**: alert, investigate | 4 +2 +2 = **8** | **HIGH** |
| walker running (`--speed 4`) | +2 running = **5** | MEDIUM | **10** | HIGH |

For each investigated person, the console and `intrusions.log` should show
this sequence:

1. `ALERT MEDIUM | person #N | approx … m N, … m E of home (lat …, lon …) | +4 inside restricted zone 'fuel store'; … | snapshot snapshots/… | For human review …`
2. `STATE PATROL -> INVESTIGATE` then `investigating person #N: MEDIUM (score 3): …`
3. The drone stops where it is and turns to face them, with the gimbal
   tilted down at them. It doesn't fly closer or follow. If they're nearer than
   15 m it backs straight off to **17 m** (15 m standoff + 2 m buffer).
4. `STATE INVESTIGATE -> OBSERVE`: a second alert with a snapshot, and a
   video clip records to `snapshots/…_personN.mp4` for 20 s, or up to 4 simulator
   minutes for someone staying by the fence (`behaviour: watch_max_s`).
5. `STATE OBSERVE -> RESUME`, `evidence clip saved: …`, then it flies back to
   where it left the route and carries on (`RESUME -> PATROL`).
6. It won't investigate the same spot again for 5 minutes (`reinvestigate_after_s`).

## 3. Safety checks to try

| Do this | Expect |
|---|---|
| During an investigation, in MAVProxy: `param set BATT_CAPACITY 300` (the charge already used becomes a bigger share, so the % drops; use a smaller number if it's still above the limit) | `WARNING | returning home: battery at …%` and `STATE … -> RETURN_HOME`, even mid-observe |
| Move the intruder to 5 m from the drone's watch point (edit `PEOPLE` in `sim/people.py`, or use `gz service … set_pose`) | The drone backs away to keep 17 m. Any target closer than 15 m shows `REFUSED move …` |
| `python3 sim/people.py clear` while it's observing | After 10 s: `lost sight of person #N …; resuming patrol` |
| Stop the camera while patrolling: `gz topic -t /world/iris_runway/model/iris_with_gimbal/model/gimbal/link/pitch_link/sensor/camera/image/enable_streaming -m gz.msgs.Boolean -p "data: 0"` | `camera/AI not responding; patrolling without detection`. The drone keeps flying its route |
| In MAVProxy: `mode loiter` | `Kestrel stops sending commands (MANUAL)`. Switching back with `mode guided` resumes the patrol |
| Ctrl+C (or `q` in the video window) | `stop requested: returning home`. The drone RTLs and the program waits for landing |

## 4. Known limits (approximate by design)

- **Detection range.** The wide view shows a person 25 m away at about 30 px
  tall. The stock world (`iris_runway.sdf`) uses whatever lens is set in
  `gimbal_small_3d/model.sdf`, so set `camera: hfov_deg` to match if you fly it.
- **IDs can change.** When the drone swings round, the tracker may give the same
  person a new ID, and Kestrel then "loses" the one it was watching.
- **Ground positions** assume flat ground and a level, stabilised camera.
  Expect a few metres of error, more when the person is far away or the drone
  is turning. Zones should be comfortably bigger than that.
- **The standoff applies to people the drone is tracking.** Kestrel never picks
  a watch point or waypoint within 15 m of anyone it currently sees. It can't
  avoid someone it hasn't detected yet, and the patrol route itself may pass
  over workers.

## 5. Fly a GPS site

Make and confirm a site on Kestrel Control's SITE page first.

```bash
source ~/kestrel-ai/bin/activate
python sim/fly_site.py "My site"            # one lap, then home
python sim/fly_site.py "My site" --stop-at 3   # turn back after 3 corners
./start_sim.sh site "My site"               # the full simulator, with the camera
```

`fly_site.py` is quick and needs no Gazebo. It starts the drone inside the site,
runs Kestrel's real flying code, and records where the simulator says the drone
truly is. At the end it prints `STAYED INSIDE` or `WENT OUTSIDE` and the closest it
came to the fence, and draws a map of the flight. It can run beside a normal
simulation. Use a small site: a big one takes as long as its patrol, divided by
`--speedup`. Its battery is made to match the site's battery time.

## 6. If the simulator is slow

`start_sim.sh` prints the speed just before it starts Kestrel, and
`python3 sim/speed.py` prints it at any time. 100% is as fast as real life.
Four things keep it up:

- **The NVIDIA card draws the pictures**, if there is one (WSL only). Without
  it the processor does. `KESTREL_GPU=off ./start_sim.sh` turns it off. Under WSL
  the card's driver froze about one start in three; `sim/gpu_fix.c` stops that
  and says how.
- **People are given to Gazebo as one short round to loop.** It goes through every
  waypoint on every step, so use `play all --forever`, not a big `--repeat`.
- **Physics runs in 2 ms steps**, with ArduPilot's loop at 250 a second to match
  (`sim/fast_sim.parm`, for the simulator only).
- **No shadows.** Nothing in Kestrel uses them.
