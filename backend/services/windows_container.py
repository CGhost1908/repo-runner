"""Fix #225+: Windows'a ozgu hatada AYNI kurulum/calistirma komutu ekosistemin resmi Linux imajinda bir kez denenir.

Yol (b): yerel deneme basarisiz olduktan sonra, calisma gunlugundeki imzaya gore TEK ve sinirli konteyner yeniden
denemesi. Repo sinyaliyle algilama (a) secilmedi: imzalarin cogu (pnpm deposu, `spawn pnpm`, `lsof`, `npm` yok)
depoda gorunmez, yalniz calisinca gorunur. Ust sinir 1: `run[RETRY_KEY]` ilk planda yazilir, ikinci cagri None doner.

Yalniz Windows'ta (`os.name == "nt"`) ve Docker varken calisir; baska her yerde ve imza yoksa `plan_retry` None doner
ve yerel yol birebir eskisi gibi kalir. Sistem programi kurulmaz; arac kurulumu yalniz konteynerin icinde (apt-get).
Repoya ozel deger yoktur; ailelerin hepsi genel bir desenle taninir.
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from backend.services import case_safe_container, container_node, container_script_app, distro_requirements, node_engine_range, node_rust_image, pkg_resources_dep, wasm_pack_step

RETRY_KEY = "container_retry"
TAIL_LINES = 150

# Konteynerin icinde kurulabilen araclar -> apt paketleri (yalniz konteyner icinde; yerel sistem degismez).
APT_PACKAGES = {
    "lsof": "lsof", "fuser": "psmisc", "netstat": "net-tools", "ss": "iproute2", "rsync": "rsync",
    "zip": "zip", "unzip": "unzip", "make": "make", "msgfmt": "gettext", "npm": "nodejs npm", "npx": "nodejs npm",
    "node": "nodejs",
}
_NODE_TOOLS = ("npm", "npx", "node")  # Fix #783: apt surumu yalniz yedek
_PM = ("pnpm", "npm", "yarn", "npx", "bun")
# Fix #227: Windows'ta bulunmayan POSIX araclari (izin listesi; Linux imajinda zaten var ya da apt ile kurulur).
POSIX_TOOLS = frozenset({"lsof", "fuser", "netstat", "ss", "kill", "pkill", "pgrep", "ps", "grep", "sed", "awk", "rm",
                         "cp", "mv", "chmod", "touch", "cat", "ls", "which", "uname", "rsync", "zip", "unzip"})


@dataclass(frozen=True)
class Signature:
    family: str   # "pnpm_store" | ...
    fix: str      # "#225" | ...
    tool: str = ""  # imzadan okunan arac adi (yalniz izin listesindeki degerler)


_PNPM_STORE = re.compile(r"ERR_PNPM_ENOENT[^\n]*[A-Za-z]:\\")
# Fix #226: Windows'ta cmd.exe `bin/x.js` gibi yolu komut sanir; Node `spawn pnpm` .cmd kabugunu bulamaz.
_CMD_RESOLUTION = re.compile(
    r"spawn (?:pnpm|npm|yarn|npx|bun)(?:\.cmd)? ENOENT|'[^'\s]+' is not recognized as an internal or external command")


_POSIX_TOOL = re.compile(
    r"Executable not found in \$PATH: \"([A-Za-z0-9_.-]+)\"|spawn ([A-Za-z0-9_.-]+) ENOENT|"
    r"'([A-Za-z0-9_.-]+)' is not recognized as an internal or external command")


def _posix_tool(text: str) -> str:
    for m in _POSIX_TOOL.finditer(text):
        name = next((g for g in m.groups() if g), "").lower()
        if name in POSIX_TOOLS:
            return name
    return ""


# Fix #228: betigin kendisi Windows kabugunu reddeder (MINGW/MSYS/Git Bash/WSL uyarisi) ya da bash/sh yok.
_POSIX_GUARD = re.compile(
    r"running under (?:MINGW|MSYS|CYGWIN)|\b(?:MINGW|MSYS)\w*_NT\b|needs? WSL2?\b|requires? WSL2?\b|"
    r"(?:Git Bash|MSYS)[^\n]{0,40}(?:not supported|unsupported|cannot continue)|"
    r"'(?:bash|sh)(?:\.exe)?' is not recognized as an internal or external command", re.IGNORECASE)


# Fix #229: Python derleme/kurulum adimi `subprocess.<fn>(["npm", ...])` ile .cmd kabuguna ihtiyac duyan araci cagirir;
# Windows'ta `FileNotFoundError: [WinError 2]`. Arac yalniz konteynerde apt ile kurulabilen izin listesindendir.
_WINERROR2 = re.compile(r"FileNotFoundError: \[WinError 2\]")
_SUBPROC_TOOL = re.compile(r"(?:check_call|check_output|run|call|Popen)\(\s*\[\s*[\"']([A-Za-z0-9_.-]+)[\"']")


def _python_build_tool(text: str) -> str:
    if not _WINERROR2.search(text):
        return ""
    for m in _SUBPROC_TOOL.finditer(text):
        if m.group(1).lower() in APT_PACKAGES:
            return m.group(1).lower()
    return ""


# Fix #341: pip, kaynaktan derledigi C/C++ eklentisinin sistem basligini (`poppler/cpp/x.h` gibi) Windows'ta bulamaz
# (MSVC C1083); Linux imajinda ayni paket apt ile gelir. Apt paket adlari YALNIZ deponun kendi `packages.txt`
# (Streamlit Cloud / Hugging Face kuralı: her satir bir Debian paketi) dosyasindan okunur; baslik->paket tahmini yapilmaz.
_C_HEADER = re.compile(r"fatal error C1083: Cannot open include file: '([^']+\.h(?:pp|xx)?)'", re.IGNORECASE)
_WHEEL_FAILED = re.compile(r"Failed building wheel for|failed-wheel-build-for-install|Failed to build ", re.IGNORECASE)
_DEB_NAME = re.compile(r"[a-z0-9][a-z0-9+.\-]{0,63}")
# Fix #778 (django-bolt/django-bolt 380951c.log): pip, kaynaktan derledigi Rust/C eklentisinde Windows'un derleyici
# takimini bulamaz (NASM, link.exe, MSVC Build Tools); Linux imajinda gcc zaten vardir. Rust'a ihtiyac depodan okunur.
_NATIVE_TOOLCHAIN = re.compile(
    r"NASM command not found|linker `link\.exe` not found|Microsoft Visual C\+\+ [\d.]+ or greater is required|"
    r"Unable to find vcvarsall\.bat", re.IGNORECASE)
_RUST_BACKENDS = re.compile(r"maturin|setuptools[-_]rust", re.IGNORECASE)
RUSTUP = ("{ curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal && . $HOME/.cargo/env; } || "
          "echo 'UYARI: rust kurulamadi, devam ediliyor'")


def _needs_rust(pkg_dir: Path) -> bool:
    """Paket kokunde Cargo.toml var ya da pyproject.toml derleme arka ucu olarak maturin/setuptools-rust istiyor."""
    try:
        if (pkg_dir / "Cargo.toml").is_file():
            return True
        pyproject = pkg_dir / "pyproject.toml"
        return pyproject.is_file() and bool(_RUST_BACKENDS.search(pyproject.read_text(encoding="utf-8", errors="ignore")))
    except OSError:
        return False


# Fix #460: bu ailelerde paket ve surum deponun kendi Linux bildiriminden (packages.txt, Dockerfile) okunur.
LINUX_PYTHON_FAMILIES = ("posix_module", "geo_library", "linux_strftime")
PACKAGES_FILE = "packages.txt"
MAX_APT_PACKAGES = 40


def _apt_packages_file(repo_dir: Path, wd: str) -> list[str]:
    """Calisma dizinindeki (yoksa kokteki) packages.txt'den gecerli Debian paket adlari; yoksa bos."""
    for base in dict.fromkeys([repo_dir / wd if wd else repo_dir, repo_dir]):
        f = base / PACKAGES_FILE
        try:
            if not f.is_file():
                continue
            lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        names = [t for t in (ln.split("#")[0].strip() for ln in lines) if _DEB_NAME.fullmatch(t)]
        return list(dict.fromkeys(names))[:MAX_APT_PACKAGES]
    return []


