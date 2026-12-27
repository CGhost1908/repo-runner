"""Fix #523: depo bir anahtarin YEREL olarak rastgele uretilmesini acikca soyluyorsa o komutun karsiligi burada uretilir.

Kanit: arumes31/whois `SECRET_KEY environment variable is required`; .env.example `# Generate with: openssl rand -hex 32`
ve hemen altinda `SECRET_KEY=`; README `SECRET_KEY=$(openssl rand -hex 32) go run ./cmd/server`.

Kurallar:
  * Talimat ADA bagli olmali: ayni satirda ya da ornek .env'de o satirin hemen ustundeki yorum blogunda. Yalniz bilinen
    uretim komutlari sayilir; "guclu bir sifre secin" gibi cumleler yetmez.
  * Dis hizmet anahtari (saglayici adi, API anahtari, OAuth istemci sirri) ASLA uretilmez: uydurma deger orada ise yaramaz.
  * Deger cagirana doner; dosyaya ve gunluge yazilmaz.

Fix #621: uygulama ornek dosyadan gelen degeri yer tutucu diye REDDEDIP yenisinin uretilmesini istiyorsa talimat
uygulamanin kendi cumlesidir (gnacho/netpulse 132ac7d.log:542 `- AUTH_PASS: contains a placeholder value from
.env.example; generate a real secret`). Burada ad kurali daha dardir: adin butun sozcukleri uygulamanin kendi oturum,
parola ya da imza sozcugu (ya da deponun adi) olmali; `ADGUARD_PASS`, `DB_PASSWORD`, `*_TOKEN` baska bir seye aittir.

Fix #794: `JWT_SECRET must be at least 32 characters` (mx-space/core; .env.example `JWT_SECRET=` bos) ayni ad kuraliyla.
Sifreleme anahtari haric: her kosuda degisen deger, onceki kosuda sifrelenen veriyi okunmaz yapar.

Fix #843: ornek deger, sablonun kendi yazdigi en az uzunluktan kisaysa kopyalanirken rastgele degerle degisir
(simonneutert/sinatras-skeleton: `SESSION_SECRET=your_very_long_random_secret_here_at_least_64_characters_long`
61 karakter; rack-session `invalid secret: 61, must be >=64`, her sayfa HTTP 500). Deger yalniz kopyalanan .env'e yazilir.
"""
import base64
import re
import secrets
from pathlib import Path
from typing import Callable, Optional

from backend.services import path_guard

_DOCS = ("README.md", "README.rst", "README", "readme.md", "Readme.md")
_LOCAL_NAME = re.compile(r"(?:^|_)(?:SECRET|SECRETS|KEY|KEYS|TOKEN|SALT|PASS|PASSWORD|PASSPHRASE|PEPPER)(?:_|$)|SECRET")
_EXTERNAL_NAME = re.compile(
    r"API_?KEY|ACCESS_KEY|CLIENT|OAUTH|WEBHOOK|LICENSE|PUBLIC|PUBLISHABLE|BOT_|(?:^|_)(?:AWS|S3|R2|GCP|GOOGLE|AZURE|ENTRA|"
    r"GITHUB|GITLAB|GH|STRIPE|PAYPAL|OPENAI|ANTHROPIC|GEMINI|GROQ|MISTRAL|HF|HUGGINGFACE|DISCORD|SLACK|TELEGRAM|TWILIO|"
    r"SENDGRID|MAILGUN|RESEND|POSTMARK|SMTP|MAIL|SENTRY|CLOUDFLARE|TURNSTILE|RECAPTCHA|HCAPTCHA|SUPABASE|FIREBASE|CLERK|"
    r"AUTH0|OKTA|VERCEL|NEON|PLANETSCALE|UPSTASH|ALGOLIA|MAPBOX|MAXMIND|CONTENTFUL|SANITY|SHOPIFY|SPOTIFY|TWITCH|TWITTER|"
    r"FACEBOOK|APPLE|MICROSOFT|NOTION|LINEAR|DATADOG|NPM|DOCKER)(?:_|$)")
MIN_BYTES, MAX_BYTES, MAX_DOC = 16, 128, 400_000
REPLACED_KEY = "local_secret_replaced"  # Fix #621: yerine rastgele deger uretilmis adlar (kosu basina bir kez)
_REJECTED = re.compile(r"\b(?:placeholder|default|example|sample|insecure|weak)\b", re.IGNORECASE)
_GENERATE = re.compile(r"\b(?:generate|random(?:ly)?|openssl rand)\b", re.IGNORECASE)
# Fix #809: ad ile cumle arasinda iki nokta (hononeko/miru `AUTH_SESSION_SECRET: must be at least 32 characters`) ve Zod'un
# `String must contain at least 32 character(s)` cumlesi de taninir
_TOO_SHORT = re.compile(r"(?<![A-Za-z0-9_$%{.])([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)[`'\"]?:? (?:String )?(?:must|has to|needs to) "
                        r"(?:be|have|contain) at least (\d{1,3}) char", re.ASCII)
