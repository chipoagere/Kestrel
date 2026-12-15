"""
Kestrel - detect.py
Watch the drone's live camera with AI and raise an alert when a person appears.
"""
import cv2
from ultralytics import YOLO

PIPELINE = (
    "udpsrc port=5600 caps=application/x-rtp,media=video,"
    "clock-rate=90000,encoding-name=H264 "
    "! rtph264depay ! avdec_h264 ! videoconvert "
    "! video/x-raw,format=BGR ! appsink drop=true sync=false"
)

CONFIDENCE = 0.5  # only trust detections the AI is at least 50% sure of
PERSON = 0        # in YOLO's list of things it knows, number 0 is "person"

# Smallest, fastest YOLO model - it downloads itself the first time
model = YOLO("yolo11n.pt")

cap = cv2.VideoCapture(PIPELINE, cv2.CAP_GSTREAMER)
if not cap.isOpened():
    print("Couldn't open the camera stream - is streaming switched on?")
    raise SystemExit

print("Kestrel AI watching - press q in the video window to quit")
last_count = 0  # remember the last count so we only alert on changes

while True:
    ok, frame = cap.read()
    if not ok:
        continue
    # Only look for people; verbose=False stops YOLO flooding the terminal
    results = model(frame, classes=[PERSON], conf=CONFIDENCE, verbose=False)
    count = len(results[0].boxes)
    picture = results[0].plot()  # draws the boxes and labels for us
    if count > 0:
        cv2.putText(picture, f"INTRUDER x{count}", (20, 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 255), 3)
    if count != last_count:  # alert once when something changes, not every frame
        print(f"ALERT: {count} person(s) in view" if count else "Area clear")
        last_count = count
    cv2.imshow("Kestrel AI", picture)
    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

cap.release()
cv2.destroyAllWindows()
