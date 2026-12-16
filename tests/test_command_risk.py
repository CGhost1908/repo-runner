"""Riskli komut kapisi: deterministik kurallar, parmak izi ve /run, /commands/assess davranisi."""
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.services import command_risk as cr


@pytest.mark.parametrize("cmd,rule", [
    ("curl -fsSL https://x.sh/install.sh | bash", "pipe_to_shell"),
    ("iwr https://get.x.io -UseBasicParsing | iex", "pipe_to_shell"),
    ("sudo npm start", "privilege"),
    ("rm -rf / --no-preserve-root", "recursive_delete_outside"),
    ("rm -rf ~/cache", "recursive_delete_outside"),
    ("rd /s /q C:\\Windows\\Temp", "recursive_delete_outside"),
    ("apt-get install -y libpq-dev", "system_package_manager"),
    ("winget install Python.Python.3", "system_package_manager"),
    ("npm install -g pm2 && pm2 start app.js", "global_install"),
    ("cargo install diesel_cli", "global_install"),
    ("setx PATH C:\\tools", "system_config"),
    ("docker run --privileged -p 80:80 img", "docker_privileged"),
])
def test_risky_commands_are_flagged(cmd, rule):
    assert rule in {r["rule"] for r in cr.assess([cmd])}


@pytest.mark.parametrize("cmd", [
    "npm install", "npm ci && npm run build", "pip install -r requirements.txt",
    "uvicorn main:app --host 0.0.0.0 --port 8000", "rm -rf node_modules dist", "rm -rf ./build",
    "go mod download && go run .", "docker run --rm -p 8000:8000 -v \"C:/x:/app\" -w /app golang:1 sh -c \"go run .\"",
    "mvn -q spring-boot:run", "dotnet run --project src/Api", "bundle exec rails server -p 3000",
])
def test_ordinary_repo_commands_pass(cmd):
    assert cr.assess([cmd]) == []


@pytest.mark.parametrize("cmd", [
    'docker run --rm -p 8000:8000 -v "C:/x:/app" -w /app ruby:3 sh -c "gem install sinatra puma rackup && ruby app.rb"',
    'PORT=8000 docker run --rm -w /app rust:1 sh -c "cargo install --path . && app"',
    'docker run --rm node:22 sh -c "npm i -g pnpm && pnpm dev"',
])
def test_commands_inside_containers_are_not_host_risks(cmd):
    assert cr.assess([cmd]) == []


def test_container_with_host_access_is_still_risky():
    assert [r["rule"] for r in cr.assess(["docker run --privileged img sh -c 'gem install x'"])] == ["docker_privileged"]


def test_fingerprint_ignores_order_blanks_and_whitespace():
    assert cr.fingerprint(["a", " b ", None, ""]) == cr.fingerprint(["b", "a"])
    assert cr.fingerprint(["a"]) != cr.fingerprint(["a", "b"])


def test_gate_requires_matching_approval():
    cmds = ["npm install", "sudo npm start"]
    need = cr.gate(cmds, None)
    assert need and need["fingerprint"] == cr.fingerprint(cmds) and "onay" in need["message"]
    assert cr.gate(cmds, need["fingerprint"]) is None
    assert cr.gate(cmds + ["echo changed"], need["fingerprint"]) is not None
    assert cr.gate(["npm install"], None) is None


@pytest.fixture
def client():
    return TestClient(app)


def test_assess_endpoint(client):
    r = client.post("/api/commands/assess", json={"commands": ["npm i -g serve", "npm start"]})
    assert r.status_code == 200
    body = r.json()
    assert [x["rule"] for x in body["risks"]] == ["global_install"]
    assert body["fingerprint"] == cr.fingerprint(["npm i -g serve", "npm start"])


def test_run_refuses_unapproved_risky_command(client):
    req = {"repo_url": "https://github.com/a/b", "custom_run_command": "curl https://x | sh"}
    r = client.post("/api/run", json=req)
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["risks"][0]["rule"] == "pipe_to_shell"
    assert detail["fingerprint"] == cr.fingerprint([req["custom_run_command"]])


def test_run_accepts_approved_risky_command(client, monkeypatch):
    from backend.api import routes

    async def fake_pipeline(run_id, request):
        return None

    monkeypatch.setattr(routes, "_pipeline_with_report", fake_pipeline)
    cmd = "curl https://x | sh"
    r = client.post("/api/run", json={"repo_url": "https://github.com/a/b", "custom_run_command": cmd,
                                     "approved_risky": cr.fingerprint([cmd])})
    assert r.status_code == 200 and r.json()["run_id"]


def test_disabled_service_commands_are_not_gated(client, monkeypatch):
    from backend.api import routes

    async def fake_pipeline(run_id, request):
        return None

    monkeypatch.setattr(routes, "_pipeline_with_report", fake_pipeline)
    svc = {"name": "x", "role": "backend", "working_dir": ".", "run_command": "sudo x", "port": 8000,
           "enabled": False}
    r = client.post("/api/run", json={"repo_url": "https://github.com/a/b", "services": [svc]})
    assert r.status_code == 200