_SAMPLE_LINE = re.compile(r"(\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=\s*)[\"']?([^\s\"'#$]*)[\"']?\s*$")
_SAMPLE_LENGTH = re.compile(r"(?:at[ _-]least|min(?:imum)?(?:[ _-]of)?)[ _-](\d{2,3})[ _-]?(?:char|byte)", re.IGNORECASE)
_DATA_KEY = re.compile(r"ENCRYPT|CIPHER|MASTER")
_WORD = re.compile(r"(?<![A-Za-z0-9_$%{.])([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)(?![A-Za-z0-9_(])")
_SECRET_WORDS = frozenset({"SECRET", "KEY", "SALT", "PASS", "PASSWORD", "PASSPHRASE", "PEPPER"})
_OWN_WORDS = _SECRET_WORDS | {"APP", "APPLICATION", "SERVER", "WEB", "AUTH", "ADMIN", "ROOT", "MASTER", "USER", "INITIAL",
                              "DEFAULT", "LOGIN", "SESSION", "COOKIE", "JWT", "CSRF", "HASH", "HMAC", "SIGNING", "SIGN",
                              "ENCRYPTION", "ENCRYPT", "REFRESH", "BASE", "NEXTAUTH", "NUXTAUTH", "DJANGO", "FLASK"}


def _b64(n: int) -> str:
    return base64.b64encode(secrets.token_bytes(n)).decode()


# (komut kalibi, uretici, komutta sayi yoksa bayt)
_COMMANDS: tuple[tuple[re.Pattern, Callable[[int], str], int], ...] = (
    (re.compile(r"openssl rand (?:-hex )(\d{1,3})"), secrets.token_hex, 32),
    (re.compile(r"openssl rand -base64 (\d{1,3})"), _b64, 32),
    (re.compile(r"token_hex\((\d{0,3})\)"), secrets.token_hex, 32),
    (re.compile(r"token_urlsafe\((\d{0,3})\)"), secrets.token_urlsafe, 32),
    (re.compile(r"randomBytes\((\d{1,3})\)\.toString\([\\'\"]*hex"), secrets.token_hex, 32),
    (re.compile(r"randomBytes\((\d{1,3})\)\.toString\([\\'\"]*base64[\\'\"]*\)"), _b64, 32),
    (re.compile(r"\b(?:rake|rails) secret\b()"), secrets.token_hex, 64),
)


def _is_own(name: str, repo_dir: Path) -> bool:
    words = set(name.split("_"))
    repo_words = {w.upper() for w in re.split(r"[^A-Za-z0-9]+", repo_dir.name) if w}
    return bool(words & _SECRET_WORDS) and not _EXTERNAL_NAME.search(name) and words <= _OWN_WORDS | repo_words


def rejected_placeholders(lines, repo_dir: Path) -> list[str]:
    """Fix #621: ayni satirda hem yer tutucu diye reddedilen hem de uretilmesi istenen, uygulamaya ait gizli deger adlari."""
    out = [n for line in map(str, lines or ()) if _REJECTED.search(line) and _GENERATE.search(line)
           for n in _WORD.findall(line) if _is_own(n, repo_dir)]
    return list(dict.fromkeys(out))


def too_short(lines, repo_dir: Path) -> dict[str, int]:
    """Fix #794: uygulamanin kisa buldugu kendi gizli degeri -> istedigi en az uzunluk."""
    return {name: int(size) for line in map(str, lines or ()) for name, size in _TOO_SHORT.findall(line)
            if _is_own(name, repo_dir) and not _DATA_KEY.search(name) and int(size) <= MAX_BYTES}


