"""Fix #181b: pip_build_failed ve install_failed desenleri yalniz install asamasinda eslesir. Ag kullanilmaz."""
import pytest

from tools.trials.classify import classify_log

PIP = ["  ERROR: Failed building wheel for foo", "error: failed-wheel-build-for-install", "╰─> foo"]
PNPM = ["npm ERR! code ELIFECYCLE", "ERR_PNPM_RECURSIVE_RUN_FIRST_FAIL"]
BUNDLER = ["Bundler::GemNotFound: Could not find gem 'x'"]


@pytest.mark.parametrize("lines", [PIP, ["ERR_PNPM_FOO something"], BUNDLER])
def test_install_stage_keeps_class(lines):
    expected = "pip_build_failed" if lines is PIP else "install_failed"
    assert classify_log(lines, "install") == expected


@pytest.mark.parametrize("stage", ["start", "health"])
@pytest.mark.parametrize("lines", [PIP, ["ERR_PNPM_FOO something"], BUNDLER])
def test_other_stages_do_not_match(lines, stage):
    assert classify_log(lines, stage) not in ("pip_build_failed", "install_failed")


def test_unknown_stage_keeps_legacy_behaviour():
    assert classify_log(PIP, None) == "pip_build_failed"


def test_supremebot_health_is_no_health_response():  # saccofrancesco/supremebot
    lines = ["  Failed building wheel for x (eski gurultu)",
             "NiceGUI ready to go on http://localhost:8000",
             "[INFO] Process spawned (PID active). Awaiting port response: http://localhost:8000"]
    assert classify_log(lines, "health") == "no_health_response"


def test_ai_rvc_start_is_start_unknown():  # mason369/AI-RVC
    lines = ["subprocess-exited-with-error (eski pip gurultusu)",
             'RuntimeError: Hugging Face Space 必需模型准备失败，应用停止启动']
    assert classify_log(lines, "start") == "start_unknown"


def test_sveltekit_unknown_option_goes_to_wrong_entrypoint():  # sveltekit-i18n/lib
    assert classify_log(["ERR_PNPM_RECURSIVE_RUN_FIRST_FAIL", "CACError: Unknown option `--host`"], "start") == "wrong_entrypoint"


def test_manyfold_and_pipes_start_unknown():
    assert classify_log(["Bundler::GemfileNotFound", "Could not open library 'assimp'"], "start") == "start_unknown"
    # Fix #184: Dalli::RingError artik companion_service_down (memcached eslik servisi yok)
    assert classify_log(["Dalli::RingError: No server available"], "start") == "companion_service_down"


def test_other_classes_unaffected_in_start_stage():
    assert classify_log(["error TS2304: Cannot find name"], "start") == "build_failed"
