# 🛡️ CrowdShield

**AI-Powered Real-Time Crowd Monitoring and Safety System**

CrowdShield is an AI-based crowd monitoring system that uses **YOLOv8, OpenCV, and Flask** to detect people in real time, monitor crowd density, identify high-density areas, generate alerts, and recommend safer routes to available gates.

## 🚀 Features

- 👥 Real-time person detection using YOLOv8
- 📹 Live webcam/video monitoring
- 🔥 Crowd density heatmap
- 🚨 Automatic crowd-capacity alerts
- 🗺️ Intelligent route recommendation using A* algorithm
- 🚪 Smart gate recommendation
- 📸 Image upload and person detection
- 🎥 Video upload and processing
- 📊 Crowd data collection and history
- 🚑 Emergency controls for:
  - Police
  - Ambulance
  - Fire Engine
- 📡 Optional MQTT alert support
- 🌐 Flask web dashboard
- 💾 JSON-based dataset persistence

## 🛠️ Technologies Used

- Python
- Flask
- Flask-CORS
- YOLOv8 / Ultralytics
- OpenCV
- NumPy
- MQTT
- HTML / CSS / JavaScript
- Leaflet Map
- A* Pathfinding Algorithm

## 📁 Project Structure

```text
CrowdShield/
│
├── crowdshield_app.py
├── requirements.txt
├── README.md
├── yolov8n.pt
├── dataset.json
├── live_records.json
│
├── templates/
│   └── index.html
│
├── uploads/
├── recordings/
└── uploads/
    ├── videos/
    └── annotated_videos/
```

## ⚙️ Installation

### 1. Clone the repository

```bash
git clone https://github.com/girivardhan86/CrowdShield.git
cd CrowdShield
```

### 2. Create a virtual environment

```bash
python -m venv venv
```

Activate it on Windows:

```bash
venv\Scripts\activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

## ▶️ Run the Application

```bash
python crowdshield_app.py
```

The Flask application will run on:

```text
http://localhost:5000
```

Open the URL in your browser.

## 🤖 Crowd Detection

CrowdShield uses YOLOv8 to detect people from the camera/video feed. Detected people are assigned to grid cells to calculate crowd density.

The system uses a configurable grid and cell capacity to determine whether a location has reached the alert threshold.

## 🔥 Crowd Alerts

When the crowd density of a grid cell reaches the configured threshold, CrowdShield generates an alert.

Default configuration:

```text
Grid Size       : 6 × 6
Cell Capacity   : 8 people
Alert Threshold : 85%
```

## 🗺️ Smart Route Recommendation

CrowdShield uses the **A* pathfinding algorithm** to recommend a route from a crowded area to a safer gate.

Route costs increase when crowd density increases, helping the system avoid highly crowded cells.

## 🚨 Emergency Management

The dashboard provides emergency actions for:

```text
Police
Ambulance
Fire Engine
```

Emergency events are recorded by the Flask backend.

## 📊 Data Storage

The application stores detection information in JSON files.

Example:

```json
{
    "timestamp": "2026-10-06 15:42:39",
    "people": 1,
    "fps": 3.7,
    "alerts": []
}
```

## 📡 MQTT Support

MQTT can optionally be enabled for publishing crowd alerts and route recommendations.

Configure the broker using environment variables:

```text
MQTT_BROKER
MQTT_PORT
MQTT_TOPIC_ALERTS
```

## 🎯 Project Objective

The main objective of CrowdShield is to provide an intelligent crowd-management system that can help:

- Monitor crowd levels
- Detect potentially dangerous crowding
- Alert authorities
- Guide people toward safer routes
- Support emergency response
- Maintain crowd-monitoring records

## 🔮 Future Improvements

- Real-time GPS integration
- Multiple camera support
- Cloud database integration
- Mobile application
- Advanced crowd prediction
- Face-free people tracking
- Automatic emergency notifications
- Deployment using Docker and cloud services

## 👨‍💻 Author

**Girivardhan Reddy**

B.Tech – Computer Science & Engineering (AI & ML)

---

⭐ If you find this project useful, consider giving the repository a star!
