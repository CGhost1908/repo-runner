"""Fix #262: kok package.json betiginde acik port bayragi varsa servis portu o literal porttur."""
import json
from pathlib import Path

import pytest

from backend.services.detector import StackDetector


def _analyze(tmp_path: Path, pkg: dict, port: int = 8301):
    (tmp_path / "package.json").write_text(json.dumps(pkg), encoding="utf-8")
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=port)


@pytest.mark.parametrize("framework_pkg,script,literal", [
    ({"devDependencies": {"vite": "^5"}}, "vite dev --port 5174", 5174),
    ({"devDependencies": {"vite": "^5"}}, "vite --port=4173", 4173),
    ({"dependencies": {"next": "^14"}}, "next dev -p 3001", 3001),
])
def test_literal_script_port_is_service_port(tmp_path, framework_pkg, script, literal):
    info = _analyze(tmp_path, {"name": "w", **framework_pkg, "scripts": {"dev": script}})
    assert [s["port"] for s in info.services] == [literal]
    assert "--port" not in info.run_command.replace("--host 0.0.0.0", "")  # bayrak ezilmez, eklenmez


@pytest.mark.parametrize("script", ["vite dev", "vite dev --port $PORT", "vite dev --port ${PORT}"])
def test_no_literal_port_keeps_requested_port(tmp_path, script):
    info = _analyze(tmp_path, {"name": "w", "devDependencies": {"vite": "^5"}, "scripts": {"dev": script}})
    assert [s["port"] for s in info.services] == [8301]


def test_literal_equal_to_requested_port_unchanged(tmp_path):
    info = _analyze(tmp_path, {"name": "w", "devDependencies": {"vite": "^5"}, "scripts": {"dev": "vite --port 8301"}})
    assert [s["port"] for s in info.services] == [8301]
