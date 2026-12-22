"""Fix #188: GitHub SSH submodule URLs are fetched over https (no SSH keys / host key on the trial machine)."""
import subprocess

from backend.services.repo_manager import clone_env


def _resolve(url, env, tmp_path):
    full = {**env, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(tmp_path / "none")}
    return subprocess.run(["git", "ls-remote", "--get-url", url], capture_output=True, text=True,
                          env=full, cwd=tmp_path, check=True).stdout.strip()


def test_scp_style_github_url_rewritten(tmp_path):
    assert _resolve("git@github.com:greyfont/metaflop-font-adjuster.git", clone_env({}), tmp_path) \
        == "https://github.com/greyfont/metaflop-font-adjuster.git"


def test_ssh_scheme_github_url_rewritten(tmp_path):
    assert _resolve("ssh://git@github.com/aozorabunko/aozorabunko.git", clone_env({}), tmp_path) \
        == "https://github.com/aozorabunko/aozorabunko.git"


def test_other_hosts_and_https_unchanged(tmp_path):
    env = clone_env({})
    for u in ("git@gitlab.com:a/b.git", "https://github.com/a/b.git", "https://example.org/a/b.git"):
        assert _resolve(u, env, tmp_path) == u


def test_existing_config_parameters_and_count_entries_preserved():
    base = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.autocrlf", "GIT_CONFIG_VALUE_0": "true",
            "GIT_CONFIG_PARAMETERS": "'user.name'='x'"}
    env = clone_env(base)
    assert env["GIT_CONFIG_PARAMETERS"].startswith("'user.name'='x' ")
    assert env["GIT_CONFIG_COUNT"] == "2" and env["GIT_CONFIG_VALUE_1"] == "false"
    assert "GIT_CONFIG_PARAMETERS" not in base or base["GIT_CONFIG_PARAMETERS"] == "'user.name'='x'"