# Fix #460: POSIX'e ozgu standart kutuphane modulu (Windows CPython'da yoktur); ayni uygulama Linux imajinda calisir.
_POSIX_MODULE = re.compile(r"(?:ModuleNotFoundError|ImportError): No module named "
                           r"'(?:fcntl|pwd|grp|termios|resource|pty|syslog|spwd|readline|_?curses)'")


# Fix #462: GeoDjango (django.contrib.gis) GDAL/GEOS sistem kitapligini ister; pip ile gelmez. Django belgesindeki
# Debian paketleri: `binutils libproj-dev gdal-bin`. Surec StatReloader yuzunden hayatta kalabilir.
_GEO_LIBRARY = re.compile(r"Could not (?:find|import) the (?:GDAL|GEOS) library")
GEO_PACKAGES = ("binutils", "libproj-dev", "gdal-bin")

# Fix #463: Windows mutlak yolu ESM adresi olarak yukleniyor (`C:/...` -> protokol 'c:'); Linux yolunda sorun yoktur.
_ESM_DRIVE_PATH = re.compile(r"absolute paths must be valid file:// URLs\. Received protocol '[a-z]:'", re.IGNORECASE)


# Fix #594 (abrahamalen/alen-abraham.github.io): `strftime("%-d")` glibc uzantisidir; Windows'ta ValueError verir.
_STRFTIME_ERROR = re.compile(r"^ValueError: Invalid format string", re.MULTILINE)
_GLIBC_FORMAT = re.compile(r"%-[a-zA-Z]")


