# crowdshield_app.py
import os
import time
import threading
from collections import defaultdict, deque
import json
from datetime import datetime
from heapq import heappush, heappop
import traceback
from database import save_live_record
import cv2
from flask import Flask, Response, jsonify, render_template, request, send_from_directory
from flask_cors import CORS
import uuid
from pathlib import Path
from threading import Thread
from werkzeug.utils import secure_filename
from database import save_live_record
import base64
import traceback
import cv2
import numpy as np
import threading
import time
import json
import os

from collections import defaultdict
from datetime import datetime
from ultralytics import YOLO
from database import save_live_record
from flask import request, jsonify
# Optional MQTT (set MQTT_BROKER env to enable)
try:
    import paho.mqtt.client as mqtt
except Exception:
    mqtt = None

# ---- YOLOv8 (ultralytics) ----
from ultralytics import YOLO

# Config
VIDEO_SOURCE = os.getenv("VIDEO_SOURCE", "0")  # '0' for webcam, or path to video file
GRID_SIZE = int(os.getenv("GRID_SIZE", 6))     # heatmap resolution (GxG)
CELL_CAPACITY = int(os.getenv("CELL_CAPACITY", 8))  # people/cell considered 100%
ALERT_THRESHOLD = float(os.getenv("ALERT_THRESHOLD", 0.85))  # 85% default
MODEL_PATH = os.getenv("MODEL_PATH", "yolov8n.pt")  # auto-downloads if missing

# --- Live dataset persistence (separate from /upload_image dataset) ---
LIVE_DATASET_FILE = os.getenv("LIVE_DATASET_FILE", "live_records.json")
SAVE_INTERVAL_SECONDS = int(os.getenv("SAVE_INTERVAL_SECONDS", 30))

LIVE_LOCK = threading.Lock()
if os.path.exists(LIVE_DATASET_FILE):
    try:
        with open(LIVE_DATASET_FILE, "r") as f:
            LIVE_DATASET = json.load(f)
            if not isinstance(LIVE_DATASET, list):
                LIVE_DATASET = []
    except Exception as e:
        print(f"[LIVE_DATASET] Could not load existing file: {e}")
        LIVE_DATASET = []
else:
    LIVE_DATASET = []

# MQTT
MQTT_BROKER = os.getenv("MQTT_BROKER")   # e.g. 'localhost'
MQTT_PORT = int(os.getenv("MQTT_PORT", 1883))
MQTT_TOPIC_ALERTS = os.getenv("MQTT_TOPIC_ALERTS", "crowdshield/alerts")

