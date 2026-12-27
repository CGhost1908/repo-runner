"""Fix #66: README curl/wget orneginden saglik portu (frugalos `curl http://localhost:3000/...`)."""
import shutil

import pytest

from backend.services import polyglot
from backend.services.readme_args import readme_health_port

FRUGALOS_LIKE = """# frugalos

Server example:

```console
$ frugalos create --id example --data-dir example/
$ frugalos start --data-dir example/ &

$ DEVICE_JSON='{"device":{"file":{"id":"file0","server":"example","filepath":"example/file0.lusf"}}}'
$ curl -XPUT -d "$DEVICE_JSON" http://localhost:3000/v1/devices/file0
{"file":{"id":"file0"}}%

$ curl -XPUT -d 'your_object_data' http://localhost:3000/v1/buckets/bucket0/objects/your_object_id
$ curl http://localhost:3000/v1/buckets/bucket0/objects/your_object_id
```
"""


def _fenced(*lines: str) -> str:
    return "```sh\n" + "\n".join(lines) + "\n```\n"


def test_frugalos_like_curl_examples_give_3000():
    assert readme_health_port(FRUGALOS_LIKE) == 3000


def test_repeated_same_port_returns_it():
    text = _fenced("curl http://127.0.0.1:8088/health", "wget http://127.0.0.1:8088/x", "curl localhost:8088/y")
    assert readme_health_port(text) == 8088


def test_two_distinct_ports_is_ambiguous():
    assert readme_health_port(_fenced("curl http://localhost:3000/a", "curl http://localhost:4000/b")) is None


@pytest.mark.parametrize("port", [3306, 5432, 6379, 9200, 27017, 11211, 5672])
def test_infra_ports_are_dropped(port):
    assert readme_health_port(_fenced(f"curl http://localhost:{port}/")) is None


def test_infra_port_does_not_hide_app_port():
    assert readme_health_port(_fenced("curl http://localhost:9200/_cat", "curl http://0.0.0.0:7000/ping")) == 7000


def test_url_in_prose_outside_fence_is_ignored():
    text = "Then curl http://localhost:3000/health to check.\n\n    curl http://localhost:3000/x\n"
    assert readme_health_port(text) is None


@pytest.mark.parametrize("port", [80, 1023, 99999])
def test_out_of_range_ports_are_ignored(port):
    assert readme_health_port(_fenced(f"curl http://localhost:{port}/")) is None


@pytest.mark.parametrize("text", [None, "", "no code here", _fenced("echo http://localhost:3000/")])
def test_empty_none_or_non_curl_lines(text):
    assert readme_health_port(text) is None


def test_non_local_host_is_ignored():
    assert readme_health_port(_fenced("curl http://example.com:3000/")) is None


def _cargo_repo(tmp_path, readme: str):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "frugalos"\nversion = "0.1.0"\n', encoding="utf-8")
    (tmp_path / "README.md").write_text(readme, encoding="utf-8")
    return tmp_path


def _docker_only(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "/usr/bin/docker" if name == "docker" else None)


def test_frugalos_like_container_plan_uses_readme_port(tmp_path, monkeypatch):
    repo = _cargo_repo(tmp_path, FRUGALOS_LIKE)
    _docker_only(monkeypatch)
    info = polyglot.analyze_polyglot(repo, 8161, ["Cargo.toml"], [])
    assert info.framework == "rust_docker"
    assert "-p 8161:3000 -e PORT=3000" in info.run_command
    assert info.services[0]["port"] == 8161  # health check stays on the host port
    assert "README sağlık portu: 3000 (curl örneğinden)" in info.detected_files


def test_command_with_port_flag_is_unchanged(tmp_path, monkeypatch):
    readme = _fenced("$ frugalos serve --port 9000", "$ curl http://localhost:3000/health")
    repo = _cargo_repo(tmp_path, readme)
    _docker_only(monkeypatch)
    info = polyglot.analyze_polyglot(repo, 8161, ["Cargo.toml"], [])
    assert "--port 8161" in info.run_command
    assert "-p 8161:8161 -e PORT=8161" in info.run_command
    assert not any("sağlık portu" in f for f in info.detected_files)


def test_no_readme_command_means_no_override(tmp_path, monkeypatch):
    repo = _cargo_repo(tmp_path, _fenced("$ curl http://localhost:3000/health"))
    _docker_only(monkeypatch)
    info = polyglot.analyze_polyglot(repo, 8161, ["Cargo.toml"], [])
    assert "PORT=3000" not in info.run_command
    assert not any("sağlık portu" in f for f in info.detected_files)
