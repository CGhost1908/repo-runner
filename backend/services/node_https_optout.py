"""Fix #281: vite yapilandirmasi yerel HTTPS eklentisini (mkcert/basic-ssl) varsayilan acik tutuyor ve kendi
ortam degiskeniyle kapatilabiliyorsa, o degisken komuta eklenir.

Imza (BlackShoreTech/gittok.dev, kayit 1201): `vite.config.ts` -> `...(process.env.DISABLE_HTTPS ? [] : [mkcert()])`
("Set DISABLE_HTTPS=1 to serve plain HTTP"). mkcert eklentisi baslarken sertifika/CA hazirlar; dev sunucusu 300 sn
boyunca tek satir yazmadan portu acmadi (`:5174 portu yanit vermedi`). Proje kendi belgelenmis kapatma yolunu sunuyor.

Kural yalniz kesin sinyalde calisir; belirsizlikte komut ayni kalir:
  * kokte `vite.config.(ts|mts|js|mjs|cts|cjs)` var;
  * dosyada `process.env.AD ? [] : [mkcert(` / `[basicSsl(` kalibi var (ya da `!process.env.AD ? [mkcert(`);
  * AD adinda HTTPS/SSL/TLS/CERT ve DISABLE/NO/SKIP/OFF gecer (yani degisken eklentiyi KAPATIR; acanlar atlanir);
  * komut basit (tek komut; `(`, `&&`, `||`, `;` yok) ve AD zaten komutta yok.
Kimlik dogrulamasi ya da uzak sertifika denetimi degismez: yalniz yerel gelistirme sunucusunun TLS eklentisi atlanir.
Yalniz komut dizesi uretilir; dosya sistemine yazilmaz.
"""
import re
from pathlib import Path
from typing import Optional

_CONFIGS = ("vite.config.ts", "vite.config.mts", "vite.config.js", "vite.config.mjs", "vite.config.cts", "vite.config.cjs")
_PLUGIN = r"(?:mkcert|basicSsl)\s*\("
_OFF_WHEN_SET = re.compile(r"process\.env\.([A-Z][A-Z0-9_]*)\s*\?\s*\[\s*\]\s*:\s*\[\s*" + _PLUGIN)
_ON_WHEN_UNSET = re.compile(r"!\s*process\.env\.([A-Z][A-Z0-9_]*)\s*\?\s*\[\s*" + _PLUGIN)
_NAME_OK = re.compile(r"(?=.*(?:HTTPS|SSL|TLS|CERT))(?=.*(?:DISABLE|NO_|SKIP|OFF))")
_COMPOUND = re.compile(r"[()&|;]")


def https_optout_var(pkg_dir: Path) -> Optional[str]:
    for name in _CONFIGS:
        f = pkg_dir / name
        if not f.is_file():
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        text = re.sub(r"//[^\n]*", "", text)  # satir yorumlari (ornek: `// Set DISABLE_HTTPS=1`) sinyal sayilmaz
        for rx in (_OFF_WHEN_SET, _ON_WHEN_UNSET):
            m = rx.search(text)
            if m and _NAME_OK.search(m.group(1)):
                return m.group(1)
        return None
    return None


def with_https_optout(pkg_dir: Path, run_command: Optional[str]) -> Optional[str]:
    if not run_command or _COMPOUND.search(run_command):
        return run_command
    var = https_optout_var(pkg_dir)
    if not var or re.search(rf"(?<![\w]){var}=", run_command):
        return run_command
    return f"{var}=1 {run_command}"
