from datetime import datetime
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
import uvicorn

app = FastAPI()

# Stores the latest reading in memory
latest_data = {
    "speed_kmh": 0.0,
    "status": "Waiting for ESP32...",
    "timestamp": "No data yet",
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


@app.post("/api/wind")
def update_wind(reading: WindReading):
  latest_data["speed_kmh"] = round(reading.speed_kmh, 2)
  latest_data["status"] = get_classification(reading.speed_kmh)
  latest_data["timestamp"] = datetime.now().strftime("%I:%M:%S %p")
  return {"ok": True}


@app.get("/api/wind")
def read_wind():
  return latest_data


@app.get("/", response_class=HTMLResponse)
def dashboard():
  return """
    <!DOCTYPE html>
    <html>
    <head>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>CoastWatch Live</title>
        <style>
            body { font-family: sans-serif; background: #0f172a; color: white; display: flex; justify-content: center; align-items: center; height: 100vh; margin: 0; }
            .card { background: #1e293b; padding: 32px; border-radius: 16px; text-align: center; width: 85%; max-width: 360px; box-shadow: 0 10px 25px rgba(0,0,0,0.3); }
            h2 { color: #38bdf8; margin-top: 0; }
            .speed { font-size: 4rem; font-weight: bold; margin: 16px 0; }
            .unit { font-size: 1.2rem; color: #94a3b8; }
            .badge { background: #0284c7; padding: 8px 16px; border-radius: 20px; display: inline-block; font-weight: bold; }
            .time { margin-top: 20px; color: #94a3b8; font-size: 0.9rem; }
        </style>
    </head>
    <body>
        <div class="card">
            <h2>CoastWatch Wind</h2>
            <div class="speed"><span id="val">0.0</span> <span class="unit">km/h</span></div>
            <div class="badge" id="status">Waiting for ESP32...</div>
            <div class="time">Updated: <span id="time">--</span></div>
        </div>
        <script>
            async function fetchWind() {
                const res = await fetch('/api/wind');
                const data = await res.json();
                document.getElementById('val').innerText = data.speed_kmh.toFixed(1);
                document.getElementById('status').innerText = data.status;
                document.getElementById('time').innerText = data.timestamp;
            }
            setInterval(fetchWind, 2000);
            fetchWind();
        </script>
    </body>
    </html>
    """


if __name__ == "__main__":
  uvicorn.run(app, host="0.0.0.0", port=8000)


import os
import uvicorn

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("app:app", host="0.0.0.0", port=port)
