"""Fix #310: Hugo'nun kaldirdigi / sonradan ekledigi ozellik imzasi -> o ozelligin surumune tek yeniden deneme.

Gunlukte BILINEN bir imza varsa (repo kusuru degil, Hugo surumu uyumsuzlugu) site, ozelligin bulundugu surumun imajinda
bir kez yeniden denenir. Imza -> surum eslemesi asagidaki TEK sabit tablodur; tahmin yok, her satir surum notu/kaynak
agaciyla kanitlidir. Bildirilmis surum (netlify.toml, hugo.toml min/max vb.) varsa kural devreye girmez: o zaten
`polyglot._hugo_image` ile uygulanir. Ust sinir 1 yeniden deneme (#251 ile ayni `run[RETRY_KEY]`).
"""
import re
from pathlib import Path
from typing import Optional

from backend.services import hugo_retry, polyglot

# (imza, "removed"|"added", surum, kanit)
#  removed: ozellik `surum`den SONRA kaldirildi -> o ozelligi hala iceren SON surum.
#  added:   ozellik `surum`de eklendi (oncesi yok) -> ozelligi ilk iceren surum.
SIGNATURE_VERSIONS = (
    # google_analytics_async.html: v0.119.0 surum notu "google_analytics_async.html: Add deprecation warning c32094ace";
    # v0.125.0 surum notu "tpl/tplimpl: Update Google Analytics template and config ebfca61ac #11802" ile sablon kalkti.
    # Kaynak agaci: tpl/tplimpl/embedded/templates/google_analytics_async.html v0.124.1'de VAR, v0.125.0'da YOK
    # (raw.githubusercontent.com ile 23 Aralik 2026'da dogrulandi). v0.124.1 = 0.124 serisinin son yamasi.
    (re.compile(r'no such template "_internal/google_analytics_async\.html"'), "removed", "0.124.1",
     "Hugo v0.125.0 surum notu (ebfca61ac): _internal/google_analytics_async.html kaldirildi"),
    # Fix #328: `.Site.IsServer`. resources/page/site.go `IsServer() bool` ("Deprecated: Use hugo.IsServer instead", v0.120.0)
    # v0.138.0'da VAR, v0.139.0'da YOK (raw.githubusercontent.com ile 24 Aralik 2026'da dogrulandi). Son iceren surum 0.138.0
    # olsa da kullanim 12 kucuk surum sonra (v0.132.0+) hata duzeyine cikar; bu yuzden #310'un zaten yayimli, 4 surum yakin
    # imaji 0.124.1 secilir (ozellik orada var, uyari duzeyi bile degil).
    (re.compile(r"can't evaluate field IsServer in type page\.Site"), "removed", "0.124.1",
     "Hugo v0.139.0: Site.IsServer kaldirildi (v0.138.0'da hugo.IsServer yerine kullan notuyla var)"),
    # Language.Locale: v0.158.0 surum notu "`.Language.LanguageCode` -> Use `.Language.Locale` instead";
    # langs/language.go'da `func (l *Language) Locale()` v0.158.0'da VAR, v0.157.0'da YOK. hugomods `exts` (0.154.5) alani
    # bilmez; alani ilk iceren surum secilir (daha yenisi baska kaldirmalara carpabilir).
    (re.compile(r"can't evaluate field Locale in type \*langs\.Language"), "added", "0.158.0",
     "Hugo v0.158.0 surum notu: .Language.Locale eklendi (v0.157.0'da yok)"),
)


def signature_from_log(lines) -> Optional[tuple]:
    """Gunlukte gecen ilk bilinen imza -> (surum, tur, kanit); yoksa None."""
    text = "\n".join(str(x) for x in lines)
    for pattern, kind, version, why in SIGNATURE_VERSIONS:
        if pattern.search(text):
            return version, kind, why
    return None


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path) -> Optional[tuple[dict, str, str]]:
    """Tek yeniden deneme karari -> (yeni servis, surum, kanit). Donmezse hicbir sey degismez (`run` yazilmaz)."""
    if run.get(hugo_retry.RETRY_KEY) or svc.get("framework") != "hugo_docker" or not svc.get("run_command"):
        return None
    found = signature_from_log(lines)
    if not found:
        return None
    version, kind, why = found
    lo, hi, _ = polyglot._hugo_requirement(repo_dir)
    target = polyglot._hugo_ver(version)
    if lo is not None or hi is not None:
        # bildirilmis surum onceliklidir. Fix #320: ama bildirilen surumun imaji hic yayimlanmamissa (hugomods < 0.111,
        # resmi imaj < 0.135) kosu varsayilan (en yeni) imajda yapilmistir; "kaldirildi" imzasinda bildirilen surum
        # ozelligi hala iceriyorsa (<= son surum) en yakin yayimli eski imaja gecilir.
        declared = hi or lo
        if not (kind == "removed" and not (polyglot._hugo_tag(declared) or polyglot._hugo_ghcr_tag(declared))
                and polyglot._hugo_ver(declared) <= target):
            return None
    running = hugo_retry._running_version(svc["run_command"])
    if (kind == "removed" and running <= target) or (kind == "added" and running >= target):
        return None  # kosan imaj ozelligi zaten dogru tarafta; yeniden deneme anlamsiz
    image = polyglot._hugo_tag(version) or polyglot._hugo_ghcr_tag(version)
    if not image or image in svc["run_command"]:
        return None
    plan = polyglot._plan(repo_dir, svc["port"])
    if not plan or plan.get("framework") != "hugo" or not plan.get("run"):
        return None
    cmd = polyglot._containerize(repo_dir, svc["port"], image, plan.get("install"), plan["run"], (),
                                 app_port=plan.get("health_port"), pre=plan.get("docker_pre") or "",
                                 volumes=tuple(plan.get("volumes") or ()))
    run[hugo_retry.RETRY_KEY] = version
    return {**svc, "install_command": None, "run_command": cmd}, version, why
