"""Fix #331: konteynerde pnpm, engines.pnpm ana surumune sabitlenir (python-starter-template: ^11.29.0 vs corepack 12.x)."""
import json

from backend.services.node_pm import containerize_node_service, pnpm_engine_pin


def _pkg(tmp_path, **extra):
    (tmp_path / "package.json").write_text(json.dumps({"name": "w", **extra}), encoding="utf-8")
    return tmp_path


def _svc():
    return {"port": 5173, "framework": "node", "install_command": "pnpm install", "run_command": "pnpm run dev"}


def test_caret_engine_pins_lower_bound_in_container(tmp_path):
    repo = _pkg(tmp_path, engines={"node": ">=22", "pnpm": "^11.29.0"})
    cmd = containerize_node_service(_svc(), repo, 26)["run_command"]
    assert "corepack enable && (timeout 120 corepack prepare pnpm@11.29.0 --activate || " in cmd
    assert cmd.index("corepack prepare") < cmd.index("pnpm install")


def test_no_pin_without_engine_or_with_package_manager(tmp_path):
    assert "corepack prepare" not in containerize_node_service(_svc(), _pkg(tmp_path), 22)["run_command"]
    repo = _pkg(tmp_path, packageManager="pnpm@10.1.0", engines={"pnpm": "^10.0.0"})
    assert pnpm_engine_pin(repo) == ""


def test_open_ranges_are_not_pinned(tmp_path):
    for spec in (">=8", "*", "^8 || ^9", ">=9 <11"):
        assert pnpm_engine_pin(_pkg(tmp_path, engines={"pnpm": spec})) == ""
