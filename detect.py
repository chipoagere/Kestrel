"""
Kestrel - detect.py
Watch the drone's live camera with AI. When a person is confirmed,
raise an alert with the time and the drone's GPS position, and log it.
"""
import time
import cv2
from pymavlink import mavutil
from ultralytics import YOLO

PIPELINE = (
    "udpsrc port=5600 caps=application/x-rtp,media=video,"
    "clock-rate=90000,encoding-name=H264 "
    "! rtph264depay ! avdec_h264 ! videoconvert "
    "! video/x-raw,format=BGR ! appsink drop=true sync=false max-buffers=1"
)

CONFIDENCE = 0.6        # only trust detections the AI is at least 60% sure of
CONFIRM_FRAMES = 5      # must see a person this many frames in a row
PERSON = 0              # in YOLO's list, number 0 is "person"
LOG_FILE = "intrusions.log"

# Second connection to the drone (spare port), just to read its position
drone = mavutil.mavlink_connection("tcp:127.0.0.1:5763")
drone.wait_heartbeat()
drone.mav.request_data_stream_send(
    drone.target_system, drone.target_component,
    mavutil.mavlink.MAV_DATA_STREAM_ALL, 4, 1)
print("Connected to drone")

model = YOLO("yolo11n.pt")

cap = cv2.VideoCapture(PIPELINE, cv2.CAP_GSTREAMER)
if not cap.isOpened():
    print("Couldn't open the camera stream - is streaming switched on?")
    raise SystemExit

print("Kestrel AI watching - press q in the video window to quit")
streak = 0
alerted = False
lat = lon = alt = None   # latest known drone position


def update_position():
    """Read any waiting position messages without blocking the video."""
    global lat, lon, alt
    while True:
        msg = drone.recv_match(type="GLOBAL_POSITION_INT", blocking=False)
        if msg is None:
            return
        lat = msg.lat / 1e7          # arrives as degrees x 10,000,000
        lon = msg.lon / 1e7
        alt = msg.relative_alt / 1000  # millimetres to metres


def log_intrusion(count):
    """Print and save an alert with the time and where the drone was."""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    if lat is None:
        where = "position unknown"
    else:
        where = f"lat {lat:.6f}, lon {lon:.6f}, alt {alt:.1f} m"
    line = f"{stamp} | ALERT: {count} person(s) | {where}"
    print(line)
    with open(LOG_FILE, "a") as f:   # "a" adds to the end, keeps old alerts
        f.write(line + "\n")


while True:
    update_position()
    ok, frame = cap.read()
    if not ok:
        continue
    results = model(frame, classes=[PERSON], conf=CONFIDENCE, verbose=False)
    count = len(results[0].boxes)

    streak = streak + 1 if count > 0 else 0
    confirmed = streak >= CONFIRM_FRAMES

    picture = results[0].plot() if confirmed else frame
    if confirmed:
        cv2.putText(picture, f"INTRUDER x{count}", (20, 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 255), 3)

    if confirmed and not alerted:
        log_intrusion(count)
        alerted = True
    elif streak == 0 and alerted:
        print("Area clear")
        alerted = False

    cv2.imshow("Kestrel AI", picture)
    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

cap.release()
cv2.destroyAllWindows()