def _venv_python(pkg_dir: Path) -> str:
    """Yerel sanal ortamin surumu ("3.13"): ayni bagimliliklar o surumle kurulabildi; okunamazsa bos."""
    try:
        m = re.search(r"^version(?:_info)?\s*=\s*(3\.\d+)", (pkg_dir / ".venv" / "pyvenv.cfg").read_text(encoding="utf-8"), re.M)
    except (OSError, UnicodeDecodeError):
        return ""
    return m.group(1) if m else ""


def _linux_python_image(repo_dir: Path, wd: str) -> str:
    """Fix #460: once deponun Dockerfile'indaki Python surumu (requires-python'a uyuyorsa), sonra yerel venv surumu."""
    from backend.services import dockerfile_facts
    from backend.services.env_manager import EnvManager
    pkg_dir = repo_dir / wd if wd else repo_dir
    bounds = EnvManager.declared_python_range(pkg_dir)
    for ver in (dockerfile_facts.python_version(repo_dir, wd), _venv_python(pkg_dir)):
        if ver and EnvManager.python_in_range(ver, bounds):
            return f"python:{ver}"
    return _python_image(pkg_dir)


def _python_image(pkg_dir: Path) -> str:
    """Bildirilen requires-python araligina uyan en yuksek 3.x etiketi (3.8-3.13); aralik yoksa `python:3`."""
    from backend.services.env_manager import EnvManager
    bounds = EnvManager.declared_python_range(pkg_dir)
    if bounds:
        for minor in range(13, 7, -1):
            if EnvManager.python_in_range(f"3.{minor}", bounds):
                return f"python:3.{minor}"
    return "python:3"


def _is_windows() -> bool:
    return os.name == "nt"


def windows_signature(lines) -> Signature | None:
    """Calisma gunlugunun son satirlarindan Windows'a ozgu imzayi okur; yoksa None. Saf ve deterministik."""
    text = "\n".join(str(x) for x in list(lines or [])[-TAIL_LINES:])
    if case_safe_container.SIGNATURE.search(text):  # tek careyi (kaynagin tasinmasi) gerektirdigi icin once bakilir
        return Signature("case_collision", "#530")
    if _PNPM_STORE.search(text):
        return Signature("pnpm_store", "#225")
    if _POSIX_GUARD.search(text):
        return Signature("posix_guard", "#228")
    if tool := _posix_tool(text):
        return Signature("posix_tool", "#227", tool)
    if _CMD_RESOLUTION.search(text):
        return Signature("cmd_resolution", "#226")
    if tool := _python_build_tool(text):
        return Signature("python_build_tool", "#229", tool)
    if _C_HEADER.search(text) and _WHEEL_FAILED.search(text):
        return Signature("system_header", "#341")
    if _NATIVE_TOOLCHAIN.search(text) and _WHEEL_FAILED.search(text):
        return Signature("native_toolchain", "#778")
    if _POSIX_MODULE.search(text):
        return Signature("posix_module", "#460")
    if _GEO_LIBRARY.search(text):
        return Signature("geo_library", "#462")
    if _STRFTIME_ERROR.search(text) and _GLIBC_FORMAT.search(text):
        return Signature("linux_strftime", "#594")
    if _ESM_DRIVE_PATH.search(text):
        return Signature("esm_drive_path", "#463")
    if wasm_pack_step.SIGNATURE.search(text):
        return Signature("wasm_pkg", "#531")
    return None


def _strip_env(cmd: str) -> str:
    return re.sub(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)+", "", (cmd or "").strip())


def _first(cmd: str | None) -> str:
    parts = _strip_env(cmd or "").split()
    return parts[0].lower() if parts else ""


