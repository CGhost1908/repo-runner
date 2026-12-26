"""Fix #877: uygulama KURULU bir paketin icinde surum uyumsuzluguyla duserse paketler deponun son commit tarihine gore kurulur.

Kanit (techtrainer20/hugging_face_code_AI ef958e7): requirements.txt'te hepsi sabit (`gradio==4.44.1`), ama onun getirdigi
`starlette` yazili degil; 1.7.0 kuruldu, `jinja2/utils.py: TypeError: unhashable type: 'dict'` ile dustu. Kurulumdaki tarihli
cozum yalniz sabitsiz satir varsa calisir. Burada dolayli bagimliliklar da o tarihe cekilir, sabit surumler degismez.
Imza: son karesi site-packages icinde olan bir TypeError/AttributeError/ImportError; ag, dosya, ayar hatalari sayilmaz.
"""
import re
from pathlib import Path
from typing import Callable, Optional

RETRY_KEY = "dated_packages_retry"
_FRAME = re.compile(r'^\s*File "([^"]+)", line \d+')
_MISMATCH = re.compile(r"^(?:TypeError|AttributeError|ImportError): ")
_TRACE_START = "Traceback (most recent call last):"
_NATIVE_IMPORT = re.compile(r"DLL load failed|cannot open shared object|\.so\b", re.IGNORECASE)


def crashed_inside_a_package(lines) -> bool:
    frame = ""
    for line in map(str, lines or ()):
        if _TRACE_START in line:
            frame = ""
        elif match := _FRAME.match(line):
            frame = match[1].replace("\\", "/")
        elif _MISMATCH.match(line) and "/site-packages/" in frame and not _NATIVE_IMPORT.search(line):
            return True
    return False


def plan_retry(run: dict, lines, svc: dict, reinstall: Callable[[], bool]) -> Optional[dict]:
    """Ayni komutlu servis ya da None. `reinstall` tarihli kurulumu yapar; yapamazsa yeniden denenmez."""
    command = str(svc.get("run_command") or "")
    if run.get(RETRY_KEY) or not command or command.startswith("docker ") or not crashed_inside_a_package(lines):
        return None
    run[RETRY_KEY] = True
    return {**svc, "install_command": None} if reinstall() else None


def reinstaller(env_manager, work_dir: Path, install_command: Optional[str], log, run_id: str) -> Callable[[], bool]:
    def run() -> bool:
        python = env_manager.get_python_bin(work_dir)
        return bool(install_command and Path(python).is_file() and env_manager._try_temporal_install(
            work_dir, python, install_command, log, run_id, pinned_too=True))
    return run
