import json
import logging
import os
import time
import threading
import urllib.error
import urllib.request
import uuid

import paho.mqtt.client as mqtt

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("mqtt-worker")

WORKER_ID = os.environ["WORKER_ID"]
WORKER_COUNT = 5
SERVER_URL = os.getenv("SERVER_URL", "http://localhost:8000").rstrip("/")
MESSAGE_INTERVAL = float(os.getenv("MESSAGE_INTERVAL", "5"))
WORKER_PROVISION_TOKEN = os.getenv("WORKER_PROVISION_TOKEN", "local-provision-change-me")


def get_credentials() -> dict:
    request = urllib.request.Request(
        f"{SERVER_URL}/internal/workers/{WORKER_ID}/credentials",
        method="POST",
        headers={"Authorization": f"Bearer {WORKER_PROVISION_TOKEN}"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())


def on_connect(client, connected, flags, reason_code, properties):
    if reason_code.is_failure:
        logger.error("MQTT connection failed: %s", reason_code)
        return
    client.subscribe(f"workers/{WORKER_ID}/inbox", qos=1)
    connected.set()
    logger.info("%s connected to MQTT", WORKER_ID)


def on_message(client, userdata, message):
    payload = message.payload.decode("utf-8", errors="replace")
    logger.info("%s received on %s: %s", WORKER_ID, message.topic, payload)


def run_worker() -> None:
    target_number = int(WORKER_ID.removeprefix("worker-")) % WORKER_COUNT + 1
    target = f"worker-{target_number}"

    while True:
        client = None
        try:
            credentials = get_credentials()
            client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=WORKER_ID,
                protocol=mqtt.MQTTv311,
            )
            client.username_pw_set(credentials["username"], credentials["password"])
            client.on_connect = on_connect
            client.on_message = on_message
            connected = threading.Event()
            client.user_data_set(connected)
            client.connect(credentials["mqtt_host"], credentials["mqtt_port"], keepalive=60)
            client.loop_start()

            if not connected.wait(timeout=20) or not client.is_connected():
                raise RuntimeError("Timed out while connecting to MQTT")

            while client.is_connected():
                payload = json.dumps(
                    {
                        "id": uuid.uuid4().hex,
                        "sender": WORKER_ID,
                        "target": target,
                        "text": f"Hello from {WORKER_ID}",
                        "timestamp": time.time(),
                    }
                )
                result = client.publish(f"workers/{target}/inbox", payload, qos=1)
                if result.rc != mqtt.MQTT_ERR_SUCCESS:
                    raise RuntimeError(f"MQTT publish failed with code {result.rc}")
                logger.info("%s sent a message to %s", WORKER_ID, target)
                time.sleep(MESSAGE_INTERVAL)
        except (OSError, RuntimeError, urllib.error.URLError, KeyError) as error:
            logger.warning("%s connection cycle failed: %s", WORKER_ID, error)
            time.sleep(3)
        finally:
            if client:
                client.disconnect()
                client.loop_stop()


if __name__ == "__main__":
    run_worker()
