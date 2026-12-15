"""
Kestrel - patrol.py
Autonomous patrol: fly laps of a square, slowly scan at each corner,
and fly home by itself when the battery gets low.
"""
import sys
import time
from pymavlink import mavutil

ALTITUDE = 10        # metres - high enough to clear fences and buildings
SIDE = 20            # metres - size of the square patrol
TOLERANCE = 1.0      # metres - "close enough" to count a corner as reached
BATTERY_LIMIT = 30   # percent - leave enough charge to get home safely
SCAN_SPEED = 30      # degrees per second - slow, so a camera can see clearly
PERIMETER = [(30, 0), (40,25), (15,45), (45, 18), (0, 0)] #Fence

drone = mavutil.mavlink_connection("tcp:127.0.0.1:5762")
drone.wait_heartbeat()
# Ask the drone to stream position and status 4 times a second
drone.mav.request_data_stream_send(
    drone.target_system, drone.target_component,
    mavutil.mavlink.MAV_DATA_STREAM_ALL, 4, 1)
print("Connected to drone", drone.target_system)

battery = 100  # last battery reading we heard


def go_home():
    """RTL = Return To Launch: flies back to take-off point and lands."""
    drone.set_mode(drone.mode_mapping()["RTL"])
    print(f"Battery at {battery}% - returning home")
    sys.exit()


def check_battery(msg):
    """Read the battery from a status message; go home if it's too low."""
    global battery
    if msg.battery_remaining != -1:   # -1 means unknown
        battery = msg.battery_remaining
        if battery <= BATTERY_LIMIT:
            go_home()


def scan():
    """Turn a full circle slowly, like a guard looking around."""
    for turn in range(4):  # four quarter turns - one command can't do 360
        drone.mav.command_long_send(
            drone.target_system, drone.target_component,
            mavutil.mavlink.MAV_CMD_CONDITION_YAW, 0,
            90, SCAN_SPEED, 1, 1, 0, 0, 0)  # 90 deg, speed, clockwise, relative
        time.sleep(90 / SCAN_SPEED)  # wait for the quarter turn to finish


# GUIDED mode lets a computer, not a pilot, give the drone its targets
drone.set_mode(drone.mode_mapping()["GUIDED"])

# Arm and take off straight away - it disarms itself if left sitting armed
drone.arducopter_arm()
drone.motors_armed_wait()
print("Armed")
drone.mav.command_long_send(
    drone.target_system, drone.target_component,
    mavutil.mavlink.MAV_CMD_NAV_TAKEOFF, 0, 0, 0, 0, 0, 0, 0, ALTITUDE)

# Wait until we're near patrol height before moving sideways
while True:
    msg = drone.recv_match(type="GLOBAL_POSITION_INT", blocking=True)
    alt = msg.relative_alt / 1000  # arrives in millimetres
    print(f"Climbing: {alt:.1f} m")
    if alt >= ALTITUDE * 0.95:
        break


def fly_to(north, east):
    """Send the drone to a point, in metres from where it took off."""
    # In this frame "down" is positive, so height has to be negative
    drone.mav.set_position_target_local_ned_send(
        0, drone.target_system, drone.target_component,
        mavutil.mavlink.MAV_FRAME_LOCAL_NED,
        0b110111111000,  # mask: use position only
        north, east, -ALTITUDE, 0, 0, 0, 0, 0, 0, 0, 0)
    while True:
        msg = drone.recv_match(type=["LOCAL_POSITION_NED", "SYS_STATUS"],
                               blocking=True)
        if msg.get_type() == "SYS_STATUS":
            check_battery(msg)  # safety first
            continue
        distance = ((msg.x - north) ** 2 + (msg.y - east) ** 2) ** 0.5
        if distance < TOLERANCE:
            print(f"Reached corner ({north}, {east}) - battery {battery}% - scanning")
            scan()
            return


# Keep patrolling laps until the battery says it's time to go home
lap = 1
while True:
    print(f"--- Lap {lap} ---")
    for corner in PERIMETER:
        fly_to(*corner)
    lap += 1
