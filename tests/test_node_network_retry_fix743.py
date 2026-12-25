"""Fix #743: gecici ag kesintisinde node kurulumu bir kez yeniden denenir."""
import pytest

from backend.services.env_manager import EnvManager
from backend.services.node_network_retry import retry_tokens

ESTELA = """info There appears to be trouble with your network connection. Retrying...
error Error: https://registry.npmjs.org/date-fns/-/date-fns-2.29.3.tgz: ESOCKETTIMEDOUT
    at ClientRequest.<anonymous> (yarn/1.22.22/lib/cli.js:142037:19)"""


def test_yarn_v1_timeout_gets_a_longer_limit():
    assert retry_tokens(["yarn", "install"], ESTELA) == ["yarn", "install", "--network-timeout", "300000"]


@pytest.mark.parametrize("tokens,output", [
    (["npm", "install"], "npm error code ETIMEDOUT\nnpm error network request failed"),
    (["pnpm", "install"], " ERR_PNPM_META_FETCH_FAIL  GET https://registry.npmjs.org/x: request failed, reason: read ECONNRESET"),
])
def test_other_managers_repeat_the_same_command(tokens, output):
    assert retry_tokens(tokens, output) == tokens


@pytest.mark.parametrize("output", [
    "npm warn network ETIMEDOUT, will retry",
    "npm error code ENOTFOUND",
    "error Command failed with exit code 1.",
])
def test_warnings_and_other_errors_do_not_retry(output):
    assert retry_tokens(["npm", "install"], output) is None


def test_install_chain_uses_the_rule(tmp_path):
    lines = []
    got = EnvManager()._node_install_retry_tokens(["yarn", "install"], tmp_path, ESTELA, lines.append)
    assert got[-2:] == ["--network-timeout", "300000"] and "Fix #743" in lines[0]
