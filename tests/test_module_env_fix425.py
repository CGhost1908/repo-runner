"""Fix #425: modulun varsayilansiz `${AD}` degerleri deponun `<modul>.env` ornegi ve yanindaki compose'tan gelir (terrakube)."""
import pytest

from backend.services import module_env, polyglot, sidecars
from backend.services.detector import StackDetector
from tests.test_maven_modules_fix421 import _app, _pom, _w

PROPS = """io.terrakube.api.plugin.datasource.type=${ApiDataSourceType}
io.terrakube.api.plugin.datasource.databasePort=${DatasourcePort:5432}
io.terrakube.token.pat=${PatSecret}
io.terrakube.api.redis.hostname=${TerrakubeRedisHostname}
io.terrakube.api.redis.password=${TerrakubeRedisPassword:}
"""
API_ENV = """ApiDataSourceType=H2
PatSecret=ejZRSFgheUBOZXAyUURUITUzdmdINDNeUGpSWHlDM1g=
CustomTerraformReleasesUrl="https://releases.hashicorp.com/terraform/index.json"
Bad=$(id) ; x
TerrakubeRedisHostname=redis-service
TerrakubeRedisPassword=password123456
#TERRAKUBE_ADMIN_GROUP=CUSTOM
"""
COMPOSE = """services:
  terrakube-api:
    image: azbuilder/api-server:2.17.0
    env_file: [api.env]
  redis-service:
    image: valkey/valkey:8-alpine
    command: [valkey-server, --requirepass, password123456]
    ports: ['6379:6379']
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda t: "docker" if t == "docker" else None)
    _w(tmp_path, "pom.xml", _pom(("api", "registry")))
    _app(tmp_path, "api")
    _app(tmp_path, "registry")
    _w(tmp_path, "api/src/main/resources/application.properties", PROPS)
    _w(tmp_path, "telemetry-compose/api.env", API_ENV)
    _w(tmp_path, "telemetry-compose/docker-compose.yaml", COMPOSE)
    _w(tmp_path, "docker-compose/docker-compose.yml", COMPOSE)  # yaninda <modul>.env yok: secilmez
    return tmp_path


def test_sample_values_reach_the_container(repo):
    stack = StackDetector().analyze(repo, 8301)
    run = stack.run_command
    assert "-e ApiDataSourceType=H2 " in run and "-e TerrakubeRedisHostname=redis-service " in run
    assert "-e CustomTerraformReleasesUrl=https://releases.hashicorp.com/terraform/index.json " in run
    assert "$(id)" not in run and "TERRAKUBE_ADMIN_GROUP" not in run
    assert run.index("-e PatSecret=") < run.index("sh -c")
    assert any("Fix #425" in d and "telemetry-compose/api.env" in d for d in stack.detected_files)


def test_redis_of_that_compose_becomes_a_sidecar(repo):
    services = sidecars.infra_services(repo)
    assert [s["name"] for s in services] == ["redis-service"]
    assert services[0]["command"][-1] == "password123456"


def test_two_candidate_files_or_no_required_names_change_nothing(repo):
    _w(repo, "deploy/api.env", API_ENV)
    assert module_env.module_env(repo, "api") == ((), "")
    (repo / "deploy/api.env").unlink()
    _w(repo, "api/src/main/resources/application.properties", "a=${ApiDataSourceType:H2}\n")
    assert module_env.module_env(repo, "api") == ((), "")


def test_repo_without_maven_modules_keeps_its_compose_choice(tmp_path):
    _w(tmp_path, "stack/api.env", API_ENV)
    _w(tmp_path, "stack/docker-compose.yml", COMPOSE)
    assert module_env.module_compose(tmp_path) is None and sidecars.infra_services(tmp_path) == []
