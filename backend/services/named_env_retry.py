"""Fix #466: uygulama eksik bir ortam degiskeninin adini soyleyip ciktiysa ve depo o ada ornek deger yaziyorsa, ayni
komut o degerle yeniden denenir. Fix #441 (missing_env_retry) once dener; onun verdigi ad burada yinelenmez.

Kanit: gnacho/netpulse (`- AUTH_PASS: Required`, server-go/.env.example `AUTH_PASS=cambia-esto`), polius/FileSync
(`No signing secret: set SECRET_KEY`, .github/workflows/checks.yml `SECRET_KEY: ci-not-a-real-secret`),
code4romania/redirectioneaza (`ENCRYPT_KEY must be exactly 32 characters long`; .env.example'da deger var, uygulama
`.env.local` okudugu icin gormuyor; compose ayni dosyayi `env_file` ile surec ortamina verir).

Deger UYDURULMAZ: yalniz depodaki ornek .env dosyalari ve CI is akislarindaki duz degerler okunur. Tek istisna Fix #523:
depo o anahtarin yerelde rastgele uretilmesini komutuyla soyluyorsa (local_secret).
Fix #524 (arumes31/whois): sablon `ENVIRONMENT=production` tasiyor ve uygulama "... for production" diye yayin kosulu
sayip cikiyor (`CONFIG_USER must be changed for production`); yerel kosu yayin degildir, kip bir kez development verilir.
Fix #570 (arumes31/whois c73f255): kip, ornek degerlerden ONCE denenir. CI'daki kisa degerler (`CONFIG_USER`, `CONFIG_PASS`)
bulundukca #524'e sira gelmiyor, her yayin kosulu ayri tur harcayip MAX_ROUNDS bitiyordu; kip hepsini birden kaldirir.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

import yaml

from backend.services import (ci_services_sidecar, declared_env, local_secret, missing_env_retry, own_address, path_guard, prefixed_env,
                              search_path_env, sidecars)
from backend.services.env_template_names import ENV_TEMPLATE_FILES
from backend.services.stack_info import REPO_SKIP_DIRS

RETRY_KEY = "named_env_retry"   # denenmis degisken adlari
ENV_KEY = "retry_env"             # kosunun sonraki baslatmalarina verilecek KEY -> deger
MAX_ROUNDS = 3
TAIL_LINES = 25
MAX_DEPTH = 3

_NAME = re.compile(r"(?<![A-Za-z0-9_$%{])([A-Z][A-Z0-9]*_[A-Z0-9_]*[A-Z0-9])(?![A-Za-z0-9_(])")
_COMPLAINT = re.compile(
    r"\brequired\b|\bmissing\b|\bmust (?:be|have|contain)\b|\bnot (?:set|found|defined|configured|provided)\b|\bunset\b|"
    r"\bundefined\b|\bis empty\b|\bNotPresent\b|\bKeyError\b|\bplease (?:set|provide)\b|\bset [A-Z][A-Z0-9]*_|"
    r"\b(?:cannot|must not|can't) be (?:empty|blank)\b|"
    r"未设置|未配置|不能为空|不足", re.IGNORECASE)  # Fix #946: tr-panel-go `JWT_SECRET 未设置或长度不足 32 位`
# Kosucunun ya da isletim sisteminin yonettigi adlar: ornek dosyadaki deger bunlari ezmemeli
_RESERVED = re.compile(r"^(?:(?:[A-Z]+_)*PORT|HOST|HOSTNAME|PATH|HOME|USER|PWD|TMPDIR|TEMP|TMP|PYTHON[A-Z]*|NODE_OPTIONS|"
                       r"LD_[A-Z_]+|DYLD_[A-Z_]+|SYSTEMROOT|COMSPEC|DOCKER_[A-Z_]+)$")
_PRODUCTION_RULE = re.compile(r"\b(?:for|in) production\b", re.IGNORECASE)
_LOCAL_MODE = {"production": "development", "prod": "dev"}


# Fix #835 (hononeko/miru aea9372): `./gradlew run` uygulama ciktiktan sonra ~20 satirlik kendi ozetini yazar; uygulamanin
# `AUTH_SESSION_SECRET: must be at least 32 characters` satiri TAIL_LINES penceresinin disinda kaliyordu.
_GRADLE_EPILOGUE = re.compile(r"^FAILURE: Build (?:failed with an exception|completed with \d+ failures)\.\s*$")


def without_epilogue(lines) -> list[str]:
    """Gradle'in sondaki ozeti atilir; geriye uygulamanin kendi satirlari kalir. Ozet yoksa satirlar aynen doner."""
    out = [str(x) for x in lines or []]
    start = next((i for i in range(len(out) - 1, -1, -1) if _GRADLE_EPILOGUE.match(out[i])), None)
    if start is None:
        return out
    return [x for x in out[:start] if x.strip()] or out


