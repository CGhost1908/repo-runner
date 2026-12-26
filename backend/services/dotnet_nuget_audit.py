"""Fix #826: uyarilari hataya ceviren .NET deposunda NuGet guvenlik denetimi UYARI olarak kalir.

baotoq/micro-commerce 2667a2c: `Directory.Build.props` yalniz `TreatWarningsAsErrors=true` yazar; ucuncu taraf paket sonradan
yuksek onem dereceli aciga sahip ilan edilince `error NU1903: Warning As Error: Package 'Microsoft.Bcl.Cryptography'
10.0.2 has a known high severity vulnerability` derlemeyi durdurur (log:56). Kok neden repo kodu degil, ilan tarihi.

Kural: depoda uyarilari hata sayan bir ayar varsa (`TreatWarningsAsErrors=true` / `WarningsAsErrors`) VE hicbir
.props/.targets/.csproj `NuGetAudit` ya da `NU190x` anmiyorsa, konteynere ortamdan `WarningsNotAsErrors=NU1901..NU1904`
verilir. Denetim ACIK kalir (#537 `NuGetAudit=false` bilincli denetim kapisi oldugu icin geri alindi, c73f255); yalniz
NU1901-NU1904 yeniden uyari olur, acik olan paket derleme ciktisinda `warning NU190x` olarak gorunur. Depo dosyasi
degismez. Depo bu kodlari kendisi anarsa (blaizio/blaizio: NuGetAudit=true, WarningsAsErrors=NU1901..NU1904) HIC dokunulmaz.
Ayirac virgul: NuGet `;` ve `,` ikisini de ayirir, `,` kabuk icinde alintisiz guvenlidir.
"""
import re
from pathlib import Path

from backend.services.stack_info import iter_repo_files, read_text_any

NU_AUDIT_CODES = "NU1901,NU1902,NU1903,NU1904"
_FILES = (".props", ".targets", ".csproj")
_XML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_MENTIONS_AUDIT = re.compile(r"NuGetAudit|NU190\d|WarningsNotAsErrors", re.IGNORECASE)
_WARNINGS_ARE_ERRORS = re.compile(r"<TreatWarningsAsErrors>\s*true\s*</TreatWarningsAsErrors>|<WarningsAsErrors>[^<]+</WarningsAsErrors>",
                                  re.IGNORECASE)
_SKIP = frozenset({"node_modules", ".git", "bin", "obj", ".venv", "venv", "packages"})


def warning_env(repo_dir: Path) -> tuple[str, ...]:
    """`KEY=VALUE` ortam girdileri; kural uygulanmiyorsa bos (komut birebir eskisi gibi kalir)."""
    errors_on = False
    for f in iter_repo_files(repo_dir, _FILES, 400, _SKIP):
        text = _XML_COMMENT.sub("", read_text_any(f))
        if _MENTIONS_AUDIT.search(text):
            return ()
        errors_on = errors_on or bool(_WARNINGS_ARE_ERRORS.search(text))
    return (f"WarningsNotAsErrors={NU_AUDIT_CODES}",) if errors_on else ()
