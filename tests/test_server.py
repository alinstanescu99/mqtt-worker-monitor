from fastapi.testclient import TestClient

from main import CredentialStore, EMQXAdmin, create_app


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
        another_worker = client.post(
            "/internal/workers/worker-2/credentials",
            headers=headers,
        )
        invalid = client.post("/internal/workers/worker-6/credentials", headers=headers)

    assert unauthorized.status_code == 401
    assert first.status_code == 200
    assert first.json()["username"] == "worker-1"
    assert first.json()["password"] == second.json()["password"]
    assert another_worker.status_code == 200
    assert another_worker.json()["password"] != first.json()["password"]
    assert admin.users["worker-1"] == first.json()["password"]
    assert invalid.status_code == 404


def test_health_route_stays_available_without_browser_interface(tmp_path):
    app = create_app(
        CredentialStore(str(tmp_path / "state.db")),
        FakeAdmin(),
        FakeMonitor(),
    )

    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/").status_code == 404
        assert client.get("/docs").status_code == 404


def test_emqx_authenticator_creation_includes_required_hash_algorithm(monkeypatch):
    created = {}

    class FakeResponse:
        def __init__(self, value):
            self.value = value

        def raise_for_status(self):
            pass

        def json(self):
            return self.value

    def fake_get(url, auth, timeout):
        return FakeResponse([])

    def fake_post(url, auth, json, timeout):
        created.update(json)
        return FakeResponse({"id": "password_based:built_in_database"})

    monkeypatch.setattr("main.httpx.get", fake_get)
    monkeypatch.setattr("main.httpx.post", fake_post)

    admin = EMQXAdmin()
    admin.ensure_authenticator()

    assert admin.authenticator_id == "password_based:built_in_database"
    assert created["password_hash_algorithm"] == {
        "name": "sha256",
        "salt_position": "suffix",
    }
