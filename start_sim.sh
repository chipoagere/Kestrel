#!/usr/bin/env bash
# Kestrel - start the whole simulation with one command.
# Gazebo, ArduPilot, test people and Kestrel each get their own tmux tab.
#
#   ./start_sim.sh          animated people (falls back to still ones)
#   ./start_sim.sh linger   one person who stays by the fence, and a runner
#   ./start_sim.sh still    the old still figures
#   ./start_sim.sh site "My site"   fly a GPS site, starting inside its fence
set -e
PEOPLE=${1:-animated}
case $PEOPLE in animated|linger|still|site) ;; *) echo "usage: $0 [animated|linger|still|site NAME]"; exit 2 ;; esac
cd ~/kestrel
START=""
FLY="--config sim/kestrel_sim.yaml"
if [ "$PEOPLE" = site ]; then
  # The test people stand around the take-off point, wherever that is. On an
  # odd-shaped site some may end up outside its fence.
  START="--custom-location=$(source ~/kestrel-ai/bin/activate && python sim/fly_site.py "$2" --where)"
  FLY="$FLY $(printf -- '--site %q' "$2")"
fi
if [ "$PEOPLE" != still ] && ! python3 sim/people.py download; then
  echo "Using the still figures instead."
  PEOPLE=still
fi
SESSION=kestrel
CAMERAS=/world/iris_runway/model/iris_with_gimbal/model/gimbal/link/pitch_link/sensor

# One-time fixes, safe to repeat: the person model's mesh name and its path
[ -e ~/models/person_standing ] || ln -s ~/models/person ~/models/person_standing
export GZ_SIM_RESOURCE_PATH=$HOME/models:$GZ_SIM_RESOURCE_PATH

# Draw with the NVIDIA card if there is one; otherwise Gazebo uses the
# processor, which is much slower. KESTREL_GPU=off ./start_sim.sh turns it off.
# sim/gpu_fix.c says why the card needs a small fix.
GPU=""
FIX=$HOME/.cache/kestrel/gpu_fix.so
if [ "${KESTREL_GPU:-on}" != off ] && [ -e /dev/dxg ] && nvidia-smi >/dev/null 2>&1; then
  mkdir -p "$(dirname "$FIX")"
  if gcc -shared -fPIC -O2 -o "$FIX" sim/gpu_fix.c -ldl; then
    GPU="env GALLIUM_DRIVER=d3d12 MESA_D3D12_DEFAULT_ADAPTER_NAME=NVIDIA LD_PRELOAD=$FIX"
    echo "Gazebo will draw with the NVIDIA card."
  fi
fi
if [ -z "$GPU" ]; then echo "Gazebo will draw with the processor (slower)."; fi

# Start fresh if an old session is still running
tmux kill-session -t $SESSION 2>/dev/null || true
sleep 1
sim/free_ports.sh 5760 5762 5763 5770

echo "Starting Gazebo..."
# The simulator and its window start separately. Started as one command, each
# can end up waiting for the other forever.
# Retried because tmux may still be shutting down the old session, and then
# says "server exited unexpectedly".
start_gazebo() {
  tmux new-session -d -s $SESSION -n gazebo "cd ~/kestrel && $GPU gz sim -s -v4 -r sim/worlds/kestrel_site.sdf; bash"
}
for TRY in 1 2 3 4 5; do
  if start_gazebo 2>/dev/null; then break; fi
  if [ "$TRY" = 5 ]; then start_gazebo || exit 1; fi      # last go: show the error and stop
  sleep 1
done
tmux new-window -d -t "$SESSION:" -n view "$GPU gz sim -g -v4; bash"

# Wait until the drone's cameras exist, then switch their streams on:
# the wide one for patrol, the zoomed one for investigating
until gz topic -l 2>/dev/null | grep -q zoom_camera/image/enable_streaming; do sleep 2; done
for CAM in camera zoom_camera; do
  gz topic -t $CAMERAS/$CAM/image/enable_streaming -m gz.msgs.Boolean -p "data: 1"
done
echo "Cameras on."

echo "Starting ArduPilot..."
tmux new-window -t "$SESSION:" -n sitl \
  "source ~/venv-ardupilot/bin/activate && cd ~/ardupilot && Tools/autotest/sim_vehicle.py -v ArduCopter -N -f gazebo-iris --model JSON $START --add-param-file=$HOME/gz_ws/src/ardupilot_gazebo/config/gazebo-iris-gimbal.parm --add-param-file=$HOME/kestrel/sim/fast_sim.parm --map --console --out=tcpin:0.0.0.0:5770; bash"

# --out=tcpin:0.0.0.0:5770 is for Kestrel Control (Ubuntu app or Windows .exe).
# SITL's own ports accept one client per run; MAVProxy's accepts reconnects.

# Wait until ArduPilot opens the port Kestrel connects to
TRIES=0
until ss -ltn | grep -q ':5762 '; do
  TRIES=$((TRIES + 1))
  if [ $TRIES -gt 90 ] || tmux capture-pane -p -t $SESSION:sitl | grep -q "MAVProxy exited"; then
    echo "ArduPilot did not start. Its last lines were:"
    tmux capture-pane -J -p -t $SESSION:sitl | grep -v '^$' | tail -8
    exit 1
  fi
  sleep 2
done
echo "ArduPilot is up. Giving it time to get a GPS lock..."
sleep 20

echo "Adding test people..."
if [ "$PEOPLE" != still ]; then
  WHO=all
  if [ "$PEOPLE" = linger ]; then WHO="linger run"; fi
  # Everyone, going round for as long as the simulator runs. Ones with missing files are skipped.
  tmux new-window -t "$SESSION:" -n people \
    "cd ~/kestrel && python3 sim/people.py play $WHO --forever; bash"
else
  python3 sim/people.py spawn
fi

# Is the simulator's clock moving, and how fast?
sleep 8
SPEED=$(timeout 30 python3 sim/speed.py || true)
echo "Simulator speed: ${SPEED:-not moving}"
if [ -z "$SPEED" ]; then
  echo "Gazebo has stopped. Run this again, or try: KESTREL_GPU=off $0 $*"
  exit 1
fi

echo "Starting Kestrel..."
tmux new-window -t "$SESSION:" -n kestrel \
  "cd ~/kestrel && source ~/kestrel-ai/bin/activate && python kestrel.py $FLY; bash"

# A spare tab for commands like: python3 sim/people.py play run
tmux new-window -t "$SESSION:" -n shell "cd ~/kestrel; bash"

tmux select-window -t $SESSION:kestrel
tmux attach -t $SESSION
