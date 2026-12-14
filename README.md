# ThermoSense Cloud (Railway PaaS Edition)

**ThermoSense Cloud** is an event-driven IoT temperature monitoring and alerting platform built with a decoupled microservices architecture. Originally designed for Google Cloud Run, Pub/Sub, and Firestore, this implementation runs seamlessly on **Railway (Platform as a Service)** using containerized Flask microservices, HTTP push messaging, and SQLite persistence.

---

## 1. System Architecture

The platform is divided into three independent components: an edge sensor simulator running locally, and two containerized service instances deployed on Railway.

```mermaid
flowchart LR
    subgraph Local["Local Machine (IoT Edge Simulator)"]
        SIM["simulate.py<br/>(Virtual Temperature Sensors)"]
    end

    subgraph Railway["Railway PaaS Project"]
        subgraph Service1["Instance 1: Backend (/service)"]
            API["Flask Ingestion & Query API<br/>(service/main.py)"]
            DB[("SQLite Database<br/>(temperatures & alerts)")]
            API <--> DB
        end

        subgraph Service2["Instance 2: Frontend (/web)"]
            WEB["Flask Web Server & Proxy<br/>(web/app.py)"]
            UI["Dashboard UI<br/>(static/index.html)"]
            WEB --- UI
        end
    end

    USER(["User Browser"])

    SIM -- "HTTP POST /<br/>(Base64 JSON Envelope)" --> API
    USER -- "HTTPS GET /" --> WEB
    USER -- "HTTPS GET /api/data?since=ms" --> WEB
    WEB -- "HTTP GET /api/data?since=ms" --> API
```

### Component Breakdown
1. **Sensor Simulator (`simulate.py`):** Simulates multiple physical temperature sensors drifting around a baseline ($20^\circ\text{C}–25^\circ\text{C}$) with occasional overheating spikes. Each reading is assigned a globally unique `eventId`, wrapped in a Base64-encoded JSON envelope, and sent via `HTTP POST` to the backend service.
2. **Backend Ingestion & Alert Service (`/service`):** A containerized Python/Flask service that receives incoming telemetry, enforces idempotency on `eventId`, stores readings, evaluates threshold breaches (`temperature > THRESHOLD`), generates alerts, and exposes an incremental query endpoint (`/api/data`).
3. **Web Dashboard Service (`/web`):** A separate containerized service that serves the interactive Chart.js dashboard (`index.html`) and acts as a reverse proxy forwarding `/api/data` requests to the backend instance via the `SERVICE_URL` environment variable.

---

## 2. Data Flow & Sequence Diagram

The diagram below illustrates how a temperature reading is ingested, deduplicated, stored, and incrementally polled by the browser without reloading the page.

```mermaid
sequenceDiagram
    autonumber
    participant Sim as simulate.py (Edge)
    participant Svc as Backend (/service)
    participant DB as SQLite (thermosense.db)
    participant Web as Frontend (/web)
    participant Browser as User Dashboard

    loop Every 2 Seconds
        Sim->>Svc: POST / (Base64 reading + eventId)
        Svc->>DB: INSERT OR REPLACE INTO temperatures
        alt Temperature > THRESHOLD (30.0°C)
            Svc->>DB: INSERT OR IGNORE INTO alerts
        end
        Svc-->>Sim: 204 No Content
    end

    loop Every 1 Second (Polling)
        Browser->>Web: GET /api/data?since=<cursor_ms>
        Web->>Svc: GET /api/data?since=<cursor_ms>
        Svc->>DB: SELECT rows WHERE written > (since - 2000ms)
        DB-->>Svc: New readings & alerts + updated cursor
        Svc-->>Web: JSON Payload
        Web-->>Browser: JSON Payload
        Browser->>Browser: Deduplicate by eventId & update charts
    end
```

---

## 3. Core Cloud & Distributed Systems Concepts

### Idempotent Message Processing
In distributed messaging systems, network retries can cause the exact same sensor message to be delivered more than once (**at-least-once delivery**). 
* Every reading carries a unique `eventId` (e.g., `sensor-1-a8f92c104b12`).
* The backend uses `eventId` as the `PRIMARY KEY` in both tables.
* Using `INSERT OR IGNORE` on the `alerts` table guarantees that duplicate deliveries of an overheating event will **never** trigger duplicate alerts.

### Cursor-Based Incremental Polling
Instead of fetching the entire database every second, the dashboard tracks a millisecond server-write timestamp (`cursor`):
1. On initial page load (`GET /api/data`), the backend returns the latest readings and a `cursor` timestamp.
2. On subsequent polls (`GET /api/data?since=<cursor>`), the backend queries only rows written after `cursor - 2000ms` (a 2-second overlap window ensures out-of-order arrivals are never missed).
3. The frontend deduplicates incoming records in memory using `eventId`.

### Why Railway is PaaS (Platform as a Service)
* **Managed Runtime & Infrastructure:** Railway builds the Docker containers (`service/Dockerfile` and `web/Dockerfile`), provisions HTTPS domains (`*.up.railway.app`), injects dynamic `$PORT` routing, and manages underlying Linux servers automatically.
* **Service Isolation:** Each card on the Railway canvas runs as an isolated container instance with its own CPU, memory, and environment variables.

---

## 4. Repository Structure

```text
ThermoSense-Cloud/
├── service/
│   ├── Dockerfile          # Container image definition for the backend
│   ├── main.py             # Ingestion endpoint, SQLite storage, alert logic, /api/data
│   └── requirements.txt    # Flask & Gunicorn dependencies
├── web/
│   ├── Dockerfile          # Container image definition for the web dashboard
│   ├── app.py              # Static file server & /api/data proxy to SERVICE_URL
│   ├── requirements.txt    # Flask & Gunicorn dependencies
│   └── static/
│       └── index.html      # Real-time dashboard UI & Chart.js visualization
├── simulate.py             # Local IoT sensor traffic generator
└── README.md               # Project documentation
```

---

## 5. Deployment & Running Instructions

### Step 1: Deploy Backend Instance (`/service`) on Railway
1. Create a new Railway project and connect this GitHub repository.
2. Open **Settings → Source** and set **Root Directory** to `/service`.
3. Under **Settings → Networking**, click **Generate Domain** to expose the backend URL (e.g., `https://<backend-domain>.up.railway.app`).
4. *(Optional)* Set `THRESHOLD` in **Variables** (defaults to `30`).

### Step 2: Deploy Frontend Instance (`/web`) on Railway
1. Inside the same Railway project, click **+ Create → GitHub Repo** and select this repository again.
2. Open **Settings → Source** and set **Root Directory** to `/web`.
3. Open **Variables** and add:
   * `SERVICE_URL` = `https://<backend-domain>.up.railway.app` *(no trailing slash)*
4. Under **Settings → Networking**, click **Generate Domain** and open the URL in your browser.

### Step 3: Run the Sensor Simulator Locally
From your local machine, run `simulate.py` pointing to your deployed backend URL:

```bash
# Standard simulation (3 sensors, 2-second interval, 30% spike probability)
python simulate.py --url https://<backend-domain>.up.railway.app --spike-chance 0.3

# Test idempotency / deduplication (republishes every 5th reading)
python simulate.py --url https://<backend-domain>.up.railway.app --duplicate-every 5
```