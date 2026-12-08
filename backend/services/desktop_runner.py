"""Desktop application toolchain resolution, build planning, executable discovery, and health checks."""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from backend.services.node_pm import resolve_node_cmd

CMAKE_DEFAULT_BIN = Path(r"C:\Program Files\CMake\bin\cmake.exe")
VS18_ROOT = Path(r"C:\Program Files\Microsoft Visual Studio\18")
VSWHERE_PATH = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / (
    "Microsoft Visual Studio/Installer/vswhere.exe"
)
MINGW_HINT = (
    "winget install BrechtSanders.WinLibs.POSIX.UCRT "
    "(veya MSYS2: pacman -S mingw-w64-ucrt-x86_64-gcc)"
)
CMAKE_HINT = "winget install Kitware.CMake"
MSVC_OR_MINGW_HINT = (
    "winget install BrechtSanders.WinLibs.POSIX.UCRT "
    "veya Visual Studio Build Tools (C++ masaüstü geliştirme)"
)
NODE_HINT = "winget install OpenJS.NodeJS.LTS"
RUST_HINT = "winget install Rustlang.Rustup"

_MINGW_CANDIDATE_DIRS = (
    Path(r"C:\msys64\ucrt64\bin"),
    Path(r"C:\msys64\mingw64\bin"),
    Path(r"C:\mingw64\bin"),
    Path(r"C:\WinLibs\mingw64\bin"),
)
_EXE_SKIP_DIRS = frozenset({".git", "node_modules", "cmakefiles", "__pycache__", ".venv", "venv"})


@dataclass
class ToolchainInfo:
    """Resolved native/desktop build tools available on the host."""

    gpp: Optional[str] = None
    windres: Optional[str] = None
    make: Optional[str] = None
    cmake: Optional[str] = None
    cl: Optional[str] = None
    vcvars: Optional[str] = None
    npm: Optional[str] = None
    cargo: Optional[str] = None

    @property
    def has_mingw(self) -> bool:
        return bool(self.gpp)

    @property
    def has_msvc(self) -> bool:
        return bool(self.cl or self.vcvars)

    @property
    def has_cxx_compiler(self) -> bool:
        return self.has_mingw or self.has_msvc


@dataclass
class DesktopPlan:
    """Build and launch plan for a desktop repository."""

    kind: str  # "build_bat" | "cmake" | "makefile" | "electron" | "tauri"
    working_dir: Path
    build_commands: list[list[str]] = field(default_factory=list)
    run_command: Optional[list[str]] = None
    needs_exe_discovery: bool = False
    required_tools: list[str] = field(default_factory=list)
    note: str = ""


def _which_or_paths(name: str, extra_paths: tuple[Path, ...] = ()) -> Optional[str]:
    found = shutil.which(name)
    if found:
        return found
    for path in extra_paths:
        if path.is_file():
            return str(path)
    return None


def _find_mingw_tool(tool_name: str) -> Optional[str]:
    exe = f"{tool_name}.exe" if os.name == "nt" and not tool_name.endswith(".exe") else tool_name
    extra = tuple(d / exe for d in _MINGW_CANDIDATE_DIRS)
    return _which_or_paths(tool_name, extra)


def _find_vcvars_in_dir(install_dir: Path) -> Optional[str]:
    if not install_dir.is_dir():
        return None
    for rel in (
        Path("VC/Auxiliary/Build/vcvars64.bat"),
        Path("VC/Auxiliary/Build/vcvarsall.bat"),
        Path("VC/Auxiliary/Build/vcvars32.bat"),
    ):
        candidate = install_dir / rel
        if candidate.is_file():
            return str(candidate)
    return None


