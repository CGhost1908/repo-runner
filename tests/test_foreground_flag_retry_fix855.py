"""Fix #855: systemd disinda `--foreground` isteyen sunucu (intelligentwolf/WolfStack 3067b38)."""
import pytest

from backend.services import foreground_flag_retry as fg

LOG = ["no systemd — pass --foreground, after stopping the service.", "Options:",
       "      --foreground                   Run the daemon in the foreground from a shell instead of under systemd."]


@pytest.mark.parametrize("command, expected", [
    ('docker run rust:1 sh -c "(apt-get update || echo x); cargo run"', 'docker run rust:1 sh -c "(apt-get update || echo x); cargo run -- --foreground"'),
    ("cargo run --bin a -- serve", "cargo run --bin a -- serve --foreground"),
    ('docker run golang:1 sh -c "go mod download && go run ."', 'docker run golang:1 sh -c "go mod download && go run . --foreground"'),
    ("PORT=8301 ./server", "PORT=8301 ./server --foreground")])
def test_requested_flag_is_added_once(command, expected):
    run = {}
    out = fg.plan_retry(run, LOG, {"run_command": command, "install_command": "x"})
    assert out["run_command"] == expected and out["install_command"] is None
    assert fg.plan_retry(run, LOG, out) is None


@pytest.mark.parametrize("lines", [LOG[:1], LOG[1:], ["pass --foreground-color", LOG[2]]])
def test_help_text_alone_is_not_a_request(lines):
    assert fg.plan_retry({}, lines, {"run_command": "cargo run"}) is None


@pytest.mark.parametrize("command", ["npm start", "cargo run -- --foreground", "docker run image"])
def test_commands_that_do_not_start_the_program_directly_are_left_alone(command):
    assert fg.plan_retry({}, LOG, {"run_command": command}) is None
