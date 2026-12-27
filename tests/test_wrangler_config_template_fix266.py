"""Fix #266: gitignore'lu wrangler yapilandirmasi yoksa ve tek bir sablonu varsa kurulumdan once kopyalanir (foxlau)."""
import json
from pathlib import Path

from backend.services.env_manager import provision_tool_config_from_template


def _root(tmp: Path, scripts=None) -> Path:
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "package.json").write_text(json.dumps({"name": "r", "scripts": scripts or {"postinstall": "wrangler types"}}),
                                      encoding="utf-8")
    return tmp


def test_template_copied_verbatim(tmp_path):
    root = _root(tmp_path)
    (root / "wrangler.jsonc.example").write_text('{"name": "x", "vars": {"A": "..."}}', encoding="utf-8")
    logs = []
    assert provision_tool_config_from_template(root, logs.append) == [root / "wrangler.jsonc"]
    assert (root / "wrangler.jsonc").read_text() == '{"name": "x", "vars": {"A": "..."}}'
    assert any("Fix #266" in m for m in logs)


def test_toml_sample_copied(tmp_path):
    root = _root(tmp_path)
    (root / "wrangler.toml.sample").write_text('name = "x"', encoding="utf-8")
    assert provision_tool_config_from_template(root) == [root / "wrangler.toml"]


def test_existing_config_untouched(tmp_path):
    root = _root(tmp_path)
    (root / "wrangler.jsonc.example").write_text("T", encoding="utf-8")
    (root / "wrangler.toml").write_text("REAL", encoding="utf-8")
    assert provision_tool_config_from_template(root) == []
    assert not (root / "wrangler.jsonc").exists()
    assert (root / "wrangler.toml").read_text() == "REAL"


def test_no_template_creates_nothing(tmp_path):
    root = _root(tmp_path)
    assert provision_tool_config_from_template(root) == []
    assert sorted(p.name for p in root.iterdir()) == ["package.json"]


def test_multiple_templates_ambiguous_creates_nothing(tmp_path):
    root = _root(tmp_path)
    (root / "wrangler.jsonc.example").write_text("A", encoding="utf-8")
    (root / "wrangler.toml.example").write_text("B", encoding="utf-8")
    assert provision_tool_config_from_template(root) == []


def test_project_without_wrangler_reference_unchanged(tmp_path):
    root = _root(tmp_path, {"dev": "vite"})
    (root / "wrangler.jsonc.example").write_text("T", encoding="utf-8")
    assert provision_tool_config_from_template(root) == []
    assert not (root / "wrangler.jsonc").exists()


def test_no_package_json_unchanged(tmp_path):
    (tmp_path / "wrangler.jsonc.example").write_text("T", encoding="utf-8")
    assert provision_tool_config_from_template(tmp_path) == []
