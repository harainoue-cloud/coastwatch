import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from fastapi import FastAPI, BackgroundTasks
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
import httpx
import uvicorn

app = FastAPI()

CLOUD_PUSH_URL = "https://coastwatch.onrender.com/api/push"
last_cloud_push = 0.0

latest_data = {
    "speed_kmh": 0.0,
    "status": "Waiting for ESP32...",
    "timestamp": "No data yet",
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

def save_reading(speed_kmh: float):
    latest_data["speed_kmh"] = round(speed_kmh, 2)
    latest_data["status"] = get_classification(speed_kmh)
    latest_data["timestamp"] = get_manila_now()
    latest_data["last_seen"] = time.time()

async def forward_to_render(speed_kmh: float):
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            res = await client.get(CLOUD_PUSH_URL, params={"speed_kmh": speed_kmh})
            print(f"[Cloud Wind Relay -> Render] HTTP {res.status_code}")
    except Exception as e:
        print(f"[Cloud Wind Relay Offline]: {e}")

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
        "has_data": latest_data["last_seen"] > 0,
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
            body { font-family: sans-serif; background: #0f172a; color: white; display: flex; flex-direction: column; align-items: center; justify-content: center; min-height: 100vh; gap: 20px; padding: 24px 12px; margin: 0; }
            .live-clock { color: #94a3b8; font-size: 0.95rem; font-weight: bold; letter-spacing: 0.3px; }
            .card { background: #1e293b; padding: 32px; border-radius: 16px; text-align: center; width: 90%; max-width: 400px; box-shadow: 0 10px 25px rgba(0,0,0,0.3); }
            h2 { color: #38bdf8; margin-top: 0; }
            .speed { font-size: 4rem; font-weight: bold; margin: 16px 0; }
            .unit { font-size: 1.2rem; color: #94a3b8; }
            .badge { background: #0284c7; padding: 8px 16px; border-radius: 20px; display: inline-block; font-weight: bold; transition: background 0.3s; }
            .badge.offline { background: #64748b; }
            .time { margin-top: 16px; color: #94a3b8; font-size: 0.9rem; }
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

            function renderWind(speed, status, timestamp, offline) {
                document.getElementById('val').innerText = Number(speed).toFixed(1);
                const badge = document.getElementById('status');
                badge.innerText = status;
                if (offline) {
                    badge.classList.add('offline');
                } else {
                    badge.classList.remove('offline');
                }
                document.getElementById('time').innerText = timestamp;
            }

            async function fetchWind() {
                try {
                    const res = await fetch('/api/wind');
                    const data = await res.json();
                    if (data.has_data) {
                        localStorage.setItem('cw_wind', JSON.stringify(data));
                        renderWind(data.speed_kmh, data.status, data.timestamp, data.offline);
                    } else {
                        const saved = localStorage.getItem('cw_wind');
                        if (saved) {
                            const prev = JSON.parse(saved);
                            renderWind(prev.speed_kmh, `Station Offline (Last seen: ${prev.timestamp})`, prev.timestamp, true);
                        }
                    }
                } catch (e) {}
            }

            setInterval(updateClock, 1000);
            setInterval(fetchWind, 2000);
            updateClock();
            fetchWind();
        </script>
    </body>
    </html>
    """

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("app:app", host="0.0.0.0", port=port) 
