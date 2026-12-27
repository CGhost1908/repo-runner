"""Fix #45: Host (DNS rebinding) ve Origin/Sec-Fetch-Site (CSRF) denetimi. Gercek surec ya da ag yok."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.main import app as real_app
from backend.security_middleware import LocalOnlyMiddleware, allowed_hosts, is_allowed_origin


def _mini_app():
    app = FastAPI()
    app.add_middleware(LocalOnlyMiddleware)

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    @app.post("/api/act")
    def act():
        return {"ok": True}

    @app.delete("/api/act")
    def act_delete():
        return {"ok": True}

    return app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("REPO_RUNNER_ALLOWED_HOSTS", raising=False)  # uretim izin listesi
    with TestClient(_mini_app(), base_url="http://127.0.0.1:7001") as c:
        yield c


def test_testserver_not_in_production_allow_list(monkeypatch):
    monkeypatch.delenv("REPO_RUNNER_ALLOWED_HOSTS", raising=False)
    assert "testserver" not in allowed_hosts()


@pytest.mark.parametrize("host", ["127.0.0.1:7001", "localhost:7000", "localhost:5173", "[::1]:7001", "LOCALHOST", "127.0.0.1"])
def test_local_hosts_allowed(client, host):
    assert client.get("/api/ping", headers={"host": host}).status_code == 200
    assert client.post("/api/act", headers={"host": host}).status_code == 200


@pytest.mark.parametrize("method", ["get", "post"])
def test_foreign_host_refused(client, method):
    res = getattr(client, method)("/api/ping" if method == "get" else "/api/act", headers={"host": "evil.example"})
    assert res.status_code == 403
    assert "Host" in res.json()["detail"]


@pytest.mark.parametrize("host", ["evil.example:7001", "127.0.0.1.evil.example", "localhost.evil.example:7001", "[::2]:7001"])
def test_lookalike_hosts_refused(client, host):
    assert client.get("/api/ping", headers={"host": host}).status_code == 403


def test_foreign_host_refused_on_real_app():
    c = TestClient(real_app, base_url="http://rebind.evil.example:7001")  # `with` yok: lifespan calismaz
    assert c.get("/api/projects").status_code == 403


def test_foreign_websocket_host_refused():
    # websocket_connect base_url'i yok sayar (hep ws://testserver) ve conftest `testserver`a izin verir;
    # Host acikca verilmezse el sikisma kabul edilir ve receive_text() sonsuza dek bekler (Fix #45 askisi).
    from starlette.websockets import WebSocketDisconnect
    c = TestClient(real_app)
    with pytest.raises(WebSocketDisconnect) as exc:
        with c.websocket_connect("/ws/logs/x", headers={"host": "rebind.evil.example:7001"}) as ws:
            ws.receive_text()
    assert exc.value.code == 1008


@pytest.mark.parametrize("origin", ["https://evil.example", "http://localhost.evil.example", "null",
                                    "http://127.0.0.1.evil.example:7001", "file://", "http://user@localhost:7000"])
def test_foreign_origin_post_refused(client, origin):
    res = client.post("/api/act", headers={"Origin": origin})
    assert res.status_code == 403
    assert "Origin" in res.json()["detail"]


def test_foreign_origin_delete_refused(client):
    assert client.delete("/api/act", headers={"Origin": "https://evil.example"}).status_code == 403


def test_foreign_origin_get_not_checked(client):
    # Origin denetimi yalniz durum degistiren yontemlerde; GET yan etkisiz ve Host denetimi zaten var.
    assert client.get("/api/ping", headers={"Origin": "https://evil.example"}).status_code == 200


@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://localhost:7000", "http://127.0.0.1:7001",
                                    "https://localhost:8443", "http://[::1]:7001"])
def test_local_origin_post_allowed(client, origin):
    assert client.post("/api/act", headers={"Origin": origin}).status_code == 200


@pytest.mark.parametrize("origin", ["tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"])
def test_tauri_origin_post_allowed(client, origin):
    assert client.post("/api/act", headers={"Origin": origin}).status_code == 200


def test_sec_fetch_site_cross_site_refused(client):
    res = client.post("/api/act", headers={"Sec-Fetch-Site": "cross-site"})
    assert res.status_code == 403


@pytest.mark.parametrize("site", ["same-origin", "same-site", "none"])
def test_sec_fetch_site_other_values_allowed(client, site):
    assert client.post("/api/act", headers={"Sec-Fetch-Site": site}).status_code == 200


def test_post_without_origin_allowed(client):
    assert client.post("/api/act").status_code == 200


def test_extra_host_via_env_allowed(client, monkeypatch):
    assert client.get("/api/ping", headers={"host": "devbox.lan:7001"}).status_code == 403
    monkeypatch.setenv("REPO_RUNNER_ALLOWED_HOSTS", " other.lan , DevBox.lan ")
    assert client.get("/api/ping", headers={"host": "devbox.lan:7001"}).status_code == 200
    assert client.post("/api/act", headers={"host": "devbox.lan"}).status_code == 200


def test_is_allowed_origin_rejects_garbage():
    assert not is_allowed_origin("http://localhost:notaport")
    assert not is_allowed_origin("https://[::1]:7001")
    assert is_allowed_origin("http://localhost:7000/")
