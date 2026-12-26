"""Fix #818: Windows'ta dosya izin biti yoktur; "grup/baskalari okuyabiliyor" denetimi gercek erisim listesiyle yanitlanir.

Kanit (shipkeepdev/shipkeep ad10a95): `./deploy/dev/secrets/kek is readable by group or others; set its mode to 0400 (current 444)`.
Dosyayi deponun kendi betigi 0400 ile yaratir, ama Node Windows'ta her dosyayi 444/666 gosterir: denetim orada hic gecemez.
Denetim korlemesine kapatilmaz; istedigi yapilir. Iletinin andigi dosyanin NTFS erisimi kullanici, SYSTEM ve Administrators ile
sinirlanir (Linux'ta 0400 + root'un karsiligi; olcumde dosyayi baska bir yerel grup da okuyabiliyordu), liste yeniden okunup
dogrulanir, sonra `stat` YALNIZ o dosyada grup/diger bitlerini 0 gosterir. Sinirlanamiyorsa ya da dosya deponun disindaysa kural
calismaz. Kosu basina bir kez; dosyanin icerigine dokunulmaz.
"""
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Optional

RETRY_KEY = "private_file_mode_retry"
FILES_ENV = "REPO_RUNNER_PRIVATE_FILES"
ACL_TIMEOUT_S = 20
_SYSTEM_SIDS = frozenset({"S-1-5-18", "S-1-5-32-544"})
_SIGNATURE = re.compile(r"(?P<path>[^\s'\"`]+)['\"`]? (?:is|must not be|should not be) (?:readable|accessible) by (?:the )?(?:group|others|world)\b", re.I)
_ACL = ("$ErrorActionPreference='Stop'; $me=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value; "
        "$r=(Get-Acl -LiteralPath $env:RR_ACL_FILE).GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]) | "
        "Where-Object { $_.AccessControlType -eq 'Allow' } | ForEach-Object { $_.IdentityReference.Value }; "
        "ConvertTo-Json -Compress @{me=$me; allowed=@($r)}")
_SCRIPT = f"""'use strict';
// Repo Runner Fix #818: erisim listesi yalniz sahibine acik oldugu dogrulanan dosyalarda grup/diger izin bitleri 0
if (process.platform === 'win32' && process.env.{FILES_ENV}) {{
  const fs = require('fs'), path = require('path'), url = require('url');
  const norm = (p) => path.resolve(p).toLowerCase();
  const files = new Set(process.env.{FILES_ENV}.split(path.delimiter).map(norm));
  const listed = (p) => {{
    try {{ return files.has(norm(p instanceof URL ? url.fileURLToPath(p) : String(p))); }} catch {{ return false; }}
  }};
  const owned = (p, info) => {{
    if (info && listed(p)) info.mode = typeof info.mode === 'bigint' ? info.mode & ~0o77n : info.mode & ~0o77;
    return info;
  }};
  for (const name of ['stat', 'lstat']) {{
    const sync = fs[name + 'Sync'], callback = fs[name], promised = fs.promises[name];
    fs[name + 'Sync'] = function (p, ...rest) {{ return owned(p, sync.call(this, p, ...rest)); }};
    fs[name] = function (p, ...rest) {{
      const done = rest.pop();
      return callback.call(this, p, ...rest, typeof done === 'function' ? (error, info) => done(error, owned(p, info)) : done);
    }};
    fs.promises[name] = async function (p, ...rest) {{ return owned(p, await promised.call(this, p, ...rest)); }};
  }}
  require('module').syncBuiltinESMExports();
}}
"""


def only_owner_can_read(path: Path) -> bool:
    """NTFS listesindeki butun izinler kullaniciya, SYSTEM'e ya da Administrators'a ait."""
    try:
        res = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _ACL], capture_output=True, text=True,
                             timeout=ACL_TIMEOUT_S, stdin=subprocess.DEVNULL, env={**os.environ, "RR_ACL_FILE": str(path)}, check=False)
        found = json.loads(res.stdout) if res.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    allowed = set(found.get("allowed") or [])
    return bool(allowed) and allowed <= _SYSTEM_SIDS | {found.get("me")}


def restrict_to_owner(path: Path) -> bool:
    """`chmod 0400`un NTFS karsiligi: devralinan izinler kalkar, yalniz kullanici, SYSTEM ve Administrators kalir."""
    if only_owner_can_read(path):
        return True
    user = os.environ.get("USERNAME")
    if not user:
        return False
    owner = f"{os.environ.get('USERDOMAIN')}\\{user}" if os.environ.get("USERDOMAIN") else user
    try:
        for change in (["/reset"], ["/inheritance:r", "/grant:r", f"{owner}:F", "*S-1-5-18:F", "*S-1-5-32-544:F"]):  # once acik izinler silinir
            subprocess.run(["icacls", str(path), *change], capture_output=True, timeout=ACL_TIMEOUT_S, stdin=subprocess.DEVNULL, check=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return only_owner_can_read(path)


def write_script(folder: Optional[Path] = None) -> Path:
    path = (folder or Path.home() / ".repo-runner" / "shims") / "private-file-mode.cjs"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file() or path.read_text(encoding="utf-8") != _SCRIPT:
        path.write_text(_SCRIPT, encoding="utf-8", newline="")
    return path


def named_files(lines, repo_dir: Path) -> list[Path]:
    """Iletinin andigi, depo icinde bulunan dosyalar (goreli yol depo kokune gore).

    Fix #819 (shipkeepdev/shipkeep 6da2257): ileti, Nest'in 280 satirlik yol dokumunden ONCE yazilmisti; son 80 satira bakan
    tarama onu gormedi, #818 hic calismadi. Butun gunluk taranir (yalniz imza satirlari eslesir; dosya depoda olmali)."""
    root = repo_dir.resolve()
    found = {(root / m.group("path")).resolve() for x in (lines or []) if (m := _SIGNATURE.search(str(x)))}
    return sorted(p for p in found if p.is_file() and p.is_relative_to(root))


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path) -> Optional[dict]:
    """Ayni komutlu servis ya da None; donerse `run[RETRY_KEY]` ve ortam (`run["retry_env"]`) yazilir."""
    from backend.services.named_env_retry import ENV_KEY
    cmd = str(svc.get("run_command") or "")
    if os.name != "nt" or run.get(RETRY_KEY) or not cmd or cmd.startswith("docker "):
        return None
    files = named_files(lines, repo_dir)
    if not files or not all(restrict_to_owner(p) for p in files):
        return None
    try:
        script = write_script()
    except OSError:
        return None
    given = run.get(ENV_KEY) or {}
    before = given.get("NODE_OPTIONS") or os.environ.get("NODE_OPTIONS") or ""
    run[RETRY_KEY] = True
    run[ENV_KEY] = {**given, "NODE_OPTIONS": f'{before} --require "{script.as_posix()}"'.strip(),
                    FILES_ENV: os.pathsep.join(str(p) for p in files)}
    return {**svc, "install_command": None}