def named_variables(lines, reserved: bool = False) -> list[str]:
    """Gunluk sonunda sikayet cumlesinin andigi degisken adlari, gorulus sirasiyla (`reserved`: `DB_PORT` gibi adlar da)."""
    out: list[str] = []
    for line in list(lines or [])[-TAIL_LINES:]:
        text = str(line)
        if text.lstrip().startswith(("[HINT]", "[RETRY]", "[ENV]", "$ ")) or not _COMPLAINT.search(text):
            continue
        out += [n for n in _NAME.findall(text) if reserved or not _RESERVED.match(n)]
    return list(dict.fromkeys(out))


def spoken_names(lines, env_files) -> list[str]:
    """Fix #822: sikayet degiskenin adini degil sozcuklerini soyluyor (mateaix/mateclaw `JWT secret must be configured and
    non-blank`); ornek .env'de bu sozcuklerden olusan BOS degisken varsa (`JWT_SECRET=`) adi odur."""
    said = [str(x) for x in list(lines or [])[-TAIL_LINES:] if _COMPLAINT.search(str(x)) and not str(x).lstrip().startswith("[")]
    if not said:
        return []
    blank = [k for f in env_files for k, v in sidecars.read_dotenv(f).items() if not _clean(v) and k.count("_") and not _RESERVED.match(k)]
    return [n for n in dict.fromkeys(blank)
            if any(re.search(rf"(?<![\w-]){re.escape(n).replace('_', '[ -]')}(?![\w-])", x, re.IGNORECASE) for x in said)]


def _clean(value: str) -> str:
    """`deger   # aciklama` -> `deger`; tirnakli deger zaten read_dotenv'de acildi."""
    return re.split(r"\s+#", value, maxsplit=1)[0].strip().strip("'\"")


def _usable(value: str) -> bool:
    return bool(value) and "\n" not in value and "${" not in value and not re.fullmatch(r"<[^>]*>", value)


def sample_env_files(repo_dir: Path, svc_dir: Path) -> list[Path]:
    """Ornek .env dosyalari: once servis klasoru, sonra kok, sonra en cok MAX_DEPTH derinlikteki digerleri."""
    dirs, level = [svc_dir, repo_dir], [repo_dir]
    for _ in range(MAX_DEPTH):
        nxt = []
        for d in level:
            try:
                nxt += [c for c in sorted(d.iterdir()) if c.is_dir() and not c.is_symlink()
                        and c.name not in REPO_SKIP_DIRS and not c.name.startswith(".")]
            except OSError:
                continue
        dirs += nxt
        level = nxt
    files = [d / n for d in dict.fromkeys(dirs) for n in ENV_TEMPLATE_FILES if (d / n).is_file()]
    return [f for f in files if path_guard.is_inside(repo_dir, f)]


def _workflow_env(repo_dir: Path) -> dict[str, str]:
    """`.github/workflows` icindeki `env:` esleri (duz deger; `${{ }}` ifadesi atilir)."""
    out: dict[str, str] = {}

    def visit(node) -> None:
        if isinstance(node, list):
            for x in node:
                visit(x)
        elif isinstance(node, dict):
            env = node.get("env")
            for k, v in env.items() if isinstance(env, dict) else ():
                if isinstance(v, (str, int)) and "${{" not in str(v):
                    out.setdefault(str(k), str(v))
            for k, v in node.items():
                if k != "env":
                    visit(v)

    folder = repo_dir / ".github" / "workflows"
    for f in sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")]) if folder.is_dir() else []:
        try:
            visit(yaml.safe_load(f.read_text(encoding="utf-8", errors="ignore")))
        except (yaml.YAMLError, OSError):
            continue
    return out


