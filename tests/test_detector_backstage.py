import json

from backend.services.detector import StackDetector


def _repo(tmp_path, marker="json", scripts=None, config=None, lock="yarn.lock"):
    root = {"name": "root", "private": True, "workspaces": ["packages/*"], "scripts": scripts or {"start": "x"}}
    app = {"name": "app"}
    if marker == "json":
        (tmp_path / "backstage.json").write_text('{"version": "1.0.0"}', encoding="utf-8")
    else:
        app["devDependencies"] = {"@backstage/cli": "^0.26.0"}
    (tmp_path / "package.json").write_text(json.dumps(root), encoding="utf-8")
    (tmp_path / "packages" / "app").mkdir(parents=True)
    (tmp_path / "packages" / "app" / "package.json").write_text(json.dumps(app), encoding="utf-8")
    if lock:
        (tmp_path / lock).write_text("", encoding="utf-8")
    if config is not None:
        (tmp_path / "app-config.yaml").write_text(config, encoding="utf-8")
    return tmp_path


CFG = """app:
  title: Test
  baseUrl: http://localhost:3001
backend:
  baseUrl: http://localhost:9999
  listen:
    port: 7008
"""


def test_detect_via_backstage_json(tmp_path):
    info = StackDetector().analyze(_repo(tmp_path, "json"))
    assert info.framework == "backstage"


def test_detect_via_cli_dependency_only(tmp_path):
    info = StackDetector().analyze(_repo(tmp_path, "dep"))
    assert info.framework == "backstage"


def test_ports_from_app_config(tmp_path):
    info = StackDetector().analyze(_repo(tmp_path, config=CFG))
    svc = info.services[0]
    assert svc["port"] == 3001
    assert svc["extra_ports"] == {"backend": 7008}


def test_backend_port_falls_back_to_base_url(tmp_path):
    cfg = "app:\n  baseUrl: http://localhost:3000\nbackend:\n  baseUrl: http://localhost:7100\n"
    info = StackDetector().analyze(_repo(tmp_path, config=cfg))
    assert info.services[0]["extra_ports"] == {"backend": 7100}


def test_default_ports_without_config(tmp_path):
    info = StackDetector().analyze(_repo(tmp_path))
    assert info.services[0]["port"] == 3000
    assert info.services[0]["extra_ports"] == {"backend": 7007}


def test_command_has_no_port_flags_and_follows_scripts(tmp_path):
    info = StackDetector().analyze(_repo(tmp_path, scripts={"start": "x", "dev": "y"}, config=CFG))
    assert info.run_command == "yarn start"
    assert "--port" not in info.run_command and "PORT=" not in info.run_command
    other = tmp_path / "o"
    other.mkdir()
    info2 = StackDetector().analyze(_repo(other, scripts={"dev": "y"}))
    assert info2.run_command == "yarn dev"
    assert "--port" not in info2.run_command and "PORT=" not in info2.run_command


def test_plain_vite_project_unchanged(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({
        "name": "v", "scripts": {"dev": "vite"}, "devDependencies": {"vite": "^5.0.0"}}), encoding="utf-8")
    info = StackDetector().analyze(tmp_path, port=5173)
    assert info.framework != "backstage"
    assert info.framework == "node"
    assert info.run_command == "npm run dev -- --host 0.0.0.0 --port 5173"
    assert (info.services[0]["framework"], info.services[0]["port"]) == ("vite", 5173)
