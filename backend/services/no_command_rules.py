"""Fix #540 ve sonrasi: algilama komutsuz bittiginde sirayla denenen, kaniti depodan alinan kurallar.

Yalniz calistirma komutu OLMAYAN ve kapsam disi sayilmamis sonuca uygulanir; komutu olan reponun plani degismez.
Her kural `(repo_dir, port, info) -> StackInfo | None` bicimindedir; ilk sonuc kazanir.
"""
from dataclasses import replace
from pathlib import Path
from typing import Optional

from backend.services.scope import OUT_OF_SCOPE_REASONS
from backend.services.stack_info import StackInfo

_PYTHON_FRAMEWORKS = {"generic_python", "fastapi", "flask", "django", "streamlit", "gradio", "pywebview"}


def has_command(info: StackInfo) -> bool:
    return bool(info.run_command) or any(s.get("run_command") for s in info.services or [])


def with_python_command(info: StackInfo, port: int, run: str, install: Optional[str], note: str,
                        framework: Optional[str] = None, entrypoint: Optional[str] = None,
                        working_dir: Optional[str] = None) -> StackInfo:
    """Ayni yigin, bulunan komutla: arka uc servisi de ayni komutu tasir, oteki servisler degismez."""
    framework = framework or info.framework
    install = install or info.install_command
    backend = {"id": "backend", "role": "backend", "name": f"Backend Service ({framework.upper()})",
               "framework": framework, "working_dir": working_dir or ".", "install_command": install,
               "run_command": run, "port": port, "enabled": True}
    others = [s for s in info.services or [] if s.get("role") != "backend"]
    return replace(info, framework=framework, is_standard=True, install_command=install, run_command=run,
                   entrypoint=entrypoint or info.entrypoint, services=[backend, *others],
                   detected_files=[*(info.detected_files or []), note])


def _console_server(repo_dir: Path, port: int, info: StackInfo) -> Optional[StackInfo]:
    from backend.services.console_server import console_server
    if info.framework not in _PYTHON_FRAMEWORKS:
        return None
    found = console_server(repo_dir, port)
    if not found:
        return None
    note = f"Fix #540: web sunucusunu paketin konsol betiği açıyor ({found.module}): {found.script}"
    return with_python_command(info, port, found.command, found.install, note, entrypoint=found.script)


def web_ui_script(repo_dir: Path, port: int, info: StackInfo) -> Optional[StackInfo]:
    """Kutuphane/CLI karari oncesi: betigin acikca WEB ARAYUZU alt komutu varsa (`erasedub webui`) depo uygulamadir.

    Genel `serve` sayilmaz: girdi dosyasi isteyen gelistirici araclarinda da vardir (mkdocs benzeri)."""
    from backend.services.console_server import UI_COMMANDS
    if has_command(info):
        return None
    found = _console_server(repo_dir, port, info)
    words = (found.run_command or "").split() if found else []
    return found if len(words) > 1 and words[1] in UI_COMMANDS else None


def _python_entry(repo_dir: Path, port: int, info: StackInfo) -> Optional[StackInfo]:
    from backend.services.python_entry import python_entry
    service = next((s for s in info.services or [] if s.get("role") == "backend"), {})
    if info.framework not in _PYTHON_FRAMEWORKS or service.get("working_dir", ".") != ".":
        return None
    found = python_entry(repo_dir, port, info.framework == "gradio")
    if not found:
        return None
    note = f"Fix #541: sunucuyu açan betik {found.path} (depodaki başlatma satırı ya da tek aday)"
    return with_python_command(info, port, found.command, None, note, found.framework, found.path)


def _own_dockerfile(repo_dir: Path, port: int, info: StackInfo) -> Optional[StackInfo]:
    """Python uygulamasi yerel girissiz ama kok Dockerfile onu baslatiyor (gramps-web-api, shopasource, datacube-ows)."""
    from backend.services.polyglot import dockerfile_stack
    if info.framework not in _PYTHON_FRAMEWORKS:
        return None
    note = "Fix #542: Python giriş dosyası bulunamadı; uygulamayı depodaki Dockerfile başlatıyor"
    found = dockerfile_stack(repo_dir, port, list(info.detected_files or []), note)
    return replace(found, env_vars=info.env_vars, ai_requirements=info.ai_requirements) if found else None


def _subdir_apps(repo_dir: Path, port: int, info: StackInfo) -> Optional[StackInfo]:
    from backend.services.detector import StackDetector
    from backend.services.subdir_apps import subdir_stack
    if info.framework != "unknown":
        return None
    return subdir_stack(repo_dir, port, info, lambda path, p: StackDetector().analyze(path, p))


def _makefile(repo_dir: Path, port: int, info: StackInfo) -> Optional[StackInfo]:
    from backend.services.makefile_serve import makefile_serve
    if info.framework not in ("unknown", "generic_python"):
        return None
    found = makefile_serve(repo_dir, port)
    if not found:
        return None
    note = f"Fix #546: sunucu komutu Makefile'ın `{found.target}` hedefinden alındı"
    return with_python_command(info, port, found.run, found.build, note, "generic_python")


def _compose_app(repo_dir: Path, port: int, info: StackInfo) -> Optional[StackInfo]:
    from backend.services.compose_app import compose_app
    found = compose_app(repo_dir, port)
    if not found:
        return None
    note = f"Fix #547: uygulamayı compose'un `{found.service}` servisinin kendi Dockerfile'ı başlatıyor"
    return with_python_command(replace(info, has_dockerfile=True), port, found.run, found.install, note, "dockerfile")


RULES = (_console_server, _python_entry, _own_dockerfile, _subdir_apps, _makefile, _compose_app)


def apply(repo_dir: Path, port: int, info: StackInfo) -> StackInfo:
    if has_command(info) or info.framework in OUT_OF_SCOPE_REASONS:
        return info
    found = next((r for rule in RULES if (r := rule(repo_dir, port, info))), None)
    if found:
        return found
    from backend.services.scope_rules import out_of_scope
    return out_of_scope(repo_dir, info) or info
