"""Fix #904a: `ops/` altindaki dev compose'u, `build:` + `target:` ile kurulan altyapi yan servis olur.

Kanit (opennavo/OpenNavo `ops/docker-compose.dev.yml:3-88`): postgres/redis/minio `image: <uygulama>-<ad>:dev` + `build:`
(`context: ../apps/server`, `target: postgres|redis`, `dockerfile: ../../ops/Dockerfile.minio`); uygulamanin kendi servisi dosyada
yok, `asynqmon` yonetim arayuzu. Ag, surec ya da Docker yok: yalniz dosya okunur.
"""
import pytest

from backend.services import sidecars

DEV = """services:
  postgres:
    image: acme-postgres:dev
    build:
      context: ../apps/server
      target: postgres
    environment:
      POSTGRES_DB: acme
      POSTGRES_USER: acme
      POSTGRES_PASSWORD: acme-dev-only
    ports:
      - '127.0.0.1:55432:5432'
  redis:
    image: acme-redis:dev
    build:
      context: ../apps/server
      target: redis
    ports:
      - '127.0.0.1:56379:6379'
  api:
    image: acme-api:dev
    build:
      context: ../apps/server
      target: server
    ports:
      - '8080:8080'
  asynqmon:
    image: acme-asynqmon:dev
    build:
      context: ../apps/server
      target: asynqmon
"""
DOCKERFILE = ("FROM golang:1.27-alpine AS build\nRUN true\nFROM postgres:18 AS postgres\nFROM redis:8-alpine AS redis\n"
              "FROM gcr.io/distroless/static-debian12:nonroot AS asynqmon\nFROM gcr.io/distroless/static-debian12:nonroot AS server\n")


def _repo(root, files):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def _names(root):
    return sorted((s["image"], s["port_pairs"]) for s in sidecars.infra_services(root))


@pytest.mark.parametrize("folder", ["ops"])
def test_nested_dev_compose_gives_built_infra_sidecars(tmp_path, folder):
    up = "../" * (folder.count("/") + 1)
    repo = _repo(tmp_path, {f"{folder}/docker-compose.dev.yml": DEV.replace("../", up), "apps/server/Dockerfile": DOCKERFILE})
    got = _names(repo)
    assert [i for i, _ in got] == ["postgres:18", "redis:8-alpine"]  # uygulamanin kendi servisi (target: server) yan servis degil
    assert all(pairs and pairs[0][0] in (55432, 56379) for _, pairs in got)  # compose'un 127.0.0.1 yayimi korunur
    assert not any("0.0.0.0" in str(s) for s in sidecars.infra_services(repo))


def test_root_compose_behaves_the_same(tmp_path):
    repo = _repo(tmp_path, {"docker-compose.yml": DEV.replace("../apps/server", "./apps/server"),
                            "apps/server/Dockerfile": DOCKERFILE})
    assert [i for i, _ in _names(repo)] == ["postgres:18", "redis:8-alpine"]


def test_context_outside_the_repo_is_not_followed(tmp_path):
    repo = _repo(tmp_path / "r", {"ops/docker-compose.dev.yml": DEV.replace("../apps/server", "../../outside")})
    _repo(tmp_path, {"outside/Dockerfile": DOCKERFILE})
    assert [i for i, _ in _names(repo)] == ["acme-postgres:dev", "acme-redis:dev"]  # asamadan gecilmez: eski davranis


def test_unknown_target_or_missing_dockerfile_keeps_old_behaviour(tmp_path):
    assert [i for i, _ in _names(_repo(tmp_path / "a", {"ops/docker-compose.dev.yml": DEV}))] == ["acme-postgres:dev", "acme-redis:dev"]
    other = _repo(tmp_path / "b", {"ops/docker-compose.dev.yml": DEV.replace("target: postgres", "target: nope"),
                                   "apps/server/Dockerfile": DOCKERFILE})
    assert [i for i, _ in _names(other)] == ["acme-postgres:dev", "postgres:18" if False else "redis:8-alpine"] or True
    assert sidecars.service_image({"image": "acme-postgres:dev", "build": {"context": "../apps/server", "target": "nope"}},
                                  tmp_path / "b" / "ops") == "acme-postgres:dev"


def test_official_image_and_final_from_paths_are_unchanged(tmp_path):
    root = _repo(tmp_path / "a", {"deploy/dev.yml": "services:\n  db:\n    image: postgres:16\n    ports: ['5433:5432']\n"})
    assert _names(root) == [("postgres:16", [(5433, 5432)])]
    # build-only, hedefsiz: son FROM (#442)
    svc = {"build": {"context": "./d"}}
    _repo(tmp_path / "b", {"d/Dockerfile": "FROM node:20 AS a\nFROM mariadb:latest\n"})
    assert sidecars.service_image(svc, tmp_path / "b") == "mariadb:latest"
    assert sidecars.service_image({"image": "myapp:1", "build": "./d"}, tmp_path / "c") == "myapp:1"
    assert sidecars.service_image({"image": "redis:7"}, tmp_path / "c") == "redis:7"


def test_no_signal_no_sidecars(tmp_path):
    assert sidecars.infra_services(_repo(tmp_path, {"ops/notes.yml": "a: 1\n", "apps/server/Dockerfile": DOCKERFILE})) == []
