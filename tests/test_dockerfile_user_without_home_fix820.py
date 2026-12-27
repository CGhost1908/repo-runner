"""Fix #820: ev dizinsiz kullanicinin Dockerfile'i HOME=/tmp ile calisir (davefx/clipboardwire 6da2257), ag yok."""
import pytest

from backend.services import polyglot

BASE = "FROM rust:1 AS builder\nRUN cargo build\nFROM debian:bookworm-slim\nEXPOSE 8484\n"
NO_HOME = BASE + "RUN groupadd -g 1001 cw && useradd -u 1001 -g cw -M -s /bin/sh cw\nUSER cw\nCMD [\"app\", \"serve\"]\n"


def run_cmd(tmp_path, dockerfile):
    (tmp_path / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    return polyglot._dockerfile_cmds(tmp_path, 8301)[1]


def test_user_created_without_home_gets_a_writable_home(tmp_path):
    cmd = run_cmd(tmp_path, NO_HOME)
    assert "-e HOME=/tmp " in cmd and "-p 8301:8484" in cmd


@pytest.mark.parametrize("line", [
    "RUN useradd --no-create-home --uid 1001 app\nUSER app\n",
    "RUN adduser -D -H app\nUSER app\n",
    "RUN useradd \\\n  -M app\nUSER app:app\n",
])
def test_other_no_home_spellings(tmp_path, line):
    assert "-e HOME=/tmp" in run_cmd(tmp_path, BASE + line)


@pytest.mark.parametrize("line", [
    "RUN useradd -m app\nUSER app\n",          # ev dizini var
    "RUN useradd -M app\n",                    # USER yok: root
    "RUN useradd -M app\nUSER root\n",
    "RUN useradd -M other\nUSER app\n",        # -M baska kullanicida
    "USER nobody\n",                           # kullanici ekleme yok
])
def test_without_the_signal_the_command_is_unchanged(tmp_path, line):
    cmd = run_cmd(tmp_path, BASE + line)
    assert cmd == "docker run --rm --name rr_" + tmp_path.name.lower().replace("_", "").replace("-", "")[:30] + "_8301 -p 8301:8484 -e PORT=8484 rr_" + tmp_path.name.lower().replace("_", "").replace("-", "")[:30]


def test_earlier_stage_user_does_not_count(tmp_path):
    cmd = run_cmd(tmp_path, "FROM a\nRUN useradd -M app\nUSER app\nFROM b\nEXPOSE 80\n")
    assert "HOME" not in cmd


def test_missing_dockerfile_is_safe(tmp_path):
    assert polyglot.runs_as_user_without_home(tmp_path) is False
