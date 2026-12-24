"""Fix #404: konteynerdeki pnpm kurulumu ciktisini akitir ve basarisizligi yutmaz; JS derleme satirlari ilerleme sayilir."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.services.build_progress import BuildProgress
from backend.services.node_pm import containerize_node_service


def _script(tmp_path: Path) -> str:
    (tmp_path / "package.json").write_text('{"name": "waka", "scripts": {"start": "node s.js"}}', encoding="utf-8")
    svc = {"port": 8308, "working_dir": ".", "install_command": "pnpm install", "run_command": "pnpm start"}
    return re.search(r'sh -c "(.*)"$', containerize_node_service(svc, tmp_path, 24)["run_command"]).group(1)


def test_output_is_streamed_not_hidden(tmp_path):
    script = _script(tmp_path)
    assert "| tee /tmp/rr_pm.log" in script and "> /tmp/rr_pm.log" not in script
    assert "$" not in script and '"' not in script


def _run_install(tmp_path: Path, pnpm_body: str) -> subprocess.CompletedProcess:
    """Uretilen kurulum parcasi gercek `sh` ile, sahte pnpm islevi uzerinde calistirilir."""
    sh = shutil.which("sh")
    if not sh:
        pytest.skip("sh yok")
    part = re.search(r"rm -rf node_modules && (.*) && touch node_modules/\.rr_linux\)", _script(tmp_path)).group(1)
    work = tmp_path.as_posix()
    code = f"pnpm() {{ {pnpm_body}; }}\n{part.replace('/tmp/', work + '/')} && echo STARTED"
    return subprocess.run([sh, "-c", code], capture_output=True, text=True, timeout=30)


def test_success_failure_and_ignored_builds_exit_codes(tmp_path):
    for name in ("a", "b", "c"):
        (tmp_path / name).mkdir()
    ok = _run_install(tmp_path / "a", "echo Progress: resolved 5")
    assert ok.returncode == 0 and "Progress: resolved 5" in ok.stdout and "STARTED" in ok.stdout
    bad = _run_install(tmp_path / "b", "echo ERR_PNPM_FETCH_401; return 1")
    assert bad.returncode != 0 and "ERR_PNPM_FETCH_401" in bad.stdout and "STARTED" not in bad.stdout
    retry = _run_install(tmp_path / "c", "echo ERR_PNPM_IGNORED_BUILDS $*; case $* in *strict*) return 0;; esac; return 1")
    assert retry.returncode == 0 and "--config.strict-dep-builds=false" in retry.stdout and "STARTED" in retry.stdout


@pytest.mark.parametrize("line", [  # vivliostyle__vivliostyle-cli__551180a.log
    "d314edef81a7: Pulling fs layer", "ℹ Build start", "ℹ dist/cli.js                 3.19 MB",
    "✔ Build complete in 28468ms", "Progress: resolved 812, reused 0, downloaded 640, added 301"])
def test_real_lines_count_as_progress(line):
    assert BuildProgress(lambda: [line], 8301, clock=lambda: 10.0).active()


@pytest.mark.parametrize("line", ["ℹ Vite server listening", "Error: connect ECONNREFUSED 127.0.0.1:5432"])
def test_runtime_lines_are_not_progress(line):
    assert not BuildProgress(lambda: [line], 8301, clock=lambda: 10.0).active()
