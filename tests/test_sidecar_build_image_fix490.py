"""Fix #490: compose'un yerelde derledigi veritabani imaji (`build:` + `image: ad:local`) derlenir; olmazsa taban imaji kullanilir."""
from types import SimpleNamespace

from backend.services import sidecars

# palavido-dev/gratis-gis infra/docker-compose.yml
COMPOSE = '''services:
  postgres:
    build:
      context: .
      dockerfile: postgres/Dockerfile
    image: gratis-gis-postgres:local
    environment: {POSTGRES_PASSWORD: devpassword}
    ports: ["127.0.0.1:5432:5432"]
'''


def _repo(tmp_path, compose=COMPOSE, dockerfile="FROM postgis/postgis:17-3.7\nRUN apt-get update\n"):
    (tmp_path / "infra" / "postgres").mkdir(parents=True)
    (tmp_path / "infra" / "docker-compose.yml").write_text(compose, encoding="utf-8")
    (tmp_path / "infra" / "postgres" / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    return tmp_path


def _start(monkeypatch, repo, build_rc):
    calls = []

    def fake(args, timeout=0):
        calls.append(args)
        return SimpleNamespace(returncode=build_rc if args[0] == "build" else 0, stdout="", stderr="")

    monkeypatch.setattr(sidecars, "_docker", fake)
    monkeypatch.setattr(sidecars, "_RESERVED_HOST_PORTS", set())
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda *a: True)
    logs = []
    sidecars.start_pod(repo, sidecars.infra_services(repo), [(8080, 8080)], logs.append)
    return calls, logs


def test_image_is_built_from_the_repo_dockerfile(monkeypatch, tmp_path):
    repo = _repo(tmp_path)
    calls, _ = _start(monkeypatch, repo, 0)
    build = next(c for c in calls if c[0] == "build")
    tag = build[build.index("-t") + 1]
    assert build[-1] == str((repo / "infra").resolve()) and build[build.index("-f") + 1].endswith("Dockerfile")
    assert tag.startswith("rr_") and any(c[0] == "run" and tag in c for c in calls)


def test_failed_build_falls_back_to_the_base_image(monkeypatch, tmp_path):
    calls, logs = _start(monkeypatch, _repo(tmp_path), 1)
    assert any(c[0] == "run" and "postgis/postgis:17-3.7" in c for c in calls)
    assert any("postgis/postgis:17-3.7" in line for line in logs)


def test_official_counterpart_rule_234_is_unchanged(tmp_path):
    repo = _repo(tmp_path, COMPOSE.replace("gratis-gis-postgres:local", "mariadb-pv:10"))
    (svc,) = sidecars.infra_services(repo)
    assert svc["image"] == "mariadb:10" and "build" not in svc


def test_published_image_or_outside_context_is_not_built(tmp_path):
    repo = _repo(tmp_path, COMPOSE.replace("image: gratis-gis-postgres:local", "image: ghcr.io/x/my-postgres:1"))
    assert "build" not in sidecars.infra_services(repo)[0]
    (repo / "infra" / "docker-compose.yml").write_text(COMPOSE.replace("context: .", "context: ../.."), encoding="utf-8")
    assert "build" not in sidecars.infra_services(repo)[0]


def test_dockerfile_with_a_non_database_base_is_not_built(tmp_path):
    assert "build" not in sidecars.infra_services(_repo(tmp_path, dockerfile="FROM ubuntu:24.04\n"))[0]
