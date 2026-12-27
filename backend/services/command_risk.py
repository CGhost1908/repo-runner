"""Riskli komut kapisi: calistirilacak kurulum/calistirma komutlarini deterministik kurallarla degerlendirir.

Komutlar algilayicidan, README'den, topluluk tariflerinden ya da kullanicidan gelebilir. Asagidaki
kaliplardan birine uyan komut, kullanici o komut kumesini acikca onaylamadan calistirilmaz. Onay,
komutlarin parmak izi (fingerprint) ile verilir: komutlar degisirse onay gecersiz olur.

Kurallar bilerek dar tutulmustur: siradan "npm install", "pip install -r requirements.txt" gibi repo
icinde kalan islemler riskli sayilmaz; sistemi, repo disindaki dosyalari ya da ag uzerinden indirilen
kodu calistiran islemler sayilir.
"""
import hashlib
import json
import re
from typing import Iterable, Optional

# (kod, Turkce neden, desen)
RULES: list[tuple[str, str, re.Pattern[str]]] = [(k, n, re.compile(p, re.IGNORECASE)) for k, n, p in [
    ("pipe_to_shell", "İnternetten indirilen betik doğrudan kabukta çalıştırılıyor",
     r"(curl|wget|iwr|invoke-webrequest|irm|invoke-restmethod)\b[^|;&]*\|\s*(sudo\s+)?(sh|bash|zsh|python3?|node|iex|invoke-expression|powershell|pwsh)\b"
     r"|\b(iex|invoke-expression)\b"),
    ("privilege", "Yönetici yetkisi isteniyor", r"(^|[\s;&|(])(sudo|runas|doas|gsudo)\s"),
    ("recursive_delete_outside", "Repo dışını da silebilecek özyinelemeli silme",
     r"\brm\s+(-[a-z]*r[a-z]*f?|-[a-z]*f[a-z]*r)[a-z]*\s+(/|~|\$home|\.\.|[a-z]:[\\/])"
     r"|\b(rd|rmdir)\s+/s\b[^&|;]*([a-z]:\\|%userprofile%|\.\.)"
     r"|remove-item\b[^|;&]*-recurse[^|;&]*([a-z]:\\|\$env:|~|\.\.)"
     r"|\bdel\s+/[sq][^&|;]*([a-z]:\\|\.\.)"),
    ("system_package_manager", "Sisteme program kuruluyor",
     r"\b(apt(-get)?|yum|dnf|pacman|apk|brew|choco|winget|scoop|snap)\s+(install|add|-S)\b"),
    ("global_install", "Global (repo dışı) paket kurulumu",
     r"\bnpm\s+(i|install|add)\b[^&|;]*\s(-g|--global)\b|\byarn\s+global\s+add\b|\bpnpm\s+(add|i|install)\b[^&|;]*\s(-g|--global)\b"
     r"|\bpip3?\s+install\b[^&|;]*\s--user\b|\bgem\s+install\b|\bcargo\s+install\b|\bgo\s+install\b|\bdotnet\s+tool\s+install\b[^&|;]*\s(-g|--global)\b"),
    ("system_config", "Sistem ayarı ya da kayıt defteri değiştiriliyor",
     r"\b(reg\s+(add|delete)|setx|netsh|bcdedit|sc\s+(config|create|delete)|schtasks\s+/create|chmod\s+-R\s+777\s+/|chown\s+-R\s+\S+\s+/)"
     r"|\bset-executionpolicy\b|\bnew-service\b"),
    ("destructive_system", "Disk/sistem üzerinde yıkıcı işlem",
     r"\b(mkfs(\.\w+)?|format\s+[a-z]:|diskpart|shutdown|reboot|dd\s+if=|cipher\s+/w)\b|:\(\)\s*\{\s*:\|:&\s*\};:"),
    ("docker_privileged", "Docker konteyneri ana makineye geniş erişimle çalıştırılıyor",
     r"\bdocker\s+run\b[^&|;]*(--privileged|-v\s+/:/|-v\s+/var/run/docker\.sock|--pid[= ]host|--net(work)?[= ]host)"),
]]


_CONTAINER_CMD = re.compile(r"^\s*(PORT=\S+\s+)?docker\s+run\b", re.IGNORECASE)
# Konteyner icinde calisan komut ana makineyi degistirmez; yalniz konteynere ana makine erisimi acan bayraklar riskli.
_CONTAINER_RULES = {"docker_privileged"}


def assess(commands: Iterable[Optional[str]]) -> list[dict]:
    """Her riskli komut icin bir kayit: {"command", "rule", "reason"}. Riskli komut yoksa bos liste.

    `docker run ... sh -c "gem install ..."` gibi konteyner komutlarinda ic komutlar degerlendirilmez
    (Repo Runner'in resmi arac imajlari icinde kurulum yapmasi beklenen davranistir); yalniz
    --privileged, docker.sock ve ana makine ag/PID paylasimi gibi bayraklar riskli sayilir.
    """
    risks: list[dict] = []
    for cmd in commands:
        text = (cmd or "").strip()
        if not text:
            continue
        in_container = bool(_CONTAINER_CMD.match(text))
        for rule, reason, pattern in RULES:
            if in_container and rule not in _CONTAINER_RULES:
                continue
            if pattern.search(text):
                risks.append({"command": text, "rule": rule, "reason": reason})
    return risks


def fingerprint(commands: Iterable[Optional[str]]) -> str:
    """Komut kumesinin sirasiz parmak izi; onay bu degere baglanir."""
    norm = sorted({(c or "").strip() for c in commands if (c or "").strip()})
    return hashlib.sha256(json.dumps(norm, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def gate(commands: Iterable[Optional[str]], approved: Optional[str]) -> Optional[dict]:
    """Onay gerekiyorsa {"risks", "fingerprint", "message"}; gerekmiyorsa None."""
    cmds = [c for c in commands if (c or "").strip()]
    risks = assess(cmds)
    if not risks:
        return None
    fp = fingerprint(cmds)
    if approved and approved == fp:
        return None
    reasons = "; ".join(sorted({r["reason"] for r in risks}))
    return {"risks": risks, "fingerprint": fp,
            "message": f"Riskli komut onay gerekiyor: {reasons}. Komutları inceleyip onaylamadan çalıştırılmaz."}
