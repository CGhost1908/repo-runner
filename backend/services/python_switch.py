"""Fix #655: paket, kurulu Python icin cok eski bir PyO3 ile yazilmissa sabit degil Python surumu degisir.

Kanit (Monamoxie/metton-app 3d901e0.log): `error: the configured Python interpreter version (3.14) is newer than PyO3's
maximum supported version (3.12)`. pydantic-core==2.18.4 hicbir 3.14 ortaminda derlenmez; #623 sabiti gevsetti, o da
kurulamayinca paketi atladi. Oysa ayni sabitlerin 3.12 icin hazir tekerlegi vardir.

Gunluk en yuksek desteklenen surumu acikca yazdiginda sanal ortam o surumle bir kez yeniden kurulur ve AYNI kurulum komutu
degismeden calisir. Fix #664: uv ayni bilgiyi `we only found wheels for ... Python ABI tags: cp38, cp39, cp310` diye yazar
(davidefiocco/streamlit-fastapi-model-serving 95366e3.log:21, torch==1.11.0); sabit gevseyince cok yeni torch kuruldu ve uygulama
coktu. Butun paketlere uyan en yuksek surum secilir; ortak surum yoksa eski yol surer. `uv venv --clear` yorumlayiciyi bulamazsa eski ortama dokunmaz; o zaman eski yol surer.
"""
import re
import shutil
from pathlib import Path
from typing import Callable, Optional

MIN_MINOR = 8
_TOO_NEW = re.compile(r"configured Python interpreter version \(3\.(\d+)\) is newer than "
                      r"PyO3's maximum supported version \(3\.(\d+)\)")
_WHEEL_TAGS = re.compile(r"You\s+require\s+CPython\s+3\.(\d+)\s+\(`cp\d+`\),\s+but\s+we\s+only\s+found\s+wheels\s+for\s+`[^`]+`\s+"
                         r"(?:\([^)]*\)\s+)?with\s+the\s+following\s+Python\s+ABI\s+tags?:\s+(`[^`]+`(?:,\s+`[^`]+`)*)")
_CPYTHON_TAG = re.compile(r"`cp3(\d+)m?`")  # abi3/none ve serbest is parcacikli (`cp313t`) etiketler surum soylemez


def supported_version(output: str, in_range: Callable[[str], bool]) -> Optional[str]:
    """Ciktida adi gecen butun paketlerin destekledigi, deponun araligina uyan en yuksek surum."""
    found = [(int(now), set(range(MIN_MINOR, int(top) + 1))) for now, top in _TOO_NEW.findall(output)]
    found += [(int(now), {int(minor) for minor in _CPYTHON_TAG.findall(tags)}) for now, tags in _WHEEL_TAGS.findall(output)]
    if not found:
        return None
    common = set.intersection(*(minors for _now, minors in found)) - {now for now, _minors in found}
    fitting = [minor for minor in common if minor >= MIN_MINOR and in_range(f"3.{minor}")]
    return f"3.{max(fitting)}" if fitting else None


class PythonSwitch:
    """Bir kurulum icin en cok bir gecis. `rebuild(surum)` ortami kurar, `reinstall()` ayni komutu yeniden calistirir."""

    def __init__(self, repo_dir: Path, in_range: Callable[[str], bool], rebuild: Callable[[str], object],
                 reinstall: Callable[[], bool], log: Callable[[str], None], enabled: bool = True):
        self._repo_dir, self._in_range, self._rebuild = repo_dir, in_range, rebuild
        self._reinstall, self._log, self._enabled = reinstall, log, enabled
        self.done = False

    def retry(self, output: str) -> Optional[bool]:
        """Yeniden kurulumun sonucu; None = kural uygulanmadi, cagiran eski yolundan surer."""
        version = supported_version(output, self._in_range) if self._enabled else None
        venv = self._repo_dir / ".venv"
        # Baglanti olan .venv depo disindaki bir klasoru gosterebilir; o klasor temizlenmez.
        if not version or not shutil.which("uv") or venv.is_symlink() or venv.is_junction():
            return None
        self._enabled = False
        self._log(f"[RETRY] Bir paket kurulu Python'u desteklemiyor, en yüksek desteklediği sürüm {version}: sanal ortam "
                  "bu sürümle yeniden kuruluyor, sabit sürümler değişmiyor (Fix #655, #664).")
        try:
            self._rebuild(version)
        except (RuntimeError, OSError) as exc:
            self._log(f"[WARN] Python {version} ortamı kurulamadı ({exc}); mevcut ortamla devam ediliyor.")
            return None
        self.done = True
        return self._reinstall()
