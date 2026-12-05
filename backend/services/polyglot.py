"""Detection for ecosystems beyond Python / Node / .NET: Rust, Go, Java, Ruby, PHP, Deno, plain Dockerfile.

Strategy per repo:
1. Native toolchain on PATH  -> run with it directly.
2. Toolchain missing         -> run the same commands inside the official toolchain image with the
                                repo bind-mounted ("containerized toolchain"), or build the repo's own
                                Dockerfile when it has one.
"""
import os
import re
import shutil
from collections import Counter
from pathlib import Path
from typing import Optional

from backend.services.detector import StackInfo

SOURCE_EXTS = {".go", ".rs", ".java", ".kt", ".rb", ".php", ".ts", ".js", ".py", ".yml", ".yaml", ".toml", ".properties", ".env"}
SKIP_DIRS = {".git", "node_modules", "target", "vendor", "dist", "build", ".venv", "bin", "obj", "test", "tests"}
PORT_PATTERN = re.compile(
    r"""(?:listen|bind|addr|address|port|serve|run|EXPOSE)[^\n]{0,40}?[:=\s"'(](\d{4,5})\b""",
    re.IGNORECASE,
)
MAX_SCAN_FILES = 300


def infer_app_port(repo_dir: Path) -> Optional[int]:
    """Port the app listens on when it ignores $PORT: Dockerfile EXPOSE, else most common literal in sources."""
    dockerfile = repo_dir / "Dockerfile"
    if dockerfile.exists():
        text = dockerfile.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"^\s*EXPOSE\s+(\d+)", text, re.M | re.I)
        if m:
            return int(m.group(1))
        # No EXPOSE: the base image's well-known port (php:*-apache, nginx, httpd -> 80; tomcat -> 8080)
        bases = " ".join(re.findall(r"^\s*FROM\s+(\S+)", text, re.M | re.I)).lower()
        for needle, base_port in (("apache", 80), ("nginx", 80), ("httpd", 80), ("caddy", 80), ("tomcat", 8080)):
            if needle in bases:
                return base_port
    counts: Counter = Counter()
    scanned = 0
    for f in repo_dir.rglob("*"):
        if scanned >= MAX_SCAN_FILES:
            break
        if f.suffix.lower() not in SOURCE_EXTS or not f.is_file():
            continue
        if {p.lower() for p in f.relative_to(repo_dir).parts[:-1]} & SKIP_DIRS:
            continue
        scanned += 1
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")[:50000]
        except OSError:
            continue
        for m in PORT_PATTERN.finditer(text):
            n = int(m.group(1))
            if 1024 <= n <= 65535 and n not in (3306, 5432, 6379, 27017, 9200, 5672, 11434):
                counts[n] += 1
    return counts.most_common(1)[0][0] if counts else None


def _go_main_target(repo_dir: Path) -> str:
    if (repo_dir / "main.go").exists():
        return "."
    for pattern in ("cmd/*/main.go", "cmd/main.go", "*/main.go"):
        hits = sorted(repo_dir.glob(pattern))
        if hits:
            return "./" + hits[0].parent.relative_to(repo_dir).as_posix()
    return "."


def _hugo_image(repo_dir: Path) -> str:
    """Themes break on newer Hugo (removed template APIs): use the Hugo of the commit's era."""
    from backend.services.env_manager import EnvManager
    year = int((EnvManager.repo_commit_date(repo_dir) or "9999")[:4])
    # shortcut: hugomods has no tags older than 0.111; pre-2023 sites may need klakegg/hugo (entrypoint differs)
    if year <= 2023:
        return "hugomods/hugo:exts-0.111.3" if year <= 2022 else "hugomods/hugo:exts-0.120.4"
    return "hugomods/hugo:exts"


