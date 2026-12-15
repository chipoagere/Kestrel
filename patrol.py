"""
Kestrel - patrol.py
Autonomous patrol: fly laps of the perimeter, slowly scan at each corner,
stop and watch when an intruder is spotted, and fly home on low battery.
"""
import os
import sys
import time
from pymavlink import mavutil

ALTITUDE = 10        # metres - high enough to clear fences and buildings
TOLERANCE = 1.0      # metres - "close enough" to count a corner as reached
BATTERY_LIMIT = 30   # percent - leave enough charge to get home safely
SCAN_SPEED = 30      # degrees per second - slow, so the camera sees clearly
WATCH_AFTER = 10     # seconds to keep watching after the intruder leaves view
FLAG = "intruder.flag"   # detect.py creates this when it confirms a person

# PUT YOUR OWN FENCE POINTS HERE (north, east), ending at (0, 0)
PERIMETER = [(30, 0), (40, 25), (15, 45), (0, 0)]

drone = mavutil.mavlink_connection("tcp:127.0.0.1:5762")
drone.wait_heartbeat()
drone.mav.request_data_stream_send(
    drone.target_system, drone.target_component,
    mavutil.mavlink.MAV_DATA_STREAM_ALL, 4, 1)
print("Connected to drone", drone.target_system)

battery = 100


def go_home():
    """RTL = Return To Launch: flies back to take-off point and lands."""
    drone.set_mode(drone.mode_mapping()["RTL"])
    print(f"Battery at {battery}% - returning home")
    sys.exit()


def check_battery(msg):
    """Read the battery from a status message; go home if it's too low."""
    global battery
    if msg.battery_remaining != -1:
        battery = msg.battery_remaining
        if battery <= BATTERY_LIMIT:
            go_home()


def send_target(north, east):
    """Tell the drone to fly to (or hold at) a point, in metres from home."""
    drone.mav.set_position_target_local_ned_send(
        0, drone.target_system, drone.target_component,
        mavutil.mavlink.MAV_FRAME_LOCAL_NED,
        0b110111111000,  # mask: use position only
        north, east, -ALTITUDE, 0, 0, 0, 0, 0, 0, 0, 0)


def scan():
    """Turn a full circle slowly, like a guard looking around."""
    for turn in range(4):
        drone.mav.command_long_send(
            drone.target_system, drone.target_component,
            mavutil.mavlink.MAV_CMD_CONDITION_YAW, 0,
            90, SCAN_SPEED, 1, 1, 0, 0, 0)
        time.sleep(90 / SCAN_SPEED)


def watch_intruder(north, east):
    """Hover where we are and keep watching until the area stays clear."""
    print("INTRUDER - stopping patrol to watch")
    send_target(north, east)   # hold this exact spot
    clear_since = None
    while True:
        msg = drone.recv_match(type="SYS_STATUS", blocking=True, timeout=1)
        if msg:
            check_battery(msg)   # still go home if the battery runs low
        if os.path.exists(FLAG):
            clear_since = None   # intruder still there - reset the timer
        elif clear_since is None:
            clear_since = time.time()
            print(f"Area clear - watching {WATCH_AFTER} more seconds")
        elif time.time() - clear_since >= WATCH_AFTER:
            print("Resuming patrol")
            return


# GUIDED mode lets a computer, not a pilot, give the drone its targets
drone.set_mode(drone.mode_mapping()["GUIDED"])

drone.arducopter_arm()
drone.motors_armed_wait()
print("Armed")
drone.mav.command_long_send(
    drone.target_system, drone.target_component,
    mavutil.mavlink.MAV_CMD_NAV_TAKEOFF, 0, 0, 0, 0, 0, 0, 0, ALTITUDE)

while True:
    msg = drone.recv_match(type="GLOBAL_POSITION_INT", blocking=True)
    alt = msg.relative_alt / 1000
    print(f"Climbing: {alt:.1f} m")
    if alt >= ALTITUDE * 0.95:
        break


def fly_to(north, east):
    """Fly to a corner, stopping to watch if an intruder is spotted."""
    send_target(north, east)
    while True:
        msg = drone.recv_match(type=["LOCAL_POSITION_NED", "SYS_STATUS"],
                               blocking=True)
        if msg.get_type() == "SYS_STATUS":
            check_battery(msg)
            continue
        if os.path.exists(FLAG):
            watch_intruder(msg.x, msg.y)   # stop and watch
            send_target(north, east)       # then head for the corner again
            continue
        distance = ((msg.x - north) ** 2 + (msg.y - east) ** 2) ** 0.5
        if distance < TOLERANCE:
            print(f"Reached corner ({north}, {east}) - battery {battery}% - scanning")
            scan()
            return


lap = 1
while True:
    print(f"--- Lap {lap} ---")
    for corner in PERIMETER:
        fly_to(*corner)
    lap += 1
