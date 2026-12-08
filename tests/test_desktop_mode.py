"""Desktop mode tests: plan selection, toolchain hints, .exe discovery, health check, and Fix #57."""
import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.services import desktop_runner
from backend.services.desktop_runner import (
    DesktopPlan,
    ToolchainInfo,
    check_desktop_health,
    find_newest_executable,
    resolve_toolchain,
    select_desktop_plan,
    validate_plan_toolchain,
)
from backend.services.detector import StackDetector
from backend.services.detector_native import native_desktop_plan
from backend.services.stack_info import StackInfo
from tests.test_routes_pipeline import (  # noqa: F401 - pytest fixtures
    client,
    fake_clock,
    fake_env,
    fake_meta,
    fake_runner,
    no_real_spawn,
    pipeline_done,
    quiet_detector,
    registry,
)


def test_select_plan_build_bat_over_makefile(tmp_path: Path):
    (tmp_path / "build.bat").write_text("windres -i app.rc\ng++ -mwindows main.cpp -o app.exe\n", encoding="utf-8")
    (tmp_path / "Makefile").write_text("all:\n\tg++ main.cpp -o app.exe\n", encoding="utf-8")
    plan = select_desktop_plan(tmp_path)
    assert plan is not None
    assert plan.kind == "build_bat"
    assert plan.build_commands == [["cmd", "/c", "build.bat"]]
    assert plan.needs_exe_discovery is True
    assert "g++" in plan.required_tools and "windres" in plan.required_tools
    assert native_desktop_plan(tmp_path).kind == "build_bat"


def test_select_plan_cmake(tmp_path: Path):
    (tmp_path / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\nproject(App)\n", encoding="utf-8")
    plan = select_desktop_plan(tmp_path)
    assert plan is not None
    assert plan.kind == "cmake"
    assert plan.build_commands == [["cmake", "-B", "build"], ["cmake", "--build", "build"]]
    assert plan.needs_exe_discovery is True
    assert "cmake" in plan.required_tools and "cxx_compiler" in plan.required_tools


def test_select_plan_makefile(tmp_path: Path):
    (tmp_path / "Makefile").write_text("all:\n\tg++ main.cpp -o app.exe\n", encoding="utf-8")
    plan = select_desktop_plan(tmp_path)
    assert plan is not None
    assert plan.kind == "makefile"
    assert plan.build_commands == [["mingw32-make"]]
    assert plan.needs_exe_discovery is True


def test_select_plan_electron(tmp_path: Path):
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "el-app", "scripts": {"start": "electron ."}, "devDependencies": {"electron": "^30.0.0"}}),
        encoding="utf-8",
    )
    plan = select_desktop_plan(tmp_path)
    assert plan is not None
    assert plan.kind == "electron"
    assert plan.build_commands == [["npm", "install"]]
    assert plan.run_command == ["npm", "start"]
    assert plan.needs_exe_discovery is False


def test_select_plan_tauri_and_detector_framework(tmp_path: Path):
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "tauri-app", "devDependencies": {"@tauri-apps/cli": "^2.0.0"}}),
        encoding="utf-8",
    )
    (tmp_path / "src-tauri").mkdir()
    (tmp_path / "src-tauri" / "tauri.conf.json").write_text("{}", encoding="utf-8")

    plan = select_desktop_plan(tmp_path)
    assert plan is not None
    assert plan.kind == "tauri"
    assert plan.build_commands == [["npm", "install"]]
    assert plan.run_command == ["npx", "tauri", "dev"]

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "desktop"


def test_missing_toolchain_returns_exact_install_hint(tmp_path: Path):
    (tmp_path / "build.bat").write_text("windres a.rc\ng++ main.cpp\n", encoding="utf-8")
    plan = select_desktop_plan(tmp_path)
    ok, hint = validate_plan_toolchain(plan, ToolchainInfo())
    assert ok is False
    assert hint is not None
    assert "BrechtSanders.WinLibs.POSIX.UCRT" in hint
    assert "MSYS2" in hint

    (tmp_path / "CMakeLists.txt").write_text("project(Demo)\n", encoding="utf-8")
    cmake_plan = select_desktop_plan(tmp_path / "sub" if False else tmp_path)
    # Remove build.bat to test CMake plan missing compiler
    (tmp_path / "build.bat").unlink()
    cmake_plan = select_desktop_plan(tmp_path)
    ok2, hint2 = validate_plan_toolchain(cmake_plan, ToolchainInfo(cmake=r"C:\Program Files\CMake\bin\cmake.exe"))
    assert ok2 is False
    assert "MSVC" in hint2 or "MinGW" in hint2


