"""Fix #139: durdurulan calistirmadan geride kalan torun surecleri (Windows) kapatir.

taskkill /T yalniz ebeveyn bagi kopmamis cocuklari oldurur. turbo ve cross-env'in Git Bash sh uzerinden baslattigi
torunlar kacabiliyor: nuxt-modules/mcp-toolkit (turbo -> nuxt dev, ~610 MB) 03:04'ten 04:52'ye kadar acik kaldi,
klon silinemedi ve bellek kapisi denemeleri durdurdu.

Guvenlik: yalniz calistirma basladiktan sonra olusmus surecler; ve ya calistirilabilir dosyasi repo icinde olan ya da
bilinen bir calisma zamani olup komut satirinda repo yolu gecen surecler. Editor/kullanici surecleri listede yok.
"""
import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Iterable

logger = logging.getLogger(__name__)

RUNTIMES = frozenset({
    "node.exe", "sh.exe", "bash.exe", "cmd.exe", "python.exe", "pythonw.exe", "bun.exe", "deno.exe", "java.exe",
    "dotnet.exe", "ruby.exe", "php.exe", "go.exe", "cargo.exe", "esbuild.exe", "turbo.exe", "uv.exe", "conhost.exe",
})
_CLOCK_SLACK_S = 2.0


def repo_root(cwd: Path) -> Path:
    for d in (cwd, *cwd.parents):
        if (d / ".git").exists():
            return d
    return cwd


def _forms(root: Path) -> tuple[str, ...]:
    win = str(root).replace("/", "\\").rstrip("\\").lower() + "\\"
    posix = win.replace("\\", "/")
    msys = f"/{posix[0]}{posix[2:]}" if len(posix) > 2 and posix[1] == ":" else posix
    return win, posix, msys


def orphan_pids(procs: Iterable[dict], root: Path, since: float, own_pid: int) -> list[int]:
    """procs: {pid, name, exe, cmd, created(epoch sn)} kayitlari. Saf fonksiyon (test edilir)."""
    forms = _forms(root)
    out = []
    for p in procs:
        pid = p.get("pid")
        if not isinstance(pid, int) or pid in (0, 4, own_pid):
            continue
        created = p.get("created")
        if not isinstance(created, (int, float)) or created < since - _CLOCK_SLACK_S:
            continue
        exe = str(p.get("exe") or "").lower()
        cmd = str(p.get("cmd") or "").lower() + " "
        name = str(p.get("name") or "").lower()
        if exe.startswith(forms[0]) or (name in RUNTIMES and any(f in cmd or f.rstrip("\\/") + " " in cmd
                                                                  or f.rstrip("\\/") + '"' in cmd for f in forms)):
            out.append(pid)
    return out


def _list_processes() -> list[dict]:
    # Fix #139 eki: cikti varsayilan kod sayfasiyla okununca Turkce/Unicode komut satiri UnicodeDecodeError verdi ve
    # stdout None kaldi (temizlik sessizce hic calismadi). PowerShell UTF-8 yazar, Python UTF-8 okur.
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-CimInstance Win32_Process | ForEach-Object { [pscustomobject]@{pid=[int]$_.ProcessId;"
              "name=$_.Name;exe=$_.ExecutablePath;cmd=$_.CommandLine;"
              "created=([DateTimeOffset]$_.CreationDate).ToUnixTimeSeconds()} } | ConvertTo-Json -Compress")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=30, stdin=subprocess.DEVNULL, check=False).stdout
        data = json.loads(out or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return data if isinstance(data, list) else [data]


def sweep(cwd: Path, since: float) -> list[int]:
    """Windows'ta repo'ya bagli artik surecleri kapatir; kapatilan PID'leri dondurur."""
    if os.name != "nt":
        return []
    pids = orphan_pids(_list_processes(), repo_root(cwd), since, os.getpid())
    for pid in pids:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, check=False,
                       stdin=subprocess.DEVNULL)
    if pids:
        logger.info("Fix #139: %s altinda %d artik surec kapatildi: %s", cwd, len(pids), pids)
    return pids
