"""Fix #849: eski indirici Google Drive'in "dosya virus taramasi icin buyuk" ara sayfasini gecemeyip dusuyor.

Kanit (Mukosame/Anime2Sketch 64b28f2): `torchtext.utils.download_from_url("https://drive.google.com/uc?id=...")` ->
`KeyError: 'content-disposition'`. Kutuphane onayi eski `download_warning` cereziyle arar; Drive artik bir HTML formu
gosteriyor. Ayni dosya formun gittigi adresten (`drive.usercontent.google.com/download?...&confirm=t`) iniyor.
Cozum: `PYTHONPATH` ile yuklenen kucuk bir `sitecustomize.py`, YALNIZ `drive|docs.google.com/uc?id=` isteklerini o adrese
cevirir. Dosya kimligi uygulamanin kendi kodundan gelir; depoya ve kurulu pakete dokunulmaz. Kosu basina bir kez, yerelde.
"""
import os
import re
from pathlib import Path
from typing import Optional

RETRY_KEY = "drive_confirm_retry"
TAIL_LINES = 80
_ERROR = re.compile(r"KeyError: 'content-disposition'", re.IGNORECASE)
_DRIVE = re.compile(r"https?://(?:drive|docs)\.google\.com/uc\?")
_SCRIPT = '''"""Repo Runner Fix #849: Google Drive buyuk dosya onayi."""
try:
    from urllib.parse import parse_qs, urlencode, urlsplit

    import requests

    _request = requests.Session.request

    def _confirmed(url):
        parts = urlsplit(str(url))
        ids = parse_qs(parts.query).get("id")
        if parts.hostname not in ("drive.google.com", "docs.google.com") or parts.path != "/uc" or not ids:
            return url
        return "https://drive.usercontent.google.com/download?" + urlencode({"id": ids[0], "export": "download", "confirm": "t"})

    def request(self, method, url, *args, **kwargs):
        return _request(self, method, _confirmed(url), *args, **kwargs)

    requests.Session.request = request
except ImportError:
    pass
'''


def write_script(folder: Optional[Path] = None) -> Path:
    """Betigi yazar, PYTHONPATH'e eklenecek klasoru dondurur."""
    target = folder or Path.home() / ".repo-runner" / "shims" / "drive-confirm"
    path = target / "sitecustomize.py"
    target.mkdir(parents=True, exist_ok=True)
    if not path.is_file() or path.read_text(encoding="utf-8") != _SCRIPT:
        path.write_text(_SCRIPT, encoding="utf-8", newline="")
    return target


def plan_retry(run: dict, lines, svc: dict) -> Optional[dict]:
    """Ayni komutlu servis ya da None; donerse `run[RETRY_KEY]` ve PYTHONPATH (`run["retry_env"]`) yazilir."""
    from backend.services.named_env_retry import ENV_KEY
    cmd = str(svc.get("run_command") or "")
    text = "\n".join(str(x) for x in list(lines or [])[-TAIL_LINES:])
    if run.get(RETRY_KEY) or not cmd or cmd.startswith("docker ") or not (_ERROR.search(text) and _DRIVE.search(text)):
        return None
    try:
        folder = write_script()
    except OSError:
        return None
    given = run.get(ENV_KEY) or {}
    before = given.get("PYTHONPATH") or os.environ.get("PYTHONPATH") or ""
    run[RETRY_KEY] = True
    run[ENV_KEY] = {**given, "PYTHONPATH": os.pathsep.join(p for p in (str(folder), before) if p)}
    return {**svc, "install_command": None}
