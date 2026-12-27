"""Fix #913: imaj derlemesi gecici ag kesintisiyle duserse bir kez yinelenir (paypal-examples/v6-web-sdk-sample-integration)."""
import pytest

from backend.services.docker_build_retry import network_cut
from backend.services.env_manager import EnvManager


def _log(*step):
    return ["#12 9.1 npm warn network ETIMEDOUT, will retry", "#16 ERROR: process did not complete successfully: exit code: 1",
            "------", " > [build  8/22] RUN npm install --include=dev:", *step, "------", "Dockerfile:29", "--------------------",
            "  29 | >>> RUN npm install --include=dev", "--------------------", "ERROR: failed to build: failed to solve"]


IDLE = _log("1044.5 npm error code EIDLETIMEOUT", "1044.5 npm error Idle timeout reached for host `registry.npmjs.org:443`")


def test_cut_in_the_failed_step_is_found():
    assert "EIDLETIMEOUT" in network_cut(IDLE)
    assert network_cut(_log("3.1 curl: (56) Recv failure: Connection reset by peer"))


@pytest.mark.parametrize("line", [
    "2.0 npm error 404 Not Found - GET https://registry.npmjs.org/x", "2.0 npm error code ENOTFOUND",
    "2.0 npm warn network ETIMEDOUT, will retry", "2.0 src/a.ts(3,1): error TS2304: Cannot find name 'x'",
])
def test_lasting_errors_and_earlier_warnings_do_not_count(line):
    assert network_cut(_log(line)) is None


@pytest.mark.parametrize("codes,output,ok,runs", [
    ([1, 0], IDLE, True, 2), ([1, 1], IDLE, False, 2), ([1], _log("npm error code E404"), False, 1), ([0], [], True, 1),
])
def test_same_build_is_repeated_once(monkeypatch, tmp_path, codes, output, ok, runs):
    manager, calls, left = EnvManager(), [], list(codes)

    def run(cmd, repo_dir, log_cb=None, run_id=""):
        calls.append(cmd)
        for line in output:
            log_cb(line)
        return left.pop(0)

    monkeypatch.setattr(manager, "ensure_docker_daemon", lambda log_cb=None: True)
    monkeypatch.setattr(manager, "_run_pip_cmd", run)
    assert manager.install_dependencies(tmp_path, "docker build -t rr_x .", lambda _line: None) is ok
    assert calls == [["docker", "build", "-t", "rr_x", "."]] * runs
