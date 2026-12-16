"""Fix #132: turbo/nx/concurrently betiklerine port bayragi eklenmez, PORT ortam degiskeni kullanilir."""
import json

from backend.services.detector import StackDetector


def _pkg(root, scripts, deps=None, lock=None):
    (root / "package.json").write_text(json.dumps({"scripts": scripts, "devDependencies": deps or {}}),
                                       encoding="utf-8")
    if lock:
        (root / lock).write_text("", encoding="utf-8")


def test_turbo_dev_gets_port_env_not_flag(tmp_path):
    # theopenlane/openlane-ui (bun), nuxt-modules/mcp-toolkit (pnpm)
    _pkg(tmp_path, {"dev": "turbo run dev", "build": "turbo run build"}, {"turbo": "^2", "vite": "^6"}, "pnpm-lock.yaml")
    svc = StackDetector().analyze(tmp_path, port=8000).services[0]
    assert "--port" not in svc["run_command"]
    assert svc["run_command"] == "PORT=8000 pnpm run dev"


def test_plain_vite_keeps_port_flag(tmp_path):
    _pkg(tmp_path, {"dev": "vite"}, {"vite": "^6"})
    svc = StackDetector().analyze(tmp_path, port=8000).services[0]
    assert "--port 8000" in svc["run_command"]
