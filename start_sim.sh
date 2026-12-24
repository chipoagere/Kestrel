#!/usr/bin/env bash
# Kestrel - start the whole simulation with one command.
# Gazebo, ArduPilot, test people and Kestrel each get their own tmux tab.
set -e
SESSION=kestrel
STREAM=/world/iris_runway/model/iris_with_gimbal/model/gimbal/link/pitch_link/sensor/camera/image/enable_streaming

# One-time fixes, safe to repeat: the person model's mesh name and its path
[ -e ~/models/person_standing ] || ln -s ~/models/person ~/models/person_standing
export GZ_SIM_RESOURCE_PATH=$HOME/models:$GZ_SIM_RESOURCE_PATH

# Start fresh if an old session is still running
tmux kill-session -t $SESSION 2>/dev/null || true

echo "Starting Gazebo..."
tmux new-session -d -s $SESSION -n gazebo "gz sim -v4 -r iris_runway.sdf; bash"

# Wait until the drone's camera exists, then switch its stream on
until gz topic -l 2>/dev/null | grep -q enable_streaming; do sleep 2; done
gz topic -t $STREAM -m gz.msgs.Boolean -p "data: 1"
echo "Camera on."

echo "Starting ArduPilot..."
tmux new-window -t "$SESSION:" -n sitl \
  "source ~/venv-ardupilot/bin/activate && cd ~/ardupilot && Tools/autotest/sim_vehicle.py -v ArduCopter -N -f gazebo-iris --model JSON --add-param-file=$HOME/gz_ws/src/ardupilot_gazebo/config/gazebo-iris-gimbal.parm --map --console --out=tcpin:0.0.0.0:5770; bash"

# --out=tcpin:0.0.0.0:5770 is for Kestrel Control (Ubuntu app or Windows .exe).
# SITL's own ports accept one client per run; MAVProxy's accepts reconnects.

# Wait until ArduPilot opens the port Kestrel connects to
until ss -ltn | grep -q ':5762 '; do sleep 2; done
echo "ArduPilot is up. Giving it time to get a GPS lock..."
sleep 20

echo "Spawning test people..."
cd ~/kestrel && python3 sim/people.py spawn

echo "Starting Kestrel..."
tmux new-window -t "$SESSION:" -n kestrel \
  "cd ~/kestrel && source ~/kestrel-ai/bin/activate && python kestrel.py --config sim/kestrel_sim.yaml; bash"

# A spare tab for commands like: python3 sim/people.py walk
tmux new-window -t "$SESSION:" -n shell "cd ~/kestrel; bash"

tmux select-window -t $SESSION:kestrel
tmux attach -t $SESSION