def test_resolve_toolchain_checks_vs18_and_cmake_default(tmp_path: Path, monkeypatch):
    fake_cmake = tmp_path / "cmake.exe"
    fake_cmake.write_bytes(b"")
    vs18 = tmp_path / "VS18"
    vcvars = vs18 / "Insiders" / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    vcvars.parent.mkdir(parents=True)
    vcvars.write_text("@echo off\n", encoding="utf-8")

    monkeypatch.setattr(desktop_runner.shutil, "which", lambda _name: None)
    monkeypatch.setattr(desktop_runner, "CMAKE_DEFAULT_BIN", fake_cmake)
    monkeypatch.setattr(desktop_runner, "VS18_ROOT", vs18)
    monkeypatch.setattr(desktop_runner, "VSWHERE_PATH", tmp_path / "missing_vswhere.exe")
    monkeypatch.setattr(desktop_runner, "_MINGW_CANDIDATE_DIRS", ())

    tc = resolve_toolchain()
    assert tc.cmake == str(fake_cmake)
    assert tc.vcvars == str(vcvars)
    assert tc.has_msvc is True
    assert tc.has_cxx_compiler is True


def test_find_newest_executable_picks_fresh_and_skips_cmakefiles(tmp_path: Path):
    old_exe = tmp_path / "old.exe"
    old_exe.write_bytes(b"old")
    os.utime(old_exe, (1000, 1000))

    cmake_internal = tmp_path / "build" / "CMakeFiles" / "3.28" / "CompilerIdCXX"
    cmake_internal.mkdir(parents=True)
    (cmake_internal / "CompilerIdCXX.exe").write_bytes(b"id")

    out_dir = tmp_path / "build" / "Release"
    out_dir.mkdir(parents=True)
    fresh_exe = out_dir / "MyDesktopApp.exe"
    fresh_exe.write_bytes(b"new")

    found = find_newest_executable(tmp_path, since_ts=time.time() - 10)
    assert found == fresh_exe


def test_check_desktop_health_alive_vs_exited(monkeypatch):
    monkeypatch.setattr(desktop_runner, "has_visible_window_for_pid", lambda _pid, _desc=None: True)

    class AliveProc:
        pid = 12345
        returncode = None

        def poll(self):
            return None

    healthy, win = asyncio.run(check_desktop_health(AliveProc(), wait_seconds=0.05, poll_interval=0.01))
    assert healthy is True
    assert win is True

    class DeadProc:
        pid = 12346
        returncode = 1

        def poll(self):
            return 1

    healthy2, win2 = asyncio.run(check_desktop_health(DeadProc(), wait_seconds=0.05, poll_interval=0.01))
    assert healthy2 is False
    assert win2 is False


def test_routes_desktop_missing_toolchain_fails_with_hint(
    client, tmp_path, monkeypatch, fake_runner, fake_meta, pipeline_done
):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.cpp").write_text("#include <windows.h>\nint WINAPI wWinMain() { return 0; }", encoding="utf-8")
    (tmp_path / "build.bat").write_text("windres a.rc\ng++ -mwindows src/main.cpp -o App.exe\n", encoding="utf-8")

    monkeypatch.setattr(
        routes.desktop_runner,
        "resolve_toolchain",
        lambda: ToolchainInfo(),
    )

    res = client.post("/api/run", json={"local_path": str(tmp_path), "port": 8810})
    assert res.status_code == 200
    run_id = res.json()["run_id"]
    pipeline_done(run_id)

    data = client.get(f"/api/status/{run_id}").json()
    assert data["status"] == "failed"
    assert data["is_desktop"] is True
    assert data["framework"] == "desktop"
    assert "BrechtSanders.WinLibs.POSIX.UCRT" in data["error"]
    assert fake_runner.started == []