# Smart Gate & Routing config
BASE_LAT = float(os.getenv("BASE_LAT", 19.9975))
BASE_LON = float(os.getenv("BASE_LON", 73.7898))
CELL_DEG = float(os.getenv("CELL_DEG", 0.001))  # approximate degrees per cell
GATES = [
    # Provide r,c and/or lat/lon. If lat/lon missing, we compute from r/c.
    {"name": "Gate A", "r": 0, "c": 0, "lat": None, "lon": None},
    {"name": "Gate B", "r": 0, "c": GRID_SIZE-1, "lat": None, "lon": None},
    {"name": "Gate C", "r": GRID_SIZE-1, "c": GRID_SIZE//2, "lat": None, "lon": None},
]
# ------------------- Manual Video Processing (Upload & Detect) -------------------
import uuid
from pathlib import Path
from threading import Thread

VIDEO_UPLOAD_DIR = "uploads/videos"
ANNOTATED_VIDEO_DIR = "uploads/annotated_videos"
os.makedirs(VIDEO_UPLOAD_DIR, exist_ok=True)
os.makedirs(ANNOTATED_VIDEO_DIR, exist_ok=True)

# In-memory job tracker: id -> {status, message, summary}
PROCESS_JOBS = {}

def process_video_file(job_id, filepath, sample_every_n_frames=30, add_to_dataset=True, add_to_live=False):
    """
    Process a video file: sample frames every N frames, run YOLO, annotate, save frames,
    and append per-sampled-frame records to DATASET. Updates PROCESS_JOBS with progress.
    """
    PROCESS_JOBS[job_id]["status"] = "running"
    try:
        cap = cv2.VideoCapture(filepath)
        if not cap.isOpened():
            PROCESS_JOBS[job_id]["status"] = "error"
            PROCESS_JOBS[job_id]["message"] = "Cannot open video"
            return

        # load model lazily (safe to call inside thread)
        model = YOLO(MODEL_PATH)

        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = cap.get(cv2.CAP_PROP_FPS) or 25
        sampled = 0
        saved_frames = 0
        results_summary = []

        out_dir = os.path.join(ANNOTATED_VIDEO_DIR, Path(filepath).stem)
        os.makedirs(out_dir, exist_ok=True)

        frame_idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            # sample every N frames
            if frame_idx % sample_every_n_frames == 0:
                timestamp_s = frame_idx / max(fps, 1.0)
                # run YOLO on this frame
                try:
                    rlist = model.predict(frame, imgsz=640, conf=0.35, classes=[0], verbose=False)
                except Exception as e:
                    # non-fatal: skip frame
                    print(f"[PROCESS_VIDEO:{job_id}] YOLO error at frame {frame_idx}: {e}")
                    frame_idx += 1
                    continue

                person_count = 0
                for r in rlist:
                    for b in getattr(r, "boxes", []) or []:
                        try:
                            if int(b.cls[0]) == 0:
                                x1, y1, x2, y2 = map(int, b.xyxy[0].tolist())
                                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                                person_count += 1
                        except Exception:
                            continue

                # annotate count
                cv2.putText(frame, f"People: {person_count} @ {timestamp_s:.1f}s", (10, 30),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)

                # save annotated frame as image
                save_name = f"frame_{frame_idx:08d}.jpg"
                save_path = os.path.join(out_dir, save_name)
                try:
                    cv2.imwrite(save_path, frame)
                    saved_frames += 1
                except Exception as e:
                    print(f"[PROCESS_VIDEO:{job_id}] write error: {e}")

                # Build record
                record = {
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "video": os.path.basename(filepath),
                    "video_time_s": round(timestamp_s, 2),
                    "frame_index": frame_idx,
                    "people": int(person_count),
                    "annotated_image": save_path
                }

                # Append to DATASET (synchronized)
                if add_to_dataset:
                    try:
                        DATASET.append(record)
                        with open(DATASET_FILE, "w") as f:
                            json.dump(DATASET, f, indent=2)
                    except Exception as e:
                        print(f"[PROCESS_VIDEO:{job_id}] DATASET write error: {e}")

                # Optionally append into LIVE_DATASET (for immediate UI)
                if add_to_live:
                    with LIVE_LOCK:
                        LIVE_DATASET.append({"timestamp": record["timestamp"], "people": record["people"], "fps": 0.0, "alerts": []})
                        try:
                            with open(LIVE_DATASET_FILE, "w") as f:
                                json.dump(LIVE_DATASET, f, indent=2)
                        except Exception as e:
                            print(f"[PROCESS_VIDEO:{job_id}] LIVE_DATASET write error: {e}")

                results_summary.append(record)
                sampled += 1

                # update job progress occasionally
                PROCESS_JOBS[job_id]["progress"] = {
                    "frame_index": frame_idx,
                    "sampled": sampled,
                    "saved_frames": saved_frames,
                    "total_frames": total_frames
                }

            frame_idx += 1

        cap.release()
        PROCESS_JOBS[job_id]["status"] = "done"
        PROCESS_JOBS[job_id]["summary"] = {
            "video": os.path.basename(filepath),
            "sampled_frames": sampled,
            "saved_frames": saved_frames,
            "total_frames": total_frames,
            "results": results_summary[:20]  # keep preview of up to 20 results
        }
        PROCESS_JOBS[job_id]["message"] = "Processing complete"
        print(f"[PROCESS_VIDEO:{job_id}] done. sampled {sampled} frames, saved {saved_frames} images.")
    except Exception as e:
        PROCESS_JOBS[job_id]["status"] = "error"
        PROCESS_JOBS[job_id]["message"] = str(e)
        print(f"[PROCESS_VIDEO:{job_id}] unexpected error: {e}")



# Globals
app = Flask(__name__)
CORS(app)

state_lock = threading.Lock()
shared = {
    "frame": None,
    "heatmap": [],
    "alert_cells": [],
    "fps": 0.0,
    "counts_total": 0
}

stop_flag = False

# Recording globals
is_recording = False
out_writer = None
recording_filename = None
os.makedirs("recordings", exist_ok=True)

# Historical Crowd Data
HISTORY_LENGTH = 48
crowd_history = defaultdict(lambda: deque(maxlen=HISTORY_LENGTH))

# MQTT Setup
mqtt_client = None
if MQTT_BROKER and mqtt:
    mqtt_client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
    try:
        mqtt_client.connect(MQTT_BROKER, MQTT_PORT, keepalive=30)
        mqtt_client.loop_start()
        print(f"[MQTT] Connected to {MQTT_BROKER}:{MQTT_PORT}")
    except Exception as e:
        print(f"[MQTT] Failed to connect: {e}")
        mqtt_client = None

def mqtt_publish(topic, payload: dict):
    if mqtt_client:
        try:
            import json as _json
            mqtt_client.publish(topic, _json.dumps(payload), qos=0, retain=False)
        except Exception as e:
            print(f"[MQTT] publish error: {e}")

# ------------------- Routing Utilities -------------------
def cell_to_latlon(r, c):
    lat = BASE_LAT + CELL_DEG * r
    lon = BASE_LON + CELL_DEG * c
    return float(lat), float(lon)

def in_bounds(r, c):
    return 0 <= r < GRID_SIZE and 0 <= c < GRID_SIZE

def neighbors(r, c, diag=False):
    # 4-connected by default; set diag=True for 8-connected
    steps = [(-1,0),(1,0),(0,-1),(0,1)]
    if diag:
        steps += [(-1,-1),(-1,1),(1,-1),(1,1)]
    for dr, dc in steps:
        nr, nc = r+dr, c+dc
        if in_bounds(nr, nc):
            yield nr, nc

def heuristic(a, b):
    (r1,c1), (r2,c2) = a, b
    return abs(r1-r2) + abs(c1-c2)

def astar(costs, start, goal, diag=False):
    sr, sc = start; gr, gc = goal
    openh = []
    heappush(openh, (0 + heuristic(start, goal), 0.0, start, None))
    came = {}
    gscore = {start: 0.0}
    while openh:
        _, g, cur, parent = heappop(openh)
        if cur in came:
            continue
        came[cur] = parent
        if cur == goal:
            # reconstruct path
            path = []
            x = cur
            while x is not None:
                path.append(x)
                x = came.get(x)
            return path[::-1]
        r, c = cur
        for nr, nc in neighbors(r, c, diag=diag):
            ng = g + costs[nr][nc]
            if ng < gscore.get((nr,nc), float("inf")):
                gscore[(nr,nc)] = ng
                f = ng + heuristic((nr,nc), (gr,gc))
                heappush(openh, (f, ng, (nr,nc), cur))
    return []

def current_grid_costs():
    """Return costs matrix and ratios matrix derived from shared heatmap."""
    with state_lock:
        heatmap = list(shared["heatmap"])
    ratios = [[0.0 for _ in range(GRID_SIZE)] for __ in range(GRID_SIZE)]
    for cell in heatmap:
        r, c = cell["r"], cell["c"]
        ratio = float(cell.get("ratio", 0.0))
        if in_bounds(r, c):
            ratios[r][c] = ratio
    alpha = float(os.getenv("ROUTE_ALPHA", 4.0))
    blockade = float(os.getenv("ROUTE_BLOCKADE", 1.5))
    costs = [[1.0 + alpha * min(rat, blockade) for rat in row] for row in ratios]
    return costs, ratios

def gate_candidates():
    cand = []
    for g in GATES:
        r = g.get("r")
        c = g.get("c")
        if r is None or c is None:
            # try to derive from provided lat/lon
            lat = g.get("lat"); lon = g.get("lon")
            if lat is not None and lon is not None:
                r = max(0, min(GRID_SIZE-1, int(round((lat-BASE_LAT)/CELL_DEG))))
                c = max(0, min(GRID_SIZE-1, int(round((lon-BASE_LON)/CELL_DEG))))
            else:
                # fallback to center
                r, c = GRID_SIZE//2, GRID_SIZE//2
        lat = g.get("lat"); lon = g.get("lon")
        if lat is None or lon is None:
            lat, lon = cell_to_latlon(r, c)
        cand.append({"name": g["name"], "r": int(r), "c": int(c), "lat": float(lat), "lon": float(lon)})
    return cand

def hottest_cell():
    costs, ratios = current_grid_costs()
    max_ratio = -1.0
    src = (GRID_SIZE//2, GRID_SIZE//2)
    for r in range(GRID_SIZE):
        for c in range(GRID_SIZE):
            if ratios[r][c] > max_ratio:
                max_ratio = ratios[r][c]
                src = (r, c)
    return src, max_ratio
# ------------------- Detector Thread -------------------

stop_flag = True
detector_thread = None
camera_lock = threading.Lock()


def detector_loop():
    global stop_flag, LIVE_DATASET

    src = int(VIDEO_SOURCE) if str(VIDEO_SOURCE).isdigit() else VIDEO_SOURCE
    cap = cv2.VideoCapture(0)

    try:
        if not cap.isOpened():
            print(f"[ERROR] Unable to open VIDEO_SOURCE={VIDEO_SOURCE}")
            return

        model = YOLO(MODEL_PATH)

        prev_t = time.time()
        last_save_time = 0.0

        print("[DETECTOR] started")

        while not stop_flag:

            ok, frame = cap.read()

            if not ok:
                try:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                except Exception:
                    pass

                time.sleep(0.2)
                continue

            h, w = frame.shape[:2]
            cell_w = w / GRID_SIZE
            cell_h = h / GRID_SIZE

            # ---------------- YOLO Detection ----------------

            try:
                results = model.predict(
                    frame,
                    imgsz=640,
                    conf=0.35,
                    classes=[0],
                    verbose=False
                )

            except Exception as e:
                print(f"[YOLO] predict error: {e}")
                time.sleep(0.1)
                continue

            person_boxes = []
            total_people = 0

            for r in results:

                try:
                    boxes = r.boxes

                    if boxes is None:
                        continue

                    for b in boxes:

                        try:
                            cls_id = int(b.cls[0])
                        except Exception:
                            cls_id = 0

                        if cls_id == 0:

                            try:
                                x1, y1, x2, y2 = map(
                                    int, b.xyxy[0].tolist()
                                )

                            except Exception:
                                arr = getattr(b, "xyxy", None)

                                if arr is None:
                                    continue

                                x1, y1, x2, y2 = map(int, arr[0])

                            person_boxes.append(
                                (x1, y1, x2, y2)
                            )

                            total_people += 1

                except Exception:
                    continue

            # ---------------- Grid Counting ----------------

            grid_counts = defaultdict(int)

            for (x1, y1, x2, y2) in person_boxes:

                cx = (x1 + x2) / 2
                cy = (y1 + y2) / 2

                c = max(0, min(int(cx // cell_w), GRID_SIZE - 1))
                r = max(0, min(int(cy // cell_h), GRID_SIZE - 1))

                grid_counts[(r, c)] += 1

            # ---------------- Crowd History ----------------

            timestamp = time.time()

            for (r, c), count in grid_counts.items():

                crowd_history[(r, c)].append({
                    "ts": timestamp,
                    "count": count
                })

            # ---------------- Heatmap and Alerts ----------------

            heatmap = []
            alert_cells = []

            for r in range(GRID_SIZE):

                for c in range(GRID_SIZE):

                    count = grid_counts[(r, c)]

                    ratio = min(
                        count / CELL_CAPACITY,
                        1.0
                    )

                    heatmap.append({
                        "r": r,
                        "c": c,
                        "count": int(count),
                        "ratio": float(ratio)
                    })

                    if ratio >= ALERT_THRESHOLD:

                        alert_cells.append(
                            (r, c, ratio, count)
                        )

            # ---------------- FPS Calculation ----------------

            now_ts = time.time()

            fps_est = 1.0 / max(
                now_ts - prev_t,
                1e-6
            )

            # Stop before saving another record
            if stop_flag:
                break

            # ---------------- Save Live Records ----------------

            if (now_ts - last_save_time) >= SAVE_INTERVAL_SECONDS:

                live_record = {
                    "timestamp": datetime.now().strftime(
                        "%Y-%m-%d %H:%M:%S"
                    ),
                    "people": int(total_people),
                    "fps": round(fps_est, 1),
                    "alerts": [
                        {
                            "r": r,
                            "c": c,
                            "count": int(count),
                            "ratio": float(round(ratio, 2))
                        }
                        for (r, c, ratio, count) in alert_cells
                    ]
                }

                # Save to JSON file
                with LIVE_LOCK:

                    LIVE_DATASET.append(live_record)

                    # Keep latest 30 JSON records
                    if len(LIVE_DATASET) > 30:

                        LIVE_DATASET = LIVE_DATASET[-30:]

                    try:

                        with open(LIVE_DATASET_FILE, "w") as f:

                            json.dump(
                                LIVE_DATASET,
                                f,
                                indent=2
                            )

                    except Exception as e:

                        print(f"[LIVE_DATASET] Error: {e}")

                # Save to PostgreSQL / Supabase
                try:

                    print("[DATABASE] Inserting record...")

                    save_live_record(
                        live_record["people"],
                        live_record["fps"],
                        live_record["alerts"]
                    )

                    print("[DATABASE] Insert successful")

                except Exception as e:

                    print(f"[DATABASE] Error: {e}")

                last_save_time = now_ts

                print(
                    f"[LIVE] {live_record['timestamp']} | "
                    f"people={live_record['people']} | "
                    f"alerts={len(live_record['alerts'])}"
                )

            # ---------------- Frame Annotation ----------------

            annotated = frame.copy()

            # Draw grid lines
            for i in range(1, GRID_SIZE):

                x = int(i * cell_w)
                y = int(i * cell_h)

                cv2.line(
                    annotated,
                    (x, 0),
                    (x, h),
                    (0, 255, 255),
                    1
                )

                cv2.line(
                    annotated,
                    (0, y),
                    (w, y),
                    (0, 255, 255),
                    1
                )

            # Draw person bounding boxes
            for (x1, y1, x2, y2) in person_boxes:

                cv2.rectangle(
                    annotated,
                    (x1, y1),
                    (x2, y2),
                    (0, 255, 0),
                    2
                )

            # Draw dangerous crowd zones
            for (r, c, ratio, count) in alert_cells:

                x1 = int(c * cell_w)
                y1 = int(r * cell_h)

                x2 = int((c + 1) * cell_w)
                y2 = int((r + 1) * cell_h)

                cv2.rectangle(
                    annotated,
                    (x1, y1),
                    (x2, y2),
                    (0, 0, 255),
                    2
                )

                cv2.putText(
                    annotated,
                    f"{count}/{CELL_CAPACITY}",
                    (x1 + 4, y1 + 18),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.5,
                    (0, 0, 255),
                    2,
                    cv2.LINE_AA
                )

            prev_t = now_ts

            # Display FPS and people count
            cv2.putText(
                annotated,
                f"FPS: {fps_est:.1f}  People: {total_people}",
                (10, 24),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (255, 255, 0),
                2,
                cv2.LINE_AA
            )

            # ---------------- Shared State ----------------

            with state_lock:

                shared["frame"] = annotated
                shared["heatmap"] = heatmap
                shared["alert_cells"] = alert_cells
                shared["fps"] = fps_est
                shared["counts_total"] = total_people

            # ---------------- MQTT Alerts ----------------

            if alert_cells:

                payload = {
                    "ts": int(time.time()),
                    "alert": "capacity_threshold_crossed",
                    "cells": [
                        {
                            "r": r,
                            "c": c,
                            "ratio": round(ratio, 2),
                            "count": count
                        }
                        for (r, c, ratio, count) in alert_cells
                    ]
                }

                mqtt_publish(MQTT_TOPIC_ALERTS, payload)

    except Exception as e:

        print(f"[DETECTOR] Error: {e}")

    finally:

        # Release camera even if an error occurs
        cap.release()

        stop_flag = True

        # Reset live dashboard
        with state_lock:

            shared["frame"] = None
            shared["heatmap"] = []
            shared["alert_cells"] = []
            shared["fps"] = 0.0
            shared["counts_total"] = 0

        print("[DETECTOR] stopped")


# ------------------- Start Camera API -------------------

@app.route("/api/start_camera", methods=["POST"])
def start_camera():

    return jsonify({
        "status": "browser_camera",
        "message": "Camera is controlled by the browser"
    })


# ------------------- Stop Camera API -------------------

@app.route("/api/stop_camera", methods=["POST"])
def stop_camera():

    global stop_flag, detector_thread

    with camera_lock:

        stop_flag = True

        if detector_thread is not None:

            detector_thread.join(timeout=15)

            if detector_thread.is_alive():

                return jsonify({
                    "status": "stopping"
                }), 202

        detector_thread = None

    print("[CAMERA] Stopped successfully")

    return jsonify({
        "status": "stopped"
    })

# ------------------- Flask Endpoints -------------------


@app.route("/")
def index():
    # Template: updated to pass CELL_CAPACITY and improved Leaflet map options & JS logic
    return render_template("index.html", g=GRID_SIZE, lat=BASE_LAT, lon=BASE_LON, cell_deg=CELL_DEG, cell_capacity=CELL_CAPACITY)

def mjpeg_generator():
    """
    Streams MJPEG frames. Also handles recording:
    - If is_recording True and out_writer is None, create out_writer when first frame arrives.
    - While is_recording and out_writer available, write frames to file.
    """
    global is_recording, out_writer, recording_filename
    while not stop_flag:
        with state_lock:
            f = shared["frame"]
        if f is None:
            time.sleep(0.05)
            continue
        # encode for streaming
        ret, jpeg = cv2.imencode(".jpg", f, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if not ret:
            time.sleep(0.01)
            continue
        frame = jpeg.tobytes()

        # Initialize writer lazily (so we can get frame size)
        if is_recording and out_writer is None:
            # create file name
            recording_filename = f"recordings/record_{datetime.now().strftime('%Y%m%d_%H%M%S')}.avi"
            fourcc = cv2.VideoWriter_fourcc(*"XVID")
            try:
                h, w = f.shape[:2]
                out_writer = cv2.VideoWriter(recording_filename, fourcc, 20.0, (w, h))
                if not out_writer.isOpened():
                    print("[RECORD] Failed to open VideoWriter")
                    out_writer = None
                else:
                    print(f"[RECORD] Started -> {recording_filename}")
            except Exception as e:
                print(f"[RECORD] writer init error: {e}")
                out_writer = None

        # write frame if recording
        if is_recording and out_writer is not None:
            try:
                out_writer.write(f)
            except Exception as e:
                print(f"[RECORD] write error: {e}")

        yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n")

@app.route("/video")
def video():
    return Response(mjpeg_generator(), mimetype="multipart/x-mixed-replace; boundary=frame")

@app.route("/api/heatmap")
def api_heatmap():
    with state_lock:
        payload = {
            "grid": GRID_SIZE,
            "cell_capacity": CELL_CAPACITY,
            "heatmap": shared["heatmap"],
            "total_people": shared["counts_total"],
            "fps": round(shared["fps"],1)
        }
    return jsonify(payload)

@app.route("/api/alerts")
def api_alerts():
    with state_lock:
        cells = shared["alert_cells"]

    alerts = []
    for (r, c, ratio, count) in cells:
        alerts.append({
            "zone": [r, c],
            "count": count,
            "capacity": CELL_CAPACITY,
            "time": time.strftime("%H:%M:%S", time.localtime())
        })

    return jsonify({
        "alerts": alerts,
        "threshold": ALERT_THRESHOLD,
        "ts": int(time.time())
    })

# Emergency Handling
EMERGENCIES = []
@app.route("/api/emergency", methods=["POST"])
def api_emergency():
    data = request.get_json(force=True)
    etype = data.get("type", "unknown").lower()
    ts = time.strftime("%H:%M:%S", time.localtime())
    EMERGENCIES.append({"type": etype, "time": time.time()})
    if etype == "police":
        msg = f"🚓 Police called at {ts}"
    elif etype == "ambulance":
        msg = f"🚑 Ambulance requested at {ts}"
    elif etype == "fireengine":
        msg = f"🚒 Fire Engine dispatched at {ts}"
    else:
        msg = f"⚠️ Emergency triggered ({etype}) at {ts}"
    return jsonify({"status":"ok","message":msg})

@app.route("/api/emergencies")
def api_emergencies():
    logs = []
    for e in EMERGENCIES:
        ts = time.strftime("%H:%M:%S", time.localtime(e["time"]))
        if e["type"]=="police":
            logs.append(f"🚓 Police called at {ts}")
        elif e["type"]=="ambulance":
            logs.append(f"🚑 Ambulance requested at {ts}")
        elif e["type"]=="fireengine":
            logs.append(f"🚒 Fire Engine dispatched at {ts}")
        else:
            logs.append(f"⚠️ {e['type']} at {ts}")
    return jsonify({"emergencies":logs})

# Historical compare
@app.route("/api/compare")
def api_compare():
    today_start = time.time() - 86400
    yesterday_start = today_start - 86400
    comparison = {}
    for (r, c), records in crowd_history.items():
        yesterday_counts = [rec["count"] for rec in records if yesterday_start <= rec["ts"] < today_start]
        today_counts = [rec["count"] for rec in records if rec["ts"] >= today_start]
        comparison[f"{r},{c}"] = {
            "yesterday_avg": sum(yesterday_counts)/len(yesterday_counts) if yesterday_counts else 0,
            "today_avg": sum(today_counts)/len(today_counts) if today_counts else 0
        }
    return jsonify(comparison)

# Dataset persistence
DATASET_FILE = "dataset.json"
if os.path.exists(DATASET_FILE):
    with open(DATASET_FILE, "r") as f:
        DATASET = json.load(f)
else:
    DATASET = []

from werkzeug.utils import secure_filename
import numpy as np

@app.route("/upload_image", methods=["POST"])
def upload_image():
    if "image" not in request.files:
        return jsonify({"error": "No image uploaded"}), 400

    file = request.files["image"]
    filename = secure_filename(file.filename)

    file_bytes = np.frombuffer(file.read(), np.uint8)
    img = cv2.imdecode(file_bytes, cv2.IMREAD_COLOR)
    if img is None:
        return jsonify({"error": "Invalid image"}), 400

    model = YOLO(MODEL_PATH)
    results = model.predict(img, imgsz=640, conf=0.35, verbose=False)

    person_count = 0
    for r in results:
        for b in r.boxes:
            try:
                if int(b.cls[0]) == 0:
                    x1, y1, x2, y2 = map(int, b.xyxy[0].tolist())
                    cv2.rectangle(img, (x1, y1), (x2, y2), (0, 255, 0), 2)
                    person_count += 1
            except Exception:
                continue

    cv2.putText(img, f"People: {person_count}", (10, 30),
                cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 255), 2)

    os.makedirs("uploads", exist_ok=True)
    save_path = os.path.join("uploads", f"annotated_{filename}")
    cv2.imwrite(save_path, img)

    record = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "filename": filename,
        "people": person_count,
        "annotated_image": save_path
    }
    DATASET.append(record)
    with open(DATASET_FILE, "w") as f:
        json.dump(DATASET, f, indent=2)

    return jsonify({"status": "ok", "record": record})

@app.route("/api/dataset")
def api_dataset():
    return jsonify({"records": DATASET})

@app.route("/api/live_snapshot")
def api_live_snapshot():
    with state_lock:
        total = shared["counts_total"]
        fps = round(shared["fps"], 1)
        alerts = [
            {"r": r, "c": c, "ratio": float(round(ratio, 2)), "count": int(count)}
            for (r, c, ratio, count) in shared["alert_cells"]
        ]
    return jsonify({
        "ts": int(time.time()),
        "total_people": int(total),
        "fps": fps,
        "alerts": alerts
    })

@app.route("/api/live_records")
def api_live_records():
    with LIVE_LOCK:
        return jsonify({"records": LIVE_DATASET[-200:], "total": len(LIVE_DATASET)})
    
@app.route("/api/clear_live_records", methods=["POST"])
def clear_live_records():
    global LIVE_DATASET
    with LIVE_LOCK:
        LIVE_DATASET = []
        try:
            with open(LIVE_DATASET_FILE, "w") as f:
                json.dump(LIVE_DATASET, f, indent=2)
        except Exception as e:
            return jsonify({"status": "error", "message": f"Clear failed: {e}"}), 500
    return jsonify({"status": "ok", "message": "✅ Live records cleared"})

# Recording control endpoints
@app.route("/start_recording", methods=["POST"])
def start_recording():
    global is_recording, out_writer, recording_filename
    # Flip the flag; writer is created lazily in mjpeg_generator when frame exists
    if not is_recording:
        is_recording = True
        # create filename now for clarity (writer created later with correct size)
        recording_filename = f"recordings/record_{datetime.now().strftime('%Y%m%d_%H%M%S')}.avi"
        print(f"[RECORD] Requested start -> {recording_filename}")
        return jsonify({"status": "ok", "message": "recording requested", "file": recording_filename})
    else:
        return jsonify({"status": "ok", "message": "already recording", "file": recording_filename})

@app.route("/stop_recording", methods=["POST"])
def stop_recording():
    global is_recording, out_writer, recording_filename
    if is_recording:
        is_recording = False
        if out_writer:
            try:
                out_writer.release()
                print(f"[RECORD] Stopped -> {recording_filename}")
            except Exception as e:
                print(f"[RECORD] stop error: {e}")
            out_writer = None
        return jsonify({"status": "ok", "message": "recording stopped", "file": recording_filename})
    else:
        return jsonify({"status": "ok", "message": "not recording"})

# List recordings (simple UI)
@app.route("/recordings_list")
def recordings_list():
    files = sorted(os.listdir("recordings"), reverse=True)
    items = "".join([f'<li><a href="/recordings/{f}" target="_blank">{f}</a></li>' for f in files])
    html = f"""
    <html><head><title>Recordings</title></head><body>
    <h2>Recordings</h2>
    <ul>{items}</ul>
    <p><a href="/">Back to Dashboard</a></p>
    </body></html>
    """
    return html

@app.route("/recordings/<path:fname>")
def recordings_serve(fname):
    return send_from_directory("recordings", fname, as_attachment=False)

# Gate endpoints
@app.route("/api/gates")
def api_gates():
    gates = []
    for g in gate_candidates():
        gates.append(g)
    return jsonify({"gates": gates})

@app.route("/api/recommend_gate")
def api_recommend_gate():
    r = request.args.get("r", type=int)
    c = request.args.get("c", type=int)
    if r is None or c is None or not in_bounds(r, c):
        (r, c), _ = hottest_cell()

    costs, ratios = current_grid_costs()
    gates = gate_candidates()

    best = None
    for g in gates:
        goal = (g["r"], g["c"])
        path = astar(costs, (r, c), goal, diag=True)
        if not path:
            continue
        path_cost = sum(costs[pr][pc] for pr, pc in path)
        item = {"gate": g, "from": {"r": r, "c": c}, "path": path, "path_cost": float(round(path_cost, 3))}
        if (best is None) or (item["path_cost"] < best["path_cost"]):
            best = item

    if best is None:
        return jsonify({"ok": False, "message": "No route found"}), 503

    mqtt_publish(MQTT_TOPIC_ALERTS, {
        "ts": int(time.time()),
        "alert": "route_recommendation",
        "from": best["from"],
        "to": {"r": best["gate"]["r"], "c": best["gate"]["c"], "name": best["gate"]["name"]},
        "cost": best["path_cost"]
    })

    poly = []
    for (pr, pc) in best["path"]:
        lat, lon = cell_to_latlon(pr, pc)
        poly.append({"lat": lat, "lon": lon})

    return jsonify({
        "ok": True,
        "from": best["from"],
        "gate": best["gate"],
        "path_cost": best["path_cost"],
        "polyline": poly
    })

@app.route("/api/route")
def api_route():
    start_r = request.args.get("sr", type=int)
    start_c = request.args.get("sc", type=int)
    gate_name = request.args.get("gate", type=str, default=None)

    if start_r is None or start_c is None or not in_bounds(start_r, start_c):
        (start_r, start_c), _ = hottest_cell()

    gsel = None
    if gate_name:
        for g in gate_candidates():
            if g["name"].lower() == gate_name.lower():
                gsel = g
                break
    else:
        gsel = gate_candidates()[0]

    if not gsel:
        return jsonify({"ok": False, "message": "Gate not found"}), 404

    costs, _ = current_grid_costs()
    path = astar(costs, (start_r, start_c), (gsel["r"], gsel["c"]), diag=True)
    if not path:
        return jsonify({"ok": False, "message": "No path"}), 503

    poly = []
    for pr, pc in path:
        lat, lon = cell_to_latlon(pr, pc)
        poly.append({"lat": lat, "lon": lon})

    return jsonify({"ok": True, "from": {"r": start_r, "c": start_c}, "gate": gsel, "polyline": poly})

@app.route("/upload_video", methods=["POST"])
def upload_video():
    """
    Accepts a video file upload and starts background processing.
    Returns a job id; check /api/process_status?id=<job_id>
    Optional form fields:
      - sample_every_n_frames (int, default 30)
      - add_to_dataset (0/1)
      - add_to_live (0/1)
    """
    if "video" not in request.files:
        return jsonify({"status": "error", "message": "No video file uploaded"}), 400

    file = request.files["video"]
    filename = secure_filename(file.filename)
    if not filename:
        return jsonify({"status": "error", "message": "Invalid filename"}), 400

    # optional params
    try:
        sample_every_n_frames = int(request.form.get("sample_every_n_frames", 30))
    except:
        sample_every_n_frames = 30
    add_to_dataset = bool(int(request.form.get("add_to_dataset", 1)))
    add_to_live = bool(int(request.form.get("add_to_live", 0)))

    # save file
    save_path = os.path.join(VIDEO_UPLOAD_DIR, f"{uuid.uuid4().hex}_{filename}")
    try:
        file.save(save_path)
    except Exception as e:
        return jsonify({"status": "error", "message": f"Save failed: {e}"}), 500

    # create job
    job_id = uuid.uuid4().hex
    PROCESS_JOBS[job_id] = {"status": "queued", "message": "queued", "progress": {}, "summary": None}

    # start background thread
    t = Thread(target=process_video_file, args=(job_id, save_path, sample_every_n_frames, add_to_dataset, add_to_live), daemon=True)
    t.start()

    return jsonify({"status": "ok", "job_id": job_id, "message": "Processing started"})

@app.route("/api/process_status")
def api_process_status():
    job_id = request.args.get("id", type=str)
    if not job_id or job_id not in PROCESS_JOBS:
        return jsonify({"status": "error", "message": "job id missing or not found"}), 404
    return jsonify(PROCESS_JOBS[job_id])

@app.route("/api/video_summaries")
def api_video_summaries():
    # returns short summary list of recent processed jobs
    out = []
    for jid, info in list(PROCESS_JOBS.items())[::-1]:
        out.append({"job_id": jid, "status": info.get("status"), "message": info.get("message"), "summary": info.get("summary")})
    return jsonify({"jobs": out})
browser_model = None
browser_model_lock = threading.Lock()

# ---------------- Browser Camera Detection ----------------

browser_model = None
browser_lock = threading.Lock()
browser_last_save = 0.0


@app.route("/api/detect_frame", methods=["POST"])
def detect_frame():

    global browser_model, browser_last_save, LIVE_DATASET

    file = request.files.get("frame")

    if file is None:
        return jsonify({"error": "No frame received"}), 400

    raw = file.read(500001)

    if len(raw) > 500000:
        return jsonify({"error": "Frame too large"}), 413

    frame = cv2.imdecode(
        np.frombuffer(raw, np.uint8),
        cv2.IMREAD_COLOR
    )

    if frame is None:
        return jsonify({"error": "Invalid frame"}), 400

    if frame.shape[0] > 720 or frame.shape[1] > 1280:
        return jsonify({"error": "Invalid resolution"}), 400

    if not browser_lock.acquire(blocking=False):
        return jsonify({"error": "Detector busy"}), 429

    try:

        start_time = time.time()

        # Load model only once
        if browser_model is None:
            browser_model = YOLO(MODEL_PATH)

        results = browser_model.predict(
            frame,
            imgsz=320,
            conf=0.35,
            classes=[0],
            device="cpu",
            verbose=False
        )

        h, w = frame.shape[:2]

        cell_w = w / GRID_SIZE
        cell_h = h / GRID_SIZE

        grid_counts = defaultdict(int)

        total_people = 0

        # Detect people and draw bounding boxes
        for result in results:

            for box in result.boxes:

                x1, y1, x2, y2 = map(
                    int, box.xyxy[0].tolist()
                )

                total_people += 1

                cx = (x1 + x2) / 2
                cy = (y1 + y2) / 2

                c = max(
                    0, min(int(cx / cell_w), GRID_SIZE - 1)
                )

                r = max(
                    0, min(int(cy / cell_h), GRID_SIZE - 1)
                )

                grid_counts[(r, c)] += 1

                cv2.rectangle(
                    frame,
                    (x1, y1),
                    (x2, y2),
                    (0, 255, 0),
                    2
                )

        heatmap = []
        alert_cells = []

        # Generate heatmap
        for r in range(GRID_SIZE):

            for c in range(GRID_SIZE):

                count = grid_counts[(r, c)]

                ratio = min(
                    count / CELL_CAPACITY, 1.0
                )

                heatmap.append({
                    "r": r,
                    "c": c,
                    "count": count,
                    "ratio": ratio
                })

                if ratio >= ALERT_THRESHOLD:

                    alert_cells.append(
                        (r, c, ratio, count)
                    )

                    cv2.rectangle(
                        frame,
                        (int(c * cell_w), int(r * cell_h)),
                        (
                            int((c + 1) * cell_w),
                            int((r + 1) * cell_h)
                        ),
                        (0, 0, 255),
                        2
                    )

        # Draw grid lines
        for i in range(1, GRID_SIZE):

            cv2.line(
                frame,
                (int(i * cell_w), 0),
                (int(i * cell_w), h),
                (0, 255, 255),
                1
            )

            cv2.line(
                frame,
                (0, int(i * cell_h)),
                (w, int(i * cell_h)),
                (0, 255, 255),
                1
            )

        now = time.time()

        fps = round(
            1 / max(now - start_time, 0.001), 1
        )

        alerts = [
            {
                "r": r,
                "c": c,
                "count": count,
                "ratio": round(ratio, 2)
            }
            for r, c, ratio, count in alert_cells
        ]

        cv2.putText(
            frame,
            f"People: {total_people}",
            (10, 25),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (0, 255, 255),
            2
        )

        # Update existing dashboard
        with state_lock:

            shared["frame"] = frame
            shared["heatmap"] = heatmap
            shared["alert_cells"] = alert_cells
            shared["counts_total"] = total_people
            shared["fps"] = fps

        # Save records every 30 seconds
        if now - browser_last_save >= SAVE_INTERVAL_SECONDS:

            browser_last_save = now

            record = {
                "timestamp": datetime.now().strftime(
                    "%Y-%m-%d %H:%M:%S"
                ),
                "people": total_people,
                "fps": fps,
                "alerts": alerts
            }

            with LIVE_LOCK:

                LIVE_DATASET.append(record)
                LIVE_DATASET = LIVE_DATASET[-30:]

                try:
                    with open(LIVE_DATASET_FILE, "w") as f:
                        json.dump(LIVE_DATASET, f, indent=2)
                except Exception as e:
                    print("[JSON ERROR]", e)

            try:

                save_live_record(
                    total_people,
                    fps,
                    alerts
                )

            except Exception as e:

                print("[DATABASE ERROR]", e)

        # Convert annotated image for browser
        success, buffer = cv2.imencode(
            ".jpg",
            frame
        )

        if not success:
            return jsonify({"error": "Encoding failed"}), 500

        encoded = base64.b64encode(
            buffer.tobytes()
        ).decode("utf-8")

        return jsonify({
            "status": "ok",
            "people": total_people,
            "fps": fps,
            "alerts": alerts,
            "image": encoded
        })

    except Exception as e:

        print("[DETECTION ERROR]", str(e))
        traceback.print_exc()

        return jsonify({
            "error": "Detection failed"
        }), 500

    finally:
        browser_lock.release()
# ------------------- Entrypoint -------------------

if __name__ == "__main__":

    try:

        print("[MAIN] Starting Flask app")

        app.run(
            host="0.0.0.0",
            port=int(os.getenv("PORT", 5000)),
            debug=False,
            threaded=True
        )

    finally:

        stop_flag = True

        if detector_thread is not None:

            detector_thread.join(timeout=15)

        if out_writer:

            try:
                out_writer.release()

            except Exception:
                pass