def _is_node_service(svc: dict) -> bool:
    return _first(svc.get("install_command")) in _PM or _first(svc.get("run_command")) in _PM


def _apt_prefix(tool: str, extra: tuple = ()) -> str:
    pkgs = " ".join(dict.fromkeys([*([APT_PACKAGES[tool]] if tool in APT_PACKAGES else []), *extra]))
    if not pkgs:
        return ""
    install = f"apt-get install -y --no-install-recommends {pkgs}"
    if len(extra) > 1:  # Fix #460: bir adin bu Debian surumunde olmamasi otekileri dusurmesin
        install = f"({install} || for p in {pkgs}; do apt-get install -y --no-install-recommends $p; done)"
    return (f"(apt-get update && {install} || "
            f"echo 'UYARI: apt ile arac kurulamadi, devam ediliyor'); ")


def _node_container(svc: dict, repo_dir: Path, sig: Signature, lines=()) -> dict | None:
    from backend.services import node_pm
    wd = node_pm._container_workdir(svc.get("working_dir"))
    pkg_dir = (repo_dir / wd).resolve() if wd else repo_dir.resolve()
    major = node_pm.declared_node_major(pkg_dir)
    if major is None and (native := node_pm.native_node_major()) is not None:
        major = node_engine_range.container_major(lines, pkg_dir, native)  # Fix #662
    if major is None or not node_pm.docker_node_tag_exists(node_pm.node_image_tag(pkg_dir, major)):
        return None
    pm = _first(svc.get("install_command")) if _first(svc.get("install_command")) in _PM else _first(svc.get("run_command"))
    svc = container_script_app.direct_app(svc, repo_dir, wd) or svc  # Fix #874: docker compose isteyen bash betigi yerine uye uygulama
    pre = "npm i -g bun; " if pm == "bun" else ""
    pre += _apt_prefix(sig.tool) if sig.tool else ""
    wasm = wasm_pack_step.prelude(repo_dir)  # Fix #531
    if sig.family == "wasm_pkg" and not wasm:
        return None
    out = node_pm.containerize_node_service(svc, repo_dir, major, pre=pre + wasm)
    if sig.family != "case_collision":
        return out
    command = case_safe_container.clone_inside(out.get("run_command") or "", repo_dir)
    return {**out, "run_command": command} if command else None


def _is_python_service(svc: dict) -> bool:
    return _first(svc.get("install_command")) in ("pip", "pip3", "python", "python3") or \
        _first(svc.get("run_command")) in ("python", "python3")


def _tool_prelude(tool: str, extra: tuple, repo_dir: Path) -> str:
    node = container_node.prelude(container_node.major_in(repo_dir)) if tool in _NODE_TOOLS else ""
    apt = _apt_prefix("" if node else tool, extra).rstrip("; ")
    return "; ".join(part for part in (node, apt) if part)


def _python_container(svc: dict, repo_dir: Path, sig: Signature) -> dict | None:
    """Resmi `python:3` imaji; ayni pip kurulumu ve calistirma komutu, eksik arac yalniz konteynerde apt ile.
    Fix #341 (`system_header`): paketler deponun packages.txt'sinden, imaj requires-python'a uyan surumden."""
    from backend.services import node_pm, polyglot
    wd = node_pm._container_workdir(svc.get("working_dir"))
    image, extra, rust = "python:3", (), False
    if sig.family == "system_header":
        extra = tuple(_apt_packages_file(repo_dir, wd or ""))
        if not extra:
            return None  # packages.txt yok: hangi Debian paketinin gerektigi tahmin edilmez
        image = _python_image(repo_dir / wd if wd else repo_dir)
    elif sig.family == "native_toolchain":  # Fix #778
        from backend.services import dockerfile_facts
        extra = tuple(dict.fromkeys([*_apt_packages_file(repo_dir, wd or ""), *dockerfile_facts.apt_packages(repo_dir, wd or "")]))
        image = _linux_python_image(repo_dir, wd or "")
        rust = _needs_rust(repo_dir / wd if wd else repo_dir)
    elif sig.family in LINUX_PYTHON_FAMILIES:
        from backend.services import dockerfile_facts
        geo = GEO_PACKAGES if sig.family == "geo_library" else ()
        extra = tuple(dict.fromkeys([*geo, *_apt_packages_file(repo_dir, wd or ""),
                                     *dockerfile_facts.apt_packages(repo_dir, wd or "")]))
        image = _linux_python_image(repo_dir, wd or "")
    cd = f"cd {wd} && " if wd else ""
    install = svc.get("install_command")
    run = _strip_env(svc["run_command"])
    if install and not re.fullmatch(r"[\w .,=:/\\@+<>~*-]+", install):
        return None  # kabuk metakarakteri: komut aynen tasinamaz
    if _first(install) == "uv":  # Fix #594: resmi Python imajinda uv yok; yalniz konteynere kurulur
        install = f"pip install -q uv && {install}"
    install = distro_requirements.container_install(install, repo_dir / (wd or ""))  # Fix #661
    if _first(svc.get("install_command")) in ("pip", "pip3", "python", "python3"):
        install = f"{install} && {pkg_resources_dep.container_step()}"  # Fix #666
    cmd = polyglot._containerize(repo_dir, svc["port"], image, f"{cd}{install}" if install else None,
                                 f"{cd}{run}" if not install else run, app_port=svc["port"],
                                 pre="; ".join(p for p in (_tool_prelude(sig.tool, extra, repo_dir), RUSTUP if rust else "") if p))
    return {**svc, "framework": f"{svc.get('framework', 'python')}_docker", "install_command": None, "run_command": cmd}


