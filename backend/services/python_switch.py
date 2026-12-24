"""Fix #655: paket, kurulu Python icin cok eski bir PyO3 ile yazilmissa sabit degil Python surumu degisir.

Kanit (Monamoxie/metton-app 3d901e0.log): `error: the configured Python interpreter version (3.14) is newer than PyO3's
maximum supported version (3.12)`. pydantic-core==2.18.4 hicbir 3.14 ortaminda derlenmez; #623 sabiti gevsetti, o da
kurulamayinca paketi atladi. Oysa ayni sabitlerin 3.12 icin hazir tekerlegi vardir.

Gunluk en yuksek desteklenen surumu acikca yazdiginda sanal ortam o surumle bir kez yeniden kurulur ve AYNI kurulum komutu
degismeden calisir. `uv venv --clear` yorumlayiciyi bulamazsa eski ortama dokunmaz; o zaman eski yol surer.
"""
import re
import shutil
from pathlib import Path
from typing import Callable, Optional

MIN_MINOR = 8
_TOO_NEW = re.compile(r"configured Python interpreter version \(3\.(\d+)\) is newer than "
                      r"PyO3's maximum supported version \(3\.(\d+)\)")


def supported_version(output: str, in_range: Callable[[str], bool]) -> Optional[str]:
    """Ciktida yazan en yuksek desteklenen surum; birden cok paket yaziyorsa hepsine uyan en dusugu."""
    found = [(int(now), int(top)) for now, top in _TOO_NEW.findall(output)]
    if not found:
        return None
    minor = min(top for _now, top in found)
    version = f"3.{minor}"
    return version if MIN_MINOR <= minor < min(now for now, _top in found) and in_range(version) else None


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
                  "bu sürümle yeniden kuruluyor, sabit sürümler değişmiyor (Fix #655).")
        try:
            self._rebuild(version)
        except (RuntimeError, OSError) as exc:
            self._log(f"[WARN] Python {version} ortamı kurulamadı ({exc}); mevcut ortamla devam ediliyor.")
            return None
        self.done = True
        return self._reinstall()
