"""SonicFire Test Bench - acoustic fire suppression test & logging tool."""
import os

# Media Foundation hardware transforms make every camera open / format change take 6-18 s on the
# bench laptop (measured 29.11.2026) and do nothing for us. Must be set before OpenCV opens a camera.
os.environ.setdefault("OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS", "0")

APP_NAME = "SonicFire Test Bench"
APP_VERSION = "1.0.0"