def _find_msvc_vcvars() -> Optional[str]:
    """Locate MSVC vcvars via vswhere (including prerelease) and explicit VS 18 path."""
    if VSWHERE_PATH.is_file():
        for extra_flags in ([], ["-prerelease"]):
            try:
                proc = subprocess.run(
                    [
                        str(VSWHERE_PATH),
                        *extra_flags,
                        "-latest",
                        "-products",
                        "*",
                        "-requires",
                        "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                        "-property",
                        "installationPath",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                for line in proc.stdout.splitlines():
                    found = _find_vcvars_in_dir(Path(line.strip()))
                    if found:
                        return found
            except (OSError, subprocess.SubprocessError):
                pass

    if VS18_ROOT.is_dir():
        direct = _find_vcvars_in_dir(VS18_ROOT)
        if direct:
            return direct
        try:
            for sub in sorted(VS18_ROOT.iterdir()):
                found = _find_vcvars_in_dir(sub)
                if found:
                    return found
        except OSError:
            pass
    return None


def resolve_toolchain() -> ToolchainInfo:
    """Detect MinGW, MSVC (vswhere/VS18), CMake, npm, and cargo without installing anything."""
    gpp = _find_mingw_tool("g++")
    windres = _find_mingw_tool("windres")
    make = _find_mingw_tool("mingw32-make") or _find_mingw_tool("make")
    cmake = _which_or_paths("cmake", (CMAKE_DEFAULT_BIN,))
    cl = shutil.which("cl")
    vcvars = None if cl else _find_msvc_vcvars()
    npm = shutil.which("npm")
    cargo = shutil.which("cargo")
    return ToolchainInfo(
        gpp=gpp,
        windres=windres,
        make=make,
        cmake=cmake,
        cl=cl,
        vcvars=vcvars,
        npm=npm,
        cargo=cargo,
    )


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _read_package_json(pkg_path: Path) -> dict:
    try:
        data = json.loads(pkg_path.read_text(encoding="utf-8", errors="ignore"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def is_tauri_repo(repo_dir: Path, pkg_data: Optional[dict] = None) -> bool:
    """Return True if repo_dir is a Tauri desktop app."""
    if (repo_dir / "src-tauri" / "tauri.conf.json").is_file() or (repo_dir / "tauri.conf.json").is_file():
        return True
    data = pkg_data if pkg_data is not None else _read_package_json(repo_dir / "package.json")
    deps = {
        *(data.get("dependencies") or {}).keys(),
        *(data.get("devDependencies") or {}).keys(),
    }
    scripts = data.get("scripts") or {}
    return any(k.lower().startswith("@tauri-apps/") or k.lower() == "tauri" for k in deps) or (
        isinstance(scripts, dict) and "tauri" in scripts
    )


def _is_electron_repo(pkg_data: dict) -> bool:
    deps = {
        *(pkg_data.get("dependencies") or {}).keys(),
        *(pkg_data.get("devDependencies") or {}).keys(),
    }
    scripts = pkg_data.get("scripts") or {}
    if any(
        k.lower() in ("electron", "electron-vite", "electron-forge", "@electron-forge/cli")
        or k.lower().startswith("@electron-forge/")
        for k in deps
    ):
        return True
    if isinstance(scripts, dict):
        return "electron" in scripts or any(
            "electron" in str(v).lower() for v in scripts.values() if isinstance(v, str)
        )
    return False


def select_desktop_plan(repo_dir: Path) -> Optional[DesktopPlan]:
    """Choose a build + launch plan for a desktop repo, or None if no desktop build system is found."""
    pkg_path = repo_dir / "package.json"
    if pkg_path.is_file():
        pkg_data = _read_package_json(pkg_path)
        scripts = pkg_data.get("scripts") or {}
        if is_tauri_repo(repo_dir, pkg_data):
            run_cmd = ["npm", "run", "tauri", "dev"] if isinstance(scripts, dict) and "tauri" in scripts else ["npx", "tauri", "dev"]
            return DesktopPlan(
                kind="tauri",
                working_dir=repo_dir,
                build_commands=[["npm", "install"]],
                run_command=run_cmd,
                needs_exe_discovery=False,
                required_tools=["npm", "cargo"],
                note="Tauri: npm install + tauri dev",
            )
        if _is_electron_repo(pkg_data):
            run_cmd = ["npm", "start"]
            if isinstance(scripts, dict) and "start" not in scripts and "dev" in scripts:
                run_cmd = ["npm", "run", "dev"]
            return DesktopPlan(
                kind="electron",
                working_dir=repo_dir,
                build_commands=[["npm", "install"]],
                run_command=run_cmd,
                needs_exe_discovery=False,
                required_tools=["npm"],
                note="Electron: npm install + npm start",
            )

    build_bat = repo_dir / "build.bat"
    if build_bat.is_file():
        bat_text = _read_text(build_bat).lower()
        req = []
        if "g++" in bat_text:
            req.append("g++")
        if "windres" in bat_text:
            req.append("windres")
        if not req:
            req.append("g++")
        return DesktopPlan(
            kind="build_bat",
            working_dir=repo_dir,
            build_commands=[["cmd", "/c", "build.bat"]],
            run_command=None,
            needs_exe_discovery=True,
            required_tools=req,
            note="Windows build.bat",
        )

    cmake_file = repo_dir / "CMakeLists.txt"
    if cmake_file.is_file():
        return DesktopPlan(
            kind="cmake",
            working_dir=repo_dir,
            build_commands=[["cmake", "-B", "build"], ["cmake", "--build", "build"]],
            run_command=None,
            needs_exe_discovery=True,
            required_tools=["cmake", "cxx_compiler"],
            note="CMake: cmake -B build && cmake --build build",
        )

    makefile = repo_dir / "Makefile"
    if makefile.is_file():
        mk_text = _read_text(makefile).lower()
        req = ["make"]
        if "g++" in mk_text or "cxx" in mk_text:
            req.append("g++")
        if "windres" in mk_text:
            req.append("windres")
        return DesktopPlan(
            kind="makefile",
            working_dir=repo_dir,
            build_commands=[["mingw32-make"]],
            run_command=None,
            needs_exe_discovery=True,
            required_tools=req,
            note="Makefile: mingw32-make/make",
        )

    return None


def validate_plan_toolchain(plan: DesktopPlan, toolchain: Optional[ToolchainInfo] = None) -> tuple[bool, Optional[str]]:
    """Verify required tools exist; return (True, None) or (False, exact_install_hint)."""
    tc = toolchain or resolve_toolchain()
    missing_mingw: list[str] = []

    for tool in plan.required_tools:
        if tool == "g++" and not tc.gpp:
            missing_mingw.append("g++")
        elif tool == "windres" and not tc.windres:
            missing_mingw.append("windres")
        elif tool == "make" and not tc.make:
            missing_mingw.append("mingw32-make/make")
        elif tool == "cmake" and not tc.cmake:
            return False, f"Eksik araç zinciri: CMake bulunamadı. Kurulum için: {CMAKE_HINT}"
        elif tool == "cxx_compiler" and not tc.has_cxx_compiler:
            return (
                False,
                f"Eksik araç zinciri: C/C++ derleyicisi (MSVC Build Tools veya MinGW g++) bulunamadı. "
                f"Kurulum için: {MSVC_OR_MINGW_HINT}",
            )
        elif tool == "npm" and not tc.npm:
            return False, f"Eksik araç zinciri: npm (Node.js) bulunamadı. Kurulum için: {NODE_HINT}"
        elif tool == "cargo" and not tc.cargo:
            return False, f"Eksik araç zinciri: cargo (Rust) bulunamadı. Kurulum için: {RUST_HINT}"

    if missing_mingw:
        joined = ", ".join(missing_mingw)
        return False, f"Eksik araç zinciri: MinGW ({joined}) bulunamadı. Kurulum için: {MINGW_HINT}"

    return True, None


def prepare_build_commands(plan: DesktopPlan, toolchain: Optional[ToolchainInfo] = None) -> list[list[str]]:
    """Resolve concrete executable paths in plan.build_commands using the detected toolchain."""
    tc = toolchain or resolve_toolchain()
    resolved: list[list[str]] = []
    for cmd in plan.build_commands:
        if not cmd:
            continue
        head = cmd[0].lower()
        if head == "cmake" and tc.cmake:
            resolved.append([tc.cmake, *cmd[1:]])
        elif head in ("mingw32-make", "make") and tc.make:
            resolved.append([tc.make, *cmd[1:]])
        elif head in ("npm", "npx"):
            resolved.append(resolve_node_cmd(list(cmd)))
        else:
            resolved.append(list(cmd))
    return resolved


def find_newest_executable(repo_dir: Path, since_ts: Optional[float] = None) -> Optional[Path]:
    """Find the newest .exe produced in repo root, build/, or out/ (ignoring CMakeFiles)."""
    search_roots = [repo_dir, repo_dir / "build", repo_dir / "out"]
    candidates: list[Path] = []
    seen: set[Path] = set()

    for root in search_roots:
        if not root.is_dir():
            continue
        if root == repo_dir:
            for item in root.iterdir():
                if item.is_file() and item.suffix.lower() == ".exe" and item not in seen:
                    seen.add(item)
                    candidates.append(item)
        else:
            for walk_root, dirs, files in os.walk(root, topdown=True, followlinks=False):
                dirs[:] = [d for d in dirs if d.lower() not in _EXE_SKIP_DIRS]
                wp = Path(walk_root)
                for fname in files:
                    if fname.lower().endswith(".exe"):
                        p = wp / fname
                        if p not in seen:
                            seen.add(p)
                            candidates.append(p)

    if not candidates:
        return None

    def _mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0

    if since_ts is not None:
        # Only what this build produced: falling back to an older .exe would launch a binary
        # shipped in the repo (or left from another run) that the user never approved building.
        candidates = [c for c in candidates if _mtime(c) >= since_ts - 1.0]
        if not candidates:
            return None

    return max(candidates, key=lambda p: (_mtime(p), -len(p.parts)))


def has_visible_window_for_pid(pid: int, descendant_pids: Optional[set[int]] = None) -> bool:
    """Windows only: return True if any visible top-level window belongs to pid (or its descendants)."""
    if os.name != "nt" or pid <= 0:
        return False
    target_pids = set(descendant_pids) if descendant_pids else {pid}
    target_pids.add(pid)
    try:
        user32 = ctypes.windll.user32
        found = False
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, _lparam):
            nonlocal found
            if not user32.IsWindowVisible(hwnd):
                return True
            win_pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
            if win_pid.value in target_pids:
                found = True
                return False
            return True

        user32.EnumWindows(enum_proc(_cb), 0)
        return found
    except Exception:
        return False


async def check_desktop_health(
    proc: subprocess.Popen,
    wait_seconds: float = 2.0,
    poll_interval: float = 0.25,
    descendant_fn=None,
) -> tuple[bool, bool]:
    """Wait wait_seconds verifying the process stays alive; return (is_healthy, window_found)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, wait_seconds)
    while loop.time() < deadline:
        if proc.poll() is not None:
            return False, False
        await asyncio.sleep(min(poll_interval, max(0.01, deadline - loop.time())))

    if proc.poll() is not None:
        return False, False

    descendants = descendant_fn(proc.pid) if descendant_fn else None
    window_found = has_visible_window_for_pid(proc.pid, descendants)
    return True, window_found
