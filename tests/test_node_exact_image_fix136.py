"""Fix #136: engines.node tam surumse konteyner o surumun imajini kullanir."""
import json

from backend.services import node_pm


def _pkg(d, node):
    (d / "package.json").write_text(json.dumps({"name": "x", "engines": {"node": node}}), encoding="utf-8")


def test_exact_engine_version_pins_image(tmp_path):
    # shamahoque/mern-social: "13.12.0", node:13 = 13.14.0 -> yarn engines hatasi
    _pkg(tmp_path, "13.12.0")
    assert node_pm.node_image_tag(tmp_path, 13) == "13.12.0"
    svc = {"port": 8000, "run_command": "yarn start", "install_command": "yarn install", "working_dir": "."}
    out = node_pm.containerize_node_service(svc, tmp_path, 13)
    assert " node:13.12.0 sh -c" in out["run_command"]


def test_ranges_and_mismatched_major_keep_major(tmp_path):
    for node in (">=13.12.0", "^13.12.0", "13.x", "13", ""):
        _pkg(tmp_path, node)
        assert node_pm.node_image_tag(tmp_path, 13) == "13"
    _pkg(tmp_path, "12.1.0")
    assert node_pm.node_image_tag(tmp_path, 14) == "14"
    assert node_pm.node_image_tag(tmp_path / "missing", 16) == "16"
