import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from fastapi import FastAPI, BackgroundTasks, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
import httpx
import uvicorn

app = FastAPI()

CLOUD_PUSH_URL = "https://coastwatch.onrender.com/api/push"
CLOUD_IMAGE_URL = "https://coastwatch.onrender.com/api/upload-image"
last_cloud_push = 0.0

latest_data = {
    "speed_kmh": 0.0,
    "status": "Waiting for ESP32...",
    "timestamp": "No data yet",
}

latest_image = {
    "bytes": b"",
    "timestamp": "Waiting for ESP32-CAM...",
}

class WindReading(BaseModel):
    speed_kmh: float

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

def save_reading(speed_kmh: float):
    latest_data["speed_kmh"] = round(speed_kmh, 2)
    latest_data["status"] = get_classification(speed_kmh)
    latest_data["timestamp"] = datetime.now(ZoneInfo("Asia/Manila")).strftime("%I:%M:%S %p")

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
    save_reading(reading.speed_kmh)

    if not os.environ.get("RENDER"):
        now = time.time()
        if now - last_cloud_push >= 2.0:
            last_cloud_push = now
            background_tasks.add_task(forward_to_render, latest_data["speed_kmh"])

    return {"ok": True}

@app.get("/api/push")
def push_wind(speed_kmh: float):
    save_reading(speed_kmh)
    return {"ok": True}

@app.get("/api/wind")
def read_wind():
    return latest_data

@app.post("/api/upload-image")
async def upload_image(request: Request, background_tasks: BackgroundTasks):
    img_bytes = await request.body()
    if img_bytes:
        latest_image["bytes"] = img_bytes
        latest_image["timestamp"] = datetime.now(ZoneInfo("Asia/Manila")).strftime("%I:%M:%S %p")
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
    return {"has_image": len(latest_image["bytes"]) > 0, "timestamp": latest_image["timestamp"]}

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
            .card { background: #1e293b; padding: 28px; border-radius: 16px; text-align: center; width: 90%; max-width: 400px; box-shadow: 0 10px 25px rgba(0,0,0,0.3); }
            h2 { color: #38bdf8; margin-top: 0; }
            .speed { font-size: 4rem; font-weight: bold; margin: 16px 0; }
            .unit { font-size: 1.2rem; color: #94a3b8; }
            .badge { background: #0284c7; padding: 8px 16px; border-radius: 20px; display: inline-block; font-weight: bold; }
            .time { margin-top: 16px; color: #94a3b8; font-size: 0.9rem; }
            img { width: 100%; border-radius: 12px; border: 2px solid #334155; display: none; margin-top: 12px; }
        </style>
    </head>
    <body>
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
            async function fetchWind() {
                const res = await fetch('/api/wind');
                const data = await res.json();
                document.getElementById('val').innerText = data.speed_kmh.toFixed(1);
                document.getElementById('status').innerText = data.status;
                document.getElementById('time').innerText = data.timestamp;
            }
            async function fetchCam() {
                const metaRes = await fetch('/api/image-meta');
                const meta = await metaRes.json();
                document.getElementById('camTime').innerText = "Photo: " + meta.timestamp;
                if (meta.has_image) {
                    const img = document.getElementById('camImg');
                    img.src = '/api/latest-image?t=' + Date.now();
                    img.style.display = 'block';
                }
            }
            setInterval(fetchWind, 2000);
            setInterval(fetchCam, 5000);
            fetchWind();
            fetchCam();
        </script>
    </body>
    </html>
    """

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("app:app", host="0.0.0.0", port=port)
