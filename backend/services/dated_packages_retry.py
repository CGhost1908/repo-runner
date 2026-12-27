"""Fix #877: uygulama KURULU bir paketin icinde surum uyumsuzluguyla duserse paketler sabit surumlerin yayin tarihine gore kurulur.

Kanit (techtrainer20/hugging_face_code_AI ef958e7): requirements.txt'te hepsi sabit (`gradio==4.44.1`), ama onun getirdigi
`starlette` yazili degil; 1.7.0 kuruldu, `jinja2/utils.py: TypeError: unhashable type: 'dict'` ile dustu. Kurulumdaki tarihli
cozum yalniz sabitsiz satir varsa ve son commit eskiyse calisir; bu deponun commit'i 2026-12-04, sabitleri 2024. Burada dolayli
bagimliliklar en yeni sabit surumun PyPI yayin tarihine cekilir (starlette 0.38.6), sabit surumler degismez.
Imza: son karesi site-packages icinde olan bir TypeError/AttributeError/ImportError; ag, dosya, ayar hatalari sayilmaz.
"""
import json
import re
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from backend.services.stack_info import read_text_any

RETRY_KEY = "dated_packages_retry"
_FRAME = re.compile(r'^\s*File "([^"]+)", line \d+')
_MISMATCH = re.compile(r"^(?:TypeError|AttributeError|ImportError): ")
_PIN = re.compile(r"^([A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?\s*==\s*([\w.!+-]+)\s*(?:[;#].*)?$", re.MULTILINE)
_REQ_FILE = re.compile(r"-r\s+(\S+)")
_MAX_PINS = 40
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


def _release_date(name: str, version: str) -> Optional[str]:
    try:
        with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=10) as response:
            files = json.load(response)["urls"]
        return min(f["upload_time"][:10] for f in files)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def newest_pin_date(req_file: Path) -> Optional[str]:
    """`ad==surum` satirlarinin en yeni PyPI yayin gunu; biri bile okunamazsa None (tahmin yok)."""
    pins = _PIN.findall(read_text_any(req_file)) if req_file.is_file() else []
    if not pins or len(pins) > _MAX_PINS:
        return None
    dates = [_release_date(name, version) for name, version in pins]
    return max(dates) if all(dates) else None


def reinstaller(env_manager, work_dir: Path, install_command: Optional[str], log, run_id: str) -> Callable[[], bool]:
    def run() -> bool:
        python = env_manager.get_python_bin(work_dir)
        req = _REQ_FILE.search(install_command or "")
        date = newest_pin_date(work_dir / req[1]) if req and Path(python).is_file() else None
        return bool(date and env_manager._try_temporal_install(work_dir, python, install_command, log, run_id, pin_date=date))
    return run
