"""Fix #947-#949: calistirma komutu secilmis ama deponun sunucusu yok; kapsam disi karari olumlu kanitla verilir.

Gorulmemis 70 depoluk olcumde (docs/trial-runs/holdout) kitaplik ve derleyiciler sunucu sanilip basarisiz sayildi.
Her kural kanit bulamazsa None dondurur; o zaman bugunku komut denenir.
"""
import re
import tomllib
from pathlib import Path
from typing import Optional

from backend.services.stack_info import dockerfile_serves, iter_repo_files, read_text_any

Reason = Optional[tuple[str, str]]
_MAX_FILES = 2000
_RUST_NET = re.compile(r"\bstd::net\b|\bnet::Tcp|TcpListener|UnixListener|\b(?:tokio|async_std|smol|mio|hyper|axum)::")
_RUST_RUNTIME = re.compile(r"^(?:tokio|async-std|smol|mio|hyper|h2|quinn|glommio|monoio|may|libp2p)$|http|web|server|serve|rpc|proxy"
                           r"|axum|rocket|warp|tide|poem|salvo|ntex|gotham|iron|nickel|rouille|trillium|leptos|dioxus|loco|pingora")
_DOTNET_NET = re.compile(r"HttpListener|TcpListener|\bWebApplication\.|WebHost|UseKestrel|UseUrls|using Microsoft\.AspNetCore")
_DOTNET_WEB_REF = re.compile(r"AspNetCore|Sdk\.Web|Sdk\.Worker|EmbedIO|Nancy|Suave|Giraffe|Saturn|Falco|Grpc|Owin|Kestrel|Http|Server"
                             r"|Hosting|SignalR|Orleans|Akka|ServiceStack|WatsonWeb|GenHTTP", re.IGNORECASE)
_SINATRA = re.compile(r"""^\s*require\s+['"](?:sinatra|hanami|roda|cuba|webrick)""", re.MULTILINE)


def ruby_gem(repo_dir: Path) -> Reason:
    """Fix #947: gemspec'i olan, kokte acilacak uygulamasi (config.ru, config/application.rb, Sinatra dosyasi) olmayan gem.
    ifad/chronomodel Gemfile'da `rails` var ama yalniz testler icin; OriPekelman/tep Gemfile'da `gemspec` satiri yok.
    Rails motorunun dummy uygulamasi (seuros/action_mcp) calisir; ona dokunulmaz."""
    if not any(repo_dir.glob("*.gemspec")) or not (repo_dir / "lib").is_dir() and not any(repo_dir.glob("*.rb")):
        return None
    if (repo_dir / "config.ru").exists() or (repo_dir / "config" / "application.rb").exists():
        return None
    if any((repo_dir / d / "dummy").is_dir() for d in ("test", "spec")) or (repo_dir / "bin" / "rails").exists():
        return None
    if any(_SINATRA.search(read_text_any(f)) for f in repo_dir.glob("*.rb")):
        return None
    return "library", "library: Ruby gem; kökte config.ru, config/application.rb ya da Sinatra uygulaması yok — Fix #947"


def _manifest(path: Path) -> dict:
    try:
        return tomllib.loads(read_text_any(path))
    except (tomllib.TOMLDecodeError, OSError):
        return {}


def _tables(manifest: dict) -> list[dict]:
    return [t.get("dependencies") or {} for t in (manifest, *(manifest.get("target") or {}).values()) if isinstance(t, dict)]


def _rust_closure(repo_dir: Path, crate: str) -> Optional[list[Path]]:
    """Calistirilan uye ve `path` ile bagladigi uyelerin klasorleri; ag/sunucu adli bir bagimlilik gorulurse None."""
    manifests = {f.parent.resolve(): _manifest(f) for f in iter_repo_files(repo_dir, (".toml",), max_files=_MAX_FILES)
                 if f.name == "Cargo.toml"}
    root = repo_dir.resolve()
    shared = (manifests.get(root, {}).get("workspace") or {}).get("dependencies") or {}
    start = [d for d, m in manifests.items() if (m.get("package") or {}).get("name") == crate] if crate else [root]
    queue, seen = start[:1], []
    while queue:
        folder = queue.pop()
        if folder in seen:
            continue
        if not (manifests.get(folder) or {}).get("package"):
            return None
        seen.append(folder)
        for name, spec in ((n, s) for table in _tables(manifests[folder]) for n, s in table.items()):
            base = folder
            if isinstance(spec, dict) and spec.get("workspace"):
                spec, base = shared.get(name, name), root
            real = spec.get("package", name) if isinstance(spec, dict) else name
            if _RUST_RUNTIME.search(str(real).lower().replace("_", "-")):
                return None
            if isinstance(spec, dict) and isinstance(spec.get("path"), str):
                queue.append((base / spec["path"]).resolve())
    return seen


