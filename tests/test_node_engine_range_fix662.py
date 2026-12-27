"""Fix #662: yarn'in reddettigi aralik kapsayicinin Node surumunu belirler (exa-studio/ApiVault 9ba21b4.log:1323, 2097)."""
import pytest

from backend.services import node_engine_range as ner
from backend.services import node_pm, windows_container as wc

RANGE = "^14.16.0 || ^16.10.0 || ^17.0.0 || ^18.0.0 || ^19.0.0"
LOG = f'error nypm@0.2.0: The engine "node" is incompatible with this module. Expected version "{RANGE}". Got "24.19.0"'
ESM = ("[FRONTEND :5173]  ERROR  [worker reload] [worker init] Only URLs with a scheme in: file, data, and node are supported by the "
       "default ESM loader. On Windows, absolute paths must be valid file:// URLs. Received protocol 'c:'")
LOCK = '# yarn lockfile v1\n\n\nnypm@^0.2.0:\n  version "0.2.0"\n  resolved "https://registry.yarnpkg.com/nypm"\n'


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda name: "docker")
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda tag: True)
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "package.json").write_text('{"scripts": {"dev": "nuxt dev"}}', encoding="utf-8")
    (tmp_path / "frontend" / "yarn.lock").write_text(LOCK, encoding="utf-8")
    return tmp_path


def _plan(repo, logs):
    svc = {"id": "frontend", "port": 5173, "framework": "node", "working_dir": "frontend",
           "install_command": "yarn install", "run_command": "yarn run dev --port 5173"}
    return wc.plan_service_retry({"logs": logs}, [ESM], svc, repo)[0]["run_command"]


def test_retry_uses_the_highest_lts_the_dependency_accepts(repo):
    cmd = _plan(repo, [LOG, ESM])
    assert " node:18 sh -c " in cmd and "yarn install --ignore-engines" in cmd
    assert cmd.index("yarn install 2>&1") < cmd.index("--ignore-engines") and cmd.count('"') == 4


def test_without_a_rejection_the_native_major_stays(repo):
    assert " node:24 sh -c " in _plan(repo, [ESM])


def test_rejection_of_another_service_is_ignored(repo):
    assert " node:24 sh -c " in _plan(repo, [LOG.replace("nypm@0.2.0", "other@1.0.0"), ESM])


def test_declared_version_of_the_repo_wins(repo):
    (repo / "frontend" / ".nvmrc").write_text("20\n", encoding="utf-8")
    assert " node:20 sh -c " in _plan(repo, [LOG, ESM])


@pytest.mark.parametrize("spec, major, ok", [
    (RANGE, 18, True), (RANGE, 24, False), (">=14 <20", 18, True), (">=14 <20", 20, False), (">= 18", 24, True), ("18.x", 18, True),
    ("<=18", 18, True), ("<18", 18, False), (">18", 18, False), ("~16.2", 16, False), ("*", 24, True), ("14 - 18", 16, False),
    ("lts/*", 18, False),
])
def test_ranges(spec, major, ok):
    assert ner.allows(spec, major) is ok


def test_no_common_version_keeps_the_image(repo):
    both = LOG + "\n" + LOG.replace(RANGE, ">=22")
    assert ner.container_major([both], repo / "frontend", 24) == 24


def test_only_yarn_v1_install_is_wrapped(repo, tmp_path):
    assert ner.container_install("npm install", repo / "frontend") == "npm install"
    assert ner.container_install("yarn install", tmp_path) == "yarn install"
    assert ner.container_install("yarn", repo / "frontend").endswith("yarn install --ignore-engines))")
