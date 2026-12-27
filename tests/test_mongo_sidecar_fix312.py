"""Fix #312: yerel MongoDB bekleyen Node uygulamasina (compose mongo kurmuyorsa) atilabilir `mongo` yan servisi."""
import json

from backend.services import mongo_sidecar, sidecars


def _app(root, deps=("mongoose",), files=None):
    (root / "package.json").write_text(json.dumps({"dependencies": {d: "1" for d in deps}}), encoding="utf-8")
    for rel, text in (files or {}).items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")


SETTINGS = '{"connect": "mongodb://dev:pw1@localhost/appdb", "limiter": "mongodb://dev:pw1@localhost:27017"}'


def test_config_localhost_uri_gets_mongo_sidecar_with_config_user(tmp_path):
    _app(tmp_path, files={"models/settings.json": SETTINGS})
    infra = sidecars.infra_services(tmp_path)
    assert [(s["name"], s["image"], s["port_pairs"]) for s in infra] == [("mongo", "mongo:6", [(27017, 27017)])]
    script = infra[0]["command"][2]
    assert infra[0]["command"][:2] == ["sh", "-c"] and "createUser({user:'dev',pwd:'pw1'" in script
    assert "getSiblingDB('appdb')" in script and "exec mongod --bind_ip_all --port 27017" in script
    assert infra[0]["app_env"] == {}  # yapilandirma dosyasi degistirilmez, ortam degiskeni uydurulmaz


def test_dotenv_key_is_rewritten_to_pod_address(tmp_path):
    _app(tmp_path, deps=("mongodb",), files={".env.example": "MONGO_URI=mongodb://localhost:27099/shop\nMONGODB_URL=\n"})
    (svc,) = sidecars.infra_services(tmp_path)
    assert svc["port_pairs"] == [(27099, 27099)] and svc["command"] == []
    assert svc["app_env"] == {"MONGO_URI": "mongodb://127.0.0.1:27099/shop", "MONGODB_URL": "mongodb://127.0.0.1:27099"}


def test_join_pod_passes_env_without_overriding_explicit_ones(tmp_path):
    _app(tmp_path, files={".env.example": "MONGO_URI=mongodb://127.0.0.1/x\n"})
    infra = sidecars.infra_services(tmp_path)
    out = sidecars.join_pod(["docker", "run", "-e", "MONGO_URI=mine", "img", "x"], tmp_path, infra)
    assert "MONGO_URI=mine" in out and "MONGO_URI=mongodb://127.0.0.1:27017/x" not in out
    out = sidecars.join_pod(["docker", "run", "img", "x"], tmp_path, infra)
    assert "MONGO_URI=mongodb://127.0.0.1:27017/x" in out


def test_ports_are_loopback_only_and_conflict_free(monkeypatch, tmp_path):
    _app(tmp_path, files={".env.example": "MONGO_URI=mongodb://localhost/x\n"})
    infra = sidecars.infra_services(tmp_path)
    calls = []
    monkeypatch.setattr(sidecars, "_assign_host_ports", lambda wanted, force_new, log: {h: h + 1 for h, _ in wanted})
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda *a, **k: True)
    monkeypatch.setattr(sidecars, "_docker", lambda args, timeout=0: calls.append(args) or type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})())
    sidecars.start_pod(tmp_path, infra, [])
    pod_run = next(a for a in calls if a[:1] == ["run"] and "sleep" in a)
    assert "127.0.0.1:27018:27017" in pod_run and not any(p.startswith("0.0.0.0") for p in pod_run)


def test_no_mongo_signal_changes_nothing(tmp_path):
    _app(tmp_path, deps=("express",), files={"config.json": '{"u": "mongodb://localhost/x"}'})
    assert mongo_sidecar.service(tmp_path) is None and sidecars.infra_services(tmp_path) == []
    (tmp_path / "config.json").unlink()
    _app(tmp_path, files={"README.md": "mongodb://localhost/x"})  # driver var, yapilandirma yok
    assert sidecars.infra_services(tmp_path) == []
    (tmp_path / "package.json").unlink()
    assert sidecars.infra_services(tmp_path) == []


def test_remote_atlas_uri_is_external_and_untouched(tmp_path):
    _app(tmp_path, files={".env": "MONGO_URI=mongodb+srv://u:p@cluster0.example.net/db\n"})
    assert sidecars.infra_services(tmp_path) == []
    _app(tmp_path, files={".env": "MONGO_URI=mongodb://u:p@db.example.net:27017/x\n"})
    assert sidecars.infra_services(tmp_path) == []
    _app(tmp_path, files={".env": "MONGO_URI=\n", "config/default.json": '{"a": "mongodb://localhost/x", "b": "mongodb://h1:1,h2:2/x"}'})
    assert sidecars.infra_services(tmp_path) == []


def test_compose_mongo_wins_no_duplicate(tmp_path):
    _app(tmp_path, files={"models/settings.json": SETTINGS})
    (tmp_path / "docker-compose.yml").write_text("services:\n  db:\n    image: mongo:5\n", encoding="utf-8")
    assert [s["image"] for s in sidecars.infra_services(tmp_path)] == ["mongo:5"]


def test_unsafe_credentials_are_not_embedded(tmp_path):
    _app(tmp_path, files={"models/settings.json": '{"c": "mongodb://dev:p$w@localhost/x"}'})
    (svc,) = sidecars.infra_services(tmp_path)
    assert svc["command"] == []
