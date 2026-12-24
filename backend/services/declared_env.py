"""Fix #533/#534: depoda bildirilmis ama uygulamanin istedigi bicimde verilmemis ortam degiskenleri (named_env_retry kullanir).

Kanit (All-Rated-Extreme-Demon-List/aredl-backend-v2 551180a):
  #533 `Failed to start JWT encoding key: Base64 error: Invalid symbol 45, offset 8.`; `.env.example` ornegi
       `JWT_SECRET="insecure-do-not-use-in-production"` base64 degil (8. karakter '-', kod 45).
  #534 ardindan `Missing required config secret: DISCORD_BOT_TOKEN`; compose adi `${DISCORD_BOT_TOKEN}` diye verir, hicbir
       ornekte yoktur. Compose boyle bir adi BOS degerle tanimlar; is akisi ise `${{ vars.X || '@hourly' }}` varsayilani yazar.
"""
import base64
import re
from pathlib import Path

from backend.services import sidecars
from backend.services.compose_full_env import _is_app, _load, _pairs

_BAD_SYMBOL = re.compile(r"\bInvalid (?:symbol|byte) (\d{1,3}), offset (\d{1,4})\b")
_BASE64_WORD = re.compile(r"base64", re.IGNORECASE)
_BASE64_CHARS = re.compile(r"[A-Za-z0-9+/]*")
_REFERENCE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)(?::?-)?\}")
_WORKFLOW_DEFAULT = re.compile(r"\$\{\{\s*vars\.([A-Z][A-Z0-9_]*)\s*\|\|\s*'([^'\n]*)'\s*\}\}")
_MAX_FILE = 200_000


def base64_values(lines, values: dict[str, str]) -> dict[str, str]:
    """Hatanin gosterdigi karakter ve konum TEK bir ornek degere uyuyorsa o degerin base64 hali; yoksa {}."""
    for line in reversed([str(x) for x in lines or ()]):
        m = _BAD_SYMBOL.search(line) if _BASE64_WORD.search(line) else None
        if m:
            code, at = int(m.group(1)), int(m.group(2))
            hits = {k: v for k, v in values.items()
                    if len(v) > at and ord(v[at]) == code and _BASE64_CHARS.fullmatch(v[:at])}
            return {k: base64.b64encode(v.encode()).decode() for k, v in hits.items()} if len(hits) == 1 else {}
    return {}


def _workflow_defaults(repo_dir: Path) -> dict[str, str]:
    folder, out = repo_dir / ".github" / "workflows", {}
    for f in sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")]) if folder.is_dir() else []:
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")[:_MAX_FILE]
        except OSError:
            continue
        for name, value in _WORKFLOW_DEFAULT.findall(text):
            out.setdefault(name, value)
    return out


def compose_unset(wanted, repo_dir: Path, known: dict[str, str]) -> dict[str, str]:
    """Eksik ad compose uygulama servisinde degersiz `${AD}` ise o servisin BUTUN degersiz adlari: is akisi varsayilani,
    yoksa compose'un verdigi bos deger. Baska yerde degeri olan ad (known) alinmaz."""
    path = next((repo_dir / f for f in sidecars.COMPOSE_FILES if (repo_dir / f).exists()), None)
    for svc in _load(path).values() if path else ():
        if not _is_app(svc, path.parent):
            continue
        env = {k: m.group(1) for k, v in _pairs(svc.get("environment")).items() if (m := _REFERENCE.fullmatch(v or ""))}
        unset = [k for k, ref in env.items() if not known.get(k) and not known.get(ref)]
        if set(wanted) & set(unset):
            defaults = _workflow_defaults(repo_dir)
            return {k: defaults.get(env[k], "") for k in unset}
    return {}
