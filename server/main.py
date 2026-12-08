from __future__ import annotations

import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import paho.mqtt.client as mqtt
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("mqtt-worker-monitor")

DATABASE_PATH = os.getenv("DATABASE_PATH", "data/state.db")
WORKER_COUNT = 5
MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MONITOR_USER = "dashboard_monitor"
WORKER_PROVISION_TOKEN = os.getenv("WORKER_PROVISION_TOKEN", "local-provision-change-me")


class CredentialStore:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS credentials "
                "(worker_id TEXT PRIMARY KEY, username TEXT NOT NULL, password TEXT NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS events "
                "(id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL, "
                "topic TEXT NOT NULL, payload TEXT NOT NULL, qos INTEGER NOT NULL, retained INTEGER NOT NULL)"
            )

    def get_or_create(self, worker_id: str) -> tuple[str, str]:
        with sqlite3.connect(self.path) as connection:
            row = connection.execute(
                "SELECT username, password FROM credentials WHERE worker_id = ?",
                (worker_id,),
            ).fetchone()
            if row:
                return row[0], row[1]
            username = worker_id
            password = secrets.token_urlsafe(32)
            connection.execute(
                "INSERT INTO credentials (worker_id, username, password) VALUES (?, ?, ?)",
                (worker_id, username, password),
            )
            return username, password

    def add_event(self, topic: str, payload: str, qos: int, retained: bool) -> None:
        timestamp = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                "INSERT INTO events (timestamp, topic, payload, qos, retained) VALUES (?, ?, ?, ?, ?)",
                (timestamp, topic, payload, qos, int(retained)),
            )
            connection.execute(
                "DELETE FROM events WHERE id NOT IN "
                "(SELECT id FROM events ORDER BY id DESC LIMIT 500)"
            )

    def list_events(self, limit: int = 100) -> list[dict[str, Any]]:
        with sqlite3.connect(self.path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT timestamp, topic, payload, qos, retained FROM events "
                "ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]


class EMQXAdmin:
    def __init__(self):
        self.base_url = os.getenv("EMQX_API_URL", "http://localhost:18083/api/v5")
        self.auth = (
            os.getenv("EMQX_API_USER", "admin"),
            os.getenv("EMQX_API_PASSWORD", "local-only-change-me"),
        )
        self.authenticator_id: str | None = None

    def ensure_authenticator(self) -> None:
        response = httpx.get(f"{self.base_url}/authentication", auth=self.auth, timeout=10)
        response.raise_for_status()
        for item in response.json():
            if item.get("mechanism") == "password_based" and item.get("backend") == "built_in_database":
                self.authenticator_id = item["id"]
                return

        response = httpx.post(
            f"{self.base_url}/authentication",
            auth=self.auth,
            json={
                "mechanism": "password_based",
                "backend": "built_in_database",
                "user_id_type": "username",
            },
            timeout=10,
        )
        response.raise_for_status()
        self.authenticator_id = response.json()["id"]

    def ensure_user(self, username: str, password: str) -> None:
        if not self.authenticator_id:
            raise RuntimeError("EMQX authenticator has not been initialized")
        encoded_username = quote(username, safe="")
        endpoint = f"{self.base_url}/authentication/{self.authenticator_id}/users/{encoded_username}"
        response = httpx.get(endpoint, auth=self.auth, timeout=10)
        if response.status_code == 200:
            return
        if response.status_code != 404:
            response.raise_for_status()

        response = httpx.post(
            f"{self.base_url}/authentication/{self.authenticator_id}/users",
            auth=self.auth,
            json={"user_id": username, "password": password},
            timeout=10,
        )
        response.raise_for_status()


class MQTTMonitor:
    def __init__(self, store: CredentialStore, password: str):
        self.store = store
        self.password = password
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id="dashboard-monitor",
            protocol=mqtt.MQTTv311,
        )
        self.client.username_pw_set(MONITOR_USER, password)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.thread: threading.Thread | None = None
        self.stopping = threading.Event()

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stopping.set()
        self.client.disconnect()
        if self.thread:
            self.thread.join(timeout=3)

    def _run(self) -> None:
        while not self.stopping.is_set():
            try:
                self.client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
                self.client.loop_start()
                while not self.stopping.wait(1):
                    if not self.client.is_connected():
                        break
                self.client.loop_stop()
            except (OSError, mqtt.MQTTException):
                logger.exception("Could not connect the dashboard monitor to EMQX")
                self.stopping.wait(3)

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            logger.error("MQTT monitor connection failed: %s", reason_code)
            return
        client.subscribe("workers/#", qos=1)

    def _on_message(self, client, userdata, message) -> None:
        self.store.add_event(
            message.topic,
            message.payload.decode("utf-8", errors="replace"),
            message.qos,
            message.retain,
        )