def rust_tool(repo_dir: Path, run_command: str) -> Reason:
    """Fix #948: calistirilan uye ve yerel bagimliliklari eszamansiz calisma zamani ya da web/http/sunucu adli paket
    kullanmiyor, kaynaklari ag dinlemiyor ve uyenin `main`i komut satiri argumani okuyor (phoenix-ru/fervid: Vue
    derleyicisi, `missing input file`; tokio yalniz calistirilmayan fervid_lsp uyesinde)."""
    chosen = re.search(r"cargo run\b.*?\s-p\s+(\S+)", run_command or "")
    folders = _rust_closure(repo_dir, chosen.group(1) if chosen else "")
    if not folders:
        return None
    reads_args = False
    for folder in folders:
        sources = list(iter_repo_files(folder, (".rs",), max_files=_MAX_FILES + 1))
        if len(sources) > _MAX_FILES:
            return None
        for f in sources:
            text = read_text_any(f)
            if _RUST_NET.search(text):
                return None
            reads_args = reads_args or folder == folders[0] and bool(
                re.search(r"\benv::args(?:_os)?\b", text) and re.search(r"\bfn main\s*\(", text))
    if not reads_args:
        return None
    return "cli", "cli: Rust aracı; argüman okuyor, bağımlılıkları ve kaynağı ağ dinlemiyor — Fix #948"


def dotnet_tool(repo_dir: Path, entrypoint: str) -> Reason:
    """Fix #949: secilen konsol projesi ve ProjectReference ile bagladiklari web paketi kullanmiyor, ag dinlemiyor ve `Main`
    arguman aliyor (peachpiecompiler/peachpie: PHP derleyicisi)."""
    queue, seen = [(repo_dir / entrypoint).resolve()], set()
    takes_args = False
    root = repo_dir.resolve()
    while queue:
        project = queue.pop()
        if project in seen:
            continue
        seen.add(project)
        if not project.is_file() or not project.is_relative_to(root) or len(seen) > 60:
            return None
        text = read_text_any(project)
        used = " ".join(re.findall(r"""(?:Sdk|<(?:PackageReference|FrameworkReference)\s+Include)\s*=\s*["']([^"']+)""", text))
        if _DOTNET_WEB_REF.search(used):
            return None
        sources = list(iter_repo_files(project.parent, (".cs", ".fs", ".vb"), max_files=_MAX_FILES + 1))
        if len(sources) > _MAX_FILES:
            return None
        for f in sources:
            code = read_text_any(f)
            # Baglanan kitaplikta soket sarmalayicisi olabilir (Peachpie.Library: PHP `socket_listen`); giris projesinde sayilir
            if _DOTNET_NET.search(code) or len(seen) == 1 and re.search(r"\.Listen\s*\(", code):
                return None
            takes_args = takes_args or len(seen) == 1 and bool(re.search(r"\bMain\s*\(\s*string\s*\[\]", code))
        queue += [(project.parent / ref.replace("\\", "/")).resolve()
                  for ref in re.findall(r"""<ProjectReference\s+Include\s*=\s*["']([^"']+)""", text)]
    if not takes_args:
        return None
    return "cli", f"cli: .NET konsol aracı ({entrypoint}); bağlı projeleri ağ dinlemiyor — Fix #949"


def not_a_server(repo_dir: Path, info) -> Reason:
    """(kapsam disi etiketi, gerekce) ya da None. Sunucu baslatan Dockerfile ya da ikinci servis varsa karar verilmez."""
    if len(info.services or []) > 1 or dockerfile_serves(repo_dir):
        return None
    framework = (info.framework or "").removesuffix("_docker")
    if framework in ("ruby_rails", "ruby_rack"):
        return ruby_gem(repo_dir)
    if framework == "rust":
        return rust_tool(repo_dir, info.run_command or "")
    if framework == "dotnet" and info.entrypoint:
        return dotnet_tool(repo_dir, info.entrypoint)
    return None
