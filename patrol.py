"""
Kestrel - patrol.py
First autonomous patrol: take off, fly a square, land.
"""
from pymavlink import mavutil

ALTITUDE = 10     # metres - high enough to clear fences and buildings
SIDE = 20         # metres - size of the square patrol
TOLERANCE = 1.0   # metres - "close enough" to count a corner as reached

# MAVProxy forwards the drone's messages to this port, so we listen here
drone = mavutil.mavlink_connection("tcp:127.0.0.1:5762")
drone.wait_heartbeat()  # don't send commands until we know the drone is talking
drone.mav.request_data_stream_send(drone.target_system, drone.target_component, mavutil.mavlink.MAV_DATA_STREAM_ALL, 4, 1)
print("Connected to drone", drone.target_system)

# GUIDED mode lets a computer, not a pilot, give the drone its targets
drone.set_mode(drone.mode_mapping()["GUIDED"])

# Arm and take off straight away - it disarms itself if left sitting armed
drone.arducopter_arm()
drone.motors_armed_wait()
print("Armed")
drone.mav.command_long_send(
    drone.target_system, drone.target_component,
    mavutil.mavlink.MAV_CMD_NAV_TAKEOFF, 0,
    0, 0, 0, 0, 0, 0, ALTITUDE)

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
        0b110111111000,  # mask: use position only, ignore speed/acceleration
        north, east, -ALTITUDE,
        0, 0, 0, 0, 0, 0, 0, 0)
    # Keep checking where we are until we reach the corner
    while True:
        pos = drone.recv_match(type="LOCAL_POSITION_NED", blocking=True)
        distance = ((pos.x - north) ** 2 + (pos.y - east) ** 2) ** 0.5
        if distance < TOLERANCE:
            print(f"Reached corner ({north}, {east})")
            return

# The patrol: four corners of a square, ending back home
for corner in [(SIDE, 0), (SIDE, SIDE), (0, SIDE), (0, 0)]:
    fly_to(*corner)

# LAND mode brings it down and disarms by itself
drone.set_mode(drone.mode_mapping()["LAND"])
print("Patrol complete - landing")
