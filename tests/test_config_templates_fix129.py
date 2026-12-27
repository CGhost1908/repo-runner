"""Fix #129: yapilandirma sablonlarindan eksik dosya uretilir."""
import os

import pytest

from backend.services.config_templates import _target_name, provision_config_templates


@pytest.mark.parametrize("name,expected", [
    ("docker.yaml.sample", "docker.yaml"),
    ("config.yml.example", "config.yml"),
    ("app.json.dist", "app.json"),
    ("config.example.yaml", "config.yaml"),
    ("settings.sample.toml", "settings.toml"),
    (".env.example", None),
    ("README.md.sample", None),
    ("docker.yaml", None),
])
def test_target_name(name, expected):
    assert _target_name(name) == expected


def test_provision_copies_missing_only(tmp_path):
    # shunwatai/fiber-rest-boilerplate
    cfg = tmp_path / "configs"
    cfg.mkdir()
    (cfg / "docker.yaml.sample").write_text("port: 7000\n", encoding="utf-8")
    (cfg / "localhost.yaml.sample").write_text("port: 1\n", encoding="utf-8")
    (cfg / "localhost.yaml").write_text("port: 2\n", encoding="utf-8")
    logs = []
    created = provision_config_templates(tmp_path, logs.append)
    assert created == ["configs/docker.yaml"]
    assert (cfg / "docker.yaml").read_text(encoding="utf-8") == "port: 7000\n"
    assert (cfg / "localhost.yaml").read_text(encoding="utf-8") == "port: 2\n"
    assert logs and "Fix #129" in logs[0]
    assert provision_config_templates(tmp_path) == []


def test_deep_or_unrelated_dirs_ignored(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.yaml.sample").write_text("x", encoding="utf-8")
    assert provision_config_templates(tmp_path) == []


@pytest.mark.skipif(os.name == "nt", reason="symlink olusturma Windows'ta yetki ister")
def test_symlinked_template_ignored(tmp_path):
    outside = tmp_path.parent / "secret.yaml"
    outside.write_text("s", encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "app.yaml.sample").symlink_to(outside)
    assert provision_config_templates(tmp_path) == []
