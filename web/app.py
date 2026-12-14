"""ThermoAlert dashboard service (Railway): serves the web page and proxies /api/data."""
import logging
import os
import urllib.error
import urllib.request

from flask import Flask, Response, request, send_from_directory

logging.basicConfig(level=logging.INFO)

app = Flask(__name__, static_folder="static")
SERVICE_URL = os.environ.get("SERVICE_URL", "http://localhost:8080").rstrip("/")


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/data")
def data():
    qs = request.query_string.decode("utf-8")
    target = f"{SERVICE_URL}/api/data" + (f"?{qs}" if qs else "")
    try:
        with urllib.request.urlopen(target, timeout=10) as resp:
            payload = resp.read()
            out = Response(payload, status=resp.status, content_type="application/json")
            out.headers["Cache-Control"] = "no-store"
            return out
    except urllib.error.URLError as exc:
        logging.error("Failed to reach backend service at %s: %s", target, exc)
        return {"error": "Backend service unreachable", "detail": str(exc)}, 502


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), debug=False)