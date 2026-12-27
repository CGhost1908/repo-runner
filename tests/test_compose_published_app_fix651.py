"""Fix #651: uretilmis dosyayi gomen Rust kaynagi yerine compose'un yayimli imaji (mCaptcha/mCaptcha e7d2f80)."""
import shlex

import pytest

from backend.services import compose_published_app as cp
from backend.services import detector, sidecars

COMPOSE = """services:
  mcaptcha:
    image: mcaptcha/mcaptcha:latest
    ports:
      - 7000:7000
    env_file:
      - .env.docker-compose
    depends_on:
      - mcaptcha_postgres
      - mcaptcha_redis
  mcaptcha_postgres:
    image: postgres:18.0
    volumes:
      - mcaptcha-data:/var/lib/postgresql
    environment:
      POSTGRES_PASSWORD: password # change password
  mcaptcha_redis:
    image: mcaptcha/cache:latest
volumes:
  mcaptcha-data:
"""
ENV = ("DATABASE_URL=postgres://postgres:password@mcaptcha_postgres:5432/postgres\nMCAPTCHA_redis_URL=redis://mcaptcha_redis\n"
       "PORT=7000\nMCAPTCHA__server_IP= 0.0.0.0\nMCAPTCHA_captcha_SALT=pleasereplacethiswithrandomstring # PLEASE SET RANDOM STRING.\n")
CARGO = '[package]\nname = "mcaptcha"\nversion = "0.1.0"\nedition = "2021"\n[dependencies]\nactix-web = "4"\n'
DOCS = 'const OPEN_API_SPEC: &str = include_str!("../docs/openapi/dist/openapi.yaml");\nfn main() {}\n'


def _repo(root, **files):
    base = {"docker-compose.yml": COMPOSE, ".env.docker-compose": ENV, "Cargo.toml": CARGO, "src/main.rs": DOCS, "build.rs": "fn main() {}"}
    for name, text in {**base, **files}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


@pytest.fixture(autouse=True)
def _docker(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda t, *a, **k: t if t in ("docker", "cargo") else None)


def test_detector_runs_the_published_image_with_its_companions(tmp_path):
    repo = _repo(tmp_path)
    info = detector.StackDetector().analyze(repo, 8308)
    cmd = shlex.split(info.run_command)
    assert info.framework == "dockerfile" and info.install_command is None and cmd[-1] == "mcaptcha/mcaptcha:latest"
    assert "8308:7000" in cmd and "MCAPTCHA__server_IP=0.0.0.0" in cmd
    assert "MCAPTCHA_captcha_SALT=pleasereplacethiswithrandomstring" in cmd  # satir sonu yorumu degere karismaz
    assert any("bu klasördeki kod değil" in note for note in info.detected_files)
    infra = sidecars.infra_services(repo)
    [redis] = cp.companions(cmd, repo, infra)
    assert [s["name"] for s in infra] == ["mcaptcha_postgres"]
    assert redis["name"] == "mcaptcha_redis" and redis["image"] == "mcaptcha/cache:latest" and redis["port_pairs"] == [(6379, 6379)]
    assert cp.companions(["docker", "run", "--rm", "rr_mcaptcha"], repo, infra) == []


@pytest.mark.parametrize("files", [
    {"docs/openapi/dist/openapi.yaml": "openapi: 3\n"},
    {"src/main.rs": '#[cfg(feature = "docs")]\n' + DOCS},
    {"build.rs": 'fn main() { write("openapi.yaml"); }'},
    {"docker-compose.yml": COMPOSE.replace("mcaptcha/mcaptcha:latest", "baska/uygulama:latest")},
    {"docker-compose.yml": COMPOSE.replace("    ports:\n", "    volumes: ['/var/run/docker.sock:/var/run/docker.sock']\n    ports:\n")},
    {"docker-compose.yml": COMPOSE.replace("    ports:\n", "    privileged: true\n    ports:\n")},
], ids=["dosya-var", "kosullu", "build-rs-uretiyor", "baska-proje", "docker-sock", "privileged"])
def test_source_build_is_kept(tmp_path, files):
    assert cp.plan(_repo(tmp_path, **files), 8308) is None


def test_companion_that_reaches_the_host_is_not_started(tmp_path):
    repo = _repo(tmp_path, **{"docker-compose.yml": COMPOSE.replace("mcaptcha/cache:latest", "mcaptcha/cache:latest\n    volumes: ['~/x:/data']")})
    assert cp.companions(["docker", "run", "mcaptcha/mcaptcha:latest"], repo, []) and all(
        s["name"] != "mcaptcha_redis" for s in cp.companions(["docker", "run", "mcaptcha/mcaptcha:latest"], repo, []))


def test_companions_are_started_with_the_app(tmp_path, monkeypatch):
    """Akis bagli mi: `_start_sidecars_if_needed` ek servisi pod'a verir."""
    import asyncio
    from backend.api import routes
    repo, pods = _repo(tmp_path), []
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(routes.sidecars, "start_pod", lambda d, infra, ports, log: pods.append([s["name"] for s in infra]) or ["pod"])
    monkeypatch.setattr(routes.process_runner, "release_previous", lambda k: None)
    monkeypatch.setattr(routes.process_runner, "track_containers", lambda k, n: None)
    cmd = shlex.split(cp.plan(repo, 8308).run)
    asyncio.run(routes._start_sidecars_if_needed(cmd, "r", repo, repo, lambda m: None))
    assert pods == [["mcaptcha_postgres", "mcaptcha_redis"]]
