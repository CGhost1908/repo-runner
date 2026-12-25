"""Fix #695: `go run` hedefi secilirken sunucu ile HTTP istemcisi ayrilir, tek satirlik main'in devrettigi pakete bakilir.

Kanit (opennavo/OpenNavo apps/server, 22 main paketi): `cmd/api/main.go` = `func main() { api.Main() }`, dinleyen kod
`internal/cli/api/api.go` icinde (`ListenAndServe`), puani yalniz adindan 2. `cmd/desktop-verify` `net/http`yi yalniz
istek atmak icin kullaniyor (`http.NewRequestWithContext`, `http.Client`), puani 4: secilen hedef dogrulama araciydi.
"""
import re
from pathlib import Path

LISTENS = re.compile(r"ListenAndServe|\bhttp\.Serve\b|\bnet\.Listen\b|\bgrpc\.NewServer\b|\.Serve\(")
_CLIENT = re.compile(r"\bhttp\.(?:NewRequest\w*|Client\b|DefaultClient\b|Get\(|Head\(|Post\w*\()")
_SERVER_SIDE = re.compile(r"\bhttp\.(?:Serve\w*|Server\b|Handle\w*|ResponseWriter\b|NewServeMux\b|FileServer\w*|Default\w*Mux\b)")
_MAIN_CALL = re.compile(r"func main\(\)\s*\{\s*(?:os\.Exit\(\s*)?(\w+)\.\w+\([^\n{}]*\)\s*\}")
_IMPORT = re.compile(r'^\s*(?:import\s+)?(?:(\w+)\s+)?"([^"\s]+)"', re.M)
_MAX_FILES, _MAX_CHARS = 20, 100_000


def client_only(text: str) -> bool:
    """`net/http` yalniz istek atmak icin iceri alinmis: dinleme, isleyici ya da yonlendirici yok."""
    return bool(_CLIENT.search(text)) and not _SERVER_SIDE.search(text) and not LISTENS.search(text)


def delegates_to_listener(text: str, module_path: str, pkg_dir: Path) -> bool:
    """`main` yalniz ayni modulun bir paketini cagiriyor ve o paketin kendi dosyasi dinleme yapiyor (tek duzey izlenir)."""
    call = _MAIN_CALL.search(text)
    root = next((d for d in (pkg_dir, *pkg_dir.parents) if (d / "go.mod").is_file()), None)
    if not call or not module_path or root is None:
        return False
    for alias, path in _IMPORT.findall(text):
        if path.startswith(f"{module_path}/") and call.group(1) == (alias or path.rsplit("/", 1)[-1]):
            return _listens(root / path[len(module_path) + 1:])
    return False


def _listens(folder: Path) -> bool:
    try:
        files = sorted(f for f in folder.glob("*.go") if not f.name.endswith("_test.go"))[:_MAX_FILES]
        return any(LISTENS.search(f.read_text(encoding="utf-8", errors="ignore")[:_MAX_CHARS]) for f in files)
    except OSError:
        return False
