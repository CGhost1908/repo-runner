"""Fix #592: ikp4success/shopasource (920b55a) hypercorn, isci sureci istisnayla olunce 0 koduyla kapandi; #466 hic denenmedi."""
import inspect

from backend.api import routes
from backend.services import late_health, named_env_retry

_LOG = [
    "Process SpawnProcess-1:",
    "Traceback (most recent call last):",
    '  File "/support.py", line 102, in apply_fallback',
    '    raise Exception("ENV_CONFIGURATION is required.")',
    "Exception: ENV_CONFIGURATION is required.",
    "[INFO] Process spawned (PID active). Awaiting port response: http://localhost:8301",
    "[ERROR] Başlatma komutu 0 koduyla bitti ve port açılmadı: sunucu başlatılmadı.",
]


def test_exception_before_exit0_is_a_failure():
    assert late_health.ended_with_exception(_LOG)
    assert late_health.ended_with_exception(["sqlalchemy.exc.OperationalError: (x) y"])


def test_help_text_or_old_exception_is_not():
    assert not late_health.ended_with_exception(["Usage: app [OPTIONS]", "Error: see --help", "No Exception raised"])
    assert not late_health.ended_with_exception(None)
    assert not late_health.ended_with_exception(["KeyError: 'X'", *["ok"] * late_health.EXCEPTION_TAIL])


def test_real_log_reaches_the_workflow_value(tmp_path):
    flow = tmp_path / ".github" / "workflows"
    flow.mkdir(parents=True)
    (flow / "ci.yml").write_text("jobs:\n  build:\n    env:\n      ENV_CONFIGURATION: debug\n", encoding="utf-8")
    assert named_env_retry.plan({}, _LOG, tmp_path, tmp_path, True) == ({"ENV_CONFIGURATION": "debug"}, ".github/workflows")


def test_pipeline_uses_the_check():
    assert "late_health.ended_with_exception(" in inspect.getsource(routes._execute_pipeline)