def container_service(svc: dict, repo_dir: Path, sig: Signature, lines=()) -> dict | None:
    """Ayni kurulum/calistirma komutunun resmi Linux imajinda kosan hali; uygulanamazsa None."""
    if not svc.get("run_command") or str(svc.get("framework", "")).endswith("_docker"):
        return None
    if _first(svc.get("run_command")) == "docker" or _first(svc.get("install_command")) == "docker":
        return None
    if sig.family in ("python_build_tool", "system_header", "native_toolchain", *LINUX_PYTHON_FAMILIES):
        return _python_container(svc, repo_dir, sig) if _is_python_service(svc) else None
    if _is_node_service(svc):
        return _node_container(svc, repo_dir, sig, lines)
    return None


GEO_SIGNATURE = Signature("geo_library", "#462")  # Fix #911: log beklemeden dogrudan secilen imza


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path, own_image: bool = True,
               sig: Signature | None = None) -> tuple[dict, Signature] | None:
    """Tek yeniden deneme karari. Kosullar: Windows + Docker + bu kosuda henuz denenmemis + taninan imza + uygulanabilir
    konteyner. Donerse `run[RETRY_KEY]` yazilir (ust sinir 1); donmezse hicbir sey degismez."""
    if run.get(RETRY_KEY) or not _is_windows() or not shutil.which("docker"):
        return None
    sig = sig or windows_signature(lines)  # Fix #911: onceden bilinen imza (GeoDjango + GDAL yok) gunluk beklemez
    if sig is None and _is_node_service(svc) and case_safe_container.tree_collides(repo_dir):  # Fix #530
        sig = Signature("case_collision", "#530")
    if sig is None:
        return None
    out = node_rust_image.plan(svc, repo_dir) if own_image and _is_node_service(svc) else None  # Fix #688
    out = out or container_service(svc, repo_dir, sig, run.get("logs") or lines)
    if out is None:
        return None
    run[RETRY_KEY] = sig.family
    return out, sig


SERVICE_RETRY_KEY = "service_container_retry"


def retryable_while_alive(run: dict, lines) -> bool:
    """Fix #462: surec hayatta ama sunucu kurulamadi. Yalniz uygulamanin acilisini kesin olduren imza (GDAL/GEOS
    kitapligi) sayilir; oteki imzalar calisan bir uygulamanin gunlugunde de gorulebilir."""
    sig = windows_signature(lines)
    return not run.get(RETRY_KEY) and sig is not None and sig.family == "geo_library"


def plan_service_retry(run: dict, lines, svc: dict, repo_dir: Path) -> tuple[dict, Signature] | None:
    """Fix #461: cok servisli kosuda YALNIZ bu servis icin `plan_retry`; ust sinir servis basina 1. `lines` yalniz bu
    servisin satirlaridir (baska servisin imzasi bunu konteynere tasimaz). Oteki servislerin kaydina dokunulmaz."""
    done = run.get(SERVICE_RETRY_KEY, {})
    if svc["id"] in done:
        return None
    plan = plan_retry({"logs": run.get("logs")}, lines, svc, repo_dir, own_image=False)  # Fix #662: kurulum satirlari servis oneki tasimaz
    if plan is not None:
        run[SERVICE_RETRY_KEY] = {**done, svc["id"]: plan[1].family}
    return plan
