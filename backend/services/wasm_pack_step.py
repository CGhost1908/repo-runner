"""Fix #531: arayuz, deponun kendi tarifindeki `wasm-pack build` ciktisini istiyor ama cikti depoda yok (gitignore).

Kanit (green-ecolution 380951c): `Cannot find module '../pkg/domain_wasm.js'`; justfile `cd {{ backend_dir }} && wasm-pack
build crates/domain-wasm --target bundler --out-dir ../../../{{ frontend_dir }}/packages/domain-wasm/pkg --release`.
Tarif okunur, uydurulmaz; Rust ve wasm-pack yalniz konteynere kurulur.
"""
import re
from pathlib import Path

SIGNATURE = re.compile(r"(?:Cannot find module|Could not resolve|Failed to resolve import) ['\"](?:\.{1,2}/)[^'\"]*\bpkg/[^'\"]+['\"]")
_RECIPES = ("justfile", "Justfile", "Makefile", "makefile")
_VARIABLE = re.compile(r"(?m)^([A-Za-z_][\w-]*)\s*:?=\s*[\"']?([\w./-]+)[\"']?[ \t]*$")
_USE = re.compile(r"\{\{\s*([\w-]+)\s*\}\}|\$[({]([\w-]+)[)}]")
_COMMAND = re.compile(r"^\s*@?(?:cd ([\w./-]+) && )?(wasm-pack build(?: [\w./=@+-]+)*)\s*$")
_VALUE_FLAGS = {"--target", "-t", "--out-dir", "-d", "--out-name", "--scope", "-s", "--mode", "-m"}
TOOLS = ("(curl -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal -t wasm32-unknown-unknown"
         " && . /root/.cargo/env && npm i -g wasm-pack)")
MAX_BUILDS = 3


def _crate_and_out(tokens: list) -> tuple[str, str]:
    crate, out, i = "", "pkg", 2
    while i < len(tokens):
        flag, eq, value = tokens[i].partition("=")
        if flag in _VALUE_FLAGS:
            if not eq:
                i += 1
                value = tokens[i] if i < len(tokens) else ""
            out = value if flag in ("--out-dir", "-d") else out
        elif not flag.startswith("-") and not crate:
            crate = flag
        i += 1
    return crate or ".", out


def missing_builds(repo_dir: Path) -> list[tuple[str, str]]:
    """[(calisma dizini, wasm-pack komutu)]: tarifte yazan ve ciktisi diskte olmayan derlemeler."""
    root = repo_dir.resolve()
    found: list[tuple[str, str]] = []
    for name in _RECIPES:
        try:
            text = (root / name).read_text(encoding="utf-8", errors="ignore") if (root / name).is_file() else ""
        except OSError:
            continue
        values = dict(_VARIABLE.findall(text))
        for line in text.splitlines():
            m = _COMMAND.match(_USE.sub(lambda v: values.get(v.group(1) or v.group(2), v.group(0)), line))
            if not m:
                continue
            wd, command = m.group(1) or ".", m.group(2)
            crate_arg, out = _crate_and_out(command.split())
            crate = (root / wd / crate_arg).resolve()
            target = (crate / out).resolve()
            if not (crate.is_relative_to(root) and target.is_relative_to(root) and (crate / "Cargo.toml").is_file()):
                continue
            if not target.exists() and (wd, command) not in found:
                found.append((wd, command))
    return found[:MAX_BUILDS]


def prelude(repo_dir: Path) -> str:
    """Konteyner betiginin basina konacak parca (`... ; `); gerekmiyorsa bos."""
    builds = missing_builds(repo_dir)
    if not builds:
        return ""
    steps = " && ".join(f"(cd /app/{wd} && {command})" for wd, command in builds)
    return f"({TOOLS[1:-1]} && {steps} || echo 'UYARI: wasm-pack derlemesi basarisiz, devam ediliyor'); "