def _compose_passes_env_file(repo_dir: Path) -> bool:
    return bool(sidecars.compose_env_file_values(repo_dir))


def plan(run: dict, lines, repo_dir: Path, svc_dir: Path, is_docker: bool) -> Optional[tuple[dict[str, str], str]]:
    """(verilecek ortam, kaynak dosya) ya da None. Ayni degisken ikinci kez denenmez, en cok MAX_ROUNDS tur.

    Yerel uygulamada compose ayni ornek .env'i `env_file` ile veriyorsa dosyanin tamami verilir (compose'un yaptigi);
    diger durumlarda yalniz adi gecen degiskenler."""
    tried = run.get(RETRY_KEY, [])
    if len(tried) >= MAX_ROUNDS:
        return None
    lines = without_epilogue(lines)  # Fix #835
    fresh = local_secret.replace_rejected(run, list(lines or [])[-TAIL_LINES:], repo_dir, sample_env_files(repo_dir, svc_dir))
    if fresh:  # Fix #621/#794: deger yer tutucu ya da kisa diye reddedildi; #441'in verdigi ayni ad da yeni degere birakilir
        if earlier := run.get(missing_env_retry.ENV_KEY):
            run[missing_env_retry.ENV_KEY] = {k: v for k, v in earlier.items() if k not in fresh}
        run[RETRY_KEY] = [*tried, list(fresh)]
        return fresh, ("bu bilgisayarda üretilen rastgele değer (Fix #621/#794; günlüğe yazılmaz, koşunun durum kaydında "
                       f"`{ENV_KEY}` altında okunur)")
    given = {**run.get(ENV_KEY, {}), **(run.get(missing_env_retry.ENV_KEY) or {})}
    if ci := ci_services_sidecar.plan(run, list(lines or [])[-TAIL_LINES:], named_variables(lines, reserved=True), repo_dir):
        run[RETRY_KEY] = [*tried, ci[1]]  # Fix #624
        return ci[0], ".github/workflows (`services:` ile kurulan yan servis ve bağlantı değerleri, Fix #624)"
    if encoded := declared_env.base64_values(list(lines or [])[-TAIL_LINES:], _known_values(repo_dir, svc_dir, given)):
        if not any(set(encoded) <= set(t) for t in tried):  # Fix #533
            run[RETRY_KEY] = [*tried, list(encoded)]
            return encoded, "örnek değerin base64 hali"
    if search_path_env.KEY not in given and (opts := search_path_env.plan(list(lines or [])[-TAIL_LINES:], repo_dir)):  # Fix #579
        run[RETRY_KEY] = [*tried, list(opts)]
        return opts, "göçün açtığı şema veritabanı kullanıcısıyla aynı adda; arama yolu public"
    if mode := _local_mode(lines, repo_dir, svc_dir, given):  # Fix #524/#570
        run[RETRY_KEY] = [*tried, list(mode)]
        return mode, "yerel koşu için geliştirme kipi"
    names = named_variables(lines) or spoken_names(lines, sample_env_files(repo_dir, svc_dir))  # Fix #822
    wanted = [n for n in names if n not in given and not any(n in t for t in tried)]
    if not wanted:
        return _prefixed(run, lines, repo_dir, svc_dir, given)
    for path in sample_env_files(repo_dir, svc_dir):
        values = {k: _clean(v) for k, v in sidecars.read_dotenv(path).items()}
        found = {n: values[n] for n in wanted if _usable(values.get(n, ""))}
        if not found:
            continue
        if not is_docker and path.parent in (repo_dir, svc_dir) and _compose_passes_env_file(repo_dir):
            found = {k: v for k, v in values.items() if _usable(v) and not _RESERVED.match(k)}
        run[RETRY_KEY] = [*tried, wanted]
        return found, path.relative_to(repo_dir).as_posix()
    ci = _workflow_env(repo_dir)
    found, source = {n: ci[n] for n in wanted if _usable(ci.get(n, ""))}, ".github/workflows"
    if not found:  # Fix #523
        found, source = local_secret.generate(wanted, repo_dir, sample_env_files(repo_dir, svc_dir))
    if not found:  # Fix #534
        unset = declared_env.compose_unset(wanted, repo_dir, _known_values(repo_dir, svc_dir, given))
        found, source = {k: v for k, v in unset.items() if not _RESERVED.match(k)}, "compose (değersiz bırakılan adlar)"
        wanted = list(found) or wanted
    if not found and (found := own_address.values(wanted, repo_dir, run.get("port"))):  # Fix #613
        source = "koşunun kendi yerel adresi (Fix #613)"
    if not found and (found := local_secret.blank_own(wanted, repo_dir)):
        source = "bu bilgisayarda üretilen rastgele değer (Fix #946; günlüğe yazılmaz)"
    if not found:
        return _prefixed(run, lines, repo_dir, svc_dir, given)
    run[RETRY_KEY] = [*tried, wanted]
    return found, source


