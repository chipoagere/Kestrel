"""
Kestrel - camera.py
Read the drone's live camera feed into Python - the first step to AI detection.
"""
import cv2

# The drone's camera streams H.264 video over UDP port 5600.
# This GStreamer pipeline receives it, decodes it, and hands frames to OpenCV.
PIPELINE = (
    "udpsrc port=5600 caps=application/x-rtp,media=video,"
    "clock-rate=90000,encoding-name=H264 "
    "! rtph264depay ! avdec_h264 ! videoconvert "
    "! video/x-raw,format=BGR ! appsink drop=true sync=false"
)

cap = cv2.VideoCapture(PIPELINE, cv2.CAP_GSTREAMER)
if not cap.isOpened():
    print("Couldn't open the camera stream - is streaming switched on?")
    raise SystemExit

print("Camera connected - press q in the video window to quit")

while True:
    ok, frame = cap.read()  # grab the latest picture from the drone
    if not ok:
        continue  # no frame yet - keep waiting
    cv2.imshow("Kestrel camera", frame)
    # waitKey keeps the window responsive; q quits
    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

cap.release()
cv2.destroyAllWindows()
