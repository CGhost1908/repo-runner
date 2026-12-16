"""Fix #126: dev betiginin cagirdigi arac (next/vite) bagimlilik listesinden onceliklidir."""
import json

from backend.services.detector_node import _script_tool
from backend.services.detector import StackDetector


def test_script_tool():
    assert _script_tool("next dev") == "next"
    assert _script_tool("cross-env NODE_ENV=dev next dev --turbo") == "next"
    assert _script_tool("vite --port 3000 && echo") == "vite"
    assert _script_tool("./node_modules/.bin/vite") == "vite"
    assert _script_tool("") is None


def test_next_dev_with_vitest_vite_dev_dependency(tmp_path):
    # klinux/gocdnext web/: dev = 'next dev', vite yalniz vitest icin
    (tmp_path / "package.json").write_text(json.dumps({
        "scripts": {"dev": "next dev", "build": "next build"},
        "dependencies": {"next": "15.0.0", "react": "19.0.0"},
        "devDependencies": {"vite": "^6", "vitest": "^3", "@vitejs/plugin-react": "^4"},
    }), encoding="utf-8")
    svc = StackDetector().analyze(tmp_path, port=8000).services[0]
    assert "--host" not in svc["run_command"]
    assert svc["framework"] in ("nextjs", "next")
