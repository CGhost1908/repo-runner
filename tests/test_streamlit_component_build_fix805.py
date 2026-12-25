"""Fix #805: derlenmemis Streamlit bilesen arayuzu paket kurulumundan once derlenir (andfanilo/streamlit-echarts)."""
import json

from backend.models import ServiceConfig
from backend.services.detector import StackDetector
from backend.services.streamlit_component_build import plan_build_service

COMPONENT = '[project]\nname = "x"\n[[tool.streamlit.component.components]]\nname = "x"\nasset_dir = "frontend/build"\n'


def _repo(tmp_path, scripts=None, lock="package-lock.json"):
    front = tmp_path / "pkg" / "frontend"
    front.mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1"\ndependencies = ["streamlit"]\n', encoding="utf-8")
    (tmp_path / "demo_app.py").write_text("import streamlit as st\nst.write(1)\n", encoding="utf-8")
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pkg" / "pyproject.toml").write_text(COMPONENT, encoding="utf-8")
    (front / "package.json").write_text(json.dumps({"scripts": {"build": "vite build"} if scripts is None else scripts}), encoding="utf-8")
    (front / lock).write_text("{}", encoding="utf-8")
    return front


def test_missing_assets_are_built_in_the_component_folder(tmp_path):
    _repo(tmp_path)
    plan = plan_build_service(tmp_path)
    assert (plan["working_dir"], plan["install_command"], plan["build_command"]) == ("pkg/frontend", "npm ci", "npm run build")
    service = ServiceConfig(**plan)
    assert service.role == "build" and service.run_command is None


def test_lockfile_decides_the_package_manager(tmp_path):
    _repo(tmp_path, lock="pnpm-lock.yaml")
    assert plan_build_service(tmp_path)["build_command"] == "pnpm run build"


def test_no_build_when_assets_exist_or_no_script(tmp_path):
    front = _repo(tmp_path)
    (front / "build").mkdir()
    (front / "build" / "index-1.js").write_text("", encoding="utf-8")
    assert plan_build_service(tmp_path) is None


def test_no_build_without_a_build_script(tmp_path):
    _repo(tmp_path, scripts={"dev": "vite"})
    assert plan_build_service(tmp_path) is None


def test_asset_dir_outside_the_package_is_ignored(tmp_path):
    _repo(tmp_path)
    (tmp_path / "pkg" / "pyproject.toml").write_text(COMPONENT.replace("frontend/build", "../../elsewhere/build"), encoding="utf-8")
    assert plan_build_service(tmp_path) is None


def test_detector_adds_the_build_service(tmp_path):
    _repo(tmp_path)
    stack = StackDetector().analyze(tmp_path, port=8301)
    assert stack.framework == "streamlit"
    assert [s["working_dir"] for s in stack.services if s["role"] == "build"] == ["pkg/frontend"]
