from __future__ import annotations

import logging
import os
import secrets
import sqlite3
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

import httpx
import paho.mqtt.client as mqtt
from fastapi import FastAPI, Header, HTTPException

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("mqtt-worker-monitor")

DATABASE_PATH = os.getenv("DATABASE_PATH", "data/state.db")
WORKER_COUNT = 5
MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MONITOR_USER = "message_monitor"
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

    def rotate_password(self, worker_id: str) -> tuple[str, str]:
        username = worker_id
        password = secrets.token_urlsafe(32)
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                """
                INSERT INTO credentials (worker_id, username, password)
                VALUES (?, ?, ?)
                ON CONFLICT(worker_id) DO UPDATE SET password = excluded.password
                """,
                (worker_id, username, password),
            )
        return username, password

class EMQXAdmin:
    def __init__(self):
        self.base_url = os.getenv("EMQX_API_URL", "http://localhost:18083/api/v5")
        self.auth = (
            os.getenv("EMQX_API_USER", "mqtt-monitor-api"),
            os.getenv("EMQX_API_PASSWORD", "local-only-change-me-0123456789abcdef"),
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
                "password_hash_algorithm": {
                    "name": "sha256",
                    "salt_position": "suffix",
                },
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
            response = httpx.put(
                endpoint,
                auth=self.auth,
                json={"password": password},
                timeout=10,
            )
            response.raise_for_status()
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
    def __init__(self, password: str):
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id="mqtt-monitor",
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
                logger.exception("Could not connect the message monitor to EMQX")
                self.stopping.wait(3)

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            logger.error("MQTT monitor connection failed: %s", reason_code)
            return
        client.subscribe("workers/#", qos=1)

    def _on_message(self, client, userdata, message) -> None:
        logger.info(
            "MQTT received topic=%s qos=%s retained=%s payload=%s",
            message.topic,
            message.qos,
            message.retain,
            message.payload.decode("utf-8", errors="replace"),
        )


def create_app(
    store: CredentialStore | None = None,
    admin: EMQXAdmin | None = None,
    monitor: MQTTMonitor | None = None,
) -> FastAPI:
    state_store = store or CredentialStore(DATABASE_PATH)
    emqx_admin = admin or EMQXAdmin()
    monitor_client = monitor or MQTTMonitor(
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
            for number in range(1, WORKER_COUNT + 1):
                worker_id = f"worker-{number}"
                username, password = state_store.get_or_create(worker_id)
                emqx_admin.ensure_user(username, password)
            monitor_client.start()
        except Exception:
            logger.exception("Server initialization failed")
            raise
        yield
        monitor_client.stop()

    app = FastAPI(
        title="MQTT Worker Monitor",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.store = state_store
    app.state.admin = emqx_admin
    app.state.monitor = monitor_client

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
        username, password = state_store.rotate_password(worker_id)
        try:
            emqx_admin.ensure_user(username, password)
        except (httpx.HTTPError, RuntimeError):
            logger.exception("Could not rotate EMQX credentials for %s", worker_id)
            raise HTTPException(status_code=503, detail="MQTT credential rotation failed")
        return {
            "username": username,
            "password": password,
            "mqtt_host": MQTT_HOST,
            "mqtt_port": MQTT_PORT,
        }

    return app


app = create_app()
