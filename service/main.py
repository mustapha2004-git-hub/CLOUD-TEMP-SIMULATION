"""Railway backend service: receives Pub/Sub-style HTTP push messages and serves /api/data."""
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
INITIAL_READINGS = int(os.environ.get("INITIAL_READINGS", "600"))
INITIAL_ALERTS = int(os.environ.get("INITIAL_ALERTS", "200"))
MAX_NEW = 500
OVERLAP_MS = 2000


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
                ts INTEGER NOT NULL,
                written INTEGER NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS alerts (
                eventId TEXT PRIMARY KEY,
                sensorId TEXT NOT NULL,
                temperature REAL NOT NULL,
                threshold REAL NOT NULL,
                ts INTEGER NOT NULL,
                written INTEGER NOT NULL
            )
        """)


init_db()


def _now_ms() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)


@app.get("/")
def health():
    return {"status": "ok", "threshold": THRESHOLD}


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

    ts_ms = int(timestamp.timestamp() * 1000)
    written_ms = _now_ms()

    with get_db() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO temperatures (eventId, sensorId, temperature, unit, ts, written)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (event_id, sensor_id, temperature, data.get("unit", "C"), ts_ms, written_ms),
        )

        if temperature > THRESHOLD:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO alerts (eventId, sensorId, temperature, threshold, ts, written)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (event_id, sensor_id, temperature, THRESHOLD, ts_ms, written_ms),
            )
            if cursor.rowcount > 0:
                logging.info(
                    "ALERT %s: %s at %.1f C (threshold %.1f)",
                    event_id, sensor_id, temperature, THRESHOLD,
                )
            else:
                logging.info("Duplicate event %s: alert already recorded, skipping", event_id)

    return "", 204


@app.get("/api/data")
def api_data():
    since = request.args.get("since", type=int)
    want_counts = since is None or request.args.get("counts") == "1"

    with get_db() as conn:
        if since is None:
            r_rows = conn.execute(
                "SELECT eventId, sensorId, temperature, ts, written FROM temperatures ORDER BY written DESC LIMIT ?",
                (INITIAL_READINGS,),
            ).fetchall()
            a_rows = conn.execute(
                "SELECT eventId, sensorId, temperature, ts, written FROM alerts ORDER BY written DESC LIMIT ?",
                (INITIAL_ALERTS,),
            ).fetchall()
        else:
            cutoff = since - OVERLAP_MS
            r_rows = conn.execute(
                "SELECT eventId, sensorId, temperature, ts, written FROM temperatures WHERE written > ? ORDER BY written ASC LIMIT ?",
                (cutoff, MAX_NEW),
            ).fetchall()
            a_rows = conn.execute(
                "SELECT eventId, sensorId, temperature, ts, written FROM alerts WHERE written > ? ORDER BY written ASC LIMIT ?",
                (cutoff, MAX_NEW),
            ).fetchall()

        readings = [dict(r) for r in r_rows]
        alerts = [dict(a) for a in a_rows]

        written = [r["written"] for r in readings + alerts if r["written"]]
        cursor = max(written + ([since] if since else [])) if (written or since) else None

        body = {
            "projectId": "railway-test",
            "threshold": THRESHOLD,
            "readings": readings,
            "alerts": alerts,
            "cursor": cursor,
            "serverTime": _now_ms(),
        }
        if want_counts:
            body["totalReadings"] = conn.execute("SELECT COUNT(*) FROM temperatures").fetchone()[0]
            body["totalAlerts"] = conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]

    resp = jsonify(body)
    resp.headers["Cache-Control"] = "no-store"
    return resp


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), debug=False)