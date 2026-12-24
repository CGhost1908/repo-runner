"""Fix #495: zorunlu `.env` icin sablon, depoda JSON listesi olarak duruyor (`.env.sample.json`).

Imza (safe-global/safe-client-gateway): `node --env-file=.env`; yanindaki `.env.sample.json` her degiskeni
`{name, defaultValue, required}` ile yaziyor (AUTH_TOKEN "dummy-auth-token", JWT_SECRET "dummy-secret", ...). #163 sablon
bulamayip BOS `.env` olusturuyordu, uygulama eksik degiskenleri sayip cikiyordu.
Kural: `required: true` ve `defaultValue` dolu girdiler yazilir (deponun kendi `env:generate` betigi gibi); degeri `null`
olanlar uydurulmaz. Bicim beklenen gibi degilse bos metin doner.
"""
import json
import re
from pathlib import Path

NAMES = (".env.sample.json", ".env.example.json", ".env.template.json")
_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
MAX_BYTES = 512 * 1024


def _value(raw) -> str | None:
    if isinstance(raw, bool):
        return "true" if raw else "false"
    if not isinstance(raw, (str, int, float)):
        return None
    text = str(raw)
    if re.fullmatch(r"[^\s'\"`#$\\]*", text):
        return text
    return f"'{text}'" if not re.search(r"['\r\n]", text) else None


def render(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig")) if path.stat().st_size <= MAX_BYTES else None
    except (OSError, ValueError):
        return ""
    if not isinstance(data, list):
        return ""
    lines = [f"{e['name']}={value}" for e in data
             if isinstance(e, dict) and e.get("required") is True and _KEY.fullmatch(str(e.get("name", "")))
             and (value := _value(e.get("defaultValue"))) is not None]
    return "\n".join(lines) + "\n" if lines else ""


def content(directory: Path) -> tuple[str, str]:
    """(metin, sablon adi) ya da ("", "")."""
    for name in NAMES:
        path = directory / name
        if path.is_file() and not path.is_symlink() and (text := render(path)):
            return text, name
    return "", ""
