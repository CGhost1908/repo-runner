"""Fix #426: Maven bagimliliklari yalniz alt modulden uretiliyorsa deponun kendi Makefile hedefi once calisir (geoserver-cloud)."""
import pytest

from backend.services import maven_build, polyglot
from tests.test_maven_modules_fix421 import _app, _pom, _w

GITMODULES = '[submodule "geoserver"]\n\tpath = geoserver_submodule/geoserver\n\turl = https://github.com/camptocamp/geoserver.git\n'
# geoserver/geoserver-cloud Makefile satirlari
MAKEFILE = """.PHONY: all
all: deps install test build-image ## Full build

GEOSERVER_SUBMODULE = geoserver_submodule/geoserver
GEOSERVER_BUILD_FLAGS = --batch-mode -DskipTests -ntp -fae -T1C

.PHONY: deps
deps: deps-core deps-extensions ## Build the customized GeoServer from the submodule into the local repo

.PHONY: deps-sync
deps-sync: ## Move the submodule
\tgit -C $(GEOSERVER_SUBMODULE) fetch --depth 1 origin

.PHONY: deps-core
deps-core:
\t./mvnw install -f $(GEOSERVER_SUBMODULE)/src/pom.xml $(GEOSERVER_BUILD_FLAGS)

.PHONY: deps-extensions
deps-extensions:
\t./mvnw install -f $(GEOSERVER_SUBMODULE)/src/extension/pom.xml -Prelease $(GEOSERVER_BUILD_FLAGS)
"""


@pytest.fixture
def repo(tmp_path):
    _w(tmp_path, "pom.xml", _pom(("geoserver",)))
    _app(tmp_path, "geoserver")
    _w(tmp_path, ".gitmodules", GITMODULES)
    _w(tmp_path, "Makefile", MAKEFILE)
    _w(tmp_path, "geoserver_submodule/geoserver/src/pom.xml", "<project/>")
    return tmp_path


def test_submodule_artifacts_are_installed_first(repo):
    plan = polyglot._plan(repo, 8301)
    assert "&& make deps" in plan["docker_pre"] and "Fix #426" in plan["note"]
    assert '"' not in plan["docker_pre"] and "$" not in plan["docker_pre"]


def test_single_install_target_is_used_directly(repo):
    _w(repo, "Makefile", "lib:\n\tmvn -q install -f geoserver_submodule/geoserver/pom.xml\n")
    assert maven_build.submodule_target(repo) == "lib"


@pytest.mark.parametrize("path,text", [
    (".gitmodules", ""),
    ("Makefile", "deps:\n\t./mvnw install\n"),
    ("Makefile", "a:\n\tmvn install -f geoserver_submodule/geoserver/a\nb:\n\tmvn install -f geoserver_submodule/geoserver/b\n"),
])
def test_unclear_repos_are_unchanged(repo, path, text):
    _w(repo, path, text)
    assert maven_build.submodule_target(repo) is None and "docker_pre" not in polyglot._plan(repo, 8301)