class MessageRequest(BaseModel):
    target: str
    text: str = Field(min_length=1, max_length=1000)


def create_app(
    store: CredentialStore | None = None,
    admin: EMQXAdmin | None = None,
    monitor: MQTTMonitor | None = None,
) -> FastAPI:
    state_store = store or CredentialStore(DATABASE_PATH)
    emqx_admin = admin or EMQXAdmin()
    monitor_client = monitor or MQTTMonitor(
        state_store,
        os.getenv("MQTT_MONITOR_PASSWORD", "local-monitor-change-me"),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            emqx_admin.ensure_authenticator()
            emqx_admin.ensure_user(
                MONITOR_USER,
                os.getenv("MQTT_MONITOR_PASSWORD", "local-monitor-change-me"),
            )
            monitor_client.start()
        except Exception:
            logger.exception("Server initialization failed")
            raise
        yield
        monitor_client.stop()

    app = FastAPI(title="MQTT Worker Monitor", lifespan=lifespan)
    app.state.store = state_store
    app.state.admin = emqx_admin
    app.state.monitor = monitor_client

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(Path(__file__).parent / "templates" / "index.html")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/internal/workers/{worker_id}/credentials")
    def provision_credentials(
        worker_id: str,
        authorization: str | None = Header(default=None),
    ):
        expected = f"Bearer {WORKER_PROVISION_TOKEN}"
        if not secrets.compare_digest(authorization or "", expected):
            raise HTTPException(status_code=401, detail="Invalid worker provisioning token")
        valid_workers = {f"worker-{number}" for number in range(1, WORKER_COUNT + 1)}
        if worker_id not in valid_workers:
            raise HTTPException(status_code=404, detail="Unknown worker")
        username, password = state_store.get_or_create(worker_id)
        try:
            emqx_admin.ensure_user(username, password)
        except (httpx.HTTPError, RuntimeError):
            logger.exception("Could not provision EMQX credentials for %s", worker_id)
            raise HTTPException(status_code=503, detail="MQTT credential provisioning failed")
        return {
            "username": username,
            "password": password,
            "mqtt_host": MQTT_HOST,
            "mqtt_port": MQTT_PORT,
        }

    @app.get("/api/events")
    def events(limit: int = 100):
        if not 1 <= limit <= 500:
            raise HTTPException(status_code=422, detail="limit must be between 1 and 500")
        return {"events": state_store.list_events(limit)}

    @app.post("/api/messages")
    def send_message(request: MessageRequest):
        valid_workers = {f"worker-{number}" for number in range(1, WORKER_COUNT + 1)}
        if request.target not in valid_workers:
            raise HTTPException(status_code=404, detail="Unknown worker")
        try:
            publisher = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=f"dashboard-publisher-{secrets.token_hex(4)}",
                protocol=mqtt.MQTTv311,
            )
            publisher.username_pw_set(
                MONITOR_USER,
                os.getenv("MQTT_MONITOR_PASSWORD", "local-monitor-change-me"),
            )
            publisher.connect(MQTT_HOST, MQTT_PORT, keepalive=10)
            publisher.loop_start()
            payload = json.dumps(
                {
                    "id": secrets.token_hex(8),
                    "sender": "dashboard",
                    "target": request.target,
                    "text": request.text,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            )
            result = publisher.publish(f"workers/{request.target}/inbox", payload, qos=1)
            result.wait_for_publish(timeout=5)
            publisher.disconnect()
            publisher.loop_stop()
            if result.rc != mqtt.MQTT_ERR_SUCCESS:
                raise RuntimeError(f"MQTT publish failed with code {result.rc}")
        except (OSError, RuntimeError) as error:
            logger.exception("Could not publish dashboard message")
            raise HTTPException(status_code=503, detail="Could not publish message") from error
        return {"status": "sent", "target": request.target}

    return app


app = create_app()