def _plan(repo_dir: Path, port: int) -> Optional[dict]:
    """(framework, tool, image, install, run) for the first ecosystem marker found at repo root."""
    def has(name: str) -> bool:
        return (repo_dir / name).exists()

    def read(name: str) -> str:
        p = repo_dir / name
        return p.read_text(encoding="utf-8", errors="ignore").lower() if p.exists() else ""

    if has("Cargo.toml"):
        return dict(framework="rust", tool="cargo", image="rust:1", install="cargo build", run="cargo run")
    if has("go.mod"):
        return dict(framework="go", tool="go", image="golang:1", install="go mod download",
                    run=f"go run {_go_main_target(repo_dir)}")
    if has("pom.xml"):
        mvn = "./mvnw" if has("mvnw") else "mvn"
        spring = "spring-boot" in read("pom.xml")
        run = f"{mvn} -q spring-boot:run -Dspring-boot.run.arguments=--server.port={port}" if spring \
            else f"{mvn} -q exec:java"
        return dict(framework="java_maven", tool="mvn", image="maven:3-eclipse-temurin-21",
                    install=f"{mvn} -q -DskipTests package", run=run)
    if has("build.gradle") or has("build.gradle.kts"):
        if "com.android" in read("build.gradle") + read("build.gradle.kts") or has("app/src/main/AndroidManifest.xml"):
            return None  # Android app/library: needs an emulator, nothing to serve
        gradle = "./gradlew" if has("gradlew") else "gradle"
        run = f"{gradle} bootRun --args=--server.port={port}" if "springframework.boot" in read("build.gradle") + read("build.gradle.kts") \
            else f"{gradle} run"
        return dict(framework="java_gradle", tool="gradle" if gradle == "gradle" else "java", image="gradle:8-jdk21",
                    install=f"{gradle} build -x test", run=run)
    if has("Gemfile") and ("jekyll" in read("Gemfile") or "github-pages" in read("Gemfile")):
        # shortcut: Jekyll < 4.3 on Ruby 3 lacks webrick; add `bundle add webrick` if such a site shows up
        return dict(framework="jekyll", tool="bundle", image="ruby:3", install="bundle install",
                    run=f"bundle exec jekyll serve --host 0.0.0.0 --port {port}")
    if has("Gemfile"):
        rails = has("bin/rails") or "rails" in read("Gemfile")
        run = f"bundle exec rails server -b 0.0.0.0 -p {port}" if rails else f"bundle exec rackup -o 0.0.0.0 -p {port}"
        return dict(framework="ruby_rails" if rails else "ruby_rack", tool="bundle", image="ruby:3",
                    install="bundle install", run=run)
    sinatra_rb = next((f.name for f in sorted(repo_dir.glob("*.rb"))
                       if re.search(r"require\s+['\"]sinatra", f.read_text(encoding="utf-8", errors="ignore"))), None)
    if sinatra_rb or has("config.ru"):
        # Gemfile-less Ruby: install the web stack ad hoc
        run = f"ruby -I . {sinatra_rb} -o 0.0.0.0 -p {port}"  # Ruby>=1.9 dropped "." from $LOAD_PATH if sinatra_rb else f"rackup -o 0.0.0.0 -p {port}"
        return dict(framework="ruby_rack", tool="ruby", image="ruby:3",
                    install="gem install sinatra puma rackup", run=run)
    hugo_cfg = any(has(f) for f in ("hugo.toml", "hugo.yaml", "hugo.json", "config.toml", "config.yaml", "config.json"))
    if hugo_cfg and (repo_dir / "content").is_dir() and (has("layouts") or has("themes")):
        return dict(framework="hugo", tool="hugo", image=_hugo_image(repo_dir), install=None,
                    run=f"hugo server --bind 0.0.0.0 --port {port} --baseURL http://localhost:{port}/ --appendPort=false")
    if has("composer.json") or has("index.php"):
        if has("artisan"):
            run = f"php artisan serve --host=0.0.0.0 --port={port}"
        else:
            docroot = "public" if (repo_dir / "public").is_dir() else "."
            run = f"php -S 0.0.0.0:{port} -t {docroot}"
        install = "composer install --no-interaction" if has("composer.json") else None
        return dict(framework="php", tool="php", image="composer:2", install=install, run=run)
    deno_entry = None
    if not has("package.json"):
        deno_entry = next((f.name for f in sorted(repo_dir.glob("*.ts"))
                           if re.search(r"deno\.land/|jsr:|\bDeno\.", f.read_text(encoding="utf-8", errors="ignore"))), None)
    if deno_entry and not (has("deno.json") or has("deno.jsonc")):
        return dict(framework="deno", tool="deno", image="denoland/deno:latest", install=None,
                    run=f"deno run -A {deno_entry}")
    if has("deno.json") or has("deno.jsonc"):
        tasks = read("deno.json") + read("deno.jsonc")
        run = "deno task start" if '"start"' in tasks else ("deno task dev" if '"dev"' in tasks else "deno run -A main.ts")
        return dict(framework="deno", tool="deno", image="denoland/deno:latest", install=None, run=run)
    return None