def test_routes_desktop_builds_launches_checks_health_and_stops(
    client, tmp_path, monkeypatch, fake_runner, fake_env, fake_meta, pipeline_done
):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.cpp").write_text("#include <windows.h>\nint WINAPI wWinMain() { return 0; }", encoding="utf-8")
    (tmp_path / "build.bat").write_text("g++ -mwindows src/main.cpp -o TaskbarVitals.exe\n", encoding="utf-8")
    built_exe = tmp_path / "TaskbarVitals.exe"
    built_exe.write_bytes(b"MZ")

    monkeypatch.setattr(
        routes.desktop_runner,
        "resolve_toolchain",
        lambda: ToolchainInfo(gpp="g++", windres="windres"),
    )

    async def _ok_health(proc, wait_seconds=2.0, descendant_fn=None):
        return True, True

    monkeypatch.setattr(routes.desktop_runner, "check_desktop_health", _ok_health)

    res = client.post("/api/run", json={"local_path": str(tmp_path), "port": 8811})
    assert res.status_code == 200
    run_id = res.json()["run_id"]
    pipeline_done(run_id)

    data = client.get(f"/api/status/{run_id}").json()
    assert data["status"] == "running"
    assert data["framework"] == "desktop"
    assert data["is_desktop"] is True
    assert data["is_healthy"] is True
    assert data["desktop_window_found"] is True
    assert data["executable"] == "TaskbarVitals.exe"
    assert data["pid"] is not None
    assert fake_env["install"] and fake_env["install"][0][1] == "cmd /c build.bat"
    assert fake_runner.started and fake_runner.started[0]["cmd"] == [str(built_exe)]

    stop_res = client.post(f"/api/stop/{run_id}")
    assert stop_res.status_code == 200
    assert run_id in fake_runner.stopped


def test_routes_desktop_empty_custom_install_still_validates_toolchain(
    client, tmp_path, monkeypatch, fake_runner, fake_meta, pipeline_done
):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.cpp").write_text("#include <windows.h>\nint WINAPI wWinMain() { return 0; }", encoding="utf-8")
    (tmp_path / "build.bat").write_text("windres a.rc\ng++ -mwindows src/main.cpp -o App.exe\n", encoding="utf-8")
    monkeypatch.setattr(routes.desktop_runner, "resolve_toolchain", lambda: ToolchainInfo())

    res = client.post("/api/run", json={"local_path": str(tmp_path), "port": 8813, "custom_install_command": ""})
    assert res.status_code == 200
    run_id = res.json()["run_id"]
    pipeline_done(run_id)

    data = client.get(f"/api/status/{run_id}").json()
    assert data["status"] == "failed"
    assert "BrechtSanders.WinLibs.POSIX.UCRT" in data["error"]
    assert fake_runner.started == []


def test_env_manager_install_dependencies_preserves_quoted_windows_exe_path(tmp_path, monkeypatch):
    from backend.services.env_manager import EnvManager

    captured = []
    mgr = EnvManager()
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda cmd, cwd, log_cb=None, run_id="": (captured.append(cmd) or 0))

    ok = mgr.install_dependencies(tmp_path, r'"C:\Program Files\CMake\bin\cmake.EXE" -B build')
    assert ok is True
    assert captured == [[r"C:\Program Files\CMake\bin\cmake.EXE", "-B", "build"]]


def test_routes_desktop_fix57_refuses_shell_metachars(
    client, tmp_path, monkeypatch, fake_runner, fake_meta, pipeline_done
):
    stack = StackInfo(framework="desktop", is_standard=True, install_command=None, run_command=None, has_dockerfile=False)
    monkeypatch.setattr(routes.detector, "analyze", lambda _d, port: stack)
    monkeypatch.setattr(
        routes.desktop_runner,
        "select_desktop_plan",
        lambda _d: DesktopPlan(
            kind="electron",
            working_dir=tmp_path,
            build_commands=[["npm", "install", "&&", "whoami"]],
            run_command=["npm", "start"],
            required_tools=["npm"],
        ),
    )

    res = client.post("/api/run", json={"local_path": str(tmp_path), "port": 8812})
    assert res.status_code == 200
    run_id = res.json()["run_id"]
    pipeline_done(run_id)

    data = client.get(f"/api/status/{run_id}").json()
    assert data["status"] == "failed"
    assert "kabuk karakteri" in data["error"]
    assert fake_runner.started == []


def test_find_newest_executable_ignores_prebuilt_exe_when_build_made_none(tmp_path: Path):
    shipped = tmp_path / "Prebuilt.exe"
    shipped.write_bytes(b"untrusted")
    os.utime(shipped, (1000, 1000))
    assert find_newest_executable(tmp_path, since_ts=time.time() - 10) is None
