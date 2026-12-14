#!/usr/bin/env python3
"""Temperature sensor simulator for Railway HTTP endpoint.

Usage:
    python simulate.py --url https://YOUR-SERVICE.up.railway.app
    python simulate.py --url https://YOUR-SERVICE.up.railway.app --sensors 5 --interval 1
    python simulate.py --url https://YOUR-SERVICE.up.railway.app --duplicate-every 5
"""
import argparse
import base64
import json
import random
import time
import urllib.request
import uuid
from datetime import datetime, timezone


class Sensor:
    """A sensor whose temperature drifts slowly, with occasional spikes."""

    def __init__(self, sensor_id: str, base: float, spike_chance: float):
        self.sensor_id = sensor_id
        self.base = base
        self.temp = base
        self.spike_chance = spike_chance

    def read(self) -> dict:
        if random.random() < self.spike_chance:
            self.temp += random.uniform(6, 12)          # sudden overheating
        else:
            self.temp += random.uniform(-0.8, 0.8)      # normal drift
            self.temp += (self.base - self.temp) * 0.2  # slowly return to normal
        self.temp = max(-10.0, min(80.0, self.temp))

        return {
            "eventId": f"{self.sensor_id}-{uuid.uuid4().hex[:12]}",
            "sensorId": self.sensor_id,
            "temperature": round(self.temp, 1),
            "unit": "C",
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        }


def publish(service_url: str, reading: dict) -> str:
    msg_id = uuid.uuid4().hex[:10]
    encoded = base64.b64encode(json.dumps(reading).encode("utf-8")).decode("ascii")
    envelope = {
        "message": {
            "data": encoded,
            "messageId": msg_id,
            "attributes": {"sensorId": reading["sensorId"]},
        }
    }
    req = urllib.request.Request(
        service_url,
        data=json.dumps(envelope).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        if resp.status not in (200, 201, 204):
            raise RuntimeError(f"Unexpected HTTP {resp.status}")
    return msg_id


def main() -> None:
    parser = argparse.ArgumentParser(description="Publish simulated temperatures to Railway HTTP endpoint.")
    parser.add_argument("--url", required=True, help="Railway backend service URL (e.g., https://xxx.up.railway.app)")
    parser.add_argument("--sensors", type=int, default=3, help="number of simulated sensors")
    parser.add_argument("--interval", type=float, default=2.0, help="seconds between rounds")
    parser.add_argument("--count", type=int, default=0, help="number of rounds (0 = forever)")
    parser.add_argument("--spike-chance", type=float, default=0.1,
                        help="probability that a reading spikes above normal")
    parser.add_argument("--duplicate-every", type=int, default=0,
                        help="republish the same event every N readings (0 = never)")
    args = parser.parse_args()

    target_url = args.url.rstrip("/") + "/"
    sensors = [
        Sensor(f"sensor-{i + 1}", base=random.uniform(20, 25), spike_chance=args.spike_chance)
        for i in range(args.sensors)
    ]

    print(f"Publishing to {target_url} (Ctrl+C to stop)")
    sent = 0
    rounds = 0
    try:
        while args.count == 0 or rounds < args.count:
            for sensor in sensors:
                reading = sensor.read()
                msg_id = publish(target_url, reading)
                sent += 1
                print(f"[{reading['timestamp']}] {reading['sensorId']}: "
                      f"{reading['temperature']:>5} C  event={reading['eventId']}  msg={msg_id}")

                if args.duplicate_every and sent % args.duplicate_every == 0:
                    dup_id = publish(target_url, reading)
                    print(f"    ↳ republished same event {reading['eventId']} (msg={dup_id})")
            rounds += 1
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped.")
    print(f"Published {sent} readings.")


if __name__ == "__main__":
    main()