def _prefixed(run: dict, lines, repo_dir: Path, svc_dir: Path, given: dict) -> Optional[tuple[dict[str, str], str]]:
    """Fix #576: adi gecen ayarin depoda on ekli ortam degiskeni (TREE -> GRAMPSWEB_TREE)."""
    tried = run.get(RETRY_KEY, [])
    plan = prefixed_env.find(list(lines or [])[-TAIL_LINES:], repo_dir, sample_env_files(repo_dir, svc_dir), _usable,
                             lambda k: k in given or any(k in t for t in tried) or bool(_RESERVED.match(k)))
    if plan:
        run[RETRY_KEY] = [*tried, list(plan[0])]
    return plan


def _known_values(repo_dir: Path, svc_dir: Path, given: dict) -> dict[str, str]:
    """Uygulamanin zaten gordugu ya da kok/servis orneginde yazan degerler; hazirlanan `.env` ornegi, `given` onu ezer."""
    out: dict[str, str] = {}
    for folder in dict.fromkeys([repo_dir, svc_dir]):
        for name in (*reversed(ENV_TEMPLATE_FILES), ".env"):
            if (folder / name).is_file():
                out.update({k: _clean(v) for k, v in sidecars.read_dotenv(folder / name).items() if _clean(v)})
    return {**out, **given}


def _local_mode(lines, repo_dir: Path, svc_dir: Path, given: dict) -> dict[str, str]:
    """Fix #524: yayin kosulu sikayeti varsa `.env`deki TEK yayin kipi anahtarinin yerel karsiligi; yoksa {}."""
    if not any(_PRODUCTION_RULE.search(str(x)) and _COMPLAINT.search(str(x)) for x in list(lines or [])[-TAIL_LINES:]):
        return {}
    env = {**sidecars.read_dotenv(repo_dir / ".env"), **sidecars.read_dotenv(svc_dir / ".env")}
    modes = {k: _LOCAL_MODE[_clean(v).lower()] for k, v in env.items()
             if missing_env_retry.is_mode_key(k) and _clean(v).lower() in _LOCAL_MODE}
    return modes if len(modes) == 1 and not set(modes) & set(given) else {}


def apply(cmd: list[str], extra_env: dict[str, str], retry_env: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    """Degerleri surec ortamina; `docker run` komutunda konteynere (`-e`) verir. Komutta acikca verilen ad ezilmez."""
    if not retry_env:
        return cmd, extra_env
    if cmd[:2] == ["docker", "run"]:
        given = {t.split("=", 1)[0] for i, t in enumerate(cmd) if i and cmd[i - 1] == "-e"}
        flags = [a for k, v in retry_env.items() if k not in given for a in ("-e", f"{k}={v}")]
        return [*cmd[:2], *flags, *cmd[2:]], extra_env
    if "PYTHONPATH" in retry_env and extra_env.get("PYTHONPATH"):  # Fix #849: yol listesi; servisin kendi yollari da kalir
        paths = f"{retry_env['PYTHONPATH']}{os.pathsep}{extra_env['PYTHONPATH']}".split(os.pathsep)
        extra_env = {**extra_env, "PYTHONPATH": os.pathsep.join(dict.fromkeys(paths))}
    return cmd, {**retry_env, **{k: v for k, v in extra_env.items() if v or k not in retry_env}}  # kullanicinin degeri kalir
