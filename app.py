import os
import time
import base64
from datetime import datetime
from zoneinfo import ZoneInfo
from fastapi import FastAPI, BackgroundTasks, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
import httpx
import uvicorn
import psycopg

app = FastAPI()

CLOUD_PUSH_URL = "https://coastwatch.onrender.com/api/push"
CLOUD_IMAGE_URL = "https://coastwatch.onrender.com/api/upload-image"
DATABASE_URL = os.environ.get("DATABASE_URL")
last_cloud_push = 0.0
last_db_save = 0.0

latest_data = {
    "speed_kmh": 0.0,
    "status": "Waiting for ESP32...",
    "timestamp": "No data yet",
    "last_seen": 0.0,
}

latest_image = {
    "bytes": b"",
    "timestamp": "Waiting for ESP32-CAM...",
    "last_seen": 0.0,
}

class WindReading(BaseModel):
    speed_kmh: float

def get_manila_now() -> str:
    return datetime.now(ZoneInfo("Asia/Manila")).strftime("%b %d, %Y • %I:%M:%S %p")

def get_classification(kmh: float) -> str:
    if kmh < 6:
        return "Calm"
    if kmh < 20:
        return "Light Breeze"
    if kmh < 39:
        return "Moderate to Fresh Breeze"
    if kmh < 62:
        return "Strong Wind (Caution)"
    return "Gale / Hazardous Wind"