def replace_rejected(run: dict, lines, repo_dir: Path, env_files) -> dict[str, str]:
    """{ad: rastgele deger}; deponun kendi uretim komutu varsa onunla, yoksa 32 onaltilik karakter. Ayni ad iki kez uretilmez."""
    done = run.get(REPLACED_KEY, [])
    short = too_short(lines, repo_dir)
    names = [n for n in dict.fromkeys([*rejected_placeholders(lines, repo_dir), *short]) if n not in done]
    if not names:
        return {}
    run[REPLACED_KEY] = [*done, *names]
    made = generate(names, repo_dir, env_files)[0]
    return {n: made[n] if len(made.get(n, "")) >= max(1, short.get(n, 0))
            else secrets.token_hex(max(MIN_BYTES, (short.get(n, 0) + 1) // 2)) for n in names}


def blank_own(names, repo_dir: Path) -> dict[str, str]:
    """Fix #946: uygulama kendi oturum/imza degerinin bos oldugunu soyleyip duruyor (lancegoyke/fitness-store `The SECRET_KEY
    setting must not be empty`, ShourGG/tr-panel-go `JWT_SECRET 未设置`). Parola uretilmez: kullanici onu bilemez."""
    return {n: secrets.token_hex(32) for n in names
            if _is_own(n, repo_dir) and not _DATA_KEY.search(n) and not re.search(r"PASS|PEPPER|SALT", n)}


def lengthen_samples(text: str, repo_dir: Path) -> tuple[str, list[str]]:
    """Fix #843: (yeni .env metni, degeri uretilen adlar); sablon uzunluk soylemiyorsa ya da deger yeterliyse metin aynen."""
    lines, names = text.splitlines(keepends=True), []
    for i, line in enumerate(lines):
        m = _SAMPLE_LINE.match(line)
        if not m or not m.group(3) or not _is_own(m.group(2), repo_dir) \
                or _DATA_KEY.search(m.group(2)):
            continue
        above = lines[i - 1] if i and lines[i - 1].lstrip().startswith("#") else ""
        size = _SAMPLE_LENGTH.search(m.group(3)) or _SAMPLE_LENGTH.search(above)
        if size and len(m.group(3)) < int(size.group(1)) <= MAX_BYTES:
            lines[i] = f"{m.group(1)}{secrets.token_hex((int(size.group(1)) + 1) // 2)}{line[len(line.rstrip()):]}"
            names.append(m.group(2))
    return "".join(lines), names


def _generator(text: str) -> Optional[Callable[[], str]]:
    for pattern, make, default in _COMMANDS:
        if m := pattern.search(text):
            size = int(m.group(1)) if m.group(1) else default
            return (lambda: make(size)) if MIN_BYTES <= size <= MAX_BYTES else None
    return None


def _env_sample(name: str, text: str) -> Optional[Callable[[], str]]:
    """`NAME=` satirindaki ya da hemen ustundeki yorum blogundaki uretim komutu."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if not re.match(rf"\s*(?:#\s*)?(?:export\s+)?{re.escape(name)}\s*=", line):
            continue
        block = [line]
        for above in reversed(lines[:i]):
            if not above.lstrip().startswith("#") or re.match(r"\s*#\s*[A-Z][A-Z0-9_]*=", above):
                break
            block.insert(0, above)
        if make := _generator("\n".join(block)):
            return make
    return None


def _document(name: str, text: str) -> Optional[Callable[[], str]]:
    word = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])")
    for line in text.splitlines():
        if m := word.search(line):
            if make := _generator(line[m.end():]):
                return make
    return None


def from_shell(command: str) -> dict[str, str]:
    """Fix #602: kabuk komutunun rastgele uretip `export` ettigi yerel anahtarlar -> {ad: yeni rastgele deger}.

    TruePPM/trueppm compose `api` komutu: `K=$$(python -c '... secrets.token_urlsafe(48)') && export JWT_SIGNING_KEY="$$K"`."""
    makers: dict[str, Callable[[], str]] = {}
    out: dict[str, str] = {}
    for part in re.split(r"&&|\n", command.replace("$$", "$").replace('\\"', '"')):
        m = re.search(r"(?:^|[;\"'\s])(export\s+)?([A-Za-z_]\w*)=(\S.*)", part.strip(), re.S)
        if not m:
            continue
        exported, name, value = m.groups()
        source = re.fullmatch(r"[\"']?\$\{?([A-Za-z_]\w*)\}?[\"']?", value.strip())
        make = makers.get(source.group(1)) if source else _generator(value) if "$(" in value else None
        if make is None:
            continue
        makers[name] = make
        if exported and _LOCAL_NAME.search(name) and not _EXTERNAL_NAME.search(name):
            out[name] = make()
    return out


def generate(names, repo_dir: Path, env_files) -> tuple[dict[str, str], str]:
    """({ad: rastgele deger}, talimatin bulundugu dosya); hicbir ad icin acik talimat yoksa ({}, '')."""
    docs = [(f, _env_sample) for f in env_files] + [(repo_dir / d, _document) for d in _DOCS if (repo_dir / d).is_file()]
    out: dict[str, str] = {}
    source = ""
    for name in names:
        if not _LOCAL_NAME.search(name) or _EXTERNAL_NAME.search(name):
            continue
        for path, find in docs:
            if not path_guard.is_inside(repo_dir, path):
                continue
            try:
                make = find(name, path.read_text(encoding="utf-8", errors="ignore")[:MAX_DOC])
            except OSError:
                continue
            if make:
                out[name], source = make(), source or path.relative_to(repo_dir).as_posix()
                break
    return out, source
