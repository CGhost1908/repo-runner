"""Fix #367: yerel (konteynersiz) Node uygulamasinda bos `MONGODB_URL=` pod'daki mongo yan servisine baglanir (paoloviviani/Cerea tipi:
`database.ts` URL bossa bellek ici mongod'a duser; yan servis `app_env` yalniz konteynerli uygulamaya gidiyordu). Ag/Docker yok."""
import json
from pathlib import Path

from backend.services import mongo_sidecar, sidecars


def _repo(tmp_path: Path, env: str) -> Path:
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"mongodb": "^6"}}), encoding="utf-8")
    (tmp_path / ".env").write_text(env, encoding="utf-8")
    return tmp_path


def _start(tmp_path, monkeypatch, app_ports, moved=False):
    class R:
        returncode, stdout, stderr = 0, "", ""
    monkeypatch.setattr(sidecars, "_docker", lambda *a, **k: R())
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda *a, **k: True)
    monkeypatch.setattr(sidecars, "_assign_host_ports",
                        lambda wanted, force_new, log: {h: (h + 5 if moved else h) for h, _ in wanted})
    svc = mongo_sidecar.service(tmp_path, [])
    assert svc is not None
    sidecars.start_pod(tmp_path, [svc], app_ports, None)
    return [sidecars.pod_name(tmp_path)]


def test_empty_key_gets_sidecar_uri_for_native_app(tmp_path, monkeypatch):
    pod = _start(_repo(tmp_path, "MONGODB_URL=\nMONGODB_DB_NAME=chat-ui\n"), monkeypatch, [])
    try:
        assert sidecars.has_native_mongo_pod(pod) and not sidecars.has_native_mongo_pod([])
        assert sidecars.empty_mongo_url_env({"MONGODB_URL": ""}, pod) == {"MONGODB_URL": "mongodb://127.0.0.1:27017"}
    finally:
        sidecars.forget_pod(pod[0])


def test_filled_or_missing_key_untouched(tmp_path, monkeypatch):
    pod = _start(_repo(tmp_path, "MONGODB_URL=\n"), monkeypatch, [])
    try:
        assert sidecars.empty_mongo_url_env({"MONGODB_URL": "mongodb://localhost:27017/x"}, pod) == {}
        assert sidecars.empty_mongo_url_env({}, pod) == {}
        assert sidecars.empty_mongo_url_env({"MONGODB_URL": ""}, []) == {}
    finally:
        sidecars.forget_pod(pod[0])


def test_containerized_app_is_not_affected(tmp_path, monkeypatch):
    pod = _start(_repo(tmp_path, "MONGODB_URL=\n"), monkeypatch, [(8300, 3000)])
    assert sidecars.empty_mongo_url_env({"MONGODB_URL": ""}, pod) == {}  # join_pod (-e) zaten uygular


def test_moved_sidecar_port_is_followed(tmp_path, monkeypatch):
    pod = _start(_repo(tmp_path, "MONGODB_URL=\n"), monkeypatch, [], moved=True)
    try:
        assert sidecars.empty_mongo_url_env({"MONGODB_URL": ""}, pod) == {"MONGODB_URL": "mongodb://127.0.0.1:27022"}
    finally:
        sidecars.forget_pod(pod[0])


def test_forget_pod_clears_state(tmp_path, monkeypatch):
    pod = _start(_repo(tmp_path, "MONGODB_URL=\n"), monkeypatch, [])
    sidecars.forget_pod(pod[0])
    assert sidecars.empty_mongo_url_env({"MONGODB_URL": ""}, pod) == {}
