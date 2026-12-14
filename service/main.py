"""Railway-compatible service: receives Pub/Sub push messages with temperature readings.

- Every reading is stored in SQLite table `temperatures` (idempotent on eventId)
- Readings above THRESHOLD create rows in `alerts` (idempotent on eventId)
"""
import base64
import json
import logging
import os
import sqlite3
from datetime import datetime, timezone

from flask import Flask, jsonify, request

logging.basicConfig(level=logging.INFO)

app = Flask(__name__)
THRESHOLD = float(os.environ.get("THRESHOLD", "30"))
DB_PATH = os.environ.get("DB_PATH", "/tmp/thermosense.db")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS temperatures (
                eventId TEXT PRIMARY KEY,
                sensorId TEXT NOT NULL,
                temperature REAL NOT NULL,
                unit TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                receivedAt TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS alerts (
                eventId TEXT PRIMARY KEY,
                sensorId TEXT NOT NULL,
                temperature REAL NOT NULL,
                threshold REAL NOT NULL,
                timestamp TEXT NOT NULL,
                createdAt TEXT NOT NULL
            )
        """)


init_db()


@app.get("/")
def health():
    return {"status": "ok", "threshold": THRESHOLD}


@app.get("/temperatures")
def list_temperatures():
    limit = int(request.args.get("limit", "50"))
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM temperatures ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.get("/alerts")
def list_alerts():
    limit = int(request.args.get("limit", "50"))
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM alerts ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.post("/")
def receive():
    envelope = request.get_json(silent=True)
    if not envelope or "message" not in envelope:
        return "Bad Request: not a Pub/Sub push message", 400

    try:
        data = json.loads(base64.b64decode(envelope["message"]["data"]))
        event_id = str(data["eventId"])
        sensor_id = str(data["sensorId"])
        temperature = float(data["temperature"])
        timestamp = datetime.fromisoformat(str(data["timestamp"]).replace("Z", "+00:00"))
        if not event_id or "/" in event_id:
            raise ValueError(f"invalid eventId {event_id!r}")
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as exc:
        logging.warning("Dropping malformed message: %s", exc)
        return "", 204

    now_iso = datetime.now(timezone.utc).isoformat()
    ts_iso = timestamp.isoformat()

    with get_db() as conn:
        # 1) Store the reading (INSERT OR REPLACE mirrors Firestore .set() idempotency)
        conn.execute(
            """
            INSERT OR REPLACE INTO temperatures (eventId, sensorId, temperature, unit, timestamp, receivedAt)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (event_id, sensor_id, temperature, data.get("unit", "C"), ts_iso, now_iso),
        )

        # 2) Create an alert only once per event (INSERT OR IGNORE mirrors Firestore .create())
        if temperature > THRESHOLD:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO alerts (eventId, sensorId, temperature, threshold, timestamp, createdAt)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (event_id, sensor_id, temperature, THRESHOLD, ts_iso, now_iso),
            )
            if cursor.rowcount > 0:
                logging.info(
                    "ALERT %s: %s at %.1f C (threshold %.1f)",
                    event_id, sensor_id, temperature, THRESHOLD
                )
            else:
                logging.info("Duplicate event %s: alert already recorded, skipping", event_id)

    return "", 204


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), debug=False)