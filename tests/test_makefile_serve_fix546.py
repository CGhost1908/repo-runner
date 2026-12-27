"""Fix #546: Makefile'in `serve` hedefinden sunucu komutu."""
import pytest

from backend.services import makefile_serve as module
from backend.services.detector import StackDetector

MAKEFILE = '''# Build
UV_RUN := uv run --no-project --python 3.12 --with-requirements site/requirements.txt
PORT ?= 1313

.PHONY: build serve clean

build:
\t$(UV_RUN) python site/build.py

serve: build
\tpython3 -m http.server $(PORT) -d public

clean:
\trm -rf public
'''


@pytest.fixture(autouse=True)
def _uv_on_path(monkeypatch):
    monkeypatch.setattr(module.shutil, "which", lambda name: name)


def _analyze(tmp_path, makefile):
    (tmp_path / "Makefile").write_text(makefile, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def test_serve_target_with_build_prerequisite(tmp_path):  # abrahamalen/alen-abraham.github.io
    info = _analyze(tmp_path, MAKEFILE)
    assert info.run_command == "python -m http.server 8301 -d public"
    assert info.install_command == ("uv run --no-project --python 3.12 --with-requirements site/requirements.txt "
                                    "python site/build.py")
    assert info.is_standard and any("Fix #546" in n for n in info.detected_files)


@pytest.mark.parametrize("recipe", [
    "python3 -m http.server $(PORT) | tee log", "docker compose up", "sudo python3 -m http.server $(PORT)",
    "python3 -m http.server $(PORT) -d $(shell pwd)", "python3 tools/report.py", "python3 -m http.server $(PORT); rm -rf /"])
def test_shell_features_and_other_tools_are_refused(tmp_path, recipe):
    assert _analyze(tmp_path, f"PORT = 1\nserve:\n\t{recipe}\n").run_command is None


def test_risky_prerequisite_blocks_the_target(tmp_path):
    assert _analyze(tmp_path, MAKEFILE.replace("$(UV_RUN) python", "sudo python")).run_command is None
