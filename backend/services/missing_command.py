"""Fix #782: uygulama acilista kapsayicida olmayan harici bir komutu cagirip dustuyse Debian paketi bir kez kurulur, ayni komut yinelenir.

Kanit (manyfold3d/manyfold 658a627.log): `Errno::ENOENT: No such file or directory - f3d`; `config/initializers/file_handlers.rb`
`f3d --list-readers` calistiriyor. Deponun docker/base.dockerfile'i ve .devcontainer/setup.sh'si paketi kuruyor.
Paket adi uydurulmaz: yalniz komutla AYNI adli Debian paketi, o da ayni imajda `apt-get download` + `dpkg -c` ile gercekten
`bin/<komut>` tasidigi goruldugunde. Paket baska adliysa (convert -> imagemagick) kural calismaz.
Yalniz kosunun kendi atilabilir kapsayicisi degisir; ana makineye bir sey kurulmaz, kapsayici/yetki araclari hic kurulmaz.
"""
import re
import subprocess
from pathlib import Path
from typing import Callable, Optional

from backend.services.dockerfile_facts import _logical_lines

RETRY_KEY = "missing_command_retry"
MAX_COMMANDS = 3
PROOF_TIMEOUT_S = 180
_NAME = r"([a-z0-9][a-z0-9+.\-]{1,40})"
_SIGNATURES = (
    re.compile(rf"Errno::ENOENT: No such file or directory - {_NAME}(?: \(Errno::ENOENT\))?\s*$"),  # Ruby: dosyada `@ rb_sysopen -` yazar
    re.compile(rf"\bError: spawn {_NAME} ENOENT\b"),
    re.compile(rf'\bexec: "{_NAME}": executable file not found in \$PATH'),
)
_PY_MISSING = re.compile(rf"FileNotFoundError: \[Errno 2\] No such file or directory: '{_NAME}'\s*$")
_PY_SPAWN = re.compile(r"\bin _execute_child\b")  # dosya acma hatasindan ayiran cerceve
_PY_WINDOW = 8
# Dil araclari baska kurallarin isi; kapsayici ve yetki araclari guvenlik siniri
_NEVER = frozenset({"node", "npm", "npx", "yarn", "pnpm", "bun", "deno", "python", "python3", "pip", "uv", "ruby", "bundle", "gem",
                    "go", "cargo", "java", "php", "composer", "docker", "docker-compose", "podman", "sudo", "su", "systemctl", "ssh"})
_SH_C = ' sh -c "'
_INSTALL = re.compile(r"\b(?:apt(?:-get)?\s+(?:-\S+\s+)*install|apk\s+(?:-\S+\s+)*add)\b([^&;|]*)")
_EVIDENCE = ("Dockerfile*", "*.dockerfile", "docker/Dockerfile*", "docker/*.dockerfile", "docker/*/Dockerfile*", ".docker/*ockerfile*",
             ".devcontainer/Dockerfile*", ".devcontainer/*.sh")
MAX_BYTES = 200_000


def missing(lines) -> Optional[str]:
    """Gunlukteki son eksik komut adi; yol, dosya hatasi ya da kapsam disi arac ise None."""
    text = [str(ln) for ln in lines]
    for i in range(len(text) - 1, -1, -1):
        found = next((m for p in _SIGNATURES if (m := p.search(text[i]))), None)
        if found is None and (m := _PY_MISSING.search(text[i])) and any(_PY_SPAWN.search(t) for t in text[max(0, i - _PY_WINDOW):i]):
            found = m
        if found:
            return None if found.group(1) in _NEVER else found.group(1)
    return None


def repo_evidence(repo_dir: Path, name: str) -> Optional[str]:
    """Paketi apt/apk ile kuran depo dosyasi (goreli yol); gunluge neden olarak yazilir."""
    for pattern in _EVIDENCE:
        for path in sorted(Path(repo_dir).glob(pattern)):
            try:
                text = path.read_text(encoding="utf-8", errors="ignore") if path.is_file() and path.stat().st_size <= MAX_BYTES else ""
            except OSError:
                continue
            tokens = (tok for line in _logical_lines(text) for m in _INSTALL.finditer(line) for tok in m.group(1).split())
            if any(re.split(r"[=<>~]", tok, maxsplit=1)[0] == name for tok in tokens):
                return path.relative_to(repo_dir).as_posix()
    return None


def apt_ships(image: str, name: str) -> bool:
    """Ayni imajin apt deposunda `name` paketi var ve `bin/<name>` tasiyor mu (atilabilir, baglamasiz kapsayicida)."""
    script = (f"cd /tmp && apt-get update >/dev/null && apt-get download {name} >/dev/null && "
              f"dpkg -c {name}_*.deb | grep -qE '/(bin|sbin|games)/{re.escape(name)}( -> .*)?$'")
    try:
        done = subprocess.run(["docker", "run", "--rm", image, "sh", "-c", script], capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=PROOF_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def plan_retry(run: dict, lines, svc: dict, prove: Optional[Callable[[str, str], bool]] = None) -> Optional[tuple[dict, str]]:
    """(yeni servis, kurulan paket) ya da None. Her komut adi bir kez sorulur (`run[RETRY_KEY]`)."""
    cmd = svc.get("run_command") or ""
    if not cmd.startswith("docker run ") or _SH_C not in cmd:
        return None
    head, tail = cmd.split(_SH_C, 1)
    image, name, tried = head.split()[-1], missing(lines), run.get(RETRY_KEY) or []
    if name is None or name in tried or len(tried) >= MAX_COMMANDS or "alpine" in image:
        return None
    run[RETRY_KEY] = [*tried, name]
    if not (prove or apt_ships)(image, name):
        return None
    group = (f"(apt-get update && apt-get install -y --no-install-recommends {name} "
             f"|| echo 'UYARI: apt ile {name} kurulamadi, devam ediliyor')")
    return {**svc, "run_command": f"{head}{_SH_C}{group}; {tail}"}, name