def init_db():
    if not DATABASE_URL:
        return
    try:
        with psycopg.connect(DATABASE_URL) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS coastwatch_v2 (
                        id INT PRIMARY KEY,
                        speed_kmh DOUBLE PRECISION,
                        status TEXT,
                        wind_timestamp TEXT,
                        img_b64 TEXT,
                        img_timestamp TEXT
                    )
                """)
                cur.execute("INSERT INTO coastwatch_v2 (id) VALUES (1) ON CONFLICT (id) DO NOTHING")
                cur.execute("SELECT speed_kmh, status, wind_timestamp, img_b64, img_timestamp FROM coastwatch_v2 WHERE id = 1")
                row = cur.fetchone()
                if row and row[2]:
                    latest_data["speed_kmh"] = row[0] or 0.0
                    latest_data["status"] = row[1] or "Waiting for ESP32..."
                    latest_data["timestamp"] = row[2]
                    latest_data["last_seen"] = 1.0
                if row and row[3]:
                    latest_image["bytes"] = base64.b64decode(row[3])
                    latest_image["timestamp"] = row[4] or "No photo yet"
                    latest_image["last_seen"] = 1.0
    except Exception as e:
        print(f"[DB Init Warning]: {e}")

def save_wind_to_db(speed_kmh: float, status: str, ts: str):
    if not DATABASE_URL:
        return
    try:
        with psycopg.connect(DATABASE_URL) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE coastwatch_v2 SET speed_kmh = %s, status = %s, wind_timestamp = %s WHERE id = 1",
                    (speed_kmh, status, ts),
                )
    except Exception as e:
        print(f"[DB Wind Save Error]: {e}")

def save_image_to_db(img_bytes: bytes, ts: str):
    if not DATABASE_URL:
        return
    try:
        img_b64 = base64.b64encode(img_bytes).decode("ascii")
        with psycopg.connect(DATABASE_URL) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE coastwatch_v2 SET img_b64 = %s, img_timestamp = %s WHERE id = 1",
                    (img_b64, ts),
                )
    except Exception as e:
        print(f"[DB Image Save Error]: {e}")

init_db()

def save_reading(speed_kmh: float, background_tasks: BackgroundTasks = None):
    global last_db_save
    latest_data["speed_kmh"] = round(speed_kmh, 2)
    latest_data["status"] = get_classification(speed_kmh)
    latest_data["timestamp"] = get_manila_now()
    latest_data["last_seen"] = time.time()

    if DATABASE_URL and background_tasks and (time.time() - last_db_save >= 5.0):
        last_db_save = time.time()
        background_tasks.add_task(save_wind_to_db, latest_data["speed_kmh"], latest_data["status"], latest_data["timestamp"])

async def forward_to_render(speed_kmh: float):
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            res = await client.get(CLOUD_PUSH_URL, params={"speed_kmh": speed_kmh})
            print(f"[Cloud Wind Relay -> Render] HTTP {res.status_code}")
    except Exception as e:
        print(f"[Cloud Wind Relay Offline]: {e}")

async def forward_image_to_render(img_bytes: bytes):
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            res = await client.post(
                CLOUD_IMAGE_URL,
                content=img_bytes,
                headers={"Content-Type": "image/jpeg"},
            )
            print(f"[Cloud Photo Relay -> Render] HTTP {res.status_code}")
    except Exception as e:
        print(f"[Cloud Photo Relay Offline]: {e}")

@app.post("/api/wind")
def update_wind(reading: WindReading, background_tasks: BackgroundTasks):
    global last_cloud_push
    save_reading(reading.speed_kmh, background_tasks)

    if not os.environ.get("RENDER"):
        now = time.time()
        if now - last_cloud_push >= 2.0:
            last_cloud_push = now
            background_tasks.add_task(forward_to_render, latest_data["speed_kmh"])

    return {"ok": True}

@app.get("/api/push")
def push_wind(speed_kmh: float, background_tasks: BackgroundTasks):
    save_reading(speed_kmh, background_tasks)
    return {"ok": True}

@app.get("/api/wind")
def read_wind():
    is_offline = False
    status_text = latest_data["status"]
    if latest_data["last_seen"] > 0 and (time.time() - latest_data["last_seen"]) > 15:
        is_offline = True
        status_text = f"Station Offline (Last seen: {latest_data['timestamp']})"

    return {
        "speed_kmh": latest_data["speed_kmh"],
        "status": status_text,
        "timestamp": latest_data["timestamp"],
        "offline": is_offline,
    }

@app.post("/api/upload-image")
async def upload_image(request: Request, background_tasks: BackgroundTasks):
    img_bytes = await request.body()
    print(f"[Camera Upload] Received {len(img_bytes)} bytes")
    if img_bytes:
        latest_image["bytes"] = img_bytes
        latest_image["timestamp"] = get_manila_now()
        latest_image["last_seen"] = time.time()
        if DATABASE_URL:
            background_tasks.add_task(save_image_to_db, img_bytes, latest_image["timestamp"])
        if not os.environ.get("RENDER"):
            background_tasks.add_task(forward_image_to_render, img_bytes)
    return {"ok": True, "size": len(img_bytes)}

@app.get("/api/latest-image")
def get_latest_image():
    if not latest_image["bytes"]:
        return Response(status_code=204)
    return Response(content=latest_image["bytes"], media_type="image/jpeg")

@app.get("/api/image-meta")
def get_image_meta():
    cam_offline = latest_image["last_seen"] > 0 and (time.time() - latest_image["last_seen"]) > 45
    return {
        "has_image": len(latest_image["bytes"]) > 0,
        "timestamp": latest_image["timestamp"],
        "offline": cam_offline,
    }

@app.get("/", response_class=HTMLResponse)
def dashboard():
    return """
    <!DOCTYPE html>
    <html>
    <head>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>CoastWatch Live</title>
        <style>
            body { font-family: sans-serif; background: #0f172a; color: white; display: flex; flex-direction: column; align-items: center; gap: 20px; padding: 24px 12px; margin: 0; }
            .live-clock { color: #94a3b8; font-size: 0.95rem; font-weight: bold; letter-spacing: 0.3px; }
            .card { background: #1e293b; padding: 28px; border-radius: 16px; text-align: center; width: 90%; max-width: 400px; box-shadow: 0 10px 25px rgba(0,0,0,0.3); }
            h2 { color: #38bdf8; margin-top: 0; }
            .speed { font-size: 4rem; font-weight: bold; margin: 16px 0; }
            .unit { font-size: 1.2rem; color: #94a3b8; }
            .badge { background: #0284c7; padding: 8px 16px; border-radius: 20px; display: inline-block; font-weight: bold; transition: background 0.3s; }
            .badge.offline { background: #64748b; }
            .time { margin-top: 16px; color: #94a3b8; font-size: 0.9rem; }
            img { width: 100%; border-radius: 12px; border: 2px solid #334155; display: none; margin-top: 12px; }
        </style>
    </head>
    <body>
        <div class="live-clock" id="liveClock">Loading Philippine Time...</div>
        <div class="card">
            <h2>CoastWatch Wind</h2>
            <div class="speed"><span id="val">0.0</span> <span class="unit">km/h</span></div>
            <div class="badge" id="status">Waiting for ESP32...</div>
            <div class="time">Updated: <span id="time">--</span></div>
        </div>
        <div class="card">
            <h2>Coastal Live Feed</h2>
            <img id="camImg" alt="Coastal View" />
            <div class="time" id="camTime">Waiting for ESP32-CAM...</div>
        </div>
        <script>
            function updateClock() {
                const now = new Date();
                const opts = {
                    timeZone: 'Asia/Manila',
                    weekday: 'short',
                    year: 'numeric',
                    month: 'short',
                    day: 'numeric',
                    hour: '2-digit',
                    minute: '2-digit',
                    second: '2-digit'
                };
                document.getElementById('liveClock').innerText = now.toLocaleString('en-PH', opts) + ' PHT';
            }
            async function fetchWind() {
                const res = await fetch('/api/wind');
                const data = await res.json();
                document.getElementById('val').innerText = data.speed_kmh.toFixed(1);
                                const badge = document.getElementById('status');
                badge.innerText = data.status;
                if (data.offline) {
                    badge.classList.add('offline');
                } else {
                    badge.classList.remove('offline');
                }
                document.getElementById('time').innerText = data.timestamp;
            }
            async function fetchCam() {
                const metaRes = await fetch('/api/image-meta');
                const meta = await metaRes.json();
                const prefix = meta.offline ? "Camera Offline (Last photo: " : "Photo: ";
                const suffix = meta.offline ? ")" : "";
                document.getElementById('camTime').innerText = prefix + meta.timestamp + suffix;
                if (meta.has_image) {
                    const img = document.getElementById('camImg');
                    img.src = '/api/latest-image?t=' + Date.now();
                    img.style.display = 'block';
                }
            }
            setInterval(updateClock, 1000);
            setInterval(fetchWind, 2000);
            setInterval(fetchCam, 5000);
            updateClock();
            fetchWind();
            fetchCam();
        </script>
    </body>
    </html>
    """

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("app:app", host="0.0.0.0", port=port)