def _containerize(repo_dir: Path, port: int, image: str, install: Optional[str], run: str) -> str:
    # Commands that pass the port explicitly listen on it; otherwise guess the app's hardcoded port
    app_port = port if str(port) in run else (infer_app_port(repo_dir) or port)
    script = f"{install} && {run}" if install else run
    mount = repo_dir.resolve().as_posix()
    name = f"rr_{re.sub(r'[^a-z0-9]', '', repo_dir.name.lower())[:30]}_{port}"
    return (f'docker run --rm --name {name} -p {port}:{app_port} -e PORT={app_port} '
            f'-v "{mount}:/app" -w /app {image} sh -c "{script}"')


def _dockerfile_cmds(repo_dir: Path, port: int) -> tuple:
    app_port = infer_app_port(repo_dir) or port
    tag = "rr_" + re.sub(r"[^a-z0-9]", "", repo_dir.name.lower())[:30]
    return (f"docker build -t {tag} .",
            f"docker run --rm --name {tag}_{port} -p {port}:{app_port} -e PORT={app_port} {tag}")


UNIX_ONLY_CRATES = ("jemalloc-sys", "tikv-jemalloc-sys", "jemallocator", "nix ", "libsystemd", "rocksdb")


def _needs_linux(repo_dir: Path, plan: dict) -> bool:
    """Native Windows build is doomed when the dependency tree has Unix-only native crates: use the container."""
    if os.name != "nt" or plan["framework"] != "rust":
        return False
    lock = repo_dir / "Cargo.lock"
    text = lock.read_text(encoding="utf-8", errors="ignore") if lock.exists() else ""
    return any(f'name = "{c.strip()}"' in text for c in UNIX_ONLY_CRATES)


def analyze_polyglot(repo_dir: Path, port: int, found_markers: list, env_vars: list) -> Optional[StackInfo]:
    plan = _plan(repo_dir, port)
    has_dockerfile = (repo_dir / "Dockerfile").exists()
    if plan is None and not has_dockerfile:
        return None

    if plan and shutil.which(plan["tool"]) and not _needs_linux(repo_dir, plan):
        framework, install = plan["framework"], plan["install"]
        run = f"PORT={port} {plan['run']}"  # runner strips the prefix into the child env
    elif plan and shutil.which("docker"):
        framework = plan["framework"] + "_docker"
        install = None  # install runs inside the container, before the app
        run = _containerize(repo_dir, port, plan["image"], plan["install"], plan["run"])
    elif has_dockerfile and shutil.which("docker"):
        framework = "dockerfile"
        install, run = _dockerfile_cmds(repo_dir, port)
    else:
        return None

    service = {
        "id": "backend", "role": "backend", "name": f"Service ({framework})", "framework": framework,
        "working_dir": ".", "install_command": install, "run_command": run, "port": port, "enabled": True,
    }
    return StackInfo(
        framework=framework, is_standard=True, install_command=install, run_command=run,
        has_dockerfile=has_dockerfile, detected_files=found_markers, services=[service], env_vars=env_vars,
    )
