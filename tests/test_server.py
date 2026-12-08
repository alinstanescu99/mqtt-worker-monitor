from fastapi.testclient import TestClient

from main import CredentialStore, create_app


class FakeAdmin:
    def __init__(self):
        self.users = {}

    def ensure_user(self, username, password):
        self.users[username] = password

    def ensure_authenticator(self):
        pass


class FakeMonitor:
    def start(self):
        pass

    def stop(self):
        pass


def test_credentials_are_stable_and_only_known_workers_are_provisioned(tmp_path):
    store = CredentialStore(str(tmp_path / "state.db"))
    admin = FakeAdmin()
    app = create_app(store, admin, FakeMonitor())
    headers = {"Authorization": "Bearer local-provision-change-me"}

    with TestClient(app) as client:
        unauthorized = client.post("/internal/workers/worker-1/credentials")
        first = client.post("/internal/workers/worker-1/credentials", headers=headers)
        second = client.post("/internal/workers/worker-1/credentials", headers=headers)
        invalid = client.post("/internal/workers/worker-6/credentials", headers=headers)

    assert unauthorized.status_code == 401
    assert first.status_code == 200
    assert first.json()["username"] == "worker-1"
    assert first.json()["password"] == second.json()["password"]
    assert admin.users["worker-1"] == first.json()["password"]
    assert invalid.status_code == 404


def test_event_store_preserves_payload_and_returns_oldest_first(tmp_path):
    store = CredentialStore(str(tmp_path / "state.db"))
    store.add_event("workers/worker-1/inbox", '{"text":"hello"}', 1, False)

    events = store.list_events()

    assert len(events) == 1
    assert events[0]["topic"] == "workers/worker-1/inbox"
    assert events[0]["payload"] == '{"text":"hello"}'
    assert events[0]["qos"] == 1
    assert events[0]["retained"] == 0
